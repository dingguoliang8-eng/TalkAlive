/**
 * TalkAlive Zero-Backend Static Browser Live Demo
 *
 * Reuses web/emotion-controller.js (EmotionController + EmotionTextFilter)
 * and web/webrtc-client.js (TalkAliveMediaClient) directly against
 * ./config/emotions.default.json and ./assets/demo-avatar/manifest.json.
 * Spoken showcase clips in ./assets/demo-avatar/showcase/ are real model-inferred
 * MuseTalk 1.5 lip-sync + voice recordings played via double-buffered <video>.
 */

import { EmotionController, EmotionTextFilter } from './web/emotion-controller.js';
import { TalkAliveMediaClient } from './web/webrtc-client.js';

const LANG_STORAGE_KEY = 'talkalive_live_demo_lang';
const ASSET_BASE_URL = './assets/demo-avatar';
const SHOWCASE_BASE_URL = `${ASSET_BASE_URL}/showcase`;
const MANIFEST_URL = `${ASSET_BASE_URL}/manifest.json`;
const PROFILE_URL = './config/emotions.default.json';

const EMO_LABELS = {
  zh: {
    neutral: '待机',
    welcome: '欢迎',
    thinking: '思考',
    explain: '讲解',
    happy: '开心',
    nod: '点头',
  },
  en: {
    neutral: 'Idle',
    welcome: 'Welcome',
    thinking: 'Thinking',
    explain: 'Explain',
    happy: 'Happy',
    nod: 'Nod',
  },
};

const EMO_STATUS_LABELS = {
  zh: {
    neutral: '待机中',
    welcome: '欢迎致意',
    thinking: '思考中',
    explain: '讲解中',
    happy: '开心互动',
    nod: '点头认可',
  },
  en: {
    neutral: 'Idle',
    welcome: 'Welcoming',
    thinking: 'Thinking',
    explain: 'Explaining',
    happy: 'Happy',
    nod: 'Nodding',
  },
};

const EMO_ORDER = ['neutral', 'welcome', 'thinking', 'explain', 'happy', 'nod'];

