/**
 * TalkAlive Studio — Slim ES Module Router Shell, Sidebar Chrome & Dialog Coordinator (?v=43).
 * View logic lives under /admin/static/views/{roles,avatars,kb,devices,shared}.js,
 * /admin/static/models.js, and /admin/static/role-workbench.js.
 */

import {
  createApiClient,
  escapeHtml,
} from '/admin/static/api.js?v=43';
import { getLang, setLang, t } from '/admin/static/i18n.js?v=43';
import { renderModelsHub } from '/admin/static/models.js?v=43';
import { renderRoleWorkbench } from '/admin/static/role-workbench.js?v=43';
import { renderRoles } from '/admin/static/views/roles.js?v=43';
import { cleanupAvatarsView, renderAvatars } from '/admin/static/views/avatars.js?v=43';
import { renderKb, resetKbSelection } from '/admin/static/views/kb.js?v=43';
import { renderDevices } from '/admin/static/views/devices.js?v=43';

let lang = getLang();
let currentView = 'roles';
let currentFullHash = '#roles';
let navGen = 0;
let authState = null;
let runtimeStatus = null;

const api = createApiClient({
  onUnauthorized: () => {
    void promptAdminToken().then((ok) => {
      if (ok) void switchView(currentView);
    });
  },
});

let tokenPromptPromise = null;

const els = {
  brandSub: document.getElementById('brandSub'),
  runtimeModeBadge: document.getElementById('runtimeModeBadge'),
  runtimeModeText: document.getElementById('runtimeModeText'),
  langZhBtn: document.getElementById('langZhBtn'),
  langEnBtn: document.getElementById('langEnBtn'),
  navTestPage: document.getElementById('navTestPage'),
  navGroupWorkspace: document.getElementById('navGroupWorkspace'),
  navGroupIntegrations: document.getElementById('navGroupIntegrations'),
  navRoles: document.getElementById('navRoles'),
  navAvatars: document.getElementById('navAvatars'),
  navKb: document.getElementById('navKb'),
  navModels: document.getElementById('navModels'),
  navDevices: document.getElementById('navDevices'),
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

function closeDrawer() {
  els.modalRoot.innerHTML = '';
}

function openDrawer(title, bodyHtml, onMount = () => {}) {
  els.modalRoot.innerHTML = `
    <div class="drawer-backdrop" id="drawerBackdrop">
      <aside class="drawer-panel" role="dialog" aria-modal="true">
        <div class="drawer-head">
          <h3>${escapeHtml(title)}</h3>
          <button type="button" class="plp-icon-btn" id="drawerCloseBtn" aria-label="${escapeHtml(t('close', lang))}">✕</button>
        </div>
        <div class="drawer-body" id="drawerBody">${bodyHtml}</div>
      </aside>
    </div>
  `;
  const onEsc = (e) => {
    if (e.key === 'Escape') {
      document.removeEventListener('keydown', onEsc);
      closeDrawer();
    }
  };
  const closeAndCleanup = () => {
    document.removeEventListener('keydown', onEsc);
    closeDrawer();
  };
  document.getElementById('drawerCloseBtn').onclick = closeAndCleanup;
  document.getElementById('drawerBackdrop').onclick = (e) => {
    if (e.target.id === 'drawerBackdrop') closeAndCleanup();
  };
  document.addEventListener('keydown', onEsc);
  onMount(document.getElementById('drawerBody'));
}

let activePopoverEl = null;

function closePopoverMenu() {
  if (activePopoverEl) {
    activePopoverEl.remove();
    activePopoverEl = null;
  }
  document.removeEventListener('click', onGlobalPopoverClick);
  document.removeEventListener('keydown', onGlobalPopoverKey);
}

function onGlobalPopoverClick(e) {
  if (activePopoverEl && !activePopoverEl.contains(e.target) && !e.target.closest('[data-popover-trigger]')) {
    closePopoverMenu();
  }
}

function onGlobalPopoverKey(e) {
  if (e.key === 'Escape') closePopoverMenu();
}

function openPopoverMenu(triggerBtn, items) {
  const alreadySame = activePopoverEl && activePopoverEl.dataset.triggerRef === triggerBtn.dataset.popoverTrigger;
  closePopoverMenu();
  if (alreadySame) return;

  const menu = document.createElement('div');
  menu.className = 'mc-popover-menu';
  menu.setAttribute('role', 'menu');
  menu.dataset.triggerRef = triggerBtn.dataset.popoverTrigger || '';
  menu.innerHTML = items.map((it, idx) => {
    if (it.sep) return '<div class="mc-menu-sep" role="separator"></div>';
    const idAttr = it.id ? ` id="${escapeHtml(it.id)}"` : '';
    const dataAttr = it.dataAttr ? ` ${it.dataAttr}` : '';
    return `<button type="button" class="mc-menu-item${it.danger ? ' is-danger' : ''}" role="menuitem" data-pop-idx="${idx}"${idAttr}${dataAttr}${it.disabled ? ' disabled' : ''}>${escapeHtml(it.label)}</button>`;
  }).join('');
  document.body.appendChild(menu);
  activePopoverEl = menu;

  menu.querySelectorAll('button[data-pop-idx]').forEach((b) => {
    const it = items[Number(b.dataset.popIdx)];
    b.onclick = () => {
      closePopoverMenu();
      it?.onClick?.();
    };
  });

  const rect = triggerBtn.getBoundingClientRect();
  const mr = menu.getBoundingClientRect();
  const top = (rect.bottom + 6 + mr.height > window.innerHeight - 12)
    ? Math.max(12, rect.top - mr.height - 6)
    : rect.bottom + 6;
  const left = Math.max(12, Math.min(window.innerWidth - mr.width - 12, rect.right - mr.width));
  menu.style.top = `${top}px`;
  menu.style.left = `${left}px`;

  setTimeout(() => {
    document.addEventListener('click', onGlobalPopoverClick);
    document.addEventListener('keydown', onGlobalPopoverKey);
  }, 0);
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

function confirmDialog(message, { title = '', danger = false } = {}) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (val) => {
      if (settled) return;
      settled = true;
      closeModal();
      resolve(val);
    };
    const heading = title || (lang === 'en' ? 'Confirm' : '确认操作');
    openModal(heading, `
      <p style="margin:6px 0 18px;font-size:13.5px;color:var(--body-strong)">${escapeHtml(message)}</p>
      <div class="modal-footer">
        <button type="button" class="btn" id="dlgCancel">${escapeHtml(t('cancel', lang))}</button>
        <button type="button" class="btn ${danger ? 'btn-danger' : 'btn-primary'}" id="dlgOk">${escapeHtml(lang === 'en' ? 'Confirm' : '确定')}</button>
      </div>
    `, (body) => {
      body.querySelector('#dlgCancel').onclick = () => finish(false);
      body.querySelector('#dlgOk').onclick = () => finish(true);
      document.getElementById('modalCloseBtn').onclick = () => finish(false);
      document.getElementById('modalBackdrop').onclick = (e) => {
        if (e.target.id === 'modalBackdrop') finish(false);
      };
    });
  });
}

