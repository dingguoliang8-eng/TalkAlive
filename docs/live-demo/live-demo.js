/**
 * TalkAlive Zero-Backend Static Browser Live Demo (Direction A: Minimal Workbench)
 *
 * Reuses web/emotion-controller.js (EmotionController + EmotionTextFilter)
 * and web/webrtc-client.js (TalkAliveMediaClient) directly against
 * ./config/emotions.default.json and per-avatar manifest.json packs
 * (./assets/demo-avatar, ./assets/demo-avatar-male, ./assets/demo-avatar-3d).
 */

import { EmotionController, EmotionTextFilter } from './web/emotion-controller.js';
import { TalkAliveMediaClient } from './web/webrtc-client.js';

const LANG_STORAGE_KEY = 'talkalive_live_demo_lang';
const AVATAR_STORAGE_KEY = 'talkalive_live_demo_avatar';
const PROFILE_URL = './config/emotions.default.json';

const AVATAR_PRESETS = {
  female: {
    key: 'female',
    track: 'realistic',
    assetBaseUrl: './assets/demo-avatar',
    showcaseBaseUrl: './assets/demo-avatar/showcase',
    manifestUrl: './assets/demo-avatar/manifest.json',
    explainVariants: true,
    voices: {
      zh: 'zh-CN-XiaoxiaoNeural',
      en: 'en-US-AriaNeural',
    },
  },
  male: {
    key: 'male',
    track: 'realistic',
    assetBaseUrl: './assets/demo-avatar-male',
    showcaseBaseUrl: './assets/demo-avatar-male/showcase',
    manifestUrl: './assets/demo-avatar-male/manifest.json',
    explainVariants: true,
    voices: {
      zh: 'zh-CN-YunxiNeural',
      en: 'en-US-GuyNeural',
    },
  },
  '3d': {
    key: '3d',
    track: 'stylized_3d',
    assetBaseUrl: './assets/demo-avatar-3d',
    showcaseBaseUrl: './assets/demo-avatar-3d/showcase',
    manifestUrl: './assets/demo-avatar-3d/manifest.json',
    explainVariants: true,
    voices: {
      zh: 'zh-CN-XiaoyiNeural',
      en: 'en-US-JennyNeural',
    },
  },
};

const EXPLAIN_VARIANT_SEQUENCES = {
  v1: ['explain_base', 'explain_left', 'explain'],
  v2: ['explain_left', 'explain_right', 'explain_base'],
  v3: ['explain_right', 'explain', 'explain_left'],
};
const EXPLAIN_VARIANT_IDS = Object.keys(EXPLAIN_VARIANT_SEQUENCES);
const EXPLAIN_SEGMENT_MS = 4000;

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

