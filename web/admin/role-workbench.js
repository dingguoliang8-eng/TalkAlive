/**
 * Role Configuration Console (#roles/<id>) — Pure Light Precision (Apache-2.0, 100% original).
 * Single white rounded card + header action bar + strict 50/50 left-label right-control dual-column grid.
 * Voice cloning button and modal are strictly driven by TTS provider `supports_voice_clone` capability.
 */

import {
  buildAvatarSelectOptionsHtml,
  escapeHtml,
  formatBytes,
  getAvatarDisplayName,
  getAvatarPosterUrl,
  getAvatarTag,
  getEmotionProfileLabel,
  getVoiceDisplayLabel,
  resolveActiveKnowledgePlugin,
} from '/admin/static/api.js?v=43';
import { t } from '/admin/static/i18n.js?v=43';
import { openEmotionEditor } from '/admin/static/emotion-editor.js?v=43';
import {
  formatModelConfigDisplayName,
  localizeSeedText,
} from '/admin/static/views/shared.js?v=43';
import {
  mountRoleEmbedCard,
  openCloneRoleModal,
} from '/admin/static/role-embed-card.js?v=43';

const PROMPT_TEMPLATES = [
  {
    id: 'assistant',
    zh: '通用助手',
    en: 'Assistant',
    promptZh: '你是 TalkAlive 实时数字人助手，回答简洁自然、富有口语感。默认使用中文回复；当用户使用英文提问时，请自然切换为英文。',
    promptEn: 'You are TalkAlive, a concise and natural real-time digital human assistant. Reply in conversational speech.',
  },
  {
    id: 'kiosk',
    zh: '展厅导览',
    en: 'Showroom Guide',
    promptZh: '你是企业展厅数字人导览员，语气热情专业。每次回答控制在 2-3 句话以内，遇到产品参数优先引用知识库内容，不确定时如实说明。',
    promptEn: 'You are a friendly showroom guide. Keep replies to 2-3 spoken sentences and ground product facts in the knowledge base.',
  },
  {
    id: 'support',
    zh: '售后客服',
    en: 'Support Agent',
    promptZh: '你是耐心细致的客户支持顾问。先共情用户问题，再给出清晰可执行的步骤；涉及价格、退款或政策时严格依据知识库作答。',
    promptEn: 'You are a calm, helpful customer support agent. Acknowledge the issue first, then offer clear next steps grounded in the knowledge base.',
  },
];

const OPENAI_STANDARD_VOICES = ['alloy', 'echo', 'fable', 'onyx', 'nova', 'shimmer'];
const PRESET_PREFIX = 'preset:';
const CUSTOM_PREFIX = 'custom:';
const MAX_PROMPT_LEN = 3000;
const MAX_REF_AUDIO_BYTES = 10 * 1024 * 1024;
const ALLOWED_AUDIO_EXTS = new Set(['.wav', '.mp3', '.flac', '.ogg', '.m4a']);

function getAvatarThumb(av) {
  const states = av?.manifest?.states || {};
  const firstKey = states.idle ? 'idle' : Object.keys(states)[0];
  const base = av?.manifest?.asset_base_url || (av?.storage_dir ? `/${av.storage_dir}` : '');
  return firstKey && states[firstKey]?.video ? `${base}/${states[firstKey].video}` : '';
}

function sanitizeVoiceKey(provider, rawVoice) {
  const base = `${provider}_${rawVoice}`
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 60);
  return base.length >= 2 ? base : `${provider}_voice`;
}

function bindVideoAspectClamp(vid) {
  if (!vid) return;
  const sync = () => {
    if (vid.videoWidth > 0 && vid.videoHeight > 0) {
      const clamped = Math.min(4 / 3, Math.max(9 / 16, vid.videoWidth / vid.videoHeight));
      const wrap = vid.closest('.wb-avatar-stage');
      if (wrap) wrap.style.aspectRatio = clamped.toFixed(4);
    }
  };
  if (vid.readyState >= 1) sync();
  else vid.addEventListener('loadedmetadata', sync, { once: true });
}

function getFileExt(name) {
  const idx = String(name || '').lastIndexOf('.');
  return idx >= 0 ? String(name).slice(idx).toLowerCase() : '';
}

