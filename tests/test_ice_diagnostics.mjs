import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..');

async function loadDiagnosticsModule() {
  return await import(pathToFileURL(path.join(REPO_ROOT, 'web/ice-diagnostics.js')).href);
}

test('ice-diagnostics exports expected constants and detects TURN configuration', async () => {
  const mod = await loadDiagnosticsModule();
  assert.equal(mod.ICE_DIAGNOSTIC_TIMEOUT_MS, 3000);
  assert.equal(mod.WEAK_NET_POLL_INTERVAL_MS, 2000);
  assert.equal(mod.WEAK_NET_CONSECUTIVE_SAMPLES, 3);
  assert.equal(mod.WEAK_NET_MIN_FPS, 12);
  assert.equal(mod.WEAK_NET_MAX_PACKET_LOSS_PCT, 8);

  assert.equal(mod.hasTurnConfigured([]), false);
  assert.equal(mod.hasTurnConfigured([{ urls: ['stun:stun.miwifi.com:3478'] }]), false);
  assert.equal(mod.hasTurnConfigured([{ urls: 'turn:relay.example.com:3478?transport=udp' }]), true);
  assert.equal(mod.hasTurnConfigured([{ urls: ['stun:a', 'turns:relay.example.com:443?transport=tcp'] }]), true);
});

test('classifyBlackscreenCause distinguishes all 4 root causes accurately', async () => {
  const mod = await loadDiagnosticsModule();

  // 1. WORKER_UNREACHABLE: offer failed or no remote description
  const d1 = mod.classifyBlackscreenCause({
    stats: mod.extractWebRTCStatsSummary([]),
    iceServers: [{ urls: ['stun:stun.miwifi.com:3478'] }],
    pcState: { hasRemoteDescription: false, connectionState: 'new', iceConnectionState: 'new' },
    videoState: { videoWidth: 0, videoHeight: 0, paused: true },
    offerError: new Error('WebRTC /offer failed (502)'),
  });
  assert.equal(d1.code, 'WORKER_UNREACHABLE');
  assert.ok(d1.titleZh && d1.titleEn);

  // 2. NAT_NEEDS_TURN: remote SDP ok, no succeeded pair, no TURN configured
  const natStats = mod.extractWebRTCStatsSummary([
    { type: 'local-candidate', candidateType: 'srflx' },
    { type: 'remote-candidate', candidateType: 'host' },
    { type: 'candidate-pair', state: 'in-progress', nominated: false },
    { type: 'inbound-rtp', kind: 'video', framesDecoded: 0, bytesReceived: 0, packetsReceived: 0, packetsLost: 0 },
  ]);
  const d2 = mod.classifyBlackscreenCause({
    stats: natStats,
    iceServers: [{ urls: ['stun:stun.miwifi.com:3478'] }],
    pcState: { hasRemoteDescription: true, connectionState: 'connecting', iceConnectionState: 'checking' },
    videoState: { videoWidth: 0, videoHeight: 0, paused: false },
  });
  assert.equal(d2.code, 'NAT_NEEDS_TURN');
  assert.equal(d2.canResumePlayback, false);

  // 3. TURN_BLOCKED_OR_AUTH_FAIL: remote SDP ok, no succeeded pair, TURN IS configured
  const d3 = mod.classifyBlackscreenCause({
    stats: natStats,
    iceServers: [
      { urls: ['stun:stun.miwifi.com:3478'] },
      { urls: ['turns:turn.example.com:443?transport=tcp'], username: 'u', credential: 'p' },
    ],
    pcState: { hasRemoteDescription: true, connectionState: 'failed', iceConnectionState: 'failed' },
    videoState: { videoWidth: 0, videoHeight: 0, paused: false },
  });
  assert.equal(d3.code, 'TURN_BLOCKED_OR_AUTH_FAIL');

  // 4. AUTOPLAY_OR_DECODE_STALL: ICE succeeded / bytes flowing, yet videoWidth === 0 or framesDecoded === 0
  const stallStats = mod.extractWebRTCStatsSummary(
    new Map([
      ['pair-1', { type: 'candidate-pair', state: 'succeeded', nominated: true }],
      ['in-vid', { type: 'inbound-rtp', kind: 'video', framesDecoded: 0, bytesReceived: 48000, packetsReceived: 45, packetsLost: 0 }],
    ]),
  );
  const d4 = mod.classifyBlackscreenCause({
    stats: stallStats,
    iceServers: [{ urls: ['stun:stun.miwifi.com:3478'] }],
    pcState: { hasRemoteDescription: true, connectionState: 'connected', iceConnectionState: 'connected' },
    videoState: { videoWidth: 0, videoHeight: 0, paused: true, autoplayBlocked: true },
  });
  assert.equal(d4.code, 'AUTOPLAY_OR_DECODE_STALL');
  assert.equal(d4.canResumePlayback, true);
});

