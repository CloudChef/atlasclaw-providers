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
