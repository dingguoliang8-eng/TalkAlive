/**
 * Lightweight zero-build API client and safe DOM utilities for TalkAlive Studio.
 */

export function escapeHtml(raw) {
  return String(raw ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

export function formatIsoTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString();
}

export function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KiB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MiB`;
}

export function parseApiError(status, payload) {
  if (payload && typeof payload === 'object') {
    return {
      status,
      code: String(payload.code || `HTTP_${status}`),
      message: String(payload.message || payload.detail || `Request failed (${status})`),
    };
  }
  return {
    status,
    code: `HTTP_${status}`,
    message: `Request failed (${status})`,
  };
}

export const KNOWN_POSTER_IDS = new Set([
  'demo_idle',
  'demo_male_idle',
  'demo_3d_idle',
  'gflow_ls_idle',
  'qwen_ls_idle',
  'qwen_sr_idle',
  'showroom_female_v4_idle',
  'showroom_male_v4_idle',
  'greenscreen_female_v4_idle',
  'greenscreen_male_v4_idle',
]);

export const AVATAR_SCENE_ORDER = [
  'showroom_presenter',
  'livestream_host',
  'stylized_3d',
  'custom',
];

export const AVATAR_SCENE_META = {
  showroom_presenter: { zh: '展厅讲解', en: 'Showroom' },
  livestream_host: { zh: '直播带货', en: 'Livestream' },
  stylized_3d: { zh: '3D 风格化', en: 'Stylized 3D' },
  custom: { zh: '自定义', en: 'Custom' },
};

const KNOWN_AVATAR_SCENES = new Set(['showroom_presenter', 'livestream_host', 'stylized_3d']);

export const BUILTIN_AVATAR_META = {
  female: {
    zh: '展厅女顾问',
    en: 'Showroom Hostess',
    scene: 'showroom_presenter',
    styleZh: '写实',
    styleEn: 'Realistic',
    defaultStates: 9,
    poster: 'demo_idle.jpg',
    hdDemoUrl: 'https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_female_showcase_720p_v2.mp4',
    legacyNames: new Set(['演示女主播（默认）', '演示女主播', 'gflow_showroom_female_v2', 'female']),
  },
  male: {
    zh: '展厅男顾问',
    en: 'Showroom Host',
    scene: 'showroom_presenter',
    styleZh: '写实',
    styleEn: 'Realistic',
    defaultStates: 9,
    poster: 'demo_male_idle.jpg',
    hdDemoUrl: 'https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_showroom_male_showcase_720p_v2.mp4',
    legacyNames: new Set(['演示男主播', 'gflow_showroom_male_v2', 'male']),
  },
  stylized_3d: {
    zh: '国风 3D 少女',
    en: 'Stylized 3D Host',
    scene: 'stylized_3d',
    styleZh: '3D',
    styleEn: '3D',
    defaultStates: 9,
    poster: 'demo_3d_idle.jpg',
    hdDemoUrl: 'https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_stylized_3d_showcase_720p_v3.mp4',
    legacyNames: new Set(['3D 卡通形象', 'gflow_stylized_3d_v3', 'stylized_3d']),
  },
  'gflow-livestream': {
    zh: '暖光桌播主播',
    en: 'Warm Studio Host',
    scene: 'livestream_host',
    styleZh: '写实',
    styleEn: 'Realistic',
    defaultStates: 8,
    poster: 'gflow_ls_idle.jpg',
    hdDemoUrl: 'https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/gflow_livestream_host_showcase_720p_v2.mp4',
    legacyNames: new Set(['gflow_livestream_host_v2', 'gflow-livestream']),
  },
  'qwen-livestream': {
    zh: '美妆种草主播',
    en: 'Beauty Livestream Host',
    scene: 'livestream_host',
    styleZh: '写实',
    styleEn: 'Realistic',
    defaultStates: 8,
    poster: 'qwen_ls_idle.jpg',
    hdDemoUrl: 'https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_livestream_host_showcase_1080p.mp4',
    legacyNames: new Set(['qwen_livestream_host_v2', 'qwen-livestream']),
  },
  'qwen-showroom': {
    zh: '白西装讲解员',
    en: 'White-Suit Presenter',
    scene: 'showroom_presenter',
    styleZh: '写实',
    styleEn: 'Realistic',
    defaultStates: 9,
    poster: 'qwen_sr_idle.jpg',
    hdDemoUrl: 'https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v1/qwen_showroom_presenter_showcase_1080p.mp4',
    legacyNames: new Set(['qwen_showroom_presenter_v2', 'qwen-showroom']),
  },
  'showroom-female': {
    zh: '旗舰展厅女顾问',
    en: 'Flagship Showroom Female',
    scene: 'showroom_presenter',
    styleZh: '写实',
    styleEn: 'Realistic',
    defaultStates: 9,
    poster: 'showroom_female_v4_idle.jpg',
    hdDemoUrl: 'https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/showroom_female_v4_voiced_1080p.mp4',
    legacyNames: new Set(['showroom_female_v4', 'showroom_female_v4_v1', 'showroom-female', '展厅女顾问（实景）']),
  },
  'showroom-male': {
    zh: '旗舰展厅男顾问',
    en: 'Flagship Showroom Male',
    scene: 'showroom_presenter',
    styleZh: '写实',
    styleEn: 'Realistic',
    defaultStates: 9,
    poster: 'showroom_male_v4_idle.jpg',
    hdDemoUrl: 'https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/showroom_male_v4_voiced_1080p.mp4',
    legacyNames: new Set(['showroom_male_v4', 'showroom_male_v4_v1', 'showroom-male', '展厅男顾问（实景）']),
  },
  'greenscreen-female': {
    zh: '旗舰绿幕女主播',
    en: 'Flagship Green-Screen Female',
    scene: 'showroom_presenter',
    styleZh: '写实',
    styleEn: 'Realistic',
    defaultStates: 9,
    poster: 'greenscreen_female_v4_idle.jpg',
    hdDemoUrl: 'https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_female_v4_showcase_autoswitch_1080p.mp4',
    legacyNames: new Set(['greenscreen_female_v4', 'greenscreen_female_v4_v1', 'greenscreen-female', '展厅女顾问（纯绿幕）']),
  },
  'greenscreen-male': {
    zh: '旗舰绿幕男主播',
    en: 'Flagship Green-Screen Male',
    scene: 'showroom_presenter',
    styleZh: '写实',
    styleEn: 'Realistic',
    defaultStates: 9,
    poster: 'greenscreen_male_v4_idle.jpg',
    hdDemoUrl: 'https://github.com/dingguoliang8-eng/TalkAlive/releases/download/demo-assets-v2/greenscreen_male_v4_showcase_autoswitch_1080p.mp4',
    legacyNames: new Set(['greenscreen_male_v4', 'greenscreen_male_v4_v1', 'greenscreen-male', '展厅男顾问（纯绿幕）']),
  },
};

const PACK_TO_AVATAR_KEY = {
  gflow_showroom_female_v2: 'female',
  gflow_showroom_male_v2: 'male',
  gflow_stylized_3d_v3: 'stylized_3d',
  gflow_livestream_host_v2: 'gflow-livestream',
  qwen_livestream_host_v2: 'qwen-livestream',
  qwen_showroom_presenter_v2: 'qwen-showroom',
  showroom_female_v4: 'showroom-female',
  showroom_female_v4_v1: 'showroom-female',
  showroom_male_v4: 'showroom-male',
  showroom_male_v4_v1: 'showroom-male',
  greenscreen_female_v4: 'greenscreen-female',
  greenscreen_female_v4_v1: 'greenscreen-female',
  greenscreen_male_v4: 'greenscreen-male',
  greenscreen_male_v4_v1: 'greenscreen-male',
};

function resolveBuiltinMeta(av) {
  if (!av || typeof av !== 'object') return null;
  const key = av.avatar_key || '';
  if (key && BUILTIN_AVATAR_META[key]) return BUILTIN_AVATAR_META[key];
  const pack = av.manifest?.avatar_pack || av.avatar_pack || '';
  const mappedKey = PACK_TO_AVATAR_KEY[pack];
  if (mappedKey && BUILTIN_AVATAR_META[mappedKey]) return BUILTIN_AVATAR_META[mappedKey];
  if (av.display_name && PACK_TO_AVATAR_KEY[av.display_name]) {
    return BUILTIN_AVATAR_META[PACK_TO_AVATAR_KEY[av.display_name]];
  }
  return null;
}

export function getAvatarDisplayName(av, lang = 'zh') {
  const en = lang === 'en';
  const meta = resolveBuiltinMeta(av);
  const rawName = String(av?.display_name || av?.avatar_name || '').trim();
  if (meta) {
    if (!rawName || meta.legacyNames.has(rawName) || rawName === meta.zh || rawName === meta.en) {
      return en ? meta.en : meta.zh;
    }
    return rawName;
  }
  return rawName || String(av?.avatar_key || av?.id || '');
}

export function getAvatarTag(av, lang = 'zh') {
  const en = lang === 'en';
  const meta = resolveBuiltinMeta(av);
  const rawStyle = String(av?.avatar_style || av?.manifest?.avatar_style || '').toLowerCase();
  const is3d = rawStyle === 'stylized_3d' || rawStyle === '3d';
  const styleLabel = is3d
    ? (meta ? (en ? meta.styleEn : meta.styleZh) : '3D')
    : (meta ? (en ? meta.styleEn : meta.styleZh) : (en ? 'Realistic' : '写实'));
  const statesObj = av?.manifest?.states;
  const count = Number(av?.state_count || (statesObj ? Object.keys(statesObj).length : 0) || meta?.defaultStates || 0);
  if (count > 0) {
    return en ? `${styleLabel} · ${count} states` : `${styleLabel} · ${count} 态`;
  }
  return styleLabel;
}

export function getAvatarScene(av) {
  if (!av || typeof av !== 'object') return 'custom';
  const explicit = String(
    av.manifest?.scene_preset || av.manifest?.scene || av.scene || ''
  ).trim().toLowerCase();
  if (KNOWN_AVATAR_SCENES.has(explicit)) return explicit;
  const meta = resolveBuiltinMeta(av);
  if (meta?.scene && KNOWN_AVATAR_SCENES.has(meta.scene)) return meta.scene;
  return 'custom';
}

export function getAvatarSceneLabel(scene, lang = 'zh') {
  const en = lang === 'en';
  const meta = AVATAR_SCENE_META[scene] || AVATAR_SCENE_META.custom;
  return en ? meta.en : meta.zh;
}

export function isAvatarSelectable(av) {
  if (!av || typeof av !== 'object') return false;
  return av.is_enabled !== false && !av.needs_bake && av.effective_enabled !== false;
}

export function buildAvatarSelectOptionsHtml(
  avatars,
  selectedId = '',
  lang = 'zh',
  { includeTag = false, disableUnavailable = false, currentId = '' } = {},
) {
  const en = lang === 'en';
  const list = Array.isArray(avatars) ? avatars : [];
  let effectiveSelected = selectedId || '';
  if (disableUnavailable && !effectiveSelected) {
    const firstAvail = list.find((a) => isAvatarSelectable(a));
    if (firstAvail) effectiveSelected = firstAvail.id;
  }
  const groups = new Map(AVATAR_SCENE_ORDER.map((key) => [key, []]));
  for (const av of list) {
    const scene = getAvatarScene(av);
    if (!groups.has(scene)) groups.set(scene, []);
    groups.get(scene).push(av);
  }
  const parts = [];
  for (const scene of AVATAR_SCENE_ORDER) {
    const items = groups.get(scene) || [];
    if (items.length === 0) continue;
    const label = getAvatarSceneLabel(scene, lang);
    const opts = items.map((a) => {
      const name = getAvatarDisplayName(a, lang);
      const avDisabled = a.is_enabled === false;
      const avNeedsBake = Boolean(a.needs_bake);
      const isUnavailable = avDisabled || avNeedsBake || a.effective_enabled === false;
      const isCurrent = Boolean(currentId && a.id === currentId);
      let suffix = '';
      if (avDisabled) suffix = en ? ' (Disabled)' : ' (已停用)';
      else if (avNeedsBake) suffix = en ? ' (Needs Bake)' : ' (需烘焙)';
      else if (isUnavailable) suffix = en ? ' (Disabled)' : ' (已停用)';
      const baseText = includeTag ? `${name} · ${getAvatarTag(a, lang)}` : name;
      const text = `${baseText}${suffix}`;
      const isSelected = effectiveSelected === a.id;
      const isDisabledOpt = Boolean(disableUnavailable && isUnavailable && !isCurrent);
      return `<option value="${escapeHtml(a.id)}"${isSelected ? ' selected' : ''}${isDisabledOpt ? ' disabled' : ''}>${escapeHtml(text)}</option>`;
    }).join('');
    parts.push(`<optgroup label="${escapeHtml(label)}">${opts}</optgroup>`);
  }
  return parts.join('');
}

export function buildVoiceSelectOptionsHtml(
  voices,
  selectedId = '',
  lang = 'zh',
  { disableUnavailable = false, currentId = '' } = {},
) {
  const en = lang === 'en';
  const list = Array.isArray(voices) ? voices : [];
  let effectiveSelected = selectedId || '';
  if (disableUnavailable && !effectiveSelected) {
    const firstAvail = list.find((v) => v && v.is_enabled !== false);
    if (firstAvail) effectiveSelected = firstAvail.id;
  }
  return list.map((v) => {
    const isDisabled = v.is_enabled === false;
    const isCurrent = Boolean(currentId && v.id === currentId);
    const label = `${getVoiceDisplayLabel(v, lang)}${isDisabled ? (en ? ' (Disabled)' : ' (已停用)') : ''}`;
    const isSelected = effectiveSelected === v.id;
    const isDisabledOpt = Boolean(disableUnavailable && isDisabled && !isCurrent);
    return `<option value="${escapeHtml(v.id)}"${isSelected ? ' selected' : ''}${isDisabledOpt ? ' disabled' : ''}>${escapeHtml(label)}</option>`;
  }).join('');
}

export function buildKbSelectOptionsHtml(
  kbs,
  selectedId = '',
  lang = 'zh',
  { disableUnavailable = false, currentId = '', emptyLabel = '' } = {},
) {
  const en = lang === 'en';
  const list = Array.isArray(kbs) ? kbs : [];
  const head = emptyLabel ? `<option value="">${escapeHtml(emptyLabel)}</option>` : '';
  return head + list.map((k) => {
    const isDisabled = k.is_enabled === false;
    const isCurrent = Boolean(currentId && k.id === currentId);
    const label = `${k.name || k.id}${isDisabled ? (en ? ' (Disabled)' : ' (已停用)') : ''}`;
    const isSelected = selectedId === k.id;
    const isDisabledOpt = Boolean(disableUnavailable && isDisabled && !isCurrent);
    return `<option value="${escapeHtml(k.id)}"${isSelected ? ' selected' : ''}${isDisabledOpt ? ' disabled' : ''}>${escapeHtml(label)}</option>`;
  }).join('');
}

export function buildRoleSelectOptionsHtml(
  roles,
  selectedId = '',
  lang = 'zh',
  { disableUnavailable = false, currentId = '', formatName = null } = {},
) {
  const en = lang === 'en';
  const list = Array.isArray(roles) ? roles : [];
  let effectiveSelected = selectedId || '';
  if (disableUnavailable && !effectiveSelected) {
    const firstAvail = list.find((r) => r && r.is_enabled !== false);
    if (firstAvail) effectiveSelected = firstAvail.id;
  }
  return list.map((r) => {
    const isDisabled = r.is_enabled === false;
    const isCurrent = Boolean(currentId && r.id === currentId);
    const baseName = typeof formatName === 'function' ? formatName(r) : (r.name || r.id);
    const label = `${baseName}${isDisabled ? (en ? ' (Disabled)' : ' (已停用)') : ''}`;
    const isSelected = effectiveSelected === r.id;
    const isDisabledOpt = Boolean(disableUnavailable && isDisabled && !isCurrent);
    return `<option value="${escapeHtml(r.id)}"${isSelected ? ' selected' : ''}${isDisabledOpt ? ' disabled' : ''}>${escapeHtml(label)}</option>`;
  }).join('');
}

export function computeAvatarBakeViewModel({
  avatar,
  states = null,
  bakeRes = null,
  gpuAvailable = false,
  lang = 'zh',
} = {}) {
  const en = lang === 'en';
  const av = avatar && typeof avatar === 'object' ? avatar : {};
  const activeJob = bakeRes?.active_job || null;
  const jobs = Array.isArray(bakeRes?.jobs) ? bakeRes.jobs : [];
  const latestJob = activeJob || (jobs.length > 0 ? jobs[0] : null);
  const stateBindings = (bakeRes && typeof bakeRes.state_bindings === 'object' && bakeRes.state_bindings) ? bakeRes.state_bindings : {};
  const workerBakedKnown = Boolean(bakeRes?.worker_baked_known);
  const workerOnline = Boolean(bakeRes?.worker_online);
  const effectiveGpuAvailable = Boolean(gpuAvailable || workerOnline || workerBakedKnown);
  const workerBakedSet = new Set(
    (Array.isArray(bakeRes?.worker_baked_ids) ? bakeRes.worker_baked_ids : [])
      .map((id) => String(id || '').trim())
      .filter(Boolean),
  );
  const manifestStates = (av.manifest && typeof av.manifest.states === 'object') ? av.manifest.states : {};
  const stateList = Array.isArray(states)
    ? states
    : Object.entries(manifestStates).map(([key, st]) => ({
      key,
      label: en ? (st?.label_en || st?.label || key) : (st?.label_zh || st?.label || key),
      avatarId: st?.avatar_id || (av.avatar_key ? `${av.avatar_key}_${key}` : key),
    }));

  const activeStateMap = new Map(
    (Array.isArray(activeJob?.states) ? activeJob.states : []).map((s) => [String(s.state_id || ''), s]),
  );
  const latestStateMap = new Map(
    (Array.isArray(latestJob?.states) ? latestJob.states : []).map((s) => [String(s.state_id || ''), s]),
  );
  const latestJobStatus = String(latestJob?.status || '').toLowerCase();

  const formatStateVisual = (sStat, sPct, sErr) => {
    if (sStat === 'ready') return { statusCls: 'is-ok', statusLabel: 'Ready' };
    if (sStat === 'baking') return { statusCls: 'is-warn', statusLabel: `Baking ${sPct}%` };
    if (sStat === 'queued') return { statusCls: 'is-warn', statusLabel: 'Queued' };
    if (sStat === 'failed') return { statusCls: 'is-danger', statusLabel: sErr ? `Failed · ${sErr}` : 'Failed' };
    if (sStat === 'uploaded') return { statusCls: 'is-warn', statusLabel: en ? 'Pending bake' : '待烘焙' };
    if (sStat === 'unbaked') return { statusCls: 'is-warn', statusLabel: en ? 'Unbaked' : '未烘焙' };
    if (sStat === 'cancelled') return { statusCls: 'is-muted', statusLabel: en ? 'Cancelled' : '已取消' };
    if (sStat === 'mock_preview') return { statusCls: 'is-muted', statusLabel: en ? 'Mock preview' : '演练免烘' };
    return { statusCls: 'is-muted', statusLabel: en ? 'Unverified' : '待确认' };
  };

  const jobStates = stateList.map((st) => {
    const sid = String(st.key || st.state_id || '');
    const mEntry = manifestStates[sid] || {};
    const avatarId = String(st.avatarId || mEntry.avatar_id || (av.avatar_key ? `${av.avatar_key}_${sid}` : sid)).trim();
    const aEntry = activeStateMap.get(sid);
    const lEntry = latestStateMap.get(sid);

    let sStat = 'unknown';
    let sPct = 0;
    let sErr = '';

    // Strict 5-step real truth priority (no hardcoded Ready fallback)
    if (aEntry) {
      sStat = String(aEntry.status || 'queued').toLowerCase();
      sPct = Number(aEntry.progress ?? (sStat === 'ready' ? 100 : 0)) || 0;
      sErr = String(aEntry.error_code || '');
    } else if (String(mEntry.bake_status || '').toLowerCase() === 'uploaded') {
      sStat = 'uploaded';
      sPct = 0;
    } else if (workerBakedKnown) {
      if (avatarId && workerBakedSet.has(avatarId)) {
        sStat = 'ready';
        sPct = 100;
      } else {
        sStat = 'unbaked';
        sPct = 0;
      }
    } else if (lEntry) {
      const rawHist = String(lEntry.status || '').toLowerCase();
      if (latestJobStatus === 'cancelled' && (!rawHist || rawHist === 'queued' || rawHist === 'baking')) {
        sStat = 'cancelled';
        sPct = 0;
      } else {
        sStat = rawHist || 'unbaked';
        sPct = Number(lEntry.progress ?? (sStat === 'ready' ? 100 : 0)) || 0;
        sErr = String(lEntry.error_code || '');
      }
    } else if (!effectiveGpuAvailable) {
      sStat = 'mock_preview';
      sPct = 0;
    } else {
      sStat = 'unknown';
      sPct = 0;
    }

    const clampedPct = Math.max(0, Math.min(100, Math.round(sPct)));
    const { statusCls, statusLabel } = formatStateVisual(sStat, clampedPct, sErr);
    const bindings = Array.isArray(stateBindings[sid]) ? stateBindings[sid] : [];
    return {
      state_id: sid,
      avatar_id: avatarId,
      label: st.label || sid,
      status: sStat,
      progress: clampedPct,
      error_code: sErr,
      statusCls,
      statusLabel,
      bindings,
    };
  });

  const totalCount = jobStates.length;
  const readyCount = jobStates.filter((s) => s.status === 'ready').length;
  const unbakedCount = jobStates.filter((s) => s.status === 'unbaked').length;
  const uploadedCount = jobStates.filter((s) => s.status === 'uploaded').length;
  const needsBakeCount = unbakedCount + uploadedCount;
  const mockPreviewCount = jobStates.filter((s) => s.status === 'mock_preview').length;
  const unknownCount = jobStates.filter((s) => s.status === 'unknown').length;
  const allReady = totalCount > 0 && readyCount === totalCount;
  const readyPct = totalCount > 0 ? Math.round((readyCount / totalCount) * 100) : 0;

  const activeStatus = String(activeJob?.status || '').toLowerCase();
  const isActive = Boolean(activeJob && (activeStatus === 'queued' || activeStatus === 'baking'));
  const stage = String(latestJob?.stage || '').trim();
  const queuePos = Number(latestJob?.queue_position || 1) || 1;
  const errCode = String(latestJob?.error_code || '').trim();
  const errMsg = String(latestJob?.error_message || '').trim();

  let displayPct = readyPct;
  let badgeCls = 'badge-neutral';
  let badgeText = '';
  let fillCls = '';
  let metaLeftText = en ? `${readyCount}/${totalCount} states ready` : `${readyCount}/${totalCount} 态就绪`;
  let showBakeDot = false;
  let bakeDotDanger = false;

  if (isActive) {
    displayPct = Math.max(0, Math.min(100, Number(activeJob?.progress_pct ?? 0) || 0));
    badgeCls = 'badge-warn';
    fillCls = 'is-warn';
    badgeText = activeStatus === 'queued'
      ? (en ? `Queued · #${queuePos}` : `Queued · 第 ${queuePos} 位`)
      : (stage ? `Baking ${displayPct}% · ${stage}` : `Baking ${displayPct}%`);
    if (activeJob?.current_state) {
      metaLeftText = en ? `State: ${activeJob.current_state}` : `当前态：${activeJob.current_state}`;
    }
    showBakeDot = true;
  } else if (allReady) {
    displayPct = 100;
    badgeCls = 'badge-ok';
    badgeText = 'Ready';
    fillCls = 'is-ok';
  } else if (latestJobStatus === 'failed') {
    displayPct = readyPct;
    badgeCls = 'badge-danger';
    badgeText = errCode ? `Failed · ${errCode}` : 'Failed';
    fillCls = 'is-danger';
    showBakeDot = true;
    bakeDotDanger = true;
  } else if (needsBakeCount > 0) {
    displayPct = readyPct;
    badgeCls = 'badge-warn';
    fillCls = readyCount > 0 ? 'is-warn' : '';
    if (readyCount === 0 && unbakedCount === totalCount) {
      badgeText = en ? 'Unbaked' : '未烘焙';
    } else if (unbakedCount > 0) {
      badgeText = en ? `${needsBakeCount} state(s) unbaked` : `${needsBakeCount} 态未烘焙`;
    } else {
      badgeText = en ? `${uploadedCount} state(s) pending bake` : `${uploadedCount} 态待烘焙`;
    }
  } else if (!effectiveGpuAvailable && mockPreviewCount > 0) {
    displayPct = 0;
    badgeCls = 'badge-neutral';
    badgeText = en ? 'Mock preview' : '演练免烘';
    metaLeftText = en ? `${totalCount} states · Mock preview` : `共 ${totalCount} 态 · 演练免烘`;
  } else if (effectiveGpuAvailable && !workerBakedKnown && unknownCount > 0) {
    displayPct = 0;
    badgeCls = 'badge-neutral';
    badgeText = en ? 'Unverified' : '待确认';
    metaLeftText = en ? `${totalCount} states · Unverified` : `共 ${totalCount} 态 · 待确认`;
  } else if (latestJobStatus === 'cancelled') {
    displayPct = readyPct;
    badgeCls = 'badge-neutral';
    badgeText = en ? 'Cancelled' : '已取消';
  } else {
    displayPct = 0;
    badgeCls = 'badge-neutral';
    badgeText = !effectiveGpuAvailable
      ? (en ? 'Mock preview' : '演练免烘')
      : (workerBakedKnown ? (en ? 'Unbaked' : '未烘焙') : (en ? 'Unverified' : '待确认'));
    metaLeftText = en ? `${totalCount} states total` : `共 ${totalCount} 态`;
  }

  const workerOfflineHint = (effectiveGpuAvailable && !workerBakedKnown)
    ? (en ? 'GPU Worker not connected; unable to verify real bake status.' : '未连接 GPU Worker，暂无法核对真实烘焙状态')
    : '';

  const startButtonMode = allReady ? 'rebake_all' : 'bake_now';
  const startButtonLabel = startButtonMode === 'rebake_all'
    ? (en ? 'Re-bake All' : '全量重烘')
    : (en ? 'Bake Now' : '立即烘焙');
  const startButtonPrimary = Boolean(!allReady && needsBakeCount > 0 && effectiveGpuAvailable);
  const unreadyStateIds = jobStates
    .filter((s) => s.status !== 'ready')
    .map((s) => s.state_id)
    .filter(Boolean);
  const targetBakeStates = (
    !allReady
    && needsBakeCount > 0
    && unreadyStateIds.length > 0
    && unreadyStateIds.length < totalCount
  )
    ? unreadyStateIds
    : null;

  return {
    activeJob,
    latestJob,
    jobStates,
    totalCount,
    readyCount,
    unbakedCount,
    uploadedCount,
    needsBakeCount,
    allReady,
    displayPct,
    badgeCls,
    badgeText,
    fillCls,
    metaLeftText,
    errMsg,
    latestJobStatus,
    workerOnline,
    workerBakedKnown,
    effectiveGpuAvailable,
    workerOfflineHint,
    showBakeDot,
    bakeDotDanger,
    canCancel: isActive,
    canRetry: Boolean(latestJob && !isActive && (latestJobStatus === 'failed' || latestJobStatus === 'cancelled')),
    canStartBake: !isActive,
    startButtonMode,
    startButtonLabel,
    startButtonPrimary,
    targetBakeStates,
  };
}

