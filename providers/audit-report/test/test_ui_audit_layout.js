const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const uiPath = path.join(__dirname, '..', 'ui');
const source = fs.readFileSync(path.join(uiPath, 'app.js'), 'utf8');
const html = fs.readFileSync(path.join(uiPath, 'index.html'), 'utf8');
const css = fs.readFileSync(path.join(uiPath, 'style.css'), 'utf8');

function extractFunction(name, dependencies = {}) {
  const signature = `function ${name}(`;
  const start = source.indexOf(signature);
  assert.notEqual(start, -1, `${name} must remain a standalone helper`);
  const open = source.indexOf('{', start);
  let depth = 0;
  for (let index = open; index < source.length; index += 1) {
    if (source[index] === '{') depth += 1;
    if (source[index] === '}') depth -= 1;
    if (depth === 0) {
      return new Function(...Object.keys(dependencies), `return (${source.slice(start, index + 1)});`)(...Object.values(dependencies));
    }
  }
  assert.fail(`${name} must have a complete body`);
}

test('the global upload is scoped to audit while shared materials keeps its own upload', () => {
  assert.match(html, /<button[^>]*id="uploadButton"[\s\S]*?<\/button>/);
  assert.match(html, /<section class="selection-toolbar">[\s\S]*?id="uploadButton"/);
  assert.doesNotMatch(html, /id="documentSelectPage"|id="documentSelectPageLabel"/);
  assert.match(html, /<section id="standardsView"[\s\S]*?id="libraryActions"/);
  assert.match(source, /id="standardUploadFiles"/);
  assert.doesNotMatch(html, /id="standardUploadButton"/);
  const state = {};
  const button = { hidden: false };
  const auditView = { hidden: false };
  const standardsView = { hidden: false };
  const setupView = { hidden: false };
  const page = { classList: { add() {}, remove() {}, toggle() {} } };
  const tabs = [{ dataset: { view: 'audit' }, classList: { toggle() {} }, setAttribute() {} }];
  const switchView = extractFunction('switchView', {
    state, els: { auditView, standardsView, setupView, page, uploadButton: button, viewTabs: tabs }, loadStandards() {}, loadAccessRoles: async () => {},
  });
  switchView('standards');
  assert.equal(button.hidden, true);
  assert.equal(standardsView.hidden, false);
  assert.equal(setupView.hidden, true);
  switchView('audit');
  assert.equal(button.hidden, false);
  assert.equal(auditView.hidden, false);
});

