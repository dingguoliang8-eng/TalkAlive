/**
 * TalkAlive Zero-Backend Static Browser Live Demo
 *
 * Reuses web/emotion-controller.js (EmotionController + EmotionTextFilter)
 * and web/webrtc-client.js (TalkAliveMediaClient) directly against
 * ./config/emotions.default.json and ./assets/demo-avatar/manifest.json.
 * Replacing assets/demo-avatar/ with v0.2.0 avatar packs requires zero code changes.
 */

import { EmotionController, EmotionTextFilter } from './web/emotion-controller.js';
import { TalkAliveMediaClient } from './web/webrtc-client.js';

const LANG_STORAGE_KEY = 'talkalive_live_demo_lang';
const ASSET_BASE_URL = './assets/demo-avatar';
const MANIFEST_URL = `${ASSET_BASE_URL}/manifest.json`;
const PROFILE_URL = './config/emotions.default.json';

const I18N = {
  zh: {
    htmlLang: 'zh-CN',
    pageTitle: 'TalkAlive 在线试玩 — 零安装纯浏览器 9 态数字人演示',
    tagline: '零后端在线试玩 · 9 态情绪编排',
    staticMode: '纯浏览器 · 0 后端',
    linkRepo: 'GitHub 仓库',
    linkQuickstart: '60s 零显卡启动',
    linkGpu: 'GPU 实时口型模式',
    bannerText:
      '纯静态浏览器试玩模式（无需 Python 后端 / 无需 GPU / 无需 API Key）。点击「开始流式演练」体验 9 态动作切换与 [emo:*] 实时剥离，随时点击「打断」测试 <50ms 秒回 idle。',
    bannerRehearsal: '▶ 开始流式演练',
    nineStateTitle: '9 态动作底片直切（自动读取 manifest.json）',
    fsmTitle: '5 核心情绪 + 可选 thinking（状态机直测）',
    chatPanelTitle: '流式 [emo:*] 对话演练与字幕净化对比',
    quickHappy: '做个开心表情',
    quickHappyPrompt: '做个开心的表情，并介绍一下 TalkAlive',
    quickTime: '查一下当前时间',
    quickTimePrompt: '帮我查一下当前时间',
    quickExplain: '讲解 9 态架构',
    quickExplainPrompt: '讲解一下 TalkAlive 的 9 态动作与打断机制',
    inlineRehearsal: '▶ 流式演练',
    rawLabel: '原始 LLM 流（含 [emo:*] 与 Emoji）',
    cleanLabel: '实时净化字幕（0 泄漏到字幕 / TTS）',
    welcomeHtml:
      '欢迎体验 <strong>TalkAlive</strong> 纯静态在线试玩页！本页直接复用 <code>web/emotion-controller.js</code> 状态机与 <code>assets/demo-avatar/</code> 9 态底片。所有 <code>[emo:*]</code> 控制标签与 Emoji 都在流式分片阶段被彻底剥离，绝不泄漏到字幕。',
    chatPlaceholder: '输入中文或英文消息测试本地情绪匹配与流式净化...',
    sendBtn: '发送',
    interruptBtn: '⏹ 打断',
    footerNote: 'TalkAlive · Apache-2.0 · 零权重入仓 · 替换 assets/demo-avatar/ 即可零改动升级 v0.2.0 母包',
    rehearsalUserMsg: '（本地流式演练：9 态切换 + 工具思考触发 + [emo:*] 实时剥离）',
    toolStartMsg: '[Tool Start] get_current_time({})',
    toolTriggerMsg: 'Tool 耗时触发 -> [emo: thinking]',
    interruptedMsg: '⏹ 已打断流式播报并在 {ms}ms 内立即回到 demo_idle',
    ready: '就绪',
    initError: '静态演示初始化失败',
  },
  en: {
    htmlLang: 'en',
    pageTitle: 'TalkAlive Live Demo — Zero-Install Browser Playground',
    tagline: 'Zero-Backend Live Demo · 9-State Motion',
    staticMode: 'Pure Browser · 0 Backend',
    linkRepo: 'GitHub Repo',
    linkQuickstart: '60s Quickstart',
    linkGpu: 'GPU Lip-Sync Mode',
    bannerText:
      'Pure static browser playground (no Python backend, no GPU, no API key). Click "Run Streaming Rehearsal" to test 9-state motion & [emo:*] stripping, or hit Interrupt anytime for <50ms snap back to idle.',
    bannerRehearsal: '▶ Run Streaming Rehearsal',
    nineStateTitle: '9-State Direct Clip Switcher (from manifest.json)',
    fsmTitle: '5 Core Emotions + Optional thinking (FSM Inspector)',
    chatPanelTitle: 'Simulated Streaming [emo:*] Rehearsal & Sanitizer',
    quickHappy: 'Happy Intro',
    quickHappyPrompt: 'Show a happy expression and briefly introduce TalkAlive!',
    quickTime: 'Check Time',
    quickTimePrompt: 'Let me check the current time right now.',
    quickExplain: 'Explain 9-State',
    quickExplainPrompt: 'Explain how TalkAlive 9-state motion and barge-in work.',
    inlineRehearsal: '▶ Rehearsal',
    rawLabel: 'Raw LLM Stream (with [emo:*] & Emojis)',
    cleanLabel: 'Sanitized Live Subtitles (0 Tag/Emoji Leak)',
    welcomeHtml:
      'Welcome to the <strong>TalkAlive</strong> zero-backend browser demo! This page runs the real <code>web/emotion-controller.js</code> state machine over <code>assets/demo-avatar/</code>. Every <code>[emo:*]</code> tag and emoji is stripped mid-stream before reaching subtitles or TTS.',
    chatPlaceholder: 'Type a message in English or Chinese to test local [emo:*] streaming...',
    sendBtn: 'Send',
    interruptBtn: '⏹ Interrupt',
    footerNote: 'TalkAlive · Apache-2.0 · Zero Weights Bundled · Drop-in compatible with v0.2.0 9-state avatar packs',
    rehearsalUserMsg: '(Simulated Streaming Rehearsal: 9-state motion + tool thinking + [emo:*] stripping)',
    toolStartMsg: '[Tool Start] get_current_time({})',
    toolTriggerMsg: 'Tool latency triggered -> [emo: thinking]',
    interruptedMsg: '⏹ Interrupted stream and snapped back to demo_idle in {ms}ms',
    ready: 'ready',
    initError: 'Failed to initialize static demo',
  },
};

