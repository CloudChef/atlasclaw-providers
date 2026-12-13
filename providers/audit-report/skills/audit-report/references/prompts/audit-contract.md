# Mandatory audit contract

The final Markdown response must end with exactly one fenced `audit_contract` JSON block. The caller removes that block from the published report and saves it separately. Do not put findings or other prose inside the JSON block.

```audit_contract
{"schema_version":1,"rules":[{"rule_id":"<enabled rule ID>","evidence":[{"reference_id":"<source ID>","line_start":1,"line_end":2}],"reason":"<brief scope or disposition reason>"}],"materials":[{"reference_id":"<catalogue material ID>","status":"used|not_applicable|unavailable","rule_ids":["<enabled rule ID>"],"reason":"<brief disposition reason>","evidence":[{"reference_id":"<source ID>","line_start":1,"line_end":2}]}],"facts":[],"facts_reason":"<why no relevant cross-project fact is added in this response>"}
```

Rules:

- Expected material IDs in `materials`: `{{MATERIAL_IDS}}`. Do not invent unknown IDs. `REPORT` is an evidence source, never a material disposition, so do not list it in `materials` even when citing it under a rule or fact. Every material marked `used` or cited by any `rule` or `fact` **must** appear in `materials` with `"status": "used"`, linked `rule_ids`, and exact exposed `line_start`/`line_end` citations. Unused materials (not retrieved and not cited as evidence in this stage) may be declared as `not_applicable` / `unavailable` or omitted without blocking validation.
- Authorized rule-source material IDs matched to the active rule pack by source identity: `{{RULE_SOURCE_IDS}}`. Their authorized rule JSON is already supplied in the enabled rule definitions. It defines the audit criteria; it is not evidence that a report satisfies them. Unless you actually read/cite additional source content for a specific rule, mark such a material `not_applicable` with a brief explanation that the rule definition was supplied separately and the workbook body was not used as evidence. For example: “规则语义已由任务规则JSON直接提供；本次未读取该资料正文作为证据，该资料无本阶段可引用的暴露行范围。” Do not mark it `used` merely because its rules apply, and do not cite the rule JSON as business evidence. If a rule requires source content beyond the supplied JSON, retrieve only the needed source range and cite the exact exposed range.
- Include every enabled rule ID exactly once in `rules` and no other rule ID. Match the rule result in the Markdown. A “通过” or “不通过” result needs at least one source citation. “不适用” needs a specific reason; cite evidence if it supports the explanation. “待复核” must explain the known limitation; cite evidence when it was actually exposed.
- In `rules[].evidence`, cite report or business-material evidence that supports the outcome, not the rule definition itself. Decide relevance from the rule definitions and source evidence. Use `"used"` **only** when cited material evidence was actually exposed to this stage and link it to the rules that use it; never cite an unexposed range or claim `"used"` without exposed line ranges. Valid `materials[].status` values are `"used"`, `"not_applicable"`, and `"unavailable"` (do not invent other status strings). Use `"not_applicable"` (or omit the unused entry) when a material does not apply or was not needed in this stage (for example, when no equipment code in this project matches the equipment ledger, or when no lookup key exists). Use `"unavailable"` when an observed lookup/read failed, returned no match, or lacked rule-required fields; explain the concrete limitation and cite any exposed response ranges. A material's name or catalogue entry is not source evidence.
- Every evidence citation must use an exact `reference_id`, inclusive physical `line_start` and `line_end` wholly contained in the stage evidence locator map below or in a successful evidence response. Do not infer a source range from a filename, page heading, rule ID, or an unexposed source. Citation coordinates identify lines in the canonical EvidenceStore source.
- For each relevant cross-project fact, emit one item with unique `id`, `rule_ids`, `group_key`, `value`, and `evidence` using those same source locators. Do not calculate or judge the fact in this index. If there are no relevant facts, use `"facts": []` and give `facts_reason`.
- Return the contract only with the final Markdown response, never with an `evidence_requests` response.

## Evidence locator map for this stage

This map lists only canonical source line ranges actually submitted to this stage. Ranges are inclusive. A successful evidence response adds only the exact ranges shown in that response.

{{EXPOSED_EVIDENCE}}