function promptDialog(label, initialValue = '') {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (val) => {
      if (settled) return;
      settled = true;
      closeModal();
      resolve(val);
    };
    openModal(label, `
      <form id="dlgPromptForm">
        <div class="field"><input class="input" id="dlgPromptInput" value="${escapeHtml(initialValue)}" required /></div>
        <div class="modal-footer">
          <button type="button" class="btn" id="dlgCancel">${escapeHtml(t('cancel', lang))}</button>
          <button type="submit" class="btn btn-primary">${escapeHtml(t('save', lang))}</button>
        </div>
      </form>
    `, (body) => {
      const input = body.querySelector('#dlgPromptInput');
      setTimeout(() => { input.focus(); input.select(); }, 0);
      body.querySelector('#dlgCancel').onclick = () => finish(null);
      document.getElementById('modalCloseBtn').onclick = () => finish(null);
      document.getElementById('modalBackdrop').onclick = (e) => {
        if (e.target.id === 'modalBackdrop') finish(null);
      };
      body.querySelector('#dlgPromptForm').onsubmit = (e) => {
        e.preventDefault();
        finish(input.value);
      };
    });
  });
}

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !tokenPromptPromise && els.modalRoot.innerHTML.trim()) {
    closeModal();
  }
});

function setNavLabel(el, text) {
  if (!el) return;
  const label = el.querySelector('.nav-label');
  if (label) label.textContent = text;
  else el.textContent = text;
}

