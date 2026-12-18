const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const { pathToFileURL } = require('node:url');

const uiPath = path.join(__dirname, '..', 'ui');
const appSource = fs.readFileSync(path.join(uiPath, 'app.js'), 'utf8');
const desensSource = fs.readFileSync(path.join(uiPath, 'desensitization.js'), 'utf8');
const html = fs.readFileSync(path.join(uiPath, 'index.html'), 'utf8');
const css = fs.readFileSync(path.join(uiPath, 'style.css'), 'utf8');

function extractFunction(name, dependencies = {}, asyncFn = false) {
  const signature = `${asyncFn ? 'async ' : ''}function ${name}(`;
  const start = appSource.indexOf(signature);
  assert.notEqual(start, -1, `${name} must exist in app.js`);
  const open = appSource.indexOf('{', start);
  let depth = 0;
  for (let index = open; index < appSource.length; index += 1) {
    if (appSource[index] === '{') depth += 1;
    if (appSource[index] === '}') depth -= 1;
    if (depth === 0) {
      return new Function(...Object.keys(dependencies), `return (${appSource.slice(start, index + 1)});`)(...Object.values(dependencies));
    }
  }
  assert.fail(`${name} must have a complete body`);
}

test('desensitizationBadgeInfo classifies all pre-desensitization states accurately', async () => {
  const mod = await import(pathToFileURL(path.join(uiPath, 'desensitization.js')).href);
  assert.equal(mod.desensitizationBadgeInfo({ desensitization_status: 'preparing' }).cls, 'desens-pill-preparing');
  assert.equal(mod.desensitizationBadgeInfo({ desensitization_status: 'failed' }).cls, 'desens-pill-failed');
  assert.equal(mod.desensitizationBadgeInfo({
    desensitization_status: 'ready',
    desensitization_summary: { library_confirmed: true },
  }).cls, 'desens-pill-confirmed');
  const warn = mod.desensitizationBadgeInfo({
    desensitization_status: 'pending_review',
    desensitization_summary: { residual_warning_count: 3 },
  });
  assert.equal(warn.cls, 'desens-pill-warn');
  assert.match(warn.text, /3/);
  assert.equal(mod.desensitizationBadgeInfo({ desensitization_status: 'ready' }).ready, true);
  assert.equal(mod.desensitizationBadgeInfo({}).cls, 'desens-pill-none');
});

test('summarizeBundleProgress and canConfirmBundle enforce all-reviewed + declaration gate', async () => {
  const mod = await import(pathToFileURL(path.join(uiPath, 'desensitization.js')).href);
  const manifest = {
    items: [
      { item_id: 'report_main', category: 'report', reviewed: true, excluded: false, redaction_count: 12, residual_warnings: [] },
      { item_id: 'att_1', category: 'attachment', reviewed: false, excluded: false, redaction_count: 2, residual_warnings: [{ reason: 'phone' }] },
      { item_id: 'att_2', category: 'attachment', reviewed: false, excluded: true, redaction_count: 0, residual_warnings: [] },
      { item_id: 'std_1', category: 'standard', reviewed: true, excluded: false, reused_pre_desensitized: true, redaction_count: 5, residual_warnings: [] },
    ],
  };

  const prog = mod.summarizeBundleProgress(manifest);
  assert.equal(prog.active, 3);
  assert.equal(prog.excluded, 1);
  assert.equal(prog.standardReused, 1);
  assert.equal(prog.totalRedactions, 19);
  assert.equal(prog.totalWarnings, 1);
  assert.equal(prog.unreviewedCount, 1);
  assert.equal(prog.allReviewed, false);
  assert.equal(mod.canConfirmBundle(manifest, true), false);

  manifest.items[1].reviewed = true;
  assert.equal(mod.canConfirmBundle(manifest, false), false);
  assert.equal(mod.canConfirmBundle(manifest, true), true);

  // Removing main report must still block confirmation
  manifest.items[0].excluded = true;
  assert.equal(mod.canConfirmBundle(manifest, true), false);
});

test('desensitization workbench and modals exist in HTML and match every els.* reference', () => {
  for (const id of [
    'desensitizationConfirmView',
    'desensBackToSetup',
    'desensPreparingPanel',
    'desensWorkbenchBody',
    'desensGateBanner',
    'desensOcrBanner',
    'desensPriorBanner',
    'desensFilterTabs',
    'desensItemGroups',
    'desensPreviewBody',
    'desensDeclarationCheck',
    'desensConfirmButton',
    'standardDesensModal',
    'confirmStandardDesensBtn',
    'receiptModal',
    'receiptDownloadZip',
    'desensSpecModal',
    'thStandardDesensitization',
  ]) {
    assert.match(html, new RegExp(`id="${id}"`), `Missing #${id} in index.html`);
  }
  assert.match(html, /value="preparing"/);
  assert.match(html, /value="awaiting_confirmation"/);
  assert.match(html, /class="wizard-steps"/);
  assert.match(css, /\.desens-workbench\b/);
  assert.match(css, /\.desens-box-ocr\b/);
  assert.match(css, /\.desens-box-manual\b/);

  // Every els.<prop> referenced in desensitization.js must be registered in app.js start()
  const referenced = new Set([...desensSource.matchAll(/\bels\.([A-Za-z0-9_]+)/g)].map(m => m[1]));
  assert.ok(referenced.size > 15, 'expected desensitization.js to bind multiple els.* elements');
  for (const prop of referenced) {
    assert.match(appSource, new RegExp(`\\b${prop}:\\s*document\\.`), `els.${prop} used in desensitization.js is not wired in app.js`);
  }
});

