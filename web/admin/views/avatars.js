/**
 * Avatars Gallery & 4-Tab Slide-Over Detail Drawer (#avatars) — TalkAlive Studio (?v=43).
 * Preserves 3D orthogonal filter bar (scene x background x style), green-screen gate,
 * 880px chroma key workbench entry, emotion mapping editor entry, voiced Demo player,
 * cover ▶ Demo chip + centered 9:16 portrait lightbox, single-clip upload & single-state
 * MuseTalk baking, and 3-column equal-width 9-state grid.
 */

import {
  AVATAR_SCENE_ORDER,
  computeAvatarBakeViewModel,
  computeAvatarFacetCounts,
  escapeHtml,
  filterAvatars,
  formatBytes,
  getAvatarDisplayName,
  getAvatarHdDemoUrl,
  getAvatarPosterUrl,
  getAvatarScene,
  getAvatarSceneLabel,
  getAvatarShowcaseClips,
  getAvatarStyleKind,
  getAvatarTag,
  hasAvatarShowcaseClips,
  isAvatarGreenScreen,
  parseTalkAliveManifestPreview,
  readManifestFromZipFile,
} from '/admin/static/api.js?v=43';
import { t } from '/admin/static/i18n.js?v=43';
import { openEmotionEditor } from '/admin/static/emotion-editor.js?v=43';
import { openAvatarBackgroundEditor } from '/admin/static/background-editor.js?v=43';
import {
  closeAvatarDemoLightbox,
  isDemoLightboxOpen,
  openAvatarDemoLightbox,
} from '/admin/static/views/avatar-demo-lightbox.js?v=43';

const DEMO_CHIP_PLAY_ICON = '<svg class="avatar-demo-chip-icon" width="9" height="9" viewBox="0 0 10 10" fill="currentColor" aria-hidden="true"><path d="M2.2 1.4a.6.6 0 0 1 .9-.52l5.6 3.6a.6.6 0 0 1 0 1.04l-5.6 3.6a.6.6 0 0 1-.9-.52V1.4Z"/></svg>';

let avatarSceneFilter = 'all';
let avatarBgFilter = 'all';
let avatarStyleFilter = 'all';
let activeAvatarsCleanup = null;

export function cleanupAvatarsView() {
  closeAvatarDemoLightbox({ restoreFocus: false });
  if (typeof activeAvatarsCleanup === 'function') {
    const fn = activeAvatarsCleanup;
    activeAvatarsCleanup = null;
    try { fn(); } catch {}
  }
}

