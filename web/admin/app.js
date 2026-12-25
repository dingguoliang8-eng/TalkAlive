/**
 * TalkAlive Studio Phase 1 — Zero-build ES Module SPA (6 core modules + Settings).
 */

import {
  buildCurlHeartbeat,
  createApiClient,
  escapeHtml,
  formatBytes,
  formatIsoTime,
} from '/admin/static/api.js';
import { getLang, setLang, t } from '/admin/static/i18n.js';

let lang = getLang();
let currentView = 'roles';
let authState = null;
let runtimeStatus = null;
let selectedKbId = null;
let previewAudio = null;

const api = createApiClient();

const els = {
  brandSub: document.getElementById('brandSub'),
  runtimeModeBadge: document.getElementById('runtimeModeBadge'),
  runtimeModeText: document.getElementById('runtimeModeText'),
  userBadge: document.getElementById('userBadge'),
  langZhBtn: document.getElementById('langZhBtn'),
  langEnBtn: document.getElementById('langEnBtn'),
  logoutBtn: document.getElementById('logoutBtn'),
  navTestPage: document.getElementById('navTestPage'),
  navRoles: document.getElementById('navRoles'),
  navAvatars: document.getElementById('navAvatars'),
  navVoices: document.getElementById('navVoices'),
  navKb: document.getElementById('navKb'),
  navDevices: document.getElementById('navDevices'),
  navSettings: document.getElementById('navSettings'),
  sidebarNav: document.getElementById('sidebarNav'),
  viewRoot: document.getElementById('viewRoot'),
  modalRoot: document.getElementById('modalRoot'),
  toastRoot: document.getElementById('toastRoot'),
};

