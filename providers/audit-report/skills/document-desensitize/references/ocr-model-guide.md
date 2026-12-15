# 离线 OCR 视觉脱敏模型说明（PP-OCRv4 Mobile ONNX）

`desensitize_visual.py` 使用 **纯 `onnxruntime + numpy + Pillow`** 推理离线中文 OCR（**零 OpenCV / `cv2` 依赖**，无需 GPU），直接兼容 `12.153`（Python 3.11）与 `12.233`（Python 3.14 Windows 离线包）现有环境。

## 所需离线模型文件（约 15 MB）

将以下 3 个文件放置于任意以下目录之一（按查找优先级）：

1. 环境变量 `ATLASCLAW_OCR_MODEL_DIR` 指定的目录
2. 当前技能内置目录 `<document-desensitize>/models/`
3. 宿主共享模型目录：
   - Linux: `/opt/atlasclaw/models/ocr/`
   - Windows: `C:\Users\Administrator\Desktop\atlasclaw\atlasclaw\atlasclaw\models\ocr\`

必需文件名：
- `ch_PP-OCRv4_det_infer.onnx`（文本检测模型，~4.5 MB）
- `ch_PP-OCRv4_rec_infer.onnx`（中英文识别模型，~10.5 MB）
- `ppocr_keys_v1.txt`（PP-OCR 字符字典，每行 1 个字符）

## 降级行为

当上述模型文件缺失时，`desensitize_visual.py` **不会静默伪造通过**，而是明确返回：
- `ocr_status: "models_unavailable"`
- L1（EXIF/元数据清理、页眉页脚图移除）与 L3（人工画框涂黑）依然正常工作
- 确认工作台提示用户“离线 OCR 模型未就绪，图片需人工目视核验并使用框选涂黑/排除兜底”。
