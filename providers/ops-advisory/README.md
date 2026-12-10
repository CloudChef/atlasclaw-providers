# Ops Advisory Provider

Ops Advisory reviews public facts about OS and software releases for AtlasClaw.
It is an extension-only provider (implicit `default` instance, no configuration).

| Capability | Chat tool | HTTP API |
|---|---|---|
| Version support lifecycle and High/Critical advisories | `ops_advisory_version_review` | `POST /api/providers/ops-advisory/default/version-reviews` |

Design goals, cache policy and architecture: [skills/version-review/DESIGN.md](skills/version-review/DESIGN.md).

## Requirements

- AtlasClaw Host API 1.1: `host.cache`, `run_grounded_text`, and `provider_context` for provider Skill tools.
- Core database migration `016` (creates `extension_cache_entries`).
- A bound model (native web search such as OpenRouter web search, DeepSeek web search, or Pydantic AI `WebSearch` is used automatically when supported; models without web search fall back to standard completion without error).
- Non-admin callers need the provider operation `version-review.run` on `ops-advisory/default`.

## HTTP example

```http
POST /api/providers/ops-advisory/default/version-reviews
Authorization: Bearer <AtlasClaw access token>
Content-Type: application/json

{
  "check_cve": false,
  "items": [
    "Ubuntu 22.04",
    {"kind": "software", "product": "OpenSSL", "version": "3.0.2-0ubuntu1.15", "platform": "Ubuntu 22.04"},
    {"product": "Redhat", "version": "9.8", "support_plan": "Premium"}
  ]
}
```

Response fields: `ttl_seconds`, `results[]` (`item`, `cache`, `checked_at`, `expires_at`, `report`),
`needs_analysis[]`, `analysis_attempts`, `errors[]`. Send `"cache_only": true` to guarantee no model call.

## Tests

```sh
cd atlasclaw-providers/providers/ops-advisory
PYTHONPATH=../../../atlasclaw ../../../atlasclaw/.venv/bin/pytest tests -q
```
