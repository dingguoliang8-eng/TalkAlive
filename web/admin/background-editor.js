/**
 * Real-Time WebGL2 Chroma Key & Background Workbench Modal (max-width: 880px).
 * Owned by #avatars ("背景" Tab) — Pure Light Precision design matching avatar_bg_v2_spec.md.
 */

import { escapeHtml } from '/admin/static/api.js?v=43';
import { ChromaKeyCompositor } from '/chroma-key.js?v=43';

export const DEFAULT_AVATAR_CHROMA = {
  enabled: true,
  mode: 'auto',
  preset: 'green',
  key_color: '#00FF00',
  similarity: 0.14,
  smoothness: 0.08,
  spill: 0.65,
};

function normalizeHex(raw, fallback = '#00FF00') {
  const s = String(raw || '').trim().toUpperCase();
  return /^#[0-9A-F]{6}$/.test(s) ? s : fallback;
}

function fmtNum(v, fallback = 0) {
  const n = Number(v);
  return Number.isFinite(n) ? Math.max(0, Math.min(1, n)).toFixed(2) : fallback.toFixed(2);
}

/**
 * Open the 880px real-time chroma key modal for a specific avatar.
 */
export async function openAvatarBackgroundEditor({
  api,
  getLang = () => 'zh',
  toast = () => {},
  showError = () => {},
  confirmDialog = async () => true,
  avatar,
  previewUrl = '',
  posterUrl = '',
  onSaved = () => {},
}) {
  const lang = getLang();
  const en = lang === 'en';
  const avatarId = avatar?.id;
  if (!avatarId) return;

  const modalRoot = document.getElementById('modalRoot');
  if (!modalRoot) return;

  let bgRes = null;
  let listRes = null;
  try {
    [bgRes, listRes] = await Promise.all([
      api.get(`/api/v1/admin/avatars/${encodeURIComponent(avatarId)}/background`),
      api.get('/api/v1/admin/backgrounds').catch(() => ({ backgrounds: [] })),
    ]);
  } catch (err) {
    showError(err);
    return;
  }

  let backgrounds = Array.isArray(listRes?.backgrounds) ? listRes.backgrounds : [];
  const isGreen = Boolean(bgRes?.is_green_screen ?? (avatar?.background_preset === 'green_screen'));
  const boundRoleCount = Number(bgRes?.bound_role_count || 0);
  const existingCfg = bgRes?.default_background_config || null;
  const existingCk = existingCfg?.chroma_key || null;

  const state = {
    background_id: existingCfg?.background_id || null,
    background_url: bgRes?.background_config?.background_url || null,
    ratio: '9:16',
    eyedropper: false,
    chroma: {
      enabled: existingCk ? Boolean(existingCk.enabled) : isGreen,
      mode: existingCk?.mode || 'auto',
      preset: existingCk?.preset || 'green',
      key_color: normalizeHex(existingCk?.key_color || '#00FF00'),
      similarity: Number(existingCk?.similarity ?? 0.14),
      smoothness: Number(existingCk?.smoothness ?? 0.08),
      spill: Number(existingCk?.spill ?? 0.65),
    },
  };

  let compositor = null;
  let rafId = null;
  let disposed = false;

  const avName = avatar?.display_name || avatar?.avatar_key || avatarId;
  const useStaticImageFallback = !previewUrl && Boolean(posterUrl);

  const renderModalHtml = () => `
    <div class="modal-backdrop bg-modal-backdrop" id="bgModalBackdrop">
      <div class="modal-card bg-modal-card" role="dialog" aria-modal="true" aria-label="${escapeHtml(en ? `Background & Keying · ${avName}` : `背景与抠像 · ${avName}`)}">
        <header class="bg-modal-head">
          <div class="bg-modal-head-left">
            <h3 class="bg-modal-title">${escapeHtml(en ? `Background & Keying · ${avName}` : `背景与抠像 · ${avName}`)}</h3>
            <span class="badge ${isGreen ? 'badge-ok' : 'badge-warn'}">${escapeHtml(isGreen ? (en ? 'Green Screen' : '绿幕形象') : (en ? 'Non-Green Screen' : '非绿幕底片'))}</span>
            ${boundRoleCount > 0 ? `<span class="badge badge-neutral">${escapeHtml(en ? `${boundRoleCount} role(s)` : `${boundRoleCount} 个角色绑定`)}</span>` : ''}
          </div>
          <button type="button" class="drawer-close-btn" id="bgModalCloseBtn" aria-label="${escapeHtml(en ? 'Close' : '关闭')}" title="${escapeHtml(en ? 'Close' : '关闭')}">×</button>
        </header>

        <div class="bg-modal-body">
          <section class="bg-modal-preview-col">
            <div class="bg-preview-toolbar">
              <div class="bg-ratio-seg" id="bgModalRatioSeg" role="group" aria-label="${escapeHtml(en ? 'Aspect Ratio' : '画幅比例')}">
                <button type="button" class="active" data-ratio="9:16">${escapeHtml(en ? '9:16 Portrait' : '9:16 竖版推荐')}</button>
                <button type="button" data-ratio="16:9">${escapeHtml(en ? '16:9 Bottom-Fit' : '16:9 护头贴底')}</button>
              </div>
              <span class="bg-eyedropper-tip hidden" id="bgEyedropperTip">${escapeHtml(en ? 'Click canvas to pick color · ESC exits' : '点击画面取色 · ESC 退出')}</span>
            </div>

            <div class="bg-preview-stage-wrap">
              <div class="bg-preview-stage" id="bgModalStage">
                <div class="bg-preview-bg-layer checker-bg" id="bgModalBgLayer"></div>
                ${previewUrl
                  ? `<video id="bgModalVideo" class="bg-source-media" src="${escapeHtml(previewUrl)}" crossorigin="anonymous" autoplay playsinline muted loop ${posterUrl ? `poster="${escapeHtml(posterUrl)}"` : ''}></video>`
                  : ''}
                ${posterUrl
                  ? `<img id="bgModalImgFallback" class="bg-source-media" src="${escapeHtml(posterUrl)}" crossorigin="anonymous" alt="${escapeHtml(avName)}" />`
                  : ''}
                <canvas id="bgModalCanvas" class="bg-preview-canvas" width="540" height="960"></canvas>
                <div class="bg-preview-empty hidden" id="bgModalEmptyHint">${escapeHtml(en ? 'No preview media available' : '暂无可预览画面')}</div>
              </div>
            </div>

            ${!isGreen ? `
              <div class="callout callout-warn bg-modal-warn-bar">
                ${escapeHtml(en
                  ? 'This avatar is not marked as a green-screen pack. Enabling chroma key may erase clothing or background details.'
                  : '当前为非绿幕底片，开启抠像可能误伤衣物或背景；建议搭配绿幕拍摄包使用。')}
              </div>
            ` : ''}
          </section>

          <aside class="bg-modal-ctrl-col">
            <div class="bg-ctrl-switch-row">
              <div>
                <div class="bg-ctrl-title">${escapeHtml(en ? 'Green / Solid Screen Keying' : '绿幕 / 纯色抠像')}</div>
                <div class="bg-ctrl-sub">${escapeHtml(en ? 'WebGL2 real-time keying with dark-hair spill cleanup' : 'WebGL2 实时抠像 · 暗发去绿边')}</div>
              </div>
              <label class="toggle-switch is-compact" for="bgModalEnableToggle">
                <input type="checkbox" id="bgModalEnableToggle" ${state.chroma.enabled ? 'checked' : ''} />
                <span class="toggle-track" aria-hidden="true"></span>
              </label>
            </div>

            <div class="bg-ctrl-section">
              <div class="bg-ctrl-section-head">
                <span>${escapeHtml(en ? 'Background Library' : '背景图库')}</span>
                <span class="bg-ctrl-tip">${escapeHtml(en ? 'PNG/JPG/WebP ≤10MiB' : 'PNG/JPG/WebP ≤10MiB · 禁 .svg')}</span>
              </div>
              <div class="bg-lib-grid" id="bgModalLibGrid"></div>
              <input type="file" id="bgModalUploadInput" accept=".png,.jpg,.jpeg,.webp" style="display:none" />
            </div>

            <div class="bg-ctrl-section" id="bgModalKeyControls">
              <div class="bg-ctrl-section-head">
                <span>${escapeHtml(en ? 'Key Color' : '抠像色')}</span>
                <span class="bg-ctrl-tip mono" id="bgModalSpillReadout">${escapeHtml(state.chroma.key_color)}</span>
              </div>
              <div class="bg-color-chips">
                <button type="button" class="bg-chip-btn ${state.chroma.preset === 'green' ? 'active' : ''}" data-preset="green" data-color="#00FF00">
                  <span class="bg-swatch" style="background:#00FF00"></span>
                  <span>${escapeHtml(en ? 'Green' : '绿幕')}</span>
                </button>
                <button type="button" class="bg-chip-btn ${state.chroma.preset === 'blue' ? 'active' : ''}" data-preset="blue" data-color="#0047BB">
                  <span class="bg-swatch" style="background:#0047BB"></span>
                  <span>${escapeHtml(en ? 'Blue' : '蓝幕')}</span>
                </button>
                <button type="button" class="bg-chip-btn" id="bgModalAutoPickBtn" title="${escapeHtml(en ? 'Sample 5x5 top corners' : '自动采样顶部两角 5×5 像素')}">${escapeHtml(en ? 'Auto 5×5' : '自动 5×5')}</button>
                <button type="button" class="bg-chip-btn" id="bgModalEyedropperBtn" title="${escapeHtml(en ? 'Pick from preview canvas' : '点击画布吸取颜色')}">${escapeHtml(en ? 'Eyedropper' : '吸管')}</button>
              </div>
              <div class="bg-hex-row">
                <span class="bg-hex-preview" id="bgModalHexSwatch" style="background:${escapeHtml(state.chroma.key_color)}"></span>
                <input type="text" id="bgModalHexInput" class="input mono bg-hex-input" maxlength="7" value="${escapeHtml(state.chroma.key_color)}" aria-label="Key Color Hex" />
              </div>

              <div class="bg-slider-stack">
                <div class="bg-slider-row">
                  <label for="bgModalSimSlider">${escapeHtml(en ? 'Similarity' : '相似度')}</label>
                  <input type="range" id="bgModalSimSlider" min="0" max="1" step="0.01" value="${fmtNum(state.chroma.similarity, 0.14)}" />
                  <span class="mono bg-slider-val" id="bgModalSimVal">${fmtNum(state.chroma.similarity, 0.14)}</span>
                </div>
                <div class="bg-slider-row">
                  <label for="bgModalSmoothSlider">${escapeHtml(en ? 'Smoothness' : '边缘羽化')}</label>
                  <input type="range" id="bgModalSmoothSlider" min="0" max="1" step="0.01" value="${fmtNum(state.chroma.smoothness, 0.08)}" />
                  <span class="mono bg-slider-val" id="bgModalSmoothVal">${fmtNum(state.chroma.smoothness, 0.08)}</span>
                </div>
                <div class="bg-slider-row">
                  <label for="bgModalSpillSlider">${escapeHtml(en ? 'Spill' : '溢色抑制')}</label>
                  <input type="range" id="bgModalSpillSlider" min="0" max="1" step="0.01" value="${fmtNum(state.chroma.spill, 0.65)}" />
                  <span class="mono bg-slider-val" id="bgModalSpillVal">${fmtNum(state.chroma.spill, 0.65)}</span>
                </div>
              </div>
            </div>
          </aside>
        </div>

        <footer class="bg-modal-foot">
          <span class="bg-modal-foot-note">${escapeHtml(en
            ? 'Changes apply immediately to all roles using this avatar and the live stage.'
            : '保存后，所有绑定此形象的角色及演示台 / 将直接生效。')}</span>
          <div class="bg-modal-foot-actions">
            <button type="button" class="btn btn-sm" id="bgModalRestoreBtn">${escapeHtml(en ? 'Restore Original' : '还原原画面')}</button>
            <button type="button" class="btn btn-sm" id="bgModalCancelBtn">${escapeHtml(en ? 'Cancel' : '取消')}</button>
            <button type="button" class="btn btn-sm btn-primary" id="bgModalSaveBtn">${escapeHtml(en ? 'Save to Avatar' : '保存到此形象')}</button>
          </div>
        </footer>
      </div>
    </div>
  `;

  modalRoot.innerHTML = renderModalHtml();

  const stageEl = modalRoot.querySelector('#bgModalStage');
  const bgLayerEl = modalRoot.querySelector('#bgModalBgLayer');
  const videoEl = modalRoot.querySelector('#bgModalVideo');
  const imgFallbackEl = modalRoot.querySelector('#bgModalImgFallback');
  const canvasEl = modalRoot.querySelector('#bgModalCanvas');
  const emptyHintEl = modalRoot.querySelector('#bgModalEmptyHint');
  const libGridEl = modalRoot.querySelector('#bgModalLibGrid');
  const uploadInputEl = modalRoot.querySelector('#bgModalUploadInput');
  const enableToggleEl = modalRoot.querySelector('#bgModalEnableToggle');
  const keyControlsEl = modalRoot.querySelector('#bgModalKeyControls');
  const hexInputEl = modalRoot.querySelector('#bgModalHexInput');
  const hexSwatchEl = modalRoot.querySelector('#bgModalHexSwatch');
  const colorReadoutEl = modalRoot.querySelector('#bgModalSpillReadout');
  const eyedropperBtnEl = modalRoot.querySelector('#bgModalEyedropperBtn');
  const eyedropperTipEl = modalRoot.querySelector('#bgEyedropperTip');
  const simSliderEl = modalRoot.querySelector('#bgModalSimSlider');
  const smoothSliderEl = modalRoot.querySelector('#bgModalSmoothSlider');
  const spillSliderEl = modalRoot.querySelector('#bgModalSpillSlider');
  const simValEl = modalRoot.querySelector('#bgModalSimVal');
  const smoothValEl = modalRoot.querySelector('#bgModalSmoothVal');
  const spillValEl = modalRoot.querySelector('#bgModalSpillVal');

  const getActiveSourceEl = () => {
    if (videoEl && videoEl.readyState >= 2 && videoEl.videoWidth > 0) return videoEl;
    if (imgFallbackEl && imgFallbackEl.complete && imgFallbackEl.naturalWidth > 0) return imgFallbackEl;
    return null;
  };

  const cleanup = () => {
    if (disposed) return;
    disposed = true;
    document.removeEventListener('keydown', onKeyDown);
    if (rafId !== null) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
    if (videoEl) {
      try { videoEl.pause(); } catch {}
    }
    compositor?.dispose();
    compositor = null;
    modalRoot.innerHTML = '';
  };

  const syncBackgroundLayer = () => {
    if (!bgLayerEl) return;
    const found = state.background_id ? backgrounds.find((b) => b.id === state.background_id) : null;
    const url = found?.url || state.background_url || '';
    if (url) {
      bgLayerEl.style.backgroundImage = `url("${url.replaceAll('"', '%22')}")`;
      bgLayerEl.classList.remove('checker-bg');
      bgLayerEl.classList.add('has-image');
    } else {
      bgLayerEl.style.backgroundImage = '';
      bgLayerEl.classList.remove('has-image');
      bgLayerEl.classList.add('checker-bg');
    }
  };

  const syncControlsUI = () => {
    if (enableToggleEl) enableToggleEl.checked = Boolean(state.chroma.enabled);
    if (keyControlsEl) {
      keyControlsEl.classList.toggle('is-disabled-section', !state.chroma.enabled);
    }
    const hex = normalizeHex(state.chroma.key_color);
    if (hexInputEl && document.activeElement !== hexInputEl) hexInputEl.value = hex;
    if (hexSwatchEl) hexSwatchEl.style.background = hex;
    if (colorReadoutEl) colorReadoutEl.textContent = hex;
    if (simValEl) simValEl.textContent = fmtNum(state.chroma.similarity, 0.14);
    if (smoothValEl) smoothValEl.textContent = fmtNum(state.chroma.smoothness, 0.08);
    if (spillValEl) spillValEl.textContent = fmtNum(state.chroma.spill, 0.65);

    modalRoot.querySelectorAll('.bg-chip-btn[data-preset]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.preset === state.chroma.preset);
    });
    eyedropperBtnEl?.classList.toggle('active', Boolean(state.eyedropper));
    eyedropperTipEl?.classList.toggle('hidden', !state.eyedropper);
    canvasEl?.classList.toggle('is-eyedropper', Boolean(state.eyedropper));
    stageEl?.classList.toggle('is-ratio-16-9', state.ratio === '16:9');
    modalRoot.querySelectorAll('#bgModalRatioSeg button[data-ratio]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.ratio === state.ratio);
    });
    syncBackgroundLayer();
    compositor?.setParams(state.chroma);
  };

  const renderLibGrid = () => {
    if (!libGridEl) return;
    const tiles = [];
    tiles.push(`
      <button type="button" class="bg-lib-tile ${!state.background_id ? 'active' : ''}" data-bg-select="">
        <div class="bg-lib-tile-fill checker-bg"></div>
        <span class="bg-lib-tile-label">${escapeHtml(en ? 'None (Clear)' : '无背景')}</span>
      </button>
    `);
    for (const bg of backgrounds) {
      const active = state.background_id === bg.id;
      const locked = Number(bg.ref_count || 0) > 0;
      const safeUrl = escapeHtml(bg.url || '');
      const lockTitle = en
        ? `In use (${bg.ref_count}) — cannot delete`
        : `已被 ${bg.ref_count} 处形象/角色引用，不可删除`;
      tiles.push(`
        <div class="bg-lib-tile ${active ? 'active' : ''}" role="button" tabindex="0" data-bg-select="${escapeHtml(bg.id)}" title="${escapeHtml(bg.display_name)} (${bg.width}×${bg.height})">
          <div class="bg-lib-tile-fill" style="background-image:url('${safeUrl}');"></div>
          <span class="bg-lib-tile-label">${escapeHtml(bg.display_name)}</span>
          ${locked
            ? `<span class="bg-lock-badge" title="${escapeHtml(lockTitle)}" aria-label="${escapeHtml(lockTitle)}"><svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg></span>`
            : `<button type="button" class="bg-lib-del-btn" data-bg-delete="${escapeHtml(bg.id)}" title="${escapeHtml(en ? 'Delete' : '删除')}">×</button>`}
        </div>
      `);
    }
    tiles.push(`
      <button type="button" class="bg-lib-tile bg-lib-upload-tile" id="bgModalUploadTile" title="${escapeHtml(en ? 'PNG/JPG/WebP ≤10MiB (no SVG)' : 'PNG/JPG/WebP ≤10MiB，禁 .svg')}">
        <span class="bg-lib-upload-plus">+ ${escapeHtml(en ? 'Upload' : '上传')}</span>
        <span class="bg-lib-upload-sub">≤10MiB</span>
      </button>
    `);
    libGridEl.innerHTML = tiles.join('');

    libGridEl.querySelectorAll('[data-bg-select]').forEach((el) => {
      el.addEventListener('click', (e) => {
        if (e.target.closest('[data-bg-delete]')) return;
        const nextId = el.dataset.bgSelect || null;
        state.background_id = nextId;
        const found = nextId ? backgrounds.find((b) => b.id === nextId) : null;
        state.background_url = found?.url || null;
        if (nextId && !state.chroma.enabled) {
          state.chroma.enabled = true;
        }
        syncControlsUI();
        renderLibGrid();
      });
    });

    libGridEl.querySelectorAll('[data-bg-delete]').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const id = btn.dataset.bgDelete;
        if (!id) return;
        const ok = await confirmDialog(en ? 'Delete this background image?' : '确认删除这张背景图？', { danger: true });
        if (!ok) return;
        try {
          await api.del(`/api/v1/admin/backgrounds/${encodeURIComponent(id)}`);
          if (state.background_id === id) {
            state.background_id = null;
            state.background_url = null;
          }
          const refreshed = await api.get('/api/v1/admin/backgrounds').catch(() => ({ backgrounds: [] }));
          backgrounds = Array.isArray(refreshed?.backgrounds) ? refreshed.backgrounds : [];
          syncControlsUI();
          renderLibGrid();
          toast(en ? 'Background deleted' : '背景图已删除');
        } catch (err) {
          showError(err);
        }
      });
    });

    libGridEl.querySelector('#bgModalUploadTile')?.addEventListener('click', () => {
      uploadInputEl?.click();
    });
  };

  const initCompositorAndLoop = () => {
    if (!previewUrl && !posterUrl) {
      emptyHintEl?.classList.remove('hidden');
      return;
    }
    if (!canvasEl) return;
    compositor = new ChromaKeyCompositor(canvasEl, {
      onFallback: () => {
        toast(en ? 'WebGL2 unavailable in this browser' : '当前浏览器不支持 WebGL2 实时抠像', 'error');
      },
    });
    compositor.setParams(state.chroma);
    const drawTick = () => {
      if (disposed) return;
      rafId = requestAnimationFrame(drawTick);
      const src = getActiveSourceEl();
      if (!src) return;
      compositor.setParams(state.chroma);
      compositor.renderFrame(src, null, 0);
    };
    rafId = requestAnimationFrame(drawTick);
    if (videoEl) {
      videoEl.play().catch(() => {});
    }
    if (useStaticImageFallback && imgFallbackEl) {
      imgFallbackEl.addEventListener('load', () => {
        const src = getActiveSourceEl();
        if (src && compositor) compositor.renderFrame(src, null, 0);
      });
    }
  };

  const saveConfig = async (clear = false) => {
    const payload = clear
      ? null
      : {
          background_id: state.background_id || null,
          chroma_key: {
            enabled: Boolean(state.chroma.enabled),
            mode: state.chroma.mode || 'auto',
            preset: state.chroma.preset || 'green',
            key_color: normalizeHex(state.chroma.key_color),
            similarity: Number(state.chroma.similarity ?? 0.14),
            smoothness: Number(state.chroma.smoothness ?? 0.08),
            spill: Number(state.chroma.spill ?? 0.65),
          },
        };
    const saveBtns = modalRoot.querySelectorAll('#bgModalSaveBtn, #bgModalRestoreBtn');
    saveBtns.forEach((b) => { b.disabled = true; });
    try {
      const res = await api.put(`/api/v1/admin/avatars/${encodeURIComponent(avatarId)}/background`, payload);
      toast(clear
        ? (en ? 'Restored original frame' : '已还原原画面')
        : (en ? 'Saved to avatar' : '已保存到此形象'));
      cleanup();
      onSaved(res);
    } catch (err) {
      saveBtns.forEach((b) => { b.disabled = false; });
      showError(err);
    }
  };

  const onKeyDown = (e) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      if (state.eyedropper) {
        state.eyedropper = false;
        syncControlsUI();
      } else {
        cleanup();
      }
    }
  };

  document.addEventListener('keydown', onKeyDown);
  modalRoot.querySelector('#bgModalBackdrop')?.addEventListener('click', (e) => {
    if (e.target.id === 'bgModalBackdrop') cleanup();
  });
  modalRoot.querySelector('#bgModalCloseBtn')?.addEventListener('click', cleanup);
  modalRoot.querySelector('#bgModalCancelBtn')?.addEventListener('click', cleanup);
  modalRoot.querySelector('#bgModalSaveBtn')?.addEventListener('click', () => void saveConfig(false));
  modalRoot.querySelector('#bgModalRestoreBtn')?.addEventListener('click', () => void saveConfig(true));

  enableToggleEl?.addEventListener('change', () => {
    state.chroma.enabled = Boolean(enableToggleEl.checked);
    syncControlsUI();
  });

  modalRoot.querySelectorAll('#bgModalRatioSeg button[data-ratio]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.ratio = btn.dataset.ratio || '9:16';
      syncControlsUI();
      // Sync canvas size cleanly after CSS transition
      setTimeout(() => compositor?.syncCanvasSize(), 30);
    });
  });

  modalRoot.querySelectorAll('.bg-chip-btn[data-preset]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.chroma.preset = btn.dataset.preset || 'green';
      state.chroma.key_color = normalizeHex(btn.dataset.color || '#00FF00');
      state.chroma.mode = 'picked';
      syncControlsUI();
    });
  });

  modalRoot.querySelector('#bgModalAutoPickBtn')?.addEventListener('click', () => {
    const src = getActiveSourceEl();
    const sampled = compositor?.autoSampleColor(src);
    if (sampled) {
      state.chroma.mode = 'auto';
      state.chroma.preset = 'custom';
      state.chroma.key_color = sampled;
      syncControlsUI();
      toast(en ? `Auto-sampled ${sampled}` : `已自动取色 ${sampled}`);
    } else {
      toast(en ? 'Preview frame not ready yet' : '画面尚未就绪，请稍后重试', 'error');
    }
  });

  eyedropperBtnEl?.addEventListener('click', () => {
    state.eyedropper = !state.eyedropper;
    syncControlsUI();
  });

  canvasEl?.addEventListener('click', (e) => {
    if (!state.eyedropper) return;
    const src = getActiveSourceEl();
    const picked = compositor?.pickColorAtClientPoint(src, e.clientX, e.clientY);
    state.eyedropper = false;
    if (picked) {
      state.chroma.mode = 'picked';
      state.chroma.preset = 'custom';
      state.chroma.key_color = picked;
      toast(en ? `Picked ${picked}` : `已吸取背景色 ${picked}`);
    }
    syncControlsUI();
  });

  hexInputEl?.addEventListener('input', () => {
    const raw = hexInputEl.value.trim().toUpperCase();
    if (/^#[0-9A-F]{6}$/.test(raw)) {
      state.chroma.mode = 'picked';
      state.chroma.preset = 'custom';
      state.chroma.key_color = raw;
      syncControlsUI();
    }
  });
  hexInputEl?.addEventListener('blur', () => {
    hexInputEl.value = normalizeHex(state.chroma.key_color);
  });

  const bindSlider = (el, key) => {
    el?.addEventListener('input', () => {
      state.chroma[key] = Math.max(0, Math.min(1, Number(el.value) || 0));
      syncControlsUI();
    });
  };
  bindSlider(simSliderEl, 'similarity');
  bindSlider(smoothSliderEl, 'smoothness');
  bindSlider(spillSliderEl, 'spill');

  uploadInputEl?.addEventListener('change', async () => {
    const file = uploadInputEl.files?.[0];
    uploadInputEl.value = '';
    if (!file) return;
    if (file.name.toLowerCase().endsWith('.svg')) {
      toast(en ? 'SVG backgrounds are forbidden' : '禁止上传 .svg 背景图（防 XSS）', 'error');
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      toast(en ? 'File exceeds 10 MiB limit' : '背景图大小不得超过 10 MiB', 'error');
      return;
    }
    const fd = new FormData();
    fd.append('file', file);
    fd.append('display_name', file.name.replace(/\.[^.]+$/, '').slice(0, 60));
    try {
      const uploaded = await api.post('/api/v1/admin/backgrounds', fd);
      const refreshed = await api.get('/api/v1/admin/backgrounds').catch(() => ({ backgrounds: [] }));
      backgrounds = Array.isArray(refreshed?.backgrounds) ? refreshed.backgrounds : [];
      if (uploaded?.background?.id) {
        state.background_id = uploaded.background.id;
        state.background_url = uploaded.background.url;
        state.chroma.enabled = true;
      }
      syncControlsUI();
      renderLibGrid();
      toast(en ? 'Background uploaded' : '背景图已上传');
    } catch (err) {
      showError(err);
    }
  });

  syncControlsUI();
  renderLibGrid();
  initCompositorAndLoop();
}