test('WeakNetworkMonitor triggers after 3 consecutive degraded polls (6s) and clears on recovery', async () => {
  const { WeakNetworkMonitor } = await loadDiagnosticsModule();
  const mon = new WeakNetworkMonitor();

  // Baseline healthy sample
  let r = mon.pushStats(
    [{ type: 'inbound-rtp', kind: 'video', framesDecoded: 50, framesPerSecond: 25, packetsReceived: 100, packetsLost: 0 }],
    0,
  );
  assert.equal(r.active, false);
  assert.equal(r.consecutiveBadSamples, 0);

  // Low FPS (< 12) for 2 polls -> still inactive
  r = mon.pushStats(
    [{ type: 'inbound-rtp', kind: 'video', framesDecoded: 68, framesPerSecond: 9, packetsReceived: 200, packetsLost: 0 }],
    2000,
  );
  assert.equal(r.active, false);
  assert.equal(r.consecutiveBadSamples, 1);

  r = mon.pushStats(
    [{ type: 'inbound-rtp', kind: 'video', framesDecoded: 86, framesPerSecond: 9, packetsReceived: 300, packetsLost: 0 }],
    4000,
  );
  assert.equal(r.active, false);
  assert.equal(r.consecutiveBadSamples, 2);

  // 3rd consecutive poll (6s) -> weak network banner activates!
  r = mon.pushStats(
    [{ type: 'inbound-rtp', kind: 'video', framesDecoded: 102, framesPerSecond: 8, packetsReceived: 400, packetsLost: 0 }],
    6000,
  );
  assert.equal(r.active, true);
  assert.equal(r.consecutiveBadSamples, 3);
  assert.equal(r.fps, 8);

  // Healthy sample clears banner immediately
  r = mon.pushStats(
    [{ type: 'inbound-rtp', kind: 'video', framesDecoded: 152, framesPerSecond: 25, packetsReceived: 500, packetsLost: 0 }],
    8000,
  );
  assert.equal(r.active, false);
  assert.equal(r.consecutiveBadSamples, 0);

  // High packet loss (> 8%) for 3 consecutive polls triggers even with 25 fps
  mon.pushStats(
    [{ type: 'inbound-rtp', kind: 'video', framesDecoded: 202, framesPerSecond: 25, packetsReceived: 590, packetsLost: 10 }],
    10000,
  );
  mon.pushStats(
    [{ type: 'inbound-rtp', kind: 'video', framesDecoded: 252, framesPerSecond: 25, packetsReceived: 680, packetsLost: 22 }],
    12000,
  );
  r = mon.pushStats(
    [{ type: 'inbound-rtp', kind: 'video', framesDecoded: 302, framesPerSecond: 25, packetsReceived: 770, packetsLost: 35 }],
    14000,
  );
  assert.equal(r.active, true);
  assert.ok(r.lossPct > 8);
});

