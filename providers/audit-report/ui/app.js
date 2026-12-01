/*
 *  Copyright 2026 Qianyun, Inc., All rights reserved.
 *  文件审核 provider UI (Provider Extension Standard v1).
 */

const MESSAGES = {
  'zh-CN': {
    pageDescription: '您可以上传检测或试验报告，平台将依据标准库中的审核规范、检测标准和设备台账审核文档，并生成包含审核结论、问题说明及定位依据的审核报告，供您核查和下载。',
    upload: '上传文档',
    search: '搜索文档名称',
    allStatus: '全部状态',
    statusPending: '待审核',
    statusRunning: '审核中',
    statusCompleted: '审核完成',
    statusFailed: '审核失败',
    colName: '文档名称',
    colUploadedAt: '上传时间',
    colStatus: '处理状态',
    colResult: '审核结果',
    colActions: '操作',
    emptyTitle: '还没有文档',
    emptyBody: '点击右上角“上传文档”开始审核。',
    count: '共 {count} 份文档',
    startAudit: '开始审核',
    viewProgress: '查看进度',
    viewResult: '查看结果',
    downloadReport: '下载报告',
    reaudit: '重新审核',
    delete: '删除',
    noFindings: '未发现问题',
    findings: '{total} 条问题 · {review} 条待复核',
    incompleteFindings: '0 条已确认问题 · {review} 条待复核',
    incompleteNoFindings: '报告已生成，部分结论未明确，请核查待复核项',
    uploadTitle: '上传文档',
    dropzone: '拖拽支持的文件到此处',
    dropzoneHint: '或点击选择文件',
    cancel: '取消',
    confirmUpload: '开始上传',
    close: '关闭',
    openReport: '打开报告',
    previewTitle: '报告预览',
    viewDetails: '查看详情',
    colRule: '规则',
    colCheck: '检查项',
    colVerdict: '判定',
    colPage: '页码',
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
    uploadStandard: '上传检测标准',
    standardHint: '支持 PDF、Word、Markdown、文本、Excel、JSON、XML 和图片格式。共享资料根据角色授权显示。',
    colStandardName: '资料文件',
    colStandardUploadedBy: '上传用户',
    colStandardStatus: '读取/编译状态',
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
    recompile: '重新编译',
    recompileStarted: '已重新开始编译',
    unsupportedStandard: '仅支持 .pdf、.doc、.docx、.md、.markdown、.txt、.xls、.xlsx、.xlsm、.json、.xml、.png、.jpg、.jpeg、.webp、.bmp、.tif、.tiff、.gif 文件',
    download: '下载',
    uploading: '正在上传 {name}',
    uploadFailed: '上传失败：{message}',
    auditStarted: '已开始审核',
    auditFailed: '操作失败：{message}',
    deleted: '已删除',
    unsupported: '仅支持 .pdf、.doc、.docx、.md、.markdown、.txt、.xls、.xlsx、.xlsm、.json、.xml、.png、.jpg、.jpeg、.webp、.bmp、.tif、.tiff、.gif 文件',
    grades: 'A 级 {A} · B 级 {B} · C 级 {C}',
    progress: '审核中 · {progress}%',
    failedSummary: '审核失败',
    coverageLimit: '文档超出完整审核范围，请拆分后重试',
    auditInterrupted: '服务重启导致审核中断，请重试',
    reportNotReady: '报告尚未生成，请先完成审核',
    timeFilter: '上传时间',
    setupTitle: '审核资料',
    setupDescription: '确认参考文档后，即可开始审核。',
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
    noReferenceMaterials: '未选择参考资料，将按平台审核规则检查。',
    unavailableMaterials: '部分已选资料不可用。请取消选中或移除不可用资料后再开始审核。',
    unavailable: '不可用',
    materialsLoadFailed: '审核资料加载失败：{message}',
    attachmentUploadFailed: '附件上传失败：{message}',
    attachmentFileError: '{name}：{message}',
    retry: '重试',
    attachmentDeleted: '附件已移除',
    attachmentDeleteConfirm: '确定移除这份本次报告附件？',
    attachmentRemoveFailed: '附件移除失败：{message}',
    startConfiguredAudit: '开始审核',
    setupCancelled: '取消',
    setupSavedFailed: '审核未能启动，已保留当前选择。{message}',
    nextReport: '已开始审核，继续配置下一份报告',
    resultMaterialsTitle: '本次实际使用的资料',
    resultMaterialsLoading: '正在加载本次审核资料…',
    resultMaterialsEmpty: '没有可显示的资料清单。',
    resultMaterialsUnavailable: '本次审核未记录实际资料清单。',
    attachmentSource: '本次报告附件',
    standardsSource: '共享检测标准库',
    baseRulesSource: '平台基础审核规则',
    rulePackSource: '共享标准规则包',
    frozenSnapshotNote: '本清单对应审核启动时固定的文件版本。',
    newAudit: '更换资料重新审核',
    previewDesensitizedPdf: '预览脱敏 PDF',
    downloadWord: '下载 Word',
    generateWord: '生成 Word 报告',
    selectedCount: '已选 {count} 项',
    pageOf: '第 {page} / {pages} 页',
    selectPage: '选中本页',
    clearSelection: '清空选择',
    batchDelete: '批量删除',
    pageSize: '每页条数',
    nameSearch: '搜索文件名',
    tagFilter: '按 Tag 筛选（匹配任一）',
    untagged: '未设置 Tag',
    noAccessStandards: '当前角色暂无可用共享资料。您仍可上传报告并按基础规则审核。',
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
    roleAssignment: '共享资料可见范围',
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
    invalidMaterials: '有 {count} 份资料的访问权限已变化。请重新确认资料选择后再开始。',
    previewUnavailable: '预览暂不可用',
    needsAuditForWord: '需要重新审核后生成 Word',
    reportGeneratedAt: '生成时间：{time}',
    librarySelection: '已选 {count} 份共享资料',
    noPermission: '您没有执行此操作的权限。',
    selectDocument: '选择 {name}',
  },
  'en-US': {
    pageDescription: 'Upload a test report. The platform checks it against the audit requirements, test standards and equipment ledger in the standards library, then generates an audit report with conclusions, findings and supporting references for you to review and download.',
    upload: 'Upload',
    search: 'Search document name',
    allStatus: 'All statuses',
    statusPending: 'Pending',
    statusRunning: 'Auditing',
    statusCompleted: 'Completed',
    statusFailed: 'Audit failed',
    colName: 'Document',
    colUploadedAt: 'Uploaded',
    colStatus: 'Status',
    colResult: 'Result',
    colActions: 'Actions',
    emptyTitle: 'No documents yet',
    emptyBody: 'Use “Upload” to start an audit.',
    count: '{count} document(s)',
    startAudit: 'Start audit',
    viewProgress: 'View progress',
    viewResult: 'View result',
    downloadReport: 'Download report',
    reaudit: 'Re-audit',
    delete: 'Delete',
    noFindings: 'No findings',
    findings: '{total} finding(s) · {review} to review',
    incompleteFindings: '0 confirmed findings · {review} to review',
    incompleteNoFindings: 'Report generated; some conclusions are unclear. Review the pending items.',
    uploadTitle: 'Upload documents',
    dropzone: 'Drop supported documents here',
    dropzoneHint: 'or click to choose files',
    cancel: 'Cancel',
    confirmUpload: 'Upload',
    close: 'Close',
    openReport: 'Open report',
    previewTitle: 'Report preview',
    viewDetails: 'View details',
    colRule: 'Rule',
    colCheck: 'Check',
    colVerdict: 'Verdict',
    colPage: 'Page',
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
    uploadStandard: 'Upload standards',
    standardHint: 'Supported files include PDF, Word, Markdown, text, Excel, JSON, XML, and images. Materials are shown according to role access.',
    colStandardName: 'Material',
    colStandardUploadedBy: 'Uploaded by',
    colStandardStatus: 'Read / compile status',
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
    recompile: 'Recompile',
    recompileStarted: 'Recompiling',
    unsupportedStandard: 'Only .pdf, .doc, .docx, .md, .markdown, .txt, .xls, .xlsx, .xlsm, .json, .xml, .png, .jpg, .jpeg, .webp, .bmp, .tif, .tiff, and .gif files are supported',
    download: 'Download',
    uploading: 'Uploading {name}',
    uploadFailed: 'Upload failed: {message}',
    auditStarted: 'Audit started',
    auditFailed: 'Action failed: {message}',
    deleted: 'Deleted',
    unsupported: 'Only .pdf, .doc, .docx, .md, .markdown, .txt, .xls, .xlsx, .xlsm, .json, .xml, .png, .jpg, .jpeg, .webp, .bmp, .tif, .tiff, and .gif files are supported',
    grades: 'A {A} · B {B} · C {C}',
    progress: 'Auditing · {progress}%',
    failedSummary: 'Audit failed',
    coverageLimit: 'Split the document and retry to audit all its content',
    auditInterrupted: 'The service restarted during the audit. Please retry.',
    reportNotReady: 'The report is not ready yet. Finish the audit first.',
    timeFilter: 'Upload time',
    setupTitle: 'Audit materials',
    setupDescription: 'Confirm the reference files before starting the audit.',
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
    noReferenceMaterials: 'No reference materials selected. The platform audit rules will still run.',
    unavailableMaterials: 'Some selected materials are unavailable. Deselect or remove them before starting the audit.',
    unavailable: 'Unavailable',
    materialsLoadFailed: 'Could not load audit materials: {message}',
    attachmentUploadFailed: 'Attachment upload failed: {message}',
    attachmentFileError: '{name}: {message}',
    retry: 'Retry',
    attachmentDeleted: 'Attachment removed',
    attachmentDeleteConfirm: 'Remove this attachment from the current report?',
    attachmentRemoveFailed: 'Could not remove attachment: {message}',
    startConfiguredAudit: 'Start audit',
    setupCancelled: 'Cancel',
    setupSavedFailed: 'The audit could not start. Your current selections are saved here. {message}',
    nextReport: 'Audit started. Configure the next report.',
    resultMaterialsTitle: 'Materials used in this audit',
    resultMaterialsLoading: 'Loading materials used in this audit…',
    resultMaterialsEmpty: 'No material manifest is available.',
    resultMaterialsUnavailable: 'The materials actually used for this audit were not recorded.',
    attachmentSource: 'Report attachment',
    standardsSource: 'Shared test standards library',
    baseRulesSource: 'Platform base audit rules',
    rulePackSource: 'Shared standard rule pack',
    frozenSnapshotNote: 'This list reflects the file versions frozen when the audit started.',
    newAudit: 'Change materials and re-audit',
    previewDesensitizedPdf: 'Preview desensitized PDF',
    downloadWord: 'Download Word',
    generateWord: 'Generate Word report',
    selectedCount: '{count} selected',
    pageOf: 'Page {page} of {pages}',
    selectPage: 'Select this page',
    clearSelection: 'Clear selection',
    batchDelete: 'Delete selected',
    pageSize: 'Rows per page',
    nameSearch: 'Search filenames',
    tagFilter: 'Filter by tags (match any)',
    untagged: 'Untagged',
    noAccessStandards: 'No shared materials are assigned to your roles. You can still upload reports and audit with base rules.',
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
    roleAssignment: 'Shared material access',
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
    operationFailed: 'Action failed: {message}',
    partialFailure: '{succeeded} succeeded, {failed} failed. Failed items remain selected.',
    conflictReloaded: 'Another window changed the selection. Review the latest selection.',
    tagAll: 'All tags',
    noTags: 'No tags yet',
    currentRoleNoDocs: 'No shared materials are assigned to your roles',
    invalidMaterials: '{count} materials are no longer accessible. Review the selection before starting.',
    previewUnavailable: 'Preview is not available yet',
    needsAuditForWord: 'Run a new audit to generate Word',
    reportGeneratedAt: 'Generated {time}',
    librarySelection: '{count} shared materials selected',
    noPermission: 'You do not have permission to perform this action.',
    selectDocument: 'Select {name}',
  },
};

