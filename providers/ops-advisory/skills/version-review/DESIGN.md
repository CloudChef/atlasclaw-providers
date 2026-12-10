# `version-review` Design Goals and Architecture

## 1. Domain Scope

`version-review` is the first advisory domain of the `ops-advisory` provider. For specific **operating system** and **software** releases, it verifies:

1. **Vendor support lifecycle**: current status (`supported` / `conditional` / `ended` / `unknown`), lifecycle cutoff dates (`eol_date` and `eos_date`), and plan/channel/architecture conditions (`support_plan`, `channel`, `architecture`).
2. **High/Critical advisories**: published High or Critical security advisories affecting that release or build, along with fixed versions and source URLs.

It supports standalone OS or software entries as well as OS+software combinations (software `platform` values normalize to canonical OS names and versions).

## 2. Core Design Goals

### Goal 1: Zero Model Calls on Cache Hits

- External systems call `POST /api/providers/ops-advisory/default/version-reviews` directly in Python without entering the chat agent loop.
- When all valid entries hit the shared cache (or curated local vendor policy references), the pipeline **never resolves model bindings, never runs web search, and never calls a model**.
- On partial cache hits, only deduplicated misses are combined into a **single** batched model call.
- With `cache_only: true`, the pipeline reads cache only and returns misses in `needs_analysis[]`.
- Concurrent misses across HA nodes coordinate through database row leases so only one node runs live search while other nodes wait and reuse the stored result.
- Time budget: waiting on other nodes is capped at 60 s (timed-out items return `analysis_busy`) and the model call at 480 s, staying within the 600 s route timeout.

### Goal 2: Structured Contract for System Integration

- Inputs: `items` (strings or structured `kind` / `product` / `version` / `vendor` / `platform` / `edition` / `channel` / `support_plan` / `architecture`), `check_cve`, and `cache_only`. Unknown fields are rejected.
- Outputs always contain `ttl_seconds`, `results[]`, `needs_analysis[]`, `analysis_attempts`, and `errors[]`. Single-item failures are isolated in `errors[]` without failing the rest of the batch.
- Dates use ISO format (`YYYY-MM-DD`, vendor-precision `YYYY-MM`, or `null`), and statuses use fixed enums.
- Both the HTTP route and the chat tool share `src/ops_advisory/service.py` and return identical payloads.

### Goal 3: Optional Lifecycle-Only Mode

- `check_cve: false` checks and returns support status and `eol_date`/`eos_date` only, omitting `security*` and `findings[]`.
- Both modes share the exact same `support*` schema.
- Clean, warning-free support conclusions from a full (`check_cve: true`) run also seed the lifecycle cache so subsequent `check_cve: false` queries hit cache without calling a model.

### Goal 4: Separate Cache Retention Policies

| Data | Namespace | TTL | Refresh Triggers |
| --- | --- | --- | --- |
| Support lifecycle | `version-review:support` | **No fixed expiry** (`default_ttl: null`) | Current date passes all recorded cutoff dates (`eol_date` and `eos_date`, when `supported` / `conditional`; stays fresh if either date has not passed); cache row deleted; or local reference updated |
| Advisory / CVE | `version-review:cve` | **24 hours** (`86400` s) | Exceeds manifest TTL declared in `provider.schema.json` |

Because lifecycle entries have no fixed TTL, active (`supported` / `conditional`) answers with neither `eol_date` nor `eos_date` are **not** stored in the lifecycle cache.

## 3. Grounding and Evidence Rules

1. **Optional live web search**: Model calls run through Core's `run_grounded_text(..., require_web_search=False)`, which uses vendor-native web search automatically when the bound model supports it and falls back cleanly to standard text completion without error when native web search is unavailable or not invoked.
2. **Incomplete results are not cached**: `unknown` answers without sources, `retry_needed` results, or entries with source validation `warnings` are returned once as `uncached`.
3. **Provenance tracking**: `support_provenance` distinguishes curated local vendor records (`vendor_reference`, returned with `cache: "reference"` without model calls) from model-gathered results (`model_unverified`).

## 4. Package Layout

```text
providers/ops-advisory/
├── provider.schema.json   # extension_only; cache namespaces, API, and permission version-review.run
├── runtime-api.json       # POST version-reviews (600 s timeout)
├── api/handlers.py        # HTTP entrypoint
├── skills/version-review/ # Chat entrypoint: ops_advisory_version_review
└── src/ops_advisory/
    ├── service.py         # Shared validation, authorization, and pipeline invocation
    ├── pipeline.py        # Normalize -> deduplicate -> lookup -> lease -> single call -> validate -> store
    ├── ports.py           # Domain protocol
    ├── catalog.py         # Canonical OS/software identity normalization and cache keys
    └── domains/version_review/
```

Required Core Host API 1.1 services: `host.cache` (shared DB cache), `run_grounded_text` (single-turn model call with optional native web search), and `provider_context` injection for provider-owned Skills.

## 5. Extending with Additional Domains

To add another advisory domain (for example compatibility checks):

1. Implement the `Domain` protocol under `src/ops_advisory/domains/`;
2. Declare its cache namespace(s) in `provider.schema.json`;
3. Add an entrypoint in `service.py`, a route in `runtime-api.json`, and a thin Skill under `skills/`.

Caching, leases, batched execution, and response framing are handled uniformly by `pipeline.py`.

## 6. Deployment Notes

The shared `extension_cache_entries` table is created by Core migration `016`. In HA MySQL deployments, run `alembic upgrade head` once from the deployment initializer before starting new nodes. Namespace TTLs are declared in `provider.schema.json` under `extensions.cache.namespaces` and take effect on restart.
