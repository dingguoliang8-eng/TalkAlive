/**
 * TalkAlive v1.1 Kiosk Unattended Display Controller.
 * Owns:
 * 1. Hash-only #device_token pairing -> POST /api/v1/device/auth (HttpOnly SameSite=Strict Cookie) + immediate URL hash strip.
 * 2. Manual lock/pairing screen when unauthorized or revoked (zero /admin fallback).
 * 3. 30s cookie-authenticated heartbeat with <=30s revocation lockout & hot role switching.
 * 4. 60s (configurable 15-600s) idle auto-reset with 10s amber countdown banner.
 */

export const DEFAULT_KIOSK_IDLE_RESET_S = 60;
export const KIOSK_COUNTDOWN_WARN_S = 10;
export const KIOSK_HEARTBEAT_INTERVAL_MS = 30000;

export function buildCleanKioskUrl(pathnameAndSearch = '/?kiosk=1', hash = '') {
  const [rawPath, rawQuery = ''] = String(pathnameAndSearch || '/?kiosk=1').split('?');
  const qs = new URLSearchParams(rawQuery);
  // Always strip forbidden ?device_token= from query
  qs.delete('device_token');
  qs.set('kiosk', '1');

  // Preserve non-secret hash options (idle_reset, lang, theme) while stripping device_token
  const hs = new URLSearchParams(String(hash || '').replace(/^#/, ''));
  for (const key of ['idle_reset', 'lang', 'theme']) {
    if (hs.has(key) && !qs.has(key)) {
      qs.set(key, hs.get(key));
    }
  }
  const qstr = qs.toString();
  return `${rawPath || '/'}${qstr ? `?${qstr}` : ''}`;
}

export class KioskController {
  constructor({
    idleResetS = DEFAULT_KIOSK_IDLE_RESET_S,
    countdownWarnS = KIOSK_COUNTDOWN_WARN_S,
    heartbeatIntervalMs = KIOSK_HEARTBEAT_INTERVAL_MS,
    fetchImpl = typeof fetch === 'function' ? fetch.bind(globalThis) : null,
    replaceUrl = (nextUrl) => {
      try {
        window.history?.replaceState?.(null, '', nextUrl);
      } catch {
        // ignore
      }
    },
    onLockChange = () => {},
    onCountdownTick = () => {},
    onAutoReset = () => {},
    onPendingRoleSwitch = () => {},
    isIdle = () => true,
    hasConversation = () => false,
    getCurrentRoleId = () => '',
  } = {}) {
    this.idleResetS = Math.max(15, Math.min(600, Number(idleResetS) || DEFAULT_KIOSK_IDLE_RESET_S));
    this.countdownWarnS = Math.max(1, Math.min(30, Number(countdownWarnS) || KIOSK_COUNTDOWN_WARN_S));
    this.heartbeatIntervalMs = Math.max(1000, Number(heartbeatIntervalMs) || KIOSK_HEARTBEAT_INTERVAL_MS);
    this._fetch = fetchImpl;
    this._replaceUrl = replaceUrl;
    this._onLockChange = onLockChange;
    this._onCountdownTick = onCountdownTick;
    this._onAutoReset = onAutoReset;
    this._onPendingRoleSwitch = onPendingRoleSwitch;
    this._isIdle = isIdle;
    this._hasConversation = hasConversation;
    this._getCurrentRoleId = getCurrentRoleId;

    this._locked = false;
    this._idleElapsedS = 0;
    this._hbTimer = null;
    this._idleTimer = null;
    this._disposed = false;
    this._deviceId = null;
  }

  setIdleResetSeconds(seconds) {
    const n = Number(seconds);
    if (Number.isFinite(n)) {
      this.idleResetS = Math.max(15, Math.min(600, Math.round(n)));
    }
  }

  isLocked() {
    return this._locked;
  }

  setLocked(locked, reason = '') {
    this._locked = Boolean(locked);
    this._onLockChange(this._locked, reason);
  }

  async pairWithToken(rawToken) {
    const token = String(rawToken || '').trim();
    if (!token || !this._fetch) {
      this.setLocked(true, 'invalid_token');
      return { ok: false, code: 'DEVICE_AUTH_REQUIRED' };
    }
    try {
      const resp = await this._fetch('/api/v1/device/auth', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ device_token: token }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        this.setLocked(true, data.code || 'DEVICE_TOKEN_INVALID');
        return { ok: false, code: data.code || 'DEVICE_TOKEN_INVALID', message: data.message || '' };
      }
      this._deviceId = data.device_id || null;
      this.setLocked(false, '');
      return { ok: true, device_id: data.device_id, role_id: data.role_id || '', role: data.role || null };
    } catch (err) {
      return { ok: false, code: 'NETWORK_ERROR', message: err?.message || 'Network error' };
    }
  }

  async pairWithHashToken(rawToken, pathnameAndSearch = '/?kiosk=1', hash = '') {
    // Strip secret fragment from browser history immediately before network completion
    const cleanUrl = buildCleanKioskUrl(pathnameAndSearch, hash);
    this._replaceUrl(cleanUrl);
    return await this.pairWithToken(rawToken);
  }

  async checkExistingSession() {
    if (!this._fetch) return { ok: false };
    try {
      const resp = await this._fetch('/api/v1/device/role', {
        method: 'GET',
        credentials: 'same-origin',
      });
      if (resp.status === 401) {
        this.setLocked(true, 'unpaired');
        return { ok: false, status: 401 };
      }
      if (!resp.ok) return { ok: false, status: resp.status };
      const data = await resp.json().catch(() => ({}));
      this._deviceId = data.device_id || null;
      this.setLocked(false, '');
      return { ok: true, role: data.role || null, pending_role_id: data.pending_role_id || null };
    } catch {
      // Transient network outage must NOT lock a paired display
      return { ok: false, networkError: true };
    }
  }

  async sendHeartbeat(reportedRoleId = '') {
    if (this._disposed || !this._fetch) return { ok: false };
    const roleId = reportedRoleId || this._getCurrentRoleId() || null;
    try {
      const resp = await this._fetch('/api/v1/device/heartbeat', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          client_version: '1.1.0-kiosk',
          ...(roleId ? { role_id: roleId } : {}),
        }),
      });
      if (resp.status === 401) {
        this.stopHeartbeat();
        this.setLocked(true, 'revoked');
        return { ok: false, revoked: true };
      }
      if (!resp.ok) return { ok: false, status: resp.status };
      const data = await resp.json().catch(() => ({}));
      if (data.pending_role_id && data.pending_role_id !== roleId) {
        this._onPendingRoleSwitch(String(data.pending_role_id));
      }
      return { ok: true, data };
    } catch {
      return { ok: false, networkError: true };
    }
  }

  startHeartbeat() {
    this.stopHeartbeat();
    if (this._disposed) return;
    this._hbTimer = setInterval(() => {
      if (!this._disposed && !this._locked) {
        void this.sendHeartbeat();
      }
    }, this.heartbeatIntervalMs);
  }

  stopHeartbeat() {
    if (this._hbTimer !== null) {
      clearInterval(this._hbTimer);
      this._hbTimer = null;
    }
  }

  markActivity() {
    this._idleElapsedS = 0;
    this._onCountdownTick(null);
  }

  tickIdleOneSecond() {
    if (this._disposed || this._locked) return;
    if (!this._isIdle() || !this._hasConversation()) {
      if (this._idleElapsedS !== 0) {
        this._idleElapsedS = 0;
        this._onCountdownTick(null);
      }
      return;
    }
    this._idleElapsedS += 1;
    const remaining = this.idleResetS - this._idleElapsedS;
    if (remaining <= 0) {
      this._idleElapsedS = 0;
      this._onCountdownTick(null);
      this._onAutoReset();
      return;
    }
    if (remaining <= this.countdownWarnS) {
      this._onCountdownTick(remaining);
    } else {
      this._onCountdownTick(null);
    }
  }

  startIdleWatch() {
    this.stopIdleWatch();
    if (this._disposed) return;
    this._idleTimer = setInterval(() => this.tickIdleOneSecond(), 1000);
  }

  stopIdleWatch() {
    if (this._idleTimer !== null) {
      clearInterval(this._idleTimer);
      this._idleTimer = null;
    }
  }

  dispose() {
    this._disposed = true;
    this.stopHeartbeat();
    this.stopIdleWatch();
  }
}

