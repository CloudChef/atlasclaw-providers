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
    downloadReportPdf: '下载审核 PDF',
    downloadDesensitizedPdf: '下载脱敏 PDF',
    reaudit: '重新审核',
    retry: '重试',
    delete: '删除',
    noFindings: '未发现问题',
    findings: '{total} 条问题 · {review} 条待复核',
    incompleteFindings: '0 条已确认问题 · {review} 条待复核',
    incompleteNoFindings: '报告已生成，部分结论未明确，请核查待复核项',
    uploadTitle: '上传文档',
    dropzone: '拖拽 PDF / Word 到此处',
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
    viewStandards: '共享资料',
    uploadStandard: '上传资料',
    standardHint: '支持检测标准、总台账等资料（PDF、Word、Markdown、txt、Excel）。系统按文件名识别用途并本地读取；资料在所有用户间共享。上传不会自动编译规则包。',
    colStandardName: '资料文件',
    colStandardRules: '用途 / 规则数',
    colStandardStatus: '读取/编译状态',
    colStandardUploadedAt: '上传时间',
    standardCount: '共 {count} 份资料',
    standardUploaded: '资料已上传',
    standardDeleted: '资料已删除',
    standardDeleteConfirm: '确定删除这份共享资料？',
    standardEmptyTitle: '还没有共享资料',
    standardEmptyBody: '点击右上角“上传资料”添加检测标准、台账或补充资料。',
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
    refresh: '重新读取',
    refreshStarted: '已开始重新读取',
    unsupportedStandard: '只支持 PDF、Word、Markdown、txt、Excel 资料',
    download: '下载',
    uploading: '正在上传 {name}',
    uploadFailed: '上传失败：{message}',
    auditStarted: '已开始审核',
    auditFailed: '操作失败：{message}',
    deleted: '已删除',
    deleteConfirm: '确定删除这份文档？',
    unsupported: '只支持 PDF 和 Word(.docx) 文件',
    grades: 'A 级 {A} · B 级 {B} · C 级 {C}',
    progress: '审核中 · {progress}%',
    failedSummary: '审核失败',
    coverageLimit: '文档超出完整审核范围，请拆分后重试',
    auditInterrupted: '服务重启导致审核中断，请重试',
    reportNotReady: '报告尚未生成，请先完成审核',
    desensitizedNotReady: '脱敏 PDF 尚未生成',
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
    downloadReportPdf: 'Download audit PDF',
    downloadDesensitizedPdf: 'Download desensitized PDF',
    reaudit: 'Re-audit',
    retry: 'Retry',
    delete: 'Delete',
    noFindings: 'No findings',
    findings: '{total} finding(s) · {review} to review',
    incompleteFindings: '0 confirmed findings · {review} to review',
    incompleteNoFindings: 'Report generated; some conclusions are unclear. Review the pending items.',
    uploadTitle: 'Upload documents',
    dropzone: 'Drop PDF / Word files here',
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
    viewStandards: 'Shared materials',
    uploadStandard: 'Upload materials',
    standardHint: 'Upload test standards, equipment ledgers, and other materials (PDF, Word, Markdown, txt, or Excel). Purpose is inferred from the filename and files are read locally. Materials are shared by all users and are not automatically compiled into rule packs.',
    colStandardName: 'Material',
    colStandardRules: 'Purpose / rules',
    colStandardStatus: 'Read / compile status',
    colStandardUploadedAt: 'Uploaded',
    standardCount: '{count} material(s)',
    standardUploaded: 'Material uploaded',
    standardDeleted: 'Material deleted',
    standardDeleteConfirm: 'Delete this shared material?',
    standardEmptyTitle: 'No shared materials yet',
    standardEmptyBody: 'Use “Upload materials” to add standards, ledgers, or supplements.',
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
    refresh: 'Read again',
    refreshStarted: 'Reading started',
    unsupportedStandard: 'Only PDF, Word, Markdown, txt, and Excel materials are supported',
    download: 'Download',
    uploading: 'Uploading {name}',
    uploadFailed: 'Upload failed: {message}',
    auditStarted: 'Audit started',
    auditFailed: 'Action failed: {message}',
    deleted: 'Deleted',
    deleteConfirm: 'Delete this document?',
    unsupported: 'Only PDF and Word (.docx) files are supported',
    grades: 'A {A} · B {B} · C {C}',
    progress: 'Auditing · {progress}%',
    failedSummary: 'Audit failed',
    coverageLimit: 'Split the document and retry to audit all its content',
    auditInterrupted: 'The service restarted during the audit. Please retry.',
    reportNotReady: 'The report is not ready yet. Finish the audit first.',
    desensitizedNotReady: 'The desensitized PDF is not ready yet.',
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
  },
};

