# 仅修补 JSON 契约块（禁止重写 Markdown 正文）

上一轮审核的 Markdown 正文已经通过全部格式校验。当前仅需修复 `{{FENCE_NAME}}` JSON 代码块中的校验错误。

## 必须修复的错误清单
{{ERRORS}}

## 上一轮原始 `{{FENCE_NAME}}` JSON
```json
{{PREVIOUS_JSON}}
```

## 当前允许引用的合法来源与行号/证据目录
```json
{{EXPOSURE_MAP}}
```

## 输出要求（严格遵守）
1. **只输出唯一一个 ` ```{{FENCE_NAME}} ` 代码块**，不要输出任何 Markdown 报告正文、标题、表格或解释文字；
2. 仅修正上述错误清单指出的字段，保持其余有效规则/材料声明与真实引用不变；
3. 严禁伪造目录之外的行号或 `evidence_id`；
4. 若某材料本阶段未实际检索且未被任何规则或事实引用，可改为 `"status": "not_applicable"` 或直接从 `materials` 中省略，切勿填写非合法状态或伪造行号。