const REHEARSAL_SCRIPTS = {
  zh: [
    {
      emo: 'welcome',
      chunks: ['[emo:we', 'lcome] 👋 ', '你好！欢迎来到 ', 'TalkAlive 纯浏览器在线试玩页。'],
      delayMs: 120,
    },
    {
      emo: 'explain',
      chunks: ['[emo:explain] ✨ ', '当前完全不依赖 Python 后端与 GPU，', '所有 9 态动作与状态机都在你的浏览器本地实时运行。'],
      delayMs: 120,
    },
    {
      tool: 'get_current_time',
      emo: 'thinking',
      chunks: ['[emo:thinking] 🤔 ', '正在调用本地时间工具核对当前时间……'],
      delayMs: 140,
    },
    {
      emo: 'nod',
      chunks: ['[emo:nod] 👍 ', '可以看到上方「原始流」里的控制标签与 Emoji 已被 100% 剥离，', '绝不会泄漏到字幕或 TTS 播报中。'],
      delayMs: 120,
    },
    {
      emo: 'happy',
      chunks: ['[emo:happy] 🎉 ', '演练完成！你也可以随时点击右下角「打断」按钮，', '验证 <50ms 秒回 demo_idle 呼吸待机态。'],
      delayMs: 120,
    },
  ],
  en: [
    {
      emo: 'welcome',
      chunks: ['[emo:we', 'lcome] 👋 ', 'Hello! Welcome to the ', 'TalkAlive zero-backend browser demo.'],
      delayMs: 120,
    },
    {
      emo: 'explain',
      chunks: ['[emo:explain] ✨ ', 'No Python server or GPU is needed here — ', 'the 9-state motion FSM runs natively in your browser.'],
      delayMs: 120,
    },
    {
      tool: 'get_current_time',
      emo: 'thinking',
      chunks: ['[emo:thinking] 🤔 ', 'Checking the local clock via simulated tool call...'],
      delayMs: 140,
    },
    {
      emo: 'nod',
      chunks: ['[emo:nod] 👍 ', 'Notice how every [emo:*] control tag and emoji in the raw stream ', 'is stripped cleanly with zero subtitle leakage.'],
      delayMs: 120,
    },
    {
      emo: 'happy',
      chunks: ['[emo:happy] 🎉 ', 'Rehearsal complete! Click Interrupt anytime ', 'to snap back to demo_idle in under 50ms.'],
      delayMs: 120,
    },
  ],
};

