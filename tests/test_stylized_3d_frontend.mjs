import assert from 'node:assert/strict';
import test from 'node:test';

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add: (...cls) => cls.forEach((c) => set.add(c)),
    remove: (...cls) => cls.forEach((c) => set.delete(c)),
    toggle: (c, force) => {
      if (force === undefined) {
        if (set.has(c)) {
          set.delete(c);
          return false;
        }
        set.add(c);
        return true;
      }
      if (force) set.add(c);
      else set.delete(c);
      return force;
    },
    contains: (c) => set.has(c),
  };
}

function makeMockVideo({ duration = 4.0, currentTime = 0.5, paused = false, hidden = false } = {}) {
  const listeners = new Map();
  return {
    className: '',
    classList: makeClassList(hidden ? ['hidden'] : []),
    style: {},
    dataset: {},
    parentElement: null,
    duration,
    currentTime,
    paused,
    ended: false,
    loop: true,
    muted: true,
    readyState: 4,
    src: '',
    play() {
      this.paused = false;
      this.ended = false;
      return Promise.resolve();
    },
    pause() {
      this.paused = true;
    },
    load() {},
    setAttribute() {},
    addEventListener(type, fn, opts) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push({ fn, once: Boolean(opts?.once) });
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type) || [];
      listeners.set(type, list.filter((item) => item.fn !== fn));
    },
    emit(type) {
      const list = (listeners.get(type) || []).slice();
      for (const item of list) {
        if (item.once) this.removeEventListener(type, item.fn);
        item.fn();
      }
    },
  };
}

function makeMockCanvas() {
  return {
    width: 360,
    height: 640,
    classList: makeClassList(['hidden']),
    getContext() {
      return {
        createLinearGradient: () => ({ addColorStop() {} }),
        createRadialGradient: () => ({ addColorStop() {} }),
        fillRect() {},
        beginPath() {},
        arc() {},
        ellipse() {},
        moveTo() {},
        quadraticCurveTo() {},
        fill() {},
        stroke() {},
        save() {},
        restore() {},
        translate() {},
        rotate() {},
        fillText() {},
      };
    },
  };
}

function installBrowserGlobals() {
  const prev = {
    Audio: globalThis.Audio,
    URL: globalThis.URL,
    requestAnimationFrame: globalThis.requestAnimationFrame,
    cancelAnimationFrame: globalThis.cancelAnimationFrame,
    fetch: globalThis.fetch,
  };
  let nextBlob = 1;
  globalThis.Audio = class FakeAudio {
    constructor() {
      this.src = '';
      this.currentTime = 0;
      this.paused = true;
      this.onended = null;
      this.onerror = null;
    }
    play() {
      this.paused = false;
      return Promise.resolve();
    }
    pause() {
      this.paused = true;
    }
  };
  globalThis.URL = {
    ...prev.URL,
    createObjectURL: () => `blob:mock-${nextBlob++}`,
    revokeObjectURL: () => {},
  };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.cancelAnimationFrame = () => {};
  globalThis.fetch = undefined;
  return () => {
    for (const [k, v] of Object.entries(prev)) {
      globalThis[k] = v;
    }
  };
}

const MANIFEST_3D = {
  avatar_pack: 'demo_3d_9state',
  avatar_style: 'stylized_3d',
  lip_mode: 'animated_talk',
  lip_sync_required: false,
  fps: 30,
  states: {
    idle: { avatar_id: 'demo_3d_idle', video: 'demo_3d_idle.mp4' },
    welcome: { avatar_id: 'demo_3d_welcome', video: 'demo_3d_welcome.mp4' },
    thinking: { avatar_id: 'demo_3d_thinking', video: 'demo_3d_thinking.mp4' },
    explain_base: { avatar_id: 'demo_3d_explain_base', video: 'demo_3d_explain_base.mp4' },
    happy: { avatar_id: 'demo_3d_happy', video: 'demo_3d_happy.mp4' },
  },
};

const MANIFEST_REALISTIC = {
  avatar_pack: 'demo_9state',
  avatar_style: 'realistic',
  lip_mode: 'closed_lips',
  lip_sync_required: true,
  fps: 25,
  states: {
    idle: { avatar_id: 'demo_idle', video: 'demo_idle.mp4' },
    happy: { avatar_id: 'demo_happy', video: 'demo_happy.mp4' },
  },
};