test('WebRTCDiagnosticsController runs 3s blackscreen watch and 2s weak-net polling cleanly', async () => {
  const { WebRTCDiagnosticsController } = await loadDiagnosticsModule();
  const diags = [];
  const weakEvents = [];
  let frameReady = false;
  let pollStep = 0;

  const fakePc = {
    connectionState: 'connected',
    iceConnectionState: 'connected',
    async getStats() {
      if (!frameReady) {
        return new Map([
          ['pair', { type: 'candidate-pair', state: 'succeeded', nominated: true }],
          ['vid', { type: 'inbound-rtp', kind: 'video', framesDecoded: 0, bytesReceived: 12000, packetsReceived: 20, packetsLost: 0 }],
        ]);
      }
      pollStep += 1;
      return new Map([
        ['pair', { type: 'candidate-pair', state: 'succeeded', nominated: true }],
        [
          'vid',
          {
            type: 'inbound-rtp',
            kind: 'video',
            framesDecoded: 20 * pollStep,
            framesPerSecond: 8,
            packetsReceived: 100 * pollStep,
            packetsLost: 0,
          },
        ],
      ]);
    },
  };
  const fakeVideo = { videoWidth: 0, videoHeight: 0, paused: true };

  const ctrl = new WebRTCDiagnosticsController({
    connectTimeoutMs: 30,
    pollIntervalMs: 20,
    onBlackscreenDiagnostic: (d) => diags.push(d),
    onWeakNetworkChange: (w) => weakEvents.push(w),
  });

  // 1. No frames after timeout -> emits AUTOPLAY_OR_DECODE_STALL
  ctrl.startConnectWatch({
    pc: fakePc,
    videoEl: fakeVideo,
    iceServers: [{ urls: ['stun:stun.miwifi.com:3478'] }],
    hasRemoteDescription: () => true,
    isAutoplayBlocked: () => true,
  });
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(diags.length, 1);
  assert.equal(diags[0].code, 'AUTOPLAY_OR_DECODE_STALL');
  ctrl.stop();

  // 2. Frames flowing -> no blackscreen diag, weak-net poller fires after 3 low-FPS polls
  frameReady = true;
  fakeVideo.videoWidth = 1080;
  fakeVideo.videoHeight = 1920;
  fakeVideo.paused = false;
  diags.length = 0;
  weakEvents.length = 0;

  ctrl.startConnectWatch({
    pc: fakePc,
    videoEl: fakeVideo,
    iceServers: [{ urls: ['stun:stun.miwifi.com:3478'] }],
    hasRemoteDescription: () => true,
    isAutoplayBlocked: () => false,
  });
  await new Promise((r) => setTimeout(r, 150));
  assert.equal(diags.length, 0);
  assert.ok(weakEvents.some((e) => e.active === true), `expected weak network active event, got ${JSON.stringify(weakEvents)}`);
  ctrl.stop();
});

