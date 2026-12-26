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

test('LiveTalking overlay: playSpokenClip plays local showcase over WebRTC without closing pc/srcObject and stopSpokenClip restores live', async () => {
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
    assert.ok(standby, 'standby overlay video must exist');

    const fakePc = {
      closed: false,
      close() { this.closed = true; },
    };
    const fakeStream = { id: 'webrtc-live-stream-1' };
    client.mode = 'livetalking';
    client.pc = fakePc;
    client.activeVideoEl = primary;
    primary.srcObject = fakeStream;
    primary.muted = false;
    primary.paused = false;

    let endedCount = 0;
    let errorCount = 0;
    client.playSpokenClip('/assets/demo-avatar/showcase/zh_welcome.mp4', {
      avatarId: 'demo_welcome',
      onEnded: () => { endedCount += 1; },
      onError: () => { errorCount += 1; },
    });
    await new Promise((r) => setTimeout(r, 15));

    // Before first frame painted: pc untouched, live video muted underneath, overlay staged on top
    assert.equal(errorCount, 0, 'playSpokenClip must not error in livetalking mode');
    assert.equal(fakePc.closed, false, 'RTCPeerConnection must never be closed');
    assert.equal(client.pc, fakePc);
    assert.equal(client.mode, 'livetalking');
    assert.equal(primary.srcObject, fakeStream, 'Live WebRTC srcObject must remain intact');
    assert.equal(primary.src, '', 'Live video src must never be overwritten');
    assert.equal(primary.muted, true, 'Underlying live video must be muted during showcase playback');
    assert.equal(primary.paused, false, 'Underlying live video must stay running');
    assert.equal(primary.style.zIndex, '1');
    assert.equal(primary.style.opacity, '1');
    assert.equal(standby.style.zIndex, '2');
    assert.equal(standby.muted, false);
    assert.equal(standby.loop, false);

    // First frame painted -> overlay becomes visible on top and activeVideoEl updates for chroma key
    standby.readyState = 2;
    standby.emit('loadeddata');
    await new Promise((r) => setTimeout(r, 30));
    assert.equal(standby.style.opacity, '1');
    assert.equal(standby.style.zIndex, '2');
    assert.equal(standby.paused, false);
    assert.equal(client.activeVideoEl, standby, 'activeVideoEl must point to overlay for chroma key compatibility');
    assert.equal(client.standbyVideoEl, standby, 'standbyVideoEl must stay bound to overlay (never swap onto primary)');
    assert.equal(primary.srcObject, fakeStream);
    assert.equal(primary.muted, true);
    assert.equal(fakePc.closed, false);

    // Clip 1 ends -> play clip 2 sequentially to verify primary is still never clobbered
    standby.emit('ended');
    assert.equal(endedCount, 1);

    client.playSpokenClip('/assets/demo-avatar/showcase/zh_happy.mp4', {
      avatarId: 'demo_happy',
      onEnded: () => { endedCount += 1; },
      onError: () => { errorCount += 1; },
    });
    await new Promise((r) => setTimeout(r, 35));
    assert.equal(errorCount, 0);
    assert.equal(primary.srcObject, fakeStream, 'Second showcase clip must not touch primary srcObject');
    assert.equal(primary.src, '', 'Second showcase clip must not overwrite primary src');
    assert.equal(standby.dataset.rawSrc, '/assets/demo-avatar/showcase/zh_happy.mp4');
    assert.equal(standby.style.opacity, '1');
    assert.equal(client.activeVideoEl, standby);

    // Stop / finish and restore live WebRTC stream
    client.stopSpokenClip({ restoreLive: true });
    assert.equal(fakePc.closed, false, 'RTCPeerConnection must stay open after restore');
    assert.equal(client.pc, fakePc);
    assert.equal(client.mode, 'livetalking');
    assert.equal(standby.paused, true, 'Overlay must be paused on restore');
    assert.equal(standby.muted, true, 'Overlay must be muted on restore');
    assert.equal(standby.style.opacity, '0', 'Overlay opacity must reset to 0');
    assert.equal(standby.classList.contains('hidden'), true);
    assert.equal(primary.srcObject, fakeStream, 'Live srcObject must survive restore');
    assert.equal(primary.classList.contains('hidden'), false);
    assert.equal(primary.style.opacity, '1');
    assert.ok(Number(primary.style.zIndex) > Number(standby.style.zIndex), 'Live videoEl must be placed on top of overlay');
    assert.equal(primary.muted, false, 'Live audio must be restored when soundEnabled is true');
    assert.equal(primary.paused, false);
    assert.equal(client.activeVideoEl, primary, 'activeVideoEl must restore to live videoEl');
  } finally {
    env.restore();
  }
});

