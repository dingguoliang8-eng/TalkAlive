/**
 * Deterministic Node boundary tests for web/emotion-controller.js and web/chroma-key.js.
 *
 * Works both standalone (TALKALIVE_REPO_ROOT=/path/to/repo node --test ...)
 * and after merging directly into TalkAlive/tests/ (node --test tests/test_qa_frontend_boundaries.mjs).
 */

import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = process.env.TALKALIVE_REPO_ROOT
  ? path.resolve(process.env.TALKALIVE_REPO_ROOT)
  : path.resolve(__dirname, '..');

const { EmotionController, EmotionTextFilter } = await import(
  pathToFileURL(path.join(REPO_ROOT, 'web/emotion-controller.js')).href
);
const { ChromaKeyCompositor, computeFitUvTransform, hexToRgbNorm, rgbToHex } = await import(
  pathToFileURL(path.join(REPO_ROOT, 'web/chroma-key.js')).href
);

const profileJson = JSON.parse(
  fs.readFileSync(path.join(REPO_ROOT, 'config/emotions.default.json'), 'utf8'),
);
const profile = profileJson.profiles[profileJson.default_profile];

function makeControllerHarness({ random = () => 0.1, setAvatarImpl = null } = {}) {
  let clock = 0;
  const scheduled = new Map();
  let nextTimerId = 1;
  const calls = [];
  const warnings = [];

  const ctrl = new EmotionController(profile, {
    setAvatar: async (avatarId, opts) => {
      calls.push({ avatarId, immediate: opts.immediate, seq: opts.seq, at: clock });
      if (setAvatarImpl) return await setAvatarImpl(avatarId, opts);
    },
    now: () => clock,
    schedule: (fn, ms) => {
      const id = nextTimerId++;
      scheduled.set(id, { fn, runAt: clock + ms });
      return id;
    },
    unschedule: (id) => {
      scheduled.delete(id);
    },
    warn: (err) => warnings.push(err),
    random,
  });

  async function advance(ms) {
    const target = clock + ms;
    while (true) {
      let nextId = null;
      let nextEntry = null;
      for (const [id, entry] of scheduled.entries()) {
        if (entry.runAt <= target && (!nextEntry || entry.runAt < nextEntry.runAt)) {
          nextId = id;
          nextEntry = entry;
        }
      }
      if (!nextEntry) break;
      clock = Math.max(clock, nextEntry.runAt);
      scheduled.delete(nextId);
      nextEntry.fn();
      await Promise.resolve();
      await Promise.resolve();
    }
    clock = target;
  }

  return { ctrl, calls, warnings, scheduled, advance, getClock: () => clock };
}

