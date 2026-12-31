---
name: audit-report
description: "审核第三方检测/试验/检验报告（PDF 或 Word），仅按本次授权并选中的规则逐项审核，输出带页码证据和规则等级的报告。Use when the user asks to audit, review, or check a test/inspection report in PDF or Word, including 审核报告、报告复核、报告合规审核、看看这份报告有没有问题、按规则审这份报告、同批报告批量审核. Do NOT use for creating, editing, or converting reports."
category: "utility"
version: "2.0.0"
author: "atlasclaw-providers"
execution: "standard"

triggers:
  - 审核报告
  - 报告审核
  - 报告复核
  - 检测报告审核
  - 试验报告审核
  - 报告合规审核
  - 看看这份报告有没有问题
  - 按规则审这份PDF
  - 按规则审这份Word

use_when:
  - 用户提供 PDF/Word 检测报告，要求审核、复核、挑错或合规检查
  - 用户要求按本次授权并选中的规则审核，或按用户提供的规则包审核
  - 用户要求按其有权访问并在本次选择的审核规则检查报告

avoid_when:
  - 用户要生成、编辑、转换或美化报告（使用 docx / pdf 技能）
  - 用户只想提取、翻译或总结报告内容（使用 pdf / text / summarize 技能）
  - 文件不是检测/试验/检验类报告

examples:
  - "审核这份检测报告：D:/reports/R2026001.pdf"
  - "把这两份 Word 报告按规则审一下，重点看编号和日期"
  - "同批 10 份报告帮我检查主编号前后缀是否统一"

related:
  - document-desensitize
  - pdf
  - docx
---

# 检测报告合规审核

## 用途

对第三方检测/试验/检验报告做**只读**审核：由 LLM 仅按本次管理员授权、角色允许且本次实际选择的规则逐项作出业务判断，给出页码级证据、规则等级、整改建议和总评。Provider 必须使用当前审核任务冻结的规则快照；不得读取仓库规则补齐授权快照，也不得默认启用历史内置规则集。适用于单份报告和明确要求的批量审核。

Provider 的目录、项目和汇总请求通过 Core 当前配置的文本模型桥接执行。系统提示和文本证据边界从 references 读取。此 Provider 内部流程不经 Agent Host 能力选择器，也不读取模型密钥；独立的工具型 Agent Host 流程及用户启用的技能权限保持原有行为。

规则来源以本次授权快照中的 `rules/config.json` 和所选规则包为准。Provider 使用 `references/dynamic-report-template.md` 输出报告，提取脚本见 `scripts/extract_report.py`。

## 提示词与报告模板

- `references/prompts/*.md`：目录识别、逐项目审核、全局汇总及格式重试的固定提示词。使用 `{{NAME}}` 占位符填充运行数据；文档原文只作为数据插入，不再解释为模板。
- `references/dynamic-report-template.md`：Provider 按当前授权规则快照生成的报告合同。
- `references/report/*.html`、`report.css`、`pdf.css`：人读版 HTML 结构、每个检查点的表格、证据截图和 PDF 打印样式。展示模板使用 `$name` 占位符，动态文字由 Python 转义后填入。

调整提示词内容或报告版式时修改对应模板文件；Python 仅负责加载模板、准备数据、生成截图和执行转换。缺少模板或占位符不匹配应明确报错，不使用代码中的备用提示词。

## 规则目录与规则包

Provider 运行必须显式传入本次审核冻结规则快照目录 `--rules-dir <snapshot>`，并只读取其中 config 声明的规则包。不得将 Provider 工作区的 `rules/builtin/` 或其他默认规则作为缺失快照的补充；配置或选中规则包缺失、为空或损坏时应拒绝审核。普通上传的检测标准、设备台账及其他资料是审核证据，不能代替规则选择：

