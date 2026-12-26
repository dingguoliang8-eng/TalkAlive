/**
 * Centered 9:16 Portrait Voiced Demo Lightbox Player (#avatars Plan A) — TalkAlive Studio (?v=43).
 * Uses real showcase/*.mp4 assets with re-entrancy token protection, autoplay-blocked muted fallback,
 * segmented progress scrubbing, green-screen WebGL2 chroma-key + 5-background auto-carousel
 * (strictly hidden for non-green-screen avatars), and complete RAF/timer/WebGL2/audio/DOM teardown.
 */

import { ChromaKeyCompositor } from '/chroma-key.js?v=43';
import {
  BackgroundCarouselController,
  DEFAULT_BG_CAROUSEL_INTERVAL_MS,
  ORIGINAL_BG_ID,
  pickCarouselBackgrounds,
  resolveAvatarChromaParams,
} from '/bg-carousel.js?v=43';
import {
  escapeHtml,
  formatAvatarMediaSpec,
  formatLightboxTime,
  getAvatarDisplayName,
  getAvatarHdDemoUrl,
  getAvatarPosterUrl,
  getAvatarShowcaseClips,
  isAvatarGreenScreen,
} from '../api.js?v=43';
import { t } from '../i18n.js?v=43';

const ICON_PREV = '<svg width="13" height="13" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><rect x="2.2" y="3" width="1.8" height="10" rx="0.8"/><path d="M13.2 3.4a.65.65 0 0 0-1-.54L5.2 7.46a.65.65 0 0 0 0 1.08l7 4.6a.65.65 0 0 0 1-.54V3.4Z"/></svg>';
const ICON_NEXT = '<svg width="13" height="13" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><rect x="12" y="3" width="1.8" height="10" rx="0.8"/><path d="M2.8 3.4a.65.65 0 0 1 1-.54l7 4.6a.65.65 0 0 1 0 1.08l-7 4.6a.65.65 0 0 1-1-.54V3.4Z"/></svg>';
const ICON_PLAY = '<svg width="13" height="13" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M4.5 2.7a.75.75 0 0 1 1.14-.64l8.1 5.3a.75.75 0 0 1 0 1.28l-8.1 5.3a.75.75 0 0 1-1.14-.64V2.7Z"/></svg>';
const ICON_PAUSE = '<svg width="13" height="13" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><rect x="3.4" y="2.6" width="3.1" height="10.8" rx="1"/><rect x="9.5" y="2.6" width="3.1" height="10.8" rx="1"/></svg>';
const ICON_VOL_ON = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>';
const ICON_VOL_OFF = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="22" y1="9" x2="16" y2="15"/><line x1="16" y1="9" x2="22" y2="15"/></svg>';
const ICON_CAROUSEL = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/></svg>';

let lightboxToken = 0;
let openSessionSeq = 0;
let activeOpen = false;
let activeVideo = null;
let activeSlot = null;
let activeKeyHandler = null;
let activePageUnloadHandler = null;
let activeSessionCleanup = null;
let activeTriggerEl = null;

function getOrCreateSlot() {
  if (typeof document === 'undefined') return null;
  let slot = document.getElementById('demoLightboxSlot');
  if (!slot && document.body) {
    slot = document.createElement('div');
    slot.id = 'demoLightboxSlot';
    document.body.appendChild(slot);
  }
  return slot;
}

export function isDemoLightboxOpen() {
  return activeOpen;
}

export function closeAvatarDemoLightbox({ restoreFocus = true } = {}) {
  lightboxToken += 1;
  openSessionSeq += 1;
  activeOpen = false;

  if (typeof activeSessionCleanup === 'function') {
    const fn = activeSessionCleanup;
    activeSessionCleanup = null;
    try { fn(); } catch {}
  }

  if (activeKeyHandler && typeof document !== 'undefined') {
    document.removeEventListener('keydown', activeKeyHandler, true);
    activeKeyHandler = null;
  }

  if (activePageUnloadHandler && typeof window !== 'undefined') {
    window.removeEventListener('pagehide', activePageUnloadHandler);
    window.removeEventListener('beforeunload', activePageUnloadHandler);
    activePageUnloadHandler = null;
  }

  const video = activeVideo;
  activeVideo = null;
  if (video) {
    video.onended = null;
    video.onerror = null;
    video.ontimeupdate = null;
    video.onloadedmetadata = null;
    video.onplay = null;
    video.onpause = null;
    try { video.pause(); } catch {}
    video.muted = true;
    video.removeAttribute('src');
    try { video.load(); } catch {}
  }

  const slot = activeSlot || (typeof document !== 'undefined' ? document.getElementById('demoLightboxSlot') : null);
  activeSlot = null;
  if (slot) slot.innerHTML = '';

  const trigger = activeTriggerEl;
  activeTriggerEl = null;
  if (restoreFocus && trigger && trigger.isConnected && typeof trigger.focus === 'function') {
    try { trigger.focus(); } catch {}
  }
}