test('document desensConfirmCell, statusActions, and resultActions separate desensitization gate from audit status', () => {
  assert.match(html, /<th id="thDesensConfirm">脱敏状态<\/th>\s*<th id="thStatus">审核状态<\/th>/);
  assert.doesNotMatch(html, /id="thAuditAttachments"/);
  assert.doesNotMatch(appSource, /旧版已脱敏|历史未记录/);
  const escapeHtml = extractFunction('escapeHtml');
  const formatTime = extractFunction('formatTime');
  const locale = {
    startAudit: '开始审核',
    confirmDesensitization: '去确认脱敏',
    viewDesensitization: '查看脱敏进度',
    viewReceipt: '脱敏确认凭证',
    viewReceiptHint: '点击查看全部脱敏后的送审材料',
    previewDesensitizedPdf: '脱敏文档',
    auditFindingsReport: '审核问题报告',
    retry: '重试',
    reaudit: '重新审核',
    desensStatusConfirmed: '已脱敏',
    desensStatusPendingConfirm: '待确认',
    desensStatusPreparing: '脱敏中',
    desensStatusFailed: '脱敏失败',
    desensStatusNone: '未脱敏',
    desensRetry: '重新脱敏',
    desensMetaFiles: '{count} 份文件',
  };
  const t = (key, params = {}) => (locale[key] || key).replace(/\{(\w+)\}/g, (_, k) => String(params[k] ?? ''));
  const desensConfirmCell = extractFunction('desensConfirmCell', { escapeHtml, t, formatTime });
  const statusActions = extractFunction('statusActions', {
    escapeHtml,
    t,
    state: { operations: { 'audit.execute': true } },
  });
  const resultActions = extractFunction('resultActions', {
    escapeHtml,
    t,
    serverUrl: url => url || '',
    reportPreviewUrl: doc => doc.urls?.report || '',
  });

  // Desensitization actions live in desensConfirmCell, not statusActions
  const awaitCell = desensConfirmCell({ id: 'd1', status: 'awaiting_confirmation', actions: ['confirm_desensitization'] });
  assert.match(awaitCell, /待确认/);
  assert.match(awaitCell, /data-action="confirm-desensitization"/);
  assert.match(awaitCell, /去确认脱敏/);
  assert.equal(statusActions({ id: 'd1', status: 'awaiting_confirmation', actions: ['confirm_desensitization'] }), '');

  const prepCell = desensConfirmCell({ id: 'd2', status: 'preparing', progress: 65, actions: [] });
  assert.match(prepCell, /脱敏中[\s\S]*65%/);
  assert.match(prepCell, /data-action="confirm-desensitization"/);
  assert.match(prepCell, /查看脱敏进度/);
  assert.equal(statusActions({ id: 'd2', status: 'preparing', actions: [] }), '');

  const failDesensCell = desensConfirmCell({ id: 'd-fail', status: 'pending', error_code: 'desensitization_prepare_failed', actions: [] });
  assert.match(failDesensCell, /脱敏失败/);
  assert.match(failDesensCell, /data-action="reaudit"[\s\S]*重新脱敏/);

  const pendingCell = desensConfirmCell({ id: 'd-pend', status: 'pending', actions: ['start_audit'] });
  assert.match(pendingCell, /未脱敏/);

  const confirmedCell = desensConfirmCell({
    id: 'd3',
    status: 'running',
    has_confirmation_receipt: true,
    confirmed_by: 'admin',
    confirmed_included_count: 10,
    confirmed_at: '2026-12-15T17:38:00+08:00',
    actions: ['view_progress', 'view_receipt'],
  });
  assert.match(confirmedCell, /data-action="view-receipt"[\s\S]*已脱敏/);
  assert.match(confirmedCell, /<button[^>]*class="desens-files-link"[^>]*data-action="view-receipt"[^>]*>admin · 10 份文件<\/button>/);
  assert.match(confirmedCell, /2026年12月15日 17:38/);

  // Historical desensitized document shows clean 已脱敏; non-desensitized historical document shows clean 未脱敏
  const histDesensCell = desensConfirmCell({
    id: 'd-old',
    status: 'completed',
    has_confirmation_receipt: false,
    desensitized_available: true,
    actions: ['preview_desensitized', 'view_result'],
  });
  assert.match(histDesensCell, /data-action="preview-desensitized"[\s\S]*已脱敏/);

  const histUndesensCell = desensConfirmCell({
    id: 'd-old-none',
    status: 'failed',
    has_confirmation_receipt: false,
    desensitized_available: false,
    actions: ['retry'],
  });
  assert.match(histUndesensCell, /未脱敏/);

  // Result column focuses strictly on audit findings report without duplicate desensitized/receipt buttons
  const resHtml = resultActions({
    id: 'd3',
    status: 'completed',
    has_confirmation_receipt: true,
    actions: ['preview_desensitized', 'view_result', 'view_receipt'],
    urls: { desensitized: '/d', report: '/r' },
  });
  assert.doesNotMatch(resHtml, /data-action="view-receipt"/);
  assert.doesNotMatch(resHtml, /data-action="preview-desensitized"/);
  assert.match(resHtml, /data-action="preview-report"/);

  // Receipt modal in desensitization.js exposes inline preview for all items + download links
  assert.match(desensSource, /data-receipt-preview=/);
  assert.match(desensSource, /在线查看/);
  assert.match(desensSource, /desensitization\/items\/\$\{encodeURIComponent\(iid\)\}\/download/);
});