const els = {
  taglineBadge: document.getElementById('taglineBadge'),
  staticModeText: document.getElementById('staticModeText'),
  linkRepo: document.getElementById('linkRepo'),
  linkQuickstart: document.getElementById('linkQuickstart'),
  linkGpu: document.getElementById('linkGpu'),
  langZhBtn: document.getElementById('langZhBtn'),
  langEnBtn: document.getElementById('langEnBtn'),
  bannerText: document.getElementById('bannerText'),
  bannerRehearsalBtn: document.getElementById('bannerRehearsalBtn'),
  avatarVideo: document.getElementById('avatarVideo'),
  avatarCanvas: document.getElementById('avatarCanvas'),
  emoBadge: document.getElementById('emoBadge'),
  clipBadge: document.getElementById('clipBadge'),
  latencyBadge: document.getElementById('latencyBadge'),
  nineStateTitle: document.getElementById('nineStateTitle'),
  packInfo: document.getElementById('packInfo'),
  nineStateChips: document.getElementById('nineStateChips'),
  fsmTitle: document.getElementById('fsmTitle'),
  fsmInspector: document.getElementById('fsmInspector'),
  emotionChips: document.getElementById('emotionChips'),
  chatPanelTitle: document.getElementById('chatPanelTitle'),
  quickHappyBtn: document.getElementById('quickHappyBtn'),
  quickTimeBtn: document.getElementById('quickTimeBtn'),
  quickExplainBtn: document.getElementById('quickExplainBtn'),
  inlineRehearsalBtn: document.getElementById('inlineRehearsalBtn'),
  rawLabel: document.getElementById('rawLabel'),
  cleanLabel: document.getElementById('cleanLabel'),
  strippedCount: document.getElementById('strippedCount'),
  leakCheckBadge: document.getElementById('leakCheckBadge'),
  rawStreamView: document.getElementById('rawStreamView'),
  cleanStreamView: document.getElementById('cleanStreamView'),
  chatLog: document.getElementById('chatLog'),
  welcomeNotice: document.getElementById('welcomeNotice'),
  chatInput: document.getElementById('chatInput'),
  sendBtn: document.getElementById('sendBtn'),
  interruptBtn: document.getElementById('interruptBtn'),
  footerNote: document.getElementById('footerNote'),
};

let currentLang = (() => {
  try {
    return localStorage.getItem(LANG_STORAGE_KEY) === 'en' ? 'en' : 'zh';
  } catch {
    return 'zh';
  }
})();

let manifest = null;
let profile = null;
let media = null;
let controller = null;
let activeTurnId = null;
let streamTimers = [];
let progressTimer = null;
let virtualSamples = 0;
let seqCounter = 0;
let isManualEmotionPick = false;
let isUserInterrupting = false;

const MIN_STEP_HOLD_MS = 4000;

