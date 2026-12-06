以下是当前审核任务的原始要求及上下文。按其中要求继续；已有项目/规则/页文本仍有效。

<ORIGINAL_TASK>
{{BASE_PROMPT}}
</ORIGINAL_TASK>

---

# 仅针对你请求返回的证据
以下为本地按请求精确读取的原文或显式错误，含来源定位和内容哈希。它们是新增证据，不代表已作任何业务判断。
<REQUESTED_EVIDENCE>
{{EVIDENCE}}
</REQUESTED_EVIDENCE>

## 当前阶段证据定位范围

{{EXPOSURE_MAP}}

依据全部已有上下文和新增证据继续完成原审核。仍需证据时仅输出严格JSON对象：`{"evidence_requests":[...],"reason":"具体待核实问题"}`。search格式为`{"reference_id":"M02","operation":"search","terms":["词1","词2"]}`（OR）；read可用`line_start`/`line_end`或`page_start`/`page_end`，不提供范围表示完整来源。不设请求范围上限。完成时直接输出原任务要求的完整Markdown。不得省略仍未核实的项目、规则或候选，须具体说明待复核事实与原因。