test('shared library toolbar and rows expose desensitization-first headers, strict status, and un-desensitized-only button', () => {
  const escapeHtml = extractFunction('escapeHtml');
  const locale = {
    uploadStandard: '上传检测标准',
    backfillDesensitization: '脱敏',
    standardPendingDesensitization: '待脱敏',
    standardDesensitizing: '脱敏中',
    standardDesensitizeFailed: '脱敏失败',
    standardProcessing: '处理中',
    standardNeedsReview: '需检查',
    standardAvailable: '可使用',
    standardEnabled: '已启用',
    updateTags: '更新',
    authorize: '授权',
    batchDelete: '删除',
    clearSelection: '清空选择',
    selectedCount: '已选 0 项',
    colStandardName: '资料文件',
    unassigned: '未授权',
    materialTypeTestStandard: '检测标准',
  };

  // Column order: 脱敏状态 MUST come before 状态 in both shared library and setup views
  assert.ok(
    html.indexOf('id="thStandardDesensitization"') < html.indexOf('id="thStandardStatus"'),
    'thStandardDesensitization must precede thStandardStatus',
  );
  assert.ok(
    html.indexOf('id="materialDesensHeading"') < html.indexOf('id="materialStatusHeading"'),
    'materialDesensHeading must precede materialStatusHeading',
  );

  // Un-desensitized standard MUST NOT show 可使用
  const standardStatusLabel = extractFunction('standardStatusLabel', { t: key => locale[key] || key });
  const standardBadge = extractFunction('standardBadge', {});
  assert.equal(standardStatusLabel({ read_status: 'ready', desensitization_status: '' }), '待脱敏');
  assert.equal(standardBadge({ read_status: 'ready', desensitization_status: '' }), 'pending');
  assert.equal(standardStatusLabel({ read_status: 'ready', desensitization_status: 'preparing' }), '脱敏中');
  assert.equal(standardStatusLabel({ read_status: 'ready', desensitization_status: 'failed' }), '脱敏失败');
  assert.equal(standardStatusLabel({ read_status: 'ready', desensitization_status: 'ready' }), '可使用');
  assert.equal(standardBadge({ read_status: 'ready', desensitization_status: 'ready' }), 'completed');

  // Toolbar button renamed to 脱敏 and disabled when only already-desensitized docs are selected or present
  const state = {
    libraryBusy: false,
    operations: {},
    selectedStandards: new Set(['s-ready']),
    standards: [
      { id: 's-ready', desensitization_status: 'ready' },
      { id: 's-raw', desensitization_status: '' },
    ],
    standardTotal: 2,
    accessRoles: [],
    standardRoleAssignments: {},
  };
  const renderLibraryToolbar = extractFunction('renderLibraryToolbar', {
    escapeHtml,
    state,
    t: key => locale[key] || key,
  });
  const onlyReadySelected = renderLibraryToolbar({ operations: { 'library.manage': true } }, 1);
  assert.match(onlyReadySelected, /data-library-action="backfill-desensitization"[^>]*disabled>脱敏<\/button>/);

  state.selectedStandards = new Set(['s-ready', 's-raw']);
  const mixedSelected = renderLibraryToolbar({ operations: { 'library.manage': true } }, 2);
  assert.match(mixedSelected, /data-library-action="backfill-desensitization"[^>]*>脱敏<\/button>/);
  assert.doesNotMatch(mixedSelected, /data-library-action="backfill-desensitization"[^>]*disabled/);

  state.selectedStandards = new Set();
  state.standards = [{ id: 's-ready', desensitization_status: 'ready' }];
  state.standardTotal = 1;
  const allReadyNoSelection = renderLibraryToolbar({ operations: { 'library.manage': true } }, 0);
  assert.match(allReadyNoSelection, /data-library-action="backfill-desensitization"[^>]*disabled>脱敏<\/button>/);

  // Readonly user must not see 脱敏 button
  const readonlyToolbar = renderLibraryToolbar({ operations: {} }, 0);
  assert.doesNotMatch(readonlyToolbar, /backfill-desensitization/);

  const renderStandardRow = extractFunction('renderStandardRow', {
    escapeHtml,
    apiBase: () => '/api/providers/audit-report/default',
    state: { libraryBusy: false, operations: {}, selectedStandards: new Set(), accessRoles: [], standardRoleAssignments: {} },
    t: key => locale[key] || key,
    formatTime: () => '2026-12-15',
    materialTypeLabel: () => '检测标准',
    roleLabels: () => '',
    standardBadge,
    standardStatusLabel,
  });
  const rawRowHtml = renderStandardRow({
    id: 'std-raw',
    file_name: 'Legacy.xlsx',
    read_status: 'ready',
    desensitization_status: '',
  });
  assert.match(rawRowHtml, /未脱敏/);
  assert.match(rawRowHtml, /待脱敏/);
  assert.doesNotMatch(rawRowHtml, /可使用/);
  assert.ok(rawRowHtml.indexOf('data-standard-desens="std-raw"') < rawRowHtml.indexOf('class="status '));

  const readyRowHtml = renderStandardRow({
    id: 'std-ok',
    file_name: 'Clean.xlsx',
    read_status: 'ready',
    desensitization_status: 'ready',
  });
  assert.match(readyRowHtml, />已脱敏<\/button>/);
  assert.match(readyRowHtml, />可使用<\/span>/);

  const renderMaterialStandardRow = extractFunction('renderMaterialStandardRow', {
    escapeHtml,
    apiBase: () => '/api/providers/audit-report/default',
    t: key => locale[key] || key,
    formatTime: () => '2026-12-15',
    materialTypeLabel: () => '检测标准',
    materialIsAvailable: () => true,
    standardBadge,
    standardStatusLabel,
  });
  const matRow = renderMaterialStandardRow({
    id: 'std-2',
    file_name: 'Rules.xlsx',
    read_status: 'ready',
    desensitization_status: 'ready',
    desensitization_summary: { library_confirmed: true },
  });
  assert.match(matRow, />已脱敏<\/span>/);
  assert.ok(matRow.indexOf('desens-pill') < matRow.indexOf('class="status '));
});

test('retryAudit forwards confirmation_id from receipt and redirects to setup on 409 gate block', async () => {
  const calls = [];
  const retry = extractFunction('retryAudit', {
    api: async (url, options) => {
      calls.push({ url, options });
      if (url.endsWith('/desensitization/receipt')) {
        return { receipt: { confirmation_id: 'conf_abc123' } };
      }
      return {};
    },
    findDocument: () => ({ id: 'doc-1', has_confirmation_receipt: true }),
    showToast() {},
    notifyCore() {},
    loadDocuments: async () => {},
    openMaterialSetup: async () => {},
    state: { currentProgressId: '' },
    t: key => key,
  }, true);

  await retry('doc-1');
  assert.equal(calls.length, 2);
  assert.equal(calls[0].url, '/documents/doc-1/desensitization/receipt');
  assert.equal(calls[1].url, '/documents/doc-1/audit');
  assert.deepEqual(JSON.parse(calls[1].options.body), { retry: true, confirmation_id: 'conf_abc123' });

  // 409 desensitization confirmation required must redirect cleanly to openMaterialSetup
  let redirectedTo = '';
  const retryBlocked = extractFunction('retryAudit', {
    api: async () => {
      const err = new Error('需先完成脱敏确认');
      err.status = 409;
      throw err;
    },
    findDocument: () => ({ id: 'doc-2', has_confirmation_receipt: false }),
    showToast() {},
    notifyCore() {},
    loadDocuments: async () => {},
    openMaterialSetup: async id => { redirectedTo = id; },
    state: { currentProgressId: '' },
    t: key => key,
  }, true);

  await retryBlocked('doc-2');
  assert.equal(redirectedTo, 'doc-2');
});

test('startConfiguredAudit immediately blocks when selected shared standard is not desensitized', async () => {
  let apiCalls = 0;
  let errorShown = '';
  let toastShown = '';
  const draft = {
    draftId: 'd-1', revision: 1, selectedCount: 1,
    invalidSelectionCount: 0, invalidAttachmentCount: 0, attachmentIds: [],
  };
  const state = {
    setupDocumentId: 'doc-1',
    materialLoading: false,
    materialLoadError: '',
    attachmentUploads: 0,
    auditStarting: false,
    draftPending: false,
    materialPages: {
      'doc-1': {
        items: [{ id: 'std-1', file_name: 'LegacyRules.xlsx', selected: true, desensitization_status: '' }],
      },
    },
  };
  const run = extractFunction('startConfiguredAudit', {
    state,
    materialDraft: () => draft,
    els: { cancelSetup: {}, setupBack: {}, startConfiguredAudit: {} },
    setMaterialError: msg => { errorShown = msg; },
    showToast: msg => { toastShown = msg; },
    api: async () => { apiCalls += 1; },
    t: (key, vars = {}) => (key === 'undesensitizedMaterialsBlocked' ? `未脱敏:${vars.names}` : key),
  }, true);

  await run();
  assert.equal(apiCalls, 0);
  assert.match(errorShown, /LegacyRules\.xlsx/);
  assert.match(toastShown, /LegacyRules\.xlsx/);
});

