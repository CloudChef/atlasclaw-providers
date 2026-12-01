const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const uiPath = path.join(__dirname, '..', 'ui');
const source = fs.readFileSync(path.join(uiPath, 'app.js'), 'utf8');
const html = fs.readFileSync(path.join(uiPath, 'index.html'), 'utf8');

function helper(name, dependencies = {}) {
  const signature = `function ${name}(`;
  const start = source.indexOf(signature);
  assert.notEqual(start, -1, `${name} should be a standalone helper`);
  const open = source.indexOf('{', start);
  let depth = 0;
  for (let i = open; i < source.length; i += 1) {
    if (source[i] === '{') depth += 1;
    if (source[i] === '}') depth -= 1;
    if (depth === 0) return new Function(...Object.keys(dependencies), `return (${source.slice(start, i + 1)});`)(...Object.values(dependencies));
  }
  assert.fail(`${name} should have a complete body`);
}

function asyncHelper(name, dependencies = {}) {
  const signature = `async function ${name}(`;
  const start = source.indexOf(signature);
  assert.notEqual(start, -1, `${name} should be an async helper`);
  const open = source.indexOf('{', start);
  let depth = 0;
  for (let i = open; i < source.length; i += 1) {
    if (source[i] === '{') depth += 1;
    if (source[i] === '}') depth -= 1;
    if (depth === 0) return new Function(...Object.keys(dependencies), `return (${source.slice(start, i + 1)});`)(...Object.values(dependencies));
  }
  assert.fail(`${name} should have a complete body`);
}

test('report loader requests only the active page and keeps server totals', async () => {
  const calls = [];
  const load = asyncHelper('fetchDocumentPage', { state: { query: '', filter: '' }, api: async query => {
    calls.push(query);
    return { items: [{ id: 'doc-21' }], total: 237, page: 2, page_size: 20 };
  } });
  const result = await load(2, 20);
  assert.equal(calls.length, 1);
  assert.equal(calls[0], '/documents?page=2&page_size=20');
  assert.deepEqual(result, { items: [{ id: 'doc-21' }], total: 237, page: 2, page_size: 20 });
});

test('shared library query serializes search, any-tag filters, and untagged as exclusive modes', () => {
  const query = helper('libraryQuery');
  assert.equal(query({ page: 3, pageSize: 50, q: ' salt ', tagIds: ['t1', 't2'], untagged: false }),
    '?page=3&page_size=50&q=salt&tag_ids=t1&tag_ids=t2');
  assert.equal(query({ page: 1, pageSize: 20, q: '', tagIds: ['t1'], untagged: true }),
    '?page=1&page_size=20&untagged=true');
});

test('empty tag selectors show a disabled localized option without selecting a tag ID', () => {
  const render = helper('renderTagOptions', { state: { tags: [] }, escapeHtml: String, t: () => 'No tags yet' });
  const html = render(['stale-id']);
  assert.match(html, /<option value="" disabled>No tags yet<\/option>/);
  assert.doesNotMatch(html, /selected/);
});

test('page selection updates explicit IDs without losing selections from other pages', () => {
  const update = helper('updateExplicitSelection');
  assert.deepEqual(update(['a', 'b', 'c'], ['b', 'd'], true), ['a', 'b', 'c', 'd']);
  assert.deepEqual(update(['a', 'b', 'c', 'd'], ['b', 'd'], false), ['a', 'c']);
  assert.deepEqual(update([], ['visible'], false), []);
});

test('zero selected count from the server clears a stale nonzero client count', () => {
  const selectedCount = helper('draftSelectedCount');
  assert.equal(selectedCount({ selected_count: 0 }, 14), 0);
});

test('clearing invalid revoked selections updates the draft blocker count from server state', () => {
  const update = helper('updateDraftCounts', { draftSelectedCount: (payload, fallback) => Number(payload.selected_count ?? fallback) });
  const draft = { selectedCount: 12, invalidSelectionCount: 3 };
  update(draft, { selected_count: 0, invalid_selection_count: 0 });
  assert.equal(draft.selectedCount, 0);
  assert.equal(draft.invalidSelectionCount, 0);
});

test('late page responses are rejected when page or report context changes', () => {
  const current = helper('isCurrentPageRequest');
  assert.equal(current(5, 5, 'doc-a', 'doc-a'), true);
  assert.equal(current(4, 5, 'doc-a', 'doc-a'), false);
  assert.equal(current(5, 5, 'doc-a', 'doc-b'), false);
});

