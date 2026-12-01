# 文件审核：共享库权限、Tag、分页与 Word 交付设计

日期：2026-12-01。状态：已实现并部署验证；GitHub PR 待合并。需求依据：[spec.md](spec.md)。本文保留批准的实现边界；实际验证和发布状态见 [progress.md](progress.md)。

## 1. 代码现状与设计选择

Provider 基线为已合并的 main `064a13a`；本工作区上一实现提交 `409acf1` 与该 main 内容一致。Core 检查路径为 `C:/Projects/atlas/atlasclaw`，HEAD 为 `f2fb491`，其中有其他在途修改。这里只读取接口，不改动该工作区，也不将该工作区状态当作服务器已部署状态。

| 当前实现 | 已核对位置 | 需要改变的原因 |
|---|---|---|
| 共享资料元数据逐份保存在 standard.json，list_standards 遍历全部目录 | api/standards_service.py | 缺少持久化的 Tag、角色范围和可查询分页索引 |
| 共享库读写路由均为 access=user；handler 没有资料级角色过滤 | runtime-api.json、api/handlers.py | Provider 入口授权不足以约束单份共享文档 |
| ProviderUser 提供 is_admin、roles；HTTP context 没有按操作授权合同 | Core core/provider_host_services.py、core/provider_http_runtime.py、api/provider_http_routes.py | 需从 Core 注入真实有效角色与操作权限，不相信客户端 role_ids |
| Role 的 provider_permissions 只保留 provider_type/instance_name/allowed | Core db/orm/role.py、auth/guards.py | 新字段若仅写入 JSON，会被 normalize 或合并逻辑丢弃 |
| 报告列表有后端分页，但 fetchAllDocuments 把全部页面拉回 | ui/app.js、api/handlers.py | 必须改变前端请求方式，不是只加分页按钮 |
| standard_ids/attachment_ids 是报告索引的 JSON 数组；每次审核冻结资料快照 | api/store.py、api/audit_service.py | 需保留空选择和快照语义，同时支持不拉全量列表的选择草稿 |
| report_path 是通用存储字段，但多处构造 audit-report.pdf、校验 report_pdf | api/audit_service.py、api/handlers.py、scripts/run_document_audit.py、scripts/audit_delivery.py | Word 交付必须贯穿工作流、失败回退、再生成、下载和 UI |
| 已有经过证据校验的 Markdown、HTML、截图与双图取证 | scripts/evidence_publication.py、report_presentation.py、render_report.py、audit_delivery.py | 复用结果与截图，替换交付渲染器，不重新让 LLM 排版 |

方案对比：

| 方案 | 结果 | 决策 |
|---|---|---|
| 只隐藏按钮、在前端筛选权限和分页 | 直接 API 可绕过，仍读取全库，漏选分页外资料 | 不采用 |
| 把全部资料管理搬入 Core | Core 依赖审核规范、台账等业务语义，改动边界过大 | 不采用 |
| Core 管理身份和操作授权；Provider 管理文档范围、Tag、查询与报告产物 | 可复用现有角色管理，保持插件业务归属 | 采用 |

## 2. 职责边界

Core 负责有效角色解析、角色启停、Provider 实例访问权、按角色的 Provider 操作授权、Role Management 权限 UI，以及给 Provider 的可信授权上下文。Core 不存检测标准正文、不解释 Tag、不参与业务审核。

Provider 负责共享库文档与 Tag、文档—角色关联、分页查询、资料选择和快照、报告附件、脱敏预览、Word 交付。Provider 不直接查询或写入 Core 的 ORM 表，不另建密码或用户体系。

Skill 继续通过 Core 已有 run_text/run_visual 调用模型。本地文档解析与文档排版不产生业务审核结论。新增 DOCX 能力使用 AtlasClaw 已提供的 python-docx；依赖由 Core 统一声明和打包，不由插件在运行时 pip 安装。

## 3. 用户界面

### 3.1 共享检测标准库

沿用“文件审核”的 Audit/共享检测标准库两个页面，不新增一级菜单。页面按权限展示操作。

