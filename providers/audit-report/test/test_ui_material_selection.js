const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const uiDir = path.join(__dirname, '..', 'ui');
const appSource = fs.readFileSync(path.join(uiDir, 'app.js'), 'utf8');
const htmlSource = fs.readFileSync(path.join(uiDir, 'index.html'), 'utf8');
const cssSource = fs.readFileSync(path.join(uiDir, 'style.css'), 'utf8');

function extractFunction(name) {
  const signature = appSource.includes(`async function ${name}(`)
    ? `async function ${name}(` : `function ${name}(`;
  const start = appSource.indexOf(signature);
  assert.notEqual(start, -1, `${name} must be a production helper`);
  const open = appSource.indexOf('{', start);
  let depth = 0;
  for (let index = open; index < appSource.length; index += 1) {
    if (appSource[index] === '{') depth += 1;
    if (appSource[index] === '}') depth -= 1;
    if (depth === 0) return appSource.slice(start, index + 1);
  }
  assert.fail(`${name} must have a complete function body`);
}

function loadHelper(name, dependencies = {}) {
  const names = Object.keys(dependencies);
  return new Function(...names, `return (${extractFunction(name)});`)(...Object.values(dependencies));
}

function loadAsyncHelper(name, dependencies = {}) {
  const names = Object.keys(dependencies);
  return new Function(...names, `return (${extractFunction(name)});`)(...Object.values(dependencies));
}

function sectionBlock(id) {
  const start = htmlSource.indexOf(`<section id="${id}"`);
  assert.notEqual(start, -1, `${id} section must exist`);
  const openingEnd = htmlSource.indexOf('>', start) + 1;
  let depth = 1;
  let cursor = openingEnd;
  while (depth) {
    const nextOpen = htmlSource.indexOf('<section', cursor);
    const nextClose = htmlSource.indexOf('</section>', cursor);
    assert.notEqual(nextClose, -1, `${id} section must be closed`);
    if (nextOpen !== -1 && nextOpen < nextClose) {
      depth += 1;
      cursor = htmlSource.indexOf('>', nextOpen) + 1;
    } else {
      depth -= 1;
      cursor = nextClose + '</section>'.length;
    }
  }
  return { start, end: cursor, html: htmlSource.slice(start, cursor) };
}

test('material drafts retain explicit empty choices and isolate documents', () => {
  const createDraft = loadHelper('createMaterialDraft');
  const firstPayload = { draft_id: 'draft-a', revision: 3, selected_count: 0, attachment_count: 2, attachment_ids: ['attachment-a'] };
  const first = createDraft(firstPayload);
  const second = createDraft({ draft_id: 'draft-b', revision: 1, selected_count: 1, attachment_count: 2, attachment_ids: ['attachment-b', 'attachment-c'] });

  first.attachmentIds.push('attachment-extra');
  first.selectedCount = 5;

  assert.equal(first.draftId, 'draft-a');
  assert.equal(first.selectedCount, 5);
  assert.deepEqual(second.attachmentIds, ['attachment-b', 'attachment-c']);
  assert.equal(second.selectedCount, 1);
});

test('shared standards setup uses table columns and compact filter with filtered-result selection', () => {
  const setup = sectionBlock('setupView').html;
  assert.match(setup, /id="materialTagFilterButton"/);
  assert.match(setup, /id="materialTagFilterMenu"/);
  assert.match(setup, /id="materialSelectPage"/);
  assert.match(setup, /id="materialTagsHeading"/);
  assert.match(setup, /id="materialUploaderHeading"/);
  assert.match(setup, /id="materialStatusHeading"/);
  assert.match(setup, /id="materialUploadedHeading"/);
  assert.doesNotMatch(setup, /id="replaceWithFilter"|id="materialUntagged"|id="materialTagFilter"[^>]*multiple/);
  assert.doesNotMatch(setup, /data-material-kind="attachment"/);
});