test('TalkAliveMediaClient animated_talk: snaps immediately to idle on TTS ended and cancel/stopAudio', async () => {
  const restore = installBrowserGlobals();
  try {
    const { TalkAliveMediaClient } = await import('../web/webrtc-client.js');
    const videoEl = makeMockVideo({ duration: 4.0, currentTime: 0.4, paused: false, hidden: false });
    const applied = [];
    const client = new TalkAliveMediaClient({
      videoEl,
      canvasEl: makeMockCanvas(),
      manifest: MANIFEST_3D,
      assetBaseUrl: '/assets/demo-avatar-3d',
      onAvatarApplied: (id) => applied.push(id),
    });

    assert.equal(client.isAnimatedTalk(), true);
    assert.equal(client.fps, 30);

    // Move to talking state and queue two audio clips
    client.setMockAvatar('demo_3d_happy', { immediate: true });
    assert.equal(client.currentAvatarId, 'demo_3d_happy');

    client.audioQueue.push('blob:clip-1', 'blob:clip-2');
    client._drainAudioQueue();
    assert.equal(client.playingAudio, true);

    // While audio is active, non-immediate switch to idle must be deferred (keep talking mouth moving)
    client.setMockAvatar('demo_3d_idle', { immediate: false });
    assert.equal(client.currentAvatarId, 'demo_3d_happy');

    // First audio clip finishes; second still queued -> stay on talking state
    client.audioEl.onended();
    assert.equal(client.playingAudio, true);
    assert.equal(client.currentAvatarId, 'demo_3d_happy');

    // Second (final) audio clip finishes -> snap immediately to idle (even though video has 3.6s left)
    videoEl.currentTime = 0.4;
    client.audioEl.onended();
    assert.equal(client.playingAudio, false);
    assert.equal(client.currentAvatarId, 'demo_3d_idle');
    assert.equal(client.pendingAvatarId, null);

    // Now test cancel / barge-in via stopAudio()
    client.setMockAvatar('demo_3d_welcome', { immediate: true });
    client.audioQueue.push('blob:clip-3');
    client._drainAudioQueue();
    assert.equal(client.currentAvatarId, 'demo_3d_welcome');
    client.stopAudio();
    assert.equal(client.playingAudio, false);
    assert.equal(client.currentAvatarId, 'demo_3d_idle');
    assert.equal(client.pendingAvatarId, null);

    // When audio is NOT playing, non-immediate switch to idle snaps immediately (no silent lip flap)
    client.setMockAvatar('demo_3d_happy', { immediate: true });
    videoEl.currentTime = 0.5;
    client.setMockAvatar('demo_3d_idle', { immediate: false });
    assert.equal(client.currentAvatarId, 'demo_3d_idle');
  } finally {
    restore();
  }
});

test('TalkAliveMediaClient realistic mode: preserves non-immediate idle wait and does not auto-snap on audio end', async () => {
  const restore = installBrowserGlobals();
  try {
    const { TalkAliveMediaClient } = await import('../web/webrtc-client.js');
    const videoEl = makeMockVideo({ duration: 4.0, currentTime: 0.4, paused: false, hidden: false });
    const client = new TalkAliveMediaClient({
      videoEl,
      canvasEl: makeMockCanvas(),
      manifest: MANIFEST_REALISTIC,
      assetBaseUrl: '/assets/demo-avatar',
    });

    assert.equal(client.isAnimatedTalk(), false);
    assert.equal(client.fps, 25);

    client.setMockAvatar('demo_happy', { immediate: true });
    client.audioQueue.push('blob:r-1');
    client._drainAudioQueue();
    client.audioEl.onended();
    assert.equal(client.currentAvatarId, 'demo_happy');

    // Non-immediate switch to idle waits for clip end (pendingAvatarId set)
    videoEl.currentTime = 0.5;
    client.setMockAvatar('demo_idle', { immediate: false });
    assert.equal(client.pendingAvatarId, 'demo_idle');
    assert.equal(client.currentAvatarId, 'demo_happy');
  } finally {
    restore();
  }
});

