import assert from 'node:assert/strict';
import fs from 'node:fs';
import module from 'node:module';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const WEB_DIR = path.resolve(__dirname, '../web');

// Resolve browser root-relative ESM paths (/chroma-key.js, /bg-carousel.js, /admin/static/*) to local web/ files.
module.registerHooks({
  resolve(specifier, context, nextResolve) {
    const clean = specifier.split('?')[0];
    if (clean === '/chroma-key.js' || clean === '/bg-carousel.js') {
      const target = pathToFileURL(path.join(WEB_DIR, clean.slice(1))).href;
      return { url: target, shortCircuit: true };
    }
    if (clean.startsWith('/admin/static/')) {
      const rel = clean.slice('/admin/static/'.length);
      const target = pathToFileURL(path.join(WEB_DIR, 'admin', rel)).href;
      return { url: target, shortCircuit: true };
    }
    if (specifier.includes('?v=')) {
      const stripped = specifier.split('?')[0];
      return nextResolve(stripped, context);
    }
    return nextResolve(specifier, context);
  },
});

const SAMPLE_BACKGROUNDS = [
  { id: 'bg_1', display_name: '明亮现代展厅', url: '/data/backgrounds/bg1.png', width: 1080, height: 1920 },
  { id: 'bg_2', display_name: '深色科技演播厅', url: '/data/backgrounds/bg2.png', width: 1080, height: 1920 },
  { id: 'bg_3', display_name: '现代通透办公空间', url: '/data/backgrounds/bg3.png', width: 1080, height: 1920 },
  { id: 'bg_4', display_name: '温暖知识书房', url: '/data/backgrounds/bg4.png', width: 1080, height: 1920 },
  { id: 'bg_5', display_name: '暖调质感直播间', url: '/data/backgrounds/bg5.png', width: 1080, height: 1920 },
  { id: 'bg_landscape', display_name: '横版测试图', url: '/data/backgrounds/wide.jpg', width: 1920, height: 1080 },
  { id: 'bg_6', display_name: '第六张竖版', url: '/data/backgrounds/bg6.png', width: 1080, height: 1920 },
];

function makeFakeGl(counters) {
  return {
    VERTEX_SHADER: 1,
    FRAGMENT_SHADER: 2,
    COMPILE_STATUS: 3,
    LINK_STATUS: 4,
    TEXTURE_2D: 5,
    TEXTURE_WRAP_S: 6,
    TEXTURE_WRAP_T: 7,
    TEXTURE_MIN_FILTER: 8,
    TEXTURE_MAG_FILTER: 9,
    CLAMP_TO_EDGE: 10,
    LINEAR: 11,
    ARRAY_BUFFER: 12,
    STATIC_DRAW: 13,
    FLOAT: 14,
    COLOR_BUFFER_BIT: 15,
    TEXTURE0: 16,
    TEXTURE1: 17,
    RGBA: 18,
    UNSIGNED_BYTE: 19,
    TRIANGLE_STRIP: 20,
    createShader: () => ({ id: ++counters.shaders }),
    shaderSource: () => {},
    compileShader: () => {},
    getShaderParameter: () => true,
    getShaderInfoLog: () => '',
    deleteShader: () => {},
    createProgram: () => ({ id: ++counters.programs }),
    attachShader: () => {},
    linkProgram: () => {},
    getProgramParameter: () => true,
    getProgramInfoLog: () => '',
    deleteProgram: () => { counters.deletedPrograms += 1; },
    createVertexArray: () => ({ id: ++counters.vaos }),
    bindVertexArray: () => {},
    deleteVertexArray: () => { counters.deletedVaos += 1; },
    createBuffer: () => ({}),
    bindBuffer: () => {},
    bufferData: () => {},
    getAttribLocation: () => 0,
    enableVertexAttribArray: () => {},
    vertexAttribPointer: () => {},
    createTexture: () => ({ id: ++counters.textures }),
    bindTexture: () => {},
    texParameteri: () => {},
    deleteTexture: () => { counters.deletedTextures += 1; },
    getUniformLocation: (_p, name) => name,
    viewport: () => {},
    clearColor: () => {},
    clear: () => {},
    useProgram: () => {},
    activeTexture: () => {},
    texImage2D: () => { counters.texUploads += 1; },
    uniform1i: () => {},
    uniform1f: () => {},
    uniform2f: () => {},
    uniform3f: () => {},
    drawArrays: () => { counters.draws += 1; },
  };
}