test('mixed batch responses retain only failed explicit IDs for retry', () => {
  const failed = helper('failedBatchIds');
  assert.deepEqual(failed({ items: [
    { id: 'one', success: true },
    { id: 'two', success: false, error_code: 'document_running' },
    { id: 'three', success: false, error_code: 'forbidden' },
  ] }), ['two', 'three']);
});

test('unsupported multi-upload files remain visible as named failures and never reach the API', async () => {
  const outcomes = [];
  let requests = 0;
  const upload = asyncHelper('uploadStandardFiles', {
    state: { retryingStandardUploads: false },
    partitionUploadFiles: files => ({ accepted: [], rejected: files }),
    t: key => key,
    els: {},
    renderUploadResults: results => outcomes.push(...results),
    loadStandards: async () => {},
    api: async () => { requests += 1; throw new Error('must not upload rejected file'); },
  });
  await upload([{ name: 'payload.exe' }]);
  assert.equal(requests, 0);
  assert.deepEqual(outcomes, [{ file: 'payload.exe', success: false, error: 'unsupportedStandard' }]);

  const uploadState = { pendingFiles: [], uploadValidationFailures: [] };
  let visibleList = '';
  const addFiles = helper('addFiles', {
    state: uploadState,
    partitionUploadFiles: files => ({ accepted: files.filter(file => file.name.endsWith('.pdf')), rejected: files.filter(file => file.name.endsWith('.exe')) }),
    t: key => key,
    renderUploadList: () => { visibleList = [...uploadState.pendingFiles.map(file => file.name), ...uploadState.uploadValidationFailures.map(item => `${item.file.name}: ${item.error}`)].join('|'); },
  });
  addFiles([{ name: 'report.pdf' }, { name: 'payload.exe' }]);
  assert.deepEqual(uploadState.pendingFiles.map(file => file.name), ['report.pdf']);
  assert.equal(visibleList, 'report.pdf|payload.exe: unsupported');
});

test('report upload processes success, failure, success, failure without requeueing successes', async () => {
  const files = [{ name: 'first.pdf' }, { name: 'retry.pdf' }, { name: 'middle.pdf' }, { name: 'retry-2.pdf' }];
  const requests = [];
  let initialSetup = null;
  const uploadState = { pendingFiles: files, reportUploading: false, uploadQueueIds: [], uploadQueueDocs: [], reportUploadResults: [], uploadValidationFailures: [], uploadedDocuments: Object.create(null), items: [], setupQueue: [] };
  class FakeFormData { append(key, value) { this[key] = value; } }
  const upload = asyncHelper('uploadPending', {
    state: uploadState,
    els: { cancelUpload: {}, confirmUpload: {}, uploadModal: {} },
    t: (key, values = {}) => `${key}:${values.name || ''}`,
    showToast() {},
    FormData: FakeFormData,
    showToast() {},
    api: async (_url, options) => {
      const file = options.body.file;
      requests.push(file.name);
      if (file.name === 'retry.pdf' || file.name === 'retry-2.pdf') throw new Error('temporary failure');
      return { id: `id-${file.name}`, file_name: file.name };
    },
    loadDocuments: async () => {},
    renderReportUploadResults() {},
    openMaterialSetup: async (id, queue) => { initialSetup = { id, queue: [...queue] }; },
  });
  await upload();
  assert.deepEqual(requests, ['first.pdf', 'retry.pdf', 'middle.pdf', 'retry-2.pdf']);
  assert.deepEqual(uploadState.pendingFiles.map(file => file.name), ['retry.pdf', 'retry-2.pdf']);
  assert.deepEqual(uploadState.reportUploadResults.map(item => [item.file.name, item.success]), [
    ['first.pdf', true], ['retry.pdf', false], ['middle.pdf', true], ['retry-2.pdf', false],
  ]);
  assert.deepEqual(initialSetup, { id: 'id-first.pdf', queue: ['id-middle.pdf'] });
});