test('desensitization scope description is rendered for 脱敏 button dialog, library hint, and workbench views', async () => {
  const mod = await import(pathToFileURL(path.join(uiPath, 'desensitization.js')).href);
  const expanded = mod.renderDesensScopeSummaryHtml(null, { collapsible: false });
  assert.doesNotMatch(expanded, /document-desensitize|脱敏技能/);
  assert.doesNotMatch(html, /document-desensitize|脱敏技能/);
  assert.doesNotMatch(desensSource, /document-desensitize|脱敏技能/);
  assert.doesNotMatch(appSource, /document-desensitize|脱敏技能/);
  assert.match(expanded, /脱敏内容说明/);
  assert.match(expanded, /企业与机构身份/);
  assert.match(expanded, /试验\/检测单位/);
  assert.match(expanded, /供应链与供应商身份/);
  assert.match(expanded, /联系信息与详细地址/);
  assert.match(expanded, /试验\/实验室\/中心地址/);
  assert.match(expanded, /主机厂与保密车型\/项目/);
  assert.match(expanded, /样品\/零件保密名称与描述/);
  assert.match(expanded, /个人身份与手写签名/);
  assert.match(expanded, /图片与视觉敏感元素/);
  assert.match(expanded, /文档隐藏元数据与批注/);
  assert.match(expanded, /明确保留的内容/);

  const collapsible = mod.renderDesensScopeSummaryHtml(null, { collapsible: true, open: false });
  assert.match(collapsible, /<details class="desens-scope-details">/);

  // HTML hooks exist in library heading, preparing panel, and workbench
  assert.match(html, /id="libraryDesensSpecLink"/);
  assert.match(html, /id="desensPreparingScope"/);
  assert.match(html, /id="desensWorkbenchScope"/);
  assert.match(desensSource, /文档脱敏说明与确认/);
  assert.match(desensSource, /开始脱敏并编译/);
  // Keep top page header visible when switching to shared standards library tab
  assert.doesNotMatch(css, /\.audit-page\.is-library\s+\.page-header\s*\{\s*display:\s*none/);
  // ZIP download button must remain hidden/disabled until bundle manifest is ready
  assert.match(html, /id="desensDownloadZip"\s+hidden\s+disabled/);
  // Updated workbench banner copy, section order (三、共享检测标准 before 四、文档嵌图), bulk confirm, and wide layout
  assert.match(desensSource, /脱敏确认：以下为本次将发送给大模型的【全部】内容。未点击底部「确认符合脱敏规范并开始 AI 审核」前，系统不会向任何外部大模型发送任何数据进行审核。/);
  assert.ok(
    desensSource.indexOf("三、共享检测标准") < desensSource.indexOf("四、文档嵌图"),
    '三、共享检测标准 must precede 四、文档嵌图',
  );
  assert.match(desensSource, /data-bulk-confirm-group/);
  assert.match(desensSource, /全部完成脱敏确认/);
  assert.doesNotMatch(desensSource, /一键标记已预脱敏标准已核对|图片视觉核验墙|拖框涂黑|拖框补涂黑|精修涂黑|data-desens-action="toggle-draw"|data-std-action="toggle-draw"/);
  assert.match(css, /\.audit-page\.is-workbench\b/);
});

test('formatTime outputs Chinese YYYY年MM月DD日 HH:mm format and progress modal renders pre-audit desensitization basis outside stages', () => {
  const formatTime = extractFunction('formatTime');
  assert.equal(formatTime('2026-12-15T15:18:00+08:00'), '2026年12月15日 15:18');
  assert.equal(formatTime(''), '');

  const escapeHtml = extractFunction('escapeHtml');
  const renderProgressPayload = extractFunction('renderProgressPayload', {
    escapeHtml,
    formatTime,
    apiBase: () => '/api/providers/audit-report/default',
    state: { currentProgressId: 'doc-99', progressLoadedAtMs: 0 },
    t: key => key,
    statusLabel: s => s,
    stageStatusLabel: s => s,
    stageStatusIcon: () => '✓',
    formatDurationHuman: s => `${s}s`,
    formatProgressErrorTitle: code => code || '审核执行异常',
    formatIncompleteProjectReason: reason => reason || '未取得有效审核结果',
    formatProgressWarnings: list => Array.isArray(list) ? list : [],
  });
  const htmlOut = renderProgressPayload({
    document_id: 'doc-99',
    status: 'running',
    progress: 38,
    has_run_data: true,
    desensitization_basis: {
      confirmation_id: 'cfm-1',
      confirmed_by: 'admin',
      confirmed_at: '2026-12-15T17:38:00+08:00',
      included_count: 2,
      excluded_count: 0,
      bundle_sha256: '2d24f814abcdef',
      items: [
        { item_id: 'report_main', category: 'report', file_name: 'report.docx', redaction_count: 10, excluded: false },
        { item_id: 'std_1', category: 'standard', file_name: 'rules.xlsx', redaction_count: 2, excluded: false },
      ],
    },
    stages: [
      { key: 'snapshot', label: '审核资料与规则准备', status: 'complete', completed: 1, total: 1, detail: '规则文件：rules.xlsx' },
      { key: 'prepare', label: '脱敏文档内容解析', status: 'complete', completed: 72, total: 72, detail: '已完成 72 页内容解析' },
    ],
  });
  assert.match(htmlOut, /前置脱敏已确认/);
  assert.match(htmlOut, /确认人 admin · 2026年12月15日 17:38 · 覆盖 2 份送审文件/);
  assert.doesNotMatch(htmlOut, /校验码/);
  assert.match(htmlOut, /class="progress-prereq-head"[\s\S]*progress-prereq-tag[\s\S]*progress-prereq-action/);
  assert.match(htmlOut, /查看脱敏文档（2份）/);
  assert.match(htmlOut, /打包下载全部脱敏文档/);
  assert.match(htmlOut, /\/documents\/doc-99\/desensitized/);
  assert.match(htmlOut, /\/documents\/doc-99\/desensitization\/items\/std_1\/download/);
  assert.match(htmlOut, /脱敏文档内容解析/);
  assert.doesNotMatch(htmlOut, /人工脱敏确认|文档脱敏与内容解析|审核资料与规则准备/);
  // Pre-audit desensitization bar must appear BEFORE <ol class="progress-timeline">
  assert.ok(htmlOut.indexOf('progress-prereq-details') < htmlOut.indexOf('progress-timeline'));
});

test('setup view exposes inline desensitize button, cross-page undesensitized tracking, and 1-click remediation actions', () => {
  const escapeHtml = extractFunction('escapeHtml');
  const draftSelectedCount = extractFunction('draftSelectedCount');
  const createMaterialDraft = extractFunction('createMaterialDraft');
  const updateDraftCounts = extractFunction('updateDraftCounts', { draftSelectedCount });

  const draft = createMaterialDraft({
    draft_id: 'dr-1',
    revision: 2,
    selected_count: 5,
    undesensitized_selected_count: 2,
    undesensitized_selected_ids: ['s-raw-1', 's-raw-2'],
    undesensitized_selected_names: ['规则A.xlsx', '台账B.xlsx'],
  });
  assert.equal(draft.undesensitizedSelectedCount, 2);
  assert.deepEqual(Array.from(draft.undesensitizedSelectedIds), ['s-raw-1', 's-raw-2']);
  assert.deepEqual(Array.from(draft.undesensitizedSelectedNames), ['规则A.xlsx', '台账B.xlsx']);

  updateDraftCounts(draft, {
    selected_count: 3,
    undesensitized_selected_count: 0,
    undesensitized_selected_ids: [],
    undesensitized_selected_names: [],
  });
  assert.equal(draft.selectedCount, 3);
  assert.equal(draft.undesensitizedSelectedCount, 0);
  assert.deepEqual(Array.from(draft.undesensitizedSelectedIds), []);

  const adminActions = extractFunction('buildUndesensitizedSetupActions', {
    state: { operations: { 'library.manage': true } },
  })(3);
  assert.match(adminActions, /data-setup-desens-selected[\s\S]*一键脱敏所选资料（3 份）/);
  assert.match(adminActions, /data-setup-remove-undesens[\s\S]*取消勾选未脱敏资料/);

  const viewerActions = extractFunction('buildUndesensitizedSetupActions', {
    state: { operations: { 'library.manage': false } },
  })(3);
  assert.doesNotMatch(viewerActions, /data-setup-desens-selected/);
  assert.match(viewerActions, /data-setup-remove-undesens/);

  const renderRowAdmin = extractFunction('renderMaterialStandardRow', {
    escapeHtml,
    t: key => ({ backfillDesensitization: '脱敏', selectDocument: '选择', untagged: '未设置标签' }[key] || key),
    apiBase: () => '/api',
    materialIsAvailable: () => true,
    standardStatusLabel: s => s.desensitization_status === 'ready' ? '可使用' : '待脱敏',
    standardBadge: s => s.desensitization_status === 'ready' ? 'completed' : 'pending',
    materialTypeLabel: () => '审核规范',
    formatTime: v => v || '',
    state: { operations: { 'library.manage': true } },
  });
  const rawRow = renderRowAdmin({ id: 'std-raw', file_name: 'raw.xlsx', desensitization_status: '', selected: false, tags: [] });
  assert.match(rawRow, /data-setup-desens-one="std-raw"[\s\S]*脱敏/);
  const readyRow = renderRowAdmin({ id: 'std-ok', file_name: 'ok.xlsx', desensitization_status: 'ready', selected: true, tags: [] });
  assert.doesNotMatch(readyRow, /data-setup-desens-one/);

  // Invalid / deleted ghost selection remediation + updated wizard/button copy
  const invalidActions = extractFunction('buildInvalidSetupActions')(2);
  assert.match(invalidActions, /data-setup-prune-invalid[\s\S]*移除失效资料（2 份）/);
  assert.match(html, /下一步：文档脱敏/);
  assert.match(html, /确认脱敏文档/);
  assert.match(html, /执行文档审核/);
  assert.doesNotMatch(html, /生成脱敏预览|脱敏预览与人工确认|AI 审核执行/);
  assert.doesNotMatch(appSource, /生成脱敏预览|脱敏预览与人工确认|AI 审核执行/);
  assert.doesNotMatch(desensSource, /生成脱敏预览|脱敏预览与人工确认|AI 审核执行/);
});

test('progress modal maps every internal warning and error code to user-friendly Chinese without leaking raw identifiers', () => {
  const zhBlock = appSource.match(/'zh-CN':\s*\{([\s\S]*?)\r?\n  \},\r?\n  'en-US':/)?.[1] || '';
  const zhDict = {};
  for (const m of zhBlock.matchAll(/^\s*([A-Za-z0-9_]+):\s*'([^']*)'/gm)) {
    zhDict[m[1]] = m[2];
  }
  const t = (key, vars = {}) => {
    let text = zhDict[key] || key;
    for (const [k, v] of Object.entries(vars)) {
      text = text.replaceAll(`{${k}}`, String(v));
    }
    return text;
  };
  const safeDecodeUriPart = extractFunction('safeDecodeUriPart');
  const formatDependencyLabels = extractFunction('formatDependencyLabels');
  const formatProgressErrorTitle = extractFunction('formatProgressErrorTitle', { t });
  const formatIncompleteProjectReason = extractFunction('formatIncompleteProjectReason', { t });
  const formatProgressWarnings = extractFunction('formatProgressWarnings', {
    t,
    safeDecodeUriPart,
    formatDependencyLabels,
  });

  // 1. Exact warning from user screenshot: summary_provenance_pending
  const single = formatProgressWarnings(['summary_provenance_pending']);
  assert.equal(single.length, 1);
  assert.match(single[0], /参考资料引用未自动关联原文位置[\s\S]*审核报告已正常生成/);
  assert.doesNotMatch(single[0], /summary_provenance_pending/);

  // 2. Comprehensive batch of real production codes from 12.153 & 12.233
  const allCodes = [
    'summary_provenance_pending',
    'cross_review_provenance_pending',
    '跨项目核查的来源位置尚未完成核对：待复核：材料处置或引用位置未能对应。',
    'project_provenance_pending:2.1',
    '项目 2.1的来源位置尚未完成核对：待复核：材料处置或引用位置未能对应。',
    'project_provenance_pending:3.3',
    'project_scope_unavailable:2.7',
    'project_scope_unavailable:2.8',
    'embedded_material_visual_stage_failed',
    'required_visual_stage_failed',
    'delivery_evidence_incomplete',
    'project_rule_malformed:R42:%E8%80%90%E5%88%AE%E6%93%A6',
    'input_dependency_missing:R21:ledger,standard',
    'reference_material_unavailable:2026%E5%8F%B0%E8%B4%A6.xlsx',
    'coverage_row_missing:R01',
    'coverage_row_missing:R02',
    'final_disposition_without_evidence:F-001-001',
    'finding_id_rule_unassigned:F-002-001',
    'unknown_future_internal_code',
  ];
  const mapped = formatProgressWarnings(allCodes, [{ id: '2.7', title: '低温存储' }]);
  const joined = mapped.join('\n');
  assert.doesNotMatch(joined, /_provenance_pending|_stage_failed|_incomplete|_unavailable|_malformed|_missing|unknown_future_internal_code|%E8/);
  assert.match(joined, /检测项目 2\.8 未能完成自动审核/);
  assert.doesNotMatch(joined, /检测项目 2\.7 未能完成自动审核/); // already shown in incompleteProjects card
  assert.match(joined, /检测项目 2\.1、3\.3 的部分参考资料引用/);
  assert.match(joined, /检测项目 耐刮擦 的规则 R42/);
  assert.match(joined, /规则 R21 缺少配套参考资料（设备台账、检测标准）/);
  assert.match(joined, /参考资料《2026台账\.xlsx》/);
  assert.match(joined, /规则 R01、R02 未返回完整检查记录/);

  // 3. Error titles and incomplete project reasons never print raw English codes
  assert.equal(formatProgressErrorTitle('text_model_failed'), 'AI 模型服务异常');
  assert.equal(formatProgressErrorTitle('run_failed'), '审核执行异常');
  assert.equal(formatProgressErrorTitle(''), '审核执行异常');
  assert.equal(formatIncompleteProjectReason('unknown_reason'), '未取得有效审核结果');
});

