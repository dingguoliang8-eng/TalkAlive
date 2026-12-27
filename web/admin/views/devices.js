/**
 * Devices, GPU Worker Health & Online Sessions Management View (#devices) (?v=43).
 */

import {
  buildCurlHeartbeat,
  buildRoleSelectOptionsHtml,
  escapeHtml,
  getAvatarDisplayName,
} from '/admin/static/api.js?v=43';
import { t } from '/admin/static/i18n.js?v=43';
import {
  DEFAULT_PAGE_SIZE,
  bindPaginationEvents,
  clampPage,
  paginateItems,
  renderPaginationHtml,
  shouldShowTableChrome,
} from '/admin/static/pagination.js?v=43';
import {
  SEARCH_ICON_13,
  formatClockTime,
  formatGpuMemGb,
  formatGpuShortName,
  formatIdleDuration,
  formatShortTime,
  formatWorkerHostPort,
  localizeSeedText,
} from '/admin/static/views/shared.js?v=43';

const DEV_TYPE_LABELS = {
  display_screen: { zh: '展厅大屏', en: 'Display Screen' },
  web_kiosk: { zh: '网页终端', en: 'Web Kiosk' },
  desktop: { zh: '桌面端', en: 'Desktop' },
  android: { zh: 'Android', en: 'Android' },
  custom: { zh: '自定义', en: 'Custom' },
};

let devPage = 1;
let devPageSize = DEFAULT_PAGE_SIZE;
let devFilter = 'all';
let devSearch = '';
let devSnippetOpen = false;
let devSnippetLang = 'curl';
let devRefreshedAt = '';
let devSessionsOpen = null; // null = auto (open when sessions > 0)

export function buildHeartbeatSnippet(origin, langKey) {
  const url = `${origin}/api/v1/device/heartbeat`;
  if (langKey === 'js') {
    return `await fetch("${url}", {\n  method: "POST",\n  headers: {\n    "Authorization": "Bearer <YOUR_DEVICE_TOKEN>",\n    "Content-Type": "application/json",\n  },\n  body: JSON.stringify({ client_version: "1.0.0" }),\n});`;
  }
  if (langKey === 'py') {
    return `import requests\n\nrequests.post(\n    "${url}",\n    headers={"Authorization": "Bearer <YOUR_DEVICE_TOKEN>"},\n    json={"client_version": "1.0.0"},\n    timeout=10,\n)`;
  }
  return buildCurlHeartbeat(origin, '<YOUR_DEVICE_TOKEN>');
}