```text
共享检测标准库                         [管理 Tag] [上传文档]
支持 PDF、Word、Markdown、文本、Excel、JSON、XML 和图片格式。
您可以查看并使用当前角色获授权的共享资料。

[搜索文件名________________] [Tag：全部 v] [未设置 Tag]

已选 5 项 [清空] [添加 Tag] [移除 Tag] [分配角色] [批量删除]
□ 文件名                  Tag             上传用户   上传时间   操作
□ 检测标准表.xlsx          环境试验         王工       …          查看 …
□ 设备台账.xlsx            设备台账         李工       …          查看 …

共 126 项                           [20条/页 v] [上一页] 1 / 7 [下一页]
```

普通角色隐藏管理按钮、管理复选框和授权列，只显示其可读文档及查看操作。维护角色拥有批量资料管理；Tag 管理和角色分配仍独立受权限控制。管理员可以显示文档“授权角色”列，普通用户不展示其他角色名。

“上传文档”支持多文件、统一 Tag；只有有角色分配权限时才出现“授权角色”项。未分配角色的新文件仅管理员/全库维护角色可见，普通角色不会自动获得访问权。关闭弹窗不取消已成功上传的文件，失败项单独提示。

Tag 管理为简单列表弹窗：名称、关联资料数、重命名、删除。删除前说明只移除标签关联、不删除文档。不得借助标签管理接口向普通角色泄露全库文档数量。

### 3.2 Role Management

角色详情的 Provider 权限中新增文件审核操作开关，说明“维护共享库”会获得全库维护与查看能力。已有 Provider 启用/允许访问设置仍是前置条件，不被新的开关覆盖。

资料范围独立显示为：

```text
共享资料范围                        已分配 18 项 [分配资料]
[文件名搜索] [Tag 筛选]
资料文件                     Tag                 [移除授权]
…                                               [分页]
```

点击“分配资料”打开 Provider 提供的分页选择界面。Core 页面通过鉴权接口读取/修改 Provider 侧授权，不把标准库 ID 塞进角色 JSON 的临时 UI 状态。共享库中的“分配角色”与此处为同一授权表的两个视角。

### 3.3 配置审核资料

```text
配置审核资料
当前报告：门板总成.pdf

共享检测标准库                                      已选 18 项
您可以按需使用本次审核报告所需要的共享检测标准库，用于交叉验证。
[文件名搜索] [Tag：环境试验 v] [仅使用当前筛选结果] [清空已选]
□ 本页全选     文档名                         Tag
☑ …
                                                     [上一页] 1 / 3 [下一页]
提示：已选 18 项，其中当前筛选范围内 6 项

补充附件（选填）                                   [添加附件]
您可以上传额外试验大纲、测试计划、原始记录、委托单等文件用于交叉验证。
□ 附件文件名 …                                     [移除所选]

本次使用：共享资料 18 项，补充附件 2 项       [返回] [开始审核]
```

筛选不改变选择；“仅使用当前筛选结果”明确替换共享资料选择，确认文案给出替换前后数量。设置页不展示 Tag 管理或角色授权功能。多报告批量上传之后逐份配置，也可返回报告列表稍后处理，不隐式沿用前一份报告的资料。

### 3.4 报告列表与结果

报告列表真正分页，支持报告批量上传、复选及批量删除。Result 显示“查看结果”“预览脱敏文档”“下载审核报告（Word）”；Actions 继续只有审核/重试/删除。补充附件也提供批量添加和删除，附件很多时分页展示。

新结果页面展示同一份结论和 Finding 数据；需要全文预览时使用 HTML，不把 DOCX 文件嵌入 iframe，也不为预览强制生成审核 PDF。Word 是可编辑交付，网页结果仍以保存的审核结果为准；用户离线编辑 Word 不自动回写审核结论。

## 4. 授权设计

### 4.1 Core 的增量合同（拟新增）

在现有 provider_permissions 条目中增加 `operations` 字符串数组，操作目录由 Provider 的声明文件提供。audit-report 声明：`library.manage`、`library.tags.manage`、`library.access.manage`。