test('upload modal and busy buttons render spinning loader animation during active waiting states', async () => {
  assert.match(css, /\.btn\.is-loading::before[\s\S]*animation:\s*document-progress-spin/);
  assert.match(css, /\.upload-list li\.is-uploading/);
  assert.match(css, /\.loading-inline::before[\s\S]*animation:\s*document-progress-spin/);

  const escapeHtml = extractFunction('escapeHtml');
  const fileA = { name: 'GDTSQ2502519C01C 正式报告.docx', size: 92.1 * 1024 * 1024 };
  const uploadListEl = { innerHTML: '' };
  const confirmBtnClasses = new Set();
  const confirmUploadEl = {
    disabled: false,
    textContent: '开始上传',
    classList: {
      add: cls => confirmBtnClasses.add(cls),
      remove: cls => confirmBtnClasses.delete(cls),
    },
  };
  const cancelUploadEl = { disabled: false };
  const closeUploadIconEl = { disabled: false };
  const dropzoneClasses = new Set();
  const dropzoneEl = {
    classList: {
      add: cls => dropzoneClasses.add(cls),
      remove: cls => dropzoneClasses.delete(cls),
    },
  };
  const state = {
    pendingFiles: [fileA],
    uploadValidationFailures: [],
    reportUploadResults: [],
    reportUploading: false,
    currentUploadingFile: null,
    completedUploadingFiles: null,
    uploadQueueIds: [],
    uploadQueueDocs: [],
    uploadedDocuments: Object.create(null),
    items: [],
    setupQueue: [],
  };
  const dict = {
    confirmUpload: '开始上传',
    uploadingButton: '正在上传…',
    uploadingFileStatus: '正在上传…',
    uploadedFileStatus: '已上传',
    uploading: '正在上传 {name}',
  };
  const t = (k, v = {}) => String(dict[k] || k).replace(/\{(\w+)\}/g, (_, n) => v[n] ?? '');
  const els = {
    uploadList: uploadListEl,
    confirmUpload: confirmUploadEl,
    cancelUpload: cancelUploadEl,
    closeUploadIcon: closeUploadIconEl,
    dropzone: dropzoneEl,
    uploadModal: { hidden: false },
  };
  const renderUploadList = extractFunction('renderUploadList', { state, els, escapeHtml, t });

  let midUploadSnapshot = null;
  class FakeFormData { append() {} }
  const uploadPending = extractFunction('uploadPending', {
    state,
    els,
    t,
    renderUploadList,
    showToast() {},
    FormData: FakeFormData,
    api: async () => {
      midUploadSnapshot = {
        btnLoading: confirmBtnClasses.has('is-loading'),
        btnText: confirmUploadEl.textContent,
        dropzoneUploading: dropzoneClasses.has('is-uploading'),
        closeDisabled: closeUploadIconEl.disabled,
        listHtml: uploadListEl.innerHTML,
      };
      return { id: 'doc-new-1', file_name: fileA.name };
    },
    loadDocuments: async () => {},
    openMaterialSetup: async () => {},
    renderReportUploadResults() {},
  }, true);

  await uploadPending();
  assert.ok(midUploadSnapshot, 'api upload must have executed');
  assert.equal(midUploadSnapshot.btnLoading, true);
  assert.equal(midUploadSnapshot.btnText, '正在上传…');
  assert.equal(midUploadSnapshot.dropzoneUploading, true);
  assert.equal(midUploadSnapshot.closeDisabled, true);
  assert.match(midUploadSnapshot.listHtml, /class="is-uploading"/);
  assert.match(midUploadSnapshot.listHtml, /document-progress-spinner[\s\S]*正在上传…/);
  // Restored cleanly after upload finishes
  assert.equal(confirmBtnClasses.has('is-loading'), false);
  assert.equal(confirmUploadEl.textContent, '开始上传');
  assert.equal(dropzoneClasses.has('is-uploading'), false);
  assert.equal(closeUploadIconEl.disabled, false);
});