function makeMockWebGLCanvas() {
  const listeners = new Map();
  const glCalls = { texImage2D: 0, drawArrays: 0, uniforms: {} };
  const gl = {
    VERTEX_SHADER: 0x8b31,
    FRAGMENT_SHADER: 0x8b30,
    COMPILE_STATUS: 0x8b81,
    LINK_STATUS: 0x8b82,
    TEXTURE_2D: 0x0de1,
    TEXTURE_WRAP_S: 0x2802,
    TEXTURE_WRAP_T: 0x2803,
    TEXTURE_MIN_FILTER: 0x2801,
    TEXTURE_MAG_FILTER: 0x2800,
    CLAMP_TO_EDGE: 0x812f,
    LINEAR: 0x2601,
    ARRAY_BUFFER: 0x8892,
    STATIC_DRAW: 0x88e4,
    FLOAT: 0x1406,
    COLOR_BUFFER_BIT: 0x4000,
    TEXTURE0: 0x84c0,
    TEXTURE1: 0x84c1,
    RGBA: 0x1908,
    UNSIGNED_BYTE: 0x1401,
    TRIANGLE_STRIP: 0x0005,
    createShader: () => ({}),
    shaderSource: () => {},
    compileShader: () => {},
    getShaderParameter: () => true,
    deleteShader: () => {},
    createProgram: () => ({}),
    attachShader: () => {},
    linkProgram: () => {},
    getProgramParameter: () => true,
    deleteProgram: () => {},
    createVertexArray: () => ({}),
    bindVertexArray: () => {},
    deleteVertexArray: () => {},
    createBuffer: () => ({}),
    bindBuffer: () => {},
    bufferData: () => {},
    getAttribLocation: () => 0,
    enableVertexAttribArray: () => {},
    vertexAttribPointer: () => {},
    createTexture: () => ({}),
    bindTexture: () => {},
    texParameteri: () => {},
    deleteTexture: () => {},
    getUniformLocation: (_prog, name) => name,
    viewport: () => {},
    clearColor: () => {},
    clear: () => {},
    useProgram: () => {},
    activeTexture: () => {},
    texImage2D: () => {
      glCalls.texImage2D += 1;
    },
    uniform1i: (loc, v) => {
      glCalls.uniforms[loc] = v;
    },
    uniform1f: (loc, v) => {
      glCalls.uniforms[loc] = v;
    },
    uniform2f: (loc, x, y) => {
      glCalls.uniforms[loc] = [x, y];
    },
    uniform3f: (loc, r, g, b) => {
      glCalls.uniforms[loc] = [r, g, b];
    },
    drawArrays: () => {
      glCalls.drawArrays += 1;
    },
  };

  const canvasEl = {
    width: 640,
    height: 360,
    getContext: (kind) => (kind === 'webgl2' ? gl : null),
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 640, height: 360 }),
    addEventListener: (ev, fn) => listeners.set(ev, fn),
    removeEventListener: (ev) => listeners.delete(ev),
    dispatch: (ev, payload) => listeners.get(ev)?.(payload),
  };

  return { canvasEl, gl, glCalls };
}

// ── EmotionTextFilter streaming boundary tests ───────────────────────

test('EmotionTextFilter handles 1-char-at-a-time streaming across [emo:*], (emo:*), mixed case & normal brackets', () => {
  const flt = new EmotionTextFilter();
  const input = '[EMO:Welcome][emo:explain] 你好，[普通说明]与(备注)都保留。(emo:happy)再见';
  let out = '';
  for (const ch of input) {
    out += flt.feed(ch);
  }
  out += flt.feed('', { final: true });
  assert.equal(out, ' 你好，[普通说明]与(备注)都保留。再见');
});

test('EmotionTextFilter strips unclosed [emo:xxx at EOF while preserving normal trailing brackets and digits', () => {
  const flt1 = new EmotionTextFilter();
  let o1 = flt1.feed('正文[emo:happy') + flt1.feed('', { final: true });
  assert.equal(o1, '正文');

  const flt2 = new EmotionTextFilter();
  let o2 = flt2.feed('答案是[') + flt2.feed('1]') + flt2.feed('', { final: true });
  assert.equal(o2, '答案是[1]');

  const flt3 = new EmotionTextFilter();
  let o3 = flt3.feed('结果是1') + flt3.feed('', { final: true });
  assert.equal(o3, '结果是1');
});

test('EmotionTextFilter strips split UTF-16 surrogate pair emoji and keycap emoji across chunks', () => {
  const flt = new EmotionTextFilter();
  // 😀 = \uD83D\uDE00 split right between high & low surrogate; 1️⃣ = '1' + '\uFE0F\u20E3'
  const out =
    flt.feed('你好\uD83D') +
    flt.feed('\uDE00世界1') +
    flt.feed('\uFE0F\u20E3第2') +
    flt.feed('名') +
    flt.feed('', { final: true });
  assert.equal(out, '你好世界第2名');
});