const SUPPORTED_UPLOAD_EXTENSIONS = [
  '.pdf', '.doc', '.docx', '.md', '.markdown', '.txt', '.xls', '.xlsx', '.xlsm', '.json', '.xml',
  '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff', '.gif',
];

function hasSupportedUploadExtension(filename) {
  const name = String(filename || '').toLowerCase();
  return SUPPORTED_UPLOAD_EXTENSIONS.some(extension => name.endsWith(extension));
}

function partitionUploadFiles(fileList) {
  const accepted = [];
  const rejected = [];
  for (const file of Array.from(fileList || [])) (hasSupportedUploadExtension(file.name) ? accepted : rejected).push(file);
  return { accepted, rejected };
}

function fileBadge(filename) {
  const extension = (String(filename || '').match(/\.[^.]+$/)?.[0] || '.pdf').toLowerCase();
  const label = extension.slice(1).toUpperCase();
  const type = extension === '.docx' ? 'docx' : (extension === '.pdf' ? 'pdf' : (['.xls', '.xlsx', '.xlsm'].includes(extension) ? 'excel' : ''));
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
  operations: { 'library.manage': false, 'library.tags.manage': false, 'library.access.manage': false },
  accessRoles: [],
  view: 'audit',
  filter: '',
  query: '',
  days: '',
  pendingFiles: [],
  uploadValidationFailures: [],
  reportUploadResults: [],
  retryingReportUpload: false,
  uploadQueueIds: [],
  uploadQueueDocs: [],
  reportUploading: false,
  materialDrafts: Object.create(null),
  materialPages: Object.create(null),
  materialQuery: '',
  materialTagIds: [],
  materialUntagged: false,
  materialPageSize: 20,
  materialRequestVersion: 0,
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
  started: false,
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

async function api(path, options = {}) {
  const response = await fetch(`${apiBase()}${path}`, {
    credentials: 'same-origin',
    ...options,
  });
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
  let payload = null;
  try { payload = await response.json(); } catch (_) { payload = null; }
  if (!response.ok) {
    const detail = payload?.detail;
    const message = typeof detail === 'string' ? detail : (detail?.message || `HTTP ${response.status}`);
    throw new Error(message);
  }
  return payload;
}

function formatTime(value) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString(state.locale, {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  });
}