test('per-file retry index skips successes and keeps other failures queued', async () => {
  const files = [{ name: 'ok.pdf' }, { name: 'failed-a.pdf' }, { name: 'failed-b.pdf' }];
  const state = { retryingReportUpload: false, reportUploadResults: [
    { file: files[0], success: true },
    { file: files[1], success: false, error: 'one' },
    { file: files[2], success: false, error: 'two' },
  ], pendingFiles: [] };
  let called = false;
  const retry = asyncHelper('retryReportUpload', { state, closeManagementDialog() {}, uploadPending() { called = true; } });
  await retry(1);
  assert.equal(state.pendingFiles[0], files[2]);
  assert.equal(state.retryingReportUpload, true);
  assert.equal(state.reportUploadResults[1].error, 'one');
  assert.equal(called, true);
});

test('retrying a report during setup appends it to the queue without replacing the current draft', async () => {
  const retryFile = { name: 'retry.pdf' };
  const state = {
    setupDocumentId: 'current-id', setupQueue: ['queued-id'], retryingReportUpload: false, pendingFiles: [],
    reportUploadResults: [{ file: retryFile, success: false, error: 'temporary' }],
    uploadedDocuments: Object.create(null),
  };
  class FakeFormData { append(key, value) { this[key] = value; } }
  const retry = asyncHelper('retryReportUpload', {
    state, FormData: FakeFormData, t: (key, values = {}) => `${key}:${values.name || ''}`,
    showToast() {}, closeManagementDialog() {},
    api: async (_url, options) => ({ id: 'retried-id', file_name: options.body.file.name }),
    loadDocuments: async () => {}, renderReportUploadResults() {},
  });
  await retry(0);
  assert.equal(state.setupDocumentId, 'current-id');
  assert.deepEqual(state.setupQueue, ['queued-id', 'retried-id']);
  assert.equal(state.uploadedDocuments['retried-id'].file_name, 'retry.pdf');
  assert.equal(state.reportUploadResults[0].success, true);
});

test('material draft carries all attachment IDs even when attachments span pages', () => {
  const create = helper('createMaterialDraft');
  const attachmentIds = Array.from({ length: 47 }, (_, index) => `attachment-${index + 1}`);
  const draft = create({ draft_id: 'draft-1', revision: 2, selected_count: 0, attachment_count: 47, attachment_ids: attachmentIds });
  draft.attachments = attachmentIds.slice(0, 20).map(id => ({ id }));
  assert.deepEqual(draft.attachmentIds, attachmentIds);
  assert.equal(draft.attachments.length, 20);
});

test('permissions determine whether library mutations are rendered', () => {
  const render = helper('renderLibraryToolbar', { state: { libraryBusy: false }, escapeHtml: value => String(value), t: key => ({ authorize: '授权', updateTags: '更新', delete: '删除' }[key] || key) });
  const readonly = render({ operations: { 'library.manage': false, 'library.tags.manage': false, 'library.access.manage': false } }, 4);
  assert.equal(readonly, '');
  assert.doesNotMatch(readonly, /data-library-action="(?:upload|delete|tags|assign)"/);
  const manager = render({ operations: { 'library.manage': true, 'library.tags.manage': false, 'library.access.manage': true } }, 4);
  assert.match(manager, /data-library-action="upload"/);
  assert.match(manager, /data-library-action="delete"[^>]*>删除</);
  assert.match(manager, /data-library-action="assign"[^>]*>授权</);
  assert.match(manager, /data-library-action="update-tags"[^>]*>更新</);
  assert.match(manager, /data-library-action="assign"/);
  assert.doesNotMatch(manager, /data-library-action="tags"/);
});

test('shared library rows show linked names and at most three non-editable tag chips', () => {
  const render = helper('renderStandardRow', {
    state: { operations: { 'library.manage': true, 'library.tags.manage': true, 'library.access.manage': true }, accessRoles: [{ id: 'r1', name: '审核员' }], selectedStandards: new Set(), editingStandardTags: '', tags: [] },
    escapeHtml: value => String(value),
    t: key => ({ removeTag: '移除标签', addTag: '添加标签', untagged: '未设置标签', allRoles: '所有角色', unassigned: '未授权', rolesUnavailable: '授权角色暂不可用', moreTags: '更多标签' }[key] || key),
    formatTime: () => '2026-01-01', standardStatusLabel: () => '可用', standardBadge: () => 'completed',
    apiBase: () => '/api',
    roleLabels: () => '审核员',
  });
  const row = render({ id: 'doc1', file_name: '标准.pdf', tags: [{ id: 't1', name: '防火' }, { id: 't2', name: '低温' }, { id: 't3', name: '拉伸' }, { id: 't4', name: '冲击' }], role_ids: ['r1'], uploaded_by: '甲', status: 'active' });
  assert.match(row, /data-standard-action="download"/);
  assert.match(row, /href=/);
  assert.equal((row.match(/class="tag-chip"/g) || []).length, 3);
  assert.match(row, /冲击/);
  assert.match(row, /审核员/);
  assert.doesNotMatch(row, /data-tag-remove|data-tag-edit|data-tag-save|file-badge|actions-cell|data-standard-action="recompile"/);
});

