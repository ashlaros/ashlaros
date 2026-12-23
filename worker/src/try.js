/**
 * /try: the desktop running in the visitor's browser (see browser/README.md).
 *
 * browser/upload.py puts each build under try/<build>/ and then replaces
 * try/index.html, the page, which names the build it belongs to. So a page
 * and the machine it starts always fit, and a build that is still uploading
 * is seen by nobody.
 */

export const PREFIX = 'try/';
const PAGE = `${PREFIX}index.html`;

export const site = {
  prefix: 'try',
  bucket: 'ISO',
  title: 'AshlarOS in your browser',

  isListing: () => false,

  // the page has a <base>, so it works with and without the final slash
  resolveKey: (path) => (path === '' ? PAGE : PREFIX + path),

  // Streamed through here, never redirected to the bucket's own hostname:
  // the two cross-origin headers only let the page use what is served with
  // them, and without them the machine has one processor instead of two.
  headers: (key) => ({
    'cross-origin-opener-policy': 'same-origin',
    'cross-origin-embedder-policy': 'require-corp',
    'x-content-type-options': 'nosniff',
    'cache-control': key === PAGE ? 'no-cache' : 'public, max-age=31536000, immutable',
  }),
};