test('LiveTalking overlay: autoplay muted fallback, mute state preservation, and mid-load cancel safety', async () => {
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
    const fakePc = { closed: false, close() { this.closed = true; } };
    const fakeStream = { id: 'webrtc-live-stream-2' };
    client.mode = 'livetalking';
    client.pc = fakePc;
    client.activeVideoEl = primary;
    primary.srcObject = fakeStream;
    primary.muted = false;

    // 1) Autoplay block triggers muted retry + onMutedFallback
    let playAttempts = 0;
    let mutedFallbackFired = 0;
    const origPlay = standby.play.bind(standby);
    standby.play = function () {
      playAttempts += 1;
      if (playAttempts === 1 && !this.muted) {
        return Promise.reject(new Error('NotAllowedError'));
      }
      return origPlay();
    };

    client.playSpokenClip('/assets/demo-avatar/showcase/zh_welcome.mp4', {
      avatarId: 'demo_welcome',
      onMutedFallback: () => { mutedFallbackFired += 1; },
    });
    await new Promise((r) => setTimeout(r, 15));
    standby.readyState = 2;
    standby.emit('loadeddata');
    await new Promise((r) => setTimeout(r, 30));

    assert.equal(mutedFallbackFired, 1, 'onMutedFallback must fire when unmuted autoplay is rejected');
    assert.equal(standby.muted, true);
    assert.equal(standby.style.opacity, '1');

    // 2) Respect user soundEnabled=false when restoring live
    client.setSoundEnabled(false);
    client.stopSpokenClip({ restoreLive: true });
    assert.equal(primary.muted, true, 'Live video must remain muted when soundEnabled is false');

    // 3) Mid-load cancel (interrupt/sendChat before loadeddata): late loadeddata must NOT re-show overlay
    client.setSoundEnabled(true);
    standby.play = origPlay;
    standby.readyState = 0;
    client.playSpokenClip('/assets/demo-avatar/showcase/zh_explain.mp4', {
      avatarId: 'demo_explain',
    });
    await new Promise((r) => setTimeout(r, 10));
    client.stopSpokenClip({ restoreLive: true });

    // Late decode event arrives for the cancelled clip
    standby.readyState = 2;
    standby.emit('loadeddata');
    await new Promise((r) => setTimeout(r, 30));

    assert.equal(standby.paused, true);
    assert.equal(standby.muted, true);
    assert.equal(standby.style.opacity, '0');
    assert.equal(primary.muted, false);
    assert.equal(client.activeVideoEl, primary);
    assert.equal(fakePc.closed, false);
  } finally {
    env.restore();
  }
});

function createFakePeerConnectionClass() {
  const instances = [];
  class FakeRTCPeerConnection {
    constructor(cfg) {
      this.cfg = cfg;
      this.connectionState = 'new';
      this.iceConnectionState = 'new';
      this.iceGatheringState = 'complete';
      this.localDescription = null;
      this.remoteDescription = null;
      this.ontrack = null;
      this.closed = false;
      this._listeners = new Map();
      instances.push(this);
    }
    addTransceiver() {}
    async createOffer() {
      return { type: 'offer', sdp: 'v=0-fake-offer' };
    }
    async setLocalDescription(desc) {
      this.localDescription = desc;
    }
    async setRemoteDescription(desc) {
      this.remoteDescription = desc;
    }
    addEventListener(type, fn) {
      if (!this._listeners.has(type)) this._listeners.set(type, new Set());
      this._listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) {
      this._listeners.get(type)?.delete(fn);
    }
    emit(type, evt = {}) {
      for (const fn of Array.from(this._listeners.get(type) || [])) {
        fn(evt);
      }
    }
    listenerCount(type) {
      return this._listeners.get(type)?.size || 0;
    }
    close() {
      this.closed = true;
      this.connectionState = 'closed';
      this.iceConnectionState = 'closed';
    }
  }
  return { FakeRTCPeerConnection, instances };
}

