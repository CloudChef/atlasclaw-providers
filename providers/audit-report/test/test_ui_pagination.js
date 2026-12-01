const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const source = fs.readFileSync(path.join(__dirname, '..', 'ui', 'app.js'), 'utf8');

function extractSync(name) {
  const start = source.indexOf(`function ${name}(`);
  assert.notEqual(start, -1, `${name} must exist`);
  const open = source.indexOf('{', start);
  let depth = 0;
  for (let i = open; i < source.length; i += 1) {
    if (source[i] === '{') depth += 1;
    if (source[i] === '}') depth -= 1;
    if (!depth) return source.slice(start, i + 1);
  }
  assert.fail(`${name} must be complete`);
}

function extract(name) {
  const start = source.indexOf(`async function ${name}(`);
  assert.notEqual(start, -1, `${name} must exist`);
  const open = source.indexOf('{', start);
  let depth = 0;
  for (let i = open; i < source.length; i += 1) {
    if (source[i] === '{') depth += 1;
    if (source[i] === '}') depth -= 1;
    if (!depth) return source.slice(start, i + 1);
  }
  assert.fail(`${name} must be complete`);
}

test('document loader fetches only the active server page and uses server totals', async () => {
  const calls = [];
  const api = async query => {
    calls.push(query);
    return { items: [{ id: 'doc-21' }], total: 237, page: 2, page_size: 20 };
  };
  const load = new Function('api', 'state', `return (${extract('fetchDocumentPage')});`)(api, { query: '', filter: '' });
  const result = await load(2, 20);
  assert.deepEqual(calls, ['/documents?page=2&page_size=20']);
  assert.deepEqual(result, { items: [{ id: 'doc-21' }], total: 237, page: 2, page_size: 20 });
});

test('search and status are sent to the server instead of filtering all client pages', async () => {
  let requested = '';
  const api = async query => { requested = query; return { items: [], total: 0, page: 1, page_size: 20 }; };
  const load = new Function('api', 'state', `return (${extract('fetchDocumentPage')});`)(api, { query: '  lot  ', filter: 'completed' });
  await load(1, 20);
  assert.equal(requested, '/documents?page=1&page_size=20&q=lot&status=completed');
});

test('queued report setup resolves its uploaded document after the list page changes', () => {
  const find = new Function('state', `return (${extractSync('findDocument')});`)({
    items: [{ id: 'page-one', file_name: 'one.pdf' }],
    uploadedDocuments: { 'queued-two': { id: 'queued-two', file_name: 'two.pdf' } },
  });
  assert.equal(find('queued-two').file_name, 'two.pdf');
});