function createMiniDomEnv({ webgl2Supported = true } = {}) {
  const glCounters = {
    shaders: 0,
    programs: 0,
    vaos: 0,
    textures: 0,
    deletedPrograms: 0,
    deletedVaos: 0,
    deletedTextures: 0,
    texUploads: 0,
    draws: 0,
    getContextCalls: 0,
  };
  const timers = {
    nextId: 1,
    intervals: new Map(),
    timeouts: new Map(),
    rafs: new Map(),
    totalIntervalsCreated: 0,
    totalRafsCreated: 0,
  };
  const listeners = {
    document: new Map(),
    window: new Map(),
  };

  function toCamel(k) {
    return k.replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
  }

  class MiniElement {
    constructor(tagName) {
      this.tagName = tagName.toUpperCase();
      this.attrs = new Map();
      this.children = [];
      this.parentNode = null;
      this._textContent = '';
      this._listeners = new Map();
      this.style = {};
      this.onclick = null;
      this.disabled = false;
      this.isConnected = true;
      this.width = 540;
      this.height = 960;
      // Video fields
      this.paused = true;
      this.ended = false;
      this.muted = false;
      this.loop = false;
      this.currentTime = 0;
      this.duration = 6;
      this.readyState = 4;
      this.videoWidth = 1080;
      this.videoHeight = 1920;
      this.pauseCalls = 0;
      this.loadCalls = 0;
      this.playCalls = 0;

      const self = this;
      this.classList = {
        _list() {
          return String(self.attrs.get('class') || '').trim().split(/\s+/).filter(Boolean);
        },
        _save(arr) {
          self.attrs.set('class', arr.join(' '));
        },
        add(...names) {
          const s = new Set(this._list());
          names.forEach((n) => s.add(n));
          this._save([...s]);
        },
        remove(...names) {
          const s = new Set(this._list());
          names.forEach((n) => s.delete(n));
          this._save([...s]);
        },
        toggle(name, force) {
          const has = this.contains(name);
          const next = force === undefined ? !has : Boolean(force);
          if (next) this.add(name);
          else this.remove(name);
          return next;
        },
        contains(name) {
          return this._list().includes(name);
        },
      };
      this.dataset = new Proxy({}, {
        get(_t, prop) {
          const kebab = String(prop).replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`);
          return self.attrs.get(`data-${kebab}`);
        },
        set(_t, prop, val) {
          const kebab = String(prop).replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`);
          self.attrs.set(`data-${kebab}`, String(val));
          return true;
        },
      });
    }

    get id() { return this.attrs.get('id') || ''; }
    set id(v) { this.attrs.set('id', String(v)); }

    get className() { return this.attrs.get('class') || ''; }
    set className(v) { this.attrs.set('class', String(v)); }

    get src() { return this.attrs.get('src') || ''; }
    set src(v) { this.attrs.set('src', String(v)); }

    get textContent() {
      if (this.children.length === 0) return this._textContent;
      return this._textContent + this.children.map((c) => c.textContent).join('');
    }
    set textContent(v) {
      this._textContent = String(v ?? '');
      this.children = [];
    }

    set innerHTML(html) {
      this.children = [];
      this._textContent = '';
      if (!html || !String(html).trim()) return;
      parseHtmlInto(String(html), this);
    }
    get innerHTML() {
      return this.children.map((c) => `<${c.tagName.toLowerCase()}>`).join('');
    }

    setAttribute(k, v) {
      this.attrs.set(k, String(v));
      if (k === 'disabled') this.disabled = true;
    }
    getAttribute(k) {
      return this.attrs.has(k) ? this.attrs.get(k) : null;
    }
    removeAttribute(k) {
      this.attrs.delete(k);
      if (k === 'disabled') this.disabled = false;
    }

    appendChild(child) {
      child.parentNode = this;
      this.children.push(child);
      return child;
    }

    addEventListener(type, fn) {
      if (!this._listeners.has(type)) this._listeners.set(type, new Set());
      this._listeners.get(type).add(fn);
    }
    removeEventListener(type, fn) {
      this._listeners.get(type)?.delete(fn);
    }
    dispatchEvent(evt) {
      const e = evt || {};
      e.target = e.target || this;
      e.preventDefault = e.preventDefault || (() => {});
      e.stopPropagation = e.stopPropagation || (() => {});
      e.stopImmediatePropagation = e.stopImmediatePropagation || (() => {});
      const set = this._listeners.get(e.type);
      if (set) {
        for (const fn of [...set]) fn(e);
      }
      return true;
    }

    click() {
      if (this.disabled) return;
      const e = { type: 'click', target: this, preventDefault() {}, stopPropagation() {} };
      if (typeof this.onclick === 'function') this.onclick(e);
      this.dispatchEvent(e);
    }

    focus() {}
    getBoundingClientRect() {
      return { left: 0, top: 0, width: 460, height: 820, right: 460, bottom: 820 };
    }

    getContext(kind) {
      if (kind === 'webgl2') {
        glCounters.getContextCalls += 1;
        return webgl2Supported ? makeFakeGl(glCounters) : null;
      }
      return null;
    }

    play() {
      this.playCalls += 1;
      this.paused = false;
      this.ended = false;
      if (typeof this.onplay === 'function') this.onplay();
      return Promise.resolve();
    }
    pause() {
      this.pauseCalls += 1;
      this.paused = true;
      if (typeof this.onpause === 'function') this.onpause();
    }
    load() {
      this.loadCalls += 1;
    }

    querySelectorAll(sel) {
      const results = [];
      const visit = (node) => {
        for (const child of node.children) {
          if (matchesSelector(child, sel)) results.push(child);
          visit(child);
        }
      };
      visit(this);
      return results;
    }
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    }
  }

  function matchesSingleSelector(el, sel) {
    const s = sel.trim();
    if (!s) return false;
    if (s.startsWith('#')) return el.id === s.slice(1);
    if (s.startsWith('.')) return el.classList.contains(s.slice(1));
    const attrEq = s.match(/^\[([a-z0-9_-]+)="([^"]*)"\]$/i);
    if (attrEq) return el.getAttribute(attrEq[1]) === attrEq[2];
    const attrOnly = s.match(/^\[([a-z0-9_-]+)\]$/i);
    if (attrOnly) return el.getAttribute(attrOnly[1]) !== null;
    const tagAttr = s.match(/^([a-z0-9]+)\[([a-z0-9_-]+)(?:="([^"]*)")?\]$/i);
    if (tagAttr) {
      if (el.tagName !== tagAttr[1].toUpperCase()) return false;
      return tagAttr[3] === undefined
        ? el.getAttribute(tagAttr[2]) !== null
        : el.getAttribute(tagAttr[2]) === tagAttr[3];
    }
    return el.tagName === s.toUpperCase();
  }

  function matchesSelector(el, sel) {
    return sel.split(',').some((part) => matchesSingleSelector(el, part));
  }

  const VOID_TAGS = new Set(['img', 'input', 'br', 'hr', 'source', 'meta', 'link', 'rect', 'path', 'circle', 'line', 'polygon', 'polyline']);

  function parseHtmlInto(html, root) {
    const stack = [root];
    const tokenRe = /<!--[\s\S]*?-->|<\/([a-zA-Z0-9-]+)\s*>|<([a-zA-Z0-9-]+)((?:\s+[^<>]*?)?)\s*(\/?)>|([^<]+)/g;
    let m;
    while ((m = tokenRe.exec(html)) !== null) {
      if (m[0].startsWith('<!--')) continue;
      if (m[1]) {
        const closing = m[1].toUpperCase();
        for (let i = stack.length - 1; i > 0; i -= 1) {
          if (stack[i].tagName === closing) {
            stack.length = i;
            break;
          }
        }
      } else if (m[2]) {
        const tag = m[2].toLowerCase();
        const el = new MiniElement(tag);
        const rawAttrs = m[3] || '';
        const attrRe = /([a-zA-Z0-9_:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
        let am;
        while ((am = attrRe.exec(rawAttrs)) !== null) {
          const key = am[1];
          const val = am[2] ?? am[3] ?? am[4] ?? '';
          el.setAttribute(key, val);
        }
        stack[stack.length - 1].appendChild(el);
        const selfClosing = Boolean(m[4]) || VOID_TAGS.has(tag);
        if (!selfClosing) stack.push(el);
      } else if (m[5]) {
        const txt = m[5];
        if (txt.trim()) {
          stack[stack.length - 1]._textContent += txt;
        }
      }
    }
  }

  const body = new MiniElement('body');
  const slot = new MiniElement('div');
  slot.id = 'demoLightboxSlot';
  body.appendChild(slot);

  const documentStub = {
    body,
    createElement: (tag) => new MiniElement(tag),
    getElementById: (id) => body.querySelector(`#${id}`),
    querySelector: (sel) => body.querySelector(sel),
    querySelectorAll: (sel) => body.querySelectorAll(sel),
    addEventListener(type, fn) {
      if (!listeners.document.has(type)) listeners.document.set(type, new Set());
      listeners.document.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.document.get(type)?.delete(fn);
    },
    dispatchEvent(evt) {
      const set = listeners.document.get(evt.type);
      if (set) for (const fn of [...set]) fn(evt);
    },
  };

  const windowStub = {
    devicePixelRatio: 1,
    addEventListener(type, fn) {
      if (!listeners.window.has(type)) listeners.window.set(type, new Set());
      listeners.window.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.window.get(type)?.delete(fn);
    },
    dispatchEvent(evt) {
      const set = listeners.window.get(evt.type);
      if (set) for (const fn of [...set]) fn(evt);
    },
  };

  const savedGlobals = {
    document: globalThis.document,
    window: globalThis.window,
    requestAnimationFrame: globalThis.requestAnimationFrame,
    cancelAnimationFrame: globalThis.cancelAnimationFrame,
    setInterval: globalThis.setInterval,
    clearInterval: globalThis.clearInterval,
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
    Image: globalThis.Image,
    fetch: globalThis.fetch,
  };

  globalThis.document = documentStub;
  globalThis.window = windowStub;
  globalThis.requestAnimationFrame = (fn) => {
    const id = timers.nextId++;
    timers.totalRafsCreated += 1;
    timers.rafs.set(id, fn);
    return id;
  };
  globalThis.cancelAnimationFrame = (id) => {
    timers.rafs.delete(id);
  };
  globalThis.setInterval = (fn, ms) => {
    const id = timers.nextId++;
    timers.totalIntervalsCreated += 1;
    timers.intervals.set(id, { fn, ms });
    return id;
  };
  globalThis.clearInterval = (id) => {
    timers.intervals.delete(id);
  };
  globalThis.setTimeout = (fn, ms) => {
    const id = timers.nextId++;
    timers.timeouts.set(id, { fn, ms });
    return id;
  };
  globalThis.clearTimeout = (id) => {
    timers.timeouts.delete(id);
  };
  globalThis.Image = class FakeImage {
    constructor() {
      this.src = '';
    }
  };

  return {
    slot,
    document: documentStub,
    window: windowStub,
    glCounters,
    timers,
    listeners,
    flushRafOnce() {
      const entries = [...timers.rafs.entries()];
      timers.rafs.clear();
      for (const [, fn] of entries) fn(Date.now());
    },
    tickIntervals() {
      for (const [, rec] of [...timers.intervals.entries()]) rec.fn();
    },
    restore() {
      for (const [k, v] of Object.entries(savedGlobals)) {
        if (v === undefined) delete globalThis[k];
        else globalThis[k] = v;
      }
    },
  };
}

function makeAvatar({ greenScreen = false, defaultBgCfg = null } = {}) {
  return {
    id: greenScreen ? 'av_gs_1' : 'av_real_1',
    avatar_key: greenScreen ? 'gs_host' : 'female',
    display_name: greenScreen ? '展厅绿幕女顾问' : '展厅实景女顾问',
    fps: 25,
    background_preset: greenScreen ? 'green_screen' : 'real_scene',
    is_green_screen: greenScreen,
    default_background_config: defaultBgCfg,
    manifest: {
      resolution: [1080, 1920],
      asset_base_url: '/data/avatars/test',
      showcase_clips: [
        { id: 'c1', emo: 'welcome', file: 'clip1.mp4', text_zh: '欢迎体验', duration_ms: 4000 },
        { id: 'c2', emo: 'explain', file: 'clip2.mp4', text_zh: '核心讲解', duration_ms: 4500 },
        { id: 'c3', emo: 'happy', file: 'clip3.mp4', text_zh: '感谢观看', duration_ms: 3500 },
      ],
    },
  };
}

test('bg-carousel controller: picks top 5 official 9:16 backgrounds, cycles 6 states (Original + 5 BGs), stops on manual pick, and cleans up on dispose', async () => {
  const mod = await import('../web/bg-carousel.js');
  const {
    BackgroundCarouselController,
    DEFAULT_BG_CAROUSEL_INTERVAL_MS,
    ORIGINAL_BG_ID,
    pickCarouselBackgrounds,
    resolveAvatarChromaParams,
  } = mod;

  assert.ok(
    DEFAULT_BG_CAROUSEL_INTERVAL_MS >= 3500 && DEFAULT_BG_CAROUSEL_INTERVAL_MS <= 4000,
    `Expected interval in 3500–4000ms, got ${DEFAULT_BG_CAROUSEL_INTERVAL_MS}`,
  );

  // Picks first 5 portrait 9:16 backgrounds and excludes landscape when portrait exists
  const picked = pickCarouselBackgrounds(SAMPLE_BACKGROUNDS, { limit: 5, preferPortrait: true });
  assert.equal(picked.length, 5);
  assert.deepEqual(picked.map((b) => b.id), ['bg_1', 'bg_2', 'bg_3', 'bg_4', 'bg_5']);

  // Fallback when all backgrounds are landscape or lack dimensions
  const fallbackPicked = pickCarouselBackgrounds([
    { id: 'w1', display_name: 'Wide', url: '/w1.jpg', width: 1920, height: 1080 },
  ]);
  assert.deepEqual(fallbackPicked.map((b) => b.id), ['w1']);

  // Chroma parameter resolution: uses avatar default_background_config when set, else pure green fallback
  const customCk = resolveAvatarChromaParams({
    default_background_config: {
      chroma_key: { key_color: '#0AF713', similarity: 0.08, smoothness: 0.13, spill: 0.72 },
    },
  });
  assert.deepEqual(customCk, { key_color: '#0AF713', similarity: 0.08, smoothness: 0.13, spill: 0.72 });

  const defaultCk = resolveAvatarChromaParams({ default_background_config: null });
  assert.deepEqual(defaultCk, { key_color: '#00FF00', similarity: 0.14, smoothness: 0.08, spill: 0.65 });

  // 6-state carousel cycle: Original -> bg_1 -> bg_2 -> bg_3 -> bg_4 -> bg_5 -> Original -> bg_1
  const activeTimers = new Map();
  let nextTimerId = 1;
  const seen = [];
  const ctrl = new BackgroundCarouselController({
    intervalMs: 3800,
    setIntervalFn: (fn, ms) => {
      const id = nextTimerId++;
      activeTimers.set(id, { fn, ms });
      return id;
    },
    clearIntervalFn: (id) => activeTimers.delete(id),
    onSelect: (item) => seen.push(item.id),
  });
  ctrl.setBackgrounds(picked);
  assert.equal(ctrl.getCurrentBgId(), ORIGINAL_BG_ID);
  assert.equal(ctrl.getSequence().length, 6);

  // Starting from Original immediately advances to bg_1 so user gets instant visual feedback, then cycles all 6 states
  assert.equal(ctrl.start(), true);
  assert.equal(ctrl.isRunning(), true);
  assert.equal(activeTimers.size, 1);
  assert.equal(ctrl.getCurrentBgId(), 'bg_1');

  const tick = () => {
    for (const rec of [...activeTimers.values()]) rec.fn();
  };
  tick(); // bg_2
  tick(); // bg_3
  tick(); // bg_4
  tick(); // bg_5
  tick(); // __none__ (Original)
  tick(); // bg_1
  assert.deepEqual(seen, ['bg_1', 'bg_2', 'bg_3', 'bg_4', 'bg_5', ORIGINAL_BG_ID, 'bg_1']);

  // Manual selection immediately stops auto-carousel and clears interval timer
  ctrl.selectManual('bg_3');
  assert.equal(ctrl.isRunning(), false);
  assert.equal(ctrl.hasActiveTimer(), false);
  assert.equal(activeTimers.size, 0);
  assert.equal(ctrl.getCurrentBgId(), 'bg_3');

  // Pausing for media clears active interval without forgetting user's running intent, resumeTimer restores it
  assert.equal(ctrl.start(), true);
  assert.equal(activeTimers.size, 1);
  ctrl.pauseTimer();
  assert.equal(ctrl.isRunning(), true);
  assert.equal(ctrl.hasActiveTimer(), false);
  assert.equal(activeTimers.size, 0);
  ctrl.resumeTimer();
  assert.equal(ctrl.hasActiveTimer(), true);
  assert.equal(activeTimers.size, 1);

  // Dispose stops everything and clears timers
  ctrl.dispose();
  assert.equal(ctrl.isRunning(), false);
  assert.equal(activeTimers.size, 0);
});

test('admin lightbox: non-green-screen avatar completely hides bg carousel, skips /api/v1/backgrounds fetch and WebGL2 init', async () => {
  const env = createMiniDomEnv({ webgl2Supported: true });
  let fetchCalls = 0;
  globalThis.fetch = async () => {
    fetchCalls += 1;
    return { ok: true, json: async () => ({ backgrounds: SAMPLE_BACKGROUNDS }) };
  };
  try {
    const { openAvatarDemoLightbox, closeAvatarDemoLightbox } = await import('../web/admin/views/avatar-demo-lightbox.js');
    const opened = openAvatarDemoLightbox({ av: makeAvatar({ greenScreen: false }), lang: 'zh' });
    assert.equal(opened, true);
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();

    assert.equal(fetchCalls, 0, 'Non-green avatar must NOT fetch /api/v1/backgrounds');
    assert.equal(env.glCounters.getContextCalls, 0, 'Non-green avatar must NOT initialize WebGL2');
    assert.equal(env.slot.querySelector('#demoLbBgAutoBtn'), null, 'Non-green avatar must hide auto-carousel button');
    assert.equal(env.slot.querySelector('#demoLightboxChromaCanvas'), null, 'Non-green avatar must not mount chroma canvas');
    assert.equal(env.slot.querySelector('#demoLbBgBadge'), null, 'Non-green avatar must not mount bg badge');

    closeAvatarDemoLightbox({ restoreFocus: false });
    assert.equal(env.timers.intervals.size, 0);
    assert.equal(env.timers.rafs.size, 0);
  } finally {
    env.restore();
  }
});

test('admin lightbox: green-screen avatar loads 5 portrait BGs, cycles 6 states, stops on manual pick, preserves across segments, cleans up on pause/close', async () => {
  const env = createMiniDomEnv({ webgl2Supported: true });
  let fetchUrls = [];
  globalThis.fetch = async (url) => {
    fetchUrls.push(String(url));
    return { ok: true, json: async () => ({ backgrounds: SAMPLE_BACKGROUNDS }) };
  };
  try {
    const { openAvatarDemoLightbox, closeAvatarDemoLightbox } = await import('../web/admin/views/avatar-demo-lightbox.js');
    const av = makeAvatar({
      greenScreen: true,
      defaultBgCfg: {
        chroma_key: { enabled: true, key_color: '#0AF713', similarity: 0.08, smoothness: 0.13, spill: 0.65 },
      },
    });
    const opened = openAvatarDemoLightbox({ av, lang: 'zh' });
    assert.equal(opened, true);
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();

    assert.deepEqual(fetchUrls, ['/api/v1/backgrounds']);
    const stage = env.slot.querySelector('#demoLightboxStage');
    const autoBtn = env.slot.querySelector('#demoLbBgAutoBtn');
    const badge = env.slot.querySelector('#demoLbBgBadge');
    const canvas = env.slot.querySelector('#demoLightboxChromaCanvas');
    const bgSwatches = env.slot.querySelectorAll('[data-lb-bg]');
    assert.ok(autoBtn, 'Green-screen lightbox must render auto-carousel button');
    assert.ok(badge, 'Green-screen lightbox must render background name micro-badge');
    assert.ok(canvas, 'Green-screen lightbox must render WebGL2 chroma canvas');
    assert.equal(bgSwatches.length, 6, 'Compact swatch bar must have Original + 5 portrait backgrounds');

    // Toggle auto-carousel ON -> starts at bg_1 and cycles all 6 states
    autoBtn.click();
    assert.equal(autoBtn.getAttribute('aria-pressed'), 'true');
    assert.equal(stage.classList.contains('is-chroma-active'), true);
    assert.equal(env.timers.intervals.size, 1, 'Auto-carousel must schedule 1 interval timer');
    assert.ok(env.timers.rafs.size >= 1, 'Active chroma must run requestAnimationFrame');
    assert.match(badge.textContent, /明亮现代展厅/);
    env.flushRafOnce();
    assert.ok(env.glCounters.draws >= 1, 'ChromaKeyCompositor must render frames onto WebGL2 canvas');

    // Cycle through bg_2, bg_3, bg_4, bg_5, Original, bg_1
    env.tickIntervals();
    assert.match(badge.textContent, /深色科技演播厅/);
    env.tickIntervals();
    assert.match(badge.textContent, /现代通透办公空间/);
    env.tickIntervals();
    assert.match(badge.textContent, /温暖知识书房/);
    env.tickIntervals();
    assert.match(badge.textContent, /暖调质感直播间/);
    env.tickIntervals(); // Original green screen
    assert.equal(stage.classList.contains('is-chroma-active'), false, 'Original green screen state disables chroma overlay');
    env.tickIntervals(); // wraps back to bg_1
    assert.equal(stage.classList.contains('is-chroma-active'), true);
    assert.match(badge.textContent, /明亮现代展厅/);

    // Segment navigation (next / prev / progress bar) preserves auto-carousel ON + current background
    env.slot.querySelector('#demoLbNextBtn').click();
    assert.equal(autoBtn.getAttribute('aria-pressed'), 'true', 'Next segment must preserve auto-carousel ON');
    assert.equal(env.timers.intervals.size, 1, 'Next segment must preserve interval timer');
    assert.match(badge.textContent, /明亮现代展厅/);

    env.slot.querySelector('[data-lb-seg="2"]').click();
    assert.equal(autoBtn.getAttribute('aria-pressed'), 'true', 'Progress scrub must preserve auto-carousel ON');
    assert.equal(env.timers.intervals.size, 1);

    env.slot.querySelector('#demoLbPrevBtn').click();
    assert.equal(autoBtn.getAttribute('aria-pressed'), 'true', 'Prev segment must preserve auto-carousel ON');

    // Pausing playback cleans up RAF and carousel interval timer completely
    env.slot.querySelector('#demoLbPlayBtn').click();
    assert.equal(env.timers.rafs.size, 0, 'Pausing playback must cancel requestAnimationFrame');
    assert.equal(env.timers.intervals.size, 0, 'Pausing playback must clear carousel interval timer');

    // Resuming playback restarts RAF and carousel interval
    env.slot.querySelector('#demoLbPlayBtn').click();
    assert.equal(env.timers.intervals.size, 1, 'Resuming playback must restore carousel timer');
    assert.ok(env.timers.rafs.size >= 1, 'Resuming playback must restore RAF loop');

    // Manual background selection IMMEDIATELY pauses auto-carousel and clears interval timer
    const bg4Btn = env.slot.querySelector('[data-lb-bg="bg_4"]');
    assert.ok(bg4Btn);
    bg4Btn.click();
    assert.equal(autoBtn.getAttribute('aria-pressed'), 'false', 'Manual bg selection must stop auto-carousel');
    assert.equal(env.timers.intervals.size, 0, 'Manual bg selection must clear interval timer');
    assert.match(badge.textContent, /温暖知识书房/);

    // Closing lightbox cleans up RAF, timers, WebGL2 resources, video audio/src, listeners, and DOM
    closeAvatarDemoLightbox({ restoreFocus: false });
    assert.equal(env.timers.rafs.size, 0, 'Close must cancel all RAFs');
    assert.equal(env.timers.intervals.size, 0, 'Close must clear all intervals');
    assert.ok(env.glCounters.deletedPrograms >= 1, 'Close must dispose WebGL2 program');
    assert.ok(env.glCounters.deletedTextures >= 2, 'Close must dispose WebGL2 textures');
    assert.equal(env.listeners.document.get('keydown')?.size || 0, 0, 'Close must remove keydown listener');
    assert.equal(env.listeners.window.get('pagehide')?.size || 0, 0, 'Close must remove pagehide listener');
    assert.equal(env.slot.children.length, 0, 'Close must clear lightbox DOM');
  } finally {
    env.restore();
  }
});

test('admin lightbox: WebGL2 unavailable or context lost gracefully falls back to native <video> with toast and zero leaks', async () => {
  const env = createMiniDomEnv({ webgl2Supported: false });
  const toasts = [];
  globalThis.fetch = async () => ({ ok: true, json: async () => ({ backgrounds: SAMPLE_BACKGROUNDS }) });
  try {
    const { openAvatarDemoLightbox, closeAvatarDemoLightbox } = await import('../web/admin/views/avatar-demo-lightbox.js');
    openAvatarDemoLightbox({
      av: makeAvatar({ greenScreen: true }),
      lang: 'zh',
      toast: (msg) => toasts.push(msg),
    });
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();

    const stage = env.slot.querySelector('#demoLightboxStage');
    const autoBtn = env.slot.querySelector('#demoLbBgAutoBtn');
    assert.ok(autoBtn);
    autoBtn.click();

    assert.equal(stage.classList.contains('is-chroma-active'), false, 'Unavailable WebGL2 must stay on native <video>');
    assert.equal(env.timers.intervals.size, 0, 'Unavailable WebGL2 must not leak interval timer');
    assert.equal(env.timers.rafs.size, 0, 'Unavailable WebGL2 must not leak RAF');
    assert.ok(toasts.some((m) => /WebGL2/i.test(m)), `Expected WebGL2 fallback toast, got: ${JSON.stringify(toasts)}`);

    closeAvatarDemoLightbox({ restoreFocus: false });
  } finally {
    env.restore();
  }
});

test('admin lightbox: WebGL2 webglcontextlost mid-carousel stops carousel, clears RAF/timers, and restores native <video>', async () => {
  const env = createMiniDomEnv({ webgl2Supported: true });
  const toasts = [];
  globalThis.fetch = async () => ({ ok: true, json: async () => ({ backgrounds: SAMPLE_BACKGROUNDS }) });
  try {
    const { openAvatarDemoLightbox, closeAvatarDemoLightbox } = await import('../web/admin/views/avatar-demo-lightbox.js');
    openAvatarDemoLightbox({
      av: makeAvatar({ greenScreen: true }),
      lang: 'en',
      toast: (msg) => toasts.push(msg),
    });
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();

    const stage = env.slot.querySelector('#demoLightboxStage');
    const autoBtn = env.slot.querySelector('#demoLbBgAutoBtn');
    const canvas = env.slot.querySelector('#demoLightboxChromaCanvas');
    autoBtn.click();
    assert.equal(stage.classList.contains('is-chroma-active'), true);
    assert.equal(env.timers.intervals.size, 1);

    // Simulate WebGL2 context loss mid-playback
    canvas.dispatchEvent({ type: 'webglcontextlost' });
    assert.equal(stage.classList.contains('is-chroma-active'), false, 'Context lost must fall back to native <video>');
    assert.equal(env.timers.intervals.size, 0, 'Context lost must clear carousel interval');
    assert.equal(env.timers.rafs.size, 0, 'Context lost must cancel RAF');
    assert.equal(autoBtn.getAttribute('aria-pressed'), 'false');
    assert.ok(toasts.some((m) => /WebGL2/i.test(m)), `Expected WebGL2 toast on context lost, got: ${JSON.stringify(toasts)}`);

    closeAvatarDemoLightbox({ restoreFocus: false });
  } finally {
    env.restore();
  }
});

test('admin lightbox: closing while /api/v1/backgrounds fetch is pending ignores stale response without leaking timers or DOM', async () => {
  const env = createMiniDomEnv({ webgl2Supported: true });
  let resolveFetch = null;
  globalThis.fetch = () => new Promise((resolve) => {
    resolveFetch = () => resolve({ ok: true, json: async () => ({ backgrounds: SAMPLE_BACKGROUNDS }) });
  });
  try {
    const { openAvatarDemoLightbox, closeAvatarDemoLightbox } = await import('../web/admin/views/avatar-demo-lightbox.js');
    openAvatarDemoLightbox({ av: makeAvatar({ greenScreen: true }), lang: 'zh' });
    closeAvatarDemoLightbox({ restoreFocus: false });

    resolveFetch?.();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();

    assert.equal(env.slot.children.length, 0);
    assert.equal(env.timers.intervals.size, 0);
    assert.equal(env.timers.rafs.size, 0);
  } finally {
    env.restore();
  }
});

test('admin lightbox: /api/v1/backgrounds failure degrades cleanly without throwing', async () => {
  const env = createMiniDomEnv({ webgl2Supported: true });
  globalThis.fetch = async () => { throw new Error('offline'); };
  try {
    const { openAvatarDemoLightbox, closeAvatarDemoLightbox } = await import('../web/admin/views/avatar-demo-lightbox.js');
    const opened = openAvatarDemoLightbox({ av: makeAvatar({ greenScreen: true }), lang: 'en' });
    assert.equal(opened, true);
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();

    const autoBtn = env.slot.querySelector('#demoLbBgAutoBtn');
    assert.ok(autoBtn);
    assert.equal(autoBtn.disabled, true, 'Auto-carousel button should disable cleanly when no backgrounds loaded');
    assert.equal(env.timers.intervals.size, 0);

    closeAvatarDemoLightbox({ restoreFocus: false });
  } finally {
    env.restore();
  }
});

test('foreground stage (/): bilingual auto-cycle 5 BGs toggle, session-only memory swap, manual/non-green/unload stop, and smooth crossfade', () => {
  const indexHtml = fs.readFileSync(path.join(WEB_DIR, 'index.html'), 'utf8');
  const stageAppJs = fs.readFileSync(path.join(WEB_DIR, 'stage-app.js'), 'utf8');
  const testCss = fs.readFileSync(path.join(WEB_DIR, 'test-page.css'), 'utf8');

  // DOM hooks inside #stageBgStrip + dual-slot crossfade in #stageBgLayer
  assert.ok(indexHtml.includes('id="stageBgAutoBtn"'), 'web/index.html must include #stageBgAutoBtn inside #stageBgStrip');
  assert.ok(indexHtml.includes('id="stageBgAutoBtnText"'), 'web/index.html must include #stageBgAutoBtnText');
  assert.ok(indexHtml.includes('id="stageBgAutoStatus"'), 'web/index.html must include #stageBgAutoStatus');
  assert.ok(indexHtml.includes('data-stage-bg-slot="a"') && indexHtml.includes('data-stage-bg-slot="b"'), 'web/index.html #stageBgLayer must include dual crossfade slots');

  // Bilingual copy & carousel controller wiring
  assert.ok(stageAppJs.includes("from './bg-carousel.js?v="), 'stage-app.js must import shared bg-carousel.js');
  assert.ok(stageAppJs.includes('自动轮播 5 背景'), 'stage-app.js must include Chinese auto-cycle 5 BGs label');
  assert.ok(stageAppJs.includes('Auto-Cycle 5 BGs'), 'stage-app.js must include English auto-cycle 5 BGs label');
  assert.ok(stageAppJs.includes('function stopStageBgCarousel()'), 'stage-app.js must define stopStageBgCarousel()');
  assert.ok(stageAppJs.includes('stageBgCarousel.dispose()'), 'cleanupSessionOnClose must dispose stageBgCarousel on pagehide/beforeunload');
  assert.ok(stageAppJs.includes('stopChromaRenderLoop()') && stageAppJs.includes('chromaCompositor?.dispose()'), 'cleanupSessionOnClose must clean up chroma RAF and WebGL2 compositor');

  // Manual background pick in renderBgStrip must immediately stop auto-carousel
  const stripStart = stageAppJs.indexOf('function renderBgStrip()');
  const stripEnd = stageAppJs.indexOf('async function loadBgAssets()', stripStart);
  assert.ok(stripStart > 0 && stripEnd > stripStart, 'Could not locate renderBgStrip()');
  const stripSrc = stageAppJs.slice(stripStart, stripEnd);
  assert.ok(stripSrc.includes('stopStageBgCarousel()'), 'Clicking any background or Original in renderBgStrip must immediately stop auto-carousel');

  // Switching avatar or non-green visibility must immediately stop auto-carousel
  const visStart = stageAppJs.indexOf('function syncStageBgVisibility()');
  const visEnd = stageAppJs.indexOf('function ensureChromaCompositor()', visStart);
  assert.ok(visStart > 0 && visEnd > visStart);
  assert.ok(stageAppJs.slice(visStart, visEnd).includes('stopStageBgCarousel()'), 'Non-green visibility gate must stop auto-carousel');

  // Strictly session-only: stage-app.js must NEVER write background config to backend DB
  assert.equal(/\/api\/v1\/admin\/avatars\/.*\/background/.test(stageAppJs), false, 'Stage / carousel must NEVER write background config to DB');

  // CSS rules for auto-carousel toggle & smooth crossfade
  assert.match(testCss, /\.stage-bg-layer-slot\s*\{[\s\S]*?transition:\s*opacity/);
  assert.match(testCss, /\.stage-bg-auto-btn\s*\{/);
  assert.match(testCss, /\.stage-bg-auto-btn\.active[\s\S]*?\.stage-bg-auto-btn\.active:hover:not\(:disabled\)\s*\{/);
  assert.match(testCss, /\.stage-bg-btn\.is-carousel-running\s*\{/);
});
