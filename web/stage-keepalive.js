/**
 * TalkAlive Stage Keepalive & Self-Healing Controller (?v=43).
 * Owns:
 * 1. WebRTC disconnect recovery with bounded exponential backoff (1.5s, 4s) & manual retry.
 * 2. Tab visibilitychange GPU yield (12s hidden grace -> release GPU) & seamless foreground resume.
 * 3. Lightweight WebSocket heartbeat (25s while visible) & single-timer bounded reconnect.
 */

export const WEBRTC_RECONNECT_DELAYS_MS = [1500, 4000];
export const WEBRTC_DISCONNECTED_GRACE_MS = 4000;
export const BACKGROUND_PAUSE_DELAY_MS = 12000;
export const WS_PING_INTERVAL_MS = 25000;
export const WS_RECONNECT_MAX_ATTEMPTS = 5;
export const WS_RECONNECT_BASE_DELAY_MS = 1000;
export const WS_RECONNECT_MAX_DELAY_MS = 15000;

export class StageKeepaliveController {
  constructor({
    isGpuMode = () => false,
    isDocumentHidden = () => Boolean(typeof document !== 'undefined' && document.hidden),
    isMediaLive = () => false,
    connectWebRTC = async () => false,
    disconnectWebRTC = () => {},
    stopShowcaseOnBackground = () => {},
    onUnexpectedDrop = () => {},
    onLinkStateChange = () => {},
    sendWsPing = () => false,
    reconnectWs = () => {},
    onWsSessionGone = null,
    isWsOpenOrConnecting = () => false,
    kioskMode = false,
    reconnectDelaysMs = WEBRTC_RECONNECT_DELAYS_MS,
    backgroundPauseDelayMs = BACKGROUND_PAUSE_DELAY_MS,
    wsPingIntervalMs = WS_PING_INTERVAL_MS,
    wsMaxReconnectAttempts = WS_RECONNECT_MAX_ATTEMPTS,
    wsReconnectBaseDelayMs = WS_RECONNECT_BASE_DELAY_MS,
    wsReconnectMaxDelayMs = WS_RECONNECT_MAX_DELAY_MS,
    now = () => Date.now(),
  } = {}) {
    this._isGpuMode = isGpuMode;
    this._isDocumentHidden = isDocumentHidden;
    this._isMediaLive = isMediaLive;
    this._connectWebRTC = connectWebRTC;
    this._disconnectWebRTC = disconnectWebRTC;
    this._stopShowcaseOnBackground = stopShowcaseOnBackground;
    this._onUnexpectedDrop = onUnexpectedDrop;
    this._onLinkStateChange = onLinkStateChange;
    this._sendWsPing = sendWsPing;
    this._reconnectWs = reconnectWs;
    this._onWsSessionGone = typeof onWsSessionGone === 'function' ? onWsSessionGone : null;
    this._isWsOpenOrConnecting = isWsOpenOrConnecting;
    this._kioskMode = Boolean(kioskMode);

    this.reconnectDelaysMs = Array.isArray(reconnectDelaysMs)
      ? reconnectDelaysMs.slice()
      : WEBRTC_RECONNECT_DELAYS_MS.slice();
    this.backgroundPauseDelayMs = Math.max(0, Number(backgroundPauseDelayMs) || 0);
    this.wsPingIntervalMs = Math.max(10, Number(wsPingIntervalMs) || WS_PING_INTERVAL_MS);
    this.wsMaxReconnectAttempts = Math.max(0, Number(wsMaxReconnectAttempts) || 0);
    this.wsReconnectBaseDelayMs = Math.max(10, Number(wsReconnectBaseDelayMs) || WS_RECONNECT_BASE_DELAY_MS);
    const defaultMaxWsDelay = kioskMode ? 30000 : WS_RECONNECT_MAX_DELAY_MS;
    const explicitMaxWsDelay = wsReconnectMaxDelayMs === WS_RECONNECT_MAX_DELAY_MS ? defaultMaxWsDelay : wsReconnectMaxDelayMs;
    this.wsReconnectMaxDelayMs = Math.max(this.wsReconnectBaseDelayMs, Number(explicitMaxWsDelay) || defaultMaxWsDelay);
    this._now = now;

    this._linkState = 'mock';
    this._webrtcReconnectTimer = null;
    this._webrtcReconnectAttempt = 0;
    this._connectingPromise = null;
    this._bgPauseTimer = null;
    this._needsReconnectOnVisible = false;

    this._wsPingTimer = null;
    this._wsReconnectTimer = null;
    this._wsReconnectAttempt = 0;
    this._wsShouldReconnect = true;
    this._disposed = false;
  }