```json
{
  "provider_type": "audit-report",
  "instance_name": "default",
  "allowed": true,
  "operations": ["library.manage"]
}
```

同步修改 Core 的角色默认值、normalize、角色序列化、有效权限合并、角色管理前端与翻译。旧条目缺少 operations 时视为空集合；管理员默认获得全部操作。只有 `allowed=true` 的有效角色条目贡献操作，不能让未授权 Provider 的角色借另一角色的入口权限注入管理操作。

Provider 操作目录拟声明在 provider.schema.json 的 `runtime.operation_permissions` 中，每项包含稳定 id 和按 locale 的 label/description；Core 只展示及接受该 Provider 声明的操作。此字段是拟新增合同，现有 runtime capabilities 只标识路由能力，不能直接当作已经实现的角色操作权限。

在 Provider HTTP/Host 上下文中增加当前实例作用域内的 `effective_role_ids` 和 `allowed_operations`。身份来自 Core 当前有效角色的稳定 ID，不能直接把 token 中的历史 role 名称或可重命名显示名称作为 ACL 键。`is_admin` 沿用 Core 可信结果，不在插件中猜测角色名称。

为运行时路由声明增加可选 `required_operation`，由 Core 在既有 access/Provider 实例检查之后执行。旧路由无此字段时行为不变。Provider 内部调用共享服务也必须执行同一授权策略，避免 Agent/Skill 绕过 HTTP 检查。

资料分配页面使用 Core 的角色目录；Provider 如需列出可分配角色，通过仅供授权管理者使用的 Host 角色目录接口返回稳定 ID、名称、作用域，不暴露整个 Core 数据库。角色删除/停用后不能再参与有效角色集合，遗留文档关联不产生访问权。

### 4.2 文档范围判定

```text
可访问共享文档 =
  已通过登录与当前 Provider 实例访问检查
  且（管理员 或 拥有 library.manage 或 文档 ACL 与当前有效角色 ID 相交）

可维护共享文档 = 上述实例访问检查 且（管理员 或 library.manage）
可管理 Tag = 上述实例访问检查 且（管理员 或 library.tags.manage）
可分配资料 = 上述实例访问检查 且（管理员 或 library.access.manage）
```

资料授权操作持有者可以访问管理所需的资料标识与目录，但不会因此默认获得正文下载权限；Role Management 的管理目录与普通资料读取接口分开。管理员通常具备全部能力，组合权限需要用例验证。

共享库保持当前 Provider 的共享存储边界，不复制一份到每个用户 workspace。文档主键使用 library_scope + document_id，授权使用 Core 稳定角色 ID；若 Core 的角色 ID 只在租户内唯一，授权键必须包含角色所属租户。不得因两个租户存在同名角色而开放资料。普通查询不能允许客户端通过修改 instance 参数逃逸到其他共享库。

所有列表先执行 ACL 查询，再应用搜索/Tag 和分页。详情、原文件读取、读取结果、关联规则包、选择提交、快照冻结、重试、批量操作分别验证。未授权 ID 对普通调用返回与不存在一致的 404；缺少整项管理权限返回 403。批量返回不回显无权限文档的实际名称。

### 4.3 权限变更与历史

每个新请求解析有效角色与操作；不缓存到登录过期才刷新。审核启动/重试在冻结前再次检查 ACL。对“已授权但来源之后删除”的旧快照重试，允许使用自己的冻结副本，但仍必须保留其授权判定所需的源 ID/授权记录；不能把源删除等同于撤权。显式撤权或角色失效则阻止新的模型调用。

共享资料逻辑删除后移出可选目录，保留授权及快照引用的墓碑元数据；快照原文件属于既有运行产物。已经启动的运行不被标签或权限变化篡改。纯 Word 再生成只消费已保存的本报告结果，不向模型重发资料。

## 5. 存储与迁移

### 5.1 共享库 SQLite 索引

