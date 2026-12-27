/**
 * TalkAlive Media Client:
 * - Mock mode: plays pre-baked 9-state MP4 clips when present in assets/demo-avatar/,
 *   or renders a smooth 25fps procedural 9-state avatar canvas when video clips are not yet bundled.
 * - LiveTalking GPU mode: negotiates WebRTC SDP via /api/v1/session/{id}/offer and attaches remote stream.
 */

import { WebRTCDiagnosticsController } from './ice-diagnostics.js';

const STATE_PALETTE = {
  demo_idle: { label: 'idle · 呼吸待机', labelEn: 'idle · Breathing', accent: '#38bdf8', glow: 'rgba(56,189,248,0.22)', mouth: 0.08, tilt: 0, handL: 0, handR: 0 },
  demo_welcome: { label: 'welcome · 热情欢迎', labelEn: 'welcome · Greeting', accent: '#34d399', glow: 'rgba(52,211,153,0.28)', mouth: 0.45, tilt: -0.04, handL: 0.3, handR: 0.85 },
  demo_thinking: { label: 'thinking · 思考中', labelEn: 'thinking · Pondering', accent: '#fbbf24', glow: 'rgba(251,191,36,0.28)', mouth: 0.14, tilt: 0.08, handL: 0.15, handR: 0.65 },
  demo_explain_base: { label: 'explain_base · 基础讲解', labelEn: 'explain_base · Explain', accent: '#60a5fa', glow: 'rgba(96,165,250,0.25)', mouth: 0.42, tilt: 0, handL: 0.35, handR: 0.35 },
  demo_explain_left: { label: 'explain_left · 左向讲解', labelEn: 'explain_left · Gesture Left', accent: '#818cf8', glow: 'rgba(129,140,248,0.28)', mouth: 0.44, tilt: -0.07, handL: 0.85, handR: 0.2 },
  demo_explain_right: { label: 'explain_right · 右向讲解', labelEn: 'explain_right · Gesture Right', accent: '#a78bfa', glow: 'rgba(167,139,250,0.28)', mouth: 0.44, tilt: 0.07, handL: 0.2, handR: 0.85 },
  demo_explain: { label: 'explain · 强调讲解', labelEn: 'explain · Emphasis', accent: '#f472b6', glow: 'rgba(244,114,182,0.30)', mouth: 0.55, tilt: -0.02, handL: 0.8, handR: 0.8 },
  demo_happy: { label: 'happy · 开心微笑', labelEn: 'happy · Smile', accent: '#fb7185', glow: 'rgba(251,113,133,0.32)', mouth: 0.62, tilt: -0.03, handL: 0.5, handR: 0.5 },
  demo_nod: { label: 'nod · 点头认可', labelEn: 'nod · Acknowledge', accent: '#2dd4bf', glow: 'rgba(45,212,191,0.26)', mouth: 0.28, tilt: 0, handL: 0.1, handR: 0.1 },
};

function _parseFps(raw, fallback = 25) {
  if (typeof raw === 'number' && Number.isFinite(raw) && raw > 0) return raw;
  if (typeof raw === 'string') {
    const trimmed = raw.trim();
    if (trimmed.includes('/')) {
      const [n, d] = trimmed.split('/').map(Number);
      if (Number.isFinite(n) && Number.isFinite(d) && n > 0 && d > 0) return n / d;
    }
    const parsed = Number(trimmed);
    if (Number.isFinite(parsed) && parsed > 0) return parsed;
  }
  return fallback;
}

export class TalkAliveMediaClient {
  constructor({
    videoEl,
    canvasEl,
    manifest = {},
    iceServers = [],
    lang = 'zh',
    assetBaseUrl = '/assets/demo-avatar',
    onAvatarApplied = null,
    onSpeakingEnded = null,
    onWebRTCStateChange = null,
    onIceDiagnostic = null,
    onWeakNetwork = null,
    diagnosticsConfig = null,
    disconnectedGraceMs = 4000,
  }) {
    this.videoEl = videoEl;
    this.canvasEl = canvasEl;
    this.ctx = canvasEl.getContext('2d');
    this.manifest = manifest || {};
    this.iceServers = iceServers;
    this.lang = lang === 'en' ? 'en' : 'zh';
    this.assetBaseUrl = String(assetBaseUrl || this.manifest?.asset_base_url || '/assets/demo-avatar').replace(/\/+$/, '');
    this.onAvatarApplied = typeof onAvatarApplied === 'function' ? onAvatarApplied : null;
    this.onSpeakingEnded = typeof onSpeakingEnded === 'function' ? onSpeakingEnded : null;
    this.onWebRTCStateChange = typeof onWebRTCStateChange === 'function' ? onWebRTCStateChange : null;
    this.onIceDiagnostic = typeof onIceDiagnostic === 'function' ? onIceDiagnostic : null;
    this.onWeakNetwork = typeof onWeakNetwork === 'function' ? onWeakNetwork : null;
    this._diagnostics = new WebRTCDiagnosticsController({
      ...(diagnosticsConfig || {}),
      onBlackscreenDiagnostic: (diag) => this.onIceDiagnostic?.(diag),
      onWeakNetworkChange: (weak) => this.onWeakNetwork?.(weak),
    });
    this._autoplayBlocked = false;
    this._hasRemoteDescription = false;
    this._remoteSdpHasCandidates = true;
    this.disconnectedGraceMs = Number.isFinite(disconnectedGraceMs) && disconnectedGraceMs >= 0
      ? disconnectedGraceMs
      : 4000;

    this.mode = 'mock';
    this.forceTransparent = false;
    this._authHeadersProvider = null;
    this.currentAvatarId = this.getIdleAvatarId();
    this.pendingAvatarId = null;
    this._lastSpeakingAvatarId = null;
    this._endedHandler = null;
    this._endedVideoEl = null;
    this._spokenEndedHandler = null;
    this._spokenEndedVideoEl = null;
    this._isPlayingSpokenClip = false;
    this._liveOverlayActive = false;
    this._pcCleanup = null;
    this._disconnectGraceTimer = null;
    this._closingWebRTC = false;
    this._webrtcDropNotified = false;
    this._webrtcConnectedNotified = false;
    this.soundEnabled = true;
    this._switchToken = 0;
    this._ttsToken = 0;
    this._blobCache = new Map();
    this._blobPending = new Map();
    this._layerFadeMs = 0;
    this._activeFadeCleanup = null;
    this._pendingPromoteEl = null;
    this._pendingDeactivateEl = null;

    // Double-buffered <video> pair for zero-flash mock clip transitions
    this.activeVideoEl = videoEl;
    this.standbyVideoEl = this._createStandbyVideo(videoEl);
    this._overlayVideoEl = this.standbyVideoEl;

    this.speaking = false;
    this.frame = 0;
    this.fps = _parseFps(this.manifest?.fps, 25);
    this.pc = null;
    this.rafId = null;
    this.lastDraw = 0;
    this.audioEl = new Audio();
    this.audioQueue = [];
    this.playingAudio = false;
    this._startCanvasLoop();
    this._preloadAllClips();
  }

  isAnimatedTalk() {
    return this.manifest?.lip_mode === 'animated_talk' || this.manifest?.lip_sync_required === false;
  }