const LEGACY_DEFAULT_API_BASE = '/api/providers/audit-report/default';

const state = {
  basePath: '',
  providerInstance: '',
  locale: 'zh-CN',
  items: [],
  standards: [],
  view: 'audit',
  filter: '',
  query: '',
  days: '',
  pendingFiles: [],
  uploadQueueIds: [],
  uploadQueueDocs: [],
  reportUploading: false,
  materialDrafts: Object.create(null),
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
    throw new Error(message);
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
  if (document.desensitized_available && serverUrl(document.urls?.desensitized_download)) {
    add('download-desensitized', t('downloadDesensitizedPdf'));
  }
  if (document.report_available && serverUrl(document.urls?.report_download)) {
    add('download-report', document.report_format === 'pdf' ? t('downloadReportPdf') : t('downloadReport'));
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
  const extension = (document.file_name || '').toLowerCase().endsWith('.docx') ? 'DOCX' : 'PDF';
  return `
    <tr>
      <td class="name-cell">
        <span class="file-badge ${extension.toLowerCase()}">${extension}</span>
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
  const query = state.query.trim().toLowerCase();
  const now = Date.now();
  return state.items.filter(document => {
    if (state.filter && document.status !== state.filter) return false
    if (query) {
      const haystack = `${document.file_name || ''} ${document.report_no || ''}`.toLowerCase();
      if (!haystack.includes(query)) return false;
    }
    if (state.days) {
      const created = Date.parse(document.created_at || '');
      if (Number.isFinite(created) && now - created > Number(state.days) * 86400000) return false;
    }
    return true;
  });
}

function renderTable() {
  const items = filteredItems();
  els.rows.innerHTML = items.map(renderDocumentRow).join('');
  els.emptyState.hidden = items.length > 0;
  els.table.hidden = items.length === 0;
  els.count.textContent = t('count', { count: items.length });
}

async function fetchAllDocuments() {
  const items = [];
  const pageSize = 100;
  let total = Number.POSITIVE_INFINITY;
  for (let page = 1; items.length < total; page += 1) {
    const payload = await api('/documents?page=' + page + '&page_size=' + pageSize);
    if (!Array.isArray(payload?.items) || !Number.isFinite(Number(payload.total))) {
      throw new Error('Invalid document list response');
    }
    items.push(...payload.items);
    total = Math.max(0, Number(payload.total));
    if (items.length < total && payload.items.length === 0) {
      throw new Error('Document list pagination stopped before all documents were loaded');
    }
  }
  return items;
}

async function loadDocuments() {
  window.clearTimeout(state.pollTimer);
  try {
    state.items = await fetchAllDocuments();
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
  els.downloadDesensitized.hidden = !document.desensitized_available
    || !serverUrl(document.urls?.desensitized_download);
  els.downloadAudit.hidden = !document.report_available
    || !serverUrl(document.urls?.report_download);
  els.downloadAudit.textContent = document.report_format === 'pdf' ? t('downloadReportPdf') : t('downloadReport');
  const previewUrl = document.report_available ? reportPreviewUrl(document) : '';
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

function renderStandards() {
  els.standardRows.innerHTML = state.standards.map(standard => {
    const badge = standardBadge(standard);
    const title = standard.read_error || standard.error_message
      ? ` title="${escapeHtml(standard.read_error || standard.error_message)}"`
      : '';
    const rules = standard.rules ? escapeHtml(String(standard.rules)) : '—';
    const refreshUrl = serverUrl(standard.urls?.refresh);
    const readAction = refreshUrl
      ? `<button type="button" class="action" data-standard-action="refresh" data-id="${escapeHtml(standard.id)}">${escapeHtml(t('refresh'))}</button>`
      : '';
    const recompileAction = standard.pack && standard.status !== 'compiling'
      ? `<button type="button" class="action" data-standard-action="recompile" data-id="${escapeHtml(standard.id)}">${escapeHtml(t('recompile'))}</button>`
      : '';
    const extension = String(standard.extension || '').toLowerCase();
    const fileType = extension === '.docx' ? 'docx' : (extension === '.pdf' ? 'pdf' : (['.xlsx', '.xlsm'].includes(extension) ? 'excel' : 'md'));
    return `
    <tr>
      <td class="name-cell">
        <span class="file-badge ${fileType}">${escapeHtml((extension || '.pdf').replace('.', '').toUpperCase())}</span>
        <span class="standard-name"><span class="file-name" title="${escapeHtml(standard.file_name)}">${escapeHtml(standard.file_name)}</span><small>${escapeHtml(standardKindLabel(standard.kind))}</small></span>
      </td>
      <td>${rules}</td>
      <td><span class="status status-${badge}"${title}>${escapeHtml(standardStatusLabel(standard))}</span></td>
      <td>${escapeHtml(formatTime(standard.created_at))}</td>
      <td class="actions-cell"><div class="row-actions">
        <button type="button" class="action" data-standard-action="download" data-id="${escapeHtml(standard.id)}">${escapeHtml(t('download'))}</button>
        ${readAction}
        ${recompileAction}
        <button type="button" class="action danger" data-standard-action="delete" data-id="${escapeHtml(standard.id)}">${escapeHtml(t('delete'))}</button>
      </div></td>
    </tr>
  `;
  }).join('');
  els.standardEmpty.hidden = state.standards.length > 0;
  els.standardTable.hidden = state.standards.length === 0;
  els.standardCount.textContent = t('standardCount', { count: state.standards.length });
}

async function loadStandards() {
  window.clearTimeout(state.standardsTimer);
  try {
    const payload = await api('/standards');
    state.standards = payload.items || [];
    renderStandards();
    if (state.standards.some(item => item.status === 'compiling' || item.read_status === 'reading')) {
      state.standardsTimer = window.setTimeout(loadStandards, 4000);
    }
  } catch (error) {
    showToast(error.message, 'error');
  }
}

async function uploadStandardFiles(fileList) {
  const allowed = ['.pdf', '.docx', '.md', '.txt', '.xlsx', '.xlsm'];
  const files = Array.from(fileList || []).filter(file => {
    const name = String(file.name || '').toLowerCase();
    if (!allowed.some(extension => name.endsWith(extension))) {
      showToast(t('unsupportedStandard'), 'error');
      return false;
    }
    return true;
  });
  for (const file of files) {
    const body = new FormData();
    body.append('file', file);
    try {
      await api('/standards', { method: 'POST', body });
      showToast(t('standardUploaded'), 'success');
    } catch (error) {
      showToast(t('uploadFailed', { message: error.message }), 'error');
    }
  }
  await loadStandards();
}

async function refreshStandard(standardId) {
  const standard = state.standards.find(item => item.id === standardId);
  try {
    await apiAt(standard?.urls?.refresh, { method: 'POST' });
    showToast(t('refreshStarted'), 'success');
    await loadStandards();
  } catch (error) {
    showToast(t('auditFailed', { message: error.message }), 'error');
  }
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
  if (!window.confirm(t('standardDeleteConfirm'))) return;
  try {
    await api(`/standards/${encodeURIComponent(standardId)}`, { method: 'DELETE' });
    showToast(t('standardDeleted'), 'success');
    await loadStandards();
  } catch (error) {
    showToast(t('auditFailed', { message: error.message }), 'error');
  }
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
  if (view === 'standards') loadStandards();
}

function createMaterialDraft(payload) {
  const attachments = (payload.attachments || []).map(item => ({ ...item }));
  return {
    standardIds: [...(payload.standard_ids || [])],
    attachmentIds: attachments.map(item => String(item.id)).filter(Boolean),
    attachments,
  };
}

function auditSelectionPayload(draft) {
  return {
    standard_ids: [...draft.standardIds],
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
  const document = state.items.find(item => item.id === state.setupDocumentId);
  const draft = materialDraft();
  if (!document || !draft) return;
  els.setupReport.innerHTML = `
    <span class="file-badge ${(document.file_name || '').toLowerCase().endsWith('.docx') ? 'docx' : ''}">${(document.file_name || '').toLowerCase().endsWith('.docx') ? 'DOCX' : 'PDF'}</span>
    <span class="file-name" title="${escapeHtml(document.file_name)}">${escapeHtml(document.file_name)}</span>
  `;
  els.standardSelectionCount.textContent = t('selectedStandardCount', { count: draft.standardIds.length });
  const availableStandards = state.standards;
  const standardRows = availableStandards.map(standard => {
    const checked = draft.standardIds.includes(standard.id);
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
  const missingStandards = draft.standardIds.filter(id => !availableStandards.some(item => item.id === id));
  for (const id of missingStandards) {
    standardRows.push(`
      <div class="material-choice unavailable">
        <input type="checkbox" checked disabled aria-label="${escapeHtml(id)}">
        <span><span class="material-name">${escapeHtml(id)}</span><small>${escapeHtml(t('unavailable'))}</small></span>
        <button type="button" class="action" data-remove-standard="${escapeHtml(id)}">${escapeHtml(t('remove'))}</button>
      </div>
    `);
  }
  els.standardChoices.innerHTML = standardRows.join('')
    || `<p class="material-empty">${escapeHtml(t('noStandards'))}</p>`;
  els.attachmentChoices.innerHTML = draft.attachments.length
    ? draft.attachments.map(attachment => {
      const id = String(attachment.id || '');
      const available = materialIsAvailable(attachment);
      const included = draft.attachmentIds.includes(id);
      return `
        <div class="material-choice ${available ? '' : 'unavailable'}">
          <span><span class="material-name">${escapeHtml(attachmentName(attachment))}</span><small>${escapeHtml(available ? t(included ? 'includedInAudit' : 'notIncludedInAudit') : t('unavailable'))}</small></span>
          <button type="button" class="action danger attachment-remove" data-remove-attachment="${escapeHtml(id)}">${escapeHtml(t('remove'))}</button>
        </div>
      `;
    }).join('')
    : `<p class="material-empty">${escapeHtml(t('noAttachments'))}</p>`;
  const missingAttachments = draft.attachmentIds.filter(id => !draft.attachments.some(item => String(item.id) === id));
  if (missingAttachments.length) {
    els.attachmentChoices.innerHTML += missingAttachments.map(id => `
      <div class="material-choice unavailable">
        <span><span class="material-name">${escapeHtml(id)}</span><small>${escapeHtml(t('unavailable'))}</small></span>
        <button type="button" class="action attachment-remove" data-unselect-attachment="${escapeHtml(id)}">${escapeHtml(t('remove'))}</button>
      </div>
    `).join('');
  }
  const selectedUnavailable = draft.standardIds.some(id => {
    const item = availableStandards.find(standard => standard.id === id);
    return !item || !materialIsAvailable(item);
  }) || draft.attachmentIds.some(id => {
    const item = draft.attachments.find(attachment => attachment.id === id);
    return !item || !materialIsAvailable(item);
  });
  if (state.materialLoadError) setMaterialError(state.materialLoadError);
  else if (selectedUnavailable) setMaterialError(t('unavailableMaterials'), true);
  else setMaterialError('');
  els.setupSelectionSummary.textContent = draft.standardIds.length + draft.attachmentIds.length
    ? t('selectionSummary', { standards: draft.standardIds.length, attachments: draft.attachmentIds.length })
    : t('noReferenceMaterials');
  const unavailable = state.materialLoading || Boolean(state.materialLoadError);
  els.addAttachmentButton.disabled = unavailable || state.auditStarting;
  els.attachmentInput.disabled = unavailable || state.auditStarting;
  els.startConfiguredAudit.disabled = unavailable || Boolean(state.attachmentUploads) || state.auditStarting;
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
    els.setupReport.textContent = state.items.find(item => item.id === documentId)?.file_name || '';
    els.standardChoices.innerHTML = `<p class="material-empty">${escapeHtml(t('resultsLoading'))}</p>`;
    els.attachmentChoices.innerHTML = '';
  }
  try {
    const [standardsPayload, materialsPayload] = await Promise.all([
      api('/standards'),
      api(`/documents/${encodeURIComponent(documentId)}/materials`),
    ]);
    if (requestVersion !== state.setupRequestVersion || state.setupDocumentId !== documentId) return;
    state.standards = standardsPayload.items || [];
    if (!cachedDraft) state.materialDrafts[documentId] = createMaterialDraft(materialsPayload);
    state.materialLoading = false;
    renderMaterialSetup();
  } catch (error) {
    if (requestVersion !== state.setupRequestVersion || state.setupDocumentId !== documentId) return;
    state.materialLoadError = t('materialsLoadFailed', { message: error.message });
    state.materialLoading = false;
    if (!state.materialDrafts[documentId]) {
      state.materialDrafts[documentId] = createMaterialDraft({});
    }
    renderMaterialSetup();
  }
}

function changeMaterialSelection(event) {
  const input = event.target.closest('[data-material-kind]');
  if (!input) return;
  const draft = materialDraft();
  const listKey = 'standardIds';
  const selected = new Set(draft[listKey]);
  if (input.checked) selected.add(input.dataset.id);
  else selected.delete(input.dataset.id);
  draft[listKey] = [...selected];
  renderMaterialSetup();
}

async function uploadReportAttachments(fileList) {
  const documentId = state.setupDocumentId;
  const draft = state.materialDrafts[documentId];
  if (!draft || state.materialLoading || state.materialLoadError || state.auditStarting) return;
  const files = Array.from(fileList || []);
  state.attachmentUploads += files.length;
  els.cancelSetup.disabled = true;
  els.setupBack.disabled = true;
  els.startConfiguredAudit.disabled = true;
  let uploadError = '';
  try {
    for (const file of files) {
      const form = new FormData();
      form.append('file', file);
      try {
        const attachment = await api(`/documents/${encodeURIComponent(documentId)}/attachments`, {
          method: 'POST', body: form,
        });
        draft.attachments.push(attachment);
        if (attachment.id) draft.attachmentIds.push(String(attachment.id));
      } catch (error) {
        uploadError = t('attachmentUploadFailed', { message: error.message });
        break;
      }
    }
  } finally {
    state.attachmentUploads -= files.length;
    els.cancelSetup.disabled = state.attachmentUploads > 0;
    els.setupBack.disabled = state.attachmentUploads > 0;
    if (state.setupDocumentId === documentId) {
      renderMaterialSetup();
      els.startConfiguredAudit.disabled = Boolean(state.materialLoadError) || state.attachmentUploads > 0;
      if (uploadError) setMaterialError(uploadError);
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
    await api(`/documents/${encodeURIComponent(documentId)}/attachments/${encodeURIComponent(attachmentId)}`, { method: 'DELETE' });
    draft.attachments = draft.attachments.filter(item => item.id !== attachmentId);
    draft.attachmentIds = draft.attachmentIds.filter(id => id !== attachmentId);
    showToast(t('attachmentDeleted'), 'success');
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

async function startConfiguredAudit() {
  const draft = materialDraft();
  if (!draft || state.materialLoading || state.materialLoadError || state.attachmentUploads || state.auditStarting) return;
  const documentId = state.setupDocumentId;
  const missingStandard = draft.standardIds.some(id => {
    const item = state.standards.find(standard => standard.id === id);
    return !item || !materialIsAvailable(item);
  });
  const missingAttachment = draft.attachmentIds.some(id => {
    const item = draft.attachments.find(attachment => attachment.id === id);
    return !item || !materialIsAvailable(item);
  });
  if (missingStandard || missingAttachment) {
    setMaterialError(t('unavailableMaterials'), true);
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
    if (nextDocumentId && state.items.some(item => item.id === nextDocumentId)) {
      showToast(t('nextReport'), 'success');
      await openMaterialSetup(nextDocumentId, state.setupQueue);
    } else {
      state.setupQueue = [];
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
  if (!window.confirm(t('deleteConfirm'))) return;
  try {
    await api(`/documents/${encodeURIComponent(documentId)}`, { method: 'DELETE' });
    showToast(t('deleted'), 'success');
    await loadDocuments();
  } catch (error) {
    showToast(t('auditFailed', { message: error.message }), 'error');
  }
}

function downloadDocumentArtifact(documentId, artifact) {
  const document = state.items.find(item => item.id === documentId);
  if (!document) return;
  const isDesensitized = artifact === 'desensitized';
  const available = isDesensitized ? document.desensitized_available : document.report_available;
  const key = isDesensitized ? 'desensitized_download' : 'report_download';
  const url = serverUrl(document.urls?.[key]);
  if (!available || !url) {
    showToast(isDesensitized ? t('desensitizedNotReady') : t('reportNotReady'), 'error');
    return;
  }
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

function openInlineReport(documentId) {
  const document = state.items.find(item => item.id === documentId);
  const url = reportPreviewUrl(document);
  if (!document?.report_available || !url) {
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
  state.pendingFiles = [];
  state.uploadQueueIds = [];
  state.uploadQueueDocs = [];
  renderUploadList();
  els.uploadModal.hidden = false;
}

function renderUploadList() {
  els.uploadList.innerHTML = state.pendingFiles.map(file => (
    `<li><span>${escapeHtml(file.name)}</span><small>${(file.size / 1024 / 1024).toFixed(1)} MiB</small></li>`
  )).join('');
  els.confirmUpload.disabled = state.pendingFiles.length === 0;
}

function addFiles(fileList) {
  for (const file of Array.from(fileList || [])) {
    const name = String(file.name || '').toLowerCase();
    if (!name.endsWith('.pdf') && !name.endsWith('.docx')) {
      showToast(t('unsupported'), 'error');
      continue;
    }
    state.pendingFiles.push(file);
  }
  renderUploadList();
}

async function uploadPending() {
  const files = [...state.pendingFiles];
  if (!files.length || state.reportUploading) return;
  state.reportUploading = true;
  els.cancelUpload.disabled = true;
  els.confirmUpload.disabled = true;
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
    } catch (error) {
      showToast(t('uploadFailed', { message: error.message }), 'error');
      state.pendingFiles = files.slice(index);
      renderUploadList();
      state.reportUploading = false;
      els.cancelUpload.disabled = false;
      els.confirmUpload.disabled = false;
      return;
    }
  }
  state.pendingFiles = [];
  state.reportUploading = false;
  els.cancelUpload.disabled = false;
  els.uploadModal.hidden = true;
  await loadDocuments();
  const uploadedIds = [...state.uploadQueueIds];
  state.items = [...state.uploadQueueDocs.filter(doc => !state.items.some(item => item.id === doc.id)), ...state.items];
  state.uploadQueueIds = [];
  state.uploadQueueDocs = [];
  if (uploadedIds.length) {
    state.setupQueue = uploadedIds.slice(1);
    await openMaterialSetup(uploadedIds[0], state.setupQueue);
  }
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
    renderTable();
  });
  els.statusFilter.addEventListener('change', () => {
    state.filter = els.statusFilter.value;
    renderTable();
  });
  els.timeFilter.addEventListener('change', () => {
    state.days = els.timeFilter.value;
    renderTable();
  });
  els.rows.addEventListener('click', event => {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const { action, id } = button.dataset;
    if (action === 'audit') startAudit(id);
    else if (action === 'retry') retryAudit(id);
    else if (action === 'reaudit') openMaterialSetup(id);
    else if (action === 'delete') deleteDocument(id);
    else if (action === 'result') showResult(id);
    else if (action === 'download-desensitized') downloadDocumentArtifact(id, 'desensitized');
    else if (action === 'download-report') downloadReport(id);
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
  els.viewTabs.forEach(tab => {
    tab.addEventListener('click', () => switchView(tab.dataset.view));
  });
  els.standardUploadButton.addEventListener('click', () => els.standardInput.click());
  els.standardInput.addEventListener('change', async () => {
    await uploadStandardFiles(els.standardInput.files);
    els.standardInput.value = '';
  });
  els.standardRows.addEventListener('click', event => {
    const button = event.target.closest('[data-standard-action]');
    if (!button) return;
    const { standardAction, id } = button.dataset;
    if (standardAction === 'download') downloadStandard(id);
    else if (standardAction === 'refresh') refreshStandard(id);
    else if (standardAction === 'recompile') recompileStandard(id);
    else if (standardAction === 'delete') deleteStandard(id);
  });
  els.setupBack.addEventListener('click', cancelMaterialSetup);
  els.cancelSetup.addEventListener('click', cancelMaterialSetup);
  els.startConfiguredAudit.addEventListener('click', startConfiguredAudit);
  els.standardChoices.addEventListener('change', changeMaterialSelection);
  els.standardChoices.addEventListener('click', event => {
    const button = event.target.closest('[data-remove-standard]');
    if (!button) return;
    const draft = materialDraft();
    draft.standardIds = draft.standardIds.filter(id => id !== button.dataset.removeStandard);
    renderMaterialSetup();
  });
  els.attachmentChoices.addEventListener('change', changeMaterialSelection);
  els.attachmentChoices.addEventListener('click', event => {
    const button = event.target.closest('[data-remove-attachment]');
    if (button) {
      removeReportAttachment(button.dataset.removeAttachment);
      return;
    }
    const unselect = event.target.closest('[data-unselect-attachment]');
    if (unselect) {
      const draft = materialDraft();
      draft.attachmentIds = draft.attachmentIds.filter(id => id !== unselect.dataset.unselectAttachment);
      renderMaterialSetup();
    }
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
  document.querySelector('.page-header h1').textContent = t('viewAudit');
  document.querySelector('.page-subtitle').textContent = t('pageDescription');
  els.uploadButton.querySelector('span:last-child').textContent = t('upload');
  els.searchInput.placeholder = t('search');
  els.statusFilter.options[0].textContent = t('allStatus');
  els.statusFilter.options[1].textContent = t('statusPending');
  els.statusFilter.options[2].textContent = t('statusRunning');
  els.statusFilter.options[3].textContent = t('statusCompleted');
  els.statusFilter.options[4].textContent = t('statusFailed');
  els.timeFilter.options[0].textContent = t('timeFilter');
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
  els.downloadDesensitized.textContent = t('downloadDesensitizedPdf');
  els.downloadAudit.textContent = t('downloadReportPdf');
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
  document.getElementById('thStandardRules').textContent = t('colStandardRules');
  document.getElementById('thStandardStatus').textContent = t('colStandardStatus');
  document.getElementById('thStandardUploadedAt').textContent = t('colStandardUploadedAt');
  document.getElementById('thStandardActions').textContent = t('colActions');
  els.standardEmpty.querySelector('h2').textContent = t('standardEmptyTitle');
  els.standardEmpty.querySelector('p').textContent = t('standardEmptyBody');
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
    timeFilter: document.getElementById('timeFilter'),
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