function expandStreamChunks(chunks) {
  const out = [];
  for (const raw of chunks) {
    const str = String(raw);
    if (/^\[emo:/i.test(str) || str.length <= 10) {
      out.push(str);
      continue;
    }
    const isAscii = /^[\x00-\x7F]+$/.test(str);
    if (isAscii) {
      const words = str.match(/\S+\s*/g) || [str];
      for (let i = 0; i < words.length; i += 2) {
        out.push(words.slice(i, i + 2).join(''));
      }
    } else {
      const chars = [...str];
      for (let i = 0; i < chars.length; i += 4) {
        out.push(chars.slice(i, i + 4).join(''));
      }
    }
  }
  return out;
}

function estimateStepChars(chunks) {
  return [...new EmotionTextFilter().feed(chunks.join(''), { final: true }).trim()].length;
}

function t(key) {
  return (I18N[currentLang] || I18N.zh)[key] || key;
}

function clearStreamTimers() {
  for (const id of streamTimers) clearTimeout(id);
  streamTimers = [];
  if (progressTimer) {
    clearInterval(progressTimer);
    progressTimer = null;
  }
  media?.setSpeaking(false);
}

function highlightActiveClips(avatarId, currentEmo) {
  els.clipBadge.textContent = avatarId;
  for (const btn of els.nineStateChips.querySelectorAll('button')) {
    btn.classList.toggle('active', btn.dataset.avatarId === avatarId);
  }
  for (const btn of els.emotionChips.querySelectorAll('button')) {
    btn.classList.toggle('active', btn.dataset.emo === currentEmo);
  }
}

function appendMessage(role, content, badge = '') {
  const row = document.createElement('div');
  row.className = `msg-row ${role}`;
  const bubble = document.createElement('div');
  bubble.className = `bubble ${role}`;
  if (badge) {
    const tag = document.createElement('span');
    tag.className = 'bubble-tag';
    tag.textContent = badge;
    bubble.appendChild(tag);
  }
  const span = document.createElement('span');
  span.textContent = content;
  bubble.appendChild(span);
  row.appendChild(bubble);
  els.chatLog.appendChild(row);
  els.chatLog.scrollTop = els.chatLog.scrollHeight;
  return span;
}

function renderNineStateChips() {
  els.nineStateChips.innerHTML = '';
  const states = manifest?.states || {};
  for (const [stateKey, entry] of Object.entries(states)) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'chip';
    btn.dataset.stateKey = stateKey;
    btn.dataset.avatarId = entry.avatar_id;
    const label = currentLang === 'en' ? (entry.label_en || stateKey) : (entry.label_zh || entry.label || stateKey);
    btn.textContent = stateKey;
    btn.title = `${entry.avatar_id} — ${label}`;
    btn.onclick = () => {
      clearStreamTimers();
      activeTurnId = null;
      const t0 = performance.now();
      media.setMockAvatar(entry.avatar_id);
      const dt = Math.max(0.1, performance.now() - t0).toFixed(1);
      const emoGuess = stateKey.startsWith('explain') ? 'explain' : (stateKey === 'idle' ? 'neutral' : stateKey);
      els.emoBadge.textContent = `[emo: ${emoGuess}]`;
      els.latencyBadge.textContent = `switch: ${dt}ms`;
      els.fsmInspector.textContent = `cur=${entry.avatar_id} · direct=clip`;
      highlightActiveClips(entry.avatar_id, emoGuess);
    };
    els.nineStateChips.appendChild(btn);
  }
  if (media) {
    highlightActiveClips(media.currentAvatarId, controller?.currentEmo || 'neutral');
  }
}

function renderEmotionChips() {
  els.emotionChips.innerHTML = '';
  if (!profile?.emotions) return;
  for (const [emo, action] of Object.entries(profile.emotions)) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'chip';
    btn.dataset.emo = emo;
    const vCount = Array.isArray(action.variants) ? action.variants.length : 1;
    btn.textContent = vCount > 1 ? `${emo} (${vCount})` : emo;
    btn.title = action.description || emo;
    btn.onclick = () => {
      clearStreamTimers();
      activeTurnId = null;
      isManualEmotionPick = true;
      try {
        controller?.manualSelect(emo);
      } finally {
        isManualEmotionPick = false;
      }
    };
    els.emotionChips.appendChild(btn);
  }
}