  getIdleAvatarId() {
    return (
      this.manifest?.emotion_slots?.neutral?.primary ||
      this.manifest?.states?.idle?.avatar_id ||
      'demo_idle'
    );
  }

  _getThinkingAvatarId() {
    return (
      this.manifest?.emotion_slots?.thinking?.primary ||
      this.manifest?.states?.thinking?.avatar_id ||
      null
    );
  }

  _getDefaultSpeakingAvatarId() {
    return (
      this.manifest?.emotion_slots?.explain?.primary ||
      this.manifest?.states?.explain_base?.avatar_id ||
      this.manifest?.states?.explain?.avatar_id ||
      this.getIdleAvatarId()
    );
  }

  isAudioActive() {
    return this.playingAudio || this.audioQueue.length > 0;
  }

  setManifest(manifest, assetBaseUrl = null) {
    this.manifest = manifest || {};
    if (assetBaseUrl) {
      this.assetBaseUrl = String(assetBaseUrl).replace(/\/+$/, '');
    } else if (this.manifest?.asset_base_url) {
      this.assetBaseUrl = String(this.manifest.asset_base_url).replace(/\/+$/, '');
    }
    this.fps = _parseFps(this.manifest?.fps, 25);
    this._lastSpeakingAvatarId = null;
    this._preloadAllClips();
  }

  _createStandbyVideo(primaryEl) {
    if (!primaryEl || !primaryEl.parentElement) return null;
    const fit = window.getComputedStyle?.(primaryEl)?.objectFit || 'cover';
    const applyLayerStyle = (el, visible, zIndex) => {
      el.crossOrigin = 'anonymous';
      el.style.position = 'absolute';
      el.style.inset = '0';
      el.style.width = '100%';
      el.style.height = '100%';
      el.style.objectFit = fit === 'fill' ? 'cover' : fit;
      el.style.transition = 'none';
      el.style.zIndex = String(zIndex);
      el.style.opacity = visible ? '1' : '0';
      el.style.pointerEvents = 'none';
    };
    applyLayerStyle(primaryEl, true, 1);

    const standby = document.createElement('video');
    standby.className = primaryEl.className;
    standby.classList.add('hidden');
    standby.crossOrigin = 'anonymous';
    standby.autoplay = false;
    standby.playsInline = true;
    standby.muted = true;
    standby.loop = true;
    standby.preload = 'auto';
    standby.setAttribute('playsinline', '');
    standby.setAttribute('muted', '');
    standby.setAttribute('crossorigin', 'anonymous');
    applyLayerStyle(standby, false, 2);
    primaryEl.insertAdjacentElement('afterend', standby);
    return standby;
  }

  setTransitionDuration(ms = 0) {
    this._layerFadeMs = Number.isFinite(ms) && ms > 0 ? Math.round(ms) : 0;
  }

  _finalizeActiveFade({ cancelToBottom = false } = {}) {
    const cleanup = this._activeFadeCleanup;
    if (!cleanup) return;
    cleanup(cancelToBottom);
  }

  _commitLayerSwap(incoming, outgoing, token) {
    if (!incoming) return;
    if (!outgoing || incoming === outgoing) {
      incoming.style.transition = 'none';
      incoming.style.zIndex = '1';
      incoming.style.opacity = '1';
      incoming.classList.remove('hidden');
      this.canvasEl.classList.add('hidden');
      return;
    }

    // Zero-bleed z-index overlay: bottom layer stays strictly opacity=1 throughout fade
    outgoing.style.transition = 'none';
    outgoing.style.zIndex = '1';
    outgoing.style.opacity = '1';
    outgoing.classList.remove('hidden');

    incoming.style.transition = 'none';
    incoming.style.zIndex = '2';
    incoming.style.opacity = '0';
    incoming.classList.remove('hidden');
    this.canvasEl.classList.add('hidden');

    this.activeVideoEl = incoming;
    this.standbyVideoEl = outgoing;

    const fadeMs = this._layerFadeMs;
    if (fadeMs <= 0) {
      incoming.style.opacity = '1';
      outgoing.style.opacity = '0';
      outgoing.style.zIndex = '1';
      outgoing.pause();
      outgoing.muted = true;
      return;
    }

    // Commit initial opacity:0 on upper layer before starting 0->1 transition
    void incoming.offsetWidth;
    incoming.style.transition = `opacity ${fadeMs}ms ease-out`;
    incoming.style.opacity = '1';

    this._pendingPromoteEl = incoming;
    this._pendingDeactivateEl = outgoing;
    let finished = false;
    let fallbackTimer = null;

    const onTransitionEnd = (ev) => {
      if (ev && ev.propertyName && ev.propertyName !== 'opacity') return;
      finish(false);
    };

    const finish = (cancelToBottom = false) => {
      if (finished) return;
      finished = true;
      if (fallbackTimer !== null) {
        clearTimeout(fallbackTimer);
        fallbackTimer = null;
      }
      incoming.removeEventListener?.('transitionend', onTransitionEnd);
      if (this._activeFadeCleanup === finish) {
        this._activeFadeCleanup = null;
        this._pendingPromoteEl = null;
        this._pendingDeactivateEl = null;
      }

      if (cancelToBottom) {
        // Restore bottom layer as active so rapid interrupt back to it is 0ms zero-flash
        incoming.style.transition = 'none';
        incoming.style.opacity = '0';
        incoming.style.zIndex = '1';
        incoming.pause();
        incoming.muted = true;
        outgoing.style.transition = 'none';
        outgoing.style.opacity = '1';
        outgoing.style.zIndex = '1';
        this.activeVideoEl = outgoing;
        this.standbyVideoEl = incoming;
        return;
      }

      // Snap upper layer fully opaque before hiding & pausing bottom layer
      incoming.style.transition = 'none';
      incoming.style.opacity = '1';
      incoming.style.zIndex = '2';
      outgoing.style.transition = 'none';
      outgoing.style.opacity = '0';
      outgoing.style.zIndex = '1';
      if (this.mode === 'mock' && this.standbyVideoEl === outgoing) {
        outgoing.pause();
        outgoing.muted = true;
      } else if (token !== this._switchToken && this.activeVideoEl !== outgoing) {
        outgoing.pause();
        outgoing.muted = true;
      }
    };

    this._activeFadeCleanup = finish;
    incoming.addEventListener?.('transitionend', onTransitionEnd);
    fallbackTimer = setTimeout(() => finish(false), fadeMs + 40);
  }

  _preloadAllClips() {
    if (this.mode !== 'mock' || typeof fetch !== 'function') return;
    const states = this.manifest?.states || {};
    for (const entry of Object.values(states)) {
      if (!entry?.video) continue;
      const url = `${this.assetBaseUrl}/${entry.video}`;
      this._ensureClipBlob(url);
    }
  }

  _ensureClipBlob(url) {
    if (this._blobCache.has(url)) return Promise.resolve(this._blobCache.get(url));
    if (this._blobPending.has(url)) return this._blobPending.get(url);
    if (typeof fetch !== 'function') return Promise.resolve(null);
    const p = fetch(url)
      .then((resp) => (resp.ok ? resp.blob() : null))
      .then((blob) => {
        if (blob) {
          const blobUrl = URL.createObjectURL(blob);
          this._blobCache.set(url, blobUrl);
          return blobUrl;
        }
        return null;
      })
      .catch(() => null)
      .finally(() => {
        this._blobPending.delete(url);
      });
    this._blobPending.set(url, p);
    return p;
  }

