# 结构化增量裁决快速输出协议（极速模式，禁止重复抄写上游已验证正文）

若无需补充证据（如需补取证据仍先返回 `evidence_requests` JSON），**请勿手写整篇 Markdown 报告，也不要重复抄写上游已确认候选的摘要、对照依据、原文上下文、影响或整改建议**——直接输出**唯一一个**极简 `summary_decision` JSON 代码块即可，下游本地渲染器会自动从上游已验证卡片无损继承完整正文、坐标、截图锚点及 `summary_provenance`：

```summary_decision
{
  "schema_version": 1,
  "report_no": "报告编号",
  "overall_verdict": "不通过 | 通过 | 待复核",
  "executive_summary": "一句话核心结论",
  "candidate_dispositions": [
    {"candidate_id": "F-001-001", "disposition": "confirmed"},
    {"candidate_id": "F-002-001", "disposition": "withdrawn", "merged_into": "F-001-001", "rationale": "与 F-001-001 属同一事实重复"},
    {"candidate_id": "F-003-001", "disposition": "review", "rationale": "一句简明待复核原因"}
  ],
  "new_global_findings": [],
  "rule_verdicts": [
    {
      "rule_id": "仅需输出有候选问题、有分歧、待复核或需推翻本地预汇总的规则",
      "outcome": "PASS | FAIL | REVIEW | NA",
      "reason": "简明裁决依据",
      "evidence_ids": ["EV-xxxx"],
      "resolved_scopes": []
    }
  ]
}
```

极简增量输出要求：
1. **`candidate_dispositions` 必须列出 `<ACCEPTED_PROJECT_FINDING_INDEX>` 中全部候选 ID**：
   - 上游表述已准确、直接确认成立的候选：**只需写 `{"candidate_id": "F-xxx", "disposition": "confirmed"}`**（仅在需要修正 `rule_id`/`severity` 或改写摘要时才附加对应字段；**切勿**重复抄写 `summary`/`comparison_basis`/`rationale`/`impact`/`remediation`/`evidence_ids`，本地渲染器会自动从上游卡片与证据目录无损继承）；
   - 语义重复合并项：写 `candidate_id`、`disposition: "withdrawn"`、`merged_into`（保留项的 `candidate_id`）及一句 `rationale`；
   - 误报撤回或改判待复核项：写 `candidate_id`、`disposition` 及一句 `rationale`。
2. **`rule_verdicts` 增量输出**：
   - 若上下文已提供「已由本地预汇总的无争议规则」，这些无争议的通过/不适用规则**无需在 `rule_verdicts` 中重复输出**（渲染器会自动采用其本地汇总结论；仅当你发现跨项目新问题需要推翻某条预汇总规则时才输出覆盖项）；
   - 其余存在候选问题、待复核、跨项目分歧或未预汇总的规则，必须全部在 `rule_verdicts` 中给出准确 `outcome` 与简明 `reason`（`evidence_ids` 仅使用目录中真实存在的 `EV-xxxx`，留空时由本地按规则自动继承已验证证据）。
3. **收口原则**：凡全报告未发现明确违规或冲突的规则（例如照片未拍到可读温湿度/设备面板、照片内实物小标签不可辨认、个别项目未单列实测温湿度或未列日期），直接判 `PASS`（若整份报告均无该类要素则判 `NA`），不要因无害缺省保留 `REVIEW`；事实已明确违规的候选（包括缺要求项、小数位偏离多数基准、空值含空格、疑似笔误、前后照片编号不一致、书写差异、项目日期重合>1天及同设备/试验箱同日或跨天重合）一律直接判 `confirmed` / `FAIL`，不要因缺坐标或缺少排程时段降级为 `review`。
4. 确需新增上游遗漏的跨项目问题时，在 `new_global_findings` 中提供完整字段（`rule_id`/`severity`/`pages`/`summary`/`comparison_basis`/`rationale`/`evidence_ids`）。
5. 只输出这一个 ` ```summary_decision ` 代码块，不要重复输出 Markdown 报告正文。