test('WebRTC state listener: connected -> failed/closed notifies callback and safely reverts to mock idle', async () => {
  const env = installDoubleBufferGlobals();
  const prevRTC = globalThis.RTCPeerConnection;
  const { FakeRTCPeerConnection, instances } = createFakePeerConnectionClass();
  globalThis.RTCPeerConnection = FakeRTCPeerConnection;
  globalThis.fetch = async (url) => {
    if (String(url).endsWith('/offer')) {
      return { ok: true, status: 200, json: async () => ({ type: 'answer', sdp: 'v=0-answer' }) };
    }
    return { ok: false, status: 404 };
  };
  try {
    const { TalkAliveMediaClient } = await import('../web/webrtc-client.js');
    const primary = makeLayerDomVideo({ readyState: 4, hidden: false });
    primary.parentElement = {};
    const events = [];
    const client = new TalkAliveMediaClient({
      videoEl: primary,
      canvasEl: makeMockCanvas(),
      manifest: MANIFEST_REALISTIC,
      assetBaseUrl: '/assets/demo-avatar',
      onWebRTCStateChange: (ev) => events.push(ev),
    });

    await client.connectWebRTC('sess-drop-1');
    const pc1 = instances[0];
    assert.ok(pc1);
    assert.equal(client.mode, 'livetalking');
    assert.ok(pc1.listenerCount('connectionstatechange') >= 1, 'must attach connectionstatechange listener');
    assert.ok(pc1.listenerCount('iceconnectionstatechange') >= 1, 'must attach iceconnectionstatechange listener');

    // Simulate connected -> track arrives -> failed
    pc1.connectionState = 'connected';
    pc1.iceConnectionState = 'connected';
    pc1.emit('connectionstatechange');
    assert.equal(events.at(-1)?.state, 'connected');
    assert.equal(events.at(-1)?.unexpected, false);

    primary.srcObject = { id: 'live-stream-1' };
    pc1.connectionState = 'failed';
    pc1.emit('connectionstatechange');

    // Must revert cleanly to mock idle without frozen video frame
    assert.equal(client.mode, 'mock');
    assert.equal(client.pc, null);
    assert.equal(pc1.closed, true);
    assert.equal(primary.srcObject, null);
    assert.equal(client.currentAvatarId, 'demo_idle');
    assert.equal(events.at(-1)?.state, 'failed');
    assert.equal(events.at(-1)?.unexpected, true);

    // Duplicate iceconnectionstatechange 'closed' on the same dropped pc must NOT fire a second drop
    const countAfterFail = events.length;
    pc1.iceConnectionState = 'closed';
    pc1.emit('iceconnectionstatechange');
    assert.equal(events.length, countAfterFail, 'Duplicate drop events on closed pc must be ignored');

    // Second connection transitioning connected -> closed via iceconnectionstatechange
    await client.connectWebRTC('sess-drop-2');
    const pc2 = instances[1];
    pc2.iceConnectionState = 'closed';
    pc2.emit('iceconnectionstatechange');
    assert.equal(client.mode, 'mock');
    assert.equal(events.at(-1)?.state, 'closed');
    assert.equal(events.at(-1)?.unexpected, true);
  } finally {
    globalThis.RTCPeerConnection = prevRTC;
    env.restore();
  }
});