```text
snapshot/
|-- config.json                 # 本次授权规则快照；authorized_documents 模式 builtin 为 null
`-- selected/pack.json          # 本次实际选中的规则及来源信息
```

管理员授权、用户角色和本次选择决定可用规则。仅将本次选中的规则文档编译进当前任务快照；普通审核资料不会自动成为规则。快照缺失或无有效规则时拒绝 Provider 审核。独立 CLI 的历史规则维护说明见 `references/legacy-rule-guide.md`。

## 视觉审核链路

文本审核与视觉审核均使用本机生成的脱敏准备 PDF（DOCX 先在本机脱敏并转为 PDF，再由该脱敏 PDF 提供文本提取与视觉页图）。未脱敏原件保留在本机，不会发送给文本或视觉模型；文字审核只接收脱敏提取文本和解析资料，视觉审核只接收脱敏准备 PDF 的页面图像。

每个文本和页面视觉请求都带有原始格式、PDF 转换渲染器及页码来源信息；DOCX 只传递自动段落编号/页码字段的存在标记，不提取未脱敏段落内容。源 PDF 的 `pagination_matches_source` 只表示脱敏前后物理页数一致，不代表已逐页验证内容映射或印刷页码；DOCX 的物理页及自动编号/页码字段可能被 LibreOffice 或 Word 转换重新计算，不能当作 Word/WPS 原生分页或编号已验证。目录核查要分别辨认 `## Page N` 物理页、原文印刷页码和章节起始页；后续页续表不代表章节从该页开始。若唯一疑点来自 DOCX 转换后物理页、自动章节编号或页码字段且未核实客户原件，应在对应规则的待复核说明中描述转换不确定，不创建标题断言“原报告目录/章节编号错误”的已确认问题。原文明确手工编号或经 Word/WPS 原生视图核实的其他直接原件证据若独立证明错误，仍可据实报告。

```bash
"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/run_document_audit.py" "<原文件>" \
  --materials <资料...> --out "<工作目录>" --core-config "<core config>" \
  --model-token-id "<文本模型>" --visual-dpi 144 --rules-dir "<本次授权快照>"
```

- 视觉模型按页分组（默认 8 页/组），每页要求输出一个 `### Page N` 小节；
- 若存在嵌入式资料图片，图片转录与报告页面核查并行启动；结果仍按“材料图片转录、报告页面记录”的固定顺序送入文本审核，任一视觉任务失败时保留另一任务的结果；
- 视觉页审核请求并发上限为 16；页分组大小仍为默认 8 页/组。
- Provider 页审核通过 Core 的视觉模型绑定提交页面图像；CLI 默认沿用配置模型，只有显式传入 `--visual-model` 才覆盖；
- 视觉模型只负责观察本次规则要求的可见事实；是否适用以及结论由 LLM 依据当前规则判断；
- 本地可提取哈希、比例等图像事实；这些事实不构成任何规则的单独结论；
- 视觉记录以 `visual-review.md` 作为 `Mxx` 资料进入项目和汇总提示词；引用时必须带页码/区域，无法辨认写“待复核”；
- `--no-visual` 可关闭视觉审核；关闭后视觉规则只能按文本证据判断或“待复核”。

Provider 的视觉模型对本次所选规则逐项判断适用性并观察脱敏准备 PDF 页面图像；不得按规则号预筛选或默认开展固定类别检查。局部哈希、比例和重复候选只作事实线索，业务结论由模型依据所选规则及实际视觉证据作出。

## 依赖与可选技能

**不依赖 `pdf` / `docx` 技能也能完成审核**：本技能自带读取脚本。

| 能力 | 本技能方案 | 运行依赖 |
| --- | --- | --- |
| 本地脱敏 | `desensitize_report.py`（DOCX 用 `python-docx`；PDF 用 PyMuPDF） | AtlasClaw 打包的 Python 运行环境 |
| PDF 文本、表格与来源位置 | PyMuPDF | AtlasClaw 打包的 Python 运行环境 |
| DOCX 文本、表格、图片位置 | Python 标准库 `zipfile` + XML | AtlasClaw 打包的 Python 运行环境 |
| Word 页面渲染 | LibreOffice 或 Microsoft Word（pywin32）将 DOCX 转为 PDF | LibreOffice，或 Windows + Word + pywin32 |
| 视觉审核 | 脱敏准备 PDF 逐页渲染，通过 Provider Skill 绑定调用支持图片的模型 | AtlasClaw Core 视觉模型配置和图片能力 |
| PDF 排版与交付 | PDF 生成工具及可显示中文的 CJK 字体 | AtlasClaw 打包的 PDF 运行工具与字体 |
| 页面截图 | 按已确认问题的位置本地截图，嵌入最终 DOCX 作为证据 | AtlasClaw 打包的 Python 运行环境 |

- Python 包和 PDF 排版工具由 AtlasClaw 运行环境统一提供并随环境构建打包；审核任务中不得临时运行 `pip install`。
- 执行前运行 `selfcheck.py` 检查 Python 依赖，并确认环境已提供当前输入类型需要的转换工具、PDF 排版工具与 CJK 字体。转换或交付发现必需依赖缺失时，应明确报错并停止；不得跳过 Word 转换、静默降级为仅 HTML，或把 HTML 当作完整交付。
- 不依赖 `pdf` / `docx` 技能也能完成审核；LibreOffice、PDF 排版工具和 CJK 字体属于运行环境依赖，不是可选技能。

