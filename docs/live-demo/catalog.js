/**
 * TalkAlive Live Demo — Catalog loader, 3D cascade solver, URL query sync, and CLI renderer.
 * Pure ES module (zero build, zero framework).
 */

export const DEFAULT_STATUS_ORDER = [
  'interactive',
  'clips',
  'partial',
  'keyframes',
  'probe',
  'missing',
];

export function getStatusRank(catalog, status) {
  const order = Array.isArray(catalog?.status_order) && catalog.status_order.length > 0
    ? catalog.status_order
    : DEFAULT_STATUS_ORDER;
  const idx = order.indexOf(status);
  return idx >= 0 ? idx : order.length;
}

export function isPublicStateEntry(entry) {
  return Boolean(entry && (entry.qc === 'pass' || entry.qc === 'probe'));
}

export function findModel(catalog, rawId) {
  const key = String(rawId || '').trim().toLowerCase();
  if (!key) return null;
  for (const m of catalog?.models || []) {
    if (m.id.toLowerCase() === key) return m;
    if (Array.isArray(m.aliases) && m.aliases.some((a) => String(a).toLowerCase() === key)) {
      return m;
    }
  }
  return null;
}

export function findScene(catalog, rawId) {
  const key = String(rawId || '').trim().toLowerCase();
  if (!key) return null;
  for (const s of catalog?.scenes || []) {
    if (s.id.toLowerCase() === key || String(s.preset_id || '').toLowerCase() === key) {
      return s;
    }
    if (Array.isArray(s.aliases) && s.aliases.some((a) => String(a).toLowerCase() === key)) {
      return s;
    }
  }
  return null;
}

export function findCharacterInScene(catalog, sceneId, rawAvatarKeyOrId) {
  const key = String(rawAvatarKeyOrId || '').trim().toLowerCase();
  if (!key) return null;
  for (const ch of catalog?.characters || []) {
    if (ch.scene !== sceneId) continue;
    if (ch.key.toLowerCase() === key || ch.id.toLowerCase() === key) {
      return ch;
    }
  }
  return null;
}

export function getCombo(catalog, modelId, sceneId, avatarKeyOrId) {
  const ch = findCharacterInScene(catalog, sceneId, avatarKeyOrId);
  if (!ch) return null;
  return (catalog?.combos || []).find(
    (c) => c.model === modelId && c.scene === sceneId && c.character === ch.id,
  ) || null;
}

export function getComboByIds(catalog, modelId, sceneId, charId) {
  return (catalog?.combos || []).find(
    (c) => c.model === modelId && c.scene === sceneId && c.character === charId,
  ) || null;
}

export function getScenesForModel(catalog, modelId) {
  return (catalog?.scenes || []).map((scene) => {
    const chars = (catalog?.characters || []).filter((c) => c.scene === scene.id);
    const combos = chars
      .map((c) => getComboByIds(catalog, modelId, scene.id, c.id))
      .filter(Boolean);
    combos.sort((a, b) => getStatusRank(catalog, a.status) - getStatusRank(catalog, b.status));
    const best = combos[0] || null;
    const status = best?.status || 'missing';
    return {
      scene,
      status,
      badge_zh: best?.badge_zh || null,
      disabled_reason_zh: status === 'missing' ? (best?.disabled_reason_zh || '暂无该场景素材') : null,
      bestCombo: best,
    };
  });
}

export function getCharactersForScene(catalog, modelId, sceneId) {
  return (catalog?.characters || [])
    .filter((c) => c.scene === sceneId)
    .map((character) => {
      const combo = getComboByIds(catalog, modelId, sceneId, character.id);
      const status = combo?.status || 'missing';
      return {
        character,
        combo,
        status,
        badge_zh: combo?.badge_zh || null,
        disabled_reason_zh: status === 'missing' ? (combo?.disabled_reason_zh || '暂无该人物素材') : null,
      };
    });
}