function applyLanguage(lang) {
  currentLang = lang === 'en' ? 'en' : 'zh';
  try {
    localStorage.setItem(LANG_STORAGE_KEY, currentLang);
  } catch {
    // ignore storage errors
  }
  const d = I18N[currentLang];
  document.documentElement.lang = d.htmlLang;
  document.title = d.pageTitle;
  els.taglineBadge.textContent = d.tagline;
  els.staticModeText.textContent = d.staticMode;
  els.linkRepo.textContent = d.linkRepo;
  els.linkQuickstart.textContent = d.linkQuickstart;
  els.linkGpu.textContent = d.linkGpu;
  els.bannerText.textContent = d.bannerText;
  els.bannerRehearsalBtn.textContent = d.bannerRehearsal;
  els.nineStateTitle.textContent = d.nineStateTitle;
  els.fsmTitle.textContent = d.fsmTitle;
  els.chatPanelTitle.textContent = d.chatPanelTitle;
  els.quickHappyBtn.textContent = d.quickHappy;
  els.quickHappyBtn.dataset.prompt = d.quickHappyPrompt;
  els.quickTimeBtn.textContent = d.quickTime;
  els.quickTimeBtn.dataset.prompt = d.quickTimePrompt;
  els.quickExplainBtn.textContent = d.quickExplain;
  els.quickExplainBtn.dataset.prompt = d.quickExplainPrompt;
  els.inlineRehearsalBtn.textContent = d.inlineRehearsal;
  els.rawLabel.textContent = d.rawLabel;
  els.cleanLabel.textContent = d.cleanLabel;
  if (els.welcomeNotice) els.welcomeNotice.innerHTML = d.welcomeHtml;
  els.chatInput.placeholder = d.chatPlaceholder;
  els.sendBtn.textContent = d.sendBtn;
  els.interruptBtn.textContent = d.interruptBtn;
  els.footerNote.textContent = d.footerNote;

  els.langZhBtn.classList.toggle('active', currentLang === 'zh');
  els.langEnBtn.classList.toggle('active', currentLang === 'en');
  media?.setLang(currentLang);
  if (manifest) renderNineStateChips();
}

function startVirtualPlayback(turnId) {
  if (progressTimer) clearInterval(progressTimer);
  virtualSamples = 0;
  media.setSpeaking(true);
  progressTimer = setInterval(() => {
    if (!controller || activeTurnId !== turnId) return;
    virtualSamples += 1600;
    controller.progress(turnId, virtualSamples);
  }, 100);
}

