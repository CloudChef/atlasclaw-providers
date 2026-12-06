---
name: version-review
description: 核查操作系统与软件具体版本的厂商支持周期，以及是否存在适用的 High/Critical 漏洞公告；接受版本清单，返回带来源的结构化结果。缓存命中时不调用模型。
category: "provider:ops-advisory"
provider_type: "ops-advisory"
instance_required: "false"

triggers:
  - version support lifecycle
  - end of life
  - EOL check
  - is this version supported
  - CVE check for version
  - 版本支持周期
  - 是否停服
  - 停止支持时间
  - 生命周期查询
  - 版本漏洞
  - 高危漏洞

use_when:
  - User asks whether an operating system or software version is supported, or when support ends
  - User asks whether a product version has published High or Critical advisories
  - User provides an inventory of OS and software versions to review

avoid_when:
  - User asks about installed packages or patch state on a specific machine
  - User asks about SmartCMP security policy violations (use SmartCMP security-compliance)

tool_review_name: ops_advisory_version_review
tool_review_entrypoint: scripts/handler.py:review
tool_review_description: 核查一组 OS 或软件版本的支持状态、支持截止时间，以及（check_cve 为 true 时）High/Critical 漏洞。先查集群共享缓存，只分析未命中项；cache_only 为 true 时只查缓存。
tool_review_result_mode: tool_only_ok
tool_review_read_only: true
tool_review_parameters:
  type: object
  additionalProperties: false
  required: [items]
  properties:
    items:
      type: array
      minItems: 1
      maxItems: 100
      description: 公共产品及确切版本的清单。可传 "Ubuntu 22.04" 这类字符串或结构化对象；包版本应包含 epoch、发行版修订号或构建号。
      items:
        oneOf:
          - {type: string, minLength: 1}
          - type: object
            additionalProperties: false
            required: [product, version]
            properties:
              kind: {type: string, enum: [os, software]}
              product: {type: string, minLength: 1}
              version: {type: string, minLength: 1}
              vendor: {type: string, minLength: 1}
              platform: {type: string, minLength: 1, description: 软件所在的 OS，例如 "Ubuntu 22.04"}
              edition: {type: string, minLength: 1}
              channel: {type: string, minLength: 1}
              support_plan: {type: string, minLength: 1, description: 该产品的厂商支持计划原名；省略表示未指定}
              architecture: {type: string, minLength: 1}
    check_cve:
      type: boolean
      default: true
      description: 是否同时核查 High/Critical 漏洞。false 只返回支持状态和截止时间。
    cache_only:
      type: boolean
      default: false
      description: 只读缓存；未命中项在 needs_analysis 返回，整个调用不使用模型。
---

# OS 与软件版本核查

调用工具 `ops_advisory_version_review`，把版本清单放进 `items`。保留包的完整版本，以及已知的发行版、版本类型和支持渠道；同一产品始终使用相同的名称。只传公开的版本信息，主机名、客户名称、凭据和个人订阅信息都不属于版本标识。

第三方系统通过同步 API `POST /api/providers/ops-advisory/default/version-reviews` 调用同一套流程，请求体与本工具参数相同，结果也相同。

## 结果

| 字段 | 含义 |
|---|---|
| `ttl_seconds` | 当前模式的集群缓存保留秒数；仅查支持周期时为 `null`（不按时间过期） |
| `results[]` | 按输入顺序去重后的结果，包括 `item`（规范化标识）、`cache`（`hit` / `stored` / `uncached` / `reference`）、`checked_at`、`expires_at` 和 `report` |
| `needs_analysis[]` | `cache_only` 时未命中的条目，或本次分析失败、需要重试的条目 |
| `analysis_attempts` | 本次进入模型分析的条目数；整批最多调用一次模型 |
| `errors[]` | `invalid_identity`、`analysis_failed`（含 `type`，可能含 `reason`、`details`）或 `analysis_busy` |

`report.support` 取值语义：
- `supported`：截至当天标准/默认支持（或全部适用计划，或用户显式指定的 `support_plan`）仍在有效期内（即使付费订阅可进一步延长）；
- `conditional`：仅当部分计划仍在支持、另一部分（尤其是标准/默认支持）已过期，且未指定订阅计划时使用；
- `ended`：所有适用安全维护（或显式指定的 `support_plan`）均已结束；
- `unknown`：无法从厂商记录确认。

`report.support_end_date` 是当前支持阶段的截止时间（已结束时为最终截止时间），按厂商公布的精度返回 `YYYY-MM` 或 `YYYY-MM-DD`，未确认时为 `null`。`report.support_provenance` 为 `vendor_reference`（来自本地人工审校的厂商政策记录）或 `model_unverified`。

`check_cve` 为 true 时，额外返回 `security`（`affected` / `none_found` / `unknown`）、`security_basis`、`security_sources` 和 `findings[]`；每条 finding 包含 `id`、`severity`、`severity_basis`、`affected_versions`、`fixed_version` 和公告 `source`。`none_found` 表示本次核查没有发现匹配的高危或严重漏洞，可以展示为“未发现匹配的高危或严重 CVE”；`unknown` 表示核查没有完成。聊天回复直接沿用工具返回的结论和日期。