function toast(message, kind = 'ok') {
  const el = document.createElement('div');
  el.className = `toast ${kind === 'error' ? 'toast-error' : 'toast-ok'}`;
  el.textContent = String(message || '');
  els.toastRoot.appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

function showError(err) {
  const code = err?.code ? `[${err.code}] ` : '';
  toast(`${code}${err?.message || err}`, 'error');
}

function closeModal() {
  els.modalRoot.innerHTML = '';
}

function openModal(title, bodyHtml, onMount = () => {}) {
  els.modalRoot.innerHTML = `
    <div class="modal-backdrop" id="modalBackdrop">
      <div class="modal-panel" role="dialog" aria-modal="true">
        <div class="modal-header">
          <h3>${escapeHtml(title)}</h3>
          <button type="button" class="btn btn-sm" id="modalCloseBtn">${escapeHtml(t('close', lang))}</button>
        </div>
        <div id="modalBody">${bodyHtml}</div>
      </div>
    </div>
  `;
  document.getElementById('modalCloseBtn').onclick = closeModal;
  document.getElementById('modalBackdrop').onclick = (e) => {
    if (e.target.id === 'modalBackdrop') closeModal();
  };
  onMount(document.getElementById('modalBody'));
}

function updateChrome() {
  document.documentElement.lang = lang === 'en' ? 'en' : 'zh-CN';
  els.brandSub.textContent = t('brandSub', lang);
  els.logoutBtn.textContent = t('logout', lang);
  els.navTestPage.textContent = t('navTestPage', lang);
  els.navRoles.textContent = t('navRoles', lang);
  els.navAvatars.textContent = t('navAvatars', lang);
  els.navVoices.textContent = t('navVoices', lang);
  els.navKb.textContent = t('navKb', lang);
  els.navDevices.textContent = t('navDevices', lang);
  els.navSettings.textContent = t('navSettings', lang);
  els.langZhBtn.classList.toggle('active', lang === 'zh');
  els.langEnBtn.classList.toggle('active', lang === 'en');

  const rm = runtimeStatus?.runtime_mode || { mode: 'mock', badge_zh: t('modeMock', 'zh'), badge_en: t('modeMock', 'en') };
  const isGpu = rm.mode === 'gpu';
  els.runtimeModeBadge.className = `badge ${isGpu ? 'badge-ok' : 'badge-warn'}`;
  els.runtimeModeText.textContent = lang === 'en' ? (rm.badge_en || t('modeMock', 'en')) : (rm.badge_zh || t('modeMock', 'zh'));
  if (authState) {
    els.userBadge.textContent = authState.username || 'admin';
    els.logoutBtn.classList.toggle('hidden', authState.auth_mode === 'off');
  }
  for (const btn of els.sidebarNav.querySelectorAll('button[data-view]')) {
    btn.classList.toggle('active', btn.dataset.view === currentView);
  }
}

async function switchView(view) {
  currentView = view;
  if (location.hash !== `#${view}`) {
    history.replaceState(null, '', `#${view}`);
  }
  updateChrome();
  try {
    if (view === 'roles') await renderRoles();
    else if (view === 'avatars') await renderAvatars();
    else if (view === 'voices') await renderVoices();
    else if (view === 'kb') await renderKb();
    else if (view === 'devices') await renderDevices();
    else if (view === 'settings') await renderSettings();
  } catch (err) {
    showError(err);
    els.viewRoot.innerHTML = `<div class="callout callout-danger">${escapeHtml(err?.message || String(err))}</div>`;
  }
}

// ── 1. Roles View ────────────────────────────────────────────────────

async function renderRoles() {
  const [rolesData, avatarsData, voicesData, kbsData] = await Promise.all([
    api.get('/api/v1/admin/roles'),
    api.get('/api/v1/admin/avatars'),
    api.get('/api/v1/admin/voices'),
    api.get('/api/v1/admin/knowledge-bases'),
  ]);
  const roles = rolesData.roles || [];
  const avatars = avatarsData.avatars || [];
  const voices = voicesData.voices || [];
  const kbs = kbsData.knowledge_bases || [];

  const draw = (keyword = '') => {
    const kw = keyword.trim().toLowerCase();
    const filtered = kw
      ? roles.filter((r) => `${r.name} ${r.description} ${r.avatar_name} ${r.voice_name}`.toLowerCase().includes(kw))
      : roles;
    els.viewRoot.innerHTML = `
      <div class="page-header">
        <div>
          <h1 class="page-title">${escapeHtml(t('rolesTitle', lang))}</h1>
          <p class="page-desc">${escapeHtml(t('rolesDesc', lang))}</p>
        </div>
        <button type="button" class="btn btn-primary" id="newRoleBtn">${escapeHtml(t('newRole', lang))}</button>
      </div>
      <div class="toolbar">
        <input class="input" id="roleSearch" style="max-width:260px" placeholder="${escapeHtml(t('searchPlaceholder', lang))}" value="${escapeHtml(keyword)}" />
      </div>
      ${filtered.length === 0
        ? `<div class="empty-state"><p>${escapeHtml(t('noRoles', lang))}</p><button class="btn btn-primary" id="emptyRoleBtn">${escapeHtml(t('newRole', lang))}</button></div>`
        : `<div class="table-wrap"><table>
            <thead><tr>
              <th>${escapeHtml(t('roleName', lang))}</th>
              <th>${escapeHtml(t('roleAvatar', lang))}</th>
              <th>${escapeHtml(t('roleVoice', lang))}</th>
              <th>${escapeHtml(t('roleKb', lang))}</th>
              <th></th>
            </tr></thead>
            <tbody>
              ${filtered.map((r) => `
                <tr>
                  <td>
                    <div style="font-weight:600">${escapeHtml(r.name)} ${r.is_default ? `<span class="badge badge-primary">${escapeHtml(t('defaultBadge', lang))}</span>` : ''}</div>
                    <div style="font-size:12px;color:var(--text-muted)">${escapeHtml(r.description || '')}</div>
                  </td>
                  <td>${escapeHtml(r.avatar_name || r.avatar_key)}</td>
                  <td class="mono" style="font-size:12px">${escapeHtml(r.provider_voice)}</td>
                  <td>${escapeHtml(r.knowledge_base_name || '—')}</td>
                  <td><div class="actions-cell">
                    ${r.is_default ? '' : `<button class="btn btn-sm" data-action="default" data-id="${escapeHtml(r.id)}">${escapeHtml(t('setDefault', lang))}</button>`}
                    <button class="btn btn-sm" data-action="edit" data-id="${escapeHtml(r.id)}">${escapeHtml(t('edit', lang))}</button>
                    <button class="btn btn-sm" data-action="copy" data-id="${escapeHtml(r.id)}">${escapeHtml(t('copy', lang))}</button>
                    ${r.is_default ? '' : `<button class="btn btn-sm btn-danger" data-action="del" data-id="${escapeHtml(r.id)}">${escapeHtml(t('delete', lang))}</button>`}
                  </div></td>
                </tr>
              `).join('')}
            </tbody>
          </table></div>`}
    `;

    const openRoleForm = (initial = null, isCopy = false) => {
      const avOpts = avatars.map((a) => `<option value="${escapeHtml(a.id)}" ${initial?.avatar_id === a.id ? 'selected' : ''}>${escapeHtml(a.display_name)} (${escapeHtml(a.avatar_key)})</option>`).join('');
      const vcOpts = voices.map((v) => `<option value="${escapeHtml(v.id)}" ${initial?.voice_id === v.id ? 'selected' : ''}>${escapeHtml(v.display_name)} [${escapeHtml(v.provider)}]</option>`).join('');
      const kbOpts = `<option value="">${escapeHtml(t('roleNoKb', lang))}</option>` + kbs.map((k) => `<option value="${escapeHtml(k.id)}" ${initial?.knowledge_base_id === k.id ? 'selected' : ''}>${escapeHtml(k.name)}</option>`).join('');
      const title = initial && !isCopy ? t('edit', lang) : t('newRole', lang);
      openModal(title, `
        <form id="roleForm">
          <div class="field"><label>${escapeHtml(t('roleName', lang))}</label><input class="input" name="name" required value="${escapeHtml(isCopy ? `${initial?.name || ''} (Copy)` : (initial?.name || ''))}" /></div>
          <div class="field"><label>${escapeHtml(t('roleDesc', lang))}</label><input class="input" name="description" value="${escapeHtml(initial?.description || '')}" /></div>
          <div class="form-row">
            <div class="field"><label>${escapeHtml(t('roleAvatar', lang))}</label><select class="select" name="avatar_id">${avOpts}</select></div>
            <div class="field"><label>${escapeHtml(t('roleVoice', lang))}</label><select class="select" name="voice_id">${vcOpts}</select></div>
          </div>
          <div class="form-row">
            <div class="field"><label>${escapeHtml(t('roleKb', lang))}</label><select class="select" name="knowledge_base_id">${kbOpts}</select></div>
            <div class="field"><label>${escapeHtml(t('roleEmotion', lang))}</label><input class="input" name="emotion_profile" value="${escapeHtml(initial?.emotion_profile || 'demo_9state')}" /></div>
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
            } else {
              await api.post('/api/v1/admin/roles', payload);
            }
            closeModal();
            toast('OK');
            await renderRoles();
          } catch (err) { showError(err); }
        };
      });
    };

    document.getElementById('newRoleBtn')?.addEventListener('click', () => openRoleForm(null));
    document.getElementById('emptyRoleBtn')?.addEventListener('click', () => openRoleForm(null));
    const searchEl = document.getElementById('roleSearch');
    searchEl?.addEventListener('input', () => draw(searchEl.value));
    els.viewRoot.querySelectorAll('button[data-action]').forEach((btn) => {
      btn.onclick = async () => {
        const id = btn.dataset.id;
        const role = roles.find((x) => x.id === id);
        const action = btn.dataset.action;
        if (!role) return;
        try {
          if (action === 'edit') openRoleForm(role, false);
          else if (action === 'copy') openRoleForm(role, true);
          else if (action === 'default') {
            await api.post(`/api/v1/admin/roles/${encodeURIComponent(id)}/set-default`, {});
            toast(t('defaultBadge', lang));
            await renderRoles();
          } else if (action === 'del' && confirm(t('confirmDelete', lang))) {
            await api.del(`/api/v1/admin/roles/${encodeURIComponent(id)}`);
            await renderRoles();
          }
        } catch (err) { showError(err); }
      };
    });
  };
  draw('');
}

// ── 2. Avatars View ──────────────────────────────────────────────────

async function renderAvatars() {
  const data = await api.get('/api/v1/admin/avatars');
  const avatars = data.avatars || [];

  const getPreviewUrl = (av) => {
    const manifest = av.manifest || {};
    const states = manifest.states || {};
    const firstKey = states.idle ? 'idle' : Object.keys(states)[0];
    const firstState = firstKey ? states[firstKey] : null;
    const base = manifest.asset_base_url || `/${av.storage_dir}`;
    return firstState?.video ? `${base}/${firstState.video}` : '';
  };

  els.viewRoot.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">${escapeHtml(t('avatarsTitle', lang))}</h1>
        <p class="page-desc">${escapeHtml(t('avatarsDesc', lang))}</p>
      </div>
      <button type="button" class="btn btn-primary" id="importAvatarBtn">${escapeHtml(t('importAvatar', lang))}</button>
    </div>
    <div class="callout callout-warn">${escapeHtml(t('avatarPhase1Notice', lang))}</div>
    <div class="card-grid">
      ${avatars.map((av) => {
        const preview = getPreviewUrl(av);
        return `
          <article class="card">
            ${preview ? `<video class="avatar-preview" src="${escapeHtml(preview)}" muted loop playsinline autoplay></video>` : `<div class="avatar-preview" style="display:flex;align-items:center;justify-content:center;color:var(--text-dim)">No Preview</div>`}
            <h3 class="avatar-title">${escapeHtml(av.display_name)}</h3>
            <div class="meta-badges">
              <span class="badge ${av.source_type === 'builtin' ? 'badge-primary' : 'badge-ok'}">${escapeHtml(av.source_type === 'builtin' ? t('avatarBuiltin', lang) : t('avatarImported', lang))}</span>
              <span class="badge">${escapeHtml(av.avatar_style)}</span>
              <span class="badge">${escapeHtml(av.lip_mode)}</span>
              <span class="badge">${Math.round(av.fps || 25)} fps</span>
              <span class="badge">${av.state_count} ${escapeHtml(t('avatarStates', lang))}</span>
              <span class="badge ${av.is_enabled ? 'badge-ok' : 'badge-danger'}">${escapeHtml(av.is_enabled ? t('enabled', lang) : t('disabled', lang))}</span>
            </div>
            <div class="actions-cell">
              <button class="btn btn-sm" data-action="rename" data-id="${escapeHtml(av.id)}">${escapeHtml(t('rename', lang))}</button>
              <button class="btn btn-sm" data-action="toggle" data-id="${escapeHtml(av.id)}">${escapeHtml(t('toggleEnable', lang))}</button>
              ${av.source_type === 'builtin' ? '' : `<button class="btn btn-sm btn-danger" data-action="del" data-id="${escapeHtml(av.id)}">${escapeHtml(t('delete', lang))}</button>`}
            </div>
          </article>
        `;
      }).join('')}
    </div>
  `;

  document.getElementById('importAvatarBtn').onclick = () => {
    openModal(t('importAvatar', lang), `
      <div class="callout callout-warn">${escapeHtml(t('avatarPhase1Notice', lang))}</div>
      <form id="importForm">
        <div class="field"><label>${escapeHtml(t('avatarKey', lang))}</label><input class="input" name="avatar_key" required placeholder="custom_host_01" /></div>
        <div class="field"><label>${escapeHtml(t('avatarDisplayName', lang))}</label><input class="input" name="display_name" required placeholder="自定义主播" /></div>
        <div class="form-row">
          <div class="field"><label>${escapeHtml(t('avatarStyle', lang))}</label><select class="select" name="avatar_style"><option value="realistic">realistic</option><option value="stylized_3d">stylized_3d</option></select></div>
          <div class="field"><label>${escapeHtml(t('avatarLipMode', lang))}</label><select class="select" name="lip_mode"><option value="closed_lips">closed_lips</option><option value="animated_talk">animated_talk</option></select></div>
        </div>
        <div class="field"><label>${escapeHtml(t('avatarFile', lang))}</label><input class="input" type="file" name="file" accept=".zip,.mp4,.mov" required /></div>
        <div class="modal-footer">
          <button type="button" class="btn" id="cancelBtn">${escapeHtml(t('cancel', lang))}</button>
          <button type="submit" class="btn btn-primary">${escapeHtml(t('importAvatar', lang))}</button>
        </div>
      </form>
    `, (body) => {
      body.querySelector('#cancelBtn').onclick = closeModal;
      body.querySelector('#importForm').onsubmit = async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          await api.post('/api/v1/admin/avatars/import', fd);
          closeModal();
          toast('OK');
          await renderAvatars();
        } catch (err) { showError(err); }
      };
    });
  };

  els.viewRoot.querySelectorAll('button[data-action]').forEach((btn) => {
    btn.onclick = async () => {
      const av = avatars.find((x) => x.id === btn.dataset.id);
      if (!av) return;
      try {
        if (btn.dataset.action === 'rename') {
          const next = prompt(t('avatarDisplayName', lang), av.display_name);
          if (next && next.trim()) {
            await api.patch(`/api/v1/admin/avatars/${encodeURIComponent(av.id)}`, { display_name: next.trim() });
            await renderAvatars();
          }
        } else if (btn.dataset.action === 'toggle') {
          await api.patch(`/api/v1/admin/avatars/${encodeURIComponent(av.id)}`, { is_enabled: !av.is_enabled });
          await renderAvatars();
        } else if (btn.dataset.action === 'del' && confirm(t('confirmDelete', lang))) {
          await api.del(`/api/v1/admin/avatars/${encodeURIComponent(av.id)}`);
          await renderAvatars();
        }
      } catch (err) { showError(err); }
    };
  });
}

// ── 3. Voices View ───────────────────────────────────────────────────

async function renderVoices() {
  const data = await api.get('/api/v1/admin/voices');
  const voices = data.voices || [];
  const openaiReady = Boolean(data.openai_tts_configured);

  els.viewRoot.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">${escapeHtml(t('voicesTitle', lang))}</h1>
        <p class="page-desc">${escapeHtml(t('voicesDesc', lang))}</p>
      </div>
      <button type="button" class="btn btn-primary" id="newVoiceBtn">${escapeHtml(t('newVoice', lang))}</button>
    </div>
    <div class="callout callout-info">${escapeHtml(t('voicePhase2Note', lang))}</div>
    ${openaiReady ? '' : `<div class="callout callout-warn">${escapeHtml(t('voiceOpenaiMissing', lang))}</div>`}
    <div class="table-wrap"><table>
      <thead><tr>
        <th>${escapeHtml(t('voiceName', lang))}</th>
        <th>${escapeHtml(t('voiceProvider', lang))}</th>
        <th>${escapeHtml(t('voiceId', lang))}</th>
        <th>${escapeHtml(t('voiceLang', lang))}</th>
        <th>${escapeHtml(t('voiceRate', lang))}</th>
        <th></th>
      </tr></thead>
      <tbody>
        ${voices.map((v) => {
          const canPreview = v.provider === 'edge_tts' || (v.provider === 'openai_tts' && openaiReady);
          return `
            <tr>
              <td><div style="font-weight:600">${escapeHtml(v.display_name)}</div><div class="mono" style="font-size:11px;color:var(--text-dim)">${escapeHtml(v.voice_key)}</div></td>
              <td><span class="badge">${escapeHtml(v.provider)}</span></td>
              <td class="mono" style="font-size:12px">${escapeHtml(v.provider_voice)}</td>
              <td>${escapeHtml(v.language)}</td>
              <td class="mono">${escapeHtml(v.rate)}</td>
              <td><div class="actions-cell">
                <button class="btn btn-sm" data-action="preview" data-id="${escapeHtml(v.id)}" ${canPreview ? '' : 'disabled'}>${escapeHtml(t('previewVoice', lang))}</button>
                <button class="btn btn-sm" data-action="edit" data-id="${escapeHtml(v.id)}">${escapeHtml(t('edit', lang))}</button>
                ${v.is_builtin ? '' : `<button class="btn btn-sm btn-danger" data-action="del" data-id="${escapeHtml(v.id)}">${escapeHtml(t('delete', lang))}</button>`}
              </div></td>
            </tr>
          `;
        }).join('')}
      </tbody>
    </table></div>
  `;

  const openVoiceForm = (initial = null) => {
    openModal(initial ? t('edit', lang) : t('newVoice', lang), `
      <form id="voiceForm">
        ${initial ? '' : `<div class="field"><label>${escapeHtml(t('voiceKey', lang))}</label><input class="input" name="voice_key" required placeholder="custom_zh_aria" /></div>`}
        <div class="field"><label>${escapeHtml(t('voiceName', lang))}</label><input class="input" name="display_name" required value="${escapeHtml(initial?.display_name || '')}" /></div>
        <div class="form-row">
          ${initial ? '' : `<div class="field"><label>${escapeHtml(t('voiceProvider', lang))}</label><select class="select" name="provider"><option value="edge_tts">edge_tts</option><option value="openai_tts">openai_tts</option><option value="off">off</option></select></div>`}
          <div class="field"><label>${escapeHtml(t('voiceId', lang))}</label><input class="input" name="provider_voice" required value="${escapeHtml(initial?.provider_voice || 'zh-CN-XiaoxiaoNeural')}" /></div>
        </div>
        <div class="form-row">
          <div class="field"><label>${escapeHtml(t('voiceLang', lang))}</label><input class="input" name="language" value="${escapeHtml(initial?.language || 'zh')}" /></div>
          <div class="field"><label>${escapeHtml(t('voiceRate', lang))}</label><input class="input" name="rate" value="${escapeHtml(initial?.rate || '+0%')}" /></div>
        </div>
        <div class="field"><label>${escapeHtml(t('voiceSample', lang))}</label><input class="input" name="sample_text" value="${escapeHtml(initial?.sample_text || '你好，欢迎体验 TalkAlive！')}" /></div>
        <div class="modal-footer">
          <button type="button" class="btn" id="cancelBtn">${escapeHtml(t('cancel', lang))}</button>
          <button type="submit" class="btn btn-primary">${escapeHtml(t('save', lang))}</button>
        </div>
      </form>
    `, (body) => {
      body.querySelector('#cancelBtn').onclick = closeModal;
      body.querySelector('#voiceForm').onsubmit = async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const payload = Object.fromEntries(fd.entries());
        try {
          if (initial) await api.put(`/api/v1/admin/voices/${encodeURIComponent(initial.id)}`, payload);
          else await api.post('/api/v1/admin/voices', payload);
          closeModal();
          toast('OK');
          await renderVoices();
        } catch (err) { showError(err); }
      };
    });
  };

  document.getElementById('newVoiceBtn').onclick = () => openVoiceForm(null);
  els.viewRoot.querySelectorAll('button[data-action]').forEach((btn) => {
    btn.onclick = async () => {
      const vc = voices.find((x) => x.id === btn.dataset.id);
      if (!vc) return;
      try {
        if (btn.dataset.action === 'preview') {
          const text = vc.sample_text || '你好，欢迎体验 TalkAlive Studio。';
          const resp = await api.raw('/api/v1/tts/preview', {
            method: 'POST',
            body: { text, voice: vc.provider_voice },
          });
          if (resp.status === 204) {
            toast('No audio (TTS silent)');
            return;
          }
          const blob = await resp.blob();
          if (previewAudio) { previewAudio.pause(); }
          previewAudio = new Audio(URL.createObjectURL(blob));
          await previewAudio.play();
        } else if (btn.dataset.action === 'edit') {
          openVoiceForm(vc);
        } else if (btn.dataset.action === 'del' && confirm(t('confirmDelete', lang))) {
          await api.del(`/api/v1/admin/voices/${encodeURIComponent(vc.id)}`);
          await renderVoices();
        }
      } catch (err) { showError(err); }
    };
  });
}

// ── 4. Knowledge Base View ───────────────────────────────────────────

async function renderKb() {
  const data = await api.get('/api/v1/admin/knowledge-bases');
  const kbs = data.knowledge_bases || [];
  if (selectedKbId && !kbs.some((k) => k.id === selectedKbId)) selectedKbId = null;
  if (!selectedKbId && kbs.length > 0) selectedKbId = kbs[0].id;

  const docs = selectedKbId ? ((await api.get(`/api/v1/admin/knowledge-bases/${encodeURIComponent(selectedKbId)}/docs`)).docs || []) : [];

  els.viewRoot.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">${escapeHtml(t('kbTitle', lang))}</h1>
        <p class="page-desc">${escapeHtml(t('kbDesc', lang))}</p>
      </div>
      <button type="button" class="btn btn-primary" id="newKbBtn">${escapeHtml(t('newKb', lang))}</button>
    </div>
    <div class="callout callout-info">${escapeHtml(t('kbDocLimit', lang))}</div>
    ${kbs.length === 0
      ? `<div class="empty-state"><p>${escapeHtml(t('kbEmpty', lang))}</p><button class="btn btn-primary" id="emptyKbBtn">${escapeHtml(t('newKb', lang))}</button></div>`
      : `<div class="split-grid">
          <div class="card">
            ${kbs.map((k) => `
              <button type="button" class="kb-item ${k.id === selectedKbId ? 'active' : ''}" data-select-kb="${escapeHtml(k.id)}">
                <div style="font-weight:600">${escapeHtml(k.name)}</div>
                <div style="font-size:12px;color:var(--text-muted)">${k.doc_count || 0} docs · top_k=${k.top_k}</div>
              </button>
            `).join('')}
          </div>
          <div class="card">
            ${(() => {
              const cur = kbs.find((k) => k.id === selectedKbId);
              if (!cur) return `<p>${escapeHtml(t('kbSelectHint', lang))}</p>`;
              return `
                <div class="page-header" style="margin-bottom:12px">
                  <div>
                    <h3 style="margin:0">${escapeHtml(cur.name)}</h3>
                    <p class="page-desc">${escapeHtml(cur.description || '')}</p>
                  </div>
                  <div class="actions-cell">
                    <label class="btn btn-primary btn-sm" style="cursor:pointer">
                      ${escapeHtml(t('uploadDoc', lang))}
                      <input type="file" id="kbUploadInput" accept=".md,.txt,.json" style="display:none" />
                    </label>
                    <button class="btn btn-sm btn-danger" id="delKbBtn">${escapeHtml(t('delete', lang))}</button>
                  </div>
                </div>
                ${docs.length === 0
                  ? `<div class="empty-state" style="padding:20px"><p>${escapeHtml(t('kbNoDocs', lang))}</p></div>`
                  : `<div class="table-wrap" style="margin-bottom:16px"><table>
                      <thead><tr><th>File</th><th>Size</th><th>Updated</th><th></th></tr></thead>
                      <tbody>
                        ${docs.map((d) => `
                          <tr>
                            <td class="mono">${escapeHtml(d.filename)}</td>
                            <td>${escapeHtml(formatBytes(d.size_bytes))}</td>
                            <td style="font-size:12px;color:var(--text-muted)">${escapeHtml(formatIsoTime(d.updated_at))}</td>
                            <td><div class="actions-cell">
                              <button class="btn btn-sm" data-doc-edit="${escapeHtml(d.id)}">${escapeHtml(t('kbEditDoc', lang))}</button>
                              <button class="btn btn-sm btn-danger" data-doc-del="${escapeHtml(d.id)}">${escapeHtml(t('delete', lang))}</button>
                            </div></td>
                          </tr>
                        `).join('')}
                      </tbody>
                    </table></div>`}
                <div style="border-top:1px solid var(--border);padding-top:14px">
                  <div class="toolbar" style="margin-bottom:6px">
                    <input class="input" id="kbSearchInput" style="flex:1" placeholder="${escapeHtml(t('kbSearchPlaceholder', lang))}" />
                    <button class="btn btn-primary btn-sm" id="kbSearchBtn">${escapeHtml(t('testSearch', lang))}</button>
                  </div>
                  <div id="kbHitsRoot"></div>
                </div>
              `;
            })()}
          </div>
        </div>`}
  `;

  const openKbForm = () => {
    openModal(t('newKb', lang), `
      <form id="kbForm">
        <div class="field"><label>${escapeHtml(t('kbName', lang))}</label><input class="input" name="name" required /></div>
        <div class="field"><label>${escapeHtml(t('kbDescription', lang))}</label><input class="input" name="description" /></div>
        <div class="field"><label>${escapeHtml(t('kbTopK', lang))}</label><input class="input" name="top_k" type="number" min="1" max="20" value="3" /></div>
        <div class="modal-footer">
          <button type="button" class="btn" id="cancelBtn">${escapeHtml(t('cancel', lang))}</button>
          <button type="submit" class="btn btn-primary">${escapeHtml(t('create', lang))}</button>
        </div>
      </form>
    `, (body) => {
      body.querySelector('#cancelBtn').onclick = closeModal;
      body.querySelector('#kbForm').onsubmit = async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const res = await api.post('/api/v1/admin/knowledge-bases', {
            name: String(fd.get('name') || '').trim(),
            description: String(fd.get('description') || '').trim(),
            top_k: Number(fd.get('top_k') || 3),
          });
          selectedKbId = res.knowledge_base.id;
          closeModal();
          await renderKb();
        } catch (err) { showError(err); }
      };
    });
  };

  document.getElementById('newKbBtn')?.addEventListener('click', openKbForm);
  document.getElementById('emptyKbBtn')?.addEventListener('click', openKbForm);
  els.viewRoot.querySelectorAll('button[data-select-kb]').forEach((btn) => {
    btn.onclick = () => { selectedKbId = btn.dataset.selectKb; void renderKb(); };
  });

  document.getElementById('kbUploadInput')?.addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    if (!file || !selectedKbId) return;
    const fd = new FormData();
    fd.append('file', file);
    try {
      await api.post(`/api/v1/admin/knowledge-bases/${encodeURIComponent(selectedKbId)}/docs`, fd);
      toast('Uploaded');
      await renderKb();
    } catch (err) { showError(err); }
  });

  document.getElementById('delKbBtn')?.addEventListener('click', async () => {
    if (!selectedKbId || !confirm(t('confirmDelete', lang))) return;
    try {
      await api.del(`/api/v1/admin/knowledge-bases/${encodeURIComponent(selectedKbId)}`);
      selectedKbId = null;
      await renderKb();
    } catch (err) { showError(err); }
  });

  els.viewRoot.querySelectorAll('button[data-doc-edit]').forEach((btn) => {
    btn.onclick = async () => {
      try {
        const res = await api.get(`/api/v1/admin/knowledge-bases/${encodeURIComponent(selectedKbId)}/docs/${encodeURIComponent(btn.dataset.docEdit)}`);
        const doc = res.doc;
        openModal(doc.filename, `
          <form id="docEditForm">
            <div class="field"><label>Filename</label><input class="input mono" name="filename" value="${escapeHtml(doc.filename)}" required /></div>
            <div class="field"><label>Content (UTF-8)</label><textarea class="textarea mono" name="content" style="min-height:260px"></textarea></div>
            <div class="modal-footer">
              <button type="button" class="btn" id="cancelBtn">${escapeHtml(t('cancel', lang))}</button>
              <button type="submit" class="btn btn-primary">${escapeHtml(t('save', lang))}</button>
            </div>
          </form>
        `, (body) => {
          body.querySelector('textarea[name="content"]').value = doc.content || '';
          body.querySelector('#cancelBtn').onclick = closeModal;
          body.querySelector('#docEditForm').onsubmit = async (e) => {
            e.preventDefault();
            const fd = new FormData(e.target);
            try {
              await api.put(`/api/v1/admin/knowledge-bases/${encodeURIComponent(selectedKbId)}/docs/${encodeURIComponent(doc.id)}`, {
                filename: String(fd.get('filename') || '').trim(),
                content: String(fd.get('content') || ''),
              });
              closeModal();
              toast('Saved');
              await renderKb();
            } catch (err) { showError(err); }
          };
        });
      } catch (err) { showError(err); }
    };
  });

  els.viewRoot.querySelectorAll('button[data-doc-del]').forEach((btn) => {
    btn.onclick = async () => {
      if (!confirm(t('confirmDelete', lang))) return;
      try {
        await api.del(`/api/v1/admin/knowledge-bases/${encodeURIComponent(selectedKbId)}/docs/${encodeURIComponent(btn.dataset.docDel)}`);
        await renderKb();
      } catch (err) { showError(err); }
    };
  });

  document.getElementById('kbSearchBtn')?.addEventListener('click', async () => {
    const q = document.getElementById('kbSearchInput')?.value?.trim();
    const hitsRoot = document.getElementById('kbHitsRoot');
    if (!q || !hitsRoot) return;
    try {
      const res = await api.post(`/api/v1/admin/knowledge-bases/${encodeURIComponent(selectedKbId)}/search`, { query: q });
      const hits = res.hits || [];
      hitsRoot.innerHTML = '';
      if (!hits.length) {
        hitsRoot.textContent = t('kbNoHits', lang);
        return;
      }
      for (const h of hits) {
        const card = document.createElement('div');
        card.className = 'hit-card';
        const head = document.createElement('div');
        head.innerHTML = `<span class="badge badge-primary">${escapeHtml(h.source)}</span> <strong style="margin-left:6px">${escapeHtml(h.title)}</strong> <span class="badge" style="margin-left:6px">score=${escapeHtml(h.score)}</span>`;
        const pre = document.createElement('pre');
        pre.textContent = h.content; // Strict XSS-safe text rendering
        card.appendChild(head);
        card.appendChild(pre);
        hitsRoot.appendChild(card);
      }
    } catch (err) { showError(err); }
  });
}