在现有 `standards_dir` 下增加 Provider 自有 `library.db`，文件内容仍保存在原有 standards/<id>/，不存入 Core MySQL。SQLite 为共享库元数据的唯一写入源，避免 standard.json 与索引长期双写不一致。

| 表 | 关键字段 / 索引 |
|---|---|
| library_documents | scope, id, file_name, file_path, extension, size, sha256, uploaded_by, created_at, updated_at, read_status, read_error, pack, deleted_at；保留现有元数据字段；排序索引(scope, deleted_at, created_at, id) |
| library_tags | scope, id, name, normalized_name, created_by, timestamps；unique(scope, normalized_name) |
| library_document_tags | scope, document_id, tag_id；联合唯一键和 tag_id 反向索引 |
| library_document_roles | scope, document_id, role_scope, role_id, granted_by, granted_at；联合唯一键和角色反向索引 |
| library_changes | actor_id, action, affected_ids, timestamp；记录授权和批量管理变更，不记录密钥或文档正文 |
| schema_migrations | version, applied_at |

上传和本地解析结束时通过 standards_service 事务更新。动态内容来自真实读取结果，不从数据库凭空产生审核规则。Tag 和权限操作使用短事务；文件复制、读取与 LLM 调用不能占用长数据库事务。

首次迁移遍历旧 standard.json 并导入，保留 ID、路径、上传用户、规则包及读取状态。导入后所有 get/list/create/update/delete 和 snapshot_audit_library 改走同一服务；尤其移除快照内部独立扫描 JSON 的旧路径。旧 JSON 保留用于迁移核对与回滚，不继续当作在线真相来源。

迁移默认不为普通角色生成可见授权；管理员上线前分配。对现有不能识别上传者的记录显示“历史导入”，不伪造管理员上传记录。

### 5.2 报告选择草稿

在现有用户报告 audit.db 中增加：

- `audit_material_drafts(id, document_id, user_id, revision, created_at, updated_at)`；一个当前报告一个活动草稿。
- `audit_material_draft_items(draft_id, standard_id)`；仅保存共享资料选择，附件继续使用现有报告所属附件表。

首次配置在后端将当前可访问资料 ID 写入草稿，前端只收到当前页及 selected_count。保存过的显式空数组仍为空；已有 standard_ids 导入草稿时先按现有权限校验，对失效项返回不含敏感名称的提示。

选择/取消操作只提交增删 ID 或明确的筛选条件替换操作。筛选替换在后端执行当前 ACL 查询，将当时命中的 ID 固定到草稿，不保存会动态漂移的 Tag 查询作为最终审核输入。草稿 revision 用于识别多窗口并发修改，冲突返回 409 并重新加载，不静默覆盖。

启动审核原子读取草稿，校验全部选中项，记录 exact standard_ids 并冻结快照。现有 standard_ids/attachment_ids 存储格式不变；API 新增 draft_id 方式，不能同时提交 draft_id 与 standard_ids。旧显式 ID 调用仍经过同一鉴权和冻结流程。

新方式仍显式提交 `attachment_ids`：界面将当前报告已上传且未移除的附件 ID 全部提交，后端逐项验证归属、存在性和状态。共享资料分页草稿不会覆盖附件集合，也不会将其他报告的附件加入本次审核。多窗口删除导致附件失效时返回冲突并重新确认，不能忽略失效附件继续执行。

报告索引 `audit_documents` 增量加入 `report_format` 和 `report_generated_at`：旧记录从真实文件扩展名/已保存生成时间推导，无法确定时间时保留为空；新报告在生成完成时一次性写入 UTC 时间，下载时按既定显示时区格式化。不得把下载时间当成审核或生成时间。

### 5.3 快照

manifest 新增每份共享资料的 `tag_ids`、`tag_names_at_run`，保留 standard_id、source、reference_id、文件名、hash 和来源位置。授权证据单独保存在运行元数据中，仅用于审计和重试校验，不把角色名或权限策略作为审核规范发给 LLM。