export function isAvatarGreenScreen(av) {
  if (!av || typeof av !== 'object') return false;
  return av.background_preset === 'green_screen' || Boolean(av.is_green_screen);
}

export function getAvatarStyleKind(av) {
  if (!av || typeof av !== 'object') return 'real';
  const rawStyle = String(
    av.avatar_style || av.style || av.manifest?.avatar_style || av.manifest?.style || ''
  ).trim().toLowerCase();
  return (rawStyle === 'stylized_3d' || rawStyle === '3d') ? '3d' : 'real';
}

export function filterAvatars(avatars, { scene = 'all', bg = 'all', style = 'all' } = {}) {
  const list = Array.isArray(avatars) ? avatars : [];
  return list.filter((av) => {
    if (scene !== 'all' && getAvatarScene(av) !== scene) return false;
    if (bg === 'green_screen' && !isAvatarGreenScreen(av)) return false;
    if (bg === 'real_scene' && isAvatarGreenScreen(av)) return false;
    if (style !== 'all' && getAvatarStyleKind(av) !== style) return false;
    return true;
  });
}

export function computeAvatarFacetCounts(avatars, { scene = 'all', bg = 'all', style = 'all' } = {}) {
  const list = Array.isArray(avatars) ? avatars : [];
  const forScene = filterAvatars(list, { scene: 'all', bg, style });
  const byScene = new Map(AVATAR_SCENE_ORDER.map((k) => [k, 0]));
  for (const av of forScene) {
    const key = getAvatarScene(av);
    byScene.set(key, (byScene.get(key) || 0) + 1);
  }
  const forBg = filterAvatars(list, { scene, bg: 'all', style });
  let greenCount = 0;
  for (const av of forBg) {
    if (isAvatarGreenScreen(av)) greenCount += 1;
  }
  const forStyle = filterAvatars(list, { scene, bg, style: 'all' });
  let style3dCount = 0;
  for (const av of forStyle) {
    if (getAvatarStyleKind(av) === '3d') style3dCount += 1;
  }
  return {
    total: list.length,
    sceneTotal: forScene.length,
    byScene,
    byBg: {
      all: forBg.length,
      real_scene: forBg.length - greenCount,
      green_screen: greenCount,
    },
    byStyle: {
      all: forStyle.length,
      real: forStyle.length - style3dCount,
      '3d': style3dCount,
    },
  };
}