const I18N = {
  zh: {
    htmlLang: 'zh-CN',
    pageTitle: 'TalkAlive — 开源实时数字人引擎在线体验',
    brandSub: '开源实时数字人引擎 · 真实口型与语音在线体验',
    soundOn: '🔊 声音开',
    soundOff: '🔇 已静音',
    lipSyncTag: 'MuseTalk 1.5 实拍',
    linkRepo: '★ GitHub',
    chatPanelTitle: '和她聊两句，看实时口型、表情与毫秒级打断',
    devToggleLabel: '开发者透视',
    inlineRehearsal: '✨ 一键完整演示',
    quickHappy: '😊 夸夸我',
    quickHappyPrompt: '做个开心的表情，并介绍一下 TalkAlive',
    quickTime: '🕒 查一下时间',
    quickTimePrompt: '帮我查一下当前时间',
    quickExplain: '💡 聊聊原理',
    quickExplainPrompt: '讲解一下 TalkAlive 的 9 态动作与打断机制',
    rawLabel: '原始 LLM 流（含 [emo:*] 与 Emoji）',
    cleanLabel: '净化字幕（0 泄漏到字幕 / TTS）',
    nineStateTitle: '9 态底片直切',
    welcomeHtml:
      '你好！我是 <strong>TalkAlive</strong> 演示数字人。点上方「<strong>✨ 一键完整演示</strong>」或任意场景按钮，体验 <strong>MuseTalk 1.5 真实口型 + 语音驱动</strong>；说话中途随时点「<strong>⏹ 打断</strong>」秒回待机。',
    chatPlaceholder: '输入想说的话，回车发送...',
    sendBtn: '发送',
    interruptBtn: '⏹ 打断',
    deployLabel: '喜欢这个效果？60 秒在自己电脑跑起来：',
    copyBtn: '复制',
    copiedBtn: '已复制 ✓',
    linkPinokio: 'Pinokio / 零显卡启动',
    linkGpu: 'GPU 实时口型部署',
    rehearsalUserMsg: '演示一下完整的有声口型、表情切换与打断体验',
    toolStartMsg: '正在调用时间工具...',
    toolDoneMsg: '已获取当前时间：{time}',
    interruptedMsg: '⏹ 已打断播报，{ms}ms 秒回待机',
    ready: '就绪',
    initError: '演示初始化失败',
  },
  en: {
    htmlLang: 'en',
    pageTitle: 'TalkAlive — Open-Source Realtime Avatar Live Demo',
    brandSub: 'Open-Source Realtime Avatar · Live Lip-Sync & Voice Demo',
    soundOn: '🔊 Sound On',
    soundOff: '🔇 Muted',
    lipSyncTag: 'MuseTalk 1.5 Live',
    linkRepo: '★ GitHub',
    chatPanelTitle: 'Chat to see real lip-sync, 9-state motion & instant barge-in',
    devToggleLabel: 'Dev Inspector',
    inlineRehearsal: '✨ Play Full Demo',
    quickHappy: '😊 Smile & Intro',
    quickHappyPrompt: 'Show a happy expression and briefly introduce TalkAlive!',
    quickTime: '🕒 Check Time',
    quickTimePrompt: 'Let me check the current time right now.',
    quickExplain: '💡 How It Works',
    quickExplainPrompt: 'Explain how TalkAlive 9-state motion and barge-in work.',
    rawLabel: 'Raw LLM Stream ([emo:*] & Emojis)',
    cleanLabel: 'Sanitized Subtitles (0 Tag Leak)',
    nineStateTitle: '9-State Direct Clips',
    welcomeHtml:
      'Hi! I\'m the <strong>TalkAlive</strong> demo avatar. Click <strong>"✨ Play Full Demo"</strong> or any scenario above for <strong>real MuseTalk 1.5 lip-sync + voice</strong> — hit <strong>"⏹ Interrupt"</strong> anytime to snap back to idle.',
    chatPlaceholder: 'Type a message and press Enter...',
    sendBtn: 'Send',
    interruptBtn: '⏹ Interrupt',
    deployLabel: 'Like it? Run it locally in 60s:',
    copyBtn: 'Copy',
    copiedBtn: 'Copied ✓',
    linkPinokio: 'Pinokio / Zero-GPU Start',
    linkGpu: 'GPU Lip-Sync Deploy',
    rehearsalUserMsg: 'Run the full voice, lip-sync, motion, and barge-in demo',
    toolStartMsg: 'Checking local clock...',
    toolDoneMsg: 'Local time: {time}',
    interruptedMsg: '⏹ Interrupted and snapped back to idle in {ms}ms',
    ready: 'Ready',
    initError: 'Failed to initialize demo',
  },
};