export async function renderDevices(ctx) {
  const {
    api,
    viewRoot,
    getLang,
    isStale = () => false,
    openModal,
    closeModal,
    openPopoverMenu,
    closePopoverMenu,
    confirmDialog,
    toast,
    showError,
  } = ctx;

  closePopoverMenu();
  const lang = getLang();
  const en = lang === 'en';
  const [devsData, rolesData, healthData, sessionsData] = await Promise.all([
    api.get('/api/v1/admin/devices'),
    api.get('/api/v1/admin/roles'),
    api.get('/api/v1/admin/workers/health'),
    api.listAdminSessions().catch(() => ({ sessions: [], total: 0, max_sessions: 0, idle_ttl_s: 0 })),
  ]);
  if (isStale()) return;

  devRefreshedAt = formatClockTime(new Date());
  const devices = devsData.devices || [];
  const roles = rolesData.roles || [];
  let sessionsPayload = sessionsData || { sessions: [], total: 0, max_sessions: 0, idle_ttl_s: 0 };
  let sessionsList = Array.isArray(sessionsPayload.sessions) ? sessionsPayload.sessions : [];
  const gpu = healthData.accelerator || healthData.local_gpu || {};
  const worker = healthData.worker || {};
  const rtMode = healthData.runtime_mode || {};
  const modeStr = String(rtMode.mode || (gpu.available ? 'gpu' : 'mock'));
  const backendLabel = String(healthData.backend || rtMode.effective_backend || 'mock');
  let activeSessions = Number(sessionsPayload.total ?? healthData.active_sessions ?? sessionsList.length ?? 0);

  if (devSessionsOpen === null) {
    devSessionsOpen = activeSessions > 0;
  }

  const onlineCnt = devices.filter((d) => d.status === 'online').length;
  const offlineCnt = devices.filter((d) => d.status === 'offline').length;
  const revokedCnt = devices.filter((d) => d.status === 'revoked').length;
  const latestHbIso = devices
    .map((d) => d.last_heartbeat_at)
    .filter(Boolean)
    .sort()
    .slice(-1)[0] || '';

  const gpuShort = gpu.available ? formatGpuShortName(gpu.name) : (en ? 'Unavailable' : '不可用');
  const gpuMemText = gpu.memory_total_mb ? formatGpuMemGb(gpu.memory_total_mb) : '';
  const gpuBackendTag = gpu.backend ? String(gpu.backend).toUpperCase() : '';
  const isUnifiedMem = gpu.backend === 'mps';
  const gpuSub = gpu.available
    ? [
        gpuBackendTag,
        gpuMemText ? (isUnifiedMem ? (en ? `${gpuMemText} Unified` : `${gpuMemText} 统一内存`) : (en ? `${gpuMemText} VRAM` : `${gpuMemText} 显存`)) : '',
        gpu.driver_version && gpu.backend === 'cuda' ? (en ? `Driver ${gpu.driver_version}` : `驱动 ${gpu.driver_version}`) : (gpu.driver_version && gpu.driver_version.toLowerCase() !== gpuBackendTag.toLowerCase() ? gpu.driver_version : ''),
      ].filter(Boolean).join(' · ')
    : (gpu.reason || (en ? 'CPU fallback mode' : '当前无可用 GPU 加速器'));

  const workerTitle = worker.reachable ? (worker.model || 'online') : (modeStr === 'mock' ? 'mock' : (en ? 'offline' : '离线'));
  const workerHost = formatWorkerHostPort(worker.url);
  const workerSub = worker.reachable
    ? [workerHost, worker.status_code ? `HTTP ${worker.status_code}` : '', en ? `${worker.active_sessions ?? 0} active` : `${worker.active_sessions ?? 0} 活跃`].filter(Boolean).join(' · ')
    : (worker.error || (en ? 'Not reachable' : '未连接'));

  const devSub = devices.length === 0
    ? (en ? 'No terminals registered yet' : '尚未注册测试终端')
    : (latestHbIso
      ? (en ? `Last heartbeat ${formatShortTime(latestHbIso)}` : `在线终端 · 最近心跳 ${formatShortTime(latestHbIso)}`)
      : (en ? 'Waiting for first heartbeat' : '在线终端 · 等待首次心跳'));

  const statusBadge = (st) => {
    if (st === 'online') return `<span class="plp-pill"><span class="plp-dot plp-dot-ok" aria-hidden="true"></span>${escapeHtml(t('online', lang))}</span>`;
    if (st === 'revoked') return `<span class="plp-pill plp-pill-danger"><span class="plp-dot plp-dot-danger" aria-hidden="true"></span>${escapeHtml(t('revoked', lang))}</span>`;
    return `<span class="plp-pill plp-pill-muted"><span class="plp-dot" aria-hidden="true"></span>${escapeHtml(t('offline', lang))}</span>`;
  };

  const hasLicenseNotice = Boolean(healthData.license_notice);

  viewRoot.innerHTML = `
    <div class="plp-page-header">
      <div>
        <h1 class="page-title">${escapeHtml(t('devicesTitle', lang))}</h1>
        <p class="page-desc">${escapeHtml(t('devicesDesc', lang))}</p>
      </div>
      <div class="plp-header-actions">
        <span class="plp-sync-time">${escapeHtml(en ? `Updated ${devRefreshedAt}` : `${devRefreshedAt} 已刷新`)}</span>
        <button type="button" class="btn btn-sm" id="refreshDevicesBtn">↻ ${escapeHtml(en ? 'Refresh' : '刷新')}</button>
        <button type="button" class="btn btn-primary" id="newDeviceBtn">${escapeHtml(t('newDevice', lang))}</button>
      </div>
    </div>

    <div class="kpi-grid-4">
      <div class="kpi-card">
        <div class="kpi-top"><span class="kpi-label">${escapeHtml(en ? 'Local GPU' : '本机 GPU')}</span><span class="plp-dot ${gpu.available ? 'plp-dot-ok' : ''}" aria-hidden="true"></span></div>
        <div class="kpi-card-value" title="${escapeHtml(gpu.name || gpuShort)}">${escapeHtml(gpuShort)}</div>
        <div class="kpi-sub" title="${escapeHtml(gpuSub)}">${escapeHtml(gpuSub || '—')}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-top"><span class="kpi-label">${escapeHtml(en ? 'Inference Worker' : '推理 Worker')}</span><span class="plp-dot ${worker.reachable ? 'plp-dot-ok' : (modeStr === 'mock' ? 'plp-dot-warn' : 'plp-dot-danger')}" aria-hidden="true"></span></div>
        <div class="kpi-card-value mono" title="${escapeHtml(workerTitle)}">${escapeHtml(workerTitle)}</div>
        <div class="kpi-sub" title="${escapeHtml(workerSub)}">${escapeHtml(workerSub || '—')}</div>
      </div>
      <button type="button" class="kpi-card kpi-card-clickable ${devSessionsOpen ? 'is-open' : ''}" id="activeSessionsKpiCard" aria-expanded="${devSessionsOpen ? 'true' : 'false'}" aria-controls="devSessionsPanel">
        <div class="kpi-top"><span class="kpi-label">${escapeHtml(t('activeSessions', lang))}</span><span class="plp-dot ${activeSessions > 0 || worker.reachable || modeStr === 'gpu' ? 'plp-dot-ok' : ''}" aria-hidden="true"></span></div>
        <div class="kpi-card-value" id="activeSessionsKpiVal">${escapeHtml(activeSessions)}</div>
        <div class="kpi-sub">${escapeHtml(en ? `Mode ${modeStr} · Manage sessions ▾` : `模式 ${modeStr} · 点击管理会话 ▾`)}</div>
      </button>
      <div class="kpi-card">
        <div class="kpi-top"><span class="kpi-label">${escapeHtml(en ? 'Terminals' : '接入终端')}</span><span class="plp-dot ${onlineCnt > 0 ? 'plp-dot-ok' : ''}" aria-hidden="true"></span></div>
        <div class="kpi-card-value">${escapeHtml(`${onlineCnt} / ${devices.length}`)}</div>
        <div class="kpi-sub" title="${escapeHtml(devSub)}">${escapeHtml(devSub)}</div>
      </div>
    </div>

    ${hasLicenseNotice ? `<div class="callout callout-danger" style="margin-bottom:14px">${escapeHtml(healthData.license_notice)}</div>` : ''}

    <div id="devSessionsSlot"></div>

    <details class="detail-fold"${hasLicenseNotice ? ' open' : ''}>
      <summary>
        <span>${escapeHtml(en ? 'Node runtime details' : '节点运行详情')} · <span class="mono">${escapeHtml(backendLabel)}</span>${worker.default_avatar ? ` · ${escapeHtml(en ? 'Default avatar ' : '默认底片 ')}<span class="mono">${escapeHtml(worker.default_avatar)}</span>` : ''}</span>
        <span style="color:var(--ta-text-muted);font-size:11.5px">${escapeHtml(en ? 'Details ▾' : '展开详情 ▾')}</span>
      </summary>
      <div class="kv-grid">
        <div><div class="kv-label">${escapeHtml(en ? 'GPU Full Model' : 'GPU 完整型号')}</div><div class="kv-val">${escapeHtml(gpu.available ? `${gpu.name}${gpu.count ? ` (×${gpu.count})` : ''}` : (gpu.reason || 'Unavailable'))}</div></div>
        <div><div class="kv-label">${escapeHtml(en ? 'VRAM / Driver' : '总显存 / 驱动版本')}</div><div class="kv-val mono">${escapeHtml(gpu.available ? `${Number(gpu.memory_total_mb || 0).toLocaleString()} MB / ${gpu.driver_version || '—'}` : '—')}</div></div>
        <div><div class="kv-label">${escapeHtml(en ? 'Runtime Mode' : '运行模式')}</div><div class="kv-val">${escapeHtml((en ? rtMode.badge_en : rtMode.badge_zh) || modeStr)}</div></div>
        <div><div class="kv-label">${escapeHtml(en ? 'Worker Endpoint' : 'Worker 端点')}</div><div class="kv-val mono">${escapeHtml(worker.url || '—')}</div></div>
        <div><div class="kv-label">${escapeHtml(en ? 'Worker Active Sessions' : 'Worker 活跃会话')}</div><div class="kv-val plp-num">${escapeHtml(worker.active_sessions ?? 0)}</div></div>
        <div><div class="kv-label">${escapeHtml(en ? 'Default Avatar Asset' : '默认形象底片')}</div><div class="kv-val mono">${escapeHtml(worker.default_avatar || '—')}</div></div>
      </div>
    </details>

    <div id="devSectionSlot"></div>
    <div id="devSnippetSlot"></div>
  `;

  const syncSessionsKpi = () => {
    const valEl = viewRoot.querySelector('#activeSessionsKpiVal');
    const cardEl = viewRoot.querySelector('#activeSessionsKpiCard');
    if (valEl) valEl.textContent = String(activeSessions);
    if (cardEl) {
      cardEl.classList.toggle('is-open', Boolean(devSessionsOpen));
      cardEl.setAttribute('aria-expanded', devSessionsOpen ? 'true' : 'false');
    }
  };

  const refreshSessionsOnly = async () => {
    try {
      const fresh = await api.listAdminSessions();
      if (isStale()) return;
      sessionsPayload = fresh || { sessions: [], total: 0 };
      sessionsList = Array.isArray(sessionsPayload.sessions) ? sessionsPayload.sessions : [];
      activeSessions = Number(sessionsPayload.total ?? sessionsList.length);
      syncSessionsKpi();
      renderSessionsPanel();
    } catch (err) {
      showError(err);
    }
  };

  const renderSessionsPanel = () => {
    const slot = viewRoot.querySelector('#devSessionsSlot');
    if (!slot) return;
    if (!devSessionsOpen) {
      slot.innerHTML = '';
      return;
    }
    const maxCap = Number(sessionsPayload.max_sessions || 0);
    const capText = maxCap > 0 ? `${sessionsList.length} / ${maxCap}` : `${sessionsList.length}`;
    slot.innerHTML = `
      <section class="sessions-panel" id="devSessionsPanel" aria-label="${escapeHtml(en ? 'Online Sessions' : '在线会话列表')}">
        <div class="sessions-panel-head">
          <div class="sessions-panel-title-group">
            <h2 class="plp-section-title">${escapeHtml(en ? 'Online Sessions' : '在线会话列表')} <span class="plp-count-chip">${escapeHtml(capText)}</span></h2>
          </div>
          <div class="sessions-panel-actions">
            <button type="button" class="btn btn-sm" id="cleanupSessionsBtn">${escapeHtml(en ? 'Clean Idle Sessions' : '清理闲置会话')}</button>
            <button type="button" class="btn btn-sm btn-ghost" id="collapseSessionsBtn">${escapeHtml(en ? 'Hide ▴' : '收起 ▴')}</button>
          </div>
        </div>
        <div class="plp-table-wrap">
          <table class="plp-table sessions-table">
            <thead>
              <tr>
                <th style="width:22%">${escapeHtml(en ? 'Session ID' : '会话 ID')}</th>
                <th style="width:20%">${escapeHtml(en ? 'Role' : '角色')}</th>
                <th style="width:18%">${escapeHtml(en ? 'Avatar' : '形象')}</th>
                <th style="width:15%">${escapeHtml(en ? 'WebSocket' : 'WS 状态')}</th>
                <th style="width:13%">${escapeHtml(en ? 'Idle' : '空闲时长')}</th>
                <th style="width:12%;text-align:right">${escapeHtml(en ? 'Action' : '操作')}</th>
              </tr>
            </thead>
            <tbody>
              ${sessionsList.length === 0
                ? `<tr><td colspan="6" class="table-empty-cell">${escapeHtml(en ? 'No active sessions right now.' : '当前无在线会话。')}</td></tr>`
                : sessionsList.map((s) => {
                  const sid = String(s.session_id || '');
                  const shortSid = sid.length > 14 ? `${sid.slice(0, 12)}…` : sid;
                  const roleLabel = localizeSeedText(s.role_name || s.role_id || '—', lang);
                  const avKey = String(s.avatar_key || '').trim();
                  const avDisplay = avKey ? getAvatarDisplayName({ avatar_key: avKey }, lang) : '—';
                  const wsPill = s.ws_connected
                    ? `<span class="plp-pill"><span class="plp-dot plp-dot-ok" aria-hidden="true"></span>${escapeHtml(en ? 'Connected' : 'WS 在线')}</span>`
                    : `<span class="plp-pill plp-pill-muted"><span class="plp-dot" aria-hidden="true"></span>${escapeHtml(en ? 'Disconnected' : '已断开')}</span>`;
                  return `
                    <tr>
                      <td>
                        <div class="mono" style="font-size:12px;color:var(--ta-heading)" title="${escapeHtml(sid)}">${escapeHtml(shortSid)}</div>
                        <div class="plp-row-sub">${escapeHtml(s.backend || 'mock')}</div>
                      </td>
                      <td>${escapeHtml(roleLabel)}</td>
                      <td title="${escapeHtml(avKey)}">${escapeHtml(avDisplay)}</td>
                      <td>${wsPill}</td>
                      <td class="plp-num">${escapeHtml(formatIdleDuration(s.idle_seconds, lang))}</td>
                      <td style="text-align:right">
                        <button type="button" class="btn btn-sm btn-ghost-danger" data-close-session="${escapeHtml(sid)}">${escapeHtml(en ? 'Release' : '释放')}</button>
                      </td>
                    </tr>
                  `;
                }).join('')}
            </tbody>
          </table>
        </div>
      </section>
    `;

    slot.querySelector('#collapseSessionsBtn')?.addEventListener('click', () => {
      devSessionsOpen = false;
      syncSessionsKpi();
      renderSessionsPanel();
    });

    slot.querySelector('#cleanupSessionsBtn')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const res = await api.cleanupAdminSessions();
        const removed = Number(res?.removed ?? 0);
        toast(en
          ? `Cleaned ${removed} idle/disconnected session(s)`
          : `已清理 ${removed} 个闲置/断开会话`);
        await refreshSessionsOnly();
      } catch (err) {
        btn.disabled = false;
        showError(err);
      }
    });

    slot.querySelectorAll('button[data-close-session]').forEach((btn) => {
      btn.onclick = async () => {
        const sid = btn.dataset.closeSession;
        if (!sid) return;
        btn.disabled = true;
        try {
          await api.closeAdminSession(sid);
          toast(en ? 'Session released' : '已释放会话');
          await refreshSessionsOnly();
        } catch (err) {
          btn.disabled = false;
          showError(err);
        }
      };
    });
  };

  viewRoot.querySelector('#activeSessionsKpiCard')?.addEventListener('click', () => {
    devSessionsOpen = !devSessionsOpen;
    syncSessionsKpi();
    if (devSessionsOpen) {
      void refreshSessionsOnly();
    } else {
      renderSessionsPanel();
    }
  });

  const renderDevicesList = () => {
    const slot = viewRoot.querySelector('#devSectionSlot');
    if (!slot) return;
    if (devices.length === 0) {
      slot.innerHTML = `
        <div class="empty-panel" style="padding:40px 28px">
          <div class="empty-icon">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="4.5" width="19" height="13" rx="2"/><path d="M8 20.5h8M12 17.5v3"/></svg>
          </div>
          <h2 class="empty-title">${escapeHtml(en ? 'No registered terminals' : '暂无已注册终端')}</h2>
          <p class="empty-sub">${escapeHtml(en
            ? 'Registering a device issues a one-time plaintext token. Only its SHA-256 hash is stored in SQLite.'
            : '注册设备后会签发一次性明文 Token；数据库仅存储 SHA-256 哈希，关闭弹窗后无法再次查看。')}</p>
          <div class="steps-row">
            <span class="step-chip"><span class="step-num">1</span>${escapeHtml(en ? 'Click + Register top-right' : '右上角注册设备')}</span>
            <span class="step-arrow">→</span>
            <span class="step-chip"><span class="step-num">2</span>${escapeHtml(en ? 'Save one-time Token' : '保存一次性 Token')}</span>
            <span class="step-arrow">→</span>
            <span class="step-chip"><span class="step-num">3</span>${escapeHtml(en ? 'POST heartbeat below' : '调用下方心跳接口上线')}</span>
          </div>
        </div>
      `;
      return;
    }

    const kw = devSearch.trim().toLowerCase();
    const filtered = devices.filter((d) => {
      if (devFilter !== 'all' && d.status !== devFilter) return false;
      if (kw && !`${d.device_name || ''} ${d.notes || ''} ${d.role_name || ''}`.toLowerCase().includes(kw)) return false;
      return true;
    });
    const showChrome = shouldShowTableChrome(filtered.length, DEFAULT_PAGE_SIZE);
    if (!showChrome) devPage = 1;
    devPage = clampPage(devPage, filtered.length, devPageSize);
    const devMeta = paginateItems(filtered, devPage, devPageSize);

    const filterTabs = [
      ['all', en ? `All ${devices.length}` : `全部 ${devices.length}`],
      ['online', en ? `Online ${onlineCnt}` : `在线 ${onlineCnt}`],
      ['offline', en ? `Offline ${offlineCnt}` : `离线 ${offlineCnt}`],
      ['revoked', en ? `Revoked ${revokedCnt}` : `已吊销 ${revokedCnt}`],
    ];

    slot.innerHTML = `
      <div class="devices-toolbar">
        <div class="devices-toolbar-left">
          <h2 class="plp-section-title">${escapeHtml(en ? 'Registered Terminals' : '已注册终端')} <span class="plp-count-chip">${devices.length}</span></h2>
          <div class="plp-seg" role="tablist" aria-label="${escapeHtml(en ? 'Status filter' : '状态筛选')}">
            ${filterTabs.map(([k, label]) => `
              <button type="button" class="plp-seg-btn ${devFilter === k ? 'active' : ''}" data-dev-filter="${k}">${escapeHtml(label)}</button>
            `).join('')}
          </div>
        </div>
        <div class="search-wrap" style="width:220px">
          ${SEARCH_ICON_13}
          <input type="search" class="input" id="devSearchInput" placeholder="${escapeHtml(en ? 'Search device / notes…' : '搜索设备名称 / 备注…')}" value="${escapeHtml(devSearch)}" />
        </div>
      </div>
      <div class="plp-table-wrap">
        <table class="plp-table">
          <thead>
            <tr>
              <th style="width:26%">${escapeHtml(t('deviceName', lang))}</th>
              <th style="width:12%">${escapeHtml(t('deviceType', lang))}</th>
              <th style="width:11%">${escapeHtml(en ? 'Status' : '状态')}</th>
              <th style="width:18%">${escapeHtml(t('deviceRole', lang))}</th>
              <th style="width:17%">${escapeHtml(en ? 'Token & Heartbeat' : '令牌与最近心跳')}</th>
              <th style="width:16%;text-align:right">${escapeHtml(en ? 'Actions' : '操作')}</th>
            </tr>
          </thead>
          <tbody>
            ${devMeta.items.length === 0
              ? `<tr><td colspan="6" class="table-empty-cell">${escapeHtml(en ? 'No terminals match the current filter.' : '当前筛选条件下暂无终端。')}</td></tr>`
              : devMeta.items.map((d) => {
                const typeMeta = DEV_TYPE_LABELS[d.device_type];
                const typeLabel = typeMeta ? (en ? typeMeta.en : typeMeta.zh) : (d.device_type || '—');
                return `
                  <tr>
                    <td>
                      <div class="plp-row-title">${escapeHtml(d.device_name)}</div>
                      ${d.notes ? `<div class="plp-row-sub">${escapeHtml(d.notes)}</div>` : ''}
                    </td>
                    <td><span class="plp-pill plp-pill-muted">${escapeHtml(typeLabel)}</span></td>
                    <td>${statusBadge(d.status)}</td>
                    <td style="color:var(--ta-heading)">
                      ${escapeHtml(localizeSeedText(d.role_name || '—', lang))}${d.pending_role_name ? `<span class="pending-arrow">→ ${escapeHtml(localizeSeedText(d.pending_role_name, lang))}</span>` : ''}
                    </td>
                    <td>
                      <div class="mono" style="font-size:12px;color:var(--ta-heading)">${d.token_prefix ? `${escapeHtml(d.token_prefix)}…` : '—'}</div>
                      <div class="plp-row-sub plp-num">${escapeHtml(formatShortTime(d.last_heartbeat_at))}</div>
                    </td>
                    <td style="text-align:right">
                      <div class="plp-row-controls">
                        <button type="button" class="btn btn-sm" data-action="role" data-id="${escapeHtml(d.id)}">${escapeHtml(t('pushRole', lang))}</button>
                        <button type="button" class="plp-icon-btn" data-dev-menu="${escapeHtml(d.id)}" data-popover-trigger="dev-${escapeHtml(d.id)}" aria-label="${escapeHtml(en ? 'More actions' : '更多操作')}" aria-haspopup="menu">⋯</button>
                      </div>
                    </td>
                  </tr>
                `;
              }).join('')}
          </tbody>
        </table>
      </div>
      ${showChrome ? renderPaginationHtml(devMeta, { idPrefix: 'dev', lang }) : ''}
    `;

    slot.querySelectorAll('button[data-dev-filter]').forEach((btn) => {
      btn.onclick = () => {
        devFilter = btn.dataset.devFilter;
        devPage = 1;
        renderDevicesList();
      };
    });

    const devSearchEl = slot.querySelector('#devSearchInput');
    if (devSearchEl) {
      let composing = false;
      const apply = () => {
        const pos = devSearchEl.selectionStart;
        devSearch = devSearchEl.value;
        devPage = 1;
        renderDevicesList();
        const nextInp = viewRoot.querySelector('#devSearchInput');
        nextInp?.focus();
        if (typeof pos === 'number') nextInp?.setSelectionRange(pos, pos);
      };
      devSearchEl.addEventListener('compositionstart', () => { composing = true; });
      devSearchEl.addEventListener('compositionend', () => { composing = false; apply(); });
      devSearchEl.addEventListener('input', () => { if (!composing) apply(); });
    }

    if (showChrome) {
      bindPaginationEvents(slot, {
        idPrefix: 'dev',
        meta: devMeta,
        onPageChange: (nextPage) => { devPage = nextPage; renderDevicesList(); },
        onPageSizeChange: (nextSize) => { devPageSize = nextSize; devPage = 1; renderDevicesList(); },
      });
    }

    slot.querySelectorAll('button[data-action="role"]').forEach((btn) => {
      btn.onclick = () => {
        const dev = devices.find((x) => x.id === btn.dataset.id);
        if (!dev) return;
        const roleOpts = buildRoleSelectOptionsHtml(roles, dev.role_id || '', lang, {
          disableUnavailable: true,
          currentId: dev.role_id || '',
          formatName: (r) => localizeSeedText(r.name, lang),
        });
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
            try {
              await api.post(`/api/v1/admin/devices/${encodeURIComponent(dev.id)}/role`, { role_id: String(fd.get('role_id')) });
              closeModal();
              await renderDevices(ctx);
            } catch (err) { showError(err); }
          };
        });
      };
    });

    slot.querySelectorAll('button[data-dev-menu]').forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const dev = devices.find((x) => x.id === btn.dataset.devMenu);
        if (!dev) return;
        const menuItems = [
          {
            label: en ? 'Rotate Token & Get Link' : '轮换令牌并获取新链接',
            dataAttr: `data-action="rotate" data-id="${escapeHtml(dev.id)}"`,
            onClick: async () => {
              try {
                const res = await api.post(`/api/v1/admin/devices/${encodeURIComponent(dev.id)}/rotate-token`, {});
                await renderDevices(ctx);
                showTokenOnceModal(res.device_token, dev.role_id || '');
              } catch (err) { showError(err); }
            },
          },
          {
            label: en ? 'Copy Manual Kiosk URL (/?kiosk=1)' : '复制手动配对页链接 (/?kiosk=1)',
            onClick: async () => {
              const url = `${location.origin}/?kiosk=1`;
              try {
                await navigator.clipboard.writeText(url);
                toast(t('copied', lang));
              } catch {
                toast(url);
              }
            },
          },
          {
            label: en ? 'Show heartbeat snippet' : '展开心跳示例',
            onClick: () => {
              devSnippetOpen = true;
              renderSnippet();
            },
          },
          { sep: true },
        ];
        if (dev.status !== 'revoked') {
          menuItems.push({
            label: en ? 'Revoke Terminal' : '吊销终端',
            dataAttr: `data-action="revoke" data-id="${escapeHtml(dev.id)}"`,
            danger: true,
            onClick: async () => {
              if (!(await confirmDialog(`${t('revoke', lang)}?`, { danger: true }))) return;
              try {
                await api.post(`/api/v1/admin/devices/${encodeURIComponent(dev.id)}/revoke`, {});
                await renderDevices(ctx);
              } catch (err) { showError(err); }
            },
          });
        }
        menuItems.push({
          label: en ? 'Delete Record' : '删除记录',
          dataAttr: `data-action="del" data-id="${escapeHtml(dev.id)}"`,
          danger: true,
          onClick: async () => {
            if (!(await confirmDialog(t('confirmDelete', lang), { danger: true }))) return;
            try {
              await api.del(`/api/v1/admin/devices/${encodeURIComponent(dev.id)}`);
              await renderDevices(ctx);
            } catch (err) { showError(err); }
          },
        });
        openPopoverMenu(btn, menuItems);
      };
    });
  };

  const renderSnippet = () => {
    const slot = viewRoot.querySelector('#devSnippetSlot');
    if (!slot) return;
    const snippetCode = buildHeartbeatSnippet(location.origin, devSnippetLang);
    slot.innerHTML = `
      <div class="snippet-panel">
        <button type="button" class="snippet-head" id="snippetToggle" aria-expanded="${devSnippetOpen ? 'true' : 'false'}">
          <div class="snippet-head-left">
            <span class="mono" style="font-size:12px;color:var(--ta-text-muted)">&lt;/&gt;</span>
            <span>${escapeHtml(en ? 'Terminal Heartbeat Integration Example' : '终端心跳联调示例')}</span>
            <span class="plp-pill plp-pill-muted mono">POST /api/v1/device/heartbeat</span>
          </div>
          <span style="font-size:12px;color:var(--ta-text-muted)">${escapeHtml(devSnippetOpen ? (en ? 'Collapse ▴' : '收起 ▴') : (en ? 'Expand ▾' : '展开 ▾'))}</span>
        </button>
        ${devSnippetOpen ? `
          <div class="snippet-body">
            <div class="snippet-tools">
              <div class="plp-seg" role="tablist" aria-label="${escapeHtml(en ? 'Code language' : '代码语言')}">
                ${[['curl', 'curl'], ['js', 'JS fetch'], ['py', 'Python']].map(([k, l]) => `
                  <button type="button" class="plp-seg-btn ${devSnippetLang === k ? 'active' : ''}" data-snippet-lang="${k}">${escapeHtml(l)}</button>
                `).join('')}
              </div>
              <button type="button" class="btn btn-sm" id="copySnippetBtn">${escapeHtml(en ? 'Copy code' : '复制代码')}</button>
            </div>
            <pre>${escapeHtml(snippetCode)}</pre>
          </div>
        ` : ''}
      </div>
    `;
    slot.querySelector('#snippetToggle')?.addEventListener('click', () => {
      devSnippetOpen = !devSnippetOpen;
      renderSnippet();
    });
    slot.querySelectorAll('button[data-snippet-lang]').forEach((b) => {
      b.onclick = () => {
        devSnippetLang = b.dataset.snippetLang;
        renderSnippet();
      };
    });
    slot.querySelector('#copySnippetBtn')?.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(snippetCode);
        toast(t('copied', lang));
      } catch {
        toast(en ? 'Copy failed — select manually' : '复制失败，请手动选取');
      }
    });
  };

  const showTokenOnceModal = (token, roleId = '') => {
    const curl = buildCurlHeartbeat(location.origin, token, roleId);
    const kioskPairUrl = `${location.origin}/?kiosk=1#device_token=${encodeURIComponent(token)}`;
    const manualKioskUrl = `${location.origin}/?kiosk=1`;
    openModal(t('tokenOnceTitle', lang), `
      <div class="callout callout-warn">${escapeHtml(t('tokenOnceHint', lang))}</div>
      <div class="field ta-kiosk-pair-block">
        <label>${escapeHtml(en ? '1. Device Token (tad_...)' : '1. 一次性设备令牌 (tad_...)')}</label>
        <div class="code-box" id="onceTokenBox">${escapeHtml(token)}</div>
        <div style="margin-top:8px"><button type="button" class="btn btn-sm" id="copyTokenBtn">${escapeHtml(t('copyToken', lang))}</button></div>
      </div>
      <div class="field ta-kiosk-pair-block">
        <label>${escapeHtml(en ? '2. Kiosk One-Click Pairing Link (#device_token)' : '2. 展厅大屏一键配对链接（#device_token）')}</label>
        <div class="code-box mono" id="onceKioskPairUrl">${escapeHtml(kioskPairUrl)}</div>
        <div class="field-help">${escapeHtml(en
          ? 'Uses URL fragment (#) so tokens never hit server/proxy logs. Auto-exchanges for a persistent HttpOnly SameSite=Strict Cookie and strips the address bar; revoking takes effect within 30s.'
          : '采用 # Hash 传递（不进入服务端与反代日志），打开后自动换取持久 HttpOnly SameSite=Strict Cookie 并清空地址栏；断电重启不失效，后台吊销 ≤30s 立即锁定。')}</div>
        <div style="margin-top:8px"><button type="button" class="btn btn-primary btn-sm" id="copyKioskUrlBtn">${escapeHtml(en ? 'Copy Kiosk Pairing Link' : '复制一键配对链接')}</button></div>
      </div>
      <details class="detail-fold" style="margin-top:10px">
        <summary><span>${escapeHtml(en ? '3. Manual Pairing URL & curl Heartbeat' : '3. 手动配对入口与 curl 心跳示例')}</span></summary>
        <div class="field" style="margin-top:10px">
          <label>${escapeHtml(en ? 'Manual Pairing Page' : '手动配对页入口')}</label>
          <div class="code-box mono">${escapeHtml(manualKioskUrl)}</div>
        </div>
        <div class="field"><label>curl heartbeat</label><div class="code-box">${escapeHtml(curl)}</div></div>
      </details>
    `, (body) => {
      body.querySelector('#copyTokenBtn').onclick = async () => {
        try {
          await navigator.clipboard.writeText(token);
          toast(t('copied', lang));
        } catch {
          toast(token);
        }
      };
      body.querySelector('#copyKioskUrlBtn').onclick = async () => {
        try {
          await navigator.clipboard.writeText(kioskPairUrl);
          toast(t('copied', lang));
        } catch {
          toast(kioskPairUrl);
        }
      };
    });
  };

  const openDeviceCreate = () => {
    const roleOpts = buildRoleSelectOptionsHtml(roles, '', lang, {
      disableUnavailable: true,
      formatName: (r) => localizeSeedText(r.name, lang),
    });
    openModal(t('newDevice', lang), `
      <form id="devForm">
        <div class="field"><label>${escapeHtml(t('deviceName', lang))}</label><input class="input" name="device_name" required placeholder="${escapeHtml(en ? 'Showroom Display A1' : '展厅屏 A1')}" /></div>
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
          await renderDevices(ctx);
          showTokenOnceModal(res.device_token, res.device.role_id || '');
        } catch (err) { showError(err); }
      };
    });
  };

  viewRoot.querySelector('#refreshDevicesBtn')?.addEventListener('click', () => void renderDevices(ctx));
  viewRoot.querySelector('#newDeviceBtn')?.addEventListener('click', openDeviceCreate);
  renderSessionsPanel();
  renderDevicesList();
  renderSnippet();
}