export function getAvatarHdDemoUrl(av) {
  const meta = resolveBuiltinMeta(av);
  return meta?.hdDemoUrl || '';
}

export function getAvatarShowcaseClips(av) {
  if (!av || typeof av !== 'object') return [];
  const raw = av.manifest?.showcase_clips;
  if (!Array.isArray(raw) || raw.length === 0) return [];
  const baseRaw = av.manifest?.asset_base_url || (av.storage_dir ? `/${av.storage_dir}` : '');
  const base = String(baseRaw).replace(/\/+$/, '');
  return raw
    .filter((c) => c && typeof c.file === 'string' && c.file.trim().length > 0)
    .map((c) => {
      const file = c.file.trim();
      return {
        ...c,
        file,
        url: `${base}/showcase/${encodeURIComponent(file)}`,
      };
    });
}

export function hasAvatarShowcaseClips(av) {
  return getAvatarShowcaseClips(av).length > 0;
}

export function formatAvatarMediaSpec(av) {
  if (!av || typeof av !== 'object') return '25fps';
  const resArr = av.manifest?.resolution;
  let resText = '';
  if (Array.isArray(resArr) && resArr.length === 2 && Number(resArr[0]) > 0 && Number(resArr[1]) > 0) {
    resText = `${Math.round(Number(resArr[0]))}×${Math.round(Number(resArr[1]))}`;
  } else if (typeof resArr === 'string' && /^\d+\s*[x×]\s*\d+$/i.test(resArr.trim())) {
    resText = resArr.trim().replace(/[x×\s]+/gi, '×');
  } else if (Number(av.width) > 0 && Number(av.height) > 0) {
    resText = `${Math.round(Number(av.width))}×${Math.round(Number(av.height))}`;
  }
  const fpsNum = Number(av.fps || av.manifest?.fps || 25);
  const fpsText = `${Math.round(Number.isFinite(fpsNum) && fpsNum > 0 ? fpsNum : 25)}fps`;
  return resText ? `${resText} · ${fpsText}` : fpsText;
}

