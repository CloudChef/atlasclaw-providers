const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const { pathToFileURL } = require('node:url');

const uiPath = path.join(__dirname, '..', 'ui');
const appSource = fs.readFileSync(path.join(uiPath, 'app.js'), 'utf8');
const adminSource = fs.readFileSync(path.join(uiPath, 'admin-audit.js'), 'utf8');
const html = fs.readFileSync(path.join(uiPath, 'index.html'), 'utf8');
const css = fs.readFileSync(path.join(uiPath, 'style.css'), 'utf8');

function extractFunction(name, dependencies = {}) {
  const signature = `function ${name}(`;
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

test('adminAuditTab is hidden by default and every els.* reference in admin-audit.js is wired', () => {
  assert.match(html, /<button[^>]*id="adminAuditTab"[^>]*data-view="admin-audit"[^>]*hidden[^>]*>系统审计<\/button>/);
  assert.match(html, /<section id="adminAuditView"[^>]*hidden>/);
  assert.match(html, /<div class="modal" id="adminAuditDetailModal" hidden>/);
  assert.match(css, /\.admin-kpi-grid\b/);
  assert.match(css, /\.admin-cat-authorization\b/);

  const referenced = new Set([...adminSource.matchAll(/\bels\.([A-Za-z0-9_]+)/g)].map(m => m[1]));
  assert.ok(referenced.size >= 20, 'expected admin-audit.js to bind all admin audit DOM elements');
  for (const prop of referenced) {
    assert.match(appSource, new RegExp(`\\b${prop}:\\s*document\\.`), `els.${prop} used in admin-audit.js is not wired in app.js`);
    assert.match(html, new RegExp(`id="${prop}"`), `#${prop} is missing in ui/index.html`);
  }
});

test('syncAdminAuditTabVisibility shows 系统审计 only for admin or audit.trail.view permission', () => {
  const state = { view: 'audit', isAdmin: false, operations: {} };
  const adminAuditTab = { hidden: true };
  let switchedTo = '';
  const syncAdminAuditTabVisibility = extractFunction('syncAdminAuditTabVisibility', {
    state,
    els: { adminAuditTab },
    switchView: view => { switchedTo = view; state.view = view; },
  });

  // Ordinary user: stays hidden
  syncAdminAuditTabVisibility({ is_admin: false, operations: { 'audit.trail.view': false } });
  assert.equal(adminAuditTab.hidden, true);

  // Explicit audit.trail.view permission: visible
  syncAdminAuditTabVisibility({ is_admin: false, operations: { 'audit.trail.view': true } });
  assert.equal(adminAuditTab.hidden, false);

  // Admin: visible
  syncAdminAuditTabVisibility({ is_admin: true, operations: {} });
  assert.equal(adminAuditTab.hidden, false);

  // Permission revoked while viewing admin-audit: falls back to audit view
  state.view = 'admin-audit';
  syncAdminAuditTabVisibility({ is_admin: false, operations: { 'audit.trail.view': false } });
  assert.equal(adminAuditTab.hidden, true);
  assert.equal(switchedTo, 'audit');
});

test('switchView toggles adminAuditView and triggers loadAdminAudit', () => {
  const state = { view: 'audit' };
  const auditView = { hidden: false };
  const standardsView = { hidden: true };
  const adminAuditView = { hidden: true };
  const setupView = { hidden: true };
  const uploadButton = { hidden: false };
  const page = { classList: { remove() {}, toggle() {} } };
  const tabs = [
    { dataset: { view: 'audit' }, classList: { toggle() {} }, setAttribute() {} },
    { dataset: { view: 'standards' }, classList: { toggle() {} }, setAttribute() {} },
    { dataset: { view: 'admin-audit' }, classList: { toggle() {} }, setAttribute() {} },
  ];
  let loadedCount = 0;
  const switchView = extractFunction('switchView', {
    state,
    els: { auditView, standardsView, adminAuditView, setupView, uploadButton, page, viewTabs: tabs },
    loadStandards() {},
    adminAuditCtrl: { loadAdminAudit() { loadedCount += 1; } },
  });

  switchView('admin-audit');
  assert.equal(auditView.hidden, true);
  assert.equal(standardsView.hidden, true);
  assert.equal(adminAuditView.hidden, false);
  assert.equal(uploadButton.hidden, true);
  assert.equal(loadedCount, 1);

  switchView('audit');
  assert.equal(adminAuditView.hidden, true);
  assert.equal(auditView.hidden, false);
  assert.equal(uploadButton.hidden, false);
});

test('admin-audit badge and time format helpers classify desensitization, audit, and categories', async () => {
  const mod = await import(pathToFileURL(path.join(uiPath, 'admin-audit.js')).href);
  assert.equal(mod.desensStatusBadge({ desensitization_status: 'confirmed' }).text, '已脱敏');
  assert.equal(mod.desensStatusBadge({ desensitization_status: 'awaiting_confirmation' }).text, '待确认脱敏');
  assert.equal(mod.desensStatusBadge({ desensitization_status: 'none' }).text, '未脱敏');

  assert.equal(mod.auditStatusBadge({ audit_status: 'completed', verdict: '通过', findings_total: 0 }).text, '审核通过');
  assert.match(mod.auditStatusBadge({ audit_status: 'completed', verdict: '不通过', findings_total: 7 }).text, /7/);
  assert.equal(mod.categoryBadgeClass('authorization'), 'admin-cat-authorization');
  assert.equal(mod.categoryBadgeClass('deletion'), 'admin-cat-deletion');
  assert.match(mod.formatTimeWithSeconds('2026-12-16T03:30:45Z'), /2026年12月16日/);
});

test('createAdminAuditController renders loading state immediately and deduplicates in-flight overview across subview switches', async () => {
  const mod = await import(pathToFileURL(path.join(uiPath, 'admin-audit.js')).href);
  const calls = [];
  let resolveOverview;
  let resolveDocs;
  let resolveEvents;

  const docTable = { hidden: true };
  const eventTable = { hidden: true };
  const subBtns = [
    { dataset: { adminSubview: 'documents' }, classList: { toggle() {} }, setAttribute() {} },
    { dataset: { adminSubview: 'events' }, classList: { toggle() {} }, setAttribute() {} },
  ];
  let clickHandler = null;
  const els = {
    adminAuditView: {
      querySelectorAll: sel => (sel === '[data-admin-subview]' ? subBtns : []),
      addEventListener: (ev, fn) => { if (ev === 'click') clickHandler = fn; },
    },
    adminAuditKpis: { innerHTML: '' },
    adminAuditCount: { textContent: '共 0 条记录' },
    adminAuditPageLabel: { textContent: '' },
    adminAuditPrev: { disabled: false, addEventListener() {} },
    adminAuditNext: { disabled: false, addEventListener() {} },
    adminAuditPageSize: { value: '20', addEventListener() {} },
    adminDocTableWrap: { hidden: false, querySelector: () => docTable },
    adminDocRows: { innerHTML: '' },
    adminDocEmpty: { hidden: true },
    adminEventTableWrap: { hidden: true, querySelector: () => eventTable },
    adminEventRows: { innerHTML: '' },
    adminEventEmpty: { hidden: true },
    adminAuditDetailModal: { hidden: true },
    adminAuditDetailTitle: { textContent: '' },
    adminAuditDetailSubtitle: { textContent: '' },
    adminAuditDetailBody: { innerHTML: '' },
  };
  let detailClickHandler = null;
  els.adminAuditView = {
    querySelectorAll: () => [],
    addEventListener: (ev, fn) => { if (ev === 'click') detailClickHandler = fn; },
  };

  const api = url => {
    calls.push(url);
    if (url === '/admin/audit/overview') {
      return new Promise(r => { resolveOverview = r; });
    }
    if (url.startsWith('/admin/audit/documents')) {
      return new Promise(r => { resolveDocs = r; });
    }
    if (url.startsWith('/admin/audit/events')) {
      return new Promise(r => { resolveEvents = r; });
    }
    return Promise.resolve({});
  };

  const ctrl = mod.createAdminAuditController({
    api,
    apiBase: () => '/api/providers/audit-report/default',
    escapeHtml: s => String(s ?? ''),
    formatTime: s => String(s ?? ''),
    formatDurationHuman: s => `${s}s`,
    showToast() {},
    fileBadge: () => '',
    els,
  });
  ctrl.bindAdminAuditEvents();

  // Start initial load -> loading skeleton & count appear immediately (never blank / '共 0 条记录')
  const p1 = ctrl.loadAdminAudit({ refreshOverview: true });
  assert.match(els.adminAuditKpis.innerHTML, /加载中/);
  assert.equal(els.adminAuditCount.textContent, '正在加载系统审计数据…');
  assert.match(els.adminDocRows.innerHTML, /正在加载文档脱敏与审核台账/);

  // User switches to 'events' subview BEFORE overview finishes -> overview is NOT re-fetched!
  clickHandler({
    target: {
      closest: sel => (sel === '[data-admin-subview]' ? { dataset: { adminSubview: 'events' } } : null),
    },
  });
  assert.equal(calls.filter(u => u === '/admin/audit/overview').length, 1);
  assert.match(els.adminEventRows.innerHTML, /正在加载全量操作审计日志/);

  resolveOverview({
    summary: { total_documents: 22, active_documents: 21, deleted_documents: 1, total_events: 84, today_events: 12, sensitive_ops_count: 2 },
    actors: ['admin'],
  });
  resolveEvents({
    items: [{ event_id: 'e1', timestamp: '2026-12-17T04:00:00Z', actor_name: 'admin', category: 'audit', category_label: 'AI 审核', action: 'audit.completed', action_label: '文档审核完成', target_name: '测试报告.pdf', summary: '审核完成' }],
    total: 84,
    page: 1,
  });
  resolveDocs({ items: [], total: 22, page: 1 });
  await p1;
  await new Promise(r => setTimeout(r, 10));

  assert.match(els.adminAuditKpis.innerHTML, /84/);
  assert.equal(els.adminAuditCount.textContent, '共 84 条操作审计日志');
  assert.match(els.adminEventRows.innerHTML, /测试报告\.pdf/);
});

test('admin audit controller applies serverUrl base_path prefix to all document and preview links', async () => {
  const mod = await import('../ui/admin-audit.js');
  const els = {
    adminAuditKpis: { innerHTML: '' },
    adminTabDocuments: { classList: { toggle() {} }, addEventListener() {} },
    adminTabEvents: { classList: { toggle() {} }, addEventListener() {} },
    adminAuditRefresh: { addEventListener() {} },
    adminAuditSearch: { value: '', addEventListener() {} },
    adminFilterActor: { value: '', innerHTML: '<option value="">全部操作人</option>', addEventListener() {} },
    adminFilterDesens: { value: '', hidden: false, addEventListener() {} },
    adminFilterAuditStatus: { value: '', hidden: false, addEventListener() {} },
    adminFilterLifecycle: { value: '', hidden: false, addEventListener() {} },
    adminFilterCategory: { value: '', hidden: true, addEventListener() {} },
    adminAuditClearFilters: { addEventListener() {} },
    adminAuditCount: { textContent: '' },
    adminAuditPageLabel: { textContent: '' },
    adminAuditPrev: { disabled: false, addEventListener() {} },
    adminAuditNext: { disabled: false, addEventListener() {} },
    adminAuditPageSize: { value: '20', addEventListener() {} },
    adminDocTableWrap: { hidden: false, querySelector: () => ({ classList: { toggle() {} } }) },
    adminDocRows: { innerHTML: '' },
    adminDocEmpty: { hidden: true },
    adminEventTableWrap: { hidden: true, querySelector: () => ({ classList: { toggle() {} } }) },
    adminEventRows: { innerHTML: '' },
    adminEventEmpty: { hidden: true },
    adminAuditDetailModal: { hidden: true },
    adminAuditDetailTitle: { textContent: '' },
    adminAuditDetailSubtitle: { textContent: '' },
    adminAuditDetailBody: { innerHTML: '' },
  };
  let detailClickHandler = null;
  els.adminAuditView = {
    querySelectorAll: () => [],
    addEventListener: (ev, fn) => { if (ev === 'click') detailClickHandler = fn; },
  };
  const api = url => {
    if (url === '/admin/audit/overview') {
      return Promise.resolve({ summary: { total_documents: 1, active_documents: 1, deleted_documents: 0, total_events: 1, today_events: 1, sensitive_ops_count: 0 }, actors: ['admin'] });
    }
    if (url.startsWith('/admin/audit/documents')) {
      return Promise.resolve({
        total: 1,
        page: 1,
        items: [{
          document_id: 'd1',
          file_name: '反代子路径报告.pdf',
          extension: '.pdf',
          has_desensitized_pdf: true,
          desensitization_status: 'confirmed',
          audit_status: 'completed',
          verdict: '通过',
          findings_total: 0,
          urls: {
            desensitized_pdf: '/api/providers/audit-report/default/admin/audit/documents/d1/items/report:d1/download',
            desensitized_zip: '/api/providers/audit-report/default/admin/audit/documents/d1/download-zip',
            report_html: '/api/providers/audit-report/default/admin/audit/documents/d1/report?preview=html',
            report_docx: '/api/providers/audit-report/default/admin/audit/documents/d1/report/download',
          },
        }],
      });
    }
    if (url === '/admin/audit/documents/d1') {
      return Promise.resolve({
        document: {
          document_id: 'd1',
          file_name: '反代子路径报告.pdf',
          audit_status: 'completed',
          verdict: '通过',
          findings_total: 0,
          model_calls_total: 38,
          model_calls_text: 34,
          model_calls_visual: 4,
          urls: {
            report_html: '/api/providers/audit-report/default/admin/audit/documents/d1/report?preview=html',
            report_docx: '/api/providers/audit-report/default/admin/audit/documents/d1/report/download',
          },
        },
        desensitized_items: [],
        events: [],
      });
    }
    return Promise.resolve({ items: [], total: 0, page: 1 });
  };
  const ctrl = mod.createAdminAuditController({
    api,
    apiBase: () => '/subpath/api/providers/audit-report/default',
    serverUrl: u => (u && u.startsWith('/api/providers/') ? `/subpath${u}` : u),
    escapeHtml: s => String(s ?? ''),
    formatTime: s => String(s ?? ''),
    formatDurationHuman: s => `${s}s`,
    showToast() {},
    fileBadge: () => '',
    els,
  });
  ctrl.bindAdminAuditEvents();
  await ctrl.loadAdminAudit({ refreshOverview: true });
  assert.doesNotMatch(els.adminDocRows.innerHTML, /report\?preview=html|download-zip|report\/download|审核问题报告|脱敏包ZIP|Word 报告|脱敏PDF|共 38 次/);
  assert.doesNotMatch(adminSource, /打包下载脱敏包|下载 Word 报告|下载脱敏件|下载该脱敏件|新窗口打开脱敏 PDF/);

  detailClickHandler({
    target: {
      closest: sel => (sel === '[data-admin-open-detail]' ? { dataset: { adminOpenDetail: 'd1' } } : null),
    },
  });
  await new Promise(r => setTimeout(r, 10));
  assert.match(els.adminAuditDetailBody.innerHTML, /href="\/subpath\/api\/providers\/audit-report\/default\/admin\/audit\/documents\/d1\/report\?preview=html"/);
  assert.match(els.adminAuditDetailBody.innerHTML, /模型调用：<\/span><strong>共 38 次<\/strong>（文本 34 次 · 图像 4 次）/);
});

test('admin audit shows model call breakdown in detail modal and KPI while omitting 模型调用 column from list table', async () => {
  const mod = await import('../ui/admin-audit.js');
  assert.equal(mod.formatModelCallsSummary({ audit_status: 'pending', model_calls_total: 0 }), null);
  const summary = mod.formatModelCallsSummary({
    audit_status: 'completed',
    model_calls_total: 38,
    model_calls_text: 34,
    model_calls_visual: 4,
  });
  assert.equal(summary.headline, '共 38 次');
  assert.equal(summary.subline, '文本 34 · 图像 4');
  assert.doesNotMatch(html, /<th>模型调用<\/th>/);
});