  getLinkState() {
    return this._linkState;
  }

  _setLinkState(nextState, meta = {}) {
    this._linkState = nextState;
    this._onLinkStateChange(nextState, meta);
  }

  setInitialMode(isLive) {
    if (!this._isGpuMode()) {
      this._setLinkState('mock', { reason: 'init' });
      return;
    }
    this._setLinkState(isLive ? 'live' : 'disconnected', { reason: 'init' });
    this._needsReconnectOnVisible = !isLive;
  }

  _clearWebRTCReconnectTimer() {
    if (this._webrtcReconnectTimer !== null) {
      clearTimeout(this._webrtcReconnectTimer);
      this._webrtcReconnectTimer = null;
    }
  }

  _clearBackgroundPauseTimer() {
    if (this._bgPauseTimer !== null) {
      clearTimeout(this._bgPauseTimer);
      this._bgPauseTimer = null;
    }
  }

  clearWebRTCTimers() {
    this._clearWebRTCReconnectTimer();
    this._clearBackgroundPauseTimer();
  }

  handleWebRTCStateEvent(ev = {}) {
    if (this._disposed) return;
    const state = ev.state || '';
    const reason = ev.reason || '';

    if (state === 'connected') {
      this._clearWebRTCReconnectTimer();
      this._webrtcReconnectAttempt = 0;
      this._needsReconnectOnVisible = false;
      this._setLinkState(this._isGpuMode() ? 'live' : 'mock', { reason });
      return;
    }

    if (state === 'disconnected' && reason === 'grace_wait' && !ev.unexpected) {
      if (this._isGpuMode()) {
        this._setLinkState('reconnecting', { reason: 'grace_wait' });
      }
      return;
    }

    if (ev.unexpected) {
      this._clearBackgroundPauseTimer();
      this._onUnexpectedDrop(ev);
      if (!this._isGpuMode()) {
        this._setLinkState('mock', { reason });
        return;
      }
      if (this._isDocumentHidden()) {
        this._clearWebRTCReconnectTimer();
        this._needsReconnectOnVisible = true;
        this._setLinkState('paused_background', { reason: 'background_drop' });
        return;
      }
      this._scheduleWebRTCReconnect(reason || state);
      return;
    }

    // Intentional non-unexpected disconnect: never trigger auto-reconnect
    if (state === 'disconnected') {
      if (reason === 'background_paused') {
        this._clearWebRTCReconnectTimer();
        this._needsReconnectOnVisible = true;
        this._setLinkState('paused_background', { reason });
        return;
      }
      if (reason === 'reconnect_reset' || reason === 'connect_failed') {
        return;
      }
      this.clearWebRTCTimers();
      this._webrtcReconnectAttempt = 0;
      this._needsReconnectOnVisible = false;
      if (reason === 'switch_mock' || !this._isGpuMode()) {
        this._setLinkState('mock', { reason });
      }
    }
  }

  _scheduleWebRTCReconnect(reason = 'stream_lost') {
    if (this._disposed || !this._isGpuMode() || this._webrtcReconnectTimer !== null) return;
    if (!this._kioskMode && this._webrtcReconnectAttempt >= this.reconnectDelaysMs.length) {
      this._needsReconnectOnVisible = true;
      this._setLinkState('disconnected', { reason: 'retries_exhausted' });
      return;
    }
    const idx = Math.min(this._webrtcReconnectAttempt, Math.max(0, this.reconnectDelaysMs.length - 1));
    const baseDelay = this._kioskMode
      ? Math.min(30000, 1000 * Math.pow(2, Math.min(this._webrtcReconnectAttempt, 5)))
      : this.reconnectDelaysMs[idx];
    const jitter = this._kioskMode ? (0.8 + Math.random() * 0.4) : 1;
    const delayMs = Math.max(10, Math.round(baseDelay * jitter));
    const attempt = this._webrtcReconnectAttempt + 1;
    this._webrtcReconnectAttempt = attempt;
    this._setLinkState('reconnecting', {
      attempt,
      maxAttempts: this._kioskMode ? Infinity : this.reconnectDelaysMs.length,
      delayMs,
      reason,
    });
    this._webrtcReconnectTimer = setTimeout(() => {
      this._webrtcReconnectTimer = null;
      if (this._disposed || !this._isGpuMode()) return;
      if (this._isDocumentHidden()) {
        this._needsReconnectOnVisible = true;
        this._setLinkState('paused_background', { reason: 'deferred_hidden' });
        return;
      }
      void this.connectLive({ reason: 'auto_retry', resetAttempts: false });
    }, delayMs);
  }

