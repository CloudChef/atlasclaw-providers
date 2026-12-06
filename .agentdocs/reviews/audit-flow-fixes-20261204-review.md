# Audit flow follow-up implementation review

Scope: the four reproduced gaps in `audit-flow-conformance-followup-20261204.md`.
Baseline: `C:/Projects/atlas/outputs/audit-flow-fixes-20261204/before.zip`.
Existing unrelated changes are preserved. Production core and model configuration are excluded.

## Acceptance criteria

1. Summary decisions reference either individually validated upstream citations or source ranges actually returned to the summary. Unknown, unrelated, stale, malformed or unread citations cannot create a confirmed finding or a PASS.
2. A project-local failure does not cancel independent siblings. Failed scope remains explicit. An independently supported finding remains usable even when another project under the same rule fails.
3. Model-declared comparison relationships stay intact, while unrelated objects sharing a rule can use separate groups. Every fact/rule pair and unassigned-page/rule pair is accounted for.
4. Coverage distinguishes planned work, submitted requests, returned responses and accepted contracts; failures and cancellation retain coverage artifacts.
5. A summary that claims to complete failed project work must map that claim to newly retrieved evidence for that exact scope. Reading an unrelated material cannot repair missing scope.
6. Reports remain publishable with explicit unresolved reasons; internal provenance blocks are not shown in Word/HTML or local regeneration.

## Root review corrections requested

- Pass full selected comparison scope definitions/reasons to group review, not just opaque scope IDs.
- Limit group project/rule inputs to the declared comparison and page work.
- Use persisted group stage identity instead of concurrent completion/list order when inheriting citations.
- Preserve individually valid citations from partially invalid stages.
- Allow REVIEW/NA to state specific reasons without inventing evidence; require real evidence for confirmed results.
- Permit actual scoped source retrieval to resolve an upstream pending result instead of permanently freezing it.
- Reject malformed `evidence_ids` without crashing report publication.
- Identify real rule IDs in the standard six-column coverage table instead of treating its description column as an ID.
- Check finding-detail source claims as well as summary table claims.
- Match explicit project IDs without prefix collisions (`A` versus `A:B`); include evidence continuations.
- Derive returned state from actual responses, not final validation state.
- Require all related group work to succeed before reporting page-level cross validation complete.
- Preserve material scopes for cancellation before a project task starts.
- Present safe, readable execution-failure reasons while retaining internal error details separately.
- Remove duplicated helper definitions and ensure legacy fixtures exercise the new contract rather than bypass it.

## Verification record

Local regression: 975 passed, 2 explicitly deselected baseline failures in 168.84 seconds. The excluded cache-version and classification-version assertions failed before this delta and remain unchanged.
Changed Python files passed AST/duplicate-definition checks. Removed unused test-only decision-rewrite helpers. Coverage benchmark: 500 pages, 25 projects, 132 requests, 32 groups built in 0.0097 seconds; this measures local bookkeeping only.
Frozen runtime delta: 12 provider files; manifest SHA256 b1a2839be2e21fa4a4751f746944e41e5fa39b68ad1383be8b0b0c3334887afc. Stage and production before hashes matched the pre-turn baseline. Isolated stage patched and healthy on 127.0.0.1:8001.
This was the V1 checkpoint. Final actual-run inspection and production deployment are recorded below.


## Real-run follow-up corrections

The first two v1 runs completed through AtlasClaw and all export routes returned HTTP 200. They are retained under `C:/Projects/atlas/outputs/audit-flow-fixes-20261204/validation`.
- Color sample: 03eeecba39564b0ba27563a3499d680a / d273293c5f37484a95a4205b606208ea. Summary source contract corrected on its second response; two confirmed findings (R19, R43), explicit unresolved photo-condition and original-pagination questions. No business conclusion was set by the verification harness.
- VOC sample: 1e4f08aa9762437b9d153c0a54447187 / 20ee017d421249d388ab7116b57260aa. Summary format correction consumed the old single retry before source corrections could be requested; the correct R11 date finding was demoted by unlinked M05 source mention. This is NOT accepted as final validation.