test('selected shared materials show their explicit category and unknown types fall back to reference', () => {
  const render = loadHelper('renderMaterialStandardRow', {
    materialIsAvailable: () => true,
    materialTypeLabel: type => ({ audit_rules: '审核规范', reference: '其他参考资料' }[type] || '其他参考资料'),
    escapeHtml: value => String(value), t: key => key === 'selectDocument' ? 'select' : key,
    apiBase: () => '/api', standardStatusLabel: () => '可用', standardBadge: () => 'active', formatTime: () => '',
  });
  const explicit = render({ id: 'rule-1', file_name: 'arbitrary.pdf', material_type: 'audit_rules', tags: [] });
  const legacy = render({ id: 'legacy-1', file_name: 'audit_rules.pdf', tags: [] });
  assert.match(explicit, /<td>审核规范<\/td>/);
  assert.match(legacy, /<td>其他参考资料<\/td>/);
});

test('every literal DOM lookup in app.js resolves in the shipped HTML', () => {
  const ids = [...appSource.matchAll(/document\.getElementById\(['"]([^'"]+)['"]\)/g)].map(match => match[1]);
  for (const id of new Set(ids)) {
    assert.match(htmlSource, new RegExp(`\\bid="${id}"`), `${id} must exist in index.html`);
  }
});

test('attachment setup has no paging controls and hides selection controls separately from retry', () => {
  const setup = sectionBlock('setupView').html;
  const attachments = setup.slice(setup.indexOf('id="reportAttachmentsTitle"'), setup.indexOf('</section>', setup.indexOf('id="reportAttachmentsTitle"')));
  assert.match(attachments, /id="attachmentSelectionControls"/);
  assert.match(attachments, /id="attachmentRetryFailed"/);
  assert.doesNotMatch(attachments, /attachmentPrevious|attachmentNext|attachmentPageSize|attachmentPageLabel|attachmentSelectPage/);
});

test('filtered select-all uses add/remove filter patch fields with the current query and tags', () => {
  const makeChange = loadHelper('materialFilterSelectionChange');
  const filter = { q: 'heat', tag_ids: ['tag-a', 'tag-b'], untagged: false };
  assert.deepEqual(makeChange(filter, true), { add_with_filter: filter });
  assert.deepEqual(makeChange(filter, false), { remove_with_filter: filter });
});

test('attachment loader fetches every API page and retains every attachment ID', async () => {
  const ids = Array.from({ length: 203 }, (_, index) => `attachment-${index + 1}`);
  const pages = [];
  const draft = { attachmentIds: ids, attachments: [], attachmentTotal: 0, attachmentSelected: new Set(['attachment-202']) };
  const state = { setupDocumentId: 'doc-1', attachmentRequestVersion: 0 };
  const load = loadAsyncHelper('loadAllAttachments', {
    state,
    materialDraft: () => draft,
    api: async url => {
      const parsed = new URL(url, 'http://local');
      const page = Number(parsed.searchParams.get('page'));
      pages.push(page);
      return { items: ids.slice((page - 1) * 100, page * 100).map(id => ({ id })), total: ids.length, page, page_size: 100 };
    },
    isCurrentPageRequest: (request, active, requestDocument, activeDocument) => request === active && requestDocument === activeDocument,
    renderMaterialSetup() {},
  });
  await load();
  assert.deepEqual(pages, [1, 2, 3]);
  assert.equal(draft.attachments.length, 203);
  assert.deepEqual(draft.attachmentIds, ids);
  assert.equal(draft.attachmentSelected.has('attachment-202'), true);
});

test('audit request sends the persisted draft revision and every attachment ID', () => {
  const payloadForDraft = loadHelper('auditSelectionPayload');
  assert.deepEqual(payloadForDraft({ draftId: 'draft-1', revision: 7, attachmentIds: [] }), {
    draft_id: 'draft-1', revision: 7, attachment_ids: [],
  });
  assert.deepEqual(payloadForDraft({ draftId: 'draft-1', revision: 8, attachmentIds: ['a1', 'a2'] }), {
    draft_id: 'draft-1', revision: 8,
    attachment_ids: ['a1', 'a2'],
  });
});

