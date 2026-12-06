# `version-review` 设计目标与架构约束

## 1. 业务定位

`version-review` 是 `ops-advisory` Provider 的第一个领域能力，核查**操作系统**与**软件**具体版本的：

1. **厂商支持周期**：当前是否在支持期（`supported` / `conditional` / `ended` / `unknown`）、当前阶段截止时间（`support_end_date`），以及订阅计划（`support_plan`）、更新渠道（`channel`）等条件。
2. **高危漏洞**：该发行版本或构建版本是否有已公开的 High / Critical 安全公告，以及对应的修复版本。

既支持单独核查某个 OS 或软件版本，也支持“OS + 软件”的宿主组合（软件条目的 `platform` 字段会归一化为标准 OS 名称和版本）。

## 2. 核心设计目标

### 目标一：缓存命中时不调用大模型

- 第三方系统调用同步接口 `POST /api/providers/ops-advisory/default/version-reviews`，请求直接进入 Python 函数，不经过对话 Agent。
- 有效条目全部命中缓存（或命中本地人工审校的厂商政策记录）时，**不解析模型绑定、不联网检索、不调用模型**。
- 部分命中时，只把去重后的未命中条目合并成**一次**模型调用。
- `cache_only: true` 时，无论缓存冷热，都只读缓存，未命中条目放在 `needs_analysis[]` 中返回。
- 多个节点同时查询同一个未命中版本时，通过数据库租约互斥，只有一个节点调用模型，其他节点等待并复用结果。
- 时间预算：整个请求最多等待其他节点 60 秒（超时的条目以 `analysis_busy` 返回），模型调用最多 480 秒，合计不超过路由超时 600 秒，避免模型已消耗 token 但结果被丢弃。

### 目标二：输入输出结构化，方便第三方系统调用

- 入参：`items`（字符串，或结构化的 `kind` / `product` / `version` / `vendor` / `platform` / `edition` / `channel` / `support_plan` / `architecture`）、`check_cve`、`cache_only`。不接受未知字段。
- 出参固定包含 `ttl_seconds`、`results[]`、`needs_analysis[]`、`analysis_attempts`、`errors[]`。单个条目的错误只记入 `errors[]`，不影响同批其他条目。
- 日期使用 ISO 格式（`YYYY-MM-DD`，或保留厂商公布精度的 `YYYY-MM`，未知为 `null`），状态使用固定的枚举值。
- HTTP API 和对话工具共用 `src/ops_advisory/service.py`，结果完全一致。

### 目标三：支持只查支持周期、不分析漏洞

- `check_cve: false` 时只核查并返回支持状态和截止时间，不检索安全公告，不返回 `security*` 和 `findings[]`。
- 两种模式下 `support*` 字段的结构完全相同。
- 全量模式（含漏洞）得到明确、无告警的支持结论时，会**同时写入**只查支持周期用的缓存，之后用 `check_cve: false` 查询同一版本不再调用模型。

### 目标四：不同的缓存过期策略

| 数据 | 命名空间 | 过期时间 | 刷新条件 |
| --- | --- | --- | --- |
| 支持周期 | `version-review:support` | **不按时间过期**（`ttl_seconds: null`） | 当前日期超过记录的 `support_end_date`（状态为 `supported` / `conditional` 时）；删除对应缓存行；或本地厂商政策记录更新 |
| 漏洞情况 | `version-review:cve` | **24 小时**（`86400` 秒） | 超过 TTL（由 `provider.schema.json` 声明） |

因为支持周期缓存不按时间过期，处于支持中（`supported` / `conditional`）但没有给出截止日期的结论**不写入**该缓存，否则它永远不会刷新。

## 3. 可靠性与证据约束

1. **必须真实联网检索**：模型调用由 Core 的 `run_grounded_text` 完成。Core 会开启所绑定模型的原生搜索，并检查搜索确实完成；没有搜索证据时报 `web_search_not_completed`，模型不支持原生搜索时报 `web_search_unsupported`。
2. **不完整的结果不入缓存**：结论为 `unknown` 且没有来源、带 `retry_needed`、或存在来源格式告警（`warnings`）的结果，只作为 `uncached` 返回一次，不写入共享缓存。
3. **来源可追溯**：`support_provenance` 区分本地人工审校的厂商政策（`vendor_reference`）和模型联网检索的结论（`model_unverified`）。只查支持周期且命中本地政策记录时，直接返回，不调用模型（`cache: "reference"`）。

## 4. 架构

```text
providers/ops-advisory/
├── provider.schema.json   # extension_only；声明缓存命名空间、API 和权限 version-review.run
├── runtime-api.json       # POST version-reviews（超时 600s）
├── api/handlers.py        # HTTP 入口
├── skills/version-review/ # 对话入口：工具 ops_advisory_version_review
└── src/ops_advisory/
    ├── service.py         # 两个入口共用：参数校验、权限、调用 pipeline
    ├── pipeline.py        # 通用流程：归一化→去重→查缓存→抢租约→一次检索→校验→写缓存
    ├── ports.py           # Domain 接口
    ├── catalog.py         # OS/软件身份归一化与缓存键
    └── domains/version_review/
```

依赖的 Core Host 能力（Host API 1.1）：`host.cache`（数据库共享缓存）、`run_grounded_text`（带联网检索的单轮模型调用）、对话工具的 `provider_context` 注入。

## 5. 新增同类能力

新增一个领域（如兼容性核查）时：

1. 在 `src/ops_advisory/domains/` 下实现 `Domain` 接口；
2. 在 `provider.schema.json` 声明它的缓存命名空间；
3. 在 `service.py` 加入口函数，在 `runtime-api.json` 加路由，在 `skills/` 加一个薄的 Skill。

缓存、租约、单次检索和响应结构都由 `pipeline.py` 统一处理。

## 6. 部署与维护

缓存表 `extension_cache_entries` 由 Core 迁移 `016` 创建；HA 部署由部署初始化任务执行一次迁移，再启动新版本节点。各命名空间的默认保留时间声明在 `provider.schema.json` 的 `extensions.cache.namespaces` 中（修改后重启生效）。