Follow-up fixes before production:
1. Known sources mentioned in REVIEW/NA explanations do not require invented citation IDs; unknown sources and positive claims remain strict.
2. Inherit validated used-material citations (including their unaffected rule links), not just rule/fact citations.
3. Format and provenance corrections have independent opportunities; repeated same-kind failure retains safe publication behavior.
4. Explicitly tell the group planner how to derive exact project IDs, including empty IDs for page-only groups.
5. Remove stale screenshot-availability wording only when actual verified captures supersede it; preserve genuine remaining limitations and business reasons.
6. Publication/regeneration must use the final selected summary response, never resurrect the rejected first response.

All six follow-up fixes are implemented and reviewed. Final combined regression: 989 passed, 2 known baseline failures deselected, in 178.71 seconds. Changed runtime Python files pass AST and duplicate-definition checks; `git diff --check` passes.

V2 freezes 13 provider files. Stage manifest SHA256: f84f23c25549af07c016e76f3205db920210507482078424f86f87d97e460990. Production manifest SHA256: ec65c42c4c47c779f30fde1a4df6b090e6948ae3829f726c0c167844b22bb1a4. Remote before hashes match their expected baselines. V2 isolated stage is healthy; production remains unchanged.

Color report regeneration completed through the official API, new attempt 1c9790bbcf3d4a4cbd2710f9b0f22120. No new model usage rows; export routes HTTP 200. Root inspected the 14-page Word rendering, confirmed red screenshots for R19 and R43, separate unresolved section, and no internal provenance blocks in Word/HTML. All 46 authorized rule IDs remain represented. The report identifies color difference 0.25 versus approximately 0.05 and the calibration-date mismatch. Photo temperature remains explicitly unresolved because the image alone does not establish the test phase. Source Word and previous run artifacts remain unchanged by QA rendering.

Fresh VOC attempt dbda605c7f1140a98032d8627376358e ran through the official API against the same input hash, 46 authorized rules and 3 materials. Its final acceptance and deployment results follow.

## Final acceptance and deployment

The fresh VOC audit completed at 2026-12-04 05:10:55 UTC, about 17 minutes 22 seconds after its audit-start marker. The summary exercised both independent corrections: conflicting dispositions were corrected first, then a wrong-rule evidence reference; the third response (`audit-main-retry-02-raw.md`) passed provenance validation and was used for publication. R11 remained a confirmed A-level finding: production date 2026-10-01 to completion date 2026-10-18 is 17 days, exceeding the selected rule's 15-day condition. Its page-7 date screenshot has the expected red annotation. Root inspected the 21-page Word rendering, all confirmed findings' screenshots, rule coverage and the absence of internal provenance fences.

This audit is not a fully completed visual audit. Visual group 1 (pages 1-8) failed inside the Core visual bridge before the provider's format validation; group 2 completed. Persisted records contain only `ProviderHttpRuntimeError`, not its code/message/finish reason, so the exact cause cannot be attributed to the upstream API. The report explicitly retains the affected visual checks for review while preserving independently confirmed text findings. No retry or configuration change was made to conceal this limitation.

Final one-line publication cleanup also removes the observed stale phrase `未随本阶段提供图像截图` only for verified captures. 27 focused publication/delivery tests passed after the 989-test full regression. A report-only regeneration completed in about 14 seconds without any new model usage: audit snapshot dbda605c7f1140a98032d8627376358e, publication directory 694936e34d8a46a29d96ae0ccdb465a2. Business-result checksum was unchanged; all export routes returned HTTP 200; previous local run copies were preserved. The final Word rendering preserves the R11 conclusion and red evidence, and removes the stale wording for all three confirmed findings.

Production activation succeeded on 2026-12-04 with 13 provider files, manifest SHA256 8fd545b5e6cc81af5e94222aa1dd990aaca46e1d8e613c7c33b4608d5740b8b6. Backup: `/opt/atlasclaw-backups/audit-evidence-8fd545b5e6cc-20261204T053831Z`. Zero active production audits before restart; health HTTP 200. Post-deployment source hashes match all 13 entries. UI assets, document list, standards list and an existing report's results/HTML preview/Word download all return HTTP 200. Protected core/config hashes and model configuration fingerprint remain unchanged.

The four reviewed conformance defects are closed. Multi-project failure/cancellation paths are covered by deterministic tests; both real fixtures contain one detected test project. No overall speed improvement or many-project throughput claim is made. Remaining visual-request diagnostic uncertainty is documented above, rather than counted as a successful complete audit. No Git commit/push was performed in this turn.