test('multi-page PDF continuous scroll viewer lazy-loads distant pages, tracks visible page on scroll, and jumps smoothly', async () => {
  const mod = await import(pathToFileURL(path.join(uiPath, 'desensitization.js')).href);
  assert.equal(typeof mod.isEagerPdfPage, 'function');
  assert.equal(typeof mod.computeVisiblePdfPage, 'function');
  assert.equal(typeof mod.hydratePdfPageRow, 'function');
  assert.equal(typeof mod.scrollToPdfPage, 'function');
  assert.equal(typeof mod.attachPdfScrollViewer, 'function');

  // 1. Eager radius guard prevents loading 200+ pages upfront
  assert.equal(mod.isEagerPdfPage(1, 1, 1), true);
  assert.equal(mod.isEagerPdfPage(2, 1, 1), true);
  assert.equal(mod.isEagerPdfPage(3, 1, 1), false);
  assert.equal(mod.isEagerPdfPage(120, 1, 1), false);
  assert.equal(mod.isEagerPdfPage(15, 16, 1), true);

  // 2. Simulated 10-page vertical scroll container (each page 800px tall + 20px gap, viewport 600px)
  const PAGE_SPAN = 820;
  const PAGE_HEIGHT = 800;
  const TOTAL_PAGES = 10;
  const listeners = Object.create(null);

  const makeImg = (pageNo, eager) => {
    const attrs = new Map();
    if (!eager) attrs.set('data-lazy-src', `/preview?page=${pageNo}`);
    const classes = new Set(eager ? ['desens-pdf-page-img'] : ['desens-pdf-page-img', 'is-lazy']);
    const stageClasses = new Set(['desens-canvas-stage', 'is-unloaded']);
    const stage = { classList: { remove: c => stageClasses.delete(c), has: c => stageClasses.has(c) } };
    return {
      src: eager ? `/preview?page=${pageNo}` : '',
      complete: false,
      naturalWidth: 0,
      classList: { remove: c => classes.delete(c), has: c => classes.has(c) },
      getAttribute: k => attrs.get(k) || '',
      removeAttribute: k => attrs.delete(k),
      addEventListener(ev, fn) {
        if (ev === 'load') this._onload = fn;
      },
      closest: sel => (sel === '.desens-canvas-stage' ? stage : null),
      _stageClasses: stageClasses,
    };
  };

  let container = null;
  const rows = Array.from({ length: TOTAL_PAGES }, (_, idx) => {
    const p = idx + 1;
    const img = makeImg(p, mod.isEagerPdfPage(p, 1, 1));
    return {
      dataset: { pdfPageRow: String(p) },
      getAttribute: k => (k === 'data-pdf-page-row' ? String(p) : ''),
      querySelectorAll: sel => (sel === 'img' ? [img] : []),
      getBoundingClientRect: () => {
        const top = 100 + idx * PAGE_SPAN - container.scrollTop;
        return { top, bottom: top + PAGE_HEIGHT, height: PAGE_HEIGHT };
      },
      _img: img,
    };
  });

  container = {
    scrollTop: 0,
    clientHeight: 600,
    scrollHeight: TOTAL_PAGES * PAGE_SPAN,
    getBoundingClientRect: () => ({ top: 100, height: 600, bottom: 700 }),
    querySelectorAll: sel => (sel === '[data-pdf-page-row]' ? rows : []),
    querySelector: sel => {
      const m = sel.match(/^\[data-pdf-page-row="(\d+)"\]$/);
      if (!m) return null;
      return rows[Number(m[1]) - 1] || null;
    },
    scrollTo({ top }) {
      this.scrollTop = top;
    },
    addEventListener(ev, fn) {
      listeners[ev] = listeners[ev] || [];
      listeners[ev].push(fn);
    },
    removeEventListener(ev, fn) {
      listeners[ev] = (listeners[ev] || []).filter(f => f !== fn);
    },
  };

  // Distant pages start unloaded (no src, only data-lazy-src)
  assert.equal(rows[0]._img.src, '/preview?page=1');
  assert.equal(rows[1]._img.src, '/preview?page=2');
  assert.equal(rows[2]._img.src, '');
  assert.equal(rows[7]._img.src, '');

  const seenPages = [];
  const prevRaf = globalThis.requestAnimationFrame;
  globalThis.requestAnimationFrame = fn => { fn(); return 1; };
  try {
    const cleanup = mod.attachPdfScrollViewer(container, {
      totalPages: TOTAL_PAGES,
      initialPage: 1,
      onPageChange: p => seenPages.push(p),
    });

    // User scrolls down to page 4
    container.scrollTop = 3 * PAGE_SPAN + 40;
    for (const fn of (listeners.scroll || [])) fn();

    assert.equal(mod.computeVisiblePdfPage(container), 4);
    assert.deepEqual(seenPages, [4]);
    // Nearby pages (2..6) hydrated automatically on scroll; distant page 10 still lazy!
    assert.equal(rows[3]._img.src, '/preview?page=4');
    assert.equal(rows[4]._img.src, '/preview?page=5');
    assert.equal(rows[9]._img.src, '');

    // When image finishes loading, .is-unloaded placeholder class is cleared
    rows[3]._img._onload();
    assert.equal(rows[3]._img._stageClasses.has('is-unloaded'), false);

    // Clicking jump / typing page 8 scrolls container directly to page 8 and hydrates 7..9
    const jumped = mod.scrollToPdfPage(container, 8, { smooth: false });
    assert.equal(jumped, true);
    assert.equal(rows[7]._img.src, '/preview?page=8');
    assert.equal(rows[8]._img.src, '/preview?page=9');
    assert.ok(Math.abs(container.scrollTop - (7 * PAGE_SPAN - 6)) <= 10);

    // Scrolling all the way to the bottom reports page 10
    container._pdfProgrammaticUntil = 0;
    container.scrollTop = container.scrollHeight - container.clientHeight;
    for (const fn of (listeners.scroll || [])) fn();
    assert.equal(mod.computeVisiblePdfPage(container), 10);
    assert.equal(seenPages[seenPages.length - 1], 10);

    cleanup();
  } finally {
    globalThis.requestAnimationFrame = prevRaf;
  }

  // Verify scroll-stack markup & CSS hooks exist across workbench, standard modal, receipt modal, and admin audit
  assert.match(desensSource, /desens-pdf-scroll-stack/);
  assert.match(desensSource, /data-std-pdf-scroll/);
  assert.match(desensSource, /data-receipt-pdf-scroll/);
  const adminSource = fs.readFileSync(path.join(uiPath, 'admin-audit.js'), 'utf8');
  assert.match(adminSource, /data-admin-pdf-scroll/);
  assert.match(css, /\.desens-canvas-stage\.is-unloaded\b/);
});