const BYOK_PRESETS = {
  openai: { baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
  deepseek: { baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
  openrouter: { baseUrl: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4o-mini' },
  ollama: { baseUrl: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b' },
};

const BYOK_SYSTEM_PROMPTS = {
  zh: [
    '你是 TalkAlive 实时交互数字人助手，请用自然、简洁的中文口语回答用户问题（每次 1~3 句，不要使用 Markdown 列表或 Emoji）。',
    '你必须在每段话开头输出一个动作控制标签，且只能从以下标签中选择：[emo:welcome]、[emo:explain]、[emo:happy]、[emo:nod]、[emo:thinking]、[emo:neutral]。',
    '示例：[emo:happy]太棒了！这个问题我来帮你解答。[emo:explain]你可以先从零显卡模式开始体验。',
  ].join('\n'),
  en: [
    'You are TalkAlive, a real-time interactive digital human assistant. Reply in concise, natural spoken English (1-3 sentences, no Markdown lists or emojis).',
    'Prefix each clause with exactly one motion control tag from: [emo:welcome], [emo:explain], [emo:happy], [emo:nod], [emo:thinking], [emo:neutral].',
    'Example: [emo:happy]Great question! [emo:explain]TalkAlive decouples 9-state motion choreography from real-time lip-sync.',
  ].join('\n'),
};

const I18N = {
  zh: {
    htmlLang: 'zh-CN',
    pageTitle: 'TalkAlive — 开源实时数字人引擎在线体验',
    soundOnTitle: '声音已开启（点击静音）',
    soundOffTitle: '已静音（点击开启声音）',
    langToggleLabel: 'EN',
    langToggleTitle: '切换为英文',
    consoleTitle: '⚙ 设置与开发者透视',
    consoleBtnTitle: '设置与开发者透视',
    consoleCloseLabel: '关闭',
    tabByok: '🔑 BYOK 自由对话',
    tabByokActive: '🟢 BYOK 已启用',
    tabDev: '🛠 开发者透视',
    avatarFemale: '👩 女主播',
    avatarMale: '👨 男主播',
    avatar3d: '🤖 3D 卡通',
    trackRealisticBadge: 'MuseTalk 1.5 · {fps}fps',
    track3dBadge: '免烘焙 3D · {fps}fps · 0 GPU',
    fallbackClipTag: '动作底片模式',
    avatarSwitchError: '切换角色失败',
    avatar3dUnavailable:
      '3D 卡通角色包（assets/demo-avatar-3d/）尚未落盘，当前保持写实主播。运行 scripts/build_stylized_3d_showcase.py 生成后即可一键体验免烘焙 3D 轨。',
    linkRepo: '★ GitHub',
    inlineRehearsal: '✨ 一键完整演示',
    quickHappy: '😊 夸夸',
    quickHappyPrompt: '做个开心的表情，并介绍一下 TalkAlive',
    quickTime: '🕒 查时间',
    quickTimePrompt: '帮我查一下当前时间',
    quickExplain: '💡 聊原理',
    quickExplainPrompt: '讲解一下 TalkAlive 的 9 态动作与打断机制',
    rawLabel: '原始 LLM 流（含 [emo:*] 与 Emoji）',
    cleanLabel: '净化字幕（0 泄漏到字幕 / TTS）',
    nineStateTitle: '9 态底片直切',
    welcomeHtml:
      '点上方「<strong>✨ 一键完整演示</strong>」或直接发消息，随时点「<strong>⏹ 打断</strong>」秒回待机。',
    chatPlaceholder: '输入想说的话，回车发送...',
    sendBtn: '发送',
    interruptBtn: '⏹ 打断',
    deployLabel: '本地运行：',
    copyBtn: '复制',
    copiedBtn: '已复制 ✓',
    rehearsalUserMsg: '演示一下完整的有声口型、表情切换与打断体验',
    toolStartMsg: '正在调用时间工具...',
    toolDoneMsg: '已获取当前时间：{time}',
    interruptedMsg: '⏹ 已打断播报，{ms}ms 秒回待机',
    initError: '演示初始化失败',
    byokDrawerTitle: '纯前端 BYOK 自由对话（浏览器直连 OpenAI 兼容接口）',
    byokBaseUrlLabel: 'Base URL',
    byokModelLabel: 'Model',
    byokApiKeyLabel: 'API Key（本地 Ollama 可留空）',
    byokPrivacyNote: '🔒 API Key 仅存当前页面内存变量，绝不写入 localStorage / Cookie，也不经任何第三方中转。',
    byokApplyBtn: '启用 BYOK',
    byokDisableBtn: '切回预设演练',
    byokEnabledNotice: '🟢 已开启 BYOK 自由对话（{model}），当前所有输入将由浏览器直连你的接口并驱动 9 态动作。',
    byokDisabledNotice: '已切回预设演练模式（零 Key 有声演示）。',
    byokMissingFields: '请先填写 Base URL 与 Model（本地 Ollama 可留空 API Key）。',
    byokChatPlaceholder: 'BYOK 模式（{model}）：自由输入任意问题，回车发送...',
    byokCorsError: '请求被浏览器拦截或网络不可达（常见原因：目标 API 未开启 CORS，或本地 Ollama 未设置 OLLAMA_ORIGINS=*）。建议使用支持浏览器 CORS 的端点（如 OpenRouter / 本地 Ollama）或：',
    byokAuthError: 'API Key 无效或权限不足（HTTP {status}），请检查 Key 与额度，或：',
    byokRateError: '上游接口触发速率限制或额度不足（HTTP 429），请稍后重试，或：',
    byokHttpError: '上游接口返回异常（HTTP {status}：{detail}），请检查 Base URL / Model，或：',
    byokFallbackBtn: '一键切回预设演练',
  },
  en: {
    htmlLang: 'en',
    pageTitle: 'TalkAlive — Open-Source Realtime Avatar Live Demo',
    soundOnTitle: 'Sound on (click to mute)',
    soundOffTitle: 'Muted (click to unmute)',
    langToggleLabel: '中文',
    langToggleTitle: 'Switch to Chinese',
    consoleTitle: '⚙ Settings & Dev Inspector',
    consoleBtnTitle: 'Settings & Dev Inspector',
    consoleCloseLabel: 'Close',
    tabByok: '🔑 BYOK Free Chat',
    tabByokActive: '🟢 BYOK Active',
    tabDev: '🛠 Dev Inspector',
    avatarFemale: '👩 Female',
    avatarMale: '👨 Male',
    avatar3d: '🤖 3D Cartoon',
    trackRealisticBadge: 'MuseTalk 1.5 · {fps}fps',
    track3dBadge: 'Zero-Bake 3D · {fps}fps · 0 GPU',
    fallbackClipTag: 'Motion Clip Mode',
    avatarSwitchError: 'Failed to switch avatar',
    avatar3dUnavailable:
      'The 3D cartoon pack (assets/demo-avatar-3d/) is not bundled yet; staying on the photorealistic anchor. Generate it with scripts/build_stylized_3d_showcase.py to enable the zero-bake 3D track.',
    linkRepo: '★ GitHub',
    inlineRehearsal: '✨ Play Full Demo',
    quickHappy: '😊 Smile',
    quickHappyPrompt: 'Show a happy expression and briefly introduce TalkAlive!',
    quickTime: '🕒 Time',
    quickTimePrompt: 'Let me check the current time right now.',
    quickExplain: '💡 How It Works',
    quickExplainPrompt: 'Explain how TalkAlive 9-state motion and barge-in work.',
    rawLabel: 'Raw LLM Stream ([emo:*] & Emojis)',
    cleanLabel: 'Sanitized Subtitles (0 Tag Leak)',
    nineStateTitle: '9-State Direct Clips',
    welcomeHtml:
      'Click <strong>"✨ Play Full Demo"</strong> or send a message below — hit <strong>"⏹ Interrupt"</strong> anytime to snap back to idle.',
    chatPlaceholder: 'Type a message and press Enter...',
    sendBtn: 'Send',
    interruptBtn: '⏹ Interrupt',
    deployLabel: 'Run locally:',
    copyBtn: 'Copy',
    copiedBtn: 'Copied ✓',
    rehearsalUserMsg: 'Run the full voice, lip-sync, motion, and barge-in demo',
    toolStartMsg: 'Checking local clock...',
    toolDoneMsg: 'Local time: {time}',
    interruptedMsg: '⏹ Interrupted and snapped back to idle in {ms}ms',
    initError: 'Failed to initialize demo',
    byokDrawerTitle: 'Pure-Frontend BYOK Free Chat (Direct Browser Fetch, OpenAI-Compatible)',
    byokBaseUrlLabel: 'Base URL',
    byokModelLabel: 'Model',
    byokApiKeyLabel: 'API Key (optional for local Ollama)',
    byokPrivacyNote: '🔒 API Key stays in memory only — never stored in localStorage/cookies and never proxied through third-party servers.',
    byokApplyBtn: 'Enable BYOK',
    byokDisableBtn: 'Back to Preset Demo',
    byokEnabledNotice: '🟢 BYOK Free Chat enabled ({model}). Messages now stream directly from your endpoint to drive 9-state motions.',
    byokDisabledNotice: 'Switched back to Preset Demo mode (zero-key audiovisual rehearsal).',
    byokMissingFields: 'Please enter both Base URL and Model (API Key is optional for local Ollama).',
    byokChatPlaceholder: 'BYOK mode ({model}): ask anything and press Enter...',
    byokCorsError: 'Request blocked by CORS or network unreachable (common when the endpoint disallows browser origins or local Ollama lacks OLLAMA_ORIGINS=*). Try a CORS-enabled endpoint (e.g. OpenRouter / local Ollama) or:',
    byokAuthError: 'Invalid API Key or unauthorized (HTTP {status}). Check your key/quota, or:',
    byokRateError: 'Upstream rate limit or quota exceeded (HTTP 429). Retry later, or:',
    byokHttpError: 'Upstream error (HTTP {status}: {detail}). Verify Base URL / Model, or:',
    byokFallbackBtn: 'Switch to Preset Demo',
  },
};

const REHEARSAL_SCRIPTS = {
  zh: [
    {
      emo: 'welcome',
      stateKey: 'welcome',
      clip: 'zh_rehearsal_1_welcome.mp4',
      chunks: ['[emo:we', 'lcome] 👋 ', '你好！欢迎来到 ', 'TalkAlive 在线体验页。'],
    },
    {
      emo: 'explain',
      stateKey: 'explain_base',
      explainScenario: 'rehearsal_2_explain',
      clip: 'zh_rehearsal_2_explain.mp4',
      chunks: ['[emo:explain] ✨ ', '不用装环境也不用显卡，', '现在你看到的 9 态动作与真实口型都在实时驱动。'],
    },
    {
      tool: 'get_current_time',
      emo: 'thinking',
      stateKey: 'thinking',
      clip: 'zh_rehearsal_3_thinking.mp4',
      chunks: ['[emo:thinking] 🤔 ', '让我顺便调用工具，帮你核对一下当前时间。'],
    },
    {
      emo: 'nod',
      stateKey: 'nod',
      clip: 'zh_rehearsal_4_nod.mp4',
      chunks: ['[emo:nod] 👍 ', '点右上角「⚙」切到开发者透视可以看到，', '模型输出的控制标签已被完全剥离，字幕零泄漏。'],
    },
    {
      emo: 'happy',
      stateKey: 'happy',
      clip: 'zh_rehearsal_5_happy.mp4',
      chunks: ['[emo:happy] 🎉 ', '演示完成！随时可以输入任何话跟我聊，', '或者在我说话时点「打断」测试毫秒级回待机。'],
    },
  ],
  en: [
    {
      emo: 'welcome',
      stateKey: 'welcome',
      clip: 'en_rehearsal_1_welcome.mp4',
      chunks: ['[emo:we', 'lcome] 👋 ', 'Hello! Welcome to the ', 'TalkAlive live browser demo.'],
    },
    {
      emo: 'explain',
      stateKey: 'explain_base',
      explainScenario: 'rehearsal_2_explain',
      clip: 'en_rehearsal_2_explain.mp4',
      chunks: ['[emo:explain] ✨ ', 'No Python server or GPU needed here — ', '9-state motion and lip-sync run seamlessly.'],
    },
    {
      tool: 'get_current_time',
      emo: 'thinking',
      stateKey: 'thinking',
      clip: 'en_rehearsal_3_thinking.mp4',
      chunks: ['[emo:thinking] 🤔 ', 'Let me check your local clock via a simulated tool call.'],
    },
    {
      emo: 'nod',
      stateKey: 'nod',
      clip: 'en_rehearsal_4_nod.mp4',
      chunks: ['[emo:nod] 👍 ', 'Open ⚙ Dev Inspector anytime to inspect live [emo:*] tag stripping ', 'with zero subtitle leakage.'],
    },
    {
      emo: 'happy',
      stateKey: 'happy',
      clip: 'en_rehearsal_5_happy.mp4',
      chunks: ['[emo:happy] 🎉 ', 'Demo complete! Type anything below to chat, ', 'or hit Interrupt mid-sentence to snap back to idle.'],
    },
  ],
};

const els = {
  avatarFemaleBtn: document.getElementById('avatarFemaleBtn'),
  avatarMaleBtn: document.getElementById('avatarMaleBtn'),
  avatar3dBtn: document.getElementById('avatar3dBtn'),
  soundToggleBtn: document.getElementById('soundToggleBtn'),
  langToggleBtn: document.getElementById('langToggleBtn'),
  consoleToggleBtn: document.getElementById('consoleToggleBtn'),
  linkRepo: document.getElementById('linkRepo'),
  avatarVideo: document.getElementById('avatarVideo'),
  avatarCanvas: document.getElementById('avatarCanvas'),
  emoBadge: document.getElementById('emoBadge'),
  clipBadge: document.getElementById('clipBadge'),
  latencyBadge: document.getElementById('latencyBadge'),
  consoleModal: document.getElementById('consoleModal'),
  consoleModalTitle: document.getElementById('consoleModalTitle'),
  consoleCloseBtn: document.getElementById('consoleCloseBtn'),
  tabByokBtn: document.getElementById('tabByokBtn'),
  tabDevBtn: document.getElementById('tabDevBtn'),
  byokPanel: document.getElementById('byokPanel'),
  devPanel: document.getElementById('devPanel'),
  byokDrawerTitle: document.getElementById('byokDrawerTitle'),
  byokBaseUrlLabel: document.getElementById('byokBaseUrlLabel'),
  byokModelLabel: document.getElementById('byokModelLabel'),
  byokApiKeyLabel: document.getElementById('byokApiKeyLabel'),
  byokBaseUrl: document.getElementById('byokBaseUrl'),
  byokModel: document.getElementById('byokModel'),
  byokApiKey: document.getElementById('byokApiKey'),
  byokPrivacyNote: document.getElementById('byokPrivacyNote'),
  byokApplyBtn: document.getElementById('byokApplyBtn'),
  byokDisableBtn: document.getElementById('byokDisableBtn'),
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
};

function normalizeAvatarKey(raw) {
  const key = String(raw || '').trim().toLowerCase();
  if (key === 'male') return 'male';
  if (key === '3d' || key === 'stylized3d' || key === 'stylized_3d' || key === 'stylized-3d') {
    return '3d';
  }
  return 'female';
}

let currentLang = (() => {
  try {
    return localStorage.getItem(LANG_STORAGE_KEY) === 'en' ? 'en' : 'zh';
  } catch {
    return 'zh';
  }
})();

let currentAvatarKey = (() => {
  try {
    const param = new URLSearchParams(window.location.search).get('avatar');
    if (param) return normalizeAvatarKey(param);
  } catch {
    // ignore URL parsing errors
  }
  try {
    const saved = localStorage.getItem(AVATAR_STORAGE_KEY);
    if (saved) return normalizeAvatarKey(saved);
  } catch {
    // ignore storage errors
  }
  return 'female';
})();

let manifest = null;
let baseProfile = null;
let profile = null;
let media = null;
let controller = null;
const manifestCache = new Map();
let avatarSwitchToken = 0;
let activeTurnId = null;
let streamTimers = [];
let explainStageTimers = [];
let progressTimer = null;
let virtualSamples = 0;
let seqCounter = 0;
let isManualEmotionPick = false;
let isUserInterrupting = false;
let currentDisplayEmo = 'neutral';
let soundEnabled = true;
let activeConsoleTab = 'byok';
const lastExplainVariantByScope = new Map();
let lastExplainVariant = '';

// Pure in-memory BYOK configuration (never persisted to localStorage / sessionStorage / cookies)
const byokState = {
  enabled: false,
  baseUrl: '',
  model: '',
  apiKey: '',
  history: [],
};
let byokAbortController = null;

function getCurrentAvatarPreset(avatarKey = currentAvatarKey) {
  return AVATAR_PRESETS[normalizeAvatarKey(avatarKey)] || AVATAR_PRESETS.female;
}

function formatManifestFps(targetManifest = manifest, fallback = 25) {
  const raw = targetManifest?.fps;
  if (typeof raw === 'number' && Number.isFinite(raw) && raw > 0) {
    return Math.abs(raw - Math.round(raw)) < 1e-3 ? String(Math.round(raw)) : String(Math.round(raw * 10) / 10);
  }
  if (typeof raw === 'string' && raw.trim()) {
    const trimmed = raw.trim();
    if (trimmed.includes('/')) {
      const [n, d] = trimmed.split('/').map(Number);
      if (Number.isFinite(n) && Number.isFinite(d) && n > 0 && d > 0) {
        const val = n / d;
        return Math.abs(val - Math.round(val)) < 1e-3 ? String(Math.round(val)) : String(Math.round(val * 10) / 10);
      }
    }
    const parsed = Number(trimmed);
    if (Number.isFinite(parsed) && parsed > 0) {
      return Math.abs(parsed - Math.round(parsed)) < 1e-3
        ? String(Math.round(parsed))
        : String(Math.round(parsed * 10) / 10);
    }
  }
  return String(fallback);
}

function isStylized3dManifest(targetManifest = manifest, preset = getCurrentAvatarPreset()) {
  return (
    targetManifest?.lip_mode === 'animated_talk' ||
    targetManifest?.lip_sync_required === false ||
    targetManifest?.avatar_style === 'stylized_3d' ||
    preset?.track === 'stylized_3d'
  );
}

function getStageTrackLabel(targetManifest = manifest, preset = getCurrentAvatarPreset()) {
  if (isStylized3dManifest(targetManifest, preset)) {
    const fps = formatManifestFps(targetManifest, 30);
    return t('track3dBadge').replace('{fps}', fps);
  }
  const fps = formatManifestFps(targetManifest, 25);
  return t('trackRealisticBadge').replace('{fps}', fps);
}

function setSpeakingUi(isSpeaking) {
  els.interruptBtn?.classList.toggle('speaking', Boolean(isSpeaking));
}

function getIdleAvatarId() {
  return (
    profile?.idle_avatar_id ||
    manifest?.emotion_slots?.neutral?.primary ||
    manifest?.states?.idle?.avatar_id ||
    'demo_idle'
  );
}

function resolveStateAvatarId(stateKey, fallbackEmo = 'explain') {
  if (stateKey && manifest?.states?.[stateKey]?.avatar_id) {
    return manifest.states[stateKey].avatar_id;
  }
  if (fallbackEmo && manifest?.emotion_slots?.[fallbackEmo]?.primary) {
    return manifest.emotion_slots[fallbackEmo].primary;
  }
  if (fallbackEmo && profile?.emotions?.[fallbackEmo]?.variants?.[0]?.avatar_id) {
    return profile.emotions[fallbackEmo].variants[0].avatar_id;
  }
  return getIdleAvatarId();
}

function buildProfileForManifest(sourceProfile, targetManifest) {
  const next = JSON.parse(JSON.stringify(sourceProfile));
  const idleId =
    targetManifest?.emotion_slots?.neutral?.primary ||
    targetManifest?.states?.idle?.avatar_id ||
    next.idle_avatar_id;
  next.idle_avatar_id = idleId;

  const slots = targetManifest?.emotion_slots || {};
  const states = targetManifest?.states || {};
  for (const [emo, cfg] of Object.entries(next.emotions || {})) {
    const slot = slots[emo];
    const slotVariants = Array.isArray(slot?.variants) ? slot.variants.filter(Boolean) : [];
    const fallbackStateId =
      slot?.primary ||
      slotVariants[0] ||
      states[emo]?.avatar_id ||
      (emo === 'neutral' ? idleId : null);
    if (!Array.isArray(cfg.variants) || !fallbackStateId) continue;
    cfg.variants = cfg.variants.map((variant, idx) => ({
      ...variant,
      avatar_id: slotVariants[idx] || fallbackStateId || variant.avatar_id,
    }));
  }
  return next;
}

function updateAvatarSwitcherUi() {
  const buttons = [
    [els.avatarFemaleBtn, 'female', 'avatarFemale'],
    [els.avatarMaleBtn, 'male', 'avatarMale'],
    [els.avatar3dBtn, '3d', 'avatar3d'],
  ];
  for (const [btn, key, labelKey] of buttons) {
    if (!btn) continue;
    const active = currentAvatarKey === key;
    btn.textContent = t(labelKey);
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', String(active));
  }
}

function updatePackInfo() {
  if (!manifest || !els.packInfo) return;
  const stateCount = Object.keys(manifest.states || {}).length;
  const res = Array.isArray(manifest.resolution) ? `${manifest.resolution[0]}x${manifest.resolution[1]}` : '';
  const preset = getCurrentAvatarPreset();
  const voiceName = preset.voices?.[currentLang] || preset.voices?.zh || '';
  const voicePart = voiceName ? ` · ${voiceName}` : '';
  const fpsStr = formatManifestFps(manifest, isStylized3dManifest(manifest, preset) ? 30 : 25);
  els.packInfo.textContent = `${manifest.avatar_pack || preset.key} · ${stateCount} states · ${res} @ ${fpsStr}fps${voicePart}`;
}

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
  els.soundToggleBtn.textContent = soundEnabled ? '🔊' : '🔇';
  els.soundToggleBtn.title = soundEnabled ? t('soundOnTitle') : t('soundOffTitle');
  els.soundToggleBtn.setAttribute('aria-label', els.soundToggleBtn.title);
  els.soundToggleBtn.classList.toggle('sound-on', soundEnabled);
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

function clearExplainStageTimers() {
  for (const id of explainStageTimers) clearTimeout(id);
  explainStageTimers = [];
}

function clearStreamTimers() {
  for (const id of streamTimers) clearTimeout(id);
  streamTimers = [];
  clearExplainStageTimers();
  if (progressTimer) {
    clearInterval(progressTimer);
    progressTimer = null;
  }
  media?.setSpeaking(false);
  setSpeakingUi(false);
}

function setStatusDisplay(emo, avatarId) {
  currentDisplayEmo = emo || 'neutral';
  if (els.emoBadge) els.emoBadge.textContent = emoStatusLabel(currentDisplayEmo);
  if (els.clipBadge) els.clipBadge.textContent = avatarId;
  if (els.nineStateChips) {
    for (const btn of els.nineStateChips.querySelectorAll('button')) {
      btn.classList.toggle('active', btn.dataset.avatarId === avatarId);
    }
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
  if (!els.nineStateChips) return;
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
      els.latencyBadge.textContent = `${dt}ms · ${getStageTrackLabel()}`;
      els.fsmInspector.textContent = `cur=${entry.avatar_id} · direct=clip`;
      setStatusDisplay(emoGuess, entry.avatar_id);
    };
    els.nineStateChips.appendChild(btn);
  }
  if (media) {
    setStatusDisplay(currentDisplayEmo, media.currentAvatarId);
  }
}

function pickExplainVariant(scenarioKey, avatarKey = currentAvatarKey) {
  const preset = getCurrentAvatarPreset(avatarKey);
  if (!preset.explainVariants) {
    lastExplainVariant = '';
    return null;
  }
  const scope = `${preset.key}:${scenarioKey}`;
  const prev = lastExplainVariantByScope.get(scope) || '';
  const candidates = EXPLAIN_VARIANT_IDS.filter((id) => id !== prev);
  const pool = candidates.length > 0 ? candidates : EXPLAIN_VARIANT_IDS;
  const picked = pool[Math.floor(Math.random() * pool.length)];
  lastExplainVariantByScope.set(scope, picked);
  lastExplainVariant = picked;
  return picked;
}

function resolveTurnSteps(steps, lang = currentLang, avatarKey = currentAvatarKey) {
  const prefix = lang === 'en' ? 'en' : 'zh';
  return steps.map((step) => {
    if (!step?.explainScenario) return { ...step };
    const variantId = pickExplainVariant(step.explainScenario, avatarKey);
    if (!variantId) {
      return {
        ...step,
        clip: `${prefix}_${step.explainScenario}.mp4`,
        explainVariant: '',
        explainStates: null,
      };
    }
    const explainStates = EXPLAIN_VARIANT_SEQUENCES[variantId];
    return {
      ...step,
      stateKey: explainStates[0],
      clip: `${prefix}_${step.explainScenario}_${variantId}.mp4`,
      explainVariant: variantId,
      explainStates,
    };
  });
}

function getShowcaseClipsForLanguage(lang, avatarKey = currentAvatarKey) {
  const prefix = lang === 'en' ? 'en' : 'zh';
  const preset = getCurrentAvatarPreset(avatarKey);
  const files = [
    `${prefix}_rehearsal_1_welcome.mp4`,
    `${prefix}_rehearsal_3_thinking.mp4`,
    `${prefix}_rehearsal_4_nod.mp4`,
    `${prefix}_rehearsal_5_happy.mp4`,
    `${prefix}_quick_happy.mp4`,
    `${prefix}_quick_nod.mp4`,
  ];
  if (preset.explainVariants) {
    for (const variantId of EXPLAIN_VARIANT_IDS) {
      files.push(`${prefix}_rehearsal_2_explain_${variantId}.mp4`);
      files.push(`${prefix}_quick_explain_${variantId}.mp4`);
    }
  } else {
    files.push(`${prefix}_rehearsal_2_explain.mp4`);
    files.push(`${prefix}_quick_explain.mp4`);
  }
  return files;
}

function preloadLanguageShowcaseClips(lang) {
  if (!media || !manifest) return;
  const showcaseBaseUrl = getCurrentAvatarPreset().showcaseBaseUrl;
  const files = getShowcaseClipsForLanguage(lang, currentAvatarKey);
  media.preloadUrls(files.map((f) => `${showcaseBaseUrl}/${f}`));
}

function setConsoleTab(tabKey) {
  activeConsoleTab = tabKey === 'dev' ? 'dev' : 'byok';
  const isByok = activeConsoleTab === 'byok';
  els.tabByokBtn?.classList.toggle('active', isByok);
  els.tabByokBtn?.setAttribute('aria-selected', String(isByok));
  els.tabDevBtn?.classList.toggle('active', !isByok);
  els.tabDevBtn?.setAttribute('aria-selected', String(!isByok));
  els.byokPanel?.classList.toggle('hidden', !isByok);
  els.devPanel?.classList.toggle('hidden', isByok);
}

function openConsoleModal(tabKey = activeConsoleTab) {
  setConsoleTab(tabKey);
  els.consoleModal?.classList.remove('hidden');
  els.consoleToggleBtn?.setAttribute('aria-expanded', 'true');
}

function closeConsoleModal() {
  els.consoleModal?.classList.add('hidden');
  els.consoleToggleBtn?.setAttribute('aria-expanded', 'false');
}

function toggleConsoleModal() {
  if (!els.consoleModal) return;
  if (els.consoleModal.classList.contains('hidden')) {
    openConsoleModal(activeConsoleTab);
  } else {
    closeConsoleModal();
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
  updateSoundButton();
  updateAvatarSwitcherUi();
  if (els.langToggleBtn) {
    els.langToggleBtn.textContent = d.langToggleLabel;
    els.langToggleBtn.title = d.langToggleTitle;
  }
  if (els.consoleToggleBtn) {
    els.consoleToggleBtn.title = d.consoleBtnTitle;
    els.consoleToggleBtn.setAttribute('aria-label', d.consoleBtnTitle);
  }
  if (els.consoleModalTitle) els.consoleModalTitle.textContent = d.consoleTitle;
  if (els.consoleCloseBtn) els.consoleCloseBtn.setAttribute('aria-label', d.consoleCloseLabel);
  if (els.tabByokBtn) els.tabByokBtn.textContent = byokState.enabled ? d.tabByokActive : d.tabByok;
  if (els.tabDevBtn) els.tabDevBtn.textContent = d.tabDev;
  if (els.linkRepo) els.linkRepo.textContent = d.linkRepo;
  if (els.inlineRehearsalBtn) els.inlineRehearsalBtn.textContent = d.inlineRehearsal;
  if (els.quickHappyBtn) {
    els.quickHappyBtn.textContent = d.quickHappy;
    els.quickHappyBtn.dataset.prompt = d.quickHappyPrompt;
  }
  if (els.quickTimeBtn) {
    els.quickTimeBtn.textContent = d.quickTime;
    els.quickTimeBtn.dataset.prompt = d.quickTimePrompt;
  }
  if (els.quickExplainBtn) {
    els.quickExplainBtn.textContent = d.quickExplain;
    els.quickExplainBtn.dataset.prompt = d.quickExplainPrompt;
  }
  if (els.rawLabel) els.rawLabel.textContent = d.rawLabel;
  if (els.cleanLabel) els.cleanLabel.textContent = d.cleanLabel;
  if (els.nineStateTitle) els.nineStateTitle.textContent = d.nineStateTitle;
  if (els.welcomeNotice) els.welcomeNotice.innerHTML = d.welcomeHtml;
  if (els.chatInput) {
    els.chatInput.placeholder = byokState.enabled
      ? d.byokChatPlaceholder.replace('{model}', byokState.model || 'LLM')
      : d.chatPlaceholder;
  }
  if (els.sendBtn) els.sendBtn.textContent = d.sendBtn;
  if (els.interruptBtn) els.interruptBtn.textContent = d.interruptBtn;
  if (els.deployLabel) els.deployLabel.textContent = d.deployLabel;
  if (els.copyCmdBtn) els.copyCmdBtn.textContent = d.copyBtn;
  if (els.byokDrawerTitle) els.byokDrawerTitle.textContent = d.byokDrawerTitle;
  if (els.byokBaseUrlLabel) els.byokBaseUrlLabel.textContent = d.byokBaseUrlLabel;
  if (els.byokModelLabel) els.byokModelLabel.textContent = d.byokModelLabel;
  if (els.byokApiKeyLabel) els.byokApiKeyLabel.textContent = d.byokApiKeyLabel;
  if (els.byokPrivacyNote) els.byokPrivacyNote.textContent = d.byokPrivacyNote;
  if (els.byokApplyBtn) els.byokApplyBtn.textContent = d.byokApplyBtn;
  if (els.byokDisableBtn) els.byokDisableBtn.textContent = d.byokDisableBtn;

  media?.setLang(currentLang);
  updatePackInfo();
  if (manifest) renderNineStateChips();
  preloadLanguageShowcaseClips(currentLang);
  if (els.emoBadge) els.emoBadge.textContent = emoStatusLabel(currentDisplayEmo);
  if (!activeTurnId && els.latencyBadge) {
    els.latencyBadge.textContent = getStageTrackLabel();
  }
}

function startVirtualPlayback(turnId) {
  if (progressTimer) clearInterval(progressTimer);
  virtualSamples = 0;
  media.setSpeaking(true);
  setSpeakingUi(true);
  progressTimer = setInterval(() => {
    if (!controller || activeTurnId !== turnId) return;
    virtualSamples += 1600;
    controller.progress(turnId, virtualSamples);
  }, 100);
}

function runSimulatedTurn(userText, rawSteps) {
  clearStreamTimers();
  const steps = resolveTurnSteps(rawSteps, currentLang, currentAvatarKey);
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
    els.latencyBadge.textContent = getStageTrackLabel();
    els.fsmInspector.textContent = `cur=${profile.idle_avatar_id} · next=none`;
  };

  const playStep = (idx) => {
    if (activeTurnId !== turnId) return;
    if (idx >= steps.length) {
      finishTurn();
      return;
    }

    const step = steps[idx];
    clearExplainStageTimers();
    const explainStates = Array.isArray(step.explainStates) && step.explainStates.length > 0 ? step.explainStates : null;
    const avatarId = step.avatarId || resolveStateAvatarId(explainStates ? explainStates[0] : step.stateKey, step.emo);
    const showcaseBaseUrl = getCurrentAvatarPreset().showcaseBaseUrl;
    const engineTag = isStylized3dManifest() ? 'animated_talk' : 'musetalk1.5';
    seqCounter += 1;

    const nextStep = steps[idx + 1];
    if (nextStep?.clip) {
      media.preloadUrls([`${showcaseBaseUrl}/${nextStep.clip}`]);
    }

    const applyExplainStage = (stageIdx) => {
      const stageStateKey = explainStates[stageIdx];
      const stageAvatarId = resolveStateAvatarId(stageStateKey, step.emo);
      setStatusDisplay(step.emo, stageAvatarId);
      els.fsmInspector.textContent = `cur=${stageAvatarId} · variant=${step.explainVariant} (${stageIdx + 1}/${explainStates.length}) · mode=${engineTag}`;
    };

    if (explainStates) {
      applyExplainStage(0);
    } else {
      setStatusDisplay(step.emo, avatarId);
      els.fsmInspector.textContent = `cur=${avatarId} · mode=${engineTag}`;
    }
    els.latencyBadge.textContent = getStageTrackLabel();

    if (step.tool) {
      appendMessage('tool', `⏱ ${t('toolStartMsg')}`);
    }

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

    let stepAdvanced = false;
    const advanceToNext = () => {
      if (stepAdvanced || activeTurnId !== turnId) return;
      stepAdvanced = true;
      clearExplainStageTimers();
      if (step.tool) {
        const nowStr = new Date().toLocaleTimeString(currentLang === 'en' ? 'en-US' : 'zh-CN');
        appendMessage('tool', `✓ ${t('toolDoneMsg').replace('{time}', nowStr)}`);
      }
      playStep(idx + 1);
    };

    let fallbackTriggered = false;
    const fallbackToBaseClip = () => {
      if (fallbackTriggered || stepAdvanced || activeTurnId !== turnId) return;
      fallbackTriggered = true;
      clearExplainStageTimers();
      els.latencyBadge.textContent = t('fallbackClipTag');
      els.fsmInspector.textContent = `cur=${avatarId} · fallback=base_clip`;
      media.setMockAvatar(avatarId, { immediate: true });
      streamTimers.push(setTimeout(advanceToNext, 4000));
    };

    if (explainStates) {
      for (let stageIdx = 1; stageIdx < explainStates.length; stageIdx += 1) {
        const timerId = setTimeout(() => {
          if (activeTurnId !== turnId || stepAdvanced || fallbackTriggered) return;
          applyExplainStage(stageIdx);
        }, stageIdx * EXPLAIN_SEGMENT_MS);
        explainStageTimers.push(timerId);
      }
    }

    if (step.clip) {
      const clipUrl = `${showcaseBaseUrl}/${step.clip}`;
      media.playSpokenClip(clipUrl, {
        avatarId,
        onEnded: advanceToNext,
        onError: fallbackToBaseClip,
      });
    } else {
      fallbackToBaseClip();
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
        { tool: 'get_current_time', emo: 'thinking', stateKey: 'thinking', clip: 'en_rehearsal_3_thinking.mp4', chunks: ['[emo:thinking] ⏱️ ', 'Let me check your local clock via a simulated tool call. '] },
        { emo: 'nod', stateKey: 'nod', clip: 'en_quick_nod.mp4', chunks: ['[emo:nod] ✅ ', 'Got it! All set, and every control tag was stripped cleanly mid-stream.'] },
      ];
    }
    if (matchedEmo === 'happy') {
      return [
        { emo: 'happy', stateKey: 'happy', clip: 'en_quick_happy.mp4', chunks: ['[emo:hap', 'py] 😊 ', 'Here is a happy smile! TalkAlive decouples 9-state motion from WebRTC lip-sync so you can try it on CPU and scale to RTX GPU.'] },
      ];
    }
    if (matchedEmo === 'welcome') {
      return [
        { emo: 'welcome', stateKey: 'welcome', clip: 'en_rehearsal_1_welcome.mp4', chunks: ['[emo:welcome] 👋 ', 'Hello! Welcome to the TalkAlive live browser demo.'] },
      ];
    }
    if (matchedEmo === 'nod') {
      return [
        { emo: 'nod', stateKey: 'nod', clip: 'en_quick_nod.mp4', chunks: ['[emo:nod] 👍 ', 'Got it! All set, and every control tag was stripped cleanly mid-stream.'] },
      ];
    }
    return [
      { emo: 'explain', stateKey: 'explain', explainScenario: 'quick_explain', clip: 'en_quick_explain.mp4', chunks: ['[emo:explain] 💡 ', 'TalkAlive drives 9 natural motion clips with weighted gesture rotation, zero-leak streaming tag stripping, and instant barge-in.'] },
    ];
  }

  if (matchedEmo === 'thinking') {
    return [
      { tool: 'get_current_time', emo: 'thinking', stateKey: 'thinking', clip: 'zh_rehearsal_3_thinking.mp4', chunks: ['[emo:thinking] ⏱️ ', '让我顺便调用工具，帮你核对一下当前时间。'] },
      { emo: 'nod', stateKey: 'nod', clip: 'zh_quick_nod.mp4', chunks: ['[emo:nod] ✅ ', '收到明白！时间已经核对好了，所有控制标签都在流式阶段自动剥离。'] },
    ];
  }
  if (matchedEmo === 'happy') {
    return [
      { emo: 'happy', stateKey: 'happy', clip: 'zh_quick_happy.mp4', chunks: ['[emo:hap', 'py] 😊 ', '太开心啦！TalkAlive 把 9 态动作编排与底层口型推流解耦，浏览器即可零门槛体验，一键就能切到 GPU 实时口型。'] },
    ];
  }
  if (matchedEmo === 'welcome') {
    return [
      { emo: 'welcome', stateKey: 'welcome', clip: 'zh_rehearsal_1_welcome.mp4', chunks: ['[emo:welcome] 👋 ', '你好！欢迎来到 TalkAlive 在线体验页。'] },
    ];
  }
  if (matchedEmo === 'nod') {
    return [
      { emo: 'nod', stateKey: 'nod', clip: 'zh_quick_nod.mp4', chunks: ['[emo:nod] 👍 ', '收到明白！时间已经核对好了，所有控制标签都在流式阶段自动剥离。'] },
    ];
  }
  return [
    { emo: 'explain', stateKey: 'explain', explainScenario: 'quick_explain', clip: 'zh_quick_explain.mp4', chunks: ['[emo:explain] 💡 ', 'TalkAlive 用 9 态动作底片配合加权防重手势轮换，每段完整播完尾帧锚点再无缝衔接，同时支持毫秒级打断回待机。'] },
  ];
}

function triggerRehearsal() {
  if (byokAbortController) {
    byokAbortController.abort();
    byokAbortController = null;
  }
  const script = REHEARSAL_SCRIPTS[currentLang] || REHEARSAL_SCRIPTS.zh;
  runSimulatedTurn(t('rehearsalUserMsg'), script);
}

function resolveEmotionAlias(rawEmo) {
  const key = String(rawEmo || '').trim().toLowerCase();
  if (!key || !profile?.emotions) return null;
  if (Object.hasOwn(profile.emotions, key)) return key;
  for (const [emo, cfg] of Object.entries(profile.emotions)) {
    if (Array.isArray(cfg.aliases) && cfg.aliases.includes(key)) return emo;
  }
  return null;
}

function appendByokErrorWithFallback(messageText) {
  const row = document.createElement('div');
  row.className = 'msg-row interrupt';
  const bubble = document.createElement('div');
  bubble.className = 'bubble interrupt';
  const textSpan = document.createElement('span');
  textSpan.textContent = messageText;
  bubble.appendChild(textSpan);
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'btn-inline-fallback';
  btn.textContent = t('byokFallbackBtn');
  btn.onclick = () => disableByokMode({ notify: true });
  bubble.appendChild(btn);
  row.appendChild(bubble);
  els.chatLog.appendChild(row);
  els.chatLog.scrollTop = els.chatLog.scrollHeight;
}

function updateByokUi() {
  els.consoleToggleBtn?.classList.toggle('byok-active', byokState.enabled);
  if (els.tabByokBtn) {
    els.tabByokBtn.textContent = byokState.enabled ? t('tabByokActive') : t('tabByok');
  }
  if (els.chatInput) {
    els.chatInput.placeholder = byokState.enabled
      ? t('byokChatPlaceholder').replace('{model}', byokState.model || 'LLM')
      : t('chatPlaceholder');
  }
}

function applyByokPreset(presetKey) {
  const preset = BYOK_PRESETS[presetKey];
  if (!preset) return;
  els.byokBaseUrl.value = preset.baseUrl;
  els.byokModel.value = preset.model;
  if (presetKey === 'ollama') {
    els.byokApiKey.value = '';
  }
}

function enableByokMode() {
  const baseUrl = (els.byokBaseUrl.value || '').trim().replace(/\/+$/, '');
  const model = (els.byokModel.value || '').trim();
  const apiKey = (els.byokApiKey.value || '').trim();
  if (!baseUrl || !model) {
    appendMessage('interrupt', t('byokMissingFields'));
    return;
  }
  byokState.enabled = true;
  byokState.baseUrl = baseUrl;
  byokState.model = model;
  byokState.apiKey = apiKey;
  byokState.history = [];
  updateByokUi();
  closeConsoleModal();
  appendMessage('tool', t('byokEnabledNotice').replace('{model}', model));
}

function disableByokMode({ notify = true } = {}) {
  if (byokAbortController) {
    byokAbortController.abort();
    byokAbortController = null;
  }
  byokState.enabled = false;
  byokState.apiKey = '';
  byokState.history = [];
  if (els.byokApiKey) els.byokApiKey.value = '';
  updateByokUi();
  closeConsoleModal();
  if (notify) {
    appendMessage('tool', t('byokDisabledNotice'));
  }
}

function buildChatCompletionsUrl(baseUrl) {
  const trimmed = String(baseUrl || '').trim().replace(/\/+$/, '');
  if (/\/chat\/completions$/i.test(trimmed)) return trimmed;
  return `${trimmed}/chat/completions`;
}

async function runByokTurn(userText) {
  if (byokAbortController) {
    byokAbortController.abort();
    byokAbortController = null;
  }
  clearStreamTimers();
  const turnId = `byok-${Date.now()}`;
  activeTurnId = turnId;
  const abortCtrl = new AbortController();
  byokAbortController = abortCtrl;

  controller.begin(turnId);
  appendMessage('user', userText);

  const filter = new EmotionTextFilter();
  let rawAcc = '';
  let cleanAcc = '';
  let processedTagCount = 0;
  let firstTokenAt = 0;
  const startedAt = performance.now();

  els.rawStreamView.textContent = '';
  els.cleanStreamView.textContent = '';
  els.strippedCount.textContent = 'stripped: 0 tags';
  els.leakCheckBadge.textContent = 'leak: 0';
  els.latencyBadge.textContent = 'BYOK…';

  const assistantSpan = appendMessage('assistant', '', 'BYOK');
  startVirtualPlayback(turnId);

  const systemPrompt = BYOK_SYSTEM_PROMPTS[currentLang] || BYOK_SYSTEM_PROMPTS.zh;
  const messages = [
    { role: 'system', content: systemPrompt },
    ...byokState.history.slice(-16),
    { role: 'user', content: userText },
  ];

  const headers = { 'Content-Type': 'application/json' };
  if (byokState.apiKey) {
    headers.Authorization = `Bearer ${byokState.apiKey}`;
  }

  const handleDelta = (deltaText) => {
    if (!deltaText || activeTurnId !== turnId) return;
    if (!firstTokenAt) {
      firstTokenAt = performance.now();
      els.latencyBadge.textContent = `${Math.round(firstTokenAt - startedAt)}ms · BYOK`;
    }
    rawAcc += deltaText;
    const allTags = [...rawAcc.matchAll(/[\[(]emo:([^\[\]()\r\n]+)[\])]/gi)];
    if (allTags.length > processedTagCount) {
      for (let i = processedTagCount; i < allTags.length; i += 1) {
        const resolved = resolveEmotionAlias(allTags[i][1]);
        if (resolved) {
          seqCounter += 1;
          controller.emotion({ turn_id: turnId, seq: seqCounter, emo: resolved });
          setStatusDisplay(resolved, controller.snapshot().currentAvatarId);
        }
      }
      processedTagCount = allTags.length;
    }

    const clean = filter.feed(deltaText, { final: false });
    cleanAcc += clean;
    const leaked = /\[emo:/i.test(cleanAcc) ? 1 : 0;
    els.rawStreamView.textContent = rawAcc;
    els.cleanStreamView.textContent = cleanAcc;
    els.strippedCount.textContent = `stripped: ${processedTagCount} tags`;
    els.leakCheckBadge.textContent = `leak: ${leaked}`;
    assistantSpan.textContent = cleanAcc;
    controller.updateText(turnId, cleanAcc);
    els.chatLog.scrollTop = els.chatLog.scrollHeight;
  };

  try {
    const resp = await fetch(buildChatCompletionsUrl(byokState.baseUrl), {
      method: 'POST',
      headers,
      body: JSON.stringify({
        model: byokState.model,
        messages,
        stream: true,
      }),
      signal: abortCtrl.signal,
    });

    if (!resp.ok) {
      let detail = resp.statusText || '';
      try {
        const errJson = await resp.json();
        detail = errJson?.error?.message || errJson?.detail || detail;
      } catch {
        // ignore non-json error body
      }
      clearStreamTimers();
      activeTurnId = null;
      controller.ended(turnId);
      els.latencyBadge.textContent = getStageTrackLabel();
      if (resp.status === 401 || resp.status === 403) {
        appendByokErrorWithFallback(t('byokAuthError').replace('{status}', String(resp.status)));
      } else if (resp.status === 429) {
        appendByokErrorWithFallback(t('byokRateError'));
      } else {
        appendByokErrorWithFallback(
          t('byokHttpError').replace('{status}', String(resp.status)).replace('{detail}', detail || 'error'),
        );
      }
      return;
    }

    const contentType = resp.headers.get('content-type') || '';
    if (contentType.includes('application/json') || !resp.body) {
      const data = await resp.json();
      const content = data?.choices?.[0]?.message?.content || '';
      handleDelta(content);
    } else {
      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let sseBuffer = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        if (activeTurnId !== turnId) {
          reader.cancel().catch(() => {});
          return;
        }
        sseBuffer += decoder.decode(value, { stream: true });
        const lines = sseBuffer.split(/\r?\n/);
        sseBuffer = lines.pop() || '';
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line.startsWith('data:')) continue;
          const payload = line.slice(5).trim();
          if (!payload || payload === '[DONE]') continue;
          try {
            const parsed = JSON.parse(payload);
            const delta = parsed?.choices?.[0]?.delta?.content ?? parsed?.choices?.[0]?.message?.content ?? '';
            if (delta) handleDelta(delta);
          } catch {
            // ignore incomplete/keep-alive frames
          }
        }
      }
    }

    if (activeTurnId !== turnId) return;
    const tail = filter.feed('', { final: true });
    if (tail) {
      cleanAcc += tail;
      els.cleanStreamView.textContent = cleanAcc;
      assistantSpan.textContent = cleanAcc;
    }
    if (cleanAcc.trim()) {
      byokState.history.push({ role: 'user', content: userText });
      byokState.history.push({ role: 'assistant', content: cleanAcc.trim() });
      if (byokState.history.length > 20) {
        byokState.history = byokState.history.slice(-20);
      }
    }
    clearStreamTimers();
    activeTurnId = null;
    controller.ended(turnId);
    els.latencyBadge.textContent = getStageTrackLabel();
  } catch (err) {
    if (err?.name === 'AbortError') {
      return;
    }
    clearStreamTimers();
    activeTurnId = null;
    controller.interrupt(turnId, { hard: true });
    media?.setMockAvatar(profile.idle_avatar_id, { immediate: true });
    setStatusDisplay('neutral', profile.idle_avatar_id);
    els.latencyBadge.textContent = getStageTrackLabel();
    appendByokErrorWithFallback(t('byokCorsError'));
  } finally {
    if (byokAbortController === abortCtrl) {
      byokAbortController = null;
    }
  }
}