function statusLabel(status) {
  return {
    pending: t('statusPending'),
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
  return '—';
}

function resultActions(document) {
  const actions = document.actions || [];
  const buttons = [];
  const add = (action, label, style = '') => buttons.push(
    `<button type="button" class="action ${style}" data-action="${action}" data-id="${escapeHtml(document.id)}">${escapeHtml(label)}</button>`
  );
  if (actions.includes('view_progress')) add('result', t('viewProgress'));
  if (actions.includes('view_result')) add('result', t('viewResult'));
  if (document.status === 'failed' && !actions.includes('view_progress') && !actions.includes('view_result')) {
    add('result', t('viewDetails'));
  }
  if (actions.includes('preview_desensitized') && serverUrl(document.urls?.desensitized)) {
    add('preview-desensitized', t('previewDesensitizedPdf'));
  }
  if (actions.includes('download_report') && document.report_format === 'docx' && serverUrl(document.urls?.report_download)) {
    add('download-report', t('downloadWord'));
  } else if (actions.includes('generate_word')) {
    add('generate-word', t('generateWord'));
  }
  return buttons.join('');
}

function actionButtons(document) {
  const actions = document.actions || [];
  const buttons = [];
  const add = (action, label, style = '') => buttons.push(
    `<button type="button" class="action ${style}" data-action="${action}" data-id="${escapeHtml(document.id)}">${escapeHtml(label)}</button>`
  );
  if (actions.includes('start_audit')) add('audit', t('startAudit'));
  if (actions.includes('retry')) add('retry', t('retry'));
  if (actions.includes('reaudit')) add('reaudit', t('reaudit'));
  if (actions.includes('delete')) add('delete', t('delete'), 'danger');
  return buttons.join('');
}

function renderDocumentRow(document) {
  return `
    <tr>
      <td class="name-cell">
        <input type="checkbox" class="row-select" data-document-select="${escapeHtml(document.id)}" ${state.selectedDocuments.has(String(document.id)) ? 'checked' : ''} aria-label="${escapeHtml(t('selectDocument', { name: document.file_name }))}">
        ${fileBadge(document.file_name)}
        <span class="file-name" title="${escapeHtml(document.file_name)}">${escapeHtml(document.file_name)}</span>
      </td>
      <td>${escapeHtml(formatTime(document.created_at))}</td>
      <td><span class="status status-${escapeHtml(document.status)}">${escapeHtml(statusLabel(document.status))}</span></td>
      <td class="result-cell"><span class="result-summary">${escapeHtml(resultText(document))}</span><div class="result-actions">${resultActions(document)}</div></td>
      <td class="actions-cell"><div class="row-actions">${actionButtons(document)}</div></td>
    </tr>
  `;
}

function filteredItems() {
  return state.items;
}

function renderTable() {
  const items = filteredItems();
  els.rows.innerHTML = items.map(renderDocumentRow).join('');
  els.emptyState.hidden = items.length > 0;
  els.table.hidden = items.length === 0;
  els.count.textContent = t('count', { count: state.documentTotal });
  els.documentPage.textContent = t('pageOf', { page: state.documentPage, pages: Math.max(1, Math.ceil(state.documentTotal / state.documentPageSize)) });
  els.documentPrevious.disabled = state.documentPage <= 1;
  els.documentNext.disabled = state.documentPage * state.documentPageSize >= state.documentTotal;
  els.selectedDocumentCount.textContent = t('selectedCount', { count: state.selectedDocuments.size });
  els.documentSelectPage.checked = items.length > 0 && items.every(item => state.selectedDocuments.has(String(item.id)));
  els.documentClearSelection.disabled = state.selectedDocuments.size === 0;
  els.documentBatchDelete.disabled = state.selectedDocuments.size === 0;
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
    if (state.items.some(item => item.status === 'running')) {
      state.pollTimer = window.setTimeout(loadDocuments, 3000);
    }
  } catch (error) {
    showToast(error.message, 'error');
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
  els.downloadAudit.hidden = !actions.includes('download_report') || !serverUrl(document.urls?.report_download);
  els.downloadAudit.textContent = t('downloadWord');
  els.generateWord.hidden = !actions.includes('generate_word');
  const previewUrl = actions.includes('view_result') ? reportPreviewUrl(document) : '';
  els.openReport.hidden = !previewUrl;
  els.reportPreviewTitle.textContent = t('previewTitle');
  els.reportPreviewSection.hidden = !previewUrl;
  els.reportPreview.hidden = !previewUrl;

  if (els.reportPreview.dataset.previewUrl !== previewUrl) {
    els.reportPreview.src = previewUrl || 'about:blank';
    els.reportPreview.dataset.previewUrl = previewUrl;
  }
}

function reportPreviewUrl(document) {
  const url = serverUrl(document?.urls?.report_preview || document?.urls?.report);
  if (!url) return '';
  const version = document.report_version || document.artifact_version
    || (document.status === 'completed' ? document.updated_at : '');
  if (!version) return url;
  try {
    const versioned = new URL(url, window.location.origin);
    versioned.searchParams.set('artifact_version', String(version));
    return versioned.href;
  } catch (_) {
    return url;
  }
}

function standardStatusLabel(standard) {
  const labels = [];
  if (standard.read_status) {
    labels.push(t({ reading: 'readStatusReading', ready: 'readStatusReady', failed: 'readStatusFailed' }[standard.read_status] || 'readStatusReady'));
  }
  if (standard.status === 'compiling') labels.push(t('statusCompiling'));
  else if (standard.status === 'failed' && !standard.read_status) labels.push(t('statusCompileFailed'));
  else if (standard.status === 'active') labels.push(t('statusActive'));
  return labels.join(' · ') || t('statusActive');
}

function standardBadge(standard) {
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
  draft.selectedCount = draftSelectedCount(payload, draft.selectedCount);
  if (payload.invalid_selection_count != null) draft.invalidSelectionCount = Number(payload.invalid_selection_count);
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
  const buttons = [`<span class="muted">${escapeHtml(t('librarySelection', { count: selectedCount }))}</span>`];
  if (operations['library.manage']) {
    buttons.push(`<button type="button" class="btn danger-button" data-library-action="delete" ${selectedCount ? '' : 'disabled'}>${escapeHtml(t('batchDelete'))}</button>`);
    buttons.push(`<button type="button" class="btn" data-library-action="add-tags" ${selectedCount ? '' : 'disabled'}>${escapeHtml(t('addTags'))}</button>`);
    buttons.push(`<button type="button" class="btn" data-library-action="remove-tags" ${selectedCount ? '' : 'disabled'}>${escapeHtml(t('removeTags'))}</button>`);
  }
  if (operations['library.access.manage']) buttons.push(`<button type="button" class="btn" data-library-action="assign" ${selectedCount ? '' : 'disabled'}>${escapeHtml(t('assignRoles'))}</button>`);
  if (operations['library.tags.manage']) buttons.push(`<button type="button" class="btn" data-library-action="tags">${escapeHtml(t('manageTags'))}</button>`);
  return buttons.join('');
}

function renderTagOptions(selectedIds = []) {
  if (!state.tags.length) return `<option value="" disabled>${escapeHtml(t('noTags'))}</option>`;
  return state.tags.map(tag => `<option value="${escapeHtml(tag.id)}" ${selectedIds.includes(String(tag.id)) ? 'selected' : ''}>${escapeHtml(tag.name)} (${Number(tag.document_count) || 0})</option>`).join('');
}

function renderLibraryPage() {
  const pageCount = Math.max(1, Math.ceil(state.standardTotal / state.standardPageSize));
  els.standardCount.textContent = t('standardCount', { count: state.standardTotal });
  els.libraryPageLabel.textContent = t('pageOf', { page: state.standardPage, pages: pageCount });
  els.libraryPrevious.disabled = state.standardPage <= 1;
  els.libraryNext.disabled = state.standardPage >= pageCount;
  els.librarySelectPage.checked = state.standards.length > 0 && state.standards.every(row => state.selectedStandards.has(String(row.id)));
  els.libraryClearSelection.disabled = state.selectedStandards.size === 0;
  els.libraryBulkToolbar.innerHTML = renderLibraryToolbar({ operations: state.operations }, state.selectedStandards.size);
  els.standardRows.innerHTML = state.standards.map(standard => {
    const badge = standardBadge(standard);
    const tags = (standard.tags || []).map(tag => escapeHtml(typeof tag === 'string' ? tag : tag.name)).join(', ');
    const title = standard.read_error || standard.error_message ? ` title="${escapeHtml(standard.read_error || standard.error_message)}"` : '';
    return `<tr>
      <td><input type="checkbox" data-library-select="${escapeHtml(standard.id)}" ${state.selectedStandards.has(String(standard.id)) ? 'checked' : ''} aria-label="${escapeHtml(t('selectDocument', { name: standard.file_name }))}"></td>
      <td class="name-cell">${fileBadge(standard.extension || standard.file_name)}<span class="standard-name"><span class="file-name" title="${escapeHtml(standard.file_name)}">${escapeHtml(standard.file_name)}</span><small>${escapeHtml(tags)}</small></span></td>
      <td>${escapeHtml(standard.uploaded_by || '—')}</td>
      <td><span class="status status-${badge}"${title}>${escapeHtml(standardStatusLabel(standard))}</span></td>
      <td>${escapeHtml(formatTime(standard.created_at))}</td>
      <td class="actions-cell"><div class="row-actions"><button type="button" class="action" data-standard-action="download" data-id="${escapeHtml(standard.id)}">${escapeHtml(t('download'))}</button>${state.operations['library.manage'] && standard.pack && standard.status !== 'compiling' ? `<button type="button" class="action" data-standard-action="recompile" data-id="${escapeHtml(standard.id)}">${escapeHtml(t('recompile'))}</button>` : ''}</div></td>
    </tr>`;
  }).join('');
  els.standardEmpty.hidden = state.standardTotal > 0;
  els.standardEmpty.querySelector('p').textContent = !state.operations['library.manage'] && state.standardTotal === 0 ? t('currentRoleNoDocs') : t('standardEmptyBody');
  els.standardTable.hidden = state.standardTotal === 0;
}

function renderStandards() {
  renderLibraryPage();
}

async function loadStandards() {
  window.clearTimeout(state.standardsTimer);
  const requestVersion = ++state.libraryRequestVersion;
  try {
    const [access, tags] = await Promise.all([api('/library/access'), api('/tags')]);
    if (requestVersion !== state.libraryRequestVersion) return;
    state.operations = access.operations || {};
    state.tags = tags.items || [];
    const query = libraryQuery({ page: state.standardPage, pageSize: state.standardPageSize, q: state.standardQuery, tagIds: state.standardTagIds, untagged: state.standardUntagged });
    const payload = await api(`/standards${query}`);
    if (requestVersion !== state.libraryRequestVersion) return;
    state.standards = payload.items || [];
    state.standardTotal = Number(payload.total) || 0;
    state.standardPage = Number(payload.page) || state.standardPage;
    state.standardPageSize = Number(payload.page_size) || state.standardPageSize;
    if (!state.standards.length && state.standardPage > Math.max(1, Math.ceil(state.standardTotal / state.standardPageSize))) {
      state.standardPage = Math.max(1, Math.ceil(state.standardTotal / state.standardPageSize));
      return loadStandards();
    }
    els.standardUploadButton.hidden = !state.operations['library.manage'];
    els.libraryTagFilter.innerHTML = renderTagOptions(state.standardTagIds);
    els.materialTagFilter.innerHTML = renderTagOptions(state.materialTagIds || []);
    renderStandards();
    if (state.standards.some(item => item.status === 'compiling' || item.read_status === 'reading')) {
      state.standardsTimer = window.setTimeout(loadStandards, 4000);
    }
  } catch (error) {
    showToast(error.message, 'error');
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
  state.accessRoles = payload.items || [];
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
  state.view = view;
  els.setupView.hidden = true;
  els.page.classList.remove('is-setup');
  els.auditView.hidden = view !== 'audit';
  els.standardsView.hidden = view !== 'standards';
  els.uploadButton.hidden = view !== 'audit';
  els.viewTabs.forEach(tab => {
    const active = tab.dataset.view === view;
    tab.classList.toggle('is-active', active);
    tab.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  if (view === 'standards') { loadAccessRoles().catch(() => {}); loadStandards(); }
}

function showConfirm(message, action) {
  state.confirmAction = action;
  els.confirmMessage.textContent = message;
  els.confirmTitle.textContent = t('confirmTitle');
  els.confirmAccept.textContent = t('confirmButton');
  els.confirmDialog.hidden = false;
}

function closeManagementDialog() {
  els.managementDialog.hidden = true;
  state.managementAction = null;
}

function openManagementDialog(title, body, action, saveLabel = t('save')) {
  els.managementTitle.textContent = title;
  els.managementBody.innerHTML = body;
  els.managementSave.textContent = saveLabel;
  state.managementAction = action;
  els.managementDialog.hidden = false;
}

function roleOptions(selected = []) {
  return state.accessRoles.map(role => `<option value="${escapeHtml(role.id)}" ${selected.includes(String(role.id)) ? 'selected' : ''}>${escapeHtml(role.name)}${role.scope ? ` · ${escapeHtml(role.scope)}` : ''}</option>`).join('');
}

function tagsManagementDialog() {
  const rows = state.tags.map(tag => `<div class="tag-admin-row"><span>${escapeHtml(tag.name)}</span><button class="action" data-tag-rename="${escapeHtml(tag.id)}">${escapeHtml(t('renameTag'))}</button><button class="action danger" data-tag-delete="${escapeHtml(tag.id)}">${escapeHtml(t('deleteTag'))}</button></div>`).join('');
  openManagementDialog(t('manageTags'), `<div class="field-row"><label>${escapeHtml(t('tagName'))}<input id="newTagName" type="text"></label><button class="btn" data-tag-create>${escapeHtml(t('createTag'))}</button></div><div class="tag-admin-list">${rows || `<p>${escapeHtml(t('noTags'))}</p>`}</div>`, null, t('close'));
}

async function openRoleAssignment() {
  if (!state.accessRoles.length) {
    try { await loadAccessRoles(); } catch (error) { showToast(error.message, 'error'); return; }
  }
  openManagementDialog(t('roleAssignment'), `<label>${escapeHtml(t('selectRoles'))}<select id="assignmentRoleIds" multiple>${roleOptions()}</select></label><div class="modal-actions"><button type="button" class="btn" data-access-change="add">${escapeHtml(t('addAccess'))}</button><button type="button" class="btn" data-access-change="remove">${escapeHtml(t('removeAccess'))}</button></div>`, null, t('close'));
}

async function openStandardUploadDialog() {
  if (!state.operations['library.manage']) return;
  try {
    if (state.operations['library.access.manage']) await loadAccessRoles();
    state.standardUploadTagIds = [];
    state.standardUploadRoleIds = [];
    openManagementDialog(t('uploadStandard'), `<label>${escapeHtml(t('tagName'))}<select id="uploadTagIds" multiple>${renderTagOptions()}</select></label>${state.operations['library.access.manage'] ? `<label>${escapeHtml(t('selectRoles'))}<select id="uploadRoleIds" multiple>${roleOptions()}</select></label>` : ''}`, () => {
      state.standardUploadTagIds = [...(els.managementBody.querySelector('#uploadTagIds')?.selectedOptions || [])].map(option => option.value);
      state.standardUploadRoleIds = [...(els.managementBody.querySelector('#uploadRoleIds')?.selectedOptions || [])].map(option => option.value);
      closeManagementDialog();
      els.standardInput.click();
    });
  } catch (error) { showToast(error.message, 'error'); }
}

function showBatchResult(result) {
  const failed = (result?.items || []).filter(item => !item.success);
    state.selectedStandards = new Set(failedBatchIds(result));
  if (result?.failed) showToast(t('partialFailure', { succeeded: result.succeeded, failed: result.failed }), 'error');
  else showToast(t('standardDeleted'), 'success');
}

async function batchLibraryAction(action, values = {}) {
  const ids = [...state.selectedStandards];
  if (!ids.length) return;
  let endpoint = '/standards/batch-tags';
  if (action === 'delete') endpoint = '/standards/batch-delete';
  if (action === 'assign') endpoint = '/standards/batch-access';
  try {
    const result = await api(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids, ...values }) });
    showBatchResult(result);
    await loadStandards();
  } catch (error) { showToast(t('operationFailed', { message: error.message }), 'error'); }
}

function openTagBatchDialog(action) {
  const field = `<label>${escapeHtml(t('tagName'))}<select id="batchTagIds" multiple>${renderTagOptions()}</select></label>`;
  openManagementDialog(action === 'add-tags' ? t('addTags') : t('removeTags'), field, async () => {
    const ids = [...els.batchTagIds.selectedOptions].map(option => option.value);
    await batchLibraryAction('tags', action === 'add-tags' ? { add_tag_ids: ids, remove_tag_ids: [] } : { add_tag_ids: [], remove_tag_ids: ids });
    closeManagementDialog();
  });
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

async function deleteSelectedStandards() {
  await batchLibraryAction('delete');
}

function managementEvents(event) {
  const retryReport = event.target.closest('[data-retry-report-upload]');
  const retry = event.target.closest('[data-retry-standard-uploads]');
  const create = event.target.closest('[data-tag-create]');
  const rename = event.target.closest('[data-tag-rename]');
  const remove = event.target.closest('[data-tag-delete]');
  const accessChange = event.target.closest('[data-access-change]');
  if (retryReport) {
    retryReportUpload(Number(retryReport.dataset.retryReportUpload));
  } else if (retry) {
    state.retryingStandardUploads = true;
    uploadStandardFiles(state.lastStandardUploadFailures);
  } else if (create) {
    const name = els.managementBody.querySelector('#newTagName').value.trim();
    if (name) api('/tags', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) }).then(() => loadStandards()).then(tagsManagementDialog).catch(error => showToast(error.message, 'error'));
  } else if (rename) {
    const tag = state.tags.find(item => String(item.id) === rename.dataset.tagRename);
    const body = `<label>${escapeHtml(t('tagName'))}<input id="tagRenameValue" value="${escapeHtml(tag?.name || '')}"></label>`;
    openManagementDialog(t('renameTag'), body, async () => {
      await api(`/tags/${encodeURIComponent(rename.dataset.tagRename)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: els.managementBody.querySelector('#tagRenameValue').value.trim() }) });
      closeManagementDialog(); await loadStandards(); tagsManagementDialog();
    });
  } else if (remove) {
    showConfirm(t('deleteTag'), async () => {
      await api(`/tags/${encodeURIComponent(remove.dataset.tagDelete)}`, { method: 'DELETE' });
      closeManagementDialog(); await loadStandards(); tagsManagementDialog();
    });
  } else if (accessChange) {
    const roleIds = [...els.managementBody.querySelector('#assignmentRoleIds').selectedOptions].map(option => option.value);
    batchLibraryAction('assign', accessChange.dataset.accessChange === 'add' ? { add_role_ids: roleIds, remove_role_ids: [] } : { add_role_ids: [], remove_role_ids: roleIds }).then(closeManagementDialog);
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
    invalidAttachmentCount: Number(payload.invalid_attachment_count) || 0,
    attachments: [],
    attachmentTotal: Number(payload.attachment_count) || 0,
    attachmentPage: 1,
    attachmentPageSize: 20,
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

function setMaterialError(message, warning = false) {
  els.materialError.textContent = message;
  els.materialError.classList.toggle('warning', warning);
  els.materialError.hidden = !message;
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
  els.materialSelectionTotal.textContent = t('selectedMaterials', { count: draft.selectedCount });
  const availableStandards = state.materialPages[document.id]?.items || [];
  const standardRows = availableStandards.map(standard => {
    const checked = Boolean(standard.selected);
    const available = materialIsAvailable(standard);
    const showReadStatus = standard.read_status || ['failed', 'compiling'].includes(String(standard.status || '').toLowerCase());
    const statusText = showReadStatus ? standardStatusLabel(standard) : standardKindLabel(standard.kind);
    return `
      <div class="material-choice ${available ? '' : 'unavailable'}">
        <input type="checkbox" id="standard-${escapeHtml(standard.id)}" data-material-kind="standard" data-id="${escapeHtml(standard.id)}" ${checked ? 'checked' : ''} aria-label="${escapeHtml(standard.file_name)}">
        <label for="standard-${escapeHtml(standard.id)}">
          <span class="material-name">${escapeHtml(standard.file_name)}</span>
          <small>${escapeHtml(statusText)}</small>
        </label>
        ${available ? '' : `<span class="status status-${standardBadge(standard)}">${escapeHtml(statusText)}</span>`}
      </div>
    `;
  });
  els.standardChoices.innerHTML = standardRows.join('')
    || `<p class="material-empty">${escapeHtml(draft.invalidSelectionCount ? t('invalidMaterials', { count: draft.invalidSelectionCount }) : (draft.total === 0 && !state.operations['library.manage'] ? t('noAccessStandards') : t('noStandards')))}</p>`;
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
  if (state.materialLoadError) setMaterialError(state.materialLoadError);
  else if (draft.invalidSelectionCount || draft.invalidAttachmentCount) setMaterialError(t('invalidMaterials', { count: draft.invalidSelectionCount + draft.invalidAttachmentCount }), true);
  else if (selectedUnavailable) setMaterialError(t('unavailableMaterials'), true);
  else setMaterialError('');
  els.setupSelectionSummary.textContent = t('selectionSummary', { standards: draft.selectedCount, attachments: draft.attachmentIds.length });
  const unavailable = state.materialLoading || Boolean(state.materialLoadError);
  els.addAttachmentButton.disabled = unavailable || state.auditStarting;
  els.attachmentInput.disabled = unavailable || state.auditStarting;
  els.startConfiguredAudit.disabled = unavailable || Boolean(state.attachmentUploads) || state.auditStarting || state.draftPending;
  els.standardChoices.querySelectorAll('input').forEach(input => { input.disabled = state.draftPending || unavailable || state.auditStarting; });
  const pageState = state.materialPages[document.id] || {};
  const pageCount = Math.max(1, Math.ceil((pageState.total || 0) / (pageState.page_size || 20)));
  els.materialPageLabel.textContent = t('pageOf', { page: pageState.page || 1, pages: pageCount });
  els.materialPrevious.disabled = (pageState.page || 1) <= 1;
  els.materialNext.disabled = (pageState.page || 1) >= pageCount;
  els.materialSelectPage.checked = availableStandards.length > 0 && availableStandards.every(item => item.selected);
  const attachmentPageCount = Math.max(1, Math.ceil(draft.attachmentTotal / draft.attachmentPageSize));
  els.attachmentPageLabel.textContent = t('pageOf', { page: draft.attachmentPage, pages: attachmentPageCount });
  els.attachmentPrevious.disabled = draft.attachmentPage <= 1;
  els.attachmentNext.disabled = draft.attachmentPage >= attachmentPageCount;
  els.attachmentSelectPage.checked = draft.attachments.length > 0 && draft.attachments.every(item => draft.attachmentSelected.has(String(item.id)));
  els.attachmentBatchDelete.disabled = draft.attachmentSelected.size === 0;
  els.attachmentRetryFailed.hidden = !draft.failedAttachmentUploads.some(item => item.retryable);
}

async function loadMaterialPage(page = 1) {
  const documentId = state.setupDocumentId;
  const draft = materialDraft();
  if (!draft) return;
  const requestVersion = ++state.materialRequestVersion;
  const params = new URLSearchParams({ draft_id: draft.draftId, page: String(page), page_size: String(state.materialPageSize || 20) });
  if (String(state.materialQuery || '').trim()) params.set('q', state.materialQuery.trim());
  if (state.materialUntagged) params.set('untagged', 'true');
  else state.materialTagIds.forEach(id => params.append('tag_ids', id));
  const payload = await api(`/documents/${encodeURIComponent(documentId)}/material-draft/standards?${params}`);
  if (!isCurrentPageRequest(requestVersion, state.materialRequestVersion, documentId, state.setupDocumentId)) return;
  state.materialPages[documentId] = payload;
  updateDraftCounts(draft, payload);
  renderMaterialSetup();
}

async function refreshMaterialDraft() {
  const documentId = state.setupDocumentId;
  const payload = await api(`/documents/${encodeURIComponent(documentId)}/material-draft`, { method: 'POST' });
  if (state.setupDocumentId !== documentId) return null;
  state.materialDrafts[documentId] = createMaterialDraft(payload);
  const draft = state.materialDrafts[documentId];
  await loadAttachmentPage(1);
  if (state.setupDocumentId !== documentId) return draft;
  await loadMaterialPage(state.materialPages[documentId]?.page || 1);
  return draft;
}

async function loadAttachmentPage(page = 1) {
  const documentId = state.setupDocumentId;
  const draft = materialDraft();
  if (!draft) return;
  const requestVersion = ++state.attachmentRequestVersion;
  const payload = await api(`/documents/${encodeURIComponent(documentId)}/attachments?page=${page}&page_size=${draft.attachmentPageSize}`);
  if (!isCurrentPageRequest(requestVersion, state.attachmentRequestVersion, documentId, state.setupDocumentId)) return;
  draft.attachments = payload.items || [];
  draft.attachmentTotal = Number(payload.total) || 0;
  draft.attachmentPage = Number(payload.page) || page;
  draft.attachmentPageSize = Number(payload.page_size) || draft.attachmentPageSize;
  if (!draft.attachments.length && draft.attachmentPage > Math.max(1, Math.ceil(draft.attachmentTotal / draft.attachmentPageSize))) {
    return loadAttachmentPage(Math.max(1, Math.ceil(draft.attachmentTotal / draft.attachmentPageSize)));
  }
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
  els.setupView.hidden = false;
  els.auditView.hidden = true;
  els.standardsView.hidden = true;
  els.page.classList.add('is-setup');
  state.view = 'audit';
  const cachedDraft = state.materialDrafts[documentId];
  if (cachedDraft) renderMaterialSetup();
  else {
    els.setupReport.textContent = findDocument(documentId)?.file_name || '';
    els.standardChoices.innerHTML = `<p class="material-empty">${escapeHtml(t('resultsLoading'))}</p>`;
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
    els.materialTagFilter.innerHTML = renderTagOptions(state.materialTagIds || []);
    await loadAttachmentPage(1);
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

async function updateMaterialPageSelection(selected) {
  const page = state.materialPages[state.setupDocumentId];
  const ids = (page?.items || []).map(item => String(item.id));
  const add = ids.filter(id => selected && !page.items.find(item => String(item.id) === id)?.selected);
  const remove = ids.filter(id => !selected && page.items.find(item => String(item.id) === id)?.selected);
  if (!add.length && !remove.length) return;
  await patchMaterialDraft({ add_ids: add, remove_ids: remove }, () => loadMaterialPage(page.page));
}

async function uploadReportAttachments(fileList) {
  const documentId = state.setupDocumentId;
  const draft = state.materialDrafts[documentId];
  if (!draft || state.materialLoading || state.materialLoadError || state.auditStarting) return;
  const { accepted: files, rejected } = partitionUploadFiles(fileList);
  state.attachmentUploads += files.length;
  els.cancelSetup.disabled = true;
  els.setupBack.disabled = true;
  els.startConfiguredAudit.disabled = true;
  const failed = rejected.map(file => ({ file, error: t('unsupported'), retryable: false }));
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
    await loadAttachmentPage(draft.attachmentPage);
    if (failed.length) setMaterialError(t('partialFailure', { succeeded: files.length - failed.length, failed: failed.length }));
  } finally {
    state.attachmentUploads -= files.length;
    els.cancelSetup.disabled = state.attachmentUploads > 0;
    els.setupBack.disabled = state.attachmentUploads > 0;
    if (state.setupDocumentId === documentId) {
      renderMaterialSetup();
      els.startConfiguredAudit.disabled = Boolean(state.materialLoadError) || state.attachmentUploads > 0;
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
    await loadAttachmentPage(draft.attachmentPage);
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
    await loadAttachmentPage(draft.attachmentPage);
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

async function clearMaterialSelection() {
  await patchMaterialDraft({ clear: true }, () => loadMaterialPage(state.materialPages[state.setupDocumentId]?.page || 1));
}

async function replaceSelectionWithFilter() {
  const page = state.materialPages[state.setupDocumentId];
  const count = page?.total || 0;
  showConfirm(t('confirmReplaceFilter', { count }), async () => {
    await patchMaterialDraft({ replace_with_filter: { q: state.materialQuery || '', tag_ids: state.materialUntagged ? [] : state.materialTagIds, untagged: Boolean(state.materialUntagged) } }, () => loadMaterialPage(1));
  });
}

async function startConfiguredAudit() {
  const draft = materialDraft();
  if (!draft || state.materialLoading || state.materialLoadError || state.attachmentUploads || state.auditStarting || state.draftPending) return;
  const documentId = state.setupDocumentId;
  if (draft.invalidSelectionCount || draft.invalidAttachmentCount) {
    setMaterialError(t('invalidMaterials', { count: draft.invalidSelectionCount + draft.invalidAttachmentCount }), true);
    return;
  }
  state.auditStarting = true;
  els.cancelSetup.disabled = true;
  els.setupBack.disabled = true;
  els.startConfiguredAudit.disabled = true;
  try {
    await api(`/documents/${encodeURIComponent(documentId)}/audit`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(auditSelectionPayload(draft)),
    });
    delete state.materialDrafts[documentId];
    state.auditStarting = false;
    els.cancelSetup.disabled = false;
    els.setupBack.disabled = false;
    showToast(t('auditStarted'), 'success');
    notifyCore(t('auditStarted'), 'success');
    const nextDocumentId = state.setupQueue.shift();
    await loadDocuments();
    if (nextDocumentId) {
      showToast(t('nextReport'), 'success');
      await openMaterialSetup(nextDocumentId, state.setupQueue);
    } else {
      state.setupQueue = [];
      switchView('audit');
      if (state.reportUploadResults.some(item => !item.success)) renderReportUploadResults();
    }
  } catch (error) {
    if (state.setupDocumentId === documentId) {
      setMaterialError(t('setupSavedFailed', { message: error.message }));
    }
  } finally {
    state.auditStarting = false;
    els.cancelSetup.disabled = false;
    els.setupBack.disabled = false;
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

async function retryAudit(documentId) {
  try {
    await api(`/documents/${encodeURIComponent(documentId)}/audit`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ retry: true }),
    });
    showToast(t('auditStarted'), 'success');
    notifyCore(t('auditStarted'), 'success');
    await loadDocuments();
  } catch (error) {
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
  const isDesensitized = artifact === 'desensitized';
  const actions = document.actions || [];
  const available = isDesensitized ? actions.includes('preview_desensitized') : actions.includes('download_report');
  const key = isDesensitized ? 'desensitized' : 'report_download';
  const url = serverUrl(document.urls?.[key]);
  if (!available || !url) {
    showToast(isDesensitized ? t('previewUnavailable') : t('reportNotReady'), 'error');
    return;
  }
  if (isDesensitized) { window.open(url, '_blank', 'noopener'); return; }
  const link = window.document.createElement('a');
  link.href = url;
  link.rel = 'noopener';
  window.document.body.appendChild(link);
  link.click();
  link.remove();
}

function downloadReport(documentId) {
  downloadDocumentArtifact(documentId, 'report');
}

async function generateWord(documentId) {
  const item = state.items.find(document => String(document.id) === String(documentId));
  if (!item?.urls?.report_regenerate) { showToast(t('needsAuditForWord'), 'error'); return; }
  try {
    await apiAt(item.urls.report_regenerate, { method: 'POST' });
    await loadDocuments();
    showToast(t('downloadWord'), 'success');
  } catch (error) { showToast(t('operationFailed', { message: error.message }), 'error'); }
}

function openInlineReport(documentId) {
  const document = state.items.find(item => item.id === documentId);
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

function renderResults(payload) {
  const incomplete = payload.completion_status === 'needs_review';
  const counts = payload.counts || {};
  const rows = (payload.results || []).map(item => {
    const verdict = String(item.verdict || '').toUpperCase();
    const detail = [item.problem || item.reason, item.suggestion].filter(Boolean).join(' ／ ');
    const imageUrl = evidenceUrl(payload.document_id, item.image);
    const evidenceCell = imageUrl
      ? `<a href="${imageUrl}" target="_blank" rel="noopener"><img class="evidence-thumb" src="${imageUrl}" alt="${escapeHtml(t('colEvidence'))}"></a>`
      : escapeHtml(t('evidenceMissing'));
    return `
      <tr>
        <td class="rule-cell">${escapeHtml(item.rule)}</td>
        <td>${escapeHtml(item.title || item.name || '')}</td>
        <td><span class="verdict verdict-${verdict.toLowerCase()}">${escapeHtml(verdictLabel(verdict))}</span></td>
        <td>${item.page ? escapeHtml(t('pageValue', { page: item.page })) : '—'}</td>
        <td class="detail-cell">${escapeHtml(detail || '—')}</td>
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
  return `
    <p class="result-overview ${isPass ? 'ok' : 'bad'}">${escapeHtml(overview)}</p>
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
  if (snapshot.rules && typeof snapshot.rules === 'object') {
    entries.push({ name: t('baseRulesSource'), source: '' });
    for (const pack of Array.isArray(snapshot.rules.packs) ? snapshot.rules.packs : []) {
      if (pack?.pack) entries.push({ name: pack.pack, source: t('rulePackSource') });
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
      ? `<ul>${recordedEntries.map(item => `<li>${escapeHtml(item.name)}${item.source ? ` · ${escapeHtml(item.source)}` : ''}</li>`).join('')}</ul><p>${escapeHtml(t('frozenSnapshotNote'))}</p>`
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
  els.resultBody.innerHTML = `<p class="result-line">${escapeHtml(t('resultsLoading'))}</p>`;
  try {
    const payload = await api(`/documents/${encodeURIComponent(documentId)}/results`);
    if (state.resultRequestVersion !== requestVersion
      || state.currentResultId !== documentId
      || els.resultModal.hidden) return;
    els.resultBody.innerHTML = renderResults(payload);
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
  renderUploadList();
  els.uploadModal.hidden = false;
}

function renderUploadList() {
  const accepted = state.pendingFiles.map(file => {
    const priorError = state.reportUploadResults.find(item => !item.success && item.file === file)?.error;
    return `<li class="${priorError ? 'upload-result failed' : ''}"><span>${escapeHtml(file.name)}</span><small>${escapeHtml(priorError || `${(file.size / 1024 / 1024).toFixed(1)} MiB`)}</small></li>`;
  }).join('');
  const rejected = state.uploadValidationFailures.map(item => `<li class="upload-result failed"><span>${escapeHtml(item.file.name)}</span><small>${escapeHtml(item.error)}</small></li>`).join('');
  els.uploadList.innerHTML = accepted + rejected;
  els.confirmUpload.disabled = state.pendingFiles.length === 0;
}

function addFiles(fileList) {
  const { accepted, rejected } = partitionUploadFiles(fileList);
  state.pendingFiles.push(...accepted);
  state.uploadValidationFailures.push(...rejected.map(file => ({ file, error: t('unsupported') })));
  renderUploadList();
}

async function uploadPending() {
  const files = [...state.pendingFiles];
  if (!files.length || state.reportUploading) return;
  state.reportUploading = true;
  els.cancelUpload.disabled = true;
  els.confirmUpload.disabled = true;
  const results = [];
  const failedFiles = [];
  for (let index = 0; index < files.length; index += 1) {
    const file = files[index];
    showToast(t('uploading', { name: file.name }), 'info');
    const form = new FormData();
    form.append('file', file);
    try {
      const created = await api('/documents', { method: 'POST', body: form });
      if (created?.id) {
        state.uploadQueueIds.push(created.id);
        state.uploadQueueDocs.push(created);
      }
      results.push({ file, success: true });
    } catch (error) {
      failedFiles.push(file);
      results.push({ file, success: false, error: error.message });
    }
  }
  state.pendingFiles = failedFiles;
  const attemptedFiles = new Set(files);
  const retrying = state.retryingReportUpload;
  const previousResults = retrying ? state.reportUploadResults.filter(item => !attemptedFiles.has(item.file)) : [];
  const validationResults = retrying ? [] : state.uploadValidationFailures.map(item => ({ file: item.file, success: false, error: item.error, retryable: false }));
  state.reportUploadResults = [...previousResults, ...results, ...validationResults];
  state.retryingReportUpload = false;
  state.reportUploading = false;
  els.cancelUpload.disabled = false;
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
  if (uploadedIds.length) {
    state.setupQueue = uploadedIds.slice(1);
    await openMaterialSetup(uploadedIds[0], state.setupQueue);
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
    try {
      const created = await api('/documents', { method: 'POST', body: form });
      if (!created?.id) throw new Error('The uploaded report did not return an ID');
      state.uploadedDocuments[String(created.id)] = created;
      state.setupQueue.push(created.id);
      state.reportUploadResults[resultIndex] = { file: failed.file, success: true };
      await loadDocuments();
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

function bindEvents() {
  els.uploadButton.addEventListener('click', openUploadModal);
  els.cancelUpload.addEventListener('click', () => {
    if (state.reportUploading) return;
    state.uploadQueueIds = [];
    state.uploadQueueDocs = [];
    els.uploadModal.hidden = true;
  });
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
    if (!button) return;
    const { action, id } = button.dataset;
    if (action === 'audit') startAudit(id);
    else if (action === 'retry') retryAudit(id);
    else if (action === 'reaudit') openMaterialSetup(id);
    else if (action === 'delete') deleteDocument(id);
    else if (action === 'result') showResult(id);
    else if (action === 'preview-desensitized') downloadDocumentArtifact(id, 'desensitized');
    else if (action === 'download-report') downloadReport(id);
    else if (action === 'generate-word') generateWord(id);
  });
  els.closeResult.addEventListener('click', () => {
    els.resultModal.hidden = true;
    state.currentResultId = '';
    state.resultsRequestedFor = '';
    state.resultRequestVersion += 1;
    state.currentMaterialsRequestVersion += 1;
  });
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
  els.downloadAudit.addEventListener('click', () => {
    if (state.currentResultId) downloadReport(state.currentResultId);
  });
  els.generateWord.addEventListener('click', () => { if (state.currentResultId) generateWord(state.currentResultId); });
  els.viewTabs.forEach(tab => {
    tab.addEventListener('click', () => switchView(tab.dataset.view));
  });
  els.standardUploadButton.addEventListener('click', openStandardUploadDialog);
  els.standardInput.addEventListener('change', async () => {
    await uploadStandardFiles(els.standardInput.files);
    els.standardInput.value = '';
  });
  els.standardRows.addEventListener('click', event => {
    const button = event.target.closest('[data-standard-action]');
    if (!button) return;
    const { standardAction, id } = button.dataset;
    if (standardAction === 'download') downloadStandard(id);
    else if (standardAction === 'recompile') recompileStandard(id);
  });
  els.libraryBulkToolbar.addEventListener('click', event => {
    const button = event.target.closest('[data-library-action]');
    if (!button) return;
    const action = button.dataset.libraryAction;
    if (action === 'delete') showConfirm(t('confirmDeleteMany', { count: state.selectedStandards.size }), deleteSelectedStandards);
    else if (action === 'add-tags' || action === 'remove-tags') openTagBatchDialog(action);
    else if (action === 'assign') openRoleAssignment();
    else if (action === 'tags') tagsManagementDialog();
  });
  els.libraryClearSelection.addEventListener('click', () => { state.selectedStandards.clear(); renderStandards(); });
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
  els.libraryTagFilter.addEventListener('change', () => { state.standardTagIds = [...els.libraryTagFilter.selectedOptions].map(option => option.value); state.standardUntagged = false; els.libraryUntagged.checked = false; state.standardPage = 1; loadStandards(); });
  els.libraryUntagged.addEventListener('change', () => { state.standardUntagged = els.libraryUntagged.checked; if (state.standardUntagged) state.standardTagIds = []; els.libraryTagFilter.selectedIndex = -1; state.standardPage = 1; loadStandards(); });
  els.libraryPrevious.addEventListener('click', () => { if (state.standardPage > 1) { state.standardPage -= 1; loadStandards(); } });
  els.libraryNext.addEventListener('click', () => { if (state.standardPage * state.standardPageSize < state.standardTotal) { state.standardPage += 1; loadStandards(); } });
  els.libraryPageSize.addEventListener('change', () => { state.standardPageSize = Number(els.libraryPageSize.value); state.standardPage = 1; loadStandards(); });
  els.documentSelectPage.addEventListener('change', () => { state.selectedDocuments = new Set(updateExplicitSelection([...state.selectedDocuments], state.items.map(row => row.id), els.documentSelectPage.checked)); renderTable(); });
  els.documentClearSelection.addEventListener('click', () => { state.selectedDocuments.clear(); renderTable(); });
  els.documentBatchDelete.addEventListener('click', () => showConfirm(t('confirmDeleteMany', { count: state.selectedDocuments.size }), deleteSelectedDocuments));
  els.documentPrevious.addEventListener('click', () => { if (state.documentPage > 1) { state.documentPage -= 1; loadDocuments(); } });
  els.documentNext.addEventListener('click', () => { if (state.documentPage * state.documentPageSize < state.documentTotal) { state.documentPage += 1; loadDocuments(); } });
  els.documentPageSize.addEventListener('change', () => { state.documentPageSize = Number(els.documentPageSize.value); state.documentPage = 1; loadDocuments(); });
  els.confirmCancel.addEventListener('click', () => { els.confirmDialog.hidden = true; state.confirmAction = null; });
  els.confirmAccept.addEventListener('click', async () => { const action = state.confirmAction; els.confirmDialog.hidden = true; state.confirmAction = null; try { await action?.(); } catch (error) { showToast(error.message, 'error'); } });
  els.managementCancel.addEventListener('click', closeManagementDialog);
  els.managementSave.addEventListener('click', () => state.managementAction ? state.managementAction() : closeManagementDialog());
  els.managementBody.addEventListener('click', managementEvents);
  els.setupBack.addEventListener('click', cancelMaterialSetup);
  els.cancelSetup.addEventListener('click', cancelMaterialSetup);
  els.startConfiguredAudit.addEventListener('click', startConfiguredAudit);
  els.standardChoices.addEventListener('change', changeMaterialSelection);
  els.materialSelectPage.addEventListener('change', () => updateMaterialPageSelection(els.materialSelectPage.checked));
  els.materialClearSelection.addEventListener('click', clearMaterialSelection);
  els.replaceWithFilter.addEventListener('click', replaceSelectionWithFilter);
  els.materialPrevious.addEventListener('click', () => loadMaterialPage(Math.max(1, (state.materialPages[state.setupDocumentId]?.page || 1) - 1)).catch(handleDraftError));
  els.materialNext.addEventListener('click', () => loadMaterialPage((state.materialPages[state.setupDocumentId]?.page || 1) + 1).catch(handleDraftError));
  els.materialPageSize.addEventListener('change', () => { state.materialPageSize = Number(els.materialPageSize.value); loadMaterialPage(1).catch(handleDraftError); });
  els.materialSearch.addEventListener('input', () => { state.materialQuery = els.materialSearch.value; loadMaterialPage(1).catch(handleDraftError); });
  els.materialTagFilter.addEventListener('change', () => { state.materialTagIds = [...els.materialTagFilter.selectedOptions].map(option => option.value); state.materialUntagged = false; els.materialUntagged.checked = false; loadMaterialPage(1).catch(handleDraftError); });
  els.materialUntagged.addEventListener('change', () => { state.materialUntagged = els.materialUntagged.checked; if (state.materialUntagged) state.materialTagIds = []; els.materialTagFilter.selectedIndex = -1; loadMaterialPage(1).catch(handleDraftError); });
  els.attachmentSelectPage.addEventListener('change', () => {
    const draft = materialDraft();
    draft.attachmentSelected = new Set(updateExplicitSelection([...draft.attachmentSelected], draft.attachments.map(item => item.id), els.attachmentSelectPage.checked));
    renderMaterialSetup();
  });
  els.attachmentClearSelection.addEventListener('click', () => { materialDraft().attachmentSelected.clear(); renderMaterialSetup(); });
  els.attachmentBatchDelete.addEventListener('click', () => showConfirm(t('confirmDeleteMany', { count: materialDraft().attachmentSelected.size }), deleteSelectedAttachments));
  els.attachmentRetryFailed.addEventListener('click', retryFailedAttachments);
  els.attachmentPrevious.addEventListener('click', () => loadAttachmentPage(Math.max(1, materialDraft().attachmentPage - 1)).catch(handleDraftError));
  els.attachmentNext.addEventListener('click', () => loadAttachmentPage(materialDraft().attachmentPage + 1).catch(handleDraftError));
  els.attachmentPageSize.addEventListener('change', () => { materialDraft().attachmentPageSize = Number(els.attachmentPageSize.value); loadAttachmentPage(1).catch(handleDraftError); });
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
  els.statusFilter.options[2].textContent = t('statusRunning');
  els.statusFilter.options[3].textContent = t('statusCompleted');
  els.statusFilter.options[4].textContent = t('statusFailed');
  document.getElementById('thName').textContent = t('colName');
  document.getElementById('thUploadedAt').textContent = t('colUploadedAt');
  document.getElementById('thStatus').textContent = t('colStatus');
  document.getElementById('thResult').textContent = t('colResult');
  document.getElementById('thActions').textContent = t('colActions');
  els.emptyState.querySelector('h2').textContent = t('emptyTitle');
  els.emptyState.querySelector('p').textContent = t('emptyBody');
  els.cancelUpload.textContent = t('cancel');
  els.confirmUpload.textContent = t('confirmUpload');
  els.closeResult.textContent = t('close');
  els.openReport.textContent = t('openReport');
  els.downloadDesensitized.textContent = t('previewDesensitizedPdf');
  els.downloadAudit.textContent = t('downloadWord');
  els.generateWord.textContent = t('generateWord');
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
  els.startConfiguredAudit.textContent = t('startConfiguredAudit');
  els.reauditResult.textContent = t('newAudit');
  document.getElementById('uploadTitle').textContent = t('uploadTitle');
  els.dropzone.querySelector('strong').textContent = t('dropzone');
  els.dropzone.querySelector('span').textContent = t('dropzoneHint');
  els.standardUploadButton.querySelector('span:last-child').textContent = t('uploadStandard');
  document.querySelector('.standards-hint').textContent = t('standardHint');
  document.getElementById('thStandardName').textContent = t('colStandardName');
  document.getElementById('thStandardUploadedBy').textContent = t('colStandardUploadedBy');
  document.getElementById('thStandardStatus').textContent = t('colStandardStatus');
  document.getElementById('thStandardUploadedAt').textContent = t('colStandardUploadedAt');
  document.getElementById('thStandardActions').textContent = t('colActions');
  els.standardEmpty.querySelector('h2').textContent = t('standardEmptyTitle');
  els.standardEmpty.querySelector('p').textContent = t('standardEmptyBody');
  els.documentSelectPage.nextElementSibling.textContent = t('selectPage');
  els.selectedDocumentCount.textContent = t('selectedCount', { count: state.selectedDocuments.size });
  els.documentClearSelection.textContent = t('clearSelection');
  els.documentBatchDelete.textContent = t('batchDelete');
  els.documentPageSize.setAttribute('aria-label', t('pageSize'));
  els.libraryClearSelection.textContent = t('clearSelection');
  els.librarySearch.placeholder = t('nameSearch');
  els.libraryTagFilter.setAttribute('aria-label', t('tagFilter'));
  els.libraryUntaggedLabel.textContent = t('untagged');
  document.getElementById('libraryFilterHelp').textContent = t('anyTagHelp');
  els.materialSearch.placeholder = t('nameSearch');
  els.materialTagFilter.setAttribute('aria-label', t('tagFilter'));
  els.materialUntaggedLabel.textContent = t('untagged');
  els.materialPageSize.setAttribute('aria-label', t('pageSize'));
  els.attachmentPageSize.setAttribute('aria-label', t('pageSize'));
  els.materialSelectPage.nextElementSibling.textContent = t('selectPage');
  els.attachmentSelectPage.nextElementSibling.textContent = t('selectPage');
  els.materialClearSelection.textContent = t('clearSelection');
  els.replaceWithFilter.textContent = t('replaceWithFilter');
  els.attachmentClearSelection.textContent = t('clearSelection');
  els.attachmentBatchDelete.textContent = t('batchDelete');
  els.attachmentRetryFailed.textContent = t('retryFailed');
  els.confirmTitle.textContent = t('confirmTitle');
  els.confirmCancel.textContent = t('cancelAction');
  els.confirmAccept.textContent = t('confirmButton');
  els.managementCancel.textContent = t('cancelAction');
  els.viewTabs.forEach(tab => { tab.textContent = t(tab.dataset.view === 'standards' ? 'viewStandards' : 'viewAudit'); });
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
    cancelUpload: document.getElementById('cancelUpload'),
    confirmUpload: document.getElementById('confirmUpload'),
    resultModal: document.getElementById('resultModal'),
    resultTitle: document.getElementById('resultTitle'),
    resultSummary: document.getElementById('resultSummary'),
    resultBody: document.getElementById('resultBody'),
    resultMaterials: document.getElementById('resultMaterials'),
    reauditResult: document.getElementById('reauditResult'),
    reportPreview: document.getElementById('reportPreview'),
    reportPreviewSection: document.querySelector('.report-preview-section'),
    reportPreviewTitle: document.getElementById('reportPreviewTitle'),
    closeResult: document.getElementById('closeResult'),
    openReport: document.getElementById('openReport'),
    downloadDesensitized: document.getElementById('downloadDesensitized'),
    downloadAudit: document.getElementById('downloadAudit'),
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
    startConfiguredAudit: document.getElementById('startConfiguredAudit'),
    addAttachmentButton: document.getElementById('addAttachmentButton'),
    attachmentInput: document.getElementById('attachmentInput'),
    standardUploadButton: document.getElementById('standardUploadButton'),
    standardInput: document.getElementById('standardInput'),
    standardRows: document.getElementById('standardRows'),
    standardTable: document.querySelector('.standards-table'),
    standardEmpty: document.getElementById('standardEmpty'),
    standardCount: document.getElementById('standardCount'),
    libraryBulkToolbar: document.getElementById('libraryBulkToolbar'),
    libraryClearSelection: document.getElementById('libraryClearSelection'),
    librarySelectPage: document.getElementById('librarySelectPage'),
    librarySearch: document.getElementById('librarySearch'),
    libraryTagFilter: document.getElementById('libraryTagFilter'),
    libraryUntagged: document.getElementById('libraryUntagged'),
    libraryUntaggedLabel: document.getElementById('libraryUntaggedLabel'),
    libraryPrevious: document.getElementById('libraryPrevious'),
    libraryNext: document.getElementById('libraryNext'),
    libraryPageLabel: document.getElementById('libraryPageLabel'),
    libraryPageSize: document.getElementById('libraryPageSize'),
    documentSelectPage: document.getElementById('documentSelectPage'),
    documentClearSelection: document.getElementById('documentClearSelection'),
    selectedDocumentCount: document.getElementById('selectedDocumentCount'),
    documentBatchDelete: document.getElementById('documentBatchDelete'),
    documentPrevious: document.getElementById('documentPrevious'),
    documentNext: document.getElementById('documentNext'),
    documentPage: document.getElementById('documentPageLabel'),
    documentPageSize: document.getElementById('documentPageSize'),
    materialSearch: document.getElementById('materialSearch'),
    materialTagFilter: document.getElementById('materialTagFilter'),
    materialUntagged: document.getElementById('materialUntagged'),
    materialUntaggedLabel: document.getElementById('materialUntaggedLabel'),
    materialSelectionTotal: document.getElementById('materialSelectionTotal'),
    materialSelectPage: document.getElementById('materialSelectPage'),
    materialClearSelection: document.getElementById('materialClearSelection'),
    replaceWithFilter: document.getElementById('replaceWithFilter'),
    materialPageLabel: document.getElementById('materialPageLabel'),
    materialPrevious: document.getElementById('materialPrevious'),
    materialNext: document.getElementById('materialNext'),
    materialPageSize: document.getElementById('materialPageSize'),
    attachmentSelectPage: document.getElementById('attachmentSelectPage'),
    attachmentClearSelection: document.getElementById('attachmentClearSelection'),
    attachmentBatchDelete: document.getElementById('attachmentBatchDelete'),
    attachmentRetryFailed: document.getElementById('attachmentRetryFailed'),
    attachmentPageLabel: document.getElementById('attachmentPageLabel'),
    attachmentPrevious: document.getElementById('attachmentPrevious'),
    attachmentNext: document.getElementById('attachmentNext'),
    attachmentPageSize: document.getElementById('attachmentPageSize'),
    generateWord: document.getElementById('generateWord'),
    managementDialog: document.getElementById('managementDialog'),
    managementTitle: document.getElementById('managementTitle'),
    managementBody: document.getElementById('managementBody'),
    managementCancel: document.getElementById('managementCancel'),
    managementSave: document.getElementById('managementSave'),
    confirmDialog: document.getElementById('confirmDialog'),
    confirmTitle: document.getElementById('confirmTitle'),
    confirmMessage: document.getElementById('confirmMessage'),
    confirmCancel: document.getElementById('confirmCancel'),
    confirmAccept: document.getElementById('confirmAccept'),
    toast: document.getElementById('toast'),
  });
  bindEvents();
  applyLocale();
  switchView('audit');
  loadDocuments();
}

window.addEventListener('message', event => {
  if (event.origin !== window.location.origin) return;
  const data = event.data;
  if (!data || data.type !== 'atlasclaw:init') return;
  state.basePath = String(data.basePath || '');
  state.providerInstance = String(
    data.provider?.instance || data.provider?.instanceName || data.providerInstance || '',
  );
  state.locale = String(data.locale || 'zh-CN');
  document.documentElement.dataset.theme = data.theme || 'light';
  applyLocale();
  loadDocuments();
});

try {
  window.parent?.postMessage({ type: 'atlasclaw:ready', version: 1 }, window.location.origin);
} catch (error) {
  console.warn('[audit-report] ready signal failed', error);
}

start();
window.setTimeout(() => { if (!state.started) start(); }, 1500);
