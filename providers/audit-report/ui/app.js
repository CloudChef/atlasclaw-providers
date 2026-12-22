/*
 *  Copyright 2026 Qianyun, Inc., All rights reserved.
 *  文件审核 provider UI (Provider Extension Standard v1).
 */

import {
  createDesensitizationController,
  attachPdfScrollViewer,
  scrollToPdfPage,
  isEagerPdfPage,
  renderDocxSheetHtml,
  formatStageErrorHint,
} from './desensitization.js?v=28';
import { createAdminAuditController } from './admin-audit.js?v=9';

let desensCtrl = null;
let adminAuditCtrl = null;

const MESSAGES = {
  'zh-CN': {
    pageDescription: '您可以上传待检查的文档或报告，选择共享规范、标准、台账或其他参考资料进行核查，平台会生成包含结论、问题说明及依据的审核报告。',
    upload: '上传文档',
    search: '搜索文档名称',
    allStatus: '全部状态',
    statusPending: '待审核',
    statusPreparing: '脱敏处理中',
    statusAwaitingConfirmation: '待脱敏确认',
    statusRunning: '审核中',
    statusCompleted: '审核完成',
    statusFailed: '审核失败',
    confirmDesensitization: '去确认脱敏',
    viewDesensitization: '查看脱敏进度',
    viewReceipt: '脱敏确认凭证',
    colStandardDesensitization: '脱敏状态',
    backfillDesensitization: '脱敏',
    standardPendingDesensitization: '待脱敏',
    standardDesensitizing: '脱敏中',
    standardDesensitizeFailed: '脱敏失败',
    undesensitizedMaterialsBlocked: '审核前校验未通过：以下共享资料尚未脱敏（{names}），请先在「共享检测标准库」点击「脱敏」后再审核。',
    colName: '文档名称',
    colUploadedAt: '上传时间',
    colAuditAttachments: '补充材料',
    colDesensConfirm: '脱敏状态',
    colStatus: '审核状态',
    colResult: '审核结果',
    colAuditTime: '审核时间',
    desensStatusConfirmed: '已脱敏',
    desensStatusPendingConfirm: '待确认',
    desensStatusPreparing: '脱敏中',
    desensStatusFailed: '脱敏失败',
    desensStatusNone: '未脱敏',
    desensRetry: '重新脱敏',
    desensMetaFiles: '{count} 份文件',
    viewReceiptHint: '点击查看全部脱敏后的送审材料',
    emptyTitle: '还没有文档',
    emptyBody: '点击上方工具栏中的“上传文档”开始审核。',
    documentsLoading: '正在加载文档列表…',
    count: '共 {count} 份文档',
    startAudit: '开始审核',
    viewProgress: '查看进度',
    viewProgressHint: '点击查看审核阶段进度与耗时',
    viewProgressAria: '查看 {name} 的审核进度',
    progressModalTitle: '审核进度详情',
    progressLoading: '正在加载审核进度…',
    progressLoadFailed: '加载审核进度失败：{message}',
    progressAutoRefresh: '每 4 秒自动刷新 · 更新于 {time}',
    progressUpdatedAt: '更新于 {time}',
    progressRefreshNow: '立即刷新',
    progressOpenResult: '查看审核结果',
    progressElapsed: '已耗时',
    progressTotalTime: '总耗时',
    progressQueueWait: '排队等待',
    progressQueueWaitHint: '多文档并发提交时，在审核队列中等待空闲并发槽位的时间。',
    progressPages: '页数',
    progressCalls: 'AI 审核次数',
    progressModelTime: 'AI 审核耗时',
    progressTextModelTime: 'AI 文本审核耗时',
    progressModelTimeHint: 'AI 审核处理耗时（并发处理重叠时间仅计一次）。',
    progressModelTimeUnknown: '暂无耗时记录',
    progressEvidenceIncomplete: '部分证据截图需要人工核对',
    progressWarnSummaryProvenance: '部分审核说明中的参考资料引用未自动关联原文位置，审核报告已正常生成，请结合原文核对',
    progressWarnCrossProvenance: '跨项目核查中部分参考资料引用未自动关联原文位置，请结合原文核对',
    progressWarnProjectProvenance: '检测项目 {projects} 的部分参考资料引用未自动关联原文位置，请结合原文核对',
    progressWarnStageProvenance: '{stage}阶段部分参考资料引用未自动关联原文位置，请结合原文核对',
    progressWarnProjectUnavailable: '检测项目 {projects} 未能完成自动审核，请重试或结合原文人工核查',
    progressWarnEmbeddedVisualFailed: '参考资料中的部分嵌入图片未能自动识别，涉及图片内容的规则请结合资料核对',
    progressWarnVisualStageFailed: '报告部分页面的图像核查未完全完成，涉及照片类的规则请结合原文核对',
    progressWarnDeliveryFallback: '审核报告已按兼容排版生成，建议下载后核对文档格式',
    progressWarnHtmlPreviewUnavailable: '在线预览暂不可用，请下载 Word 审核报告查看',
    progressWarnOverallVerdictMissing: '报告未自动生成总体审核结论，请结合检查详情人工确认',
    progressWarnCoverageTableMissing: '规则检查详情表未完整生成，请对照审核规则人工核对',
    progressWarnCoverageRowsMissing: '规则 {rules} 未返回完整检查记录，请人工核对',
    progressWarnCoverageRowsMissingMany: '规则 {rules} 等 {count} 条未返回完整检查记录，请人工核对',
    progressWarnCoverageRowsDuplicated: '规则 {rules} 存在重复检查记录，系统已自动去重保留，请核对',
    progressWarnInputDependencyMissing: '规则 {rule} 缺少配套参考资料（{deps}），相关项按未执行审核处理',
    progressWarnProjectRuleIncomplete: '检测项目 {project} 的规则 {rule} 返回格式不完整，请结合原文人工核对',
    progressWarnCrossRuleIncomplete: '跨项目规则 {rule} 返回格式不完整，请结合原文人工核对',
    progressWarnDispositionIncomplete: '部分问题的复核状态或等级记录不完整，请对照检查详情核实',
    progressWarnFindingRuleAdjusted: '部分问题编号的规则归属已自动修正，请结合检查详情核对',
    progressWarnReportTextUnavailable: '文档正文文本未能完整提取，请确认文档可读后重新审核',
    progressWarnDocxTableSupplement: '部分复杂表格采用兼容模式解析，涉及表格数据请对照原文核对',
    progressWarnWorkflowIncomplete: '部分审核环节未完全结束，请查看下方阶段状态或重新审核',
    progressWarnReferenceUnavailable: '参考资料《{name}》未能正常读取，涉及该资料的规则请人工核对',
    progressWarnGenericReview: '部分审核细节建议结合原文人工核对',
    progressError_host_restarted: '服务重启中断',
    progressError_audit_coverage_limit: '超出单次审核范围',
    progressError_text_model_failed: 'AI 模型服务异常',
    progressError_vision_model_failed: '图像识别服务异常',
    progressError_model_quota: 'AI 服务配额不足',
    progressError_desensitization_prepare_failed: '文档脱敏处理失败',
    progressError_desensitization_required: '需先完成脱敏确认',
    progressError_report_regeneration_failed: '审核报告生成失败',
    progressError_default: '审核执行异常',
    progressIncompleteProjects: '未完成的检测项目',
    progressReason_model_quota: 'AI 服务配额不足',
    progressReason_evidence_protocol: '资料核对格式异常',
    progressReason_cancelled: '审核已取消',
    progressReason_timeout: '模型响应超时',
    progressReason_audit_incomplete: '未取得有效审核结果',
    progressRetryIncomplete: '重试未完成项目',
    progressRetryIncompleteHint: '复用已完成项目的审核结果，仅重审未完成项目并重新汇总报告。',
    progressTrackSummary: '审核方式',
    progressStagePending: '等待中',
    progressStageRunning: '进行中',
    progressStageComplete: '已完成',
    progressStageNeedsReview: '待复核',
    progressStageFailed: '失败',
    progressStageSkipped: '已跳过',
    progressRepairedTag: '已修复',
    progressReusedTag: '已复用',
    progressEvidenceTag: '补充核对×{count}',
    progressNoRunData: '暂无阶段运行明细记录（可能是较早的历史任务）。',
    reaudit: '重新审核',
    delete: '删除',
    noFindings: '未发现问题',
    findings: '{total} 条问题 · {review} 条待复核',
    incompleteFindings: '0 条已确认问题 · {review} 条待复核',
    incompleteNoFindings: '报告已生成，部分结论未明确，请核查待复核项',
    uploadTitle: '上传文档',
    dropzone: '拖拽 PDF、Word (.docx / .doc) 或 WPS (.wps) 待审核文档到此处',
    dropzoneHint: '或点击选择文件（支持 .pdf、.docx、.doc、.wps 格式）',
    cancel: '取消',
    confirmUpload: '开始上传',
    uploadingButton: '正在上传…',
    uploadingProgress: '正在上传 ({current}/{total})…',
    uploadingFileStatus: '正在上传…',
    uploadedFileStatus: '已上传',
    close: '关闭',
    openReport: '审核问题报告',
    auditFindingsReport: '审核问题报告',
    resultIssue: '发现问题',
    resultPass: '审核通过',
    resultReview: '待复核',
    previewTitle: '报告预览',
    viewDetails: '查看详情',
    colRule: '规则',
    colCheck: '检查项',
    colVerdict: '判定',
    colPage: '审核 PDF 页码',
    docxPageNotice: 'Word / WPS 文档转换后可能重新分页；这里的页码对应审核 PDF，请用脱敏 PDF 或证据截图定位。',
    pageValue: '第 {page} 页',
    colDetail: '问题与整改建议',
    colEvidence: '证据截图',
    evidenceMissing: '无',
    verdictPass: '通过',
    verdictFail: '不通过',
    verdictReview: '待复核',
    verdictNA: '不适用',
    resultsLoading: '正在加载审核结果…',
    resultsNotReady: '审核结果尚未生成',
    resultsOverview: '总评：{verdict} · 通过 {pass} · 不通过 {fail} · 待复核 {review} · 不适用 {na}',
    viewAudit: '文档审核',
    viewStandards: '共享检测标准库',
    viewAdminAudit: '系统审计',
    uploadStandard: '上传检测标准',
    standardHint: '支持 PDF、Word/WPS、Markdown、文本、Excel/WPS表格、JSON、XML 和图片格式。共享资料根据角色授权显示。',
    colStandardName: '资料文件',
    colStandardType: '资料类别',
    colStandardTags: '标签',
    colStandardRoles: '适用角色',
    colStandardUploadedBy: '上传用户',
    colStandardStatus: '状态',
    colStandardUploadedAt: '上传时间',
    standardCount: '共 {count} 份资料',
    standardUploaded: '资料已上传',
    standardDeleted: '资料已删除',
    standardEmptyTitle: '共享检测标准库暂无文件',
    standardEmptyBody: '点击右上角“上传检测标准”添加文件。',
    statusCompiling: '编译中',
    statusActive: '已启用',
    statusCompileFailed: '编译失败',
    readStatusReading: '读取中',
    readStatusReady: '可读取',
    readStatusFailed: '读取失败',
    kindLedger: '总台账',
    kindStandard: '检测标准',
    kindSupplement: '补充资料',
    materialTypeAuditRules: '审核规范',
    materialTypeTestStandard: '检测标准',
    materialTypeEquipmentLedger: '设备台账',
    materialTypeReference: '其他参考资料',
    ruleWorksheets: '审核工作表',
    ruleSheetsLoading: '正在加载工作表…',
    ruleSheetsLoadFailed: '工作表加载失败，请重试后再保存。',
    ruleSheetsRequired: '请选择至少一个审核工作表。',
    recompile: '重新编译',
    recompileStarted: '已重新开始编译',
    unsupportedStandard: '仅支持 .pdf、.doc、.docx、.wps、.md、.markdown、.txt、.xls、.xlsx、.xlsm、.et、.json、.xml、.png、.jpg、.jpeg、.webp、.bmp、.tif、.tiff、.gif 文件',
    download: '下载',
    uploading: '正在上传 {name}',
    uploadFailed: '上传失败：{message}',
    auditStarted: '已开始审核',
    auditFailed: '操作失败：{message}',
    deleted: '已删除',
    unsupported: '待审核主文档仅支持 .pdf、.docx、.doc、.wps 文件（其他格式请在资料页作为补充附件或共享标准上传）',
    grades: 'A 级 {A} · B 级 {B} · C 级 {C}',
    progress: '审核中 · {progress}%',
    failedSummary: '审核失败',
    coverageLimit: '文档超出完整审核范围，请拆分后重试',
    auditInterrupted: '服务重启导致审核中断，请重试',
    sessionExpired: '登录会话已过期，请刷新页面重新登录',
    reportNotReady: '报告尚未生成，请先完成审核',
    timeFilter: '上传时间',
    setupTitle: '审核资料',
    setupDescription: '请在共享资料中至少选择一份“审核规范”类别的资料后开始审核。',
    setupBack: '← 返回文档审核',
    sharedStandardsTitle: '共享检测标准库',
    sharedStandardsDescription: '您可以按需使用本次审核报告所需要的共享检测标准库，用于交叉验证。',
    reportAttachmentsTitle: '补充附件',
    reportAttachmentsDescription: '您可以上传额外试验大纲、测试计划、原始记录、委托单等文件用于交叉验证.',
    optional: '选填',
    addAttachment: '＋ 添加附件',
    noStandards: '暂无共享检测标准库文档。',
    noAttachments: '尚未添加本次报告的附件。',
    includedInAudit: '参与本次审核',
    notIncludedInAudit: '未参与本次审核',
    remove: '移除',
    selectedStandardCount: '已选 {count} 份',
    selectionSummary: '已选 {standards} 份共享标准 · {attachments} 份本次附件',
    noReferenceMaterials: '请至少选择一份“审核规范”类别的共享资料后再开始审核。',
    unavailableMaterials: '部分已选资料不可用。请取消选中或移除不可用资料后再开始审核。',
    unavailable: '不可用',
    materialsLoadFailed: '审核资料加载失败：{message}',
    attachmentUploadFailed: '附件上传失败：{message}',
    attachmentFileError: '{name}：{message}',
    retry: '重试',
    attachmentDeleted: '附件已移除',
    attachmentDeleteConfirm: '确定移除这份本次报告附件？',
    attachmentRemoveFailed: '附件移除失败：{message}',
    startConfiguredAudit: '下一步：文档脱敏',
    startingAudit: '正在执行文档脱敏…',
    startDirectReaudit: '执行文档审核',
    startingDirectReaudit: '正在启动文档审核…',
    reopenDesensSetup: '重新调整脱敏',
    desensStepReusedHint: '已确认脱敏（自动复用）',
    desensStepDefaultHint: '核验脱敏合规后放行',
    reauditStartedReusedDesens: '已自动复用历史脱敏确认文档，开始执行文档审核',
    setupCancelled: '取消',
    setupSavedFailed: '审核未能启动，已保留当前选择。{message}',
    nextReport: '已开始审核，继续配置下一份报告',
    resultMaterialsTitle: '本次实际使用的资料',
    resultMaterialsLoading: '正在加载本次审核资料…',
    resultMaterialsEmpty: '没有可显示的资料清单。',
    resultMaterialsUnavailable: '本次审核未记录实际资料清单。',
    attachmentSource: '本次报告附件',
    standardsSource: '共享检测标准库',
    rulePackSource: '共享标准规则包',
    frozenSnapshotNote: '本清单对应审核启动时固定的文件版本。',
    newAudit: '更换资料重新审核',
    previewDesensitizedPdf: '脱敏文档',
    selectedCount: '已选 {count} 项',
    pageOf: '第 {page} / {pages} 页',
    selectPage: '选中本页',
    selectAllPage: '全选本页',
    unselectAllPage: '取消本页',
    clearSelection: '清空选择',
    batchDesensitize: '脱敏',
    confirmDesensitizeDone: '确认完成脱敏',
    batchSubmitAudit: '提交审核',
    batchDelete: '删除',
    uploadAlreadyDesensitizedLabel: '上传的是已脱敏文档（跳过本地脱敏，可直接提交审核）',
    uploadAlreadyDesensitizedHint: '勾选后将不再执行本地自动脱敏，请确保文档中不含客户/供应商名称、联系方式、个人签名及保密项目代号等敏感信息。',
    batchUploadReadyToDesensitize: '已上传并自动勾选 {count} 份文档，可点击「脱敏」统一处理',
    batchUploadReadyToAudit: '已上传并自动勾选 {count} 份已脱敏文档，可点击「提交审核」直接启动审核',
    pageSize: '每页条数',
    nameSearch: '搜索文件名',
    tagFilter: '按 Tag 筛选（匹配任一）',
    untagged: '未设置标签',
    noAccessStandards: '当前角色暂无审核规范的访问权限，请联系管理员授权。',
    manageTags: '管理 Tag',
    assignRoles: '分配角色',
    addTags: '添加 Tag',
    removeTags: '移除 Tag',
    tagName: 'Tag 名称',
    createTag: '新建 Tag',
    renameTag: '重命名',
    deleteTag: '删除 Tag',
    save: '保存',
    cancelAction: '取消',
    roleAssignment: '文档授权',
    selectRoles: '选择可访问的角色',
    addAccess: '添加授权',
    removeAccess: '移除授权',
    anyTagHelp: '多个 Tag 按匹配任一筛选；文件名与 Tag 条件取交集。',
    replaceWithFilter: '仅使用当前筛选结果',
    selectedMaterials: '已选 {count} 份共享资料',
    attachmentsSelected: '{count} 份报告附件将随本次审核提交',
    confirmTitle: '确认操作',
    confirmDeleteMany: '将删除已选的 {count} 份文件。此操作无法撤销。',
    confirmReplaceFilter: '将当前已选资料替换为筛选结果中的 {count} 份资料。',
    confirmButton: '确认',
    uploadResults: '上传结果',
    uploadSuccessOne: '已上传',
    retryFailed: '重试失败项',
    uploadSuccessCount: '成功 {count} 个',
    uploadFailureCount: '失败 {count} 个',
    progressUpload: '上传中',
    operationFailed: '操作失败：{message}',
    partialFailure: '成功 {succeeded} 项，失败 {failed} 项。失败项仍保留在选择中。',
    conflictReloaded: '资料选择已被其他窗口修改，请核对最新选择。',
    tagAll: '全部 Tag',
    noTags: '暂无 Tag',
    currentRoleNoDocs: '当前角色暂无可用共享资料',
    invalidMaterials: '原选中的 {count} 份历史资料已删除或访问权限已变更，请移除失效资料或重新确认选择。',
    previewUnavailable: '预览暂不可用',
    reportGeneratedAt: '生成时间：{time}',
    librarySelection: '已选 {count} 份共享资料',
    authorize: '授权',
    uploadStandard: '上传资料',
    tagFilter: '标签筛选',
    removeTag: '移除标签',
    addTag: '添加标签',
    allRoles: '所有角色',
    unassigned: '未授权',
    currentRolesNote: '“所有角色”仅适用于当前角色目录中的角色。',
    unifyRolesNote: '保存后将统一设置所选文档的可访问角色。',
    confirmRevokeAll: '将移除所选文档的全部角色授权。确认保存吗？',
    loadingRoles: '正在加载角色…',
    createTagInline: '创建标签',
    saving: '正在保存…',
    standardProcessing: '处理中',
    standardNeedsReview: '需检查',
    standardAvailable: '可使用',
    standardEnabled: '已启用',
    noRolesAvailable: '当前没有可授权角色。',
    rolesUnavailable: '授权角色暂不可用',
    roleDefaultsUnavailable: '部分所选文档的当前授权信息不可用，请明确选择本次统一设置的角色。',
    rolesSaved: '角色授权已更新。',
    updateTags: '更新',
    updateTagsTitle: '更新资料',
    materialType: '资料类别',
    unchanged: '不修改',
    newTagsRequirePermission: '添加新标签需要标签管理权限。',
    tagNamesPlaceholder: '请输入标签名称，以逗号或换行分隔',
    tagNamesHelp: '将统一更新所选文档的标签，留空可清除标签。',
    tagNamesUnavailable: '所选文档的标签信息暂不可用，请重新加载后再试。',
    tagsUpdated: '标签已更新。',
    materialsUpdated: '资料已更新。',
    moreTags: '全部标签：{names}',
    selectAllFiltered: '全选当前筛选结果',
    selectAll: '全选',
    noPermission: '您没有执行此操作的权限。',
    selectDocument: '选择 {name}',
  },
  'en-US': {
    pageDescription: 'Upload a test report. The platform checks it against the audit requirements, test standards and equipment ledger in the standards library, then generates an audit report with conclusions, findings and supporting references for you to review online.',
    upload: 'Upload',
    search: 'Search document name',
    allStatus: 'All statuses',
    statusPending: 'Pending',
    statusPreparing: 'Desensitizing',
    statusAwaitingConfirmation: 'Awaiting confirmation',
    statusRunning: 'Auditing',
    statusCompleted: 'Completed',
    statusFailed: 'Audit failed',
    confirmDesensitization: 'Confirm desensitization',
    viewDesensitization: 'View desensitization',
    viewReceipt: 'Confirmation receipt',
    colStandardDesensitization: 'Desensitization',
    backfillDesensitization: 'Desensitize',
    standardPendingDesensitization: 'Pending desensitization',
    standardDesensitizing: 'Desensitizing',
    standardDesensitizeFailed: 'Desensitization failed',
    undesensitizedMaterialsBlocked: 'Cannot start audit: some selected shared materials are not desensitized ({names}). Please desensitize them first.',
    colName: 'Document',
    colUploadedAt: 'Uploaded',
    colAuditAttachments: 'Additional materials',
    colDesensConfirm: 'Desensitization',
    colStatus: 'Audit status',
    colResult: 'Result',
    colAuditTime: 'Audit time',
    desensStatusConfirmed: 'Desensitized',
    desensStatusPendingConfirm: 'Awaiting confirmation',
    desensStatusPreparing: 'Desensitizing',
    desensStatusFailed: 'Desensitization failed',
    desensStatusNone: 'Not desensitized',
    desensRetry: 'Re-desensitize',
    desensMetaFiles: '{count} file(s)',
    viewReceiptHint: 'Click to view all desensitized materials',
    emptyTitle: 'No documents yet',
    emptyBody: 'Use “Upload” in the toolbar above to start an audit.',
    documentsLoading: 'Loading documents…',
    count: '{count} document(s)',
    startAudit: 'Start audit',
    viewProgress: 'View progress',
    viewProgressHint: 'Click to inspect audit stages and timings',
    viewProgressAria: 'View audit progress for {name}',
    progressModalTitle: 'Audit progress details',
    progressLoading: 'Loading audit progress…',
    progressLoadFailed: 'Failed to load audit progress: {message}',
    progressAutoRefresh: 'Auto-refreshing every 4s · updated {time}',
    progressUpdatedAt: 'Updated {time}',
    progressRefreshNow: 'Refresh',
    progressOpenResult: 'View results',
    progressElapsed: 'Elapsed',
    progressTotalTime: 'Duration',
    progressQueueWait: 'Queue wait',
    progressQueueWaitHint: 'Time spent waiting in the batch concurrency queue before execution started.',
    progressPages: 'Pages',
    progressCalls: 'Text model calls',
    progressModelTime: 'Model time',
    progressTextModelTime: 'Text model time',
    progressModelTimeHint: 'Time with at least one model request in flight. Overlapping requests are counted once.',
    progressModelTimeUnknown: 'No timing data',
    progressEvidenceIncomplete: 'Some evidence screenshots need review',
    progressWarnSummaryProvenance: 'Some reference citations were not automatically linked to source locations; the audit report is ready for review',
    progressWarnCrossProvenance: 'Some cross-project reference citations were not automatically linked to source locations',
    progressWarnProjectProvenance: 'Some reference citations in test item(s) {projects} were not automatically linked to source locations',
    progressWarnStageProvenance: 'Some reference citations in {stage} were not automatically linked to source locations',
    progressWarnProjectUnavailable: 'Test item(s) {projects} could not be audited automatically; please retry or review manually',
    progressWarnEmbeddedVisualFailed: 'Some embedded images in reference materials could not be recognized automatically',
    progressWarnVisualStageFailed: 'Visual inspection was incomplete for some report pages; please verify photo rules manually',
    progressWarnDeliveryFallback: 'The audit report was generated using compatibility formatting',
    progressWarnHtmlPreviewUnavailable: 'Online preview is unavailable; please download the Word report',
    progressWarnOverallVerdictMissing: 'Overall audit conclusion is missing; please confirm from the rule check details',
    progressWarnCoverageTableMissing: 'Rule check table is incomplete; please verify against the audit rules',
    progressWarnCoverageRowsMissing: 'Rule(s) {rules} returned incomplete check records; please review manually',
    progressWarnCoverageRowsMissingMany: '{count} rules including {rules} returned incomplete check records; please review manually',
    progressWarnCoverageRowsDuplicated: 'Duplicate check records detected for rule(s) {rules}; deduplicated automatically',
    progressWarnInputDependencyMissing: 'Rule {rule} is missing reference material ({deps}); marked as not audited',
    progressWarnProjectRuleIncomplete: 'Rule {rule} in test item {project} returned an incomplete response; please review manually',
    progressWarnCrossRuleIncomplete: 'Cross-item rule {rule} returned an incomplete response; please review manually',
    progressWarnDispositionIncomplete: 'Some finding disposition or severity records are incomplete; please check the details',
    progressWarnFindingRuleAdjusted: 'Some finding rule mappings were automatically normalized; please check the details',
    progressWarnReportTextUnavailable: 'Document text could not be extracted completely; please verify readability and retry',
    progressWarnDocxTableSupplement: 'Some complex tables were parsed in compatibility mode; please verify table data against the original',
    progressWarnWorkflowIncomplete: 'Some audit steps did not finish completely; check stage details below or re-audit',
    progressWarnReferenceUnavailable: 'Reference material "{name}" could not be read; please verify related rules manually',
    progressWarnGenericReview: 'Some audit details should be verified against the source document',
    progressError_host_restarted: 'Interrupted by service restart',
    progressError_audit_coverage_limit: 'Audit coverage limit exceeded',
    progressError_text_model_failed: 'AI model service error',
    progressError_vision_model_failed: 'Vision model service error',
    progressError_model_quota: 'Model quota exceeded',
    progressError_desensitization_prepare_failed: 'Document desensitization failed',
    progressError_desensitization_required: 'Desensitization confirmation required',
    progressError_report_regeneration_failed: 'Audit report generation failed',
    progressError_default: 'Audit execution error',
    progressIncompleteProjects: 'Incomplete test items',
    progressReason_model_quota: 'Model quota exceeded',
    progressReason_evidence_protocol: 'Invalid model evidence request',
    progressReason_cancelled: 'Audit cancelled',
    progressReason_timeout: 'Model response timed out',
    progressReason_audit_incomplete: 'No valid audit result',
    progressRetryIncomplete: 'Retry incomplete items',
    progressRetryIncompleteHint: 'Reuse completed items with matching inputs, then rebuild the report.',
    progressTrackSummary: 'Rule tracks',
    progressStagePending: 'Pending',
    progressStageRunning: 'Running',
    progressStageComplete: 'Done',
    progressStageNeedsReview: 'Review',
    progressStageFailed: 'Failed',
    progressStageSkipped: 'Skipped',
    progressRepairedTag: 'repaired',
    progressReusedTag: 'reused',
    progressEvidenceTag: 'ev×{count}',
    progressNoRunData: 'No per-stage run metadata found for this document.',
    reaudit: 'Re-audit',
    delete: 'Delete',
    noFindings: 'No findings',
    findings: '{total} finding(s) · {review} to review',
    incompleteFindings: '0 confirmed findings · {review} to review',
    incompleteNoFindings: 'Report generated; some conclusions are unclear. Review the pending items.',
    uploadTitle: 'Upload documents',
    dropzone: 'Drop PDF or Word (.docx) reports here',
    dropzoneHint: 'or click to choose files (.pdf, .docx only)',
    cancel: 'Cancel',
    confirmUpload: 'Upload',
    close: 'Close',
    openReport: 'Audit findings report',
    auditFindingsReport: 'Audit findings report',
    resultIssue: 'Findings detected',
    resultPass: 'Audit passed',
    resultReview: 'Review required',
    previewTitle: 'Report preview',
    viewDetails: 'View details',
    colRule: 'Rule',
    colCheck: 'Check',
    colVerdict: 'Verdict',
    colPage: 'Audit PDF page',
    docxPageNotice: 'DOCX conversion may change pagination. These page numbers refer to the audit PDF; use its preview or evidence images to locate them.',
    pageValue: 'Page {page}',
    colDetail: 'Issue and remediation',
    colEvidence: 'Evidence',
    evidenceMissing: 'None',
    verdictPass: 'Pass',
    verdictFail: 'Fail',
    verdictReview: 'Review',
    verdictNA: 'N/A',
    resultsLoading: 'Loading audit results…',
    resultsNotReady: 'Audit results are not ready',
    resultsOverview: 'Overall: {verdict} · Pass {pass} · Fail {fail} · Review {review} · N/A {na}',
    viewAudit: 'Audit',
    viewStandards: 'Shared test standards library',
    viewAdminAudit: 'System Audit',
    uploadStandard: 'Upload standards',
    standardHint: 'Supported files include PDF, Word, Markdown, text, Excel, JSON, XML, and images. Materials are shown according to role access.',
    colStandardName: 'Material',
    colStandardType: 'Material type',
    colStandardTags: 'Tags',
    colStandardRoles: 'Applicable roles',
    colStandardUploadedBy: 'Uploaded by',
    colStandardStatus: 'Status',
    colStandardUploadedAt: 'Uploaded',
    standardCount: '{count} material(s)',
    standardUploaded: 'Material uploaded',
    standardDeleted: 'Material deleted',
    standardEmptyTitle: 'No files in the shared test standards library',
    standardEmptyBody: 'Use “Upload standards” to add a file.',
    statusCompiling: 'Compiling',
    statusActive: 'Active',
    statusCompileFailed: 'Compile failed',
    readStatusReading: 'Reading',
    readStatusReady: 'Readable',
    readStatusFailed: 'Read failed',
    kindLedger: 'Equipment ledger',
    kindStandard: 'Test standard',
    kindSupplement: 'Supplementary material',
    materialTypeAuditRules: 'Audit requirements',
    materialTypeTestStandard: 'Test standard',
    materialTypeEquipmentLedger: 'Equipment ledger',
    materialTypeReference: 'Other reference',
    ruleWorksheets: 'Rule worksheets',
    ruleSheetsLoading: 'Loading worksheets…',
    ruleSheetsLoadFailed: 'Could not load worksheets. Retry before saving.',
    ruleSheetsRequired: 'Select at least one rule worksheet.',
    recompile: 'Recompile',
    recompileStarted: 'Recompiling',
    unsupportedStandard: 'Only .pdf, .doc, .docx, .wps, .md, .markdown, .txt, .xls, .xlsx, .xlsm, .et, .json, .xml, .png, .jpg, .jpeg, .webp, .bmp, .tif, .tiff, and .gif files are supported',
    download: 'Download',
    uploading: 'Uploading {name}',
    uploadFailed: 'Upload failed: {message}',
    auditStarted: 'Audit started',
    auditFailed: 'Action failed: {message}',
    deleted: 'Deleted',
    unsupported: 'Main reports only support .pdf, .docx, .doc, and .wps files (upload other formats as attachments or shared standards)',
    grades: 'A {A} · B {B} · C {C}',
    progress: 'Auditing · {progress}%',
    failedSummary: 'Audit failed',
    coverageLimit: 'Split the document and retry to audit all its content',
    auditInterrupted: 'The service restarted during the audit. Please retry.',
    sessionExpired: 'Your login session has expired. Please refresh the page to sign in again.',
    reportNotReady: 'The report is not ready yet. Finish the audit first.',
    timeFilter: 'Upload time',
    setupTitle: 'Audit materials',
    setupDescription: 'Select at least one shared material classified as an audit requirement before starting.',
    setupBack: '← Back to document audit',
    sharedStandardsTitle: 'Shared test standards library',
    sharedStandardsDescription: 'Select the shared test standards needed for this report to cross-check its contents.',
    reportAttachmentsTitle: 'Additional attachments',
    reportAttachmentsDescription: 'Upload additional test outlines, test plans, original records, work orders, or other files to cross-check this report.',
    optional: 'Optional',
    addAttachment: '＋ Add attachments',
    noStandards: 'No shared test standards are available.',
    noAttachments: 'No attachments have been added for this report.',
    includedInAudit: 'Included in this audit',
    notIncludedInAudit: 'Not included in this audit',
    remove: 'Remove',
    selectedStandardCount: '{count} selected',
    selectionSummary: '{standards} shared standards · {attachments} report attachments selected',
    noReferenceMaterials: 'Select at least one shared material classified as an audit requirement before starting.',
    unavailableMaterials: 'Some selected materials are unavailable. Deselect or remove them before starting the audit.',
    unavailable: 'Unavailable',
    materialsLoadFailed: 'Could not load audit materials: {message}',
    attachmentUploadFailed: 'Attachment upload failed: {message}',
    attachmentFileError: '{name}: {message}',
    retry: 'Retry',
    attachmentDeleted: 'Attachment removed',
    attachmentDeleteConfirm: 'Remove this attachment from the current report?',
    attachmentRemoveFailed: 'Could not remove attachment: {message}',
    startConfiguredAudit: 'Next: Preview desensitization',
    startingAudit: 'Preparing preview...',
    startDirectReaudit: 'Run document audit',
    startingDirectReaudit: 'Starting document audit...',
    reopenDesensSetup: 'Adjust desensitization',
    desensStepReusedHint: 'Confirmed (auto-reused)',
    desensStepDefaultHint: 'Verify & approve',
    reauditStartedReusedDesens: 'Reused confirmed desensitized bundle and started audit',
    setupCancelled: 'Cancel',
    setupSavedFailed: 'The audit could not start. Your current selections are saved here. {message}',
    nextReport: 'Audit started. Configure the next report.',
    resultMaterialsTitle: 'Materials used in this audit',
    resultMaterialsLoading: 'Loading materials used in this audit…',
    resultMaterialsEmpty: 'No material manifest is available.',
    resultMaterialsUnavailable: 'The materials actually used for this audit were not recorded.',
    attachmentSource: 'Report attachment',
    standardsSource: 'Shared test standards library',
    rulePackSource: 'Shared standard rule pack',
    frozenSnapshotNote: 'This list reflects the file versions frozen when the audit started.',
    newAudit: 'Change materials and re-audit',
    previewDesensitizedPdf: 'Desensitized document',
    selectedCount: '{count} selected',
    pageOf: 'Page {page} of {pages}',
    selectPage: 'Select this page',
    selectAllPage: 'Select page',
    unselectAllPage: 'Unselect page',
    clearSelection: 'Clear selection',
    batchDesensitize: 'Desensitize',
    confirmDesensitizeDone: 'Confirm desensitization',
    batchSubmitAudit: 'Submit audit',
    batchDelete: 'Delete',
    uploadAlreadyDesensitizedLabel: 'Uploaded files are already desensitized (skip local desensitization)',
    uploadAlreadyDesensitizedHint: 'Local automatic desensitization will be skipped. Ensure files contain no customer/supplier names, contacts, signatures, or confidential project codes.',
    batchUploadReadyToDesensitize: 'Uploaded and selected {count} documents. Click "Desensitize" to prepare them.',
    batchUploadReadyToAudit: 'Uploaded and selected {count} desensitized documents. Click "Submit audit" to start.',
    pageSize: 'Rows per page',
    nameSearch: 'Search filenames',
    tagFilter: 'Filter by tags (match any)',
    untagged: 'Untagged',
    noAccessStandards: 'Your roles do not have access to an audit specification. Ask an administrator to grant access.',
    manageTags: 'Manage tags',
    assignRoles: 'Assign roles',
    addTags: 'Add tags',
    removeTags: 'Remove tags',
    tagName: 'Tag name',
    createTag: 'Create tag',
    renameTag: 'Rename',
    deleteTag: 'Delete tag',
    save: 'Save',
    cancelAction: 'Cancel',
    roleAssignment: 'Authorize documents',
    selectRoles: 'Choose roles with access',
    addAccess: 'Grant access',
    removeAccess: 'Revoke access',
    anyTagHelp: 'Multiple tags match any selected tag. Filename and tag filters intersect.',
    replaceWithFilter: 'Use only filtered materials',
    selectedMaterials: '{count} shared materials selected',
    attachmentsSelected: '{count} report attachments will be included',
    confirmTitle: 'Confirm action',
    confirmDeleteMany: 'Delete {count} selected files? This cannot be undone.',
    confirmReplaceFilter: 'Replace the current selection with {count} filtered materials?',
    confirmButton: 'Confirm',
    uploadResults: 'Upload results',
    uploadSuccessOne: 'Uploaded',
    retryFailed: 'Retry failed items',
    uploadSuccessCount: '{count} succeeded',
    uploadFailureCount: '{count} failed',
    progressUpload: 'Uploading',
    uploadingButton: 'Uploading…',
    uploadingProgress: 'Uploading ({current}/{total})…',
    uploadingFileStatus: 'Uploading…',
    uploadedFileStatus: 'Uploaded',
    operationFailed: 'Action failed: {message}',
    partialFailure: '{succeeded} succeeded, {failed} failed. Failed items remain selected.',
    conflictReloaded: 'Another window changed the selection. Review the latest selection.',
    tagAll: 'All tags',
    noTags: 'No tags yet',
    currentRoleNoDocs: 'No shared materials are assigned to your roles',
    invalidMaterials: '{count} materials are no longer accessible. Review the selection before starting.',
    previewUnavailable: 'Preview is not available yet',
    reportGeneratedAt: 'Generated {time}',
    librarySelection: '{count} shared materials selected',
    authorize: 'Authorize',
    uploadStandard: 'Upload material',
    tagFilter: 'Filter by tags',
    removeTag: 'Remove tag',
    addTag: 'Add tag',
    allRoles: 'All roles',
    unassigned: 'No access granted',
    currentRolesNote: '“All roles” applies to roles in the current role directory.',
    unifyRolesNote: 'Saving will set the same accessible roles for all selected documents.',
    confirmRevokeAll: 'This will remove every role grant from the selected documents. Continue?',
    loadingRoles: 'Loading roles…',
    createTagInline: 'Create tag',
    saving: 'Saving…',
    standardProcessing: 'Processing',
    standardNeedsReview: 'Needs review',
    standardAvailable: 'Available',
    standardEnabled: 'Enabled',
    noRolesAvailable: 'No roles are available to assign.',
    rolesUnavailable: 'Role details unavailable',
    roleDefaultsUnavailable: 'Some selected documents’ current grants are unavailable. Choose the roles to apply to all selected documents.',
    rolesSaved: 'Role access updated.',
    updateTags: 'Update',
    updateTagsTitle: 'Update materials',
    materialType: 'Material type',
    unchanged: 'No change',
    newTagsRequirePermission: 'Adding new tags requires tag management permission.',
    tagNamesPlaceholder: 'Enter tag names separated by commas or new lines',
    tagNamesHelp: 'The selected documents will share these tags. Leave blank to clear their tags.',
    tagNamesUnavailable: 'Tag details for the selected documents are unavailable. Reload and try again.',
    tagsUpdated: 'Tags updated.',
    materialsUpdated: 'Materials updated.',
    moreTags: 'All tags: {names}',
    selectAllFiltered: 'Select all filtered results',
    selectAll: 'Select all',
    noPermission: 'You do not have permission to perform this action.',
    selectDocument: 'Select {name}',
  },
};

