import assert from 'node:assert/strict';
import test from 'node:test';
import {
  buildCurlHeartbeat,
  createApiClient,
  escapeHtml,
  formatBytes,
  parseApiError,
} from '../web/admin/api.js';
import { DICT, getLang, setLang, t } from '../web/admin/i18n.js';

test('escapeHtml neutralizes XSS vectors completely', () => {
  const dirty = '<script>alert("xss")</script><img src=x onerror=\'boom()\'>&';
  const clean = escapeHtml(dirty);
  assert.equal(clean.includes('<'), false);
  assert.equal(clean.includes('>'), false);
  assert.equal(clean.includes('"'), false);
  assert.equal(clean.includes("'"), false);
  assert.match(clean, /&lt;script&gt;/);
  assert.match(clean, /&amp;$/);
});

test('i18n defaults to zh and switches cleanly between zh and en', () => {
  const mem = new Map();
  const storage = {
    getItem: (k) => (mem.has(k) ? mem.get(k) : null),
    setItem: (k, v) => mem.set(k, v),
  };
  assert.equal(getLang(storage), 'zh');
  assert.equal(t('navRoles', 'zh'), '角色管理');
  assert.equal(t('navRoles', 'en'), 'Roles');
  assert.equal(setLang('en', storage), 'en');
  assert.equal(getLang(storage), 'en');
  // Every zh key exists in en dictionary, and no user-facing LiveTalking branding leaks
  for (const key of Object.keys(DICT.zh)) {
    assert.ok(key in DICT.en, `Missing English translation key: ${key}`);
    assert.equal(/livetalking/i.test(DICT.zh[key]), false, `Unexpected LiveTalking in zh.${key}`);
    assert.equal(/livetalking/i.test(DICT.en[key]), false, `Unexpected LiveTalking in en.${key}`);
  }
});

test('createApiClient attaches CSRF token on mutations and handles 401/SETUP_REQUIRED', async () => {
  const seen = [];
  let unauthCalled = 0;
  let setupCalled = 0;

  const client = createApiClient({
    fetchImpl: async (url, opts) => {
      seen.push({ url, method: opts.method, csrf: opts.headers.get('X-CSRF-Token'), body: opts.body });
      if (url === '/ok') {
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      if (url === '/unauth') {
        return new Response(JSON.stringify({ code: 'AUTH_REQUIRED', message: 'login' }), { status: 401 });
      }
      if (url === '/setup-needed') {
        return new Response(JSON.stringify({ code: 'SETUP_REQUIRED', message: 'setup' }), { status: 403 });
      }
      return new Response('{}', { status: 200 });
    },
    onUnauthorized: () => { unauthCalled += 1; },
    onSetupRequired: () => { setupCalled += 1; },
  });

  client.setCsrfToken('csrf-abc-123');
  const ok = await client.post('/ok', { name: 'Demo' });
  assert.equal(ok.ok, true);
  assert.equal(seen[0].csrf, 'csrf-abc-123');
  assert.equal(seen[0].method, 'POST');

  await client.get('/ok');
  assert.equal(seen[1].csrf, null);

  await assert.rejects(() => client.get('/unauth'), (err) => err.code === 'AUTH_REQUIRED');
  assert.equal(unauthCalled, 1);

  await assert.rejects(() => client.get('/setup-needed'), (err) => err.code === 'SETUP_REQUIRED');
  assert.equal(setupCalled, 1);
});

test('format helpers and parseApiError handle structured and missing payloads', () => {
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(2048), '2.0 KiB');
  assert.equal(formatBytes(2 * 1024 * 1024), '2.00 MiB');

  const e1 = parseApiError(422, { code: 'INVALID_FILENAME', message: 'bad name' });
  assert.deepEqual(e1, { status: 422, code: 'INVALID_FILENAME', message: 'bad name' });

  const e2 = parseApiError(500, null);
  assert.equal(e2.code, 'HTTP_500');

  const curl = buildCurlHeartbeat('http://127.0.0.1:8000', 'tad_abc123', 'role_default');
  assert.match(curl, /Authorization: Bearer tad_abc123/);
  assert.match(curl, /\/api\/v1\/device\/heartbeat/);
  assert.match(curl, /role_default/);
});