## AtlasClaw 运行时约定

- 通过 `skill_exec` 执行脚本：默认 cwd 是用户 `work_dir`，命令不经过 shell。
- 统一用 `"${ATLASCLAW_PYTHON}"` 调 Python，用 `"${ATLASCLAW_SKILL_DIR}"` 定位本技能脚本，不要写死 `python` 或相对路径。
- 用户上传的报告和参考资料位于 `uploads/<attachment_id>/<文件名>`（work_dir 相对路径）；中间产物写到 work_dir 下的独立目录。最终审核 Word（DOCX）用 `download_paths` 回传；HTML 用于结果预览。
- 本技能按需启用：只有用户明确要求审核/复核报告时才开始执行；普通文件分析不要自动启动审核流程。
- 首次使用先跑依赖自检：`"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/selfcheck.py"`。

## 核心原则

0. **先脱敏再入模，文本与视觉分阶段处理**：原文件先在本机完成脱敏并生成脱敏准备 PDF，只有脱敏副本进入文本提取、视觉页图渲染与证据截图；不得把未脱敏原件文字或页面图像转交给外部模型；脱敏失败时停止审核。
1. **只读**：不修改、不替换、不"顺手修复"原文件；只输出审核报告。
2. **业务判断全部由 LLM 作出**：规则符合性、标准条款、数值比较/极值、设备匹配、日期关系和总评由 LLM 根据本次文本证据及独立视觉记录判断。文本模型只接收脱敏提取文本与解析资料；视觉模型独立检查脱敏准备 PDF 的页面图像。Python 只做脱敏、完整解析/提取、保留原始单元格/页码来源位置、切分、格式完整性检查、证据截图及 Word/HTML 报告生成；不得计算或判断业务结果。
3. **本次授权规则全跑**：Provider 只应用本次快照中管理员授权、用户角色允许且本次选中的规则。最终覆盖表必须逐项列出快照中的规则。不得从仓库默认目录补规则。
4. **不臆测**：文本或解析资料不能支持结论时说明具体证据限制；业务通过/不通过由 LLM 按对应规则和证据作出，不得把本地缺失查询直接当业务结论。
5. **区分来源限制与原件缺失**：文本审核使用脱敏文本和解析资料；页面图像由独立视觉模型逐页核查，记录以 Mxx 资料提交。视觉记录是观察证据，不是最终结论；引用时必须带页码/区域，无法辨认时标“待复核”。脱敏遮挡、提取缺失不能证明原件缺少签章、照片或字段。
6. **等级锁定**：问题等级严格采用对应规则 JSON 中的 `severity` 原值，不得自行降级或升高。
7. **业务结论由 LLM 核对**：仅当本次规则要求时，LLM依据脱敏文本和视觉观察核对数值、日期、设备、图像或资料。只有证据能确认时作确定结论，歧义时保留证据限制，不用本地代码复算或判定。
8. **完整落盘**：最终交付可编辑审核 Word（DOCX）；保留原始 Markdown、经证据校验的 Markdown、HTML 和截图供追溯及结果预览。每个问题单独成条，列明等级、页码、位置、原文上下文、证据和说明；不得用"等/类似问题"省略。
9. **全文与视觉上下文**：LLM 的项目审核结合完整项目原生文本、前置文本、本项目视觉记录及来源标记。其他获授权材料通过无正文目录按需检索：LLM请求精确范围，本地只返回匹配原文和定位、不作业务判定；完整来源可读且不设任意数量上限。跨页表格须连读；视觉记录未覆盖或无法辨认的页面，不能断言照片/签章/仪表图像内容，也不能臆判未提交页。

## 输入与前置

- 输入：`.pdf`、`.docx`；`.doc` 先用 LibreOffice 转 `.docx`。
- 可选补充材料：同批报告清单、主编号命名规则、设备台账、检测标准正文/目录、方法文件及其他用户提供的参考资料。普通参考资料作为证据逐份交给 LLM，不要求成为规则包。
- 业务核查类别以当前规则 JSON 为准；不得默认开展设备台账、历史日期、照片比较或附件交叉验证。
- 提取产物一律写入 work_dir 下的独立工作目录（如 `<工作目录>/report-audit/<文件名>`），不要污染上传目录；最终审核 DOCX 通过 `download_paths` 回传。

## Provider 授权规则审核入口

Provider 审核必须使用后台生成的授权快照目录并传给 `scripts/run_document_audit.py --rules-dir`。本次选择的文件是否进入某条规则的核查由该规则定义决定；收集到的其他资料不能自动扩大规则范围。最终通过 `download_paths` 返回审核 DOCX；HTML 用于结果预览，脱敏 PDF 和所有过程原稿留在独立工作目录追溯。

