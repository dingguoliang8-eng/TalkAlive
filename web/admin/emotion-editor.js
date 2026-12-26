/**
 * Emotion Token Mapping Wide Modal Editor v2 (max-width: 960px).
 * Shared by #avatars detail drawer ("情绪映射" Tab) and #roles/<id> workbench.
 * Pure Light Precision design matching emotion_editor_v2_spec.md.
 */

import { escapeHtml } from '/admin/static/api.js?v=43';

const EMO_TOKEN_RE = /^[a-z_]{2,24}$/;

const ICON_ALERT = '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="8" cy="8" r="6.2"/><path d="M8 5v3.6M8 11.2h.01" stroke-linecap="round"/></svg>';
const ICON_INFO = '<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="8" cy="8" r="6.2"/><path d="M8 7.2v3.6M8 4.8h.01" stroke-linecap="round"/></svg>';
const ICON_PLAY = '<svg width="7" height="8" viewBox="0 0 8 9" fill="currentColor" aria-hidden="true"><path d="M1 0.8L7.2 4.5L1 8.2V0.8Z"/></svg>';
const ICON_MORE = '<svg width="14" height="14" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><circle cx="3.2" cy="8" r="1.25"/><circle cx="8" cy="8" r="1.25"/><circle cx="12.8" cy="8" r="1.25"/></svg>';

function sourceBadgeMeta(source, targetType, en, isBuiltin = false) {
  if (source === 'role_override') {
    return {
      cls: 'emo-source-pill',
      label: en ? 'Customized for role' : '已为本角色自定义',
      canReset: targetType === 'role',
      isDraft: false,
    };
  }
  if (source === 'avatar_default') {
    return {
      cls: 'emo-source-pill',
      label: targetType === 'role'
        ? (en ? 'Following avatar default' : '跟随形象默认')
        : (en ? 'Avatar default (modified)' : '形象默认（已修改）'),
      canReset: targetType === 'avatar',
      isDraft: false,
    };
  }
  if (source === 'manifest_auto' && !isBuiltin) {
    return {
      cls: 'emo-source-pill is-draft',
      label: en ? 'Auto-draft from pack' : '新导入草稿',
      canReset: false,
      isDraft: true,
    };
  }
  return {
    cls: 'emo-source-pill',
    label: targetType === 'role'
      ? (en ? 'Following avatar default' : '跟随形象默认')
      : (en ? 'Avatar default' : '形象默认'),
    canReset: false,
    isDraft: false,
  };
}

