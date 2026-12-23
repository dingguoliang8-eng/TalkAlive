/**
 * TalkAlive Media Client:
 * - Mock mode: plays pre-baked 9-state MP4 clips when present in assets/demo-avatar/,
 *   or renders a smooth 25fps procedural 9-state avatar canvas when video clips are not yet bundled.
 * - LiveTalking GPU mode: negotiates WebRTC SDP via /api/v1/session/{id}/offer and attaches remote stream.
 */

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

    this.mode = 'mock';
    this.currentAvatarId = this.getIdleAvatarId();
    this.pendingAvatarId = null;
    this._lastSpeakingAvatarId = null;
    this._endedHandler = null;
    this._endedVideoEl = null;
    this._spokenEndedHandler = null;
    this._spokenEndedVideoEl = null;
    this._isPlayingSpokenClip = false;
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
    standby.autoplay = false;
    standby.playsInline = true;
    standby.muted = true;
    standby.loop = true;
    standby.preload = 'auto';
    standby.setAttribute('playsinline', '');
    standby.setAttribute('muted', '');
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

  setSoundEnabled(enabled) {
    this.soundEnabled = Boolean(enabled);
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

  playSpokenClip(clipUrl, { avatarId = null, onEnded = null, onError = null } = {}) {
    if (this.mode !== 'mock' || !clipUrl) {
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
        standby.muted = true;
        try {
          await standby.play();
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

  async playTTSPreview(text, enabled = true) {
    if (!enabled || !text?.trim()) {
      if (!this.isAudioActive()) {
        this._snapAnimatedTalkToIdleIfNeeded({ notify: true });
      }
      return false;
    }
    const token = ++this._ttsToken;
    try {
      const resp = await fetch('/api/v1/tts/preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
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

  async connectWebRTC(sessionId) {
    this.disconnectWebRTC();
    this.mode = 'livetalking';
    const pc = new RTCPeerConnection({ iceServers: this.iceServers });
    this.pc = pc;
    pc.addTransceiver('video', { direction: 'recvonly' });
    pc.addTransceiver('audio', { direction: 'recvonly' });

    pc.ontrack = (event) => {
      if (event.streams && event.streams[0]) {
        this._clearPendingMockSwitch();
        this._finalizeActiveFade({ cancelToBottom: false });
        this._switchToken += 1;
        if (this.standbyVideoEl) {
          this.standbyVideoEl.pause();
          this.standbyVideoEl.classList.add('hidden');
          this.standbyVideoEl.style.transition = 'none';
          this.standbyVideoEl.style.opacity = '0';
          this.standbyVideoEl.style.zIndex = '2';
        }
        this.activeVideoEl = this.videoEl;
        delete this.videoEl.dataset.src;
        delete this.videoEl.dataset.rawSrc;
        this.videoEl.onerror = null;
        this.videoEl.loop = false;
        this.videoEl.muted = false;
        this.videoEl.style.transition = 'none';
        this.videoEl.style.zIndex = '1';
        this.videoEl.style.opacity = '1';
        this.videoEl.srcObject = event.streams[0];
        this.videoEl.classList.remove('hidden');
        this.canvasEl.classList.add('hidden');
        this.videoEl.play().catch(() => {});
      }
    };

    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    await new Promise((resolve) => {
      if (pc.iceGatheringState === 'complete') return resolve();
      const timer = setTimeout(resolve, 2000);
      pc.addEventListener('icegatheringstatechange', () => {
        if (pc.iceGatheringState === 'complete') {
          clearTimeout(timer);
          resolve();
        }
      });
    });

    const resp = await fetch(`/api/v1/session/${encodeURIComponent(sessionId)}/offer`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ type: 'offer', sdp: pc.localDescription.sdp }),
    });
    if (!resp.ok) {
      this.mode = 'mock';
      throw new Error(`WebRTC /offer failed (${resp.status})`);
    }
    const answer = await resp.json();
    await pc.setRemoteDescription({ type: 'answer', sdp: answer.sdp });
    return answer;
  }

  disconnectWebRTC() {
    if (this.pc) {
      this.pc.close();
      this.pc = null;
    }
    this.videoEl.srcObject = null;
    delete this.videoEl.dataset.src;
    this.mode = 'mock';
    this.setMockAvatar(this.currentAvatarId);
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

  _drawMockAvatar(t) {
    const ctx = this.ctx;
    const w = this.canvasEl.width;
    const h = this.canvasEl.height;
    const style = STATE_PALETTE[this.currentAvatarId] || STATE_PALETTE.demo_idle;

    // Background gradient
    const bg = ctx.createLinearGradient(0, 0, 0, h);
    bg.addColorStop(0, '#0f172a');
    bg.addColorStop(0.55, '#1e293b');
    bg.addColorStop(1, '#020617');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    // Ambient halo
    const cx = w / 2;
    const cy = h * 0.42;
    const breath = Math.sin(t * 2.1) * 4;
    const nod = this.currentAvatarId === 'demo_nod' ? Math.sin(t * 6.0) * 10 : 0;
    const radial = ctx.createRadialGradient(cx, cy, 20, cx, cy, 190);
    radial.addColorStop(0, style.glow);
    radial.addColorStop(1, 'rgba(15,23,42,0)');
    ctx.fillStyle = radial;
    ctx.beginPath();
    ctx.arc(cx, cy, 190, 0, Math.PI * 2);
    ctx.fill();

    // Subtle 25fps anchor ring
    const progress = this.frame / 100;
    ctx.strokeStyle = 'rgba(148,163,184,0.18)';
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.arc(cx, cy - 10, 118, 0, Math.PI * 2);
    ctx.stroke();

    ctx.strokeStyle = style.accent;
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.arc(cx, cy - 10, 118, -Math.PI / 2, -Math.PI / 2 + progress * Math.PI * 2);
    ctx.stroke();

    // Shoulders & torso
    ctx.fillStyle = '#334155';
    ctx.beginPath();
    ctx.ellipse(cx, cy + 165 + breath * 0.5, 118, 86, 0, Math.PI, Math.PI * 2);
    ctx.fill();

    // Expressive hand indicators (left/right gesture motion)
    const handWaveL = Math.sin(t * 4.2) * 12 * style.handL;
    const handWaveR = Math.cos(t * 4.2) * 12 * style.handR;
    if (style.handL > 0.15) {
      ctx.fillStyle = style.accent;
      ctx.globalAlpha = 0.8;
      ctx.beginPath();
      ctx.arc(cx - 95 - style.handL * 18, cy + 125 - style.handL * 45 + handWaveL, 14, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
    }
    if (style.handR > 0.15) {
      ctx.fillStyle = style.accent;
      ctx.globalAlpha = 0.8;
      ctx.beginPath();
      ctx.arc(cx + 95 + style.handR * 18, cy + 125 - style.handR * 45 + handWaveR, 14, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
    }

    // Head
    ctx.save();
    ctx.translate(cx, cy - 8 + breath + nod);
    ctx.rotate(style.tilt + Math.sin(t * 1.4) * 0.02);

    ctx.fillStyle = '#e2e8f0';
    ctx.beginPath();
    ctx.ellipse(0, 0, 62, 74, 0, 0, Math.PI * 2);
    ctx.fill();

    // Eyes with natural blink
    const blink = this.frame >= 94 && this.frame <= 97 ? 2 : 8;
    ctx.fillStyle = '#0f172a';
    ctx.beginPath();
    ctx.ellipse(-22, -12, 7, blink, 0, 0, Math.PI * 2);
    ctx.ellipse(22, -12, 7, blink, 0, 0, Math.PI * 2);
    ctx.fill();

    // Thinking orbit dots
    if (this.currentAvatarId === 'demo_thinking') {
      for (let i = 0; i < 3; i++) {
        const pulse = (Math.sin(t * 5 - i * 1.1) + 1) * 0.5;
        ctx.fillStyle = style.accent;
        ctx.globalAlpha = 0.35 + pulse * 0.65;
        ctx.beginPath();
        ctx.arc(54 + i * 14, -62 - i * 8, 4 + pulse * 2, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
    }

    // Mouth (animated lip-sync waveform when speaking or active state)
    const talkAmp = this.speaking ? (Math.abs(Math.sin(t * 14)) * 0.65 + 0.2) : style.mouth;
    ctx.strokeStyle = '#0f172a';
    ctx.fillStyle = '#0f172a';
    ctx.lineWidth = 3.5;
    ctx.beginPath();
    if (this.currentAvatarId === 'demo_happy' || this.currentAvatarId === 'demo_welcome') {
      ctx.arc(0, 18, 18, 0.15 * Math.PI, 0.85 * Math.PI);
      ctx.stroke();
    } else if (talkAmp > 0.25) {
      ctx.ellipse(0, 26, 15, Math.max(4, talkAmp * 14), 0, 0, Math.PI * 2);
      ctx.fill();
    } else {
      ctx.moveTo(-14, 26);
      ctx.quadraticCurveTo(0, 30, 14, 26);
      ctx.stroke();
    }
    ctx.restore();

    // Top-right frame counter (N-1 anchor visibility)
    ctx.fillStyle = 'rgba(15,23,42,0.72)';
    ctx.fillRect(w - 132, 14, 118, 28);
    ctx.fillStyle = '#cbd5e1';
    ctx.font = '12px ui-monospace, SFMono-Regular, monospace';
    const displayFps = Math.round(this.fps || 25);
    ctx.fillText(`f:${String(this.frame).padStart(2, '0')}/99 · ${displayFps}fps`, w - 124, 32);

    // Subtle mock placeholder caption
    ctx.fillStyle = 'rgba(226,232,240,0.78)';
    ctx.font = '600 13px system-ui, -apple-system, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(
      this.lang === 'en' ? 'Mock 9-State Live Visualizer (CPU Only)' : 'Mock 9 态实时演示画布（纯 CPU）',
      cx,
      h - 78,
    );
    ctx.fillStyle = style.accent;
    ctx.font = '12px ui-monospace, SFMono-Regular, monospace';
    ctx.fillText(this.lang === 'en' ? style.labelEn : style.label, cx, h - 58);
    ctx.textAlign = 'start';
  }
}