test('WebRTC state listener: disconnected grace period recovers within window and drops if unrecovered', async () => {
  const env = installDoubleBufferGlobals();
  const prevRTC = globalThis.RTCPeerConnection;
  const { FakeRTCPeerConnection, instances } = createFakePeerConnectionClass();
  globalThis.RTCPeerConnection = FakeRTCPeerConnection;
  globalThis.fetch = async (url) => {
    if (String(url).endsWith('/offer')) {
      return { ok: true, status: 200, json: async () => ({ type: 'answer', sdp: 'v=0-answer' }) };
    }
    return { ok: false, status: 404 };
  };
  try {
    const { TalkAliveMediaClient } = await import('../web/webrtc-client.js');
    const primary = makeLayerDomVideo({ readyState: 4, hidden: false });
    primary.parentElement = {};
    const events = [];
    const client = new TalkAliveMediaClient({
      videoEl: primary,
      canvasEl: makeMockCanvas(),
      manifest: MANIFEST_REALISTIC,
      assetBaseUrl: '/assets/demo-avatar',
      disconnectedGraceMs: 40,
      onWebRTCStateChange: (ev) => events.push(ev),
    });

    await client.connectWebRTC('sess-grace-1');
    const pc1 = instances[0];
    pc1.connectionState = 'connected';
    pc1.emit('connectionstatechange');

    // Transient disconnect that recovers within grace period -> must stay livetalking
    pc1.connectionState = 'disconnected';
    pc1.emit('connectionstatechange');
    assert.equal(client.mode, 'livetalking');
    assert.equal(events.at(-1)?.reason, 'grace_wait');

    await new Promise((r) => setTimeout(r, 15));
    pc1.connectionState = 'connected';
    pc1.emit('connectionstatechange');
    await new Promise((r) => setTimeout(r, 45));
    assert.equal(client.mode, 'livetalking', 'Recovered connection must NOT be dropped after grace window');
    assert.equal(events.some((e) => e.unexpected === true), false);

    // Unrecovered disconnect -> drops after graceMs
    pc1.connectionState = 'disconnected';
    pc1.emit('connectionstatechange');
    await new Promise((r) => setTimeout(r, 60));
    assert.equal(client.mode, 'mock');
    assert.equal(events.at(-1)?.state, 'disconnected_timeout');
    assert.equal(events.at(-1)?.unexpected, true);
  } finally {
    globalThis.RTCPeerConnection = prevRTC;
    env.restore();
  }
});

test('WebRTC state listener: manual disconnectWebRTC does not emit unexpected drop and stale old pc events are ignored', async () => {
  const env = installDoubleBufferGlobals();
  const prevRTC = globalThis.RTCPeerConnection;
  const { FakeRTCPeerConnection, instances } = createFakePeerConnectionClass();
  globalThis.RTCPeerConnection = FakeRTCPeerConnection;
  globalThis.fetch = async (url) => {
    if (String(url).endsWith('/offer')) {
      return { ok: true, status: 200, json: async () => ({ type: 'answer', sdp: 'v=0-answer' }) };
    }
    return { ok: false, status: 404 };
  };
  try {
    const { TalkAliveMediaClient } = await import('../web/webrtc-client.js');
    const primary = makeLayerDomVideo({ readyState: 4, hidden: false });
    primary.parentElement = {};
    const events = [];
    const client = new TalkAliveMediaClient({
      videoEl: primary,
      canvasEl: makeMockCanvas(),
      manifest: MANIFEST_REALISTIC,
      assetBaseUrl: '/assets/demo-avatar',
      onWebRTCStateChange: (ev) => events.push(ev),
    });

    await client.connectWebRTC('sess-stale-1');
    const pc1 = instances[0];
    const savedOnTrack1 = pc1.ontrack;
    assert.ok(pc1.listenerCount('connectionstatechange') >= 1, 'pc1 must attach state listener before disconnect');
    // Manually disconnect -> listeners removed, non-unexpected callback emitted
    client.disconnectWebRTC({ reason: 'manual' });
    assert.equal(client.mode, 'mock');
    assert.equal(pc1.listenerCount('connectionstatechange'), 0, 'disconnectWebRTC must remove state listeners');
    assert.equal(pc1.listenerCount('iceconnectionstatechange'), 0, 'disconnectWebRTC must remove ice listeners');
    assert.equal(events.at(-1)?.reason, 'manual');
    assert.equal(events.at(-1)?.unexpected, false);
    assert.equal(events.some((e) => e.unexpected === true), false, 'manual disconnect must never emit unexpected drop');

    // Reconnect with pc2; force stale late events on pc1 (even if browser held listener ref)
    await client.connectWebRTC('sess-stale-2');
    const pc2 = instances[1];
    const liveStream2 = { id: 'live-stream-2' };
    pc2.ontrack?.({ streams: [liveStream2] });
    pc2.connectionState = 'connected';
    pc2.emit('connectionstatechange');
    const beforeLen = events.length;

    // Even if a stale callback or retained ontrack fires on pc1, it must not touch pc2 or srcObject
    pc1.connectionState = 'failed';
    pc1.emit('connectionstatechange');
    savedOnTrack1?.({ streams: [{ id: 'stale-stream' }] });

    assert.equal(client.pc, pc2, 'New pc2 must remain active');
    assert.equal(client.mode, 'livetalking');
    assert.equal(primary.srcObject, liveStream2, 'Stale pc1 ontrack must not overwrite liveStream2');
    assert.equal(events.length, beforeLen, 'Stale pc1 events must be completely ignored');
    client.disconnectWebRTC({ reason: 'cleanup', silent: true });
  } finally {
    globalThis.RTCPeerConnection = prevRTC;
    env.restore();
  }
});