export function openAvatarDemoLightbox({
  av,
  lang = 'zh',
  toast = () => {},
  triggerEl = null,
  onBeforeOpen = () => {},
  onOpenConfig = () => {},
  carouselIntervalMs = DEFAULT_BG_CAROUSEL_INTERVAL_MS,
} = {}) {
  const clips = getAvatarShowcaseClips(av);
  if (clips.length === 0) return false;

  const slot = getOrCreateSlot();
  if (!slot) return false;

  closeAvatarDemoLightbox({ restoreFocus: false });
  try { onBeforeOpen(); } catch {}

  const en = lang === 'en';
  const isGreen = isAvatarGreenScreen(av);
  const friendlyName = getAvatarDisplayName(av, lang);
  const specText = formatAvatarMediaSpec(av);
  const posterUrl = getAvatarPosterUrl(av);
  const hdDemoUrl = getAvatarHdDemoUrl(av);

  activeSlot = slot;
  activeTriggerEl = triggerEl || null;
  activeOpen = true;
  const myOpenSession = ++openSessionSeq;

  slot.innerHTML = `
    <div class="demo-lightbox-backdrop" id="demoLightboxBackdrop">
      <div class="demo-lightbox-stage" id="demoLightboxStage" role="dialog" aria-modal="true" aria-label="${escapeHtml(friendlyName)}">
        ${isGreen ? `
          <div class="demo-lb-bg-stage hidden" id="demoLbBgStage" aria-hidden="true">
            <div class="demo-lb-bg-layer" data-lb-bg-slot="a"></div>
            <div class="demo-lb-bg-layer" data-lb-bg-slot="b"></div>
          </div>
        ` : ''}
        ${posterUrl ? `<img class="demo-lightbox-poster" id="demoLightboxPoster" src="${escapeHtml(posterUrl)}" alt="" aria-hidden="true" />` : ''}
        <video id="demoLightboxVideo" class="demo-lightbox-media" crossorigin="anonymous" playsinline preload="auto" ${posterUrl ? `poster="${escapeHtml(posterUrl)}"` : ''}></video>
        ${isGreen ? `<canvas id="demoLightboxChromaCanvas" class="demo-lightbox-chroma hidden" width="540" height="960"></canvas>` : ''}

        <div class="demo-lb-top">
          <div class="demo-lb-identity">
            <div class="demo-lb-title" id="demoLbTitle">${escapeHtml(friendlyName)}</div>
            <div class="demo-lb-sub" id="demoLbSub">${escapeHtml(specText)}</div>
            ${isGreen ? `<div class="demo-lb-bg-badge" id="demoLbBgBadge"><span class="demo-lb-bg-badge-dot" id="demoLbBgBadgeDot" aria-hidden="true"></span><span id="demoLbBgBadgeText">${escapeHtml(t('demoBgOriginal', lang))}</span></div>` : ''}
          </div>
          <div class="demo-lb-top-actions">
            ${hdDemoUrl ? `<a class="demo-lb-hd-link" id="demoLbHdLink" href="${escapeHtml(hdDemoUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(t('demoHdLink', lang))}</a>` : ''}
            <button type="button" class="demo-lb-close" id="demoLbCloseBtn" aria-label="${escapeHtml(t('close', lang))}">×</button>
          </div>
        </div>

        <div class="demo-lb-bottom">
          ${isGreen ? `
            <div class="demo-lb-bg-dock" id="demoLbBgDock">
              <button type="button" class="demo-lb-bg-auto-btn" id="demoLbBgAutoBtn" aria-pressed="false" title="${escapeHtml(t('demoBgAutoTitle', lang))}" disabled>
                <span class="demo-lb-bg-auto-icon" aria-hidden="true">${ICON_CAROUSEL}</span>
                <span id="demoLbBgAutoText">${escapeHtml(t('demoBgAuto', lang))}</span>
              </button>
              <div class="demo-lb-bg-swatches" id="demoLbBgSwatches" role="group" aria-label="${escapeHtml(t('avatarBgFilter', lang))}"></div>
            </div>
          ` : ''}

          <div class="demo-lb-progress-group">
            <div class="demo-lb-meta-row">
              <div class="demo-lb-seg-info">
                <span class="demo-lb-live-dot is-playing" id="demoLbLiveDot" aria-hidden="true"></span>
                <span id="demoLbSegText"></span>
              </div>
              <span class="demo-lb-time mono" id="demoLbTimeText">0:00 / 0:00</span>
            </div>
            <div class="demo-lb-segments" id="demoLbSegments" style="grid-template-columns: repeat(${clips.length}, minmax(0, 1fr));">
              ${clips.map((c, i) => {
                const segTag = c.emo || c.state || `clip_${i + 1}`;
                return `
                  <button type="button" class="demo-lb-seg-btn" data-lb-seg="${i}" aria-label="${escapeHtml(`${i + 1}/${clips.length} · ${segTag}`)}">
                    <span class="demo-lb-seg-track"><span class="demo-lb-seg-fill" data-lb-fill="${i}" style="width:0%"></span></span>
                  </button>
                `;
              }).join('')}
            </div>
          </div>

          <p class="demo-lb-caption" id="demoLbCaption"></p>

          <div class="demo-lb-controls">
            <div class="demo-lb-transport">
              <button type="button" class="demo-lb-icon-btn" id="demoLbPrevBtn" aria-label="${escapeHtml(t('demoPrevSegment', lang))}" title="${escapeHtml(t('demoPrevSegment', lang))}">${ICON_PREV}</button>
              <button type="button" class="demo-lb-play-btn" id="demoLbPlayBtn" aria-label="${escapeHtml(t('demoPause', lang))}" title="${escapeHtml(t('demoPause', lang))}">${ICON_PAUSE}</button>
              <button type="button" class="demo-lb-icon-btn" id="demoLbNextBtn" aria-label="${escapeHtml(t('demoNextSegment', lang))}" title="${escapeHtml(t('demoNextSegment', lang))}">${ICON_NEXT}</button>
              <button type="button" class="demo-lb-icon-btn" id="demoLbMuteBtn" aria-pressed="false" aria-label="${escapeHtml(t('demoMute', lang))}" title="${escapeHtml(t('demoMute', lang))}">${ICON_VOL_ON}</button>
            </div>
            <button type="button" class="demo-lb-config-btn" id="demoLbConfigBtn">${escapeHtml(t('demoOpenConfig', lang))}</button>
          </div>
        </div>
      </div>
    </div>
  `;

  const backdrop = slot.querySelector('#demoLightboxBackdrop');
  const stage = slot.querySelector('#demoLightboxStage');
  const posterEl = slot.querySelector('#demoLightboxPoster');
  const video = slot.querySelector('#demoLightboxVideo');
  const closeBtn = slot.querySelector('#demoLbCloseBtn');
  const liveDot = slot.querySelector('#demoLbLiveDot');
  const segText = slot.querySelector('#demoLbSegText');
  const timeText = slot.querySelector('#demoLbTimeText');
  const captionEl = slot.querySelector('#demoLbCaption');
  const prevBtn = slot.querySelector('#demoLbPrevBtn');
  const playBtn = slot.querySelector('#demoLbPlayBtn');
  const nextBtn = slot.querySelector('#demoLbNextBtn');
  const muteBtn = slot.querySelector('#demoLbMuteBtn');
  const configBtn = slot.querySelector('#demoLbConfigBtn');
  const fillEls = Array.from(slot.querySelectorAll('[data-lb-fill]'));
  const segBtns = Array.from(slot.querySelectorAll('[data-lb-seg]'));

  activeVideo = video;

  let currentIdx = 0;
  let endedAll = false;
  let userMuted = false;
  let userPaused = false;
  let isLoadingSegment = false;
  let playOpToken = 0;
  let mutedToastShown = false;

  // ── Green-screen WebGL2 chroma-key & 5-background carousel state (green-screen avatars only) ──
  const bgStageEl = isGreen ? slot.querySelector('#demoLbBgStage') : null;
  const bgLayerA = isGreen ? slot.querySelector('[data-lb-bg-slot="a"]') : null;
  const bgLayerB = isGreen ? slot.querySelector('[data-lb-bg-slot="b"]') : null;
  const chromaCanvas = isGreen ? slot.querySelector('#demoLightboxChromaCanvas') : null;
  const bgAutoBtn = isGreen ? slot.querySelector('#demoLbBgAutoBtn') : null;
  const bgAutoText = isGreen ? slot.querySelector('#demoLbBgAutoText') : null;
  const bgSwatchesEl = isGreen ? slot.querySelector('#demoLbBgSwatches') : null;
  const bgBadgeEl = isGreen ? slot.querySelector('#demoLbBgBadge') : null;
  const bgBadgeDot = isGreen ? slot.querySelector('#demoLbBgBadgeDot') : null;
  const bgBadgeText = isGreen ? slot.querySelector('#demoLbBgBadgeText') : null;

  let lbSessionDisposed = false;
  let chromaCompositor = null;
  let chromaRafId = null;
  let webglFallbackActive = false;
  let webglFallbackToasted = false;
  let activeBgSlot = 'a';
  let loadedBgs = [];
  let bgCarousel = null;
  const baseChromaParams = isGreen ? resolveAvatarChromaParams(av) : null;

  const stopChromaRaf = () => {
    if (chromaRafId !== null) {
      if (typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(chromaRafId);
      }
      chromaRafId = null;
    }
  };

  const applyCrossfadeBgUrl = (url) => {
    if (!bgStageEl || !bgLayerA || !bgLayerB) return;
    if (!url) {
      bgStageEl.classList.add('hidden');
      bgLayerA.classList.remove('is-active');
      bgLayerB.classList.remove('is-active');
      bgLayerA.style.backgroundImage = '';
      bgLayerB.style.backgroundImage = '';
      return;
    }
    const safeCssUrl = `url("${String(url).replaceAll('"', '%22')}")`;
    const nextSlot = activeBgSlot === 'a' ? 'b' : 'a';
    const nextEl = nextSlot === 'a' ? bgLayerA : bgLayerB;
    const prevEl = activeBgSlot === 'a' ? bgLayerA : bgLayerB;
    nextEl.style.backgroundImage = safeCssUrl;
    bgStageEl.classList.remove('hidden');
    nextEl.classList.add('is-active');
    prevEl.classList.remove('is-active');
    activeBgSlot = nextSlot;
  };

  const syncGreenScreenHud = () => {
    if (!isGreen || lbSessionDisposed) return;
    const cur = bgCarousel ? bgCarousel.getCurrentItem() : { id: ORIGINAL_BG_ID, isOriginal: true, bg: null, bgIndex: 0, totalBgs: 0 };
    const running = Boolean(bgCarousel?.isRunning());
    const hasBgs = loadedBgs.length > 0;
    const disabledAll = webglFallbackActive || !hasBgs;

    if (bgAutoBtn) {
      bgAutoBtn.disabled = disabledAll;
      bgAutoBtn.setAttribute('aria-pressed', running ? 'true' : 'false');
      bgAutoBtn.classList.toggle('is-active', running);
      if (!hasBgs && !webglFallbackActive) {
        bgAutoBtn.title = t('demoBgEmpty', lang);
      } else {
        bgAutoBtn.title = t('demoBgAutoTitle', lang);
      }
    }
    if (bgAutoText) {
      bgAutoText.textContent = running ? t('demoBgAutoActive', lang) : t('demoBgAuto', lang);
    }
    if (bgBadgeEl) {
      bgBadgeEl.classList.toggle('is-cycling', running);
      bgBadgeEl.classList.toggle('is-fallback', webglFallbackActive);
    }
    if (bgBadgeDot) {
      bgBadgeDot.classList.toggle('is-cycling', running);
    }
    if (bgBadgeText) {
      if (webglFallbackActive) {
        bgBadgeText.textContent = t('demoBgOriginal', lang);
      } else if (cur.isOriginal || !cur.bg) {
        bgBadgeText.textContent = t('demoBgOriginal', lang);
      } else {
        const name = cur.bg.display_name || cur.bg.id;
        bgBadgeText.textContent = cur.totalBgs > 0 ? `${name} · ${cur.bgIndex}/${cur.totalBgs}` : name;
      }
    }
    if (bgSwatchesEl) {
      bgSwatchesEl.querySelectorAll('[data-lb-bg]').forEach((btn) => {
        btn.classList.toggle('is-active', !webglFallbackActive && btn.dataset.lbBg === cur.id);
        btn.disabled = webglFallbackActive;
      });
    }
  };

  const triggerWebglFallback = () => {
    if (!isGreen || lbSessionDisposed) return;
    webglFallbackActive = true;
    bgCarousel?.stop();
    stopChromaRaf();
    stage?.classList.remove('is-chroma-active');
    chromaCanvas?.classList.add('hidden');
    posterEl?.classList.remove('hidden');
    applyCrossfadeBgUrl('');
    syncGreenScreenHud();
    if (!webglFallbackToasted && typeof toast === 'function') {
      webglFallbackToasted = true;
      toast(t('demoBgWebglFallback', lang));
    }
  };

  const ensureChromaCompositor = () => {
    if (!isGreen || !chromaCanvas || webglFallbackActive) return null;
    if (chromaCompositor) return chromaCompositor;
    const comp = new ChromaKeyCompositor(chromaCanvas, {
      onFallback: () => {
        triggerWebglFallback();
      },
    });
    if (!comp.supported) {
      comp.dispose();
      triggerWebglFallback();
      return null;
    }
    comp.setParams({
      ...baseChromaParams,
      enabled: true,
    });
    chromaCompositor = comp;
    return chromaCompositor;
  };

  const isChromaWanted = () => {
    if (!isGreen || webglFallbackActive || !bgCarousel) return false;
    const cur = bgCarousel.getCurrentItem();
    return Boolean(cur && !cur.isOriginal && cur.bg?.url);
  };

  const renderSingleChromaFrame = () => {
    if (!isChromaWanted() || !chromaCompositor || !chromaCompositor.supported) return false;
    chromaCompositor.setParams({ ...baseChromaParams, enabled: true });
    return chromaCompositor.renderFrame(video, null, 0);
  };

  const startChromaRaf = () => {
    stopChromaRaf();
    if (!isChromaWanted() || lbSessionDisposed || !activeOpen || userPaused || endedAll) {
      return;
    }
    const comp = ensureChromaCompositor();
    if (!comp || !comp.supported) return;
    stage?.classList.add('is-chroma-active');
    chromaCanvas?.classList.remove('hidden');
    posterEl?.classList.add('hidden');

    const tick = () => {
      if (lbSessionDisposed || !activeOpen || !isChromaWanted() || userPaused || endedAll) {
        chromaRafId = null;
        return;
      }
      chromaRafId = requestAnimationFrame(tick);
      comp.setParams({ ...baseChromaParams, enabled: true });
      comp.renderFrame(video, null, 0);
    };
    chromaRafId = requestAnimationFrame(tick);
  };

  const applySelectedBackground = (item) => {
    if (!isGreen || lbSessionDisposed) return;
    if (!item || item.isOriginal || !item.bg?.url || webglFallbackActive) {
      stopChromaRaf();
      stage?.classList.remove('is-chroma-active');
      chromaCanvas?.classList.add('hidden');
      posterEl?.classList.remove('hidden');
      applyCrossfadeBgUrl('');
      syncGreenScreenHud();
      return;
    }

    const comp = ensureChromaCompositor();
    if (!comp || !comp.supported) {
      return;
    }
    applyCrossfadeBgUrl(item.bg.url);
    stage?.classList.add('is-chroma-active');
    chromaCanvas?.classList.remove('hidden');
    posterEl?.classList.add('hidden');
    if (userPaused || endedAll) {
      stopChromaRaf();
      renderSingleChromaFrame();
    } else {
      renderSingleChromaFrame();
      startChromaRaf();
    }
    syncGreenScreenHud();
  };

  const renderBgSwatches = () => {
    if (!isGreen || !bgSwatchesEl) return;
    const seq = bgCarousel ? bgCarousel.getSequence() : [];
    const curId = bgCarousel ? bgCarousel.getCurrentBgId() : ORIGINAL_BG_ID;
    const parts = [];
    for (const item of seq) {
      if (item.isOriginal) {
        parts.push(`
          <button type="button" class="demo-lb-bg-swatch is-original ${curId === item.id ? 'is-active' : ''}" data-lb-bg="${escapeHtml(ORIGINAL_BG_ID)}" title="${escapeHtml(t('demoBgOriginal', lang))}" aria-label="${escapeHtml(t('demoBgOriginal', lang))}">
            <span class="demo-lb-bg-swatch-raw">${escapeHtml(t('demoBgOriginalShort', lang))}</span>
          </button>
        `);
      } else {
        const bg = item.bg;
        const bgName = bg.display_name || bg.id;
        parts.push(`
          <button type="button" class="demo-lb-bg-swatch ${curId === item.id ? 'is-active' : ''}" data-lb-bg="${escapeHtml(bg.id)}" title="${escapeHtml(bgName)}" aria-label="${escapeHtml(bgName)}">
            <span class="demo-lb-bg-swatch-img" style="background-image:url('${escapeHtml(bg.url)}');"></span>
          </button>
        `);
      }
    }
    bgSwatchesEl.innerHTML = parts.join('');
    bgSwatchesEl.querySelectorAll('[data-lb-bg]').forEach((btn) => {
      btn.onclick = () => {
        if (webglFallbackActive || !bgCarousel) return;
        bgCarousel.selectManual(btn.dataset.lbBg || ORIGINAL_BG_ID);
      };
    });
    syncGreenScreenHud();
  };

  if (isGreen) {
    bgCarousel = new BackgroundCarouselController({
      intervalMs: carouselIntervalMs,
      limit: 5,
      onSelect: (item) => {
        applySelectedBackground(item);
      },
      onStateChange: () => {
        syncGreenScreenHud();
      },
    });
    renderBgSwatches();

    if (bgAutoBtn) {
      bgAutoBtn.onclick = () => {
        if (webglFallbackActive || !bgCarousel || loadedBgs.length === 0) return;
        if (bgCarousel.isRunning()) {
          bgCarousel.stop();
          return;
        }
        const comp = ensureChromaCompositor();
        if (!comp || !comp.supported) return;
        if (userPaused || endedAll) {
          togglePlayPause();
        }
        bgCarousel.start({ advanceIfOriginal: true });
      };
    }

    if (chromaCanvas) {
      chromaCanvas.onclick = () => togglePlayPause();
    }

    // Fetch /api/v1/backgrounds on demand for green-screen avatars only (fail-soft)
    if (typeof fetch === 'function') {
      try {
        Promise.resolve(fetch('/api/v1/backgrounds'))
          .then((resp) => (resp && resp.ok ? resp.json() : null))
          .then((data) => {
            if (lbSessionDisposed || !activeOpen || myOpenSession !== openSessionSeq) return;
            const picked = pickCarouselBackgrounds(data?.backgrounds || [], { limit: 5, preferPortrait: true });
            loadedBgs = picked;
            // Preload background images so crossfade switches have zero blank frame
            if (typeof Image === 'function') {
              for (const bg of picked) {
                try {
                  const img = new Image();
                  img.src = bg.url;
                } catch {}
              }
            }
            bgCarousel.setBackgrounds(picked);
            renderBgSwatches();
            const defCfg = av?.default_background_config || av?.background_config || null;
            const defBgId = defCfg?.chroma_key?.enabled ? defCfg?.background_id : null;
            if (defBgId && picked.some((b) => b.id === defBgId)) {
              const matchedItem = bgCarousel.syncSelected(defBgId);
              applySelectedBackground(matchedItem);
            } else {
              syncGreenScreenHud();
            }
          })
          .catch(() => {
            if (lbSessionDisposed || !activeOpen || myOpenSession !== openSessionSeq) return;
            loadedBgs = [];
            bgCarousel?.setBackgrounds([]);
            renderBgSwatches();
          });
      } catch {
        loadedBgs = [];
        bgCarousel?.setBackgrounds([]);
        renderBgSwatches();
      }
    }
  }

  activeSessionCleanup = () => {
    lbSessionDisposed = true;
    stopChromaRaf();
    bgCarousel?.dispose();
    bgCarousel = null;
    if (chromaCompositor) {
      chromaCompositor.dispose();
      chromaCompositor = null;
    }
    if (chromaCanvas) {
      chromaCanvas.width = 0;
      chromaCanvas.height = 0;
    }
  };

  const syncBars = (ratio) => {
    const pct = `${Math.max(0, Math.min(100, Number(ratio || 0) * 100)).toFixed(2)}%`;
    fillEls.forEach((el, i) => {
      if (i < currentIdx) el.style.width = '100%';
      else if (i === currentIdx) el.style.width = pct;
      else el.style.width = '0%';
    });
  };

  const syncTimeDisplay = () => {
    const clip = clips[currentIdx];
    const fallbackDur = Number(clip?.duration_ms || 0) / 1000;
    const totalDur = (Number.isFinite(video.duration) && video.duration > 0) ? video.duration : fallbackDur;
    const curSec = Number.isFinite(video.currentTime) ? video.currentTime : 0;
    const displayCur = endedAll && currentIdx === clips.length - 1 ? totalDur : curSec;
    if (timeText) {
      timeText.textContent = `${formatLightboxTime(displayCur, 'floor')} / ${formatLightboxTime(totalDur, 'round')}`;
    }
    const ratio = endedAll && currentIdx === clips.length - 1
      ? 1
      : (totalDur > 0 ? Math.min(1, curSec / totalDur) : 0);
    syncBars(ratio);
  };

  const syncPlayState = () => {
    const playing = !video.paused && !video.ended && !endedAll;
    if (playBtn) {
      playBtn.innerHTML = playing ? ICON_PAUSE : ICON_PLAY;
      const label = playing ? t('demoPause', lang) : t('demoPlay', lang);
      playBtn.setAttribute('aria-label', label);
      playBtn.title = label;
    }
    if (liveDot) {
      liveDot.classList.toggle('is-playing', playing);
    }
  };

  const syncMuteState = () => {
    const isMuted = Boolean(video.muted);
    if (muteBtn) {
      muteBtn.innerHTML = isMuted ? ICON_VOL_OFF : ICON_VOL_ON;
      muteBtn.setAttribute('aria-pressed', isMuted ? 'true' : 'false');
      muteBtn.classList.toggle('is-muted', isMuted);
      const label = isMuted ? t('demoUnmute', lang) : t('demoMute', lang);
      muteBtn.setAttribute('aria-label', label);
      muteBtn.title = label;
    }
  };

  const attemptPlay = (myToken) => {
    const myPlayOp = ++playOpToken;
    userPaused = false;
    const playPromise = video.play();
    if (!playPromise || typeof playPromise.catch !== 'function') {
      if (myToken === lightboxToken && myPlayOp === playOpToken) {
        isLoadingSegment = false;
        syncPlayState();
        if (isChromaWanted()) startChromaRaf();
        if (bgCarousel?.isRunning() && !bgCarousel.hasActiveTimer()) bgCarousel.resumeTimer();
      }
      return;
    }
    playPromise.then(() => {
      if (myToken !== lightboxToken || myPlayOp !== playOpToken) return;
      isLoadingSegment = false;
      syncPlayState();
      if (isChromaWanted()) startChromaRaf();
      if (bgCarousel?.isRunning() && !bgCarousel.hasActiveTimer()) bgCarousel.resumeTimer();
    }).catch((err) => {
      if (myToken !== lightboxToken || myPlayOp !== playOpToken || userPaused) return;
      if (err && err.name === 'AbortError') {
        syncPlayState();
        return;
      }
      if (!video.muted) {
        video.muted = true;
        userMuted = true;
        syncMuteState();
        if (!mutedToastShown && typeof toast === 'function') {
          mutedToastShown = true;
          toast(t('demoAutoplayMuted', lang));
        }
        const retry = video.play();
        if (retry && typeof retry.catch === 'function') {
          retry.then(() => {
            if (myToken !== lightboxToken || myPlayOp !== playOpToken) return;
            isLoadingSegment = false;
            syncPlayState();
            if (isChromaWanted()) startChromaRaf();
            if (bgCarousel?.isRunning() && !bgCarousel.hasActiveTimer()) bgCarousel.resumeTimer();
          }).catch(() => {
            if (myToken !== lightboxToken || myPlayOp !== playOpToken) return;
            isLoadingSegment = false;
            syncPlayState();
          });
        }
      } else {
        isLoadingSegment = false;
        syncPlayState();
      }
    });
  };

  const playSegment = (idx) => {
    if (idx < 0 || idx >= clips.length) return;
    const myToken = ++lightboxToken;
    currentIdx = idx;
    endedAll = false;
    userPaused = false;
    isLoadingSegment = true;

    const clip = clips[idx];
    const tag = clip.emo || clip.state || `clip_${idx + 1}`;
    const caption = String((en ? (clip.text_en || clip.text_zh) : (clip.text_zh || clip.text_en)) || '');

    if (segText) segText.textContent = `${idx + 1}/${clips.length} · ${tag}`;
    if (captionEl) captionEl.textContent = caption;
    if (prevBtn) prevBtn.disabled = idx <= 0;
    if (nextBtn) nextBtn.disabled = idx >= clips.length - 1;
    segBtns.forEach((btn, i) => btn.classList.toggle('is-current', i === idx));

    const fallbackDur = Number(clip.duration_ms || 0) / 1000;
    if (timeText) timeText.textContent = `0:00 / ${formatLightboxTime(fallbackDur, 'round')}`;
    syncBars(0);

    video.loop = false;
    video.muted = userMuted;
    syncMuteState();

    video.onloadedmetadata = () => {
      if (myToken !== lightboxToken) return;
      syncTimeDisplay();
    };
    video.ontimeupdate = () => {
      if (myToken !== lightboxToken) return;
      syncTimeDisplay();
    };
    video.onplay = () => {
      if (myToken !== lightboxToken) return;
      isLoadingSegment = false;
      syncPlayState();
      if (isChromaWanted()) startChromaRaf();
      if (bgCarousel?.isRunning() && !bgCarousel.hasActiveTimer()) {
        bgCarousel.resumeTimer();
      }
    };
    video.onpause = () => {
      if (myToken !== lightboxToken) return;
      syncPlayState();
      if (userPaused || endedAll || !isLoadingSegment) {
        stopChromaRaf();
        bgCarousel?.pauseTimer();
      }
    };
    video.onended = () => {
      if (myToken !== lightboxToken) return;
      if (idx + 1 < clips.length) {
        playSegment(idx + 1);
      } else {
        endedAll = true;
        stopChromaRaf();
        bgCarousel?.pauseTimer();
        syncBars(1);
        syncTimeDisplay();
        syncPlayState();
      }
    };
    video.onerror = () => {
      if (myToken !== lightboxToken) return;
      if (idx + 1 < clips.length) {
        playSegment(idx + 1);
      } else {
        endedAll = true;
        stopChromaRaf();
        bgCarousel?.pauseTimer();
        syncPlayState();
      }
    };

    video.src = clip.url;
    try { video.currentTime = 0; } catch {}
    attemptPlay(myToken);
  };

  function togglePlayPause() {
    if (endedAll) {
      playSegment(0);
      return;
    }
    if (video.paused) {
      attemptPlay(lightboxToken);
    } else {
      userPaused = true;
      isLoadingSegment = false;
      playOpToken += 1;
      stopChromaRaf();
      bgCarousel?.pauseTimer();
      video.pause();
      syncPlayState();
    }
  }

  if (closeBtn) closeBtn.onclick = () => closeAvatarDemoLightbox({ restoreFocus: true });
  if (backdrop) {
    backdrop.onclick = (e) => {
      if (e.target === backdrop) closeAvatarDemoLightbox({ restoreFocus: true });
    };
  }
  if (video) {
    video.onclick = () => togglePlayPause();
  }
  if (prevBtn) {
    prevBtn.onclick = () => {
      if (currentIdx > 0) playSegment(currentIdx - 1);
    };
  }
  if (nextBtn) {
    nextBtn.onclick = () => {
      if (currentIdx + 1 < clips.length) playSegment(currentIdx + 1);
    };
  }
  if (playBtn) {
    playBtn.onclick = () => togglePlayPause();
  }
  if (muteBtn) {
    muteBtn.onclick = () => {
      userMuted = !video.muted;
      video.muted = userMuted;
      syncMuteState();
    };
  }
  if (configBtn) {
    configBtn.onclick = () => {
      closeAvatarDemoLightbox({ restoreFocus: false });
      onOpenConfig(av);
    };
  }
  segBtns.forEach((btn) => {
    btn.onclick = () => {
      const idx = Number(btn.dataset.lbSeg);
      if (Number.isInteger(idx) && idx >= 0 && idx < clips.length) {
        playSegment(idx);
      }
    };
  });

  const onLightboxKey = (e) => {
    if (!activeOpen) return;
    if (e.key === 'Escape') {
      if (document.getElementById('modalBackdrop')) return;
      e.preventDefault();
      e.stopPropagation();
      e.stopImmediatePropagation();
      closeAvatarDemoLightbox({ restoreFocus: true });
    }
  };
  activeKeyHandler = onLightboxKey;
  document.addEventListener('keydown', onLightboxKey, true);

  const onPageUnload = () => {
    closeAvatarDemoLightbox({ restoreFocus: false });
  };
  activePageUnloadHandler = onPageUnload;
  if (typeof window !== 'undefined') {
    window.addEventListener('pagehide', onPageUnload);
    window.addEventListener('beforeunload', onPageUnload);
  }

  playSegment(0);
  return true;
}