主流程先本地脱敏并解析报告文本和本次提交资料。LLM按项目目录审核项目，并提交可定位的事实索引和来源契约；各项目任务并行完成。随后，LLM根据已验证事实、动态规则和未归属页规划跨项目分组，并说明每条规则属于跨项目核查还是项目内核查。程序校验分组是否覆盖全部规则、事实和未归属页，再并发提交各组所需的事实、规则、已提交原文片段和按页筛选的视觉记录；需要时可通过 `evidence_requests` 回读原文。最后以项目结果、分组结果、紧凑覆盖账本和来源目录完成全局汇总，不重复提交完整报告或材料正文。授权快照中的全部规则逐条评估；业务结论仅由 LLM 判断，本地程序不得作业务比较。视觉规则依据独立视觉模型的逐页记录判断；记录未覆盖或无法辨认时标“待复核”，不伪造通过或原件缺失。分组规划或核查失败时，相关项目/规则保留为待复核，其他有效结果继续汇总并发布。原始分项及跨项目 Markdown 在全局汇总后保留供追溯。本地只做脱敏、解析、按来源定位读取、页码和坐标来源标记、目录文本切分、页面渲染、格式检查、按问题位置截图及 PDF 排版。模型与凭据从 AtlasClaw 配置读取，用户无需在对话中提供密钥。

当前 `run_document_audit.py` 为本地 CLI 入口；Provider 后台应复用此入口，不另行实现业务审核逻辑。

## 审核流程

Provider 执行以下脱敏、证据处理和报告交付流程时，规则始终来自必传的授权快照。后续明确标注为历史 CLI 的规则内容不得用于 Provider 判断。

### 第 0 步：本地脱敏（提交 LLM 前）

```bash
"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/selfcheck.py"
"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/desensitize_report.py" "<原文件>" --out "<工作目录>/desensitized/<原文件名>" --report "<工作目录>/desensitize.json"
```

- 只有 `desensitized/` 下的副本可以进入 `extract_report.py`、页面截图和 LLM；原文件保留在本机。
- 脱敏范围仅限五类：单位主体（委托单位、生产单位、零件生产商）；供应商；联系信息（联系人、电话、邮箱、委托单位地址、地址字段）；客户与项目信息（车厂/OEM、车型、项目名称）；样品与零件描述（样品名称、规格、信息、零件名称/DUT）。另须脱敏编制、审核、批准、签名等签署栏内的姓名和手写签名图片。DOCX 对目标值替换为 `N/A` 并移除该签名格内图片；PDF 只遮盖目标文字或对应单元格。签名单元格内的签名图片应完整移除，不能只用黑块覆盖后仍保留可提取的原图。
- 所有编号均保留，包括报告、标准、条款、样品、零件、批次、设备、合同、车型项目及测试计划编号。材料、材料牌号、表面处理、版本、日期、数量、测试阶段、试验标准和试验大纲也保留。签发日期和印章保留。原有技术字段保护、页眉页脚图像移除及 PDF 元数据清理保持不变。
- 不得整行、同行区域或整表遮盖；不得对整页搜索同一值后全部遮盖。目标文字仅在其对应位置处理，不能连带遮住相邻标签、编号或其他技术字段。PDF 原生文字与表格可能受版面/图层影响，脱敏后须确认目标值已去除且技术字段仍保留。
- 检查 `desensitize.json`：确认客户信息已替换、技术字段仍保留；脱敏失败或关键字段被误删时停止，不得提交原文。

### 第 0.5 步：可选的自定义规则包准备

```bash
# 仅当用户明确要求启用自定义规则包时才运行
"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/rules_sync.py" --check
# 编译该自定义规则包的文档
"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/rules_sync.py"
# 校验并显式启用
"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/rules_validate.py"
```

- 用户未要求将某份自定义规则文档作为附加规则包时，跳过本步骤；标准、台账等普通审核资料不属于规则包。
- `--check` 返回非 0 仅表示指定自定义规则包尚未编译或过期；只有该规则包是本次明确要求的审核条件时才需编译。
- 新编译的包状态是 `draft`，不会进入审核；人工确认规则内容和等级后运行 `rules_validate.py <pack.json> --activate` 启用。
- Provider 审核始终要求明确的本次授权规则快照；无已选规则时拒绝开始。独立旧 CLI 工具可继续使用其显式配置的历史规则流程。
- 临时加载某个包（不改 `config.json`）：给 `check_coverage.py` / `verify_findings.py` 加 `--rules rules/packs/<包名>`；显式指定时 `draft` 包也会加载，便于先试跑。