test('TalkAliveMediaClient integrates 3s blackscreen diagnostics, resumePlayback, and weak-net callback', async () => {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const prevRaf = globalThis.requestAnimationFrame;
  const prevAudio = globalThis.Audio;
  const prevFetch = globalThis.fetch;
  const prevRTC = globalThis.RTCPeerConnection;

  const listeners = new Map();
  let playCalls = 0;
  const videoEl = {
    className: '',
    classList: {
      _s: new Set(),
      add(c) { this._s.add(c); },
      remove(c) { this._s.delete(c); },
      contains(c) { return this._s.has(c); },
    },
    style: {},
    dataset: {},
    parentElement: null,
    videoWidth: 0,
    videoHeight: 0,
    paused: true,
    muted: false,
    play() {
      playCalls += 1;
      this.paused = false;
      return Promise.resolve();
    },
    pause() { this.paused = true; },
    addEventListener(k, fn) { listeners.set(k, fn); },
    removeEventListener(k) { listeners.delete(k); },
  };
  const canvasEl = {
    width: 540,
    height: 960,
    classList: { add() {}, remove() {}, contains() { return true; } },
    getContext: () => ({
      createLinearGradient: () => ({ addColorStop() {} }),
      createRadialGradient: () => ({ addColorStop() {} }),
      fillRect() {},
      beginPath() {},
      rect() {},
      fill() {},
      fillText() {},
    }),
  };

  globalThis.document = { createElement: () => ({}) };
  globalThis.window = { location: { search: '' }, getComputedStyle: () => ({ objectFit: 'cover' }) };
  globalThis.requestAnimationFrame = () => 1;
  globalThis.Audio = class { pause() {} play() { return Promise.resolve(); } };

  class FakeRTCPeerConnection {
    constructor() {
      this.iceGatheringState = 'complete';
      this.connectionState = 'connecting';
      this.iceConnectionState = 'checking';
      this.localDescription = { type: 'offer', sdp: 'v=0' };
      this._listeners = new Map();
    }
    addEventListener(ev, fn) { this._listeners.set(ev, fn); }
    removeEventListener(ev) { this._listeners.delete(ev); }
    addTransceiver() {}
    async createOffer() { return { type: 'offer', sdp: 'v=0' }; }
    async setLocalDescription(d) { this.localDescription = d; }
    async setRemoteDescription() {}
    async getStats() {
      return new Map([
        ['lc', { type: 'local-candidate', candidateType: 'host' }],
        ['rc', { type: 'remote-candidate', candidateType: 'host' }],
        ['pair', { type: 'candidate-pair', state: 'in-progress', nominated: false }],
        ['vid', { type: 'inbound-rtp', kind: 'video', framesDecoded: 0, bytesReceived: 0, packetsReceived: 0, packetsLost: 0 }],
      ]);
    }
    close() {
      this.connectionState = 'closed';
      this.iceConnectionState = 'closed';
    }
  }
  globalThis.RTCPeerConnection = FakeRTCPeerConnection;

  try {
    const { TalkAliveMediaClient } = await import(
      pathToFileURL(path.join(REPO_ROOT, 'web/webrtc-client.js')).href
    );
    const diags = [];

    // 1. /offer failure emits WORKER_UNREACHABLE
    globalThis.fetch = async () => ({ ok: false, status: 502 });
    const client = new TalkAliveMediaClient({
      videoEl,
      canvasEl,
      iceServers: [{ urls: ['stun:stun.miwifi.com:3478'] }],
      onIceDiagnostic: (d) => diags.push(d),
      diagnosticsConfig: { connectTimeoutMs: 30, pollIntervalMs: 20 },
    });
    await assert.rejects(() => client.connectWebRTC('sess-1'));
    assert.equal(diags.at(-1)?.code, 'WORKER_UNREACHABLE');

    // 2. /offer succeeds but no frames after timeout -> NAT_NEEDS_TURN
    diags.length = 0;
    globalThis.fetch = async () => ({
      ok: true,
      status: 200,
      async json() { return { type: 'answer', sdp: 'v=0\r\na=candidate:1 1 udp 1 1.2.3.4 9000 typ host\r\n' }; },
    });
    await client.connectWebRTC('sess-2');
    await new Promise((r) => setTimeout(r, 60));
    assert.equal(diags.at(-1)?.code, 'NAT_NEEDS_TURN');

    // 3. resumePlayback invokes videoEl.play()
    playCalls = 0;
    const resumed = await client.resumePlayback();
    assert.equal(resumed, true);
    assert.equal(playCalls, 1);

    client.disconnectWebRTC({ silent: true });
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
    globalThis.requestAnimationFrame = prevRaf;
    globalThis.Audio = prevAudio;
    globalThis.fetch = prevFetch;
    globalThis.RTCPeerConnection = prevRTC;
  }
});

test('stage UI hooks exist in index.html, test-page.css, and stage-app.js without bloating stage-app.js', () => {
  const html = fs.readFileSync(path.join(REPO_ROOT, 'web/index.html'), 'utf8');
  const css = fs.readFileSync(path.join(REPO_ROOT, 'web/test-page.css'), 'utf8');
  const stageJs = fs.readFileSync(path.join(REPO_ROOT, 'web/stage-app.js'), 'utf8');

  for (const id of [
    'stageWeakNetBanner',
    'stageIceDiagCard',
    'stageIceResumeBtn',
    'stageIceFallbackBtn',
  ]) {
    assert.ok(html.includes(`id="${id}"`), `web/index.html missing #${id}`);
  }
  assert.ok(css.includes('.stage-weaknet-banner'), 'web/test-page.css missing .stage-weaknet-banner');
  assert.ok(css.includes('.stage-ice-diag'), 'web/test-page.css missing .stage-ice-diag');
  assert.ok(stageJs.includes('onIceDiagnostic') && stageJs.includes('onWeakNetwork'), 'stage-app.js must wire ICE diagnostic callbacks');
});
