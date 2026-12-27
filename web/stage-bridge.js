/**
 * TalkAlive v1.1 Typed postMessage Bridge (talkalive:v1).
 * Strict exact-origin verification on both incoming commands and outgoing events (never '*').
 */

export const TALKALIVE_BRIDGE_NAMESPACE = 'talkalive:v1';

const ALLOWED_INCOMING_TYPES = new Set([
  'set_token',
  'send_message',
  'interrupt',
  'set_theme',
  'set_lang',
  'reset_context',
  'set_mute',
]);

function normalizeOrigin(raw) {
  const s = String(raw || '').trim();
  if (!s || s.toLowerCase() === 'null') return '';
  try {
    const u = new URL(s);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return '';
    return u.origin;
  } catch {
    return '';
  }
}

export class StagePostMessageBridge {
  constructor({
    win = typeof window !== 'undefined' ? window : null,
    expectedOrigin = '',
    onCommand = () => {},
  } = {}) {
    this._win = win;
    this._expectedOrigin = normalizeOrigin(expectedOrigin);
    this._onCommand = onCommand;
    this._attached = false;
    this._handler = (ev) => this._handleMessage(ev);
  }

  getExpectedOrigin() {
    return this._expectedOrigin;
  }

  attach() {
    if (this._attached || !this._win?.addEventListener) return;
    this._win.addEventListener('message', this._handler);
    this._attached = true;
  }

  detach() {
    if (!this._attached || !this._win?.removeEventListener) return;
    this._win.removeEventListener('message', this._handler);
    this._attached = false;
  }

  _handleMessage(ev) {
    if (!ev || !ev.data || typeof ev.data !== 'object') return;
    if (!this._win?.parent || this._win.parent === this._win || ev.source !== this._win.parent) return;
    const evOrigin = normalizeOrigin(ev.origin);
    if (!evOrigin) return;
    if (!this._expectedOrigin || evOrigin !== this._expectedOrigin) return;
    if (ev.data.namespace !== TALKALIVE_BRIDGE_NAMESPACE) return;
    const type = String(ev.data.type || '').trim();
    if (!ALLOWED_INCOMING_TYPES.has(type)) return;
    this._onCommand(ev.data, evOrigin);
  }

  emit(type, payload = {}) {
    if (!this._win?.parent || this._win.parent === this._win) return false;
    if (!this._expectedOrigin) return false;
    try {
      this._win.parent.postMessage(
        {
          namespace: TALKALIVE_BRIDGE_NAMESPACE,
          type: String(type),
          payload,
          ts: Date.now(),
        },
        this._expectedOrigin,
      );
      return true;
    } catch {
      return false;
    }
  }
}

/**
 * Single-flight bootstrap coordinator for embed token handshake.
 * Prevents concurrent bootstrap() runs (and duplicate POST /api/v1/session -> 409) when
 * set_token arrives via postMessage while the initial /api/v1/status fetch is still in flight.
 */
export function createEmbedBootstrapRunner({
  run,
  hasSession = () => false,
  onError = () => {},
} = {}) {
  let inFlight = false;
  let pendingRetry = false;
  let activePromise = null;

  function trigger() {
    if (hasSession()) return Promise.resolve();
    if (inFlight) {
      pendingRetry = true;
      return activePromise || Promise.resolve();
    }
    inFlight = true;
    activePromise = (async () => {
      try {
        do {
          pendingRetry = false;
          if (hasSession()) break;
          try {
            await run();
          } catch (err) {
            onError(err);
          }
        } while (pendingRetry && !hasSession());
      } finally {
        inFlight = false;
        pendingRetry = false;
        activePromise = null;
      }
    })();
    return activePromise;
  }

  return {
    start: () => trigger(),
    requestRetry: () => trigger(),
    isInFlight: () => inFlight,
    hasPendingRetry: () => pendingRetry,
  };
}