### 第 1 步：建档与提取

```bash
# 不需要 cd 到技能目录：cwd 是 work_dir，脚本用绝对路径变量定位
"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/extract_report.py" "<已脱敏报告 PDF/DOCX>" --out "<工作目录>"
```

读取生成的 `manifest.json`：

- 记录文件哈希、页数、文本层字符数、每页图片数（只记录本地结构元数据，不对图片内容作判断）；
- `has_text_layer=false` 或存在空文本页 → 标记为文本证据限制。Provider 会把脱敏准备 PDF 的页面渲染图交给独立视觉模型核查；文本模型仍只接收脱敏文本和视觉观察记录，不接收页面图像。空文本页可依据有效视觉记录判断；没有有效视觉记录时标“待复核”，不得仅凭空文本判原件缺字段或判通过；
- Word 文件本身没有固定页码：脚本会尝试用 LibreOffice 转 PDF，**页码以用户 Word 实际渲染为准**；引用 Word 内容时优先用"章节/表格名 + 原文"，页码标注"约第 X 页"。
- `manifest.json` 中 `referenced=false` 或列入 `orphaned_parts` 的页眉、页脚、图片不会被 Word 渲染，**不得**作为页码、编号、印章或照片证据。
- DOCX 的 `document.md` 若用 `[图片: 文件名]` 标注图片位置，该标记只说明有图片对象，不代表本次已检查图片内容。
- `lines.md` 仅供内部定位，**不要写入报告**：文档本身没有行号标记，客户无法对照。报告用“页码 + 章节/条款号 + 原文上下文”定位；需要时附证据截图。
- 本机没有 LibreOffice 时，`conversion_note` 会提示；可先用 Microsoft Word 手动"另存为 PDF"，再对 PDF 运行本脚本，以获得实际页码及可提取文本。
- 扫描页或遮挡区域无法从文本确认时，记录具体页码和字段作为证据限制；不得将 OCR/图像推断当作本轮已核实事实。

批量审核时对每个文件分别建档，目录按文件名区分。

### 第 2 步：由 LLM 建立事实清单

将完整脱敏提取文本、物理页码和本次提交资料提供给 LLM。先定位当前规则所需的原文与证据，再按规则判定；跨页文本结合相邻页阅读，不因单页未显示某项内容就断言缺失。若文本过长，按页码分块并保留跨页上下文，全部正式页面仍须覆盖。事实记录仅收集当前规则所需字段及来源页，不把固定类别作为默认审核范围。本地程序只提供原文、页码及文件结构，不生成或判断业务事实。

### 项目目录识别（长文档）

报告不超过 32 个物理页时沿用完整目录识别流程。超过 32 页时，按物理页顺序逐段提交，每段最多 32 页，并附可用的前一页和后一页作为边界上下文。32 页是单次目录请求的分段大小，不是报告总页数上限；所有页仍须完整扫描。每段是否能被所选模型/API处理仍取决于其原生上下文、生成容量和服务超时能力；遇到实际拒绝、截断或超时应停止该目录阶段并保留原始响应，交付标明未完成的 PDF，不得声称目录或审核已完成。除首段外，将上一段已接受的扫描结果原文逐字附入下一段，只作续接线索，不替代本段页面证据，也不预设项目边界。每段只包含该范围全部原生页面文本，不混入无关资料或规则说明。由 LLM 判断项目是否跨段延续；首次出现项目 ID 时提供起点原文锚点，续接时沿用已知 ID。一次结构格式重试必须带上该段上次原始响应，并要求保持全部事实和项目线索。某段失败、页码覆盖/边界无效、同一 ID 的相邻范围有缺口或起点锚点无效时停止目录工作。全部物理页均有效扫描后，才由 LLM 汇总所有段的识别结果并合并为完整项目目录；本地只验证结构、页码覆盖和边界一致性。目录页或全局项目汇总表只作参考，不视为项目正文起始页。

新项目的 `start_quote` 必须逐字出现在模型声明起始页的原生提取文本中；本地只校验这一来源引用，不猜测项目标题或替模型调整范围。引用位置不符时，由 LLM 在保留原稿的重试中纠正。

### 第 3 步：文本证据边界

本步骤说明文本模型的输入：提交脱敏报告原生提取文本、PDF实际页码、解析后的完整资料正文和单元格/行来源标记，不把PDF页面图像、照片像素或旧模型原稿混入文本提示。Provider 另由独立视觉模型核查脱敏准备 PDF 的页面图像，并把带页码的视觉观察记录提供给文本审核。使用 `references/dynamic-audit-text-evidence.md`：

