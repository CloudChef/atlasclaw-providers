---
name: document-desensitize
description: "对 PDF、Word、Excel、文本及图片执行纯本地脱敏（字段/正则物理擦除、签名与元数据清理、离线 OCR 图片文字打码、人工框选涂黑与疑似敏感残留扫描）。既可独立用于任意文档脱敏，也可作为内置或外置技能供 audit-report 审核流程调用。Use when the user asks to desensitize, redact, mask, or anonymize a document, report, spreadsheet, or image before sharing or sending to an LLM (包括 文档脱敏、报告脱敏、图片打码、表格脱敏、敏感信息隐藏)."
category: "utility"
version: "1.0.0"
author: "atlasclaw-providers"
execution: "standard"

triggers:
  - 文档脱敏
  - 报告脱敏
  - 文件脱敏
  - 敏感信息脱敏
  - 图片脱敏
  - 表格脱敏
  - PDF脱敏
  - Word脱敏
  - desensitize document
  - redact report

use_when:
  - 用户要求在发送给外部大模型或外发共享前对 PDF、DOCX、XLSX、TXT/MD/JSON/XML 或图片进行本地脱敏
  - audit-report 流程在送审主报告、预处理共享标准库或处理补充附件时调用本地脱敏
  - 用户要求追加自定义敏感词、手动框选涂黑或扫描文件内疑似残留敏感信息

avoid_when:
  - 用户仅需阅读、翻译、总结或格式转换文档且未要求脱敏

examples:
  - "帮我把这份检测报告按实验室规范脱敏：D:/reports/sample.pdf"
  - "把这个 Excel 委托单里的客户名称、电话和联系人全部脱敏"
  - "对这几张试验照片里的客户简称和手机号做本地打码"

related:
  - audit-report
---

# Document Desensitize Skill (`document-desensitize`)

本地零出网文档与视觉脱敏技能，统一维护于 `providers/audit-report/skills/document-desensitize/`；既供 `audit-report` 审核流程直接调用，也可由 Agent 或 CLI 独立调用。

## 支持能力

1. **8 大类强制脱敏**（详见 `references/desensitization-policy.json`）：
   - 企业与机构名称（委托方、生产方、试验/检测单位及关联公司名称）、供应链与供应商、联系方式与详细地址（含委托方地址、试验/实验室/中心地址、检测地点及 11 位手机号/座机/传真/邮箱正则）、主机厂与保密车型/项目（含整车项目/车型代号）、样品保密名称与规格、个人身份与手写签名、图片与视觉敏感元素、文档隐藏元数据与批注。
2. **多 Profile 策略**：
   - `lab-audit-report`：检测报告审核专用，严格保留 5 类技术白名单（报告/样品/零件/设备编号、检测标准、校准与日期链、实测数值、印章与照片主体），并在擦除签名时提取零个人信息的 `signature_presence` 存在性事实。
   - `general-document`：通用文档脱敏，不豁免实验室专用字段。
3. **全格式覆盖**：
   - PDF / DOCX（物理擦除底层文字与像素、清空 `/Figure /Alt` 路径与文档属性、支持自定义敏感词与人工框选涂黑）
   - XLSX / XLSM / XLS（敏感表头列、表单键值单元格、局部正则与嵌图脱敏）
   - TXT / MD / JSON / XML / CSV（键值标签、正则与自定义词脱敏）
   - PNG / JPG / WEBP / BMP / TIF（L1 元数据清空 + L2 离线 PP-OCRv4 ONNX 图片文字定位打码 + L3 可撤销/手画涂黑框）
4. **疑似敏感残留扫描**：脱敏后自动扫描潜在漏网手机号、邮箱、公司后缀、自定义词与未清空敏感字段。

## CLI 用法

```bash
# 单文件脱敏（检测报告规范）
python scripts/desensitize_bundle.py input.pdf --out ./desensitized_out --profile lab-audit-report

# 追加自定义敏感词并开启离线 OCR 图片脱敏
python scripts/desensitize_bundle.py input.pdf --out ./desensitized_out \
  --profile lab-audit-report --custom-terms "某某汽车,内部项目X" --ocr

# Excel / 文本 / 图片单文件脱敏
python scripts/desensitize_bundle.py attachment.xlsx --out ./desensitized_out --profile lab-audit-report
python scripts/desensitize_bundle.py photo.png --out ./desensitized_out --ocr
```
