# 结构化裁决快速输出协议（优先使用，大幅缩短耗时且零抄写错误）

若无需补充证据（如需补取证据仍先返回 `evidence_requests` JSON），**请勿手写整篇万字 Markdown 报告和 46 行表格**——直接输出**唯一一个** `summary_decision` JSON 代码块即可，下游确定性渲染器将自动按完整模板生成正文、A/B/C 统计、原文上下文卡片与 `summary_provenance`：

```summary_decision
{
  "schema_version": 1,
  "report_no": "报告编号",
  "overall_verdict": "不通过 | 通过 | 待复核",
  "executive_summary": "一句话核心结论",
  "candidate_dispositions": [
    {
      "candidate_id": "原候选ID（如 F-001-001）",
      "final_id": "最终ID（如 F-R09-0001）",
      "rule_id": "R09",
      "disposition": "confirmed | review | withdrawn",
      "severity": "A | B | C",
      "merged_into": null,
      "summary": "简明问题摘要",
      "comparison_basis": "对照依据（含具体页码/标准库/台账行号）",
      "rationale": "裁决理由",
      "impact": "影响说明",
      "remediation": "整改建议",
      "evidence_ids": ["从 SUMMARY_PROVENANCE_CATALOG 选取的 EV-xxxx"]
    }
  ],
  "new_global_findings": [],
  "rule_verdicts": [
    {
      "rule_id": "每条启用规则各占一项，不得遗漏",
      "outcome": "PASS | FAIL | REVIEW | NA",
      "reason": "简明依据或待复核原因",
      "evidence_ids": ["EV-xxxx"],
      "resolved_scopes": []
    }
  ]
}
```

要求：
1. `candidate_dispositions` 必须覆盖 `<ACCEPTED_PROJECT_FINDING_INDEX>` 中的全部候选 ID；
2. `rule_verdicts` 必须覆盖全部已启用规则，每一条给出准确 `outcome` 与依据；
3. `evidence_ids` 仅使用目录中真实存在的 `EV-xxxx`（若上游候选已绑定有效证据，渲染器会自动无损合并继承）；
4. 只输出这一个 ` ```summary_decision ` 代码块，不要重复输出 Markdown 报告正文。
