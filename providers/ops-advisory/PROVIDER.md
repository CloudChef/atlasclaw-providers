---
provider_type: ops-advisory
display_name: Ops Advisory
version: "1.0.0"

keywords:
  - lifecycle
  - end of life
  - eol
  - support
  - cve
  - vulnerability
  - advisory
  - 生命周期
  - 停服
  - 支持周期
  - 漏洞
  - 安全公告

capabilities:
  - Check whether exact operating system and software versions are in vendor support and until when
  - Find published High/Critical advisories (CVE, vendor security notices) overlapping a product release
  - Serve third-party systems through a synchronous JSON API with a cluster-shared cache; cache hits make no model calls

use_when:
  - User or system asks whether an OS or software version is still supported, or when support ends
  - User asks whether a product version has High/Critical CVEs or vendor security advisories
  - An inventory of OS and software versions needs lifecycle or vulnerability review

avoid_when:
  - User wants installed-package inventory or patch state of a specific machine
  - User wants SmartCMP security policy violations (use the SmartCMP security-compliance skill)
---

# Ops Advisory Provider

Ops Advisory reviews public technology facts about product releases. It has no
external system instance: it is an extension-only provider with an implicit
`default` instance.

## Capabilities

| Capability | Skill | HTTP API |
|---|---|---|
| OS and software version support lifecycle and High/Critical advisories | `version-review` | `POST /api/providers/ops-advisory/default/version-reviews` |

Each capability is a domain under `src/ops_advisory/domains/` and runs through
the shared review pipeline in `src/ops_advisory/pipeline.py`:

1. normalize identities and de-duplicate them;
2. read the AtlasClaw database-backed cache shared by all nodes;
3. for misses only, take a cluster-wide refresh lease and ask the bound model once
   (using native live web search when supported, or falling back cleanly to normal
   model completion when unavailable);
4. validate, store, and return results in input order.

Cache hits and `cache_only` requests never call a model.

## Inputs Are Public Identities

Pass only public product names, versions, distributions, editions, channels and
vendor support plan names. Host names, customer names, credentials and
subscription numbers are not part of a product identity.