- 全部授权规则仍须逐项评估。规则需要视觉证据时，依据独立视觉模型的逐页记录判断；记录未提交或无法辨认时，覆盖表列“待复核”并写明限制。不得声称看过未提供或未观察的图像，也不得因视觉记录未覆盖就判原报告缺少视觉内容。
- 脱敏遮挡、文本提取缺漏、断行或字符顺序异常不证明原报告确实缺字段。区分“原文未载明”与“本轮证据无法核实”。
- 当授权规则要求核对表格或数值时，LLM根据原生文本、表头、行列标记及来源标识判断。若文本无法确证归属或数值，则明确限制，不猜测重排、补数或宣称通过。
- 规则适用性、业务结论及总评均由LLM依据本次规则和证据作出；本地不计算或判断业务结果。

### 第 4 步：LLM 逐项目审核

依据长短目录合同识别项目。目录超过32物理页时，保留现有每段最多32页的原生文本分段、相邻页边界上下文及LLM合并流程；32页只限制单次目录请求的分段，不限制报告总页数。所有页均须覆盖，且仍受所选模型/API实际上下文、输出和超时能力约束；视觉核查记录以 Mxx 资料提交。初次项目审核调用 `build_project_prompt`，提交该项目完整脱敏原生文本、项目之前的完整文本、本项目视觉/派生材料及完整已启用规则 JSON/说明；其他授权材料只提交带来源元数据和定位的 catalog。模型可提交 `evidence_requests` 搜索或读取指定 Mxx/REPORT 原文；本地返回完整命中范围与真实定位，不截断、不推断业务结论。不得只提交抽取摘要或旧模型初核。

LLM逐条评估授权快照中的全部规则，按动态项目合同输出核查依据、规则核查和项目问题。每条规则都须在覆盖表中列出结果与证据/限制；仅按规则要求展开具体业务核验。Finding 采用合同规定的标题及字段，问题页、原文和视觉区域须可核实；证据不足时标待复核。不得添加默认业务检查，也不得省略当前规则明确要求的证据。

### 第 5 步：LLM 全局汇总

项目审核后，模型先依据已验证事实、动态规则、项目内规则结果和未归属报告页规划跨项目分组，明确每条规则的核查范围并覆盖全部事实与页面。若存在未归属页，每条启用规则所分配各组的未归属页并集都必须覆盖全部这些页面；页面可分配到多个组，不要求塞入单一请求。此时每条规则都须参加未归属页核查，不得列为仅项目内处置。分组只处理仍需跨项目/独立记录比较及未归属页上的规则核查，不重复已经完成的项目内单项审核。每个分组仅收到相关事实和规则、实际提交的定位原文、对应页的视觉材料及来源目录；模型可通过 `evidence_requests` 按需读取其他原文。程序并发执行各组并分别校验输出和证据契约。某组失败或覆盖不完整时，将受影响规则标为待复核并保留其他组结果。随后调用 `build_summary_prompt`，提交项目 Markdown、分组结果、紧凑覆盖账本和来源 catalog，不重复提交完整报告或材料正文。LLM依据授权规则处置所有候选并核对覆盖；仅在具体冲突/缺口时请求原文。不因视觉记录无法支持判断就把限制改成通过、失败或原件缺失。

若LLM响应仅因输出格式错误而重试，提示必须带上原始响应并只要求格式修复，保留全部事实、资料ID、结论与问题编号。技术失败时停止后续未完成阶段、保留已生成的原始响应和证据，并交付明确标为“待复核/未完成”的 Word（DOCX）报告和 HTML 预览。缺失的结论或覆盖项只能标为待复核，不得伪造通过，也不得把部分结果称为完整审核。

### 第 6 步：生成并交付可编辑审核 Word

最终交付物为 `<工作目录>/audit-report.docx`。LLM 的项目 Markdown 与全局 Markdown 是业务结论原稿；不得用本地脚本生成或改写业务判断。Word 正文、表格和证据图片均可编辑；每个 Finding 单独呈现。若规则要求多侧视觉比较，问题对象和对照对象截图按合同呈现。HTML 是网页结果预览。聊天回复通过 `download_paths` 提供最终 DOCX，必要时另说明 Markdown/HTML 预览的内部位置。

流程：