function updateChrome() {
  document.documentElement.lang = lang === 'en' ? 'en' : 'zh-CN';
  els.brandSub.textContent = t('brandSub', lang);
  els.navTestPage.textContent = t('navTestPage', lang);
  if (els.navGroupWorkspace) els.navGroupWorkspace.textContent = t('navGroupWorkspace', lang);
  if (els.navGroupIntegrations) els.navGroupIntegrations.textContent = t('navGroupIntegrations', lang);
  setNavLabel(els.navRoles, t('navRoles', lang));
  setNavLabel(els.navAvatars, t('navAvatars', lang));
  setNavLabel(els.navKb, t('navKb', lang));
  setNavLabel(els.navModels, t('navModels', lang));
  setNavLabel(els.navDevices, t('navDevices', lang));
  els.langZhBtn.classList.toggle('active', lang === 'zh');
  els.langEnBtn.classList.toggle('active', lang === 'en');

  if (!runtimeStatus) {
    els.runtimeModeBadge.className = 'runtime-status';
    els.runtimeModeBadge.title = t('modeChecking', lang);
    els.runtimeModeText.textContent = t('modeChecking', lang);
  } else {
    const rm = runtimeStatus?.runtime_mode || { mode: 'mock', badge_zh: t('modeMock', 'zh'), badge_en: t('modeMock', 'en') };
    const isGpu = rm.mode === 'gpu';
    els.runtimeModeBadge.className = `runtime-status ${isGpu ? 'badge-ok' : 'badge-warn'}`;
    els.runtimeModeBadge.title = lang === 'en' ? (rm.badge_en || t('modeMock', 'en')) : (rm.badge_zh || t('modeMock', 'zh'));
    els.runtimeModeText.textContent = isGpu
      ? (lang === 'en' ? 'GPU Ready' : 'GPU 就绪')
      : t('modeMock', lang);
  }
  const activeNavKey = currentView.startsWith('models')
    ? 'models'
    : (currentView.startsWith('roles/') ? 'roles' : currentView);
  for (const btn of els.sidebarNav.querySelectorAll('button[data-view]')) {
    btn.classList.toggle('active', btn.dataset.view === activeNavKey);
  }
}