test('readonly shared library hides row selection and tag controls', () => {
  const render = helper('renderStandardRow', {
    state: { operations: { 'library.manage': false, 'library.tags.manage': false, 'library.access.manage': false }, accessRoles: [], selectedStandards: new Set(), editingStandardTags: '', tags: [] },
    escapeHtml: value => String(value), t: key => ({ untagged: '未设置标签' }[key] || key),
    formatTime: () => '2026-01-01', standardStatusLabel: () => '可用', standardBadge: () => 'completed',
    apiBase: () => '/api',
  });
  const row = render({ id: 'doc1', file_name: '标准.pdf', tags: [], uploaded_by: '甲', status: 'active' });
  assert.doesNotMatch(row, /type="checkbox"|data-tag-edit|data-tag-remove|data-standard-action="delete"/);
  assert.match(row, /标准\.pdf/);
  assert.match(row, /未设置标签/);
});

test('role access save replaces all selected documents with explicit role IDs', async () => {
  const calls = [];
  const save = asyncHelper('replaceStandardAccess', {
    state: { selectedStandards: new Set(['doc1', 'doc2']), libraryBusy: false },
    api: async (url, options) => { calls.push({ url, body: JSON.parse(options.body) }); return { items: [], succeeded: 2, failed: 0 }; },
    showBatchResult() {}, loadStandards: async () => {}, renderStandards() {}, closeManagementDialog() {}, showToast() {}, t: key => key,
  });
  await save(['role-a', 'role-b']);
  assert.deepEqual(calls, [{ url: '/standards/batch-access', body: { ids: ['doc1', 'doc2'], role_ids: ['role-a', 'role-b'] } }]);
});

test('cross-page role prefill unions cached grants and reports any missing selection metadata', () => {
  const prefill = helper('selectedRolePrefill');
  assert.deepEqual(prefill(['doc1', 'doc2'], { doc1: ['r1'], doc2: ['r2', 'r1'] }), { roleIds: ['r1', 'r2'], missing: false });
  assert.deepEqual(prefill(['doc1', 'off-page'], { doc1: ['r1'] }), { roleIds: ['r1'], missing: true });
});

test('cross-page tag prefill unions cached names and reports missing metadata', () => {
  const prefill = helper('selectedTagPrefill');
  assert.deepEqual(prefill(['doc1', 'doc2'], { doc1: ['防火'], doc2: ['低温', '防火'] }), { tagNames: ['防火', '低温'], missing: false });
  assert.deepEqual(prefill(['doc1', 'off-page'], { doc1: ['防火'] }), { tagNames: ['防火'], missing: true });
});

test('bulk tag update parses English and Chinese commas and line breaks', () => {
  const parse = helper('parseTagNames');
  assert.deepEqual(parse('防火, 低温，拉伸\n冲击'), ['防火', '低温', '拉伸', '冲击']);
  assert.deepEqual(parse(' , ， \n '), []);
});

test('bulk tag replacement posts captured IDs and tag names, including an empty list to clear', async () => {
  const calls = [];
  const update = asyncHelper('replaceStandardTags', {
    state: { libraryBusy: false, standardTagNameAssignments: Object.create(null), managementDialogVersion: 1 },
    els: { managementSave: { disabled: false } },
    api: async (url, options) => { calls.push({ url, body: JSON.parse(options.body) }); return { items: [{ id: 'doc1', success: true }, { id: 'doc2', success: true }] }; },
    showBatchResult() {}, loadStandards: async () => {}, renderStandards() {}, showToast() {}, closeManagementDialog() {}, t: key => key,
  });
  const capturedIds = ['doc1', 'doc2'];
  await update(capturedIds, ['防火', '低温'], 1);
  await update(capturedIds, [], 1);
  assert.deepEqual(calls, [
    { url: '/standards/batch-tags', body: { ids: capturedIds, tag_names: ['防火', '低温'] } },
    { url: '/standards/batch-tags', body: { ids: capturedIds, tag_names: [] } },
  ]);
});