function runSimulatedTurn(userText, steps) {
  clearStreamTimers();
  const turnId = `static-${Date.now()}`;
  activeTurnId = turnId;
  const turnStartedAt = performance.now();
  controller.begin(turnId);
  appendMessage('user', userText);

  const filter = new EmotionTextFilter();
  let rawAcc = '';
  let cleanAcc = '';
  let strippedTags = 0;

  els.rawStreamView.textContent = '';
  els.cleanStreamView.textContent = '';
  els.strippedCount.textContent = 'stripped: 0 tags';
  els.leakCheckBadge.textContent = 'leak: 0';

  const assistantSpan = appendMessage('assistant', '', `[emo:${steps[0]?.emo || 'explain'}]`);
  startVirtualPlayback(turnId);

  let offsetMs = 40;
  for (let idx = 0; idx < steps.length; idx += 1) {
    const step = steps[idx];
    const isLastStep = idx === steps.length - 1;
    const stepStartAt = offsetMs;
    const expandedChunks = expandStreamChunks(step.chunks);
    const stepChars = estimateStepChars(step.chunks);

    const emoTriggerAt = offsetMs;
    streamTimers.push(
      setTimeout(() => {
        if (activeTurnId !== turnId) return;
        seqCounter += 1;
        const lat = Math.round(performance.now() - turnStartedAt);
        els.latencyBadge.textContent = `${lat}ms`;
        controller.emotion({
          turn_id: turnId,
          seq: seqCounter,
          emo: step.emo,
          text_chars: stepChars,
        });
      }, emoTriggerAt),
    );

    if (step.tool) {
      const toolStartAt = offsetMs;
      streamTimers.push(
        setTimeout(() => {
          if (activeTurnId !== turnId) return;
          appendMessage('tool', t('toolStartMsg'));
          appendMessage('tool', t('toolTriggerMsg'));
        }, toolStartAt),
      );
      offsetMs += 320;
    }

    const perChunkDelay = Math.max(70, Math.min(130, Math.round(1800 / Math.max(1, expandedChunks.length))));
    for (const chunk of expandedChunks) {
      offsetMs += perChunkDelay;
      const chunkAt = offsetMs;
      streamTimers.push(
        setTimeout(() => {
          if (activeTurnId !== turnId) return;
          rawAcc += chunk;
          const clean = filter.feed(chunk, { final: false });
          cleanAcc += clean;
          const tagMatches = rawAcc.match(/\[emo:[^\]]+\]/gi);
          strippedTags = tagMatches ? tagMatches.length : 0;
          const leaked = /\[emo:/i.test(cleanAcc) ? 1 : 0;
          els.rawStreamView.textContent = rawAcc;
          els.cleanStreamView.textContent = cleanAcc;
          els.strippedCount.textContent = `stripped: ${strippedTags} tags`;
          els.leakCheckBadge.textContent = `leak: ${leaked}`;
          assistantSpan.textContent = cleanAcc;
          controller.updateText(turnId, cleanAcc);
          els.chatLog.scrollTop = els.chatLog.scrollHeight;
        }, chunkAt),
      );
    }

    if (step.tool) {
      offsetMs += 180;
      const toolEndAt = offsetMs;
      streamTimers.push(
        setTimeout(() => {
          if (activeTurnId !== turnId) return;
          const nowStr = new Date().toLocaleString(currentLang === 'en' ? 'en-US' : 'zh-CN');
          appendMessage('tool', `[Tool Done] get_current_time (320ms): ${nowStr}`);
        }, toolEndAt),
      );
    }

    // Pace each step against the 4.0s clip cycle:
    // - Intermediate steps trigger the next cue around 3.5s so setMockAvatar queues the
    //   transition to land cleanly on the current clip's final (4.0s) anchor frame.
    // - The final step calls ended() around 3.2s (before tail rotation) so tail_return_delay_ms
    //   queues demo_idle to land cleanly at the end of the 4.0s clip.
    const stepLeadMs = isLastStep ? 3200 : (idx === 0 ? 3500 : MIN_STEP_HOLD_MS);
    const minStepEnd = stepStartAt + (step.minHoldMs ?? stepLeadMs);
    offsetMs = Math.max(offsetMs + 200, minStepEnd);
  }

  // Finalize stream after virtual speech finishes
  streamTimers.push(
    setTimeout(() => {
      if (activeTurnId !== turnId) return;
      const tail = filter.feed('', { final: true });
      if (tail) {
        cleanAcc += tail;
        els.cleanStreamView.textContent = cleanAcc;
        assistantSpan.textContent = cleanAcc;
      }
      clearStreamTimers();
      controller.ended(turnId);
      activeTurnId = null;
    }, offsetMs),
  );
}