export async function renderAvatars(ctx, opts = {}) {
  const {
    api,
    viewRoot,
    modalRoot,
    getLang,
    getRuntimeStatus = () => ({}),
    isStale = () => false,
    openModal,
    closeModal,
    confirmDialog,
    promptDialog,
    toast,
    showError,
    onRouteChange,
  } = ctx;
  const lang = getLang();
  const en = lang === 'en';
  const runtimeStatus = getRuntimeStatus();

  cleanupAvatarsView();

  const data = await api.get('/api/v1/admin/avatars');
  if (isStale()) return;
  const avatars = data.avatars || [];

  const getStateList = (av) => {
    const manifest = av?.manifest || {};
    const states = manifest.states || {};
    const base = manifest.asset_base_url || `/${av.storage_dir}`;
    return Object.entries(states).map(([key, st]) => ({
      key,
      label: en ? (st.label_en || st.label || key) : (st.label_zh || st.label || key),
      avatarId: st.avatar_id || key,
      url: st.video ? `${base}/${st.video}` : '',
    }));
  };

  const getPreviewUrl = (av) => {
    const list = getStateList(av);
    const idle = list.find((s) => s.key === 'idle') || list[0];
    return idle?.url || '';
  };

  let drawerBakeTimer = null;
  let drawerClosed = false;
  let drawerCleanupFn = null;

  const stopDrawerBakePoll = () => {
    if (drawerBakeTimer) {
      clearInterval(drawerBakeTimer);
      drawerBakeTimer = null;
    }
  };

  const closeAvatarDrawer = () => {
    drawerClosed = true;
    stopDrawerBakePoll();
    if (typeof drawerCleanupFn === 'function') {
      try { drawerCleanupFn(); } catch {}
      drawerCleanupFn = null;
    }
    const slot = document.getElementById('avatarDrawerSlot');
    if (slot) slot.innerHTML = '';
    document.removeEventListener('keydown', onDrawerKey);
  };

  const onDrawerKey = (e) => {
    if (e.key === 'Escape' && !isDemoLightboxOpen() && !modalRoot?.innerHTML.trim() && !document.getElementById('emoEditorBackdrop')) {
      closeAvatarDrawer();
    }
  };

  activeAvatarsCleanup = () => {
    closeAvatarDrawer();
    closeAvatarDemoLightbox({ restoreFocus: false });
  };

  const openCreateRoleFromAvatar = (av) => {
    closeAvatarDrawer();
    onRouteChange(`roles?new=1&avatar=${encodeURIComponent(av.id)}`);
  };

  let refreshAvatarListView = () => {};

  const openAvatarDrawer = (av, initialTab = 'preview') => {
    closeAvatarDemoLightbox({ restoreFocus: false });
    const slot = document.getElementById('avatarDrawerSlot');
    if (!slot) return;
    drawerClosed = false;
    stopDrawerBakePoll();
    let activeTab = initialTab || 'preview';
    let currentAv = av;
    let states = getStateList(currentAv);
    let activeState = states.find((s) => s.key === 'idle') || states[0] || null;
    const posterUrl = getAvatarPosterUrl(currentAv);
    const friendlyName = getAvatarDisplayName(currentAv, lang);
    const tagLine = getAvatarTag(currentAv, lang);
    const srcTag = currentAv.source_type === 'builtin' ? t('avatarBuiltin', lang) : t('avatarImported', lang);
    const resArr = currentAv.manifest?.resolution;
    const resText = Array.isArray(resArr) && resArr.length === 2 && resArr[0] && resArr[1]
      ? `${resArr[0]}×${resArr[1]}`
      : (typeof resArr === 'string' && /^\d+\s*[x×]\s*\d+$/i.test(resArr.trim())
        ? resArr.trim().replace(/[x×\s]+/gi, '×')
        : (currentAv.width && currentAv.height ? `${currentAv.width}×${currentAv.height}` : ''));
    const fpsText = `${Math.round(currentAv.fps || 25)}fps`;
    const formatText = resText ? `${resText} · ${fpsText}` : fpsText;
    const stateLabelRaw = String(activeState?.label || '').trim();
    const hasStateLabel = Boolean(stateLabelRaw && stateLabelRaw !== '—' && stateLabelRaw !== '-');
    const techId = currentAv.manifest?.avatar_pack || currentAv.avatar_key || currentAv.id;
    const lipLabel = currentAv.lip_mode === 'animated_talk'
      ? (en ? 'Native Animated Talk' : '原生动嘴驱动')
      : (en ? 'Closed-Lip Sync' : '闭唇口型驱动');
    const gpuAvailable = runtimeStatus?.runtime_mode?.mode === 'gpu';
    const isNeedsBake = (a) => Boolean(a?.needs_bake);
    const isEffectiveEnabled = (a) => (
      a?.effective_enabled !== undefined ? Boolean(a.effective_enabled) : (Boolean(a?.is_enabled) && !isNeedsBake(a))
    );
    const curNeedsBake = isNeedsBake(currentAv);
    const curEffectiveEnabled = isEffectiveEnabled(currentAv);
    const toggleLabel = curNeedsBake
      ? (en ? 'Enable' : '启用')
      : (currentAv.is_enabled ? (en ? 'Disable' : '停用') : (en ? 'Enable' : '启用'));
    const initialBakeStatus = String(currentAv.bake_status || 'ready').toLowerCase();
    const showBakeDot = initialBakeStatus === 'queued' || initialBakeStatus === 'baking' || initialBakeStatus === 'failed';
    const showcaseClips = getAvatarShowcaseClips(currentAv);
    const hdDemoUrl = getAvatarHdDemoUrl(currentAv);
    const needsBakeTip = en ? 'Complete baking all states in the Bake tab first' : '需先在烘焙页完成全部底片烘焙';
    const disabledRoleTip = en ? 'Enable this avatar first before creating a role' : '请先启用该形象后再新建角色';

    slot.innerHTML = `
      <div class="avatar-drawer-backdrop" id="avatarDrawerBackdrop">
        <aside class="avatar-drawer" role="dialog" aria-modal="true" aria-label="${escapeHtml(friendlyName)}">
          <div class="avatar-drawer-head">
            <div class="avatar-drawer-head-text">
              <div class="avatar-drawer-title-row">
                <h2>${escapeHtml(friendlyName)}</h2>
                <span class="badge ${curNeedsBake ? 'badge-warn' : (curEffectiveEnabled ? 'badge-ok' : 'badge-neutral')}" id="drawerStatusBadge">${escapeHtml(curNeedsBake ? (en ? 'Needs Bake' : '需烘焙') : (curEffectiveEnabled ? t('enabled', lang) : t('disabled', lang)))}</span>
              </div>
              <div class="avatar-drawer-sub" id="drawerAvatarSub">${escapeHtml(tagLine)}</div>
            </div>
            <button type="button" class="drawer-close-btn" id="drawerCloseBtn" aria-label="${escapeHtml(t('close', lang))}">×</button>
          </div>

          <div class="drawer-tabs" role="tablist">
            <button type="button" class="drawer-tab ${activeTab === 'preview' ? 'active' : ''}" role="tab" data-dtab="preview">${escapeHtml(en ? 'Preview' : '预览')}</button>
            <button type="button" class="drawer-tab ${activeTab === 'emotion' ? 'active' : ''}" role="tab" data-dtab="emotion">${escapeHtml(en ? 'Emotion' : '情绪')}</button>
            <button type="button" class="drawer-tab ${activeTab === 'background' ? 'active' : ''}" role="tab" data-dtab="background">${escapeHtml(en ? 'Background' : '背景')}</button>
            <button type="button" class="drawer-tab ${activeTab === 'bake' ? 'active' : ''}" role="tab" data-dtab="bake">${escapeHtml(en ? 'Bake' : '烘焙')}${showBakeDot ? `<span class="drawer-tab-dot ${initialBakeStatus === 'failed' ? 'is-danger' : ''}" id="drawerBakeTabDot"></span>` : `<span class="drawer-tab-dot" id="drawerBakeTabDot" style="display:none;"></span>`}</button>
          </div>

          <div class="avatar-drawer-body">
            <div class="drawer-tab-pane ${activeTab === 'preview' ? '' : 'hidden'}" data-dpane="preview">
              <div class="avatar-drawer-stage">
                ${posterUrl ? `<img class="avatar-drawer-poster" src="${escapeHtml(posterUrl)}" alt="${escapeHtml(friendlyName)}" />` : ''}
                ${activeState?.url
                  ? `<video id="drawerPreviewVideo" class="avatar-drawer-video" src="${escapeHtml(activeState.url)}" ${posterUrl ? `poster="${escapeHtml(posterUrl)}"` : ''} autoplay muted loop playsinline></video>`
                  : `<span class="drawer-no-preview">No Preview</span>`}
                ${hasStateLabel ? `<span class="drawer-state-pill" id="drawerStateLabel">${escapeHtml(stateLabelRaw)}</span>` : ''}
              </div>

              ${showcaseClips.length > 0 ? `
                <div class="drawer-demo-bar">
                  <button type="button" class="btn btn-sm btn-outline-ink drawer-demo-btn" id="drawerPlayDemoBtn" aria-pressed="false">
                    <span class="drawer-demo-btn-icon" aria-hidden="true">▶</span>
                    <span id="drawerPlayDemoBtnText">${escapeHtml(en ? 'Play Full Demo (Audio)' : '播放完整 Demo（有声）')}</span>
                  </button>
                  ${hdDemoUrl ? `<a class="drawer-demo-hd-link" href="${escapeHtml(hdDemoUrl)}" target="_blank" rel="noopener noreferrer" title="${escapeHtml(en ? 'Open HD voiced MP4 on GitHub Release' : '打开 GitHub Release 高清有声成品')}">${escapeHtml(en ? 'HD MP4 ↗' : '高清成品 ↗')}</a>` : ''}
                </div>
                <div class="drawer-demo-status hidden" id="drawerDemoStatus" aria-live="polite">
                  <div class="drawer-demo-status-top">
                    <span class="drawer-demo-seg" id="drawerDemoSegLabel"></span>
                    <span class="mono drawer-demo-count" id="drawerDemoCountLabel"></span>
                  </div>
                  <div class="drawer-demo-track"><div class="drawer-demo-fill" id="drawerDemoFill" style="width:0%"></div></div>
                  <div class="drawer-demo-caption" id="drawerDemoCaption"></div>
                </div>
              ` : ''}

              <div class="drawer-section" id="drawerPreviewStatesSection" ${states.length > 0 ? '' : 'style="display:none;"'}>
                <div class="drawer-section-label" id="drawerPreviewStatesLabel">${escapeHtml(en ? `Actions (${states.length})` : `动作预览（${states.length} 态）`)}</div>
                <div class="drawer-state-chips" id="drawerStateChips">
                  ${states.map((st, i) => `
                    <button type="button" class="drawer-state-chip ${activeState && st.key === activeState.key ? 'active' : ''}" data-state-idx="${i}" title="${escapeHtml(st.label)}">
                      ${escapeHtml(st.label)}
                    </button>
                  `).join('')}
                </div>
              </div>

              <div class="drawer-section">
                <div class="drawer-section-label">${escapeHtml(en ? 'Asset Details' : '资产信息')}</div>
                <div class="drawer-meta-grid">
                  <div class="drawer-meta-row">
                    <span class="drawer-meta-k">${escapeHtml(en ? 'Avatar ID' : '形象 ID')}</span>
                    <span class="drawer-meta-v mono">
                      <span class="drawer-id-text" title="${escapeHtml(techId)}">${escapeHtml(techId)}</span>
                      <button type="button" class="drawer-copy-btn" id="drawerCopyIdBtn">${escapeHtml(t('copy', lang))}</button>
                    </span>
                  </div>
                  <div class="drawer-meta-row">
                    <span class="drawer-meta-k">${escapeHtml(t('avatarScene', lang))}</span>
                    <span class="drawer-meta-v">${escapeHtml(getAvatarSceneLabel(getAvatarScene(currentAv), lang))}</span>
                  </div>
                  <div class="drawer-meta-row">
                    <span class="drawer-meta-k">${escapeHtml(en ? 'Source' : '来源')}</span>
                    <span class="drawer-meta-v">${escapeHtml(srcTag)}</span>
                  </div>
                  <div class="drawer-meta-row">
                    <span class="drawer-meta-k">${escapeHtml(en ? 'Format' : '规格')}</span>
                    <span class="drawer-meta-v mono">${escapeHtml(formatText)}</span>
                  </div>
                  <div class="drawer-meta-row">
                    <span class="drawer-meta-k">${escapeHtml(t('avatarLipMode', lang))}</span>
                    <span class="drawer-meta-v">${escapeHtml(lipLabel)}</span>
                  </div>
                </div>
              </div>
            </div>

            <div class="drawer-tab-pane ${activeTab === 'emotion' ? '' : 'hidden'}" data-dpane="emotion" id="drawerEmotionPane">
              <div class="callout callout-info">${escapeHtml(en ? 'Loading emotion mapping…' : '正在加载情绪映射摘要…')}</div>
            </div>

            <div class="drawer-tab-pane ${activeTab === 'background' ? '' : 'hidden'}" data-dpane="background" id="drawerBgPane">
              <div class="callout callout-info">${escapeHtml(en ? 'Loading background settings…' : '正在加载背景设置…')}</div>
            </div>

            <div class="drawer-tab-pane ${activeTab === 'bake' ? '' : 'hidden'}" data-dpane="bake" id="drawerBakePane">
              <div class="callout callout-info">${escapeHtml(en ? 'Loading bake status…' : '正在加载口型烘焙状态…')}</div>
            </div>
          </div>

          <div class="avatar-drawer-foot-wrap">
            <div class="drawer-foot-hint ${curNeedsBake || !curEffectiveEnabled ? '' : 'hidden'}" id="drawerFootHint">${escapeHtml(curNeedsBake ? needsBakeTip : (!curEffectiveEnabled ? (en ? 'Avatar is disabled; enable it before creating a role.' : '当前形象已停用，启用后方可用于新建角色') : ''))}</div>
            <div class="avatar-drawer-foot">
              <div class="drawer-foot-secondary">
                <button type="button" class="btn btn-sm" id="drawerRenameBtn">${escapeHtml(t('rename', lang))}</button>
                <button type="button" class="btn btn-sm" id="drawerToggleBtn" ${curNeedsBake ? 'disabled' : ''} title="${escapeHtml(curNeedsBake ? needsBakeTip : toggleLabel)}">${escapeHtml(toggleLabel)}</button>
                ${currentAv.source_type === 'builtin' ? '' : `<button type="button" class="btn btn-sm btn-ghost-danger" id="drawerDeleteBtn">${escapeHtml(t('delete', lang))}</button>`}
              </div>
              <button type="button" class="btn btn-primary" id="drawerUseRoleBtn" ${(curNeedsBake || !curEffectiveEnabled) ? 'disabled' : ''} title="${escapeHtml(curNeedsBake ? needsBakeTip : (!curEffectiveEnabled ? disabledRoleTip : ''))}">${escapeHtml(en ? 'Create Role with Avatar' : '用此形象新建角色')}</button>
            </div>
          </div>
        </aside>
      </div>
    `;

    const emoPane = slot.querySelector('#drawerEmotionPane');
    const bgPane = slot.querySelector('#drawerBgPane');
    const bakePane = slot.querySelector('#drawerBakePane');
    const bakeDot = slot.querySelector('#drawerBakeTabDot');

    const loadBgSummary = async () => {
      if (!bgPane || drawerClosed) return;
      try {
        const [bgRes, bgListRes] = await Promise.all([
          api.get(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}/background`),
          api.get('/api/v1/admin/backgrounds').catch(() => ({ backgrounds: [] })),
        ]);
        if (drawerClosed) return;
        const isGreen = Boolean(bgRes?.is_green_screen);
        const boundCount = Number(bgRes?.bound_role_count || 0);
        const avBgCfg = bgRes?.default_background_config || null;
        const resolvedCfg = bgRes?.background_config || null;
        const allBgs = Array.isArray(bgListRes?.backgrounds) ? bgListRes.backgrounds : [];
        const bgId = resolvedCfg?.background_id || null;
        const bgObj = bgId ? allBgs.find((b) => b.id === bgId) : null;
        const ck = resolvedCfg?.chroma_key || null;
        const ckEnabled = Boolean(ck?.enabled);

        const prevIsGreen = isAvatarGreenScreen(currentAv);
        currentAv = {
          ...currentAv,
          background_preset: bgRes?.background_preset || currentAv.background_preset,
          is_green_screen: isGreen,
          default_background_config: avBgCfg,
        };
        const avIdx = avatars.findIndex((x) => x.id === currentAv.id);
        if (avIdx >= 0) avatars[avIdx] = currentAv;

        if (prevIsGreen !== isGreen && typeof refreshAvatarListView === 'function') {
          refreshAvatarListView();
        } else {
          const cardEl = viewRoot.querySelector(`.avatar-card[data-avatar-card="${CSS.escape(currentAv.id)}"] .avatar-preview-wrap`);
          if (cardEl) {
            const prevBadge = cardEl.querySelector('.avatar-gs-badge');
            if (isGreen && !prevBadge) {
              const sp = document.createElement('span');
              sp.className = 'avatar-gs-badge';
              sp.textContent = en ? 'Green' : '绿幕';
              cardEl.appendChild(sp);
            } else if (!isGreen && prevBadge) {
              prevBadge.remove();
            }
          }
        }

        if (!isGreen) {
          bgPane.innerHTML = `
            <div class="drawer-section" style="margin-top:6px;">
              <div class="drawer-bg-locked-card">
                <div class="drawer-bg-locked-head">
                  <span class="badge badge-neutral">${escapeHtml(en ? 'Fixed Real Scene' : '固定实景背景')}</span>
                  ${boundCount > 0 ? `<span class="drawer-emo-count">${escapeHtml(en ? `${boundCount} role(s)` : `${boundCount} 个角色引用`)}</span>` : ''}
                </div>
                <p class="drawer-bg-locked-desc">${escapeHtml(en
                  ? 'This avatar uses a fixed real-scene background. Background replacement and chroma keying are disabled.'
                  : '当前为固定实景背景，不支持换背景。')}</p>
                <button type="button" class="btn btn-sm" id="drawerMarkGreenBtn">${escapeHtml(en ? 'Mark as Green Screen' : '如为纯绿幕底片，标记为绿幕')}</button>
              </div>
            </div>
          `;
          bgPane.querySelector('#drawerMarkGreenBtn')?.addEventListener('click', async () => {
            try {
              await api.patch(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}/background-preset`, {
                background_preset: 'green_screen',
              });
              toast(en ? 'Marked as green screen' : '已标记为绿幕形象，背景与抠像已解锁');
              await loadBgSummary();
            } catch (err) {
              showError(err);
            }
          });
          return;
        }

        const statusBadgeCls = ckEnabled ? 'badge-ok' : 'badge-neutral';
        const statusBadgeText = ckEnabled
          ? (en ? 'Green screen keying on' : '已开启绿幕抠像')
          : (bgId ? (en ? 'Background only' : '仅换背景图') : (en ? 'Original frame' : '原画面未抠像'));
        const bgName = bgObj?.display_name || (en ? 'No background (transparent)' : '无背景（透明 / 原画）');
        const ratioText = bgObj
          ? (bgObj.height >= bgObj.width ? (en ? '9:16 Portrait' : '9:16 竖版') : (en ? '16:9 Landscape' : '16:9 横版'))
          : (en ? '9:16 Portrait' : '9:16 竖版');
        const paramLine = `${ck?.key_color || '#00FF00'} · Sim ${Number(ck?.similarity ?? 0.14).toFixed(2)} · Spill ${Number(ck?.spill ?? 0.65).toFixed(2)}`;
        const hasConfig = Boolean(avBgCfg && (avBgCfg.background_id || avBgCfg.chroma_key?.enabled));
        const bgThumbUrl = bgObj?.url || resolvedCfg?.background_url || '';

        bgPane.innerHTML = `
          <div class="drawer-section" style="margin-top:6px;">
            <div class="drawer-emo-head">
              <span class="badge ${statusBadgeCls}">${escapeHtml(statusBadgeText)}</span>
              <span class="drawer-emo-count">${escapeHtml(en ? `${boundCount} role(s)` : `${boundCount} 个角色引用`)}</span>
            </div>
            <div class="drawer-bg-summary-card">
              <div class="drawer-bg-thumb ${bgThumbUrl ? '' : 'checker-bg'}">
                ${bgThumbUrl ? `<div class="drawer-bg-thumb-layer" style="background-image:url('${escapeHtml(bgThumbUrl)}');"></div>` : ''}
                ${posterUrl ? `<img src="${escapeHtml(posterUrl)}" alt="${escapeHtml(friendlyName)}" />` : ''}
              </div>
              <div class="drawer-bg-meta">
                <div class="drawer-bg-name">${escapeHtml(bgName)}</div>
                <div class="drawer-bg-ratio">${escapeHtml(ratioText)}</div>
                <div class="drawer-bg-params mono">${escapeHtml(paramLine)}</div>
              </div>
            </div>
            <div class="drawer-bg-actions">
              <button type="button" class="btn btn-primary" style="width:100%;" id="drawerOpenBgModalBtn">${escapeHtml(en ? 'Adjust Background & Keying ↗' : '调整背景与抠像 ↗')}</button>
              ${hasConfig ? `<button type="button" class="btn btn-sm" style="width:100%;" id="drawerResetBgBtn">${escapeHtml(en ? 'Restore Original Frame' : '还原原画面')}</button>` : ''}
              <button type="button" class="drawer-bg-unmark-link" id="drawerUnmarkGreenBtn">${escapeHtml(en ? 'Switch back to fixed real scene' : '取消绿幕标记，恢复为固定实景')}</button>
            </div>
          </div>
        `;

        bgPane.querySelector('#drawerOpenBgModalBtn')?.addEventListener('click', () => {
          void openAvatarBackgroundEditor({
            api,
            getLang: () => lang,
            toast,
            showError,
            confirmDialog,
            avatar: currentAv,
            previewUrl: activeState?.url || '',
            posterUrl,
            onSaved: () => { void loadBgSummary(); },
          });
        });

        bgPane.querySelector('#drawerResetBgBtn')?.addEventListener('click', async () => {
          try {
            await api.put(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}/background`, null);
            toast(en ? 'Restored original frame' : '已还原原画面');
            await loadBgSummary();
          } catch (err) {
            showError(err);
          }
        });

        bgPane.querySelector('#drawerUnmarkGreenBtn')?.addEventListener('click', async () => {
          const ok = await confirmDialog(
            en
              ? 'Switch back to fixed real scene? Active keying and background binding will be cleared.'
              : '切换回固定实景后，当前形象的抠像与背景启用态将被清空，确认继续？',
            { danger: false },
          );
          if (!ok) return;
          try {
            await api.patch(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}/background-preset`, {
              background_preset: 'real_scene',
            });
            toast(en ? 'Switched to fixed real scene' : '已切回固定实景');
            await loadBgSummary();
          } catch (err) {
            showError(err);
          }
        });
      } catch (err) {
        if (!drawerClosed && bgPane) {
          bgPane.innerHTML = `<div class="callout callout-danger">${escapeHtml(err?.message || String(err))}</div>`;
        }
      }
    };

    const loadEmotionSummary = async () => {
      if (!emoPane || drawerClosed) return;
      try {
        const res = await api.get(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}/emotion-profile`);
        if (drawerClosed) return;
        const rows = Array.isArray(res?.profile?.rows) ? res.profile.rows.filter((r) => r.enabled !== false) : [];
        const src = res?.source || 'builtin_default';
        const isBuiltinAv = currentAv.source_type === 'builtin';
        const srcLabel = src === 'avatar_default'
          ? (en ? 'Avatar default (modified)' : '形象默认（已修改）')
          : (src === 'manifest_auto' && !isBuiltinAv
            ? (en ? 'Auto-draft' : '新导入草稿')
            : (en ? 'Avatar default' : '形象默认'));
        const srcCls = src === 'avatar_default' ? 'badge-ok' : 'badge-neutral';
        emoPane.innerHTML = `
          <div class="drawer-section" style="margin-top:6px;">
            <div class="drawer-emo-head">
              <span class="badge ${srcCls}">${escapeHtml(srcLabel)}</span>
              <span class="drawer-emo-count">${escapeHtml(en ? `${rows.length} tokens` : `${rows.length} 条启用`)}</span>
            </div>
            <div class="emo-mini-list">
              ${rows.length === 0
                ? `<div class="emo-mini-row"><span style="color:var(--ta-text-muted);">${escapeHtml(en ? 'No mappings configured' : '暂无情绪映射')}</span></div>`
                : rows.map((r) => `
                  <div class="emo-mini-row">
                    <span class="emo-token-pill">[emo:${escapeHtml(r.token)}]</span>
                    <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ta-heading);" title="${escapeHtml(r.description)}">${escapeHtml(r.description)}</span>
                    <span class="mono" style="font-size:11px;color:var(--ta-text-muted);">${(r.variants || []).length} ${escapeHtml(en ? 'clip' : '条')}</span>
                  </div>
                `).join('')}
            </div>
            <div style="margin-top:12px;">
              <button type="button" class="btn btn-outline-ink" style="width:100%;" id="drawerOpenEmoEditorBtn">${escapeHtml(en ? 'Edit full mapping table ↗' : '编辑完整映射表 ↗')}</button>
            </div>
          </div>
        `;
        emoPane.querySelector('#drawerOpenEmoEditorBtn')?.addEventListener('click', () => {
          void openEmotionEditor({
            api,
            getLang: () => lang,
            toast,
            showError,
            confirmDialog,
            targetType: 'avatar',
            targetId: currentAv.id,
            targetName: friendlyName,
            avatarId: currentAv.id,
            isBuiltin: currentAv.source_type === 'builtin',
            onSaved: () => { void loadEmotionSummary(); },
          });
        });
      } catch (err) {
        if (!drawerClosed && emoPane) {
          emoPane.innerHTML = `<div class="callout callout-danger">${escapeHtml(err?.message || String(err))}</div>`;
        }
      }
    };

    let addClipOpen = false;
    let addClipUploading = false;
    let latestBakeRes = null;
    let drawerDemoActive = false;
    let drawerDemoToken = 0;
    let drawerLastStateIdx = Math.max(0, states.findIndex((s) => activeState && s.key === activeState.key));

    const openDrawerEmotionEditor = () => {
      void openEmotionEditor({
        api,
        getLang: () => lang,
        toast,
        showError,
        confirmDialog,
        targetType: 'avatar',
        targetId: currentAv.id,
        targetName: friendlyName,
        avatarId: currentAv.id,
        isBuiltin: currentAv.source_type === 'builtin',
        onSaved: () => {
          void loadEmotionSummary();
          void loadBakeJobs({ silent: true });
        },
      });
    };

    const setDrawerStageLabel = (rawLabel) => {
      const stageEl = slot.querySelector('.avatar-drawer-stage');
      const nextLabel = String(rawLabel || '').trim();
      const showLabel = Boolean(nextLabel && nextLabel !== '—' && nextLabel !== '-');
      let labelEl = slot.querySelector('#drawerStateLabel');
      if (showLabel) {
        if (!labelEl && stageEl) {
          labelEl = document.createElement('span');
          labelEl.className = 'drawer-state-pill';
          labelEl.id = 'drawerStateLabel';
          stageEl.appendChild(labelEl);
        }
        if (labelEl) labelEl.textContent = nextLabel;
      } else if (labelEl) {
        labelEl.remove();
      }
    };

    const stopDrawerDemo = ({ restoreState = false, releaseAudio = false } = {}) => {
      drawerDemoToken += 1;
      const wasActive = drawerDemoActive;
      drawerDemoActive = false;
      const vidEl = slot.querySelector('#drawerPreviewVideo');
      if (vidEl) {
        vidEl.onended = null;
        vidEl.onerror = null;
        vidEl.muted = true;
        vidEl.loop = true;
        if (releaseAudio) {
          vidEl.pause();
          vidEl.removeAttribute('src');
          vidEl.load();
        }
      }
      const playBtn = slot.querySelector('#drawerPlayDemoBtn');
      const playBtnText = slot.querySelector('#drawerPlayDemoBtnText');
      const playBtnIcon = playBtn?.querySelector('.drawer-demo-btn-icon');
      const statusEl = slot.querySelector('#drawerDemoStatus');
      if (playBtn) {
        playBtn.classList.remove('is-playing');
        playBtn.setAttribute('aria-pressed', 'false');
      }
      if (playBtnIcon) playBtnIcon.textContent = '▶';
      if (playBtnText) playBtnText.textContent = en ? 'Play Full Demo (Audio)' : '播放完整 Demo（有声）';
      if (statusEl) statusEl.classList.add('hidden');
      if (restoreState && wasActive && vidEl && !releaseAudio) {
        const st = states[drawerLastStateIdx] || states[0];
        if (st?.url) {
          vidEl.src = st.url;
          vidEl.muted = true;
          vidEl.loop = true;
          setDrawerStageLabel(st.label);
          vidEl.play().catch(() => {});
        }
        slot.querySelectorAll('.drawer-state-chip').forEach((c) => {
          c.classList.toggle('active', Number(c.dataset.stateIdx) === drawerLastStateIdx);
        });
      }
    };

    const startDrawerDemo = () => {
      const vidEl = slot.querySelector('#drawerPreviewVideo');
      if (!vidEl || showcaseClips.length === 0) return;
      stopDrawerDemo({ restoreState: false });
      const myToken = ++drawerDemoToken;
      drawerDemoActive = true;
      let mutedNotified = false;

      const playBtn = slot.querySelector('#drawerPlayDemoBtn');
      const playBtnText = slot.querySelector('#drawerPlayDemoBtnText');
      const playBtnIcon = playBtn?.querySelector('.drawer-demo-btn-icon');
      const statusEl = slot.querySelector('#drawerDemoStatus');
      const segLabel = slot.querySelector('#drawerDemoSegLabel');
      const countLabel = slot.querySelector('#drawerDemoCountLabel');
      const fillEl = slot.querySelector('#drawerDemoFill');
      const captionEl = slot.querySelector('#drawerDemoCaption');

      if (playBtn) {
        playBtn.classList.add('is-playing');
        playBtn.setAttribute('aria-pressed', 'true');
      }
      if (playBtnIcon) playBtnIcon.textContent = '⏹';
      if (playBtnText) playBtnText.textContent = en ? 'Stop / Back to State Preview' : '停止 / 返回单态预览';
      if (statusEl) statusEl.classList.remove('hidden');
      slot.querySelectorAll('.drawer-state-chip').forEach((c) => c.classList.remove('active'));

      const playIdx = (idx) => {
        if (myToken !== drawerDemoToken || drawerClosed) return;
        if (idx >= showcaseClips.length) {
          stopDrawerDemo({ restoreState: true });
          return;
        }
        const clip = showcaseClips[idx];
        const tag = clip.emo || clip.state || `clip_${idx + 1}`;
        const pct = Math.round(((idx + 1) / showcaseClips.length) * 100);
        setDrawerStageLabel(`Demo ${idx + 1}/${showcaseClips.length} · ${tag}`);
        if (segLabel) segLabel.textContent = en ? `Segment: ${tag}` : `当前段：${tag}`;
        if (countLabel) countLabel.textContent = `${idx + 1} / ${showcaseClips.length}`;
        if (fillEl) fillEl.style.width = `${pct}%`;
        if (captionEl) captionEl.textContent = String((en ? (clip.text_en || clip.text_zh) : clip.text_zh) || '');

        vidEl.onended = () => {
          if (myToken !== drawerDemoToken || drawerClosed) return;
          playIdx(idx + 1);
        };
        vidEl.onerror = () => {
          if (myToken !== drawerDemoToken || drawerClosed) return;
          playIdx(idx + 1);
        };
        vidEl.loop = false;
        vidEl.muted = false;
        vidEl.src = clip.url;
        vidEl.play().catch(() => {
          if (myToken !== drawerDemoToken || drawerClosed) return;
          vidEl.muted = true;
          if (!mutedNotified) {
            mutedNotified = true;
            toast(en ? 'Autoplay audio blocked — playing muted' : '浏览器限制自动出声，已静音播放');
          }
          vidEl.play().catch(() => {
            if (myToken === drawerDemoToken && !drawerClosed) playIdx(idx + 1);
          });
        });
      };

      playIdx(0);
    };

    const bindDrawerStateChips = () => {
      const vidEl = slot.querySelector('#drawerPreviewVideo');
      slot.querySelectorAll('.drawer-state-chip').forEach((chip) => {
        chip.onclick = () => {
          const idx = Number(chip.dataset.stateIdx);
          const st = states[idx];
          if (!st || !vidEl) return;
          stopDrawerDemo({ restoreState: false });
          drawerLastStateIdx = idx;
          slot.querySelectorAll('.drawer-state-chip').forEach((c) => c.classList.remove('active'));
          chip.classList.add('active');
          vidEl.muted = true;
          vidEl.loop = true;
          vidEl.src = st.url;
          setDrawerStageLabel(st.label);
          vidEl.play().catch(() => {});
        };
      });
    };

    const refreshPreviewChips = () => {
      states = getStateList(currentAv);
      const sec = slot.querySelector('#drawerPreviewStatesSection');
      const lbl = slot.querySelector('#drawerPreviewStatesLabel');
      const chipsWrap = slot.querySelector('#drawerStateChips');
      const subEl = slot.querySelector('#drawerAvatarSub');
      if (subEl) subEl.textContent = getAvatarTag(currentAv, lang);
      if (sec) sec.style.display = states.length > 0 ? '' : 'none';
      if (lbl) lbl.textContent = en ? `Actions (${states.length})` : `动作预览（${states.length} 态）`;
      if (drawerLastStateIdx >= states.length) drawerLastStateIdx = 0;
      if (chipsWrap) {
        chipsWrap.innerHTML = states.map((st, i) => `
          <button type="button" class="drawer-state-chip ${!drawerDemoActive && i === drawerLastStateIdx ? 'active' : ''}" data-state-idx="${i}" title="${escapeHtml(st.label)}">
            ${escapeHtml(st.label)}
          </button>
        `).join('');
        bindDrawerStateChips();
      }
    };

    drawerCleanupFn = () => stopDrawerDemo({ restoreState: false, releaseAudio: true });

    const syncDrawerAvailability = () => {
      const nb = isNeedsBake(currentAv);
      const eff = isEffectiveEnabled(currentAv);
      const badgeEl = slot.querySelector('#drawerStatusBadge');
      const togBtn = slot.querySelector('#drawerToggleBtn');
      const useBtn = slot.querySelector('#drawerUseRoleBtn');
      const hintEl = slot.querySelector('#drawerFootHint');
      const nextTogLabel = nb
        ? (en ? 'Enable' : '启用')
        : (currentAv.is_enabled ? (en ? 'Disable' : '停用') : (en ? 'Enable' : '启用'));
      if (badgeEl) {
        badgeEl.className = `badge ${nb ? 'badge-warn' : (eff ? 'badge-ok' : 'badge-neutral')}`;
        badgeEl.textContent = nb ? (en ? 'Needs Bake' : '需烘焙') : (eff ? t('enabled', lang) : t('disabled', lang));
      }
      if (togBtn) {
        togBtn.textContent = nextTogLabel;
        togBtn.disabled = nb;
        togBtn.title = nb ? needsBakeTip : nextTogLabel;
      }
      if (useBtn) {
        useBtn.disabled = nb || !eff;
        useBtn.title = nb ? needsBakeTip : (!eff ? disabledRoleTip : '');
      }
      if (hintEl) {
        const msg = nb
          ? needsBakeTip
          : (!eff ? (en ? 'Avatar is disabled; enable it before creating a role.' : '当前形象已停用，启用后方可用于新建角色') : '');
        hintEl.textContent = msg;
        hintEl.classList.toggle('hidden', !msg);
      }
    };

    const renderBakeData = (bakeRes) => {
      if (!bakePane || drawerClosed) return;
      latestBakeRes = bakeRes;
      const isBuiltin = currentAv.source_type === 'builtin';
      const bakeVm = computeAvatarBakeViewModel({
        avatar: currentAv,
        states: getStateList(currentAv),
        bakeRes: {
          ...(bakeRes || {}),
          state_bindings: (bakeRes && typeof bakeRes.state_bindings === 'object' && bakeRes.state_bindings) ? bakeRes.state_bindings : {},
        },
        gpuAvailable,
        lang,
      });
      const {
        activeJob,
        latestJob,
        jobStates,
        displayPct,
        badgeCls,
        badgeText,
        fillCls,
        metaLeftText,
        errMsg,
        latestJobStatus,
        effectiveGpuAvailable,
        workerOfflineHint,
        showBakeDot: nextShowDot,
        bakeDotDanger,
        canCancel,
        canRetry,
        canStartBake,
        startButtonMode,
        startButtonPrimary,
        targetBakeStates,
      } = bakeVm;

      // Sync live Worker bake readiness back into drawer header/footer & gallery card
      const prevNeedsBake = isNeedsBake(currentAv);
      if (typeof bakeRes?.needs_bake === 'boolean') {
        currentAv = {
          ...currentAv,
          needs_bake: bakeRes.needs_bake,
          worker_baked_state: bakeRes.worker_baked_state || currentAv.worker_baked_state,
          effective_enabled: bakeRes.effective_enabled !== undefined
            ? Boolean(bakeRes.effective_enabled)
            : (Boolean(currentAv.is_enabled) && !bakeRes.needs_bake),
        };
      } else if (bakeVm.workerBakedKnown) {
        const requiresLipSync = currentAv.lip_sync_req !== false
          && currentAv.manifest?.lip_sync_required !== false
          && currentAv.lip_mode !== 'animated_talk';
        const nextNeedsBake = Boolean(requiresLipSync && !bakeVm.allReady);
        currentAv = {
          ...currentAv,
          needs_bake: nextNeedsBake,
          worker_baked_state: bakeVm.allReady ? 'ready' : (bakeVm.readyCount > 0 ? 'partial' : 'unbaked'),
          effective_enabled: Boolean(currentAv.is_enabled) && !nextNeedsBake,
        };
      }
      const avIdx = avatars.findIndex((x) => x.id === currentAv.id);
      if (avIdx >= 0) avatars[avIdx] = currentAv;
      syncDrawerAvailability();
      if (prevNeedsBake !== isNeedsBake(currentAv)) {
        if (typeof refreshAvatarListView === 'function') refreshAvatarListView();
        if (prevNeedsBake && !isNeedsBake(currentAv)) {
          toast(en ? 'All states baked — avatar is now ready to enable or use' : '全部底片烘焙完成，现已可启用或新建角色');
        }
      }

      if (bakeDot) {
        bakeDot.style.display = nextShowDot ? '' : 'none';
        bakeDot.classList.toggle('is-danger', bakeDotDanger);
      }

      const bakeDisabledTip = !effectiveGpuAvailable
        ? (en ? 'GPU Worker unavailable in Mock mode' : '无 GPU 演练模式下暂不可烘焙')
        : (canCancel ? (en ? 'Bake job in progress' : '已有烘焙任务进行中') : (en ? 'Bake this clip only' : '仅烘焙该条底片'));
      const startBtnLabel = startButtonMode === 'rebake_all'
        ? (en ? 'Re-bake All' : '全量重烘')
        : (en ? 'Bake Now' : '立即烘焙');
      const startBtnTitle = !effectiveGpuAvailable
        ? (en ? 'GPU Worker unavailable in Mock mode' : '无 GPU 演练模式下暂不可烘焙')
        : (startButtonMode === 'rebake_all'
          ? (en ? 'Re-bake all states' : '全量重新烘焙全部状态')
          : (targetBakeStates
            ? (en ? `Bake ${targetBakeStates.length} unbaked state(s)` : `仅烘焙未就绪的 ${targetBakeStates.length} 个状态`)
            : (en ? 'Bake all states now' : '立即烘焙全部底片状态')));

      const renderBindingsCell = (bindings, sid) => {
        if (!Array.isArray(bindings) || bindings.length === 0) {
          return `<button type="button" class="bake-unbind-link" data-bind-state="${escapeHtml(sid)}" title="${escapeHtml(en ? 'Open Emotion Editor to bind token' : '前往情绪映射编辑器绑定 token')}">${escapeHtml(en ? 'Unbound · Bind ↗' : '未绑定 · 去绑定 ↗')}</button>`;
        }
        const shown = bindings.slice(0, 2);
        const rest = bindings.length - shown.length;
        const fullTitle = bindings.map((tk) => `[emo:${tk}]`).join(', ');
        return `
          <div class="bake-bind-list" title="${escapeHtml(fullTitle)}">
            ${shown.map((tk) => `<span class="bake-bind-pill">[${escapeHtml(tk)}]</span>`).join('')}
            ${rest > 0 ? `<span class="bake-bind-more">+${rest}</span>` : ''}
          </div>
        `;
      };

      bakePane.innerHTML = `
        <div class="bake-summary-card">
          <div class="bake-summary-top">
            <span class="badge ${badgeCls}">${escapeHtml(badgeText)}</span>
            <span class="bake-engine-tag">${escapeHtml(latestJob?.engine || currentAv.bake_engine || 'musetalk 1.5')}</span>
          </div>
          <div class="bake-progress-track">
            <div class="bake-progress-fill ${fillCls}" style="width:${displayPct}%"></div>
          </div>
          <div class="bake-meta-line">
            <span>${escapeHtml(metaLeftText)}</span>
            <span class="mono">${displayPct}%</span>
          </div>
          ${errMsg && latestJobStatus === 'failed' ? `<div class="callout callout-danger" style="margin-top:10px;padding:8px 10px;font-size:12px;">${escapeHtml(errMsg)}</div>` : ''}
          ${workerOfflineHint ? `<div class="callout callout-info" style="margin-top:10px;padding:8px 10px;font-size:12px;">${escapeHtml(workerOfflineHint)}</div>` : ''}
          ${!effectiveGpuAvailable ? `<div class="callout callout-warn" style="margin-top:10px;padding:8px 10px;font-size:12px;">${escapeHtml(en ? 'Mock mode (no GPU Worker connected). Baking is disabled until a GPU Worker is configured.' : '当前为无 GPU 演练模式，暂不可发起真实口型烘焙。接入 GPU Worker 后可随时点击补烘。')}</div>` : ''}
        </div>

        <div class="bake-actions-bar" style="margin-top:12px;">
          <button type="button" class="btn btn-sm ${startButtonPrimary ? '' : 'btn-primary'}" id="bakeAddClipBtn" ${isBuiltin ? 'disabled' : ''} title="${escapeHtml(isBuiltin ? (en ? 'Built-in template is read-only' : '内置模板为只读，请先导入自定义形象') : (en ? 'Upload a single state clip' : '上传单条新动作底片'))}">${escapeHtml(en ? '+ Add Clip' : '+ 添加底片')}</button>
          ${canCancel ? `<button type="button" class="btn btn-sm btn-ghost-danger" id="bakeCancelBtn">${escapeHtml(en ? 'Cancel' : '取消')}</button>` : ''}
          ${canRetry ? `<button type="button" class="btn btn-sm" id="bakeRetryBtn" ${effectiveGpuAvailable ? '' : 'disabled'}>${escapeHtml(en ? 'Retry Failed' : '重试失败态')}</button>` : ''}
          ${canStartBake ? `<button type="button" class="btn btn-sm ${startButtonPrimary ? 'btn-primary' : ''}" id="bakeStartBtn" ${effectiveGpuAvailable ? '' : 'disabled'} title="${escapeHtml(startBtnTitle)}">${escapeHtml(startBtnLabel)}</button>` : ''}
        </div>
        ${isBuiltin ? `<div class="bake-readonly-hint">${escapeHtml(en ? 'Built-in template is read-only. Import a custom avatar first to add clips.' : '内置模板为只读，请先导入自定义形象后再添加底片。')}</div>` : ''}

        ${!isBuiltin && addClipOpen ? `
          <div class="bake-add-clip-panel" id="bakeAddClipPanel">
            <form id="bakeAddClipForm">
              <div class="bake-add-clip-head">
                <span class="bake-add-clip-title">${escapeHtml(en ? 'Add Single Clip' : '添加单条动作底片')}</span>
                <button type="button" class="bake-add-clip-close" id="bakeAddClipCloseBtn" aria-label="${escapeHtml(t('close', lang))}">×</button>
              </div>
              <div class="field">
                <label>${escapeHtml(en ? 'Video File (.mp4 / .mov)' : '选择底片视频（.mp4 / .mov）')}</label>
                <input class="input" type="file" name="file" accept=".mp4,.mov,video/mp4,video/quicktime" required />
              </div>
              <div class="bake-add-clip-grid">
                <div class="field">
                  <label>${escapeHtml(en ? 'Action ID' : '动作 ID')}</label>
                  <input class="input mono" type="text" name="state_id" placeholder="wave_bye" pattern="^[a-z][a-z0-9_]{1,31}$" required />
                </div>
                <div class="field">
                  <label>${escapeHtml(en ? 'Display Label (optional)' : '中文显示名（可选）')}</label>
                  <input class="input" type="text" name="label" placeholder="${escapeHtml(en ? 'Wave goodbye' : '挥手告别')}" maxlength="60" />
                </div>
              </div>
              <label class="bake-add-clip-check">
                <input type="checkbox" name="replace" value="true" />
                <span>${escapeHtml(en ? 'Overwrite if Action ID already exists' : '若动作 ID 已存在则覆盖替换')}</span>
              </label>
              <label class="bake-add-clip-check ${effectiveGpuAvailable ? '' : 'is-disabled'}">
                <input type="checkbox" name="bake_now" value="true" ${effectiveGpuAvailable ? '' : 'disabled'} />
                <span>${escapeHtml(en ? 'Bake immediately after upload (GPU required)' : '上传后立即烘焙（需 GPU）')}</span>
              </label>
              <div class="bake-add-clip-note">${escapeHtml(en ? 'New clips must be bound to an emotion token in the Emotion tab before triggering in chat.' : '新底片需在「情绪」中绑定 token 后才会在对话中触发。')}</div>
              <div class="bake-add-clip-foot">
                <button type="button" class="btn btn-sm" id="bakeAddClipCancelBtn" ${addClipUploading ? 'disabled' : ''}>${escapeHtml(t('cancel', lang))}</button>
                <button type="submit" class="btn btn-sm btn-primary" id="bakeAddClipSubmitBtn" ${addClipUploading ? 'disabled' : ''}>${escapeHtml(addClipUploading ? (en ? 'Uploading…' : '上传并标准化中…') : (en ? 'Upload Clip' : '上传底片'))}</button>
              </div>
            </form>
          </div>
        ` : ''}

        ${jobStates.length > 0 ? `
          <div class="drawer-section" style="margin-top:14px;">
            <div class="drawer-section-label">${escapeHtml(en ? 'Per-state Status' : '各态明细')}</div>
            <table class="bake-table">
              <thead>
                <tr>
                  <th class="bake-th-state">${escapeHtml(en ? 'State' : '态')}</th>
                  <th class="bake-th-bind">${escapeHtml(en ? 'Emotion' : '情绪绑定')}</th>
                  <th class="bake-th-status">${escapeHtml(en ? 'Status' : '状态')}</th>
                  <th class="bake-th-action">${escapeHtml(en ? 'Action' : '操作')}</th>
                </tr>
              </thead>
              <tbody>
                ${jobStates.map((st) => `
                    <tr>
                      <td class="mono bake-col-state" title="${escapeHtml(st.label || st.state_id)}">${escapeHtml(st.state_id || '')}</td>
                      <td class="bake-col-bind">${renderBindingsCell(st.bindings, st.state_id)}</td>
                      <td class="bake-col-status"><span class="bake-state-txt ${escapeHtml(st.statusCls)}">${escapeHtml(st.statusLabel)}</span></td>
                      <td class="bake-col-action">
                        <button type="button" class="btn btn-xs bake-state-btn" data-bake-state="${escapeHtml(st.state_id || '')}" ${(!effectiveGpuAvailable || canCancel) ? 'disabled' : ''} title="${escapeHtml(bakeDisabledTip)}">${escapeHtml(en ? 'Bake' : '烘焙')}</button>
                      </td>
                    </tr>
                  `).join('')}
              </tbody>
            </table>
          </div>
        ` : ''}
      `;

      bakePane.querySelector('#bakeAddClipBtn')?.addEventListener('click', () => {
        if (isBuiltin) return;
        addClipOpen = !addClipOpen;
        renderBakeData(latestBakeRes);
      });

      const closeAddClipForm = () => {
        if (addClipUploading) return;
        addClipOpen = false;
        renderBakeData(latestBakeRes);
      };
      bakePane.querySelector('#bakeAddClipCloseBtn')?.addEventListener('click', closeAddClipForm);
      bakePane.querySelector('#bakeAddClipCancelBtn')?.addEventListener('click', closeAddClipForm);

      bakePane.querySelector('#bakeAddClipForm')?.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (addClipUploading) return;
        const formEl = e.currentTarget;
        const fd = new FormData(formEl);
        const sid = String(fd.get('state_id') || '').trim();
        if (!/^[a-z][a-z0-9_]{1,31}$/.test(sid)) {
          toast(en ? 'Action ID must match ^[a-z][a-z0-9_]{1,31}$' : '动作 ID 须为小写字母开头，仅含小写字母/数字/下划线（2–32 位）', 'error');
          return;
        }
        fd.set('state_id', sid);
        fd.set('replace', formEl.querySelector('[name="replace"]')?.checked ? 'true' : 'false');
        fd.set('bake_now', formEl.querySelector('[name="bake_now"]')?.checked ? 'true' : 'false');

        addClipUploading = true;
        const submitBtn = bakePane.querySelector('#bakeAddClipSubmitBtn');
        if (submitBtn) {
          submitBtn.disabled = true;
          submitBtn.textContent = en ? 'Uploading…' : '上传并标准化中…';
        }
        try {
          const res = await api.post(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}/clips`, fd);
          if (res?.avatar) {
            currentAv = res.avatar;
            const idx = avatars.findIndex((x) => x.id === currentAv.id);
            if (idx >= 0) avatars[idx] = currentAv;
            if (typeof refreshAvatarListView === 'function') refreshAvatarListView();
            refreshPreviewChips();
          }
          addClipOpen = false;
          toast(
            res?.replaced
              ? (en ? `Replaced clip "${sid}"` : `已替换底片「${sid}」`)
              : (en ? `Added clip "${sid}" — bind it in Emotion tab to use in chat` : `已添加底片「${sid}」，请前往「情绪」绑定 token`),
          );
          await loadBakeJobs();
          void loadEmotionSummary();
        } catch (err) {
          showError(err);
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = en ? 'Upload Clip' : '上传底片';
          }
        } finally {
          addClipUploading = false;
        }
      });

      bakePane.querySelectorAll('.bake-unbind-link').forEach((btn) => {
        btn.addEventListener('click', () => openDrawerEmotionEditor());
      });

      bakePane.querySelectorAll('.bake-state-btn').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const stateId = String(btn.dataset.bakeState || '').trim();
          if (!stateId || !effectiveGpuAvailable || canCancel) return;
          try {
            await api.post(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}/bake`, {
              engine: 'musetalk',
              states: [stateId],
            });
            toast(en ? `Queued single-state bake for "${stateId}"` : `已发起单态烘焙「${stateId}」`);
            await loadBakeJobs();
          } catch (err) {
            showError(err);
          }
        });
      });

      bakePane.querySelector('#bakeCancelBtn')?.addEventListener('click', async () => {
        if (!activeJob) return;
        try {
          await api.post(`/api/v1/admin/bake-jobs/${encodeURIComponent(activeJob.id)}/cancel`, {});
          toast(en ? 'Bake cancelled' : '已取消烘焙任务');
          await loadBakeJobs();
        } catch (err) { showError(err); }
      });

      bakePane.querySelector('#bakeRetryBtn')?.addEventListener('click', async () => {
        if (!latestJob) return;
        try {
          await api.post(`/api/v1/admin/bake-jobs/${encodeURIComponent(latestJob.id)}/retry`, {});
          toast(en ? 'Retry queued' : '已提交失败态重试');
          await loadBakeJobs();
        } catch (err) { showError(err); }
      });

      bakePane.querySelector('#bakeStartBtn')?.addEventListener('click', async () => {
        if (!effectiveGpuAvailable || canCancel) return;
        try {
          const payload = (Array.isArray(targetBakeStates) && targetBakeStates.length > 0)
            ? { engine: 'musetalk', states: targetBakeStates }
            : { engine: 'musetalk' };
          await api.post(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}/bake`, payload);
          toast(en ? 'Bake queued' : '已加入 MuseTalk 1.5 烘焙队列');
          await loadBakeJobs();
        } catch (err) { showError(err); }
      });

      if (canCancel) {
        if (!drawerBakeTimer) {
          drawerBakeTimer = setInterval(() => {
            if (drawerClosed) {
              stopDrawerBakePoll();
              return;
            }
            void loadBakeJobs({ silent: true });
          }, 2000);
        }
      } else {
        stopDrawerBakePoll();
      }
    };

    let wasBakePolling = false;
    const loadBakeJobs = async ({ silent = false } = {}) => {
      if (!bakePane || drawerClosed) return;
      try {
        const res = await api.get(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}/bake-jobs`);
        if (drawerClosed) return;
        const hasActive = Boolean(res?.active_job && ['queued', 'baking'].includes(res.active_job.status));
        const latestStatus = String(res?.jobs?.[0]?.status || '').toLowerCase();
        const localHasUnbakedState = Object.values(currentAv?.manifest?.states || {}).some(
          (st) => st && typeof st === 'object' && String(st.bake_status || '').toLowerCase() === 'uploaded',
        );
        const transitionedToTerminal = wasBakePolling && !hasActive;
        const needRefreshAvatar = transitionedToTerminal || (latestStatus === 'ready' && (localHasUnbakedState || isNeedsBake(currentAv)));
        wasBakePolling = hasActive;
        if (needRefreshAvatar) {
          try {
            const avRes = await api.get(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}`);
            if (!drawerClosed && avRes?.avatar) {
              currentAv = avRes.avatar;
              const idx = avatars.findIndex((a) => a.id === currentAv.id);
              if (idx >= 0) avatars[idx] = currentAv;
              refreshPreviewChips();
              syncDrawerAvailability();
              renderGrid();
            }
          } catch {
            // keep best-effort render with latest bakeRes
          }
        }
        if (drawerClosed) return;
        renderBakeData(res);
      } catch (err) {
        if (!silent && !drawerClosed && bakePane) {
          bakePane.innerHTML = `<div class="callout callout-danger">${escapeHtml(err?.message || String(err))}</div>`;
        }
      }
    };

    const setDrawerTab = (tabName) => {
      if (tabName !== 'preview' && drawerDemoActive) {
        stopDrawerDemo({ restoreState: true });
      }
      activeTab = tabName;
      slot.querySelectorAll('.drawer-tab').forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.dtab === tabName);
      });
      slot.querySelectorAll('.drawer-tab-pane').forEach((pane) => {
        pane.classList.toggle('hidden', pane.dataset.dpane !== tabName);
      });
      if (tabName === 'emotion') void loadEmotionSummary();
      if (tabName === 'background') void loadBgSummary();
      if (tabName === 'bake') void loadBakeJobs();
    };

    slot.querySelectorAll('.drawer-tab').forEach((btn) => {
      btn.addEventListener('click', () => setDrawerTab(btn.dataset.dtab || 'preview'));
    });

    if (activeTab === 'emotion') void loadEmotionSummary();
    if (activeTab === 'background') void loadBgSummary();
    if (activeTab === 'bake') void loadBakeJobs();
    else if (showBakeDot) void loadBakeJobs({ silent: true });

    document.addEventListener('keydown', onDrawerKey);
    slot.querySelector('#drawerCloseBtn').onclick = closeAvatarDrawer;
    slot.querySelector('#avatarDrawerBackdrop').onclick = (e) => {
      if (e.target.id === 'avatarDrawerBackdrop') closeAvatarDrawer();
    };

    slot.querySelector('#drawerCopyIdBtn')?.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(techId);
        toast(t('copied', lang));
      } catch {
        toast(techId);
      }
    });

    slot.querySelector('#drawerPlayDemoBtn')?.addEventListener('click', () => {
      if (drawerDemoActive) {
        stopDrawerDemo({ restoreState: true });
      } else {
        startDrawerDemo();
      }
    });

    bindDrawerStateChips();

    slot.querySelector('#drawerRenameBtn').onclick = async () => {
      const next = await promptDialog(t('avatarDisplayName', lang), friendlyName);
      if (next && next.trim()) {
        try {
          await api.patch(`/api/v1/admin/avatars/${encodeURIComponent(av.id)}`, { display_name: next.trim() });
          closeAvatarDrawer();
          await renderAvatars(ctx);
        } catch (err) { showError(err); }
      }
    };

    slot.querySelector('#drawerToggleBtn').onclick = async () => {
      if (isNeedsBake(currentAv)) {
        toast(needsBakeTip, 'error');
        return;
      }
      try {
        await api.patch(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}`, { is_enabled: !currentAv.is_enabled });
        closeAvatarDrawer();
        await renderAvatars(ctx);
      } catch (err) { showError(err); }
    };

    slot.querySelector('#drawerDeleteBtn')?.addEventListener('click', async () => {
      if (!(await confirmDialog(t('confirmDelete', lang), { danger: true }))) return;
      try {
        await api.del(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}`);
        closeAvatarDrawer();
        await renderAvatars(ctx);
      } catch (err) { showError(err); }
    });

    slot.querySelector('#drawerUseRoleBtn').onclick = () => {
      if (isNeedsBake(currentAv)) {
        toast(needsBakeTip, 'error');
        return;
      }
      if (!isEffectiveEnabled(currentAv)) {
        toast(disabledRoleTip, 'error');
        return;
      }
      openCreateRoleFromAvatar(currentAv);
    };
  };

  const allSceneGroups = new Map(AVATAR_SCENE_ORDER.map((key) => [key, []]));
  for (const av of avatars) {
    const scene = getAvatarScene(av);
    if (!allSceneGroups.has(scene)) allSceneGroups.set(scene, []);
    allSceneGroups.get(scene).push(av);
  }
  const availableScenes = AVATAR_SCENE_ORDER.filter((key) => (allSceneGroups.get(key) || []).length > 0);

  const renderAvatarCard = (av) => {
    const preview = getPreviewUrl(av);
    const posterUrl = getAvatarPosterUrl(av);
    const friendlyName = getAvatarDisplayName(av, lang);
    const tagLine = getAvatarTag(av, lang);
    const needsBake = Boolean(av.needs_bake);
    const effectiveEnabled = av.effective_enabled !== undefined
      ? Boolean(av.effective_enabled)
      : (Boolean(av.is_enabled) && !needsBake);
    const statusTitle = needsBake
      ? (en ? 'Needs Bake (Disabled)' : '需烘焙（未启用）')
      : (effectiveEnabled ? t('enabled', lang) : t('disabled', lang));
    const bStatus = String(av.bake_status || 'ready').toLowerCase();
    const isGreenAv = isAvatarGreenScreen(av);
    const is3dAv = getAvatarStyleKind(av) === '3d';
    const has3dInTag = /\b3D\b/i.test(tagLine);
    const gsBadgeHtml = isGreenAv
      ? `<span class="avatar-gs-badge">${escapeHtml(en ? 'Green' : '绿幕')}</span>`
      : '';
    const badge3dHtml = (is3dAv && !has3dInTag)
      ? `<span class="avatar-3d-badge">3D</span>`
      : '';
    const bakePillHtml = bStatus === 'baking'
      ? `<span class="badge badge-warn avatar-bake-pill">Baking</span>`
      : (bStatus === 'queued'
        ? `<span class="badge badge-warn avatar-bake-pill">Queued</span>`
        : (bStatus === 'failed'
          ? `<span class="badge badge-danger avatar-bake-pill">Failed</span>`
          : (needsBake
            ? `<span class="badge badge-warn avatar-bake-pill">${escapeHtml(en ? 'Needs Bake' : '需烘焙')}</span>`
            : (bStatus === 'uploaded' && av.source_type !== 'builtin'
              ? `<span class="badge badge-neutral avatar-bake-pill">${escapeHtml(en ? 'Preview' : '仅预览')}</span>`
              : ''))));
    const hasDemo = hasAvatarShowcaseClips(av);
    const demoChipLabel = `${friendlyName} ${t('avatarDemoBadge', lang)}`;
    const demoChipHtml = hasDemo
      ? `<button type="button" class="avatar-demo-chip" data-demo-chip="${escapeHtml(av.id)}" aria-label="${escapeHtml(demoChipLabel)}">${DEMO_CHIP_PLAY_ICON}<span>${escapeHtml(t('avatarDemoBadge', lang))}</span></button>`
      : '';
    return `
      <article class="avatar-card" role="button" tabindex="0" data-avatar-card="${escapeHtml(av.id)}" data-preview-url="${escapeHtml(preview)}" data-poster-url="${escapeHtml(posterUrl)}" aria-label="${escapeHtml(friendlyName)}">
        <div class="avatar-preview-wrap">
          ${posterUrl
            ? `<img class="avatar-preview" src="${escapeHtml(posterUrl)}" alt="${escapeHtml(friendlyName)}" loading="lazy" />`
            : (preview
              ? `<video class="avatar-preview" src="${escapeHtml(preview)}" muted loop playsinline preload="metadata"></video>`
              : `<span>No Preview</span>`)}
          ${gsBadgeHtml}
          ${badge3dHtml}
          ${bakePillHtml}
          <span class="avatar-corner-dot ${effectiveEnabled ? 'is-on' : ''}" title="${escapeHtml(statusTitle)}" aria-label="${escapeHtml(statusTitle)}"></span>
          <span class="avatar-hover-scrim" aria-hidden="true"></span>
          <span class="avatar-hover-hint" aria-hidden="true">${escapeHtml(t('avatarHoverConfig', lang))}</span>
          ${demoChipHtml}
        </div>
        <div class="avatar-card-body">
          <h3 class="avatar-title" title="${escapeHtml(friendlyName)}">${escapeHtml(friendlyName)}</h3>
          <div class="avatar-meta-line">${escapeHtml(tagLine)}</div>
        </div>
      </article>
    `;
  };

  const renderFilterBarHtml = () => {
    const counts = computeAvatarFacetCounts(avatars, {
      scene: avatarSceneFilter,
      bg: avatarBgFilter,
      style: avatarStyleFilter,
    });
    const allBtn = `
      <button type="button" class="avatar-scene-pill ${avatarSceneFilter === 'all' ? 'active' : ''}" data-scene-filter="all">
        <span>${escapeHtml(t('avatarSceneAll', lang))}</span>
        <span class="avatar-scene-count">${counts.sceneTotal}</span>
      </button>
    `;
    const sceneBtns = availableScenes.map((scene) => {
      const count = counts.byScene.get(scene) || 0;
      return `
        <button type="button" class="avatar-scene-pill ${avatarSceneFilter === scene ? 'active' : ''} ${count === 0 ? 'is-empty' : ''}" data-scene-filter="${escapeHtml(scene)}">
          <span>${escapeHtml(getAvatarSceneLabel(scene, lang))}</span>
          <span class="avatar-scene-count">${count}</span>
        </button>
      `;
    }).join('');
    const bgItems = [
      { value: 'all', label: t('avatarBgAll', lang), count: counts.byBg.all, cls: '' },
      { value: 'real_scene', label: t('avatarBgReal', lang), count: counts.byBg.real_scene, cls: '' },
      { value: 'green_screen', label: t('avatarBgGreen', lang), count: counts.byBg.green_screen, cls: 'is-green' },
    ];
    const bgSegmentHtml = `
      <div class="avatar-bg-segment" role="group" aria-label="${escapeHtml(t('avatarBgFilter', lang))}">
        ${bgItems.map((item) => `
          <button type="button" class="avatar-seg-btn ${item.cls} ${avatarBgFilter === item.value ? 'active' : ''}" data-bg-filter="${escapeHtml(item.value)}" aria-pressed="${avatarBgFilter === item.value ? 'true' : 'false'}">
            ${item.cls === 'is-green' ? '<span class="avatar-seg-dot" aria-hidden="true"></span>' : ''}
            <span>${escapeHtml(item.label)}</span>
            <span class="avatar-seg-count">${item.count}</span>
          </button>
        `).join('')}
      </div>
    `;
    const styleSelectHtml = `
      <div class="avatar-style-select-wrap">
        <select class="avatar-style-select" id="avatarStyleFilter" aria-label="${escapeHtml(t('avatarStyleFilter', lang))}">
          <option value="all" ${avatarStyleFilter === 'all' ? 'selected' : ''}>${escapeHtml(t('avatarStyleAll', lang))} (${counts.byStyle.all})</option>
          <option value="real" ${avatarStyleFilter === 'real' ? 'selected' : ''}>${escapeHtml(t('avatarStyleReal', lang))} (${counts.byStyle.real})</option>
          <option value="3d" ${avatarStyleFilter === '3d' ? 'selected' : ''}>${escapeHtml(t('avatarStyle3d', lang))} (${counts.byStyle['3d']})</option>
        </select>
        <svg class="avatar-style-chevron" width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="M3 4.5L6 7.5L9 4.5" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
      </div>
    `;
    return `
      <div class="avatar-filter-bar">
        <div class="avatar-scene-bar" role="tablist" aria-label="${escapeHtml(t('avatarScene', lang))}">${allBtn}${sceneBtns}</div>
        <div class="avatar-ortho-controls">${bgSegmentHtml}${styleSelectHtml}</div>
      </div>
    `;
  };

  const renderGalleryContentHtml = () => {
    const filtered = filterAvatars(avatars, {
      scene: avatarSceneFilter,
      bg: avatarBgFilter,
      style: avatarStyleFilter,
    });
    if (filtered.length === 0) {
      return `
        <div class="avatar-empty-state" role="status">
          <div class="avatar-empty-title">${escapeHtml(t('avatarFilterEmptyTitle', lang))}</div>
          <div class="avatar-empty-desc">${escapeHtml(t('avatarFilterEmptyDesc', lang))}</div>
          <button type="button" class="btn btn-sm" id="resetAvatarFiltersBtn">${escapeHtml(t('avatarResetFilters', lang))}</button>
        </div>
      `;
    }
    const groupedFiltered = new Map(AVATAR_SCENE_ORDER.map((key) => [key, []]));
    for (const av of filtered) {
      const scene = getAvatarScene(av);
      if (!groupedFiltered.has(scene)) groupedFiltered.set(scene, []);
      groupedFiltered.get(scene).push(av);
    }
    if (avatarSceneFilter !== 'all') {
      const items = groupedFiltered.get(avatarSceneFilter) || [];
      return `<div class="avatar-card-grid">${items.map(renderAvatarCard).join('')}</div>`;
    }
    const visibleFilteredScenes = AVATAR_SCENE_ORDER.filter((key) => (groupedFiltered.get(key) || []).length > 0);
    return `
      <div class="avatar-scene-sections">
        ${visibleFilteredScenes.map((scene) => {
          const items = groupedFiltered.get(scene) || [];
          return `
            <section class="avatar-scene-section" data-scene-section="${escapeHtml(scene)}">
              <div class="avatar-scene-head">
                <h2 class="avatar-scene-title">${escapeHtml(getAvatarSceneLabel(scene, lang))}</h2>
                <span class="avatar-scene-section-count">${items.length}</span>
              </div>
              <div class="avatar-card-grid">${items.map(renderAvatarCard).join('')}</div>
            </section>
          `;
        }).join('')}
      </div>
    `;
  };

  const stopAllHoverVideos = () => {
    viewRoot.querySelectorAll('video.avatar-hover-video').forEach((vid) => {
      try { vid.pause(); } catch {}
      vid.remove();
    });
  };

  const bindAvatarCards = () => {
    viewRoot.querySelectorAll('.avatar-card').forEach((card) => {
      const av = avatars.find((x) => x.id === card.dataset.avatarCard);
      if (!av) return;
      const previewUrl = card.dataset.previewUrl || '';
      const posterUrl = card.dataset.posterUrl || '';
      const wrap = card.querySelector('.avatar-preview-wrap');
      const demoChip = card.querySelector('.avatar-demo-chip');

      if (demoChip) {
        const launchLightbox = () => {
          stopAllHoverVideos();
          const freshAv = avatars.find((x) => x.id === card.dataset.avatarCard) || av;
          openAvatarDemoLightbox({
            av: freshAv,
            lang,
            toast,
            triggerEl: demoChip,
            onBeforeOpen: () => {
              if (typeof drawerCleanupFn === 'function') {
                try { drawerCleanupFn(); } catch {}
              }
            },
            onOpenConfig: (targetAv) => openAvatarDrawer(targetAv, 'preview'),
          });
        };
        demoChip.addEventListener('click', (e) => {
          e.stopPropagation();
          e.preventDefault();
          launchLightbox();
        });
        demoChip.addEventListener('keydown', (e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.stopPropagation();
            e.preventDefault();
            launchLightbox();
          }
        });
      }

      card.addEventListener('click', (e) => {
        if (e.target.closest('.avatar-demo-chip')) return;
        openAvatarDrawer(av);
      });
      card.addEventListener('keydown', (e) => {
        if (e.target.closest('.avatar-demo-chip')) return;
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          openAvatarDrawer(av);
        }
      });

      if (previewUrl && posterUrl && wrap) {
        card.addEventListener('mouseenter', () => {
          if (isDemoLightboxOpen()) return;
          if (wrap.querySelector('video.avatar-hover-video')) return;
          const vid = document.createElement('video');
          vid.className = 'avatar-preview avatar-hover-video';
          vid.src = previewUrl;
          vid.poster = posterUrl;
          vid.muted = true;
          vid.loop = true;
          vid.playsInline = true;
          vid.addEventListener('canplay', () => vid.classList.add('is-ready'), { once: true });
          wrap.insertBefore(vid, wrap.querySelector('.avatar-corner-dot'));
          vid.play().catch(() => {});
        });
        card.addEventListener('mouseleave', () => {
          const vid = wrap.querySelector('video.avatar-hover-video');
          if (vid) {
            vid.pause();
            vid.remove();
          }
        });
      }
    });

    document.getElementById('resetAvatarFiltersBtn')?.addEventListener('click', () => {
      avatarSceneFilter = 'all';
      avatarBgFilter = 'all';
      avatarStyleFilter = 'all';
      refreshAvatarListView();
    });
  };

  viewRoot.innerHTML = `
    <div class="page-header is-compact">
      <div>
        <h1 class="page-title">${escapeHtml(t('avatarsTitle', lang))}</h1>
        <p class="page-desc">${escapeHtml(t('avatarsDesc', lang))}</p>
      </div>
      <button type="button" class="btn btn-primary" id="importAvatarBtn">${escapeHtml(t('importAvatar', lang))}</button>
    </div>
    <div id="avatarSceneBarSlot">${renderFilterBarHtml()}</div>
    <div id="avatarGallerySlot">${renderGalleryContentHtml()}</div>
    <div id="avatarDrawerSlot"></div>
  `;

  const bindSceneFilterBar = () => {
    viewRoot.querySelectorAll('[data-scene-filter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const nextScene = btn.dataset.sceneFilter || 'all';
        if (nextScene === avatarSceneFilter) return;
        avatarSceneFilter = nextScene;
        refreshAvatarListView();
      });
    });
    viewRoot.querySelectorAll('[data-bg-filter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const nextBg = btn.dataset.bgFilter || 'all';
        if (nextBg === avatarBgFilter) return;
        avatarBgFilter = nextBg;
        refreshAvatarListView();
      });
    });
    document.getElementById('avatarStyleFilter')?.addEventListener('change', (e) => {
      const nextStyle = e.target?.value || 'all';
      if (nextStyle === avatarStyleFilter) return;
      avatarStyleFilter = nextStyle;
      refreshAvatarListView();
    });
  };

  refreshAvatarListView = () => {
    const barSlot = document.getElementById('avatarSceneBarSlot');
    const gallerySlot = document.getElementById('avatarGallerySlot');
    if (barSlot) barSlot.innerHTML = renderFilterBarHtml();
    if (gallerySlot) gallerySlot.innerHTML = renderGalleryContentHtml();
    bindSceneFilterBar();
    bindAvatarCards();
  };

  bindSceneFilterBar();
  bindAvatarCards();

  if (opts && opts.openId) {
    const matchedAv = avatars.find((a) => a.id === opts.openId || a.avatar_key === opts.openId);
    if (matchedAv) {
      const targetTab = ['preview', 'emotion', 'background', 'bake'].includes(opts.initialTab) ? opts.initialTab : 'preview';
      openAvatarDrawer(matchedAv, targetTab);
    }
  }

  document.getElementById('importAvatarBtn').onclick = () => {
    const gpuAvailable = runtimeStatus?.runtime_mode?.mode === 'gpu';
    const gpuName = runtimeStatus?.runtime_mode?.gpu_name || (en ? 'GPU Worker ready' : 'GPU Worker 已就绪');
    let selectedFile = null;

    openModal(t('importAvatar', lang), `
      <form id="importForm">
        <div class="import-dropzone" id="importDropzone" role="button" tabindex="0">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" style="color:var(--ta-text-muted);margin:0 auto;display:block;"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>
          <div class="import-dropzone-title">${escapeHtml(en ? 'Drop .mp4 / .mov video or .zip avatar pack here' : '拖拽上传 .mp4 / .mov 视频或 .zip 形象包')}</div>
          <div class="import-dropzone-sub">${escapeHtml(en ? '5–15s portrait recommended · max 200 MiB / 60s' : '推荐 5–15 秒竖版正面视频 · 上限 200 MiB / 60 秒')}</div>
          <input type="file" name="file" id="importFileInput" accept=".zip,.mp4,.mov" required style="position:absolute;opacity:0;width:1px;height:1px;pointer-events:none;" />
          <div id="importFilePillSlot"></div>
        </div>

        <div id="importPrecheckSlot" style="margin-top:12px;"></div>

        <div class="field" style="margin-top:14px;">
          <label>${escapeHtml(t('avatarDisplayName', lang))}</label>
          <input class="input" name="display_name" required placeholder="${escapeHtml(en ? 'Custom host' : '自定义主播')}" />
        </div>
        <div class="form-row">
          <div class="field">
            <label>${escapeHtml(t('avatarSceneType', lang))}</label>
            <select class="select" name="scene">
              <option value="showroom_presenter">${escapeHtml(getAvatarSceneLabel('showroom_presenter', lang))}</option>
              <option value="livestream_host">${escapeHtml(getAvatarSceneLabel('livestream_host', lang))}</option>
              <option value="stylized_3d">${escapeHtml(getAvatarSceneLabel('stylized_3d', lang))}</option>
              <option value="custom" selected>${escapeHtml(getAvatarSceneLabel('custom', lang))}</option>
            </select>
          </div>
          <div class="field">
            <label>${escapeHtml(t('avatarStyle', lang))}</label>
            <select class="select" name="avatar_style">
              <option value="realistic">${escapeHtml(en ? 'Realistic' : '写实')}</option>
              <option value="stylized_3d">${escapeHtml(en ? 'Stylized 3D' : '3D 卡通')}</option>
            </select>
          </div>
        </div>

        <div class="field">
          <label>${escapeHtml(en ? 'Background Type' : '背景类型')}</label>
          <select class="select" name="background_preset">
            <option value="real_scene" selected>${escapeHtml(en ? 'Fixed real scene (default)' : '固定实景背景（默认）')}</option>
            <option value="green_screen">${escapeHtml(en ? 'Pure green screen (supports live background swap)' : '纯绿幕（支持实时换背景）')}</option>
          </select>
        </div>

        <div class="autobake-row ${gpuAvailable ? '' : 'is-muted'}" id="importAutobakeCard">
          <div>
            <div class="autobake-title">${escapeHtml(en ? 'Auto-bake lip sync (MuseTalk 1.5)' : '自动完成口型烘焙（MuseTalk 1.5）')}</div>
            <div class="autobake-desc">${escapeHtml(gpuAvailable
              ? (en ? `${gpuName} · queues immediately after upload.` : `${gpuName} · 导入后自动排队烘焙，无需命令行脚本。`)
              : (en ? 'No GPU Worker detected (Mock mode). You can preview now and bake later inside the avatar drawer.' : '当前为无 GPU 演练模式，导入后仅用于动作预览；接入 GPU Worker 后可随时在抽屉「口型烘焙」Tab 补烘。'))}</div>
          </div>
          <label class="toggle-switch is-compact ${gpuAvailable ? '' : 'is-disabled'}" style="padding-top:2px;">
            <input type="checkbox" name="auto_bake" id="importAutoBakeToggle" ${gpuAvailable ? 'checked' : 'disabled'} />
            <span class="toggle-track" aria-hidden="true"></span>
          </label>
        </div>

        <input type="hidden" name="lip_mode" value="closed_lips" />

        <div class="modal-footer" style="margin-bottom:0;">
          <button type="button" class="btn" id="cancelBtn">${escapeHtml(t('cancel', lang))}</button>
          <button type="submit" class="btn btn-primary" id="importSubmitBtn">${escapeHtml(gpuAvailable ? (en ? 'Import & Bake' : '导入并开始烘焙') : (en ? 'Import (Mock Preview)' : '导入（仅 Mock 预览）'))}</button>
        </div>
        <div class="legal-micro-note">${escapeHtml(en
          ? 'Code licensed under MIT; verify upstream HDTF, S3FD, and FaceParsing terms before commercial use.'
          : '代码 MIT；商用前请核验上游 HDTF、S3FD、FaceParsing 许可条款。')}</div>
      </form>
    `, (body) => {
      body.querySelector('#cancelBtn').onclick = closeModal;
      const dropzone = body.querySelector('#importDropzone');
      const fileInput = body.querySelector('#importFileInput');
      const pillSlot = body.querySelector('#importFilePillSlot');
      const precheckSlot = body.querySelector('#importPrecheckSlot');
      const submitBtn = body.querySelector('#importSubmitBtn');
      const sceneSelect = body.querySelector('select[name="scene"]');
      const styleSelect = body.querySelector('select[name="avatar_style"]');
      const bgSelect = body.querySelector('select[name="background_preset"]');
      const lipInput = body.querySelector('input[name="lip_mode"]');
      const nameInput = body.querySelector('input[name="display_name"]');
      let precheckBlocked = false;
      let fileInspectToken = 0;

      if (sceneSelect && styleSelect) {
        sceneSelect.addEventListener('change', () => {
          if (sceneSelect.value === 'stylized_3d') {
            styleSelect.value = 'stylized_3d';
            if (lipInput) lipInput.value = 'animated_talk';
          }
        });
      }
      if (styleSelect && lipInput) {
        styleSelect.addEventListener('change', () => {
          lipInput.value = styleSelect.value === 'stylized_3d' ? 'animated_talk' : 'closed_lips';
        });
      }

      const setPrecheck = (kind, msg, block = false) => {
        precheckBlocked = Boolean(block);
        if (submitBtn) submitBtn.disabled = precheckBlocked;
        if (!precheckSlot) return;
        if (!msg) {
          precheckSlot.innerHTML = '';
          return;
        }
        const cls = kind === 'danger'
          ? 'callout-danger'
          : (kind === 'warn' ? 'callout-warn' : (kind === 'ok' ? 'callout-ok' : 'callout-info'));
        precheckSlot.innerHTML = `<div class="callout ${cls}">${escapeHtml(msg)}</div>`;
      };

      const handleFile = (file) => {
        const myToken = ++fileInspectToken;
        selectedFile = file || null;
        if (!selectedFile) {
          if (pillSlot) pillSlot.innerHTML = '';
          setPrecheck('', '', false);
          return;
        }
        if (nameInput && !nameInput.value.trim()) {
          nameInput.value = selectedFile.name.replace(/\.[^.]+$/, '').slice(0, 60);
        }
        if (pillSlot) {
          pillSlot.innerHTML = `
            <span class="import-file-pill">
              <span class="mono">${escapeHtml(selectedFile.name)}</span>
              <span style="color:var(--ta-text-muted);">${escapeHtml(formatBytes(selectedFile.size))}</span>
            </span>
          `;
        }
        const lower = selectedFile.name.toLowerCase();
        if (!lower.endsWith('.mp4') && !lower.endsWith('.mov') && !lower.endsWith('.zip')) {
          setPrecheck('danger', en ? 'Unsupported file type. Use .mp4, .mov, or .zip.' : '不支持的文件格式，请上传 .mp4、.mov 或 .zip。', true);
          return;
        }
        if (selectedFile.size > 200 * 1024 * 1024) {
          setPrecheck('danger', en ? 'File exceeds 200 MiB limit.' : '文件体积超过 200 MiB 上限，请压缩后重试。', true);
          return;
        }
        if (lower.endsWith('.zip')) {
          setPrecheck('', '', false);
          void readManifestFromZipFile(selectedFile).then((manifestObj) => {
            if (myToken !== fileInspectToken) return;
            const preview = parseTalkAliveManifestPreview(manifestObj, lang);
            if (!preview) return;
            if (nameInput && preview.display_name) {
              nameInput.value = preview.display_name.slice(0, 60);
            }
            if (sceneSelect) sceneSelect.value = preview.scene;
            if (styleSelect) styleSelect.value = preview.avatar_style;
            if (bgSelect) bgSelect.value = preview.background_preset;
            if (lipInput) lipInput.value = preview.lip_mode;
            setPrecheck('ok', preview.message, false);
          });
        } else if (lower.endsWith('.mp4') || lower.endsWith('.mov')) {
          const probeUrl = URL.createObjectURL(selectedFile);
          const v = document.createElement('video');
          v.preload = 'metadata';
          v.onloadedmetadata = () => {
            URL.revokeObjectURL(probeUrl);
            if (v.duration > 60) {
              setPrecheck('danger', en ? `Video duration (${v.duration.toFixed(1)}s) exceeds 60s limit.` : `视频时长（${v.duration.toFixed(1)}s）超过 60 秒上限，请裁剪后重传。`, true);
            } else if (v.videoWidth && v.videoWidth < 540) {
              setPrecheck('warn', en ? `Low source resolution (${v.videoWidth}×${v.videoHeight}); face width may fall below 280px.` : `源视频分辨率偏低（${v.videoWidth}×${v.videoHeight}），脸宽可能低于 280px，不影响提交但可能影响口型清晰度。`, false);
            } else {
              setPrecheck('', '', false);
            }
          };
          v.onerror = () => {
            URL.revokeObjectURL(probeUrl);
            setPrecheck('', '', false);
          };
          v.src = probeUrl;
        } else {
          setPrecheck('', '', false);
        }
      };

      dropzone?.addEventListener('click', (e) => {
        if (e.target === fileInput) return;
        fileInput?.click();
      });
      dropzone?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          fileInput?.click();
        }
      });
      dropzone?.addEventListener('dragover', (e) => {
        e.preventDefault();
        dropzone.classList.add('is-dragover');
      });
      dropzone?.addEventListener('dragleave', () => dropzone.classList.remove('is-dragover'));
      dropzone?.addEventListener('drop', (e) => {
        e.preventDefault();
        dropzone.classList.remove('is-dragover');
        const f = e.dataTransfer?.files?.[0];
        if (f && fileInput) {
          const dt = new DataTransfer();
          dt.items.add(f);
          fileInput.files = dt.files;
          handleFile(f);
        }
      });
      fileInput?.addEventListener('change', () => handleFile(fileInput.files?.[0]));

      body.querySelector('#importForm').onsubmit = async (e) => {
        e.preventDefault();
        if (precheckBlocked) return;
        if (!selectedFile && !fileInput?.files?.[0]) {
          setPrecheck('danger', en ? 'Please choose a video or zip file.' : '请先选择要导入的视频或形象包文件。', false);
          return;
        }
        const fd = new FormData(e.target);
        if (gpuAvailable) {
          fd.set('auto_bake', body.querySelector('#importAutoBakeToggle')?.checked ? 'true' : 'false');
        } else {
          fd.set('auto_bake', 'false');
        }
        fd.set('normalize_videos', 'true');
        if (submitBtn) submitBtn.disabled = true;
        try {
          const res = await api.post('/api/v1/admin/avatars/import', fd);
          const warnings = Array.isArray(res?.warnings) ? res.warnings : [];
          closeModal();
          toast(warnings.length > 0 ? warnings[0] : (en ? 'Avatar imported' : '形象已导入'), warnings.length > 0 ? 'warn' : 'ok');
          await renderAvatars(ctx);
          if (res?.avatar?.id && res?.bake_job) {
            const refreshed = await api.get('/api/v1/admin/avatars').catch(() => ({ avatars: [] }));
            const created = (refreshed.avatars || []).find((a) => a.id === res.avatar.id);
            if (created) openAvatarDrawer(created, 'bake');
          }
        } catch (err) {
          if (submitBtn) submitBtn.disabled = false;
          const msg = `${err?.code ? `[${err.code}] ` : ''}${err?.message || err}`;
          setPrecheck('danger', msg, err?.code === 'FACE_NOT_DETECTED');
          showError(err);
        }
      };
    });
  };
}