test('role dialog offers current roles as a named choice without exposing technical scope', () => {
  const body = helper('roleAssignmentBody', {
    state: { accessRoles: [{ id: 'r1', name: '审核员', scope: 'workspace' }, { id: 'r2', name: '管理员' }], selectedStandards: new Set(['doc1', 'doc2']) },
    escapeHtml: value => String(value), t: key => ({ currentRolesNote: '仅当前角色', allRoles: '所有角色', unifyRolesNote: '统一角色' }[key] || key),
  });
  const markup = body(['r1', 'r2']);
  assert.match(markup, /id="assignmentAllRoles" checked/);
  assert.match(markup, /审核员/);
  assert.match(markup, /管理员/);
  assert.match(markup, /统一角色/);
  assert.doesNotMatch(markup, /workspace/);
});

test('assigned role IDs missing from the live role catalog are not mislabeled as unassigned', () => {
  const render = helper('roleLabels', {
    state: { accessRoles: [] }, escapeHtml: value => String(value),
    t: key => ({ unassigned: '未授权', rolesUnavailable: '授权角色暂不可用' }[key] || key),
  });
  assert.match(render({ role_ids: ['removed-role'] }), /授权角色暂不可用/);
  assert.match(render({ role_ids: [] }), /未授权/);
});

test('library and material selection views expose only explicit page and filter actions', () => {
  assert.match(html, /id="librarySelectPage"/);
  assert.match(html, /id="libraryPageSize"/);
  assert.match(html, /id="materialSelectPage"/);
  assert.match(html, /id="materialClearSelection"/);
  assert.match(html, /id="materialPager"/);
  assert.doesNotMatch(html, /id="replaceWithFilter"/);
  assert.doesNotMatch(html, /select[^>]*all[^<]*all/i);
});

test('shared library has compact tag filter and business columns without legacy controls', () => {
  assert.match(html, /id="libraryTagFilterButton"/);
  assert.match(html, /id="libraryTagFilterMenu"/);
  assert.match(html, /id="thStandardRoles"/);
  assert.match(html, /id="thStandardTags"/);
  assert.match(source, /data-library-action="update-tags"/);
  assert.match(source, /id="libraryTagNames"/);
  assert.doesNotMatch(source, /data-tag-remove|data-tag-edit|data-tag-save|data-tag-create-inline/);
  assert.match(html, /id="managementDialog"/);
  const libraryHtml = html.slice(html.indexOf('<section id="standardsView"'), html.indexOf('</section>', html.indexOf('<footer class="page-footer">', html.indexOf('<section id="standardsView"'))));
  assert.doesNotMatch(libraryHtml, /id="libraryBulkToolbar"|id="libraryClearSelection"|id="thStandardActions"|id="replaceWithFilter"/);
  assert.doesNotMatch(html, /id="libraryTagFilterMenu"[^>]*multiple/);
});

test('shared library renders one permission-gated Upload standards entry', () => {
  const render = helper('renderLibraryToolbar', { state: { libraryBusy: false }, escapeHtml: value => String(value), t: key => key });
  const toolbar = render({ operations: { 'library.manage': true } }, 0);
  assert.equal((toolbar.match(/data-library-action="upload"/g) || []).length, 1);
  assert.match(source, /action === 'upload'\) openStandardUploadDialog/);
});