const REHEARSAL_SCRIPTS = {
  zh: [
    {
      emo: 'welcome',
      avatarId: 'demo_welcome',
      clip: 'zh_rehearsal_1_welcome.mp4',
      chunks: ['[emo:we', 'lcome] 👋 ', '你好！欢迎来到 ', 'TalkAlive 在线体验页。'],
    },
    {
      emo: 'explain',
      avatarId: 'demo_explain_base',
      clip: 'zh_rehearsal_2_explain.mp4',
      chunks: ['[emo:explain] ✨ ', '不用装环境也不用显卡，', '现在你看到的 9 态动作与真实口型都在实时驱动。'],
    },
    {
      tool: 'get_current_time',
      emo: 'thinking',
      avatarId: 'demo_thinking',
      clip: 'zh_rehearsal_3_thinking.mp4',
      chunks: ['[emo:thinking] 🤔 ', '让我顺便调用工具，帮你核对一下当前时间。'],
    },
    {
      emo: 'nod',
      avatarId: 'demo_nod',
      clip: 'zh_rehearsal_4_nod.mp4',
      chunks: ['[emo:nod] 👍 ', '点右上角「开发者透视」可以看到，', '模型输出的控制标签已被完全剥离，字幕零泄漏。'],
    },
    {
      emo: 'happy',
      avatarId: 'demo_happy',
      clip: 'zh_rehearsal_5_happy.mp4',
      chunks: ['[emo:happy] 🎉 ', '演示完成！随时可以输入任何话跟我聊，', '或者在我说话时点「打断」测试毫秒级回待机。'],
    },
  ],
  en: [
    {
      emo: 'welcome',
      avatarId: 'demo_welcome',
      clip: 'en_rehearsal_1_welcome.mp4',
      chunks: ['[emo:we', 'lcome] 👋 ', 'Hello! Welcome to the ', 'TalkAlive live browser demo.'],
    },
    {
      emo: 'explain',
      avatarId: 'demo_explain_base',
      clip: 'en_rehearsal_2_explain.mp4',
      chunks: ['[emo:explain] ✨ ', 'No Python server or GPU needed here — ', '9-state motion and lip-sync run seamlessly.'],
    },
    {
      tool: 'get_current_time',
      emo: 'thinking',
      avatarId: 'demo_thinking',
      clip: 'en_rehearsal_3_thinking.mp4',
      chunks: ['[emo:thinking] 🤔 ', 'Let me check your local clock via a simulated tool call.'],
    },
    {
      emo: 'nod',
      avatarId: 'demo_nod',
      clip: 'en_rehearsal_4_nod.mp4',
      chunks: ['[emo:nod] 👍 ', 'Open Dev Inspector anytime to inspect live [emo:*] tag stripping ', 'with zero subtitle leakage.'],
    },
    {
      emo: 'happy',
      avatarId: 'demo_happy',
      clip: 'en_rehearsal_5_happy.mp4',
      chunks: ['[emo:happy] 🎉 ', 'Demo complete! Type anything below to chat, ', 'or hit Interrupt mid-sentence to snap back to idle.'],
    },
  ],
};

const els = {
  brandSub: document.getElementById('brandSub'),
  soundToggleBtn: document.getElementById('soundToggleBtn'),
  linkRepo: document.getElementById('linkRepo'),
  langZhBtn: document.getElementById('langZhBtn'),
  langEnBtn: document.getElementById('langEnBtn'),
  avatarVideo: document.getElementById('avatarVideo'),
  avatarCanvas: document.getElementById('avatarCanvas'),
  emoBadge: document.getElementById('emoBadge'),
  clipBadge: document.getElementById('clipBadge'),
  latencyBadge: document.getElementById('latencyBadge'),
  emotionChips: document.getElementById('emotionChips'),
  chatPanelTitle: document.getElementById('chatPanelTitle'),
  devToggleBtn: document.getElementById('devToggleBtn'),
  devToggleLabel: document.getElementById('devToggleLabel'),
  devToggleCaret: document.getElementById('devToggleCaret'),
  devDrawer: document.getElementById('devDrawer'),
  nineStateTitle: document.getElementById('nineStateTitle'),
  packInfo: document.getElementById('packInfo'),
  fsmInspector: document.getElementById('fsmInspector'),
  nineStateChips: document.getElementById('nineStateChips'),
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
  deployLabel: document.getElementById('deployLabel'),
  deployCmd: document.getElementById('deployCmd'),
  copyCmdBtn: document.getElementById('copyCmdBtn'),
  linkPinokio: document.getElementById('linkPinokio'),
  linkGpu: document.getElementById('linkGpu'),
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
let currentDisplayEmo = 'neutral';
let soundEnabled = true;

function t(key) {
  return (I18N[currentLang] || I18N.zh)[key] || key;
}

function emoLabel(emo) {
  return (EMO_LABELS[currentLang] || EMO_LABELS.zh)[emo] || emo;
}

function emoStatusLabel(emo) {
  return (EMO_STATUS_LABELS[currentLang] || EMO_STATUS_LABELS.zh)[emo] || emo;
}

function updateSoundButton() {
  if (!els.soundToggleBtn) return;
  els.soundToggleBtn.textContent = soundEnabled ? t('soundOn') : t('soundOff');
  els.soundToggleBtn.classList.toggle('muted', !soundEnabled);
  els.soundToggleBtn.setAttribute('aria-pressed', String(soundEnabled));
}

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

function clearStreamTimers() {
  for (const id of streamTimers) clearTimeout(id);
  streamTimers = [];
  if (progressTimer) {
    clearInterval(progressTimer);
    progressTimer = null;
  }
  media?.setSpeaking(false);
}

function setStatusDisplay(emo, avatarId) {
  currentDisplayEmo = emo || 'neutral';
  els.emoBadge.textContent = emoStatusLabel(currentDisplayEmo);
  els.clipBadge.textContent = avatarId;
  for (const btn of els.nineStateChips.querySelectorAll('button')) {
    btn.classList.toggle('active', btn.dataset.avatarId === avatarId);
  }
  for (const btn of els.emotionChips.querySelectorAll('button')) {
    btn.classList.toggle('active', btn.dataset.emo === currentDisplayEmo);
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
      media.setMockAvatar(entry.avatar_id, { immediate: true });
      const dt = Math.max(0.1, performance.now() - t0).toFixed(1);
      const emoGuess = stateKey.startsWith('explain') ? 'explain' : (stateKey === 'idle' ? 'neutral' : stateKey);
      els.latencyBadge.textContent = `${dt}ms`;
      els.fsmInspector.textContent = `cur=${entry.avatar_id} · direct=clip`;
      setStatusDisplay(emoGuess, entry.avatar_id);
    };
    els.nineStateChips.appendChild(btn);
  }
  if (media) {
    setStatusDisplay(currentDisplayEmo, media.currentAvatarId);
  }
}