1. 按 `references/dynamic-report-template.md` 和当前授权规则生成 Markdown 源文件（工作目录）；
2. 为每个问题生成页面局部截图（`capture_evidence.py`），图片放 `<工作目录>/evidence/`，Markdown 用该问题的完整编号作为文件名和引用；
3. 交付前检查当前快照中的每条规则均有覆盖结论，格式完整性检查不能代替 LLM 作出或更改业务判定；
4. 使用 Provider 交付流程复用 `capture_evidence.py` 按模型给出的页码和原文生成截图，由 `render_report.py` 组装自包含 HTML，再生成可编辑 Word。主报告展示候选处置、当前规则覆盖结论及对应证据；不能只把截图放在项目原稿附录。HTML 内嵌截图，Word 保留表格结构、层次和截图。

已完成审核、仅需修复排版或补齐截图时，直接对已有完整 Markdown 和同一脱敏 PDF 重跑 `audit_delivery.py`，不重新调用 LLM，不改写原始业务判断。模型未收到页面图片只表示其未作视觉审核，不影响本地脚本在审核完成后截图；模型阶段的截图说明属于原始记录，最终截图以本地交付结果为准。交付检查必须确认每个主报告问题表格旁实际显示对应截图，不能只统计 PDF 的图片总数。

客户报告固定为三个主章节：“1. 审核结论”“2. 已确认问题”（含问题总览与问题详情）“3. 检查详情”。所有启用规则的结果、关联问题编号（找到已确认问题时标明，无则填“无”）与检查说明保留在检查详情表中，证据不足/待复核规则详细说明未决原因，不适用理由并入相应规则行；不再单设待复核检查、结构性缺失、补充观察及材料/核查记录章节。明确规则绑定的真实缺失及其他额外原因可以补充到对应规则行，保留已有理由并仅去重等价内容；不适用理由仅在规则行理由为空或占位时补充。不得重判规则或把待复核改成通过/不通过。候选处置和证据来源字段作为内部机器数据保留，正常执行记录不面向客户输出。实际规则与业务含义只能来自本次授权快照。

完整性要求：

- 同一规则多处违规必须分别列条，不得合并成一条；
- 每个"不通过"覆盖行至少对应一条问题详情；
- 不得只列"主要问题"，不得用"其他类似问题""等"省略；
- 定位口径：报告不写内部行号；用“页码 + 章节/条款号 + 原文上下文（问题前后至少各一句）”定位；表格写“表 N 第 R 行”。只能描述文本证据和本轮实际提供的视觉观察；没有有效视觉记录时不得描述图像内容；确实无法定位时写原因，不得留空。
- 证据截图：优先为每个问题截取页面局部图（PDF 用 `capture_evidence.py`；Word 先转 PDF）；无法截图时，必须把问题前后的原文复制清楚，不能只给一个孤立数字/词。

以下为兼容既有手工工作流的定位工具示例；Provider和完整资料入口已由`audit_prepared()`自动完成结构检查、截图及PDF生成，不额外执行旧核验器改变业务结论：

```bash
# 1) 按问题实际页码与模型提供的原文定位词截取证据
"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/capture_evidence.py" "<已脱敏报告.pdf>" --page "<问题实际页码>" --search "<模型提供的原文定位词>" \
  --out "<工作目录>/evidence/F-000-001.png" --above 80 --below 120 --margin 50

# 2) 校验 Markdown 源
"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/check_coverage.py" "<工作目录>/audit-report.md"

# 3) 核验每条问题的页码/引文/截图/规则等级
"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/verify_findings.py" "<工作目录>/audit-report.md" \
  --source "<工作目录>/<提取目录>" \
  --evidence "<工作目录>/evidence" \
  --out "<工作目录>/verification.md" \
  --json "<工作目录>/verification.json"

# 4) 兼容旧 CLI 的手工示例：按模型定位截图并生成 PDF；这不是 Provider 当前交付路径
"${ATLASCLAW_PYTHON}" "${ATLASCLAW_SKILL_DIR}/scripts/audit_delivery.py" "<工作目录>/audit-report.md" "<已脱敏报告.pdf>" "<工作目录>/audit-report.docx"
```

核验结果处理：

- `FAIL`：页码错误、引文找不到、截图缺失、规则/等级不一致、规则不在已启用规则包内等硬错误，应由模型修正结构或证据定位后重试；不得本地删除业务问题来使校验通过。
- `REVIEW`：部分引文未命中或证据不足；不能当作已核验，也不能因此推断原件缺陷。
- `PASS`：只表示页码、引文、截图、规则、等级在文本层可核对；仍要按 `references/finding-verification.md` 做语义复核（引文存在 ≠ 规则真的被违反）。

校验失败时补齐覆盖行/问题详情/页码位置/上下文；HTML 渲染失败或内容不完整时不要直接交付。