  _resolvedSrc(url) {
    return this._blobCache.get(url) || url;
  }

  async _resolveReadySrc(url, token) {
    if (!url) return url;
    if (this._blobCache.has(url)) return this._blobCache.get(url);
    if (typeof fetch !== 'function') return url;
    const pending = this._blobPending.get(url) || this._ensureClipBlob(url);
    const blobUrl = await pending;
    if (token !== undefined && token !== this._switchToken) return null;
    return blobUrl || url;
  }

  _waitFirstFramePainted(videoEl, token, { timeoutMs = 12000 } = {}) {
    return new Promise((resolve) => {
      let done = false;
      let vfcId = null;
      let timer = null;
      let pollTimer = null;

      const onLoadedData = () => {
        if (done) return;
        if (token !== this._switchToken) {
          finish(false);
          return;
        }
        if (videoEl.readyState >= 2) {
          waitTwoRafs();
        }
      };

      const onError = () => {
        finish(false);
      };

      const cleanup = () => {
        if (timer !== null) {
          clearTimeout(timer);
          timer = null;
        }
        if (pollTimer !== null) {
          clearInterval(pollTimer);
          pollTimer = null;
        }
        if (vfcId !== null && typeof videoEl.cancelVideoFrameCallback === 'function') {
          try { videoEl.cancelVideoFrameCallback(vfcId); } catch {}
          vfcId = null;
        }
        videoEl.removeEventListener?.('loadeddata', onLoadedData);
        videoEl.removeEventListener?.('playing', onLoadedData);
        videoEl.removeEventListener?.('error', onError);
      };

      const finish = (ok) => {
        if (done) return;
        done = true;
        cleanup();
        resolve(Boolean(ok) && token === this._switchToken);
      };

      const waitTwoRafs = () => {
        if (done) return;
        if (token !== this._switchToken) {
          finish(false);
          return;
        }
        if (typeof requestAnimationFrame === 'function') {
          requestAnimationFrame(() => {
            if (done) return;
            requestAnimationFrame(() => finish(videoEl.readyState >= 2));
          });
        } else {
          finish(videoEl.readyState >= 2);
        }
      };

      if (token !== this._switchToken) {
        resolve(false);
        return;
      }

      // Guard against stale tokens promptly without ever blind-switching an undecoded frame
      pollTimer = setInterval(() => {
        if (token !== this._switchToken) {
          finish(false);
        }
      }, 60);

      timer = setTimeout(() => {
        // Hard safety fallback (12s): only allow swap if a frame is actually decoded
        finish(videoEl.readyState >= 2);
      }, timeoutMs);

      videoEl.addEventListener?.('error', onError, { once: true });

      if (typeof videoEl.requestVideoFrameCallback === 'function') {
        const onFrame = () => {
          vfcId = null;
          if (done) return;
          if (token !== this._switchToken) {
            finish(false);
            return;
          }
          if (videoEl.readyState >= 2) {
            finish(true);
          } else {
            vfcId = videoEl.requestVideoFrameCallback(onFrame);
          }
        };
        vfcId = videoEl.requestVideoFrameCallback(onFrame);
        videoEl.addEventListener?.('loadeddata', onLoadedData, { once: true });
      } else if (videoEl.readyState >= 2) {
        waitTwoRafs();
      } else {
        videoEl.addEventListener?.('loadeddata', onLoadedData, { once: true });
        videoEl.addEventListener?.('playing', onLoadedData, { once: true });
      }
    });
  }

  _stageStandbyClip(avatarId) {
    const standby = this.standbyVideoEl;
    if (!standby || this.mode !== 'mock') return;
    if (this._activeFadeCleanup) return;
    const rawUrl = this._videoForAvatar(avatarId);
    if (!rawUrl) return;
    const src = this._resolvedSrc(rawUrl);
    standby.classList.remove('hidden');
    standby.style.transition = 'none';
    standby.style.zIndex = '2';
    standby.style.opacity = '0';
    standby.muted = true;
    standby.loop = true;
    if (standby.dataset.rawSrc !== rawUrl) {
      standby.dataset.rawSrc = rawUrl;
      standby.src = src;
      standby.load();
    } else {
      try {
        standby.currentTime = 0;
      } catch {
        // ignore seek error before metadata
      }
    }
  }

  _clearPendingMockSwitch() {
    this.pendingAvatarId = null;
    if (this._endedHandler && this._endedVideoEl) {
      this._endedVideoEl.removeEventListener('ended', this._endedHandler);
      this._endedHandler = null;
      this._endedVideoEl = null;
    }
    if (this._spokenEndedHandler && this._spokenEndedVideoEl) {
      this._spokenEndedVideoEl.removeEventListener('ended', this._spokenEndedHandler);
      this._spokenEndedHandler = null;
      this._spokenEndedVideoEl = null;
    }
  }

  _getLiveOverlayVideoEl({ createIfMissing = true } = {}) {
    if (this._overlayVideoEl && this._overlayVideoEl !== this.videoEl) {
      return this._overlayVideoEl;
    }
    if (this.standbyVideoEl && this.standbyVideoEl !== this.videoEl) {
      this._overlayVideoEl = this.standbyVideoEl;
      return this.standbyVideoEl;
    }
    if (this.activeVideoEl && this.activeVideoEl !== this.videoEl) {
      this._overlayVideoEl = this.activeVideoEl;
      return this.activeVideoEl;
    }
    if (createIfMissing && this.videoEl?.parentElement) {
      const created = this._createStandbyVideo(this.videoEl);
      this._overlayVideoEl = created;
      this.standbyVideoEl = created;
      return created;
    }
    return null;
  }

  setSoundEnabled(enabled) {
    this.soundEnabled = Boolean(enabled);
    if (this.mode === 'livetalking') {
      if (this._liveOverlayActive) {
        const overlay = this._getLiveOverlayVideoEl({ createIfMissing: false });
        if (overlay) overlay.muted = !this.soundEnabled;
        if (this.videoEl) this.videoEl.muted = true;
      } else if (this.videoEl) {
        this.videoEl.muted = !this.soundEnabled;
      }
      return;
    }
    if (this._isPlayingSpokenClip && this.activeVideoEl) {
      this.activeVideoEl.muted = !this.soundEnabled;
    }
  }

  preloadUrls(urls) {
    if (!Array.isArray(urls)) return;
    for (const url of urls) {
      if (url) this._ensureClipBlob(url);
    }
  }

