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
  const render = helper('renderLibraryToolbar', { escapeHtml: value => String(value), t: (key, params = {}) => `${key}:${params.count ?? ''}` });
  const readonly = render({ operations: { 'library.manage': false, 'library.tags.manage': false, 'library.access.manage': false } }, 4);
  assert.match(readonly, /4/);
  assert.doesNotMatch(readonly, /data-library-action="(?:upload|delete|tags|assign)"/);
  const manager = render({ operations: { 'library.manage': true, 'library.tags.manage': false, 'library.access.manage': true } }, 4);
  assert.doesNotMatch(manager, /data-library-action="upload"/);
  assert.match(manager, /data-library-action="assign"/);
  assert.doesNotMatch(manager, /data-library-action="tags"/);
});

test('library and material selection views expose only explicit page and filter actions', () => {
  assert.match(html, /id="librarySelectPage"/);
  assert.match(html, /id="libraryClearSelection"/);
  assert.match(html, /id="libraryPageSize"/);
  assert.match(html, /id="materialSelectPage"/);
  assert.match(html, /id="materialClearSelection"/);
  assert.match(html, /id="replaceWithFilter"/);
  assert.doesNotMatch(html, /select[^>]*all[^<]*all/i);
});

test('shared library renders one permission-gated Upload standards entry', () => {
  const render = helper('renderLibraryToolbar', { escapeHtml: value => String(value), t: (key, params = {}) => `${key}:${params.count ?? ''}` });
  const toolbar = render({ operations: { 'library.manage': true } }, 0);
  assert.equal((html.match(/id="standardUploadButton"/g) || []).length, 1);
  assert.doesNotMatch(toolbar, /data-library-action="upload"/);
  assert.match(source, /els\.standardUploadButton\.addEventListener\('click', openStandardUploadDialog\)/);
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

test('desensitized output is exposed as a preview and Word delivery has explicit actions', () => {
  assert.match(source, /preview_desensitized/);
  assert.match(source, /generate_word/);
  assert.match(source, /report_format === 'docx'/);
  assert.doesNotMatch(source, /downloadDesensitizedPdf|data-action="download-desensitized"/);
});

test('completed Word results expose preview and download, historic results expose regeneration', () => {
  const render = helper('resultActions', {
    escapeHtml: value => String(value),
    serverUrl: value => value || '',
    t: key => ({ previewDesensitizedPdf: 'Preview PDF', downloadWord: 'Download Word', generateWord: 'Generate Word' }[key] || key),
  });
  const current = render({ id: 'current', status: 'completed', report_format: 'docx', actions: ['view_result', 'preview_desensitized', 'download_report'], urls: { desensitized: '/inline.pdf', report_download: '/report/download' } });
  assert.match(current, /data-action="preview-desensitized"/);
  assert.match(current, /data-action="download-report"/);
  assert.doesNotMatch(current, /data-action="generate-word"/);
  const historic = render({ id: 'historic', status: 'completed', report_format: 'pdf', actions: ['view_result', 'generate_word'], urls: { report_regenerate: '/report/regenerate' } });
  assert.match(historic, /data-action="generate-word"/);
  assert.doesNotMatch(historic, /data-action="download-report"/);
});

test('management confirmations use the in-app dialog rather than browser prompts', () => {
  assert.match(html, /id="confirmDialog"/);
  assert.match(html, /id="attachmentUploadErrors"/);
  assert.doesNotMatch(source, /window\.(?:confirm|alert|prompt)\(/);
});