// ── 5. Devices & GPU Worker View ─────────────────────────────────────

async function renderDevices() {
  const [devsData, rolesData, healthData] = await Promise.all([
    api.get('/api/v1/admin/devices'),
    api.get('/api/v1/admin/roles'),
    api.get('/api/v1/admin/workers/health'),
  ]);
  const devices = devsData.devices || [];
  const roles = rolesData.roles || [];
  const gpu = healthData.local_gpu || {};
  const worker = healthData.worker || {};

  const statusBadge = (st) => {
    if (st === 'online') return `<span class="badge badge-ok"><span class="dot"></span>${escapeHtml(t('online', lang))}</span>`;
    if (st === 'revoked') return `<span class="badge badge-danger"><span class="dot"></span>${escapeHtml(t('revoked', lang))}</span>`;
    return `<span class="badge"><span class="dot"></span>${escapeHtml(t('offline', lang))}</span>`;
  };

  els.viewRoot.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">${escapeHtml(t('devicesTitle', lang))}</h1>
        <p class="page-desc">${escapeHtml(t('devicesDesc', lang))}</p>
      </div>
      <button type="button" class="btn btn-primary" id="newDeviceBtn">${escapeHtml(t('newDevice', lang))}</button>
    </div>

    <div class="stat-grid">
      <div class="card">
        <div class="stat-label">${escapeHtml(t('localGpu', lang))}</div>
        <div class="stat-value" style="font-size:15px">${gpu.available ? escapeHtml(gpu.name) : escapeHtml(gpu.reason || 'Unavailable')}</div>
      </div>
      <div class="card">
        <div class="stat-label">${escapeHtml(t('remoteWorker', lang))}</div>
        <div class="stat-value" style="font-size:15px">${worker.reachable ? `<span class="badge badge-ok">${escapeHtml(worker.model || 'online')}</span>` : `<span class="badge badge-warn">${escapeHtml(worker.error || 'offline')}</span>`}</div>
      </div>
      <div class="card">
        <div class="stat-label">${escapeHtml(t('activeSessions', lang))}</div>
        <div class="stat-value">${escapeHtml(healthData.active_sessions ?? 0)}</div>
      </div>
    </div>
    ${healthData.license_notice ? `<div class="callout callout-danger">${escapeHtml(healthData.license_notice)}</div>` : ''}

    ${devices.length === 0
      ? `<div class="empty-state"><p>${escapeHtml(t('noDevices', lang))}</p><button class="btn btn-primary" id="emptyDeviceBtn">${escapeHtml(t('newDevice', lang))}</button></div>`
      : `<div class="table-wrap"><table>
          <thead><tr>
            <th>${escapeHtml(t('deviceName', lang))}</th>
            <th>${escapeHtml(t('deviceType', lang))}</th>
            <th>Status</th>
            <th>${escapeHtml(t('deviceRole', lang))}</th>
            <th>Token</th>
            <th>Heartbeat</th>
            <th></th>
          </tr></thead>
          <tbody>
            ${devices.map((d) => `
              <tr>
                <td><div style="font-weight:600">${escapeHtml(d.device_name)}</div><div style="font-size:12px;color:var(--text-muted)">${escapeHtml(d.notes || '')}</div></td>
                <td><span class="badge">${escapeHtml(d.device_type)}</span></td>
                <td>${statusBadge(d.status)}</td>
                <td>${escapeHtml(d.role_name || '—')} ${d.pending_role_name ? `<span class="badge badge-warn">→ ${escapeHtml(d.pending_role_name)}</span>` : ''}</td>
                <td class="mono" style="font-size:12px">${d.token_prefix ? `${escapeHtml(d.token_prefix)}…` : '—'}</td>
                <td style="font-size:12px;color:var(--text-muted)">${escapeHtml(formatIsoTime(d.last_heartbeat_at))}</td>
                <td><div class="actions-cell">
                  <button class="btn btn-sm" data-action="role" data-id="${escapeHtml(d.id)}">${escapeHtml(t('pushRole', lang))}</button>
                  <button class="btn btn-sm" data-action="rotate" data-id="${escapeHtml(d.id)}">${escapeHtml(t('rotateToken', lang))}</button>
                  ${d.status === 'revoked' ? '' : `<button class="btn btn-sm btn-danger" data-action="revoke" data-id="${escapeHtml(d.id)}">${escapeHtml(t('revoke', lang))}</button>`}
                  <button class="btn btn-sm btn-danger" data-action="del" data-id="${escapeHtml(d.id)}">${escapeHtml(t('delete', lang))}</button>
                </div></td>
              </tr>
            `).join('')}
          </tbody>
        </table></div>`}
  `;

  const showTokenOnceModal = (token, roleId = '') => {
    const curl = buildCurlHeartbeat(location.origin, token, roleId);
    openModal(t('tokenOnceTitle', lang), `
      <div class="callout callout-warn">${escapeHtml(t('tokenOnceHint', lang))}</div>
      <div class="code-box" id="onceTokenBox">${escapeHtml(token)}</div>
      <div style="margin:10px 0 12px"><button class="btn btn-primary btn-sm" id="copyTokenBtn">${escapeHtml(t('copyToken', lang))}</button></div>
      <div class="field"><label>curl heartbeat</label><div class="code-box">${escapeHtml(curl)}</div></div>
    `, (body) => {
      body.querySelector('#copyTokenBtn').onclick = async () => {
        try {
          await navigator.clipboard.writeText(token);
          toast(t('copied', lang));
        } catch {
          toast(token);
        }
      };
    });
  };

  const openDeviceCreate = () => {
    const roleOpts = roles.map((r) => `<option value="${escapeHtml(r.id)}">${escapeHtml(r.name)}</option>`).join('');
    openModal(t('newDevice', lang), `
      <form id="devForm">
        <div class="field"><label>${escapeHtml(t('deviceName', lang))}</label><input class="input" name="device_name" required placeholder="展厅屏 A1" /></div>
        <div class="form-row">
          <div class="field"><label>${escapeHtml(t('deviceType', lang))}</label>
            <select class="select" name="device_type">
              <option value="web_kiosk">web_kiosk</option>
              <option value="display_screen">display_screen</option>
              <option value="android">android</option>
              <option value="desktop">desktop</option>
              <option value="custom">custom</option>
            </select>
          </div>
          <div class="field"><label>${escapeHtml(t('deviceRole', lang))}</label><select class="select" name="role_id">${roleOpts}</select></div>
        </div>
        <div class="field"><label>${escapeHtml(t('deviceNotes', lang))}</label><input class="input" name="notes" /></div>
        <div class="modal-footer">
          <button type="button" class="btn" id="cancelBtn">${escapeHtml(t('cancel', lang))}</button>
          <button type="submit" class="btn btn-primary">${escapeHtml(t('create', lang))}</button>
        </div>
      </form>
    `, (body) => {
      body.querySelector('#cancelBtn').onclick = closeModal;
      body.querySelector('#devForm').onsubmit = async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const res = await api.post('/api/v1/admin/devices', {
            device_name: String(fd.get('device_name') || '').trim(),
            device_type: String(fd.get('device_type') || 'web_kiosk'),
            role_id: String(fd.get('role_id') || '') || null,
            notes: String(fd.get('notes') || '').trim(),
          });
          await renderDevices();
          showTokenOnceModal(res.device_token, res.device.role_id || '');
        } catch (err) { showError(err); }
      };
    });
  };

  document.getElementById('newDeviceBtn')?.addEventListener('click', openDeviceCreate);
  document.getElementById('emptyDeviceBtn')?.addEventListener('click', openDeviceCreate);

  els.viewRoot.querySelectorAll('button[data-action]').forEach((btn) => {
    btn.onclick = async () => {
      const dev = devices.find((x) => x.id === btn.dataset.id);
      if (!dev) return;
      try {
        if (btn.dataset.action === 'rotate') {
          const res = await api.post(`/api/v1/admin/devices/${encodeURIComponent(dev.id)}/rotate-token`, {});
          await renderDevices();
          showTokenOnceModal(res.device_token, dev.role_id || '');
        } else if (btn.dataset.action === 'revoke' && confirm(t('revoke', lang) + '?')) {
          await api.post(`/api/v1/admin/devices/${encodeURIComponent(dev.id)}/revoke`, {});
          await renderDevices();
        } else if (btn.dataset.action === 'del' && confirm(t('confirmDelete', lang))) {
          await api.del(`/api/v1/admin/devices/${encodeURIComponent(dev.id)}`);
          await renderDevices();
        } else if (btn.dataset.action === 'role') {
          const roleOpts = roles.map((r) => `<option value="${escapeHtml(r.id)}" ${dev.role_id === r.id ? 'selected' : ''}>${escapeHtml(r.name)}</option>`).join('');
          openModal(t('pushRole', lang), `
            <form id="pushRoleForm">
              <div class="field"><label>${escapeHtml(t('deviceRole', lang))}</label><select class="select" name="role_id">${roleOpts}</select></div>
              <div class="modal-footer">
                <button type="button" class="btn" id="cancelBtn">${escapeHtml(t('cancel', lang))}</button>
                <button type="submit" class="btn btn-primary">${escapeHtml(t('save', lang))}</button>
              </div>
            </form>
          `, (body) => {
            body.querySelector('#cancelBtn').onclick = closeModal;
            body.querySelector('#pushRoleForm').onsubmit = async (e) => {
              e.preventDefault();
              const fd = new FormData(e.target);
              await api.post(`/api/v1/admin/devices/${encodeURIComponent(dev.id)}/role`, { role_id: String(fd.get('role_id')) });
              closeModal();
              await renderDevices();
            };
          });
        }
      } catch (err) { showError(err); }
    };
  });
}

// ── 6. Settings View ─────────────────────────────────────────────────

async function renderSettings() {
  const data = await api.get('/api/v1/admin/settings');
  const rt = data.runtime || {};
  els.viewRoot.innerHTML = `
    <div class="page-header">
      <div>
        <h1 class="page-title">${escapeHtml(t('settingsTitle', lang))}</h1>
        <p class="page-desc">${escapeHtml(t('settingsDesc', lang))}</p>
      </div>
      <span class="badge ${rt.has_llm_key ? 'badge-ok' : 'badge-warn'}">${escapeHtml(rt.has_llm_key ? t('keyConfigured', lang) : t('keyNotConfigured', lang))}</span>
    </div>
    <div class="callout callout-warn">${escapeHtml(t('settingsKeyRedline', lang))}</div>
    <div class="card" style="max-width:640px">
      <form id="settingsForm">
        <div class="field"><label>${escapeHtml(t('llmBaseUrl', lang))}</label><input class="input" name="runtime.llm_base_url" value="${escapeHtml(rt.llm_base_url || '')}" /></div>
        <div class="field"><label>${escapeHtml(t('llmModel', lang))}</label><input class="input" name="runtime.llm_model" value="${escapeHtml(rt.llm_model || '')}" /></div>
        <div class="field"><label>${escapeHtml(t('llmApiKey', lang))}</label><input class="input" type="password" name="api_key" placeholder="sk-... (memory only)" autocomplete="off" /></div>
        <div class="form-row">
          <div class="field"><label>${escapeHtml(t('ttsProvider', lang))}</label>
            <select class="select" name="runtime.tts_provider">
              <option value="edge_tts" ${rt.tts_provider === 'edge_tts' ? 'selected' : ''}>edge_tts</option>
              <option value="openai_tts" ${rt.tts_provider === 'openai_tts' ? 'selected' : ''}>openai_tts</option>
              <option value="off" ${rt.tts_provider === 'off' ? 'selected' : ''}>off</option>
            </select>
          </div>
          <div class="field"><label>${escapeHtml(t('defaultAvatar', lang))}</label><input class="input" name="runtime.default_avatar" value="${escapeHtml(rt.default_avatar || 'female')}" /></div>
        </div>
        <button type="submit" class="btn btn-primary">${escapeHtml(t('saveSettings', lang))}</button>
      </form>
    </div>
  `;

  document.getElementById('settingsForm').onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      'runtime.llm_base_url': String(fd.get('runtime.llm_base_url') || '').trim(),
      'runtime.llm_model': String(fd.get('runtime.llm_model') || '').trim(),
      'runtime.tts_provider': String(fd.get('runtime.tts_provider') || 'edge_tts'),
      'runtime.default_avatar': String(fd.get('runtime.default_avatar') || 'female').trim(),
      'ui.lang': lang,
    };
    const key = String(fd.get('api_key') || '').trim();
    if (key) payload.api_key = key;
    try {
      await api.put('/api/v1/admin/settings', payload);
      toast('Saved (API key memory-only)');
      await renderSettings();
    } catch (err) { showError(err); }
  };
}

// ── Bootstrap ────────────────────────────────────────────────────────

async function bootstrap() {
  authState = await api.get('/api/v1/auth/state', { skipAuthRedirect: true });
  if (authState.auth_mode === 'on') {
    if (authState.setup_required) {
      location.href = '/setup';
      return;
    }
    if (!authState.authenticated) {
      location.href = '/admin/login';
      return;
    }
    api.setCsrfToken(authState.csrf_token || '');
  }
  runtimeStatus = await api.get('/api/v1/status', { skipAuthRedirect: true }).catch(() => ({}));

  els.langZhBtn.onclick = () => { lang = setLang('zh'); updateChrome(); void switchView(currentView); };
  els.langEnBtn.onclick = () => { lang = setLang('en'); updateChrome(); void switchView(currentView); };
  els.logoutBtn.onclick = async () => {
    try {
      await api.post('/api/v1/auth/logout', {});
    } catch { /* ignore */ }
    location.href = '/admin/login';
  };
  els.sidebarNav.querySelectorAll('button[data-view]').forEach((btn) => {
    btn.onclick = () => void switchView(btn.dataset.view);
  });

  const hashView = location.hash.replace('#', '');
  const validViews = new Set(['roles', 'avatars', 'voices', 'kb', 'devices', 'settings']);
  currentView = validViews.has(hashView) ? hashView : 'roles';
  updateChrome();
  await switchView(currentView);
}

bootstrap().catch((err) => {
  showError(err);
});