export function parseQuerySelection(search, catalog, storedSel = null) {
  const params = new URLSearchParams(search || '');
  const defaults = catalog?.defaults || { model: 'gflow', scene: 'showroom', avatar: 'female', view: 'stage' };
  const legacyMap = catalog?.legacy_avatar_map || {};

  const rawModel = params.get('model');
  const rawScene = params.get('scene');
  const rawAvatar = params.get('avatar');
  const rawView = params.get('view');
  const rawState = params.get('state');
  const rawCmp = params.get('cmp');

  let model = findModel(catalog, rawModel)?.id || null;
  let scene = findScene(catalog, rawScene)?.id || null;
  let avatar = rawAvatar ? String(rawAvatar).trim().toLowerCase() : null;

  // Legacy compatibility: ?avatar=3d|male|female with no scene/model
  if (!scene && avatar && legacyMap[avatar]) {
    const mapped = legacyMap[avatar];
    scene = mapped.scene;
    if (!model) model = mapped.model;
    avatar = mapped.avatar;
  }

  // Fallback to localStorage only when URL has no explicit selection
  const hasUrlTuple = Boolean(rawModel || rawScene || rawAvatar);
  if (!hasUrlTuple && storedSel && typeof storedSel === 'object') {
    if (!model && findModel(catalog, storedSel.model)) model = findModel(catalog, storedSel.model).id;
    if (!scene && findScene(catalog, storedSel.scene)) scene = findScene(catalog, storedSel.scene).id;
    if (!avatar && storedSel.avatar) avatar = String(storedSel.avatar).trim().toLowerCase();
  }

  if (!model) model = defaults.model;
  if (!scene) scene = defaults.scene;

  const sceneChars = (catalog?.characters || []).filter((c) => c.scene === scene);
  if (!avatar || !findCharacterInScene(catalog, scene, avatar)) {
    avatar = sceneChars[0]?.key || defaults.avatar;
  }

  const view = rawView === 'compare' ? 'compare' : (rawView === 'stage' ? 'stage' : defaults.view);

  const cmp = [];
  if (rawCmp) {
    for (const token of rawCmp.split(',')) {
      const m = findModel(catalog, token);
      if (m && !cmp.includes(m.id)) cmp.push(m.id);
    }
  }
  if (cmp.length === 0) {
    for (const m of catalog?.models || []) cmp.push(m.id);
  }

  return {
    model,
    scene,
    avatar,
    view,
    state: rawState ? String(rawState).trim() : '',
    cmp,
  };
}