  connectLive({ reason = 'manual', resetAttempts = true } = {}) {
    if (this._disposed || !this._isGpuMode()) return Promise.resolve(false);
    if (this._connectingPromise) return this._connectingPromise;

    this._clearWebRTCReconnectTimer();
    this._clearBackgroundPauseTimer();
    if (resetAttempts) {
      this._webrtcReconnectAttempt = 0;
    }

    const pendingState = reason === 'auto_retry' ? 'reconnecting' : 'connecting';
    this._setLinkState(pendingState, {
      reason,
      attempt: this._webrtcReconnectAttempt,
      maxAttempts: this.reconnectDelaysMs.length,
    });

    const p = (async () => {
      try {
        const res = await this._connectWebRTC({ reason });
        if (this._disposed) return false;
        if (!this._isGpuMode()) {
          this._setLinkState('mock', { reason: 'switched_mock' });
          return false;
        }
        if (res === false) {
          throw new Error('WebRTC connect returned false');
        }
        if (this._isMediaLive()) {
          if (reason !== 'auto_retry') {
            this._webrtcReconnectAttempt = 0;
          }
          this._needsReconnectOnVisible = false;
          this._setLinkState('live', { reason });
          return true;
        }
        return false;
      } catch (err) {
        if (this._disposed || err?.name === 'AbortError') return false;
        if (!this._isGpuMode()) {
          this._setLinkState('mock', { reason: 'switched_mock' });
          return false;
        }
        if (this._isDocumentHidden()) {
          this._needsReconnectOnVisible = true;
          this._setLinkState('paused_background', { reason: 'background_failed' });
          return false;
        }
        if (reason === 'auto_retry' || reason === 'visibility_resume') {
          this._scheduleWebRTCReconnect('retry_failed');
        } else {
          this._needsReconnectOnVisible = true;
          this._setLinkState('disconnected', { reason: 'connect_failed', error: err });
        }
        return false;
      } finally {
        if (this._connectingPromise === p) {
          this._connectingPromise = null;
        }
      }
    })();

    this._connectingPromise = p;
    return p;
  }

  manualDisconnect({ reason = 'manual', switchToMock = false, silent = false } = {}) {
    this.clearWebRTCTimers();
    this._webrtcReconnectAttempt = 0;
    this._needsReconnectOnVisible = false;
    this._disconnectWebRTC({ reason, silent });
    if (switchToMock || !this._isGpuMode()) {
      this._setLinkState('mock', { reason });
    }
  }