export function mountKioskChrome(doc, {
  lang = 'zh',
  onSubmitToken = async () => ({ ok: false }),
  onResetVisitor = () => {},
} = {}) {
  const en = lang === 'en';
  const existingLock = doc.getElementById('taKioskLockScreen');
  if (existingLock) existingLock.remove();
  const existingCountdown = doc.getElementById('taKioskCountdown');
  if (existingCountdown) existingCountdown.remove();
  const existingNetBadge = doc.getElementById('taKioskNetBadge');
  if (existingNetBadge) existingNetBadge.remove();

  // 1. 10s Amber Countdown Floating Banner
  const countdownEl = doc.createElement('div');
  countdownEl.id = 'taKioskCountdown';
  countdownEl.className = 'ta-kiosk-countdown hidden';
  countdownEl.setAttribute('role', 'status');
  countdownEl.setAttribute('aria-live', 'polite');
  countdownEl.innerHTML = `
    <div class="ta-kiosk-countdown-row">
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>
      <span id="taKioskCountdownText"></span>
    </div>
    <div class="ta-kiosk-countdown-track"><div id="taKioskCountdownFill" class="ta-kiosk-countdown-fill"></div></div>
  `;
  doc.body.appendChild(countdownEl);

  // 2. Non-blocking Reconnecting Badge
  const netBadgeEl = doc.createElement('div');
  netBadgeEl.id = 'taKioskNetBadge';
  netBadgeEl.className = 'ta-kiosk-net-badge hidden';
  netBadgeEl.setAttribute('role', 'status');
  netBadgeEl.innerHTML = `
    <span class="ta-kiosk-net-dot" aria-hidden="true"></span>
    <span id="taKioskNetText">${en ? 'Reconnecting…' : '网络恢复中…'}</span>
  `;
  const stageFrame = doc.getElementById('stageFrame');
  (stageFrame || doc.body).appendChild(netBadgeEl);

  // 3. Unauthorized / Manual Pairing Lock Screen (zero /admin links)
  const lockEl = doc.createElement('div');
  lockEl.id = 'taKioskLockScreen';
  lockEl.className = 'ta-kiosk-lock-screen hidden';
  lockEl.setAttribute('role', 'dialog');
  lockEl.setAttribute('aria-modal', 'true');
  lockEl.innerHTML = `
    <div class="ta-kiosk-lock-card">
      <div class="ta-kiosk-lock-brand">
        <svg width="26" height="26" viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <rect width="64" height="64" rx="16" fill="#000000"/>
          <g transform="translate(11.5 11.5) scale(0.64)" fill="#FFFFFF">
            <rect x="6" y="14" width="7.2" height="19" rx="2.4"/>
            <rect x="17.2" y="10" width="7.2" height="35" rx="2.4"/>
            <rect x="28.4" y="6" width="7.2" height="52" rx="2.4"/>
            <rect x="39.6" y="10" width="7.2" height="35" rx="2.4"/>
            <rect x="50.8" y="14" width="7.2" height="19" rx="2.4"/>
          </g>
        </svg>
        <span>TalkAlive Kiosk</span>
      </div>
      <h2 id="taKioskLockTitle" class="ta-kiosk-lock-title">${en ? 'Terminal Not Paired or Revoked' : '终端未配对或已被吊销'}</h2>
      <p id="taKioskLockSub" class="ta-kiosk-lock-sub">${en
        ? 'Enter a valid device token (tad_...) issued from Studio Devices, or open a one-time #device_token pairing link.'
        : '请输入由 Studio 后台签发的一次性设备令牌（tad_…），或使用 #device_token= 配对链接绑定本终端。'}</p>
      <form id="taKioskLockForm" class="ta-kiosk-lock-form">
        <input id="taKioskTokenInput" class="ta-kiosk-lock-input" type="password" autocomplete="off" spellcheck="false" placeholder="tad_••••••••••••••••••••" required />
        <div id="taKioskLockError" class="ta-kiosk-lock-error hidden"></div>
        <button id="taKioskPairBtn" type="submit" class="ta-kiosk-pair-btn">${en ? 'Verify & Bind Terminal' : '验证并绑定终端'}</button>
      </form>
    </div>
  `;
  doc.body.appendChild(lockEl);

  const formEl = lockEl.querySelector('#taKioskLockForm');
  const inputEl = lockEl.querySelector('#taKioskTokenInput');
  const errEl = lockEl.querySelector('#taKioskLockError');
  const btnEl = lockEl.querySelector('#taKioskPairBtn');

  formEl?.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const val = String(inputEl?.value || '').trim();
    if (!val) return;
    if (btnEl) btnEl.disabled = true;
    errEl?.classList.add('hidden');
    inputEl?.classList.remove('is-error');
    const res = await onSubmitToken(val);
    if (btnEl) btnEl.disabled = false;
    if (!res?.ok) {
      inputEl?.classList.add('is-error');
      if (errEl) {
        errEl.textContent = res?.message || (en ? 'Device token is invalid or revoked.' : '设备令牌无效或已吊销');
        errEl.classList.remove('hidden');
      }
    } else if (inputEl) {
      inputEl.value = '';
    }
  });

  // Update New Chat button label in Kiosk to "新访客重置"
  const newChatBtnText = doc.getElementById('newChatBtnText');
  if (newChatBtnText) {
    newChatBtnText.textContent = en ? 'New Visitor' : '新访客重置';
  }
  const newChatBtn = doc.getElementById('newChatBtn');
  newChatBtn?.addEventListener('click', () => onResetVisitor());

  return {
    setLocked(locked, reason = '') {
      lockEl.classList.toggle('hidden', !locked);
      if (locked && reason === 'query_token_forbidden' && errEl) {
        errEl.textContent = en
          ? 'Query ?device_token= is forbidden for security. Use #device_token= or enter the token below.'
          : '出于安全考虑已拒绝 ?device_token= Query 参数，请改用 #device_token= 或在下方手动输入令牌。';
        errEl.classList.remove('hidden');
      }
    },
    setCountdown(remainingS, totalWarnS = KIOSK_COUNTDOWN_WARN_S) {
      if (remainingS == null) {
        countdownEl.classList.add('hidden');
        return;
      }
      const txtEl = countdownEl.querySelector('#taKioskCountdownText');
      const fillEl = countdownEl.querySelector('#taKioskCountdownFill');
      if (txtEl) {
        txtEl.textContent = en
          ? `Resetting conversation in ${remainingS}s · Tap anywhere to continue`
          : `${remainingS} 秒后将清空对话并返回迎宾页 · 点击屏幕任意处继续`;
      }
      if (fillEl) {
        const pct = Math.max(0, Math.min(100, (remainingS / Math.max(1, totalWarnS)) * 100));
        fillEl.style.width = `${pct.toFixed(1)}%`;
      }
      countdownEl.classList.remove('hidden');
    },
    setReconnecting(active) {
      netBadgeEl.classList.toggle('hidden', !active);
    },
  };
}