  stopSpokenClip({ snapToIdle = false, restoreLive } = {}) {
    this._clearPendingMockSwitch();
    this._isPlayingSpokenClip = false;
    this._switchToken += 1;
    if (this.mode === 'livetalking') {
      const wasOverlayActive = this._liveOverlayActive;
      this._liveOverlayActive = false;
      const shouldRestoreLive = restoreLive === undefined ? wasOverlayActive : Boolean(restoreLive);
      const overlay = this._getLiveOverlayVideoEl({ createIfMissing: false });
      if (overlay) {
        overlay.onerror = null;
        overlay.pause();
        overlay.muted = true;
        overlay.style.transition = 'none';
        overlay.style.opacity = '0';
        overlay.style.zIndex = '1';
        overlay.classList.add('hidden');
        this.standbyVideoEl = overlay;
      }
      this.activeVideoEl = this.videoEl;
      if (shouldRestoreLive && this.videoEl) {
        this.videoEl.classList.remove('hidden');
        this.videoEl.style.transition = 'none';
        this.videoEl.style.zIndex = '2';
        this.videoEl.style.opacity = '1';
        this.videoEl.muted = !this.soundEnabled;
        if (this.videoEl.paused) {
          this.videoEl.play?.().catch?.(() => {});
        }
        this.canvasEl?.classList.add('hidden');
      }
      return;
    }
    if (this.activeVideoEl) {
      this.activeVideoEl.muted = true;
    }
    if (this.standbyVideoEl) {
      this.standbyVideoEl.muted = true;
    }
    if (snapToIdle && this.mode === 'mock') {
      this._applyMockAvatarNow(this.getIdleAvatarId());
    }
  }

  _playLiveOverlaySpokenClip(clipUrl, { avatarId = null, onEnded = null, onError = null, onMutedFallback = null } = {}) {
    const overlay = this._getLiveOverlayVideoEl({ createIfMissing: true });
    if (!overlay || !this.videoEl) {
      onError?.();
      return;
    }
    this._clearPendingMockSwitch();
    this._finalizeActiveFade({ cancelToBottom: false });

    if (avatarId) this.currentAvatarId = avatarId;
    this._isPlayingSpokenClip = true;
    this._liveOverlayActive = true;
    const token = ++this._switchToken;

    // Keep live WebRTC <video> running underneath (srcObject intact) and muted to avoid audio bleed
    this.videoEl.muted = true;
    this.videoEl.classList.remove('hidden');
    this.videoEl.style.transition = 'none';
    this.videoEl.style.zIndex = '1';
    this.videoEl.style.opacity = '1';

    // Stage local showcase MP4 on top overlay <video> without swapping standby onto videoEl
    this.standbyVideoEl = overlay;
    overlay.classList.remove('hidden');
    overlay.style.transition = 'none';
    overlay.style.zIndex = '2';
    overlay.style.opacity = '0';
    overlay.loop = false;
    overlay.muted = !this.soundEnabled;

    const startOverlay = async () => {
      const src = await this._resolveReadySrc(clipUrl, token);
      if (!src || token !== this._switchToken || this.mode !== 'livetalking') return;

      overlay.onerror = () => {
        if (token === this._switchToken) {
          this._isPlayingSpokenClip = false;
          overlay.pause();
          overlay.muted = true;
          overlay.style.opacity = '0';
          this.activeVideoEl = this.videoEl;
          onError?.();
        }
      };

      const isSameLoaded = overlay.dataset.rawSrc === clipUrl && overlay.src === src && overlay.readyState >= 2;
      if (isSameLoaded) {
        try {
          overlay.currentTime = 0;
        } catch {
          // ignore seek errors
        }
      } else {
        overlay.dataset.rawSrc = clipUrl;
        overlay.dataset.src = clipUrl;
        overlay.src = src;
      }

      try {
        await overlay.play();
      } catch {
        const hadSoundWanted = this.soundEnabled && !overlay.muted;
        overlay.muted = true;
        try {
          await overlay.play();
          if (hadSoundWanted && token === this._switchToken) {
            onMutedFallback?.();
          }
        } catch {
          overlay.pause();
          overlay.muted = true;
          overlay.style.opacity = '0';
          if (token === this._switchToken) {
            this._isPlayingSpokenClip = false;
            this.activeVideoEl = this.videoEl;
            onError?.();
          }
          return;
        }
      }

      if (token !== this._switchToken || this.mode !== 'livetalking') {
        overlay.pause();
        overlay.muted = true;
        overlay.style.opacity = '0';
        return;
      }

      const ok = await this._waitFirstFramePainted(overlay, token);
      if (!ok || token !== this._switchToken || this.mode !== 'livetalking') {
        overlay.pause();
        overlay.muted = true;
        overlay.style.opacity = '0';
        if (token === this._switchToken) {
          this._isPlayingSpokenClip = false;
          this.activeVideoEl = this.videoEl;
          onError?.();
        }
        return;
      }

      overlay.style.transition = 'none';
      overlay.style.zIndex = '2';
      overlay.style.opacity = '1';
      overlay.classList.remove('hidden');
      this.canvasEl?.classList.add('hidden');
      this.activeVideoEl = overlay;

      this._spokenEndedVideoEl = overlay;
      this._spokenEndedHandler = () => {
        if (token !== this._switchToken) return;
        this._spokenEndedHandler = null;
        this._spokenEndedVideoEl = null;
        this._isPlayingSpokenClip = false;
        onEnded?.();
      };
      overlay.addEventListener('ended', this._spokenEndedHandler, { once: true });
      if (avatarId) this.onAvatarApplied?.(avatarId);
    };

    void startOverlay();
  }

  playSpokenClip(clipUrl, { avatarId = null, onEnded = null, onError = null, onMutedFallback = null } = {}) {
    if (!clipUrl) {
      onError?.();
      return;
    }
    if (this.mode === 'livetalking') {
      this._playLiveOverlaySpokenClip(clipUrl, { avatarId, onEnded, onError, onMutedFallback });
      return;
    }
    if (this.mode !== 'mock') {
      onError?.();
      return;
    }
    this._clearPendingMockSwitch();
    // If an upper-layer fade is mid-flight, snap it opaque before recycling bottom layer
    this._finalizeActiveFade({ cancelToBottom: false });

    if (avatarId) this.currentAvatarId = avatarId;
    this._isPlayingSpokenClip = true;
    const token = ++this._switchToken;
    const active = this.activeVideoEl;
    const standby = this.standbyVideoEl || active;

    // Keep previous bottom layer fully opaque and visible (silence audio immediately)
    if (active && active !== standby) {
      active.muted = true;
      active.style.transition = 'none';
      active.style.zIndex = '1';
      active.style.opacity = '1';
    }

    standby.classList.remove('hidden');
    if (standby !== active) {
      standby.style.transition = 'none';
      standby.style.zIndex = '2';
      standby.style.opacity = '0';
    }
    standby.loop = false;
    standby.muted = !this.soundEnabled;

    const startAndSwap = async () => {
      const src = await this._resolveReadySrc(clipUrl, token);
      if (!src || token !== this._switchToken || this.mode !== 'mock') return;

      standby.onerror = () => {
        if (token === this._switchToken) {
          this._isPlayingSpokenClip = false;
          onError?.();
        }
      };

      const isSameLoaded = standby.dataset.rawSrc === clipUrl && standby.src === src && standby.readyState >= 2;
      if (isSameLoaded) {
        try {
          standby.currentTime = 0;
        } catch {
          // ignore seek errors
        }
      } else {
        standby.dataset.rawSrc = clipUrl;
        standby.dataset.src = clipUrl;
        standby.src = src;
      }

      try {
        await standby.play();
      } catch {
        // Autoplay with audio blocked: retry muted so lip-sync video still plays
        const hadSoundWanted = this.soundEnabled && !standby.muted;
        standby.muted = true;
        try {
          await standby.play();
          if (hadSoundWanted && token === this._switchToken) {
            onMutedFallback?.();
          }
        } catch {
          if (token === this._switchToken) {
            this._isPlayingSpokenClip = false;
            onError?.();
          }
          return;
        }
      }
      const ok = await this._waitFirstFramePainted(standby, token);
      if (!ok || this.mode !== 'mock') {
        standby.pause();
        standby.muted = true;
        if (token === this._switchToken) {
          this._isPlayingSpokenClip = false;
          onError?.();
        }
        return;
      }

      this._commitLayerSwap(standby, active, token);

      this._spokenEndedVideoEl = standby;
      this._spokenEndedHandler = () => {
        if (token !== this._switchToken) return;
        this._spokenEndedHandler = null;
        this._spokenEndedVideoEl = null;
        this._isPlayingSpokenClip = false;
        onEnded?.();
      };
      standby.addEventListener('ended', this._spokenEndedHandler, { once: true });
      if (avatarId) this.onAvatarApplied?.(avatarId);
    };

    void startAndSwap();
  }

