---
name: version-review
description: Check vendor support lifecycles and published High/Critical security advisories for specific OS and software versions; accepts a version inventory and returns sourced structured results without calling a model on cache hits.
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
tool_review_description: Review vendor support status, EOL/EOS dates, and (when check_cve is true) High/Critical advisories for OS or software versions. Checks the cluster-shared cache first and only analyzes misses; set cache_only to true to read cache only.
tool_review_result_mode: llm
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
      description: Public product and exact version entries. Accepts strings such as "Ubuntu 22.04" or structured objects; preserve package epoch, distro revision, or build suffixes when known.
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
              platform: {type: string, minLength: 1, description: Host OS for the software package, e.g. "Ubuntu 22.04"}
              edition: {type: string, minLength: 1}
              channel: {type: string, minLength: 1}
              support_plan: {type: string, minLength: 1, description: Exact vendor support plan name; omit when unspecified}
              architecture: {type: string, minLength: 1}
    check_cve:
      type: boolean
      default: true
      description: Whether to also check High/Critical advisories. Set false to return support lifecycle status and EOL/EOS dates only.
    cache_only:
      type: boolean
      default: false
      description: Read cache only; uncached items are returned in needs_analysis without invoking any model.
---

# OS and Software Version Review

Invoke `ops_advisory_version_review` with the version inventory in `items`. Preserve exact package versions along with any known distribution, edition, channel, architecture, or support plan; use consistent product names. Pass only public release identities—never include hostnames, customer names, credentials, or private subscription identifiers.

Read target OS and software versions only from the user's message, tool outputs, or the current page object's context attributes. If the version is missing or too coarse (for example, `CentOS` or `Linux` without a version number) and no lookup tool is available, do not guess—ask the user for the exact version.

External systems call the same pipeline via `POST /api/providers/ops-advisory/default/version-reviews` using the identical request and response schema.

## Output

| Field | Meaning |
| --- | --- |
| `ttl_seconds` | Cluster cache retention in seconds for the active mode; `null` for lifecycle-only checks (no fixed time expiry) |
| `results[]` | Deduplicated results in input order, each containing `item` (normalized identity), `cache` (`hit` / `stored` / `uncached` / `reference`), `checked_at`, `expires_at`, and `report` |
| `needs_analysis[]` | Uncached items when `cache_only` is true, or items whose analysis failed and can be retried |
| `analysis_attempts` | Number of items sent to the model (at most one batched model call per request) |
| `errors[]` | `invalid_identity`, `analysis_failed` (with `type`, optional `reason`, `details`), or `analysis_busy` |

`report.support` semantics:
- `supported`: Standard/default support (or all applicable plans, or the explicitly specified `support_plan`) is active as of today (even if paid subscriptions can extend it further).
- `conditional`: Standard/default support has ended while a paid/extended plan remains active, and no `support_plan` was specified.
- `ended`: All applicable security maintenance (or the explicitly specified `support_plan`) has ended.
- `unknown`: Cannot be verified from authoritative vendor records.

`report.eos_date` is the end of standard/mainstream vendor support and `report.eol_date` is the final official end-of-life cutoff (equal when the vendor publishes a single cutoff date), each formatted at vendor precision (`YYYY-MM` or `YYYY-MM-DD`, or `null` when unconfirmed). `report.support_provenance` is `vendor_reference` (curated local vendor policy record) or `model_unverified`.

When `check_cve` is `true`, the report also returns `security` (`affected` / `none_found` / `unknown`), `security_basis`, `security_sources`, and `findings[]` (`id`, `severity`, `severity_basis`, `affected_versions`, `fixed_version`, `source`). `none_found` means no matching High/Critical advisories were found in this check; `unknown` means verification did not complete. Chat replies should preserve the tool's conclusions and dates directly.