const SUPPORTED_REPORT_UPLOAD_EXTENSIONS = ['.pdf', '.doc', '.docx', '.wps'];

const SUPPORTED_UPLOAD_EXTENSIONS = [
  '.pdf', '.doc', '.docx', '.wps', '.md', '.markdown', '.txt', '.xls', '.xlsx', '.xlsm', '.et', '.json', '.xml',
  '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff', '.gif',
];

function hasSupportedUploadExtension(filename, allowedExtensions = SUPPORTED_UPLOAD_EXTENSIONS) {
  const name = String(filename || '').toLowerCase();
  return allowedExtensions.some(extension => name.endsWith(extension));
}

function partitionUploadFiles(fileList, allowedExtensions = SUPPORTED_UPLOAD_EXTENSIONS) {
  const accepted = [];
  const rejected = [];
  for (const file of Array.from(fileList || [])) (hasSupportedUploadExtension(file.name, allowedExtensions) ? accepted : rejected).push(file);
  return { accepted, rejected };
}

function fileBadge(filename) {
  const extension = (String(filename || '').match(/\.[^.]+$/)?.[0] || '.pdf').toLowerCase();
  const label = extension.slice(1).toUpperCase();
  const type = ['.docx', '.doc'].includes(extension)
    ? 'docx'
    : (extension === '.wps' ? 'wps' : (extension === '.pdf' ? 'pdf' : (['.xls', '.xlsx', '.xlsm', '.et'].includes(extension) ? 'excel' : '')));
  return `<span class="file-badge ${type}">${escapeHtml(label)}</span>`;
}

const LEGACY_DEFAULT_API_BASE = '/api/providers/audit-report/default';

const state = {
  basePath: '',
  providerInstance: '',
  locale: 'zh-CN',
  items: [],
  uploadedDocuments: Object.create(null),
  documentPage: 1,
  documentPageSize: 20,
  documentTotal: 0,
  documentRequestVersion: 0,
  selectedDocuments: new Set(),
  standards: [],
  standardPage: 1,
  standardPageSize: 20,
  standardTotal: 0,
  libraryRequestVersion: 0,
  standardQuery: '',
  standardTagIds: [],
  standardUntagged: false,
  selectedStandards: new Set(),
  tags: [],
  standardUploadTagIds: [],
  standardUploadRoleIds: [],
  standardUploadMaterialType: 'reference',
  isAdmin: false,
  operations: { 'library.manage': false, 'library.tags.manage': false, 'library.access.manage': false, 'audit.trail.view': false },
  accessRoles: [],
  libraryBusy: false,
  standardRoleAssignments: Object.create(null),
  standardTagNameAssignments: Object.create(null),
  managementDialogVersion: 0,
  roleAssignmentRequestVersion: 0,
  roleDialogLoading: false,
  accessRolesRequestVersion: 0,
  view: 'audit',
  filter: '',
  query: '',
  days: '',
  pendingFiles: [],
  currentProgressId: '',
  progressRequestVersion: 0,
  progressPollTimer: null,
  progressTickTimer: null,
  progressLastPayload: null,
  progressLoadedAtMs: 0,
  progressReceiptCache: Object.create(null),
  uploadValidationFailures: [],
  reportUploadResults: [],
  retryingReportUpload: false,
  uploadQueueIds: [],
  uploadQueueDocs: [],
  reportUploading: false,
  lastUploadAlreadyDesensitized: false,
  batchDialogBusy: false,
  currentUploadingFile: null,
  completedUploadingFiles: null,
  materialDrafts: Object.create(null),
  materialPages: Object.create(null),
  materialQuery: '',
  materialTagIds: [],
  materialUntagged: false,
  materialPageSize: 20,
  materialRequestVersion: 0,
  materialPageLoading: false,
  attachmentRequestVersion: 0,
  draftPending: false,
  setupQueue: [],
  setupDocumentId: '',
  materialLoadError: '',
  materialLoading: false,
  attachmentUploads: 0,
  auditStarting: false,
  setupRequestVersion: 0,
  pollTimer: null,
  standardsTimer: null,
  currentResultId: '',
  currentMaterials: null,
  currentMaterialsRequestVersion: 0,
  resultRequestVersion: 0,
  resultsRequestedFor: '',
  initialLoading: true,
  started: false,
  sessionExpired: false,
  sessionExpiredNotified: false,
};

const els = {};

function t(key, params = {}) {
  const table = MESSAGES[state.locale] || MESSAGES['zh-CN'];
  const template = table[key] || key;
  return template.replace(/\{(\w+)\}/g, (_, name) => String(params[name] ?? ''));
}

function apiBase() {
  // The current host init bridge omits provider instance; keep its extension-only default alias.
  if (!state.providerInstance) return `${state.basePath || ''}${LEGACY_DEFAULT_API_BASE}`;
  const instance = encodeURIComponent(state.providerInstance);
  return `${state.basePath || ''}/api/providers/audit-report/${instance}`;
}

function serverUrl(value) {
  if (typeof value !== 'string' || !value.trim()) return '';
  try {
    const url = new URL(value, window.location.origin);
    if (url.origin !== window.location.origin) return '';
    const prefix = String(state.basePath || '').replace(/\/$/, '');
    const isProviderApiPath = url.pathname === '/api/providers'
      || url.pathname.startsWith('/api/providers/');
    const hasProviderPrefix = prefix && (
      url.pathname === `${prefix}/api/providers`
      || url.pathname.startsWith(`${prefix}/api/providers/`)
    );
    if (prefix && isProviderApiPath && !hasProviderPrefix) {
      url.pathname = `${prefix}${url.pathname}`;
    }
    return url.href;
  } catch (_) {
    return '';
  }
}

function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function notifyCore(message, level = 'info') {
  try {
    window.parent?.postMessage({ type: 'atlasclaw:toast', level, message }, window.location.origin);
  } catch (error) {
    console.warn('[audit-report] toast failed', error);
  }
}

function showToast(message, level = 'info') {
  if (!els.toast) return;
  els.toast.textContent = message;
  els.toast.dataset.level = level;
  els.toast.hidden = false;
  window.clearTimeout(showToast.timer);
  showToast.timer = window.setTimeout(() => { els.toast.hidden = true; }, 3600);
}

function handleSessionExpired() {
  state.sessionExpired = true;
  if (state.pollTimer) { window.clearTimeout(state.pollTimer); state.pollTimer = null; }
  if (state.standardsTimer) { window.clearTimeout(state.standardsTimer); state.standardsTimer = null; }
  if (state.progressPollTimer) { window.clearTimeout(state.progressPollTimer); state.progressPollTimer = null; }
  if (state.progressTickTimer) { window.clearInterval(state.progressTickTimer); state.progressTickTimer = null; }
  if (desensCtrl && typeof desensCtrl.clearPoll === 'function') {
    desensCtrl.clearPoll();
  }
  const msg = t('sessionExpired');
  if (!state.sessionExpiredNotified) {
    state.sessionExpiredNotified = true;
    showToast(msg, 'error');
    notifyCore(msg, 'error');
  }
  const err = new Error(msg);
  err.status = 401;
  err.sessionExpired = true;
  return err;
}

async function api(path, options = {}) {
  const maxRetries = options.retry === false ? 0 : 2;
  let response = null;
  let lastFetchError = null;
  for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
    try {
      const { retry: _ignoredRetry, ...fetchOpts } = options;
      response = await fetch(`${apiBase()}${path}`, {
        credentials: 'same-origin',
        ...fetchOpts,
      });
      if (![502, 503, 504].includes(response.status) || attempt >= maxRetries) {
        lastFetchError = null;
        break;
      }
    } catch (fetchErr) {
      lastFetchError = fetchErr;
      if (attempt >= maxRetries) throw fetchErr;
    }
    await new Promise(resolve => window.setTimeout(resolve, 800 * (attempt + 1)));
  }
  if (lastFetchError) throw lastFetchError;
  if (response.status === 401) {
    throw handleSessionExpired();
  }
  if (response.ok && state.sessionExpired) {
    state.sessionExpired = false;
    state.sessionExpiredNotified = false;
  }
  let payload = null;
  try { payload = await response.json(); } catch (_) { payload = null; }
  if (!response.ok) {
    const detail = payload?.detail;
    const message = typeof detail === 'string' ? detail : (detail?.message || `HTTP ${response.status}`);
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return payload;
}