## 独立旧 CLI 规则指南

历史规则表、固定规则业务解释及 CLI 示例已移至 [legacy-rule-guide.md](references/legacy-rule-guide.md)。这些内容只用于独立旧 CLI，不用于 Provider 当前运行。Provider 只依据本次授权规则快照。

## Provider storage configuration

AtlasClaw Core owns the unified provider database (`dbschema.json` /
`context.host.db`) for document, attachment, draft, standard, tag, and role
ACL metadata; legacy `audit.db` / `library.db` SQLite files are read-only
migration sources only. Optional instance settings `reports_dir` and
`standards_dir` accept absolute paths in
`service_providers.audit-report.default` in `/opt/atlasclaw/atlasclaw.json`.
The documented server roots are:

```json
{
  "service_providers": {
    "audit-report": {
      "default": {
        "reports_dir": "/opt/atlasclaw/documents/provider/audit-report/reports",
        "standards_dir": "/opt/atlasclaw/documents/provider/audit-report/standards"
      }
    }
  }
}
```

Configured report artifacts live under `<reports_dir>/<tenant>/<user>/`;
uploaded files, prepared PDFs, and run outputs live in its `documents/`
subdirectory. The shared root keeps shared standards and rule-source documents.
For each audit, the provider copies only authorized, selected rule sources into
an immutable per-run snapshot under that audit's working directory and passes
that snapshot through `--rules-dir`. It never fills a run snapshot from bundled
rules. Blank storage values use the Host Services defaults.

Changing these settings does not move existing files or rewrite stored paths.
Migrate old provider data while the service is stopped before enabling new
roots.

## 参考文件

- `references/audit-rules.md`：历史 CLI 内置规则的可读版本；不用于 Provider 运行。
- `references/dynamic-audit-text-evidence.md`：Provider 当前授权规则的通用文本证据边界。
- `references/audit-text-evidence.md`：历史 CLI 文本证据说明，仅用于独立 CLI 维护。
- `references/dynamic-visual-review.md`：Provider 当前授权规则的视觉核查合同。
- `references/dynamic-report-template.md`：Provider 当前授权规则的报告模板。
- `references/legacy-rule-guide.md`：旧 CLI 历史规则表和业务示例，仅供独立 CLI 维护参考。
- `references/audit-visual-review.md`、`references/report-template.md`：旧 CLI 视觉及报告模板，仅供历史维护参考。
- `rules/README.md`：规则目录、规则文档格式、编译/校验/启用流程。
- `rules/builtin/rules.json`：旧 CLI 内置规则事实源；不得用于补齐 Provider 快照。
- `rules/builtin/source/AI报告审核规则_final.xlsx`：旧 CLI 内置规则原始工作簿。
- `scripts/extract_report.py`：PDF/Word 文本、表格提取；显式图片导出选项是独立本地工具能力，不属于当前模型输入流程。
- `scripts/rules_compile.py`：把规则文档（md/txt/docx/pdf/xlsx）编译成规则包 JSON。
- `scripts/rules_sync.py`：扫描 `rules/_inbox/` 和 `packs/*/source/`，编译缺失/过期的规则包。
- `scripts/rules_validate.py`：校验规则包结构、等级、编号、来源哈希，并可 `--activate` 启用。
- `scripts/import_builtin_rules.py`：把 `AI报告审核规则_final.xlsx` 导入 `rules/builtin/rules.json` 和可读规则文档。
- `scripts/audit_visual.py`：对脱敏准备 PDF 执行逐页/分组视觉核查，输出逐页观察记录。
- `scripts/image_facts.py`：本地图片尺寸、比例、哈希、精确重复和页眉图过滤；只提取事实，不作业务判定。
- `scripts/check_coverage.py`：旧 CLI 覆盖校验工具；Provider 使用授权快照及当前动态覆盖表。
- `scripts/verify_findings.py`：核验每条问题的页码/引文/截图/规则等级/覆盖表，输出 PASS/REVIEW/FAIL。
- `scripts/desensitize_report.py`：提交 LLM 前的本地脱敏（PDF/DOCX 均限确认的五类字段；保留全部编号及技术信息）。
- `scripts/capture_evidence.py`：从 PDF 指定页/搜索词截取问题局部图，供 HTML 报告嵌入。
- `scripts/render_report.py`：将校验通过的 Markdown 源渲染为独立 HTML（含打印样式、等级/结果色标、证据截图）。
- 可选相关技能：`pdf`（PDF 文本提取问题排查）、`docx`（Word 深度结构处理）；不安装也可完成基础审核。