test('EmotionTextFilter recovers cleanly across multiple chunks after >128-char malformed tag', () => {
  const flt = new EmotionTextFilter();
  const out =
    flt.feed('前文[emo:' + 'a'.repeat(130)) +
    flt.feed('still_dropping_chunk') +
    flt.feed('tail]后文(emo:' + 'b'.repeat(135)) +
    flt.feed('drop_more\n新行') +
    flt.feed('', { final: true });
  assert.equal(out, '前文后文\n新行');
});

// ── EmotionController state machine boundary tests ───────────────────

test('EmotionController tail-window guard falls back to idle when remaining speech is shorter than clip', async () => {
  const { ctrl, calls } = makeControllerHarness();
  ctrl.begin('t-tail');
  ctrl.emotion({ turn_id: 't-tail', seq: 1, emo: 'welcome', text: '这是一句很长的欢迎词用来满足最小字数要求。' });
  // Only 1000ms remaining (16000 samples @ 16kHz), while demo_welcome clip is 4000ms -> must fall back to idle!
  ctrl.progress('t-tail', 320, {
    sampleRate: 16000,
    totalSamples: 16320,
    generationCompleted: true,
    speechSegments: [],
    answer: '',
  });
  await Promise.resolve();
  assert.equal(ctrl.turn.tailIdle, true);
  assert.equal(calls.length, 0, 'already on demo_idle so tail fallback should not start demo_welcome');
  ctrl.dispose();
});

test('EmotionController watchdog returns to idle when speech progress stalls', async () => {
  const { ctrl, calls, advance } = makeControllerHarness();
  ctrl.begin('t-wd');
  ctrl.emotion({ turn_id: 't-wd', seq: 1, emo: 'welcome', text: '欢迎来到 TalkAlive 实时数字人演示！' });
  ctrl.progress('t-wd', 320, { sampleRate: 16000, totalSamples: 160000, generationCompleted: false, speechSegments: [], answer: '' });
  await Promise.resolve();
  assert.equal(calls.at(-1).avatarId, 'demo_welcome');

  // Stop sending progress -> watchdog fires after (duration - tail_lead + watchdog_buffer) and snaps back to idle
  await advance(8000);
  assert.equal(calls.at(-1).avatarId, 'demo_idle');
  ctrl.dispose();
});

test('EmotionController retries idle return on 5xx errors via idle_retry_ms and does not retry 4xx', async () => {
  let failCount = 0;
  const h500 = makeControllerHarness({
    setAvatarImpl: async (avatarId) => {
      if (avatarId === 'demo_idle' && failCount < 2) {
        failCount += 1;
        const err = new Error('worker 503');
        err.status = 503;
        throw err;
      }
    },
  });
  h500.ctrl.begin('t-500');
  h500.ctrl.manualSelect('welcome');
  await Promise.resolve();
  h500.ctrl.ended('t-500');
  await h500.advance(2000);
  const idleAttempts500 = h500.calls.filter((c) => c.avatarId === 'demo_idle');
  assert.equal(idleAttempts500.length, 3, '1 initial + 2 retries from idle_retry_ms');
  h500.ctrl.dispose();

  // 4xx error must NOT retry
  const h400 = makeControllerHarness({
    setAvatarImpl: async (avatarId) => {
      if (avatarId === 'demo_idle') {
        const err = new Error('bad request');
        err.status = 400;
        throw err;
      }
    },
  });
  h400.ctrl.begin('t-400');
  h400.ctrl.manualSelect('welcome');
  await Promise.resolve();
  h400.ctrl.ended('t-400');
  await h400.advance(2000);
  const idleAttempts400 = h400.calls.filter((c) => c.avatarId === 'demo_idle');
  assert.equal(idleAttempts400.length, 1, '4xx error must not retry');
  h400.ctrl.dispose();
});