function triggerSend(text) {
  const clean = text.trim();
  if (!clean) return;
  els.chatInput.value = '';
  if (byokState.enabled) {
    void runByokTurn(clean);
    return;
  }
  runSimulatedTurn(clean, matchLocalReply(clean));
}

function stopActiveTurn({ snapToIdle = false } = {}) {
  const prevTurn = activeTurnId;
  if (byokAbortController) {
    byokAbortController.abort();
    byokAbortController = null;
  }
  clearStreamTimers();
  activeTurnId = null;
  isUserInterrupting = true;
  try {
    controller?.interrupt(prevTurn, { hard: true });
    if (snapToIdle && media && profile) {
      media.setMockAvatar(getIdleAvatarId(), { immediate: true });
    }
  } finally {
    isUserInterrupting = false;
  }
}

function triggerInterrupt() {
  const t0 = performance.now();
  stopActiveTurn({ snapToIdle: true });
  const idleId = getIdleAvatarId();
  const elapsedMs = Math.max(0.1, performance.now() - t0).toFixed(1);
  els.latencyBadge.textContent = `${elapsedMs}ms · ${getStageTrackLabel()}`;
  els.fsmInspector.textContent = `cur=${idleId} · interrupted (${elapsedMs}ms)`;
  setStatusDisplay('neutral', idleId);
  appendMessage('interrupt', t('interruptedMsg').replace('{ms}', elapsedMs));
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

async function loadManifestForAvatar(avatarKey) {
  const preset = getCurrentAvatarPreset(avatarKey);
  if (manifestCache.has(preset.key)) {
    return manifestCache.get(preset.key);
  }
  const resp = await fetch(preset.manifestUrl);
  if (!resp.ok) {
    const err = new Error(`manifest.json HTTP ${resp.status} (${preset.key})`);
    err.status = resp.status;
    err.avatarKey = preset.key;
    throw err;
  }
  const data = await resp.json();
  manifestCache.set(preset.key, data);
  return data;
}

function createEmotionController(activeProfile) {
  return new EmotionController(activeProfile, {
    setAvatar: async (avatarId, _opts = {}) => {
      if (media?._isPlayingSpokenClip && !isUserInterrupting && !isManualEmotionPick) {
        return;
      }
      const fromIdle = media.currentAvatarId === getIdleAvatarId();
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
}

async function switchAvatar(avatarKey, { persist = true } = {}) {
  const targetKey = normalizeAvatarKey(avatarKey);
  if (targetKey === currentAvatarKey && manifest && media && controller) {
    updateAvatarSwitcherUi();
    return;
  }

  const switchSeq = ++avatarSwitchToken;
  const prevKey = currentAvatarKey;

  stopActiveTurn({ snapToIdle: false });

  try {
    const nextManifest = await loadManifestForAvatar(targetKey);
    if (switchSeq !== avatarSwitchToken) return;

    currentAvatarKey = targetKey;
    if (persist) {
      try {
        localStorage.setItem(AVATAR_STORAGE_KEY, currentAvatarKey);
      } catch {
        // ignore storage errors
      }
    }

    const preset = getCurrentAvatarPreset(currentAvatarKey);
    manifest = nextManifest;
    profile = buildProfileForManifest(baseProfile, manifest);

    controller?.dispose();
    controller = createEmotionController(profile);

    if (typeof media.setManifest === 'function') {
      media.setManifest(manifest, preset.assetBaseUrl);
    } else {
      media.manifest = manifest;
      media.assetBaseUrl = preset.assetBaseUrl;
      media._preloadAllClips();
    }

    updateAvatarSwitcherUi();
    updatePackInfo();
    renderNineStateChips();
    preloadLanguageShowcaseClips(currentLang);

    const idleId = getIdleAvatarId();
    media.setMockAvatar(idleId, { immediate: true });
    setStatusDisplay('neutral', idleId);
    els.latencyBadge.textContent = getStageTrackLabel();
    els.fsmInspector.textContent = `cur=${idleId} · next=none`;
  } catch (err) {
    if (switchSeq !== avatarSwitchToken) return;
    currentAvatarKey = prevKey;
    updateAvatarSwitcherUi();
    if (targetKey === '3d') {
      appendMessage('tool', t('avatar3dUnavailable'));
    } else {
      appendMessage('interrupt', `${t('avatarSwitchError')}: ${err.message}`);
    }
  }
}

async function bootstrap() {
  applyLanguage(currentLang);

  const initialPreset = getCurrentAvatarPreset(currentAvatarKey);
  let manifestData;
  let fellBackFrom3d = false;
  const profileRespPromise = fetch(PROFILE_URL);
  try {
    manifestData = await loadManifestForAvatar(initialPreset.key);
  } catch (err) {
    if (initialPreset.key === '3d') {
      fellBackFrom3d = true;
      currentAvatarKey = 'female';
      manifestData = await loadManifestForAvatar('female');
    } else {
      throw err;
    }
  }
  const profileResp = await profileRespPromise;
  if (!profileResp.ok) throw new Error(`emotions.default.json HTTP ${profileResp.status}`);

  manifest = manifestData;
  const emotionsCfg = await profileResp.json();
  const defaultProfileName = emotionsCfg.default_profile || 'demo_9state';
  baseProfile = emotionsCfg.profiles[defaultProfileName];
  profile = buildProfileForManifest(baseProfile, manifest);

  const activePreset = getCurrentAvatarPreset(currentAvatarKey);
  updateAvatarSwitcherUi();
  updatePackInfo();

  media = new TalkAliveMediaClient({
    videoEl: els.avatarVideo,
    canvasEl: els.avatarCanvas,
    manifest,
    lang: currentLang,
    assetBaseUrl: activePreset.assetBaseUrl,
    onAvatarApplied: (appliedAvatarId) => {
      const snap = controller?.snapshot();
      const pending = media?.pendingAvatarId || snap?.queuedAvatarId || 'none';
      const emo = appliedAvatarId === getIdleAvatarId() ? 'neutral' : (currentDisplayEmo || snap?.currentEmo || 'neutral');
      els.fsmInspector.textContent = `cur=${appliedAvatarId} · next=${pending}`;
      setStatusDisplay(emo, appliedAvatarId);
    },
  });
  media.setSoundEnabled(soundEnabled);

  controller = createEmotionController(profile);

  renderNineStateChips();
  const idleId = getIdleAvatarId();
  media.setMockAvatar(idleId, { immediate: true });
  setStatusDisplay('neutral', idleId);
  els.latencyBadge.textContent = getStageTrackLabel();
  preloadLanguageShowcaseClips(currentLang);
  if (fellBackFrom3d) {
    appendMessage('tool', t('avatar3dUnavailable'));
  }

  window.__TALKALIVE_DEMO__ = {
    switchAvatar: (key) => switchAvatar(key),
    openConsole: (tab) => openConsoleModal(tab),
    closeConsole: () => closeConsoleModal(),
    getState: () => {
      const activeVid = media?.activeVideoEl || els.avatarVideo;
      const preset = getCurrentAvatarPreset();
      return {
        lang: currentLang,
        avatarKey: currentAvatarKey,
        track: isStylized3dManifest(manifest, preset) ? 'stylized_3d' : 'realistic',
        manifestFps: formatManifestFps(manifest, isStylized3dManifest(manifest, preset) ? 30 : 25),
        stageTrackLabel: els.latencyBadge?.textContent || '',
        avatarPack: manifest?.avatar_pack || '',
        assetBaseUrl: preset.assetBaseUrl,
        showcaseBaseUrl: preset.showcaseBaseUrl,
        soundEnabled,
        playingSpokenClip: Boolean(media?._isPlayingSpokenClip),
        currentAvatarId: media?.currentAvatarId,
        currentEmo: currentDisplayEmo,
        explainVariantsEnabled: Boolean(preset.explainVariants),
        lastExplainVariant,
        stateCount: Object.keys(manifest?.states || {}).length,
        videoSrc: activeVid?.dataset?.rawSrc || activeVid?.getAttribute('src') || '',
        videoMuted: activeVid?.muted ?? true,
        videoPaused: activeVid?.paused ?? true,
        preloadedClips: media?._blobCache?.size || 0,
        rawStream: els.rawStreamView?.textContent || '',
        cleanStream: els.cleanStreamView?.textContent || '',
        consoleOpen: !els.consoleModal?.classList.contains('hidden'),
        consoleTab: activeConsoleTab,
        byokEnabled: byokState.enabled,
      };
    },
  };
}

if (els.avatarFemaleBtn) els.avatarFemaleBtn.onclick = () => void switchAvatar('female');
if (els.avatarMaleBtn) els.avatarMaleBtn.onclick = () => void switchAvatar('male');
if (els.avatar3dBtn) els.avatar3dBtn.onclick = () => void switchAvatar('3d');
if (els.langToggleBtn) els.langToggleBtn.onclick = () => applyLanguage(currentLang === 'zh' ? 'en' : 'zh');
if (els.soundToggleBtn) els.soundToggleBtn.onclick = toggleSound;
if (els.consoleToggleBtn) els.consoleToggleBtn.onclick = toggleConsoleModal;
if (els.consoleCloseBtn) els.consoleCloseBtn.onclick = closeConsoleModal;
if (els.consoleModal) {
  els.consoleModal.addEventListener('click', (e) => {
    if (e.target === els.consoleModal) closeConsoleModal();
  });
}
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && els.consoleModal && !els.consoleModal.classList.contains('hidden')) {
    closeConsoleModal();
  }
});
if (els.tabByokBtn) els.tabByokBtn.onclick = () => setConsoleTab('byok');
if (els.tabDevBtn) els.tabDevBtn.onclick = () => setConsoleTab('dev');
if (els.byokApplyBtn) els.byokApplyBtn.onclick = enableByokMode;
if (els.byokDisableBtn) els.byokDisableBtn.onclick = () => disableByokMode({ notify: true });
for (const btn of document.querySelectorAll('.btn-preset')) {
  btn.onclick = () => applyByokPreset(btn.dataset.preset);
}
if (els.inlineRehearsalBtn) els.inlineRehearsalBtn.onclick = triggerRehearsal;
if (els.sendBtn) els.sendBtn.onclick = () => triggerSend(els.chatInput.value);
if (els.interruptBtn) els.interruptBtn.onclick = triggerInterrupt;
if (els.copyCmdBtn) els.copyCmdBtn.onclick = copyDeployCmd;
if (els.chatInput) {
  els.chatInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      triggerSend(els.chatInput.value);
    }
  });
}

for (const btn of [els.quickHappyBtn, els.quickTimeBtn, els.quickExplainBtn]) {
  if (btn) btn.onclick = () => triggerSend(btn.dataset.prompt || '');
}

bootstrap().catch((err) => {
  if (els.latencyBadge) els.latencyBadge.textContent = 'error';
  appendMessage('interrupt', `${t('initError')}: ${err.message}`);
});