  _applyMockAvatarNow(avatarId) {
    this._clearPendingMockSwitch();
    this._isPlayingSpokenClip = false;
    if (this.activeVideoEl) this.activeVideoEl.muted = true;
    this.currentAvatarId = avatarId;
    const rawUrl = this._videoForAvatar(avatarId);
    const token = ++this._switchToken;

    if (rawUrl && this.mode === 'mock') {
      // If a fade was in flight back to the target URL on bottom layer, cancel instantly to bottom
      if (this._activeFadeCleanup && this._pendingDeactivateEl?.dataset?.rawSrc === rawUrl) {
        this._finalizeActiveFade({ cancelToBottom: true });
      } else {
        this._finalizeActiveFade({ cancelToBottom: false });
      }

      const active = this.activeVideoEl;
      const standby = this.standbyVideoEl;

      // Fast path: already displaying this exact clip on the active layer
      if (!active.classList.contains('hidden') && active.dataset.rawSrc === rawUrl) {
        active.loop = true;
        active.muted = true;
        active.style.transition = 'none';
        active.style.zIndex = '1';
        active.style.opacity = '1';
        if (standby && standby !== active) {
          standby.style.transition = 'none';
          standby.style.zIndex = '2';
          standby.style.opacity = '0';
          standby.pause();
          standby.muted = true;
        }
        if (active.paused || active.ended) {
          active.play().catch(() => {});
        }
        this.onAvatarApplied?.(avatarId);
        return;
      }

      // Initial load (no visible clip yet) or no standby element: load directly into active
      const hasVisibleActive =
        !active.classList.contains('hidden') &&
        Boolean(active.dataset.rawSrc) &&
        active.readyState >= 2;

      if (!standby || !hasVisibleActive) {
        active.classList.remove('hidden');
        this.canvasEl.classList.add('hidden');
        active.style.transition = 'none';
        active.style.zIndex = '1';
        active.style.opacity = '1';
        active.loop = true;
        active.muted = true;
        active.dataset.rawSrc = rawUrl;
        active.dataset.src = rawUrl;
        active.onerror = () => {
          if (this.mode === 'mock' && token === this._switchToken) {
            active.classList.add('hidden');
            if (standby) standby.classList.add('hidden');
            this.canvasEl.classList.remove('hidden');
          }
        };
        active.src = this._resolvedSrc(rawUrl);
        active.play().catch(() => {});
        this.onAvatarApplied?.(avatarId);
        return;
      }

      // Keep active layer strictly opaque on z-index 1 while standby decodes on z-index 2
      active.style.transition = 'none';
      active.style.zIndex = '1';
      active.style.opacity = '1';

      standby.classList.remove('hidden');
      standby.style.transition = 'none';
      standby.style.zIndex = '2';
      standby.style.opacity = '0';
      standby.loop = true;
      standby.muted = true;

      const startAndSwap = async () => {
        const src = await this._resolveReadySrc(rawUrl, token);
        if (!src || token !== this._switchToken || this.mode !== 'mock') return;

        standby.onerror = () => {
          if (this.mode === 'mock' && token === this._switchToken) {
            // Keep active layer visible if possible; only fall back to canvas if nothing plays
            standby.style.opacity = '0';
            standby.pause();
            if (active.readyState < 2) {
              standby.classList.add('hidden');
              active.classList.add('hidden');
              this.canvasEl.classList.remove('hidden');
            }
          }
        };

        const isSameLoaded = standby.dataset.rawSrc === rawUrl && standby.src === src && standby.readyState >= 2;
        if (!isSameLoaded) {
          standby.dataset.rawSrc = rawUrl;
          standby.dataset.src = rawUrl;
          standby.src = src;
        } else {
          try {
            standby.currentTime = 0;
          } catch {
            // ignore
          }
        }

        try {
          await standby.play();
        } catch {
          // autoplay policy fallback handled gracefully
        }
        const ok = await this._waitFirstFramePainted(standby, token);
        if (!ok || this.mode !== 'mock') {
          standby.pause();
          return;
        }

        this._commitLayerSwap(standby, active, token);
      };

      void startAndSwap();
    } else if (this.mode === 'mock') {
      this._finalizeActiveFade({ cancelToBottom: false });
      this.activeVideoEl.classList.add('hidden');
      if (this.standbyVideoEl) this.standbyVideoEl.classList.add('hidden');
      this.canvasEl.classList.remove('hidden');
    }
    this.onAvatarApplied?.(avatarId);
  }

  _videoForAvatar(avatarId) {
    const states = this.manifest?.states || {};
    for (const entry of Object.values(states)) {
      if (entry.avatar_id === avatarId && entry.video) {
        return `${this.assetBaseUrl}/${entry.video}`;
      }
    }
    return null;
  }

  setLang(lang) {
    this.lang = lang === 'en' ? 'en' : 'zh';
  }

  setSpeaking(isSpeaking) {
    this.speaking = Boolean(isSpeaking);
  }

  setMockAvatar(avatarId, { immediate = true } = {}) {
    if (this.mode !== 'mock') {
      this._clearPendingMockSwitch();
      this.currentAvatarId = avatarId;
      return;
    }

    const idleId = this.getIdleAvatarId();
    const thinkingId = this._getThinkingAvatarId();
    if (avatarId && avatarId !== idleId && avatarId !== thinkingId) {
      this._lastSpeakingAvatarId = avatarId;
    }

    let effectiveImmediate = Boolean(immediate);
    if (this.isAnimatedTalk() && avatarId === idleId) {
      if (!effectiveImmediate && this.isAudioActive()) {
        // Keep talking state active while TTS audio is still playing; onended will snap to idle.
        return;
      }
      if (!this.isAudioActive()) {
        // Never leave a talking clip flapping its mouth silently until the loop ends.
        effectiveImmediate = true;
      }
    }

    const active = this.activeVideoEl;

    if (!effectiveImmediate && avatarId === this.currentAvatarId) {
      this._clearPendingMockSwitch();
      active.loop = true;
      return;
    }

    const canWaitForClipEnd =
      !effectiveImmediate &&
      this._videoForAvatar(avatarId) &&
      !active.classList.contains('hidden') &&
      !active.paused &&
      !active.ended &&
      Number.isFinite(active.duration) &&
      active.duration > 0.5 &&
      active.duration - active.currentTime > 0.12;

    if (canWaitForClipEnd) {
      this._clearPendingMockSwitch();
      this.pendingAvatarId = avatarId;
      active.loop = false;
      // Pre-stage the next clip into standby while the current 4s clip finishes playing
      this._stageStandbyClip(avatarId);
      this._endedVideoEl = active;
      this._endedHandler = () => {
        const nextId = this.pendingAvatarId;
        this._clearPendingMockSwitch();
        if (nextId && this.mode === 'mock') {
          this._applyMockAvatarNow(nextId);
        }
      };
      active.addEventListener('ended', this._endedHandler, { once: true });
      return;
    }

    this._applyMockAvatarNow(avatarId);
  }