test('StageKeepaliveController: exponential backoff retries (2 max) -> disconnected -> manual retry, and manual disconnect never retries', async () => {
  const {
    StageKeepaliveController,
    WEBRTC_RECONNECT_DELAYS_MS,
    BACKGROUND_PAUSE_DELAY_MS,
    WS_PING_INTERVAL_MS,
  } = await import('../web/stage-keepalive.js');

  // Verify default production timing constants match spec
  assert.deepEqual(WEBRTC_RECONNECT_DELAYS_MS, [1500, 4000]);
  assert.equal(BACKGROUND_PAUSE_DELAY_MS, 12000);
  assert.equal(WS_PING_INTERVAL_MS, 25000);

  let live = true;
  let gpuMode = true;
  let connectCalls = 0;
  let shouldSucceed = false;
  const states = [];
  const keepalive = new StageKeepaliveController({
    isGpuMode: () => gpuMode,
    isDocumentHidden: () => false,
    isMediaLive: () => live,
    connectWebRTC: async () => {
      connectCalls += 1;
      if (!shouldSucceed) throw new Error('worker down');
      live = true;
      return true;
    },
    disconnectWebRTC: () => { live = false; },
    onLinkStateChange: (state, meta) => states.push({ state, meta }),
    reconnectDelaysMs: [20, 35],
    backgroundPauseDelayMs: 40,
    wsPingIntervalMs: 30,
  });

  keepalive.setInitialMode(true);
  assert.equal(keepalive.getLinkState(), 'live');

  // Unexpected drop -> schedules 2 backoff retries (20ms, 35ms), then enters disconnected
  live = false;
  keepalive.handleWebRTCStateEvent({ state: 'failed', reason: 'stream_lost', unexpected: true });
  assert.equal(keepalive.getLinkState(), 'reconnecting');

  await new Promise((r) => setTimeout(r, 110));
  assert.equal(connectCalls, 2, 'Must attempt exactly 2 bounded exponential backoff retries');
  assert.equal(keepalive.getLinkState(), 'disconnected', 'Must enter disconnected after 2 failed retries');

  // Manual one-click reconnect succeeds
  shouldSucceed = true;
  const ok = await keepalive.connectLive({ reason: 'manual', resetAttempts: true });
  assert.equal(ok, true);
  assert.equal(keepalive.getLinkState(), 'live');

  // Edge case: SDP /offer resolves (live=true) during auto_retry, then ICE fails before 'connected' -> still bounded at 2 retries
  let iceFailConnects = 0;
  const keepaliveIceLoop = new StageKeepaliveController({
    isGpuMode: () => true,
    isDocumentHidden: () => false,
    isMediaLive: () => true,
    connectWebRTC: async () => {
      iceFailConnects += 1;
      setTimeout(() => {
        keepaliveIceLoop.handleWebRTCStateEvent({ state: 'failed', reason: 'stream_lost', unexpected: true });
      }, 5);
      return true;
    },
    reconnectDelaysMs: [15, 25],
  });
  keepaliveIceLoop.setInitialMode(true);
  keepaliveIceLoop.handleWebRTCStateEvent({ state: 'failed', reason: 'stream_lost', unexpected: true });
  await new Promise((r) => setTimeout(r, 120));
  assert.equal(iceFailConnects, 2, 'Repeated SDP-ok/ICE-failed drops must stay bounded at 2 auto retries');
  assert.equal(keepaliveIceLoop.getLinkState(), 'disconnected');
  keepaliveIceLoop.dispose();

  // Manual disconnect / switch to mock must clear timers and NEVER trigger reconnect
  const callsBeforeManual = connectCalls;
  gpuMode = false;
  keepalive.manualDisconnect({ reason: 'switch_mock', switchToMock: true });
  assert.equal(keepalive.getLinkState(), 'mock');
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(connectCalls, callsBeforeManual, 'Manual disconnect/mock switch must never auto-reconnect');

  keepalive.dispose();
});

