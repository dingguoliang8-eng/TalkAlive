/**
 * TalkAlive Live Demo — Side-by-side Same-State Comparison View (A/B/C).
 * Pure ES module (zero build, zero framework).
 */

import { getCombo, isPublicStateEntry } from './catalog.js';

const DRIFT_THRESHOLD_S = 0.12;
const SYNC_INTERVAL_MS = 500;
const READY_TIMEOUT_MS = 3000;

export function createCompareController({
  container,
  getCatalog,
  getLang,
  onSelectChange,
  onToast,
}) {
  let active = false;
  let state = {
    scene: 'livestream',
    avatar: 'female',
    actionState: 'welcome',
    cmp: ['gflow', 'muse2api', 'aliyun'],
    audioSource: 'mute', // 'mute' | modelId
    rate: 1,
    playing: false,
  };
  let videoRefs = []; // { modelId, videoEl, duration, statusEl, hasAudio, hdBtn, loadedHd }
  let syncTimer = null;
  let cycleTimer = null;
  let mobileCols = ['gflow', 'aliyun'];

  function prefersReducedMotionOrSaveData() {
    try {
      if (globalThis.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches) return true;
      if (globalThis.navigator?.connection?.saveData) return true;
    } catch {
      // ignore
    }
    return false;
  }

  function clearTimers() {
    if (syncTimer) {
      clearInterval(syncTimer);
      syncTimer = null;
    }
    if (cycleTimer) {
      clearTimeout(cycleTimer);
      cycleTimer = null;
    }
  }

  function stopAllVideos() {
    clearTimers();
    state.playing = false;
    for (const ref of videoRefs) {
      try {
        ref.videoEl.pause();
      } catch {
        // ignore
      }
    }
    const playBtn = container.querySelector('#cmpPlayBtn');
    if (playBtn) {
      playBtn.textContent = getLang() === 'en' ? '▶ Play' : '▶ 播放';
      playBtn.setAttribute('aria-pressed', 'false');
    }
  }

  function applyAudioSource() {
    for (const ref of videoRefs) {
      ref.videoEl.muted = state.audioSource !== ref.modelId || !ref.hasAudio;
    }
  }

  function getReadyVideoRefs() {
    return videoRefs.filter((r) => r.videoEl && !r.failed);
  }

  function scheduleSyncLoop() {
    clearTimers();
    const refs = getReadyVideoRefs();
    if (refs.length === 0) return;

    const durations = refs
      .map((r) => Number(r.videoEl.duration))
      .filter((d) => Number.isFinite(d) && d > 0.2);
    const cycleSec = durations.length > 0 ? Math.min(...durations) : 4.0;
    const cycleMs = Math.max(500, Math.round((cycleSec * 1000) / state.rate));

    // Periodic master-clock drift correction (<= 120ms)
    syncTimer = setInterval(() => {
      if (!state.playing) return;
      const alive = getReadyVideoRefs().filter((r) => !r.videoEl.paused);
      if (alive.length < 2) return;
      const masterTime = alive[0].videoEl.currentTime;
      for (let i = 1; i < alive.length; i += 1) {
        const drift = Math.abs(alive[i].videoEl.currentTime - masterTime);
        if (drift > DRIFT_THRESHOLD_S) {
          try {
            alive[i].videoEl.currentTime = masterTime;
          } catch {
            // ignore seek failure
          }
        }
      }
    }, SYNC_INTERVAL_MS);

    cycleTimer = setTimeout(() => {
      if (!state.playing) return;
      for (const r of getReadyVideoRefs()) {
        try {
          r.videoEl.currentTime = 0;
          r.videoEl.play().catch(() => {});
        } catch {
          // ignore
        }
      }
      scheduleSyncLoop();
    }, cycleMs);
  }

  async function waitReadyWithTimeout(videoEl, timeoutMs = READY_TIMEOUT_MS) {
    if (videoEl.readyState >= 2) return true;
    return await new Promise((resolve) => {
      let settled = false;
      const done = (ok) => {
        if (settled) return;
        settled = true;
        clearTimeout(t);
        videoEl.removeEventListener('canplay', onReady);
        videoEl.removeEventListener('error', onErr);
        resolve(ok);
      };
      const onReady = () => done(true);
      const onErr = () => done(false);
      const t = setTimeout(() => done(false), timeoutMs);
      videoEl.addEventListener('canplay', onReady, { once: true });
      videoEl.addEventListener('error', onErr, { once: true });
    });
  }

  async function playAll({ reset = true } = {}) {
    const refs = getReadyVideoRefs();
    if (refs.length === 0) return;
    const playBtn = container.querySelector('#cmpPlayBtn');
    if (playBtn) playBtn.textContent = getLang() === 'en' ? '⏳ Syncing…' : '⏳ 同步中…';

    await Promise.all(refs.map((r) => waitReadyWithTimeout(r.videoEl)));
    state.playing = true;
    applyAudioSource();

    requestAnimationFrame(() => {
      for (const r of getReadyVideoRefs()) {
        try {
          if (reset) r.videoEl.currentTime = 0;
          r.videoEl.playbackRate = state.rate;
          r.videoEl.play().catch(() => {});
        } catch {
          // ignore
        }
      }
      if (playBtn) {
        playBtn.textContent = getLang() === 'en' ? '⏸ Pause' : '⏸ 暂停';
        playBtn.setAttribute('aria-pressed', 'true');
      }
      scheduleSyncLoop();
    });
  }

  function getActionStatesForScene(catalog, sceneId) {
    const sceneObj = (catalog.scenes || []).find((s) => s.id === sceneId);
    return sceneObj?.states || [];
  }

  function getActiveColumnModels(catalog) {
    const isMobile = typeof globalThis.innerWidth === 'number' && globalThis.innerWidth < 960;
    const allIds = (catalog.models || []).map((m) => m.id);
    if (isMobile) {
      return mobileCols.filter((id) => allIds.includes(id)).slice(0, 2);
    }
    const chosen = state.cmp.filter((id) => allIds.includes(id));
    return chosen.length > 0 ? chosen.slice(0, 3) : allIds.slice(0, 3);
  }

  function renderColumnFooterText(model, combo, stateEntry, lang) {
    const costLabel = model.cost?.label_zh || (model.cost?.tier === 'paid_api' ? '商用 API' : '0 现金');
    if (!combo || combo.status === 'missing') {
      return {
        resTag: lang === 'en' ? 'Not available' : '待补齐',
        badge: lang === 'en' ? 'Missing' : '待补齐',
        cost: costLabel,
        badgeClass: 'is-missing',
      };
    }
    if (!stateEntry || !isPublicStateEntry(stateEntry)) {
      return {
        resTag: lang === 'en' ? 'Pending QC / Missing' : '该底座暂无/未合格',
        badge: lang === 'en' ? 'Hidden' : '未展示',
        cost: costLabel,
        badgeClass: 'is-missing',
      };
    }
    const hasVideo = Boolean(stateEntry.preview);
    const fullList = Array.isArray(stateEntry.full) ? stateEntry.full : [];
    const primaryFull = fullList[fullList.length - 1] || fullList[0] || null;
    const resTag = hasVideo
      ? (primaryFull?.res_tag || (lang === 'en' ? 'Preview' : '预览'))
      : (lang === 'en' ? 'Keyframe only' : '关键帧·无视频');
    const badge = stateEntry.qc === 'probe'
      ? (lang === 'en' ? 'Single Probe' : '单段探测')
      : (hasVideo ? (lang === 'en' ? 'Pass' : '合格') : (lang === 'en' ? 'Keyframe' : '关键帧'));
    const badgeClass = stateEntry.qc === 'probe' ? 'is-probe' : (hasVideo ? 'is-pass' : 'is-keyframe');
    return { resTag, badge, cost: costLabel, badgeClass, fullList };
  }

  function render() {
    const catalog = getCatalog();
    if (!catalog || !container) return;
    clearTimers();
    videoRefs = [];
    const lang = getLang();

    const sceneList = catalog.scenes || [];
    if (!sceneList.some((s) => s.id === state.scene)) state.scene = 'livestream';
    const sceneChars = (catalog.characters || []).filter((c) => c.scene === state.scene);
    if (!sceneChars.some((c) => c.key === state.avatar)) {
      state.avatar = sceneChars[0]?.key || 'female';
    }
    const allStates = getActionStatesForScene(catalog, state.scene);
    if (!allStates.some((s) => s.id === state.actionState)) {
      state.actionState = allStates.find((s) => s.id === 'welcome')?.id || allStates[0]?.id || 'idle';
    }

    const colModelIds = getActiveColumnModels(catalog);
    const isMobile = typeof globalThis.innerWidth === 'number' && globalThis.innerWidth < 960;

    container.innerHTML = '';

    // Shared selectors toolbar
    const bar = document.createElement('div');
    bar.className = 'cmp-toolbar';

    // Scene pills
    const sceneGroup = document.createElement('div');
    sceneGroup.className = 'cmp-group';
    const sceneLbl = document.createElement('span');
    sceneLbl.className = 'cmp-label';
    sceneLbl.textContent = lang === 'en' ? 'Scene' : '场景';
    sceneGroup.appendChild(sceneLbl);
    for (const sc of sceneList) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `cmp-pill ${sc.id === state.scene ? 'active' : ''}`;
      btn.textContent = lang === 'en' ? (sc.label_en || sc.label_zh) : sc.label_zh;
      btn.onclick = () => {
        state.scene = sc.id;
        const chars = (catalog.characters || []).filter((c) => c.scene === sc.id);
        state.avatar = chars[0]?.key || 'female';
        onSelectChange?.({ scene: state.scene, avatar: state.avatar, state: state.actionState, cmp: state.cmp });
        render();
      };
      sceneGroup.appendChild(btn);
    }
    bar.appendChild(sceneGroup);

    // Character pills (only show switcher if >1 char or always clear)
    const charGroup = document.createElement('div');
    charGroup.className = 'cmp-group';
    const charLbl = document.createElement('span');
    charLbl.className = 'cmp-label';
    charLbl.textContent = lang === 'en' ? 'Avatar' : '人物';
    charGroup.appendChild(charLbl);
    for (const ch of sceneChars) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `cmp-pill ${ch.key === state.avatar ? 'active' : ''}`;
      btn.textContent = ch.label_zh;
      btn.onclick = () => {
        state.avatar = ch.key;
        onSelectChange?.({ scene: state.scene, avatar: state.avatar, state: state.actionState, cmp: state.cmp });
        render();
      };
      charGroup.appendChild(btn);
    }
    bar.appendChild(charGroup);

    // Action state pills
    const actionGroup = document.createElement('div');
    actionGroup.className = 'cmp-group cmp-actions-scroll';
    const actionLbl = document.createElement('span');
    actionLbl.className = 'cmp-label';
    actionLbl.textContent = lang === 'en' ? 'State' : '动作';
    actionGroup.appendChild(actionLbl);
    for (const st of allStates) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `cmp-pill ${st.id === state.actionState ? 'active' : ''}`;
      btn.textContent = st.label_zh;
      btn.title = st.id;
      btn.onclick = () => {
        state.actionState = st.id;
        onSelectChange?.({ scene: state.scene, avatar: state.avatar, state: state.actionState, cmp: state.cmp });
        render();
      };
      actionGroup.appendChild(btn);
    }
    bar.appendChild(actionGroup);
    container.appendChild(bar);

    // Columns grid
    const grid = document.createElement('div');
    grid.className = `cmp-grid ${isMobile ? 'cols-2' : 'cols-3'}`;

    const colLetters = ['A', 'B', 'C'];
    colModelIds.forEach((modelId, idx) => {
      const model = (catalog.models || []).find((m) => m.id === modelId);
      if (!model) return;
      const combo = getCombo(catalog, modelId, state.scene, state.avatar);
      const stateEntry = combo?.states?.[state.actionState] || null;
      const isInteractivePack = combo?.status === 'interactive' && combo?.stage?.manifest_url;
      const footerInfo = renderColumnFooterText(model, combo, stateEntry, lang);

      const col = document.createElement('article');
      col.className = 'cmp-col';

      // Header
      const header = document.createElement('div');
      header.className = 'cmp-col-head';
      const badgeLetter = document.createElement('span');
      badgeLetter.className = 'cmp-col-letter';
      badgeLetter.textContent = colLetters[idx] || String(idx + 1);
      header.appendChild(badgeLetter);

      if (isMobile) {
        const sel = document.createElement('select');
        sel.className = 'cmp-model-select';
        sel.setAttribute('aria-label', `Column ${colLetters[idx]} model`);
        for (const m of catalog.models || []) {
          const opt = document.createElement('option');
          opt.value = m.id;
          opt.textContent = lang === 'en' ? (m.label_en || m.label_zh) : m.label_zh;
          opt.selected = m.id === modelId;
          sel.appendChild(opt);
        }
        sel.onchange = () => {
          mobileCols[idx] = sel.value;
          render();
        };
        header.appendChild(sel);
      } else {
        const title = document.createElement('span');
        title.className = 'cmp-col-title';
        title.textContent = lang === 'en' ? (model.label_en || model.label_zh) : model.label_zh;
        header.appendChild(title);
      }
      col.appendChild(header);

      // Media box (9:16)
      const mediaBox = document.createElement('div');
      mediaBox.className = 'cmp-media';

      if (isInteractivePack) {
        // Resolve existing pack video lazily via manifest convention
        const placeholder = document.createElement('div');
        placeholder.className = 'cmp-placeholder';
        placeholder.textContent = lang === 'en' ? 'Interactive pack (open Stage tab)' : '可交互底片包（切回交互舞台体验）';
        mediaBox.appendChild(placeholder);
        const manifestFolder = combo.stage.manifest_url.replace(/\/manifest\.json$/, '');
        fetch(combo.stage.manifest_url)
          .then((r) => r.ok ? r.json() : null)
          .then((mf) => {
            const vidFile = mf?.states?.[state.actionState]?.video;
            if (!vidFile || !mediaBox.isConnected) return;
            mediaBox.innerHTML = '';
            const vid = document.createElement('video');
            vid.src = `${manifestFolder}/${vidFile}`;
            vid.muted = true;
            vid.playsInline = true;
            vid.preload = 'metadata';
            vid.setAttribute('aria-label', `${model.label_zh} ${state.actionState} 视频`);
            mediaBox.appendChild(vid);
            videoRefs.push({ modelId, videoEl: vid, hasAudio: false, failed: false });
          })
          .catch(() => {});
      } else if (stateEntry && isPublicStateEntry(stateEntry) && stateEntry.preview) {
        const vid = document.createElement('video');
        vid.src = `./${stateEntry.preview}`;
        if (stateEntry.poster) vid.poster = `./${stateEntry.poster}`;
        vid.muted = true;
        vid.playsInline = true;
        vid.preload = 'metadata';
        vid.setAttribute('aria-label', `${model.label_zh} ${state.actionState} 视频`);
        const refObj = { modelId, videoEl: vid, hasAudio: false, failed: false };
        vid.addEventListener('error', () => {
          refObj.failed = true;
          if (stateEntry.poster) {
            mediaBox.innerHTML = '';
            const img = document.createElement('img');
            img.src = `./${stateEntry.poster}`;
            img.alt = `${model.label_zh} ${state.actionState}`;
            mediaBox.appendChild(img);
            const tag = document.createElement('span');
            tag.className = 'cmp-media-tag';
            tag.textContent = lang === 'en' ? 'Video unavailable' : '视频暂不可用';
            mediaBox.appendChild(tag);
          }
        });
        mediaBox.appendChild(vid);
        if (stateEntry.qc === 'probe') {
          const tag = document.createElement('span');
          tag.className = 'cmp-media-tag is-probe';
          tag.textContent = lang === 'en' ? 'No frame-lock probe' : '无首尾锁帧探测';
          mediaBox.appendChild(tag);
        }
        videoRefs.push(refObj);
      } else if (stateEntry && isPublicStateEntry(stateEntry) && stateEntry.poster) {
        const img = document.createElement('img');
        img.src = `./${stateEntry.poster}`;
        img.alt = `${model.label_zh} ${state.actionState}`;
        mediaBox.appendChild(img);
        const tag = document.createElement('span');
        tag.className = 'cmp-media-tag';
        tag.textContent = lang === 'en' ? 'Keyframe' : '关键帧';
        mediaBox.appendChild(tag);
      } else {
        const ph = document.createElement('div');
        ph.className = 'cmp-placeholder';
        ph.textContent = stateEntry?.qc === 'tbd'
          ? (lang === 'en' ? 'Pending rework (hidden)' : '待返修（暂不展示）')
          : (lang === 'en' ? 'Not available for this model' : '该底座暂无此动作');
        mediaBox.appendChild(ph);
      }
      col.appendChild(mediaBox);

      // Footer metadata
      const foot = document.createElement('div');
      foot.className = 'cmp-col-foot';
      const meta = document.createElement('div');
      meta.className = 'cmp-foot-meta';
      const resSpan = document.createElement('span');
      resSpan.textContent = `${isInteractivePack ? '540p 网页包' : footerInfo.resTag} · ${footerInfo.cost}`;
      const badgeSpan = document.createElement('span');
      badgeSpan.className = `cmp-status-badge ${isInteractivePack ? 'is-pass' : footerInfo.badgeClass}`;
      badgeSpan.textContent = isInteractivePack ? (lang === 'en' ? 'Interactive' : '可交互') : footerInfo.badge;
      meta.appendChild(resSpan);
      meta.appendChild(badgeSpan);
      foot.appendChild(meta);

      // Load HD button when remote full[] URL exists (match primary full item displayed in footer)
      const hdCandidates = Array.isArray(footerInfo.fullList)
        ? footerInfo.fullList.filter((x) => x && x.url)
        : [];
      const hdItem = hdCandidates.length > 0 ? hdCandidates[hdCandidates.length - 1] : null;
      if (hdItem && stateEntry?.preview) {
        const hdBtn = document.createElement('button');
        hdBtn.type = 'button';
        hdBtn.className = 'cmp-hd-btn';
        const mbText = hdItem.bytes ? ` ${(hdItem.bytes / 1024 / 1024).toFixed(1)}MB` : '';
        hdBtn.textContent = lang === 'en' ? `Load HD (${hdItem.res_tag}${mbText})` : `加载高清（${hdItem.res_tag}${mbText}）`;
        hdBtn.onclick = () => {
          const ref = videoRefs.find((r) => r.modelId === modelId);
          if (!ref) return;
          hdBtn.disabled = true;
          hdBtn.textContent = lang === 'en' ? 'Loading HD…' : '加载中…';
          const prevSrc = ref.videoEl.src;
          const prevTime = ref.videoEl.currentTime || 0;
          const onErr = () => {
            ref.videoEl.removeEventListener('canplay', onOk);
            ref.videoEl.src = prevSrc;
            hdBtn.disabled = false;
            hdBtn.textContent = lang === 'en' ? 'HD pending Release' : '高清待发布';
            onToast?.(lang === 'en'
              ? 'HD asset pending GitHub Release (demo-assets-v1); keeping lightweight preview.'
              : '高清原片尚未发布至 GitHub Release（demo-assets-v1），已保留轻预览。');
          };
          const onOk = () => {
            ref.videoEl.removeEventListener('error', onErr);
            ref.videoEl.currentTime = prevTime;
            if (state.playing) ref.videoEl.play().catch(() => {});
            hdBtn.textContent = lang === 'en' ? `HD loaded (${hdItem.res_tag})` : `已载高清（${hdItem.res_tag}）`;
          };
          ref.videoEl.addEventListener('error', onErr, { once: true });
          ref.videoEl.addEventListener('canplay', onOk, { once: true });
          ref.videoEl.src = hdItem.url;
        };
        foot.appendChild(hdBtn);
      }

      col.appendChild(foot);
      grid.appendChild(col);
    });

    container.appendChild(grid);

    // Sticky bottom sync control bar
    const controls = document.createElement('div');
    controls.className = 'cmp-controls';
    const hasAnyVideo = videoRefs.length > 0 || colModelIds.some((mid) => {
      const cb = getCombo(catalog, mid, state.scene, state.avatar);
      return cb?.status === 'interactive';
    });

    const playBtn = document.createElement('button');
    playBtn.id = 'cmpPlayBtn';
    playBtn.type = 'button';
    playBtn.className = 'cmp-ctrl-btn primary';
    playBtn.disabled = !hasAnyVideo;
    playBtn.setAttribute('aria-pressed', 'false');
    playBtn.textContent = lang === 'en' ? '▶ Play' : '▶ 播放';
    playBtn.onclick = () => {
      if (state.playing) stopAllVideos();
      else void playAll({ reset: false });
    };

    const replayBtn = document.createElement('button');
    replayBtn.type = 'button';
    replayBtn.className = 'cmp-ctrl-btn';
    replayBtn.disabled = !hasAnyVideo;
    replayBtn.textContent = lang === 'en' ? '⟲ Replay' : '⟲ 重播';
    replayBtn.onclick = () => void playAll({ reset: true });

    const rateBtn = document.createElement('button');
    rateBtn.type = 'button';
    rateBtn.className = 'cmp-ctrl-btn';
    rateBtn.disabled = !hasAnyVideo;
    rateBtn.textContent = `${state.rate}×`;
    rateBtn.onclick = () => {
      state.rate = state.rate === 1 ? 0.5 : 1;
      rateBtn.textContent = `${state.rate}×`;
      for (const r of videoRefs) r.videoEl.playbackRate = state.rate;
      if (state.playing) scheduleSyncLoop();
    };

    controls.appendChild(playBtn);
    controls.appendChild(replayBtn);
    controls.appendChild(rateBtn);

    // Audio source selector (defaults to muted; previews carry no audio track)
    const audioHint = document.createElement('span');
    audioHint.className = 'cmp-audio-hint';
    audioHint.textContent = hasAnyVideo
      ? (lang === 'en' ? '🔇 Muted (preview clips have no audio track)' : '🔇 静音（预览片无音轨）')
      : (lang === 'en' ? 'Keyframe-only comparison for this state' : '该动作暂无视频，仅关键帧对比');
    controls.appendChild(audioHint);
    container.appendChild(controls);

    // Honest non-same-seed notice
    const note = document.createElement('p');
    note.className = 'cmp-disclaimer';
    note.textContent = lang === 'en'
      ? 'ⓘ Outputs are NOT same-seed reproductions across models; resolution tags distinguish native vs upscaled.'
      : 'ⓘ 各底座非同种子产出；分辨率标签已注明原生 / 升频 / 720p 原片，请勿直接比较清晰度。';
    container.appendChild(note);

    // Auto-start softly unless reduced-motion or saveData
    if (active && hasAnyVideo && !prefersReducedMotionOrSaveData()) {
      void playAll({ reset: true });
    }
  }

  function handleKeydown(e) {
    if (!active) return;
    if (e.target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
    const catalog = getCatalog();
    if (!catalog) return;
    if (e.code === 'Space') {
      e.preventDefault();
      if (state.playing) stopAllVideos();
      else void playAll({ reset: false });
    } else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      const states = getActionStatesForScene(catalog, state.scene);
      if (states.length === 0) return;
      const curIdx = Math.max(0, states.findIndex((s) => s.id === state.actionState));
      const delta = e.key === 'ArrowRight' ? 1 : -1;
      const next = states[(curIdx + delta + states.length) % states.length];
      state.actionState = next.id;
      onSelectChange?.({ scene: state.scene, avatar: state.avatar, state: state.actionState, cmp: state.cmp });
      render();
    }
  }

  function handleVisibilityChange() {
    if (document.hidden && state.playing) {
      stopAllVideos();
    }
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', handleVisibilityChange);
    document.addEventListener('keydown', handleKeydown);
  }

  return {
    setActive(isActive, nextState = null) {
      active = Boolean(isActive);
      if (nextState) {
        if (nextState.scene) state.scene = nextState.scene;
        if (nextState.avatar) state.avatar = nextState.avatar;
        if (nextState.state) state.actionState = nextState.state;
        if (Array.isArray(nextState.cmp) && nextState.cmp.length > 0) state.cmp = nextState.cmp;
      }
      if (active) {
        render();
      } else {
        stopAllVideos();
      }
    },
    refresh() {
      if (active) render();
    },
    getState: () => ({ ...state }),
    dispose() {
      stopAllVideos();
      if (typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', handleVisibilityChange);
        document.removeEventListener('keydown', handleKeydown);
      }
    },
  };
}
