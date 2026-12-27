/**
 * Roles List View (#roles) — TalkAlive Studio (?v=43).
 * Supports URL hash query `#roles?new=1&avatar=<avatar_id>` (zero window globals),
 * 2-line prompt summary + compact micro-tags + direct `演练 ↗` (/?role=<id>) launch,
 * and non-invasive EN builtin seed localization.
 */

import {
  buildAvatarSelectOptionsHtml,
  buildKbSelectOptionsHtml,
  buildVoiceSelectOptionsHtml,
  escapeHtml,
  getAvatarDisplayName,
  getAvatarPosterUrl,
  getEmotionProfileLabel,
  getVoiceDisplayLabel,
} from '/admin/static/api.js?v=43';
import { t } from '/admin/static/i18n.js?v=43';
import {
  formatModelConfigDisplayName,
  localizeSeedText,
} from '/admin/static/views/shared.js?v=43';
import { openCloneRoleModal } from '/admin/static/role-embed-card.js?v=43';

export async function renderRoles(ctx, opts = {}) {
  const {
    api,
    viewRoot,
    getLang,
    isStale = () => false,
    openModal,
    closeModal,
    confirmDialog,
    toast,
    showError,
    onRouteChange,
  } = ctx;
  const lang = getLang();
  const en = lang === 'en';

  const [rolesData, avatarsData, voicesData, kbsData, mcData] = await Promise.all([
    api.get('/api/v1/admin/roles'),
    api.get('/api/v1/admin/avatars'),
    api.get('/api/v1/admin/voices'),
    api.get('/api/v1/admin/knowledge-bases'),
    api.get('/api/v1/admin/model-configs').catch(() => ({ model_configs: [] })),
  ]);
  if (isStale()) return;

  const roles = rolesData.roles || [];
  const avatars = avatarsData.avatars || [];
  const voices = voicesData.voices || [];
  const kbs = kbsData.knowledge_bases || [];
  const modelConfigs = mcData.model_configs || [];
  const bannerDefaultHook = '/admin/static/role-banner.png?v=43';

  const openRoleForm = (initial = null, isCopy = false, presetAvatarId = '') => {
    const isEdit = Boolean(initial && !isCopy);
    const selectedAvatarId = presetAvatarId || (isEdit ? (initial?.avatar_id || '') : '');
    const avOpts = buildAvatarSelectOptionsHtml(avatars, selectedAvatarId, lang, {
      includeTag: true,
      disableUnavailable: true,
      currentId: isEdit ? (initial?.avatar_id || '') : '',
    });
    const vcOpts = buildVoiceSelectOptionsHtml(voices, isEdit ? (initial?.voice_id || '') : '', lang, {
      disableUnavailable: true,
      currentId: isEdit ? (initial?.voice_id || '') : '',
    });
    const kbOpts = buildKbSelectOptionsHtml(kbs, isEdit ? (initial?.knowledge_base_id || '') : '', lang, {
      disableUnavailable: true,
      currentId: isEdit ? (initial?.knowledge_base_id || '') : '',
      emptyLabel: t('roleNoKb', lang),
    });
    const curEmo = initial?.emotion_profile || 'demo_9state';
    const emoValues = curEmo === 'demo_9state' ? ['demo_9state'] : ['demo_9state', curEmo];
    const emoOpts = emoValues.map((val) => `<option value="${escapeHtml(val)}" ${val === curEmo ? 'selected' : ''}>${escapeHtml(getEmotionProfileLabel(val, lang))}</option>`).join('');
    const presetAv = presetAvatarId ? avatars.find((a) => a.id === presetAvatarId) : null;
    const defaultCreateName = presetAv
      ? (en ? `${getAvatarDisplayName(presetAv, lang)} Role` : `${getAvatarDisplayName(presetAv, lang)}助手`)
      : '';
    const title = initial && !isCopy ? t('edit', lang) : t('newRole', lang);
    const initialNameVal = isCopy
      ? `${initial?.name || ''} (Copy)`
      : (initial?.name || defaultCreateName);
    openModal(title, `
      <form id="roleForm">
        <div class="field"><label>${escapeHtml(t('roleName', lang))}</label><input class="input" name="name" required value="${escapeHtml(initialNameVal)}" /></div>
        <div class="field"><label>${escapeHtml(t('roleDesc', lang))}</label><input class="input" name="description" value="${escapeHtml(initial?.description || '')}" /></div>
        <div class="form-row">
          <div class="field"><label>${escapeHtml(t('roleAvatar', lang))}</label><select class="select" name="avatar_id">${avOpts}</select></div>
          <div class="field"><label>${escapeHtml(t('roleVoice', lang))}</label><select class="select" name="voice_id">${vcOpts}</select></div>
        </div>
        <div class="form-row">
          <div class="field"><label>${escapeHtml(t('roleKb', lang))}</label><select class="select" name="knowledge_base_id">${kbOpts}</select></div>
          <div class="field"><label>${escapeHtml(t('roleEmotion', lang))}</label><select class="select" name="emotion_profile" title="${escapeHtml(curEmo)}">${emoOpts}</select></div>
        </div>
        <div class="field"><label>${escapeHtml(t('roleOpening', lang))}</label><input class="input" name="opening_line" value="${escapeHtml(initial?.opening_line || '')}" /></div>
        <div class="field"><label>${escapeHtml(t('rolePrompt', lang))}</label><textarea class="textarea" name="system_prompt" required>${escapeHtml(initial?.system_prompt || '你是 TalkAlive 实时数字人助手，回答简洁自然、富有口语感。')}</textarea></div>
        <div class="modal-footer">
          <button type="button" class="btn" id="cancelBtn">${escapeHtml(t('cancel', lang))}</button>
          <button type="submit" class="btn btn-primary">${escapeHtml(t('save', lang))}</button>
        </div>
      </form>
    `, (body) => {
      body.querySelector('#cancelBtn').onclick = closeModal;
      body.querySelector('#roleForm').onsubmit = async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const payload = {
          name: String(fd.get('name') || '').trim(),
          description: String(fd.get('description') || '').trim(),
          avatar_id: String(fd.get('avatar_id') || ''),
          voice_id: String(fd.get('voice_id') || ''),
          knowledge_base_id: String(fd.get('knowledge_base_id') || '') || null,
          clear_knowledge_base: !String(fd.get('knowledge_base_id') || ''),
          emotion_profile: String(fd.get('emotion_profile') || 'demo_9state').trim(),
          opening_line: String(fd.get('opening_line') || '').trim(),
          system_prompt: String(fd.get('system_prompt') || '').trim(),
        };
        try {
          if (initial && !isCopy) {
            await api.put(`/api/v1/admin/roles/${encodeURIComponent(initial.id)}`, payload);
            closeModal();
            toast('OK');
            await renderRoles(ctx);
          } else {
            const res = await api.post('/api/v1/admin/roles', payload);
            closeModal();
            toast(en ? 'Role created' : '已创建角色');
            if (presetAvatarId && res?.role?.id) {
              onRouteChange(`roles/${encodeURIComponent(res.role.id)}`);
            } else {
              await renderRoles(ctx);
            }
          }
        } catch (err) { showError(err); }
      };
    });
  };

  viewRoot.innerHTML = `
    <div class="wb-banner has-image roles-hero-banner" data-role-banner data-banner-src="${escapeHtml(bannerDefaultHook)}">
      <img class="wb-banner-img" data-role-banner-img src="${escapeHtml(bannerDefaultHook)}" alt="${escapeHtml(t('rolesTitle', lang))}" />
      <div class="wb-banner-art" aria-hidden="true">
        <svg width="168" height="108" viewBox="0 0 168 108" fill="none" xmlns="http://www.w3.org/2000/svg">
          <rect x="8" y="38" width="14" height="32" rx="7" fill="#000000"/>
          <rect x="34" y="20" width="14" height="68" rx="7" fill="#000000"/>
          <rect x="60" y="8" width="14" height="92" rx="7" fill="#000000"/>
          <rect x="86" y="26" width="14" height="56" rx="7" fill="#000000"/>
          <rect x="112" y="16" width="14" height="76" rx="7" fill="#000000"/>
          <rect x="138" y="36" width="14" height="36" rx="7" fill="#000000"/>
        </svg>
      </div>
      <div class="wb-banner-identity roles-hero-copy">
        <h1 class="wb-banner-title">${escapeHtml(t('rolesTitle', lang))}</h1>
        <p class="wb-banner-desc">${escapeHtml(t('rolesDesc', lang))}</p>
        <div class="roles-hero-actions">
          <button type="button" class="btn btn-primary" id="newRoleBtn">${escapeHtml(t('newRole', lang))}</button>
          <button type="button" class="btn" id="fromPresetBtn">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="8" height="8" rx="1.5"/><rect x="13" y="3" width="8" height="8" rx="1.5"/><rect x="3" y="13" width="8" height="8" rx="1.5"/><path d="M17 13v8M13 17h8"/></svg>
            ${escapeHtml(en ? 'From Scene Preset' : '从场景模板新建')}
          </button>
        </div>
      </div>
    </div>
    <div class="toolbar">
      <div class="search-wrap">
        <svg class="search-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
        <input class="input" id="roleSearch" placeholder="${escapeHtml(t('searchPlaceholder', lang))}" value="" />
      </div>
    </div>
    <div id="rolesListRoot"></div>
  `;

  const bannerBox = viewRoot.querySelector('[data-role-banner]');
  const bannerImg = viewRoot.querySelector('[data-role-banner-img]');
  if (bannerImg) {
    bannerImg.addEventListener('error', () => {
      bannerImg.hidden = true;
      bannerBox?.classList.remove('has-image');
    }, { once: true });
  }

  const listRoot = viewRoot.querySelector('#rolesListRoot');
  const draw = (keyword = '') => {
    const kw = keyword.trim().toLowerCase();
    const filtered = kw
      ? roles.filter((r) => `${r.name} ${localizeSeedText(r.name, lang)} ${r.description} ${r.avatar_name} ${r.voice_name} ${r.tts_provider} ${r.provider_voice} ${r.system_prompt || ''}`.toLowerCase().includes(kw))
      : roles;
    listRoot.innerHTML = filtered.length === 0
      ? `<div class="empty-state"><p>${escapeHtml(t('noRoles', lang))}</p><button class="btn btn-primary" id="emptyRoleBtn">${escapeHtml(t('newRole', lang))}</button></div>`
      : `<div class="role-card-grid">
          ${filtered.map((r) => {
            const av = avatars.find((a) => a.id === r.avatar_id || a.avatar_key === r.avatar_key);
            const avStates = av?.manifest?.states || {};
            const firstKey = avStates.idle ? 'idle' : Object.keys(avStates)[0];
            const avBase = av?.manifest?.asset_base_url || (av?.storage_dir ? `/${av.storage_dir}` : '');
            const thumb = firstKey && avStates[firstKey]?.video ? `${avBase}/${avStates[firstKey].video}` : '';
            const posterUrl = getAvatarPosterUrl(av || r);
            const avatarDisplayLabel = getAvatarDisplayName(av || r, lang);
            const roleDisplayName = localizeSeedText(r.name, lang);
            const roleDisplayDesc = localizeSeedText(r.description || '', lang) || '—';
            const ttsMc = r.tts_config_id ? modelConfigs.find((m) => m.id === r.tts_config_id) : null;
            const llmMc = r.llm_config_id ? modelConfigs.find((m) => m.id === r.llm_config_id) : null;
            const defaultLlmMc = modelConfigs.find((m) => m.slot === 'llm' && m.is_enabled && m.is_default);
            const ttsProvider = ttsMc?.provider_id || r.tts_provider || 'edge_tts';
            const friendlyVoice = getVoiceDisplayLabel(
              { provider_voice: r.provider_voice, display_name: r.voice_name },
              lang,
            );
            const shortVoiceName = friendlyVoice
              ? friendlyVoice.split('·')[0].split('（')[0].split('(')[0].trim()
              : (r.provider_voice || '—');
            const ttsLabel = ttsProvider === 'off'
              ? (en ? 'Muted (off)' : '已静音')
              : `${shortVoiceName}`;
            const ttsTitle = ttsProvider === 'off'
              ? ttsLabel
              : `${shortVoiceName} · ${ttsProvider} (${r.provider_voice || shortVoiceName})`;
            const kbLabel = Array.isArray(r.knowledge_bindings) && r.knowledge_bindings.length > 0
              ? (r.knowledge_bindings[0].type === 'ragflow'
                ? `RAGFlow (${r.knowledge_bindings.length})`
                : (r.knowledge_bindings.length > 1
                  ? (en ? `Local (${r.knowledge_bindings.length})` : `本地 (${r.knowledge_bindings.length})`)
                  : (r.knowledge_base_name || '1 KB')))
              : (r.knowledge_base_name || (en ? 'None' : '未绑定'));

            const promptText = String(r.system_prompt || '').replace(/\s+/g, ' ').trim();
            const modelChipLabel = llmMc
              ? formatModelConfigDisplayName(llmMc, lang)
              : (defaultLlmMc
                ? `${formatModelConfigDisplayName(defaultLlmMc, lang)}${defaultLlmMc.params?.model ? ` · ${defaultLlmMc.params.model}` : ''}`
                : (en ? 'Default LLM' : '跟随默认模型'));
            const emoChipLabel = r.emotion_override_enabled
              ? (en ? 'Custom Emotions' : '自定义情绪')
              : getEmotionProfileLabel(r.emotion_profile || 'demo_9state', lang);
            const rehearsalHref = `/?role=${encodeURIComponent(r.id)}`;

            return `
              <article class="role-card ${r.is_default ? 'is-default-card' : ''}">
                <div class="role-card-media" ${thumb ? `data-hover-video="${escapeHtml(thumb)}" data-poster="${escapeHtml(posterUrl)}"` : ''}>
                  ${posterUrl
                    ? `<img class="role-card-poster" src="${escapeHtml(posterUrl)}" alt="${escapeHtml(avatarDisplayLabel)}" loading="lazy" />`
                    : (thumb
                      ? `<video src="${escapeHtml(thumb)}" muted loop playsinline preload="metadata"></video>`
                      : `<span>${escapeHtml((roleDisplayName || 'R').slice(0, 1).toUpperCase())}</span>`)}
                  ${r.is_default ? `<span class="role-default-pill">${escapeHtml(t('defaultBadge', lang))}</span>` : ''}
                </div>
                <div class="role-card-body">
                  <div class="role-card-head">
                    <div class="role-name-row">
                      <h3>${escapeHtml(roleDisplayName)}</h3>
                      ${r.is_enabled === false ? `<span class="badge badge-neutral">${escapeHtml(t('disabled', lang))}</span>` : ''}
                    </div>
                    <p class="role-card-desc">${escapeHtml(roleDisplayDesc)}</p>
                  </div>
                  <div class="role-kv-grid">
                    <div class="role-kv-item">
                      <span class="role-kv-label">${escapeHtml(t('roleAvatar', lang))}</span>
                      <span class="role-kv-value" title="${escapeHtml(avatarDisplayLabel)}">${escapeHtml(avatarDisplayLabel)}</span>
                    </div>
                    <div class="role-kv-item">
                      <span class="role-kv-label">${escapeHtml(t('roleVoice', lang))}</span>
                      <span class="role-kv-value" title="${escapeHtml(ttsTitle)}">${escapeHtml(ttsLabel)}</span>
                    </div>
                    <div class="role-kv-item">
                      <span class="role-kv-label">${escapeHtml(t('roleKb', lang))}</span>
                      <span class="role-kv-value" title="${escapeHtml(kbLabel)}">${escapeHtml(kbLabel)}</span>
                    </div>
                  </div>
                  ${promptText ? `<p class="role-card-prompt" title="${escapeHtml(promptText)}">${escapeHtml(promptText)}</p>` : ''}
                  <div class="role-micro-tags">
                    <span class="role-micro-tag" title="${escapeHtml(modelChipLabel)}">${escapeHtml(modelChipLabel)}</span>
                    <span class="role-micro-tag">${escapeHtml(emoChipLabel)}</span>
                  </div>
                  <div class="role-card-foot">
                    <div class="role-card-foot-left">
                      <button class="btn btn-sm btn-primary" data-action="config" data-id="${escapeHtml(r.id)}">${escapeHtml(en ? 'Configure' : '配置')}</button>
                      <a class="btn btn-sm" href="${escapeHtml(rehearsalHref)}" target="_blank" rel="noopener" data-action="rehearsal" data-id="${escapeHtml(r.id)}">${escapeHtml(en ? 'Console ↗' : '演练 ↗')}</a>
                      <button class="btn btn-sm btn-outline-ink" data-action="copy" data-id="${escapeHtml(r.id)}">${escapeHtml(t('copy', lang))}</button>
                      ${r.is_default ? '' : `<button class="btn btn-sm" data-action="default" data-id="${escapeHtml(r.id)}">${escapeHtml(t('setDefault', lang))}</button>`}
                    </div>
                    ${r.is_default ? '' : `<button class="btn btn-sm btn-ghost-danger" data-action="del" data-id="${escapeHtml(r.id)}">${escapeHtml(t('delete', lang))}</button>`}
                  </div>
                </div>
              </article>`;
          }).join('')}
        </div>`;

    listRoot.querySelector('#emptyRoleBtn')?.addEventListener('click', () => openRoleForm(null));
    listRoot.querySelectorAll('.role-card-media[data-hover-video]').forEach((box) => {
      const card = box.closest('.role-card');
      const vidUrl = box.dataset.hoverVideo;
      const posterUrl = box.dataset.poster || '';
      if (!card || !vidUrl || !posterUrl) return;
      card.addEventListener('mouseenter', () => {
        if (box.querySelector('video')) return;
        const vid = document.createElement('video');
        vid.className = 'role-card-hover-video';
        vid.src = vidUrl;
        vid.poster = posterUrl;
        vid.muted = true;
        vid.loop = true;
        vid.playsInline = true;
        vid.addEventListener('canplay', () => vid.classList.add('is-ready'), { once: true });
        box.insertBefore(vid, box.querySelector('.role-default-pill'));
        vid.play().catch(() => {});
      });
      card.addEventListener('mouseleave', () => {
        const vid = box.querySelector('video.role-card-hover-video');
        if (vid) {
          vid.pause();
          vid.remove();
        }
      });
    });
    listRoot.querySelectorAll('button[data-action]').forEach((btn) => {
      btn.onclick = async () => {
        const id = btn.dataset.id;
        const role = roles.find((x) => x.id === id);
        const action = btn.dataset.action;
        if (!role) return;
        try {
          if (action === 'config' || action === 'edit') {
            onRouteChange(`roles/${encodeURIComponent(id)}`);
          } else if (action === 'copy') {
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
                else await renderRoles(ctx);
              },
            });
          } else if (action === 'default') {
            await api.post(`/api/v1/admin/roles/${encodeURIComponent(id)}/set-default`, {});
            toast(t('defaultBadge', lang));
            await renderRoles(ctx);
          } else if (action === 'del') {
            if (!(await confirmDialog(t('confirmDelete', lang), { danger: true }))) return;
            await api.del(`/api/v1/admin/roles/${encodeURIComponent(id)}`);
            await renderRoles(ctx);
          }
        } catch (err) { showError(err); }
      };
    });
  };

  const openPresetModal = async () => {
    let presets = [];
    try {
      const res = await api.get('/api/v1/admin/role-presets');
      presets = Array.isArray(res?.presets) ? res.presets : [];
    } catch (err) {
      showError(err);
      return;
    }
    let presetLang = lang === 'en' ? 'en' : 'zh';
    const renderModalBody = (body) => {
      const isEn = presetLang === 'en';
      body.innerHTML = `
        <div class="ta-preset-modal">
          <div class="ta-preset-bar">
            <span class="ta-preset-sub">${escapeHtml(en
              ? 'Binds recommended avatar, voice, 3 quick prompts, and channel defaults automatically.'
              : '自动绑定推荐形象、音色、3 条快捷追问与渠道默认配置')}</span>
            <div class="plp-seg" role="tablist">
              <button type="button" class="plp-seg-btn ${presetLang === 'zh' ? 'active' : ''}" data-preset-lang="zh">中文模板</button>
              <button type="button" class="plp-seg-btn ${presetLang === 'en' ? 'active' : ''}" data-preset-lang="en">English</button>
            </div>
          </div>
          <div class="ta-preset-grid">
            ${presets.map((p) => {
              const title = isEn ? p.name_en : p.name_zh;
              const desc = isEn ? p.description_en : p.description_zh;
              const surface = isEn ? p.surface_label_en : p.surface_label_zh;
              const qps = (isEn ? p.quick_prompts_en : p.quick_prompts_zh) || [];
              const iconSvg = p.recommended_surface === 'kiosk'
                ? '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="2.5" width="14" height="19" rx="2"/><line x1="9" y1="18" x2="15" y2="18"/><circle cx="12" cy="9.5" r="2.4"/></svg>'
                : '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="14" rx="2.5"/><path d="M8 20h8"/><circle cx="17" cy="14" r="2.2"/></svg>';
              return `
                <article class="ta-preset-card">
                  <div class="ta-preset-card-top">
                    <span class="ta-preset-icon">${iconSvg}</span>
                    <span class="plp-pill plp-pill-muted">${escapeHtml(surface)}</span>
                  </div>
                  <h3 class="ta-preset-name">${escapeHtml(title)}</h3>
                  <p class="ta-preset-desc">${escapeHtml(desc)}</p>
                  <ol class="ta-preset-prompts">
                    ${qps.map((q) => `<li>${escapeHtml(q)}</li>`).join('')}
                  </ol>
                  <button type="button" class="btn btn-primary ta-preset-create-btn" data-use-preset="${escapeHtml(p.preset_key)}">
                    ${escapeHtml(en ? 'Create from Preset' : '使用此模板创建')}
                  </button>
                </article>
              `;
            }).join('')}
          </div>
          <div class="ta-preset-foot">
            <input type="text" class="input" id="taPresetCustomName" maxlength="120" placeholder="${escapeHtml(en ? 'Optional custom role name (auto-dedupes if left blank)' : '可选：自定义角色名称（留空自动去重命名）')}" />
            <span class="ta-preset-dedupe-note">${escapeHtml(en ? 'Auto-dedupes as Name (2), Name (3)…' : '连续创建自动生成「名称 (2)」，不会触发重名冲突')}</span>
          </div>
          <div class="probe-banner probe-err hidden" id="taPresetErr"></div>
        </div>
      `;
      body.querySelectorAll('[data-preset-lang]').forEach((b) => {
        b.onclick = () => {
          presetLang = b.dataset.presetLang;
          renderModalBody(body);
        };
      });
      body.querySelectorAll('[data-use-preset]').forEach((btn) => {
        btn.onclick = async () => {
          const presetKey = btn.dataset.usePreset;
          const customName = String(body.querySelector('#taPresetCustomName')?.value || '').trim();
          const errEl = body.querySelector('#taPresetErr');
          btn.disabled = true;
          errEl?.classList.add('hidden');
          try {
            const created = await api.post('/api/v1/admin/roles/from-preset', {
              preset_key: presetKey,
              lang: presetLang,
              ...(customName ? { name: customName } : {}),
            });
            closeModal();
            toast(en ? 'Preset role created' : `已从模板创建「${created?.role?.name || ''}」`);
            if (created?.role?.id) {
              onRouteChange(`roles/${encodeURIComponent(created.role.id)}`);
            } else {
              await renderRoles(ctx);
            }
          } catch (err) {
            btn.disabled = false;
            if (errEl) {
              errEl.textContent = err?.message || String(err);
              errEl.classList.remove('hidden');
            } else {
              showError(err);
            }
          }
        };
      });
    };
    openModal(en ? 'Create Role from Scene Preset' : '从场景模板新建角色', '', renderModalBody);
  };

  viewRoot.querySelector('#newRoleBtn')?.addEventListener('click', () => openRoleForm(null));
  viewRoot.querySelector('#fromPresetBtn')?.addEventListener('click', () => void openPresetModal());
  const searchEl = viewRoot.querySelector('#roleSearch');
  searchEl?.addEventListener('input', () => draw(searchEl.value));
  draw('');

  if (opts?.createNew) {
    if (location.hash !== '#roles') {
      history.replaceState(null, '', '#roles');
    }
    openRoleForm(null, false, String(opts.presetAvatarId || ''));
  }
}