function makeLayerDomVideo({ duration = 4.0, readyState = 4, hidden = false } = {}) {
  const listeners = new Map();
  const v = {
    className: '',
    classList: makeClassList(hidden ? ['hidden'] : []),
    style: {},
    dataset: {},
    parentElement: null,
    duration,
    currentTime: 0,
    paused: false,
    ended: false,
    loop: true,
    muted: true,
    readyState,
    offsetWidth: 400,
    _src: '',
    play() {
      this.paused = false;
      this.ended = false;
      return Promise.resolve();
    },
    pause() {
      this.paused = true;
    },
    load() {},
    setAttribute() {},
    addEventListener(type, fn, opts) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push({ fn, once: Boolean(opts?.once) });
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type) || [];
      listeners.set(type, list.filter((item) => item.fn !== fn));
    },
    emit(type, evt = {}) {
      const list = (listeners.get(type) || []).slice();
      for (const item of list) {
        if (item.once) this.removeEventListener(type, item.fn);
        item.fn(evt);
      }
    },
    insertAdjacentElement(_pos, sibling) {
      this._sibling = sibling;
    },
  };
  Object.defineProperty(v, 'src', {
    get() { return this._src; },
    set(val) { this._src = val; },
  });
  return v;
}

function installDoubleBufferGlobals() {
  const restore = installBrowserGlobals();
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const prevRaf = globalThis.requestAnimationFrame;
  const rafTimers = new Set();
  let standbyCreated = null;
  globalThis.document = {
    createElement(tag) {
      if (tag === 'video') {
        standbyCreated = makeLayerDomVideo({ readyState: 0, hidden: true });
        return standbyCreated;
      }
      throw new Error(`unexpected tag ${tag}`);
    },
  };
  globalThis.window = {
    getComputedStyle: () => ({ objectFit: 'cover' }),
  };
  globalThis.requestAnimationFrame = (cb) => {
    const id = setTimeout(() => {
      rafTimers.delete(id);
      cb(performance.now());
    }, 0);
    rafTimers.add(id);
    return id;
  };
  return {
    getStandby: () => standbyCreated,
    restore() {
      for (const id of rafTimers) clearTimeout(id);
      rafTimers.clear();
      globalThis.document = prevDoc;
      globalThis.window = prevWin;
      globalThis.requestAnimationFrame = prevRaf;
      restore();
    },
  };
}

test('Zero-black-frame: _waitFirstFramePainted does NOT resolve at 450ms when readyState < 2', async () => {
  const env = installDoubleBufferGlobals();
  try {
    const { TalkAliveMediaClient } = await import('../web/webrtc-client.js');
    const primary = makeLayerDomVideo({ readyState: 4, hidden: false });
    primary.parentElement = {};
    const client = new TalkAliveMediaClient({
      videoEl: primary,
      canvasEl: makeMockCanvas(),
      manifest: MANIFEST_REALISTIC,
      assetBaseUrl: '/assets/demo-avatar',
    });
    const standby = env.getStandby();
    assert.ok(standby, 'standby video must be created');

    const token = ++client._switchToken;
    let resolved = false;
    const p = client._waitFirstFramePainted(standby, token).then((ok) => {
      resolved = true;
      return ok;
    });

    // Wait 520ms (past legacy 450ms blind timeout) while readyState is still 0
    await new Promise((r) => setTimeout(r, 520));
    assert.equal(resolved, false, 'Must NOT blind-switch at 450ms while readyState < 2');

    // Now video decodes frame 0 and fires loadeddata
    standby.readyState = 2;
    standby.emit('loadeddata');
    const ok = await p;
    assert.equal(ok, true);
  } finally {
    env.restore();
  }
});