function matchLocalReply(userText) {
  const rules = profile?.fallback?.keyword_rules || [];
  let matchedEmo = 'explain';
  for (const rule of rules) {
    try {
      if (new RegExp(rule.pattern, 'i').test(userText)) {
        matchedEmo = rule.emo;
        break;
      }
    } catch {
      // ignore malformed regex
    }
  }

  const nowStr = new Date().toLocaleTimeString(currentLang === 'en' ? 'en-US' : 'zh-CN');
  if (currentLang === 'en') {
    if (matchedEmo === 'thinking') {
      return [
        { tool: 'get_current_time', emo: 'thinking', chunks: ['[emo:thinking] ⏱️ ', 'Let me check the current local time for you... '], delayMs: 110 },
        { emo: 'nod', chunks: ['[emo:nod] ✅ ', `It is currently ${nowStr}. All [emo:*] tags were stripped live.`], delayMs: 110 },
      ];
    }
    if (matchedEmo === 'happy') {
      return [
        { emo: 'happy', chunks: ['[emo:hap', 'py] 😊 ', 'Here is a happy smile! TalkAlive decouples 9-state motion choreography from WebRTC lip-sync so you can preview on CPU and scale to RTX GPU.'], delayMs: 105 },
      ];
    }
    if (matchedEmo === 'welcome') {
      return [
        { emo: 'welcome', chunks: ['[emo:welcome] 👋 ', 'Welcome to TalkAlive! Try clicking any of the 9 state chips or hit Interrupt mid-stream.'], delayMs: 105 },
      ];
    }
    if (matchedEmo === 'nod') {
      return [
        { emo: 'nod', chunks: ['[emo:nod] 👍 ', 'Got it! Nod state triggered cleanly with zero subtitle tag leakage.'], delayMs: 105 },
      ];
    }
    return [
      { emo: 'explain', chunks: ['[emo:explain] 💡 ', 'TalkAlive uses Scheme A (5 core emotions + optional thinking across 9 clips) with weighted 6:3:3:1 explain rotation and <50ms barge-in back to idle.'], delayMs: 105 },
    ];
  }

  if (matchedEmo === 'thinking') {
    return [
      { tool: 'get_current_time', emo: 'thinking', chunks: ['[emo:thinking] ⏱️ ', '好的，我帮你核对一下当前时间……'], delayMs: 110 },
      { emo: 'nod', chunks: ['[emo:nod] ✅ ', `现在是 ${nowStr}。所有控制标签与 Emoji 都在流式阶段自动剥离。`], delayMs: 110 },
    ];
  }
  if (matchedEmo === 'happy') {
    return [
      { emo: 'happy', chunks: ['[emo:hap', 'py] 😊 ', '太开心啦！TalkAlive 把 9 态动作编排与底层口型推流彻底解耦，浏览器即可零门槛试玩，一键即可切到 GPU 25fps 实时推流。'], delayMs: 105 },
    ];
  }
  if (matchedEmo === 'welcome') {
    return [
      { emo: 'welcome', chunks: ['[emo:welcome] 👋 ', '你好，欢迎体验 TalkAlive！可以随时点选左侧 9 态底片或点击打断按钮。'], delayMs: 105 },
    ];
  }
  if (matchedEmo === 'nod') {
    return [
      { emo: 'nod', chunks: ['[emo:nod] 👍 ', '收到明白！已切换至点头认可态，字幕全程零标签泄漏。'], delayMs: 105 },
    ];
  }
  return [
    { emo: 'explain', chunks: ['[emo:explain] 💡 ', 'TalkAlive 采用方案 A 9 态动作编排（5 核心情绪 + 可选 thinking），支持 4 种讲解手势加权防重轮换与 <50ms 实时打断回待机。'], delayMs: 105 },
  ];
}

function triggerRehearsal() {
  const script = REHEARSAL_SCRIPTS[currentLang] || REHEARSAL_SCRIPTS.zh;
  runSimulatedTurn(t('rehearsalUserMsg'), script);
}

function triggerSend(text) {
  const clean = text.trim();
  if (!clean) return;
  els.chatInput.value = '';
  runSimulatedTurn(clean, matchLocalReply(clean));
}

function triggerInterrupt() {
  const t0 = performance.now();
  const prevTurn = activeTurnId;
  clearStreamTimers();
  activeTurnId = null;
  isUserInterrupting = true;
  try {
    controller?.interrupt(prevTurn, { hard: true });
    if (media && profile) {
      media.setMockAvatar(profile.idle_avatar_id, { immediate: true });
    }
  } finally {
    isUserInterrupting = false;
  }
  const elapsedMs = Math.max(0.1, performance.now() - t0).toFixed(1);
  els.latencyBadge.textContent = `interrupt: ${elapsedMs}ms`;
  els.emoBadge.textContent = '[emo: neutral]';
  els.fsmInspector.textContent = `cur=${profile?.idle_avatar_id || 'demo_idle'} · interrupted (${elapsedMs}ms)`;
  highlightActiveClips(profile?.idle_avatar_id || 'demo_idle', 'neutral');
  appendMessage('interrupt', t('interruptedMsg').replace('{ms}', elapsedMs));
}