同名文档仍按 ID 区分；多个 Tag 命中同一个文档只冻结一次。每次审核只包含所选共享文件和本报告附件。已删除或改名的 Tag 不回写运行快照。

## 6. 接口设计

Provider 前缀仍为 `/api/providers/audit-report/default`。下列为拟调整/新增合同，落地时同步 runtime-api.json、schema 声明、前端和调用测试。

| 接口 | 用途与返回 |
|---|---|
| GET /library/access | 返回当前用户可执行操作；不含凭据，不替代后端鉴权 |
| GET /standards?page=1&page_size=20&q=…&tag_ids=…&untagged=false | 权限过滤后的 items,total,page,page_size；多 Tag 任一匹配；排序 created_at DESC,id DESC |
| POST /standards | 保持单文件上传，可带 tag_ids、role_ids；每个字段分别校验相应权限 |
| PATCH /standards/{id} | 修改 Tag 关联等已授权元数据；不默认覆盖源文件 |
| POST /standards/batch-delete | 显式 ids，逐项结果；业务删除为逻辑删除，已有快照保留 |
| POST /standards/batch-tags | ids + add_tag_ids/remove_tag_ids；移除与添加集合不能冲突 |
| GET/POST /tags；PATCH/DELETE /tags/{id} | 读取可见 Tag / 管理 Tag；删除不删除文档 |
| GET /access/roles/{role_id}/standards | 授权管理目录，分页查看角色已分配文档 |
| POST /standards/batch-access | 文档 ids + add_role_ids/remove_role_ids；Core 校验角色存在及作用域 |
| POST /documents/batch-delete | 仅可删除本人有权管理、状态允许的报告；逐项结果 |
| GET /documents/{id}/attachments?page=… | 当前报告附件分页 |
| POST /documents/{id}/attachments/batch-delete | 当前报告附件 ids，逐项验证归属 |
| POST /documents/{id}/material-draft | 新建或加载草稿；返回 draft_id,revision,selected_count,attachment_count |
| GET /documents/{id}/material-draft/standards?page=… | 与共享库相同的筛选和 ACL；每个 item 附 selected，返回全局 selected_count 与筛选内 selected_count |
| PATCH /documents/{id}/material-draft | revision + add_ids/remove_ids，或 replace_with_filter，或 clear；操作互斥，返回新 revision 和计数 |
| POST /documents/{id}/audit | 新方式 {draft_id,revision,attachment_ids}；旧方式 {standard_ids,attachment_ids}；retry 保持独立语义 |
| GET /documents/{id}/desensitized | 本人受鉴权的 inline PDF 预览，Content-Disposition:inline |
| GET /documents/{id}/report | 已保存结果的 HTML 预览，不请求 LLM |
| GET /documents/{id}/report/download | 下载 DOCX，正确 MIME 与 UTF-8 文件名；历史 Word 尚未生成时返回明确状态 |
| POST /documents/{id}/report/regenerate | 从保存的 Markdown/证据生成 Word，新 attempt 成功后再切换当前报告指针 |

共享库和报告列表的批量选择可由前端保存显式 ID 集合，选中本页是显式操作；不需要为了批量删除拉取全库。批量上传用已有单文件接口逐项发起，既降低请求体峰值，也能单项重试。不新增任意上传总数、审核页数或 token 截断限制；分页大小只控制展示，既有网络限制如需触达应返回明确错误而非丢文件。

`untagged=true` 与非空 `tag_ids` 互斥：界面切换到“未设置 Tag”时清除 Tag 条件，直接 API 同时传入时返回 422。文件名搜索仍可与两种模式任意一种组合。分页接口没有隐含“返回全库”模式，管理选项、Role Management 资料选择同样使用分页查询。

批量结果统一为 `{items:[{id,success,error_code,message}], succeeded, failed}`。混合结果 HTTP 200，调用身份没有该操作权限时整批 403；非法请求结构为 422。授权批量变更先校验角色和权限，再事务更新；文档已被删除的项单独报失败。

## 7. Word 交付流程