test('Zero-black-frame: z-index overlay keeps bottom active opacity=1 and delays pause until upper fade completes', async () => {
  const env = installDoubleBufferGlobals();
  try {
    const { TalkAliveMediaClient } = await import('../web/webrtc-client.js');
    const primary = makeLayerDomVideo({ readyState: 4, hidden: false });
    primary.parentElement = {};
    primary.dataset.rawSrc = '/assets/demo-avatar/demo_idle.mp4';
    const client = new TalkAliveMediaClient({
      videoEl: primary,
      canvasEl: makeMockCanvas(),
      manifest: MANIFEST_REALISTIC,
      assetBaseUrl: '/assets/demo-avatar',
    });
    const standby = env.getStandby();
    client.setTransitionDuration(100);

    client.playSpokenClip('/assets/demo-avatar/showcase/zh_happy.mp4', { avatarId: 'demo_happy' });
    await new Promise((r) => setTimeout(r, 10));

    // Before first frame arrives: active stays opaque on lower layer, standby hidden on upper layer
    assert.equal(primary.style.opacity, '1');
    assert.equal(primary.style.zIndex, '1');
    assert.equal(standby.style.opacity, '0');
    assert.equal(standby.style.zIndex, '2');
    assert.equal(primary.paused, false);

    // First frame arrives -> upper layer fades 0->1 while lower layer STAYS opacity=1 and NOT paused yet
    standby.readyState = 2;
    standby.emit('loadeddata');
    await new Promise((r) => setTimeout(r, 30));
    assert.equal(standby.style.opacity, '1');
    assert.equal(standby.style.zIndex, '2');
    assert.equal(primary.style.opacity, '1', 'Bottom layer MUST stay opacity=1 during fade (zero background bleed)');
    assert.equal(primary.paused, false, 'Bottom layer MUST NOT pause before upper fade completes');

    // Upper fade finishes -> old layer drops to opacity=0 and pauses
    standby.emit('transitionend', { propertyName: 'opacity' });
    assert.equal(primary.style.opacity, '0');
    assert.equal(primary.paused, true);
    assert.equal(client.activeVideoEl, standby);
  } finally {
    env.restore();
  }
});

test('Zero-black-frame: _resolveReadySrc awaits in-flight _blobPending instead of duplicating network request', async () => {
  const env = installDoubleBufferGlobals();
  let fetchCalls = 0;
  let resolveFetch = null;
  globalThis.fetch = () => {
    fetchCalls += 1;
    return new Promise((r) => {
      resolveFetch = () => r({ ok: true, blob: () => Promise.resolve(new Blob(['mp4'])) });
    });
  };
  try {
    const { TalkAliveMediaClient } = await import('../web/webrtc-client.js');
    const primary = makeLayerDomVideo({ readyState: 4, hidden: false });
    primary.parentElement = {};
    const client = new TalkAliveMediaClient({
      videoEl: primary,
      canvasEl: makeMockCanvas(),
      manifest: MANIFEST_REALISTIC,
      assetBaseUrl: '/assets/demo-avatar',
    });

    const url = '/assets/demo-avatar/showcase/zh_welcome.mp4';
    const before = fetchCalls;
    client.preloadUrls([url]);
    assert.equal(fetchCalls - before, 1);

    const token = ++client._switchToken;
    const resolvedPromise = client._resolveReadySrc(url, token);
    resolveFetch();
    const resolved = await resolvedPromise;
    assert.ok(resolved.startsWith('blob:mock-'), `Expected blob URL, got ${resolved}`);
    assert.equal(fetchCalls - before, 1, 'Must reuse in-flight preload blob without double-fetching');
  } finally {
    env.restore();
  }
});

test('Zero-black-frame: rapid interrupt back to idle during mid-fade restores bottom layer with zero bleed', async () => {
  const env = installDoubleBufferGlobals();
  try {
    const { TalkAliveMediaClient } = await import('../web/webrtc-client.js');
    const primary = makeLayerDomVideo({ readyState: 4, hidden: false });
    primary.parentElement = {};
    primary.dataset.rawSrc = '/assets/demo-avatar/demo_idle.mp4';
    const client = new TalkAliveMediaClient({
      videoEl: primary,
      canvasEl: makeMockCanvas(),
      manifest: MANIFEST_REALISTIC,
      assetBaseUrl: '/assets/demo-avatar',
    });
    const standby = env.getStandby();
    client.setTransitionDuration(110);

    // Start switching idle -> happy
    client.playSpokenClip('/assets/demo-avatar/showcase/zh_happy.mp4', { avatarId: 'demo_happy' });
    await new Promise((r) => setTimeout(r, 10));
    standby.readyState = 2;
    standby.emit('loadeddata');
    await new Promise((r) => setTimeout(r, 25));
    // Fade is now in flight (standby opacity=1 transition, primary opacity=1 bottom)
    assert.equal(primary.style.opacity, '1');

    // Immediately interrupt back to idle before transitionend fires
    client.setMockAvatar('demo_idle', { immediate: true });
    assert.equal(primary.style.opacity, '1', 'Bottom idle layer must stay fully opaque');
    assert.equal(primary.paused, false, 'Bottom idle layer must remain active');
    assert.equal(standby.style.opacity, '0', 'Interrupted upper layer must drop immediately');
    assert.equal(standby.paused, true);
    assert.equal(client.activeVideoEl, primary);
  } finally {
    env.restore();
  }
});