async function bootstrap() {
  applyLanguage(currentLang);

  const [manifestResp, profileResp] = await Promise.all([
    fetch(MANIFEST_URL),
    fetch(PROFILE_URL),
  ]);
  if (!manifestResp.ok) throw new Error(`manifest.json HTTP ${manifestResp.status}`);
  if (!profileResp.ok) throw new Error(`emotions.default.json HTTP ${profileResp.status}`);

  manifest = await manifestResp.json();
  const emotionsCfg = await profileResp.json();
  const defaultProfileName = emotionsCfg.default_profile || 'demo_9state';
  profile = emotionsCfg.profiles[defaultProfileName];

  const stateCount = Object.keys(manifest.states || {}).length;
  const res = Array.isArray(manifest.resolution) ? `${manifest.resolution[0]}x${manifest.resolution[1]}` : '';
  els.packInfo.textContent = `${manifest.avatar_pack || 'demo'} · ${stateCount} states · ${res} @ ${manifest.fps || 25}fps`;

  media = new TalkAliveMediaClient({
    videoEl: els.avatarVideo,
    canvasEl: els.avatarCanvas,
    manifest,
    lang: currentLang,
    assetBaseUrl: ASSET_BASE_URL,
    onAvatarApplied: (appliedAvatarId) => {
      const snap = controller?.snapshot();
      const pending = media?.pendingAvatarId || snap?.queuedAvatarId || 'none';
      const emo = appliedAvatarId === profile?.idle_avatar_id ? 'neutral' : (snap?.currentEmo || 'neutral');
      els.emoBadge.textContent = `[emo: ${emo}]`;
      els.fsmInspector.textContent = `cur=${appliedAvatarId} · next=${pending} · heavy=${snap?.lastHeavy ? 'guard' : 'ok'}`;
      highlightActiveClips(appliedAvatarId, emo);
    },
  });

  controller = new EmotionController(profile, {
    setAvatar: async (avatarId, _opts = {}) => {
      const fromIdle = media.currentAvatarId === profile.idle_avatar_id;
      const shouldSwitchImmediately = isUserInterrupting || isManualEmotionPick || fromIdle;
      media.setMockAvatar(avatarId, { immediate: shouldSwitchImmediately });
    },
    onStateChange: (snap) => {
      els.emoBadge.textContent = `[emo: ${snap.currentEmo}]`;
      const pending = media?.pendingAvatarId || snap.queuedAvatarId || 'none';
      els.fsmInspector.textContent = `cur=${media?.currentAvatarId || snap.currentAvatarId} · next=${pending} · heavy=${snap.lastHeavy ? 'guard' : 'ok'}`;
      highlightActiveClips(media?.currentAvatarId || snap.currentAvatarId, snap.currentEmo);
    },
  });

  renderNineStateChips();
  renderEmotionChips();
  media.setMockAvatar(profile.idle_avatar_id);
  highlightActiveClips(profile.idle_avatar_id, 'neutral');
  els.latencyBadge.textContent = t('ready');

  // Expose lightweight read-only debug handle for automated verification
  window.__TALKALIVE_DEMO__ = {
    getState: () => ({
      lang: currentLang,
      currentAvatarId: media?.currentAvatarId,
      currentEmo: controller?.currentEmo,
      stateCount: Object.keys(manifest?.states || {}).length,
      videoSrc: els.avatarVideo?.getAttribute('src') || '',
      videoPaused: els.avatarVideo?.paused ?? true,
      rawStream: els.rawStreamView?.textContent || '',
      cleanStream: els.cleanStreamView?.textContent || '',
    }),
  };
}

els.langZhBtn.onclick = () => applyLanguage('zh');
els.langEnBtn.onclick = () => applyLanguage('en');
els.bannerRehearsalBtn.onclick = triggerRehearsal;
els.inlineRehearsalBtn.onclick = triggerRehearsal;
els.sendBtn.onclick = () => triggerSend(els.chatInput.value);
els.interruptBtn.onclick = triggerInterrupt;
els.chatInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    triggerSend(els.chatInput.value);
  }
});

for (const btn of [els.quickHappyBtn, els.quickTimeBtn, els.quickExplainBtn]) {
  btn.onclick = () => triggerSend(btn.dataset.prompt || '');
}

bootstrap().catch((err) => {
  els.latencyBadge.textContent = 'error';
  appendMessage('interrupt', `${t('initError')}: ${err.message}`);
});