  handleVisibilityChange() {
    if (this._disposed) return;

    if (this._isDocumentHidden()) {
      // Stop any lingering voiced showcase clip audio/timers on tab switch
      try {
        this._stopShowcaseOnBackground();
      } catch {
        // ignore showcase cleanup error
      }
      if (this._webrtcReconnectTimer !== null) {
        this._clearWebRTCReconnectTimer();
        this._needsReconnectOnVisible = true;
        if (this._isGpuMode()) {
          this._setLinkState('paused_background', { reason: 'background_deferred' });
        }
      }
      if (this._isGpuMode() && this._isMediaLive() && this._bgPauseTimer === null) {
        this._bgPauseTimer = setTimeout(() => {
          this._bgPauseTimer = null;
          if (this._disposed || !this._isDocumentHidden() || !this._isGpuMode() || !this._isMediaLive()) {
            return;
          }
          this._needsReconnectOnVisible = true;
          this._setLinkState('paused_background', { reason: 'background_paused' });
          this._disconnectWebRTC({ reason: 'background_paused', snapToIdle: true });
        }, this.backgroundPauseDelayMs);
      }
      return;
    }

    // Returned to foreground: cancel pending GPU yield immediately
    this._clearBackgroundPauseTimer();

    const shouldResumeGpu = (
      this._isGpuMode()
      && !this._isMediaLive()
      && (this._needsReconnectOnVisible || this._linkState === 'paused_background' || this._linkState === 'disconnected')
    );

    if (shouldResumeGpu) {
      // Wait for GPU WebRTC resume (which may recreate a reaped backend session_id with role_id)
      // before reconnecting WS, avoiding a parallel WS connect against a stale session_id.
      void this.connectLive({ reason: 'visibility_resume', resetAttempts: true }).finally(() => {
        if (!this._disposed && !this._isDocumentHidden() && this._wsShouldReconnect && !this._isWsOpenOrConnecting()) {
          this._wsReconnectAttempt = 0;
          this.clearWsReconnectTimer();
          this._reconnectWs();
        }
      });
      return;
    }

    if (this._wsShouldReconnect && !this._isWsOpenOrConnecting()) {
      this._wsReconnectAttempt = 0;
      this.clearWsReconnectTimer();
      this._reconnectWs();
    }
  }

  // ── Lightweight WebSocket Heartbeat & Single-Timer Bounded Reconnect ──

  startWsHeartbeat() {
    this.stopWsHeartbeat();
    if (this._disposed) return;
    this._wsPingTimer = setInterval(() => {
      if (this._disposed) {
        this.stopWsHeartbeat();
        return;
      }
      if (this._isDocumentHidden()) return;
      const sent = this._sendWsPing(this._now());
      if (sent === false) {
        this.stopWsHeartbeat();
      }
    }, this.wsPingIntervalMs);
  }

  stopWsHeartbeat() {
    if (this._wsPingTimer !== null) {
      clearInterval(this._wsPingTimer);
      this._wsPingTimer = null;
    }
  }

  clearWsReconnectTimer() {
    if (this._wsReconnectTimer !== null) {
      clearTimeout(this._wsReconnectTimer);
      this._wsReconnectTimer = null;
    }
  }

  setWsShouldReconnect(enabled) {
    this._wsShouldReconnect = Boolean(enabled);
    if (!this._wsShouldReconnect) {
      this.clearWsReconnectTimer();
    }
  }

  onWsOpen() {
    if (this._disposed) return;
    this._wsReconnectAttempt = 0;
    this.clearWsReconnectTimer();
    this.startWsHeartbeat();
  }

  onWsClose(ev = {}) {
    this.stopWsHeartbeat();
    if (!this._disposed) {
      this.scheduleWsReconnect({ sessionGone: Number(ev?.code) === 4404 });
    }
  }

  scheduleWsReconnect({ sessionGone = false } = {}) {
    if (!this._wsShouldReconnect || this._disposed || this._wsReconnectTimer !== null) return;
    if (!this._kioskMode && this._wsReconnectAttempt >= this.wsMaxReconnectAttempts) return;
    const cappedExp = this.wsReconnectBaseDelayMs * Math.pow(2, Math.min(this._wsReconnectAttempt, 6));
    const rawDelay = Math.min(this.wsReconnectMaxDelayMs, cappedExp);
    const delayMs = this._kioskMode
      ? Math.max(10, Math.round(rawDelay * (0.8 + Math.random() * 0.4)))
      : rawDelay;
    this._wsReconnectAttempt += 1;
    this._wsReconnectTimer = setTimeout(() => {
      this._wsReconnectTimer = null;
      if (!this._wsShouldReconnect || this._disposed) return;
      if (sessionGone && this._onWsSessionGone) {
        void Promise.resolve(this._onWsSessionGone()).then((rebuilt) => {
          if (rebuilt !== false && this._wsShouldReconnect && !this._disposed) {
            this._reconnectWs();
          }
        });
        return;
      }
      this._reconnectWs();
    }, delayMs);
  }

  dispose() {
    this._disposed = true;
    this._wsShouldReconnect = false;
    this.stopWsHeartbeat();
    this.clearWsReconnectTimer();
    this.clearWebRTCTimers();
  }
}
