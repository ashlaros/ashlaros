/** /try: the browser desktop, which shares the downloads' bucket. */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import worker from '../src/index.js';
import { bucketOf } from './helpers.mjs';

const KEYS = [
  'try/index.html',
  'try/20261223200000/try.mjs',
  'try/20261223200000/os/desktop.erofs',
  '2026.09.10/ashlaros-2026.09.10-x86_64.iso',
  'latest/ashlaros.iso',
];
const env = { ISO: bucketOf(KEYS) };
const ask = (path, headers) =>
  worker.fetch(new Request(`https://ashlaros.download${path}`, { headers }), env);

test('the page answers with and without the slash, and is never kept', async () => {
  for (const path of ['/try', '/try/']) {
    const res = await ask(path);
    assert.equal(res.status, 200, path);
    assert.equal(res.headers.get('cache-control'), 'no-cache', path);
  }
});

test('everything carries the headers that allow a second processor', async () => {
  for (const path of ['/try', '/try/20261223200000/try.mjs']) {
    const res = await ask(path);
    assert.equal(res.headers.get('cross-origin-opener-policy'), 'same-origin', path);
    assert.equal(res.headers.get('cross-origin-embedder-policy'), 'require-corp', path);
  }
});

test('the disk is read in pieces, from here, with the query left alone', async () => {
  // a redirect to the bucket's hostname would be another origin, which the
  // page may not read from
  const res = await ask('/try/20261223200000/os/desktop.erofs?kwb=3', { range: 'bytes=100-199' });
  assert.equal(res.status, 206);
  assert.equal(res.headers.get('content-range'), 'bytes 100-199/334986');
  assert.match(res.headers.get('cache-control'), /immutable/);
});

test('a missing file is a miss, and other names do not lead here', async () => {
  assert.equal((await ask('/try/20261223200000/nothing')).status, 404);
  assert.equal((await ask('/trying')).status, 404);
  assert.equal((await ask('/try/latest/ashlaros.iso')).status, 404);
});

test('the downloads neither list it nor serve it', async () => {
  const listing = await (await ask('/iso/')).text();
  assert.match(listing, /2026\.09\.10/);
  assert.doesNotMatch(listing, /try|desktop\.erofs/);
  assert.equal((await ask('/iso/try/20261223200000/os/desktop.erofs')).status, 404);
});