test('standard upload carries selected tags and roles on each file and a failed-file retry', async () => {
  const firstFile = { name: 'first.pdf' };
  const failedFile = { name: 'retry.pdf' };
  const requests = [];
  const attempts = new Map();
  const state = { standardUploadTagIds: ['tag-a', 'tag-b'], standardUploadRoleIds: ['role-a'], retryingStandardUploads: false };
  class FakeFormData {
    constructor() { this.fields = {}; }
    append(key, value) { this.fields[key] = value; }
  }
  const upload = asyncHelper('uploadStandardFiles', {
    state,
    partitionUploadFiles: files => ({ accepted: files, rejected: [] }),
    t: key => key,
    FormData: FakeFormData,
    showToast() {},
    api: async (_url, options) => {
      const file = options.body.fields.file;
      requests.push({ file: file.name, tags: options.body.fields.tag_ids, roles: options.body.fields.role_ids });
      attempts.set(file.name, (attempts.get(file.name) || 0) + 1);
      if (file === failedFile && attempts.get(file.name) === 1) throw new Error('temporary');
      return {};
    },
    renderUploadResults() {},
    loadStandards: async () => {},
  });

  await upload([firstFile, failedFile]);
  assert.deepEqual(state.lastStandardUploadFailures, [failedFile]);
  state.retryingStandardUploads = true;
  await upload(state.lastStandardUploadFailures);

  assert.deepEqual(requests, [
    { file: 'first.pdf', tags: '["tag-a","tag-b"]', roles: '["role-a"]' },
    { file: 'retry.pdf', tags: '["tag-a","tag-b"]', roles: '["role-a"]' },
    { file: 'retry.pdf', tags: '["tag-a","tag-b"]', roles: '["role-a"]' },
  ]);
  assert.deepEqual(state.standardUploadTagIds, ['tag-a', 'tag-b']);
  assert.deepEqual(state.standardUploadRoleIds, ['role-a']);
});

test('completed results expose only inline previews and obsolete Word controls are gone', () => {
  assert.match(source, /preview_desensitized/);
  assert.doesNotMatch(source, /function (?:generateWord|downloadReport)\(/);
  assert.doesNotMatch(source, /data-action="(?:generate-word|download-report|download-desensitized)"/);
  assert.doesNotMatch(html, /id="(?:generateWord|downloadAudit)"/);
  assert.match(source, /function downloadDocumentArtifact\(/);
  assert.match(source, /function openInlineReport\(/);
});

test('completed results expose desensitized and report previews without download actions', () => {
  const render = helper('resultActions', {
    escapeHtml: value => String(value),
    serverUrl: value => value || '',
    reportPreviewUrl: document => document?.urls?.report_preview || '',
    t: key => ({ previewDesensitizedPdf: '脱敏文档', auditFindingsReport: '审核问题报告' }[key] || key),
  });
  const current = render({ id: 'current', status: 'completed', actions: ['view_result', 'preview_desensitized', 'download_report'], urls: { desensitized: '/inline.pdf', report_preview: '/report/preview', report_download: '/report/download' } });
  assert.match(current, /data-action="preview-desensitized"/);
  assert.match(current, /data-action="preview-report"/);
  assert.match(current, /脱敏文档[\s\S]*审核问题报告/);
  assert.doesNotMatch(current, /data-action="(?:download-report|generate-word)"/);
});

test('artifact handler only opens the inline desensitized preview', () => {
  const opened = [];
  const messages = [];
  const downloadArtifact = helper('downloadDocumentArtifact', {
    state: { items: [{ id: 'doc-1', actions: ['preview_desensitized', 'download_report'],
      urls: { desensitized: '/inline.pdf', report_download: '/report.docx' } }] },
    serverUrl: value => value,
    showToast: (message, kind) => messages.push([message, kind]),
    t: key => key,
    window: { open: (...args) => opened.push(args) },
  });
  downloadArtifact('doc-1', 'desensitized');
  downloadArtifact('doc-1', 'report');
  assert.deepEqual(opened, [['/inline.pdf', '_blank', 'noopener']]);
  assert.deepEqual(messages, [['previewUnavailable', 'error']]);
});

test('report preview handler uses reportPreviewUrl and view_result authorization', () => {
  const opened = [];
  const messages = [];
  const openReport = helper('openInlineReport', {
    state: { items: [{ id: 'doc-1', actions: ['view_result'], urls: { report_preview: '/inline.html' } }] },
    reportPreviewUrl: document => document?.urls?.report_preview || '',
    showToast: (message, kind) => messages.push([message, kind]),
    t: key => key,
    window: { open: (...args) => opened.push(args) },
  });
  openReport('doc-1');
  assert.deepEqual(opened, [['/inline.html', '_blank', 'noopener']]);
  assert.deepEqual(messages, []);
});

test('management confirmations use the in-app dialog rather than browser prompts', () => {
  assert.match(html, /id="confirmDialog"/);
  assert.match(html, /id="attachmentUploadErrors"/);
  assert.doesNotMatch(source, /window\.(?:confirm|alert|prompt)\(/);
});