function validateDraftLocally(rows, availableStates, keywordRules, en = false) {
  const rowErrors = new Map(); // idx -> { token?: string, description?: string, variants?: string, alias?: string }
  const summary = [];
  const seenNames = new Map(); // name -> { idx, kind }
  const validStateIds = new Set((availableStates || []).map((s) => s.state_id));
  const checkStates = validStateIds.size > 0;

  let idleCount = 0;
  let speakingCount = 0;
  let enabledCount = 0;
  const enabledTokens = new Set();

  const setErr = (idx, field, msg) => {
    const cur = rowErrors.get(idx) || {};
    cur[field] = msg;
    rowErrors.set(idx, cur);
  };

  rows.forEach((row, idx) => {
    const tok = String(row.token || '').trim();
    const desc = String(row.description || '').trim();
    if (!EMO_TOKEN_RE.test(tok)) {
      const msg = en ? 'Lowercase letters & underscore (2–24 chars)' : '仅小写字母与下划线（2–24 位）';
      setErr(idx, 'token', msg);
      summary.push(
        en
          ? `Row ${idx + 1} token "${tok || 'empty'}" is invalid: lowercase letters & underscore only (2–24 chars)`
          : `第 ${idx + 1} 行 token「${tok || '空'}」格式非法，仅允许小写字母与下划线（2–24 位）`,
      );
    } else if (seenNames.has(tok)) {
      const prev = seenNames.get(tok);
      const kindTxt = prev.kind === 'alias' ? (en ? 'alias' : '别名') : (en ? 'token' : '情绪词');
      const msg = en ? `Duplicates row ${prev.idx + 1} ${kindTxt}` : `与第 ${prev.idx + 1} 行${kindTxt}重复`;
      setErr(idx, 'token', msg);
      summary.push(en ? `token [${tok}] ${msg}` : `token [${tok}] ${msg}`);
    } else {
      seenNames.set(tok, { idx, kind: 'token' });
    }

    if (row.enabled) {
      enabledCount += 1;
      if (EMO_TOKEN_RE.test(tok)) enabledTokens.add(tok);
      if (row.is_idle) idleCount += 1;
      if (row.is_default_speaking) speakingCount += 1;
      if (!desc) {
        const msg = en ? 'Describe when to use this emotion' : '请填写什么时候使用该情绪';
        setErr(idx, 'description', msg);
        summary.push(en ? `[${tok || `#${idx + 1}`}] description is required` : `[${tok || `#${idx + 1}`}] 触发描述不能为空`);
      } else if (desc.length > 120) {
        const msg = en ? 'Max 120 characters' : '不能超过 120 字';
        setErr(idx, 'description', msg);
        summary.push(en ? `[${tok || `#${idx + 1}`}] description exceeds 120 chars` : `[${tok || `#${idx + 1}`}] 触发描述超过 120 字`);
      }
      const vars = Array.isArray(row.variants) ? row.variants : [];
      if (vars.length === 0) {
        setErr(idx, 'variants', en ? 'Bind at least 1 clip' : '至少绑定 1 条底片');
        summary.push(en ? `[${tok || `#${idx + 1}`}] must bind at least 1 clip` : `[${tok || `#${idx + 1}`}] 至少绑定 1 条对应动作`);
      } else if (checkStates) {
        for (const v of vars) {
          if (v.state_id && !validStateIds.has(v.state_id)) {
            setErr(idx, 'variants', en ? `Clip "${v.state_id}" not found` : `底片「${v.state_id}」不存在`);
            summary.push(en ? `[${tok || `#${idx + 1}`}] clip "${v.state_id}" not found` : `[${tok || `#${idx + 1}`}] 底片「${v.state_id}」不存在`);
            break;
          }
        }
      }
    }

    if (Array.isArray(row.aliases)) {
      for (const aRaw of row.aliases) {
        const alias = String(aRaw || '').trim();
        if (!alias) continue;
        if (!EMO_TOKEN_RE.test(alias)) {
          setErr(idx, 'alias', en ? `Invalid alias "${alias}"` : `别名「${alias}」格式非法`);
          summary.push(en ? `[${tok || `#${idx + 1}`}] invalid alias "${alias}"` : `[${tok || `#${idx + 1}`}] 别名「${alias}」格式非法`);
        } else if (seenNames.has(alias)) {
          setErr(idx, 'alias', en ? `Alias "${alias}" conflicts` : `别名「${alias}」冲突`);
          summary.push(en ? `[${tok || `#${idx + 1}`}] alias "${alias}" conflicts` : `[${tok || `#${idx + 1}`}] 别名「${alias}」冲突`);
        } else {
          seenNames.set(alias, { idx, kind: 'alias' });
        }
      }
    }
  });

  if (idleCount !== 1) {
    summary.push(
      en
        ? (idleCount === 0 ? 'Exactly 1 enabled idle fallback action is required' : `Only 1 idle fallback allowed (got ${idleCount})`)
        : (idleCount === 0 ? '必须且只能指定 1 个启用中的「没说话 / 说完时」动作' : `「没说话 / 说完时」动作只能有 1 个（当前 ${idleCount} 个）`),
    );
  }
  if (speakingCount !== 1) {
    summary.push(
      en
        ? (speakingCount === 0 ? 'Exactly 1 enabled default speaking action is required' : `Only 1 default speaking action allowed (got ${speakingCount})`)
        : (speakingCount === 0 ? '必须且只能指定 1 个启用中的「模型忘了标情绪时」动作' : `「模型忘了标情绪时」动作只能有 1 个（当前 ${speakingCount} 个）`),
    );
  }
  if (enabledCount === 0) {
    summary.push(en ? 'At least 1 emotion row must be enabled' : '至少需要启用 1 条情绪映射');
  }

  if (Array.isArray(keywordRules)) {
    keywordRules.forEach((rule, kIdx) => {
      const pat = String(rule.pattern || '').trim();
      if (!pat) return;
      try {
        // eslint-disable-next-line no-new
        new RegExp(pat, 'i');
      } catch {
        summary.push(en ? `Keyword rule #${kIdx + 1} regex is invalid` : `关键词规则 #${kIdx + 1} 正则表达式非法`);
      }
      if (rule.emo && !enabledTokens.has(rule.emo)) {
        summary.push(en ? `Keyword rule #${kIdx + 1} references disabled emotion "${rule.emo}"` : `关键词规则 #${kIdx + 1} 引用了未启用的情绪「${rule.emo}」`);
      }
    });
  }

  return { valid: summary.length === 0, rowErrors, summary };
}

function normalizeDraftFromProfile(profile, states) {
  const safeProfile = profile && typeof profile === 'object' ? profile : {};
  const stateList = Array.isArray(states) ? states : (Array.isArray(safeProfile.states) ? safeProfile.states : []);
  const rowsRaw = Array.isArray(safeProfile.rows) ? safeProfile.rows : [];
  const rows = rowsRaw.map((r) => ({
    token: String(r.token || ''),
    description: String(r.description || ''),
    repeat_mode: r.repeat_mode || 'once_then_explain',
    aliases: Array.isArray(r.aliases) ? r.aliases.map(String) : [],
    emojis: Array.isArray(r.emojis) ? r.emojis.map(String) : [],
    variants: Array.isArray(r.variants)
      ? r.variants.map((v) => ({
          state_id: String(v.state_id || ''),
          avatar_id: String(v.avatar_id || ''),
          weight: Math.max(1, Math.min(100, Number(v.weight || 1) || 1)),
          loop_mode: v.loop_mode === 'mirror' ? 'mirror' : 'forward',
          min_text_chars: Number(v.min_text_chars || 0),
          cooldown_ms: Number(v.cooldown_ms || 0),
          is_heavy: Boolean(v.is_heavy),
        }))
      : [],
    min_text_chars: Number(r.min_text_chars || 0),
    short_text_fallback: r.short_text_fallback || null,
    cooldown_ms: Number(r.cooldown_ms || 0),
    rotation_emotions: Array.isArray(r.rotation_emotions) ? r.rotation_emotions.slice() : [],
    examples: Array.isArray(r.examples) ? r.examples.slice() : [],
    enabled: r.enabled !== false,
    is_idle: Boolean(r.is_idle),
    is_default_speaking: Boolean(r.is_default_speaking),
    is_short_text: Boolean(r.is_short_text),
    is_tool_only: Boolean(r.is_tool_only),
  }));

  const policy = {
    tail_lead_ms: 600,
    tail_return_delay_ms: 350,
    watchdog_buffer_ms: 300,
    idle_retry_ms: [150, 300],
    min_hold_ms: 1000,
    min_switch_interval_ms: 1000,
    same_emo_cooldown_ms: 8000,
    thinking_trigger_ms: 0,
    long_speech_beat_ms: 1400,
    short_text_max_chars: 12,
    forbid_consecutive_heavy: true,
    ...(safeProfile.policy && typeof safeProfile.policy === 'object' ? safeProfile.policy : {}),
  };

  const keywordRules = Array.isArray(safeProfile.fallback?.keyword_rules)
    ? safeProfile.fallback.keyword_rules.map((k) => ({ pattern: String(k.pattern || ''), emo: String(k.emo || '') }))
    : [];

  return {
    meta: {
      display_name: String(safeProfile.display_name || ''),
      scene: String(safeProfile.scene || 'custom'),
      worker_model: String(safeProfile.worker_model || 'mock'),
      fps: Number(safeProfile.fps || 25) || 25,
      trigger_mode: safeProfile.trigger_mode === 'turn_first' ? 'turn_first' : 'speech_segment',
      resting_poses: Array.isArray(safeProfile.resting_poses) ? safeProfile.resting_poses.slice() : undefined,
    },
    rows,
    policy,
    keywordRules,
    states: stateList,
  };
}

function buildSubmitPayload(draft) {
  const idleRow = draft.rows.find((r) => r.enabled && r.is_idle);
  const speakRow = draft.rows.find((r) => r.enabled && r.is_default_speaking);
  const toolRow = draft.rows.find((r) => r.enabled && r.is_tool_only);
  const shortRow = draft.rows.find((r) => r.enabled && r.is_short_text);

  const policy = {
    ...draft.policy,
    short_text_emo: shortRow ? shortRow.token : null,
    same_emo_cooldown_ms: Math.max(0, Number(draft.policy.same_emo_cooldown_ms) || 0),
    min_switch_interval_ms: Math.max(0, Number(draft.policy.min_switch_interval_ms) || 0),
    long_speech_beat_ms: Math.max(100, Number(draft.policy.long_speech_beat_ms) || 1400),
    short_text_max_chars: Math.max(0, Number(draft.policy.short_text_max_chars) || 0),
    thinking_trigger_ms: Math.max(0, Number(draft.policy.thinking_trigger_ms) || 0),
    forbid_consecutive_heavy: Boolean(draft.policy.forbid_consecutive_heavy),
  };

  return {
    display_name: draft.meta.display_name,
    scene: draft.meta.scene,
    worker_model: draft.meta.worker_model,
    fps: draft.meta.fps,
    trigger_mode: draft.meta.trigger_mode,
    policy,
    fallback: {
      default_idle_emo: idleRow ? idleRow.token : '',
      default_speaking_emo: speakRow ? speakRow.token : '',
      tool_only_emo: toolRow ? toolRow.token : (idleRow ? idleRow.token : ''),
      keyword_rules: draft.keywordRules
        .map((k) => ({ pattern: String(k.pattern || '').trim(), emo: String(k.emo || '').trim() }))
        .filter((k) => k.pattern && k.emo),
    },
    rows: draft.rows.map((r) => ({
      token: String(r.token || '').trim(),
      description: String(r.description || '').trim(),
      repeat_mode: r.is_idle
        ? 'loop_idle'
        : (r.variants.length > 1 ? 'alternate_variants' : (r.repeat_mode || 'once_then_explain')),
      aliases: (r.aliases || []).map((a) => String(a || '').trim()).filter(Boolean),
      emojis: r.emojis || [],
      variants: (r.variants || []).map((v) => ({
        state_id: v.state_id || null,
        avatar_id: v.avatar_id || null,
        weight: Math.max(1, Math.min(100, Number(v.weight) || 1)),
        loop_mode: v.loop_mode === 'mirror' ? 'mirror' : 'forward',
        min_text_chars: Number(v.min_text_chars || 0),
        cooldown_ms: Number(v.cooldown_ms || 0),
        is_heavy: Boolean(v.is_heavy),
      })),
      min_text_chars: Number(r.min_text_chars || 0),
      short_text_fallback: r.short_text_fallback || null,
      cooldown_ms: Number(r.cooldown_ms || 0),
      rotation_emotions: Array.isArray(r.rotation_emotions) ? r.rotation_emotions : [],
      examples: Array.isArray(r.examples) ? r.examples : [],
      enabled: Boolean(r.enabled),
      is_idle: Boolean(r.is_idle),
      is_default_speaking: Boolean(r.is_default_speaking),
      is_short_text: Boolean(r.is_short_text),
      is_tool_only: Boolean(r.is_tool_only),
    })),
  };
}

export async function openEmotionEditor({
  api,
  getLang = () => 'zh',
  toast = () => {},
  showError = () => {},
  confirmDialog = null,
  targetType = 'avatar',
  targetId,
  targetName = '',
  avatarId = '',
  isBuiltin = false,
  onSaved = () => {},
}) {
  const en = getLang() === 'en';
  const endpoint = targetType === 'role'
    ? `/api/v1/admin/roles/${encodeURIComponent(targetId)}/emotion-profile`
    : `/api/v1/admin/avatars/${encodeURIComponent(targetId)}/emotion-profile`;

  const existing = document.getElementById('emoEditorBackdrop');
  if (existing) existing.remove();

  const backdrop = document.createElement('div');
  backdrop.id = 'emoEditorBackdrop';
  backdrop.className = 'modal-backdrop emo-modal-backdrop';
  backdrop.innerHTML = `
    <div class="emo-modal" role="dialog" aria-modal="true" aria-labelledby="emoModalTitle">
      <div class="emo-modal-head">
        <div class="emo-modal-title-group">
          <h2 id="emoModalTitle">${escapeHtml(en ? `Emotion Mapping · ${targetName}` : `情绪映射 · ${targetName}`)}</h2>
          <span class="emo-source-pill">${escapeHtml(en ? 'Loading…' : '加载中…')}</span>
        </div>
        <div class="emo-modal-actions">
          <button type="button" class="btn btn-sm" id="emoCloseLoadingBtn">${escapeHtml(en ? 'Cancel' : '取消')}</button>
        </div>
      </div>
      <div class="emo-modal-body" style="padding:36px 24px;text-align:center;color:var(--ta-text-muted);font-size:13px;">
        ${escapeHtml(en ? 'Loading emotion mapping…' : '正在加载情绪映射表…')}
      </div>
    </div>
  `;
  document.body.appendChild(backdrop);

  let clipPopover = null;
  let previewTimer = null;
  let disposed = false;

  const closeClipPopover = () => {
    if (clipPopover) {
      clipPopover.remove();
      clipPopover = null;
    }
  };

  const destroy = () => {
    if (disposed) return;
    disposed = true;
    if (previewTimer) clearTimeout(previewTimer);
    closeClipPopover();
    document.removeEventListener('keydown', onKeyDown);
    document.removeEventListener('click', onDocClick);
    backdrop.remove();
  };

  let expandedRowIdx = null;
  let aliasDraft = '';
  let aliasInlineError = '';
  let openFallback = false;
  let openAdv = false;
  let openPrompt = false;
  let saving = false;
  let render = () => {};

  const onKeyDown = (e) => {
    if (e.key === 'Escape') {
      if (clipPopover) {
        closeClipPopover();
      } else if (expandedRowIdx !== null) {
        expandedRowIdx = null;
        aliasDraft = '';
        aliasInlineError = '';
        render();
      } else {
        destroy();
      }
    }
  };

  const onDocClick = (e) => {
    if (clipPopover && !clipPopover.contains(e.target) && !e.target.closest('.emo-play-btn')) {
      closeClipPopover();
    }
  };

  backdrop.addEventListener('click', (e) => {
    if (e.target === backdrop) destroy();
  });
  backdrop.querySelector('#emoCloseLoadingBtn')?.addEventListener('click', destroy);
  document.addEventListener('keydown', onKeyDown);
  document.addEventListener('click', onDocClick);

  let initialData;
  try {
    initialData = await api.get(endpoint);
  } catch (err) {
    showError(err);
    destroy();
    return;
  }
  if (disposed) return;

  let source = initialData.source || 'builtin_default';
  let resolvedAvatarId = avatarId || initialData.avatar_id || (targetType === 'avatar' ? targetId : '');
  let draft = normalizeDraftFromProfile(initialData.profile, initialData.states);
  let renderedPrompt = String(initialData.rendered_prompt || '');
  let serverErrors = [];

  const stateById = () => {
    const map = new Map();
    for (const st of draft.states) {
      map.set(st.state_id, st);
    }
    return map;
  };

  const buildFallbackSummaryHtml = () => {
    const idleTok = draft.rows.find((r) => r.enabled && r.is_idle)?.token || '—';
    const speakTok = draft.rows.find((r) => r.enabled && r.is_default_speaking)?.token || '—';
    const shortTok = draft.rows.find((r) => r.enabled && r.is_short_text)?.token || '';
    const toolTok = draft.rows.find((r) => r.enabled && r.is_tool_only)?.token || '';
    const fmt = (val, fallbackLabel) => {
      const display = val || fallbackLabel;
      const bad = Boolean(val && !EMO_TOKEN_RE.test(val));
      return `<b${bad ? ' class="is-invalid-tok"' : ''}>${escapeHtml(display)}</b>`;
    };
    const noneTxt = en ? 'None' : '未设';
    return [
      `<span>${escapeHtml(en ? 'Idle' : '待机')}${fmt(idleTok === '—' ? '' : idleTok, '—')}</span>`,
      `<span>${escapeHtml(en ? 'Speak' : '讲解')}${fmt(speakTok === '—' ? '' : speakTok, '—')}</span>`,
      `<span>${escapeHtml(en ? 'Short' : '短句')}${fmt(shortTok, noneTxt)}</span>`,
      `<span>${escapeHtml(en ? 'Wait' : '等待')}${fmt(toolTok, noneTxt)}</span>`,
    ].join('');
  };

  const openClipPreview = (btnEl, stateId) => {
    closeClipPopover();
    const st = stateById().get(stateId);
    const url = st?.video_url || '';
    const label = st ? (en ? (st.label_en || st.label_zh) : (st.label_zh || st.label_en)) : stateId;

    const pop = document.createElement('div');
    pop.className = 'clip-preview-popover';
    pop.innerHTML = `
      <div class="clip-preview-frame">
        ${url
          ? `<video src="${escapeHtml(url)}" autoplay muted loop playsinline style="width:100%;height:100%;object-fit:cover;object-position:center 15%;display:block;"></video>`
          : `<div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;color:var(--ta-text-muted);font-size:11px;padding:8px;text-align:center;">${escapeHtml(en ? 'No video preview' : '暂无视频预览')}</div>`}
      </div>
      <div class="clip-preview-cap">
        <span class="mono" style="font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(stateId)}</span>
        <button type="button" class="emo-pill-x" id="emoClipCloseBtn" aria-label="${escapeHtml(en ? 'Close preview' : '关闭预览')}">×</button>
      </div>
      <div style="font-size:11px;color:var(--ta-text-muted);margin-top:2px;">${escapeHtml(label || stateId)}</div>
    `;
    document.body.appendChild(pop);
    clipPopover = pop;
    pop.querySelector('#emoClipCloseBtn')?.addEventListener('click', closeClipPopover);

    const rect = btnEl.getBoundingClientRect();
    const pw = 172;
    const ph = 330;
    const left = Math.max(12, Math.min(window.innerWidth - pw - 12, rect.left + rect.width / 2 - pw / 2));
    const top = rect.bottom + 8 + ph > window.innerHeight - 12
      ? Math.max(12, rect.top - ph - 8)
      : rect.bottom + 8;
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
  };

  const schedulePromptPreview = () => {
    if (previewTimer) clearTimeout(previewTimer);
    previewTimer = setTimeout(async () => {
      if (disposed) return;
      const check = validateDraftLocally(draft.rows, draft.states, draft.keywordRules, en);
      if (!check.valid) return;
      try {
        const res = await api.post('/api/v1/admin/emotion-profile/preview', {
          avatar_id: resolvedAvatarId || undefined,
          profile: buildSubmitPayload(draft),
          lang: en ? 'en' : 'zh',
        });
        if (disposed) return;
        if (res.valid) {
          serverErrors = [];
          renderedPrompt = String(res.rendered_prompt || '');
          const pre = backdrop.querySelector('#emoPromptPre');
          if (pre) pre.textContent = renderedPrompt;
        } else {
          serverErrors = Array.isArray(res.errors) ? res.errors : [];
        }
        syncErrorBannerAndSaveBtn();
      } catch {
        // Keep local validation banner active
      }
    }, 280);
  };

  const syncErrorBannerAndSaveBtn = () => {
    const check = validateDraftLocally(draft.rows, draft.states, draft.keywordRules, en);
    const badge = sourceBadgeMeta(source, targetType, en, isBuiltin);
    const msgs = check.summary.length > 0
      ? check.summary
      : serverErrors.map((e) => e.message || String(e));
    const hasErr = msgs.length > 0;

    const banner = backdrop.querySelector('#emoValidationBanner');
    if (banner) {
      if (hasErr) {
        banner.className = 'emo-banner is-danger';
        banner.setAttribute('role', 'alert');
        banner.innerHTML = `${ICON_ALERT}<span>${escapeHtml(msgs.join('；'))}</span>`;
        banner.style.display = '';
      } else if (badge.isDraft) {
        banner.className = 'emo-banner is-info';
        banner.setAttribute('role', 'status');
        banner.innerHTML = `${ICON_INFO}<span>${escapeHtml(en
          ? 'Auto-draft generated from avatar pack. Review and click Save.'
          : '新导入形象包尚无预设，已自动填入待机与默认讲解动作，检查后保存即可。')}</span>`;
        banner.style.display = '';
      } else {
        banner.style.display = 'none';
      }
    }

    const saveBtn = backdrop.querySelector('#emoSaveBtn');
    if (saveBtn) saveBtn.disabled = hasErr || saving;

    const fbSum = backdrop.querySelector('#emoFallbackSummary');
    if (fbSum) fbSum.innerHTML = buildFallbackSummaryHtml();

    return check;
  };

  const renderFallbackSelect = (slotKey, currentTok, allowNone = false) => {
    const opts = draft.rows.filter((r) => r.enabled && EMO_TOKEN_RE.test(r.token));
    const optionsHtml = [];
    if (allowNone) {
      optionsHtml.push(`<option value="" ${!currentTok ? 'selected' : ''}>${escapeHtml(en ? 'Not set' : '不单独指定')}</option>`);
    }
    opts.forEach((r) => {
      const label = slotKey === 'is_idle' && r.token === 'neutral' ? 'neutral (idle)' : r.token;
      optionsHtml.push(`<option value="${escapeHtml(r.token)}" ${currentTok === r.token ? 'selected' : ''}>${escapeHtml(label)}</option>`);
    });
    return `<select class="emo-fallback-sel" data-fallback-slot="${escapeHtml(slotKey)}">${optionsHtml.join('')}</select>`;
  };

  const syncRowValidationDom = (tr, idx, check) => {
    if (!tr) return;
    const rowErr = check.rowErrors.get(idx) || {};
    const tokWrap = tr.querySelector('.emo-token-field');
    const tokTd = tr.children[0];
    const descInput = tr.querySelector('.emo-desc-input');
    const descTd = tr.children[1];
    tokWrap?.classList.toggle('is-invalid', Boolean(rowErr.token));
    descInput?.classList.toggle('is-invalid', Boolean(rowErr.description));
    tr.classList.toggle('is-error-row', Boolean(rowErr.token || rowErr.description || rowErr.variants));

    const updateInlineErr = (td, msg) => {
      if (!td) return;
      let errEl = td.querySelector('.emo-inline-err');
      if (msg) {
        if (!errEl) {
          errEl = document.createElement('div');
          errEl.className = 'emo-inline-err';
          td.appendChild(errEl);
        }
        errEl.textContent = msg;
      } else if (errEl) {
        errEl.remove();
      }
    };
    updateInlineErr(tokTd, rowErr.token || '');
    updateInlineErr(descTd, rowErr.description || '');
  };

  render = () => {
    closeClipPopover();
    const badge = sourceBadgeMeta(source, targetType, en, isBuiltin);
    const check = validateDraftLocally(draft.rows, draft.states, draft.keywordRules, en);
    const enabledCount = draft.rows.filter((r) => r.enabled).length;
    const stateOptions = draft.states;
    const stMap = stateById();
    const allMsgs = check.summary.length > 0
      ? check.summary
      : serverErrors.map((e) => e.message || String(e));
    const hasErr = allMsgs.length > 0;
    const enabledTokenList = draft.rows.filter((r) => r.enabled && EMO_TOKEN_RE.test(r.token)).map((r) => r.token);
    const idleTok = draft.rows.find((r) => r.enabled && r.is_idle)?.token || '';
    const speakTok = draft.rows.find((r) => r.enabled && r.is_default_speaking)?.token || '';
    const shortTok = draft.rows.find((r) => r.enabled && r.is_short_text)?.token || '';
    const toolTok = draft.rows.find((r) => r.enabled && r.is_tool_only)?.token || '';

    backdrop.innerHTML = `
      <div class="emo-modal" role="dialog" aria-modal="true" aria-labelledby="emoModalTitle">
        <header class="emo-modal-head">
          <div class="emo-modal-title-group">
            <h2 id="emoModalTitle">${escapeHtml(en ? `Emotion Mapping · ${targetName}` : `情绪映射 · ${targetName}`)}</h2>
            <span class="${escapeHtml(badge.cls)}">${escapeHtml(badge.label)}</span>
          </div>
          <div class="emo-modal-actions">
            ${badge.canReset ? `<button type="button" class="btn btn-sm btn-ghost" id="emoResetBtn">${escapeHtml(en ? 'Reset Default' : '恢复默认')}</button>` : ''}
            <button type="button" class="btn btn-sm" id="emoCancelBtn">${escapeHtml(en ? 'Cancel' : '取消')}</button>
            <button type="button" class="btn btn-sm btn-primary" id="emoSaveBtn" ${hasErr || saving ? 'disabled' : ''}>${escapeHtml(saving ? (en ? 'Saving…' : '保存中…') : (en ? 'Save' : '保存'))}</button>
          </div>
        </header>

        <div class="emo-modal-body">
          <div id="emoValidationBanner" class="emo-banner ${hasErr ? 'is-danger' : 'is-info'}" role="${hasErr ? 'alert' : 'status'}" style="${hasErr || badge.isDraft ? '' : 'display:none;'}">
            ${hasErr ? ICON_ALERT : ICON_INFO}
            <span>${escapeHtml(hasErr
              ? allMsgs.join('；')
              : (en
                ? 'Auto-draft generated from avatar pack. Review and click Save.'
                : '新导入形象包尚无预设，已自动填入待机与默认讲解动作，检查后保存即可。'))}</span>
          </div>

          <div class="emo-toolbar">
            <div class="emo-toolbar-title">
              <span>${escapeHtml(en ? `Emotion Tokens (${enabledCount} enabled)` : `情绪词映射（${enabledCount} 条启用）`)}</span>
              <span class="emo-toolbar-sub">${escapeHtml(en ? 'Click ⋯ on any row to manage aliases & rotation shares' : '点击行尾 ⋯ 可管理别名与轮播占比')}</span>
            </div>
            <button type="button" class="btn btn-sm" id="emoAddRowBtn">${escapeHtml(en ? '+ Add Emotion' : '+ 新增情绪')}</button>
          </div>

          <div class="emo-table-wrap">
            <table class="emo-table">
              <thead>
                <tr>
                  <th>${escapeHtml(en ? 'Token' : '情绪词')}</th>
                  <th>${escapeHtml(en ? 'When to use' : '什么时候用')}</th>
                  <th>${escapeHtml(en ? 'Action clip' : '对应动作')}</th>
                  <th>${escapeHtml(en ? 'Actions' : '操作')}</th>
                </tr>
              </thead>
              <tbody id="emoTableBody">
                ${draft.rows.map((row, idx) => {
                  const err = check.rowErrors.get(idx) || {};
                  const isLocked = Boolean(row.is_idle || row.is_default_speaking);
                  const isExpanded = expandedRowIdx === idx;
                  const primaryClip = row.variants[0];
                  const primaryState = primaryClip ? stMap.get(primaryClip.state_id) : null;
                  const primaryLabel = primaryClip
                    ? (primaryClip.state_id || primaryClip.avatar_id || '?')
                    : '';
                  const extraCount = Math.max(0, row.variants.length - 1);
                  const totalWeight = row.variants.reduce((acc, v) => acc + Math.max(1, Number(v.weight) || 1), 0) || 1;
                  const usedStates = new Set(row.variants.map((v) => v.state_id));
                  const addableStates = stateOptions.filter((s) => !usedStates.has(s.state_id));

                  const lockTip = row.is_idle
                    ? (en ? 'Global idle fallback — required' : '全局待机必选，不可关闭或删除')
                    : (row.is_default_speaking
                      ? (en ? 'Global default speaking fallback — required' : '全局默认讲解必选，不可关闭或删除')
                      : '');

                  const rowClasses = [
                    'emo-row',
                    isExpanded ? 'is-expanded' : '',
                    !row.enabled ? 'is-disabled-row' : '',
                    err.token || err.description || err.variants ? 'is-error-row' : '',
                  ].filter(Boolean).join(' ');

                  const detailHtml = isExpanded ? `
                    <tr class="emo-detail-row" data-detail-for="${idx}">
                      <td colspan="4">
                        <div class="emo-detail-panel">
                          <div>
                            <div class="emo-detail-col-head">
                              <span class="emo-detail-label">${escapeHtml(en ? `Aliases (${row.aliases.length})` : `同义别名（${row.aliases.length}）`)}</span>
                              <span class="emo-detail-hint">${escapeHtml(en ? 'Auto-mapped from LLM output' : 'AI 误写时自动归入')}</span>
                            </div>
                            <div class="emo-alias-list">
                              ${row.aliases.length === 0
                                ? `<span class="emo-detail-hint">${escapeHtml(en ? 'No aliases yet' : '暂无别名')}</span>`
                                : row.aliases.map((al, aIdx) => `
                                    <span class="emo-alias-pill ${!EMO_TOKEN_RE.test(al) ? 'is-invalid' : ''}">
                                      ${escapeHtml(al)}
                                      <button type="button" class="emo-pill-x" data-action="del-alias" data-row-idx="${idx}" data-alias-idx="${aIdx}" title="${escapeHtml(en ? 'Remove alias' : '移除别名')}">×</button>
                                    </span>
                                  `).join('')}
                            </div>
                            <form class="emo-alias-inline-form" data-action="add-alias-form" data-row-idx="${idx}">
                              <input type="text" class="emo-mini-input mono" data-role="alias-input" placeholder="${escapeHtml(en ? 'Type alias & press Enter, e.g. smile' : '输入别名后回车，如 smile')}" value="${escapeHtml(aliasDraft)}" aria-label="${escapeHtml(en ? 'Add alias' : '输入别名')}" />
                              <button type="submit" class="btn btn-xs">${escapeHtml(en ? 'Add' : '添加')}</button>
                            </form>
                            ${aliasInlineError ? `<div class="emo-inline-err">${escapeHtml(aliasInlineError)}</div>` : ''}
                          </div>

                          <div>
                            <div class="emo-detail-col-head">
                              <span class="emo-detail-label">${escapeHtml(en ? `Bound Clips & Rotation (${row.variants.length})` : `绑定动作与轮播占比（${row.variants.length} 条）`)}</span>
                              <span class="emo-detail-hint">${escapeHtml(en ? 'Higher weight plays more often' : '权重越大出现越频繁，自动换算占比')}</span>
                            </div>
                            <div class="emo-weight-list">
                              ${row.variants.map((v, vIdx) => {
                                const w = Math.max(1, Number(v.weight) || 1);
                                const pct = Math.round((w / totalWeight) * 100);
                                const st = stMap.get(v.state_id);
                                const clipTip = st ? (en ? (st.label_en || st.label_zh) : (st.label_zh || st.label_en)) : v.state_id;
                                return `
                                  <div class="emo-weight-item" data-var-idx="${vIdx}">
                                    <div class="emo-weight-clip" title="${escapeHtml(clipTip || v.state_id)}">
                                      <span class="emo-weight-clip-id">${escapeHtml(v.state_id || v.avatar_id || '?')}</span>
                                    </div>
                                    <div class="emo-weight-bar-wrap" aria-hidden="true">
                                      <div class="emo-weight-bar-fill" style="width:${pct}%;"></div>
                                    </div>
                                    <input type="number" min="1" max="100" class="emo-weight-num" data-field="weight" data-row-idx="${idx}" data-var-idx="${vIdx}" value="${escapeHtml(w)}" aria-label="${escapeHtml(`${v.state_id} ${en ? 'weight' : '权重'}`)}" />
                                    <span class="emo-weight-pct">${pct}%</span>
                                    <button type="button" class="emo-play-btn" data-action="preview-clip" data-state-id="${escapeHtml(v.state_id)}" title="${escapeHtml(en ? 'Preview clip' : '小窗预览')}">${ICON_PLAY}</button>
                                    <button type="button" class="emo-icon-btn is-del" data-action="del-clip" data-row-idx="${idx}" data-var-idx="${vIdx}" ${row.variants.length <= 1 ? 'disabled' : ''} title="${escapeHtml(en ? 'Remove clip' : '移除底片')}">×</button>
                                  </div>
                                `;
                              }).join('')}
                            </div>
                            ${err.variants ? `<div class="emo-inline-err">${escapeHtml(err.variants)}</div>` : ''}
                            <div class="emo-detail-foot">
                              ${addableStates.length > 0 ? `
                                <select class="emo-add-clip-select" data-action="add-clip" data-row-idx="${idx}" aria-label="${escapeHtml(en ? 'Add rotation clip' : '添加轮播底片')}">
                                  <option value="">${escapeHtml(en ? '+ Add rotation clip…' : '+ 添加轮播底片…')}</option>
                                  ${addableStates.map((s) => `<option value="${escapeHtml(s.state_id)}">${escapeHtml(s.state_id)} · ${escapeHtml(en ? (s.label_en || s.label_zh) : (s.label_zh || s.label_en))}</option>`).join('')}
                                </select>
                              ` : `<span class="emo-detail-hint">${escapeHtml(en ? 'All available clips bound' : '已绑定全部可用底片')}</span>`}
                              <button type="button" class="btn btn-xs" data-action="close-row">${escapeHtml(en ? 'Collapse' : '收起')}</button>
                            </div>
                          </div>
                        </div>
                      </td>
                    </tr>
                  ` : '';

                  return `
                    <tr class="${rowClasses}" data-row-idx="${idx}">
                      <td>
                        <div class="emo-token-field ${err.token ? 'is-invalid' : ''}">
                          <span class="emo-token-affix">[emo:</span>
                          <input type="text" class="emo-token-input" data-field="token" value="${escapeHtml(row.token)}" style="width:${Math.max(4, (row.token || '').length + 0.5)}ch;" aria-label="${escapeHtml(en ? 'Emotion token' : '情绪词')}" />
                          <span class="emo-token-affix">]</span>
                        </div>
                        ${err.token ? `<div class="emo-inline-err">${escapeHtml(err.token)}</div>` : ''}
                      </td>
                      <td>
                        <input type="text" class="emo-desc-input ${err.description ? 'is-invalid' : ''}" data-field="description" maxlength="120" value="${escapeHtml(row.description)}" placeholder="${escapeHtml(en ? 'When should the model use this emotion?' : '说明模型什么时候使用这个表情')}" aria-label="${escapeHtml(en ? 'When to use' : '什么时候用')}" />
                        ${err.description ? `<div class="emo-inline-err">${escapeHtml(err.description)}</div>` : ''}
                      </td>
                      <td>
                        <div class="emo-clips-cell">
                          ${primaryClip ? `
                            <span class="emo-clip-pill" title="${escapeHtml(primaryState ? (en ? (primaryState.label_en || primaryState.label_zh) : (primaryState.label_zh || primaryState.label_en)) : primaryLabel)}">
                              <span class="emo-clip-name">${escapeHtml(primaryLabel)}</span>
                              <button type="button" class="emo-play-btn" data-action="preview-clip" data-state-id="${escapeHtml(primaryClip.state_id)}" title="${escapeHtml(en ? 'Preview clip' : '小窗预览')}">${ICON_PLAY}</button>
                            </span>
                          ` : `<span class="emo-inline-err">${escapeHtml(en ? 'Unbound' : '未绑定')}</span>`}
                          ${extraCount > 0 ? `
                            <button type="button" class="emo-more-count ${isExpanded ? 'is-active' : ''}" data-action="toggle-row" data-row-idx="${idx}" title="${escapeHtml(en ? `View all ${row.variants.length} clips & shares` : `展开查看全部 ${row.variants.length} 条动作与轮播占比`)}">+${extraCount}</button>
                          ` : ''}
                        </div>
                        ${!isExpanded && err.variants ? `<div class="emo-inline-err">${escapeHtml(err.variants)}</div>` : ''}
                      </td>
                      <td>
                        <div class="emo-ops">
                          <button type="button" class="emo-icon-btn ${isExpanded ? 'is-active' : ''}" data-action="toggle-row" data-row-idx="${idx}" title="${escapeHtml(en ? 'Edit aliases & rotation weights' : '编辑别名与轮播权重')}" aria-expanded="${isExpanded ? 'true' : 'false'}" aria-label="${escapeHtml(en ? 'Edit row details' : '编辑别名与轮播占比')}">${ICON_MORE}</button>
                          <label class="emo-switch ${isLocked ? 'is-locked' : ''}" title="${escapeHtml(lockTip || (row.enabled ? (en ? 'Enabled' : '启用中') : (en ? 'Disabled' : '已停用')))}">
                            <input type="checkbox" data-field="enabled" ${row.enabled ? 'checked' : ''} ${isLocked ? 'disabled' : ''} aria-label="${escapeHtml(en ? 'Enable emotion' : '启用此情绪')}" />
                            <span class="emo-switch-track" aria-hidden="true"></span>
                          </label>
                          <span class="emo-end-slot">
                            ${isLocked
                              ? `<span class="emo-req-tag" title="${escapeHtml(lockTip)}">${escapeHtml(en ? 'Req' : '必选')}</span>`
                              : `<button type="button" class="emo-icon-btn is-del" data-action="del-row" title="${escapeHtml(en ? 'Delete row' : '删除这一行')}" aria-label="${escapeHtml(en ? 'Delete row' : '删除这一行')}">×</button>`}
                          </span>
                        </div>
                      </td>
                    </tr>
                    ${detailHtml}
                  `;
                }).join('')}
              </tbody>
            </table>
          </div>

          <div class="emo-accordions">
            <section class="emo-acc ${openFallback ? 'is-open' : ''}">
              <button type="button" class="emo-acc-head" id="emoFallbackToggle" aria-expanded="${openFallback ? 'true' : 'false'}">
                <span class="emo-acc-left">
                  <span class="emo-acc-chevron" aria-hidden="true">▸</span>
                  <span>${escapeHtml(en ? 'Default Fallback Actions (4)' : '默认兜底动作（4 项）')}</span>
                </span>
                <span class="emo-acc-right">
                  <span class="emo-fallback-summary" id="emoFallbackSummary">${buildFallbackSummaryHtml()}</span>
                </span>
              </button>
              <div class="emo-acc-body" id="emoFallbackBody" style="${openFallback ? '' : 'display:none;'}">
                <div class="emo-fallback-grid">
                  <div class="emo-fallback-item">
                    <span class="emo-fallback-q">${escapeHtml(en ? 'When silent / after speaking' : '没说话 / 说完时')}</span>
                    ${renderFallbackSelect('is_idle', idleTok, false)}
                  </div>
                  <div class="emo-fallback-item">
                    <span class="emo-fallback-q">${escapeHtml(en ? 'When model omits emotion tag' : '模型忘了标情绪时')}</span>
                    ${renderFallbackSelect('is_default_speaking', speakTok, false)}
                  </div>
                  <div class="emo-fallback-item">
                    <span class="emo-fallback-q">${escapeHtml(en ? 'For very short replies (e.g. "OK")' : '回复很短时（如「好的」）')}</span>
                    ${renderFallbackSelect('is_short_text', shortTok, true)}
                  </div>
                  <div class="emo-fallback-item">
                    <span class="emo-fallback-q">${escapeHtml(en ? 'While searching / calling tools' : '查联网 / 工具等待时')}</span>
                    ${renderFallbackSelect('is_tool_only', toolTok, true)}
                  </div>
                </div>
                <p class="emo-fallback-note">${escapeHtml(en
                  ? 'Each slot is globally unique. Switching automatically syncs the required lock in the table above.'
                  : '以上 4 个槽位全局唯一，切换后自动同步主表的「必选」锁定状态，无需逐行设置「特殊角色」。')}</p>
              </div>
            </section>

            <section class="emo-acc ${openAdv ? 'is-open' : ''}">
              <button type="button" class="emo-acc-head" id="emoAdvToggle" aria-expanded="${openAdv ? 'true' : 'false'}">
                <span class="emo-acc-left">
                  <span class="emo-acc-chevron" aria-hidden="true">▸</span>
                  <span>${escapeHtml(en ? 'Advanced Rules (Cooldown / Keyword Fallback / Tool Timeout)' : '高级规则（冷却时间 / 关键词兜底 / 工具超时）')}</span>
                </span>
                <span class="emo-acc-right">
                  <span class="emo-fallback-summary" id="emoAdvSummary">
                    <span>${escapeHtml(en ? 'Cooldown' : '冷却')}<b>${Math.round((Number(draft.policy.same_emo_cooldown_ms) || 0) / 1000)}s</b></span>
                    <span>${escapeHtml(en ? 'Rules' : '规则')}<b>${draft.keywordRules.length}${en ? '' : ' 条'}</b></span>
                  </span>
                </span>
              </button>
              <div class="emo-acc-body" id="emoAdvBody" style="${openAdv ? '' : 'display:none;'}">
                <div class="adv-grid">
                  <div class="field" style="margin-bottom:0;">
                    <label>${escapeHtml(en ? 'Same-emotion cooldown (ms)' : '同情绪冷却 (ms)')}</label>
                    <input type="number" class="input" data-policy="same_emo_cooldown_ms" min="0" max="120000" value="${escapeHtml(draft.policy.same_emo_cooldown_ms)}" />
                  </div>
                  <div class="field" style="margin-bottom:0;">
                    <label>${escapeHtml(en ? 'Min switch interval (ms)' : '最小切态间隔 (ms)')}</label>
                    <input type="number" class="input" data-policy="min_switch_interval_ms" min="0" max="120000" value="${escapeHtml(draft.policy.min_switch_interval_ms)}" />
                  </div>
                  <div class="field" style="margin-bottom:0;">
                    <label>${escapeHtml(en ? 'Tool thinking trigger (ms)' : '工具思考超时 (ms)')}</label>
                    <input type="number" class="input" data-policy="thinking_trigger_ms" min="0" max="60000" value="${escapeHtml(draft.policy.thinking_trigger_ms)}" />
                  </div>
                  <div class="field" style="margin-bottom:0;">
                    <label>${escapeHtml(en ? 'Short reply max chars' : '短句判定字数')}</label>
                    <input type="number" class="input" data-policy="short_text_max_chars" min="0" max="500" value="${escapeHtml(draft.policy.short_text_max_chars)}" />
                  </div>
                  <div class="field" style="margin-bottom:0;">
                    <label>${escapeHtml(en ? 'Long speech beat (ms)' : '长段讲解节拍 (ms)')}</label>
                    <input type="number" class="input" data-policy="long_speech_beat_ms" min="100" max="120000" value="${escapeHtml(draft.policy.long_speech_beat_ms)}" />
                  </div>
                  <div class="field" style="margin-bottom:0;justify-content:flex-end;">
                    <label style="display:flex;align-items:center;gap:8px;height:36px;cursor:pointer;color:var(--ta-heading);font-size:12.5px;">
                      <span class="emo-switch">
                        <input type="checkbox" data-policy-bool="forbid_consecutive_heavy" ${draft.policy.forbid_consecutive_heavy ? 'checked' : ''} />
                        <span class="emo-switch-track" aria-hidden="true"></span>
                      </span>
                      <span>${escapeHtml(en ? 'Avoid back-to-back heavy' : '禁止连续重动作')}</span>
                    </label>
                  </div>
                </div>

                <div class="emo-kw-section">
                  <div class="emo-kw-head">
                    <span>${escapeHtml(en ? 'Keyword Fallback Rules (Regex → Emotion)' : '关键词兜底规则（正则 → 情绪）')}</span>
                    <button type="button" class="btn btn-xs" id="emoAddKwBtn">+ ${escapeHtml(en ? 'Add Rule' : '添加规则')}</button>
                  </div>
                  <div class="emo-kw-list">
                    ${draft.keywordRules.length === 0
                      ? `<div class="emo-kw-empty">${escapeHtml(en ? 'No keyword rules configured.' : '暂未配置关键词兜底规则。')}</div>`
                      : draft.keywordRules.map((kr, kIdx) => `
                          <div class="emo-kw-row" data-kw-idx="${kIdx}">
                            <input type="text" class="input mono" data-kw-field="pattern" placeholder="谢谢|感谢|thanks" value="${escapeHtml(kr.pattern)}" />
                            <select class="select" data-kw-field="emo">
                              ${enabledTokenList.map((tok) => `<option value="${escapeHtml(tok)}" ${kr.emo === tok ? 'selected' : ''}>[emo:${escapeHtml(tok)}]</option>`).join('')}
                            </select>
                            <button type="button" class="emo-icon-btn is-del" data-action="del-kw" data-kw-idx="${kIdx}" aria-label="${escapeHtml(en ? 'Delete rule' : '删除规则')}">×</button>
                          </div>
                        `).join('')}
                  </div>
                </div>
              </div>
            </section>

            <section class="emo-acc ${openPrompt ? 'is-open' : ''}">
              <div class="emo-acc-head" id="emoPromptToggle" role="button" tabindex="0" aria-expanded="${openPrompt ? 'true' : 'false'}">
                <span class="emo-acc-left">
                  <span class="emo-acc-chevron" aria-hidden="true">▸</span>
                  <span>${escapeHtml(en ? 'View Actual Prompt Sent to AI' : '查看给 AI 的实际提示词')}</span>
                </span>
                <span class="emo-acc-right">
                  <button type="button" class="btn btn-xs" id="emoCopyPromptBtn">${escapeHtml(en ? 'Copy' : '复制')}</button>
                </span>
              </div>
              <div class="emo-acc-body" id="emoPromptBody" style="${openPrompt ? '' : 'display:none;'}">
                <pre class="prompt-preview-pre" id="emoPromptPre">${escapeHtml(renderedPrompt)}</pre>
              </div>
            </section>
          </div>
        </div>
      </div>
    `;

    bindEvents();
  };

  const bindEvents = () => {
    backdrop.querySelector('#emoCancelBtn')?.addEventListener('click', destroy);

    backdrop.querySelector('#emoResetBtn')?.addEventListener('click', async () => {
      const ok = confirmDialog
        ? await confirmDialog(en ? 'Restore default emotion mapping?' : '确认恢复为默认情绪映射？此操作将清除当前自定义覆写。', { danger: false })
        : window.confirm(en ? 'Restore default emotion mapping?' : '确认恢复为默认情绪映射？');
      if (!ok) return;
      try {
        saving = true;
        render();
        const res = await api.del(endpoint);
        source = res.source || 'builtin_default';
        draft = normalizeDraftFromProfile(res.profile, res.states);
        renderedPrompt = String(res.rendered_prompt || '');
        serverErrors = [];
        expandedRowIdx = null;
        toast(en ? 'Restored default mapping' : '已恢复默认情绪映射');
        onSaved(res);
      } catch (err) {
        showError(err);
      } finally {
        saving = false;
        if (!disposed) render();
      }
    });

    backdrop.querySelector('#emoSaveBtn')?.addEventListener('click', async () => {
      const check = syncErrorBannerAndSaveBtn();
      if (!check.valid || saving) return;
      try {
        saving = true;
        render();
        const res = await api.put(endpoint, { profile: buildSubmitPayload(draft) });
        source = res.source || (targetType === 'role' ? 'role_override' : 'avatar_default');
        renderedPrompt = String(res.rendered_prompt || renderedPrompt);
        serverErrors = [];
        toast(en ? 'Emotion mapping saved' : '情绪映射已保存并生效');
        onSaved(res);
        destroy();
      } catch (err) {
        saving = false;
        if (err?.message) {
          serverErrors = [{ message: err.message }];
        }
        showError(err);
        if (!disposed) render();
      }
    });

    backdrop.querySelector('#emoAddRowBtn')?.addEventListener('click', () => {
      const firstState = draft.states[0];
      const existingTokens = new Set(draft.rows.map((r) => r.token));
      let cand = 'custom';
      let suffixIdx = 0;
      while (existingTokens.has(cand)) {
        cand = `custom_${String.fromCharCode(97 + (suffixIdx % 26))}`;
        suffixIdx += 1;
      }
      draft.rows.push({
        token: cand,
        description: en ? 'Describe when to use this emotion' : '请填写什么时候使用这个表情',
        repeat_mode: 'once_then_explain',
        aliases: [],
        emojis: [],
        variants: firstState
          ? [{ state_id: firstState.state_id, avatar_id: firstState.avatar_id, weight: 1, loop_mode: 'forward', min_text_chars: 0, cooldown_ms: 0, is_heavy: false }]
          : [],
        min_text_chars: 0,
        short_text_fallback: null,
        cooldown_ms: 0,
        rotation_emotions: [],
        examples: [],
        enabled: true,
        is_idle: false,
        is_default_speaking: false,
        is_short_text: false,
        is_tool_only: false,
      });
      expandedRowIdx = draft.rows.length - 1;
      aliasDraft = '';
      aliasInlineError = '';
      render();
      schedulePromptPreview();
    });

    // Main row events
    backdrop.querySelectorAll('#emoTableBody tr.emo-row').forEach((tr) => {
      const idx = Number(tr.dataset.rowIdx);
      const row = draft.rows[idx];
      if (!row) return;

      const tokInput = tr.querySelector('input[data-field="token"]');
      if (tokInput) {
        tokInput.addEventListener('input', () => {
          row.token = tokInput.value.trim();
          tokInput.style.width = `${Math.max(4, tokInput.value.length + 0.5)}ch`;
          const check = syncErrorBannerAndSaveBtn();
          syncRowValidationDom(tr, idx, check);
          schedulePromptPreview();
        });
      }

      const descInput = tr.querySelector('input[data-field="description"]');
      if (descInput) {
        descInput.addEventListener('input', () => {
          row.description = descInput.value;
          const check = syncErrorBannerAndSaveBtn();
          syncRowValidationDom(tr, idx, check);
          schedulePromptPreview();
        });
      }

      const enabledEl = tr.querySelector('input[data-field="enabled"]');
      if (enabledEl) {
        enabledEl.addEventListener('change', () => {
          if (row.is_idle || row.is_default_speaking) {
            enabledEl.checked = true;
            return;
          }
          row.enabled = enabledEl.checked;
          render();
          schedulePromptPreview();
        });
      }

      tr.querySelector('button[data-action="del-row"]')?.addEventListener('click', () => {
        if (row.is_idle || row.is_default_speaking) return;
        draft.rows.splice(idx, 1);
        if (expandedRowIdx === idx) {
          expandedRowIdx = null;
          aliasDraft = '';
          aliasInlineError = '';
        } else if (expandedRowIdx !== null && expandedRowIdx > idx) {
          expandedRowIdx -= 1;
        }
        render();
        schedulePromptPreview();
      });
    });

    // Toggle row detail drawer (⋯ and +N)
    backdrop.querySelectorAll('[data-action="toggle-row"]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.dataset.rowIdx);
        expandedRowIdx = expandedRowIdx === idx ? null : idx;
        aliasDraft = '';
        aliasInlineError = '';
        render();
      });
    });

    backdrop.querySelector('[data-action="close-row"]')?.addEventListener('click', () => {
      expandedRowIdx = null;
      aliasDraft = '';
      aliasInlineError = '';
      render();
    });

    // Clip preview popovers (main row + detail drawer)
    backdrop.querySelectorAll('button[data-action="preview-clip"]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        openClipPreview(btn, btn.dataset.stateId || '');
      });
    });

    // Detail drawer: aliases
    backdrop.querySelectorAll('button[data-action="del-alias"]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const row = draft.rows[Number(btn.dataset.rowIdx)];
        if (!row) return;
        row.aliases.splice(Number(btn.dataset.aliasIdx), 1);
        aliasInlineError = '';
        render();
        schedulePromptPreview();
      });
    });

    backdrop.querySelectorAll('form[data-action="add-alias-form"]').forEach((form) => {
      const idx = Number(form.dataset.rowIdx);
      const inp = form.querySelector('[data-role="alias-input"]');
      inp?.addEventListener('input', () => {
        aliasDraft = inp.value;
        if (aliasInlineError) {
          aliasInlineError = '';
          form.parentElement?.querySelector('.emo-inline-err')?.remove();
        }
      });
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        const row = draft.rows[idx];
        if (!row) return;
        const clean = String(inp?.value || '').trim().toLowerCase();
        if (!clean) return;
        if (!EMO_TOKEN_RE.test(clean)) {
          aliasInlineError = en
            ? 'Lowercase letters & underscore only (2–24 chars)'
            : '仅允许小写字母与下划线（2–24 位）';
          aliasDraft = clean;
          render();
          backdrop.querySelector('.emo-alias-inline-form input')?.focus();
          return;
        }
        if (!row.aliases.includes(clean)) {
          row.aliases.push(clean);
        }
        aliasDraft = '';
        aliasInlineError = '';
        render();
        schedulePromptPreview();
        backdrop.querySelector('.emo-alias-inline-form input')?.focus();
      });
    });

    // Detail drawer: rotation weights & clip binding
    backdrop.querySelectorAll('input[data-field="weight"]').forEach((inp) => {
      const idx = Number(inp.dataset.rowIdx);
      const vIdx = Number(inp.dataset.varIdx);
      const syncWeightsInPlace = () => {
        const row = draft.rows[idx];
        if (!row || !row.variants[vIdx]) return;
        const parsed = Math.max(1, Math.min(100, Number(inp.value) || 1));
        row.variants[vIdx].weight = parsed;
        const sum = row.variants.reduce((acc, v) => acc + Math.max(1, Number(v.weight) || 1), 0) || 1;
        const detailTr = inp.closest('.emo-detail-row');
        detailTr?.querySelectorAll('.emo-weight-item').forEach((itemEl) => {
          const itemIdx = Number(itemEl.dataset.varIdx);
          const v = row.variants[itemIdx];
          if (!v) return;
          const pct = Math.round((Math.max(1, Number(v.weight) || 1) / sum) * 100);
          const fill = itemEl.querySelector('.emo-weight-bar-fill');
          const pctEl = itemEl.querySelector('.emo-weight-pct');
          if (fill) fill.style.width = `${pct}%`;
          if (pctEl) pctEl.textContent = `${pct}%`;
        });
        schedulePromptPreview();
      };
      inp.addEventListener('input', syncWeightsInPlace);
      inp.addEventListener('change', () => {
        const row = draft.rows[idx];
        if (!row || !row.variants[vIdx]) return;
        row.variants[vIdx].weight = Math.max(1, Math.min(100, Number(inp.value) || 1));
        render();
        schedulePromptPreview();
      });
    });

    backdrop.querySelectorAll('button[data-action="del-clip"]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const row = draft.rows[Number(btn.dataset.rowIdx)];
        if (!row || row.variants.length <= 1) return;
        row.variants.splice(Number(btn.dataset.varIdx), 1);
        render();
        schedulePromptPreview();
      });
    });

    backdrop.querySelectorAll('select[data-action="add-clip"]').forEach((sel) => {
      sel.addEventListener('change', () => {
        const sid = sel.value;
        if (!sid) return;
        const row = draft.rows[Number(sel.dataset.rowIdx)];
        const st = stateById().get(sid);
        if (row && st && !row.variants.some((v) => v.state_id === sid)) {
          row.variants.push({
            state_id: st.state_id,
            avatar_id: st.avatar_id,
            weight: 2,
            loop_mode: 'forward',
            min_text_chars: 0,
            cooldown_ms: 0,
            is_heavy: false,
          });
          render();
          schedulePromptPreview();
        }
      });
    });

    // Bottom Accordion 1: Default Fallback Actions (2x2)
    backdrop.querySelectorAll('select[data-fallback-slot]').forEach((sel) => {
      sel.addEventListener('change', () => {
        const slot = sel.dataset.fallbackSlot;
        const tok = sel.value;
        draft.rows.forEach((r) => { r[slot] = false; });
        if (tok) {
          const hit = draft.rows.find((r) => r.token === tok);
          if (hit) {
            hit[slot] = true;
            if (slot === 'is_idle' || slot === 'is_default_speaking') {
              hit.enabled = true;
            }
          }
        }
        render();
        schedulePromptPreview();
      });
    });

    backdrop.querySelector('#emoFallbackToggle')?.addEventListener('click', () => {
      openFallback = !openFallback;
      const body = backdrop.querySelector('#emoFallbackBody');
      if (body) body.style.display = openFallback ? '' : 'none';
      const head = backdrop.querySelector('#emoFallbackToggle');
      head?.setAttribute('aria-expanded', openFallback ? 'true' : 'false');
      head?.closest('.emo-acc')?.classList.toggle('is-open', openFallback);
    });

    // Bottom Accordion 2: Advanced Rules
    backdrop.querySelector('#emoAdvToggle')?.addEventListener('click', () => {
      openAdv = !openAdv;
      const body = backdrop.querySelector('#emoAdvBody');
      if (body) body.style.display = openAdv ? '' : 'none';
      const head = backdrop.querySelector('#emoAdvToggle');
      head?.setAttribute('aria-expanded', openAdv ? 'true' : 'false');
      head?.closest('.emo-acc')?.classList.toggle('is-open', openAdv);
    });

    backdrop.querySelectorAll('input[data-policy]').forEach((inp) => {
      inp.addEventListener('change', () => {
        draft.policy[inp.dataset.policy] = Math.max(0, Number(inp.value) || 0);
        if (inp.dataset.policy === 'same_emo_cooldown_ms') {
          const advSum = backdrop.querySelector('#emoAdvSummary');
          if (advSum) {
            advSum.innerHTML = `<span>${escapeHtml(en ? 'Cooldown' : '冷却')}<b>${Math.round((Number(draft.policy.same_emo_cooldown_ms) || 0) / 1000)}s</b></span><span>${escapeHtml(en ? 'Rules' : '规则')}<b>${draft.keywordRules.length}${en ? '' : ' 条'}</b></span>`;
          }
        }
        schedulePromptPreview();
      });
    });

    backdrop.querySelectorAll('input[data-policy-bool]').forEach((inp) => {
      inp.addEventListener('change', () => {
        draft.policy[inp.dataset.policyBool] = Boolean(inp.checked);
        schedulePromptPreview();
      });
    });

    backdrop.querySelector('#emoAddKwBtn')?.addEventListener('click', () => {
      const defEmo = draft.rows.find((r) => r.enabled && r.is_default_speaking)?.token
        || draft.rows.find((r) => r.enabled)?.token
        || '';
      draft.keywordRules.push({ pattern: '', emo: defEmo });
      openAdv = true;
      render();
    });

    backdrop.querySelectorAll('.emo-kw-row').forEach((rowEl) => {
      const kIdx = Number(rowEl.dataset.kwIdx);
      const kr = draft.keywordRules[kIdx];
      if (!kr) return;
      rowEl.querySelector('input[data-kw-field="pattern"]')?.addEventListener('input', (e) => {
        kr.pattern = e.target.value;
        syncErrorBannerAndSaveBtn();
      });
      rowEl.querySelector('select[data-kw-field="emo"]')?.addEventListener('change', (e) => {
        kr.emo = e.target.value;
        syncErrorBannerAndSaveBtn();
      });
      rowEl.querySelector('button[data-action="del-kw"]')?.addEventListener('click', () => {
        draft.keywordRules.splice(kIdx, 1);
        render();
        syncErrorBannerAndSaveBtn();
      });
    });

    // Bottom Accordion 3: Actual Prompt Preview
    backdrop.querySelector('#emoCopyPromptBtn')?.addEventListener('click', async (e) => {
      e.stopPropagation();
      try {
        await navigator.clipboard.writeText(renderedPrompt);
        toast(en ? 'Prompt copied' : '已复制给 AI 的提示词');
      } catch {
        toast(en ? 'Copy failed' : '复制失败，请展开后手动复制', 'error');
      }
    });

    const togglePrompt = () => {
      openPrompt = !openPrompt;
      const body = backdrop.querySelector('#emoPromptBody');
      if (body) body.style.display = openPrompt ? '' : 'none';
      const head = backdrop.querySelector('#emoPromptToggle');
      head?.setAttribute('aria-expanded', openPrompt ? 'true' : 'false');
      head?.closest('.emo-acc')?.classList.toggle('is-open', openPrompt);
    };
    const promptHead = backdrop.querySelector('#emoPromptToggle');
    promptHead?.addEventListener('click', (e) => {
      if (e.target.closest('#emoCopyPromptBtn')) return;
      togglePrompt();
    });
    promptHead?.addEventListener('keydown', (e) => {
      if ((e.key === 'Enter' || e.key === ' ') && e.target === promptHead) {
        e.preventDefault();
        togglePrompt();
      }
    });
  };

  render();
}