test('StageKeepaliveController: visibilitychange pauses GPU after 12s, cancels on quick return, stops showcase, and auto-reconnects without duplicates', async () => {
  const { StageKeepaliveController } = await import('../web/stage-keepalive.js');

  let hidden = false;
  let live = true;
  let showcaseStops = 0;
  const disconnectReasons = [];
  let connectCount = 0;
  let resolveSlowConnect = null;

  const keepalive = new StageKeepaliveController({
    isGpuMode: () => true,
    isDocumentHidden: () => hidden,
    isMediaLive: () => live,
    connectWebRTC: () => {
      connectCount += 1;
      return new Promise((resolve) => {
        resolveSlowConnect = () => {
          live = true;
          resolve(true);
        };
      });
    },
    disconnectWebRTC: (opts) => {
      disconnectReasons.push(opts?.reason || '');
      live = false;
    },
    stopShowcaseOnBackground: () => { showcaseStops += 1; },
    onLinkStateChange: () => {},
    reconnectDelaysMs: [20, 40],
    backgroundPauseDelayMs: 45,
    wsPingIntervalMs: 50,
  });

  keepalive.setInitialMode(true);

  // 1) Quick tab switch (< 12s / 45ms): stops showcase audio immediately, does NOT release WebRTC
  hidden = true;
  keepalive.handleVisibilityChange();
  assert.equal(showcaseStops, 1, 'Switching to background must stop any lingering showcase clip audio');
  await new Promise((r) => setTimeout(r, 15));
  hidden = false;
  keepalive.handleVisibilityChange();
  await new Promise((r) => setTimeout(r, 50));
  assert.equal(disconnectReasons.length, 0, 'Quick return before background delay must cancel GPU release');
  assert.equal(live, true);
  assert.equal(keepalive.getLinkState(), 'live');

  // 2) Sustained background (> delay): actively disconnects GPU with reason=background_paused
  hidden = true;
  keepalive.handleVisibilityChange();
  await new Promise((r) => setTimeout(r, 65));
  assert.deepEqual(disconnectReasons, ['background_paused']);
  assert.equal(live, false);
  assert.equal(keepalive.getLinkState(), 'paused_background');

  // 3) Return to foreground twice rapidly: auto-reconnects once (deduplicated, zero concurrent offers)
  hidden = false;
  keepalive.handleVisibilityChange();
  keepalive.handleVisibilityChange();
  assert.equal(connectCount, 1, 'Foreground resume must deduplicate concurrent connectWebRTC calls');
  resolveSlowConnect();
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(live, true);
  assert.equal(keepalive.getLinkState(), 'live');

  keepalive.dispose();
});