export async function renderRoleWorkbench(ctx, roleId) {
  const { api, viewRoot, getLang, openModal, closeModal, confirmDialog, toast, showError, onRouteChange, isStale = () => false } = ctx;
  const lang = getLang();
  const en = lang === 'en';

  const [roleData, avatarsData, voicesData, kbsData, mcData, rfData, settingsData, providersData, emoData, bgData] = await Promise.all([
    api.get(`/api/v1/admin/roles/${encodeURIComponent(roleId)}`),
    api.get('/api/v1/admin/avatars'),
    api.get('/api/v1/admin/voices'),
    api.get('/api/v1/admin/knowledge-bases'),
    api.get('/api/v1/admin/model-configs'),
    api.get('/api/v1/admin/knowledge/ragflow/datasets').catch(() => ({ ok: false, datasets: [] })),
    api.get('/api/v1/admin/settings').catch(() => ({ runtime: {} })),
    api.get('/api/v1/admin/providers').catch(() => ({ tts: { items: [] } })),
    api.get(`/api/v1/admin/roles/${encodeURIComponent(roleId)}/emotion-profile`).catch(() => null),
    api.get('/api/v1/admin/backgrounds').catch(() => ({ backgrounds: [] })),
  ]);
  if (isStale()) return;

  const role = roleData.role;
  const avatars = avatarsData.avatars || [];
  let voices = voicesData.voices || [];
  const localKbs = kbsData.knowledge_bases || [];
  const modelConfigs = mcData.model_configs || [];
  const ragflowDatasets = rfData.datasets || [];
  const runtimeTtsProvider = settingsData?.runtime?.tts_provider || '';
  const ttsProviderItems = providersData?.tts?.items || [];
  let curEmoInfo = emoData || null;
  const bgAssets = Array.isArray(bgData?.backgrounds) ? bgData.backgrounds : [];
  let curBgConfig = role.background_config && typeof role.background_config === 'object' ? role.background_config : null;

  // Capability lookup derived strictly from backend provider metadata (never hardcoded IDs)
  const ttsCloneCapMap = new Map();
  for (const item of ttsProviderItems) {
    if (item?.id) ttsCloneCapMap.set(item.id, item.supports_voice_clone === true);
  }
  for (const mc of modelConfigs) {
    if (mc?.slot === 'tts' && mc?.provider_id && typeof mc.supports_voice_clone === 'boolean') {
      ttsCloneCapMap.set(mc.provider_id, mc.supports_voice_clone === true);
    }
  }

  let previewAudio = null;
  let currentAvatarId = role.avatar_id;

  const activeKbPlugin = resolveActiveKnowledgePlugin(modelConfigs, mcData.effective_runtime_slots);
  const enabledKbType = activeKbPlugin?.provider_id === 'local_docs'
    ? 'local'
    : (activeKbPlugin?.provider_id === 'ragflow' ? 'ragflow' : '');

  const existingBindings = Array.isArray(role.knowledge_bindings) ? role.knowledge_bindings : [];
  let boundKbType = 'none';
  const selectedLocalIds = new Set();
  const selectedRfIds = new Set();
  const rfKeyOf = (id, cfgId = '') => `${cfgId || ''}::${id}`;
  const rfMetaByKey = new Map();
  for (const ds of ragflowDatasets) {
    rfMetaByKey.set(rfKeyOf(ds.id, ds.config_id || ''), ds);
  }

  if (existingBindings.some((b) => b.type === 'ragflow')) {
    boundKbType = 'ragflow';
    for (const b of existingBindings) {
      if (b.type === 'ragflow') {
        const key = rfKeyOf(b.id, b.config_id || '');
        selectedRfIds.add(key);
        if (!rfMetaByKey.has(key)) {
          rfMetaByKey.set(key, { id: b.id, name: b.id, config_id: b.config_id || '', chunk_count: 0 });
        }
      }
    }
  } else if (existingBindings.some((b) => b.type === 'local') || role.knowledge_base_id) {
    boundKbType = 'local';
    for (const b of existingBindings) {
      if (b.type === 'local') selectedLocalIds.add(b.id);
    }
    if (selectedLocalIds.size === 0 && role.knowledge_base_id) {
      selectedLocalIds.add(role.knowledge_base_id);
    }
  }

  let kbType = boundKbType !== 'none' ? boundKbType : (enabledKbType || 'none');
  if (boundKbType === 'none' && !enabledKbType) kbType = 'none';

  const resolveTtsConfig = (ttsConfigId) => {
    const cleanId = String(ttsConfigId || '').trim();
    if (cleanId) {
      const mc = modelConfigs.find((m) => m.id === cleanId);
      if (mc?.provider_id) return mc;
    }
    return modelConfigs.find((m) => m.slot === 'tts' && m.is_enabled && m.is_default) || null;
  };

  const resolveTtsProvider = (ttsConfigId) => {
    const mc = resolveTtsConfig(ttsConfigId);
    if (mc?.provider_id) return mc.provider_id;
    return runtimeTtsProvider || role.tts_provider || 'edge_tts';
  };

  const resolveSupportsVoiceClone = (ttsConfigId) => {
    const mc = resolveTtsConfig(ttsConfigId);
    if (mc && typeof mc.supports_voice_clone === 'boolean') {
      return mc.supports_voice_clone === true;
    }
    const providerId = mc?.provider_id || runtimeTtsProvider || role.tts_provider || 'edge_tts';
    return ttsCloneCapMap.get(providerId) === true;
  };

  const buildSlotSelectHtml = (slot, fieldName, currentVal, idAttr = '') => {
    const enabledItems = modelConfigs.filter((m) => m.slot === slot && m.is_enabled);
    const items = [...enabledItems];
    if (currentVal && !items.some((m) => m.id === currentVal)) {
      const stale = modelConfigs.find((m) => m.id === currentVal);
      if (stale) items.push({ ...stale, _stale: true });
    }
    const defaultMc = enabledItems.find((m) => m.is_default);
    const fallbackLabel = defaultMc
      ? (en ? 'Global Default' : '跟随全局默认')
      : (en ? 'Global Default' : '跟随全局默认');
    const fallbackTitle = slot === 'tts' && !defaultMc && runtimeTtsProvider
      ? `${fallbackLabel} (${runtimeTtsProvider})`
      : (defaultMc ? `${fallbackLabel} (${formatModelConfigDisplayName(defaultMc, lang)})` : fallbackLabel);
    return `
      <select class="select" name="${escapeHtml(fieldName)}" ${idAttr ? `id="${escapeHtml(idAttr)}"` : ''} title="${escapeHtml(fallbackTitle)}">
        <option value="">${escapeHtml(fallbackLabel)}</option>
        ${items.map((m) => `<option value="${escapeHtml(m.id)}" ${currentVal === m.id ? 'selected' : ''}>${escapeHtml(formatModelConfigDisplayName(m, lang))}${m._stale ? (en ? ' (off)' : '（已停用）') : ''}</option>`).join('')}
      </select>
    `;
  };

  const currentAv = avatars.find((a) => a.id === currentAvatarId) || avatars[0];
  const thumbUrl = getAvatarThumb(currentAv);
  const currentPosterUrl = getAvatarPosterUrl(currentAv);
  const currentAvatarName = getAvatarDisplayName(currentAv, lang);
  const currentAvatarTag = getAvatarTag(currentAv, lang);
  const curEmoProfile = role.emotion_profile || 'demo_9state';
  const computeEmoSummaryHtml = (info) => {
    const src = info?.source || 'builtin_default';
    const isOverride = src === 'role_override';
    const rows = Array.isArray(info?.profile?.rows) ? info.profile.rows.filter((r) => r.enabled !== false) : [];
    const countText = en ? `${rows.length || '—'} enabled` : `${rows.length || '—'} 条启用`;
    const badgeCls = isOverride ? 'badge-ok' : 'badge-neutral';
    const badgeText = isOverride
      ? (en ? 'Customized for role' : '已为本角色自定义')
      : (en ? 'Following avatar default' : '跟随形象默认');
    return `
      <div class="wb-emo-row-box">
        <div class="wb-emo-row-left">
          <span class="badge ${badgeCls}">${escapeHtml(badgeText)}</span>
          <span style="font-size:12px;color:var(--ta-text-muted);">${escapeHtml(countText)}</span>
        </div>
        <div class="wb-emo-row-actions">
          <button type="button" class="link-btn" id="wbEditEmoBtn">${escapeHtml(en ? 'Edit Mapping →' : '编辑情绪映射 →')}</button>
          ${isOverride ? `<button type="button" class="btn btn-xs" id="wbResetEmoBtn">${escapeHtml(en ? 'Reset to Avatar' : '恢复跟随形象')}</button>` : ''}
        </div>
      </div>
    `;
  };

  const computeBgRowHtml = (bgCfg) => {
    const avObj = avatars.find((a) => a.id === role.avatar_id) || currentAv;
    const isGreen = Boolean(
      bgCfg?.is_green_screen
      ?? (avObj?.background_preset === 'green_screen' || role?.avatar_background_preset === 'green_screen'),
    );
    if (!isGreen) {
      return `
        <div class="wb-bg-row is-locked">
          <span class="wb-bg-locked-text">${escapeHtml(en ? 'Follows avatar original frame (non-green screen)' : '跟随形象原画面（非绿幕）')}</span>
        </div>
      `;
    }

    const bgSrc = bgCfg?.background_source || 'none';
    const isOverride = bgSrc === 'role_override';
    const bgId = bgCfg?.background_id || null;
    const bgObj = bgId ? bgAssets.find((b) => b.id === bgId) : null;
    const bgThumbUrl = bgObj?.url || bgCfg?.background_url || '';
    const bgName = bgObj?.display_name || (bgId ? (en ? 'Custom background' : '已选背景') : (en ? 'Original / Transparent' : '无背景图'));
    const badgeCls = isOverride ? 'badge-ok' : 'badge-neutral';
    const badgeText = isOverride
      ? (en ? 'Role background' : '已换背景图')
      : (en ? 'Following avatar default' : '跟随形象默认');

    return `
      <div class="wb-bg-row">
        <div class="wb-bg-row-left">
          <div class="wb-bg-mini-thumb ${bgThumbUrl ? '' : 'checker-bg'}">
            ${bgThumbUrl ? `<div class="wb-bg-thumb-layer" style="background-image:url('${escapeHtml(bgThumbUrl)}');"></div>` : ''}
            ${currentPosterUrl ? `<img src="${escapeHtml(currentPosterUrl)}" alt="${escapeHtml(currentAvatarName)}" />` : ''}
          </div>
          <div class="wb-bg-row-meta">
            <div class="wb-bg-row-title-line">
              <span class="badge ${badgeCls}">${escapeHtml(badgeText)}</span>
              <span class="wb-bg-row-name">${escapeHtml(bgName)}</span>
            </div>
            <div class="wb-bg-row-hint">${escapeHtml(en ? 'Chroma key settings inherited from avatar' : '抠像参数自动继承形象')}</div>
          </div>
        </div>
        <div class="wb-bg-row-actions">
          <button type="button" class="link-btn" id="wbPickBgBtn">${escapeHtml(en ? 'Change Image' : '更换背景图')}</button>
          ${isOverride ? `<button type="button" class="btn btn-xs" id="wbClearBgBtn">${escapeHtml(en ? 'Reset to Avatar' : '恢复跟随形象')}</button>` : ''}
        </div>
      </div>
    `;
  };

  const initialPrompt = String(role.system_prompt || '');
  const showDirectKbCtaOnly = !enabledKbType && boundKbType === 'none';

  const snapshot = {
    name: role.name || '',
    emotion_profile: curEmoProfile,
    description: role.description || '',
    opening_line: role.opening_line || '',
    system_prompt: initialPrompt,
    is_enabled: Boolean(role.is_enabled),
    avatar_id: role.avatar_id || '',
    asr_config_id: role.asr_config_id || '',
    llm_config_id: role.llm_config_id || '',
    lipsync_config_id: role.lipsync_config_id || '',
    tts_config_id: role.tts_config_id || '',
    voice_id: role.voice_id || '',
    kbType,
    localIds: Array.from(selectedLocalIds).sort(),
    rfIds: Array.from(selectedRfIds).sort(),
  };

  viewRoot.innerHTML = `
    <div class="wb-card">
      <header class="wb-card-head">
        <div class="wb-card-head-left">
          <div class="wb-header-avatar" id="wbHeaderAvatar">
            ${currentPosterUrl
              ? `<img src="${escapeHtml(currentPosterUrl)}" alt="${escapeHtml(currentAvatarName)}" />`
              : (thumbUrl
                ? `<video src="${escapeHtml(thumbUrl)}" muted playsinline preload="metadata"></video>`
                : `<span>${escapeHtml((role.name || 'R').slice(0, 1).toUpperCase())}</span>`)}
          </div>
          <div class="wb-header-meta">
            <h1 class="wb-header-title" id="wbHeaderName">${escapeHtml(localizeSeedText(role.name, lang))}</h1>
            ${role.is_default ? `<span class="badge badge-indigo">${escapeHtml(t('defaultBadge', lang))}</span>` : ''}
            <span class="badge ${role.is_enabled ? 'badge-ok' : 'badge-neutral'}" id="wbHeaderStatus">${escapeHtml(role.is_enabled ? t('enabled', lang) : t('disabled', lang))}</span>
          </div>
        </div>
        <div class="wb-card-head-right">
          <span class="wb-save-hint">${escapeHtml(en ? 'Applies to new sessions' : '保存后新会话生效')}</span>
          <button type="button" class="btn btn-sm" id="wbCloneRoleBtn">${escapeHtml(en ? 'Clone Role' : '复制角色')}</button>
          ${role.is_default ? '' : `<button type="button" class="btn btn-sm" id="wbSetDefaultBtn">${escapeHtml(t('setDefault', lang))}</button>`}
          <button type="button" class="btn btn-sm btn-primary wb-save-btn" id="wbSaveBtn" disabled>${escapeHtml(t('save', lang))}</button>
          <button type="button" class="btn btn-sm" id="wbResetBtn" disabled>${escapeHtml(t('reset', lang))}</button>
          <a href="/?role=${encodeURIComponent(roleId)}" target="_blank" rel="noopener" class="btn btn-sm wb-rehearsal-link" id="wbRehearsalLink">${escapeHtml(en ? 'Console ↗' : '演练 ↗')}</a>
          <button type="button" class="wb-close-btn" id="wbBackBtn" title="${escapeHtml(en ? 'Back to Roles' : '返回角色管理')}" aria-label="${escapeHtml(en ? 'Back to Roles' : '返回角色管理')}">×</button>
        </div>
      </header>

      <form id="wbForm" class="wb-grid">
        <section class="wb-col wb-col-left">
          <div class="wb-form-row">
            <label class="wb-form-label" for="wbNameInput">${escapeHtml(en ? 'Role Name' : '角色昵称')}</label>
            <div class="wb-form-control">
              <input class="input" id="wbNameInput" name="name" required value="${escapeHtml(role.name)}" />
            </div>
          </div>

          <div class="wb-form-row">
            <span class="wb-form-label">${escapeHtml(en ? 'Templates' : '角色模板')}</span>
            <div class="wb-form-control">
              <div class="preset-chips wb-tpl-chips">
                ${PROMPT_TEMPLATES.map((tpl) => `<button type="button" class="wb-tpl-pill" data-tpl="${tpl.id}">${escapeHtml(en ? tpl.en : tpl.zh)}</button>`).join('')}
              </div>
            </div>
          </div>

          <div class="wb-form-row">
            <label class="wb-form-label" for="wbOpeningInput">${escapeHtml(en ? 'Opening' : '开场白')}</label>
            <div class="wb-form-control">
              <input class="input" id="wbOpeningInput" name="opening_line" value="${escapeHtml(role.opening_line || '')}" placeholder="${escapeHtml(en ? 'Hello! How can I help?' : '你好！欢迎体验 TalkAlive 实时数字人。')}" />
            </div>
          </div>

          <div class="wb-form-row is-top">
            <label class="wb-form-label" for="wbPrompt">${escapeHtml(en ? 'Prompt' : '角色提示词')}</label>
            <div class="wb-form-control">
              <div class="wb-textarea-wrap">
                <textarea class="textarea wb-prompt-area" name="system_prompt" id="wbPrompt" maxlength="${MAX_PROMPT_LEN}" required>${escapeHtml(initialPrompt)}</textarea>
                <span class="wb-char-count" id="wbPromptCount">${initialPrompt.length}/${MAX_PROMPT_LEN}</span>
              </div>
            </div>
          </div>

          <div class="wb-form-row is-top">
            <label class="wb-form-label" for="wbDescInput">${escapeHtml(en ? 'Notes' : '备注说明')}</label>
            <div class="wb-form-control">
              <textarea class="textarea wb-desc-area" id="wbDescInput" name="description" rows="2" placeholder="${escapeHtml(en ? 'Short role summary' : '一句话描述该角色适用场景')}">${escapeHtml(role.description || '')}</textarea>
            </div>
          </div>

          <div class="wb-form-row">
            <span class="wb-form-label">${escapeHtml(en ? 'Status' : '启用状态')}</span>
            <div class="wb-form-control">
              <label class="toggle-switch" data-default-locked="${role.is_default ? 'true' : 'false'}" title="${escapeHtml(role.is_default ? (en ? 'Default role cannot be disabled; set another role as default first' : '默认角色不能停用，请先将其他角色设为默认') : '')}">
                <input type="checkbox" name="is_enabled" id="wbEnabledInput" ${role.is_enabled ? 'checked' : ''} ${role.is_default ? 'disabled' : ''} />
                <span class="toggle-track" aria-hidden="true"></span>
                <span id="wbEnabledLabel">${escapeHtml(role.is_enabled ? t('enabled', lang) : t('disabled', lang))}</span>
              </label>
            </div>
          </div>
        </section>

        <section class="wb-col wb-col-right">
          <div class="wb-form-row">
            <label class="wb-form-label" for="wbAsrSel">${escapeHtml(en ? 'ASR' : 'ASR 识别')}</label>
            <div class="wb-form-control">
              ${buildSlotSelectHtml('asr', 'asr_config_id', role.asr_config_id, 'wbAsrSel')}
            </div>
          </div>

          <div class="wb-form-row">
            <label class="wb-form-label" for="wbLlmSel">${escapeHtml(en ? 'LLM' : 'LLM 模型')}</label>
            <div class="wb-form-control">
              ${buildSlotSelectHtml('llm', 'llm_config_id', role.llm_config_id, 'wbLlmSel')}
            </div>
          </div>

          <div class="wb-form-row">
            <label class="wb-form-label" for="wbTtsConfigSel">${escapeHtml(en ? 'TTS' : 'TTS 合成')}</label>
            <div class="wb-form-control">
              ${buildSlotSelectHtml('tts', 'tts_config_id', role.tts_config_id, 'wbTtsConfigSel')}
            </div>
          </div>

          <div class="wb-form-row is-top-compact">
            <label class="wb-form-label" for="wbVoiceSel">${escapeHtml(en ? 'Voice' : '音色')}</label>
            <div class="wb-form-control">
              <div class="wb-voice-row">
                <select class="select wb-voice-sel" name="voice_id" id="wbVoiceSel"></select>
                <button type="button" class="btn wb-icon-btn" id="wbPreviewVoiceBtn" title="${escapeHtml(t('previewVoice', lang))}" aria-label="${escapeHtml(t('previewVoice', lang))}">▶</button>
              </div>
              <div class="wb-voice-meta-row hidden" id="wbVoiceMetaRow">
                <span class="wb-voice-hint-text" id="wbVoiceHintText"></span>
                <div class="wb-voice-actions">
                  <button type="button" class="wb-del-voice-btn hidden" id="wbDeleteVoiceBtn">${escapeHtml(en ? 'Delete' : '删除音色')}</button>
                  <button type="button" class="btn wb-clone-btn hidden" id="wbCloneVoiceBtn" title="${escapeHtml(en ? 'Clone Voice' : '克隆音色')}">${escapeHtml(en ? '+ Clone Voice' : '+ 克隆音色')}</button>
                </div>
              </div>
            </div>
          </div>

          <div class="wb-form-row">
            <label class="wb-form-label" for="wbLipsyncSel">${escapeHtml(en ? 'LipSync' : '形象渲染')}</label>
            <div class="wb-form-control">
              ${buildSlotSelectHtml('lipsync', 'lipsync_config_id', role.lipsync_config_id, 'wbLipsyncSel')}
            </div>
          </div>

          <div class="wb-form-row">
            <span class="wb-form-label">${escapeHtml(en ? 'Emotion' : '情绪模板')}</span>
            <div class="wb-form-control" id="wbEmoRowSlot">
              ${computeEmoSummaryHtml(curEmoInfo)}
            </div>
          </div>

          <div class="wb-form-row">
            <span class="wb-form-label">${escapeHtml(en ? 'Background' : '背景')}</span>
            <div class="wb-form-control" id="wbBgCardSlot" style="position:relative;">
              ${computeBgRowHtml(curBgConfig)}
            </div>
          </div>

          <div class="wb-form-row is-top">
            <label class="wb-form-label" for="wbAvatarSel">${escapeHtml(en ? 'Avatar' : '数字人形象')}</label>
            <div class="wb-form-control">
              <div class="wb-avatar-picker">
                <div class="wb-avatar-picker-meta">
                  <select class="select" name="avatar_id" id="wbAvatarSel">
                    ${buildAvatarSelectOptionsHtml(avatars, role.avatar_id, lang, { disableUnavailable: true, currentId: role.avatar_id })}
                  </select>
                  <div class="wb-avatar-meta-line">
                    <span class="wb-avatar-style-tag" id="wbAvatarStyleTag">${escapeHtml(currentAvatarTag)}</span>
                    <button type="button" class="wb-gallery-link" id="wbGoGalleryLink">${escapeHtml(en ? 'Gallery ↗' : '前往画廊查看 ↗')}</button>
                  </div>
                </div>
                <div class="wb-avatar-stage" id="wbAvatarStage">
                  ${currentPosterUrl
                    ? `<img class="wb-avatar-poster" src="${escapeHtml(currentPosterUrl)}" alt="${escapeHtml(currentAvatarName)}" /><button type="button" class="wb-preview-btn" id="wbPreviewMotionBtn">${escapeHtml(en ? '▶ Preview' : '▶ 预览动作')}</button>`
                    : (thumbUrl
                      ? `<video id="wbAvatarVideo" src="${escapeHtml(thumbUrl)}" muted loop playsinline preload="metadata"></video><button type="button" class="wb-preview-btn" id="wbPreviewMotionBtn">${escapeHtml(en ? '▶ Preview' : '▶ 预览动作')}</button>`
                      : `<span>No Preview</span>`)}
                </div>
              </div>
            </div>
          </div>

          <div class="wb-form-row ${showDirectKbCtaOnly ? '' : 'is-top-compact'}">
            <label class="wb-form-label" for="wbKbTypeSel">${escapeHtml(en ? 'Knowledge' : '知识库')}</label>
            <div class="wb-form-control wb-kb-control">
              <div id="wbKbPluginNotice"></div>
              <div class="wb-kb-inline-row ${showDirectKbCtaOnly ? 'hidden' : ''}" id="wbKbControlsRow">
                <select class="select wb-kb-type-sel" id="wbKbTypeSel">
                  <option value="none" ${kbType === 'none' ? 'selected' : ''}>${escapeHtml(en ? 'Disabled' : '不启用')}</option>
                  ${enabledKbType === 'local' || boundKbType === 'local'
                    ? `<option value="local" ${kbType === 'local' ? 'selected' : ''}>${escapeHtml(en
                      ? `Local BM25${enabledKbType !== 'local' ? ' (off)' : ''}`
                      : `本地知识库${enabledKbType !== 'local' ? '（未启用）' : ''}`)}</option>`
                    : ''}
                  ${enabledKbType === 'ragflow' || boundKbType === 'ragflow'
                    ? `<option value="ragflow" ${kbType === 'ragflow' ? 'selected' : ''}>${escapeHtml(en
                      ? `RAGFlow${enabledKbType !== 'ragflow' ? ' (off)' : ''}`
                      : `RAGFlow${enabledKbType !== 'ragflow' ? '（未启用）' : ''}`)}</option>`
                    : ''}
                </select>
                <div id="wbKbPickerWrap" class="wb-kb-picker-wrap ${kbType === 'none' ? 'hidden' : ''}">
                  <div class="ms-dropdown" id="wbKbDropdown">
                    <button type="button" class="ms-trigger" id="wbKbTrigger" aria-expanded="false"></button>
                    <svg class="ms-chevron" width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 6l4 4 4-4"/></svg>
                    <div class="ms-panel" id="wbKbPanel">
                      <input type="text" class="ms-search" id="wbKbSearch" placeholder="${escapeHtml(en ? 'Search knowledge bases…' : '搜索知识库名称…')}" />
                      <div class="ms-list" id="wbKbList"></div>
                    </div>
                  </div>
                </div>
              </div>
              <div class="field-help wb-kb-help hidden" id="wbKbTypeHint"></div>
            </div>
          </div>
        </section>
      </form>
    </div>
    <div id="wbEmbedCardSlot"></div>
  `;

  viewRoot.querySelector('#wbBackBtn').onclick = () => onRouteChange('roles');
  viewRoot.querySelector('#wbGoGalleryLink')?.addEventListener('click', () => onRouteChange('avatars'));

  const saveBtn = viewRoot.querySelector('#wbSaveBtn');
  const resetBtn = viewRoot.querySelector('#wbResetBtn');
  const promptEl = viewRoot.querySelector('#wbPrompt');
  const promptCountEl = viewRoot.querySelector('#wbPromptCount');
  const descEl = viewRoot.querySelector('#wbDescInput');
  const enabledLabelEl = viewRoot.querySelector('#wbEnabledLabel');

  const syncDescHeight = () => {
    if (!descEl) return;
    descEl.style.height = 'auto';
    descEl.style.height = `${Math.max(58, Math.min(136, descEl.scrollHeight + 2))}px`;
  };
  descEl?.addEventListener('input', syncDescHeight);
  syncDescHeight();

  const syncPromptCount = () => {
    if (!promptEl || !promptCountEl) return;
    const len = String(promptEl.value || '').length;
    promptCountEl.textContent = `${len}/${MAX_PROMPT_LEN}`;
    promptCountEl.classList.toggle('is-near-limit', len >= Math.floor(MAX_PROMPT_LEN * 0.9));
  };

  const syncDirtyState = () => {
    const form = viewRoot.querySelector('#wbForm');
    if (!form) return;
    const localSorted = Array.from(selectedLocalIds).sort();
    const rfSorted = Array.from(selectedRfIds).sort();
    const curState = {
      name: String(form.querySelector('[name="name"]')?.value || ''),
      emotion_profile: curEmoProfile,
      description: String(form.querySelector('[name="description"]')?.value || ''),
      opening_line: String(form.querySelector('[name="opening_line"]')?.value || ''),
      system_prompt: String(form.querySelector('[name="system_prompt"]')?.value || ''),
      is_enabled: Boolean(form.querySelector('[name="is_enabled"]')?.checked),
      avatar_id: String(form.querySelector('[name="avatar_id"]')?.value || ''),
      asr_config_id: String(form.querySelector('[name="asr_config_id"]')?.value || ''),
      llm_config_id: String(form.querySelector('[name="llm_config_id"]')?.value || ''),
      lipsync_config_id: String(form.querySelector('[name="lipsync_config_id"]')?.value || ''),
      tts_config_id: String(form.querySelector('[name="tts_config_id"]')?.value || ''),
      voice_id: String(form.querySelector('[name="voice_id"]')?.value || ''),
      kbType,
      localIds: localSorted,
      rfIds: rfSorted,
    };
    const isDirty = (
      curState.name !== snapshot.name
      || curState.emotion_profile !== snapshot.emotion_profile
      || curState.description !== snapshot.description
      || curState.opening_line !== snapshot.opening_line
      || curState.system_prompt !== snapshot.system_prompt
      || curState.is_enabled !== snapshot.is_enabled
      || curState.avatar_id !== snapshot.avatar_id
      || curState.asr_config_id !== snapshot.asr_config_id
      || curState.llm_config_id !== snapshot.llm_config_id
      || curState.lipsync_config_id !== snapshot.lipsync_config_id
      || curState.tts_config_id !== snapshot.tts_config_id
      || curState.voice_id !== snapshot.voice_id
      || curState.kbType !== snapshot.kbType
      || localSorted.join(',') !== snapshot.localIds.join(',')
      || rfSorted.join(',') !== snapshot.rfIds.join(',')
    );
    if (saveBtn) {
      saveBtn.disabled = !isDirty;
      saveBtn.classList.toggle('is-dirty', isDirty);
    }
    if (resetBtn) {
      resetBtn.disabled = !isDirty;
    }
  };

  // Header live sync
  const headerAvatarEl = viewRoot.querySelector('#wbHeaderAvatar');
  const headerNameEl = viewRoot.querySelector('#wbHeaderName');
  const headerStatusEl = viewRoot.querySelector('#wbHeaderStatus');

  const syncHeaderMeta = () => {
    const form = viewRoot.querySelector('#wbForm');
    if (!form) return;
    const nameVal = String(form.querySelector('[name="name"]')?.value || '').trim();
    const enabledVal = Boolean(form.querySelector('[name="is_enabled"]')?.checked);
    if (headerNameEl) headerNameEl.textContent = localizeSeedText(nameVal || snapshot.name, lang);
    if (headerStatusEl) {
      headerStatusEl.className = `badge ${enabledVal ? 'badge-ok' : 'badge-neutral'}`;
      headerStatusEl.textContent = enabledVal ? t('enabled', lang) : t('disabled', lang);
    }
    if (enabledLabelEl) {
      enabledLabelEl.textContent = enabledVal ? t('enabled', lang) : t('disabled', lang);
    }
    const av = avatars.find((a) => a.id === currentAvatarId) || avatars[0];
    if (headerAvatarEl && !getAvatarPosterUrl(av) && !getAvatarThumb(av)) {
      headerAvatarEl.innerHTML = `<span>${escapeHtml((nameVal || snapshot.name || 'R').slice(0, 1).toUpperCase())}</span>`;
    }
    syncDirtyState();
  };

  const syncHeaderAvatar = (avId) => {
    if (!headerAvatarEl) return;
    const av = avatars.find((a) => a.id === avId) || avatars[0];
    const poster = getAvatarPosterUrl(av);
    const thumb = getAvatarThumb(av);
    const nameVal = String(viewRoot.querySelector('#wbForm [name="name"]')?.value || snapshot.name || 'R');
    headerAvatarEl.innerHTML = poster
      ? `<img src="${escapeHtml(poster)}" alt="${escapeHtml(getAvatarDisplayName(av, lang))}" />`
      : (thumb
        ? `<video src="${escapeHtml(thumb)}" muted playsinline preload="metadata"></video>`
        : `<span>${escapeHtml(nameVal.slice(0, 1).toUpperCase())}</span>`);
  };

  viewRoot.querySelector('#wbForm')?.addEventListener('input', syncDirtyState);
  viewRoot.querySelector('#wbForm')?.addEventListener('change', syncDirtyState);
  viewRoot.querySelector('#wbForm [name="name"]')?.addEventListener('input', syncHeaderMeta);
  viewRoot.querySelector('#wbForm [name="is_enabled"]')?.addEventListener('change', syncHeaderMeta);
  promptEl?.addEventListener('input', syncPromptCount);
  syncPromptCount();

  // ── Capability-driven TTS -> Voice cascade + Clone Voice Modal ──
  const ttsSel = viewRoot.querySelector('#wbTtsConfigSel');
  const voiceSel = viewRoot.querySelector('#wbVoiceSel');
  const previewBtn = viewRoot.querySelector('#wbPreviewVoiceBtn');
  const cloneVoiceBtn = viewRoot.querySelector('#wbCloneVoiceBtn');
  const deleteVoiceBtn = viewRoot.querySelector('#wbDeleteVoiceBtn');
  const voiceMetaRow = viewRoot.querySelector('#wbVoiceMetaRow');
  const voiceHintText = viewRoot.querySelector('#wbVoiceHintText');

  let activeTtsProvider = resolveTtsProvider(ttsSel.value);
  let canCloneVoice = resolveSupportsVoiceClone(ttsSel.value);

  const getVoiceOptionsForProvider = (providerId) => {
    const dbItems = voices.filter((v) => v.provider === providerId);
    const options = dbItems.map((v) => ({
      value: v.id,
      label: getVoiceDisplayLabel(v, lang),
      provider: v.provider,
      providerVoice: v.provider_voice,
      sampleText: v.sample_text || '',
      isBuiltin: Boolean(v.is_builtin),
      isEnabled: v.is_enabled !== false,
      isDb: true,
    }));
    if (providerId === 'openai_tts') {
      for (const std of OPENAI_STANDARD_VOICES) {
        if (!dbItems.some((v) => v.provider_voice.toLowerCase() === std)) {
          options.push({
            value: `${PRESET_PREFIX}openai_tts:${std}`,
            label: getVoiceDisplayLabel({ provider: 'openai_tts', provider_voice: std }, lang),
            provider: 'openai_tts',
            providerVoice: std,
            sampleText: '',
            isBuiltin: true,
            isEnabled: true,
            isDb: false,
          });
        }
      }
    }
    return options;
  };

  const syncVoiceMetaRow = () => {
    if (!voiceMetaRow) return;
    const hasHint = Boolean(voiceHintText?.textContent?.trim());
    const hasClone = Boolean(cloneVoiceBtn && !cloneVoiceBtn.classList.contains('hidden'));
    const hasDel = Boolean(deleteVoiceBtn && !deleteVoiceBtn.classList.contains('hidden'));
    voiceMetaRow.classList.toggle('hidden', !hasHint && !hasClone && !hasDel);
  };

  const syncDeleteVoiceButton = () => {
    if (!deleteVoiceBtn) return;
    if (!canCloneVoice || !voiceSel.value) {
      deleteVoiceBtn.classList.add('hidden');
      syncVoiceMetaRow();
      return;
    }
    const vc = voices.find((v) => v.id === voiceSel.value);
    const deletable = Boolean(vc && !vc.is_builtin);
    deleteVoiceBtn.classList.toggle('hidden', !deletable);
    syncVoiceMetaRow();
  };

  const syncVoiceDropdown = (preferredValue = '') => {
    activeTtsProvider = resolveTtsProvider(ttsSel.value);
    canCloneVoice = resolveSupportsVoiceClone(ttsSel.value);

    if (cloneVoiceBtn) {
      cloneVoiceBtn.classList.toggle('hidden', !canCloneVoice);
    }

    if (activeTtsProvider === 'off') {
      voiceSel.innerHTML = `<option value="">${escapeHtml(en ? 'Muted (subtitles only)' : '已静音（仅字幕）')}</option>`;
      voiceSel.disabled = true;
      previewBtn.disabled = true;
      if (voiceHintText) voiceHintText.textContent = en ? 'TTS disabled; subtitles only.' : '当前已静音，仅输出字幕。';
      syncDeleteVoiceButton();
      syncDirtyState();
      return;
    }

    voiceSel.disabled = false;
    previewBtn.disabled = false;
    const opts = getVoiceOptionsForProvider(activeTtsProvider);
    const boundVoiceObj = voices.find((v) => v.id === role.voice_id);
    const roleVoiceProvider = boundVoiceObj?.provider || role.tts_provider || '';
    const hasTtsVoiceMismatch = Boolean(roleVoiceProvider && roleVoiceProvider !== activeTtsProvider && opts.length === 0);

    if (opts.length === 0) {
      voiceSel.innerHTML = `<option value="">${escapeHtml(hasTtsVoiceMismatch
        ? (en ? `No ${activeTtsProvider} voice yet` : `暂无 ${activeTtsProvider} 音色`)
        : (canCloneVoice
          ? (en ? 'No cloned voices yet' : '暂无克隆音色')
          : (en ? 'Default voice' : '使用默认音色')))}</option>`;
    } else {
      const firstEnabledOpt = opts.find((o) => o.isEnabled !== false) || opts[0];
      const targetVal = preferredValue && opts.some((o) => o.value === preferredValue)
        ? preferredValue
        : (opts.some((o) => o.value === role.voice_id) ? role.voice_id : firstEnabledOpt.value);
      voiceSel.innerHTML = opts
        .map((o) => {
          const isOff = o.isEnabled === false;
          const isCurrent = o.value === role.voice_id;
          const displayLabel = `${o.label}${isOff ? (en ? ' (Disabled)' : ' (已停用)') : ''}`;
          return `<option value="${escapeHtml(o.value)}" title="${escapeHtml(o.providerVoice)}"${o.value === targetVal ? ' selected' : ''}${isOff && !isCurrent ? ' disabled' : ''}>${escapeHtml(displayLabel)}</option>`;
        })
        .join('');
    }
    const selectedOpt = opts.find((o) => o.value === voiceSel.value);
    voiceSel.title = selectedOpt?.providerVoice || '';

    if (voiceHintText) {
      if (hasTtsVoiceMismatch) {
        voiceHintText.textContent = canCloneVoice
          ? (en
            ? `Current default TTS is ${activeTtsProvider}; upload a cloned voice or assign ${roleVoiceProvider} to this role.`
            : `当前默认 TTS 为 ${activeTtsProvider}，请上传克隆音色或为该角色指定 ${roleVoiceProvider}`)
          : (en
            ? `Current default TTS is ${activeTtsProvider}; please select a matching voice or assign ${roleVoiceProvider} to this role.`
            : `当前默认 TTS 为 ${activeTtsProvider}，请选择对应音色或为该角色指定 ${roleVoiceProvider}`);
      } else if (canCloneVoice) {
        voiceHintText.textContent = opts.length === 0
          ? (en ? 'Voice cloning supported — upload 5–15s clean audio.' : '支持声音克隆，建议上传 5–15s 干声')
          : (en ? 'Voice cloning enabled' : '支持声音克隆');
      } else {
        voiceHintText.textContent = '';
      }
    }
    syncDeleteVoiceButton();
    syncDirtyState();
  };

  voiceSel.addEventListener('change', () => {
    const opts = getVoiceOptionsForProvider(activeTtsProvider);
    const cur = opts.find((o) => o.value === voiceSel.value);
    voiceSel.title = cur?.providerVoice || '';
    syncDeleteVoiceButton();
    syncDirtyState();
  });

  ttsSel.addEventListener('change', () => syncVoiceDropdown(''));
  syncVoiceDropdown(role.voice_id);

  // Clone voice modal
  const openCloneVoiceModal = () => {
    if (!canCloneVoice) return;
    const targetProvider = activeTtsProvider;
    const providerMeta = ttsProviderItems.find((x) => x.id === targetProvider);
    const providerLabel = providerMeta?.name || targetProvider;
    let selectedFile = null;
    let localPreviewUrl = '';

    const cleanupPreviewUrl = () => {
      if (localPreviewUrl) {
        URL.revokeObjectURL(localPreviewUrl);
        localPreviewUrl = '';
      }
    };

    const modalTitle = en ? `Clone Voice · ${providerLabel}` : `克隆音色 · ${providerLabel}`;
    openModal(modalTitle, `
      <form id="cloneVoiceForm" class="vc-form">
        <div class="field">
          <label for="vcDisplayName">${escapeHtml(en ? 'Voice Name' : '音色名称')} <span class="req-star">*</span></label>
          <input class="input" id="vcDisplayName" name="display_name" maxlength="64" required placeholder="${escapeHtml(en ? 'e.g. Showroom Host Voice' : '例如：展厅讲解女声')}" />
        </div>

        <div class="field">
          <label for="vcAudioFile">${escapeHtml(en ? 'Reference Audio' : '参考音频')} <span class="req-star">*</span></label>
          <div class="vc-dropzone" id="vcDropzone" role="button" tabindex="0">
            <input type="file" id="vcAudioFile" name="audio" accept=".wav,.mp3,.flac,.ogg,.m4a,audio/*" class="vc-file-input" />
            <div class="vc-dropzone-text" id="vcDropzoneText">
              <strong>${escapeHtml(en ? 'Click to upload or drag & drop audio' : '点击选择或拖拽音频至此')}</strong>
              <span>${escapeHtml(en ? 'WAV / MP3 / FLAC / OGG / M4A · ≤ 10 MB' : '支持 .wav / .mp3 / .flac / .ogg / .m4a，≤ 10 MB')}</span>
            </div>
          </div>
          <div class="field-help">${escapeHtml(en ? '5–15 seconds of clean, dry speech is recommended.' : '建议 5–15 秒纯净人声干声，避免背景音乐与混响。')}</div>
          <div class="vc-audio-preview hidden" id="vcAudioPreviewWrap">
            <div class="vc-file-meta">
              <span class="vc-file-name mono" id="vcFileName"></span>
              <span class="vc-file-size" id="vcFileSize"></span>
            </div>
            <audio controls id="vcAudioPreview" preload="metadata"></audio>
          </div>
        </div>

        <div class="field">
          <label for="vcRefText">${escapeHtml(en ? 'Reference Transcript (optional)' : '参考文本（可选）')}</label>
          <textarea class="textarea vc-ref-textarea" id="vcRefText" name="ref_text" maxlength="1000" placeholder="${escapeHtml(en ? 'Transcript matching the reference audio…' : '填写与参考音频一致的文字内容…')}"></textarea>
          <div class="field-help">${escapeHtml(en ? 'Providing accurate ref_text significantly improves F5-TTS naturalness.' : '填写参考文本可显著提升 F5-TTS 等引擎的合成自然度。')}</div>
        </div>

        <div class="vc-auth-note">
          <span>${escapeHtml(en ? 'Please confirm you have legal authorization to use this voice.' : '请确认已获得该声音的合法使用授权')}</span>
        </div>

        <div class="probe-banner probe-err hidden" id="vcErrorBox"></div>

        <div class="modal-footer">
          <button type="button" class="btn" id="vcCancelBtn">${escapeHtml(t('cancel', lang))}</button>
          <button type="submit" class="btn btn-primary" id="vcSubmitBtn">${escapeHtml(en ? 'Create Clone' : '开始克隆')}</button>
        </div>
      </form>
    `, (body) => {
      const dropzone = body.querySelector('#vcDropzone');
      const fileInput = body.querySelector('#vcAudioFile');
      const dropText = body.querySelector('#vcDropzoneText');
      const previewWrap = body.querySelector('#vcAudioPreviewWrap');
      const audioEl = body.querySelector('#vcAudioPreview');
      const fileNameEl = body.querySelector('#vcFileName');
      const fileSizeEl = body.querySelector('#vcFileSize');
      const errorBox = body.querySelector('#vcErrorBox');
      const submitBtn = body.querySelector('#vcSubmitBtn');
      const formEl = body.querySelector('#cloneVoiceForm');

      const showModalErr = (msg) => {
        if (!errorBox) return;
        errorBox.textContent = String(msg || '');
        errorBox.classList.toggle('hidden', !msg);
      };

      const closeWithCleanup = () => {
        cleanupPreviewUrl();
        closeModal();
      };

      const origCloseBtn = document.getElementById('modalCloseBtn');
      const origBackdrop = document.getElementById('modalBackdrop');
      if (origCloseBtn) origCloseBtn.onclick = closeWithCleanup;
      if (origBackdrop) {
        origBackdrop.onclick = (e) => {
          if (e.target.id === 'modalBackdrop') closeWithCleanup();
        };
      }
      body.querySelector('#vcCancelBtn').onclick = closeWithCleanup;

      const applyFile = (file) => {
        showModalErr('');
        if (!file) return;
        const ext = getFileExt(file.name);
        if (!ALLOWED_AUDIO_EXTS.has(ext)) {
          selectedFile = null;
          cleanupPreviewUrl();
          previewWrap.classList.add('hidden');
          showModalErr(en
            ? `Unsupported audio format "${ext || 'unknown'}".`
            : `不支持的音频格式（${ext || '未知'}），仅支持 .wav / .mp3 / .flac / .ogg / .m4a。`);
          return;
        }
        if (file.size <= 0 || file.size > MAX_REF_AUDIO_BYTES) {
          selectedFile = null;
          cleanupPreviewUrl();
          previewWrap.classList.add('hidden');
          showModalErr(en ? 'Audio file must be between 1 B and 10 MiB.' : '参考音频大小须在 1 B 到 10 MB 之间。');
          return;
        }
        selectedFile = file;
        cleanupPreviewUrl();
        localPreviewUrl = URL.createObjectURL(file);
        audioEl.src = localPreviewUrl;
        fileNameEl.textContent = file.name;
        fileSizeEl.textContent = formatBytes(file.size);
        dropText.innerHTML = `<strong>${escapeHtml(en ? 'Audio selected · click to replace' : '已选择音频 · 点击可更换')}</strong><span>${escapeHtml(file.name)} (${escapeHtml(formatBytes(file.size))})</span>`;
        previewWrap.classList.remove('hidden');
      };

      fileInput.addEventListener('change', () => applyFile(fileInput.files?.[0] || null));
      dropzone.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          fileInput.click();
        }
      });
      dropzone.addEventListener('dragover', (e) => {
        e.preventDefault();
        dropzone.classList.add('is-dragover');
      });
      dropzone.addEventListener('dragleave', () => dropzone.classList.remove('is-dragover'));
      dropzone.addEventListener('drop', (e) => {
        e.preventDefault();
        dropzone.classList.remove('is-dragover');
        const dropped = e.dataTransfer?.files?.[0] || null;
        if (dropped) applyFile(dropped);
      });

      formEl.onsubmit = async (e) => {
        e.preventDefault();
        showModalErr('');
        const displayName = String(body.querySelector('#vcDisplayName')?.value || '').trim();
        const refText = String(body.querySelector('#vcRefText')?.value || '').trim();
        if (!displayName) {
          showModalErr(en ? 'Please enter a voice name.' : '请输入音色名称。');
          return;
        }
        if (!selectedFile) {
          showModalErr(en ? 'Please select a reference audio file.' : '请先选择参考音频文件。');
          return;
        }

        const fd = new FormData();
        fd.append('display_name', displayName);
        fd.append('provider', targetProvider);
        fd.append('audio', selectedFile);
        fd.append('ref_text', refText);
        fd.append('language', 'zh');

        const oldText = submitBtn.textContent;
        submitBtn.disabled = true;
        submitBtn.textContent = en ? 'Uploading…' : '上传克隆中…';
        try {
          const res = await api.post('/api/v1/admin/voices/clone', fd);
          const createdVoice = res?.voice;
          if (!createdVoice?.id) {
            throw new Error(en ? 'Invalid response from server' : '服务端返回音色数据异常');
          }
          voices = [...voices, createdVoice];
          closeWithCleanup();
          syncVoiceDropdown(createdVoice.id);
          toast(en ? 'Cloned voice created and selected. Click Save to apply.' : '已创建并选中克隆音色，点击「保存」生效');
        } catch (err) {
          showModalErr(err?.message || String(err));
        } finally {
          submitBtn.disabled = false;
          submitBtn.textContent = oldText;
        }
      };

      setTimeout(() => body.querySelector('#vcDisplayName')?.focus(), 0);
    });
  };

  cloneVoiceBtn?.addEventListener('click', openCloneVoiceModal);

  deleteVoiceBtn?.addEventListener('click', async () => {
    const vc = voices.find((v) => v.id === voiceSel.value);
    if (!vc || vc.is_builtin) return;
    const msg = en
      ? `Delete cloned voice "${vc.display_name}" and its reference audio?`
      : `确认删除克隆音色「${vc.display_name}」及其参考音频文件吗？`;
    if (!(await confirmDialog(msg, { danger: true }))) return;
    try {
      await api.del(`/api/v1/admin/voices/${encodeURIComponent(vc.id)}`);
      voices = voices.filter((v) => v.id !== vc.id);
      syncVoiceDropdown('');
      toast(en ? 'Cloned voice deleted' : '已删除克隆音色');
    } catch (err) {
      showError(err);
    }
  });

  previewBtn.onclick = async () => {
    if (activeTtsProvider === 'off') {
      toast(en ? 'Silent voice (no audio)' : '当前已静音');
      return;
    }
    const selectedVal = voiceSel.value;
    const body = { text: '你好，欢迎体验 TalkAlive Studio。' };
    if (ttsSel.value) body.tts_config_id = ttsSel.value;

    if (selectedVal.startsWith(PRESET_PREFIX)) {
      const rest = selectedVal.slice(PRESET_PREFIX.length);
      const sep = rest.indexOf(':');
      body.provider = rest.slice(0, sep);
      body.voice = rest.slice(sep + 1);
    } else if (selectedVal) {
      const vc = voices.find((v) => v.id === selectedVal);
      if (vc) {
        body.voice_id = vc.id;
        body.provider = vc.provider;
        body.voice = vc.provider_voice;
        body.text = vc.sample_text || body.text;
      } else {
        body.provider = activeTtsProvider;
      }
    } else {
      body.provider = activeTtsProvider;
    }

    previewBtn.disabled = true;
    previewBtn.textContent = '…';
    try {
      const resp = await api.raw('/api/v1/tts/preview', { method: 'POST', body });
      if (resp.status === 204) {
        toast(en ? 'Silent voice (no audio)' : '当前音色为静音模式');
        return;
      }
      const blob = await resp.blob();
      if (previewAudio) previewAudio.pause();
      previewAudio = new Audio(URL.createObjectURL(blob));
      await previewAudio.play();
    } catch (err) {
      showError(err);
    } finally {
      previewBtn.disabled = activeTtsProvider === 'off';
      previewBtn.textContent = '▶';
    }
  };

  // ── Knowledge Base Type Selector + Multi-Select Dropdown (Zero empty grey placeholder box) ──
  const kbPluginNotice = viewRoot.querySelector('#wbKbPluginNotice');
  const kbControlsRow = viewRoot.querySelector('#wbKbControlsRow');
  const kbTypeSel = viewRoot.querySelector('#wbKbTypeSel');
  const kbPickerWrap = viewRoot.querySelector('#wbKbPickerWrap');
  const kbDropdown = viewRoot.querySelector('#wbKbDropdown');
  const kbTrigger = viewRoot.querySelector('#wbKbTrigger');
  const kbSearch = viewRoot.querySelector('#wbKbSearch');
  const kbList = viewRoot.querySelector('#wbKbList');
  const kbTypeHint = viewRoot.querySelector('#wbKbTypeHint');
  let kbFilter = '';

  const renderKbPluginNotice = () => {
    if (!kbPluginNotice) return;
    if (!enabledKbType && boundKbType === 'none') {
      kbControlsRow?.classList.add('hidden');
      kbPluginNotice.innerHTML = `
        <button type="button" class="wb-kb-single-cta" id="wbGoEnableKbBtn">${escapeHtml(en
          ? 'No knowledge plugin enabled · Enable →'
          : '未启用知识库插件 · 去启用 →')}</button>
      `;
      kbPluginNotice.querySelector('#wbGoEnableKbBtn')?.addEventListener('click', () => onRouteChange('models/knowledge'));
    } else if (!enabledKbType && boundKbType !== 'none') {
      kbControlsRow?.classList.remove('hidden');
      kbPluginNotice.innerHTML = `
        <div class="wb-plugin-notice-line">
          <span>${escapeHtml(en
            ? 'Knowledge plugin disabled; saved binding preserved.'
            : '未启用知识库插件，当前已保留历史绑定')}</span>
          <button type="button" class="link-btn" id="wbGoEnableKbBtn">${escapeHtml(en ? 'Enable →' : '去启用 →')}</button>
        </div>
      `;
      kbPluginNotice.querySelector('#wbGoEnableKbBtn')?.addEventListener('click', () => onRouteChange('models/knowledge'));
    } else if (boundKbType !== 'none' && boundKbType !== enabledKbType) {
      const boundLabel = boundKbType === 'ragflow' ? 'RAGFlow' : (en ? 'Local BM25' : '本地知识库');
      const activeLabel = enabledKbType === 'ragflow' ? 'RAGFlow' : (en ? 'Local BM25' : '本地知识库');
      kbControlsRow?.classList.remove('hidden');
      kbPluginNotice.innerHTML = `
        <div class="wb-plugin-notice-line">
          <span>${escapeHtml(en
            ? `Active: ${activeLabel}. Saved ${boundLabel} binding preserved.`
            : `已启用${activeLabel} · 原 ${boundLabel} 绑定已保留`)}</span>
          <button type="button" class="link-btn" id="wbGoEnableKbBtn">${escapeHtml(en ? 'Manage →' : '管理 →')}</button>
        </div>
      `;
      kbPluginNotice.querySelector('#wbGoEnableKbBtn')?.addEventListener('click', () => onRouteChange('models/knowledge'));
    } else {
      kbControlsRow?.classList.remove('hidden');
      kbPluginNotice.innerHTML = '';
    }
  };

  const getActiveKbItems = () => {
    if (kbType === 'local') {
      return localKbs.map((kb) => ({
        key: kb.id,
        id: kb.id,
        name: kb.name,
        isEnabled: kb.is_enabled !== false,
        meta: kb.is_enabled === false ? (en ? 'Disabled' : '已停用') : `${kb.doc_count || 0} docs`,
      }));
    }
    if (kbType === 'ragflow') {
      const list = ragflowDatasets.map((ds) => ({
        key: rfKeyOf(ds.id, ds.config_id || ''),
        id: ds.id,
        name: ds.name,
        config_id: ds.config_id || '',
        meta: `${ds.chunk_count || 0} chunks`,
      }));
      for (const k of selectedRfIds) {
        if (!list.some((x) => x.key === k)) {
          const meta = rfMetaByKey.get(k);
          list.push({
            key: k,
            id: meta?.id || k,
            name: meta?.name || k,
            config_id: meta?.config_id || '',
            meta: en ? 'saved' : '已绑定',
          });
        }
      }
      return list;
    }
    return [];
  };

  const getSelectedSet = () => (kbType === 'ragflow' ? selectedRfIds : selectedLocalIds);

  const renderKbDropdown = () => {
    renderKbPluginNotice();
    const isNone = kbType === 'none';
    kbPickerWrap?.classList.toggle('hidden', isNone);
    kbTypeHint?.classList.toggle('hidden', isNone);
    if (isNone) {
      kbDropdown?.classList.remove('open');
      syncDirtyState();
      return;
    }

    const items = getActiveKbItems();
    const selectedSet = getSelectedSet();
    const selectedItems = items.filter((it) => selectedSet.has(it.key));

    if (selectedItems.length === 0) {
      kbTrigger.innerHTML = `<span class="ms-placeholder">${escapeHtml(
        kbType === 'ragflow'
          ? (en ? 'Select RAGFlow datasets…' : '选择 RAGFlow 数据集…')
          : (en ? 'Select local knowledge bases…' : '选择本地知识库…')
      )}</span>`;
    } else {
      kbTrigger.innerHTML = selectedItems.map((it) => `
        <span class="ms-tag">
          <span class="ms-tag-label" title="${escapeHtml(it.name)}">${escapeHtml(it.name)}</span>
          <button type="button" class="ms-tag-x" data-remove-kb="${escapeHtml(it.key)}" aria-label="Remove">×</button>
        </span>
      `).join('');
      kbTrigger.querySelectorAll('button[data-remove-kb]').forEach((xBtn) => {
        xBtn.onclick = (e) => {
          e.stopPropagation();
          selectedSet.delete(xBtn.dataset.removeKb);
          renderKbDropdown();
        };
      });
    }

    const kw = kbFilter.trim().toLowerCase();
    const visible = kw ? items.filter((it) => `${it.name} ${it.id}`.toLowerCase().includes(kw)) : items;

    if (items.length === 0) {
      kbList.innerHTML = kbType === 'ragflow'
        ? `<div class="ms-empty"><span>${escapeHtml(en ? 'No RAGFlow datasets available yet.' : '当前尚未检测到可用的 RAGFlow 数据集。')}</span><button type="button" class="link-btn" id="wbEmptyRagflowLink">${escapeHtml(en ? 'Configure RAGFlow' : '前往配置 RAGFlow')}</button></div>`
        : `<div class="ms-empty"><span>${escapeHtml(en ? 'No local knowledge bases created yet.' : '暂无本地知识库，请先创建文档库。')}</span><button type="button" class="link-btn" id="wbEmptyLocalKbLink">${escapeHtml(en ? 'Create Local KB' : '前往知识库创建')}</button></div>`;
      kbList.querySelector('#wbEmptyRagflowLink')?.addEventListener('click', () => onRouteChange('models/knowledge'));
      kbList.querySelector('#wbEmptyLocalKbLink')?.addEventListener('click', () => onRouteChange('kb'));
    } else if (visible.length === 0) {
      kbList.innerHTML = `<div class="ms-empty"><span>${escapeHtml(en ? 'No matching items.' : '没有匹配的知识库。')}</span></div>`;
    } else {
      kbList.innerHTML = visible.map((it) => {
        const checked = selectedSet.has(it.key);
        const isDisabledKb = it.isEnabled === false && !checked;
        const displayName = `${it.name}${it.isEnabled === false ? (en ? ' (Disabled)' : ' (已停用)') : ''}`;
        return `
          <label class="ms-option ${checked ? 'selected' : ''} ${isDisabledKb ? 'is-disabled' : ''}">
            <span class="ms-option-left">
              <input type="checkbox" data-ms-kb="${escapeHtml(it.key)}" ${checked ? 'checked' : ''} ${isDisabledKb ? 'disabled' : ''} />
              <span class="ms-option-name" title="${escapeHtml(displayName)}">${escapeHtml(displayName)}</span>
            </span>
            <span class="badge">${escapeHtml(it.meta)}</span>
          </label>
        `;
      }).join('');
      kbList.querySelectorAll('input[data-ms-kb]').forEach((chk) => {
        chk.onchange = () => {
          const key = chk.dataset.msKb;
          if (chk.checked) selectedSet.add(key);
          else selectedSet.delete(key);
          renderKbDropdown();
        };
      });
    }

    if (kbTypeHint) {
      kbTypeHint.textContent = kbType === 'ragflow'
        ? (en ? 'Multi-select supported · exclusive with Local BM25.' : '支持多选 · 与本地 BM25 知识库互斥')
        : (en ? 'Multi-select supported · exclusive with RAGFlow.' : '支持多选 · 与 RAGFlow 互斥');
    }
    syncDirtyState();
  };

  kbTrigger?.addEventListener('click', () => {
    const isOpen = kbDropdown.classList.toggle('open');
    kbTrigger.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
    if (isOpen) setTimeout(() => kbSearch.focus(), 0);
  });
  kbSearch?.addEventListener('input', () => {
    kbFilter = kbSearch.value;
    renderKbDropdown();
  });
  kbTypeSel?.addEventListener('change', () => {
    kbType = kbTypeSel.value;
    kbFilter = '';
    if (kbSearch) kbSearch.value = '';
    renderKbDropdown();
  });
  renderKbDropdown();

  const onDocClick = (e) => {
    if (!viewRoot.contains(kbDropdown)) {
      document.removeEventListener('click', onDocClick);
      return;
    }
    if (!kbDropdown.contains(e.target)) {
      kbDropdown.classList.remove('open');
      kbTrigger.setAttribute('aria-expanded', 'false');
    }
  };
  document.addEventListener('click', onDocClick);

  const onDocKey = (e) => {
    if (!viewRoot.contains(kbDropdown)) {
      document.removeEventListener('keydown', onDocKey);
      return;
    }
    if (e.key === 'Escape' && kbDropdown.classList.contains('open')) {
      kbDropdown.classList.remove('open');
      kbTrigger.setAttribute('aria-expanded', 'false');
    }
  };
  document.addEventListener('keydown', onDocKey);

  // ── Prompt template pills ──
  viewRoot.querySelectorAll('button[data-tpl]').forEach((btn) => {
    btn.onclick = () => {
      const tpl = PROMPT_TEMPLATES.find((x) => x.id === btn.dataset.tpl);
      if (!tpl || !promptEl) return;
      promptEl.value = (en ? tpl.promptEn : tpl.promptZh).slice(0, MAX_PROMPT_LEN);
      syncPromptCount();
      syncDirtyState();
    };
  });

  // ── Avatar 3:4 preview stage (lazy-mount video over static poster) ──
  const bindMotionPreview = () => {
    const stage = viewRoot.querySelector('#wbAvatarStage');
    const btn = viewRoot.querySelector('#wbPreviewMotionBtn');
    if (!stage || !btn) return;
    const av = avatars.find((a) => a.id === currentAvatarId) || avatars[0];
    const thumb = getAvatarThumb(av);
    const poster = getAvatarPosterUrl(av);
    const existingVid = stage.querySelector('#wbAvatarVideo');
    if (existingVid) bindVideoAspectClamp(existingVid);

    const syncLabel = (playing) => {
      btn.textContent = playing
        ? (en ? '❚❚ Pause' : '❚❚ 暂停')
        : (en ? '▶ Preview' : '▶ 预览动作');
    };
    syncLabel(Boolean(existingVid && !existingVid.paused));

    btn.onclick = () => {
      let vid = stage.querySelector('#wbAvatarVideo');
      if (!vid) {
        if (!thumb) return;
        vid = document.createElement('video');
        vid.id = 'wbAvatarVideo';
        vid.className = 'wb-avatar-video';
        vid.src = thumb;
        if (poster) vid.poster = poster;
        vid.muted = true;
        vid.loop = true;
        vid.playsInline = true;
        vid.addEventListener('canplay', () => vid.classList.add('is-ready'), { once: true });
        stage.insertBefore(vid, btn);
        bindVideoAspectClamp(vid);
        vid.play().catch(() => {}).finally(() => syncLabel(!vid.paused));
        return;
      }
      if (vid.paused) vid.play().catch(() => {}).finally(() => syncLabel(true));
      else {
        vid.pause();
        syncLabel(false);
      }
    };
  };
  bindMotionPreview();

  const applyAvatarStage = (avId) => {
    currentAvatarId = avId;
    const av = avatars.find((a) => a.id === currentAvatarId);
    const thumb = getAvatarThumb(av);
    const poster = getAvatarPosterUrl(av);
    const name = getAvatarDisplayName(av, lang);
    const styleTagEl = viewRoot.querySelector('#wbAvatarStyleTag');
    if (styleTagEl) styleTagEl.textContent = getAvatarTag(av, lang);
    viewRoot.querySelector('#wbAvatarStage').innerHTML = poster
      ? `<img class="wb-avatar-poster" src="${escapeHtml(poster)}" alt="${escapeHtml(name)}" /><button type="button" class="wb-preview-btn" id="wbPreviewMotionBtn">${escapeHtml(en ? '▶ Preview' : '▶ 预览动作')}</button>`
      : (thumb
        ? `<video id="wbAvatarVideo" src="${escapeHtml(thumb)}" muted loop playsinline preload="metadata"></video><button type="button" class="wb-preview-btn" id="wbPreviewMotionBtn">${escapeHtml(en ? '▶ Preview' : '▶ 预览动作')}</button>`
        : '<span>No Preview</span>');
    bindMotionPreview();
    syncHeaderAvatar(currentAvatarId);
    syncDirtyState();
  };

  viewRoot.querySelector('#wbAvatarSel').onchange = (e) => {
    applyAvatarStage(e.target.value);
  };
  syncDirtyState();

  const resetRoleForm = () => {
    const form = viewRoot.querySelector('#wbForm');
    if (!form) return;
    if (previewAudio) {
      previewAudio.pause();
      previewAudio = null;
    }
    form.querySelector('[name="name"]').value = snapshot.name;
    form.querySelector('[name="description"]').value = snapshot.description;
    form.querySelector('[name="opening_line"]').value = snapshot.opening_line;
    form.querySelector('[name="system_prompt"]').value = snapshot.system_prompt;
    form.querySelector('[name="is_enabled"]').checked = snapshot.is_enabled;
    form.querySelector('[name="avatar_id"]').value = snapshot.avatar_id;
    form.querySelector('[name="asr_config_id"]').value = snapshot.asr_config_id;
    form.querySelector('[name="llm_config_id"]').value = snapshot.llm_config_id;
    form.querySelector('[name="lipsync_config_id"]').value = snapshot.lipsync_config_id;
    form.querySelector('[name="tts_config_id"]').value = snapshot.tts_config_id;

    syncPromptCount();
    syncDescHeight();
    syncVoiceDropdown(snapshot.voice_id);

    kbType = snapshot.kbType;
    if (kbTypeSel) kbTypeSel.value = snapshot.kbType;
    selectedLocalIds.clear();
    snapshot.localIds.forEach((id) => selectedLocalIds.add(id));
    selectedRfIds.clear();
    snapshot.rfIds.forEach((id) => selectedRfIds.add(id));
    kbFilter = '';
    if (kbSearch) kbSearch.value = '';
    kbDropdown?.classList.remove('open');
    kbTrigger?.setAttribute('aria-expanded', 'false');
    renderKbDropdown();

    applyAvatarStage(snapshot.avatar_id);
    syncHeaderMeta();
    toast(en ? 'Reset' : '已重置');
  };

  viewRoot.querySelector('#wbResetBtn')?.addEventListener('click', resetRoleForm);

  const bindEmoRowEvents = () => {
    const emoSlot = viewRoot.querySelector('#wbEmoRowSlot');
    if (!emoSlot) return;
    emoSlot.querySelector('#wbEditEmoBtn')?.addEventListener('click', () => {
      void openEmotionEditor({
        api,
        getLang: () => lang,
        toast,
        showError,
        confirmDialog,
        targetType: 'role',
        targetId: roleId,
        targetName: role.name,
        avatarId: currentAvatarId,
        isBuiltin: avatars.find((a) => a.id === currentAvatarId)?.source_type === 'builtin',
        onSaved: (res) => {
          curEmoInfo = res;
          emoSlot.innerHTML = computeEmoSummaryHtml(curEmoInfo);
          bindEmoRowEvents();
        },
      });
    });
    emoSlot.querySelector('#wbResetEmoBtn')?.addEventListener('click', async () => {
      const ok = await confirmDialog(
        en ? 'Remove role override and follow avatar default?' : '确认移除本角色自定义覆写，恢复跟随形象默认？',
        { danger: false },
      );
      if (!ok) return;
      try {
        const res = await api.del(`/api/v1/admin/roles/${encodeURIComponent(roleId)}/emotion-profile`);
        curEmoInfo = res;
        emoSlot.innerHTML = computeEmoSummaryHtml(curEmoInfo);
        bindEmoRowEvents();
        toast(en ? 'Following avatar default' : '已恢复跟随形象默认');
      } catch (err) { showError(err); }
    });
  };
  bindEmoRowEvents();

  let wbBgPopoverEl = null;
  const closeWbBgPopover = () => {
    if (wbBgPopoverEl) {
      wbBgPopoverEl.remove();
      wbBgPopoverEl = null;
    }
    document.removeEventListener('click', onWbBgDocClick);
  };
  const onWbBgDocClick = (e) => {
    if (wbBgPopoverEl && !wbBgPopoverEl.contains(e.target) && !e.target.closest('#wbPickBgBtn')) {
      closeWbBgPopover();
    }
  };

  const bindBgCardEvents = () => {
    const bgSlot = viewRoot.querySelector('#wbBgCardSlot');
    if (!bgSlot) return;

    bgSlot.querySelector('#wbPickBgBtn')?.addEventListener('click', (e) => {
      e.stopPropagation();
      if (wbBgPopoverEl) {
        closeWbBgPopover();
        return;
      }
      const pop = document.createElement('div');
      pop.className = 'wb-bg-picker-popover';
      pop.id = 'wbBgPickerPopover';
      const activeId = curBgConfig?.background_source === 'role_override' ? (curBgConfig.background_id || '') : '';
      const avDefBgId = curBgConfig?.avatar_background_id || '';
      const tiles = [];
      tiles.push(`
        <button type="button" class="wb-bg-pick-tile ${!activeId ? 'active' : ''}" data-pick-bg="">
          <div class="wb-bg-pick-fill checker-bg"></div>
          <span>${escapeHtml(en ? 'Follow avatar' : '跟随形象默认')}</span>
        </button>
      `);
      for (const b of bgAssets) {
        const isSel = activeId ? activeId === b.id : false;
        const isAvDef = avDefBgId && avDefBgId === b.id && !activeId;
        tiles.push(`
          <button type="button" class="wb-bg-pick-tile ${isSel ? 'active' : (isAvDef ? 'is-inherited' : '')}" data-pick-bg="${escapeHtml(b.id)}" title="${escapeHtml(b.display_name)}">
            <div class="wb-bg-pick-fill" style="background-image:url('${escapeHtml(b.url)}');"></div>
            <span>${escapeHtml(b.display_name)}</span>
          </button>
        `);
      }
      pop.innerHTML = `
        <div class="wb-bg-picker-head">
          <span>${escapeHtml(en ? 'Override role background image' : '为本角色更换背景图')}</span>
          <span class="wb-bg-picker-note">${escapeHtml(en ? 'Keying inherits from avatar' : '抠像自动继承形象')}</span>
        </div>
        <div class="wb-bg-picker-grid">${tiles.join('')}</div>
      `;
      pop.addEventListener('click', (ev) => ev.stopPropagation());
      pop.querySelectorAll('[data-pick-bg]').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const nextId = btn.dataset.pickBg || '';
          try {
            const payload = nextId ? { background_id: nextId } : null;
            const res = await api.put(`/api/v1/admin/roles/${encodeURIComponent(roleId)}/background`, payload);
            curBgConfig = res?.role?.background_config || null;
            closeWbBgPopover();
            bgSlot.innerHTML = computeBgRowHtml(curBgConfig);
            bindBgCardEvents();
            toast(nextId ? (en ? 'Role background updated' : '已更换本角色背景图') : (en ? 'Following avatar default' : '已恢复跟随形象默认'));
          } catch (err) {
            showError(err);
          }
        });
      });
      bgSlot.appendChild(pop);
      wbBgPopoverEl = pop;
      setTimeout(() => document.addEventListener('click', onWbBgDocClick), 0);
    });

    bgSlot.querySelector('#wbClearBgBtn')?.addEventListener('click', async () => {
      try {
        const res = await api.put(`/api/v1/admin/roles/${encodeURIComponent(roleId)}/background`, null);
        curBgConfig = res?.role?.background_config || null;
        closeWbBgPopover();
        bgSlot.innerHTML = computeBgRowHtml(curBgConfig);
        bindBgCardEvents();
        toast(en ? 'Following avatar default' : '已恢复跟随形象默认');
      } catch (err) { showError(err); }
    });
  };
  bindBgCardEvents();

  viewRoot.querySelector('#wbCloneRoleBtn')?.addEventListener('click', () => {
    openCloneRoleModal({
      role,
      api,
      lang,
      openModal,
      closeModal,
      toast,
      showError,
      onCloned: async (cloned) => {
        if (cloned?.id) onRouteChange(`roles/${encodeURIComponent(cloned.id)}`);
      },
    });
  });

  mountRoleEmbedCard(viewRoot.querySelector('#wbEmbedCardSlot'), {
    role,
    api,
    lang,
    toast,
    showError,
    onSaved: async () => {
      await renderRoleWorkbench(ctx, roleId);
    },
  });

  viewRoot.querySelector('#wbSetDefaultBtn')?.addEventListener('click', async () => {
    try {
      await api.post(`/api/v1/admin/roles/${encodeURIComponent(roleId)}/set-default`, {});
      toast(t('defaultBadge', lang));
      await renderRoleWorkbench(ctx, roleId);
    } catch (err) {
      showError(err);
    }
  });

  const ensureVoiceIdForSave = async () => {
    if (activeTtsProvider === 'off') {
      const offVoice = voices.find((v) => v.provider === 'off');
      if (offVoice) return offVoice.id;
      const res = await api.post('/api/v1/admin/voices', {
        voice_key: 'silent_off',
        display_name: en ? 'Muted Subtitles' : '静音字幕（关闭 TTS）',
        provider: 'off',
        provider_voice: 'off',
        language: 'zh',
        rate: '+0%',
      });
      voices = [...voices, res.voice];
      return res.voice.id;
    }

    const selected = voiceSel.value;
    if (selected.startsWith(PRESET_PREFIX) || selected.startsWith(CUSTOM_PREFIX)) {
      const raw = selected.includes(':') ? selected.slice(selected.indexOf(':') + 1) : '';
      const sep = raw.indexOf(':');
      const prov = raw.slice(0, sep);
      const pv = raw.slice(sep + 1);
      const existing = voices.find((v) => v.provider === prov && v.provider_voice === pv);
      if (existing) return existing.id;
      try {
        const res = await api.post('/api/v1/admin/voices', {
          voice_key: sanitizeVoiceKey(prov, pv),
          display_name: prov === 'openai_tts' ? `OpenAI ${pv.charAt(0).toUpperCase()}${pv.slice(1)}` : pv,
          provider: prov,
          provider_voice: pv,
          language: prov === 'openai_tts' ? 'multilingual' : 'zh',
          rate: '+0%',
        });
        voices = [...voices, res.voice];
        return res.voice.id;
      } catch {
        const refreshed = await api.get('/api/v1/admin/voices');
        voices = refreshed.voices || voices;
        const matched = voices.find((v) => v.provider === prov && v.provider_voice === pv);
        if (matched) return matched.id;
        throw new Error(en ? `Failed to register voice ${pv}` : `创建音色预设 ${pv} 失败`);
      }
    }

    return selected || role.voice_id;
  };

  const saveRole = async () => {
    const form = viewRoot.querySelector('#wbForm');
    if (!form.reportValidity()) return;
    const fd = new FormData(form);

    let nextBindings = [];
    if (kbType === 'local') {
      nextBindings = Array.from(selectedLocalIds).map((id) => ({ type: 'local', id }));
    } else if (kbType === 'ragflow') {
      nextBindings = Array.from(selectedRfIds).map((key) => {
        const meta = rfMetaByKey.get(key);
        const entry = { type: 'ragflow', id: meta?.id || key };
        if (meta?.config_id) entry.config_id = meta.config_id;
        return entry;
      });
    }

    const asrVal = String(fd.get('asr_config_id') || '').trim();
    const llmVal = String(fd.get('llm_config_id') || '').trim();
    const ttsVal = String(fd.get('tts_config_id') || '').trim();
    const lsVal = String(fd.get('lipsync_config_id') || '').trim();

    try {
      const resolvedVoiceId = await ensureVoiceIdForSave();
      const payload = {
        name: String(fd.get('name') || '').trim(),
        description: String(fd.get('description') || '').trim(),
        opening_line: String(fd.get('opening_line') || '').trim(),
        emotion_profile: curEmoProfile,
        system_prompt: String(fd.get('system_prompt') || '').trim(),
        avatar_id: String(fd.get('avatar_id') || ''),
        voice_id: resolvedVoiceId,
        is_enabled: Boolean(form.querySelector('[name="is_enabled"]')?.checked),
        knowledge_bindings: nextBindings,
        asr_config_id: asrVal || null,
        clear_asr_config: !asrVal,
        llm_config_id: llmVal || null,
        clear_llm_config: !llmVal,
        tts_config_id: ttsVal || null,
        clear_tts_config: !ttsVal,
        lipsync_config_id: lsVal || null,
        clear_lipsync_config: !lsVal,
      };
      await api.put(`/api/v1/admin/roles/${encodeURIComponent(roleId)}`, payload);
      toast(en ? 'Role saved' : '角色配置已保存');
      await renderRoleWorkbench(ctx, roleId);
    } catch (err) {
      showError(err);
    }
  };

  viewRoot.querySelector('#wbSaveBtn').onclick = saveRole;
  viewRoot.querySelector('#wbForm').onsubmit = (e) => {
    e.preventDefault();
    void saveRole();
  };
}
