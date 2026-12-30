import assert from 'node:assert/strict';
import test from 'node:test';
import {
  CACHE_KEY,
  CACHE_TTL_MS,
  formatStarCount,
  initGitHubStars,
  readCachedStars,
  renderStarCount,
  writeCachedStars,
} from '../docs/live-demo/github-stars.js';

function createMemoryStorage() {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
    _map: map,
  };
}

function createFakeEl() {
  const classes = new Set(['hidden']);
  const attrs = new Map([['aria-hidden', 'true']]);
  return {
    textContent: '',
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
      toggle: (c, force) => {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (force) {
          classes.add(c);
        } else {
          classes.delete(c);
        }
      },
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) ?? null,
    removeAttribute: (k) => attrs.delete(k),
  };
}

test('formatStarCount formats integers and thousands cleanly', () => {
  assert.equal(formatStarCount(0), '0');
  assert.equal(formatStarCount(17), '17');
  assert.equal(formatStarCount(999), '999');
  assert.equal(formatStarCount(1000), '1k');
  assert.equal(formatStarCount(1240), '1.2k');
  assert.equal(formatStarCount(12500), '12.5k');
  assert.equal(formatStarCount(-1), null);
  assert.equal(formatStarCount(NaN), null);
  assert.equal(formatStarCount('17'), null);
});

test('sessionStorage cache honors TTL and rejects malformed entries', () => {
  const storage = createMemoryStorage();
  writeCachedStars(42, storage, 1000);
  assert.equal(readCachedStars(storage, 1000 + 500), 42);
  assert.equal(readCachedStars(storage, 1000 + CACHE_TTL_MS + 1), null);

  storage.setItem(CACHE_KEY, '{bad json');
  assert.equal(readCachedStars(storage, 1000), null);

  storage.setItem(CACHE_KEY, JSON.stringify({ count: -5, ts: 1000 }));
  assert.equal(readCachedStars(storage, 1000), null);
});

test('initGitHubStars fetches public REST API, caches result, and renders count', async () => {
  const storage = createMemoryStorage();
  const elA = createFakeEl();
  const elB = createFakeEl();
  const doc = {
    querySelectorAll: (sel) => (sel === '[data-github-stars]' ? [elA, elB] : []),
  };
  let calls = 0;
  const fakeFetch = async (url, opts) => {
    calls += 1;
    assert.equal(url, 'https://api.github.com/repos/dingguoliang8-eng/TalkAlive');
    assert.equal(opts.credentials, 'omit');
    assert.equal(opts.referrerPolicy, 'no-referrer');
    return {
      ok: true,
      json: async () => ({ stargazers_count: 17 }),
    };
  };

  const count = await initGitHubStars({ doc, storage, fetchFn: fakeFetch, now: 5000 });
  assert.equal(count, 17);
  assert.equal(calls, 1);
  assert.equal(elA.textContent, '17');
  assert.equal(elA.getAttribute('aria-label'), '17 GitHub stars');
  assert.equal(elA.getAttribute('aria-hidden'), null);
  assert.equal(elA.classList.contains('hidden'), false);
  assert.equal(elB.textContent, '17');
  assert.equal(elB.getAttribute('aria-label'), '17 GitHub stars');
  assert.equal(elB.getAttribute('aria-hidden'), null);
  assert.equal(elB.classList.contains('hidden'), false);

  // Second call within TTL must hit cache without another network request
  const elC = createFakeEl();
  const doc2 = {
    querySelectorAll: (sel) => (sel === '[data-github-stars]' ? [elC] : []),
  };
  const cached = await initGitHubStars({ doc: doc2, storage, fetchFn: fakeFetch, now: 5000 + 60_000 });
  assert.equal(cached, 17);
  assert.equal(calls, 1);
  assert.equal(elC.textContent, '17');
  assert.equal(elC.getAttribute('aria-hidden'), null);
  assert.equal(elC.classList.contains('hidden'), false);
});

test('initGitHubStars tolerates sessionStorage SecurityError on default access', async () => {
  const prevDesc = Object.getOwnPropertyDescriptor(globalThis, 'window');
  const blockedWindow = {};
  Object.defineProperty(blockedWindow, 'sessionStorage', {
    configurable: true,
    get() {
      const err = new Error('Storage access blocked');
      err.name = 'SecurityError';
      throw err;
    },
  });
  Object.defineProperty(globalThis, 'window', {
    configurable: true,
    value: blockedWindow,
  });

  try {
    const el = createFakeEl();
    const doc = { querySelectorAll: () => [el] };
    const count = await initGitHubStars({
      doc,
      fetchFn: async () => ({ ok: true, json: async () => ({ stargazers_count: 23 }) }),
      now: 2000,
    });
    assert.equal(count, 23);
    assert.equal(el.textContent, '23');
    assert.equal(el.getAttribute('aria-hidden'), null);
    assert.equal(el.classList.contains('hidden'), false);
  } finally {
    if (prevDesc) {
      Object.defineProperty(globalThis, 'window', prevDesc);
    } else {
      delete globalThis.window;
    }
  }
});

test('initGitHubStars degrades silently on HTTP errors, network errors, and invalid counts', async () => {
  for (const fakeFetch of [
    async () => ({ ok: false, status: 403, json: async () => ({}) }),
    async () => {
      throw new Error('offline');
    },
    async () => ({ ok: true, json: async () => ({ stargazers_count: 'oops' }) }),
  ]) {
    const el = createFakeEl();
    const doc = { querySelectorAll: () => [el] };
    const count = await initGitHubStars({
      doc,
      storage: createMemoryStorage(),
      fetchFn: fakeFetch,
      now: 1000,
    });
    assert.equal(count, null);
    assert.equal(el.textContent, '');
    assert.equal(el.getAttribute('aria-hidden'), 'true');
    assert.equal(el.classList.contains('hidden'), true);
  }
});

test('renderStarCount leaves badge hidden with aria-hidden when count is invalid', () => {
  const el = createFakeEl();
  el.textContent = '9';
  el.removeAttribute('aria-hidden');
  el.classList.remove('hidden');
  renderStarCount([el], null);
  assert.equal(el.textContent, '');
  assert.equal(el.getAttribute('aria-hidden'), 'true');
  assert.equal(el.classList.contains('hidden'), true);
});