test('EmotionController start_sample aligned cues trigger in order and reject stale seq/start_sample', async () => {
  const { ctrl, calls, advance } = makeControllerHarness();
  ctrl.begin('t-aligned');
  ctrl.emotion({ turn_id: 't-aligned', seq: 1, emo: 'welcome', start_sample: 0, text_chars: 24 });
  ctrl.emotion({ turn_id: 't-aligned', seq: 2, emo: 'nod', start_sample: 16000, text_chars: 10 });
  // Stale seq & non-increasing start_sample must be ignored
  ctrl.emotion({ turn_id: 't-aligned', seq: 2, emo: 'happy', start_sample: 32000, text_chars: 24 });
  ctrl.emotion({ turn_id: 't-aligned', seq: 3, emo: 'happy', start_sample: 16000, text_chars: 24 });

  ctrl.progress('t-aligned', 320, null);
  await Promise.resolve();
  assert.equal(calls.at(-1).avatarId, 'demo_welcome');

  await advance(1500);
  ctrl.progress('t-aligned', 16320, null);
  await advance(500);
  assert.equal(calls.at(-1).avatarId, 'demo_nod');
  ctrl.dispose();
});

test('EmotionController dispose() during in-flight setAvatar prevents stale state mutation and clears timers', async () => {
  let resolveFlight;
  const { ctrl, scheduled } = makeControllerHarness({
    setAvatarImpl: () => new Promise((r) => { resolveFlight = r; }),
  });
  ctrl.begin('t-disp');
  ctrl.manualSelect('welcome');
  assert.ok(resolveFlight, 'in-flight promise should be pending');
  ctrl.dispose();
  assert.equal(scheduled.size, 0);
  resolveFlight();
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(ctrl.snapshot().currentEmo, 'neutral', 'disposed controller must ignore resolved flight');
});

// ── ChromaKeyCompositor & UV math boundary tests ─────────────────────

test('hexToRgbNorm and rgbToHex normalize case, clamp out-of-range values, and fall back safely', () => {
  assert.deepEqual(hexToRgbNorm('#ff0080'), [1, 0, 128 / 255]);
  assert.deepEqual(hexToRgbNorm('00ff00'), [0, 1, 0]);
  assert.deepEqual(hexToRgbNorm('invalid-hex'), [0, 1, 0]);
  assert.equal(rgbToHex(-10, 300, 15.6), '#00FF10');
});

test('computeFitUvTransform preserves bottom-anchor and 4% head-safe margin in landscape and cover in portrait', () => {
  assert.deepEqual(computeFitUvTransform(0, 1080, 1920, 1080), { scaleX: 1, scaleY: 1, offsetX: 0, offsetY: 0 });

  // Portrait video (9:16 = 720x1280) inside Landscape canvas (16:9 = 1920x1080)
  const fit = computeFitUvTransform(720, 1280, 1920, 1080);
  // Bottom edge of canvas (v = 1) must map exactly to bottom edge of video (sv = 1.0)
  assert.ok(Math.abs(1.0 * fit.scaleY + fit.offsetY - 1.0) < 1e-6);
  // Top safe margin (v = 0.04) must map to top edge of video (sv = 0.0)
  assert.ok(Math.abs(0.04 * fit.scaleY + fit.offsetY - 0.0) < 1e-6);
  // Left/right canvas edges (u = 0, u = 1) lie outside [0,1] (pillarboxed transparent)
  assert.ok(0 * fit.scaleX + fit.offsetX < 0);
  assert.ok(1 * fit.scaleX + fit.offsetX > 1);

  // Portrait video inside narrower portrait canvas -> horizontal cover crop centered
  const pFit = computeFitUvTransform(1080, 1080, 720, 1280);
  assert.equal(pFit.scaleY, 1.0);
  assert.ok(pFit.scaleX < 1.0 && Math.abs(pFit.offsetX - (1 - pFit.scaleX) / 2) < 1e-6);
});