```mermaid
flowchart TD
    A[上传报告] --> B[本地脱敏并生成预览 PDF]
    B --> C[按角色范围与 Tag 选择共享资料\n按需添加本报告附件]
    C --> D[后端重新鉴权并冻结全部已选资料]
    D --> E[本地解析资料，向 LLM 提交完整审核输入]
    E --> F[LLM 输出既定 Markdown 结论及证据定位]
    F --> G[本地局部截图、红框标注与证据发布校验]
    G --> H[同一份经校验的结果]
    H --> I[原生可编辑 Word 交付]
    H --> J[网页结果与 HTML 预览]
```

新增 `render_docx.py`，消费经 publication gate 处理并经 presentation 过滤的 Markdown、finding 元数据和实际 evidence 文件。不得直接把原始、未经校验的模型响应生成最终 Word。

复用现有展示层对章节、问题表格和双图的语义；为 HTML 与 DOCX 提取必要的共享报告块描述，如 paragraph/heading/table/finding/evidence_pair。仅抽取两个渲染器确实共用的部分，不为了新格式重写整个审核执行器。

Word 采用 `python-docx` 生成：标题与段落使用真实 Word 样式；每个 Finding 用原生字段表；长表重复表头；两图用无边框双列表格放置，并标注编号、问题/对照页码。截图内已有红框直接使用；不让 Word 渲染器重新判定异常区域。宽度按纸张与页边距计算，图片等比例缩放，表格单元格不横向溢出。

报告模板、样式配置、字段标签位于 skill references/report 中（DOCX 模板或样式 JSON/既有资源）；Python 不硬编码客户报告文案或提示词。沿用现有审核结论、问题、依据、截图的专业表达，不加入流水线日志作为业务结论。

交付顺序：生成到临时文件 → 校验 ZIP/DOCX 结构、非空正文、图片引用与既有证据结果 → 原子移动到 audit-report.docx → 更新报告索引。Word 渲染失败时重试/回退也输出可编辑 Word；不能悄悄回退为审核 PDF。LLM 不完整时仍生成待复核 Word；底层磁盘或渲染不可恢复时明确交付失败，保留源数据供再生成，不虚报成功。

`report_path/report_name` 继续存实际当前交付文件，新增/明确 `report_format=docx`。delivery 返回通用 `report_file`、`report_format`，以及明确的 `report_docx`。旧 `report_pdf` 只用于识别旧结果，不能把 DOCX 路径塞进该字段。校验器依据格式校验，不再以存在 PDF 作为成功条件。

`audit_service` 的新审核、regenerate、进度和最后完成处理都读取实际产物合同，去掉固定拼接 audit-report.pdf 的判断；handlers 的 MIME、预览、下载名、响应 actions 与前端按钮一起更新。所有下游消费点必须迁移完成再上线，避免任务已经产出 Word 却因找不到 PDF 被判失败。

下载名称使用现有原文档名清理与 UTF-8 Content-Disposition 逻辑，扩展名改为真实 .docx。当前 Word 生成时间固定记录，不使用每次下载时刻，预览不改变下载文件名。

## 8. 脱敏预览与旧接口

复用脱敏 PDF 文件和所属用户检查，页面使用受鉴权的预览请求/现有 Provider bridge 获取文件并打开预览，不把文件部署成公开静态链接。文档尚未准备好时给出可理解状态。

从 UI/actions 移除 download_desensitized，新增 preview_desensitized；响应使用 inline。旧 `/desensitized/download` 可在兼容期保留鉴权并转为 inline，但不再在产品中给出下载链接；不承诺禁止浏览器保存已经取得的预览内容。

历史 PDF 在数据层保留。Word 尚未生成时，UI 显示“生成 Word 报告”，有保存源数据则纯再生成；不存在源数据时显示“需要重新审核后生成 Word”。普通下载接口不返回冒充 Word 的 PDF，旧历史归档访问保持独立且受原有权限保护。

## 9. 并发、错误与权限变化