function renderEmotionChips() {
  els.emotionChips.innerHTML = '';
  if (!profile?.emotions) return;
  const keys = EMO_ORDER.filter((k) => Boolean(profile.emotions[k]));
  for (const k of Object.keys(profile.emotions)) {
    if (!keys.includes(k)) keys.push(k);
  }
  for (const emo of keys) {
    const action = profile.emotions[emo];
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'emo-pill';
    btn.dataset.emo = emo;
    btn.textContent = emoLabel(emo);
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
  if (media) {
    setStatusDisplay(currentDisplayEmo, media.currentAvatarId);
  }
}

function preloadLanguageShowcaseClips(lang) {
  if (!media) return;
  const prefix = lang === 'en' ? 'en' : 'zh';
  const files = [
    `${prefix}_rehearsal_1_welcome.mp4`,
    `${prefix}_rehearsal_2_explain.mp4`,
    `${prefix}_rehearsal_3_thinking.mp4`,
    `${prefix}_rehearsal_4_nod.mp4`,
    `${prefix}_rehearsal_5_happy.mp4`,
    `${prefix}_quick_happy.mp4`,
    `${prefix}_quick_explain.mp4`,
    `${prefix}_quick_nod.mp4`,
  ];
  media.preloadUrls(files.map((f) => `${SHOWCASE_BASE_URL}/${f}`));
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
  els.brandSub.textContent = d.brandSub;
  updateSoundButton();
  els.linkRepo.textContent = d.linkRepo;
  els.chatPanelTitle.textContent = d.chatPanelTitle;
  els.devToggleLabel.textContent = d.devToggleLabel;
  els.inlineRehearsalBtn.textContent = d.inlineRehearsal;
  els.quickHappyBtn.textContent = d.quickHappy;
  els.quickHappyBtn.dataset.prompt = d.quickHappyPrompt;
  els.quickTimeBtn.textContent = d.quickTime;
  els.quickTimeBtn.dataset.prompt = d.quickTimePrompt;
  els.quickExplainBtn.textContent = d.quickExplain;
  els.quickExplainBtn.dataset.prompt = d.quickExplainPrompt;
  els.rawLabel.textContent = d.rawLabel;
  els.cleanLabel.textContent = d.cleanLabel;
  els.nineStateTitle.textContent = d.nineStateTitle;
  if (els.welcomeNotice) els.welcomeNotice.innerHTML = d.welcomeHtml;
  els.chatInput.placeholder = d.chatPlaceholder;
  els.sendBtn.textContent = d.sendBtn;
  els.interruptBtn.textContent = d.interruptBtn;
  els.deployLabel.textContent = d.deployLabel;
  els.copyCmdBtn.textContent = d.copyBtn;
  els.linkPinokio.textContent = d.linkPinokio;
  els.linkGpu.textContent = d.linkGpu;

  els.langZhBtn.classList.toggle('active', currentLang === 'zh');
  els.langEnBtn.classList.toggle('active', currentLang === 'en');
  media?.setLang(currentLang);
  if (manifest) renderNineStateChips();
  if (profile) renderEmotionChips();
  preloadLanguageShowcaseClips(currentLang);
  els.emoBadge.textContent = emoStatusLabel(currentDisplayEmo);
  if (!activeTurnId) {
    els.latencyBadge.textContent = d.ready;
  }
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

  const firstEmo = steps[0]?.emo || 'explain';
  const assistantSpan = appendMessage('assistant', '', emoLabel(firstEmo));
  startVirtualPlayback(turnId);

  const finishTurn = () => {
    if (activeTurnId !== turnId) return;
    const tail = filter.feed('', { final: true });
    if (tail) {
      cleanAcc += tail;
      els.cleanStreamView.textContent = cleanAcc;
      assistantSpan.textContent = cleanAcc;
    }
    clearStreamTimers();
    activeTurnId = null;
    media.setMockAvatar(profile.idle_avatar_id, { immediate: true });
    setStatusDisplay('neutral', profile.idle_avatar_id);
    els.latencyBadge.textContent = t('ready');
    els.fsmInspector.textContent = `cur=${profile.idle_avatar_id} · next=none`;
  };

  const playStep = (idx) => {
    if (activeTurnId !== turnId) return;
    if (idx >= steps.length) {
      finishTurn();
      return;
    }

    const step = steps[idx];
    const avatarId = step.avatarId || profile?.emotions?.[step.emo]?.avatar_id || 'demo_explain_base';
    seqCounter += 1;

    // Pre-warm the next step's spoken clip while current step plays
    const nextStep = steps[idx + 1];
    if (nextStep?.clip) {
      media.preloadUrls([`${SHOWCASE_BASE_URL}/${nextStep.clip}`]);
    }

    setStatusDisplay(step.emo, avatarId);
    els.latencyBadge.textContent = t('lipSyncTag');
    els.fsmInspector.textContent = `cur=${avatarId} · lipsync=musetalk1.5`;

    if (step.tool) {
      appendMessage('tool', `⏱ ${t('toolStartMsg')}`);
    }

    // Stream text chunks smoothly while the real MuseTalk 1.5 audio+video clip plays
    const expandedChunks = expandStreamChunks(step.chunks);
    const perChunkDelay = Math.max(80, Math.min(180, Math.round(2600 / Math.max(1, expandedChunks.length))));
    let chunkOffset = 60;
    for (const chunk of expandedChunks) {
      chunkOffset += perChunkDelay;
      const fireAt = chunkOffset;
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
        }, fireAt),
      );
    }

    const advanceToNext = () => {
      if (activeTurnId !== turnId) return;
      if (step.tool) {
        const nowStr = new Date().toLocaleTimeString(currentLang === 'en' ? 'en-US' : 'zh-CN');
        appendMessage('tool', `✓ ${t('toolDoneMsg').replace('{time}', nowStr)}`);
      }
      playStep(idx + 1);
    };

    if (step.clip) {
      const clipUrl = `${SHOWCASE_BASE_URL}/${step.clip}`;
      media.playSpokenClip(clipUrl, {
        avatarId,
        onEnded: advanceToNext,
        onError: () => {
          // Graceful fallback to silent 9-state base clip if showcase clip missing
          if (activeTurnId !== turnId) return;
          media.setMockAvatar(avatarId, { immediate: true });
          streamTimers.push(setTimeout(advanceToNext, 4000));
        },
      });
    } else {
      media.setMockAvatar(avatarId, { immediate: true });
      streamTimers.push(setTimeout(advanceToNext, 4000));
    }
  };

  playStep(0);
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

  if (currentLang === 'en') {
    if (matchedEmo === 'thinking') {
      return [
        { tool: 'get_current_time', emo: 'thinking', avatarId: 'demo_thinking', clip: 'en_rehearsal_3_thinking.mp4', chunks: ['[emo:thinking] ⏱️ ', 'Let me check your local clock via a simulated tool call. '] },
        { emo: 'nod', avatarId: 'demo_nod', clip: 'en_quick_nod.mp4', chunks: ['[emo:nod] ✅ ', 'Got it! All set, and every control tag was stripped cleanly mid-stream.'] },
      ];
    }
    if (matchedEmo === 'happy') {
      return [
        { emo: 'happy', avatarId: 'demo_happy', clip: 'en_quick_happy.mp4', chunks: ['[emo:hap', 'py] 😊 ', 'Here is a happy smile! TalkAlive decouples 9-state motion from WebRTC lip-sync so you can try it on CPU and scale to RTX GPU.'] },
      ];
    }
    if (matchedEmo === 'welcome') {
      return [
        { emo: 'welcome', avatarId: 'demo_welcome', clip: 'en_rehearsal_1_welcome.mp4', chunks: ['[emo:welcome] 👋 ', 'Hello! Welcome to the TalkAlive live browser demo.'] },
      ];
    }
    if (matchedEmo === 'nod') {
      return [
        { emo: 'nod', avatarId: 'demo_nod', clip: 'en_quick_nod.mp4', chunks: ['[emo:nod] 👍 ', 'Got it! All set, and every control tag was stripped cleanly mid-stream.'] },
      ];
    }
    return [
      { emo: 'explain', avatarId: 'demo_explain', clip: 'en_quick_explain.mp4', chunks: ['[emo:explain] 💡 ', 'TalkAlive drives 9 natural motion clips with weighted gesture rotation, zero-leak streaming tag stripping, and instant barge-in.'] },
    ];
  }

  if (matchedEmo === 'thinking') {
    return [
      { tool: 'get_current_time', emo: 'thinking', avatarId: 'demo_thinking', clip: 'zh_rehearsal_3_thinking.mp4', chunks: ['[emo:thinking] ⏱️ ', '让我顺便调用工具，帮你核对一下当前时间。'] },
      { emo: 'nod', avatarId: 'demo_nod', clip: 'zh_quick_nod.mp4', chunks: ['[emo:nod] ✅ ', '收到明白！时间已经核对好了，所有控制标签都在流式阶段自动剥离。'] },
    ];
  }
  if (matchedEmo === 'happy') {
    return [
      { emo: 'happy', avatarId: 'demo_happy', clip: 'zh_quick_happy.mp4', chunks: ['[emo:hap', 'py] 😊 ', '太开心啦！TalkAlive 把 9 态动作编排与底层口型推流解耦，浏览器即可零门槛体验，一键就能切到 GPU 25fps 实时口型。'] },
    ];
  }
  if (matchedEmo === 'welcome') {
    return [
      { emo: 'welcome', avatarId: 'demo_welcome', clip: 'zh_rehearsal_1_welcome.mp4', chunks: ['[emo:welcome] 👋 ', '你好！欢迎来到 TalkAlive 在线体验页。'] },
    ];
  }
  if (matchedEmo === 'nod') {
    return [
      { emo: 'nod', avatarId: 'demo_nod', clip: 'zh_quick_nod.mp4', chunks: ['[emo:nod] 👍 ', '收到明白！时间已经核对好了，所有控制标签都在流式阶段自动剥离。'] },
    ];
  }
  return [
    { emo: 'explain', avatarId: 'demo_explain', clip: 'zh_quick_explain.mp4', chunks: ['[emo:explain] 💡 ', 'TalkAlive 用 9 态动作底片配合加权防重手势轮换，每段完整播完尾帧锚点再无缝衔接，同时支持毫秒级打断回待机。'] },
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
  els.latencyBadge.textContent = `${elapsedMs}ms`;
  els.fsmInspector.textContent = `cur=${profile?.idle_avatar_id || 'demo_idle'} · interrupted (${elapsedMs}ms)`;
  setStatusDisplay('neutral', profile?.idle_avatar_id || 'demo_idle');
  appendMessage('interrupt', t('interruptedMsg').replace('{ms}', elapsedMs));
}