test('unreadable references may proceed for pending findings; missing files are blocked', () => {
  const isAvailable = loadHelper('materialIsAvailable');
  assert.equal(isAvailable({ status: 'failed', read_status: 'failed' }), true);
  assert.equal(isAvailable({ status: 'compiling', read_status: 'reading' }), true);
  assert.equal(isAvailable({ status: 'missing' }), false);
  assert.equal(isAvailable({ status: 'ready', read_status: 'unavailable' }), false);
});

test('setup DOM is minimal, puts shared standards before report-only attachments', () => {
  const setupBlock = sectionBlock('setupView');
  const auditBlock = sectionBlock('auditView');
  const setup = setupBlock.html;
  assert.ok(setupBlock.start > auditBlock.end, 'setupView must be a sibling of auditView');
  assert.ok(setup.indexOf('sharedStandards') < setup.indexOf('reportAttachments'));
  assert.match(setup, /共享检测标准库/);
  assert.match(appSource, /setupDescription: '请在共享资料中至少选择一份“审核规范”类别的资料后开始审核。'/);
  assert.match(setup, /您可以上传额外试验大纲、测试计划、原始记录、委托单等文件用于交叉验证\./);
  assert.match(appSource, /data-attachment-select/);
  assert.doesNotMatch(setup, /data-material-kind="attachment"/);
  assert.doesNotMatch(setup, /AI报告审核规则|46 条|基础规则|stepper|scenario|drawer/i);
});

test('HTML tags are fully closed and properly nested', () => {
  const stack = [];
  const voidTags = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr']);
  for (const match of htmlSource.matchAll(/<\/?([a-z][a-z0-9-]*)\b[^>]*>/gi)) {
    const tag = match[1].toLowerCase();
    const token = match[0];
    if (token.startsWith('</')) {
      assert.equal(stack.pop(), tag, `closing tag ${token} must match its opening tag`);
    } else if (!voidTags.has(tag) && !token.endsWith('/>')) {
      stack.push(tag);
    }
  }
  assert.deepEqual(stack, [], 'all non-void HTML elements must be closed');
});

test('attachment rows keep filenames flexible beside remove controls at narrow widths', () => {
  assert.match(cssSource, /\.attachment-choices \.material-choice\s*\{[^}]*grid-template-columns:\s*22px\s+minmax\(0,\s*1fr\)/);
  assert.match(cssSource, /\.attachment-choices \.material-choice\s*>\s*span\s*\{[^}]*min-width:\s*0/);
});

test('new setup copy has English translations', () => {
  for (const key of [
    'setupTitle', 'setupDescription', 'sharedStandardsTitle', 'sharedStandardsDescription',
    'reportAttachmentsTitle', 'reportAttachmentsDescription', 'optional', 'addAttachment',
    'noStandards', 'noAttachments', 'remove', 'unavailableMaterials', 'materialsLoadFailed',
    'attachmentUploadFailed', 'attachmentDeleted', 'attachmentDeleteConfirm',
    'attachmentRemoveFailed', 'startConfiguredAudit', 'setupCancelled', 'setupSavedFailed',
    'resultMaterialsTitle', 'resultMaterialsLoading', 'resultMaterialsEmpty',
    'resultMaterialsUnavailable', 'newAudit',
    'rulePackSource',
    'previewDesensitizedPdf', 'auditFindingsReport', 'resultIssue', 'resultPass', 'resultReview',
    'selectedCount', 'pageOf',
    'selectPage', 'clearSelection', 'batchDelete', 'pageSize', 'nameSearch', 'tagFilter',
    'untagged', 'noAccessStandards', 'manageTags', 'assignRoles', 'addTags', 'removeTags',
    'tagName', 'createTag', 'renameTag', 'deleteTag', 'roleAssignment', 'selectRoles',
    'addAccess', 'removeAccess', 'anyTagHelp', 'replaceWithFilter', 'selectedMaterials',
    'attachmentsSelected', 'confirmDeleteMany', 'confirmReplaceFilter', 'confirmButton',
    'uploadResults', 'retryFailed', 'uploadSuccessOne', 'progressUpload', 'partialFailure',
    'conflictReloaded', 'currentRoleNoDocs', 'invalidMaterials', 'previewUnavailable',
    'reportGeneratedAt', 'librarySelection', 'noPermission',
    'selectDocument', 'attachmentFileError', 'colStandardType', 'materialTypeAuditRules',
    'materialTypeTestStandard', 'materialTypeEquipmentLedger', 'materialTypeReference',
    'materialType', 'unchanged', 'materialsUpdated', 'newTagsRequirePermission',
  ]) {
    assert.match(appSource, new RegExp(`'en-US':[\\s\\S]*?${key}:`), `${key} needs English copy`);
  }
  assert.match(appSource, /previewDesensitizedPdf:\s*'脱敏文档'/);
  assert.match(appSource, /auditFindingsReport:\s*'审核问题报告'/);
});