test('document row puts previews in Result and workflow actions under Status', () => {
  const locale = {
    startAudit: 'Start audit', viewProgress: 'View progress',
    previewDesensitizedPdf: '脱敏文档', auditFindingsReport: '审核问题报告',
    retry: 'Retry', reaudit: 'Re-audit',
    resultIssue: 'Findings detected', resultPass: 'Audit passed', resultReview: 'Review required',
  };
  const escapeHtml = extractFunction('escapeHtml');
  const t = key => locale[key] || key;
  const reportPreviewUrl = document => document.urls?.report_preview || '';
  const resultActions = extractFunction('resultActions', { escapeHtml, reportPreviewUrl, serverUrl: value => value || '', t });
  const statusActions = extractFunction('statusActions', { escapeHtml, t });
  const resultIndicator = extractFunction('resultIndicator', { escapeHtml, t });
  const auditAttachmentNames = extractFunction('auditAttachmentNames', { escapeHtml });
  const fileBadge = extractFunction('fileBadge', { escapeHtml });
  const desensConfirmCell = extractFunction('desensConfirmCell', { escapeHtml, t, formatTime: value => `time:${value}` });
  const renderDocumentRow = extractFunction('renderDocumentRow', {
    state: { selectedDocuments: new Set() },
    statusActions, resultIndicator, auditAttachmentNames, resultActions, desensConfirmCell, escapeHtml, fileBadge,
    t,
    formatTime: value => `time:${value}`, statusLabel: () => 'Completed',
  });
  const row = renderDocumentRow({
    id: 'doc-1', file_name: 'sample.pdf', status: 'completed', created_at: 'uploaded',
    report_generated_at: 'audited', findings_total: 0, findings_review: 0,
    audit_rule_counts: { PASS: 8, FAIL: 1, REVIEW: 0, NA: 0 },
    audit_attachments: [{ id: 'att-1', file_name: 'plan.pdf' }],
    urls: { report_preview: '/report/preview', desensitized: '/safe.pdf' },
    actions: ['view_result', 'preview_desensitized', 'reaudit', 'delete'],
  });

  assert.doesNotMatch(row, /class="audit-attachments-cell"/);
  assert.doesNotMatch(html, /id="thAuditAttachments"/);
  assert.match(row, /class="audit-time-cell"[\s\S]*time:audited/);
  assert.doesNotMatch(row, /class="actions-cell"|data-action="result"|data-action="download-report"/);
  const resultCell = row.match(/<td class="result-cell">([\s\S]*?)<\/td>/)?.[1] || '';
  assert.deepEqual([...resultCell.matchAll(/data-action="([^"]+)"/g)].map(match => match[1]), ['preview-report']);
  assert.match(resultCell, /审核问题报告/);
  assert.doesNotMatch(resultCell, /脱敏文档|preview-desensitized/);
  assert.doesNotMatch(resultCell, /0 finding|No findings|Download Word/);
  const statusCell = row.match(/<td><span class="status[\s\S]*?<\/td>/)?.[0] || '';
  assert.match(statusCell, /status-clickable[\s\S]*data-action="progress"[\s\S]*aria-label/);
  assert.match(statusCell, /data-action="reaudit"/);

  const runningRow = renderDocumentRow({
    id: 'doc-running', file_name: 'running.pdf', status: 'running', progress: 42,
    progress_text: '正在读取资料', actions: ['view_progress'],
  });
  assert.match(runningRow, /document-progress-value">42%/);
  assert.match(runningRow, /document-progress-spinner/);
  assert.match(runningRow, /status-clickable[\s\S]*data-action="progress"[\s\S]*aria-label/);
  assert.doesNotMatch(runningRow, /data-action="result"[^>]*>[^<]*查看进度/);
  assert.doesNotMatch(runningRow, /class="document-progress"|role="progressbar"|aria-valuenow/);
  assert.match(runningRow, /正在读取资料/);
  assert.doesNotMatch(row, /document-progress/);
  assert.match(html, /<th id="thResult">/);
  assert.match(html, /id="progressModal"/);
  assert.doesNotMatch(html, /<th[^>]*>Actions<\/th>|id="thActions"/);

  const failedRow = renderDocumentRow({
    id: 'doc-failed', file_name: 'failed.pdf', status: 'failed', actions: ['retry', 'delete'],
  });
  assert.match(failedRow, /status-failed status-clickable[\s\S]*data-action="progress"/);

  const pendingRow = renderDocumentRow({
    id: 'doc-pending', file_name: 'prepared.pdf', status: 'pending', actions: ['start_audit'],
    report_generated_at: 'must-not-show', audit_rule_counts: null, urls: {},
  });
  assert.doesNotMatch(pendingRow, /data-action="progress"/);
  assert.match(pendingRow, /data-action="audit"/);
  assert.doesNotMatch(pendingRow, /must-not-show|data-action="preview-report"/);

  const statusHtml = statusActions({ status: 'failed', actions: ['start_audit', 'retry'] });
  assert.match(statusHtml, /data-action="audit"/);
  assert.match(statusHtml, /data-action="retry"/);
  assert.match(statusActions({ status: 'failed', actions: ['retry'] }), /data-action="retry"/);
  assert.match(statusActions({ status: 'completed', actions: ['reaudit'] }), /data-action="reaudit"/);
  assert.doesNotMatch(statusActions({ status: 'running', actions: ['view_progress'] }), /data-action="result"/);
});

test('small screens retain the Result column and table links remain delegated', () => {
  assert.doesNotMatch(css, /\.document-table th:nth-child\(4\),\s*\.document-table td:nth-child\(4\)\s*\{\s*display:\s*none;/);
  assert.match(source, /els\.rows\.addEventListener\('click',[\s\S]*?preview-desensitized[\s\S]*?preview-report/);
});

test('result indicator uses rule counts even when detailed finding counts are zero', () => {
  const labels = { resultIssue: 'issue', resultPass: 'pass', resultReview: 'review' };
  const t = key => labels[key] || key;
  const indicator = extractFunction('resultIndicator', { escapeHtml: extractFunction('escapeHtml'), t });
  assert.match(indicator({ findings_total: 0, findings_review: 0, audit_rule_counts: { PASS: 0, FAIL: 1, REVIEW: 0, NA: 0 } }), /result-indicator-issue/);
  assert.match(indicator({ findings_total: 1, findings_review: 0, audit_rule_counts: { PASS: 8, FAIL: 0, REVIEW: 0, NA: 0 } }), /result-indicator-issue/);
  assert.match(indicator({ completion_status: 'complete', findings_total: 0, findings_review: 0, audit_rule_counts: { PASS: 8, FAIL: 0, REVIEW: 0, NA: 2 } }), /result-indicator-pass/);
  assert.match(indicator({ completion_status: 'complete', findings_total: 0, findings_review: 0, audit_rule_counts: { PASS: 0, FAIL: 0, REVIEW: 0, NA: 8 } }), /result-indicator-review/);
  assert.match(indicator({ completion_status: 'complete', findings_total: 0, findings_review: 2, audit_rule_counts: null }), /result-indicator-review/);
});

test('incomplete result cannot render green on a Pass verdict and keeps result table', () => {
  const locale = {
    resultsOverview: 'Overall: {verdict} · Pass {pass} · Fail {fail} · Review {review} · N/A {na}',
    incompleteNoFindings: 'Report generated; some conclusions are unclear. Review the pending items.',
    colRule: 'Rule', colCheck: 'Check', colVerdict: 'Verdict', colPage: 'Page',
    colDetail: 'Issue and remediation', colEvidence: 'Evidence', evidenceMissing: 'None',
    verdictPass: 'Pass', verdictFail: 'Fail', verdictReview: 'Review', verdictNA: 'N/A',
    pageValue: 'Page {page}',
  };
  const t = (key, values = {}) => Object.entries(values).reduce(
    (text, [name, value]) => text.replaceAll(`{${name}}`, value), locale[key] || key,
  );
  const renderResults = extractFunction('renderResults', {
    t, escapeHtml: extractFunction('escapeHtml'), evidenceUrl: () => '',
    verdictLabel: extractFunction('verdictLabel', { t }),
  });
  const html = renderResults({
    document_id: 'doc-1', verdict: '通过', completion_status: 'needs_review',
    counts: { PASS: 0, FAIL: 0, REVIEW: 46, NA: 0 },
    results: [{ rule: 'R01', title: 'Coverage', verdict: 'REVIEW', reason: 'No conclusion' }],
  });

  assert.match(html, /class="result-overview bad"/);
  assert.match(html, /Report generated; some conclusions are unclear/);
  assert.match(html, /class="result-table"/);
  assert.match(html, /No conclusion/);
  assert.match(css, /\.result-incomplete-note/);
});

test('clicking non-interactive table row cells toggles row checkbox while sparing actions and text selection', () => {
  let selectedText = '';
  const windowStub = {
    getSelection: () => ({ toString: () => selectedText }),
  };
  const isInteractiveRowTarget = extractFunction('isInteractiveRowTarget', { window: windowStub });
  const handleRowCheckboxClick = extractFunction('handleRowCheckboxClick', { isInteractiveRowTarget });

  let clickedCount = 0;
  const checkbox = {
    disabled: false,
    checked: false,
    click() {
      clickedCount += 1;
      this.checked = !this.checked;
    },
  };
  const row = {
    classList: { contains: () => false },
    querySelector: sel => (sel.includes('data-document-select') ? checkbox : null),
  };

  // 1. Clicking plain cell / filename span toggles checkbox
  const plainTarget = {
    closest: sel => (sel === 'tr' ? row : null),
  };
  assert.equal(handleRowCheckboxClick({ target: plainTarget }, 'tr', 'input[type="checkbox"][data-document-select]'), true);
  assert.equal(clickedCount, 1);
  assert.equal(checkbox.checked, true);

  // 2. Clicking interactive button/link/status badge does NOT toggle checkbox
  const interactiveTarget = {
    closest: sel => (sel.includes('[data-action]') ? { dataset: { action: 'progress' } } : (sel === 'tr' ? row : null)),
  };
  assert.equal(handleRowCheckboxClick({ target: interactiveTarget }, 'tr', 'input[type="checkbox"][data-document-select]'), false);
  assert.equal(clickedCount, 1);

  // 3. Drag-selecting text on the row does NOT toggle checkbox
  selectedText = 'GDTSQ2509522A01C';
  assert.equal(handleRowCheckboxClick({ target: plainTarget }, 'tr', 'input[type="checkbox"][data-document-select]'), false);
  assert.equal(clickedCount, 1);
  selectedText = '';

  // 4. Unavailable row does NOT toggle checkbox
  const unavailableRow = {
    classList: { contains: cls => cls === 'unavailable' },
    querySelector: () => checkbox,
  };
  const unavailTarget = { closest: sel => (sel === 'tr' ? unavailableRow : null) };
  assert.equal(handleRowCheckboxClick({ target: unavailTarget }, 'tr', 'input[type="checkbox"][data-document-select]'), false);
  assert.equal(clickedCount, 1);

  assert.match(css, /#documentRows tr:has\(input\[data-document-select\]:checked\)\s*td/);
});
