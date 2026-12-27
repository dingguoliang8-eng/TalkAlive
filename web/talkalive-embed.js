/**
 * TalkAlive v1.1 Zero-Build Embeddable Web Component (<talkalive-stage>).
 * Shadow DOM isolation, Light/Dark Apple Sequoia x Vercel Geist tokens,
 * fab / compact / full modes, mobile 88dvh bottom sheet, and strict exact-origin postMessage.
 */

(() => {
const NAMESPACE = 'talkalive:v1';

function resolveStrictServerOrigin(serverUrl) {
  const raw = String(serverUrl || '').trim();
  if (!raw) return '';
  try {
    const u = new URL(raw);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return '';
    return u.origin;
  } catch {
    return '';
  }
}

function buildEmbedIframeUrl({
  server = '',
  role = '',
  mode = 'fab',
  lang = 'zh',
  transparent = false,
  mic = 'off',
  theme = 'light',
  parentOrigin = '',
} = {}) {
  const origin = resolveStrictServerOrigin(server);
  if (!origin) return '';
  const base = String(server || origin).replace(/\/+$/, '');
  const qs = new URLSearchParams();
  qs.set('embed', '1');
  qs.set('controls', '1');
  if (role) qs.set('role', String(role));
  if (lang) qs.set('lang', String(lang));
  if (transparent) qs.set('transparent', '1');
  qs.set('mic', mic === 'on' ? 'on' : 'off');
  qs.set('theme', theme === 'dark' ? 'dark' : 'light');
  qs.set('widget_mode', String(mode || 'fab'));
  if (parentOrigin) qs.set('parent_origin', String(parentOrigin));
  return `${base}/?${qs.toString()}`;
}

const SHADOW_STYLES = `
:host {
  --ta-canvas: #FFFFFF;
  --ta-surface: #FFFFFF;
  --ta-surface-subtle: #FAFAFC;
  --ta-control: #F5F5F7;
  --ta-border: #E5E5EA;
  --ta-border-hover: #C7C7CC;
  --ta-ink: #000000;
  --ta-on-ink: #FFFFFF;
  --ta-heading: #1D1D1F;
  --ta-text-secondary: #52525B;
  --ta-text-muted: #6E6E73;
  --ta-ok: #16A34A;
  --ta-warn: #D97706;
  --ta-danger: #DC2626;
  --ta-focus-ring: #000000;
  --ta-shadow-popover: 0 12px 32px rgba(0, 0, 0, 0.12), 0 2px 8px rgba(0, 0, 0, 0.06);
  --ta-ease-out: cubic-bezier(0.2, 0.8, 0.2, 1);
  --ta-font-sans: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Inter", system-ui, sans-serif;
  font-family: var(--ta-font-sans);
  color: var(--ta-heading);
  all: initial;
  font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Inter", system-ui, sans-serif;
}
:host([theme="dark"]) {
  --ta-canvas: #111113;
  --ta-surface: #18181B;
  --ta-surface-subtle: #1F1F23;
  --ta-control: #222226;
  --ta-border: rgba(255, 255, 255, 0.14);
  --ta-border-hover: rgba(255, 255, 255, 0.26);
  --ta-ink: #FFFFFF;
  --ta-on-ink: #000000;
  --ta-heading: #F4F4F5;
  --ta-text-secondary: #A1A1AA;
  --ta-text-muted: #8E8E98;
  --ta-ok: #22C55E;
  --ta-warn: #F59E0B;
  --ta-danger: #EF4444;
  --ta-focus-ring: #FFFFFF;
  --ta-shadow-popover: 0 16px 40px rgba(0, 0, 0, 0.48), 0 2px 8px rgba(0, 0, 0, 0.28);
}
* { box-sizing: border-box; }
.hidden { display: none !important; }
.ta-embed-anchor {
  position: fixed;
  bottom: calc(24px + env(safe-area-inset-bottom, 0px));
  right: 24px;
  z-index: 2147483000;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 12px;
}
.ta-embed-anchor.pos-left {
  right: auto;
  left: 24px;
  align-items: flex-start;
}
.ta-embed-fab-row {
  display: flex;
  align-items: center;
  gap: 10px;
}
.ta-embed-anchor.pos-left .ta-embed-fab-row {
  flex-direction: row-reverse;
}
.ta-embed-bubble {
  padding: 8px 13px;
  border-radius: 999px;
  background: var(--ta-surface);
  border: 1px solid var(--ta-border);
  color: var(--ta-heading);
  font-size: 13px;
  font-weight: 500;
  box-shadow: var(--ta-shadow-popover);
  cursor: pointer;
  transition: border-color 120ms ease, transform 120ms ease;
}
.ta-embed-bubble:hover {
  border-color: var(--ta-ink);
  transform: translateY(-1px);
}
.ta-embed-fab {
  position: relative;
  width: 56px;
  height: 56px;
  padding: 3px;
  border-radius: 999px;
  border: 1px solid var(--ta-border);
  background: var(--ta-surface);
  box-shadow: var(--ta-shadow-popover);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: transform 120ms ease, border-color 120ms ease;
}
.ta-embed-fab:hover {
  transform: translateY(-2px);
  border-color: var(--ta-ink);
}
.ta-embed-fab:focus-visible,
.ta-embed-icon-btn:focus-visible,
.ta-btn-primary:focus-visible {
  outline: 2px solid var(--ta-focus-ring);
  outline-offset: 2px;
}
.ta-embed-fab.is-speaking::after {
  content: "";
  position: absolute;
  inset: -4px;
  border-radius: 999px;
  border: 1.5px solid var(--ta-ink);
  opacity: 0.45;
  animation: taSpeakRing 1.8s var(--ta-ease-out) infinite;
  pointer-events: none;
}
.ta-embed-fab-avatar {
  width: 48px;
  height: 48px;
  border-radius: 999px;
  object-fit: cover;
  object-position: center 15%;
  display: block;
  background: var(--ta-control);
}
.ta-embed-fab-mark {
  width: 48px;
  height: 48px;
  border-radius: 999px;
  background: var(--ta-ink);
  color: var(--ta-on-ink);
  display: flex;
  align-items: center;
  justify-content: center;
}
.ta-embed-status-dot {
  position: absolute;
  right: 2px;
  bottom: 2px;
  width: 11px;
  height: 11px;
  border-radius: 999px;
  background: var(--ta-ok);
  border: 2px solid var(--ta-surface);
  animation: taDotBreath 2.4s ease-in-out infinite;
}
.ta-embed-status-dot.is-listening { background: var(--ta-warn); }
.ta-embed-status-dot.is-offline { background: #9CA3AF; animation: none; }
.ta-embed-status-dot.is-error { background: var(--ta-danger); animation: none; }
.ta-embed-unread {
  position: absolute;
  top: -2px;
  right: -2px;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--ta-danger);
  color: #FFFFFF;
  font-size: 11px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
}
.ta-embed-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.28);
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
  z-index: 2147482999;
}
.ta-embed-card {
  width: 380px;
  height: 560px;
  max-height: calc(100vh - 96px);
  border-radius: 16px;
  background: var(--ta-surface);
  border: 1px solid var(--ta-border);
  box-shadow: var(--ta-shadow-popover);
  overflow: hidden;
  display: flex;
  flex-direction: column;
  animation: taCardIn 200ms var(--ta-ease-out);
}
.ta-embed-full-drawer {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  width: 520px;
  max-width: 100vw;
  border-radius: 0;
  border-left: 1px solid var(--ta-border);
  background: var(--ta-surface);
  box-shadow: var(--ta-shadow-popover);
  display: flex;
  flex-direction: column;
  z-index: 2147483001;
  animation: taCardIn 200ms var(--ta-ease-out);
}
.ta-embed-anchor.pos-left .ta-embed-full-drawer {
  right: auto;
  left: 0;
  border-left: none;
  border-right: 1px solid var(--ta-border);
}
.ta-sheet-handle {
  display: none;
  width: 36px;
  height: 4px;
  border-radius: 999px;
  background: var(--ta-border-hover);
  margin: 8px auto 0;
  flex-shrink: 0;
}
.ta-embed-header {
  height: 44px;
  padding: 0 12px;
  border-bottom: 1px solid var(--ta-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  background: var(--ta-surface);
  flex-shrink: 0;
}
.ta-embed-header-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.ta-embed-header-avatar {
  width: 24px;
  height: 24px;
  border-radius: 999px;
  object-fit: cover;
  object-position: center 15%;
  background: var(--ta-control);
}
.ta-embed-header-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--ta-heading);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ta-embed-header-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--ta-ok);
  flex-shrink: 0;
}
.ta-embed-header-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}
.ta-embed-icon-btn {
  width: 28px;
  height: 28px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--ta-text-secondary);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: background 120ms ease, color 120ms ease;
}
.ta-embed-icon-btn:hover {
  background: var(--ta-control);
  color: var(--ta-heading);
}
.ta-embed-body {
  position: relative;
  flex: 1;
  min-height: 0;
  background: var(--ta-canvas);
}
.ta-embed-iframe {
  width: 100%;
  height: 100%;
  border: 0;
  display: block;
  background: transparent;
}
.ta-embed-error-view {
  position: absolute;
  inset: 0;
  padding: 28px 24px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 12px;
  background: var(--ta-surface);
}
.ta-embed-error-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--ta-heading);
  margin: 0;
}
.ta-embed-error-msg {
  font-size: 13px;
  color: var(--ta-text-secondary);
  margin: 0;
  line-height: 1.5;
  max-width: 280px;
}
.ta-btn-primary {
  height: 36px;
  padding: 0 16px;
  border-radius: 8px;
  border: 1px solid var(--ta-ink);
  background: var(--ta-ink);
  color: var(--ta-on-ink);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}
@keyframes taDotBreath {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.55; }
}
@keyframes taSpeakRing {
  0% { transform: scale(1); opacity: 0.55; }
  100% { transform: scale(1.22); opacity: 0; }
}
@keyframes taCardIn {
  from { opacity: 0; transform: translateY(8px) scale(0.98); }
  to { opacity: 1; transform: translateY(0) scale(1); }
}
@media (max-width: 600px) {
  .ta-embed-anchor {
    right: 16px;
    bottom: calc(16px + env(safe-area-inset-bottom, 0px));
  }
  .ta-embed-anchor.pos-left { left: 16px; right: auto; }
  .ta-embed-fab { width: 52px; height: 52px; }
  .ta-embed-fab-avatar, .ta-embed-fab-mark { width: 44px; height: 44px; }
  .ta-embed-card,
  .ta-embed-full-drawer {
    position: fixed;
    left: 0;
    right: 0;
    top: auto;
    bottom: 0;
    width: 100vw;
    height: 88dvh;
    max-height: 88dvh;
    border-radius: 18px 18px 0 0;
    border-left: none;
    border-right: none;
    border-bottom: none;
  }
  .ta-sheet-handle { display: block; }
}
@media (prefers-reduced-motion: reduce) {
  .ta-embed-status-dot,
  .ta-embed-fab.is-speaking::after,
  .ta-embed-card,
  .ta-embed-full-drawer {
    animation: none !important;
    transition: none !important;
  }
}
`;

const BaseHTMLElement = typeof HTMLElement !== 'undefined' ? HTMLElement : class {};

class TalkAliveStageElement extends BaseHTMLElement {
  static get observedAttributes() {
    return ['server', 'role', 'mode', 'token', 'lang', 'transparent', 'mic', 'position', 'theme', 'title', 'bubble', 'avatar'];
  }

  constructor() {
    super();
    this._token = '';
    this._mode = 'fab';
    this._unread = 0;
    this._status = 'online';
    this._speaking = false;
    this._errorMessage = '';
    this._iframeReady = false;
    this._dynamicTitle = '';
    this._dynamicAvatar = '';
    this._onWindowMessage = (ev) => this._handleMessage(ev);
    if (typeof this.attachShadow === 'function') {
      this._shadow = this.attachShadow({ mode: 'open' });
    }
  }

  connectedCallback() {
    this._mode = this._normalizeMode(this.getAttribute('mode') || 'fab');
    this._token = String(this.getAttribute('token') || '').trim();
    this._render();
    if (typeof window !== 'undefined') {
      window.addEventListener('message', this._onWindowMessage);
    }
  }

  disconnectedCallback() {
    if (typeof window !== 'undefined') {
      window.removeEventListener('message', this._onWindowMessage);
    }
  }

  attributeChangedCallback(name, oldVal, newVal) {
    if (oldVal === newVal) return;
    if (name === 'mode') this._mode = this._normalizeMode(newVal);
    if (name === 'token') {
      this._token = String(newVal || '').trim();
      this._postToIframe('set_token', { token: this._token });
      return;
    }
    if (this._shadow) this._render();
  }

  _normalizeMode(raw) {
    const v = String(raw || 'fab').trim().toLowerCase();
    return v === 'compact' || v === 'full' ? v : 'fab';
  }

  _serverOrigin() {
    return resolveStrictServerOrigin(this.getAttribute('server') || (typeof window !== 'undefined' ? window.location?.origin : ''));
  }

  setToken(token) {
    this._token = String(token || '').trim();
    this._errorMessage = '';
    this._postToIframe('set_token', { token: this._token });
    this._syncErrorView();
  }

  open(mode = 'compact') {
    this._mode = mode === 'full' ? 'full' : 'compact';
    this._unread = 0;
    this._render();
  }

  close() {
    this._mode = 'fab';
    this._render();
  }

  sendMessage(text) {
    const clean = String(text || '').trim();
    if (!clean) return;
    this._postToIframe('send_message', { text: clean });
  }

  interrupt() {
    this._postToIframe('interrupt', {});
  }

  _postToIframe(type, extra = {}) {
    const targetOrigin = this._serverOrigin();
    const iframe = this._shadow?.querySelector('.ta-embed-iframe');
    if (!targetOrigin || !iframe?.contentWindow) return false;
    try {
      iframe.contentWindow.postMessage({ namespace: NAMESPACE, type, ...extra }, targetOrigin);
      return true;
    } catch {
      return false;
    }
  }

  _handleMessage(ev) {
    const expectedOrigin = this._serverOrigin();
    if (!expectedOrigin || ev.origin !== expectedOrigin) return;
    if (!ev.data || typeof ev.data !== 'object' || ev.data.namespace !== NAMESPACE) return;
    const type = String(ev.data.type || '');
    const payload = ev.data.payload || {};

    if (type === 'talkalive:bridge_ready' || type === 'talkalive:token_required') {
      if (this._token) {
        this._postToIframe('set_token', { token: this._token });
      }
    } else if (type === 'talkalive:ready') {
      this._iframeReady = true;
      this._status = 'online';
      this._errorMessage = '';
      if (payload.roleName && !this.getAttribute('title')) {
        this._dynamicTitle = String(payload.roleName).trim();
        this._syncDynamicHeader();
      }
      if (payload.avatarPoster && !this.getAttribute('avatar')) {
        const srv = this._serverOrigin();
        const rawPoster = String(payload.avatarPoster).trim();
        this._dynamicAvatar = rawPoster.startsWith('http') ? rawPoster : (srv && rawPoster.startsWith('/') ? `${srv}${rawPoster}` : rawPoster);
        this._syncDynamicHeader();
      }
      if (this._token) {
        this._postToIframe('set_token', { token: this._token });
      }
      this._syncStatusIndicators();
      this._syncErrorView();
    } else if (type === 'talkalive:state') {
      this._speaking = payload.state === 'speaking';
      this._status = payload.state === 'listening' ? 'listening' : (payload.connected === false ? 'offline' : 'online');
      this._syncStatusIndicators();
    } else if (type === 'talkalive:message' && this._mode === 'fab') {
      this._unread += 1;
      this._syncStatusIndicators();
    } else if (type === 'talkalive:error') {
      this._status = 'error';
      this._errorMessage = String(payload.message || (this.getAttribute('lang') === 'en' ? 'Connection failed or unauthorized.' : '连接受限或会话票据已过期'));
      this._syncStatusIndicators();
      this._syncErrorView();
    }
    this.dispatchEvent(new CustomEvent(type, { detail: payload, bubbles: true, composed: true }));
  }

  _syncStatusIndicators() {
    const dot = this._shadow?.querySelector('.ta-embed-status-dot');
    const fab = this._shadow?.querySelector('.ta-embed-fab');
    const unread = this._shadow?.querySelector('.ta-embed-unread');
    if (dot) {
      dot.className = `ta-embed-status-dot${this._status === 'listening' ? ' is-listening' : this._status === 'offline' ? ' is-offline' : this._status === 'error' ? ' is-error' : ''}`;
    }
    if (fab) fab.classList.toggle('is-speaking', this._speaking);
    if (unread) {
      unread.textContent = String(this._unread);
      unread.classList.toggle('hidden', this._unread <= 0);
    }
  }

  _syncDynamicHeader() {
    const titleEl = this._shadow?.querySelector('.ta-embed-header-title');
    if (titleEl && this._dynamicTitle && !this.getAttribute('title')) {
      titleEl.textContent = this._dynamicTitle;
    }
    if (this._dynamicAvatar && !this.getAttribute('avatar')) {
      const hdrImg = this._shadow?.querySelector('.ta-embed-header-avatar');
      if (hdrImg) hdrImg.src = this._dynamicAvatar;
      const fabImg = this._shadow?.querySelector('.ta-embed-fab-avatar');
      if (fabImg) fabImg.src = this._dynamicAvatar;
    }
  }

  _syncErrorView() {
    const errBox = this._shadow?.querySelector('.ta-embed-error-view');
    const errMsg = this._shadow?.querySelector('.ta-embed-error-msg');
    if (!errBox) return;
    if (this._errorMessage) {
      if (errMsg) errMsg.textContent = this._errorMessage;
      errBox.classList.remove('hidden');
    } else {
      errBox.classList.add('hidden');
    }
  }

  _render() {
    if (!this._shadow) return;
    const lang = (this.getAttribute('lang') || 'zh').toLowerCase().startsWith('en') ? 'en' : 'zh';
    const en = lang === 'en';
    const posLeft = (this.getAttribute('position') || 'bottom-right') === 'bottom-left';
    const theme = (this.getAttribute('theme') || 'light') === 'dark' ? 'dark' : 'light';
    const title = this.getAttribute('title') || this._dynamicTitle || (en ? 'TalkAlive' : 'TalkAlive 助手');
    const bubble = this.getAttribute('bubble') || (en ? 'Ask Assistant' : '问问 AI 助手');
    const server = this.getAttribute('server') || (typeof window !== 'undefined' ? window.location?.origin : '');
    const avatarSrc = this.getAttribute('avatar') || this._dynamicAvatar || (server ? `${server.replace(/\/+$/, '')}/admin/posters/demo_idle.jpg` : '');
    const iframeUrl = buildEmbedIframeUrl({
      server,
      role: this.getAttribute('role') || '',
      mode: this._mode,
      lang,
      transparent: this.getAttribute('transparent') === '1',
      mic: this.getAttribute('mic') || 'off',
      theme,
      parentOrigin: typeof window !== 'undefined' ? window.location?.origin || '' : '',
    });

    const isOpen = this._mode === 'compact' || this._mode === 'full';
    const isFull = this._mode === 'full';
    const panelClass = isFull ? 'ta-embed-full-drawer' : 'ta-embed-card';

    this._shadow.innerHTML = `
      <style>${SHADOW_STYLES}</style>
      <div class="ta-embed-backdrop ${isFull ? '' : 'hidden'}"></div>
      <div class="ta-embed-anchor ${posLeft ? 'pos-left' : ''}">
        <div class="${panelClass} ${isOpen ? '' : 'hidden'}" role="dialog" aria-label="${title.replaceAll('"', '&quot;')}">
          <div class="ta-sheet-handle" aria-hidden="true"></div>
          <div class="ta-embed-header">
            <div class="ta-embed-header-left">
              ${avatarSrc ? `<img class="ta-embed-header-avatar" src="${avatarSrc.replaceAll('"', '&quot;')}" alt="" />` : ''}
              <span class="ta-embed-header-title"></span>
              <span class="ta-embed-header-dot" aria-hidden="true"></span>
            </div>
            <div class="ta-embed-header-actions">
              <button type="button" class="ta-embed-icon-btn" data-action="toggle-full" aria-label="${en ? 'Toggle full drawer' : '切换全屏抽屉'}">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/></svg>
              </button>
              <button type="button" class="ta-embed-icon-btn" data-action="close" aria-label="${en ? 'Minimize' : '收起'}">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
              </button>
            </div>
          </div>
          <div class="ta-embed-body">
            ${isOpen && iframeUrl ? `<iframe class="ta-embed-iframe" src="${iframeUrl.replaceAll('"', '&quot;')}" allow="autoplay; microphone" referrerpolicy="origin"></iframe>` : ''}
            <div class="ta-embed-error-view ${this._errorMessage ? '' : 'hidden'}">
              <p class="ta-embed-error-title">${en ? 'Unable to Connect' : '暂时无法连接数字人'}</p>
              <p class="ta-embed-error-msg"></p>
              <button type="button" class="ta-btn-primary" data-action="retry">${en ? 'Retry Connection' : '重试连接'}</button>
            </div>
          </div>
        </div>
        <div class="ta-embed-fab-row ${isOpen ? 'hidden' : ''}">
          <button type="button" class="ta-embed-bubble" data-action="open"></button>
          <button type="button" class="ta-embed-fab ${this._speaking ? 'is-speaking' : ''}" data-action="open" aria-label="${title.replaceAll('"', '&quot;')}">
            ${avatarSrc
              ? `<img class="ta-embed-fab-avatar" src="${avatarSrc.replaceAll('"', '&quot;')}" alt="" />`
              : `<span class="ta-embed-fab-mark">TA</span>`}
            <span class="ta-embed-status-dot"></span>
            <span class="ta-embed-unread ${this._unread > 0 ? '' : 'hidden'}">${this._unread}</span>
          </button>
        </div>
      </div>
    `;

    const titleEl = this._shadow.querySelector('.ta-embed-header-title');
    if (titleEl) titleEl.textContent = title;
    const bubbleEl = this._shadow.querySelector('.ta-embed-bubble');
    if (bubbleEl) bubbleEl.textContent = bubble;
    this._syncStatusIndicators();
    this._syncErrorView();

    this._shadow.querySelectorAll('[data-action="open"]').forEach((el) => {
      el.addEventListener('click', () => this.open('compact'));
    });
    this._shadow.querySelector('[data-action="close"]')?.addEventListener('click', () => this.close());
    this._shadow.querySelector('.ta-embed-backdrop')?.addEventListener('click', () => this.close());
    this._shadow.querySelector('[data-action="toggle-full"]')?.addEventListener('click', () => {
      this.open(this._mode === 'full' ? 'compact' : 'full');
    });
    this._shadow.querySelector('[data-action="retry"]')?.addEventListener('click', () => {
      this._errorMessage = '';
      this._render();
    });
    const iframeEl = this._shadow.querySelector('.ta-embed-iframe');
    iframeEl?.addEventListener('load', () => {
      if (this._token) {
        this._postToIframe('set_token', { token: this._token });
      }
    });
  }
}

if (typeof customElements !== 'undefined' && !customElements.get('talkalive-stage')) {
  customElements.define('talkalive-stage', TalkAliveStageElement);
}
if (typeof globalThis !== 'undefined') {
  globalThis.__TalkAliveEmbed = {
    resolveStrictServerOrigin,
    buildEmbedIframeUrl,
    TalkAliveStageElement,
  };
}
})();