export function normalizeRoute(rawRoute) {
  const clean = String(rawRoute || '').replace(/^#/, '').trim();
  if (!clean) return 'roles';
  if (clean === 'knowledge' || clean.startsWith('knowledge/')) {
    return 'kb';
  }
  if (clean === 'voices' || clean.startsWith('voices/')) {
    return 'roles';
  }
  if (clean.startsWith('providers-')) {
    return `models/${clean.slice('providers-'.length)}`;
  }
  return clean;
}

function makeModuleCtx(gen = navGen) {
  return {
    api,
    viewRoot: els.viewRoot,
    modalRoot: els.modalRoot,
    getLang: () => lang,
    getRuntimeStatus: () => runtimeStatus,
    isStale: () => gen !== navGen,
    openModal,
    closeModal,
    openDrawer,
    closeDrawer,
    openPopoverMenu,
    closePopoverMenu,
    confirmDialog,
    promptDialog,
    toast,
    showError,
    onRouteChange: (route) => void switchView(route),
  };
}

async function switchView(rawView) {
  closePopoverMenu();
  cleanupAvatarsView();
  const gen = ++navGen;
  const isStale = () => gen !== navGen;
  const rawClean = String(rawView || '').replace(/^#/, '').trim();
  const qIdx = rawClean.indexOf('?');
  const pathPart = qIdx >= 0 ? rawClean.slice(0, qIdx) : rawClean;
  const queryPart = qIdx >= 0 ? rawClean.slice(qIdx + 1) : '';
  const queryParams = new URLSearchParams(queryPart);
  const view = normalizeRoute(pathPart);
  if (view !== 'kb' && currentView === 'kb') {
    resetKbSelection();
  }
  currentView = view;
  const nextHash = queryPart ? `#${view}?${queryPart}` : `#${view}`;
  currentFullHash = nextHash;
  if (location.hash !== nextHash) {
    history.replaceState(null, '', nextHash);
  }
  updateChrome();
  const ctx = makeModuleCtx(gen);
  try {
    if (view === 'roles') {
      await renderRoles(ctx, {
        createNew: queryParams.get('new') === '1',
        presetAvatarId: queryParams.get('avatar') || '',
      });
    } else if (view.startsWith('roles/')) {
      await renderRoleWorkbench(ctx, decodeURIComponent(view.slice('roles/'.length)));
    } else if (view === 'models') {
      await renderModelsHub(ctx, 'llm');
    } else if (view.startsWith('models/')) {
      await renderModelsHub(ctx, view.slice('models/'.length));
    } else if (view === 'avatars') {
      await renderAvatars(ctx, { openId: queryParams.get('id') || '', initialTab: queryParams.get('tab') || '' });
    } else if (view === 'kb') {
      await renderKb(ctx);
    } else if (view === 'devices') {
      await renderDevices(ctx);
    } else if (view === 'settings') {
      await renderSettings();
    } else {
      await renderRoles(ctx);
    }
  } catch (err) {
    if (isStale()) return;
    showError(err);
    els.viewRoot.innerHTML = `<div class="callout callout-danger">${escapeHtml(err?.message || String(err))}</div>`;
  }
}

// ── Settings View (direct #settings route preserved) ─────────────────

async function renderSettings() {
  const myGen = navGen;
  const isStale = () => myGen !== navGen;
  const data = await api.get('/api/v1/admin/settings');
  if (isStale()) return;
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
    <div style="max-width:640px">
      <form id="settingsForm">
        <div class="field"><label>${escapeHtml(t('llmBaseUrl', lang))}</label><input class="input" name="runtime.llm_base_url" value="${escapeHtml(rt.llm_base_url || '')}" /></div>
        <div class="field"><label>${escapeHtml(t('llmModel', lang))}</label><input class="input" name="runtime.llm_model" value="${escapeHtml(rt.llm_model || '')}" /></div>
        <div class="field"><label>${escapeHtml(t('llmApiKey', lang))}</label><input class="input" type="password" name="api_key" placeholder="sk-... (memory only)" autocomplete="off" /></div>
        <div class="form-row">
          <div class="field"><label>${escapeHtml(t('ttsProvider', lang))}</label>
            <select class="select" name="runtime.tts_provider">
              <option value="edge_tts" ${rt.tts_provider === 'edge_tts' ? 'selected' : ''}>edge_tts</option>
              <option value="kokoro_local" ${rt.tts_provider === 'kokoro_local' ? 'selected' : ''}>kokoro_local</option>
              <option value="openai_tts" ${rt.tts_provider === 'openai_tts' ? 'selected' : ''}>openai_tts</option>
              <option value="f5_tts" ${rt.tts_provider === 'f5_tts' ? 'selected' : ''}>f5_tts</option>
              <option value="qwen3_tts" ${rt.tts_provider === 'qwen3_tts' ? 'selected' : ''}>qwen3_tts</option>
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

// ── Optional Single-Token Modal & Bootstrap ──────────────────────────

function promptAdminToken() {
  if (tokenPromptPromise) return tokenPromptPromise;
  tokenPromptPromise = new Promise((resolve) => {
    openModal(t('tokenPromptTitle', lang), `
      <form id="adminTokenForm">
        <p style="margin:0 0 12px;font-size:13.5px;color:var(--body-strong)">${escapeHtml(t('tokenPromptDesc', lang))}</p>
        <div class="field">
          <input class="input mono" type="password" id="adminTokenInput" placeholder="${escapeHtml(t('tokenPlaceholder', lang))}" autocomplete="off" required />
        </div>
        <div id="adminTokenErr" class="hidden" style="margin:6px 0 10px;font-size:12.5px;color:var(--danger,#b91c1c)"></div>
        <div class="modal-footer">
          <button type="submit" class="btn btn-primary">${escapeHtml(t('tokenSubmit', lang))}</button>
        </div>
      </form>
    `, (body) => {
      const closeBtn = document.getElementById('modalCloseBtn');
      const backdrop = document.getElementById('modalBackdrop');
      if (closeBtn) closeBtn.classList.add('hidden');
      if (backdrop) backdrop.onclick = () => {};
      const input = body.querySelector('#adminTokenInput');
      const errBox = body.querySelector('#adminTokenErr');
      setTimeout(() => input.focus(), 0);
      body.querySelector('#adminTokenForm').onsubmit = async (e) => {
        e.preventDefault();
        const candidate = String(input.value || '').trim();
        api.setAdminToken(candidate);
        try {
          const check = await api.get('/api/v1/admin/status', { skipAuthRedirect: true });
          if (check && check.authorized) {
            closeModal();
            tokenPromptPromise = null;
            resolve(true);
            return;
          }
        } catch { /* show invalid */ }
        api.setAdminToken('');
        errBox.textContent = t('tokenInvalid', lang);
        errBox.classList.remove('hidden');
        input.focus();
        input.select();
      };
    });
  });
  return tokenPromptPromise;
}

async function bootstrap() {
  authState = await api.get('/api/v1/admin/status', { skipAuthRedirect: true });
  if (authState.auth_mode === 'token' && !authState.authorized) {
    await promptAdminToken();
    authState = { auth_mode: 'token', authorized: true };
  }
  runtimeStatus = await api.get('/api/v1/status', { skipAuthRedirect: true }).catch(() => ({}));

  els.langZhBtn.onclick = () => { lang = setLang('zh'); updateChrome(); void switchView(currentView); };
  els.langEnBtn.onclick = () => { lang = setLang('en'); updateChrome(); void switchView(currentView); };
  els.sidebarNav.querySelectorAll('button[data-view]').forEach((btn) => {
    btn.onclick = () => void switchView(btn.dataset.view);
  });

  window.addEventListener('hashchange', () => {
    const rawHash = location.hash || '#roles';
    if (rawHash !== currentFullHash) void switchView(rawHash);
  });

  await switchView(location.hash || 'roles');
}

if (typeof document !== 'undefined' && els.viewRoot) {
  bootstrap().catch((err) => {
    showError(err);
  });
}