async function apiAt(url, options = {}) {
  const target = serverUrl(url);
  if (!target) throw new Error('Invalid server URL');
  const response = await fetch(target, { credentials: 'same-origin', ...options });
  if (response.status === 401) {
    throw handleSessionExpired();
  }
  let payload = null;
  try { payload = await response.json(); } catch (_) { payload = null; }
  if (!response.ok) {
    const detail = payload?.detail;
    const message = typeof detail === 'string' ? detail : (detail?.message || `HTTP ${response.status}`);
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return payload;
}

function formatTime(value) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  const pad = number => String(number).padStart(2, '0');
  return `${date.getFullYear()}年${pad(date.getMonth() + 1)}月${pad(date.getDate())}日 ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function statusLabel(status) {
  return {
    pending: t('statusPending'),
    preparing: t('statusPreparing'),
    awaiting_confirmation: t('statusAwaitingConfirmation'),
    running: t('statusRunning'),
    completed: t('statusCompleted'),
    failed: t('statusFailed'),
  }[status] || status;
}

function findDocument(documentId) {
  return state.items.find(item => String(item.id) === String(documentId)) || state.uploadedDocuments[String(documentId)] || null;
}

function resultText(document) {
  if (document.status === 'completed') {
    // Document-list DTOs expose findings_review but may not expose the detailed
    // completion metadata returned by the results endpoint.
    if (!document.findings_total && document.findings_review) {
      return t('incompleteFindings', { review: document.findings_review });
    }
    if (document.completion_status === 'needs_review') {
      if (!document.findings_total) return t('incompleteNoFindings');
      return t('findings', { total: document.findings_total, review: document.findings_review });
    }
    if (!document.findings_total) return t('noFindings');
    return t('findings', { total: document.findings_total, review: document.findings_review });
  }
  if (document.status === 'running') {
    return document.progress_text || t('progress', { progress: document.progress || 0 });
  }
  if (document.status === 'failed') {
    if (document.error_code === 'audit_coverage_limit') return t('coverageLimit');
    if (document.error_code === 'host_restarted') return t('auditInterrupted');
    return t('failedSummary');
  }
  return '';
}

function resultActions(document) {
  const actions = document.actions || [];
  const buttons = [];
  const add = (action, label, style = '') => buttons.push(
    `<button type="button" class="action ${style}" data-action="${action}" data-id="${escapeHtml(document.id)}">${escapeHtml(label)}</button>`
  );
  if (document.status !== 'completed') return '';
  if (actions.includes('view_result') && reportPreviewUrl(document)) {
    add('preview-report', t('auditFindingsReport'));
  }
  return buttons.join('');
}

function statusActions(document) {
  const actions = document.actions || [];
  const buttons = [];
  const add = (action, label, style = '') => buttons.push(
    `<button type="button" class="action ${style}" data-action="${action}" data-id="${escapeHtml(document.id)}">${escapeHtml(label)}</button>`
  );
  if (['pending', 'failed'].includes(document.status) && actions.includes('start_audit')) add('audit', t('startAudit'));
  if (document.status === 'failed' && actions.includes('retry')) add('retry', t('retry'));
  if (document.status === 'completed' && actions.includes('reaudit')) add('reaudit', t('reaudit'));
  return buttons.join('');
}

function desensConfirmCell(document) {
  const actions = document.actions || [];
  const dStatus = String(document.desensitization_status || '');
  const docStatus = String(document.status || 'pending');
  const id = escapeHtml(document.id);
  if (docStatus === 'preparing' || dStatus === 'preparing' || actions.includes('view_desensitization')) {
    const pct = Math.min(100, Math.max(0, Number(document.progress) || 0));
    return `<span class="status status-preparing">${escapeHtml(t('desensStatusPreparing'))}<b class="document-progress-value">${pct}%</b><i class="document-progress-spinner" aria-hidden="true"></i></span><div class="status-actions"><button type="button" class="action" data-action="confirm-desensitization" data-id="${id}">${escapeHtml(t('viewDesensitization'))}</button></div>`;
  }
  if (docStatus === 'awaiting_confirmation' || dStatus === 'awaiting_confirmation' || actions.includes('confirm_desensitization')) {
    return `<span class="status status-awaiting_confirmation status-clickable" role="button" tabindex="0" data-action="confirm-desensitization" data-id="${id}">${escapeHtml(t('desensStatusPendingConfirm'))}<span class="status-chevron" aria-hidden="true">›</span></span><div class="status-actions"><button type="button" class="action" data-action="confirm-desensitization" data-id="${id}">${escapeHtml(t('confirmDesensitization'))}</button></div>`;
  }
  if (dStatus === 'failed' || document.error_code === 'desensitization_prepare_failed') {
    return `<span class="status status-failed">${escapeHtml(t('desensStatusFailed'))}</span><div class="status-actions"><button type="button" class="action" data-action="reaudit" data-id="${id}">${escapeHtml(t('desensRetry'))}</button></div>`;
  }
  if (document.has_confirmation_receipt || dStatus === 'confirmed' || actions.includes('view_receipt')) {
    const rawBy = String(document.confirmed_by || '').trim();
    const by = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(rawBy) ? '' : rawBy;
    const cnt = Number(document.confirmed_included_count) || 0;
    const line1 = [by, cnt > 0 ? t('desensMetaFiles', { count: cnt }) : ''].filter(Boolean).join(' · ');
    const line2 = document.confirmed_at ? formatTime(document.confirmed_at) : '';
    const meta = (line1 || line2)
      ? `<div class="desens-confirm-meta">${line1 ? `<button type="button" class="desens-files-link" data-action="view-receipt" data-id="${id}" title="${escapeHtml(t('viewReceiptHint'))}">${escapeHtml(line1)}</button>` : ''}${line2 ? `<span>${escapeHtml(line2)}</span>` : ''}</div>`
      : '';
    return `<span class="status status-completed status-clickable" role="button" tabindex="0" data-action="view-receipt" data-id="${id}" title="${escapeHtml(t('viewReceiptHint'))}">${escapeHtml(t('desensStatusConfirmed'))}<span class="status-chevron" aria-hidden="true">›</span></span>${meta}`;
  }
  if (docStatus !== 'pending' && (document.desensitized_available || actions.includes('preview_desensitized'))) {
    return `<span class="status status-completed status-clickable" role="button" tabindex="0" data-action="preview-desensitized" data-id="${id}">${escapeHtml(t('desensStatusConfirmed'))}<span class="status-chevron" aria-hidden="true">›</span></span>`;
  }
  return `<span class="status status-pending">${escapeHtml(t('desensStatusNone'))}</span>`;
}

function resultIndicator(document) {
  const findings = Number(document.findings_total) || 0;
  const review = Number(document.findings_review) || 0;
  const counts = document.audit_rule_counts;
  let stateName = 'review';
  let label = t('resultReview');
  if (findings > 0 || counts?.FAIL > 0) { stateName = 'issue'; label = t('resultIssue'); }
  else if (document.completion_status === 'complete' && review === 0 && counts?.PASS > 0 && counts.FAIL === 0 && counts.REVIEW === 0) { stateName = 'pass'; label = t('resultPass'); }
  const symbol = { issue: '!', pass: '✓', review: '?' }[stateName];
  return `<span class="result-indicator result-indicator-${stateName}" role="img" aria-label="${escapeHtml(label)}" title="${escapeHtml(label)}">${symbol}</span>`;
}

function auditAttachmentNames(document) {
  const names = (Array.isArray(document.audit_attachments) ? document.audit_attachments : [])
    .map(item => String(item?.file_name || '').trim()).filter(Boolean);
  if (!names.length) return '';
  return `<ul class="audit-attachment-list">${names.map(name => `<li title="${escapeHtml(name)}">${escapeHtml(name)}</li>`).join('')}</ul>`;
}

function renderDocumentRow(document) {
  const reportTime = document.status === 'completed' && document.report_generated_at ? formatTime(document.report_generated_at) : '';
  const statusActionButtons = statusActions(document);
  const progress = Math.min(100, Math.max(0, Number(document.progress) || 0));
  const rawStatus = String(document.status || 'pending');
  const auditStatus = (rawStatus === 'preparing' || rawStatus === 'awaiting_confirmation') ? 'pending' : rawStatus;
  const canOpenProgress = ['running', 'completed', 'failed'].includes(auditStatus);
  const progressText = auditStatus === 'running' && String(document.progress_text || '').trim()
    ? String(document.progress_text).trim() : '';
  const runningProgress = progressText
    ? `<small class="document-progress-text${canOpenProgress ? ' document-progress-text-clickable' : ''}"${canOpenProgress ? ` data-action="progress" data-id="${escapeHtml(document.id)}"` : ''} title="${escapeHtml(progressText)}">${escapeHtml(progressText)}</small>` : '';
  const isAuditRunning = auditStatus === 'running';
  const statusInner = `${escapeHtml(statusLabel(auditStatus))}${isAuditRunning ? `<b class="document-progress-value">${progress}%</b><i class="document-progress-spinner" aria-hidden="true"></i>` : ''}${canOpenProgress ? '<span class="status-chevron" aria-hidden="true">›</span>' : ''}`;
  const statusBadge = canOpenProgress
    ? `<span class="status status-${escapeHtml(auditStatus)} status-clickable" role="button" tabindex="0" data-action="progress" data-id="${escapeHtml(document.id)}" title="${escapeHtml(t('viewProgressHint'))}" aria-label="${escapeHtml(t('viewProgressAria', { name: document.file_name || '' }))}">${statusInner}</span>`
    : `<span class="status status-${escapeHtml(auditStatus)}">${statusInner}</span>`;
  const desensHtml = typeof desensConfirmCell === 'function' ? desensConfirmCell(document) : '';
  return `
    <tr>
      <td class="name-cell">
        <input type="checkbox" class="row-select" data-document-select="${escapeHtml(document.id)}" ${state.selectedDocuments.has(String(document.id)) ? 'checked' : ''} aria-label="${escapeHtml(t('selectDocument', { name: document.file_name }))}">
        <span class="file-name" title="${escapeHtml(document.file_name)}">${escapeHtml(document.file_name)}</span>
      </td>
      <td>${escapeHtml(formatTime(document.created_at))}</td>
      <td class="desens-confirm-cell">${desensHtml}</td>
      <td>${statusBadge}${runningProgress}${statusActionButtons ? `<div class="status-actions">${statusActionButtons}</div>` : ''}</td>
      <td class="result-cell"><div class="result-content">${document.status === 'completed' ? resultIndicator(document) : ''}<div class="result-actions">${resultActions(document)}</div></div></td>
      <td class="audit-time-cell">${escapeHtml(reportTime)}</td>
    </tr>
  `;
}

function filteredItems() {
  return state.items;
}

function isDocBusy(doc) {
  if (!doc) return false;
  const st = String(doc.status || '');
  const dst = String(doc.desensitization_status || '');
  return st === 'running' || st === 'preparing' || dst === 'preparing';
}

function isDocConfirmedDesensitized(doc) {
  if (!doc) return false;
  const dst = String(doc.desensitization_status || '');
  return dst === 'confirmed' || Boolean(doc.has_confirmation_receipt);
}

function isDocAwaitingDesensConfirm(doc) {
  if (!doc) return false;
  const st = String(doc.status || '');
  const dst = String(doc.desensitization_status || '');
  return st === 'awaiting_confirmation' || dst === 'awaiting_confirmation' || Boolean(doc.actions?.includes?.('confirm_desensitization'));
}

function toggleSelectAllCurrentPageDocuments() {
  const pageIds = filteredItems().map(item => String(item.id));
  if (!pageIds.length) return;
  const allSelected = pageIds.every(id => state.selectedDocuments.has(id));
  state.selectedDocuments = new Set(updateExplicitSelection([...state.selectedDocuments], pageIds, !allSelected));
  renderTable();
}

function renderTable() {
  const items = filteredItems();
  if (state.initialLoading === true && items.length === 0) {
    els.rows.innerHTML = `<tr><td colspan="6" style="padding:36px 16px;text-align:center;" class="muted"><span class="loading-inline">${escapeHtml(t('documentsLoading'))}</span></td></tr>`;
    els.emptyState.hidden = true;
    els.table.hidden = false;
    els.count.textContent = t('documentsLoading');
  } else {
    els.rows.innerHTML = items.map(renderDocumentRow).join('');
    els.emptyState.hidden = items.length > 0;
    els.table.hidden = items.length === 0;
    els.count.textContent = t('count', { count: state.documentTotal });
  }
  els.documentPage.textContent = t('pageOf', { page: state.documentPage, pages: Math.max(1, Math.ceil(state.documentTotal / state.documentPageSize)) });
  els.documentPrevious.disabled = state.documentPage <= 1;
  els.documentNext.disabled = state.documentPage * state.documentPageSize >= state.documentTotal;
  els.selectedDocumentCount.textContent = t('selectedCount', { count: state.selectedDocuments.size });
  const allOnPageSelected = items.length > 0 && items.every(item => state.selectedDocuments.has(String(item.id)));
  if (els.documentSelectAllPage) {
    els.documentSelectAllPage.disabled = items.length === 0;
    els.documentSelectAllPage.textContent = t(allOnPageSelected ? 'unselectAllPage' : 'selectAllPage');
  }
  els.documentClearSelection.disabled = state.selectedDocuments.size === 0;
  els.documentBatchDelete.disabled = state.selectedDocuments.size === 0;
  if (els.documentBatchDesensitize || els.documentBatchAudit) {
    let rawCount = 0;
    let awaitingCount = 0;
    let confirmedCount = 0;
    let unknownCount = 0;
    if (state.selectedDocuments.size > 0) {
      for (const selectedId of state.selectedDocuments) {
        const key = String(selectedId);
        const doc = (state.items || []).find(item => String(item.id) === key)
          || (state.uploadedDocuments ? state.uploadedDocuments[key] : null)
          || null;
        if (!doc) {
          unknownCount += 1;
          continue;
        }
        const st = String(doc.status || '');
        const dst = String(doc.desensitization_status || '');
        if (st === 'running' || st === 'preparing' || dst === 'preparing') continue;
        if (dst === 'confirmed' || Boolean(doc.has_confirmation_receipt)) {
          confirmedCount += 1;
        } else if (
          st === 'awaiting_confirmation'
          || dst === 'awaiting_confirmation'
          || Boolean(doc.actions?.includes?.('confirm_desensitization'))
        ) {
          awaitingCount += 1;
        } else {
          rawCount += 1;
        }
      }
    }
    const canDesensitize = (rawCount + awaitingCount + confirmedCount + unknownCount) > 0;
    const isConfirmMode = awaitingCount > 0 && rawCount === 0;
    const canAudit = (confirmedCount + unknownCount) > 0 && awaitingCount === 0 && rawCount === 0;
    if (els.documentBatchDesensitize) {
      els.documentBatchDesensitize.disabled = !canDesensitize;
      els.documentBatchDesensitize.textContent = t(isConfirmMode ? 'confirmDesensitizeDone' : 'batchDesensitize');
      if (els.documentBatchDesensitize.dataset) {
        els.documentBatchDesensitize.dataset.mode = isConfirmMode ? 'confirm' : 'desensitize';
      }
      els.documentBatchDesensitize.classList?.toggle('is-confirm-mode', isConfirmMode);
    }
    if (els.documentBatchAudit) els.documentBatchAudit.disabled = !canAudit;
  }
}

async function fetchDocumentPage(page, pageSize) {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  if (state.query.trim()) params.set('q', state.query.trim());
  if (state.filter) params.set('status', state.filter);
  const payload = await api(`/documents?${params.toString()}`);
  if (!Array.isArray(payload?.items) || !Number.isFinite(Number(payload.total))) throw new Error('Invalid document list response');
  return { items: payload.items, total: Number(payload.total), page: Number(payload.page || page), page_size: Number(payload.page_size || pageSize) };
}

async function loadDocuments() {
  const requestVersion = ++state.documentRequestVersion;
  window.clearTimeout(state.pollTimer);
  try {
    const page = await fetchDocumentPage(state.documentPage, state.documentPageSize);
    if (requestVersion !== state.documentRequestVersion) return;
    state.initialLoading = false;
    state.items = page.items;
    for (const item of state.items) state.uploadedDocuments[String(item.id)] = item;
    state.documentTotal = page.total;
    state.documentPage = page.page;
    state.documentPageSize = page.page_size;
    if (!state.items.length && state.documentPage > 1) {
      state.documentPage = Math.max(1, Math.ceil(state.documentTotal / state.documentPageSize));
      return loadDocuments();
    }
    renderTable();
    if (!els.resultModal.hidden && state.currentResultId) {
      const currentDocument = state.items.find(item => item.id === state.currentResultId);
      if (currentDocument) {
        syncResultSummary(currentDocument);
        syncResultArtifacts(currentDocument);
        if (currentDocument.status === 'completed') {
          loadCurrentResults(currentDocument.id);
          if (state.currentMaterials?.document_id !== currentDocument.id
            || state.currentMaterials?.audit_status !== currentDocument.status) {
            loadCurrentMaterials(currentDocument.id);
          }
        }
        else {
          if (state.resultsRequestedFor === currentDocument.id) {
            state.resultsRequestedFor = '';
            state.resultRequestVersion += 1;
          }
          els.resultBody.innerHTML = `<p class="result-line">${escapeHtml(t('resultsNotReady'))}</p>`;
        }
      }
    }
    if (state.items.some(item => item.status === 'running' || item.status === 'preparing')) {
      const auditVisible = !els.auditView || !els.auditView.hidden;
      const resultModalOpen = Boolean(els.resultModal && !els.resultModal.hidden && state.currentResultId);
      if (auditVisible || resultModalOpen) {
        const progressModalOpen = Boolean(els.progressModal && !els.progressModal.hidden && state.currentProgressId);
        const tabHidden = Boolean(globalThis.document?.hidden);
        const pollMs = tabHidden ? 25000 : (progressModalOpen ? 12000 : 4000);
        state.pollTimer = window.setTimeout(loadDocuments, pollMs);
      }
    }
  } catch (error) {
    if (state.initialLoading === true) {
      state.initialLoading = false;
      renderTable();
    }
    if (!error?.sessionExpired) {
      showToast(error.message, 'error');
    }
  }
}

function syncResultSummary(document) {
  const grades = document.grade_summary || {};
  els.resultTitle.textContent = document.file_name;
  els.resultSummary.innerHTML = `
    <p class="result-line">${escapeHtml(resultText(document))}</p>
    ${document.report_generated_at ? `<p class="result-line muted">${escapeHtml(t('reportGeneratedAt', { time: formatTime(document.report_generated_at) }))}</p>` : ''}
    ${document.status === 'failed' && document.error_message ? `<p class="result-line error-line">${escapeHtml(document.error_message)}</p>` : ''}
    <p class="result-line">${escapeHtml(t('grades', {
      A: grades.A || 0, B: grades.B || 0, C: grades.C || 0,
    }))}</p>
    ${document.status === 'running' ? `<div class="progress-bar"><span style="width:${Number(document.progress) || 0}%"></span></div>` : ''}
  `;
  els.reauditResult.hidden = document.status !== 'completed';
  els.reauditResult.textContent = t('newAudit');
}

function syncResultArtifacts(document) {
  const actions = document.actions || [];
  els.downloadDesensitized.hidden = !actions.includes('preview_desensitized') || !serverUrl(document.urls?.desensitized);
  const previewUrl = actions.includes('view_result') ? reportPreviewUrl(document, true) : '';
  els.openReport.hidden = !previewUrl;
  els.reportPreviewTitle.textContent = t('previewTitle');
  els.reportPreviewSection.hidden = !previewUrl;
  els.reportPreview.hidden = !previewUrl;

  if (els.reportPreview.dataset.previewUrl !== previewUrl) {
    if (els.reportPreviewLoading) els.reportPreviewLoading.hidden = !previewUrl;
    els.reportPreview.src = previewUrl || 'about:blank';
    els.reportPreview.dataset.previewUrl = previewUrl;
  } else if (!previewUrl && els.reportPreviewLoading) {
    els.reportPreviewLoading.hidden = true;
  }
}

function reportPreviewUrl(document, embedded = false) {
  const url = serverUrl(document?.urls?.report_preview || document?.urls?.report);
  if (!url) return '';
  const version = document.report_version || document.artifact_version
    || (document.status === 'completed' ? document.updated_at : '');
  try {
    const versioned = new URL(url, window.location.origin);
    if (version) versioned.searchParams.set('artifact_version', String(version));
    if (embedded) versioned.searchParams.set('embedded', '1');
    return versioned.href;
  } catch (_) {
    return url;
  }
}

function standardStatusLabel(standard) {
  const ds = String(standard?.desensitization_status || '');
  const dSum = (standard?.desensitization_summary && typeof standard.desensitization_summary === 'object') ? standard.desensitization_summary : {};
  const isDesens = ds === 'ready' || ds === 'pending_review' || Boolean(dSum.library_confirmed);
  if (ds === 'preparing') return t('standardDesensitizing');
  if (ds === 'failed') return t('standardDesensitizeFailed');
  if (!isDesens) return t('standardPendingDesensitization');
  if (standard.read_status === 'reading' || standard.status === 'compiling') return t('standardProcessing');
  if (standard.read_status === 'failed' || standard.status === 'failed') return t('standardNeedsReview');
  if (standard.read_status === 'ready') return t('standardAvailable');
  return t('standardEnabled');
}

function standardBadge(standard) {
  const ds = String(standard?.desensitization_status || '');
  const dSum = (standard?.desensitization_summary && typeof standard.desensitization_summary === 'object') ? standard.desensitization_summary : {};
  const isDesens = ds === 'ready' || ds === 'pending_review' || Boolean(dSum.library_confirmed);
  if (ds === 'preparing') return 'preparing';
  if (ds === 'failed') return 'failed';
  if (!isDesens) return 'pending';
  if (standard.read_status === 'reading') return 'pending';
  if (standard.read_status === 'failed') return 'failed';
  if (standard.status === 'compiling') return 'pending';
  if (standard.status === 'failed') return 'failed';
  return 'completed';
}

function standardKindLabel(kind) {
  return t({ ledger: 'kindLedger', standard: 'kindStandard', supplement: 'kindSupplement' }[kind] || 'kindSupplement');
}

function updateExplicitSelection(currentIds, pageIds, selected) {
  const ids = new Set((currentIds || []).map(String));
  for (const id of pageIds || []) selected ? ids.add(String(id)) : ids.delete(String(id));
  return [...ids];
}

function isCurrentPageRequest(requestVersion, activeVersion, requestDocumentId, activeDocumentId) {
  return requestVersion === activeVersion && requestDocumentId === activeDocumentId;
}

function draftSelectedCount(payload, fallback) {
  return Number(payload.selected_count ?? fallback);
}

function updateDraftCounts(draft, payload) {
  if (payload.revision != null) draft.revision = Number(payload.revision);
  draft.selectedCount = draftSelectedCount(payload, draft.selectedCount);
  if (payload.invalid_selection_count != null) draft.invalidSelectionCount = Number(payload.invalid_selection_count);
  if (Array.isArray(payload.invalid_selection_ids)) draft.invalidSelectionIds = payload.invalid_selection_ids.map(String);
  if (payload.undesensitized_selected_count != null) draft.undesensitizedSelectedCount = Number(payload.undesensitized_selected_count);
  if (Array.isArray(payload.undesensitized_selected_ids)) draft.undesensitizedSelectedIds = payload.undesensitized_selected_ids.map(String);
  if (Array.isArray(payload.undesensitized_selected_names)) draft.undesensitizedSelectedNames = payload.undesensitized_selected_names.map(String);
}

function failedBatchIds(result) {
  return (result?.items || []).filter(item => !item.success).map(item => String(item.id));
}

function libraryQuery(options) {
  const { page, pageSize, q, tagIds, untagged } = options;
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  if (String(q || '').trim()) params.set('q', String(q).trim());
  if (untagged) params.set('untagged', 'true');
  else for (const id of tagIds || []) params.append('tag_ids', id);
  return '?' + params.toString();
}

function renderLibraryToolbar(access, selectedCount) {
  const operations = access?.operations || {};
  const buttons = [];
  if (operations['library.access.manage']) buttons.push(`<button type="button" class="btn" data-library-action="assign" ${selectedCount && !state.libraryBusy ? '' : 'disabled'}>${escapeHtml(t('authorize'))}</button>`);
  if (operations['library.manage']) {
    const selectedIds = state.selectedStandards ? [...state.selectedStandards] : [];
    const loadedById = new Map((state.standards || []).map(row => [String(row.id), row]));
    const isRowDesens = row => {
      const s = String(row?.desensitization_status || '');
      return s === 'ready' || s === 'pending_review' || Boolean(row?.desensitization_summary?.library_confirmed);
    };
    let desensDisabled = Boolean(state.libraryBusy);
    let desensTitle = '仅对未脱敏文档执行自动脱敏并编译';
    if (!desensDisabled) {
      if (selectedIds.length > 0) {
        const known = selectedIds.map(id => loadedById.get(id)).filter(Boolean);
        if (known.length === selectedIds.length && known.every(isRowDesens)) {
          desensDisabled = true;
          desensTitle = '所选文档均已脱敏，脱敏操作仅对未脱敏文档生效';
        }
      } else if (Array.isArray(state.standards) && state.standards.length > 0
          && Number(state.standardTotal || 0) <= state.standards.length
          && state.standards.every(isRowDesens)) {
        desensDisabled = true;
        desensTitle = '当前标准库文档均已脱敏';
      }
    }
    buttons.push(`<button type="button" class="btn" data-library-action="backfill-desensitization" title="${escapeHtml(desensTitle)}" ${desensDisabled ? 'disabled' : ''}>${escapeHtml(t('backfillDesensitization'))}</button>`);
    buttons.push(`<button type="button" class="btn" data-library-action="update-tags" ${selectedCount && !state.libraryBusy ? '' : 'disabled'}>${escapeHtml(t('updateTags'))}</button>`);
    buttons.push(`<button type="button" class="btn danger-button" data-library-action="delete" ${selectedCount && !state.libraryBusy ? '' : 'disabled'}>${escapeHtml(t('delete'))}</button>`);
    buttons.push(`<button type="button" class="btn btn-primary" data-library-action="upload" ${state.libraryBusy ? 'disabled' : ''}>${escapeHtml(t('uploadStandard'))}</button>`);
  }
  return buttons.join('');
}

function renderTagOptions(selectedIds = []) {
  if (!state.tags.length) return `<option value="" disabled>${escapeHtml(t('noTags'))}</option>`;
  return state.tags.map(tag => `<option value="${escapeHtml(tag.id)}" ${selectedIds.includes(String(tag.id)) ? 'selected' : ''}>${escapeHtml(tag.name)} (${Number(tag.document_count) || 0})</option>`).join('');
}

function renderTagFilterMenu() {
  const options = state.tags.map(tag => `<label><input type="checkbox" data-library-tag-filter="${escapeHtml(tag.id)}" ${state.standardTagIds.includes(String(tag.id)) ? 'checked' : ''}>${escapeHtml(tag.name)}</label>`).join('');
  return `<label><input type="checkbox" data-library-untagged ${state.standardUntagged ? 'checked' : ''}>${escapeHtml(t('untagged'))}</label>${options || `<span class="muted">${escapeHtml(t('noTags'))}</span>`}`;
}

function renderMaterialTagFilterMenu() {
  const disabled = state.materialPageLoading || state.materialLoading || state.draftPending || state.auditStarting ? 'disabled' : '';
  const options = state.tags.map(tag => `<label><input type="checkbox" data-material-tag-filter="${escapeHtml(tag.id)}" ${state.materialTagIds.includes(String(tag.id)) ? 'checked' : ''} ${disabled}>${escapeHtml(tag.name)}</label>`).join('');
  return `<label><input type="checkbox" data-material-untagged ${state.materialUntagged ? 'checked' : ''} ${disabled}>${escapeHtml(t('untagged'))}</label>${options || `<span class="muted">${escapeHtml(t('noTags'))}</span>`}`;
}

function materialFilterSelectionChange(filter, selected) {
  return { [selected ? 'add_with_filter' : 'remove_with_filter']: { ...filter } };
}

function renderMaterialStandardRow(standard) {
  const id = String(standard.id);
  const available = materialIsAvailable(standard);
  const tags = (standard.tags || []).map(tag => String(typeof tag === 'string' ? tag : tag.name || '')).filter(Boolean);
  const chips = tags.slice(0, 3).map(name => `<span class="tag-chip" title="${escapeHtml(name)}">${escapeHtml(name)}</span>`).join('');
  const more = tags.length > 3 ? `<span class="tag-more" tabindex="0" title="${escapeHtml(tags.join('、'))}" aria-label="${escapeHtml(t('moreTags', { names: tags.join('、') }))}">…</span>` : '';
  const status = available ? standardStatusLabel(standard) : t('unavailable');
  const dSummary = (standard.desensitization_summary && typeof standard.desensitization_summary === 'object') ? standard.desensitization_summary : {};
  const dStatus = String(standard.desensitization_status || '');
  const dWarn = Number(dSummary.residual_warning_count || 0);
  const dCls = dStatus === 'preparing' ? 'desens-pill-preparing'
    : (dStatus === 'failed' ? 'desens-pill-failed'
      : (dSummary.library_confirmed ? 'desens-pill-confirmed'
        : ((dStatus === 'pending_review' || dWarn > 0) ? 'desens-pill-warn'
          : (dStatus === 'ready' ? 'desens-pill-ready' : 'desens-pill-none'))));
  const dTxt = dStatus === 'preparing' ? '脱敏中…'
    : (dStatus === 'failed' ? '脱敏失败'
      : (dSummary.library_confirmed ? '已脱敏'
        : ((dStatus === 'pending_review' || dWarn > 0) ? (dWarn > 0 ? `待核对(${dWarn}告警)` : '待核对')
          : (dStatus === 'ready' ? '已脱敏' : '未脱敏'))));
  const isDesens = dStatus === 'ready' || dStatus === 'pending_review' || Boolean(dSummary.library_confirmed);
  const canManageLib = typeof state !== 'undefined' && Boolean(state.operations?.['library.manage']);
  const canDesensInline = !isDesens && dStatus !== 'preparing' && canManageLib;
  const inlineDesensBtn = canDesensInline
    ? ` <button type="button" class="action setup-row-desens-btn" data-setup-desens-one="${escapeHtml(id)}">${escapeHtml(t('backfillDesensitization'))}</button>`
    : '';
  return `<tr class="${available ? '' : 'unavailable'}">
    <td><label class="checkbox-hit-area"><input type="checkbox" data-material-kind="standard" data-id="${escapeHtml(id)}" ${standard.selected ? 'checked' : ''} aria-label="${escapeHtml(t('selectDocument', { name: standard.file_name }))}"></label></td>
    <td class="name-cell"><a class="standard-download" href="${apiBase()}/standards/${encodeURIComponent(id)}/file" data-material-download="${escapeHtml(id)}">${escapeHtml(standard.file_name)}</a></td>
    <td>${escapeHtml(materialTypeLabel(standard.material_type))}</td>
    <td class="standard-tags-cell"><div class="tag-list">${chips}${more || (!tags.length ? `<span class="muted">${escapeHtml(t('untagged'))}</span>` : '')}</div></td>
    <td>${escapeHtml(standard.uploaded_by || '')}</td>
    <td class="pr-nowrap"><span class="desens-pill ${dCls}">${escapeHtml(dTxt)}</span>${inlineDesensBtn}</td>
    <td><span class="status status-${available ? standardBadge(standard) : 'failed'}">${escapeHtml(status)}</span></td>
    <td>${escapeHtml(formatTime(standard.created_at))}</td>
  </tr>`;
}

function roleLabels(standard) {
  const assigned = (standard.role_ids || []).map(String);
  const current = state.accessRoles.map(role => String(role.id));
  if (!assigned.length) return `<span class="role-chip">${escapeHtml(t('unassigned'))}</span>`;
  const matched = state.accessRoles.filter(role => assigned.includes(String(role.id)));
  if (matched.length !== assigned.length) return `<span class="role-chip">${escapeHtml(t('rolesUnavailable'))}</span>`;
  if (current.length && current.every(id => assigned.includes(id))) return `<span class="role-chip">${escapeHtml(t('allRoles'))}</span>`;
  const names = matched.map(role => role.name);
  return names.length ? names.map(name => `<span class="role-chip">${escapeHtml(name)}</span>`).join('') : `<span class="role-chip">${escapeHtml(t('unassigned'))}</span>`;
}

function selectedRolePrefill(selectedIds, assignments) {
  const roles = new Set();
  let missing = false;
  for (const id of selectedIds) {
    if (!Object.hasOwn(assignments, String(id))) missing = true;
    for (const roleId of assignments[String(id)] || []) roles.add(String(roleId));
  }
  return { roleIds: [...roles], missing };
}

function selectedTagPrefill(selectedIds, assignments) {
  const tagNames = new Set();
  let missing = false;
  for (const id of selectedIds) {
    if (!Object.hasOwn(assignments, String(id))) missing = true;
    for (const name of assignments[String(id)] || []) tagNames.add(String(name));
  }
  return { tagNames: [...tagNames], missing };
}

function parseTagNames(value) {
  return [...new Set(String(value || '').split(/[，,\r\n]+/).map(name => name.trim()).filter(Boolean))];
}

function materialTypeLabel(materialType) {
  const key = ({
    audit_rules: 'materialTypeAuditRules',
    test_standard: 'materialTypeTestStandard',
    equipment_ledger: 'materialTypeEquipmentLedger',
    reference: 'materialTypeReference',
  })[String(materialType || '')] || 'materialTypeReference';
  return t(key);
}

function renderStandardRow(standard) {
  const canSelect = Boolean(state.operations['library.manage'] || state.operations['library.access.manage']);
  const selected = state.selectedStandards.has(String(standard.id));
  const tags = standard.tags || [];
  const tagNames = tags.map(tag => String(typeof tag === 'string' ? tag : tag.name || '')).filter(Boolean);
  const visibleTags = tagNames.slice(0, 3).map(name => `<span class="tag-chip" title="${escapeHtml(name)}">${escapeHtml(name)}</span>`).join('');
  const remainingTags = tagNames.length > 3 ? `<span class="tag-more" tabindex="0" title="${escapeHtml(tagNames.join('、'))}" aria-label="${escapeHtml(t('moreTags', { names: tagNames.join('、') }))}">…</span>` : '';
  const tagContent = tagNames.length ? `${visibleTags}${remainingTags}` : `<span class="muted">${escapeHtml(t('untagged'))}</span>`;
  const error = standard.read_error || standard.error_message ? ` title="${escapeHtml(standard.read_error || standard.error_message)}"` : '';
  const ds = String(standard.desensitization_status || '');
  const dSum = (standard.desensitization_summary && typeof standard.desensitization_summary === 'object') ? standard.desensitization_summary : {};
  const dWarn = Number(dSum.residual_warning_count || 0);
  const dCls = ds === 'preparing' ? 'desens-pill-preparing'
    : (ds === 'failed' ? 'desens-pill-failed'
      : (dSum.library_confirmed ? 'desens-pill-confirmed'
        : ((ds === 'pending_review' || dWarn > 0) ? 'desens-pill-warn'
          : (ds === 'ready' ? 'desens-pill-ready' : 'desens-pill-none'))));
  const dTxt = ds === 'preparing' ? '脱敏中…'
    : (ds === 'failed' ? '脱敏失败'
      : (dSum.library_confirmed ? '已脱敏'
        : ((ds === 'pending_review' || dWarn > 0) ? (dWarn > 0 ? `待核对(${dWarn}告警)` : '待核对')
          : (ds === 'ready' ? '已脱敏' : '未脱敏'))));
  const dTitle = dSum.library_confirmed ? '已脱敏（已人工确认），点击查看/精修' : '点击查看/核验脱敏结果';
  const desensCell = `<button type="button" class="desens-pill ${dCls}" data-standard-desens="${escapeHtml(standard.id)}" title="${escapeHtml(dTitle)}">${escapeHtml(dTxt)}</button>`;
  return `<tr>${canSelect ? `<td><label class="checkbox-hit-area"><input type="checkbox" data-library-select="${escapeHtml(standard.id)}" ${selected ? 'checked' : ''} ${state.libraryBusy ? 'disabled' : ''} aria-label="${escapeHtml(t('selectDocument', { name: standard.file_name }))}"></label></td>` : ''}
    <td class="name-cell"><a class="standard-download" href="${apiBase()}/standards/${encodeURIComponent(standard.id)}/file" data-standard-action="download" data-id="${escapeHtml(standard.id)}">${escapeHtml(standard.file_name)}</a></td>
    <td>${escapeHtml(materialTypeLabel(standard.material_type))}</td>
    <td class="standard-tags-cell"><div class="tag-list">${tagContent}</div></td>
    ${state.operations['library.access.manage'] ? `<td><div class="role-chip-list">${roleLabels(standard)}</div></td>` : ''}<td>${escapeHtml(standard.uploaded_by || '')}</td>
    <td>${desensCell}</td><td><span class="status status-${standardBadge(standard)}"${error}>${escapeHtml(standardStatusLabel(standard))}</span></td><td>${escapeHtml(formatTime(standard.created_at))}</td></tr>`;
}

function renderLibraryPage() {
  const pageCount = Math.max(1, Math.ceil(state.standardTotal / state.standardPageSize));
  els.standardCount.textContent = t('standardCount', { count: state.standardTotal });
  els.libraryPageLabel.textContent = t('pageOf', { page: state.standardPage, pages: pageCount });
  els.libraryPrevious.disabled = state.standardPage <= 1;
  els.libraryNext.disabled = state.standardPage >= pageCount;
  const canSelect = state.operations['library.manage'] || state.operations['library.access.manage'];
  els.librarySelectHeading.hidden = !canSelect;
  document.getElementById('thStandardRoles').hidden = !state.operations['library.access.manage'];
  els.librarySelectPage.checked = canSelect && state.standards.length > 0 && state.standards.every(row => state.selectedStandards.has(String(row.id)));
  els.librarySelectPage.disabled = state.libraryBusy;
  els.libraryActions.innerHTML = renderLibraryToolbar({ operations: state.operations }, state.selectedStandards.size);
  els.libraryTagFilterMenu.innerHTML = renderTagFilterMenu();
  els.libraryTagFilterButton.textContent = state.standardTagIds.length || state.standardUntagged ? `${t('tagFilter')} (${state.standardTagIds.length + Number(state.standardUntagged)})` : t('tagFilter');
  els.libraryTagFilterButton.disabled = state.libraryBusy;
  els.standardRows.innerHTML = state.standards.map(renderStandardRow).join('');
  els.standardEmpty.hidden = state.standardTotal > 0;
  els.standardEmpty.querySelector('p').textContent = !state.operations['library.manage'] && state.standardTotal === 0 ? t('currentRoleNoDocs') : t('standardEmptyBody');
  els.standardTable.hidden = state.standardTotal === 0;
}

function renderStandards() {
  renderLibraryPage();
}

function syncAdminAuditTabVisibility(access) {
  const canView = Boolean(access?.is_admin || access?.operations?.['audit.trail.view']);
  state.isAdmin = Boolean(access?.is_admin);
  if (access?.operations && typeof access.operations === 'object') {
    state.operations = { ...state.operations, ...access.operations };
  }
  if (els.adminAuditTab) {
    els.adminAuditTab.hidden = !canView;
  }
  if (!canView && state.view === 'admin-audit') {
    switchView('audit');
  }
}

async function refreshLibraryAccess() {
  try {
    const access = await api('/library/access');
    syncAdminAuditTabVisibility(access);
  } catch (_) {
    // Non-fatal on initial probe; tab stays hidden if unauthorized
  }
}

async function loadStandards() {
  window.clearTimeout(state.standardsTimer);
  const requestVersion = ++state.libraryRequestVersion;
  try {
    const access = await api('/library/access');
    if (requestVersion !== state.libraryRequestVersion) return;
    state.operations = access.operations || {};
    syncAdminAuditTabVisibility(access);
    if (requestVersion !== state.libraryRequestVersion) return;
    if (state.operations['library.access.manage']) {
      const roleRequestVersion = ++state.accessRolesRequestVersion;
      const roles = (await api('/access/roles')).items || [];
      if (requestVersion !== state.libraryRequestVersion) return;
      if (roleRequestVersion === state.accessRolesRequestVersion) state.accessRoles = roles;
    } else {
      state.accessRoles = [];
    }
    const tags = await api('/tags');
    if (requestVersion !== state.libraryRequestVersion) return;
    state.tags = tags.items || [];
    const query = libraryQuery({ page: state.standardPage, pageSize: state.standardPageSize, q: state.standardQuery, tagIds: state.standardTagIds, untagged: state.standardUntagged });
    const payload = await api(`/standards${query}`);
    if (requestVersion !== state.libraryRequestVersion) return;
    state.standards = payload.items || [];
    for (const standard of state.standards) {
      state.standardTagNameAssignments[String(standard.id)] = (standard.tags || []).map(tag => String(typeof tag === 'string' ? tag : tag.name || '')).filter(Boolean);
    }
    if (state.operations['library.access.manage']) {
      for (const standard of state.standards) state.standardRoleAssignments[String(standard.id)] = (standard.role_ids || []).map(String);
    }
    state.standardTotal = Number(payload.total) || 0;
    state.standardPage = Number(payload.page) || state.standardPage;
    state.standardPageSize = Number(payload.page_size) || state.standardPageSize;
    if (!state.standards.length && state.standardPage > Math.max(1, Math.ceil(state.standardTotal / state.standardPageSize))) {
      state.standardPage = Math.max(1, Math.ceil(state.standardTotal / state.standardPageSize));
      return loadStandards();
    }
    renderStandards();
    if (state.standards.some(item => item.status === 'compiling' || item.read_status === 'reading' || item.desensitization_status === 'preparing')) {
      state.standardsTimer = window.setTimeout(loadStandards, 4000);
    }
  } catch (error) {
    if (requestVersion === state.libraryRequestVersion && !error?.sessionExpired) showToast(error.message, 'error');
  }
}

async function uploadStandardFiles(fileList) {
  const { accepted: files, rejected } = partitionUploadFiles(fileList);
  const results = rejected.map(file => ({ file: file.name, success: false, error: t('unsupportedStandard') }));
  const failures = [];
  for (const file of files) {
    showToast(`${t('progressUpload')}: ${file.name}`, 'info');
    const body = new FormData();
    body.append('file', file);
    try {
      body.append('material_type', state.standardUploadMaterialType || 'reference');
      body.append('tag_ids', JSON.stringify(state.standardUploadTagIds || []));
      body.append('role_ids', JSON.stringify(state.standardUploadRoleIds || []));
      await api('/standards', { method: 'POST', body });
      results.push({ file: file.name, success: true });
    } catch (error) {
      results.push({ file: file.name, success: false, error: error.message });
      failures.push(file);
    }
  }
  state.lastStandardUploadFailures = failures;
  state.retryingStandardUploads = false;
  renderUploadResults(results);
  await loadStandards();
}

function renderUploadResults(results) {
  const rows = results.map(result => `<li class="upload-result ${result.success ? 'success' : 'failed'}"><span>${escapeHtml(result.file)}</span><span>${escapeHtml(result.success ? t('standardUploaded') : result.error)}</span></li>`).join('');
  const retry = state.lastStandardUploadFailures.length ? `<button type="button" class="btn" data-retry-standard-uploads>${escapeHtml(t('retryFailed'))} (${state.lastStandardUploadFailures.length})</button>` : '';
  openManagementDialog(t('uploadResults'), `<ul class="upload-results">${rows}</ul>${retry}`, null, t('close'));
}

async function recompileStandard(standardId) {
  try {
    await api(`/standards/${encodeURIComponent(standardId)}/recompile`, { method: 'POST' });
    showToast(t('recompileStarted'), 'success');
    await loadStandards();
  } catch (error) {
    showToast(t('auditFailed', { message: error.message }), 'error');
  }
}

async function deleteStandard(standardId) {
  try {
    const result = await api('/standards/batch-delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: [standardId] }) });
    showBatchResult(result);
    await loadStandards();
  } catch (error) {
    showToast(t('auditFailed', { message: error.message }), 'error');
  }
}

async function loadAccessRoles() {
  if (!state.operations['library.access.manage']) return;
  const payload = await api('/access/roles');
  return payload.items || [];
}

function downloadStandard(standardId) {
  const link = window.document.createElement('a');
  link.href = `${apiBase()}/standards/${encodeURIComponent(standardId)}/file`;
  link.rel = 'noopener';
  window.document.body.appendChild(link);
  link.click();
  link.remove();
}

function switchView(view) {
  const wasAuditHidden = Boolean(els.auditView?.hidden);
  state.view = view;
  if (view !== 'audit') clearTimeout(state.pollTimer);
  els.setupView.hidden = true;
  if (els.desensitizationConfirmView) els.desensitizationConfirmView.hidden = true;
  if (typeof desensCtrl !== 'undefined' && desensCtrl?.clearPoll) desensCtrl.clearPoll();
  els.page.classList.remove('is-setup', 'is-workbench');
  els.page.classList.toggle('is-library', view === 'standards');
  els.page.classList.toggle('is-admin-audit', view === 'admin-audit');
  els.auditView.hidden = view !== 'audit';
  els.standardsView.hidden = view !== 'standards';
  if (els.adminAuditView) els.adminAuditView.hidden = view !== 'admin-audit';
  els.uploadButton.hidden = view !== 'audit';
  els.viewTabs.forEach(tab => {
    const active = tab.dataset.view === view;
    tab.classList.toggle('is-active', active);
    tab.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  if (view === 'audit' && state.started && wasAuditHidden && typeof loadDocuments === 'function') void loadDocuments();
  if (view === 'standards') loadStandards();
  if (view === 'admin-audit' && typeof adminAuditCtrl !== 'undefined' && adminAuditCtrl?.loadAdminAudit) {
    adminAuditCtrl.loadAdminAudit();
  }
}

function showConfirm(message, action) {
  state.confirmAction = action;
  els.confirmMessage.textContent = message;
  els.confirmTitle.textContent = t('confirmTitle');
  els.confirmAccept.textContent = t('confirmButton');
  els.confirmDialog.hidden = false;
}

function closeManagementDialog() {
  state.managementDialogVersion += 1;
  state.roleAssignmentRequestVersion += 1;
  state.tagUpdateWorksheet = null;
  if (state.roleDialogLoading) {
    state.roleDialogLoading = false;
    state.libraryBusy = false;
  }
  els.managementDialog.hidden = true;
  state.managementAction = null;
  els.managementSave.disabled = false;
  els.managementSave.classList?.remove('is-loading');
}

function openManagementDialog(title, body, action, saveLabel = t('save')) {
  state.managementDialogVersion += 1;
  els.managementTitle.textContent = title;
  els.managementBody.innerHTML = body;
  els.managementSave.textContent = saveLabel;
  state.managementAction = action;
  els.managementDialog.hidden = false;
}

function roleOptions(selected = []) {
  return state.accessRoles.map(role => `<option value="${escapeHtml(role.id)}" ${selected.includes(String(role.id)) ? 'selected' : ''}>${escapeHtml(role.name)}${role.scope ? ` · ${escapeHtml(role.scope)}` : ''}</option>`).join('');
}

function roleAssignmentBody(selectedIds = []) {
  const allSelected = state.accessRoles.length > 0 && state.accessRoles.every(role => selectedIds.includes(String(role.id)));
  return `<div class="role-assignment"><p>${escapeHtml(t('currentRolesNote'))}</p><label class="role-option"><input type="checkbox" id="assignmentAllRoles" ${allSelected ? 'checked' : ''}>${escapeHtml(t('allRoles'))}</label><div class="role-options">${state.accessRoles.map(role => `<label class="role-option"><input type="checkbox" data-assignment-role="${escapeHtml(role.id)}" ${selectedIds.includes(String(role.id)) ? 'checked' : ''}>${escapeHtml(role.name)}</label>`).join('')}</div>${state.selectedStandards.size > 1 ? `<p class="muted">${escapeHtml(t('unifyRolesNote'))}</p>` : ''}</div>`;
}

async function replaceStandardAccess(roleIds) {
  const ids = [...state.selectedStandards];
  if (!ids.length || state.libraryBusy) return;
  state.libraryBusy = true;
  renderStandards();
  try {
    const result = await api('/standards/batch-access', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids, role_ids: roleIds.map(String) }) });
    showBatchResult(result, t('rolesSaved'));
    await loadStandards();
    closeManagementDialog();
  } catch (error) {
    showToast(t('operationFailed', { message: error.message }), 'error');
  } finally {
    state.libraryBusy = false;
    renderStandards();
  }
}

async function openRoleAssignment() {
  if (!state.operations['library.access.manage'] || state.libraryBusy) return;
  const requestVersion = ++state.roleAssignmentRequestVersion;
  state.accessRolesRequestVersion += 1;
  state.libraryBusy = true;
  state.roleDialogLoading = true;
  state.accessRoles = [];
  openManagementDialog(t('roleAssignment'), `<p><span class="loading-inline">${escapeHtml(t('loadingRoles'))}</span></p>`, null, t('save'));
  const dialogVersion = state.managementDialogVersion;
  els.managementSave.disabled = true;
  renderStandards();
  try {
    const roles = await loadAccessRoles();
    if (requestVersion !== state.roleAssignmentRequestVersion || dialogVersion !== state.managementDialogVersion) return;
    state.accessRoles = roles || [];
    if (!state.accessRoles.length) throw new Error(t('noRolesAvailable'));
    const prefill = selectedRolePrefill(state.selectedStandards, state.standardRoleAssignments);
    els.managementBody.innerHTML = `${prefill.missing ? `<p role="alert">${escapeHtml(t('roleDefaultsUnavailable'))}</p>` : ''}${roleAssignmentBody(prefill.roleIds)}`;
    state.managementAction = async () => {
      const roleIds = [...els.managementBody.querySelectorAll('[data-assignment-role]:checked')].map(input => input.dataset.assignmentRole);
      const allRoles = els.managementBody.querySelector('#assignmentAllRoles').checked;
      const finalRoleIds = allRoles ? state.accessRoles.map(role => String(role.id)) : roleIds;
      if (!finalRoleIds.length) {
        showConfirm(t('confirmRevokeAll'), () => replaceStandardAccess([]));
        return;
      }
      await replaceStandardAccess(finalRoleIds);
    };
  } catch (error) {
    if (requestVersion !== state.roleAssignmentRequestVersion || dialogVersion !== state.managementDialogVersion) return;
    els.managementBody.innerHTML = `<p role="alert">${escapeHtml(error.message)}</p><button type="button" class="action" data-role-retry>${escapeHtml(t('retry'))}</button>`;
    state.managementAction = null;
    showToast(error.message, 'error');
  } finally {
    if (requestVersion === state.roleAssignmentRequestVersion && dialogVersion === state.managementDialogVersion) {
      state.roleDialogLoading = false;
      state.libraryBusy = false;
      els.managementSave.disabled = !state.managementAction;
      renderStandards();
    }
  }
}

async function openStandardUploadDialog() {
  if (!state.operations['library.manage']) return;
  try {
    if (state.operations['library.access.manage']) {
      const roles = await loadAccessRoles() || [];
      state.accessRoles = roles;
    }
    state.standardUploadTagIds = [];
    state.standardUploadRoleIds = [];
    state.standardUploadMaterialType = 'reference';
    const typeOptions = `<option value="audit_rules">${escapeHtml(t('materialTypeAuditRules'))}</option><option value="test_standard">${escapeHtml(t('materialTypeTestStandard'))}</option><option value="equipment_ledger">${escapeHtml(t('materialTypeEquipmentLedger'))}</option><option value="reference" selected>${escapeHtml(t('materialTypeReference'))}</option>`;
    let uploading = false;
    openManagementDialog(t('uploadStandard'), `<label class="standard-file-picker">${escapeHtml(t('uploadStandard'))}<input type="file" id="standardUploadFiles" accept="${SUPPORTED_UPLOAD_EXTENSIONS.join(',')}" multiple></label><ul id="standardUploadList" class="upload-list" aria-live="polite"></ul><label>${escapeHtml(t('materialType'))}<select id="uploadMaterialType">${typeOptions}</select></label><label>${escapeHtml(t('tagName'))}<select id="uploadTagIds" multiple>${renderTagOptions()}</select></label>${state.operations['library.access.manage'] ? `<label>${escapeHtml(t('selectRoles'))}<select id="uploadRoleIds" multiple>${roleOptions()}</select></label>` : ''}`, async () => {
      const files = [...els.managementBody.querySelector('#standardUploadFiles').files];
      if (!files.length || uploading) return;
      uploading = true;
      els.managementSave.disabled = true;
      els.managementSave.classList?.add('is-loading');
      els.managementSave.textContent = t('uploadingButton');
      els.managementCancel.disabled = true;
      const stdListEl = els.managementBody.querySelector('#standardUploadList');
      if (stdListEl) {
        stdListEl.innerHTML = files.map(file => `<li class="is-uploading"><span>${escapeHtml(file.name)}</span><span class="upload-status-meta"><span class="upload-status-pill"><i class="document-progress-spinner" aria-hidden="true"></i>${escapeHtml(t('uploadingFileStatus'))}</span><small>${(file.size / 1024 / 1024).toFixed(1)} MiB</small></span></li>`).join('');
      }
      state.standardUploadMaterialType = els.managementBody.querySelector('#uploadMaterialType').value || 'reference';
      state.standardUploadTagIds = [...(els.managementBody.querySelector('#uploadTagIds')?.selectedOptions || [])].map(option => option.value);
      state.standardUploadRoleIds = [...(els.managementBody.querySelector('#uploadRoleIds')?.selectedOptions || [])].map(option => option.value);
      try {
        await uploadStandardFiles(files);
      } catch (error) {
        showToast(error.message, 'error');
      } finally {
        uploading = false;
        els.managementSave.classList?.remove('is-loading');
        els.managementSave.textContent = t('confirmUpload');
        els.managementSave.disabled = false;
        els.managementCancel.disabled = false;
      }
    }, t('confirmUpload'));
    els.managementSave.disabled = true;
    const input = els.managementBody.querySelector('#standardUploadFiles');
    input.addEventListener('change', () => {
      const files = [...input.files];
      els.managementBody.querySelector('#standardUploadList').innerHTML = files.map(file => `<li><span>${escapeHtml(file.name)}</span><small>${(file.size / 1024 / 1024).toFixed(1)} MiB</small></li>`).join('');
      els.managementSave.disabled = uploading || !files.length;
    });
  } catch (error) { showToast(error.message, 'error'); }
}

function showBatchResult(result, successMessage = t('standardDeleted')) {
  const failed = (result?.items || []).filter(item => !item.success);
    state.selectedStandards = new Set(failedBatchIds(result));
  if (result?.failed) showToast(t('partialFailure', { succeeded: result.succeeded, failed: result.failed }), 'error');
  else showToast(successMessage, 'success');
}

async function batchLibraryAction(action) {
  const ids = [...state.selectedStandards];
  if (!ids.length || state.libraryBusy) return;
  if (action !== 'delete') return;
  state.libraryBusy = true;
  renderStandards();
  try {
    const result = await api('/standards/batch-delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids }) });
    showBatchResult(result);
    await loadStandards();
  } catch (error) { showToast(t('operationFailed', { message: error.message }), 'error'); }
  finally { state.libraryBusy = false; renderStandards(); }
}

async function replaceStandardTags(ids, tagNames, dialogVersion) {
  if (!ids.length || state.libraryBusy) return;
  state.libraryBusy = true;
  if (els.managementSave) {
    els.managementSave.disabled = true;
    els.managementSave.classList?.add('is-loading');
  }
  renderStandards();
  try {
    const result = await api('/standards/batch-tags', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: [...ids], tag_names: [...tagNames] }) });
    const failed = new Set(failedBatchIds(result));
    for (const id of ids) if (!failed.has(String(id))) state.standardTagNameAssignments[String(id)] = [...tagNames];
    showBatchResult(result, t('tagsUpdated'));
    await loadStandards();
    if (dialogVersion === state.managementDialogVersion) closeManagementDialog();
  } catch (error) { showToast(t('operationFailed', { message: error.message }), 'error'); }
  finally {
    state.libraryBusy = false;
    if (dialogVersion === state.managementDialogVersion && els.managementSave) {
      els.managementSave.classList?.remove('is-loading');
      els.managementSave.disabled = false;
    }
    renderStandards();
  }
}

function openTagUpdateDialog() {
  if (!state.operations['library.manage'] || state.libraryBusy) return;
  const ids = [...state.selectedStandards];
  if (!ids.length) return;
  const prefill = selectedTagPrefill(ids, state.standardTagNameAssignments);
  if (prefill.missing) { showToast(t('tagNamesUnavailable'), 'error'); return; }
  let selectedStandard = null;
  if (ids.length === 1) {
    selectedStandard = state.standards.find(item => String(item.id) === String(ids[0]));
  }
  const isExcel = selectedStandard && ['.xls', '.xlsx', '.xlsm', '.et'].includes(String(selectedStandard.extension || '').toLowerCase());
  const originalSheets = (selectedStandard?.rule_sheets || []).map(String);
  const initialType = selectedStandard?.material_type || '';
  const showSheets = Boolean(isExcel && initialType === 'audit_rules');
  const worksheet = { id: String(ids[0]), dialogVersion: state.managementDialogVersion + 1, status: 'idle', items: [], selected: [...originalSheets], dirty: false, initialType };
  const typeOptions = `<option value="">${escapeHtml(t('unchanged'))}</option><option value="audit_rules">${escapeHtml(t('materialTypeAuditRules'))}</option><option value="test_standard">${escapeHtml(t('materialTypeTestStandard'))}</option><option value="equipment_ledger">${escapeHtml(t('materialTypeEquipmentLedger'))}</option><option value="reference">${escapeHtml(t('materialTypeReference'))}</option>`;
  const sheetControl = showSheets ? `<div id="libraryRuleSheetsContainer" aria-live="polite"><label>${escapeHtml(t('ruleWorksheets'))}<select id="libraryRuleSheets" multiple disabled></select></label><p class="muted" data-rule-sheets-status>${escapeHtml(t('ruleSheetsLoading'))}</p></div>` : `<div id="libraryRuleSheetsContainer" hidden></div>`;
  const body = `<label>${escapeHtml(t('materialType'))}<select id="libraryMaterialType"${initialType === 'audit_rules' ? ' data-current-audit-rules="true"' : ''}>${typeOptions}</select></label>${sheetControl}<label>${escapeHtml(t('tagName'))}<textarea id="libraryTagNames" rows="4" placeholder="${escapeHtml(t('tagNamesPlaceholder'))}">${escapeHtml(prefill.tagNames.join('，'))}</textarea></label><p class="muted tag-update-help">${escapeHtml(t('tagNamesHelp'))}</p>${state.operations['library.tags.manage'] ? '' : `<p class="muted">${escapeHtml(t('newTagsRequirePermission'))}</p>`}`;
  state.tagUpdateWorksheet = isExcel ? worksheet : null;
  openManagementDialog(t('updateTagsTitle'), body, async () => {
    const tagNames = parseTagNames(els.managementBody.querySelector('#libraryTagNames').value);
    const materialType = els.managementBody.querySelector('#libraryMaterialType').value;
    if (!materialType && !selectedStandard) {
      await replaceStandardTags(ids, tagNames, state.managementDialogVersion);
      return;
    }
    const dialogVersion = state.managementDialogVersion;
    if (state.libraryBusy) return;
    state.libraryBusy = true;
    els.managementSave.disabled = true;
    els.managementSave.classList?.add('is-loading');
    renderStandards();
    try {
      const tagsChanged = tagNames.length !== prefill.tagNames.length
        || tagNames.some((name, index) => name !== prefill.tagNames[index]);
      const payload = { ids };
      if (materialType) payload.material_type = materialType;
      if (selectedStandard && isExcel && (materialType === 'audit_rules' || (!materialType && initialType === 'audit_rules'))) {
        const changedCategory = Boolean(materialType && materialType !== initialType);
        const worksheetState = state.tagUpdateWorksheet;
        if (!worksheetState || (changedCategory && worksheetState.status !== 'ready')) { showToast(t('ruleSheetsLoadFailed'), 'error'); return; }
        if ((changedCategory || worksheetState.dirty) && !worksheetState.selected.length) { showToast(t('ruleSheetsRequired'), 'error'); return; }
        if (worksheetState.dirty || changedCategory) payload.rule_sheets = [...worksheetState.selected];
      }
      if (tagsChanged) payload.tag_names = tagNames;
      if (Object.keys(payload).length === 1) { closeManagementDialog(); return; }
      const result = await api('/standards/batch-update', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      if (tagsChanged) {
        const failed = new Set(failedBatchIds(result));
        for (const id of ids) {
          if (!failed.has(String(id))) state.standardTagNameAssignments[String(id)] = [...tagNames];
        }
      }
      showBatchResult(result, t('materialsUpdated'));
      await loadStandards();
      if (dialogVersion === state.managementDialogVersion) closeManagementDialog();
    } catch (error) { showToast(t('operationFailed', { message: error.message }), 'error'); }
    finally {
      state.libraryBusy = false;
      if (dialogVersion === state.managementDialogVersion && els.managementSave) {
        els.managementSave.classList?.remove('is-loading');
        els.managementSave.disabled = false;
      }
      renderStandards();
    }
  }, t('updateTags'));
  if (showSheets) loadTagUpdateRuleSheets(worksheet);
}

async function loadTagUpdateRuleSheets(worksheet) {
  worksheet.status = 'loading';
  const container = els.managementBody.querySelector('#libraryRuleSheetsContainer');
  if (!container || worksheet.dialogVersion !== state.managementDialogVersion) return;
  container.hidden = false;
  container.innerHTML = `<label>${escapeHtml(t('ruleWorksheets'))}<select id="libraryRuleSheets" multiple disabled></select></label><p class="muted" data-rule-sheets-status><span class="loading-inline">${escapeHtml(t('ruleSheetsLoading'))}</span></p>`;
  try {
    const result = await api(`/standards/${encodeURIComponent(worksheet.id)}/rule-sheets`);
    if (worksheet.dialogVersion !== state.managementDialogVersion || state.tagUpdateWorksheet !== worksheet) return;
    worksheet.items = result.items || [];
    const valid = new Set(worksheet.items.map(item => String(item.name)));
    worksheet.selected = (result.selected || worksheet.selected).map(String).filter(name => valid.has(name));
    worksheet.status = 'ready';
    renderTagUpdateRuleSheetChoices(worksheet);
  } catch (error) {
    if (worksheet.dialogVersion !== state.managementDialogVersion || state.tagUpdateWorksheet !== worksheet) return;
    worksheet.status = 'error';
    const current = els.managementBody.querySelector('#libraryRuleSheetsContainer');
    if (current) current.innerHTML = `<p class="muted" role="alert">${escapeHtml(t('ruleSheetsLoadFailed'))}</p><button type="button" class="action" data-rule-sheets-retry>${escapeHtml(t('retry'))}</button>`;
  }
}

function renderTagUpdateRuleSheetChoices(worksheet) {
  const container = els.managementBody.querySelector('#libraryRuleSheetsContainer');
  if (!container || worksheet.dialogVersion !== state.managementDialogVersion) return;
  const options = worksheet.items.map(item => `<option value="${escapeHtml(item.name)}"${worksheet.selected.includes(String(item.name)) ? ' selected' : ''}>${escapeHtml(item.name)}${item.recognizable ? '' : ' ⚠'}</option>`).join('');
  container.innerHTML = `<label>${escapeHtml(t('ruleWorksheets'))}<select id="libraryRuleSheets" multiple${worksheet.items.length ? '' : ' disabled'}>${options}</select></label>${worksheet.items.length ? '' : `<p class="muted" role="alert">${escapeHtml(t('ruleSheetsRequired'))}</p>`}<div id="libraryExecutionPlanBox" class="muted" style="margin-top:8px;"></div>`;
  loadStandardExecutionPlan(worksheet);
}

async function loadStandardExecutionPlan(worksheet) {
  const box = els.managementBody.querySelector('#libraryExecutionPlanBox');
  if (!box || !worksheet?.id) return;
  try {
    const resp = await api(`/standards/${encodeURIComponent(worksheet.id)}/execution-plan`);
    if (worksheet.dialogVersion !== state.managementDialogVersion) return;
    const plan = resp?.plan;
    if (!plan || !Array.isArray(plan.rules)) return;
    const s = plan.summary || {};
    const opRules = plan.rules.filter(r => Array.isArray(r.operators) && r.operators.length > 0);
    const itemsHtml = opRules.map(r => {
      const checked = r.admin_approved_direct ? ' checked' : '';
      const disabled = resp.can_manage ? '' : ' disabled';
      const ops = r.operators.map(o => o.name).join(', ');
      return `<label style="display:block;font-size:12px;margin:2px 0;"><input type="checkbox" data-direct-rule="${escapeHtml(r.rule_id)}"${checked}${disabled}> <code>${escapeHtml(r.rule_id)}</code> ${escapeHtml(r.title || '')} <span class="muted">(${escapeHtml(ops)} · ${escapeHtml(r.audit_track)})</span></label>`;
    }).join('');
    box.innerHTML = `
      <div style="border-top:1px solid var(--border,#ddd);padding-top:6px;">
        <strong>动态规则能力分析</strong>：共 ${s.total_rules || plan.rules.length} 条（预检+LLM复核 ${s.code_precheck_llm_review || 0} / 已审批直判 ${s.code_direct || 0} / 纯语义 ${s.llm_semantic || 0} / 视觉 ${s.llm_visual || 0}）
        ${opRules.length ? `<div style="max-height:140px;overflow:auto;margin-top:4px;">${itemsHtml}</div>` : ''}
        ${resp.can_manage && opRules.length ? `<button type="button" class="action" id="saveDirectRulesBtn" style="margin-top:4px;">保存管理员直判审批</button>` : ''}
      </div>
    `;
    const saveBtn = box.querySelector('#saveDirectRulesBtn');
    if (saveBtn) {
      saveBtn.addEventListener('click', async () => {
        const directIds = [...box.querySelectorAll('input[data-direct-rule]:checked')].map(el => el.getAttribute('data-direct-rule'));
        saveBtn.disabled = true;
        try {
          await api(`/standards/${encodeURIComponent(worksheet.id)}/execution-plan`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ direct_rule_ids: directIds }),
          });
          await loadStandardExecutionPlan(worksheet);
        } finally {
          saveBtn.disabled = false;
        }
      });
    }
  } catch (_err) {
    // Non-fatal: capability view is optional
  }
}

function handleTagUpdateWorksheetChange(event) {
  const worksheet = state.tagUpdateWorksheet;
  if (!worksheet) return;
  if (event.target.id === 'libraryMaterialType') {
    const container = els.managementBody.querySelector('#libraryRuleSheetsContainer');
    if (!container) return;
    if (event.target.value !== 'audit_rules' && !(event.target.value === '' && worksheet.initialType === 'audit_rules')) { container.hidden = true; return; }
    container.hidden = false;
    if (worksheet.status === 'idle' || worksheet.status === 'error') loadTagUpdateRuleSheets(worksheet);
  } else if (event.target.id === 'libraryRuleSheets') {
    worksheet.selected = [...(event.target.selectedOptions || [])].map(option => String(option.value));
    worksheet.dirty = true;
  }
}

function retryTagUpdateRuleSheets(event) {
  if (event.target.closest('[data-rule-sheets-retry]') && state.tagUpdateWorksheet) loadTagUpdateRuleSheets(state.tagUpdateWorksheet);
}

async function deleteSelectedDocuments() {
  const ids = [...state.selectedDocuments];
  if (!ids.length) return;
  const result = await api('/documents/batch-delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids }) });
  const failed = (result.items || []).filter(item => !item.success);
  state.selectedDocuments = new Set(failed.map(item => String(item.id)));
  showToast(t('partialFailure', { succeeded: result.succeeded || 0, failed: result.failed || 0 }), result.failed ? 'error' : 'success');
  await loadDocuments();
}

function isStandardReadyForBatch(standard) {
  if (!materialIsAvailable(standard)) return false;
  const ds = String(standard?.desensitization_status || '');
  return ds === 'ready' || ds === 'pending_review' || Boolean(standard?.desensitization_summary?.library_confirmed);
}

async function loadAllAccessibleStandardsForBatch() {
  const items = [];
  let page = 1;
  const pageSize = 100;
  while (true) {
    const payload = await api(`/standards?page=${page}&page_size=${pageSize}`);
    const batch = Array.isArray(payload?.items) ? payload.items : [];
    items.push(...batch);
    const total = Number(payload?.total) || 0;
    if (!batch.length || items.length >= total) break;
    page += 1;
  }
  return items;
}

function renderSelectedDocChipsHtml(docs, extraCount = 0) {
  const list = Array.isArray(docs) ? docs.filter(Boolean) : [];
  if (!list.length && !(extraCount > 0)) return '';
  const shown = list.slice(0, 4);
  const overflow = Math.max(0, list.length - shown.length) + Math.max(0, Number(extraCount) || 0);
  const chips = shown.map(doc => {
    const name = String(doc.file_name || doc.id || '');
    return `<span class="batch-doc-chip" title="${escapeHtml(name)}">${fileBadge(name)}<span class="batch-doc-chip-name">${escapeHtml(name)}</span></span>`;
  });
  if (overflow > 0) {
    chips.push(`<span class="batch-doc-chip is-more">+${overflow} 份</span>`);
  }
  return `<div class="batch-doc-chips">${chips.join('')}</div>`;
}

function renderBatchStandardsChecklistHtml(standards, preselectedSet) {
  if (!standards.length) {
    return `<p class="muted" role="alert">${escapeHtml(t('noAccessStandards'))}</p>`;
  }
  const readyCount = standards.filter(isStandardReadyForBatch).length;
  const rowsHtml = standards.map(std => {
    const id = String(std.id);
    const ready = isStandardReadyForBatch(std);
    const checked = ready && preselectedSet.has(id);
    const mType = String(std.material_type || 'reference');
    const isRules = mType === 'audit_rules';
    const dStatus = String(std.desensitization_status || '');
    const dTxt = ready ? '已脱敏' : (dStatus === 'preparing' ? '脱敏中' : (dStatus === 'failed' ? '脱敏失败' : '未脱敏'));
    const dCls = ready ? 'is-ready' : (dStatus === 'preparing' ? 'is-preparing' : (dStatus === 'failed' ? 'is-failed' : 'is-none'));
    return `
      <label class="batch-std-item${ready ? '' : ' is-disabled'}${checked ? ' is-checked' : ''}">
        <input type="checkbox" data-batch-std="${escapeHtml(id)}" data-material-type="${escapeHtml(mType)}" ${checked ? 'checked' : ''} ${ready ? '' : 'disabled'}>
        ${fileBadge(std.file_name)}
        <span class="batch-std-name" title="${escapeHtml(std.file_name)}">${escapeHtml(std.file_name)}</span>
        <span class="batch-std-type${isRules ? ' is-rules' : ''}">${escapeHtml(materialTypeLabel(mType))}</span>
        <span class="batch-std-status ${dCls}">${escapeHtml(dTxt)}</span>
      </label>
    `;
  }).join('');
  return `
    <div class="batch-standards-header">
      <div class="batch-standards-title">
        <span>共享检测标准库</span>
        <span class="batch-std-count-pill" id="batchStdCountLabel">已选 ${preselectedSet.size} / ${readyCount}</span>
      </div>
      <span class="batch-standards-actions">
        <button type="button" class="action" data-batch-std-select-all>全选可用</button>
        <button type="button" class="action" data-batch-std-clear>清空</button>
      </span>
    </div>
    <div class="batch-dialog-standards">${rowsHtml}</div>
  `;
}

function bindBatchStandardsChecklistEvents(container, readyCount, onChange) {
  if (!container || typeof container.addEventListener !== 'function') return;
  const updateHeaderAndNotify = () => {
    const allInputs = [...container.querySelectorAll('input[data-batch-std]')];
    allInputs.forEach(inp => {
      const row = inp.closest('.batch-std-item');
      if (row) row.classList.toggle('is-checked', Boolean(inp.checked));
    });
    const checkedInputs = allInputs.filter(inp => inp.checked);
    const countEl = container.querySelector('#batchStdCountLabel');
    if (countEl) {
      countEl.textContent = `已选 ${checkedInputs.length} / ${readyCount}`;
    }
    if (typeof onChange === 'function') onChange(checkedInputs);
  };
  container.addEventListener('click', event => {
    if (event.target.closest('[data-batch-std-select-all]')) {
      container.querySelectorAll('input[data-batch-std]:not(:disabled)').forEach(inp => { inp.checked = true; });
      updateHeaderAndNotify();
    } else if (event.target.closest('[data-batch-std-clear]')) {
      container.querySelectorAll('input[data-batch-std]').forEach(inp => { inp.checked = false; });
      updateHeaderAndNotify();
    }
  });
  container.addEventListener('change', event => {
    if (event.target.matches?.('input[data-batch-std], #batchAuditDeclarationCheck, #batchAuditResidualCheck, #batchConfirmDeclarationCheck, #batchConfirmResidualCheck')) {
      updateHeaderAndNotify();
    }
  });
  updateHeaderAndNotify();
}

function parseBatchCustomTerms(rawValue) {
  const parts = String(rawValue || '').split(/[\r\n,，;；、]+/).map(s => s.trim()).filter(Boolean);
  const invalidShort = parts.filter(s => s.length === 1 && s.charCodeAt(0) <= 127);
  if (invalidShort.length > 0) {
    return { error: `单个英文字母或数字「${invalidShort[0]}」过短，请输入至少 2 个字符（或单个汉字）`, terms: [] };
  }
  const terms = [...new Set(parts.filter(s => s.length >= 2 || (s.length === 1 && s.charCodeAt(0) > 127)))];
  return { error: '', terms };
}

async function openBatchDesensitizeDialog() {
  const selectedIds = [...state.selectedDocuments].map(String);
  if (!selectedIds.length || state.batchDialogBusy) return;
  const knownDocs = selectedIds.map(id => findDocument(id)).filter(Boolean);
  const nonBusyDocs = knownDocs.filter(d => !isDocBusy(d));
  const alreadyPreparedCount = nonBusyDocs.filter(d => isDocConfirmedDesensitized(d) || isDocAwaitingDesensConfirm(d)).length;
  const allAlreadyPrepared = nonBusyDocs.length > 0 && alreadyPreparedCount === nonBusyDocs.length && knownDocs.length === selectedIds.length;

  openManagementDialog('文档脱敏', '<p><span class="loading-inline">正在加载共享检测标准库…</span></p>', null, '开始脱敏');
  const dialogVersion = state.managementDialogVersion;
  els.managementSave.disabled = true;
  try {
    const standards = await loadAllAccessibleStandardsForBatch();
    if (dialogVersion !== state.managementDialogVersion) return;
    const readyStandards = standards.filter(isStandardReadyForBatch);
    const preselected = new Set(readyStandards.map(s => String(s.id)));
    const skipNote = alreadyPreparedCount > 0 && !allAlreadyPrepared
      ? `<div class="batch-skip-note">其中 ${alreadyPreparedCount} 份文档已处于「待确认」或「已脱敏」状态，默认自动跳过；如需重跑可勾选底部选项。</div>`
      : '';
    els.managementBody.innerHTML = `
      <div class="batch-dialog-root">
        <div class="batch-dialog-summary">
          <div class="batch-summary-head">
            <span class="batch-summary-title">已选 <strong>${selectedIds.length}</strong> 份文档执行本地自动脱敏</span>
            <span class="batch-stat-pill is-info">后台并行处理</span>
          </div>
          <div class="batch-summary-desc">自动擦除正文、表格及图片 OCR 检出的敏感信息，完成后可直接勾选提交审核或逐份核验。</div>
          ${renderSelectedDocChipsHtml(nonBusyDocs, Math.max(0, selectedIds.length - nonBusyDocs.length))}
          ${skipNote}
        </div>
        ${renderBatchStandardsChecklistHtml(standards, preselected)}
        <label class="batch-field-label">追加自定义敏感词<span class="batch-field-hint">（选填，换行或逗号分隔，跨全文、表格与嵌图擦除）</span>
          <textarea id="batchDesensCustomTerms" rows="2" placeholder="例如：某主机厂简称、保密车型项目号"></textarea>
        </label>
        <label class="batch-checkbox-line">
          <input type="checkbox" id="batchDesensForce" ${allAlreadyPrepared ? 'checked' : ''}>
          <span>对已处于「已脱敏 / 待确认」状态的文档重新执行脱敏</span>
        </label>
      </div>
    `;
    bindBatchStandardsChecklistEvents(els.managementBody, readyStandards.length, checkedInputs => {
      const hasRules = checkedInputs.some(inp => inp.dataset.materialType === 'audit_rules');
      if (!state.batchDialogBusy) {
        els.managementSave.disabled = !hasRules;
      }
    });
    state.managementAction = async () => {
      if (state.batchDialogBusy) return;
      const checkedInputs = [...els.managementBody.querySelectorAll('input[data-batch-std]:checked')];
      if (!checkedInputs.some(inp => inp.dataset.materialType === 'audit_rules')) {
        showToast(t('noReferenceMaterials'), 'error');
        return;
      }
      const rawTerms = els.managementBody.querySelector('#batchDesensCustomTerms')?.value || '';
      const parsedTerms = parseBatchCustomTerms(rawTerms);
      if (parsedTerms.error) {
        showToast(parsedTerms.error, 'error');
        return;
      }
      const force = Boolean(els.managementBody.querySelector('#batchDesensForce')?.checked);
      const standardIds = checkedInputs.map(inp => String(inp.dataset.batchStd));
      state.batchDialogBusy = true;
      els.managementSave.disabled = true;
      els.managementSave.classList?.add('is-loading');
      els.managementSave.textContent = '正在提交脱敏…';
      try {
        const result = await api('/documents/batch-desensitize', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ids: selectedIds,
            standard_ids: standardIds,
            custom_terms: parsedTerms.terms,
            force,
          }),
        });
        closeManagementDialog();
        await loadDocuments();
        const parts = [`已启动 ${Number(result.succeeded) || 0} 份文档后台脱敏`];
        if (Number(result.skipped) > 0) parts.push(`跳过 ${Number(result.skipped)} 份已脱敏/待确认文档`);
        if (Number(result.failed) > 0) {
          const firstErr = (result.items || []).find(it => !it.success)?.message || '';
          parts.push(`${Number(result.failed)} 份失败${firstErr ? `（${firstErr}）` : ''}`);
        }
        showToast(parts.join('，'), Number(result.failed) > 0 && !result.succeeded ? 'error' : 'success');
      } catch (error) {
        showToast(error.message, 'error');
      } finally {
        state.batchDialogBusy = false;
        if (dialogVersion === state.managementDialogVersion) {
          els.managementSave.classList?.remove('is-loading');
          els.managementSave.textContent = '开始脱敏';
          els.managementSave.disabled = false;
        }
      }
    };
  } catch (error) {
    if (dialogVersion !== state.managementDialogVersion) return;
    els.managementBody.innerHTML = `<p class="error-line" role="alert">${escapeHtml(error.message)}</p>`;
    showToast(error.message, 'error');
  }
}

async function openBatchConfirmDesensitizeDialog() {
  const selectedIds = [...state.selectedDocuments].map(String);
  if (!selectedIds.length || state.batchDialogBusy) return;
  const awaitingDocs = [];
  const confirmedDocs = [];
  const unknownIds = [];
  for (const id of selectedIds) {
    const doc = findDocument(id);
    if (!doc) {
      unknownIds.push(id);
    } else if (isDocBusy(doc)) {
      continue;
    } else if (isDocConfirmedDesensitized(doc)) {
      confirmedDocs.push(doc);
    } else if (isDocAwaitingDesensConfirm(doc)) {
      awaitingDocs.push(doc);
    }
  }
  const targetIds = [...awaitingDocs.map(d => String(d.id)), ...unknownIds];
  if (!targetIds.length) {
    await openBatchDesensitizeDialog();
    return;
  }

  const docsWithWarnings = awaitingDocs.filter(d => (Number(d.pending_residual_warning_count) || 0) > 0);
  const totalResidualWarnings = docsWithWarnings.reduce((sum, d) => sum + (Number(d.pending_residual_warning_count) || 0), 0);
  const warnNames = docsWithWarnings.slice(0, 3).map(d => `${d.file_name} (${d.pending_residual_warning_count}处)`).join('、');
  const pillsHtml = [
    awaitingDocs.length > 0 ? `<span class="batch-stat-pill is-pending">待确认 ${awaitingDocs.length} 份</span>` : '',
    confirmedDocs.length > 0 ? `<span class="batch-stat-pill is-ready">已确认 ${confirmedDocs.length} 份</span>` : '',
    unknownIds.length > 0 ? `<span class="batch-stat-pill is-info">跨页已选 ${unknownIds.length} 份</span>` : '',
  ].filter(Boolean).join('');

  const residualHtml = totalResidualWarnings > 0
    ? `
      <label class="batch-checkbox-line is-warn">
        <input type="checkbox" id="batchConfirmResidualCheck">
        <span>其中 ${docsWithWarnings.length} 份文档检出共 ${totalResidualWarnings} 处疑似敏感残留提示（${escapeHtml(warnNames)}${docsWithWarnings.length > 3 ? ' 等' : ''}），我已核实均为非敏感技术信息并确认放行。</span>
      </label>
    `
    : '';

  const bodyHtml = `
    <div class="batch-dialog-root">
      <div class="batch-dialog-summary">
        <div class="batch-summary-head">
          <span class="batch-summary-title">确认 <strong>${targetIds.length}</strong> 份文档已完成脱敏核验</span>
          <span class="batch-summary-pills">${pillsHtml}</span>
        </div>
        <div class="batch-summary-desc">确认后状态将更新为「已脱敏」，工具栏「提交审核」按钮随即启用。如需补充敏感词重跑，可<button type="button" class="action batch-inline-action" data-switch-redesensitize>重新执行脱敏</button>。</div>
        ${renderSelectedDocChipsHtml([...awaitingDocs, ...confirmedDocs], unknownIds.length)}
      </div>
      ${residualHtml}
      <label class="batch-checkbox-line">
        <input type="checkbox" id="batchConfirmDeclarationCheck">
        <span>我已按《脱敏数据规范》核实所选文档（或已点击文档行逐份预览核对），确认无未脱敏的客户/供应商名称、联系方式、个人签名及保密项目代号等敏感信息，确认完成脱敏。</span>
      </label>
    </div>
  `;

  openManagementDialog('确认完成脱敏', bodyHtml, null, '确认完成脱敏');
  const dialogVersion = state.managementDialogVersion;
  const syncConfirmBtn = () => {
    if (state.batchDialogBusy || dialogVersion !== state.managementDialogVersion) return;
    const declOk = Boolean(els.managementBody.querySelector('#batchConfirmDeclarationCheck')?.checked);
    const resOk = totalResidualWarnings === 0 || Boolean(els.managementBody.querySelector('#batchConfirmResidualCheck')?.checked);
    els.managementSave.disabled = !(declOk && resOk);
  };
  syncConfirmBtn();
  els.managementBody.querySelector('#batchConfirmDeclarationCheck')?.addEventListener('change', syncConfirmBtn);
  els.managementBody.querySelector('#batchConfirmResidualCheck')?.addEventListener('change', syncConfirmBtn);
  els.managementBody.querySelector('[data-switch-redesensitize]')?.addEventListener('click', () => {
    void openBatchDesensitizeDialog();
  });

  state.managementAction = async () => {
    if (state.batchDialogBusy) return;
    const declChecked = Boolean(els.managementBody.querySelector('#batchConfirmDeclarationCheck')?.checked);
    if (!declChecked) {
      showToast('请先勾选脱敏合规确认声明。', 'error');
      return;
    }
    const resChecked = Boolean(els.managementBody.querySelector('#batchConfirmResidualCheck')?.checked);
    if (totalResidualWarnings > 0 && !resChecked) {
      showToast('请先勾选疑似敏感残留放行确认，或点进文档消除残留告警。', 'error');
      return;
    }
    state.batchDialogBusy = true;
    els.managementSave.disabled = true;
    els.managementSave.classList?.add('is-loading');
    els.managementSave.textContent = '正在确认脱敏…';
    try {
      const result = await api('/documents/batch-confirm-desensitization', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ids: targetIds,
          acknowledged_declaration: true,
          acknowledged_residual_risks: totalResidualWarnings > 0 ? resChecked : true,
        }),
      });
      closeManagementDialog();
      await loadDocuments();
      if (!result.failed) {
        showToast(`已完成 ${Number(result.confirmed) || Number(result.succeeded) || 0} 份文档脱敏确认，现在可点击「提交审核」`, 'success');
      } else {
        const firstErr = (result.items || []).find(it => !it.success)?.message || '';
        showToast(
          `已确认 ${Number(result.confirmed) || 0} 份，${Number(result.failed)} 份失败${firstErr ? `：${firstErr}` : ''}`,
          Number(result.confirmed) > 0 ? 'info' : 'error',
        );
      }
    } catch (error) {
      showToast(error.message, 'error');
    } finally {
      state.batchDialogBusy = false;
      if (dialogVersion === state.managementDialogVersion) {
        els.managementSave.classList?.remove('is-loading');
        els.managementSave.textContent = '确认完成脱敏';
        syncConfirmBtn();
      }
    }
  };
}

async function openBatchAuditDialog() {
  const selectedIds = [...state.selectedDocuments].map(String);
  if (!selectedIds.length || state.batchDialogBusy) return;
  const confirmedDocs = [];
  const awaitingDocs = [];
  const unknownIds = [];
  const ineligibleDocs = [];
  for (const id of selectedIds) {
    const doc = findDocument(id);
    if (!doc) {
      unknownIds.push(id);
    } else if (isDocBusy(doc)) {
      ineligibleDocs.push(doc);
    } else if (isDocConfirmedDesensitized(doc)) {
      confirmedDocs.push(doc);
    } else if (isDocAwaitingDesensConfirm(doc)) {
      awaitingDocs.push(doc);
    } else {
      ineligibleDocs.push(doc);
    }
  }
  const eligibleIds = [
    ...confirmedDocs.map(d => String(d.id)),
    ...awaitingDocs.map(d => String(d.id)),
    ...unknownIds,
  ];
  if (!eligibleIds.length) {
    showToast('所选文档尚未完成脱敏，请先点击「脱敏」，或在上传时勾选「已脱敏文档」。', 'error');
    return;
  }

  const needsSignoff = awaitingDocs.length > 0 || unknownIds.length > 0;
  const docsWithWarnings = awaitingDocs.filter(d => (Number(d.pending_residual_warning_count) || 0) > 0);
  const totalResidualWarnings = docsWithWarnings.reduce((sum, d) => sum + (Number(d.pending_residual_warning_count) || 0), 0);
  const saveBtnText = '开始审核';

  openManagementDialog('提交审核', '<p><span class="loading-inline">正在加载共享检测标准库…</span></p>', null, saveBtnText);
  const dialogVersion = state.managementDialogVersion;
  els.managementSave.disabled = true;
  try {
    const standards = await loadAllAccessibleStandardsForBatch();
    if (dialogVersion !== state.managementDialogVersion) return;
    const readyStandards = standards.filter(isStandardReadyForBatch);
    const preselected = new Set(readyStandards.map(s => String(s.id)));
    const breakdownPills = [];
    if (confirmedDocs.length > 0) breakdownPills.push(`<span class="batch-stat-pill is-ready">已确认脱敏 ${confirmedDocs.length} 份</span>`);
    if (awaitingDocs.length > 0) breakdownPills.push(`<span class="batch-stat-pill is-pending">待确认脱敏 ${awaitingDocs.length} 份</span>`);
    if (unknownIds.length > 0) breakdownPills.push(`<span class="batch-stat-pill is-info">跨页已选 ${unknownIds.length} 份</span>`);
    const skipNote = ineligibleDocs.length > 0
      ? `<div class="batch-skip-note">另有 ${ineligibleDocs.length} 份未脱敏或处理中的文档（${escapeHtml(ineligibleDocs.slice(0, 3).map(d => d.file_name).join('、'))}${ineligibleDocs.length > 3 ? ' 等' : ''}）将自动跳过。</div>`
      : '';
    const declHtml = needsSignoff
      ? `
        <label class="batch-checkbox-line">
          <input type="checkbox" id="batchAuditDeclarationCheck">
          <span>我已按《脱敏数据规范》核实本次待确认脱敏文档及所选共享标准，确认无未脱敏的客户/供应商/联系方式/个人签名及保密项目代号等敏感信息，同意锁定脱敏副本并提交 AI 审核。</span>
        </label>
      `
      : '';
    const warnNames = docsWithWarnings.slice(0, 3).map(d => `${d.file_name} (${d.pending_residual_warning_count}处)`).join('、');
    const residualHtml = totalResidualWarnings > 0
      ? `
        <label class="batch-checkbox-line is-warn">
          <input type="checkbox" id="batchAuditResidualCheck">
          <span>其中 ${docsWithWarnings.length} 份文档检出共 ${totalResidualWarnings} 处疑似敏感残留提示（${escapeHtml(warnNames)}${docsWithWarnings.length > 3 ? ' 等' : ''}），我已核实均为非敏感技术信息并确认放行。</span>
        </label>
      `
      : '';

    els.managementBody.innerHTML = `
      <div class="batch-dialog-root">
        <div class="batch-dialog-summary">
          <div class="batch-summary-head">
            <span class="batch-summary-title">将提交 <strong>${eligibleIds.length}</strong> 份文档进入 AI 审核队列</span>
            <span class="batch-summary-pills">${breakdownPills.join('')}</span>
          </div>
          ${renderSelectedDocChipsHtml([...confirmedDocs, ...awaitingDocs], unknownIds.length)}
          ${skipNote}
        </div>
        ${renderBatchStandardsChecklistHtml(standards, preselected)}
        ${declHtml}
        ${residualHtml}
      </div>
    `;
    bindBatchStandardsChecklistEvents(els.managementBody, readyStandards.length, checkedInputs => {
      const hasRules = checkedInputs.some(inp => inp.dataset.materialType === 'audit_rules');
      const declOk = !needsSignoff || Boolean(els.managementBody.querySelector('#batchAuditDeclarationCheck')?.checked);
      const resOk = totalResidualWarnings === 0 || Boolean(els.managementBody.querySelector('#batchAuditResidualCheck')?.checked);
      if (!state.batchDialogBusy) {
        els.managementSave.disabled = !(hasRules && declOk && resOk);
      }
    });

    state.managementAction = async () => {
      if (state.batchDialogBusy) return;
      const checkedInputs = [...els.managementBody.querySelectorAll('input[data-batch-std]:checked')];
      if (!checkedInputs.some(inp => inp.dataset.materialType === 'audit_rules')) {
        showToast(t('noReferenceMaterials'), 'error');
        return;
      }
      const declChecked = Boolean(els.managementBody.querySelector('#batchAuditDeclarationCheck')?.checked);
      if (needsSignoff && !declChecked) {
        showToast('请先勾选脱敏合规声明后再提交审核。', 'error');
        return;
      }
      const resChecked = Boolean(els.managementBody.querySelector('#batchAuditResidualCheck')?.checked);
      if (totalResidualWarnings > 0 && !resChecked) {
        showToast('请先勾选疑似敏感残留放行确认，或先点进文档消除残留告警。', 'error');
        return;
      }
      const standardIds = checkedInputs.map(inp => String(inp.dataset.batchStd));
      state.batchDialogBusy = true;
      els.managementSave.disabled = true;
      els.managementSave.classList?.add('is-loading');
      els.managementSave.textContent = '正在启动审核…';
      try {
        const result = await api('/documents/batch-audit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ids: eligibleIds,
            standard_ids: standardIds,
            acknowledged_declaration: needsSignoff ? declChecked : false,
            acknowledged_residual_risks: totalResidualWarnings > 0 ? resChecked : (needsSignoff && declChecked),
          }),
        });
        const succeededSet = new Set((result.items || []).filter(it => it.success).map(it => String(it.id)));
        state.selectedDocuments = new Set([...state.selectedDocuments].map(String).filter(id => !succeededSet.has(id)));
        closeManagementDialog();
        await loadDocuments();
        if (Number(result.succeeded) > 0) {
          notifyCore(t('auditStarted'), 'success');
        }
        if (!result.failed) {
          showToast(`已启动 ${Number(result.succeeded) || 0} 份文档 AI 审核`, 'success');
        } else {
          const firstErr = (result.items || []).find(it => !it.success)?.message || '';
          showToast(
            `已启动 ${Number(result.succeeded) || 0} 份审核，${Number(result.failed)} 份未能启动${firstErr ? `：${firstErr}` : ''}`,
            Number(result.succeeded) > 0 ? 'info' : 'error',
          );
        }
      } catch (error) {
        showToast(error.message, 'error');
      } finally {
        state.batchDialogBusy = false;
        if (dialogVersion === state.managementDialogVersion) {
          els.managementSave.classList?.remove('is-loading');
          els.managementSave.textContent = saveBtnText;
          els.managementSave.disabled = false;
        }
      }
    };
  } catch (error) {
    if (dialogVersion !== state.managementDialogVersion) return;
    els.managementBody.innerHTML = `<p class="error-line" role="alert">${escapeHtml(error.message)}</p>`;
    showToast(error.message, 'error');
  }
}

async function deleteSelectedStandards() {
  await batchLibraryAction('delete');
}

function managementEvents(event) {
  const retryReport = event.target.closest('[data-retry-report-upload]');
  const retry = event.target.closest('[data-retry-standard-uploads]');
  if (retryReport) {
    retryReportUpload(Number(retryReport.dataset.retryReportUpload));
  } else if (retry) {
    state.retryingStandardUploads = true;
    uploadStandardFiles(state.lastStandardUploadFailures);
  }
}

function createMaterialDraft(payload) {
  return {
    draftId: String(payload.draft_id || ''),
    revision: Number(payload.revision) || 0,
    selectedCount: Number(payload.selected_count) || 0,
    attachmentIds: (payload.attachment_ids || []).map(String),
    attachmentCount: Number(payload.attachment_count) || 0,
    invalidSelectionCount: Number(payload.invalid_selection_count) || 0,
    invalidSelectionIds: (payload.invalid_selection_ids || []).map(String),
    invalidAttachmentCount: Number(payload.invalid_attachment_count) || 0,
    undesensitizedSelectedCount: Number(payload.undesensitized_selected_count) || 0,
    undesensitizedSelectedIds: (payload.undesensitized_selected_ids || []).map(String),
    undesensitizedSelectedNames: (payload.undesensitized_selected_names || []).map(String),
    canReuseDesensitization: Boolean(payload.can_reuse_desensitization),
    confirmedAttachmentIds: (payload.confirmed_attachment_ids || []).map(String),
    priorConfirmedBy: String(payload.prior_confirmed_by || ''),
    priorConfirmedAt: String(payload.prior_confirmed_at || ''),
    attachments: [],
    attachmentTotal: Number(payload.attachment_count) || 0,
    attachmentSelected: new Set(),
    failedAttachmentUploads: [],
  };
}

function auditSelectionPayload(draft) {
  return {
    draft_id: draft.draftId,
    revision: draft.revision,
    attachment_ids: [...draft.attachmentIds],
  };
}

function attachmentName(attachment) {
  return attachment.file_name || attachment.name || '';
}

function materialIsAvailable(item) {
  const status = String(item?.status || '').toLowerCase();
  const readStatus = String(item?.read_status || '').toLowerCase();
  return !['unavailable', 'deleted', 'missing'].includes(status)
    && !['unavailable', 'missing'].includes(readStatus);
}

function materialDraft() {
  return state.materialDrafts[state.setupDocumentId];
}

function setMaterialError(message, warning = false, actionsHtml = '') {
  if (actionsHtml && message) {
    els.materialError.innerHTML = `<div class="material-error-row"><span>${escapeHtml(message)}</span><div class="material-error-actions">${actionsHtml}</div></div>`;
  } else {
    els.materialError.textContent = message;
  }
  els.materialError.classList.toggle('warning', warning);
  els.materialError.hidden = !message;
}

function buildUndesensitizedSetupActions(count) {
  const btns = [];
  const busy = typeof state !== 'undefined' && Boolean(state.draftPending);
  if (typeof state !== 'undefined' && state.operations?.['library.manage']) {
    btns.push(`<button type="button" class="btn btn-sm btn-primary${busy ? ' is-loading' : ''}" data-setup-desens-selected${busy ? ' disabled' : ''}>${busy ? '正在脱敏编译…' : `一键脱敏所选资料（${Number(count)} 份）`}</button>`);
  }
  btns.push(`<button type="button" class="btn btn-sm" data-setup-remove-undesens${busy ? ' disabled' : ''}>取消勾选未脱敏资料</button>`);
  return btns.join('');
}

function buildInvalidSetupActions(count) {
  return `<button type="button" class="btn btn-sm btn-primary" data-setup-prune-invalid>移除失效资料（${Number(count)} 份）</button>`;
}

function renderMaterialSetup() {
  const document = findDocument(state.setupDocumentId);
  const draft = materialDraft();
  if (!document || !draft) return;
  els.setupReport.innerHTML = `
    ${fileBadge(document.file_name)}
    <span class="file-name" title="${escapeHtml(document.file_name)}">${escapeHtml(document.file_name)}</span>
  `;
  els.standardSelectionCount.textContent = t('selectedMaterials', { count: draft.selectedCount });
  els.materialClearSelection.disabled = draft.selectedCount === 0 || state.draftPending || state.materialLoading || state.auditStarting;
  const materialPage = state.materialPages[document.id] || {};
  const availableStandards = materialPage.items || [];
  const filteredTotal = Number(materialPage.total) || 0;
  els.standardChoices.innerHTML = availableStandards.map(renderMaterialStandardRow).join('');
  els.materialTable.hidden = filteredTotal === 0;
  els.materialStandardsEmpty.hidden = filteredTotal > 0;
  els.materialPager.hidden = filteredTotal === 0;
  if (filteredTotal === 0) els.materialStandardsEmpty.querySelector('h2').textContent = draft.invalidSelectionCount
    ? t('invalidMaterials', { count: draft.invalidSelectionCount })
    : (draft.total === 0 && !state.operations['library.manage'] ? t('noAccessStandards') : t('noStandards'));
  els.materialTagFilterMenu.innerHTML = renderMaterialTagFilterMenu();
  const activeTagFilters = state.materialTagIds.length + Number(state.materialUntagged);
  els.materialTagFilterButton.textContent = activeTagFilters ? `${t('tagFilter')} (${activeTagFilters})` : t('tagFilter');
  els.materialTagFilterButton.disabled = state.materialLoading || state.draftPending || state.auditStarting;
  els.attachmentChoices.innerHTML = draft.attachments.length
    ? draft.attachments.map(attachment => {
      const id = String(attachment.id || '');
      const available = materialIsAvailable(attachment);
      const included = draft.attachmentIds.includes(id);
      return `
        <div class="material-choice ${available ? '' : 'unavailable'}">
          <input type="checkbox" data-attachment-select="${escapeHtml(id)}" ${draft.attachmentSelected.has(id) ? 'checked' : ''} aria-label="${escapeHtml(t('selectDocument', { name: attachmentName(attachment) }))}">
          <span><span class="material-name">${escapeHtml(attachmentName(attachment))}</span><small>${escapeHtml(available ? t(included ? 'includedInAudit' : 'notIncludedInAudit') : t('unavailable'))}</small></span>
        </div>
      `;
    }).join('')
    : `<p class="material-empty">${escapeHtml(t('noAttachments'))}</p>`;
  els.attachmentUploadErrors.innerHTML = draft.failedAttachmentUploads.map((item, index) => `<div class="attachment-upload-error"><span>${escapeHtml(t('attachmentFileError', { name: item.file.name, message: item.error }))}</span>${item.retryable ? `<button type="button" class="action" data-retry-attachment-index="${index}">${escapeHtml(t('retry'))}</button>` : ''}</div>`).join('');
  els.attachmentUploadErrors.hidden = draft.failedAttachmentUploads.length === 0;
  const selectedUnavailable = draft.invalidSelectionCount > 0 || draft.invalidAttachmentCount > 0;
  const selectedUndesensitized = availableStandards.filter(item => {
    if (!item.selected) return false;
    const ds = String(item.desensitization_status || '');
    return ds !== 'ready' && ds !== 'pending_review' && !item.desensitization_summary?.library_confirmed;
  });
  const undesNames = selectedUndesensitized.length
    ? selectedUndesensitized.map(i => i.file_name)
    : (draft.undesensitizedSelectedNames || []);
  const undesCount = Math.max(selectedUndesensitized.length, Number(draft.undesensitizedSelectedCount) || 0);
  const undesActionsHtml = undesCount > 0 && typeof buildUndesensitizedSetupActions === 'function'
    ? buildUndesensitizedSetupActions(undesCount)
    : '';
  const invalidTotal = (Number(draft.invalidSelectionCount) || 0) + (Number(draft.invalidAttachmentCount) || 0);
  const invalidActionsHtml = invalidTotal > 0 && typeof buildInvalidSetupActions === 'function'
    ? buildInvalidSetupActions(invalidTotal)
    : '';
  if (state.materialLoadError) {
    const retryLoadHtml = '<button type="button" class="btn btn-sm btn-primary" data-setup-retry-load>重新加载共享资料</button>';
    setMaterialError(state.materialLoadError, false, retryLoadHtml);
  }
  else if (invalidTotal > 0) setMaterialError(t('invalidMaterials', { count: invalidTotal }), true, invalidActionsHtml);
  else if (undesCount > 0) setMaterialError(t('undesensitizedMaterialsBlocked', { names: undesNames.slice(0, 4).join('、') || `${undesCount} 份资料` }), true, undesActionsHtml);
  else if (selectedUnavailable) setMaterialError(t('unavailableMaterials'), true);
  else setMaterialError('');
  els.setupSelectionSummary.textContent = t('selectionSummary', { standards: draft.selectedCount, attachments: draft.attachmentIds.length });
  const unavailable = state.materialLoading || Boolean(state.materialLoadError);
  const confirmedAttSet = new Set((draft.confirmedAttachmentIds || []).map(String));
  const skipDesens = Boolean(draft.canReuseDesensitization)
    && (draft.attachmentIds || []).every(id => confirmedAttSet.has(String(id)));
  if (els.setupStepDesens) els.setupStepDesens.classList?.toggle('is-done', skipDesens);
  if (els.setupStepDesensLine) els.setupStepDesensLine.classList?.toggle('is-done', skipDesens);
  if (els.setupStepDesensNum) els.setupStepDesensNum.textContent = skipDesens ? '✓' : '2';
  if (els.setupStepDesensHint) {
    els.setupStepDesensHint.textContent = t(skipDesens ? 'desensStepReusedHint' : 'desensStepDefaultHint');
  }
  if (els.reopenDesensSetup) {
    els.reopenDesensSetup.hidden = !skipDesens;
    els.reopenDesensSetup.textContent = t('reopenDesensSetup');
    els.reopenDesensSetup.disabled = unavailable || Boolean(state.attachmentUploads) || state.auditStarting || state.draftPending;
  }
  if (!state.auditStarting && els.startConfiguredAudit) {
    els.startConfiguredAudit.textContent = t(skipDesens ? 'startDirectReaudit' : 'startConfiguredAudit');
  }
  els.addAttachmentButton.disabled = unavailable || state.auditStarting;
  els.attachmentInput.disabled = unavailable || state.auditStarting;
  els.startConfiguredAudit.disabled = unavailable || Boolean(state.attachmentUploads) || state.auditStarting || state.draftPending;
  els.standardChoices.querySelectorAll('input').forEach(input => { input.disabled = state.draftPending || unavailable || state.materialPageLoading || state.auditStarting; });
  const pageState = materialPage;
  const pageCount = Math.max(1, Math.ceil(filteredTotal / (pageState.page_size || 20)));
  els.materialPageLabel.textContent = t('pageOf', { page: pageState.page || 1, pages: pageCount });
  els.materialPrevious.disabled = (pageState.page || 1) <= 1 || state.materialLoading || state.draftPending;
  els.materialNext.disabled = (pageState.page || 1) >= pageCount || state.materialLoading || state.draftPending;
  els.materialPageSize.disabled = state.materialLoading || state.draftPending;
  const filteredSelectedCount = Number(pageState.filtered_selected_count) || 0;
  const selectableTotal = pageState.filtered_selectable_count != null ? Number(pageState.filtered_selectable_count) : filteredTotal;
  const selectableSelected = pageState.filtered_selectable_selected_count != null ? Number(pageState.filtered_selectable_selected_count) : filteredSelectedCount;
  const allSelectableSelected = selectableTotal > 0 && selectableSelected === selectableTotal;
  els.materialSelectPage.checked = allSelectableSelected;
  els.materialSelectPage.indeterminate = !allSelectableSelected && filteredSelectedCount > 0;
  els.materialSelectPage.disabled = filteredTotal === 0 || unavailable || state.materialPageLoading || state.draftPending || state.auditStarting;
  els.attachmentSelectionControls.hidden = draft.attachmentTotal === 0;
  const hasRetryableAttachment = draft.failedAttachmentUploads.some(item => item.retryable);
  els.attachmentRetryFailed.hidden = !hasRetryableAttachment;
  els.attachmentToolbar.hidden = draft.attachmentTotal === 0 && !hasRetryableAttachment;
  els.attachmentSelectAll.checked = draft.attachmentTotal > 0 && draft.attachments.length === draft.attachmentTotal
    && draft.attachments.every(item => draft.attachmentSelected.has(String(item.id)));
  els.attachmentSelectAll.disabled = draft.attachmentTotal === 0 || unavailable || state.attachmentUploads > 0;
  els.attachmentClearSelection.disabled = draft.attachmentSelected.size === 0 || state.attachmentUploads > 0;
  els.attachmentBatchDelete.disabled = draft.attachmentSelected.size === 0;
}

async function loadMaterialPage(page = 1) {
  const documentId = state.setupDocumentId;
  const draft = materialDraft();
  if (!draft) return;
  if (!draft.draftId) {
    if (typeof refreshMaterialDraft === 'function') {
      await refreshMaterialDraft();
    }
    return;
  }
  const requestVersion = ++state.materialRequestVersion;
  state.materialPageLoading = true;
  renderMaterialSetup();
  const params = new URLSearchParams({ draft_id: draft.draftId, page: String(page), page_size: String(state.materialPageSize || 20) });
  if (String(state.materialQuery || '').trim()) params.set('q', state.materialQuery.trim());
  if (state.materialUntagged) params.set('untagged', 'true');
  else state.materialTagIds.forEach(id => params.append('tag_ids', id));
  try {
    const payload = await api(`/documents/${encodeURIComponent(documentId)}/material-draft/standards?${params}`);
    if (!isCurrentPageRequest(requestVersion, state.materialRequestVersion, documentId, state.setupDocumentId)) return;
    if (state.materialLoadError) state.materialLoadError = '';
    state.materialPages[documentId] = payload;
    updateDraftCounts(draft, payload);
  } finally {
    if (requestVersion === state.materialRequestVersion && state.setupDocumentId === documentId) {
      state.materialPageLoading = false;
      renderMaterialSetup();
    }
  }
}

async function refreshMaterialDraft() {
  const documentId = state.setupDocumentId;
  const needMeta = !Array.isArray(state.tags) || (!state.tags.length && (!state.operations || !Object.keys(state.operations).length));
  let payload;
  if (needMeta) {
    const [draftRes, tagsRes, accessRes] = await Promise.all([
      api(`/documents/${encodeURIComponent(documentId)}/material-draft`, { method: 'POST' }),
      api('/tags').catch(() => ({ items: state.tags || [] })),
      api('/library/access').catch(() => ({ operations: state.operations || {} })),
    ]);
    payload = draftRes;
    if (state.setupDocumentId === documentId) {
      state.tags = tagsRes?.items || state.tags || [];
      state.operations = accessRes?.operations || state.operations || {};
    }
  } else {
    payload = await api(`/documents/${encodeURIComponent(documentId)}/material-draft`, { method: 'POST' });
  }
  if (state.setupDocumentId !== documentId) return null;
  state.materialLoadError = '';
  state.materialDrafts[documentId] = createMaterialDraft(payload);
  const draft = state.materialDrafts[documentId];
  await loadAllAttachments();
  if (state.setupDocumentId !== documentId) return draft;
  await loadMaterialPage(state.materialPages[documentId]?.page || 1);
  return draft;
}

async function loadAllAttachments() {
  const documentId = state.setupDocumentId;
  const draft = materialDraft();
  if (!draft) return;
  const requestVersion = ++state.attachmentRequestVersion;
  const attachments = [];
  let page = 1;
  let pageSize = 100;
  let total = 0;
  while (true) {
    const payload = await api(`/documents/${encodeURIComponent(documentId)}/attachments?page=${page}&page_size=${pageSize}`);
    if (!isCurrentPageRequest(requestVersion, state.attachmentRequestVersion, documentId, state.setupDocumentId)) return;
    const pageItems = payload.items || [];
    attachments.push(...pageItems);
    total = Number(payload.total) || 0;
    pageSize = Number(payload.page_size) || pageSize;
    if (!pageItems.length || attachments.length >= total) break;
    page = (Number(payload.page) || page) + 1;
  }
  draft.attachments = attachments;
  draft.attachmentTotal = total;
  draft.attachmentSelected = new Set([...draft.attachmentSelected].filter(id => attachments.some(item => String(item.id) === id)));
  renderMaterialSetup();
}

async function openMaterialSetup(documentId, queue = []) {
  const requestVersion = ++state.setupRequestVersion;
  state.setupDocumentId = documentId;
  state.setupQueue = queue.filter(id => id !== documentId);
  state.materialLoadError = '';
  state.materialLoading = true;
  els.addAttachmentButton.disabled = true;
  els.attachmentInput.disabled = true;
  els.startConfiguredAudit.disabled = true;
  clearTimeout(state.pollTimer);
  els.setupView.hidden = false;
  els.auditView.hidden = true;
  els.standardsView.hidden = true;
  els.page.classList.add('is-setup');
  state.view = 'audit';
  const cachedDraft = state.materialDrafts[documentId];
  if (cachedDraft) renderMaterialSetup();
  else {
    els.setupReport.textContent = findDocument(documentId)?.file_name || '';
    els.standardChoices.innerHTML = `<p class="material-empty"><span class="loading-inline">${escapeHtml(t('resultsLoading'))}</span></p>`;
    els.attachmentChoices.innerHTML = '';
  }
  try {
    const [draftPayload, tagsPayload, accessPayload] = await Promise.all([
      api(`/documents/${encodeURIComponent(documentId)}/material-draft`, { method: 'POST' }),
      api('/tags'),
      api('/library/access'),
    ]);
    if (requestVersion !== state.setupRequestVersion || state.setupDocumentId !== documentId) return;
    state.tags = tagsPayload.items || [];
    state.operations = accessPayload.operations || {};
    state.materialDrafts[documentId] = createMaterialDraft(draftPayload);
    await loadAllAttachments();
    if (requestVersion !== state.setupRequestVersion || state.setupDocumentId !== documentId) return;
    await loadMaterialPage(1);
    if (requestVersion !== state.setupRequestVersion || state.setupDocumentId !== documentId) return;
    state.materialLoading = false;
    renderMaterialSetup();
  } catch (error) {
    if (requestVersion !== state.setupRequestVersion || state.setupDocumentId !== documentId) return;
    state.materialLoadError = t('materialsLoadFailed', { message: error.message });
    state.materialLoading = false;
    if (!state.materialDrafts[documentId]) state.materialDrafts[documentId] = createMaterialDraft({});
    renderMaterialSetup();
  }
}

function changeMaterialSelection(event) {
  const input = event.target.closest('[data-material-kind]');
  if (!input) return;
  const draft = materialDraft();
  const id = input.dataset.id;
  patchMaterialDraft({ [input.checked ? 'add_ids' : 'remove_ids']: [id] }, async result => {
    draft.revision = result.revision; draft.selectedCount = Number(result.selected_count ?? draft.selectedCount);
    await loadMaterialPage(state.materialPages[state.setupDocumentId]?.page || 1);
  });
}

async function patchMaterialDraft(change, onSuccess) {
  const documentId = state.setupDocumentId;
  const draft = state.materialDrafts[documentId];
  if (!draft || state.draftPending) return;
  state.draftPending = true;
  renderMaterialSetup();
  try {
    const result = await api(`/documents/${encodeURIComponent(documentId)}/material-draft`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ draft_id: draft.draftId, revision: draft.revision, ...change }) });
    if (state.setupDocumentId !== documentId || state.materialDrafts[documentId] !== draft) return;
    draft.revision = result.revision;
    updateDraftCounts(draft, result);
    await onSuccess?.(result, draft, documentId);
  } catch (error) {
    if (state.setupDocumentId === documentId) await handleDraftError(error, documentId);
  } finally {
    state.draftPending = false;
    if (state.setupDocumentId === documentId) renderMaterialSetup();
  }
}

async function handleDraftError(error, documentId = state.setupDocumentId) {
  if (error.status === 409) {
    try { if (state.setupDocumentId === documentId) await refreshMaterialDraft(); showToast(t('conflictReloaded'), 'error'); }
    catch (refreshError) { setMaterialError(t('materialsLoadFailed', { message: refreshError.message })); }
  } else setMaterialError(t('operationFailed', { message: error.message }));
}

async function updateMaterialFilterSelection(selected) {
  const page = state.materialPages[state.setupDocumentId];
  if (!page?.total || state.draftPending || state.materialPageLoading) return;
  const filter = { q: String(state.materialQuery || '').trim(), tag_ids: state.materialUntagged ? [] : [...state.materialTagIds], untagged: Boolean(state.materialUntagged) };
  await patchMaterialDraft(materialFilterSelectionChange(filter, selected), () => loadMaterialPage(page.page || 1));
}

async function uploadReportAttachments(fileList) {
  const documentId = state.setupDocumentId;
  const draft = state.materialDrafts[documentId];
  if (!draft || state.materialLoading || state.materialLoadError || state.auditStarting) return;
  const { accepted: files, rejected } = partitionUploadFiles(fileList);
  state.attachmentUploads += files.length;
  if (els && els.cancelSetup) els.cancelSetup.disabled = true;
  if (els && els.setupBack) els.setupBack.disabled = true;
  if (els && els.startConfiguredAudit) els.startConfiguredAudit.disabled = true;
  if (files.length && els && els.addAttachmentButton) {
    els.addAttachmentButton.disabled = true;
    els.addAttachmentButton.classList?.add('is-loading');
    if (typeof t === 'function') els.addAttachmentButton.textContent = t('uploadingButton');
  }
  const failed = rejected.map(file => ({ file, error: t('unsupportedStandard'), retryable: false }));
  const previousFailures = draft.failedAttachmentUploads.filter(item => !files.includes(item.file) && !rejected.includes(item.file));
  try {
    for (const file of files) {
      const form = new FormData();
      form.append('file', file);
      try {
        const attachment = await api(`/documents/${encodeURIComponent(documentId)}/attachments`, {
          method: 'POST', body: form,
        });
        if (attachment.id && !draft.attachmentIds.includes(String(attachment.id))) draft.attachmentIds.push(String(attachment.id));
      } catch (error) {
        failed.push({ file, error: error.message, retryable: true });
      }
    }
    draft.failedAttachmentUploads = [...previousFailures, ...failed];
    await loadAllAttachments();
    if (failed.length) setMaterialError(t('partialFailure', { succeeded: files.length - failed.length, failed: failed.length }));
  } finally {
    state.attachmentUploads -= files.length;
    if (els && els.cancelSetup) els.cancelSetup.disabled = state.attachmentUploads > 0;
    if (els && els.setupBack) els.setupBack.disabled = state.attachmentUploads > 0;
    if (state.attachmentUploads <= 0 && els && els.addAttachmentButton) {
      els.addAttachmentButton.classList?.remove('is-loading');
      if (typeof t === 'function') els.addAttachmentButton.textContent = t('addAttachment');
    }
    if (state.setupDocumentId === documentId) {
      renderMaterialSetup();
      if (els && els.startConfiguredAudit) {
        els.startConfiguredAudit.disabled = Boolean(state.materialLoadError) || state.attachmentUploads > 0;
      }
    }
  }
}

async function removeReportAttachment(attachmentId) {
  const documentId = state.setupDocumentId;
  const draft = state.materialDrafts[documentId];
  if (!draft || state.materialLoading || state.materialLoadError || state.auditStarting) return;
  state.attachmentUploads += 1;
  els.cancelSetup.disabled = true;
  els.setupBack.disabled = true;
  els.startConfiguredAudit.disabled = true;
  try {
    const result = await api(`/documents/${encodeURIComponent(documentId)}/attachments/batch-delete`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: [attachmentId] }) });
    const failed = (result.items || []).filter(item => !item.success);
    if (!failed.length) draft.attachmentIds = draft.attachmentIds.filter(id => id !== String(attachmentId));
    else draft.removeError = failed[0].message || t('attachmentRemoveFailed', { message: failed[0].error_code || '' });
    await loadAllAttachments();
    if (!failed.length) showToast(t('attachmentDeleted'), 'success');
  } catch (error) {
    draft.removeError = t('attachmentRemoveFailed', { message: error.message });
  } finally {
    state.attachmentUploads -= 1;
    els.cancelSetup.disabled = state.attachmentUploads > 0;
    els.setupBack.disabled = state.attachmentUploads > 0;
    if (state.setupDocumentId === documentId) {
      renderMaterialSetup();
      els.startConfiguredAudit.disabled = Boolean(state.materialLoadError) || state.attachmentUploads > 0;
      if (draft.removeError) {
        setMaterialError(draft.removeError);
        delete draft.removeError;
      }
    }
  }
}

async function deleteSelectedAttachments() {
  const draft = materialDraft();
  const ids = [...draft.attachmentSelected];
  if (!ids.length) return;
  try {
    const result = await api(`/documents/${encodeURIComponent(state.setupDocumentId)}/attachments/batch-delete`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids }) });
    const succeededIds = (result.items || []).filter(item => item.success).map(item => String(item.id));
    const failed = (result.items || []).filter(item => !item.success);
    draft.attachmentIds = draft.attachmentIds.filter(id => !succeededIds.includes(id));
    draft.attachmentSelected = new Set(failed.map(item => String(item.id)));
    await loadAllAttachments();
    showToast(t('partialFailure', { succeeded: result.succeeded || 0, failed: result.failed || 0 }), result.failed ? 'error' : 'success');
  } catch (error) { setMaterialError(t('attachmentRemoveFailed', { message: error.message })); }
}

async function retryFailedAttachments() {
  const draft = materialDraft();
  const failed = (draft?.failedAttachmentUploads || []).filter(item => item.retryable);
  await uploadReportAttachments(failed.map(item => item.file));
}

async function retryAttachmentUpload(index) {
  const draft = materialDraft();
  const failed = draft?.failedAttachmentUploads[index];
  if (failed?.retryable) await uploadReportAttachments([failed.file]);
}

async function desensitizeSetupStandards(standardIds) {
  const ids = [...new Set((standardIds || []).map(String).filter(Boolean))];
  if (!ids.length || state.draftPending || state.auditStarting) return;
  state.draftPending = true;
  renderMaterialSetup();
  showToast(`正在本地脱敏并编译 ${ids.length} 份共享资料…`, 'info');
  try {
    await api('/standards/desensitization/backfill', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ standard_ids: ids, sync: true }),
    });
    state.draftPending = false;
    await loadMaterialPage(state.materialPages[state.setupDocumentId]?.page || 1);
    showToast('已完成共享资料脱敏与编译，可继续进入脱敏确认', 'success');
  } catch (error) {
    state.draftPending = false;
    renderMaterialSetup();
    showToast(error.message, 'error');
  }
}

async function pruneInvalidSelections({ andProceed = false } = {}) {
  const draft = materialDraft();
  if (!draft || state.draftPending || state.auditStarting) return;
  if (draft.invalidAttachmentCount > 0 && Array.isArray(draft.attachments)) {
    const validAttIds = new Set(draft.attachments.filter(materialIsAvailable).map(a => String(a.id)));
    draft.attachmentIds = (draft.attachmentIds || []).filter(id => validAttIds.has(String(id)));
    draft.invalidAttachmentCount = 0;
  }
  const invalidStdIds = [...new Set((draft.invalidSelectionIds || []).map(String).filter(Boolean))];
  if (invalidStdIds.length > 0) {
    await patchMaterialDraft(
      { remove_ids: invalidStdIds },
      () => loadMaterialPage(state.materialPages[state.setupDocumentId]?.page || 1),
    );
  } else if (draft.invalidSelectionCount > 0) {
    await refreshMaterialDraft();
  } else {
    renderMaterialSetup();
  }
  const refreshed = materialDraft();
  if (refreshed && !refreshed.invalidSelectionCount && !refreshed.invalidAttachmentCount) {
    showToast('已移除失效的历史资料，保留当前有效选择', 'success');
    if (andProceed) {
      await startConfiguredAudit();
    }
  }
}

async function clearMaterialSelection() {
  await patchMaterialDraft({ clear: true }, () => loadMaterialPage(state.materialPages[state.setupDocumentId]?.page || 1));
}

async function startConfiguredAudit(options) {
  const forceDesensitize = Boolean(options && typeof options === 'object' && options.forceDesensitize === true);
  const draft = materialDraft();
  if (!draft || state.materialLoading || state.materialLoadError || state.attachmentUploads || state.auditStarting || state.draftPending) return;
  const documentId = state.setupDocumentId;
  if (draft.invalidSelectionCount || draft.invalidAttachmentCount) {
    const invalidTotal = (Number(draft.invalidSelectionCount) || 0) + (Number(draft.invalidAttachmentCount) || 0);
    const msg = t('invalidMaterials', { count: invalidTotal });
    const actionsHtml = typeof buildInvalidSetupActions === 'function' ? buildInvalidSetupActions(invalidTotal) : '';
    setMaterialError(msg, false, actionsHtml);
    if (typeof showConfirm === 'function' && els.confirmDialog) {
      showConfirm(`${msg}是否自动移除这些失效资料，并按当前勾选的有效资料继续执行？`, () => pruneInvalidSelections({ andProceed: true }));
    } else if (typeof showToast === 'function') {
      showToast(msg, 'error');
    }
    return;
  }
  const pageItems = (state.materialPages && state.materialPages[documentId]?.items) || [];
  const undesensitizedOnPage = pageItems.filter(item => {
    if (!item.selected) return false;
    const ds = String(item.desensitization_status || '');
    return ds !== 'ready' && ds !== 'pending_review' && !item.desensitization_summary?.library_confirmed;
  });
  const totalUndesCount = Math.max(undesensitizedOnPage.length, Number(draft.undesensitizedSelectedCount) || 0);
  if (totalUndesCount > 0) {
    const names = (undesensitizedOnPage.length ? undesensitizedOnPage.map(i => i.file_name) : (draft.undesensitizedSelectedNames || []))
      .slice(0, 4).join('、') || `${totalUndesCount} 份资料`;
    const msg = t('undesensitizedMaterialsBlocked', { names });
    const actionsHtml = typeof buildUndesensitizedSetupActions === 'function' ? buildUndesensitizedSetupActions(totalUndesCount) : '';
    setMaterialError(msg, false, actionsHtml);
    showToast(msg, 'error');
    return;
  }
  const confirmedAttSet = new Set((draft.confirmedAttachmentIds || []).map(String));
  const skipDesens = !forceDesensitize
    && Boolean(draft.canReuseDesensitization)
    && (draft.attachmentIds || []).every(id => confirmedAttSet.has(String(id)));
  state.auditStarting = true;
  els.cancelSetup.disabled = true;
  els.setupBack.disabled = true;
  if (els.reopenDesensSetup) els.reopenDesensSetup.disabled = true;
  els.startConfiguredAudit.disabled = true;
  els.startConfiguredAudit.textContent = t(skipDesens ? 'startingDirectReaudit' : 'startingAudit');
  els.startConfiguredAudit.classList?.add('is-loading');
  try {
    const bodyJson = skipDesens
      ? JSON.stringify({ ...auditSelectionPayload(draft), auto_start_if_confirmed: true })
      : (forceDesensitize
        ? JSON.stringify({ ...auditSelectionPayload(draft), force_desensitize: true })
        : JSON.stringify(auditSelectionPayload(draft)));
    const prepResp = await api(`/documents/${encodeURIComponent(documentId)}/desensitization/prepare`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: bodyJson,
    });
    delete state.materialDrafts[documentId];
    state.auditStarting = false;
    els.cancelSetup.disabled = false;
    els.setupBack.disabled = false;
    if (els.reopenDesensSetup) els.reopenDesensSetup.disabled = false;
    const remainingQueue = [...(state.setupQueue || [])];
    state.setupQueue = [];
    if (prepResp && prepResp.reused_confirmation && prepResp.status === 'running') {
      showToast(t('reauditStartedReusedDesens'), 'success');
      notifyCore(t('auditStarted'), 'success');
      await loadDocuments();
      if (remainingQueue.length > 0 && typeof openMaterialSetup === 'function') {
        await openMaterialSetup(remainingQueue[0], remainingQueue.slice(1));
      } else {
        switchView('audit');
      }
      return;
    }
    void loadDocuments();
    if (typeof desensCtrl !== 'undefined' && desensCtrl?.openConfirmWorkbench) {
      await desensCtrl.openConfirmWorkbench(documentId, remainingQueue);
    } else {
      switchView('audit');
    }
  } catch (error) {
    if (state.setupDocumentId === documentId) {
      setMaterialError(t('setupSavedFailed', { message: error.message }));
    }
  } finally {
    state.auditStarting = false;
    els.cancelSetup.disabled = false;
    els.setupBack.disabled = false;
    if (els.reopenDesensSetup) els.reopenDesensSetup.disabled = false;
    els.startConfiguredAudit.classList?.remove('is-loading');
    const latestDraft = state.materialDrafts?.[documentId];
    const latestSkip = !forceDesensitize
      && Boolean(latestDraft?.canReuseDesensitization)
      && (latestDraft?.attachmentIds || []).every(id => new Set((latestDraft?.confirmedAttachmentIds || []).map(String)).has(String(id)));
    els.startConfiguredAudit.textContent = t(latestSkip ? 'startDirectReaudit' : 'startConfiguredAudit');
    if (state.setupDocumentId === documentId) {
      els.startConfiguredAudit.disabled = Boolean(state.materialLoadError);
    }
  }
}

function cancelMaterialSetup() {
  if (state.attachmentUploads || state.auditStarting) return;
  state.setupRequestVersion += 1;
  state.setupQueue = [];
  state.setupDocumentId = '';
  switchView('audit');
}

async function startAudit(documentId) {
  await openMaterialSetup(documentId);
}

async function retryAudit(documentId, incompleteOnly = false) {
  try {
    const bodyObj = incompleteOnly
      ? { retry: true, retry_incomplete_projects: true }
      : { retry: true };
    if (typeof findDocument === 'function') {
      const doc = findDocument(documentId);
      if (doc?.has_confirmation_receipt) {
        try {
          const recResp = await api(`/documents/${encodeURIComponent(documentId)}/desensitization/receipt`);
          if (recResp?.receipt?.confirmation_id) {
            bodyObj.confirmation_id = recResp.receipt.confirmation_id;
          }
        } catch (_) {
          // Let backend enforce confirmation gate cleanly
        }
      }
    }
    await api(`/documents/${encodeURIComponent(documentId)}/audit`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(bodyObj),
    });
    showToast(t('auditStarted'), 'success');
    notifyCore(t('auditStarted'), 'success');
    await loadDocuments();
    if (incompleteOnly && state.currentProgressId === documentId) {
      await fetchDocumentProgress(documentId, { silent: false });
    }
  } catch (error) {
    if (error.status === 409 && String(error.message || '').includes('脱敏')) {
      showToast(error.message, 'info');
      if (typeof openMaterialSetup === 'function') await openMaterialSetup(documentId);
      return;
    }
    showToast(t('auditFailed', { message: error.message }), 'error');
  }
}

async function deleteDocument(documentId) {
  showConfirm(t('confirmDeleteMany', { count: 1 }), async () => {
    const result = await api('/documents/batch-delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: [documentId] }) });
    if ((result.items || []).some(item => item.success)) state.selectedDocuments.delete(String(documentId));
    showToast(t('partialFailure', { succeeded: result.succeeded || 0, failed: result.failed || 0 }), result.failed ? 'error' : 'success');
    await loadDocuments();
  });
}

function downloadDocumentArtifact(documentId, artifact) {
  const document = state.items.find(item => item.id === documentId);
  if (!document) return;
  const available = artifact === 'desensitized' && document.actions?.includes('preview_desensitized');
  const url = serverUrl(document.urls?.desensitized);
  if (!available || !url) {
    showToast(t('previewUnavailable'), 'error');
    return;
  }
  window.open(url, '_blank', 'noopener');
}

function openInlineReport(documentId) {
  const document = state.items.find(item => String(item.id) === String(documentId));
  const url = reportPreviewUrl(document);
  if (!document?.actions?.includes('view_result') || !url) {
    showToast(t('reportNotReady'), 'error');
    return;
  }
  window.open(url, '_blank', 'noopener');
}

function verdictLabel(verdict) {
  return {
    PASS: t('verdictPass'),
    FAIL: t('verdictFail'),
    REVIEW: t('verdictReview'),
    NA: t('verdictNA'),
  }[verdict] || verdict;
}

function evidenceUrl(documentId, image) {
  if (!image) return '';
  const name = String(image).split('/').pop();
  return `${apiBase()}/documents/${encodeURIComponent(documentId)}/evidence/${encodeURIComponent(name)}`;
}

function renderResults(payload, auditPdfUrl = '') {
  const incomplete = payload.completion_status === 'needs_review';
  const docxPageNotice = ['.docx', '.doc', '.wps'].some(ext => String(payload.file_name || '').toLowerCase().endsWith(ext))
    ? `<p class="muted">${escapeHtml(t('docxPageNotice'))}</p>` : '';
  const counts = payload.counts || {};
  const findings = [...(payload.findings || []), ...(payload.review_findings || [])];
  const rows = (payload.results || []).map(item => {
    const verdict = String(item.verdict || '').toUpperCase();
    const rawTitle = String(item.title || item.name || '');
    const displayTitle = rawTitle.replace(/[；;]\s*工作表[：:][^；;）)]+/g, '').trim();
    const stripInternalEv = value => String(value || '')
      .replace(/\s*(?:证据|Evidence)[：:]\s*EV-[A-Za-z0-9_-]+(?:\s*[,，、]\s*EV-[A-Za-z0-9_-]+)*[。.;；]?/g, '')
      .trim();
    const detail = [stripInternalEv(item.problem || item.reason), stripInternalEv(item.suggestion)].filter(Boolean).join(' ／ ');
    const located = findings.filter(finding => finding.rule === item.rule && finding.page);
    const pages = (located.length ? located : [item]).map(finding => {
      const raw = String(finding.page || '').trim();
      const page = /^(?:第\s*)?([1-9][0-9]*)(?:\s*页)?$/.exec(raw)?.[1];
      const label = [finding.id, page ? t('pageValue', { page }) : raw].filter(Boolean).join(' · ');
      return page && auditPdfUrl
        ? `<a href="${escapeHtml(auditPdfUrl)}#page=${page}" target="_blank" rel="noopener" title="${escapeHtml(finding.title || '')}">${escapeHtml(label)}</a>`
        : escapeHtml(label);
    }).join('<br>');
    const imageUrl = evidenceUrl(payload.document_id, item.image);
    const evidenceCell = imageUrl
      ? `<a href="${imageUrl}" target="_blank" rel="noopener"><img class="evidence-thumb" src="${imageUrl}" alt="${escapeHtml(t('colEvidence'))}"></a>`
      : escapeHtml(t('evidenceMissing'));
    return `
      <tr>
        <td class="rule-cell">${escapeHtml(item.rule)}</td>
        <td>${escapeHtml(displayTitle)}</td>
        <td><span class="verdict verdict-${verdict.toLowerCase()}">${escapeHtml(verdictLabel(verdict))}</span></td>
        <td>${pages}</td>
        <td class="detail-cell">${escapeHtml(detail || '')}</td>
        <td class="evidence-cell">${evidenceCell}</td>
      </tr>
    `;
  }).join('');
  const overview = t('resultsOverview', {
    verdict: payload.verdict || '',
    pass: counts.PASS || 0,
    fail: counts.FAIL || 0,
    review: counts.REVIEW || 0,
    na: counts.NA || 0,
  });
  const isPass = payload.verdict === '通过' && !incomplete;
  const tel = payload.telemetry;
  let telemetryBar = '';
  if (tel && typeof tel === 'object') {
    const indexLabels = {
      full: '全文解析',
      toc_anchored_fast: '目录快速定位',
      local_toc_fast_path: '目录快速定位',
      skeleton: '分段骨架解析',
      cached: '缓存复用',
    };
    const crossPlanLabels = {
      deterministic_lean_plan: '规则自动编组',
      llm_plan: '智能规划',
      single_item_fast_path: '单项目快路径',
      local_single_project_fast_path: '单项目快路径',
      local_multi_project_fast_path: '本地自动汇总',
      skipped: '无需跨项',
    };
    const pieces = [];
    if (typeof tel.elapsed_seconds === 'number') pieces.push(`审核耗时 ${formatDurationHuman(tel.elapsed_seconds)}`);
    else if (typeof tel.llm_cumulative_seconds === 'number') pieces.push(`AI 累计耗时 ${formatDurationHuman(tel.llm_cumulative_seconds)}`);
    if (typeof tel.total_tokens === 'number' && tel.total_tokens > 0) {
      const pct = typeof tel.cache_hit_ratio === 'number' ? `（缓存命中 ${(tel.cache_hit_ratio * 100).toFixed(1)}%）` : '';
      pieces.push(`Token 用量 ${tel.total_tokens.toLocaleString()}${pct}`);
    }
    if (typeof tel.cost_usd === 'number' && tel.cost_usd > 0) pieces.push(`预估费用 $${tel.cost_usd.toFixed(4)}`);
    if (tel.precheck?.active_operators?.length) pieces.push(`自动预检 ${tel.precheck.active_operators.length} 项`);
    if (tel.index_mode) pieces.push(`解析模式：${indexLabels[tel.index_mode] || tel.index_mode}`);
    if (tel.cross_plan_mode) pieces.push(`跨项核查：${crossPlanLabels[tel.cross_plan_mode] || tel.cross_plan_mode}`);
    if (pieces.length) {
      telemetryBar = `<p class="muted result-telemetry" style="font-size:12px;margin:4px 0 8px;">执行摘要：${escapeHtml(pieces.join(' · '))}</p>`;
    }
  }
  return `
    <p class="result-overview ${isPass ? 'ok' : 'bad'}">${escapeHtml(overview)}</p>
    ${docxPageNotice}
    ${telemetryBar}
    ${incomplete ? `<p class="result-incomplete-note">${escapeHtml(t('incompleteNoFindings'))}</p>` : ''}
    <table class="result-table">
      <thead>
        <tr>
          <th>${escapeHtml(t('colRule'))}</th>
          <th>${escapeHtml(t('colCheck'))}</th>
          <th>${escapeHtml(t('colVerdict'))}</th>
          <th>${escapeHtml(t('colPage'))}</th>
          <th>${escapeHtml(t('colDetail'))}</th>
          <th>${escapeHtml(t('colEvidence'))}</th>
        </tr>
      </thead>
      <tbody>${rows}</tbody>
    </table>
  `;
}

function renderActualMaterials(payload) {
  const snapshot = payload?.snapshot;
  if (!snapshot || typeof snapshot !== 'object') {
    els.resultMaterials.innerHTML = `<h3>${escapeHtml(t('resultMaterialsTitle'))}</h3><p>${escapeHtml(t('resultMaterialsUnavailable'))}</p>`;
    return;
  }
  const entries = [];
  if (snapshot.rules && typeof snapshot.rules === 'object' && snapshot.rules.selection_mode !== 'authorized_documents') {
    for (const pack of Array.isArray(snapshot.rules.packs) ? snapshot.rules.packs : []) {
      const packName = String(pack?.pack || '').trim();
      if (packName && packName !== 'role-selected') {
        entries.push({ name: packName, source: t('rulePackSource') });
      }
    }
  }
  for (const item of Array.isArray(snapshot.materials) ? snapshot.materials : []) {
    if (!item || typeof item !== 'object') continue;
    const sourceLabels = {
      report_attachment: t('attachmentSource'),
      shared_standard: t('standardsSource'),
    };
    entries.push({
      name: item.filename || item.reference_id || '',
      source: sourceLabels[item.source] || item.source || '',
    });
  }
  const recordedEntries = entries.filter(item => item.name);
  els.resultMaterials.innerHTML = `
    <h3>${escapeHtml(t('resultMaterialsTitle'))}</h3>
    ${recordedEntries.length
      ? `<ul>${recordedEntries.map(item => `<li>${escapeHtml(item.name)}${item.source ? ` · ${escapeHtml(item.source)}` : ''}</li>`).join('')}</ul>`
      : `<p>${escapeHtml(t('resultMaterialsEmpty'))}</p>`}
  `;
}

async function loadCurrentMaterials(documentId) {
  const requestVersion = ++state.currentMaterialsRequestVersion;
  els.resultMaterials.innerHTML = `<h3>${escapeHtml(t('resultMaterialsTitle'))}</h3><p>${escapeHtml(t('resultMaterialsLoading'))}</p>`;
  try {
    const payload = await api(`/documents/${encodeURIComponent(documentId)}/materials`);
    if (requestVersion !== state.currentMaterialsRequestVersion
      || state.currentResultId !== documentId || els.resultModal.hidden) return;
    const currentDocument = state.items.find(item => item.id === documentId);
    state.currentMaterials = { ...payload, document_id: documentId, audit_status: currentDocument?.status || '' };
    renderActualMaterials(payload);
  } catch (_) {
    if (requestVersion === state.currentMaterialsRequestVersion
      && state.currentResultId === documentId && !els.resultModal.hidden) {
      els.resultMaterials.innerHTML = `<h3>${escapeHtml(t('resultMaterialsTitle'))}</h3><p>${escapeHtml(t('resultMaterialsEmpty'))}</p>`;
    }
  }
}

function formatDurationHuman(seconds) {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return '';
  const val = Math.max(0, Number(seconds));
  if (val < 1) return `${val.toFixed(2)}s`;
  if (val < 60) return `${val.toFixed(1)}s`;
  const mins = Math.floor(val / 60);
  const secs = Math.floor(val % 60);
  if (mins < 60) return `${mins}m ${String(secs).padStart(2, '0')}s`;
  const hrs = Math.floor(mins / 60);
  return `${hrs}h ${String(mins % 60).padStart(2, '0')}m`;
}

function stopProgressTimers() {
  if (state.progressPollTimer) {
    clearTimeout(state.progressPollTimer);
    state.progressPollTimer = null;
  }
  if (state.progressTickTimer) {
    clearInterval(state.progressTickTimer);
    state.progressTickTimer = null;
  }
}

function closeProgressModal() {
  stopProgressTimers();
  state.currentProgressId = '';
  state.progressLastPayload = null;
  state.progressRequestVersion += 1;
  if (els.progressModal) els.progressModal.hidden = true;
  if (!els.auditView?.hidden && state.items.some(item => item.status === 'running' || item.status === 'preparing')) {
    clearTimeout(state.pollTimer);
    state.pollTimer = setTimeout(loadDocuments, 4000);
  }
}

function stageStatusLabel(status) {
  const map = {
    pending: 'progressStagePending',
    running: 'progressStageRunning',
    complete: 'progressStageComplete',
    needs_review: 'progressStageNeedsReview',
    failed: 'progressStageFailed',
    skipped: 'progressStageSkipped',
  };
  return t(map[status] || 'progressStagePending');
}

function stageStatusIcon(status) {
  if (status === 'complete') return '✓';
  if (status === 'running') return '<i class="document-progress-spinner" aria-hidden="true"></i>';
  if (status === 'needs_review') return '!';
  if (status === 'failed') return '×';
  if (status === 'skipped') return '–';
  return '○';
}

function safeDecodeUriPart(value) {
  const raw = String(value ?? '').trim();
  if (!raw) return '';
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

function formatProgressErrorTitle(errorCode) {
  const code = String(errorCode || '').trim();
  const known = new Set([
    'host_restarted',
    'audit_coverage_limit',
    'text_model_failed',
    'vision_model_failed',
    'model_quota',
    'desensitization_prepare_failed',
    'desensitization_required',
    'report_regeneration_failed',
  ]);
  if (known.has(code)) return t(`progressError_${code}`);
  return t('progressError_default');
}

function formatIncompleteProjectReason(reason) {
  const code = String(reason || '').trim();
  const known = new Set(['model_quota', 'evidence_protocol', 'cancelled', 'timeout', 'audit_incomplete']);
  return t(`progressReason_${known.has(code) ? code : 'audit_incomplete'}`);
}

function formatDependencyLabels(rawDeps) {
  const map = { standard: '检测标准', ledger: '设备台账', materials: '参考资料' };
  return String(rawDeps || '')
    .split(',')
    .map(s => s.trim())
    .filter(Boolean)
    .map(k => map[k] || k)
    .join('、') || '参考资料';
}

function formatProgressWarnings(rawWarnings, incompleteProjects = []) {
  const list = Array.isArray(rawWarnings) ? rawWarnings.map(w => String(w || '').trim()).filter(Boolean) : [];
  if (!list.length) return [];

  const incompleteIds = new Set(
    (Array.isArray(incompleteProjects) ? incompleteProjects : [])
      .map(item => String(item?.id || '').trim())
      .filter(Boolean)
  );
  const hasCoverageTableMissing = list.some(w => w === 'coverage_table_missing' || w === 'coverage_metadata_unavailable');
  const out = [];
  const addUnique = msg => {
    const clean = String(msg || '').trim();
    if (clean && !out.includes(clean)) out.push(clean);
  };

  const provenanceProjects = [];
  const unavailableProjects = [];
  const missingCoverageRules = [];
  let hasCrossProvenance = false;

  for (const w of list) {
    if (w === 'summary_provenance_pending') {
      addUnique(t('progressWarnSummaryProvenance'));
    } else if (w === 'cross_review_provenance_pending' || w.startsWith('跨项目核查的来源位置尚未完成核对')) {
      hasCrossProvenance = true;
    } else if (w.startsWith('project_provenance_pending:')) {
      const pid = safeDecodeUriPart(w.slice('project_provenance_pending:'.length));
      if (pid && !provenanceProjects.includes(pid)) provenanceProjects.push(pid);
    } else if (/^项目\s*(.+?)的来源位置尚未完成核对/.test(w)) {
      const m = w.match(/^项目\s*(.+?)的来源位置尚未完成核对/);
      const pid = (m?.[1] || '').trim();
      if (pid && !provenanceProjects.includes(pid)) provenanceProjects.push(pid);
    } else if (w.startsWith('stage_provenance_pending:')) {
      const parts = w.split(':');
      const stage = safeDecodeUriPart(parts[1]) || '审核';
      addUnique(t('progressWarnStageProvenance', { stage }));
    } else if (w.startsWith('project_scope_unavailable:')) {
      const pid = safeDecodeUriPart(w.slice('project_scope_unavailable:'.length));
      if (pid && !incompleteIds.has(pid) && !unavailableProjects.includes(pid)) unavailableProjects.push(pid);
    } else if (w === 'delivery_evidence_incomplete') {
      addUnique(t('progressEvidenceIncomplete'));
    } else if (w === 'embedded_material_visual_stage_failed') {
      addUnique(t('progressWarnEmbeddedVisualFailed'));
    } else if (w === 'required_visual_stage_failed' || w === 'required_visual_stage_unavailable' || w === 'local_image_facts_unavailable') {
      addUnique(t('progressWarnVisualStageFailed'));
    } else if (w === 'docx_delivery_failed' || w === 'docx_render_fallback' || w === 'pdf_delivery_failed' || w === 'pdf_render_fallback') {
      addUnique(t('progressWarnDeliveryFallback'));
    } else if (w === 'html_preview_unavailable') {
      addUnique(t('progressWarnHtmlPreviewUnavailable'));
    } else if (w === 'overall_verdict_missing') {
      addUnique(t('progressWarnOverallVerdictMissing'));
    } else if (w === 'coverage_table_missing' || w === 'coverage_metadata_unavailable') {
      addUnique(t('progressWarnCoverageTableMissing'));
    } else if (w.startsWith('coverage_row_missing:') || w.startsWith('coverage_rows_missing:')) {
      const tail = w.slice(w.indexOf(':') + 1);
      for (const rid of tail.split(',').map(s => s.trim()).filter(Boolean)) {
        if (!missingCoverageRules.includes(rid)) missingCoverageRules.push(rid);
      }
    } else if (w.startsWith('coverage_rows_duplicated:')) {
      const rules = w.slice('coverage_rows_duplicated:'.length).split(',').map(s => s.trim()).filter(Boolean).join('、');
      if (rules) addUnique(t('progressWarnCoverageRowsDuplicated', { rules }));
    } else if (w.startsWith('input_dependency_missing:')) {
      const parts = w.split(':');
      addUnique(t('progressWarnInputDependencyMissing', {
        rule: parts[1] || '',
        deps: formatDependencyLabels(parts.slice(2).join(':')),
      }));
    } else if (w.startsWith('project_rule_input_missing:')) {
      const parts = w.split(':');
      addUnique(t('progressWarnInputDependencyMissing', {
        rule: parts[1] || '',
        deps: formatDependencyLabels(parts.slice(3).join(':')),
      }));
    } else if (w.startsWith('project_rule_missing:') || w.startsWith('project_rule_malformed:')) {
      const parts = w.split(':');
      addUnique(t('progressWarnProjectRuleIncomplete', {
        rule: parts[1] || '',
        project: safeDecodeUriPart(parts[2]) || '',
      }));
    } else if (w.startsWith('cross_review_rule_missing:')) {
      addUnique(t('progressWarnCrossRuleIncomplete', { rule: w.split(':')[1] || '' }));
    } else if (
      w === 'candidate_disposition_missing'
      || w.startsWith('final_disposition_')
      || w.startsWith('missing_final_dispositions:')
      || w.startsWith('final_dispositions_')
    ) {
      addUnique(t('progressWarnDispositionIncomplete'));
    } else if (
      w.startsWith('finding_id_rule_unassigned:')
      || w.startsWith('finding_id_rule_conflict:')
      || w.startsWith('finding_id_duplicate_unassigned:')
    ) {
      addUnique(t('progressWarnFindingRuleAdjusted'));
    } else if (w === 'report_text_unavailable') {
      addUnique(t('progressWarnReportTextUnavailable'));
    } else if (w.startsWith('docx_table_supplement_')) {
      addUnique(t('progressWarnDocxTableSupplement'));
    } else if (w === 'audit_workflow_incomplete' || w === 'incomplete_report_shell') {
      addUnique(t('progressWarnWorkflowIncomplete'));
    } else if (w.startsWith('reference_material_unavailable:')) {
      const name = safeDecodeUriPart(w.slice('reference_material_unavailable:'.length));
      addUnique(t('progressWarnReferenceUnavailable', { name: name || '附件' }));
    } else if (/^[A-Za-z0-9_.:/%-]+$/.test(w) && /[_:]/.test(w)) {
      addUnique(t('progressWarnGenericReview'));
    } else {
      addUnique(w);
    }
  }

  if (unavailableProjects.length) {
    addUnique(t('progressWarnProjectUnavailable', { projects: unavailableProjects.join('、') }));
  }
  if (provenanceProjects.length) {
    addUnique(t('progressWarnProjectProvenance', { projects: provenanceProjects.join('、') }));
  }
  if (hasCrossProvenance) {
    addUnique(t('progressWarnCrossProvenance'));
  }
  if (missingCoverageRules.length && !hasCoverageTableMissing) {
    if (missingCoverageRules.length <= 6) {
      addUnique(t('progressWarnCoverageRowsMissing', { rules: missingCoverageRules.join('、') }));
    } else {
      addUnique(t('progressWarnCoverageRowsMissingMany', {
        rules: missingCoverageRules.slice(0, 5).join('、'),
        count: missingCoverageRules.length,
      }));
    }
  }

  return out;
}

function renderProgressPayload(payload) {
  const status = String(payload.status || 'pending');
  const pct = status === 'completed' ? 100 : Math.min(100, Math.max(0, Number(payload.progress) || 0));
  const barClass = status === 'completed' ? 'is-completed' : (status === 'failed' ? 'is-failed' : '');
  const elapsedLabel = status === 'running' ? t('progressElapsed') : t('progressTotalTime');
  const liveExtra = status === 'running' && state.progressLoadedAtMs
    ? Math.max(0, (Date.now() - state.progressLoadedAtMs) / 1000) : 0;
  const elapsedVal = payload.elapsed_seconds != null ? Number(payload.elapsed_seconds) + liveExtra : null;

  const stats = [];
  if (payload.model_elapsed_seconds != null || !['pending', 'running'].includes(status)) {
    const label = t(payload.model_elapsed_scope === 'text' ? 'progressTextModelTime' : 'progressModelTime');
    const duration = payload.model_elapsed_seconds == null
      ? t('progressModelTimeUnknown') : formatDurationHuman(payload.model_elapsed_seconds);
    stats.push(`<span class="progress-stat-pill" title="${escapeHtml(t('progressModelTimeHint'))}">${escapeHtml(label)}：<strong>${escapeHtml(duration)}</strong></span>`);
  }
  if (payload.queue_wait_seconds != null && Number(payload.queue_wait_seconds) >= 10) {
    stats.push(`<span class="progress-stat-pill" title="${escapeHtml(t('progressQueueWaitHint'))}">${escapeHtml(t('progressQueueWait'))}：<strong>${escapeHtml(formatDurationHuman(Number(payload.queue_wait_seconds)))}</strong></span>`);
  }
  if (elapsedVal != null) {
    stats.push(`<span class="progress-stat-pill">${escapeHtml(elapsedLabel)}：<strong data-progress-elapsed>${escapeHtml(formatDurationHuman(elapsedVal))}</strong></span>`);
  }
  if (payload.pages) {
    stats.push(`<span class="progress-stat-pill">${escapeHtml(t('progressPages'))}：<strong>${Number(payload.pages)}</strong></span>`);
  }
  const llm = payload.llm_summary || {};
  if (llm.total_calls > 0) {
    stats.push(`<span class="progress-stat-pill">${escapeHtml(t('progressCalls'))}：<strong>${Number(llm.completed_calls || 0)}/${Number(llm.total_calls)}</strong></span>`);
  }
  if (llm.total_tokens > 0) {
    const costTxt = typeof llm.cost_usd === 'number' && llm.cost_usd > 0 ? ` · $${llm.cost_usd.toFixed(4)}` : '';
    stats.push(`<span class="progress-stat-pill">Tokens：<strong>${Number(llm.total_tokens).toLocaleString()}</strong>${escapeHtml(costTxt)}</span>`);
  }
  const ep = payload.execution_plan_summary;
  if (ep && ep.total_rules) {
    const directTxt = ep.code_direct ? ` / 自动直判 ${ep.code_direct}` : '';
    stats.push(`<span class="progress-stat-pill">${escapeHtml(t('progressTrackSummary'))}：<strong>自动预检 ${Number(ep.code_precheck_llm_review || 0)} / 内容审核 ${Number(ep.llm_semantic || 0)} / 图像审核 ${Number(ep.llm_visual || 0)}${escapeHtml(directTxt)}</strong></span>`);
  }

  let alerts = '';
  if (payload.error_message) {
    const cleanErrMsg = formatStageErrorHint(payload.error_message) || payload.error_message;
    alerts += `<div class="progress-alert progress-alert-error"><strong>${escapeHtml(formatProgressErrorTitle(payload.error_code))}：</strong>${escapeHtml(cleanErrMsg)}</div>`;
  }
  const incompleteProjects = Array.isArray(payload.incomplete_projects) ? payload.incomplete_projects : [];
  const friendlyWarnings = formatProgressWarnings(payload.warnings, incompleteProjects);
  if (friendlyWarnings.length === 1) {
    alerts += `<div class="progress-alert progress-alert-warn">${escapeHtml(friendlyWarnings[0])}</div>`;
  } else if (friendlyWarnings.length > 1) {
    alerts += `<div class="progress-alert progress-alert-warn"><ul>${friendlyWarnings.map(msg => `<li>${escapeHtml(msg)}</li>`).join('')}</ul></div>`;
  }
  if (incompleteProjects.length) {
    alerts += `<div class="progress-alert progress-alert-warn"><strong>${escapeHtml(t('progressIncompleteProjects'))}</strong><ul>${incompleteProjects.map(item =>
      `<li>${escapeHtml([item.id, item.title].filter(Boolean).join(' '))} · ${escapeHtml(formatIncompleteProjectReason(item.reason))}</li>`).join('')}</ul>${
      payload.can_retry_incomplete_projects ? `<button type="button" class="btn" data-progress-retry-incomplete title="${escapeHtml(t('progressRetryIncompleteHint'))}">${escapeHtml(t('progressRetryIncomplete'))}</button>` : ''
    }</div>`;
  }
  if (!payload.has_run_data) {
    alerts += `<div class="progress-alert progress-alert-warn">${escapeHtml(t('progressNoRunData'))}</div>`;
  }

  const docId = String(payload.document_id || state.currentProgressId || '');
  const docBase = docId ? `${apiBase()}/documents/${encodeURIComponent(docId)}` : '';
  const legacyConfirmStage = (payload.stages || []).find(st => st.key === 'desensitization_confirm' && st.status === 'complete');
  const basis = payload.desensitization_basis || (legacyConfirmStage ? {
    confirmed_by: legacyConfirmStage.confirmed_by || '',
    confirmed_at: legacyConfirmStage.confirmed_at || '',
    bundle_sha256: legacyConfirmStage.bundle_sha256 || '',
    items: legacyConfirmStage.desensitized_items || [],
  } : null);
  let prereqBasisHtml = '';
  if (basis) {
    const rawItems = Array.isArray(basis.items) ? basis.items : [];
    const activeDesensItems = rawItems.filter(it => it && !it.excluded);
    const incCount = Number(basis.included_count) || activeDesensItems.length;
    const confTime = basis.confirmed_at
      ? (typeof formatTime === 'function' ? formatTime(basis.confirmed_at) : String(basis.confirmed_at))
      : '';
    const rawBasisBy = String(basis.confirmed_by || '').trim();
    const cleanBy = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(rawBasisBy) ? '' : rawBasisBy;
    const summaryBits = [
      cleanBy ? `确认人 ${cleanBy}` : '人工核对放行',
      confTime,
      incCount ? `覆盖 ${incCount} 份送审文件` : '',
    ].filter(Boolean).join(' · ');
    const catLabelMap = { report: '主报告', attachment: '补充附件', standard: '共享标准', image: '文档嵌图' };
    if (docBase && activeDesensItems.length) {
      prereqBasisHtml = `
        <details class="progress-prereq-details" data-progress-details="desens">
          <summary>
            <span class="progress-prereq-head">
              <span class="progress-prereq-tag">前置脱敏已确认</span>
              <span class="progress-prereq-action">查看脱敏文档（${activeDesensItems.length}份）</span>
            </span>
            <span class="progress-prereq-meta">${escapeHtml(summaryBits)}</span>
          </summary>
          <div class="progress-prereq-body">
            <div class="progress-desens-bar">
              <span class="muted">以下为启动 AI 审核前已确认锁定的全部送审脱敏副本</span>
              <a class="progress-doc-link" href="${escapeHtml(`${docBase}/desensitization/download-zip`)}" target="_blank" rel="noopener">⬇ 打包下载全部脱敏文档</a>
            </div>
            <div class="progress-rules-scroll">
              <table class="progress-rules-table">
                <thead><tr><th class="pr-nowrap">类别</th><th>脱敏文档名称</th><th class="pr-nowrap">脱敏处理</th><th class="pr-nowrap">查看 / 下载</th></tr></thead>
                <tbody>${activeDesensItems.map(it => {
                  const iid = String(it.item_id || '');
                  const catTxt = catLabelMap[it.category] || it.category || '';
                  const redTxt = Number(it.redaction_count || 0) > 0 ? `脱敏 ${Number(it.redaction_count)} 处` : '已脱敏';
                  const dlUrl = `${docBase}/desensitization/items/${encodeURIComponent(iid)}/download`;
                  const previewUrl = it.category === 'report'
                    ? `${docBase}/desensitized`
                    : (it.category === 'image' ? `${docBase}/desensitization/items/${encodeURIComponent(iid)}/preview?mode=desensitized` : '');
                  const previewLink = previewUrl
                    ? `<a class="progress-doc-link" href="${escapeHtml(previewUrl)}" target="_blank" rel="noopener">${it.category === 'report' ? '在线预览' : '预览'}</a>`
                    : (iid ? `<button type="button" class="action progress-doc-link" data-progress-open-receipt="${escapeHtml(docId)}" data-receipt-item="${escapeHtml(iid)}">在线查看</button>` : '');
                  const links = [
                    previewLink,
                    iid ? `<a class="progress-doc-link" href="${escapeHtml(dlUrl)}" target="_blank" rel="noopener">下载</a>` : '',
                  ].filter(Boolean).join(' · ');
                  return `<tr><td class="pr-nowrap"><span class="progress-track-badge track-semantic">${escapeHtml(catTxt)}</span></td><td>${escapeHtml(it.file_name || iid)}</td><td class="pr-nowrap">${escapeHtml(redTxt)}</td><td class="pr-actions">${links || '—'}</td></tr>`;
                }).join('')}</tbody>
              </table>
            </div>
          </div>
        </details>`;
    } else {
      prereqBasisHtml = `
        <div class="progress-prereq-static">
          <span class="progress-prereq-tag">前置脱敏已确认</span>
          <span class="progress-prereq-meta">${escapeHtml(summaryBits)}</span>
        </div>`;
    }
  }

  const stagesHtml = (payload.stages || []).filter(st => st.key !== 'desensitization_confirm' && st.key !== 'snapshot').map(st => {
    const stKey = escapeHtml(st.status || 'pending');
    const stageLabel = (st.key === 'prepare' && st.label === '文档脱敏与内容解析') ? '脱敏文档内容解析' : (st.label || st.key);
    const stageDetail = (st.key === 'prepare' && typeof st.detail === 'string')
      ? st.detail.replace('脱敏与解析', '内容解析')
      : (st.detail || '');
    const countTxt = st.total > 0 && st.key !== 'snapshot' && st.key !== 'summary_delivery'
      ? `<span>${Number(st.completed || 0)}/${Number(st.total)}</span>` : '';
    const durTxt = st.duration_seconds != null
      ? `<span class="progress-stage-dur">${escapeHtml(formatDurationHuman(st.duration_seconds))}</span>` : '';
    const chips = Array.isArray(st.items) && st.items.length
      ? `<div class="progress-chip-grid">${st.items.map(it => {
          const cSt = escapeHtml(it.status || 'pending');
          const idTxt = escapeHtml(it.id || '');
          const rCnt = it.rule_count != null ? (st.key === 'precheck' ? ` (${Number(it.rule_count)}条)` : ` (${Number(it.rule_count)})`) : '';
          const dTxt = it.duration_seconds != null ? ` · ${escapeHtml(formatDurationHuman(it.duration_seconds))}` : '';
          const repTag = it.reused ? `<span class="progress-chip-tag">${escapeHtml(t('progressReusedTag'))}</span>` : '';
          const evTag = it.evidence_rounds > 0 ? `<span class="progress-chip-tag">${escapeHtml(t('progressEvidenceTag', { count: it.evidence_rounds }))}</span>` : '';
          const tip = it.title ? `${it.id} ${it.title} (${stageStatusLabel(it.status)})` : `${it.id} (${stageStatusLabel(it.status)})`;
          return `<span class="progress-chip chip-${cSt}" title="${escapeHtml(tip)}"><span>${idTxt}${rCnt}${dTxt}</span>${repTag}${evTag}</span>`;
        }).join('')}</div>`
      : '';
    const parsedRulesHtml = Array.isArray(st.parsed_rules) && st.parsed_rules.length
      ? `<details class="progress-rules-details" data-progress-details="rules"><summary>查看已解析的 ${st.parsed_rules.length} 条审核规则${Array.isArray(st.rule_files) && st.rule_files.length ? `（来源：${escapeHtml(st.rule_files.join('、'))}）` : ''}</summary><div class="progress-rules-scroll"><table class="progress-rules-table"><thead><tr><th>编号</th><th>分类</th><th>检查项</th><th>等级</th><th>审核方式</th></tr></thead><tbody>${st.parsed_rules.map(r => `<tr><td class="pr-id">${escapeHtml(r.id || '')}</td><td>${escapeHtml(r.module || '—')}</td><td>${escapeHtml(r.title || '')}</td><td class="pr-sev">${escapeHtml(r.severity || '—')}</td><td><span class="progress-track-badge track-${escapeHtml(r.track || 'semantic')}">${escapeHtml(r.track_label || '内容审核')}</span></td></tr>`).join('')}</tbody></table></div></details>`
      : '';
    return `
      <li class="progress-stage stage-${stKey}">
        <div class="progress-stage-row">
          <div class="progress-stage-left">
            <span class="progress-stage-icon" aria-hidden="true">${stageStatusIcon(st.status)}</span>
            <div>
              <div class="progress-stage-name">${escapeHtml(stageLabel)}</div>
              ${stageDetail ? `<div class="progress-stage-detail">${escapeHtml(stageDetail)}</div>` : ''}
              ${st.error_hint ? `<div class="progress-stage-error">${escapeHtml(formatStageErrorHint(st.error_hint))}</div>` : ''}
            </div>
          </div>
          <div class="progress-stage-meta">
            ${countTxt}
            ${durTxt}
            <span>${escapeHtml(stageStatusLabel(st.status))}</span>
          </div>
        </div>
        ${chips}
        ${parsedRulesHtml}
      </li>`;
  }).join('');

  return `
    <div class="progress-overview">
      <div class="progress-overview-top">
        <span class="status status-${escapeHtml(status)}">${escapeHtml(statusLabel(status))}${status === 'running' ? `<b class="document-progress-value">${pct}%</b><i class="document-progress-spinner" aria-hidden="true"></i>` : ''}</span>
        <strong style="font-size:13px;color:#0f172a;font-variant-numeric:tabular-nums;">${pct}%</strong>
      </div>
      <div class="progress-bar-track"><div class="progress-bar-fill ${barClass}" style="width:${pct}%"></div></div>
      ${payload.progress_text ? `<p class="progress-current-text">${escapeHtml(payload.progress_text)}</p>` : ''}
      ${stats.length ? `<div class="progress-stats">${stats.join('')}</div>` : ''}
    </div>
    ${alerts}
    ${prereqBasisHtml}
    <ol class="progress-timeline">${stagesHtml}</ol>
  `;
}

async function fetchDocumentProgress(documentId, { silent = false } = {}) {
  const version = ++state.progressRequestVersion;
  if (!silent && els.progressModalBody) {
    els.progressModalBody.innerHTML = `<p class="result-line"><span class="loading-inline">${escapeHtml(t('progressLoading'))}</span></p>`;
  }
  if (!silent && els.refreshProgress) {
    els.refreshProgress.disabled = true;
    els.refreshProgress.classList?.add('is-loading');
  }
  try {
    const prevStatus = state.progressLastPayload?.status;
    const payload = await api(`/documents/${encodeURIComponent(documentId)}/progress`);
    if (version !== state.progressRequestVersion || state.currentProgressId !== documentId || els.progressModal.hidden) return;
    const legacyConfirm = (payload.stages || []).find(s => s.key === 'desensitization_confirm' && s.status === 'complete');
    if (!payload.desensitization_basis || !Array.isArray(payload.desensitization_basis.items) || !payload.desensitization_basis.items.length) {
      const shaHint = payload.desensitization_basis?.bundle_sha256 || legacyConfirm?.bundle_sha256 || '';
      const docRecord = findDocument(documentId);
      if (payload.desensitization_basis || legacyConfirm || docRecord?.has_confirmation_receipt) {
        const cacheKey = `${documentId}:${shaHint || 'latest'}`;
        let cached = state.progressReceiptCache[cacheKey];
        if (!cached) {
          try {
            const recResp = await api(`/documents/${encodeURIComponent(documentId)}/desensitization/receipt`);
            if (recResp?.receipt) {
              cached = recResp.receipt;
              state.progressReceiptCache[cacheKey] = cached;
            }
          } catch (_) {
            // Receipt not available (legacy run)
          }
        }
        if (cached) {
          payload.desensitization_basis = {
            confirmation_id: cached.confirmation_id || '',
            confirmed_by: cached.confirmed_by || '',
            confirmed_at: cached.confirmed_at || '',
            included_count: Number(cached.included_count) || 0,
            excluded_count: Number(cached.excluded_count) || 0,
            bundle_sha256: cached.bundle_sha256 || '',
            items: Array.isArray(cached.items) ? cached.items : [],
          };
        }
      }
    }
    if (version !== state.progressRequestVersion || state.currentProgressId !== documentId || els.progressModal.hidden) return;
    const openDetails = new Set(
      [...(els.progressModalBody?.querySelectorAll('details[data-progress-details][open]') || [])]
        .map(el => el.dataset.progressDetails),
    );
    const prevScroll = els.progressModalBody ? els.progressModalBody.scrollTop : 0;
    state.progressLastPayload = payload;
    state.progressLoadedAtMs = Date.now();
    els.progressModalFile.textContent = payload.file_name || '';
    els.progressModalBody.innerHTML = renderProgressPayload(payload);
    if (openDetails.size && els.progressModalBody) {
      els.progressModalBody.querySelectorAll('details[data-progress-details]').forEach(el => {
        if (openDetails.has(el.dataset.progressDetails)) el.open = true;
      });
    }
    if (els.progressModalBody && prevScroll > 0) els.progressModalBody.scrollTop = prevScroll;
    els.progressOpenResult.hidden = payload.status !== 'completed';
    const nowTime = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    stopProgressTimers();
    if (payload.status === 'running') {
      els.progressPollHint.textContent = t('progressAutoRefresh', { time: nowTime });
      state.progressPollTimer = setTimeout(() => {
        if (state.currentProgressId === documentId && !els.progressModal.hidden) {
          fetchDocumentProgress(documentId, { silent: true });
        }
      }, 4000);
      if (payload.elapsed_seconds != null) {
        state.progressTickTimer = setInterval(() => {
          const el = els.progressModalBody?.querySelector('[data-progress-elapsed]');
          if (!el || !state.progressLastPayload || state.progressLastPayload.status !== 'running') return;
          const next = Number(state.progressLastPayload.elapsed_seconds) + Math.max(0, (Date.now() - state.progressLoadedAtMs) / 1000);
          el.textContent = formatDurationHuman(next);
        }, 1000);
      }
    } else {
      els.progressPollHint.textContent = t('progressUpdatedAt', { time: nowTime });
      const docStatus = findDocument(documentId)?.status;
      if ((prevStatus === 'running' || docStatus === 'running') && typeof loadDocuments === 'function') {
        loadDocuments({ silent: true });
      }
    }
  } catch (error) {
    if (version !== state.progressRequestVersion || state.currentProgressId !== documentId || els.progressModal.hidden) return;
    els.progressModalBody.innerHTML = `<div class="progress-alert progress-alert-error">${escapeHtml(t('progressLoadFailed', { message: error?.message || String(error) }))}</div>`;
  } finally {
    if (version === state.progressRequestVersion && els.refreshProgress) {
      els.refreshProgress.classList?.remove('is-loading');
      els.refreshProgress.disabled = false;
    }
  }
}

async function openProgressModal(documentId) {
  const doc = state.items.find(item => String(item.id) === String(documentId));
  if (!els.progressModal) return;
  stopProgressTimers();
  state.currentProgressId = String(documentId);
  state.progressLastPayload = null;
  els.progressModalTitle.textContent = t('progressModalTitle');
  els.progressModalFile.textContent = doc?.file_name || '';
  els.refreshProgress.textContent = t('progressRefreshNow');
  els.progressOpenResult.textContent = t('progressOpenResult');
  els.closeProgress.textContent = t('close');
  els.progressOpenResult.hidden = doc?.status !== 'completed';
  els.progressPollHint.textContent = '';
  els.progressModal.hidden = false;
  await fetchDocumentProgress(String(documentId), { silent: false });
}

async function showResult(documentId) {
  const document = state.items.find(item => item.id === documentId);
  if (!document) return;
  state.resultRequestVersion += 1;
  state.resultsRequestedFor = '';
  state.currentResultId = documentId;
  state.currentMaterials = null;
  state.currentMaterialsRequestVersion += 1;
  syncResultSummary(document);
  syncResultArtifacts(document);
  els.resultModal.hidden = false;
  loadCurrentMaterials(documentId);
  els.reauditResult.hidden = document.status !== 'completed';
  if (document.status !== 'completed') {
    els.resultBody.innerHTML = `<p class="result-line">${escapeHtml(t('resultsNotReady'))}</p>`;
    return;
  }
  await loadCurrentResults(documentId);
}

async function loadCurrentResults(documentId) {
  if (state.resultsRequestedFor === documentId) return;
  state.resultsRequestedFor = documentId;
  const requestVersion = ++state.resultRequestVersion;
  els.resultBody.innerHTML = `<p class="result-line"><span class="loading-inline">${escapeHtml(t('resultsLoading'))}</span></p>`;
  try {
    const payload = await api(`/documents/${encodeURIComponent(documentId)}/results`);
    if (state.resultRequestVersion !== requestVersion
      || state.currentResultId !== documentId
      || els.resultModal.hidden) return;
    const doc = state.items.find(item => String(item.id) === String(documentId));
    const auditPdfUrl = doc?.actions?.includes('preview_desensitized') ? serverUrl(doc.urls?.desensitized) : '';
    els.resultBody.innerHTML = renderResults(payload, auditPdfUrl);
  } catch (error) {
    if (state.resultRequestVersion !== requestVersion
      || state.currentResultId !== documentId
      || els.resultModal.hidden) return;
    els.resultBody.innerHTML = `<p class="result-line">${escapeHtml(error.message)}</p>`;
  }
}

function openUploadModal() {
  state.pendingFiles = state.reportUploadResults.filter(item => !item.success && item.retryable !== false).map(item => item.file);
  state.uploadValidationFailures = state.reportUploadResults.filter(item => !item.success && item.retryable === false).map(item => ({ file: item.file, error: item.error }));
  state.uploadQueueIds = [];
  state.uploadQueueDocs = [];
  if (!state.pendingFiles.length) {
    state.lastUploadAlreadyDesensitized = false;
    if (els.uploadAlreadyDesensitized) els.uploadAlreadyDesensitized.checked = false;
  }
  renderUploadList();
  els.uploadModal.hidden = false;
}

function renderUploadList() {
  const accepted = state.pendingFiles.map(file => {
    const isActive = state.reportUploading && state.currentUploadingFile === file;
    const isDone = state.reportUploading && state.completedUploadingFiles instanceof Set && state.completedUploadingFiles.has(file);
    const priorError = !state.reportUploading
      ? state.reportUploadResults.find(item => !item.success && item.file === file)?.error
      : '';
    const rowClass = isActive ? 'is-uploading' : (isDone ? 'is-uploaded' : (priorError ? 'upload-result failed' : ''));
    const sizeTxt = `${(file.size / 1024 / 1024).toFixed(1)} MiB`;
    const statusBadge = isActive
      ? `<span class="upload-status-pill"><i class="document-progress-spinner" aria-hidden="true"></i>${escapeHtml(t('uploadingFileStatus'))}</span>`
      : (isDone ? `<span class="upload-status-pill is-done">✓ ${escapeHtml(t('uploadedFileStatus'))}</span>` : '');
    return `<li class="${rowClass}"><span>${escapeHtml(file.name)}</span><span class="upload-status-meta">${statusBadge}<small>${escapeHtml(priorError || sizeTxt)}</small></span></li>`;
  }).join('');
  const rejected = state.uploadValidationFailures.map(item => `<li class="upload-result failed"><span>${escapeHtml(item.file.name)}</span><small>${escapeHtml(item.error)}</small></li>`).join('');
  els.uploadList.innerHTML = accepted + rejected;
  els.confirmUpload.disabled = state.reportUploading || state.pendingFiles.length === 0;
}

function addFiles(fileList) {
  const reportExts = typeof SUPPORTED_REPORT_UPLOAD_EXTENSIONS !== 'undefined' ? SUPPORTED_REPORT_UPLOAD_EXTENSIONS : undefined;
  const { accepted, rejected } = partitionUploadFiles(fileList, reportExts);
  state.pendingFiles.push(...accepted);
  state.uploadValidationFailures.push(...rejected.map(file => ({ file, error: t('unsupported') })));
  if (rejected.length && typeof showToast === 'function') {
    showToast(t('unsupported'), 'error');
  }
  renderUploadList();
}

async function uploadPending() {
  const files = [...state.pendingFiles];
  if (!files.length || state.reportUploading) return;
  const alreadyDesensitized = state.retryingReportUpload
    ? Boolean(state.lastUploadAlreadyDesensitized || els.uploadAlreadyDesensitized?.checked)
    : Boolean(els.uploadAlreadyDesensitized?.checked);
  state.lastUploadAlreadyDesensitized = alreadyDesensitized;
  state.reportUploading = true;
  state.currentUploadingFile = files[0] || null;
  state.completedUploadingFiles = new Set();
  els.cancelUpload.disabled = true;
  els.confirmUpload.disabled = true;
  els.confirmUpload.classList?.add('is-loading');
  if (els.closeUploadIcon) els.closeUploadIcon.disabled = true;
  if (els.fileInput) els.fileInput.disabled = true;
  if (els.uploadAlreadyDesensitized) els.uploadAlreadyDesensitized.disabled = true;
  els.dropzone?.classList?.add('is-uploading');
  const results = [];
  const failedFiles = [];
  try {
    for (let index = 0; index < files.length; index += 1) {
      const file = files[index];
      state.currentUploadingFile = file;
      els.confirmUpload.textContent = files.length > 1
        ? t('uploadingProgress', { current: index + 1, total: files.length })
        : t('uploadingButton');
      if (typeof renderUploadList === 'function') renderUploadList();
      showToast(t('uploading', { name: file.name }), 'info');
      const form = new FormData();
      form.append('file', file);
      if (alreadyDesensitized) form.append('already_desensitized', 'true');
      try {
        const created = await api('/documents', { method: 'POST', body: form });
        if (created?.id) {
          state.uploadQueueIds.push(created.id);
          state.uploadQueueDocs.push(created);
        }
        state.completedUploadingFiles.add(file);
        results.push({ file, success: true });
      } catch (error) {
        failedFiles.push(file);
        results.push({ file, success: false, error: error.message });
      }
    }
  } finally {
    state.currentUploadingFile = null;
    state.completedUploadingFiles = null;
    state.reportUploading = false;
    els.confirmUpload.classList?.remove('is-loading');
    els.confirmUpload.textContent = t('confirmUpload');
    els.cancelUpload.disabled = false;
    if (els.closeUploadIcon) els.closeUploadIcon.disabled = false;
    if (els.fileInput) els.fileInput.disabled = false;
    if (els.uploadAlreadyDesensitized) els.uploadAlreadyDesensitized.disabled = false;
    els.dropzone?.classList?.remove('is-uploading');
  }
  state.pendingFiles = failedFiles;
  const attemptedFiles = new Set(files);
  const retrying = state.retryingReportUpload;
  const previousResults = retrying ? state.reportUploadResults.filter(item => !attemptedFiles.has(item.file)) : [];
  const validationResults = retrying ? [] : state.uploadValidationFailures.map(item => ({ file: item.file, success: false, error: item.error, retryable: false }));
  state.reportUploadResults = [...previousResults, ...results, ...validationResults];
  state.retryingReportUpload = false;
  if (!state.uploadQueueIds.length) {
    els.confirmUpload.disabled = false;
    renderUploadList();
    if (state.reportUploadResults.length) renderReportUploadResults();
    return;
  }
  els.uploadModal.hidden = true;
  await loadDocuments();
  for (const doc of state.uploadQueueDocs) state.uploadedDocuments[String(doc.id)] = doc;
  const uploadedIds = [...state.uploadQueueIds];
  state.items = [...state.uploadQueueDocs.filter(doc => !state.items.some(item => item.id === doc.id)), ...state.items];
  state.uploadQueueIds = [];
  state.uploadQueueDocs = [];
  if (uploadedIds.length === 1) {
    state.setupQueue = [];
    await openMaterialSetup(uploadedIds[0], []);
    if (state.reportUploadResults.some(item => !item.success)) renderReportUploadResults();
  } else if (uploadedIds.length > 1) {
    state.setupQueue = [];
    if (state.selectedDocuments instanceof Set) {
      state.selectedDocuments = new Set(uploadedIds.map(String));
    }
    if (typeof renderTable === 'function') renderTable();
    showToast(
      t(alreadyDesensitized ? 'batchUploadReadyToAudit' : 'batchUploadReadyToDesensitize', { count: uploadedIds.length }),
      'success',
    );
    if (state.reportUploadResults.some(item => !item.success)) renderReportUploadResults();
  }
}

function renderReportUploadResults(results = state.reportUploadResults) {
  let retryIndex = 0;
  const rows = results.map(result => {
    const currentRetryIndex = result.success || result.retryable === false ? -1 : retryIndex++;
    return `<li class="upload-result ${result.success ? 'success' : 'failed'}"><span>${escapeHtml(result.file.name)}</span><span>${escapeHtml(result.success ? t('uploadSuccessOne') : result.error)}${currentRetryIndex >= 0 ? ` <button type="button" class="action" data-retry-report-upload="${currentRetryIndex}">${escapeHtml(t('retry'))}</button>` : ''}</span></li>`;
  }).join('');
  openManagementDialog(t('uploadResults'), `<ul class="upload-results">${rows}</ul>`, null, t('close'));
}

async function retryReportUpload(index) {
  const failed = state.reportUploadResults.filter(item => !item.success && item.retryable !== false)[index];
  if (!failed) return;
  if (state.setupDocumentId) {
    const resultIndex = state.reportUploadResults.indexOf(failed);
    showToast(t('uploading', { name: failed.file.name }), 'info');
    const form = new FormData();
    form.append('file', failed.file);
    if (state.lastUploadAlreadyDesensitized) form.append('already_desensitized', 'true');
    try {
      const created = await api('/documents', { method: 'POST', body: form });
      if (!created?.id) throw new Error('The uploaded report did not return an ID');
      state.uploadedDocuments[String(created.id)] = created;
      state.setupQueue.push(created.id);
      state.reportUploadResults[resultIndex] = { file: failed.file, success: true };
      await loadDocuments();
      if ((state.materialLoadError || (state.materialDrafts?.[state.setupDocumentId] && !state.materialDrafts[state.setupDocumentId].draftId)) && typeof openMaterialSetup === 'function') {
        await openMaterialSetup(state.setupDocumentId, state.setupQueue);
      }
    } catch (error) {
      state.reportUploadResults[resultIndex] = { ...failed, error: error.message };
    }
    closeManagementDialog();
    if (state.reportUploadResults.some(item => !item.success)) renderReportUploadResults();
    return;
  }
  state.retryingReportUpload = true;
  state.pendingFiles = [failed.file];
  closeManagementDialog();
  await uploadPending();
}

function closeUploadModal() {
  if (state.reportUploading) return;
  state.uploadQueueIds = [];
  state.uploadQueueDocs = [];
  if (els.uploadModal) els.uploadModal.hidden = true;
}

function closeResultModal() {
  if (els.resultModal) els.resultModal.hidden = true;
  state.currentResultId = '';
  state.resultsRequestedFor = '';
  state.resultRequestVersion += 1;
  state.currentMaterialsRequestVersion += 1;
}

function isInteractiveRowTarget(event) {
  if (!event || !event.target || typeof event.target.closest !== 'function') return true;
  if (event.target.closest('a, button, input, select, textarea, label, [role="button"], [data-action], [data-standard-desens], [data-standard-action], [data-setup-desens-one], [data-material-download], [data-remove-attachment], [data-unselect-attachment]')) {
    return true;
  }
  const sel = typeof window !== 'undefined' && typeof window.getSelection === 'function' ? window.getSelection() : null;
  if (sel && String(sel.toString() || '').trim().length > 0) {
    return true;
  }
  return false;
}

function handleRowCheckboxClick(event, rowSelector, checkboxSelector) {
  if (isInteractiveRowTarget(event)) return false;
  const row = event.target.closest(rowSelector);
  if (!row || (row.classList && typeof row.classList.contains === 'function' && row.classList.contains('unavailable'))) {
    return false;
  }
  const checkbox = typeof row.querySelector === 'function' ? row.querySelector(checkboxSelector) : null;
  if (!checkbox || checkbox.disabled) return false;
  if (typeof checkbox.click === 'function') {
    checkbox.click();
  } else {
    checkbox.checked = !checkbox.checked;
  }
  return true;
}

function bindEvents() {
  els.uploadButton.addEventListener('click', openUploadModal);
  els.cancelUpload.addEventListener('click', closeUploadModal);
  if (els.closeUploadIcon) els.closeUploadIcon.addEventListener('click', closeUploadModal);
  if (els.uploadModal) {
    els.uploadModal.addEventListener('click', event => {
      if (event.target === els.uploadModal) closeUploadModal();
    });
  }
  els.confirmUpload.addEventListener('click', uploadPending);
  els.fileInput.addEventListener('change', event => addFiles(event.target.files));
  els.dropzone.addEventListener('click', () => els.fileInput.click());
  els.dropzone.addEventListener('dragover', event => {
    event.preventDefault();
    els.dropzone.classList.add('dragging');
  });
  els.dropzone.addEventListener('dragleave', () => els.dropzone.classList.remove('dragging'));
  els.dropzone.addEventListener('drop', event => {
    event.preventDefault();
    els.dropzone.classList.remove('dragging');
    addFiles(event.dataTransfer?.files);
  });
  els.searchInput.addEventListener('input', () => {
    state.query = els.searchInput.value;
    state.documentPage = 1;
    loadDocuments();
  });
  els.statusFilter.addEventListener('change', () => {
    state.filter = els.statusFilter.value;
    state.documentPage = 1;
    loadDocuments();
  });
  els.rows.addEventListener('click', event => {
    const selection = event.target.closest('[data-document-select]');
    if (selection) {
      selection.checked ? state.selectedDocuments.add(String(selection.dataset.documentSelect)) : state.selectedDocuments.delete(String(selection.dataset.documentSelect));
      renderTable(); return;
    }
    const button = event.target.closest('[data-action]');
    if (!button) {
      handleRowCheckboxClick(event, 'tr', 'input[type="checkbox"][data-document-select]');
      return;
    }
    const { action, id } = button.dataset;
    if (action === 'audit') startAudit(id);
    else if (action === 'confirm-desensitization') {
      const queue = state.selectedDocuments.has(String(id))
        ? [...state.selectedDocuments].filter(sid => {
          if (String(sid) === String(id)) return false;
          const d = findDocument(sid);
          return d && (isDocAwaitingDesensConfirm(d) || String(d.status || d.desensitization_status || '') === 'preparing');
        })
        : [];
      desensCtrl?.openConfirmWorkbench(id, queue);
    }
    else if (action === 'view-receipt') desensCtrl?.openReceiptModal(id);
    else if (action === 'retry') retryAudit(id);
    else if (action === 'reaudit') openMaterialSetup(id);
    else if (action === 'progress') openProgressModal(id);
    else if (action === 'result') showResult(id);
    else if (action === 'preview-desensitized') downloadDocumentArtifact(id, 'desensitized');
    else if (action === 'preview-report') openInlineReport(id);
  });
  els.rows.addEventListener('keydown', event => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const trigger = event.target.closest('[role="button"][data-action]');
    if (!trigger) return;
    event.preventDefault();
    const { action, id } = trigger.dataset;
    if (action === 'progress') openProgressModal(id);
    else if (action === 'view-receipt') desensCtrl?.openReceiptModal(id);
    else if (action === 'confirm-desensitization') desensCtrl?.openConfirmWorkbench(id);
    else if (action === 'preview-desensitized') downloadDocumentArtifact(id, 'desensitized');
  });
  if (els.closeProgress) els.closeProgress.addEventListener('click', closeProgressModal);
  if (els.closeProgressIcon) els.closeProgressIcon.addEventListener('click', closeProgressModal);
  if (els.progressModal) {
    els.progressModal.addEventListener('click', event => {
      if (event.target === els.progressModal || event.target.closest('#closeProgressIcon, #closeProgress')) {
        closeProgressModal();
        return;
      }
      const retryButton = event.target.closest('[data-progress-retry-incomplete]');
      const id = state.currentProgressId;
      if (retryButton && id && !retryButton.disabled) {
        retryButton.disabled = true;
        retryAudit(id, true).finally(() => { retryButton.disabled = false; });
      }
    });
  }
  if (els.refreshProgress) {
    els.refreshProgress.addEventListener('click', () => {
      if (state.currentProgressId) fetchDocumentProgress(state.currentProgressId, { silent: false });
    });
  }
  if (els.progressOpenResult) {
    els.progressOpenResult.addEventListener('click', () => {
      const id = state.currentProgressId;
      closeProgressModal();
      if (id) showResult(id);
    });
  }
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    if (els.adminAuditDetailModal && !els.adminAuditDetailModal.hidden) adminAuditCtrl?.closeDocumentDetail?.();
    else if (els.desensSpecModal && !els.desensSpecModal.hidden) els.desensSpecModal.hidden = true;
    else if (els.receiptModal && !els.receiptModal.hidden) els.receiptModal.hidden = true;
    else if (els.standardDesensModal && !els.standardDesensModal.hidden) els.standardDesensModal.hidden = true;
    else if (els.progressModal && !els.progressModal.hidden) closeProgressModal();
    else if (els.resultModal && !els.resultModal.hidden) closeResultModal();
    else if (els.uploadModal && !els.uploadModal.hidden) closeUploadModal();
    else if (els.managementDialog && !els.managementDialog.hidden && !state.batchDialogBusy) closeManagementDialog();
  });
  els.closeResult.addEventListener('click', closeResultModal);
  if (els.closeResultIcon) els.closeResultIcon.addEventListener('click', closeResultModal);
  if (els.resultModal) {
    els.resultModal.addEventListener('click', event => {
      if (event.target === els.resultModal || event.target.closest('#closeResultIcon')) {
        closeResultModal();
      }
    });
  }
  els.reauditResult.addEventListener('click', () => {
    const documentId = state.currentResultId;
    els.resultModal.hidden = true;
    state.currentResultId = '';
    state.resultsRequestedFor = '';
    state.currentMaterialsRequestVersion += 1;
    if (documentId) openMaterialSetup(documentId);
  });
  els.openReport.addEventListener('click', () => {
    if (state.currentResultId) openInlineReport(state.currentResultId);
  });
  els.downloadDesensitized.addEventListener('click', () => {
    if (state.currentResultId) downloadDocumentArtifact(state.currentResultId, 'desensitized');
  });
  els.viewTabs.forEach(tab => {
    tab.addEventListener('click', () => switchView(tab.dataset.view));
  });
  els.standardRows.addEventListener('click', event => {
    const desensBtn = event.target.closest('[data-standard-desens]');
    if (desensBtn) {
      event.preventDefault();
      desensCtrl?.openStandardDesensModal(desensBtn.dataset.standardDesens);
      return;
    }
    const button = event.target.closest('[data-standard-action]');
    if (button) {
      event.preventDefault();
      downloadStandard(button.dataset.id);
      return;
    }
    handleRowCheckboxClick(event, 'tr', 'input[type="checkbox"][data-library-select]');
  });
  els.libraryActions.addEventListener('click', event => {
    const button = event.target.closest('[data-library-action]');
    if (!button) return;
    const action = button.dataset.libraryAction;
    if (action === 'delete') showConfirm(t('confirmDeleteMany', { count: state.selectedStandards.size }), deleteSelectedStandards);
    else if (action === 'update-tags') openTagUpdateDialog();
    else if (action === 'assign') openRoleAssignment();
    else if (action === 'upload') openStandardUploadDialog();
    else if (action === 'backfill-desensitization') desensCtrl?.triggerStandardsBackfill();
  });
  els.libraryTagFilterButton.addEventListener('click', () => {
    els.libraryTagFilterMenu.hidden = !els.libraryTagFilterMenu.hidden;
    els.libraryTagFilterButton.setAttribute('aria-expanded', String(!els.libraryTagFilterMenu.hidden));
  });
  els.libraryTagFilterMenu.addEventListener('change', event => {
    const untagged = event.target.closest('[data-library-untagged]');
    if (untagged) {
      state.standardUntagged = untagged.checked;
      state.standardTagIds = [];
      els.libraryTagFilterMenu.querySelectorAll('[data-library-tag-filter]').forEach(input => { input.checked = false; });
    } else if (event.target.matches('[data-library-tag-filter]')) {
      state.standardTagIds = [...els.libraryTagFilterMenu.querySelectorAll('[data-library-tag-filter]:checked')].map(input => input.dataset.libraryTagFilter);
      state.standardUntagged = false;
      const untaggedInput = els.libraryTagFilterMenu.querySelector('[data-library-untagged]');
      if (untaggedInput) untaggedInput.checked = false;
    }
    state.standardPage = 1;
    loadStandards();
  });
  els.standardRows.addEventListener('change', event => {
    const selection = event.target.closest('[data-library-select]');
    if (!selection) return;
    selection.checked ? state.selectedStandards.add(String(selection.dataset.librarySelect)) : state.selectedStandards.delete(String(selection.dataset.librarySelect));
    renderStandards();
  });
  els.librarySelectPage.addEventListener('change', () => {
    state.selectedStandards = new Set(updateExplicitSelection([...state.selectedStandards], state.standards.map(row => row.id), els.librarySelectPage.checked));
    renderStandards();
  });
  els.librarySearch.addEventListener('input', () => { state.standardQuery = els.librarySearch.value; state.standardPage = 1; loadStandards(); });
  els.managementBody.addEventListener('change', event => {
    if (event.target.id === 'libraryMaterialType' || event.target.id === 'libraryRuleSheets') {
      handleTagUpdateWorksheetChange(event);
    } else if (event.target.id === 'assignmentAllRoles') {
      els.managementBody.querySelectorAll('[data-assignment-role]').forEach(input => { input.checked = event.target.checked; });
    } else if (event.target.matches('[data-assignment-role]')) {
      const all = els.managementBody.querySelector('#assignmentAllRoles');
      all.checked = state.accessRoles.length > 0 && [...els.managementBody.querySelectorAll('[data-assignment-role]:checked')].length === state.accessRoles.length;
    }
  });
  els.managementBody.addEventListener('click', event => {
    if (event.target.closest('[data-role-retry]')) openRoleAssignment();
    retryTagUpdateRuleSheets(event);
  });
  els.libraryPrevious.addEventListener('click', () => { if (state.standardPage > 1) { state.standardPage -= 1; loadStandards(); } });
  els.libraryNext.addEventListener('click', () => { if (state.standardPage * state.standardPageSize < state.standardTotal) { state.standardPage += 1; loadStandards(); } });
  els.libraryPageSize.addEventListener('change', () => { state.standardPageSize = Number(els.libraryPageSize.value); state.standardPage = 1; loadStandards(); });
  if (els.documentSelectAllPage) els.documentSelectAllPage.addEventListener('click', toggleSelectAllCurrentPageDocuments);
  els.documentClearSelection.addEventListener('click', () => { state.selectedDocuments.clear(); renderTable(); });
  if (els.documentBatchDesensitize) {
    els.documentBatchDesensitize.addEventListener('click', () => {
      if (els.documentBatchDesensitize.dataset?.mode === 'confirm') {
        void openBatchConfirmDesensitizeDialog();
      } else {
        void openBatchDesensitizeDialog();
      }
    });
  }
  if (els.documentBatchAudit) els.documentBatchAudit.addEventListener('click', openBatchAuditDialog);
  els.documentBatchDelete.addEventListener('click', () => showConfirm(t('confirmDeleteMany', { count: state.selectedDocuments.size }), deleteSelectedDocuments));
  els.documentPrevious.addEventListener('click', () => { if (state.documentPage > 1) { state.documentPage -= 1; loadDocuments(); } });
  els.documentNext.addEventListener('click', () => { if (state.documentPage * state.documentPageSize < state.documentTotal) { state.documentPage += 1; loadDocuments(); } });
  els.documentPageSize.addEventListener('change', () => { state.documentPageSize = Number(els.documentPageSize.value); state.documentPage = 1; loadDocuments(); });
  els.confirmCancel.addEventListener('click', () => { els.confirmDialog.hidden = true; state.confirmAction = null; });
  els.confirmAccept.addEventListener('click', async () => {
    const action = state.confirmAction;
    state.confirmAction = null;
    if (!action) {
      els.confirmDialog.hidden = true;
      return;
    }
    els.confirmAccept.disabled = true;
    els.confirmCancel.disabled = true;
    els.confirmAccept.classList?.add('is-loading');
    try {
      await action();
    } catch (error) {
      showToast(error.message, 'error');
    } finally {
      els.confirmAccept.classList?.remove('is-loading');
      els.confirmAccept.disabled = false;
      els.confirmCancel.disabled = false;
      els.confirmDialog.hidden = true;
    }
  });
  els.managementCancel.addEventListener('click', closeManagementDialog);
  if (els.closeManagementIcon) els.closeManagementIcon.addEventListener('click', () => { if (!state.batchDialogBusy) closeManagementDialog(); });
  if (els.managementDialog) {
    els.managementDialog.addEventListener('click', event => {
      if (event.target === els.managementDialog && !state.batchDialogBusy) closeManagementDialog();
    });
  }
  els.managementSave.addEventListener('click', () => state.managementAction ? state.managementAction() : closeManagementDialog());
  els.managementBody.addEventListener('click', managementEvents);
  els.setupBack.addEventListener('click', cancelMaterialSetup);
  els.cancelSetup.addEventListener('click', cancelMaterialSetup);
  if (els.reopenDesensSetup) {
    els.reopenDesensSetup.addEventListener('click', () => startConfiguredAudit({ forceDesensitize: true }));
  }
  els.startConfiguredAudit.addEventListener('click', startConfiguredAudit);
  els.standardChoices.addEventListener('change', changeMaterialSelection);
  els.standardChoices.addEventListener('click', event => {
    const desensBtn = event.target.closest('[data-setup-desens-one]');
    if (desensBtn) {
      event.preventDefault();
      void desensitizeSetupStandards([desensBtn.dataset.setupDesensOne]);
      return;
    }
    const link = event.target.closest('[data-material-download]');
    if (!link) {
      handleRowCheckboxClick(event, 'tr', 'input[type="checkbox"][data-material-kind]');
      return;
    }
    event.preventDefault();
    downloadStandard(link.dataset.materialDownload);
  });
  els.progressModalBody?.addEventListener('click', event => {
    const btn = event.target.closest('[data-progress-open-receipt]');
    if (!btn) return;
    event.preventDefault();
    const docId = btn.dataset.progressOpenReceipt || state.currentProgressId;
    if (docId && desensCtrl?.openReceiptModal) {
      void desensCtrl.openReceiptModal(docId, btn.dataset.receiptItem || '');
    }
  });
  els.materialError?.addEventListener('click', event => {
    if (event.target.closest('[data-setup-retry-load]')) {
      if (state.setupDocumentId) {
        void openMaterialSetup(state.setupDocumentId, state.setupQueue || []);
      }
      return;
    }
    if (event.target.closest('[data-setup-prune-invalid]')) {
      void pruneInvalidSelections({ andProceed: false });
      return;
    }
    if (event.target.closest('[data-setup-desens-selected]')) {
      const draft = materialDraft();
      const pageItems = (state.materialPages && state.materialPages[state.setupDocumentId]?.items) || [];
      const onPageIds = pageItems.filter(item => {
        if (!item.selected) return false;
        const ds = String(item.desensitization_status || '');
        return ds !== 'ready' && ds !== 'pending_review' && !item.desensitization_summary?.library_confirmed;
      }).map(i => String(i.id));
      const allIds = [...new Set([...(draft?.undesensitizedSelectedIds || []), ...onPageIds])];
      void desensitizeSetupStandards(allIds);
      return;
    }
    if (event.target.closest('[data-setup-remove-undesens]')) {
      const draft = materialDraft();
      const pageItems = (state.materialPages && state.materialPages[state.setupDocumentId]?.items) || [];
      const onPageIds = pageItems.filter(item => {
        if (!item.selected) return false;
        const ds = String(item.desensitization_status || '');
        return ds !== 'ready' && ds !== 'pending_review' && !item.desensitization_summary?.library_confirmed;
      }).map(i => String(i.id));
      const removeIds = [...new Set([...(draft?.undesensitizedSelectedIds || []), ...onPageIds])];
      if (removeIds.length) {
        void patchMaterialDraft({ remove_ids: removeIds }, () => loadMaterialPage(state.materialPages[state.setupDocumentId]?.page || 1));
      }
    }
  });
  els.materialSelectPage.addEventListener('change', () => updateMaterialFilterSelection(els.materialSelectPage.checked).catch(handleDraftError));
  els.materialClearSelection.addEventListener('click', clearMaterialSelection);
  els.materialTagFilterButton.addEventListener('click', () => {
    els.materialTagFilterMenu.hidden = !els.materialTagFilterMenu.hidden;
    els.materialTagFilterButton.setAttribute('aria-expanded', String(!els.materialTagFilterMenu.hidden));
  });
  els.materialTagFilterMenu.addEventListener('change', event => {
    const untagged = event.target.closest('[data-material-untagged]');
    if (untagged) {
      state.materialUntagged = untagged.checked;
      state.materialTagIds = [];
      els.materialTagFilterMenu.querySelectorAll('[data-material-tag-filter]').forEach(input => { input.checked = false; });
    } else if (event.target.matches('[data-material-tag-filter]')) {
      state.materialTagIds = [...els.materialTagFilterMenu.querySelectorAll('[data-material-tag-filter]:checked')].map(input => input.dataset.materialTagFilter);
      state.materialUntagged = false;
      const untaggedInput = els.materialTagFilterMenu.querySelector('[data-material-untagged]');
      if (untaggedInput) untaggedInput.checked = false;
    }
    loadMaterialPage(1).catch(handleDraftError);
  });
  els.materialPrevious.addEventListener('click', () => loadMaterialPage(Math.max(1, (state.materialPages[state.setupDocumentId]?.page || 1) - 1)).catch(handleDraftError));
  els.materialNext.addEventListener('click', () => loadMaterialPage((state.materialPages[state.setupDocumentId]?.page || 1) + 1).catch(handleDraftError));
  els.materialPageSize.addEventListener('change', () => { state.materialPageSize = Number(els.materialPageSize.value); loadMaterialPage(1).catch(handleDraftError); });
  els.materialSearch.addEventListener('input', () => { state.materialQuery = els.materialSearch.value; loadMaterialPage(1).catch(handleDraftError); });
  els.attachmentSelectAll.addEventListener('change', () => {
    const draft = materialDraft();
    draft.attachmentSelected = new Set(updateExplicitSelection([...draft.attachmentSelected], draft.attachments.map(item => item.id), els.attachmentSelectAll.checked));
    renderMaterialSetup();
  });
  els.attachmentClearSelection.addEventListener('click', () => { materialDraft().attachmentSelected.clear(); renderMaterialSetup(); });
  els.attachmentBatchDelete.addEventListener('click', () => showConfirm(t('confirmDeleteMany', { count: materialDraft().attachmentSelected.size }), deleteSelectedAttachments));
  els.attachmentRetryFailed.addEventListener('click', retryFailedAttachments);
  els.attachmentChoices.addEventListener('change', changeMaterialSelection);
  els.attachmentChoices.addEventListener('change', event => {
    const input = event.target.closest('[data-attachment-select]');
    if (!input) return;
    const selected = materialDraft().attachmentSelected;
    input.checked ? selected.add(input.dataset.attachmentSelect) : selected.delete(input.dataset.attachmentSelect);
    renderMaterialSetup();
  });
  els.attachmentChoices.addEventListener('click', event => {
    const button = event.target.closest('[data-remove-attachment]');
    if (button) removeReportAttachment(button.dataset.removeAttachment);
    const unselect = event.target.closest('[data-unselect-attachment]');
    if (unselect) {
      const draft = materialDraft();
      draft.attachmentIds = draft.attachmentIds.filter(id => id !== unselect.dataset.unselectAttachment);
      renderMaterialSetup();
      return;
    }
    if (!button) {
      handleRowCheckboxClick(event, '.material-choice', 'input[type="checkbox"][data-attachment-select]');
    }
  });
  els.attachmentUploadErrors.addEventListener('click', event => {
    const retry = event.target.closest('[data-retry-attachment-index]');
    if (retry) retryAttachmentUpload(Number(retry.dataset.retryAttachmentIndex));
  });
  els.addAttachmentButton.addEventListener('click', () => els.attachmentInput.click());
  els.attachmentInput.addEventListener('change', async () => {
    await uploadReportAttachments(els.attachmentInput.files);
    els.attachmentInput.value = '';
  });
  window.addEventListener('beforeunload', () => {
    window.clearTimeout(state.pollTimer);
    window.clearTimeout(state.standardsTimer);
    desensCtrl?.clearPoll?.();
  });
}

function applyLocale() {
  document.documentElement.lang = state.locale;
  document.title = t('viewAudit');
  window.parent?.postMessage({ type: 'atlasclaw:title', title: t('viewAudit') }, window.location.origin);
  document.querySelector('.page-header h1').textContent = t('viewAudit');
  document.querySelector('.page-subtitle').textContent = t('pageDescription');
  els.uploadButton.querySelector('span:last-child').textContent = t('upload');
  els.searchInput.placeholder = t('search');
  els.statusFilter.options[0].textContent = t('allStatus');
  els.statusFilter.options[1].textContent = t('statusPending');
  els.statusFilter.options[2].textContent = t('statusPreparing');
  els.statusFilter.options[3].textContent = t('statusAwaitingConfirmation');
  els.statusFilter.options[4].textContent = t('statusRunning');
  els.statusFilter.options[5].textContent = t('statusCompleted');
  els.statusFilter.options[6].textContent = t('statusFailed');
  document.getElementById('thName').textContent = t('colName');
  document.getElementById('thUploadedAt').textContent = t('colUploadedAt');
  document.getElementById('thDesensConfirm').textContent = t('colDesensConfirm');
  document.getElementById('thStatus').textContent = t('colStatus');
  document.getElementById('thResult').textContent = t('colResult');
  document.getElementById('thAuditTime').textContent = t('colAuditTime');
  els.emptyState.querySelector('h2').textContent = t('emptyTitle');
  els.emptyState.querySelector('p').textContent = t('emptyBody');
  els.cancelUpload.textContent = t('cancel');
  els.confirmUpload.textContent = t('confirmUpload');
  els.closeResult.textContent = t('close');
  els.openReport.textContent = t('openReport');
  els.downloadDesensitized.textContent = t('previewDesensitizedPdf');
  els.reportPreviewTitle.textContent = t('previewTitle');
  document.getElementById('setupTitle').textContent = t('setupTitle');
  document.getElementById('setupDescription').textContent = t('setupDescription');
  els.setupBack.textContent = t('setupBack');
  document.getElementById('sharedStandardsTitle').textContent = t('sharedStandardsTitle');
  document.getElementById('sharedStandardsDescription').textContent = t('sharedStandardsDescription');
  document.getElementById('reportAttachmentsTitle').firstChild.textContent = t('reportAttachmentsTitle') + ' ';
  document.getElementById('reportAttachmentsDescription').textContent = t('reportAttachmentsDescription');
  document.getElementById('optionalLabel').textContent = t('optional');
  els.addAttachmentButton.textContent = t('addAttachment');
  els.cancelSetup.textContent = t('setupCancelled');
  if (els.reopenDesensSetup) els.reopenDesensSetup.textContent = t('reopenDesensSetup');
  els.startConfiguredAudit.textContent = t('startConfiguredAudit');
  els.reauditResult.textContent = t('newAudit');
  document.getElementById('uploadTitle').textContent = t('uploadTitle');
  els.dropzone.querySelector('strong').textContent = t('dropzone');
  els.dropzone.querySelector('span').textContent = t('dropzoneHint');
  document.getElementById('libraryTitle').textContent = t('viewStandards');
  document.getElementById('thStandardName').textContent = t('colStandardName');
  document.getElementById('thStandardType').textContent = t('colStandardType');
  document.getElementById('thStandardTags').textContent = t('colStandardTags');
  document.getElementById('thStandardRoles').textContent = t('colStandardRoles');
  document.getElementById('thStandardUploadedBy').textContent = t('colStandardUploadedBy');
  document.getElementById('thStandardStatus').textContent = t('colStandardStatus');
  document.getElementById('thStandardDesensitization').textContent = t('colStandardDesensitization');
  document.getElementById('thStandardUploadedAt').textContent = t('colStandardUploadedAt');
  els.standardEmpty.querySelector('h2').textContent = t('standardEmptyTitle');
  els.standardEmpty.querySelector('p').textContent = t('standardEmptyBody');
  els.selectedDocumentCount.textContent = t('selectedCount', { count: state.selectedDocuments.size });
  els.documentClearSelection.textContent = t('clearSelection');
  if (els.documentBatchDesensitize) els.documentBatchDesensitize.textContent = t('batchDesensitize');
  if (els.documentBatchAudit) els.documentBatchAudit.textContent = t('batchSubmitAudit');
  els.documentBatchDelete.textContent = t('batchDelete');
  if (els.uploadAlreadyDesensitizedLabel) els.uploadAlreadyDesensitizedLabel.textContent = t('uploadAlreadyDesensitizedLabel');
  if (els.uploadAlreadyDesensitizedHint) els.uploadAlreadyDesensitizedHint.textContent = t('uploadAlreadyDesensitizedHint');
  els.documentPageSize.setAttribute('aria-label', t('pageSize'));
  els.librarySearch.placeholder = t('nameSearch');
  els.libraryTagFilterButton.textContent = t('tagFilter');
  els.materialSearch.placeholder = t('nameSearch');
  els.materialTagFilterButton.textContent = t('tagFilter');
  els.materialSelectAllLabel.textContent = t('selectAll');
  els.materialSelectPage.setAttribute('aria-label', t('selectAllFiltered'));
  els.materialFilenameHeading.textContent = t('colStandardName');
  els.materialTypeHeading.textContent = t('colStandardType');
  els.materialTagsHeading.textContent = t('colStandardTags');
  els.materialUploaderHeading.textContent = t('colStandardUploadedBy');
  els.materialDesensHeading.textContent = t('colStandardDesensitization');
  els.materialStatusHeading.textContent = t('colStandardStatus');
  els.materialUploadedHeading.textContent = t('colStandardUploadedAt');
  els.materialPageSize.setAttribute('aria-label', t('pageSize'));
  els.materialClearSelection.textContent = t('clearSelection');
  els.attachmentSelectAllLabel.textContent = t('selectAll');
  els.attachmentClearSelection.textContent = t('clearSelection');
  els.attachmentBatchDelete.textContent = t('batchDelete');
  els.attachmentRetryFailed.textContent = t('retryFailed');
  els.confirmTitle.textContent = t('confirmTitle');
  els.confirmCancel.textContent = t('cancelAction');
  els.confirmAccept.textContent = t('confirmButton');
  els.managementCancel.textContent = t('cancelAction');
  els.viewTabs.forEach(tab => {
    const key = tab.dataset.view === 'standards'
      ? 'viewStandards'
      : (tab.dataset.view === 'admin-audit' ? 'viewAdminAudit' : 'viewAudit');
    tab.textContent = t(key);
  });
  if (state.setupDocumentId && materialDraft()) renderMaterialSetup();
  if (state.currentMaterials && !els.resultModal.hidden) renderActualMaterials(state.currentMaterials);
  renderTable();
  renderStandards();
}

function start() {
  if (state.started) return;
  state.started = true;
  Object.assign(els, {
    page: document.querySelector('.audit-page'),
    rows: document.getElementById('documentRows'),
    table: document.querySelector('.document-table'),
    emptyState: document.getElementById('emptyState'),
    count: document.getElementById('documentCount'),
    uploadButton: document.getElementById('uploadButton'),
    searchInput: document.getElementById('searchInput'),
    statusFilter: document.getElementById('statusFilter'),
    uploadModal: document.getElementById('uploadModal'),
    dropzone: document.getElementById('dropzone'),
    fileInput: document.getElementById('fileInput'),
    uploadList: document.getElementById('uploadList'),
    uploadAlreadyDesensitized: document.getElementById('uploadAlreadyDesensitized'),
    uploadAlreadyDesensitizedLabel: document.getElementById('uploadAlreadyDesensitizedLabel'),
    uploadAlreadyDesensitizedHint: document.getElementById('uploadAlreadyDesensitizedHint'),
    cancelUpload: document.getElementById('cancelUpload'),
    closeUploadIcon: document.getElementById('closeUploadIcon'),
    confirmUpload: document.getElementById('confirmUpload'),
    resultModal: document.getElementById('resultModal'),
    resultTitle: document.getElementById('resultTitle'),
    resultSummary: document.getElementById('resultSummary'),
    resultBody: document.getElementById('resultBody'),
    resultMaterials: document.getElementById('resultMaterials'),
    reauditResult: document.getElementById('reauditResult'),
    reportPreview: document.getElementById('reportPreview'),
    reportPreviewLoading: document.getElementById('reportPreviewLoading'),
    reportPreviewSection: document.querySelector('.report-preview-section'),
    reportPreviewTitle: document.getElementById('reportPreviewTitle'),
    closeResult: document.getElementById('closeResult'),
    closeResultIcon: document.getElementById('closeResultIcon'),
    openReport: document.getElementById('openReport'),
    downloadDesensitized: document.getElementById('downloadDesensitized'),
    progressModal: document.getElementById('progressModal'),
    progressModalTitle: document.getElementById('progressModalTitle'),
    progressModalFile: document.getElementById('progressModalFile'),
    progressModalBody: document.getElementById('progressModalBody'),
    progressPollHint: document.getElementById('progressPollHint'),
    refreshProgress: document.getElementById('refreshProgress'),
    progressOpenResult: document.getElementById('progressOpenResult'),
    closeProgress: document.getElementById('closeProgress'),
    closeProgressIcon: document.getElementById('closeProgressIcon'),
    viewTabs: [...document.querySelectorAll('.view-tab')],
    auditView: document.getElementById('auditView'),
    standardsView: document.getElementById('standardsView'),
    setupView: document.getElementById('setupView'),
    setupReport: document.getElementById('setupReport'),
    standardSelectionCount: document.getElementById('standardSelectionCount'),
    standardChoices: document.getElementById('standardChoices'),
    attachmentChoices: document.getElementById('attachmentChoices'),
    attachmentUploadErrors: document.getElementById('attachmentUploadErrors'),
    materialError: document.getElementById('materialError'),
    setupSelectionSummary: document.getElementById('setupSelectionSummary'),
    setupBack: document.getElementById('setupBack'),
    cancelSetup: document.getElementById('cancelSetup'),
    reopenDesensSetup: document.getElementById('reopenDesensSetup'),
    setupStepDesens: document.getElementById('setupStepDesens'),
    setupStepDesensLine: document.getElementById('setupStepDesensLine'),
    setupStepDesensNum: document.getElementById('setupStepDesensNum'),
    setupStepDesensHint: document.getElementById('setupStepDesensHint'),
    startConfiguredAudit: document.getElementById('startConfiguredAudit'),
    addAttachmentButton: document.getElementById('addAttachmentButton'),
    attachmentInput: document.getElementById('attachmentInput'),
    standardRows: document.getElementById('standardRows'),
    standardTable: document.querySelector('.standards-table'),
    standardEmpty: document.getElementById('standardEmpty'),
    standardCount: document.getElementById('standardCount'),
    libraryActions: document.getElementById('libraryActions'),
    librarySelectPage: document.getElementById('librarySelectPage'),
    librarySelectHeading: document.getElementById('librarySelectHeading'),
    librarySearch: document.getElementById('librarySearch'),
    libraryTagFilterButton: document.getElementById('libraryTagFilterButton'),
    libraryTagFilterMenu: document.getElementById('libraryTagFilterMenu'),
    libraryPrevious: document.getElementById('libraryPrevious'),
    libraryNext: document.getElementById('libraryNext'),
    libraryPageLabel: document.getElementById('libraryPageLabel'),
    libraryPageSize: document.getElementById('libraryPageSize'),
    documentSelectAllPage: document.getElementById('documentSelectAllPage'),
    documentClearSelection: document.getElementById('documentClearSelection'),
    selectedDocumentCount: document.getElementById('selectedDocumentCount'),
    documentBatchDesensitize: document.getElementById('documentBatchDesensitize'),
    documentBatchAudit: document.getElementById('documentBatchAudit'),
    documentBatchDelete: document.getElementById('documentBatchDelete'),
    documentPrevious: document.getElementById('documentPrevious'),
    documentNext: document.getElementById('documentNext'),
    documentPage: document.getElementById('documentPageLabel'),
    documentPageSize: document.getElementById('documentPageSize'),
    materialSearch: document.getElementById('materialSearch'),
    materialTable: document.querySelector('.material-standards-table'),
    materialStandardsEmpty: document.getElementById('materialStandardsEmpty'),
    materialPager: document.getElementById('materialPager'),
    materialTagFilterButton: document.getElementById('materialTagFilterButton'),
    materialTagFilterMenu: document.getElementById('materialTagFilterMenu'),
    materialSelectPage: document.getElementById('materialSelectPage'),
    materialSelectAllLabel: document.getElementById('materialSelectAllLabel'),
    materialFilenameHeading: document.getElementById('materialFilenameHeading'),
    materialTypeHeading: document.getElementById('materialTypeHeading'),
    materialTagsHeading: document.getElementById('materialTagsHeading'),
    materialUploaderHeading: document.getElementById('materialUploaderHeading'),
    materialDesensHeading: document.getElementById('materialDesensHeading'),
    materialStatusHeading: document.getElementById('materialStatusHeading'),
    materialUploadedHeading: document.getElementById('materialUploadedHeading'),
    materialClearSelection: document.getElementById('materialClearSelection'),
    materialPageLabel: document.getElementById('materialPageLabel'),
    materialPrevious: document.getElementById('materialPrevious'),
    materialNext: document.getElementById('materialNext'),
    materialPageSize: document.getElementById('materialPageSize'),
    attachmentSelectionControls: document.getElementById('attachmentSelectionControls'),
    attachmentToolbar: document.getElementById('attachmentToolbar'),
    attachmentSelectAll: document.getElementById('attachmentSelectAll'),
    attachmentSelectAllLabel: document.getElementById('attachmentSelectAllLabel'),
    attachmentClearSelection: document.getElementById('attachmentClearSelection'),
    attachmentBatchDelete: document.getElementById('attachmentBatchDelete'),
    attachmentRetryFailed: document.getElementById('attachmentRetryFailed'),
    managementDialog: document.getElementById('managementDialog'),
    managementTitle: document.getElementById('managementTitle'),
    closeManagementIcon: document.getElementById('closeManagementIcon'),
    managementBody: document.getElementById('managementBody'),
    managementCancel: document.getElementById('managementCancel'),
    managementSave: document.getElementById('managementSave'),
    confirmDialog: document.getElementById('confirmDialog'),
    confirmTitle: document.getElementById('confirmTitle'),
    confirmMessage: document.getElementById('confirmMessage'),
    confirmCancel: document.getElementById('confirmCancel'),
    confirmAccept: document.getElementById('confirmAccept'),
    desensitizationConfirmView: document.getElementById('desensitizationConfirmView'),
    desensBackToSetup: document.getElementById('desensBackToSetup'),
    desensDocName: document.getElementById('desensDocName'),
    desensQueueBadge: document.getElementById('desensQueueBadge'),
    desensSpecButton: document.getElementById('desensSpecButton'),
    desensDownloadZip: document.getElementById('desensDownloadZip'),
    desensPreparingPanel: document.getElementById('desensPreparingPanel'),
    desensPreparingTitle: document.getElementById('desensPreparingTitle'),
    desensPreparingBar: document.getElementById('desensPreparingBar'),
    desensPreparingMessage: document.getElementById('desensPreparingMessage'),
    desensPreparingScope: document.getElementById('desensPreparingScope'),
    desensCancelPreparing: document.getElementById('desensCancelPreparing'),
    desensWorkbenchBody: document.getElementById('desensWorkbenchBody'),
    desensGateBanner: document.getElementById('desensGateBanner'),
    desensWorkbenchScope: document.getElementById('desensWorkbenchScope'),
    libraryDesensSpecLink: document.getElementById('libraryDesensSpecLink'),
    desensOcrBanner: document.getElementById('desensOcrBanner'),
    desensPriorBanner: document.getElementById('desensPriorBanner'),
    desensFilterTabs: document.getElementById('desensFilterTabs'),
    desensItemGroups: document.getElementById('desensItemGroups'),
    desensPreviewHeader: document.getElementById('desensPreviewHeader'),
    desensPreviewToolbar: document.getElementById('desensPreviewToolbar'),
    desensWarningsBar: document.getElementById('desensWarningsBar'),
    desensPreviewBody: document.getElementById('desensPreviewBody'),
    desensPreviewPager: document.getElementById('desensPreviewPager'),
    desensItemFooter: document.getElementById('desensItemFooter'),
    desensSignoffBar: document.getElementById('desensSignoffBar'),
    desensSignoffProgress: document.getElementById('desensSignoffProgress'),
    desensDeclarationCheck: document.getElementById('desensDeclarationCheck'),
    desensCancelButton: document.getElementById('desensCancelButton'),
    desensConfirmOnlyButton: document.getElementById('desensConfirmOnlyButton'),
    desensConfirmButton: document.getElementById('desensConfirmButton'),
    desensReplaceFileInput: document.getElementById('desensReplaceFileInput'),
    standardDesensModal: document.getElementById('standardDesensModal'),
    standardDesensTitle: document.getElementById('standardDesensTitle'),
    standardDesensSubtitle: document.getElementById('standardDesensSubtitle'),
    standardDesensBody: document.getElementById('standardDesensBody'),
    standardDesensReplaceInput: document.getElementById('standardDesensReplaceInput'),
    closeStandardDesens: document.getElementById('closeStandardDesens'),
    closeStandardDesensIcon: document.getElementById('closeStandardDesensIcon'),
    confirmStandardDesensBtn: document.getElementById('confirmStandardDesensBtn'),
    receiptModal: document.getElementById('receiptModal'),
    receiptModalBody: document.getElementById('receiptModalBody'),
    receiptDownloadZip: document.getElementById('receiptDownloadZip'),
    closeReceipt: document.getElementById('closeReceipt'),
    closeReceiptIcon: document.getElementById('closeReceiptIcon'),
    desensSpecModal: document.getElementById('desensSpecModal'),
    desensSpecBody: document.getElementById('desensSpecBody'),
    closeDesensSpec: document.getElementById('closeDesensSpec'),
    closeDesensSpecIcon: document.getElementById('closeDesensSpecIcon'),
    desensBusyModal: document.getElementById('desensBusyModal'),
    desensBusyTitle: document.getElementById('desensBusyTitle'),
    desensBusyPct: document.getElementById('desensBusyPct'),
    desensBusyBar: document.getElementById('desensBusyBar'),
    desensBusyMessage: document.getElementById('desensBusyMessage'),
    adminAuditTab: document.getElementById('adminAuditTab'),
    adminAuditView: document.getElementById('adminAuditView'),
    adminAuditKpis: document.getElementById('adminAuditKpis'),
    adminAuditSearch: document.getElementById('adminAuditSearch'),
    adminAuditActorFilter: document.getElementById('adminAuditActorFilter'),
    adminDesensFilter: document.getElementById('adminDesensFilter'),
    adminAuditStatusFilter: document.getElementById('adminAuditStatusFilter'),
    adminLifecycleFilter: document.getElementById('adminLifecycleFilter'),
    adminCategoryFilter: document.getElementById('adminCategoryFilter'),
    adminDateFrom: document.getElementById('adminDateFrom'),
    adminDateTo: document.getElementById('adminDateTo'),
    adminFilterReset: document.getElementById('adminFilterReset'),
    adminAuditRefresh: document.getElementById('adminAuditRefresh'),
    adminAuditExportCsv: document.getElementById('adminAuditExportCsv'),
    adminDocTableWrap: document.getElementById('adminDocTableWrap'),
    adminDocRows: document.getElementById('adminDocRows'),
    adminDocEmpty: document.getElementById('adminDocEmpty'),
    adminEventTableWrap: document.getElementById('adminEventTableWrap'),
    adminEventRows: document.getElementById('adminEventRows'),
    adminEventEmpty: document.getElementById('adminEventEmpty'),
    adminAuditCount: document.getElementById('adminAuditCount'),
    adminAuditPrev: document.getElementById('adminAuditPrev'),
    adminAuditPageLabel: document.getElementById('adminAuditPageLabel'),
    adminAuditNext: document.getElementById('adminAuditNext'),
    adminAuditPageSize: document.getElementById('adminAuditPageSize'),
    adminAuditDetailModal: document.getElementById('adminAuditDetailModal'),
    adminAuditDetailTitle: document.getElementById('adminAuditDetailTitle'),
    adminAuditDetailSubtitle: document.getElementById('adminAuditDetailSubtitle'),
    adminAuditDetailBody: document.getElementById('adminAuditDetailBody'),
    closeAdminAuditDetail: document.getElementById('closeAdminAuditDetail'),
    closeAdminAuditDetailIcon: document.getElementById('closeAdminAuditDetailIcon'),
    toast: document.getElementById('toast'),
  });
  desensCtrl = createDesensitizationController({
    api, apiBase, escapeHtml, formatTime, showToast, notifyCore, showConfirm,
    openManagementDialog, closeManagementDialog, loadDocuments, loadStandards,
    switchView, openMaterialSetup, findDocument, state, els,
  });
  desensCtrl.bindDesensitizationEvents();
  adminAuditCtrl = createAdminAuditController({
    api, apiBase, serverUrl, escapeHtml, formatTime, formatDurationHuman, showToast, fileBadge, els,
    attachPdfScrollViewer, scrollToPdfPage, isEagerPdfPage, renderDocxSheetHtml,
  });
  adminAuditCtrl.bindAdminAuditEvents();
  if (els.reportPreview && typeof els.reportPreview.addEventListener === 'function') {
    const hidePreviewLoading = () => {
      if (els.reportPreviewLoading) els.reportPreviewLoading.hidden = true;
    };
    els.reportPreview.addEventListener('load', hidePreviewLoading);
    els.reportPreview.addEventListener('error', hidePreviewLoading);
  }
  bindEvents();
  if (typeof document.addEventListener === 'function') {
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && state.started && state.items.some(item => item.status === 'running' || item.status === 'preparing')) {
        loadDocuments();
      }
    });
  }
  applyLocale();
  switchView('audit');
  loadDocuments();
  void refreshLibraryAccess();
}

window.addEventListener('message', event => {
  if (event.origin !== window.location.origin) return;
  const data = event.data;
  if (!data || data.type !== 'atlasclaw:init') return;
  const prevApiBase = apiBase();
  state.basePath = String(data.basePath || '');
  state.providerInstance = String(
    data.provider?.instance || data.provider?.instanceName || data.providerInstance || '',
  );
  state.locale = String(data.locale || 'zh-CN');
  document.documentElement.dataset.theme = data.theme || 'light';
  applyLocale();
  if (!state.started || apiBase() !== prevApiBase) {
    loadDocuments();
    void refreshLibraryAccess();
  }
});

try {
  window.parent?.postMessage({ type: 'atlasclaw:ready', version: 1 }, window.location.origin);
} catch (error) {
  console.warn('[audit-report] ready signal failed', error);
}

start();
window.setTimeout(() => { if (!state.started) start(); }, 1500);