test('ChromaKeyCompositor enforces readyState>=2, param clamping, dual-texture fade, and context loss fallback', () => {
  const prevWin = globalThis.window;
  globalThis.window = { devicePixelRatio: 1 };
  try {
    const { canvasEl, glCalls } = makeMockWebGLCanvas();
    let firstFrameCount = 0;
    const fallbacks = [];
    const comp = new ChromaKeyCompositor(canvasEl, {
      onFirstFrame: () => { firstFrameCount += 1; },
      onFallback: (reason) => fallbacks.push(reason),
    });
    assert.equal(comp.supported, true);

    // Parameter clamping and invalid input rejection
    comp.setParams({ enabled: true, key_color: '#11aa22', similarity: 5, smoothness: -1, spill: Number.NaN });
    assert.equal(comp.params.enabled, true);
    assert.equal(comp.params.key_color, '#11AA22');
    assert.equal(comp.params.similarity, 1);
    assert.equal(comp.params.smoothness, 0);
    assert.equal(comp.params.spill, 0.65);

    comp.setParams({ key_color: 'not-a-color' });
    assert.equal(comp.params.key_color, '#11AA22');

    // Red line #3: readyState < 2 MUST return false and never call texImage2D
    const unreadyVideo = { tagName: 'VIDEO', readyState: 1, videoWidth: 720, videoHeight: 1280 };
    assert.equal(comp.renderFrame(unreadyVideo), false);
    assert.equal(glCalls.texImage2D, 0);

    // Ready video A + ready video B crossfade -> renders and fires onFirstFrame once
    const videoA = { tagName: 'VIDEO', readyState: 2, videoWidth: 720, videoHeight: 1280 };
    const videoB = { tagName: 'VIDEO', readyState: 4, videoWidth: 720, videoHeight: 1280 };
    assert.equal(comp.renderFrame(videoA, videoB, 0.5), true);
    assert.equal(firstFrameCount, 1);
    assert.equal(glCalls.uniforms.u_hasTexB, 1);
    assert.equal(glCalls.uniforms.u_fadeAlpha, 0.5);
    assert.equal(comp.renderFrame(videoA), true);
    assert.equal(firstFrameCount, 1);

    // Context lost prevents rendering and triggers fallback; context restored re-enables rendering
    let prevented = false;
    canvasEl.dispatch('webglcontextlost', { preventDefault: () => { prevented = true; } });
    assert.equal(prevented, true);
    assert.deepEqual(fallbacks, ['webgl_context_lost']);
    assert.equal(comp.renderFrame(videoA), false);

    canvasEl.dispatch('webglcontextrestored', {});
    assert.equal(comp.contextLost, false);
    assert.equal(comp.renderFrame(videoA), true);
    assert.equal(firstFrameCount, 2);

    comp.dispose();
    assert.equal(comp.supported, false);
  } finally {
    globalThis.window = prevWin;
  }
});

test('ChromaKeyCompositor pickColorAtClientPoint rejects pillarbox clicks and samples inside video bounds', () => {
  const prevDoc = globalThis.document;
  globalThis.document = {
    createElement: () => ({
      width: 0,
      height: 0,
      getContext: () => ({
        drawImage: () => {},
        getImageData: () => ({ data: new Uint8ClampedArray([12, 234, 56, 255]) }),
      }),
    }),
  };
  try {
    const { canvasEl } = makeMockWebGLCanvas(); // 640x360 landscape
    const comp = new ChromaKeyCompositor(canvasEl);
    const portraitVideo = { tagName: 'VIDEO', readyState: 4, videoWidth: 720, videoHeight: 1280 };

    // Clicking far left (x=5) lands in transparent pillarbox outside video UV -> null
    assert.equal(comp.pickColorAtClientPoint(portraitVideo, 5, 180), null);
    // Clicking center (x=320, y=180) lands inside portrait video -> returns sampled hex
    assert.equal(comp.pickColorAtClientPoint(portraitVideo, 320, 180), '#0CEA38');
    comp.dispose();
  } finally {
    globalThis.document = prevDoc;
  }
});