  _snapAnimatedTalkToIdleIfNeeded({ notify = false } = {}) {
    if (this.mode !== 'mock' || !this.isAnimatedTalk() || this._isPlayingSpokenClip) {
      if (notify) this.onSpeakingEnded?.();
      return;
    }
    const idleId = this.getIdleAvatarId();
    if (this.currentAvatarId !== idleId || this.pendingAvatarId !== null) {
      this._applyMockAvatarNow(idleId);
    }
    if (notify) this.onSpeakingEnded?.();
  }

  async playTTSPreview(text, enabled = true, opts = {}) {
    if (!enabled || !text?.trim()) {
      if (!this.isAudioActive()) {
        this._snapAnimatedTalkToIdleIfNeeded({ notify: true });
      }
      return false;
    }
    const token = ++this._ttsToken;
    const payload = { text };
    if (opts && typeof opts === 'object') {
      if (opts.roleId) payload.role_id = String(opts.roleId);
      if (opts.voiceId) payload.voice_id = String(opts.voiceId);
      if (opts.provider) payload.provider = String(opts.provider);
      if (opts.voice) payload.voice = String(opts.voice);
    }
    try {
      const extraHeaders = (opts && typeof opts.headers === 'object' && opts.headers) ? opts.headers : {};
      const resp = await fetch('/api/v1/tts/preview', {
        method: 'POST',
        credentials: 'same-origin',
        headers: this._buildAuthHeaders({ 'Content-Type': 'application/json', ...extraHeaders }),
        body: JSON.stringify(payload),
      });
      if (token !== this._ttsToken) return false;
      if (!resp.ok || resp.status === 204) {
        if (!this.isAudioActive()) {
          this._snapAnimatedTalkToIdleIfNeeded({ notify: true });
        }
        return false;
      }
      const blob = await resp.blob();
      if (token !== this._ttsToken) return false;
      const url = URL.createObjectURL(blob);
      this.audioQueue.push(url);
      this._drainAudioQueue();
      return true;
    } catch {
      // Offline or Edge-TTS unreachable: degrade gracefully to silent subtitles
      if (token === this._ttsToken && !this.isAudioActive()) {
        this._snapAnimatedTalkToIdleIfNeeded({ notify: true });
      }
      return false;
    }
  }

  _drainAudioQueue() {
    if (this.playingAudio || !this.audioQueue.length) return;
    const nextUrl = this.audioQueue.shift();
    this.playingAudio = true;
    this.setSpeaking(true);
    if (this.mode === 'mock' && this.isAnimatedTalk() && !this._isPlayingSpokenClip) {
      const idleId = this.getIdleAvatarId();
      if (this.currentAvatarId === idleId) {
        const talkId = this._lastSpeakingAvatarId || this._getDefaultSpeakingAvatarId();
        if (talkId && talkId !== idleId) {
          this.setMockAvatar(talkId, { immediate: true });
        }
      }
    }
    this.audioEl.src = nextUrl;
    const finishItem = () => {
      URL.revokeObjectURL(nextUrl);
      this.playingAudio = false;
      if (!this.audioQueue.length) {
        this.setSpeaking(false);
        this._snapAnimatedTalkToIdleIfNeeded({ notify: true });
        return;
      }
      this._drainAudioQueue();
    };
    this.audioEl.onended = finishItem;
    this.audioEl.onerror = finishItem;
    this.audioEl.play().catch(() => {
      finishItem();
    });
  }

  stopAudio() {
    this._ttsToken += 1;
    this.audioEl.pause();
    this.audioEl.currentTime = 0;
    while (this.audioQueue.length) {
      URL.revokeObjectURL(this.audioQueue.shift());
    }
    this.playingAudio = false;
    this.setSpeaking(false);
    this._snapAnimatedTalkToIdleIfNeeded({ notify: false });
  }

  _clearDisconnectGraceTimer() {
    if (this._disconnectGraceTimer !== null) {
      clearTimeout(this._disconnectGraceTimer);
      this._disconnectGraceTimer = null;
    }
  }

  _resetVideoToMock({ snapToIdle = false } = {}) {
    this._liveOverlayActive = false;
    this._isPlayingSpokenClip = false;
    this._clearPendingMockSwitch();
    this._switchToken += 1;
    const overlay = this._getLiveOverlayVideoEl({ createIfMissing: false });
    if (overlay) {
      overlay.onerror = null;
      overlay.pause();
      overlay.muted = true;
      overlay.style.transition = 'none';
      overlay.style.opacity = '0';
      overlay.classList.add('hidden');
      this.standbyVideoEl = overlay;
    }
    this.videoEl.srcObject = null;
    delete this.videoEl.dataset.src;
    delete this.videoEl.dataset.rawSrc;
    this.activeVideoEl = this.videoEl;
    this.mode = 'mock';
    const targetAvatar = snapToIdle ? this.getIdleAvatarId() : this.currentAvatarId;
    this.setMockAvatar(targetAvatar, { immediate: Boolean(snapToIdle) });
  }

  _handleUnexpectedWebRTCDrop(pc, info) {
    if (this.pc !== pc || this._closingWebRTC || this._webrtcDropNotified) return;
    this._webrtcDropNotified = true;
    this._closingWebRTC = true;
    try {
      this._diagnostics.stop();
      this._clearDisconnectGraceTimer();
      const cleanup = this._pcCleanup;
      this._pcCleanup = null;
      if (cleanup) cleanup();
      this.pc = null;
      try {
        pc.close();
      } catch {
        // ignore close error on already-failed peer connection
      }
      this._resetVideoToMock({ snapToIdle: true });
    } finally {
      this._closingWebRTC = false;
    }
    this.onWebRTCStateChange?.({ ...info, unexpected: true });
  }

  /** Apply the authenticated ICE list from POST /api/v1/session (carries TURN credentials in public token mode). */
  setIceServers(iceServers) {
    if (Array.isArray(iceServers) && iceServers.length > 0) {
      this.iceServers = iceServers;
    }
  }