test('StageKeepaliveController: WS heartbeat pings only while visible, clears on close/dispose, and bounds reconnect timer', async () => {
  const { StageKeepaliveController } = await import('../web/stage-keepalive.js');

  let hidden = false;
  const pings = [];
  let wsReconnects = 0;

  const keepalive = new StageKeepaliveController({
    isGpuMode: () => false,
    isDocumentHidden: () => hidden,
    isMediaLive: () => false,
    sendWsPing: (ts) => {
      pings.push(ts);
      return true;
    },
    reconnectWs: () => { wsReconnects += 1; },
    isWsOpenOrConnecting: () => false,
    wsPingIntervalMs: 25,
    wsMaxReconnectAttempts: 2,
    wsReconnectBaseDelayMs: 20,
  });

  // Visible WS open -> emits periodic pings
  keepalive.onWsOpen();
  await new Promise((r) => setTimeout(r, 65));
  assert.ok(pings.length >= 2, `Expected >=2 pings while visible, got ${pings.length}`);

  // Hidden tab -> pauses ping transmission
  hidden = true;
  const countWhenHidden = pings.length;
  await new Promise((r) => setTimeout(r, 65));
  assert.equal(pings.length, countWhenHidden, 'WS ping must NOT send while document is hidden');

  // WS close -> stops ping timer and schedules single bounded reconnect timer
  hidden = false;
  keepalive.onWsClose();
  keepalive.scheduleWsReconnect(); // duplicate call must reuse existing timer
  const countAfterClose = pings.length;
  await new Promise((r) => setTimeout(r, 35));
  assert.equal(pings.length, countAfterClose, 'WS ping timer must stay cleared after onWsClose');
  assert.equal(wsReconnects, 1, 'Duplicate scheduleWsReconnect must not create multiple timers');

  // Trigger 2nd failure (attempt 2/2), then 3rd failure must be bounded (no 3rd reconnect)
  keepalive.onWsClose();
  await new Promise((r) => setTimeout(r, 55));
  assert.equal(wsReconnects, 2);
  keepalive.onWsClose();
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(wsReconnects, 2, 'WS reconnect must stop after wsMaxReconnectAttempts');

  // dispose() cleans up active ping timer too
  keepalive.onWsOpen();
  keepalive.dispose();
  const countAfterDispose = pings.length;
  await new Promise((r) => setTimeout(r, 55));
  assert.equal(pings.length, countAfterDispose, 'dispose() must clear WS heartbeat timer');
});

test('StageKeepaliveController: GPU visibility resume sequences connectLive before reconnectWs (no stale session race)', async () => {
  const { StageKeepaliveController } = await import('../web/stage-keepalive.js');
  const order = [];
  let hidden = true;
  let live = false;
  let wsOpen = false;
  let finishConnect = null;

  const keepalive = new StageKeepaliveController({
    isGpuMode: () => true,
    isDocumentHidden: () => hidden,
    isMediaLive: () => live,
    connectWebRTC: () => {
      order.push('connectLive:start');
      return new Promise((resolve) => {
        finishConnect = () => {
          live = true;
          order.push('connectLive:done');
          resolve(true);
        };
      });
    },
    disconnectWebRTC: () => { live = false; },
    reconnectWs: () => {
      order.push('reconnectWs');
      wsOpen = true;
    },
    isWsOpenOrConnecting: () => wsOpen,
    backgroundPauseDelayMs: 10,
  });

  keepalive.setInitialMode(false);
  hidden = false;
  keepalive.handleVisibilityChange();
  assert.deepEqual(order, ['connectLive:start'], 'reconnectWs must wait for connectLive to settle first');
  finishConnect();
  await new Promise((r) => setTimeout(r, 15));
  assert.deepEqual(order, ['connectLive:start', 'connectLive:done', 'reconnectWs']);
  keepalive.dispose();
});