export function resolveCascadeSelection(catalog, desired, { lang = 'zh' } = {}) {
  const modelObj = findModel(catalog, desired.model) || catalog.models[0];
  const modelId = modelObj.id;

  const sceneChoices = getScenesForModel(catalog, modelId);
  let targetSceneId = findScene(catalog, desired.scene)?.id || catalog.defaults.scene;
  let targetAvatarKey = desired.avatar || '';
  let fallbackNotice = '';

  let combo = getCombo(catalog, modelId, targetSceneId, targetAvatarKey);

  // If requested combination is missing or not found, pick best available scene/character for this model
  if (!combo || combo.status === 'missing') {
    const requestedSceneObj = findScene(catalog, targetSceneId);
    const requestedCharObj = requestedSceneObj ? findCharacterInScene(catalog, targetSceneId, targetAvatarKey) : null;

    // First try another character in the same scene
    const sameSceneAvailable = getCharactersForScene(catalog, modelId, targetSceneId)
      .filter((item) => item.combo && item.status !== 'missing')
      .sort((a, b) => getStatusRank(catalog, a.status) - getStatusRank(catalog, b.status));

    if (sameSceneAvailable.length > 0) {
      const picked = sameSceneAvailable[0];
      targetAvatarKey = picked.character.key;
      combo = picked.combo;
      fallbackNotice = lang === 'en'
        ? `${modelObj.label_en || modelObj.label_zh} lacks "${requestedSceneObj?.label_en || targetSceneId} · ${requestedCharObj?.label_zh || desired.avatar}", switched to ${picked.character.label_zh}.`
        : `${modelObj.label_zh} 暂无「${requestedSceneObj?.label_zh || targetSceneId}·${requestedCharObj?.label_zh || desired.avatar}」，已自动切到「${picked.character.label_zh}」。`;
    } else {
      const bestScenes = sceneChoices
        .filter((s) => s.bestCombo && s.status !== 'missing')
        .sort((a, b) => getStatusRank(catalog, a.status) - getStatusRank(catalog, b.status));

      if (bestScenes.length > 0) {
        const pickedScene = bestScenes[0];
        const pickedChar = (catalog.characters || []).find((c) => c.id === pickedScene.bestCombo.character);
        targetSceneId = pickedScene.scene.id;
        targetAvatarKey = pickedChar?.key || '';
        combo = pickedScene.bestCombo;
        fallbackNotice = lang === 'en'
          ? `${modelObj.label_en || modelObj.label_zh} lacks "${requestedSceneObj?.label_en || desired.scene}", switched to ${pickedScene.scene.label_en || pickedScene.scene.label_zh}.`
          : `${modelObj.label_zh} 暂无「${requestedSceneObj?.label_zh || desired.scene}${requestedCharObj ? `·${requestedCharObj.label_zh}` : ''}」，已切到「${pickedScene.scene.label_zh}${pickedChar ? `·${pickedChar.label_zh}` : ''}」。`;
      } else {
        // Global safety fallback to defaults
        const def = catalog.defaults;
        targetSceneId = def.scene;
        targetAvatarKey = def.avatar;
        combo = getCombo(catalog, def.model, def.scene, def.avatar);
      }
    }
  }

  return {
    selection: {
      model: combo?.model || modelId,
      scene: combo?.scene || targetSceneId,
      avatar: targetAvatarKey,
      view: desired.view === 'compare' ? 'compare' : 'stage',
      state: desired.state || '',
      cmp: Array.isArray(desired.cmp) && desired.cmp.length > 0
        ? desired.cmp
        : (catalog.models || []).map((m) => m.id),
    },
    combo,
    fallbackNotice,
  };
}

export function buildQueryString(sel) {
  const params = new URLSearchParams();
  if (sel.model) params.set('model', sel.model);
  if (sel.scene) params.set('scene', sel.scene);
  if (sel.avatar) params.set('avatar', sel.avatar);
  if (sel.view && sel.view !== 'stage') params.set('view', sel.view);
  if (sel.state) params.set('state', sel.state);
  if (sel.view === 'compare' && Array.isArray(sel.cmp) && sel.cmp.length > 0) {
    params.set('cmp', sel.cmp.join(','));
  }
  const qs = params.toString();
  return qs ? `?${qs}` : '';
}

export function renderCliTemplate(catalog, combo) {
  if (!combo) return { yamlText: '', cmdText: '', fullText: '' };
  const tpl = catalog?.cli_templates?.[combo.cli_template || combo.model];
  if (!tpl) return { yamlText: '', cmdText: '', fullText: '' };
  const vars = combo.cli_vars || {};
  const subst = (line) => String(line).replace(/\{([a-zA-Z0-9_]+)\}/g, (_, k) => vars[k] ?? `{${k}}`);
  const yamlText = (tpl.yaml || []).map(subst).join('\n');
  const cmdText = (tpl.cmd || []).map(subst).join('\n');
  const fullText = [
    '# my_avatar.yaml',
    yamlText,
    '',
    '# run',
    cmdText,
  ].join('\n');
  return { yamlText, cmdText, fullText };
}

export function validateCatalogBasic(data) {
  if (!data || typeof data !== 'object') return false;
  if (data.schema_version !== 'catalog/1') return false;
  for (const key of ['models', 'scenes', 'characters', 'combos']) {
    if (!Array.isArray(data[key]) || data[key].length === 0) return false;
  }
  if (!data.defaults || typeof data.defaults !== 'object') return false;
  return true;
}

export async function loadCatalog(url = './catalog.json', fetchFn = globalThis.fetch) {
  const resp = await fetchFn(url, { cache: 'no-cache' });
  if (!resp.ok) {
    throw new Error(`catalog.json HTTP ${resp.status}`);
  }
  const data = await resp.json();
  if (!validateCatalogBasic(data)) {
    throw new Error('Invalid catalog/1 schema');
  }
  return data;
}