- 批量删除先锁定/标记本次对象状态；新审核的授权校验和冻结必须检查删除状态。文件复制失败则清理本次临时快照，不能拿不完整资料调用模型。
- 资料冻结结束后只读本次副本，不能因后台换 Tag、删除源文件或修改 ACL 改写正在运行的输入。
- 不向普通用户返回无权限文档的名称；草稿失效提示以数量和可操作指引呈现。
- 上传成功、读取失败与审核失败是不同状态；不可读资料不能被默默删除出已选列表，模型得到明确读取状态，相关核验待复核。
- 报告批量删除对运行中项返回 document_running；附件删除不删除已冻结版本，后续新审核使用更新后的附件列表。
- 元数据更新的并发控制使用事务/草稿 revision；跨进程正确性依赖 SQLite，不依赖 Python 单进程内存锁。

## 10. 迁移、验证与发布顺序

1. 在独立工作区基于最新 main 实现，先核对 Core 在途角色/模型绑定变更；不覆盖现有工作区修改。
2. Core 增加声明、角色 operations 归一化、有效角色 ID 与操作授权上下文，兼容旧 Provider。验证旧角色不会突然获得新权限。
3. Provider 增加共享库索引迁移、ACL 与 Tag 查询，再接分页、批量接口和角色范围 UI。升级前输出实际资料数量、缺失文件和迁移校验结果。
4. 接入审核选择草稿与全量已选快照；验证分页之外的已选文档仍进入 LLM 输入，未授权文件永不进入。
5. 接入可编辑 Word、报告产物合同、预览与历史再生成；保留已完成的证据和双图能力。
6. 权限单元/集成测试覆盖管理开关、直接 API 越权、多角色、撤权、重试；UI 测试覆盖分页与选择保留、批量部分失败；产物测试验证 DOCX 原生正文/表格/图片及 Word/WPS 实际打开编辑。
7. 在 12.153 先检查运行任务并备份 Core 角色数据、Provider audit.db、共享库和配置；Core 与 Provider 按依赖顺序部署。不得只升级前端。
8. 迁移校验并完成必要的角色资料分配后开放页面。用两个普通角色、一个管理员验证真实访问隔离；通过 AtlasClaw 完成审核和 Word 下载，不用旁路脚本代替平台任务。
9. 回滚只恢复版本和一致的元数据备份；上线后新上传的文件先归档，不删除。切回依赖 standard.json 的旧版本前必须导出新索引或恢复完整一致备份，不能留下新旧元数据双真相。

最终验证逐项对应 spec A01—A25。设计阶段不宣称已通过这些验收，也不为没有客户附件的 R46 编造业务审核结果。

## 11. 实现分解与完成标志

| 工作项 | 涉及范围 | 完成标志 |
|---|---|---|
| T1 Core 授权合同 | role ORM/guards、Provider manifest/runtime/host、Role Management | 新操作权限默认拒绝，可信角色 ID 和实时授权可用，旧 Provider 不受影响 |
| T2 共享库索引与迁移 | standards_service、新 library store、schema migration | 旧文件无损导入，查询不再每次扫描全库 JSON |
| T3 资料 ACL、Tag 与批量 API | handlers、runtime-api、共享库服务 | 所有入口统一鉴权，部分失败有逐项结果，操作不影响历史快照 |
| T4 分页与审核资料草稿 | store、audit_service、UI | 仅加载当前页，跨页选择完整保留，空选择与冻结语义正确 |
| T5 Word 与脱敏预览 | audit_delivery、render_docx、模板、workflow、handlers、UI | 可编辑 DOCX 可下载，双图和待复核约束保持，脱敏文件只展示预览入口 |
| T6 集成与部署验证 | 两仓库测试、迁移与 12.153 | A01—A25 有证据，权限/分页/产物路径从 UI 到 API 到模型输入一致 |

T1/T2 可独立实现，T3 依赖两者；T4 依赖 T3；T5 可独立开发，但最终产物字段切换须与 API/UI 一起集成。默认沿用用户指定的 Luna 实现、主代理 review/验证流程；本次只交付设计文档，不开始上述实现任务。
