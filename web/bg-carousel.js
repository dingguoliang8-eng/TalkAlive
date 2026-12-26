/**
 * Shared Green-Screen Demo Background Auto-Carousel Controller (?v=43).
 *
 * Strictly session-memory-only (never persists to DB):
 * Cycles in order: Original ('__none__') -> bg[0] -> bg[1] -> ... -> bg[N-1] -> Original.
 * Provides clean interval management, manual-select immediate stop, media pause/resume,
 * official 9:16 portrait filtering, and default chroma parameter resolution.
 */

export const ORIGINAL_BG_ID = '__none__';
export const DEFAULT_BG_CAROUSEL_INTERVAL_MS = 3800; // smooth 3.5s–4.0s pacing
export const DEFAULT_CHROMA_PARAMS = Object.freeze({
  key_color: '#00FF00',
  similarity: 0.14,
  smoothness: 0.08,
  spill: 0.65,
});

function normalizeHex(raw, fallback = DEFAULT_CHROMA_PARAMS.key_color) {
  const s = String(raw || '').trim().toUpperCase();
  return /^#[0-9A-F]{6}$/.test(s) ? s : fallback;
}

function clampUnit(raw, fallback) {
  const n = Number(raw);
  return Number.isFinite(n) ? Math.max(0, Math.min(1, n)) : fallback;
}

/**
 * Resolve chroma-key parameters for a green-screen avatar.
 * Reads `default_background_config.chroma_key` (or `background_config.chroma_key`) when present,
 * otherwise falls back to pure-green #00FF00 with spill suppression aligned to web/chroma-key.js.
 */
export function resolveAvatarChromaParams(av) {
  const cfg = av?.default_background_config || av?.background_config || null;
  const ck = cfg?.chroma_key || null;
  return {
    key_color: normalizeHex(ck?.key_color || cfg?.default_key_color || DEFAULT_CHROMA_PARAMS.key_color),
    similarity: clampUnit(ck?.similarity, DEFAULT_CHROMA_PARAMS.similarity),
    smoothness: clampUnit(ck?.smoothness, DEFAULT_CHROMA_PARAMS.smoothness),
    spill: clampUnit(ck?.spill, DEFAULT_CHROMA_PARAMS.spill),
  };
}

/**
 * Select up to `limit` backgrounds for the green-screen carousel.
 * When `preferPortrait` is true, prefers 9:16 portrait backgrounds (`height > width`),
 * falling back to all valid entries if none carry portrait dimensions.
 */
export function pickCarouselBackgrounds(backgrounds, { limit = 5, preferPortrait = true } = {}) {
  const valid = (Array.isArray(backgrounds) ? backgrounds : []).filter(
    (b) => b && typeof b === 'object' && String(b.id || '').trim() && String(b.url || '').trim(),
  );
  if (valid.length === 0) return [];
  if (preferPortrait) {
    const portrait = valid.filter((b) => Number(b.height) > Number(b.width));
    if (portrait.length > 0) return portrait.slice(0, limit);
  }
  return valid.slice(0, limit);
}

/**
 * Build the 6-state ring: [Original ('__none__'), bg1, bg2, ..., bgN].
 */
export function buildCarouselSequence(backgrounds, limit = 5) {
  const bgs = (Array.isArray(backgrounds) ? backgrounds : []).slice(0, limit);
  const totalBgs = bgs.length;
  const items = [
    {
      id: ORIGINAL_BG_ID,
      isOriginal: true,
      bg: null,
      index: 0,
      bgIndex: 0,
      totalBgs,
    },
  ];
  bgs.forEach((bg, idx) => {
    items.push({
      id: String(bg.id),
      isOriginal: false,
      bg,
      index: idx + 1,
      bgIndex: idx + 1,
      totalBgs,
    });
  });
  return items;
}

export class BackgroundCarouselController {
  constructor({
    intervalMs = DEFAULT_BG_CAROUSEL_INTERVAL_MS,
    limit = 5,
    setIntervalFn = null,
    clearIntervalFn = null,
    onSelect = null,
    onStateChange = null,
  } = {}) {
    this.intervalMs = Number.isFinite(Number(intervalMs)) && Number(intervalMs) > 0
      ? Number(intervalMs)
      : DEFAULT_BG_CAROUSEL_INTERVAL_MS;
    this.limit = Math.max(1, Number(limit) || 5);
    this._setInterval = typeof setIntervalFn === 'function' ? setIntervalFn : (fn, ms) => setInterval(fn, ms);
    this._clearInterval = typeof clearIntervalFn === 'function' ? clearIntervalFn : (id) => clearInterval(id);
    this._onSelect = typeof onSelect === 'function' ? onSelect : () => {};
    this._onStateChange = typeof onStateChange === 'function' ? onStateChange : () => {};

    this._sequence = buildCarouselSequence([], this.limit);
    this._index = 0;
    this._running = false;
    this._pausedForMedia = false;
    this._timerId = null;
    this._disposed = false;
  }