test('audit action uses setup for new audits and frozen retry for failures', () => {
  assert.match(appSource, /function openMaterialSetup\(/);
  assert.match(appSource, /function retryAudit\(/);
  assert.match(appSource, /const bodyObj = incompleteOnly[\s\S]*?\{ retry: true \}/);
  assert.match(appSource, /\/desensitization\/prepare/);
  assert.match(appSource, /JSON\.stringify\(auditSelectionPayload\(draft\)\)/);
  assert.match(appSource, /\/documents\/\$\{encodeURIComponent\(documentId\)\}\/material-draft/);
  assert.match(appSource, /els\.setupBack\.addEventListener\('click', cancelMaterialSetup\)/);
  assert.match(appSource, /els\.standardChoices\.addEventListener\('change', changeMaterialSelection\)/);
  assert.match(appSource, /els\.attachmentInput\.addEventListener\('change'/);
  assert.match(appSource, /attachments\/batch-delete/);
});

test('start handler sends live selections and keeps them after a failed request', async () => {
  const draft = {
    draftId: 'draft-1', revision: 4, selectedCount: 1,
    invalidSelectionCount: 0, invalidAttachmentCount: 0,
    attachmentIds: ['attachment-1'],
    attachments: [{ id: 'attachment-1', file_name: 'plan.pdf' }],
  };
  const calls = [];
  const state = {
    setupDocumentId: 'doc-1', setupQueue: [], attachmentUploads: 0, auditStarting: false, draftPending: false,
    materialLoadError: '',
    materialDrafts: { 'doc-1': draft },
  };
  const elements = { cancelSetup: {}, setupBack: {}, startConfiguredAudit: {} };
  let requestError = '';
  const t = (key, values = {}) => key === 'setupSavedFailed' ? `${values.message}` : key;
  const run = loadAsyncHelper('startConfiguredAudit', {
    state,
    els: elements,
    materialDraft: () => draft,
    setMaterialError: value => { requestError = value; },
    auditSelectionPayload: loadHelper('auditSelectionPayload'),
    t,
    api: async (url, options) => { calls.push({ url, options }); throw new Error('service unavailable'); },
    showToast() {}, notifyCore() {}, loadDocuments() {}, switchView() {}, openMaterialSetup() {}, renderMaterialSetup() {},
  });

  await run();

  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/documents/doc-1/desensitization/prepare');
  assert.deepEqual(JSON.parse(calls[0].options.body), {
    draft_id: 'draft-1', revision: 4, attachment_ids: ['attachment-1'],
  });
  assert.equal(state.materialDrafts['doc-1'], draft);
  assert.equal(requestError, 'service unavailable');
});

test('audit cannot start while a draft selection update is still pending', async () => {
  let requests = 0;
  const run = loadAsyncHelper('startConfiguredAudit', {
    state: { setupDocumentId: 'doc-1', materialDrafts: { 'doc-1': {} }, materialLoading: false, materialLoadError: '', attachmentUploads: 0, auditStarting: false, draftPending: true },
    materialDraft: () => ({}), els: {}, setMaterialError() {}, t: key => key,
    api: async () => { requests += 1; },
  });
  await run();
  assert.equal(requests, 0);
});

test('retry handler requests the frozen attempt without reading setup selections', async () => {
  let request;
  const retry = loadAsyncHelper('retryAudit', {
    api: async (url, options) => { request = { url, options }; return {}; },
    showToast() {}, notifyCore() {}, loadDocuments: async () => {},
    t: key => key,
  });

  await retry('doc-failed');

  assert.equal(request.url, '/documents/doc-failed/audit');
  assert.deepEqual(JSON.parse(request.options.body), { retry: true });
});

test('result manifest displays frozen attachment and shared standard filenames', () => {
  let rendered = '';
  const render = loadHelper('renderActualMaterials', {
    state: { standards: [] },
    t: key => ({ resultMaterialsTitle: 'Materials used', attachmentSource: 'Report attachment', standardsSource: 'Shared test standards library', rulePackSource: 'Shared standard rule pack', frozenSnapshotNote: 'Frozen at audit start', resultMaterialsEmpty: 'No manifest' }[key] || key),
    els: { resultMaterials: { set innerHTML(value) { rendered = value; } } },
    escapeHtml: value => String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'),
  });

  render({ snapshot: { rules: { packs: [{ pack: 'role-selected' }, { pack: 'ISO 17025' }] }, materials: [
    { filename: 'test-outline.pdf', source: 'report_attachment' },
    { filename: 'IEC-999.pdf', source: 'shared_standard' },
  ] } });

  assert.match(rendered, /test-outline\.pdf · Report attachment/);
  assert.match(rendered, /IEC-999\.pdf · Shared test standards library/);
  assert.doesNotMatch(rendered, /base audit rules|role-selected|Frozen at audit start/);
  assert.match(rendered, /ISO 17025 · Shared standard rule pack/);
});

test('duplicate filenames remain distinct in the frozen manifest', () => {
  let rendered = '';
  const render = loadHelper('renderActualMaterials', {
    state: { standards: [] },
    t: key => key,
    els: { resultMaterials: { set innerHTML(value) { rendered = value; } } },
    escapeHtml: value => String(value),
  });

  render({ snapshot: { materials: [
    { reference_id: 'M01', attachment_id: 'attachment-1', filename: 'same-name.pdf', source: 'report_attachment' },
    { reference_id: 'M02', attachment_id: 'attachment-2', filename: 'same-name.pdf', source: 'report_attachment' },
  ] } });

  assert.equal((rendered.match(/same-name\.pdf/g) || []).length, 2);
});

test('missing frozen manifest never claims current selections were used', () => {
  let rendered = '';
  const render = loadHelper('renderActualMaterials', {
    state: { standards: [{ id: 'standard-now', file_name: 'current-standard.pdf' }] },
    t: key => ({ resultMaterialsTitle: 'Materials used', resultMaterialsUnavailable: 'Actual materials are not recorded for this run.', frozenSnapshotNote: 'Frozen at audit start' }[key] || key),
    els: { resultMaterials: { set innerHTML(value) { rendered = value; } } },
    escapeHtml: value => String(value),
  });

  render({ snapshot: null, attachments: [{ file_name: 'current-attachment.pdf' }], standard_ids: ['standard-now'] });

  assert.match(rendered, /Actual materials are not recorded for this run\./);
  assert.doesNotMatch(rendered, /current-attachment\.pdf|current-standard\.pdf|Frozen at audit start/);
  assert.doesNotMatch(extractFunction('renderActualMaterials'), /snapshot\.(?:files|standards|attachments)|payload\?\.attachments|standard_ids/);
});

test('attachment upload cannot save a file while setup is loading or failed', async () => {
  for (const condition of [
    { materialLoading: true, materialDrafts: {} },
    { materialLoading: true, materialDrafts: { doc: { attachments: [] } } },
    { materialLoadError: 'unavailable', materialDrafts: { doc: { attachments: [] } } },
  ]) {
    let requests = 0;
    const upload = loadAsyncHelper('uploadReportAttachments', {
      state: { setupDocumentId: 'doc', ...condition },
      api: async () => { requests += 1; },
    });
    await upload([{ name: 'plan.txt' }]);
    assert.equal(requests, 0);
  }
});

test('reaudit skips desensitization workbench when prior confirmation is reusable and falls back on new attachment', async () => {
  const draftReusable = {
    draftId: 'draft-r',
    revision: 2,
    selectedCount: 1,
    invalidSelectionCount: 0,
    invalidAttachmentCount: 0,
    canReuseDesensitization: true,
    confirmedAttachmentIds: ['att-confirmed'],
    attachmentIds: ['att-confirmed'],
    attachments: [{ id: 'att-confirmed', file_name: 'plan.pdf' }],
  };
  const calls = [];
  let switchedTo = '';
  let workbenchOpened = false;
  const state = {
    setupDocumentId: 'doc-confirmed',
    setupQueue: [],
    attachmentUploads: 0,
    auditStarting: false,
    draftPending: false,
    materialLoadError: '',
    materialDrafts: { 'doc-confirmed': draftReusable },
  };
  const elements = { cancelSetup: {}, setupBack: {}, reopenDesensSetup: {}, startConfiguredAudit: {} };
  const run = loadAsyncHelper('startConfiguredAudit', {
    state,
    els: elements,
    materialDraft: () => state.materialDrafts['doc-confirmed'],
    setMaterialError() {},
    auditSelectionPayload: loadHelper('auditSelectionPayload'),
    t: key => key,
    api: async (url, options) => {
      calls.push({ url, body: JSON.parse(options.body) });
      return { status: 'running', reused_confirmation: true, attempt_id: 'att-run-2' };
    },
    showToast() {},
    notifyCore() {},
    loadDocuments: async () => {},
    switchView: view => { switchedTo = view; },
    openMaterialSetup: async () => {},
    renderMaterialSetup() {},
    desensCtrl: { openConfirmWorkbench: async () => { workbenchOpened = true; } },
  });

  await run();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.auto_start_if_confirmed, true);
  assert.equal(switchedTo, 'audit');
  assert.equal(workbenchOpened, false);

  // Adding a brand-new unconfirmed attachment disables auto_start_if_confirmed and enters Step 2 workbench
  state.materialDrafts['doc-confirmed'] = {
    ...draftReusable,
    attachmentIds: ['att-confirmed', 'att-brand-new'],
  };
  const callsNewAtt = [];
  const runNewAtt = loadAsyncHelper('startConfiguredAudit', {
    state,
    els: elements,
    materialDraft: () => state.materialDrafts['doc-confirmed'],
    setMaterialError() {},
    auditSelectionPayload: loadHelper('auditSelectionPayload'),
    t: key => key,
    api: async (url, options) => {
      callsNewAtt.push({ url, body: JSON.parse(options.body) });
      return { status: 'preparing', attempt_id: 'att-prep-3' };
    },
    showToast() {},
    notifyCore() {},
    loadDocuments: async () => {},
    switchView() {},
    openMaterialSetup: async () => {},
    renderMaterialSetup() {},
    desensCtrl: { openConfirmWorkbench: async () => { workbenchOpened = true; } },
  });
  await runNewAtt();
  assert.equal(callsNewAtt.length, 1);
  assert.equal(callsNewAtt[0].body.auto_start_if_confirmed, undefined);
  assert.equal(workbenchOpened, true);
});