test('renderDocxSheetHtml renders headers, merged colspan/rowspan cells, nested subtables, and masked highlight', async () => {
  const mod = await import(`file:///${path.join(uiPath, 'desensitization.js').replace(/\\/g, '/')}`);
  const html = mod.renderDocxSheetHtml({
    preview_type: 'docx',
    headers: ['试验原始记录 Test Record'],
    blocks: [
      { type: 'paragraph', text: '报告编号 Report number: GDTSQ2611290R01' },
      {
        type: 'table',
        rows: [
          [
            { text: '样品名称\nSamples’ name', colspan: 1, rowspan: 1 },
            { text: '[已脱敏]', colspan: 3, rowspan: 1 },
          ],
          [
            { text: '检测设备\nTest equipment', colspan: 1, rowspan: 1 },
            {
              text: '',
              colspan: 3,
              rowspan: 1,
              subtables: [
                {
                  rows: [
                    [
                      { text: '设备编号', colspan: 1, rowspan: 1 },
                      { text: '设备名称', colspan: 1, rowspan: 1 },
                    ],
                    [
                      { text: 'DTS-SM-1557', colspan: 1, rowspan: 1 },
                      { text: '高低温交变湿热试验箱', colspan: 1, rowspan: 1 },
                    ],
                  ],
                },
              ],
            },
          ],
        ],
      },
    ],
  });
  assert.match(html, /desens-docx-sheet/);
  assert.match(html, /试验原始记录 Test Record/);
  assert.match(html, /colspan="3"/);
  assert.match(html, /desens-cell-masked/);
  assert.match(html, /is-nested/);
  assert.match(html, /DTS-SM-1557/);
  assert.match(desensSource, /脱敏前后对照表/);
});