  _clearTimer() {
    if (this._timerId !== null) {
      try {
        this._clearInterval(this._timerId);
      } catch {
        // ignore timer cleanup errors
      }
      this._timerId = null;
    }
  }

  _scheduleTimer() {
    this._clearTimer();
    if (this._disposed || !this._running || this._pausedForMedia || this._sequence.length <= 1) {
      return;
    }
    this._timerId = this._setInterval(() => {
      if (this._disposed || !this._running || this._pausedForMedia) {
        this._clearTimer();
        return;
      }
      this.stepNext();
    }, this.intervalMs);
  }

  _emitState() {
    if (this._disposed) return;
    this._onStateChange({
      running: this._running,
      pausedForMedia: this._pausedForMedia,
      hasActiveTimer: this._timerId !== null,
      current: this.getCurrentItem(),
      totalBgs: Math.max(0, this._sequence.length - 1),
    });
  }

  setBackgrounds(backgrounds) {
    const prevId = this.getCurrentBgId();
    this._sequence = buildCarouselSequence(backgrounds, this.limit);
    const matched = this._sequence.findIndex((item) => item.id === prevId);
    this._index = matched >= 0 ? matched : 0;
    if (this._sequence.length <= 1 && this._running) {
      this._running = false;
      this._pausedForMedia = false;
      this._clearTimer();
    }
    this._emitState();
  }

  getSequence() {
    return this._sequence;
  }

  getBackgroundCount() {
    return Math.max(0, this._sequence.length - 1);
  }

  getCurrentItem() {
    return this._sequence[this._index] || this._sequence[0];
  }

  getCurrentBgId() {
    return this.getCurrentItem().id;
  }

  isRunning() {
    return this._running;
  }

  isPausedForMedia() {
    return this._pausedForMedia;
  }

  hasActiveTimer() {
    return this._timerId !== null;
  }

  /**
   * Sync selected background index without changing running state (e.g. initial avatar config).
   */
  syncSelected(bgId) {
    const targetId = bgId || ORIGINAL_BG_ID;
    const idx = this._sequence.findIndex((item) => item.id === targetId);
    this._index = idx >= 0 ? idx : 0;
    this._emitState();
    return this.getCurrentItem();
  }

  /**
   * Start auto-cycling across Original + up to 5 backgrounds.
   * When starting from Original ('__none__'), advances immediately to bg[0] by default for instant feedback.
   */
  start({ advanceIfOriginal = true } = {}) {
    if (this._disposed || this._sequence.length <= 1) return false;
    this._running = true;
    this._pausedForMedia = false;
    if (advanceIfOriginal && this._index === 0) {
      this._index = 1;
      this._onSelect(this.getCurrentItem(), { reason: 'auto_start' });
    }
    this._scheduleTimer();
    this._emitState();
    return true;
  }

  stop() {
    const changed = this._running || this._pausedForMedia || this._timerId !== null;
    this._running = false;
    this._pausedForMedia = false;
    this._clearTimer();
    if (changed) this._emitState();
  }

  toggle(opts) {
    if (this._running) {
      this.stop();
      return false;
    }
    return this.start(opts);
  }

  /**
   * Suspend active interval timer when media pauses, preserving user's auto-carousel toggle state.
   */
  pauseTimer() {
    this._clearTimer();
    if (this._running) {
      this._pausedForMedia = true;
      this._emitState();
    }
  }

  /**
   * Resume active interval timer when media resumes if auto-carousel toggle is still ON.
   */
  resumeTimer() {
    if (this._disposed || !this._running || this._sequence.length <= 1) return false;
    this._pausedForMedia = false;
    this._scheduleTimer();
    this._emitState();
    return true;
  }

  stepNext() {
    if (this._disposed || this._sequence.length <= 1) return this.getCurrentItem();
    this._index = (this._index + 1) % this._sequence.length;
    const item = this.getCurrentItem();
    this._onSelect(item, { reason: 'auto_tick' });
    this._emitState();
    return item;
  }

  /**
   * Manual selection of any background or Original immediately stops auto-carousel and clears its timer.
   */
  selectManual(bgId) {
    if (this._disposed) return this.getCurrentItem();
    this._running = false;
    this._pausedForMedia = false;
    this._clearTimer();
    const targetId = bgId || ORIGINAL_BG_ID;
    const idx = this._sequence.findIndex((item) => item.id === targetId);
    this._index = idx >= 0 ? idx : 0;
    const item = this.getCurrentItem();
    this._onSelect(item, { reason: 'manual' });
    this._emitState();
    return item;
  }

  dispose() {
    this._disposed = true;
    this._running = false;
    this._pausedForMedia = false;
    this._clearTimer();
  }
}