  async connectWebRTC(sessionId) {
    this.disconnectWebRTC({ reason: 'reconnect_reset', silent: true });
    this.mode = 'livetalking';
    const pc = new RTCPeerConnection({ iceServers: this.iceServers });
    this.pc = pc;
    this._webrtcDropNotified = false;
    this._webrtcConnectedNotified = false;
    this._autoplayBlocked = false;
    this._hasRemoteDescription = false;
    this._remoteSdpHasCandidates = true;

    let inGraceWait = false;
    const handlePeerStateChange = () => {
      if (this.pc !== pc || this._closingWebRTC) return;
      const connState = pc.connectionState || '';
      const iceState = pc.iceConnectionState || '';

      if (connState === 'failed' || connState === 'closed' || iceState === 'failed' || iceState === 'closed') {
        inGraceWait = false;
        this._clearDisconnectGraceTimer();
        const dropState = (connState === 'closed' || iceState === 'closed') ? 'closed' : 'failed';
        this._handleUnexpectedWebRTCDrop(pc, {
          state: dropState,
          connectionState: connState,
          iceConnectionState: iceState,
          reason: 'stream_lost',
        });
        return;
      }

      if (connState === 'connected' || iceState === 'connected' || iceState === 'completed') {
        this._clearDisconnectGraceTimer();
        if (!this._webrtcConnectedNotified || inGraceWait) {
          const reason = inGraceWait ? 'recovered' : 'connected';
          inGraceWait = false;
          this._webrtcConnectedNotified = true;
          this.onWebRTCStateChange?.({
            state: 'connected',
            connectionState: connState,
            iceConnectionState: iceState,
            reason,
            unexpected: false,
          });
        }
        return;
      }

      if (connState === 'disconnected' || iceState === 'disconnected') {
        if (this._disconnectGraceTimer === null) {
          inGraceWait = true;
          this.onWebRTCStateChange?.({
            state: 'disconnected',
            connectionState: connState,
            iceConnectionState: iceState,
            reason: 'grace_wait',
            unexpected: false,
          });
          this._disconnectGraceTimer = setTimeout(() => {
            this._disconnectGraceTimer = null;
            if (this.pc !== pc || this._closingWebRTC) return;
            const curConn = pc.connectionState || '';
            const curIce = pc.iceConnectionState || '';
            if (curConn === 'connected' || curIce === 'connected' || curIce === 'completed') {
              inGraceWait = false;
              this._webrtcConnectedNotified = true;
              this.onWebRTCStateChange?.({
                state: 'connected',
                connectionState: curConn,
                iceConnectionState: curIce,
                reason: 'recovered',
                unexpected: false,
              });
              return;
            }
            inGraceWait = false;
            this._handleUnexpectedWebRTCDrop(pc, {
              state: 'disconnected_timeout',
              connectionState: curConn,
              iceConnectionState: curIce,
              reason: 'disconnected_timeout',
            });
          }, this.disconnectedGraceMs);
        }
      }
    };

    pc.addEventListener?.('connectionstatechange', handlePeerStateChange);
    pc.addEventListener?.('iceconnectionstatechange', handlePeerStateChange);
    this._pcCleanup = () => {
      pc.removeEventListener?.('connectionstatechange', handlePeerStateChange);
      pc.removeEventListener?.('iceconnectionstatechange', handlePeerStateChange);
      pc.ontrack = null;
    };

    pc.addTransceiver('video', { direction: 'recvonly' });
    pc.addTransceiver('audio', { direction: 'recvonly' });

    pc.ontrack = (event) => {
      if (this.pc !== pc || this._closingWebRTC) return;
      if (event.streams && event.streams[0]) {
        this._clearPendingMockSwitch();
        this._finalizeActiveFade({ cancelToBottom: false });
        this._isPlayingSpokenClip = false;
        this._liveOverlayActive = false;
        this._switchToken += 1;
        const overlay = this._getLiveOverlayVideoEl({ createIfMissing: false });
        if (overlay) {
          overlay.onerror = null;
          overlay.pause();
          overlay.muted = true;
          overlay.classList.add('hidden');
          overlay.style.transition = 'none';
          overlay.style.opacity = '0';
          overlay.style.zIndex = '1';
          this.standbyVideoEl = overlay;
        }
        this.activeVideoEl = this.videoEl;
        delete this.videoEl.dataset.src;
        delete this.videoEl.dataset.rawSrc;
        this.videoEl.onerror = null;
        this.videoEl.loop = false;
        this.videoEl.muted = !this.soundEnabled;
        this.videoEl.style.transition = 'none';
        this.videoEl.style.zIndex = '2';
        this.videoEl.style.opacity = '1';
        this.videoEl.srcObject = event.streams[0];
        this.videoEl.classList.remove('hidden');
        this.canvasEl.classList.add('hidden');
        this._autoplayBlocked = false;
        this.videoEl.play().catch(() => {
          this._autoplayBlocked = true;
        });
        if (!this._webrtcConnectedNotified) {
          this._webrtcConnectedNotified = true;
          this.onWebRTCStateChange?.({
            state: 'connected',
            connectionState: pc.connectionState || 'connected',
            iceConnectionState: pc.iceConnectionState || 'connected',
            reason: 'track_attached',
            unexpected: false,
          });
        }
      }
    };

    const abortIfStale = () => {
      if (this.pc === pc) return;
      try {
        pc.removeEventListener?.('connectionstatechange', handlePeerStateChange);
        pc.removeEventListener?.('iceconnectionstatechange', handlePeerStateChange);
        pc.ontrack = null;
        pc.close();
      } catch {
        // ignore cleanup error
      }
      const err = new Error('WebRTC connection superseded');
      err.name = 'AbortError';
      throw err;
    };

    try {
      const offer = await pc.createOffer();
      abortIfStale();
      await pc.setLocalDescription(offer);
      abortIfStale();
      await new Promise((resolve) => {
        if (pc.iceGatheringState === 'complete') return resolve();
        const timer = setTimeout(resolve, 2000);
        const onGather = () => {
          if (pc.iceGatheringState === 'complete') {
            clearTimeout(timer);
            pc.removeEventListener?.('icegatheringstatechange', onGather);
            resolve();
          }
        };
        pc.addEventListener('icegatheringstatechange', onGather);
      });
      abortIfStale();

      const offerBody = { type: 'offer', sdp: pc.localDescription.sdp };
      if (this.currentAvatarId) offerBody.avatar_id = this.currentAvatarId;
      const resp = await fetch(`/api/v1/session/${encodeURIComponent(sessionId)}/offer`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(offerBody),
      });
      abortIfStale();
      if (!resp.ok) {
        const err = new Error(`WebRTC /offer failed (${resp.status})`);
        err.status = resp.status;
        throw err;
      }
      const answer = await resp.json();
      abortIfStale();
      this._remoteSdpHasCandidates = typeof answer?.sdp === 'string' && /a=candidate:/i.test(answer.sdp);
      await pc.setRemoteDescription({ type: 'answer', sdp: answer.sdp });
      abortIfStale();
      this._hasRemoteDescription = true;
      this._diagnostics.startConnectWatch({
        pc,
        videoEl: this.videoEl,
        iceServers: this.iceServers,
        hasRemoteDescription: () => this._hasRemoteDescription,
        remoteSdpHasCandidates: () => this._remoteSdpHasCandidates,
        isAutoplayBlocked: () => this._autoplayBlocked,
      });
      return answer;
    } catch (err) {
      if (err?.name !== 'AbortError') {
        this._diagnostics.reportOfferFailure(err, {
          iceServers: this.iceServers,
          videoEl: this.videoEl,
        });
      }
      if (this.pc === pc) {
        this.disconnectWebRTC({ reason: 'connect_failed', silent: true });
      }
      throw err;
    }
  }

  async resumePlayback() {
    const target = this.mode === 'livetalking' ? this.videoEl : (this.activeVideoEl || this.videoEl);
    if (!target || typeof target.play !== 'function') return false;
    target.muted = !this.soundEnabled;
    try {
      await target.play();
      this._autoplayBlocked = false;
      return true;
    } catch {
      target.muted = true;
      try {
        await target.play();
        this._autoplayBlocked = false;
        return true;
      } catch {
        this._autoplayBlocked = true;
        return false;
      }
    }
  }

  getActiveVideoTransition() {
    const outgoing = this._pendingDeactivateEl;
    const incoming = this._pendingPromoteEl;
    if (incoming && outgoing && incoming !== outgoing) {
      const op = parseFloat(window.getComputedStyle?.(incoming)?.opacity || '1');
      if (Number.isFinite(op) && op < 0.999) {
        return { texA: outgoing, texB: incoming, fadeAlpha: Math.max(0, Math.min(1, op)) };
      }
    }
    return { texA: this.activeVideoEl || this.videoEl, texB: null, fadeAlpha: 0 };
  }

  disconnectWebRTC({ reason = 'manual', silent = false, snapToIdle = false } = {}) {
    this._closingWebRTC = true;
    try {
      this._diagnostics.stop();
      this._clearDisconnectGraceTimer();
      const cleanup = this._pcCleanup;
      this._pcCleanup = null;
      if (cleanup) cleanup();

      const oldPc = this.pc;
      this.pc = null;
      if (oldPc) {
        try {
          oldPc.close();
        } catch {
          // ignore close errors
        }
      }
      this._resetVideoToMock({ snapToIdle });
    } finally {
      this._closingWebRTC = false;
    }
    if (!silent && reason !== 'reconnect_reset') {
      this.onWebRTCStateChange?.({
        state: 'disconnected',
        connectionState: 'closed',
        iceConnectionState: 'closed',
        reason,
        unexpected: false,
      });
    }
  }

  _startCanvasLoop() {
    const step = (ts) => {
      this.rafId = requestAnimationFrame(step);
      const frameMs = 1000 / Math.max(1, this.fps || 25);
      if (ts - this.lastDraw < frameMs) return;
      this.lastDraw = ts;
      this.frame = (this.frame + 1) % 100;
      if (this.mode === 'mock' && !this.canvasEl.classList.contains('hidden')) {
        this._drawMockAvatar(ts / 1000);
      }
    };
    this.rafId = requestAnimationFrame(step);
  }

  setAuthHeadersProvider(fn) {
    this._authHeadersProvider = typeof fn === 'function' ? fn : null;
  }

  _buildAuthHeaders(extra = {}) {
    const provided = this._authHeadersProvider ? (this._authHeadersProvider() || {}) : {};
    return { ...provided, ...extra };
  }

  setForceTransparent(enabled) {
    this.forceTransparent = Boolean(enabled);
  }

  _drawMockAvatar(t) {
    const ctx = this.ctx;
    const w = this.canvasEl.width;
    const h = this.canvasEl.height;
    if (this.forceTransparent) {
      ctx.clearRect(0, 0, w, h);
      return;
    }
    const id = this.currentAvatarId || 'demo_idle';
    const isThinking = id.includes('thinking');
    const isIdle = id.includes('idle') || id.includes('neutral');
    const isSpeaking = this.speaking || (!isIdle && !isThinking);

    // Light frosted precision background (#FAFAFC -> #F2F2F5)
    const bg = ctx.createLinearGradient(0, 0, 0, h);
    bg.addColorStop(0, '#FAFAFC');
    bg.addColorStop(1, '#F2F2F5');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    const cx = w / 2;
    const cy = h * 0.48;
    const glow = ctx.createRadialGradient(cx, cy, 12, cx, cy, Math.max(w, h) * 0.42);
    glow.addColorStop(0, 'rgba(255,255,255,0.65)');
    glow.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, w, h);

    // Plan B 5-bar rounded waveform (talkalive-mark.svg viewBox 64x64 proportions)
    const targetMarkW = Math.min(128, Math.max(96, w * 0.22));
    const scale = targetMarkW / 64;
    const barW = 7.2 * scale;
    const barRx = 2.4 * scale;
    const barXs = [6, 17.2, 28.4, 39.6, 50.8];
    const baseHeights = [19, 35, 52, 35, 19];
    const originX = cx - (64 * scale) / 2;

    const barColor = isSpeaking ? '#000000' : isThinking ? '#6E6E73' : '#1D1D1F';
    ctx.fillStyle = barColor;
    for (let idx = 0; idx < 5; idx += 1) {
      let scaleY;
      let alpha;
      if (isSpeaking) {
        scaleY = 0.55 + 0.45 * Math.abs(Math.sin(t * 8.5 - idx * 0.85));
        alpha = 0.72 + 0.2 * Math.abs(Math.sin(t * 6.0 - idx * 0.7));
      } else if (isThinking) {
        scaleY = 0.70 + 0.25 * Math.sin(t * 3.6 - idx * 0.95);
        alpha = 0.45 + 0.25 * (0.5 + 0.5 * Math.sin(t * 3.6 - idx * 0.95));
      } else {
        scaleY = 0.92 + 0.08 * Math.sin(t * 1.8 - idx * 0.55);
        alpha = 0.18 + 0.14 * (0.5 + 0.5 * Math.sin(t * 1.8 - idx * 0.55));
      }
      const bh = baseHeights[idx] * scale * scaleY;
      const bx = originX + barXs[idx] * scale;
      const by = cy - bh / 2;
      ctx.globalAlpha = alpha;
      ctx.beginPath();
      if (typeof ctx.roundRect === 'function') {
        ctx.roundRect(bx, by, barW, bh, barRx);
      } else {
        ctx.rect(bx, by, barW, bh);
      }
      ctx.fill();
    }
    ctx.globalAlpha = 1;

    // Minimal state label beneath waveform
    const stateLabel = isThinking
      ? (this.lang === 'en' ? 'Thinking' : '思考中')
      : isSpeaking
        ? (this.lang === 'en' ? 'Speaking' : '讲解中')
        : (this.lang === 'en' ? 'Idle' : '待机中');
    ctx.fillStyle = '#6E6E73';
    ctx.font = '500 13px -apple-system, BlinkMacSystemFont, "PingFang SC", system-ui, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(stateLabel, cx, cy + 52 * scale);

    // Frame debug badge only when ?debug=1 is present in URL
    const showDebug = (() => {
      try {
        return new URLSearchParams(window.location?.search || '').get('debug') === '1';
      } catch {
        return false;
      }
    })();
    if (showDebug) {
      ctx.textAlign = 'start';
      ctx.fillStyle = 'rgba(29,29,31,0.08)';
      ctx.fillRect(w - 132, 14, 118, 28);
      ctx.fillStyle = '#6E6E73';
      ctx.font = '12px ui-monospace, SFMono-Regular, monospace';
      const displayFps = Math.round(this.fps || 25);
      ctx.fillText(`f:${String(this.frame).padStart(2, '0')}/99 · ${displayFps}fps`, w - 124, 32);
    } else {
      ctx.textAlign = 'start';
    }
  }
}