export function formatLightboxTime(seconds, mode = 'floor') {
  const raw = Number(seconds);
  if (!Number.isFinite(raw) || raw <= 0) return '0:00';
  const total = mode === 'round' ? Math.round(raw) : Math.floor(raw);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins}:${String(secs).padStart(2, '0')}`;
}

function _isManifestZipPath(entryName) {
  const norm = String(entryName || '').replaceAll('\\', '/').replace(/^\/+/, '');
  if (!norm || norm.includes('__MACOSX') || norm.includes('..')) return 0;
  const parts = norm.split('/').filter(Boolean);
  if (parts.length === 1 && parts[0].toLowerCase() === 'manifest.json') return 2;
  if (parts.length === 2 && parts[1].toLowerCase() === 'manifest.json') return 1;
  return 0;
}

async function _decodeZipEntryPayload(compBytes, method) {
  if (method === 0) {
    return new TextDecoder('utf-8').decode(compBytes);
  }
  if (method === 8) {
    if (typeof DecompressionStream === 'undefined') return null;
    const ds = new DecompressionStream('deflate-raw');
    const stream = new Blob([compBytes]).stream().pipeThrough(ds);
    const buf = await new Response(stream).arrayBuffer();
    return new TextDecoder('utf-8').decode(new Uint8Array(buf));
  }
  return null;
}

function _parseManifestJsonObject(text) {
  if (!text) return null;
  try {
    const parsed = JSON.parse(text);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function _findZipEocdOffset(bytes) {
  const len = bytes.length;
  const minOffset = Math.max(0, len - 65557);
  for (let i = len - 22; i >= minOffset; i -= 1) {
    if (bytes[i] === 0x50 && bytes[i + 1] === 0x4b && bytes[i + 2] === 0x05 && bytes[i + 3] === 0x06) {
      return i;
    }
  }
  return -1;
}

function _findManifestInCentralDir(cdBytes) {
  const view = new DataView(cdBytes.buffer, cdBytes.byteOffset, cdBytes.byteLength);
  const decoder = new TextDecoder('utf-8');
  let off = 0;
  let best = null;
  while (off + 46 <= cdBytes.length) {
    if (view.getUint32(off, true) !== 0x02014b50) break;
    const method = view.getUint16(off + 10, true);
    const compSize = view.getUint32(off + 20, true);
    const fnLen = view.getUint16(off + 28, true);
    const extraLen = view.getUint16(off + 30, true);
    const commentLen = view.getUint16(off + 32, true);
    const localHeaderOffset = view.getUint32(off + 42, true);
    if (off + 46 + fnLen > cdBytes.length) break;
    const name = decoder.decode(cdBytes.subarray(off + 46, off + 46 + fnLen));
    const score = _isManifestZipPath(name);
    if (score > 0 && (!best || score > best.score)) {
      best = { score, method, compSize, localHeaderOffset };
      if (score === 2) break;
    }
    off += 46 + fnLen + extraLen + commentLen;
  }
  return best;
}

export async function extractManifestFromZipBytes(input) {
  try {
    const bytes = input instanceof Uint8Array
      ? input
      : (input instanceof ArrayBuffer ? new Uint8Array(input) : null);
    if (!bytes || bytes.length < 22) return null;
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const decoder = new TextDecoder('utf-8');

    // Fast path: manifest.json at local header 0 (ZIP_STORED or ZIP_DEFLATED without data descriptor)
    if (bytes.length >= 30 && view.getUint32(0, true) === 0x04034b50) {
      const flags = view.getUint16(6, true);
      const method = view.getUint16(8, true);
      const compSize = view.getUint32(18, true);
      const fnLen = view.getUint16(26, true);
      const extraLen = view.getUint16(28, true);
      const dataStart = 30 + fnLen + extraLen;
      if (dataStart <= bytes.length && (flags & 0x08) === 0 && compSize > 0 && dataStart + compSize <= bytes.length) {
        const name = decoder.decode(bytes.subarray(30, 30 + fnLen));
        if (_isManifestZipPath(name) === 2) {
          const text = await _decodeZipEntryPayload(bytes.subarray(dataStart, dataStart + compSize), method);
          const obj = _parseManifestJsonObject(text);
          if (obj) return obj;
        }
      }
    }

    // Standard path: EOCD -> Central Directory -> Local File Header
    const eocdOff = _findZipEocdOffset(bytes);
    if (eocdOff < 0 || eocdOff + 22 > bytes.length) return null;
    const cdSize = view.getUint32(eocdOff + 12, true);
    const cdOffset = view.getUint32(eocdOff + 16, true);
    if (cdOffset + cdSize > bytes.length) return null;
    const entry = _findManifestInCentralDir(bytes.subarray(cdOffset, cdOffset + cdSize));
    if (!entry) return null;
    const lfh = entry.localHeaderOffset;
    if (lfh + 30 > bytes.length || view.getUint32(lfh, true) !== 0x04034b50) return null;
    const lfhFnLen = view.getUint16(lfh + 26, true);
    const lfhExtraLen = view.getUint16(lfh + 28, true);
    const dataStart = lfh + 30 + lfhFnLen + lfhExtraLen;
    if (dataStart + entry.compSize > bytes.length) return null;
    const text = await _decodeZipEntryPayload(bytes.subarray(dataStart, dataStart + entry.compSize), entry.method);
    return _parseManifestJsonObject(text);
  } catch {
    return null;
  }
}

export async function readManifestFromZipFile(fileOrBytes) {
  if (!fileOrBytes) return null;
  if (fileOrBytes instanceof Uint8Array || fileOrBytes instanceof ArrayBuffer) {
    return extractManifestFromZipBytes(fileOrBytes);
  }
  if (typeof fileOrBytes.slice !== 'function' || typeof fileOrBytes.size !== 'number') {
    return null;
  }
  try {
    const size = fileOrBytes.size;
    if (size < 22) return null;

    // Fast path: read only first 64 KiB when manifest.json is stored at offset 0
    const headBuf = new Uint8Array(await fileOrBytes.slice(0, Math.min(size, 65536)).arrayBuffer());
    if (headBuf.length >= 30) {
      const headView = new DataView(headBuf.buffer, headBuf.byteOffset, headBuf.byteLength);
      if (headView.getUint32(0, true) === 0x04034b50) {
        const flags = headView.getUint16(6, true);
        const method = headView.getUint16(8, true);
        const compSize = headView.getUint32(18, true);
        const fnLen = headView.getUint16(26, true);
        const extraLen = headView.getUint16(28, true);
        const dataStart = 30 + fnLen + extraLen;
        if (30 + fnLen <= headBuf.length && (flags & 0x08) === 0 && compSize > 0 && compSize <= 8 * 1024 * 1024 && dataStart + compSize <= size) {
          const name = new TextDecoder('utf-8').decode(headBuf.subarray(30, 30 + fnLen));
          if (_isManifestZipPath(name) === 2) {
            const payload = dataStart + compSize <= headBuf.length
              ? headBuf.subarray(dataStart, dataStart + compSize)
              : new Uint8Array(await fileOrBytes.slice(dataStart, dataStart + compSize).arrayBuffer());
            const text = await _decodeZipEntryPayload(payload, method);
            const obj = _parseManifestJsonObject(text);
            if (obj) return obj;
          }
        }
      }
    }

    // Fallback: slice EOCD tail -> Central Directory -> Local File Header -> entry payload
    const tailLen = Math.min(size, 65557);
    const tailBytes = new Uint8Array(await fileOrBytes.slice(size - tailLen, size).arrayBuffer());
    const eocdOff = _findZipEocdOffset(tailBytes);
    if (eocdOff < 0 || eocdOff + 22 > tailBytes.length) return null;
    const tailView = new DataView(tailBytes.buffer, tailBytes.byteOffset, tailBytes.byteLength);
    const cdSize = tailView.getUint32(eocdOff + 12, true);
    const cdOffset = tailView.getUint32(eocdOff + 16, true);
    if (cdOffset + cdSize > size || cdSize > 4 * 1024 * 1024) return null;
    const cdBytes = new Uint8Array(await fileOrBytes.slice(cdOffset, cdOffset + cdSize).arrayBuffer());
    const entry = _findManifestInCentralDir(cdBytes);
    if (!entry || entry.compSize <= 0 || entry.compSize > 8 * 1024 * 1024) return null;
    const lfhHeader = new Uint8Array(await fileOrBytes.slice(entry.localHeaderOffset, Math.min(size, entry.localHeaderOffset + 30)).arrayBuffer());
    if (lfhHeader.length < 30) return null;
    const lfhView = new DataView(lfhHeader.buffer, lfhHeader.byteOffset, lfhHeader.byteLength);
    if (lfhView.getUint32(0, true) !== 0x04034b50) return null;
    const lfhFnLen = lfhView.getUint16(26, true);
    const lfhExtraLen = lfhView.getUint16(28, true);
    const dataStart = entry.localHeaderOffset + 30 + lfhFnLen + lfhExtraLen;
    if (dataStart + entry.compSize > size) return null;
    const compBytes = new Uint8Array(await fileOrBytes.slice(dataStart, dataStart + entry.compSize).arrayBuffer());
    const text = await _decodeZipEntryPayload(compBytes, entry.method);
    return _parseManifestJsonObject(text);
  } catch {
    return null;
  }
}

export function parseTalkAliveManifestPreview(manifest, lang = 'zh') {
  if (!manifest || typeof manifest !== 'object') return null;
  const hasStates = Boolean(manifest.states && typeof manifest.states === 'object');
  const isRecognized = manifest.talkalive_import_bundle === true
    || (hasStates && Boolean(manifest.emotion_slots || manifest.scene_preset || manifest.avatar_pack));
  if (!isRecognized) return null;

  const en = lang === 'en';
  const rawScene = String(manifest.scene || manifest.scene_preset || '').trim().toLowerCase();
  const mappedScene = rawScene === 'showroom_explain' ? 'showroom_presenter' : rawScene;
  const scene = (mappedScene === 'showroom_presenter' || mappedScene === 'livestream_host' || mappedScene === 'stylized_3d')
    ? mappedScene
    : 'custom';
  const rawStyle = String(manifest.avatar_style || '').trim().toLowerCase();
  const avatar_style = rawStyle === 'stylized_3d' ? 'stylized_3d' : 'realistic';
  const rawLip = String(manifest.lip_mode || '').trim().toLowerCase();
  const lip_mode = (rawLip === 'closed_lips' || rawLip === 'animated_talk')
    ? rawLip
    : (avatar_style === 'stylized_3d' ? 'animated_talk' : 'closed_lips');
  const rawBg = String(manifest.background_preset || '').trim().toLowerCase();
  const background_preset = (rawBg === 'green_screen' || manifest.chroma_key_recommended === true)
    ? 'green_screen'
    : 'real_scene';
  const state_count = Array.isArray(manifest.states)
    ? manifest.states.length
    : Object.keys(manifest.states || {}).length;
  const fpsNum = Number(manifest.fps || 25);
  const fps = Number.isFinite(fpsNum) && fpsNum > 0 ? Math.round(fpsNum) : 25;
  const display_name = String(manifest.display_name || manifest.avatar_key || manifest.character_id || '').trim();
  const bgLabel = background_preset === 'green_screen'
    ? (en ? 'Green screen' : '纯绿幕')
    : (en ? 'Real scene' : '固定实景');
  const message = en
    ? `Recognized TalkAlive avatar pack: ${state_count} states · ${fps}fps · ${bgLabel}. Settings auto-filled — click Import to finish.`
    : `已识别 TalkAlive 标准形象包：${state_count} 态 · ${fps}fps · ${bgLabel}，配置已自动填充，直接点击导入即可`;

  return {
    display_name,
    scene,
    avatar_style,
    lip_mode,
    background_preset,
    state_count,
    fps,
    prebuilt_25fps_cfr: Boolean(manifest.prebuilt_25fps_cfr),
    message,
  };
}

export function getAvatarPosterUrl(av, version = '43') {
  const customPoster = String(av?.manifest?.poster || '').trim();
  if (
    customPoster
    && !customPoster.includes('/')
    && !customPoster.includes('\\')
    && !customPoster.includes('..')
    && !customPoster.includes('\0')
    && /\.(png|jpe?g|webp)$/i.test(customPoster)
  ) {
    const rawBase = av?.manifest?.asset_base_url
      || (av?.storage_dir ? `/${String(av.storage_dir).replace(/^\/+/, '')}` : '')
      || (av?.avatar_key ? `/data/avatars/${encodeURIComponent(av.avatar_key)}` : '');
    const base = String(rawBase).replace(/\/+$/, '');
    if (base) {
      return `${base}/${encodeURIComponent(customPoster)}`;
    }
  }
  const idleId = String(av?.manifest?.states?.idle?.avatar_id || av?.states?.idle?.avatar_id || '').trim();
  if (idleId && KNOWN_POSTER_IDS.has(idleId)) {
    return `/admin/posters/${encodeURIComponent(idleId)}.jpg?v=${encodeURIComponent(version)}`;
  }
  const meta = resolveBuiltinMeta(av);
  if (meta?.poster) {
    return `/admin/posters/${encodeURIComponent(meta.poster)}?v=${encodeURIComponent(version)}`;
  }
  return '';
}

export function getEmotionProfileLabel(profile, lang = 'zh') {
  const key = String(profile || 'demo_9state').trim();
  const en = lang === 'en';
  if (key === 'demo_9state') return en ? 'Standard 9-State' : '标准九态表情';
  return key;
}

const VOICE_LABELS = {
  'zh-CN-XiaoxiaoNeural': { zh: '晓晓 · 中文女声', en: 'Xiaoxiao · Chinese (F)' },
  'zh-CN-XiaoyiNeural': { zh: '晓伊 · 中文女声', en: 'Xiaoyi · Chinese (F)' },
  'zh-CN-YunxiNeural': { zh: '云希 · 中文男声', en: 'Yunxi · Chinese (M)' },
  'zh-CN-YunjianNeural': { zh: '云健 · 中文男声', en: 'Yunjian · Chinese (M)' },
  'en-US-AriaNeural': { zh: 'Aria · 英文女声', en: 'Aria · English (F)' },
  'en-US-GuyNeural': { zh: 'Guy · 英文男声', en: 'Guy · English (M)' },
  zf_001: { zh: 'Kokoro 暖声女声', en: 'Kokoro Warm Female' },
  zf_002: { zh: 'Kokoro 柔和女声', en: 'Kokoro Soft Female' },
  zf_003: { zh: 'Kokoro 清亮女声', en: 'Kokoro Clear Female' },
  zm_009: { zh: 'Kokoro 稳重男声', en: 'Kokoro Steady Male' },
  zm_010: { zh: 'Kokoro 自然男声', en: 'Kokoro Natural Male' },
  af_maple: { zh: 'Kokoro Maple 女声', en: 'Kokoro Maple (F)' },
  af_sol: { zh: 'Kokoro Sol 女声', en: 'Kokoro Sol (F)' },
  bf_vale: { zh: 'Kokoro Vale 英式女声', en: 'Kokoro Vale (UK F)' },
  alloy: { zh: 'Alloy · 均衡中性', en: 'OpenAI Alloy' },
  echo: { zh: 'Echo · 沉稳男声', en: 'OpenAI Echo' },
  fable: { zh: 'Fable · 叙事男声', en: 'OpenAI Fable' },
  onyx: { zh: 'Onyx · 低沉男声', en: 'OpenAI Onyx' },
  nova: { zh: 'Nova · 清亮女声', en: 'OpenAI Nova' },
  shimmer: { zh: 'Shimmer · 柔和女声', en: 'OpenAI Shimmer' },
  off: { zh: '静音字幕', en: 'Muted Subtitles' },
};

export function getVoiceDisplayLabel(voice, lang = 'zh') {
  const en = lang === 'en';
  const pv = typeof voice === 'string'
    ? voice.trim()
    : String(voice?.provider_voice || voice?.providerVoice || '').trim();
  if (pv && VOICE_LABELS[pv]) {
    return en ? VOICE_LABELS[pv].en : VOICE_LABELS[pv].zh;
  }
  const raw = typeof voice === 'string'
    ? ''
    : String(voice?.display_name || voice?.voice_name || pv || '').trim();
  return raw.replace(/（[^）]*默认[^）]*）/g, '').trim() || raw || pv;
}

export function resolveActiveKnowledgePlugin(modelConfigs, effectiveRuntimeSlots = null) {
  const list = Array.isArray(modelConfigs) ? modelConfigs : [];
  const active = list.filter(
    (m) => m
      && m.slot === 'knowledge'
      && m.is_enabled === true
      && (m.provider_id === 'local_docs' || m.provider_id === 'ragflow')
  );
  if (active.length > 0) {
    return active.find((m) => m.is_default) || active[0];
  }
  const effKb = effectiveRuntimeSlots?.knowledge;
  if (
    effKb
    && effKb.enabled === true
    && (effKb.provider === 'local_docs' || effKb.provider === 'ragflow')
  ) {
    return {
      id: null,
      slot: 'knowledge',
      provider_id: effKb.provider,
      is_enabled: true,
      is_default: true,
      source: effKb.source || 'yaml',
      params: { base_url: effKb.base_url || '' },
    };
  }
  return null;
}

export function buildCurlHeartbeat(origin, token, roleId = '') {
  const body = JSON.stringify({ client_version: '1.0.0', ...(roleId ? { role_id: roleId } : {}) });
  return `curl -X POST "${origin}/api/v1/device/heartbeat" \\\n  -H "Authorization: Bearer ${token}" \\\n  -H "Content-Type: application/json" \\\n  -d '${body}'`;
}

export function createApiClient({
  fetchImpl = (...args) => fetch(...args),
  onUnauthorized = () => {},
} = {}) {
  let adminToken = '';

  async function request(path, options = {}) {
    const method = String(options.method || 'GET').toUpperCase();
    const headers = new Headers(options.headers || {});
    if (adminToken) {
      headers.set('X-Admin-Token', adminToken);
    }
    let body = options.body;
    if (body && !(body instanceof FormData) && typeof body === 'object') {
      headers.set('Content-Type', 'application/json');
      body = JSON.stringify(body);
    }

    const resp = await fetchImpl(path, {
      ...options,
      method,
      headers,
      body,
      credentials: 'same-origin',
    });

    if (options.rawResponse) {
      if (!resp.ok) {
        let errPayload = null;
        try {
          errPayload = await resp.json();
        } catch {
          errPayload = null;
        }
        const err = parseApiError(resp.status, errPayload);
        if (resp.status === 401 && !options.skipAuthRedirect) onUnauthorized(err);
        throw err;
      }
      return resp;
    }

    let payload = null;
    try {
      payload = await resp.json();
    } catch {
      payload = null;
    }

    if (!resp.ok) {
      const err = parseApiError(resp.status, payload);
      if (resp.status === 401 && !options.skipAuthRedirect) onUnauthorized(err);
      throw err;
    }
    return payload;
  }

  return {
    getAdminToken: () => adminToken,
    setAdminToken: (token) => {
      adminToken = String(token || '').trim();
    },
    get: (path, opts) => request(path, { ...opts, method: 'GET' }),
    post: (path, body, opts) => request(path, { ...opts, method: 'POST', body }),
    put: (path, body, opts) => request(path, { ...opts, method: 'PUT', body }),
    patch: (path, body, opts) => request(path, { ...opts, method: 'PATCH', body }),
    del: (path, opts) => request(path, { ...opts, method: 'DELETE' }),
    raw: (path, opts) => request(path, { ...opts, rawResponse: true }),
    listAdminSessions: () => request('/api/v1/admin/sessions', { method: 'GET' }),
    closeAdminSession: (id) => request(`/api/v1/admin/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' }),
    cleanupAdminSessions: () => request('/api/v1/admin/sessions/cleanup', { method: 'POST', body: {} }),
  };
}

export function listAdminSessions(client) {
  return client.get('/api/v1/admin/sessions');
}

export function closeAdminSession(client, id) {
  return client.del(`/api/v1/admin/sessions/${encodeURIComponent(id)}`);
}

export function cleanupAdminSessions(client) {
  return client.post('/api/v1/admin/sessions/cleanup', {});
}
