const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const uiDir = path.join(__dirname, '..', 'ui');
const appSource = fs.readFileSync(path.join(uiDir, 'app.js'), 'utf8');
const htmlSource = fs.readFileSync(path.join(uiDir, 'index.html'), 'utf8');

function extractFunction(name) {
  const signature = appSource.includes(`function ${name}(`)
    ? `function ${name}(` : `async function ${name}(`;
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

test('all upload inputs advertise the same document whitelist', () => {
  const acceptValues = [...htmlSource.matchAll(/<input[^>]+type="file"[^>]+accept="([^"]+)"/g)]
    .map(match => match[1]);
  const expected = '.pdf,.doc,.docx,.md,.markdown,.txt,.xls,.xlsx,.xlsm,.json,.xml,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff,.gif';
  assert.equal(acceptValues.length, 2);
  assert.deepEqual(acceptValues, [expected, expected]);
  const extensions = new Function(`${appSource.match(/const SUPPORTED_UPLOAD_EXTENSIONS = \[[\s\S]*?\];/)[0]} return SUPPORTED_UPLOAD_EXTENSIONS;`)();
  assert.equal(extensions.join(','), expected);
  assert.match(extractFunction('openStandardUploadDialog'), /id="standardUploadFiles" accept="\$\{SUPPORTED_UPLOAD_EXTENSIONS.join\(','\)\}" multiple/);
});

test('all upload paths share a case-insensitive suffix check', () => {
  assert.match(appSource, /hasSupportedUploadExtension\(file\.name\)/);
  assert.equal((appSource.match(/= partitionUploadFiles\(fileList\)/g) || []).length, 3);
  const extensions = [
    '.pdf', '.doc', '.docx', '.md', '.markdown', '.txt', '.xls', '.xlsx', '.xlsm', '.json', '.xml',
    '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff', '.gif',
  ];
  const helper = new Function('SUPPORTED_UPLOAD_EXTENSIONS', `return (${extractFunction('hasSupportedUploadExtension')});`)(extensions);
  for (const extension of ['.pdf', '.doc', '.docx', '.md', '.markdown', '.txt', '.xls', '.xlsx', '.xlsm', '.json', '.xml', '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff', '.gif']) {
    assert.equal(helper(`REPORT${extension.toUpperCase()}`), true, extension);
  }
  for (const filename of ['report.exe', 'report.bin', 'report.pdf.exe', 'report.js']) {
    assert.equal(helper(filename), false, filename);
  }
});

test('shared library copy and uploader column replace purpose and refresh controls', () => {
  assert.match(htmlSource, /共享检测标准库/);
  assert.match(htmlSource, /上传用户/);
  assert.match(htmlSource, /id="thStandardUploadedBy"/);
  assert.doesNotMatch(htmlSource, /共享资料|用途 \/ 规则数|data-standard-action="refresh"/);
  assert.match(appSource, /Shared test standards library/);
  assert.match(appSource, /Uploaded by/);
  assert.match(appSource, /standard\.uploaded_by/);
  assert.match(appSource, /escapeHtml\(standard\.uploaded_by \|\| ''\)/);
  assert.doesNotMatch(appSource, /function refreshStandard\(/);
  assert.doesNotMatch(appSource, /data-standard-action="refresh"/);
  assert.doesNotMatch(appSource, /Read again|重新读取/);
});

test('report rows retain extension badges while shared library filenames are plain download links', () => {
  assert.match(appSource, /fileBadge\(document\.file_name\)/);
  assert.match(appSource, /class="standard-download" href=/);
  assert.match(appSource, /escapeHtml\(standard\.file_name\)/);
  assert.doesNotMatch(appSource, /fileBadge\(standard\.extension/);
});