function toggleDevDrawer() {
  const willOpen = els.devDrawer.classList.contains('hidden');
  els.devDrawer.classList.toggle('hidden', !willOpen);
  els.devToggleBtn.classList.toggle('open', willOpen);
  els.devToggleBtn.setAttribute('aria-expanded', String(willOpen));
  els.devToggleCaret.textContent = willOpen ? '▴' : '▾';
}

function toggleSound() {
  soundEnabled = !soundEnabled;
  media?.setSoundEnabled(soundEnabled);
  updateSoundButton();
}

async function copyDeployCmd() {
  const cmd = els.deployCmd?.textContent?.trim() || 'docker compose up';
  try {
    await navigator.clipboard.writeText(cmd);
  } catch {
    const ta = document.createElement('textarea');
    ta.value = cmd;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
  }
  els.copyCmdBtn.textContent = t('copiedBtn');
  setTimeout(() => {
    els.copyCmdBtn.textContent = t('copyBtn');
  }, 1600);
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
      const emo = appliedAvatarId === profile?.idle_avatar_id ? 'neutral' : (currentDisplayEmo || snap?.currentEmo || 'neutral');
      els.fsmInspector.textContent = `cur=${appliedAvatarId} · next=${pending}`;
      setStatusDisplay(emo, appliedAvatarId);
    },
  });
  media.setSoundEnabled(soundEnabled);

  controller = new EmotionController(profile, {
    setAvatar: async (avatarId, _opts = {}) => {
      if (media?._isPlayingSpokenClip && !isUserInterrupting && !isManualEmotionPick) {
        return;
      }
      const fromIdle = media.currentAvatarId === profile.idle_avatar_id;
      const shouldSwitchImmediately = isUserInterrupting || isManualEmotionPick || fromIdle;
      media.setMockAvatar(avatarId, { immediate: shouldSwitchImmediately });
    },
    onStateChange: (snap) => {
      if (activeTurnId) return;
      const pending = media?.pendingAvatarId || snap.queuedAvatarId || 'none';
      els.fsmInspector.textContent = `cur=${media?.currentAvatarId || snap.currentAvatarId} · next=${pending}`;
      setStatusDisplay(snap.currentEmo, media?.currentAvatarId || snap.currentAvatarId);
    },
  });

  renderNineStateChips();
  renderEmotionChips();
  media.setMockAvatar(profile.idle_avatar_id, { immediate: true });
  setStatusDisplay('neutral', profile.idle_avatar_id);
  els.latencyBadge.textContent = t('ready');
  preloadLanguageShowcaseClips(currentLang);

  window.__TALKALIVE_DEMO__ = {
    getState: () => {
      const activeVid = media?.activeVideoEl || els.avatarVideo;
      return {
        lang: currentLang,
        soundEnabled,
        playingSpokenClip: Boolean(media?._isPlayingSpokenClip),
        currentAvatarId: media?.currentAvatarId,
        currentEmo: currentDisplayEmo,
        stateCount: Object.keys(manifest?.states || {}).length,
        videoSrc: activeVid?.dataset?.rawSrc || activeVid?.getAttribute('src') || '',
        videoMuted: activeVid?.muted ?? true,
        videoPaused: activeVid?.paused ?? true,
        preloadedClips: media?._blobCache?.size || 0,
        rawStream: els.rawStreamView?.textContent || '',
        cleanStream: els.cleanStreamView?.textContent || '',
        devDrawerOpen: !els.devDrawer.classList.contains('hidden'),
      };
    },
  };
}

els.langZhBtn.onclick = () => applyLanguage('zh');
els.langEnBtn.onclick = () => applyLanguage('en');
els.soundToggleBtn.onclick = toggleSound;
els.devToggleBtn.onclick = toggleDevDrawer;
els.inlineRehearsalBtn.onclick = triggerRehearsal;
els.sendBtn.onclick = () => triggerSend(els.chatInput.value);
els.interruptBtn.onclick = triggerInterrupt;
els.copyCmdBtn.onclick = copyDeployCmd;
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
