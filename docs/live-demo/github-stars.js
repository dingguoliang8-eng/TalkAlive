/**
 * TalkAlive Live Demo — Non-blocking GitHub star counter.
 * Fetches public repository stargazers_count from GitHub REST API with
 * sessionStorage TTL caching and silent fallback (zero tracking, zero cookies).
 */

export const REPO_API_URL = 'https://api.github.com/repos/dingguoliang8-eng/TalkAlive';
export const CACHE_KEY = 'talkalive_gh_stars_v1';
export const CACHE_TTL_MS = 10 * 60 * 1000;
export const FETCH_TIMEOUT_MS = 4000;

export function formatStarCount(count) {
  if (typeof count !== 'number' || !Number.isInteger(count) || count < 0) return null;
  if (count >= 1000) {
    const compact = (count / 1000).toFixed(1);
    return `${compact.endsWith('.0') ? compact.slice(0, -2) : compact}k`;
  }
  return String(count);
}

export function readCachedStars(storage, now = Date.now()) {
  if (!storage) return null;
  try {
    const raw = storage.getItem(CACHE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return null;
    const { count, ts } = parsed;
    if (typeof count !== 'number' || !Number.isInteger(count) || count < 0) return null;
    if (typeof ts !== 'number' || !Number.isFinite(ts)) return null;
    if (now - ts < 0 || now - ts > CACHE_TTL_MS) return null;
    return count;
  } catch {
    return null;
  }
}

export function writeCachedStars(count, storage, now = Date.now()) {
  if (!storage || typeof count !== 'number' || !Number.isInteger(count) || count < 0) return;
  try {
    storage.setItem(CACHE_KEY, JSON.stringify({ count, ts: now }));
  } catch {
    // ignore storage quota or privacy-mode errors
  }
}

export function safeSessionStorage() {
  try {
    return typeof window !== 'undefined' ? window.sessionStorage : null;
  } catch {
    return null;
  }
}

export function renderStarCount(elements, count) {
  const formatted = formatStarCount(count);
  for (const el of elements || []) {
    if (!el) continue;
    if (formatted === null) {
      el.textContent = '';
      el.classList.add('hidden');
      el.setAttribute('aria-hidden', 'true');
      continue;
    }
    el.textContent = formatted;
    el.setAttribute('aria-label', `${count} GitHub stars`);
    el.removeAttribute('aria-hidden');
    el.classList.remove('hidden');
  }
}

export async function initGitHubStars({
  doc = typeof document !== 'undefined' ? document : null,
  storage = safeSessionStorage(),
  fetchFn = typeof fetch !== 'undefined' ? fetch : null,
  now = Date.now(),
} = {}) {
  if (!doc) return null;
  const targets = Array.from(doc.querySelectorAll('[data-github-stars]'));
  if (!targets.length) return null;

  const cached = readCachedStars(storage, now);
  if (cached !== null) {
    renderStarCount(targets, cached);
    return cached;
  }

  if (typeof fetchFn !== 'function') return null;

  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS) : null;
  try {
    const res = await fetchFn(REPO_API_URL, {
      headers: { Accept: 'application/vnd.github+json' },
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
      ...(controller ? { signal: controller.signal } : {}),
    });
    if (!res || !res.ok) return null;
    const data = await res.json();
    const count = data?.stargazers_count;
    if (formatStarCount(count) === null) return null;
    writeCachedStars(count, storage, now);
    renderStarCount(targets, count);
    return count;
  } catch {
    return null;
  } finally {
    if (timer !== null) clearTimeout(timer);
  }
}

if (typeof document !== 'undefined') {
  void initGitHubStars();
}