test('custom keyword update uses blocking progress bar modal without active-terms chip bar', () => {
  assert.doesNotMatch(desensSource, /desens-active-terms|已追加敏感词/);
  assert.doesNotMatch(css, /\.desens-active-terms\b|\.desens-term-chip\b/);
  for (const id of ['desensBusyModal', 'desensBusyTitle', 'desensBusyPct', 'desensBusyBar', 'desensBusyMessage']) {
    assert.match(html, new RegExp(`id="${id}"`), `Missing #${id} in index.html`);
    assert.match(appSource, new RegExp(`\\b${id}:\\s*document\\.`), `Missing els.${id} in app.js`);
  }
  assert.match(desensSource, /function withRedactionProgressOverlay\(/);
  assert.match(desensSource, /is-desens-busy-locked/);
  assert.match(desensSource, /beforeunload/);
  assert.match(css, /\.desens-busy-modal\b/);
  assert.match(css, /\.desens-busy-bar-track\b/);
});

test('friendlyDesensError and formatStageErrorHint convert internal English errors into customer-friendly Chinese', async () => {
  const mod = await import(pathToFileURL(path.join(uiPath, 'desensitization.js')).href);

  const desensMsg = mod.friendlyDesensError('Local desensitization failed; no model request was made');
  assert.doesNotMatch(desensMsg, /Local desensitization failed/i);
  assert.match(desensMsg, /本地文档脱敏处理异常/);

  for (const raw of [
    'ProviderHttpRuntimeError · visual_model_failed · HTTP 502',
    'ProviderHttpRuntimeError · text_model_failed',
    'ProviderHttpRuntimeError',
    'ModelRateLimitError · visual_model_failed · HTTP 429（触发上游限流或配额已达上限，预计约 66.3 小时后恢复）',
    'ModelBindingError：未绑定已开启视觉（Vision）能力的可用模型，请在模型管理中勾选 Vision 并确认策略白名单',
  ]) {
    const clean = mod.formatStageErrorHint(raw);
    assert.ok(clean.length > 0);
    assert.doesNotMatch(clean, /ProviderHttpRuntimeError|ModelRateLimitError|ModelBindingError|visual_model_failed|text_model_failed/);
  }

  const quotaClean = mod.formatStageErrorHint(
    'ModelRateLimitError · visual_model_failed · HTTP 429（触发上游限流或配额已达上限，预计约 66.3 小时后恢复）'
  );
  assert.match(quotaClean, /HTTP 429/);
  assert.match(quotaClean, /预计约 66\.3 小时后恢复/);

  const payment402Clean = mod.formatStageErrorHint(
    'ModelQuotaExceededError · text_model_failed · HTTP 402（模型账户余额或可用额度不足，请充值或切换模型）'
  );
  assert.doesNotMatch(payment402Clean, /ModelQuotaExceededError|HTTP 429/);
  assert.match(payment402Clean, /HTTP 402/);
  assert.match(payment402Clean, /余额或可用额度不足/);

  assert.match(appSource, /formatStageErrorHint\(st\.error_hint\)/);
  assert.match(desensSource, /if \(data\.status === 'failed'\)\s*\{\s*wb\.manifest = null;/);
  assert.match(desensSource, /els\.desensPreviewHeader\.innerHTML = ''/);
  assert.match(desensSource, /els\.desensPreviewToolbar\.innerHTML = ''/);
});

test('hydratePdfPageRow retries transient preview timeouts and app.js throttles hidden background tab polling', async () => {
  const mod = await import(pathToFileURL(path.join(uiPath, 'desensitization.js')).href);
  const listeners = {};
  const stageClasses = new Set(['desens-canvas-stage', 'is-unloaded']);
  const stage = {
    classList: {
      remove: c => stageClasses.delete(c),
      add: c => stageClasses.add(c),
      has: c => stageClasses.has(c),
    },
    querySelector: () => null,
  };
  const img = {
    src: '/preview?page=1',
    complete: false,
    naturalWidth: 0,
    getAttribute: k => (k === 'src' ? '/preview?page=1' : ''),
    addEventListener(ev, fn) {
      listeners[ev] = fn;
    },
    closest: () => stage,
  };
  const row = { querySelectorAll: sel => (sel === 'img' ? [img] : []) };
  mod.hydratePdfPageRow(row);
  assert.equal(typeof listeners.error, 'function');
  assert.equal(typeof listeners.load, 'function');

  // Trigger transient error: stage remains in loading skeleton and schedules automatic retry
  listeners.error();
  assert.equal(img._pdfRetryCount, 1);
  assert.equal(stageClasses.has('is-unloaded'), true);
  if (img._pdfRetryTimer) clearTimeout(img._pdfRetryTimer);

  // Subsequent successful load clears retry state and .is-unloaded
  listeners.load();
  assert.equal(img._pdfRetryCount, 0);
  assert.equal(stageClasses.has('is-unloaded'), false);

  assert.match(appSource, /document\?\.hidden/);
  assert.match(appSource, /visibilitychange/);
  assert.match(css, /\.desens-canvas-stage\.is-unloaded::after\b/);
  assert.match(css, /\.desens-page-retry-overlay\b/);
  assert.doesNotMatch(desensSource, /新窗口PDF/);
  assert.doesNotMatch(desensSource, /新窗口打开完整脱敏 PDF/);
  assert.match(appSource, /progressQueueWait:\s*'排队等待'/);
  assert.match(appSource, /payload\.queue_wait_seconds/);
});






