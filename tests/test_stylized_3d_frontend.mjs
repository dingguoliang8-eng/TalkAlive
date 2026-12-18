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
