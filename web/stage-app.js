/**
 * TalkAlive Stage Console (/) — Extracted ES Module (?v=43).
 * Preserves v31 voiced showcase demos (both Mock and GPU/WebRTC live overlay),
 * real-time WebGL2 chroma key preview, role switcher, ?role= deep links,
 * explicit stop/interrupt, new chat context reset, non-invasive EN seed localization,
 * and v35 WebRTC/WS keepalive + visibilitychange GPU yield & auto-recovery.
 */

import { EmotionController, EmotionTextFilter } from './emotion-controller.js?v=43';
import { TalkAliveMediaClient } from './webrtc-client.js?v=43';
import { formatIceDiagnosticCopy, formatWeakNetworkText } from './ice-diagnostics.js';
import { ChromaKeyCompositor } from './chroma-key.js?v=43';
import {
  BackgroundCarouselController,
  DEFAULT_BG_CAROUSEL_INTERVAL_MS,
  ORIGINAL_BG_ID,
} from './bg-carousel.js?v=43';
import {
  StageKeepaliveController,
  WEBRTC_DISCONNECTED_GRACE_MS,
} from './stage-keepalive.js?v=43';
import {
  applySurfaceModeDocumentClasses,
  parseStageSurfaceMode,
} from './stage-modes.js?v=43';
import {
  StagePostMessageBridge,
  createEmbedBootstrapRunner,
} from './stage-bridge.js?v=43';
import {
  KioskController,
  KIOSK_COUNTDOWN_WARN_S,
  mountKioskChrome,
} from './stage-kiosk.js?v=43';
import {
  getAvatarPosterUrl,
  getVoiceDisplayLabel,
} from '/admin/static/api.js?v=43';
import { localizeSeedText } from '/admin/static/views/shared.js?v=43';

const LANG_STORAGE_KEY = 'talkalive_lang';
const EMO_LABELS = {
  zh: {
    neutral: '待机',
    idle: '待机',
    welcome: '欢迎',
    explain: '讲解',
    nod: '认可',
    happy: '开心',
    thinking: '思考',
  },
  en: {
    neutral: 'Idle',
    idle: 'Idle',
    welcome: 'Welcome',
    explain: 'Speaking',
    nod: 'Nodding',
    happy: 'Happy',
    thinking: 'Thinking',
  },
};

const I18N = {
  zh: {
    htmlLang: 'zh-CN',
    pageTitle: 'TalkAlive — 开源实时数字人引擎',
    tagline: 'Talk with Real Motion · 实时数字人引擎',
    studioAdminLink: '管理后台',
    modeMockDefault: '演练模式',
    modeGpuDefault: '实时连接',
    modeGpuConnecting: '连接中…',
    modeGpuReconnecting: '重连中',
    modeGpuPausedBg: '已暂停（后台）',
    modeGpuPausedBgHint: '切回前台将自动恢复实时连接',
    modeGpuDisconnected: '已断开',
    modeGpuReconnectCta: '连接已断开 · 点击重连',
    modeReadyText: 'LLM 与实时对话链路已就绪。',
    connConnecting: '连接中',
    connConnected: '已连接',
    connDisconnected: '已断开',
    connError: '连接异常',
    connInitFailed: '初始化失败',
    noKeyText: '尚未配置 LLM 模型 · 可前往后台配置或启动本地演练。',
    noKeyAdminLink: '前往配置 →',
    rehearsalBannerBtn: '启动本地演练',
    welcomeTitlePrefix: '你好，我是',
    welcomeSubDefault: '点选下方场景卡片，或直接输入文字开始实时对话。',
    quickHappyTitle: '做个开心表情',
    quickHappyDesc: '微笑动作与简短自我介绍',
    quickHappyPrompt: '做个开心的表情，并介绍一下 TalkAlive',
    quickShowcaseTitle: '演示产品介绍',
    quickShowcaseDesc: '一键运行本地九态动作演练',
    quickTimeTitle: '查一下当前时间',
    quickTimeDesc: '演示思考态与内置工具调用',
    quickTimePrompt: '帮我查一下当前时间',
    quickSearchTitle: '查一下今天 AI 热点',
    quickSearchDesc: '演示思考态、联网搜索胶囊与富文本排版',
    quickSearchPrompt: '帮我联网查一下今天最新的 AI 热点新闻，简要总结 3 条',
    asrOffTitle: 'ASR 语音识别尚未开启，点击前往配置',
    asrToastText: '尚未启用 ASR 语音识别',
    asrToastLink: '前往配置 →',
    asrReadyTitle: '点击开始录音，再次点击停止并自动转写发送',
    asrRecordingTitle: '录音中… 点击停止录音并发送到语音识别',
    asrTranscribingTitle: '转写中… 正在识别语音，请稍候',
    asrUnsupported: '当前浏览器不支持麦克风录音（MediaRecorder 不可用）。',
    asrPermissionDenied: '无法访问麦克风，请检查浏览器录音权限。',
    asrEmpty: '未识别到有效语音，请重试。',
    asrDecodeFailed: '录音音频解码失败，无法转换为 16kHz PCM，请重试或改用文字输入。',
    asrFailedPrefix: '语音识别失败',
    chatPlaceholder: '输入消息，回车发送...',
    sendTitle: '发送',
    interruptTitle: '停止说话 / 打断',
    interruptLabel: '停止',
    newChatLabel: '新对话',
    newChatTitle: '清空当前对话并重置上下文',
    muteTitle: '静音 / 开启语音',
    switchTitle: '切换角色',
    switchRolesHead: '切换角色',
    switchRolesEmpty: '暂无可用角色',
    stageBgBtnText: '换背景',
    stageBgAutoBtn: '自动轮播 5 背景',
    stageBgAutoBtnActive: '轮播中 · 停止',
    stageBgAutoBtnTitle: '在原画面与前 5 张背景间自动轮换（仅当前会话预览，不写库）',
    stageBgOriginalLabel: '原画面',
    stageBgEmptyHint: '暂无可轮播的背景图',
    stageBgBtnCyclingPrefix: '轮播中',
    rehearsalUserMsg: '（本地演练：展示九态动作 + 工具思考切换）',
    autoplayMutedNotice: '浏览器限制自动出声，已静音播放；点击右上角音量键可开启声音。',
    showcaseTimePrefix: '当前时间：',
    interruptedNotice: '⏹ 已停止播报并回到待机',
    toolRunningSearch: '正在联网搜索…',
    toolRunningSearchQ: '正在联网搜索「{q}」…',
    toolRunningWeather: '正在查询天气…',
    toolRunningWeatherQ: '正在查询「{q}」天气…',
    toolRunningNews: '正在获取最新新闻…',
    toolRunningTime: '正在查询时间…',
    toolRunningGeneric: '正在调用工具…',
    toolDoneSearch: '✓ 已联网搜索',
    toolDoneWeather: '✓ 已查天气',
    toolDoneNews: '✓ 已获取新闻',
    toolDoneTime: '✓ 已查询时间',
    toolDoneGeneric: '✓ 已完成工具调用',
    toolFailFallback: '查询未返回，已直接回答',
    genericError: '发生错误',
    workerFallbackPrefix: '无法连接 GPU 推理 Worker',
    workerFallbackSuffix: '，已自动回落到演练模式。',
    initFailedPrefix: '初始化失败',
  },
  en: {
    htmlLang: 'en',
    pageTitle: 'TalkAlive — Open-Source Real-Time Digital Human Runtime',
    tagline: 'Talk with Real Motion · Digital Human Runtime',
    studioAdminLink: 'Studio',
    modeMockDefault: 'Rehearsal',
    modeGpuDefault: 'Live',
    modeGpuConnecting: 'Connecting…',
    modeGpuReconnecting: 'Reconnecting',
    modeGpuPausedBg: 'Paused (bg)',
    modeGpuPausedBgHint: 'Auto-reconnects when tab is active',
    modeGpuDisconnected: 'Disconnected',
    modeGpuReconnectCta: 'Disconnected · Retry',
    modeReadyText: 'LLM and real-time pipeline are ready.',
    connConnecting: 'Connecting',
    connConnected: 'Connected',
    connDisconnected: 'Disconnected',
    connError: 'Conn Error',
    connInitFailed: 'Init Failed',
    noKeyText: 'No LLM configured yet · Set up in Studio or run local rehearsal.',
    noKeyAdminLink: 'Configure →',
    rehearsalBannerBtn: 'Start Rehearsal',
    welcomeTitlePrefix: 'Hi, I am ',
    welcomeSubDefault: 'Pick a prompt card below or type a message to start.',
    quickHappyTitle: 'Happy Expression',
    quickHappyDesc: 'Smile and briefly introduce TalkAlive',
    quickHappyPrompt: 'Show a happy expression and briefly introduce TalkAlive in English.',
    quickShowcaseTitle: 'Product Demo',
    quickShowcaseDesc: 'Run local multi-state motion rehearsal',
    quickTimeTitle: 'Check Current Time',
    quickTimeDesc: 'Demo thinking pose & tool call',
    quickTimePrompt: 'What is the current time?',
    quickSearchTitle: "Today's AI Headlines",
    quickSearchDesc: 'Demo thinking pose, web search pill & rich text',
    quickSearchPrompt: "Search the web for today's top AI headlines and summarize 3 highlights.",
    asrOffTitle: 'ASR is disabled — click to configure in Studio',
    asrToastText: 'ASR speech recognition is not enabled yet',
    asrToastLink: 'Configure →',
    asrReadyTitle: 'Click to record voice, click again to stop and send',
    asrRecordingTitle: 'Recording… click to stop recording and transcribe',
    asrTranscribingTitle: 'Transcribing speech…',
    asrUnsupported: 'Microphone recording (MediaRecorder) is not supported in this browser.',
    asrPermissionDenied: 'Microphone access denied. Please allow microphone permissions.',
    asrEmpty: 'No speech recognized. Please try again.',
    asrDecodeFailed: 'Failed to decode recorded audio to 16kHz PCM. Please retry or use text chat.',
    asrFailedPrefix: 'Speech transcription failed',
    chatPlaceholder: 'Type a message and press Enter...',
    sendTitle: 'Send',
    interruptTitle: 'Stop / Interrupt',
    interruptLabel: 'Stop',
    newChatLabel: 'New Chat',
    newChatTitle: 'Clear chat and reset session context',
    muteTitle: 'Mute / Unmute TTS',
    switchTitle: 'Switch Role',
    switchRolesHead: 'Switch Role',
    switchRolesEmpty: 'No roles available',
    stageBgBtnText: 'Background',
    stageBgAutoBtn: 'Auto-Cycle 5 BGs',
    stageBgAutoBtnActive: 'Cycling · Stop',
    stageBgAutoBtnTitle: 'Auto-cycle Original and top 5 backgrounds (session preview only)',
    stageBgOriginalLabel: 'Original',
    stageBgEmptyHint: 'No backgrounds available to cycle',
    stageBgBtnCyclingPrefix: 'Auto',
    rehearsalUserMsg: '(Local rehearsal: multi-state emotions + tool thinking cue)',
    autoplayMutedNotice: 'Browser blocked autoplay audio — playing muted. Click the sound button to unmute.',
    showcaseTimePrefix: 'Current time: ',
    interruptedNotice: '⏹ Stopped playback and snapped back to idle',
    toolRunningSearch: 'Searching the web…',
    toolRunningSearchQ: 'Searching “{q}”…',
    toolRunningWeather: 'Checking weather…',
    toolRunningWeatherQ: 'Checking weather for “{q}”…',
    toolRunningNews: 'Fetching latest news…',
    toolRunningTime: 'Checking current time…',
    toolRunningGeneric: 'Running tool…',
    toolDoneSearch: '✓ Searched web',
    toolDoneWeather: '✓ Weather checked',
    toolDoneNews: '✓ News fetched',
    toolDoneTime: '✓ Time checked',
    toolDoneGeneric: '✓ Tool completed',
    toolFailFallback: 'Lookup unavailable, answering directly',
    genericError: 'An error occurred',
    workerFallbackPrefix: 'Cannot connect to GPU Worker',
    workerFallbackSuffix: '; fell back to rehearsal mode.',
    initFailedPrefix: 'Initialization failed',
  },
};

const surfaceMode = parseStageSurfaceMode(window.location?.search || '', window.location?.hash || '');
applySurfaceModeDocumentClasses(document, surfaceMode);

let embedSessionToken = (surfaceMode.obs && !surfaceMode.parentOrigin) ? (surfaceMode.initialToken || '') : '';
let bridge = null;
let kioskCtrl = null;
let kioskChrome = null;
let obsWarnTimer = null;
let awaitingEmbedToken = false;
let embedBootstrapInFlight = false;
let pendingBootstrapRetry = false;

if (surfaceMode.hadQueryToken) {
  try {
    const clean = new URL(window.location.href);
    clean.searchParams.delete('token');
    clean.searchParams.delete('session_token');
    window.history?.replaceState?.(null, '', clean.pathname + clean.search + clean.hash);
  } catch {
    // ignore history restrictions
  }
}

if (surfaceMode.kiosk) {
  // Security & UI red line: zero /admin DOM elements in Kiosk mode
  document.querySelector('.test-header')?.remove();
  for (const id of ['studioAdminLink', 'noKeyAdminLink', 'asrToastLink', 'stageBgConfigLink', 'stageSwitchBtn', 'stageBgWrap']) {
    document.getElementById(id)?.remove();
  }
  const syncPortrait = () => {
    document.body.classList.toggle('is-portrait', window.innerHeight > window.innerWidth);
  };
  syncPortrait();
  window.addEventListener('resize', syncPortrait);
} else if (!surfaceMode.showHeader) {
  document.querySelector('.test-header')?.classList.add('hidden');
}

function getRuntimeAuthHeaders(extra = {}) {
  const hdrs = {
    'X-TalkAlive-Surface': surfaceMode.mode,
    ...extra,
  };
  if (surfaceMode.enableBridge && surfaceMode.parentOrigin) {
    hdrs['X-TalkAlive-Embed-Origin'] = surfaceMode.parentOrigin;
  }
  if (embedSessionToken) {
    hdrs.Authorization = `Bearer ${embedSessionToken}`;
  }
  return hdrs;
}

const bootstrapRunner = createEmbedBootstrapRunner({
  run: async () => {
    embedBootstrapInFlight = true;
    try {
      await bootstrap();
    } finally {
      embedBootstrapInFlight = false;
      pendingBootstrapRetry = bootstrapRunner.hasPendingRetry();
    }
  },
  hasSession: () => Boolean(sessionId),
  onError: (err) => {
    setConnection(false, 'connInitFailed');
    appendMessage('error', `${t('initFailedPrefix')}: ${err.message}`);
  },
});

function retryEmbedBootstrap() {
  if (sessionId) return Promise.resolve();
  awaitingEmbedToken = false;
  if (bootstrapRunner.isInFlight()) {
    pendingBootstrapRetry = true;
  }
  return bootstrapRunner.requestRetry();
}

function showObsNonGreenWarning() {
  if (!surfaceMode.forceTransparent) return;
  bridge?.emit('embed.warning', { code: 'avatar_not_green_screen' });
  let pill = document.getElementById('taObsWarnPill');
  if (!pill) {
    pill = document.createElement('div');
    pill.id = 'taObsWarnPill';
    pill.className = 'ta-obs-warn-pill';
    els.stageFrame?.appendChild(pill);
  }
  pill.textContent = currentLang === 'en'
    ? 'Avatar is not green-screen; stage container stays transparent.'
    : '当前形象非绿幕底片，仅透明化舞台背景';
  pill.classList.remove('hidden');
  if (obsWarnTimer) clearTimeout(obsWarnTimer);
  obsWarnTimer = setTimeout(() => pill?.classList.add('hidden'), 5000);
}

const els = {
  taglineBadge: document.getElementById('taglineBadge'),
  runtimeModeTopBadge: document.getElementById('runtimeModeTopBadge'),
  runtimeModeTopDot: document.getElementById('runtimeModeTopDot'),
  runtimeModeTopText: document.getElementById('runtimeModeTopText'),
  modePopover: document.getElementById('modePopover'),
  modeReadyBody: document.getElementById('modeReadyBody'),
  modeReadyText: document.getElementById('modeReadyText'),
  studioAdminLink: document.getElementById('studioAdminLink'),
  langZhBtn: document.getElementById('langZhBtn'),
  langEnBtn: document.getElementById('langEnBtn'),
  connDot: document.getElementById('connDot'),
  connIndicator: document.getElementById('connIndicator'),
  connText: document.getElementById('connText'),
  noKeyBanner: document.getElementById('noKeyBanner'),
  noKeyText: document.getElementById('noKeyText'),
  noKeyAdminLink: document.getElementById('noKeyAdminLink'),
  rehearsalBannerBtn: document.getElementById('rehearsalBannerBtn'),
  stageFrame: document.getElementById('stageFrame'),
  stageBgLayer: document.getElementById('stageBgLayer'),
  stageBgSlotA: document.querySelector('[data-stage-bg-slot="a"]'),
  stageBgSlotB: document.querySelector('[data-stage-bg-slot="b"]'),
  stagePoster: document.getElementById('stagePoster'),
  avatarVideo: document.getElementById('avatarVideo'),
  avatarCanvas: document.getElementById('avatarCanvas'),
  chromaCanvas: document.getElementById('chromaCanvas'),
  stageBgWrap: document.getElementById('stageBgWrap'),
  stageBgBtn: document.getElementById('stageBgBtn'),
  stageBgBtnText: document.getElementById('stageBgBtnText'),
  stageBgStrip: document.getElementById('stageBgStrip'),
  stageBgAutoBtn: document.getElementById('stageBgAutoBtn'),
  stageBgAutoBtnText: document.getElementById('stageBgAutoBtnText'),
  stageBgAutoStatus: document.getElementById('stageBgAutoStatus'),
  stageBgStripRow: document.getElementById('stageBgStripRow'),
  stageBgStripHint: document.getElementById('stageBgStripHint'),
  stageBgConfigLink: document.getElementById('stageBgConfigLink'),
  stageMuteBtn: document.getElementById('stageMuteBtn'),
  muteIconOn: document.getElementById('muteIconOn'),
  muteIconOff: document.getElementById('muteIconOff'),
  stageSwitchBtn: document.getElementById('stageSwitchBtn'),
  stageSwitchMenu: document.getElementById('stageSwitchMenu'),
  nameplateRole: document.getElementById('nameplateRole'),
  nameplateVoice: document.getElementById('nameplateVoice'),
  nameplateEmo: document.getElementById('nameplateEmo'),
  nameplateEmoDot: document.getElementById('nameplateEmoDot'),
  stageReconnectPill: document.getElementById('stageReconnectPill'),
  stageReconnectText: document.getElementById('stageReconnectText'),
  stageWeakNetBanner: document.getElementById('stageWeakNetBanner'),
  stageWeakNetText: document.getElementById('stageWeakNetText'),
  stageIceDiagCard: document.getElementById('stageIceDiagCard'),
  stageIceDiagCode: document.getElementById('stageIceDiagCode'),
  stageIceDiagTitle: document.getElementById('stageIceDiagTitle'),
  stageIceDiagSummary: document.getElementById('stageIceDiagSummary'),
  stageIceDiagHint: document.getElementById('stageIceDiagHint'),
  stageIceResumeBtn: document.getElementById('stageIceResumeBtn'),
  stageIceFallbackBtn: document.getElementById('stageIceFallbackBtn'),
  stageIceDismissBtn: document.getElementById('stageIceDismissBtn'),
  chatPanel: document.getElementById('chatPanel'),
  chatTopBar: document.getElementById('chatTopBar'),
  chatTopRole: document.getElementById('chatTopRole'),
  newChatBtn: document.getElementById('newChatBtn'),
  newChatBtnText: document.getElementById('newChatBtnText'),
  welcomeStage: document.getElementById('welcomeStage'),
  welcomeTitle: document.getElementById('welcomeTitle'),
  welcomeNotice: document.getElementById('welcomeNotice'),
  quickPromptHappy: document.getElementById('quickPromptHappy'),
  quickPromptShowcase: document.getElementById('quickPromptShowcase'),
  quickPromptTime: document.getElementById('quickPromptTime'),
  chatLog: document.getElementById('chatLog'),
  composerCapsule: document.getElementById('composerCapsule'),
  chatInput: document.getElementById('chatInput'),
  sendBtn: document.getElementById('sendBtn'),
  interruptBtn: document.getElementById('interruptBtn'),
  interruptBtnText: document.getElementById('interruptBtnText'),
  micBtn: document.getElementById('micBtn'),
  micSlashLine: document.getElementById('micSlashLine'),
  asrToast: document.getElementById('asrToast'),
  asrToastText: document.getElementById('asrToastText'),
  asrToastLink: document.getElementById('asrToastLink'),
};

let currentLang = (() => {
  try {
    return localStorage.getItem(LANG_STORAGE_KEY) === 'en' ? 'en' : 'zh';
  } catch {
    return 'zh';
  }
})();
let connStateKey = 'connConnecting';
let connIsOk = false;
let asrActive = false;
let micState = 'idle';
let mediaRecorder = null;
let micStream = null;
let recordedChunks = [];

let sessionId = null;
let ws = null;
let baseProfile = null;
let demoAvatars = {};
let currentAvatarKey = 'female';
let studioRoles = [];
let currentRoleId = '';
let runtimeModeInfo = null;
let activeLipsyncBackend = 'mock';
let gpuLipsyncBackend = '';
let userForcedMock = false;
let activeTtsProvider = 'edge_tts';
let activeTtsVoice = '';
let toolsEnabled = false;
let hasLlmKey = false;
let currentEmo = 'neutral';
let isGenerating = false;
let asrToastTimer = null;

let controller = null;
let media = null;
let keepalive = null;
let activeTurnId = null;
let activeBubble = null;
let activeBubbleRawText = '';
let activeBubbleNeedsBreak = false;
let activeTextFilter = null;
let progressTimer = null;
let virtualSamples = 0;
let ttsEnabled = true;
let wsReconnectTimer = null;
let wsReconnectAttempt = 0;
let wsShouldReconnect = true;
let showcaseToken = 0;
let showcaseTimer = null;
let isShowcasePlaying = false;
let showcaseMutedNotified = false;
let activeIceDiag = null;
let activeWeakNetState = null;

function renderIceDiagnosticCard(diag) {
  activeIceDiag = diag || null;
  if (!els.stageIceDiagCard) return;
  if (!activeIceDiag) {
    els.stageIceDiagCard.classList.add('hidden');
    return;
  }
  const copy = formatIceDiagnosticCopy(activeIceDiag, currentLang);
  if (!copy) return;
  if (els.stageIceDiagCode) els.stageIceDiagCode.textContent = copy.code;
  if (els.stageIceDiagTitle) els.stageIceDiagTitle.textContent = copy.title;
  if (els.stageIceDiagSummary) els.stageIceDiagSummary.textContent = copy.summary;
  if (els.stageIceDiagHint) els.stageIceDiagHint.textContent = copy.actionHint;
  if (els.stageIceResumeBtn) els.stageIceResumeBtn.textContent = copy.resumeLabel;
  if (els.stageIceFallbackBtn) els.stageIceFallbackBtn.textContent = copy.fallbackLabel;
  els.stageIceDiagCard.classList.remove('hidden');
}

function renderWeakNetBanner(state) {
  activeWeakNetState = state?.active ? state : null;
  if (!els.stageWeakNetBanner) return;
  if (!activeWeakNetState) {
    els.stageWeakNetBanner.classList.add('hidden');
    return;
  }
  if (els.stageWeakNetText) {
    els.stageWeakNetText.textContent = formatWeakNetworkText(activeWeakNetState, currentLang);
  }
  els.stageWeakNetBanner.classList.remove('hidden');
}

function isZeroBakeAvatar(manifestOrKey) {
  const m = typeof manifestOrKey === 'string' ? demoAvatars?.[manifestOrKey] : manifestOrKey;
  if (!m || typeof m !== 'object') return false;
  return m.lip_sync_required === false
    || m.lip_mode === 'animated_talk'
    || m.avatar_style === 'stylized_3d';
}

function isServerGpuCapable() {
  return Boolean(runtimeModeInfo?.mode === 'gpu' && !userForcedMock);
}

function isGpuWebRTCMode() {
  return Boolean(isServerGpuCapable() && !isZeroBakeAvatar(currentAvatarKey));
}

function t(key) {
  return (I18N[currentLang] || I18N.zh)[key] || key;
}

function getDisplayRoleName(role) {
  const raw = role?.name || (currentLang === 'en' ? 'Default Assistant' : '默认助手');
  return localizeSeedText(raw, currentLang);
}

function getDisplayRoleOpening(role) {
  const raw = String(role?.opening_line || '').trim();
  if (!raw) return t('welcomeSubDefault');
  return localizeSeedText(raw, currentLang);
}

function resolveFriendlyVoiceName(role) {
  if (!ttsEnabled || activeTtsProvider === 'off') {
    return currentLang === 'en' ? 'Muted' : '静音';
  }
  const roleProv = String(role?.tts_provider || '').trim();
  const roleVoice = String(role?.provider_voice || '').trim();
  const useRuntimeVoice = Boolean(activeTtsVoice && (!roleVoice || (activeTtsProvider && roleProv && roleProv !== activeTtsProvider)));
  const voiceTarget = useRuntimeVoice
    ? { provider_voice: activeTtsVoice }
    : (roleVoice ? { provider_voice: roleVoice, display_name: role?.voice_name || '' } : { provider_voice: activeTtsVoice || 'zh-CN-XiaoxiaoNeural' });
  const friendly = getVoiceDisplayLabel(voiceTarget, currentLang);
  return String(friendly || '').split('·')[0].trim() || (currentLang === 'en' ? 'Xiaoxiao' : '晓晓');
}

function setGenerating(active) {
  isGenerating = Boolean(active);
  els.composerCapsule?.classList.toggle('is-generating', isGenerating);
  els.sendBtn?.classList.toggle('hidden', isGenerating);
  els.interruptBtn?.classList.toggle('hidden', !isGenerating);
}

function enterChatMode() {
  els.welcomeStage?.classList.add('hidden');
  els.chatLog?.classList.remove('hidden');
  els.chatTopBar?.classList.remove('hidden');
  els.chatPanel?.classList.add('is-chatting');
}

function exitChatMode() {
  els.chatLog?.classList.add('hidden');
  els.chatTopBar?.classList.add('hidden');
  els.welcomeStage?.classList.remove('hidden');
  els.chatPanel?.classList.remove('is-chatting');
}

function showAsrToast() {
  if (!els.asrToast) return;
  els.asrToast.classList.remove('hidden');
  if (asrToastTimer) clearTimeout(asrToastTimer);
  asrToastTimer = setTimeout(() => {
    els.asrToast.classList.add('hidden');
  }, 3600);
}

function syncNameplate() {
  const role = studioRoles.find((r) => r.id === currentRoleId);
  const roleName = getDisplayRoleName(role);
  const voiceLabel = resolveFriendlyVoiceName(role);
  const emoDict = EMO_LABELS[currentLang] || EMO_LABELS.zh;
  const emoText = emoDict[currentEmo] || currentEmo;
  if (els.nameplateRole) els.nameplateRole.textContent = roleName;
  if (els.nameplateVoice) els.nameplateVoice.textContent = voiceLabel;
  if (els.nameplateEmo) els.nameplateEmo.textContent = emoText;
  if (els.chatTopRole) els.chatTopRole.textContent = roleName;
  if (els.nameplateEmoDot) {
    els.nameplateEmoDot.className = `nameplate-dot is-${currentEmo === 'happy' ? 'happy' : currentEmo === 'thinking' ? 'think' : currentEmo === 'explain' || currentEmo === 'welcome' ? 'speak' : 'idle'}`;
  }
  if (els.welcomeTitle) {
    els.welcomeTitle.textContent = `${t('welcomeTitlePrefix')}${roleName}`;
  }
  if (els.welcomeNotice) {
    els.welcomeNotice.textContent = getDisplayRoleOpening(role);
  }
}

function syncQuickPromptCards() {
  const dict = I18N[currentLang] || I18N.zh;
  const activeRole = studioRoles.find((r) => r.id === currentRoleId);
  const customPrompts = Array.isArray(activeRole?.quick_prompts)
    ? activeRole.quick_prompts.filter((x) => String(x || '').trim()).slice(0, 3)
    : [];
  const promptGrid = document.getElementById('promptCards');
  if (promptGrid && customPrompts.length > 0) {
    promptGrid.innerHTML = customPrompts.map((p) => {
      const safe = String(p).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
      return `<button type="button" class="prompt-card quick-prompt ${surfaceMode.kiosk ? 'ta-kiosk-prompt-card' : ''}" data-prompt="${safe}"><span class="prompt-card-title">${safe}</span></button>`;
    }).join('');
    promptGrid.querySelectorAll('.quick-prompt').forEach((btn) => {
      btn.onclick = () => sendChat(btn.dataset.prompt || '');
    });
    return;
  }
  if (els.quickPromptHappy) {
    els.quickPromptHappy.dataset.promptKey = 'happy';
    els.quickPromptHappy.dataset.prompt = dict.quickHappyPrompt;
    const tt = els.quickPromptHappy.querySelector('.prompt-card-title');
    const dd = els.quickPromptHappy.querySelector('.prompt-card-desc');
    if (tt) tt.textContent = dict.quickHappyTitle;
    if (dd) dd.textContent = dict.quickHappyDesc;
  }
  if (els.quickPromptShowcase) {
    const tt = els.quickPromptShowcase.querySelector('.prompt-card-title');
    const dd = els.quickPromptShowcase.querySelector('.prompt-card-desc');
    if (tt) tt.textContent = dict.quickShowcaseTitle;
    if (dd) dd.textContent = dict.quickShowcaseDesc;
  }
  if (els.quickPromptTime) {
    const useLiveSearch = Boolean(hasLlmKey && toolsEnabled);
    els.quickPromptTime.dataset.promptKey = useLiveSearch ? 'search' : 'time';
    els.quickPromptTime.dataset.prompt = useLiveSearch ? dict.quickSearchPrompt : dict.quickTimePrompt;
    const tt = els.quickPromptTime.querySelector('.prompt-card-title');
    const dd = els.quickPromptTime.querySelector('.prompt-card-desc');
    if (tt) tt.textContent = useLiveSearch ? dict.quickSearchTitle : dict.quickTimeTitle;
    if (dd) dd.textContent = useLiveSearch ? dict.quickSearchDesc : dict.quickTimeDesc;
  }
}

function syncStagePoster(avatarKey) {
  const manifest = demoAvatars[avatarKey];
  const url = getAvatarPosterUrl({ avatar_key: avatarKey, manifest });
  if (url && els.stagePoster) {
    els.stagePoster.src = url;
    els.stagePoster.classList.remove('hidden');
    if (els.avatarVideo) els.avatarVideo.poster = url;
  }
}

function syncMuteIcon() {
  if (els.muteIconOn) els.muteIconOn.classList.toggle('hidden', !ttsEnabled);
  if (els.muteIconOff) els.muteIconOff.classList.toggle('hidden', ttsEnabled);
  els.stageMuteBtn?.classList.toggle('is-muted', !ttsEnabled);
  media?.setSoundEnabled(ttsEnabled);
  syncNameplate();
}

function syncModePopoverContent() {
  if (!els.noKeyBanner || !els.modeReadyBody) return;
  els.noKeyBanner.classList.toggle('hidden', Boolean(hasLlmKey));
  els.modeReadyBody.classList.toggle('hidden', !hasLlmKey);
  syncQuickPromptCards();
}

function closeModePopover() {
  els.modePopover?.classList.add('hidden');
  els.runtimeModeTopBadge?.setAttribute('aria-expanded', 'false');
}

function closeSwitchMenu() {
  els.stageSwitchMenu?.classList.add('hidden');
  els.stageSwitchBtn?.setAttribute('aria-expanded', 'false');
}

function applyLanguage(lang) {
  currentLang = lang === 'en' ? 'en' : 'zh';
  try {
    localStorage.setItem(LANG_STORAGE_KEY, currentLang);
  } catch {
    // ignore storage restrictions
  }
  const dict = I18N[currentLang];
  document.documentElement.lang = dict.htmlLang;
  document.title = dict.pageTitle;
  if (els.taglineBadge) els.taglineBadge.textContent = dict.tagline;
  if (els.studioAdminLink) els.studioAdminLink.textContent = dict.studioAdminLink;
  updateRuntimeModeBadge();
  renderSwitchMenu();
  if (els.noKeyText) els.noKeyText.textContent = dict.noKeyText;
  if (els.noKeyAdminLink) els.noKeyAdminLink.textContent = dict.noKeyAdminLink;
  if (els.modeReadyText) els.modeReadyText.textContent = dict.modeReadyText;
  if (activeIceDiag) renderIceDiagnosticCard(activeIceDiag);
  if (activeWeakNetState) renderWeakNetBanner(activeWeakNetState);
  if (els.rehearsalBannerBtn) els.rehearsalBannerBtn.textContent = dict.rehearsalBannerBtn;
  syncQuickPromptCards();
  if (els.asrToastText) els.asrToastText.textContent = dict.asrToastText;
  if (els.asrToastLink) els.asrToastLink.textContent = dict.asrToastLink;
  if (els.chatInput) els.chatInput.placeholder = dict.chatPlaceholder;
  if (els.sendBtn) {
    els.sendBtn.title = dict.sendTitle;
    els.sendBtn.setAttribute('aria-label', dict.sendTitle);
  }
  if (els.interruptBtn) {
    els.interruptBtn.title = dict.interruptTitle;
    els.interruptBtn.setAttribute('aria-label', dict.interruptTitle);
  }
  if (els.interruptBtnText) els.interruptBtnText.textContent = dict.interruptLabel;
  if (els.newChatBtn) {
    els.newChatBtn.title = dict.newChatTitle;
    els.newChatBtn.setAttribute('aria-label', dict.newChatTitle);
  }
  if (els.newChatBtnText) els.newChatBtnText.textContent = dict.newChatLabel;
  if (els.stageMuteBtn) els.stageMuteBtn.title = dict.muteTitle;
  if (els.stageSwitchBtn) {
    els.stageSwitchBtn.title = dict.switchTitle;
    els.stageSwitchBtn.setAttribute('aria-label', dict.switchTitle);
  }
  if (els.stageBgBtnText) els.stageBgBtnText.textContent = dict.stageBgBtnText;
  syncStageBgAutoUi();
  if (els.stageBgStrip && !els.stageBgStrip.classList.contains('hidden')) {
    renderBgStrip();
  }

  updateMicButton();
  syncNameplate();
  setConnection(connIsOk, connStateKey);

  if (els.langZhBtn) els.langZhBtn.className = currentLang === 'zh' ? 'lang-opt active' : 'lang-opt';
  if (els.langEnBtn) els.langEnBtn.className = currentLang === 'en' ? 'lang-opt active' : 'lang-opt';
  media?.setLang(currentLang);
}

function updateMicButton() {
  if (!els.micBtn) return;
  if (!asrActive) {
    els.micBtn.disabled = false;
    els.micBtn.title = t('asrOffTitle');
    els.micBtn.className = 'mic-btn is-off';
    els.micSlashLine?.classList.remove('hidden');
    return;
  }
  els.micSlashLine?.classList.add('hidden');
  if (micState === 'recording') {
    els.micBtn.disabled = false;
    els.micBtn.title = t('asrRecordingTitle');
    els.micBtn.setAttribute('aria-label', t('asrRecordingTitle'));
    els.micBtn.className = 'mic-btn is-recording';
    return;
  }
  if (micState === 'transcribing') {
    els.micBtn.disabled = true;
    els.micBtn.title = t('asrTranscribingTitle');
    els.micBtn.setAttribute('aria-label', t('asrTranscribingTitle'));
    els.micBtn.className = 'mic-btn is-transcribing';
    return;
  }
  els.micBtn.disabled = false;
  els.micBtn.title = t('asrReadyTitle');
  els.micBtn.setAttribute('aria-label', t('asrReadyTitle'));
  els.micBtn.className = 'mic-btn';
}

async function blobToPcm16k(blob) {
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  const OfflineCtx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  if (!AudioCtx || !OfflineCtx) {
    throw new Error(t('asrDecodeFailed'));
  }
  const ctx = new AudioCtx();
  try {
    const arrayBuf = await blob.arrayBuffer();
    const decoded = await ctx.decodeAudioData(arrayBuf.slice(0));
    const targetRate = 16000;
    const targetLength = Math.max(1, Math.ceil(decoded.duration * targetRate));
    const offline = new OfflineCtx(1, targetLength, targetRate);
    const src = offline.createBufferSource();
    src.buffer = decoded;
    src.connect(offline.destination);
    src.start(0);
    const rendered = await offline.startRendering();
    const channel = rendered.getChannelData(0);
    const pcm = new Int16Array(channel.length);
    for (let i = 0; i < channel.length; i += 1) {
      const sample = Math.max(-1, Math.min(1, channel[i]));
      pcm[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
    }
    return new Blob([pcm.buffer], { type: 'application/octet-stream' });
  } catch (err) {
    const detail = err?.message ? ` (${err.message})` : '';
    throw new Error(`${t('asrDecodeFailed')}${detail}`);
  } finally {
    ctx.close().catch(() => {});
  }
}

function releaseMicStream() {
  if (micStream) {
    for (const track of micStream.getTracks()) track.stop();
    micStream = null;
  }
}

async function transcribeAndSend(rawBlob) {
  micState = 'transcribing';
  updateMicButton();
  try {
    const payloadBlob = await blobToPcm16k(rawBlob);
    const form = new FormData();
    form.append('file', payloadBlob, 'recording.pcm');
    const asrUrl = currentRoleId
      ? `/api/v1/asr/transcribe?role_id=${encodeURIComponent(currentRoleId)}`
      : '/api/v1/asr/transcribe';
    const resp = await fetch(asrUrl, { method: 'POST', body: form });
    let data = {};
    try { data = await resp.json(); } catch { data = {}; }
    if (!resp.ok) {
      appendMessage('error', `${t('asrFailedPrefix')}: ${data.detail || `HTTP ${resp.status}`}`);
      return;
    }
    const text = String(data.text || '').trim();
    if (!text) {
      appendMessage('error', t('asrEmpty'));
      return;
    }
    els.chatInput.value = text;
    sendChat(els.chatInput.value);
  } catch (err) {
    appendMessage('error', `${t('asrFailedPrefix')}: ${err?.message || err}`);
  } finally {
    micState = 'idle';
    updateMicButton();
  }
}

async function toggleMicRecording() {
  if (surfaceMode.mic === 'off') return;
  if (!asrActive) {
    showAsrToast();
    return;
  }
  if (micState === 'transcribing') return;
  if (micState === 'recording' && mediaRecorder) {
    if (mediaRecorder.state !== 'inactive') mediaRecorder.stop();
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia || typeof window.MediaRecorder === 'undefined') {
    appendMessage('error', t('asrUnsupported'));
    return;
  }
  try {
    micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (err) {
    appendMessage('error', `${t('asrPermissionDenied')} (${err?.message || err?.name || 'error'})`);
    return;
  }
  recordedChunks = [];
  try {
    mediaRecorder = new MediaRecorder(micStream);
  } catch (err) {
    releaseMicStream();
    appendMessage('error', `${t('asrUnsupported')} (${err?.message || err})`);
    return;
  }
  mediaRecorder.ondataavailable = (evt) => {
    if (evt.data && evt.data.size > 0) recordedChunks.push(evt.data);
  };
  mediaRecorder.onerror = (evt) => {
    releaseMicStream();
    mediaRecorder = null;
    micState = 'idle';
    updateMicButton();
    appendMessage('error', `${t('asrFailedPrefix')}: ${evt?.error?.message || 'MediaRecorder error'}`);
  };
  mediaRecorder.onstop = () => {
    const mimeType = mediaRecorder?.mimeType || 'audio/webm';
    const chunks = recordedChunks.slice();
    recordedChunks = [];
    mediaRecorder = null;
    releaseMicStream();
    const blob = new Blob(chunks, { type: mimeType });
    if (!blob.size) {
      micState = 'idle';
      updateMicButton();
      appendMessage('error', t('asrEmpty'));
      return;
    }
    void transcribeAndSend(blob);
  };
  micState = 'recording';
  updateMicButton();
  mediaRecorder.start();
}

/**
 * Avoid duplicate green dots in the top bar:
 * Hide #connDot cleanly once connected; highlight only while connecting or on disconnect/error.
 */
function setConnection(ok, stateKey) {
  connIsOk = Boolean(ok);
  connStateKey = stateKey;
  const isHealthyConnected = connIsOk && stateKey === 'connConnected';
  const isConnecting = stateKey === 'connConnecting';
  if (els.connIndicator) {
    els.connIndicator.className = `conn-dot ${isHealthyConnected ? 'ok' : (isConnecting ? 'warn' : 'err')}`;
  }
  if (els.connText) {
    els.connText.textContent = t(stateKey);
  }
  if (els.connDot) {
    els.connDot.classList.toggle('hidden', isHealthyConnected);
    els.connDot.classList.toggle('is-alert', !isHealthyConnected && !isConnecting);
  }
}

function appendMessage(role, content, badge = '') {
  enterChatMode();
  const wrap = document.createElement('div');
  wrap.className = role === 'user' ? 'msg-row user' : 'msg-row other';
  const bubble = document.createElement('div');
  bubble.className =
    role === 'user'
      ? 'msg-bubble user'
      : role === 'tool'
        ? 'msg-bubble tool'
        : role === 'error'
          ? 'msg-bubble error'
          : 'msg-bubble assistant';
  if (badge) {
    const tag = document.createElement('span');
    tag.className = 'msg-tag';
    tag.textContent = badge;
    bubble.appendChild(tag);
  }
  const span = document.createElement('span');
  span.style.whiteSpace = 'pre-wrap';
  span.style.overflowWrap = 'anywhere';
  span.textContent = content;
  bubble.appendChild(span);
  wrap.appendChild(bubble);
  els.chatLog.appendChild(wrap);
  els.chatLog.scrollTop = els.chatLog.scrollHeight;
  return span;
}

function startVirtualPlayback(turnId) {
  stopVirtualPlayback();
  virtualSamples = 0;
  media.setSpeaking(true);
  setGenerating(true);
  progressTimer = setInterval(() => {
    if (!controller || activeTurnId !== turnId) return;
    virtualSamples += 1600;
    controller.progress(turnId, virtualSamples);
  }, 100);
}

function stopVirtualPlayback() {
  if (progressTimer) {
    clearInterval(progressTimer);
    progressTimer = null;
  }
  media?.setSpeaking(false);
}

function fadePosterWhenVideoReady() {
  const poster = els.stagePoster;
  const vid = els.avatarVideo;
  if (!poster || !vid) return;
  if (bgState.chroma.enabled) {
    poster.classList.add('is-faded');
    poster.classList.add('hidden');
    return;
  }
  const doFade = () => poster.classList.add('is-faded');
  if (vid.readyState >= 2 && !vid.classList.contains('hidden')) {
    if (typeof vid.requestVideoFrameCallback === 'function') {
      vid.requestVideoFrameCallback(() => doFade());
    } else {
      doFade();
    }
    return;
  }
  const onLoaded = () => {
    if (typeof vid.requestVideoFrameCallback === 'function') {
      vid.requestVideoFrameCallback(() => doFade());
    } else {
      doFade();
    }
  };
  vid.addEventListener('loadeddata', onLoaded, { once: true });
}

async function pushAvatarToServer(avatarId, { immediate = false, seq } = {}) {
  media.setMockAvatar(avatarId, { immediate });
  fadePosterWhenVideoReady();
  // In LiveTalking WebRTC mode, backend _TurnAudioDelivery owns audio-synced emotion/avatar transitions.
  if (!sessionId || media?.mode === 'livetalking') return;
  await fetch(`/api/v1/session/${encodeURIComponent(sessionId)}/avatar`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ avatar_id: avatarId, immediate, seq }),
  });
}

function scheduleWsReconnect() {
  if (keepalive) {
    keepalive.scheduleWsReconnect();
    return;
  }
  if (!wsShouldReconnect || !sessionId || wsReconnectTimer) return;
  if (wsReconnectAttempt >= 5) return;
  const delayMs = Math.min(15000, 1000 * Math.pow(2, wsReconnectAttempt));
  wsReconnectAttempt += 1;
  wsReconnectTimer = setTimeout(() => {
    wsReconnectTimer = null;
    if (wsShouldReconnect && sessionId) connectWebSocket();
  }, delayMs);
}

let activeToolPills = new Map();

function trimToolArg(val, maxLen = 18) {
  const s = String(val || '').replace(/\s+/g, ' ').trim();
  return s.length > maxLen ? `${s.slice(0, maxLen - 1)}…` : s;
}

function formatToolStartLabel(name, args) {
  const safeArgs = args && typeof args === 'object' ? args : {};
  if (name === 'web_search') {
    const q = trimToolArg(safeArgs.query);
    return q ? t('toolRunningSearchQ').replace('{q}', q) : t('toolRunningSearch');
  }
  if (name === 'get_weather') {
    const loc = trimToolArg(safeArgs.location);
    return loc ? t('toolRunningWeatherQ').replace('{q}', loc) : t('toolRunningWeather');
  }
  if (name === 'get_news') return t('toolRunningNews');
  if (name === 'get_current_time') return t('toolRunningTime');
  return t('toolRunningGeneric');
}

function formatToolEndLabel(name, ok, durationMs) {
  if (ok === false) return t('toolFailFallback');
  let base = t('toolDoneGeneric');
  if (name === 'web_search') base = t('toolDoneSearch');
  else if (name === 'get_weather') base = t('toolDoneWeather');
  else if (name === 'get_news') base = t('toolDoneNews');
  else if (name === 'get_current_time') base = t('toolDoneTime');
  if (typeof durationMs === 'number' && Number.isFinite(durationMs) && durationMs >= 0) {
    return `${base} · ${(durationMs / 1000).toFixed(1)}s`;
  }
  return base;
}

function normalizeAssistantDisplayText(raw, final = false) {
  let s = String(raw || '').replace(/\r\n/g, '\n');
  s = s.replace(/```[^\n]*\n?([\s\S]*?)```/g, '$1');
  s = s.replace(/!\[([^\]]*)\]\([^)]+\)/g, '$1');
  s = s.replace(/\[([^\]]+)\]\((?:https?:\/\/|\/)[^)]+\)/g, '$1');
  s = s.replace(/^\s{0,3}#{1,6}\s+/gm, '');
  s = s.replace(/([：:。！？；!?])\s+(?=(?:[1-9]\d?)\.\s+[^\s\d])/g, '$1\n');
  s = s.replace(/^\s*[-*+]\s+/gm, '• ');
  if (!final) {
    s = s.replace(/(\*{1,2}|`)$/, '');
  }
  return s;
}

function stripInlineMarkdownPlain(text) {
  return normalizeAssistantDisplayText(text, true)
    .replace(/\*{1,3}([^*\n]+?)\*{1,3}/g, '$1')
    .replace(/`([^`\n]+?)`/g, '$1')
    .replace(/\*+/g, '')
    .replace(/`/g, '');
}

function renderAssistantRichText(el, raw, final = false) {
  if (!el) return '';
  const normalized = normalizeAssistantDisplayText(raw, final);
  const frag = document.createDocumentFragment();
  // Strictly pure DOM nodes (createTextNode / strong / code) — zero innerHTML XSS risk
  const tokenRe = /\*\*([^*\n]+?)\*\*|`([^`\n]+?)`/g;
  let lastIdx = 0;
  let match;
  while ((match = tokenRe.exec(normalized)) !== null) {
    if (match.index > lastIdx) {
      let plainSeg = normalized.slice(lastIdx, match.index);
      if (final) plainSeg = plainSeg.replace(/\*+/g, '').replace(/`/g, '');
      frag.appendChild(document.createTextNode(plainSeg));
    }
    if (match[1] !== undefined) {
      const strong = document.createElement('strong');
      strong.style.fontWeight = '600';
      strong.style.color = '#000000';
      strong.textContent = match[1];
      frag.appendChild(strong);
    } else if (match[2] !== undefined) {
      const code = document.createElement('code');
      code.style.fontFamily = 'var(--ta-font-mono)';
      code.style.fontSize = '0.92em';
      code.style.padding = '1px 5px';
      code.style.borderRadius = '5px';
      code.style.background = 'rgba(0, 0, 0, 0.06)';
      code.textContent = match[2];
      frag.appendChild(code);
    }
    lastIdx = tokenRe.lastIndex;
  }
  if (lastIdx < normalized.length) {
    let tailSeg = normalized.slice(lastIdx);
    if (final) tailSeg = tailSeg.replace(/\*+/g, '').replace(/`/g, '');
    frag.appendChild(document.createTextNode(tailSeg));
  }
  el.replaceChildren(frag);
  return stripInlineMarkdownPlain(normalized);
}

function ensureToolPillBar(bubbleTextSpan) {
  const bubble = bubbleTextSpan?.parentElement;
  if (!bubble) return null;
  let bar = bubble.querySelector('.tool-status-bar');
  if (!bar) {
    bar = document.createElement('div');
    bar.className = 'tool-status-bar';
    bar.setAttribute('aria-live', 'polite');
    bubble.insertBefore(bar, bubbleTextSpan);
  }
  return bar;
}

function connectWebSocket() {
  keepalive?.clearWsReconnectTimer();
  if (wsReconnectTimer) {
    clearTimeout(wsReconnectTimer);
    wsReconnectTimer = null;
  }
  if (!sessionId) return;
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const wsParams = new URLSearchParams();
  wsParams.set('surface', surfaceMode.mode);
  if (currentRoleId && surfaceMode.allowWsRoleSwitch) wsParams.set('role_id', currentRoleId);
  if (embedSessionToken) wsParams.set('session_token', embedSessionToken);
  if (surfaceMode.enableBridge && surfaceMode.parentOrigin) wsParams.set('parent_origin', surfaceMode.parentOrigin);
  const roleQuery = wsParams.toString() ? `?${wsParams.toString()}` : '';
  const sock = new WebSocket(`${proto}//${location.host}/ws/chat/${encodeURIComponent(sessionId)}${roleQuery}`);
  ws = sock;
  sock.onopen = () => {
    if (ws !== sock) return;
    wsReconnectAttempt = 0;
    setConnection(true, 'connConnected');
    kioskChrome?.setReconnecting(false);
    document.getElementById('taObsDisconnectDot')?.classList.add('hidden');
    bridge?.emit('talkalive:state', { connected: true, state: currentEmo });
    keepalive?.onWsOpen();
  };
  sock.onclose = (ev) => {
    if (ws !== sock) return;
    setConnection(false, 'connDisconnected');
    kioskChrome?.setReconnecting(true);
    if (surfaceMode.obs) {
      let dot = document.getElementById('taObsDisconnectDot');
      if (!dot) {
        dot = document.createElement('span');
        dot.id = 'taObsDisconnectDot';
        dot.className = 'ta-obs-disconnect-dot';
        els.stageFrame?.appendChild(dot);
      }
      dot.classList.remove('hidden');
    }
    bridge?.emit('talkalive:state', { connected: false, code: ev?.code || 0 });
    if (keepalive) {
      keepalive.onWsClose(ev);
    } else {
      scheduleWsReconnect();
    }
  };
  sock.onerror = () => {
    if (ws !== sock) return;
    setConnection(false, 'connError');
  };
  sock.onmessage = (evt) => {
    if (ws !== sock) return;
    const msg = JSON.parse(evt.data);
    const kind = msg.kind;
    if (kind === 'pong') return;
    const meta = msg.metadata || {};
    if (
      meta.turn_id
      && clearedTurnIds.has(meta.turn_id)
      && (kind === 'avatar.emotion' || kind === 'delta' || kind === 'tool.start' || kind === 'tool.end' || kind === 'completed' || kind === 'interrupted' || kind === 'error')
    ) {
      return;
    }

    if (kind === 'avatar.emotion') {
      if (media?.mode === 'livetalking') {
        if (meta.emo) {
          currentEmo = meta.emo;
          syncNameplate();
        }
      } else {
        controller.emotion({
          turn_id: meta.turn_id || activeTurnId,
          seq: meta.seq || Date.now(),
          emo: meta.emo,
        });
      }
    } else if (kind === 'delta') {
      if (!activeBubble) {
        activeBubble = appendMessage('assistant', '');
        activeBubbleRawText = '';
        activeBubbleNeedsBreak = false;
        activeTextFilter = new EmotionTextFilter();
        if (media?.mode !== 'livetalking') {
          startVirtualPlayback(activeTurnId);
        }
      }
      const clean = (activeTextFilter || (activeTextFilter = new EmotionTextFilter())).feed(msg.text || '');
      if (clean) {
        if (activeBubbleNeedsBreak && activeBubbleRawText.trim() && !activeBubbleRawText.endsWith('\n')) {
          activeBubbleRawText += '\n\n';
        }
        activeBubbleNeedsBreak = false;
        activeBubbleRawText += clean;
      }
      const plainText = renderAssistantRichText(activeBubble, activeBubbleRawText, false);
      if (media?.mode !== 'livetalking') {
        controller.updateText(activeTurnId, plainText);
      }
      els.chatLog.scrollTop = els.chatLog.scrollHeight;
    } else if (kind === 'tool.start') {
      controller.thinking(meta.turn_id || activeTurnId);
      if (!activeBubble) {
        activeBubble = appendMessage('assistant', '');
        activeBubbleRawText = '';
        activeBubbleNeedsBreak = false;
        activeTextFilter = new EmotionTextFilter();
      } else if (activeBubbleRawText.trim()) {
        activeBubbleNeedsBreak = true;
      }
      const bar = ensureToolPillBar(activeBubble);
      if (bar) {
        const pill = document.createElement('span');
        pill.className = 'tool-pill is-running';
        const tcId = String(meta.tool_call_id || `tc_${Date.now()}_${activeToolPills.size}`);
        const tName = String(meta.name || '');
        pill.dataset.toolCallId = tcId;
        pill.dataset.toolName = tName;
        pill.textContent = formatToolStartLabel(tName, meta.arguments);
        bar.appendChild(pill);
        activeToolPills.set(tcId, pill);
        els.chatLog.scrollTop = els.chatLog.scrollHeight;
      }
    } else if (kind === 'tool.end') {
      const tcId = String(meta.tool_call_id || '');
      const tName = String(meta.name || '');
      let pill = tcId ? activeToolPills.get(tcId) : null;
      if (!pill) {
        for (const [k, el] of Array.from(activeToolPills.entries()).reverse()) {
          if (el.classList.contains('is-running') && (!tName || el.dataset.toolName === tName)) {
            pill = el;
            if (tcId) activeToolPills.delete(k);
            break;
          }
        }
      }
      if (pill) {
        const isOk = meta.ok !== false;
        pill.className = `tool-pill ${isOk ? 'is-done' : 'is-error'}`;
        pill.textContent = formatToolEndLabel(tName || pill.dataset.toolName, isOk, meta.duration_ms);
        if (tcId) activeToolPills.delete(tcId);
      }
    } else if (kind === 'completed') {
      stopVirtualPlayback();
      activeToolPills.clear();
      if (activeBubble && activeTextFilter) {
        const tail = activeTextFilter.feed('', { final: true });
        if (tail) activeBubbleRawText += tail;
        renderAssistantRichText(activeBubble, activeBubbleRawText, true);
      }
      activeTextFilter = null;
      activeBubbleRawText = '';
      activeBubbleNeedsBreak = false;
      const finishedTurnId = meta.turn_id || activeTurnId;
      const playedByWebrtc = meta.audio_played_by === 'webrtc';
      const willPlayTts = Boolean(msg.text && ttsEnabled && media.mode === 'mock' && !playedByWebrtc);
      bridge?.emit('talkalive:message', { turnId: finishedTurnId, text: msg.text || '', source: meta.source || 'chat' });
      if (willPlayTts) {
        void media.playTTSPreview(msg.text, ttsEnabled, { roleId: currentRoleId }).then((played) => {
          if (!played) {
            controller.ended(finishedTurnId);
            setGenerating(false);
          }
        });
      } else {
        if (media?.mode !== 'livetalking') {
          controller.ended(finishedTurnId);
        }
        setGenerating(false);
      }
      activeBubble = null;
      activeBubbleRawText = '';
      activeBubbleNeedsBreak = false;
    } else if (kind === 'context.cleared') {
      if (meta.turn_id && activeTurnId === meta.turn_id) {
        activeTurnId = null;
      }
      syncNameplate();
    } else if (kind === 'interrupted') {
      stopVirtualPlayback();
      setGenerating(false);
      media.stopAudio();
      controller.interrupt(activeTurnId, { hard: true });
      activeBubble = null;
      activeBubbleRawText = '';
      activeBubbleNeedsBreak = false;
      activeTextFilter = null;
      activeToolPills.clear();
      appendMessage('tool', t('interruptedNotice'));
    } else if (kind === 'error') {
      stopVirtualPlayback();
      setGenerating(false);
      activeBubble = null;
      activeBubbleRawText = '';
      activeBubbleNeedsBreak = false;
      activeTextFilter = null;
      activeToolPills.clear();
      appendMessage('error', msg.text || t('genericError'));
    } else if (kind === 'config.updated') {
      hasLlmKey = Boolean(meta.has_llm_key);
      syncModePopoverContent();
    } else if (kind === 'role.applied') {
      if (meta.emotion_profile && (!meta.role_id || meta.role_id === currentRoleId)) {
        const targetManifest = demoAvatars[currentAvatarKey] || {};
        const resolvedProfile = meta.emotion_profile;
        mountController(resolvedProfile);
        const idleId = resolvedProfile.idle_avatar_id || targetManifest?.states?.idle?.avatar_id;
        if (idleId && media?.mode === 'mock') {
          media.setMockAvatar(idleId, { immediate: true });
        }
      }
    }
  };
}

let sessionUnloadSent = false;
function cleanupSessionOnClose() {
  if (sessionUnloadSent) return;
  sessionUnloadSent = true;
  wsShouldReconnect = false;
  keepalive?.dispose();
  if (wsReconnectTimer) {
    clearTimeout(wsReconnectTimer);
    wsReconnectTimer = null;
  }
  try {
    stageBgCarousel.dispose();
  } catch {}
  try {
    stopChromaRenderLoop();
    chromaCompositor?.dispose();
    chromaCompositor = null;
  } catch {}
  try {
    stopShowcasePlayback({ snapToIdle: false, restoreLive: false });
  } catch {}
  try {
    stopVirtualPlayback();
  } catch {}
  try {
    ws?.close();
  } catch {}
  try {
    media?.disconnectWebRTC({ reason: 'page_unload', silent: true });
  } catch {}
  if (sessionId) {
    const closeUrl = `/api/v1/session/${encodeURIComponent(sessionId)}/close`;
    try {
      if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
        navigator.sendBeacon(closeUrl, new Blob(['{}'], { type: 'application/json' }));
      } else {
        fetch(closeUrl, { method: 'POST', keepalive: true }).catch(() => {});
      }
    } catch {}
  }
}
window.addEventListener('pagehide', cleanupSessionOnClose);
window.addEventListener('beforeunload', cleanupSessionOnClose);
document.addEventListener('visibilitychange', () => {
  keepalive?.handleVisibilityChange();
});

function getCurrentShowcaseClips() {
  const manifest = demoAvatars[currentAvatarKey];
  const rawClips = Array.isArray(manifest?.showcase_clips) ? manifest.showcase_clips : [];
  const baseUrl = String(manifest?.asset_base_url || '').replace(/\/+$/, '');
  if (!baseUrl || rawClips.length === 0) return [];
  const statesMap = manifest?.states || {};
  return rawClips
    .filter((c) => c && c.file)
    .map((c) => ({
      ...c,
      url: `${baseUrl}/showcase/${encodeURIComponent(c.file)}`,
      avatarId: statesMap?.[c.state]?.avatar_id || null,
    }));
}

function hasCurrentShowcaseClips() {
  return getCurrentShowcaseClips().length > 0;
}

function isMockShowcaseEligible() {
  return Boolean(media?.mode === 'mock' && hasCurrentShowcaseClips());
}

function resolveShowcaseEmo(clip) {
  if (clip?.emo) return clip.emo;
  const st = String(clip?.state || '');
  if (st === 'happy') return 'happy';
  if (st === 'welcome') return 'welcome';
  if (st === 'thinking') return 'thinking';
  if (st === 'nod' || st === 'heart') return 'nod';
  return 'explain';
}

function formatDemoTimeResult(raw) {
  const text = String(raw || '').trim();
  if (!text) return '';
  try {
    const obj = JSON.parse(text);
    if (obj && typeof obj === 'object' && obj.iso) {
      const dt = String(obj.iso).replace('T', ' ').replace(/\+\d{2}:\d{2}$/, '');
      const tz = obj.timezone ? ` (${obj.timezone})` : '';
      return `${t('showcaseTimePrefix')}${dt}${tz}`;
    }
  } catch {
    // plain string fallback
  }
  return `${t('showcaseTimePrefix')}${text}`;
}

async function runDemoTimeTool(bubbleTextSpan, token) {
  const bar = ensureToolPillBar(bubbleTextSpan);
  let pill = null;
  if (bar) {
    pill = document.createElement('span');
    pill.className = 'tool-pill is-running';
    pill.textContent = formatToolStartLabel('get_current_time', {});
    bar.appendChild(pill);
    els.chatLog.scrollTop = els.chatLog.scrollHeight;
  }
  try {
    const qs = currentRoleId ? `?role_id=${encodeURIComponent(currentRoleId)}` : '';
    const resp = await fetch(`/api/v1/demo/time${qs}`);
    const data = resp.ok ? await resp.json() : { ok: false, duration_ms: 0, result: '' };
    if (token !== showcaseToken) return '';
    const isOk = Boolean(data?.ok);
    if (pill) {
      pill.className = `tool-pill ${isOk ? 'is-done' : 'is-error'}`;
      pill.textContent = formatToolEndLabel('get_current_time', isOk, data?.duration_ms);
    }
    return isOk ? formatDemoTimeResult(data?.result) : '';
  } catch {
    if (token !== showcaseToken) return '';
    if (pill) {
      pill.className = 'tool-pill is-error';
      pill.textContent = formatToolEndLabel('get_current_time', false);
    }
    return '';
  }
}

function stopShowcasePlayback({ snapToIdle = true, restoreLive = true, showNotice = false } = {}) {
  showcaseToken += 1;
  if (showcaseTimer !== null) {
    clearTimeout(showcaseTimer);
    showcaseTimer = null;
  }
  const wasPlaying = isShowcasePlaying;
  isShowcasePlaying = false;
  if (!wasPlaying) return false;
  stopVirtualPlayback();
  setGenerating(false);
  media?.stopSpokenClip({ snapToIdle, restoreLive });
  if (snapToIdle || media?.mode === 'livetalking') {
    currentEmo = 'neutral';
    syncNameplate();
  }
  if (showNotice) {
    appendMessage('tool', t('interruptedNotice'));
  }
  return true;
}

function playShowcaseSequence(clips, { userText = '', triggerTimeTool = false, appendTimeAfterTool = false } = {}) {
  if (!Array.isArray(clips) || clips.length === 0 || !media || (media.mode !== 'mock' && media.mode !== 'livetalking')) return false;
  stopShowcasePlayback({ snapToIdle: false, restoreLive: false });
  stopVirtualPlayback();
  media.stopAudio();
  media.setSoundEnabled(ttsEnabled);

  const myToken = ++showcaseToken;
  isShowcasePlaying = true;
  showcaseMutedNotified = false;
  setGenerating(true);
  media.setSpeaking(true);
  media.preloadUrls(clips.map((c) => c.url));

  if (userText) {
    appendMessage('user', userText);
  }
  const bubbleSpan = appendMessage('assistant', '');
  let accText = '';
  let timePromise = null;
  let resolvedTimeLine = '';

  const finishShowcase = () => {
    if (myToken !== showcaseToken) return;
    isShowcasePlaying = false;
    media.setSpeaking(false);
    setGenerating(false);
    if (media.mode === 'livetalking') {
      media.stopSpokenClip({ restoreLive: true });
    } else {
      const idleId = media.getIdleAvatarId();
      media.setMockAvatar(idleId, { immediate: true });
    }
    fadePosterWhenVideoReady();
    currentEmo = 'neutral';
    syncNameplate();
  };

  const playStep = (idx) => {
    if (myToken !== showcaseToken) return;
    if (idx >= clips.length) {
      const finalize = () => {
        if (myToken !== showcaseToken) return;
        if (appendTimeAfterTool && resolvedTimeLine && !accText.includes(resolvedTimeLine)) {
          accText = accText ? `${accText}\n${resolvedTimeLine}` : resolvedTimeLine;
        }
        renderAssistantRichText(bubbleSpan, accText, true);
        els.chatLog.scrollTop = els.chatLog.scrollHeight;
        finishShowcase();
      };
      if (appendTimeAfterTool && timePromise) {
        void timePromise.finally(finalize);
      } else {
        finalize();
      }
      return;
    }

    const clip = clips[idx];
    const emo = resolveShowcaseEmo(clip);
    currentEmo = emo;
    syncNameplate();

    if (!timePromise && ((triggerTimeTool && idx === 0) || clip.tool === 'get_current_time')) {
      timePromise = runDemoTimeTool(bubbleSpan, myToken).then((line) => {
        resolvedTimeLine = line;
        return line;
      });
    }

    const segText = String((currentLang === 'en' ? (clip.text_en || clip.text_zh) : clip.text_zh) || '').trim();
    if (segText) {
      accText = accText ? `${accText}\n${segText}` : segText;
      renderAssistantRichText(bubbleSpan, accText, false);
      els.chatLog.scrollTop = els.chatLog.scrollHeight;
    }

    let advanced = false;
    const advance = () => {
      if (advanced || myToken !== showcaseToken) return;
      advanced = true;
      playStep(idx + 1);
    };

    media.playSpokenClip(clip.url, {
      avatarId: clip.avatarId || media.getIdleAvatarId(),
      onEnded: advance,
      onMutedFallback: () => {
        if (myToken !== showcaseToken || showcaseMutedNotified) return;
        showcaseMutedNotified = true;
        showStageToast(t('autoplayMutedNotice'), 'warn');
      },
      onError: () => {
        if (myToken !== showcaseToken || advanced) return;
        if (media.mode === 'mock') {
          media.setMockAvatar(clip.avatarId || media.getIdleAvatarId(), { immediate: true });
        }
        fadePosterWhenVideoReady();
        showcaseTimer = setTimeout(() => {
          showcaseTimer = null;
          advance();
        }, Math.min(4000, Math.max(1200, Number(clip.duration_ms) || 2600)));
      },
    });
    fadePosterWhenVideoReady();
  };

  playStep(0);
  return true;
}

function runQuickPromptCard(promptKey, fallbackPrompt) {
  if (!hasLlmKey && isMockShowcaseEligible()) {
    const clips = getCurrentShowcaseClips();
    if (promptKey === 'happy') {
      const happyClip = clips.find((c) => c.state === 'happy' || c.emo === 'happy') || clips[clips.length - 1];
      playShowcaseSequence([happyClip], { userText: fallbackPrompt || t('quickHappyPrompt') });
      return;
    }
    if (promptKey === 'time') {
      const thinkClip = clips.find((c) => c.state === 'thinking' || c.emo === 'thinking' || c.tool === 'get_current_time');
      const nodClip = clips.find((c) => c.state === 'nod' || c.emo === 'nod');
      if (thinkClip) {
        const seq = nodClip ? [thinkClip, nodClip] : [thinkClip];
        playShowcaseSequence(seq, {
          userText: fallbackPrompt || t('quickTimePrompt'),
          triggerTimeTool: true,
          appendTimeAfterTool: true,
        });
        return;
      }
      const gracefulClip = nodClip || clips.find((c) => c.state === 'heart' || c.state === 'happy') || clips[clips.length - 1];
      playShowcaseSequence([gracefulClip], {
        userText: fallbackPrompt || t('quickTimePrompt'),
        triggerTimeTool: true,
        appendTimeAfterTool: true,
      });
      return;
    }
  }
  sendChat(fallbackPrompt || '');
}

function sendChat(text) {
  const clean = text.trim();
  if (!clean || !ws || ws.readyState !== WebSocket.OPEN) return;
  stopShowcasePlayback({ snapToIdle: false, restoreLive: true });
  activeTurnId = `turn-${Date.now()}`;
  activeBubble = null;
  activeBubbleRawText = '';
  activeBubbleNeedsBreak = false;
  activeTextFilter = null;
  activeToolPills.clear();
  setGenerating(true);
  controller.begin(activeTurnId);
  appendMessage('user', clean);
  ws.send(JSON.stringify({
    type: 'chat',
    turn_id: activeTurnId,
    text: clean,
    lang: currentLang,
    ...(currentRoleId ? { role_id: currentRoleId } : {}),
  }));
  els.chatInput.value = '';
}

function triggerRehearsal() {
  closeModePopover();
  if (hasCurrentShowcaseClips() && playShowcaseSequence(getCurrentShowcaseClips(), { userText: t('rehearsalUserMsg') })) {
    return;
  }
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  activeTurnId = `rehearsal-${Date.now()}`;
  activeBubble = null;
  activeBubbleRawText = '';
  activeBubbleNeedsBreak = false;
  activeTextFilter = null;
  setGenerating(true);
  controller.begin(activeTurnId);
  appendMessage('user', t('rehearsalUserMsg'));
  ws.send(
    JSON.stringify({
      type: 'rehearsal',
      turn_id: activeTurnId,
      thinking_delay_ms: 550,
      lang: currentLang,
    }),
  );
}

function triggerInterrupt() {
  if (stopShowcasePlayback({ snapToIdle: true, restoreLive: true, showNotice: true })) {
    return;
  }
  stopVirtualPlayback();
  setGenerating(false);
  media?.stopAudio();
  controller?.interrupt(activeTurnId, { hard: true });
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: 'interrupt', turn_id: activeTurnId }));
  }
}

let isResettingChat = false;
const clearedTurnIds = new Set();
async function startNewChat() {
  if (isResettingChat) return;
  isResettingChat = true;
  if (els.newChatBtn) els.newChatBtn.disabled = true;
  try {
    const prevTurnId = activeTurnId;
    if (prevTurnId) {
      clearedTurnIds.add(prevTurnId);
      if (clearedTurnIds.size > 20) {
        const oldest = clearedTurnIds.values().next().value;
        clearedTurnIds.delete(oldest);
      }
    }
    stopShowcasePlayback({ snapToIdle: true, restoreLive: true, showNotice: false });
    stopVirtualPlayback();
    setGenerating(false);
    media?.stopAudio();
    controller?.interrupt(prevTurnId, { hard: true });
    activeTurnId = null;
    activeBubble = null;
    activeBubbleRawText = '';
    activeBubbleNeedsBreak = false;
    activeTextFilter = null;
    activeToolPills.clear();
    if (els.chatLog) els.chatLog.innerHTML = '';
    exitChatMode();
    currentEmo = 'neutral';
    syncNameplate();

    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'reset_context', turn_id: prevTurnId }));
    } else if (sessionId) {
      await fetch(`/api/v1/session/${encodeURIComponent(sessionId)}/reset`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      }).catch(() => {});
    }
  } catch (err) {
    showStageToast(`${t('genericError')}: ${err?.message || err}`, 'error');
  } finally {
    isResettingChat = false;
    if (els.newChatBtn) els.newChatBtn.disabled = false;
  }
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
      idleId;
    if (!Array.isArray(cfg.variants) || !fallbackStateId) continue;
    cfg.variants = cfg.variants.map((variant, idx) => ({
      ...variant,
      avatar_id: slotVariants[idx] || fallbackStateId,
    }));
  }
  return next;
}

function syncRoleUrlParam(roleId) {
  try {
    const url = new URL(window.location.href);
    url.searchParams.delete('role_id');
    if (roleId) url.searchParams.set('role', roleId);
    else url.searchParams.delete('role');
    history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
  } catch {
    // ignore history errors
  }
}

function isAvatarAvailableForStage(key) {
  const av = demoAvatars?.[key];
  if (!av) return false;
  if (isServerGpuCapable() && (av.needs_bake === true || av.effective_enabled === false)) {
    return false;
  }
  return true;
}

function renderSwitchMenu() {
  if (!els.stageSwitchMenu) return;
  const allRoles = Array.isArray(studioRoles) ? studioRoles : [];
  const readyRoles = allRoles.filter(
    (r) => !r.avatar_key || isAvatarAvailableForStage(r.avatar_key) || r.id === currentRoleId,
  );
  const roles = readyRoles.length > 0 ? readyRoles : allRoles;
  els.stageSwitchMenu.innerHTML = '';
  const roleHead = document.createElement('div');
  roleHead.className = 'stage-switch-head';
  roleHead.textContent = t('switchRolesHead');
  els.stageSwitchMenu.appendChild(roleHead);
  if (roles.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'stage-switch-empty';
    empty.textContent = t('switchRolesEmpty');
    els.stageSwitchMenu.appendChild(empty);
    return;
  }
  for (const r of roles) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `stage-switch-item ${r.id === currentRoleId ? 'active' : ''}`;
    btn.setAttribute('role', 'menuitem');
    btn.dataset.switchRole = r.id;
    btn.textContent = getDisplayRoleName(r);
    btn.onclick = () => {
      selectStudioRole(r.id);
      closeSwitchMenu();
    };
    els.stageSwitchMenu.appendChild(btn);
  }
}

function updateRuntimeModeBadge() {
  if (!els.runtimeModeTopBadge || !els.runtimeModeTopText || !els.runtimeModeTopDot) return;
  const rm = runtimeModeInfo || { mode: 'mock' };
  const isGpu = isGpuWebRTCMode();
  const linkState = isGpu ? (keepalive?.getLinkState() || (media?.mode === 'livetalking' ? 'live' : 'connecting')) : 'mock';

  if (!isGpu || linkState === 'mock') {
    const isZeroBake3d = isZeroBakeAvatar(currentAvatarKey);
    els.runtimeModeTopBadge.className = isZeroBake3d ? 'mode-badge mode-badge-gpu' : 'mode-badge mode-badge-mock';
    els.runtimeModeTopDot.className = 'mode-dot';
    if (isZeroBake3d) {
      const lbl = currentLang === 'en' ? 'Zero-Bake 3D' : '3D 免烘直出';
      els.runtimeModeTopBadge.title = currentLang === 'en'
        ? 'Native animated_talk 3D avatar (no GPU lip-sync baking needed)'
        : '3D 原生动作直出（无需 GPU 口型烘焙）';
      els.runtimeModeTopText.textContent = lbl;
    } else {
      els.runtimeModeTopBadge.title = currentLang === 'en'
        ? (rm.badge_en || t('modeMockDefault'))
        : (rm.badge_zh || t('modeMockDefault'));
      els.runtimeModeTopText.textContent = t('modeMockDefault');
    }
    els.stageReconnectPill?.classList.add('hidden');
    return;
  }

  if (linkState === 'live') {
    els.runtimeModeTopBadge.className = 'mode-badge mode-badge-gpu';
    els.runtimeModeTopDot.className = 'mode-dot';
    els.runtimeModeTopBadge.title = currentLang === 'en'
      ? (rm.badge_en || t('modeGpuDefault'))
      : (rm.badge_zh || t('modeGpuDefault'));
    els.runtimeModeTopText.textContent = t('modeGpuDefault');
    els.stageReconnectPill?.classList.add('hidden');
    return;
  }

  if (linkState === 'connecting' || linkState === 'reconnecting') {
    els.runtimeModeTopBadge.className = 'mode-badge mode-badge-reconnecting';
    els.runtimeModeTopDot.className = 'mode-dot';
    const label = linkState === 'connecting' ? t('modeGpuConnecting') : t('modeGpuReconnecting');
    els.runtimeModeTopBadge.title = label;
    els.runtimeModeTopText.textContent = label;
    els.stageReconnectPill?.classList.add('hidden');
    return;
  }

  if (linkState === 'paused_background') {
    els.runtimeModeTopBadge.className = 'mode-badge mode-badge-paused';
    els.runtimeModeTopDot.className = 'mode-dot';
    els.runtimeModeTopBadge.title = t('modeGpuPausedBgHint');
    els.runtimeModeTopText.textContent = t('modeGpuPausedBg');
    els.stageReconnectPill?.classList.add('hidden');
    return;
  }

  // Disconnected after bounded retries -> clear red badge & clickable reconnect CTA
  els.runtimeModeTopBadge.className = 'mode-badge mode-badge-disconnected';
  els.runtimeModeTopDot.className = 'mode-dot';
  els.runtimeModeTopBadge.title = t('modeGpuReconnectCta');
  els.runtimeModeTopText.textContent = t('modeGpuReconnectCta');
  if (els.stageReconnectText) {
    els.stageReconnectText.textContent = t('modeGpuReconnectCta');
  }
  els.stageReconnectPill?.classList.remove('hidden');
}

async function createFreshBackendSession(backendName) {
  const idleId = media?.getIdleAvatarId?.() || demoAvatars[currentAvatarKey]?.states?.idle?.avatar_id || undefined;
  const sessResp = await fetch('/api/v1/session', {
    method: 'POST',
    credentials: 'same-origin',
    headers: getRuntimeAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      backend: backendName,
      channel: surfaceMode.mode === 'standard' ? 'stage' : surfaceMode.mode,
      ...(idleId ? { avatar_id: idleId } : {}),
      ...(currentRoleId ? { role_id: currentRoleId } : {}),
    }),
  });
  if (!sessResp.ok) {
    throw new Error(`Session create failed (${sessResp.status})`);
  }
  const sess = await sessResp.json();
  sessionId = sess.session_id;
  media?.setIceServers?.(sess.ice_servers);
  return sess;
}

async function connectLiveSessionWebRTC() {
  if (!media || !isGpuWebRTCMode()) return false;
  const backendName = gpuLipsyncBackend || activeLipsyncBackend;
  if (!sessionId) {
    await createFreshBackendSession(backendName);
    connectWebSocket();
  }
  try {
    await media.connectWebRTC(sessionId);
    return true;
  } catch (err) {
    if (err?.name === 'AbortError') throw err;
    if (err?.status === 404) {
      // Backend reaped the old session while tab was idle/disconnected -> seamlessly recreate session
      const prevWs = ws;
      ws = null;
      keepalive?.stopWsHeartbeat();
      try { prevWs?.close(); } catch {}
      await createFreshBackendSession(backendName);
      connectWebSocket();
      await media.connectWebRTC(sessionId);
      return true;
    }
    throw err;
  }
}

async function triggerManualWebRTCReconnect() {
  if (!keepalive || !isGpuWebRTCMode()) return;
  closeModePopover();
  const ok = await keepalive.connectLive({ reason: 'manual', resetAttempts: true });
  if (ok && (!ws || (ws.readyState !== WebSocket.OPEN && ws.readyState !== WebSocket.CONNECTING))) {
    connectWebSocket();
  }
}

function extractEmotionProfilePayload(data) {
  if (!data || typeof data !== 'object') return null;
  if (data.profile && typeof data.profile === 'object') return data.profile;
  if (data.emotions && typeof data.emotions === 'object') return data;
  return null;
}

function selectStudioRole(roleId) {
  currentRoleId = roleId || '';
  syncRoleUrlParam(currentRoleId);
  const role = studioRoles.find((r) => r.id === currentRoleId);
  if (role?.avatar_key && demoAvatars[role.avatar_key]) {
    selectLocalAvatar(role.avatar_key);
  }
  applyRoleBackgroundConfig(role?.background_config || null);
  if (currentRoleId) {
    void fetch(`/api/v1/emotions?role_id=${encodeURIComponent(currentRoleId)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        const prof = extractEmotionProfilePayload(data);
        if (prof && currentRoleId === roleId) {
          mountController(prof);
          if (prof.idle_avatar_id && media?.mode === 'mock') {
            media.setMockAvatar(prof.idle_avatar_id, { immediate: true });
          }
        }
      })
      .catch(() => {});
  }
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: 'set_role', role_id: currentRoleId }));
  }
  renderSwitchMenu();
  syncNameplate();
}

function mountController(profileData) {
  controller?.dispose();
  controller = new EmotionController(profileData, {
    setAvatar: pushAvatarToServer,
    onStateChange: (snap) => {
      currentEmo = snap.currentEmo || 'neutral';
      syncNameplate();
    },
  });
}

function selectLocalAvatar(avatarKey) {
  const targetManifest = demoAvatars[avatarKey];
  if (!targetManifest || !media || !baseProfile) return;
  stopStageBgCarousel();
  const zeroBake = isZeroBakeAvatar(targetManifest);
  stopShowcasePlayback({ snapToIdle: false, restoreLive: !zeroBake });
  currentAvatarKey = avatarKey;
  stopVirtualPlayback();
  setGenerating(false);
  media.stopAudio();
  syncStagePoster(avatarKey);
  els.stagePoster?.classList.remove('is-faded');

  if (zeroBake && media.mode === 'livetalking') {
    // Zero-bake 3D / animated_talk plays native local MP4s directly — release GPU WebRTC cleanly
    keepalive?.manualDisconnect({ reason: 'switch_zero_bake', switchToMock: true, silent: true });
  }

  media.setManifest(targetManifest, targetManifest.asset_base_url);
  const nextProfile = buildProfileForManifest(baseProfile, targetManifest);
  mountController(nextProfile);
  media.setMockAvatar(nextProfile.idle_avatar_id, { immediate: true });

  if (zeroBake) {
    fadePosterWhenVideoReady();
    if (sessionId) {
      // Inform backend so any live Worker lip-sync session degrades cleanly to mock in-place
      void fetch(`/api/v1/session/${encodeURIComponent(sessionId)}/avatar`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ avatar_id: nextProfile.idle_avatar_id, immediate: true }),
      }).catch(() => {});
    }
  } else if (isGpuWebRTCMode() && media.mode !== 'livetalking') {
    // Switching back from zero-bake 3D to a baked realistic avatar -> seamlessly reconnect GPU WebRTC
    void keepalive?.connectLive({ reason: 'switch_realistic', resetAttempts: true })
      .then(() => fadePosterWhenVideoReady())
      .catch(() => fadePosterWhenVideoReady());
  } else if (sessionId && media?.mode === 'livetalking') {
    void fetch(`/api/v1/session/${encodeURIComponent(sessionId)}/avatar`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ avatar_id: nextProfile.idle_avatar_id, immediate: true }),
    })
      .then((resp) => (resp.ok ? resp.json() : null))
      .then((res) => {
        const resolvedAvatar = res?.resolved_avatar || res?.avatar_id || '';
        if (res?.degraded || (resolvedAvatar && resolvedAvatar !== nextProfile.idle_avatar_id)) {
          appendMessage(
            'tool',
            currentLang === 'en'
              ? `Worker has not baked "${nextProfile.idle_avatar_id}" yet; keeping "${resolvedAvatar || 'current avatar'}" on live WebRTC.`
              : `当前 MuseTalk Worker 尚未烘焙「${nextProfile.idle_avatar_id}」底片，实时画面暂保持「${resolvedAvatar || '当前形象'}」。`,
          );
        }
        fadePosterWhenVideoReady();
      })
      .catch(() => fadePosterWhenVideoReady());
  } else {
    fadePosterWhenVideoReady();
  }
  renderSwitchMenu();
  updateRuntimeModeBadge();
  syncNameplate();
  const matchedRole = studioRoles.find((r) => r.id === currentRoleId);
  applyRoleBackgroundConfig(matchedRole?.avatar_key === avatarKey ? (matchedRole?.background_config || null) : null);
}

function showStageToast(message, kind = 'info') {
  const prev = document.getElementById('stageToastEl');
  if (prev) prev.remove();
  const el = document.createElement('div');
  el.id = 'stageToastEl';
  el.className = `stage-toast ${kind === 'warn' ? 'is-warn' : (kind === 'error' ? 'is-error' : '')}`;
  el.textContent = String(message || '');
  document.body.appendChild(el);
  setTimeout(() => {
    if (el.parentNode) el.remove();
  }, 3600);
}

// ── Real-Time WebGL2 Chroma Key & Minimal Background Strip (green-screen only) ──
const DEFAULT_CHROMA = {
  enabled: false,
  mode: 'auto',
  preset: 'green',
  key_color: '#00FF00',
  similarity: 0.14,
  smoothness: 0.08,
  spill: 0.65,
};
let bgAssets = [];
let bgAssetsLoaded = false;
let previewBgId = null; // session-only memory override (never writes DB)
let activeStageBgSlot = 'a';
let lastAppliedStageBgUrl = '';
let bgState = {
  background_id: null,
  background_url: null,
  chroma: { ...DEFAULT_CHROMA },
};
let chromaCompositor = null;
let chromaLoopId = null;

function isCurrentAvatarGreenScreen() {
  const manifest = demoAvatars[currentAvatarKey] || {};
  const role = studioRoles.find((r) => r.id === currentRoleId && r.avatar_key === currentAvatarKey);
  return manifest.background_preset === 'green_screen'
    || manifest.is_green_screen === true
    || role?.is_green_screen === true
    || role?.avatar_background_preset === 'green_screen';
}

const stageBgCarousel = new BackgroundCarouselController({
  intervalMs: DEFAULT_BG_CAROUSEL_INTERVAL_MS,
  limit: 5,
  onSelect: (item) => {
    if (!isCurrentAvatarGreenScreen()) {
      stageBgCarousel.stop();
      return;
    }
    if (!item || item.isOriginal) {
      previewBgId = ORIGINAL_BG_ID;
      bgState.chroma.enabled = false;
    } else {
      previewBgId = item.id;
      bgState.chroma.enabled = true;
    }
    syncStageChromaRender();
    renderBgStrip();
  },
  onStateChange: () => {
    syncStageBgAutoUi();
  },
});

function stopStageBgCarousel() {
  stageBgCarousel.stop();
  syncStageBgAutoUi();
}

function getEffectiveStageBgId() {
  if (!bgState.chroma.enabled) return ORIGINAL_BG_ID;
  const effectiveBgId = previewBgId === ORIGINAL_BG_ID ? null : (previewBgId || bgState.background_id);
  return effectiveBgId || ORIGINAL_BG_ID;
}

function syncStageBgAutoUi() {
  const isGreen = isCurrentAvatarGreenScreen();
  const running = Boolean(isGreen && stageBgCarousel.isRunning());
  const topBgs = bgAssets.slice(0, 5);
  const curId = getEffectiveStageBgId();
  const bgIdx = topBgs.findIndex((b) => b.id === curId);
  const curBg = bgIdx >= 0 ? topBgs[bgIdx] : null;

  if (els.stageBgAutoBtn) {
    els.stageBgAutoBtn.classList.toggle('active', running);
    els.stageBgAutoBtn.setAttribute('aria-pressed', running ? 'true' : 'false');
    els.stageBgAutoBtn.title = t('stageBgAutoBtnTitle');
    els.stageBgAutoBtn.disabled = !isGreen || (bgAssetsLoaded && topBgs.length === 0);
  }
  if (els.stageBgAutoBtnText) {
    els.stageBgAutoBtnText.textContent = running ? t('stageBgAutoBtnActive') : t('stageBgAutoBtn');
  }
  if (els.stageBgAutoStatus) {
    els.stageBgAutoStatus.classList.toggle('is-active', running || Boolean(curBg));
    if (!isGreen) {
      els.stageBgAutoStatus.textContent = '';
    } else if (curBg) {
      els.stageBgAutoStatus.textContent = `${curBg.display_name || curBg.id} · ${bgIdx + 1}/${topBgs.length}`;
    } else if (running) {
      els.stageBgAutoStatus.textContent = `${t('stageBgOriginalLabel')} · 0/${topBgs.length}`;
    } else {
      els.stageBgAutoStatus.textContent = t('stageBgOriginalLabel');
    }
  }
  if (els.stageBgBtn) {
    els.stageBgBtn.classList.toggle('is-carousel-running', running);
  }
  if (els.stageBgBtnText) {
    if (running) {
      els.stageBgBtnText.textContent = curBg
        ? `${t('stageBgBtnCyclingPrefix')} ${bgIdx + 1}/${topBgs.length}`
        : `${t('stageBgBtnCyclingPrefix')} · ${t('stageBgOriginalLabel')}`;
    } else {
      els.stageBgBtnText.textContent = t('stageBgBtnText');
    }
  }
}

function syncStageBgVisibility() {
  const isGreen = isCurrentAvatarGreenScreen();
  els.stageBgWrap?.classList.toggle('hidden', !isGreen);
  if (!isGreen) {
    stopStageBgCarousel();
    closeBgPopover();
  }
  syncStageBgAutoUi();
  if (els.stageBgConfigLink) {
    const role = studioRoles.find((r) => r.id === currentRoleId && r.avatar_key === currentAvatarKey);
    const avId = role?.avatar_id || currentAvatarKey;
    els.stageBgConfigLink.href = avId
      ? `/admin#avatars?id=${encodeURIComponent(avId)}&tab=background`
      : '/admin#avatars';
  }
}

function ensureChromaCompositor() {
  if (chromaCompositor) return chromaCompositor;
  if (!els.chromaCanvas) return null;
  chromaCompositor = new ChromaKeyCompositor(els.chromaCanvas, {
    onFirstFrame: () => {
      els.stagePoster?.classList.add('is-faded');
      els.stagePoster?.classList.add('hidden');
    },
    onFallback: (reason) => {
      stopStageBgCarousel();
      bgState.chroma.enabled = false;
      stopChromaRenderLoop();
      clearStageBgSlots();
      els.stageFrame?.classList.remove('is-chroma-active');
      els.chromaCanvas?.classList.add('hidden');
      els.stagePoster?.classList.remove('hidden');
      showStageToast(
        reason === 'webgl_context_lost'
          ? (currentLang === 'en' ? 'WebGL2 context lost — reverted to native video.' : 'WebGL2 上下文丢失，已自动回退原生视频播放。')
          : (currentLang === 'en' ? 'WebGL2 unavailable — reverted to native video.' : '当前浏览器不支持 WebGL2，已自动回退原生视频。'),
        'warn',
      );
    },
  });
  return chromaCompositor;
}

function stopChromaRenderLoop() {
  if (chromaLoopId !== null) {
    cancelAnimationFrame(chromaLoopId);
    chromaLoopId = null;
  }
}

function startChromaRenderLoop() {
  stopChromaRenderLoop();
  if (!isCurrentAvatarGreenScreen()) {
    els.stageFrame?.classList.remove('is-chroma-active');
    els.chromaCanvas?.classList.add('hidden');
    return;
  }
  const comp = ensureChromaCompositor();
  if (!comp || !comp.supported) {
    stopStageBgCarousel();
    bgState.chroma.enabled = false;
    clearStageBgSlots();
    els.stageFrame?.classList.remove('is-chroma-active');
    els.chromaCanvas?.classList.add('hidden');
    showStageToast(
      currentLang === 'en' ? 'WebGL2 unavailable — reverted to native video.' : '当前浏览器不支持 WebGL2，已自动回退原生视频。',
      'warn',
    );
    return;
  }
  els.stagePoster?.classList.add('hidden');
  els.stagePoster?.classList.add('is-faded');
  els.stageFrame?.classList.add('is-chroma-active');
  els.chromaCanvas?.classList.remove('hidden');

  const tick = () => {
    if (!bgState.chroma.enabled || !isCurrentAvatarGreenScreen()) {
      chromaLoopId = null;
      return;
    }
    chromaLoopId = requestAnimationFrame(tick);
    const trans = media?.getActiveVideoTransition
      ? media.getActiveVideoTransition()
      : { texA: media?.activeVideoEl || els.avatarVideo, texB: null, fadeAlpha: 0 };
    comp.setParams(bgState.chroma);
    comp.renderFrame(trans.texA, trans.texB, trans.fadeAlpha);
  };
  chromaLoopId = requestAnimationFrame(tick);
}

function clearStageBgSlots() {
  lastAppliedStageBgUrl = '';
  if (els.stageBgSlotA) {
    els.stageBgSlotA.classList.remove('is-active');
    els.stageBgSlotA.style.backgroundImage = '';
  }
  if (els.stageBgSlotB) {
    els.stageBgSlotB.classList.remove('is-active');
    els.stageBgSlotB.style.backgroundImage = '';
  }
  if (els.stageBgLayer) {
    els.stageBgLayer.style.backgroundImage = '';
    els.stageBgLayer.classList.add('hidden');
  }
}

function applyBackgroundLayer() {
  if (!els.stageBgLayer) return;
  if (surfaceMode.forceTransparent) {
    clearStageBgSlots();
    return;
  }
  if (!isCurrentAvatarGreenScreen()) {
    clearStageBgSlots();
    return;
  }
  const effectiveBgId = previewBgId === ORIGINAL_BG_ID ? null : (previewBgId || bgState.background_id);
  const bgObj = effectiveBgId ? bgAssets.find((b) => b.id === effectiveBgId) : null;
  const url = bgObj?.url || (previewBgId ? '' : bgState.background_url) || '';
  if (url && bgState.chroma.enabled) {
    els.stageBgLayer.classList.remove('hidden');
    if (els.stageBgSlotA && els.stageBgSlotB) {
      if (url !== lastAppliedStageBgUrl) {
        const safeUrl = `url("${String(url).replaceAll('"', '%22')}")`;
        const nextSlot = activeStageBgSlot === 'a' ? 'b' : 'a';
        const nextEl = nextSlot === 'a' ? els.stageBgSlotA : els.stageBgSlotB;
        const prevEl = activeStageBgSlot === 'a' ? els.stageBgSlotA : els.stageBgSlotB;
        nextEl.style.backgroundImage = safeUrl;
        nextEl.classList.add('is-active');
        prevEl.classList.remove('is-active');
        activeStageBgSlot = nextSlot;
        lastAppliedStageBgUrl = url;
      }
    } else {
      els.stageBgLayer.style.backgroundImage = `url("${url}")`;
      lastAppliedStageBgUrl = url;
    }
  } else {
    clearStageBgSlots();
  }
}

function syncStageChromaRender() {
  applyBackgroundLayer();
  if (isCurrentAvatarGreenScreen() && bgState.chroma.enabled) {
    startChromaRenderLoop();
  } else {
    stopChromaRenderLoop();
    els.stageFrame?.classList.remove('is-chroma-active');
    els.chromaCanvas?.classList.add('hidden');
    if (media?.mode === 'mock') {
      els.stagePoster?.classList.remove('hidden');
    }
  }
  syncStageBgVisibility();
}

function applyRoleBackgroundConfig(bgCfg) {
  stopStageBgCarousel();
  previewBgId = null;
  if (surfaceMode.forceTransparent) {
    bgState.background_id = null;
    bgState.background_url = null;
    if (isCurrentAvatarGreenScreen()) {
      const ck = bgCfg?.chroma_key || {};
      bgState.chroma = {
        enabled: true,
        mode: ck.mode || 'auto',
        preset: ck.preset || 'green',
        key_color: String(ck.key_color || bgCfg?.default_key_color || '#00FF00').toUpperCase(),
        similarity: Number(ck.similarity ?? 0.14),
        smoothness: Number(ck.smoothness ?? 0.08),
        spill: Number(ck.spill ?? 0.65),
      };
    } else {
      bgState.chroma = { ...DEFAULT_CHROMA, enabled: false };
      showObsNonGreenWarning();
    }
    stageBgCarousel.syncSelected(ORIGINAL_BG_ID);
    syncStageChromaRender();
    els.stagePoster?.classList.add('hidden');
    return;
  }
  if (isCurrentAvatarGreenScreen() && bgCfg && typeof bgCfg === 'object') {
    const ck = bgCfg.chroma_key || {};
    bgState.background_id = bgCfg.background_id || null;
    bgState.background_url = bgCfg.background_url || null;
    bgState.chroma = {
      enabled: Boolean(ck.enabled),
      mode: ck.mode || 'auto',
      preset: ck.preset || 'green',
      key_color: String(ck.key_color || bgCfg.default_key_color || '#00FF00').toUpperCase(),
      similarity: Number(ck.similarity ?? 0.14),
      smoothness: Number(ck.smoothness ?? 0.08),
      spill: Number(ck.spill ?? 0.65),
    };
  } else {
    bgState.background_id = null;
    bgState.background_url = null;
    bgState.chroma = { ...DEFAULT_CHROMA };
  }
  stageBgCarousel.syncSelected(getEffectiveStageBgId());
  syncStageChromaRender();
  renderBgStrip();
}

function renderBgStrip() {
  if (!els.stageBgStripRow) return;
  const effectiveBgId = previewBgId === ORIGINAL_BG_ID ? null : (previewBgId || bgState.background_id);
  const isNone = !effectiveBgId || !bgState.chroma.enabled;
  const tiles = [];
  tiles.push(`
    <button type="button" class="stage-bg-thumb ${isNone ? 'active' : ''}" data-preview-bg="${ORIGINAL_BG_ID}">
      <span class="stage-bg-thumb-plain">${currentLang === 'en' ? 'Original' : '原画面'}</span>
    </button>
  `);
  for (const bg of bgAssets.slice(0, 5)) {
    const active = !isNone && effectiveBgId === bg.id;
    const safeUrl = String(bg.url || '').replaceAll('"', '&quot;');
    const safeName = String(bg.display_name || '').replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
    const safeId = String(bg.id || '').replaceAll('"', '&quot;');
    tiles.push(`
      <button type="button" class="stage-bg-thumb ${active ? 'active' : ''}" data-preview-bg="${safeId}" title="${safeName}">
        <span class="stage-bg-thumb-fill" style="background-image:url('${safeUrl}');"></span>
        <span class="stage-bg-thumb-label">${safeName}</span>
      </button>
    `);
  }
  els.stageBgStripRow.innerHTML = tiles.join('');
  if (els.stageBgStripHint) {
    els.stageBgStripHint.textContent = currentLang === 'en'
      ? 'Session preview only · refreshes to default'
      : '仅当前页面临时预览，刷新即恢复';
  }
  if (els.stageBgConfigLink) {
    els.stageBgConfigLink.textContent = currentLang === 'en'
      ? 'Configure keying in Avatar →'
      : '前往形象设置抠像 →';
  }

  els.stageBgStripRow.querySelectorAll('[data-preview-bg]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (!isCurrentAvatarGreenScreen()) return;
      stopStageBgCarousel();
      const next = btn.dataset.previewBg;
      if (next === ORIGINAL_BG_ID) {
        previewBgId = ORIGINAL_BG_ID;
        bgState.chroma.enabled = false;
      } else {
        previewBgId = next;
        bgState.chroma.enabled = true;
      }
      stageBgCarousel.syncSelected(next || ORIGINAL_BG_ID);
      syncStageChromaRender();
      renderBgStrip();
    });
  });
  syncStageBgAutoUi();
}

async function loadBgAssets() {
  try {
    const resp = await fetch('/api/v1/backgrounds');
    if (!resp.ok) return;
    const data = await resp.json();
    bgAssets = Array.isArray(data?.backgrounds) ? data.backgrounds : [];
    bgAssetsLoaded = true;
    const topFive = bgAssets.slice(0, 5);
    stageBgCarousel.setBackgrounds(topFive);
    stageBgCarousel.syncSelected(getEffectiveStageBgId());
    if (typeof Image === 'function') {
      for (const bg of topFive) {
        if (!bg?.url) continue;
        try {
          const img = new Image();
          img.src = bg.url;
        } catch {}
      }
    }
    renderBgStrip();
    applyBackgroundLayer();
  } catch {
    // Offline or server unavailable
  }
}

function closeBgPopover() {
  els.stageBgStrip?.classList.add('hidden');
  els.stageBgBtn?.classList.remove('active');
  els.stageBgBtn?.setAttribute('aria-expanded', 'false');
}

function positionBgPopover() {
  const strip = els.stageBgStrip;
  const stage = els.stageFrame;
  if (!strip || !stage) return;
  const rect = stage.getBoundingClientRect();
  const stripW = Math.min(440, window.innerWidth - 24);
  let left = rect.right + 16;
  if (left + stripW > window.innerWidth - 12) {
    left = Math.max(12, window.innerWidth - stripW - 16);
  }
  const top = Math.max(64, rect.top + 8);
  strip.style.left = `${Math.round(left)}px`;
  strip.style.top = `${Math.round(top)}px`;
  strip.style.width = `${Math.round(stripW)}px`;
}

function openBgPopover() {
  if (!isCurrentAvatarGreenScreen()) return;
  closeModePopover();
  closeSwitchMenu();
  void loadBgAssets();
  els.stageBgStrip?.classList.remove('hidden');
  els.stageBgBtn?.classList.add('active');
  els.stageBgBtn?.setAttribute('aria-expanded', 'true');
  positionBgPopover();
  renderBgStrip();
}

window.addEventListener('resize', () => {
  if (els.stageBgStrip && !els.stageBgStrip.classList.contains('hidden')) {
    positionBgPopover();
  }
});

async function bootstrap() {
  const hadTokenAtStart = Boolean(embedSessionToken);
  if (surfaceMode.lang) currentLang = surfaceMode.lang;
  applyLanguage(currentLang);

  if (surfaceMode.enableBridge && surfaceMode.parentOrigin && !bridge) {
    bridge = new StagePostMessageBridge({
      expectedOrigin: surfaceMode.parentOrigin,
      onCommand: (cmd) => {
        if (cmd.type === 'set_token' && cmd.token) {
          const nextTok = String(cmd.token).trim();
          const changed = nextTok !== embedSessionToken;
          embedSessionToken = nextTok;
          if (!sessionId && (awaitingEmbedToken || changed || embedBootstrapInFlight)) {
            void retryEmbedBootstrap();
          }
        } else if (cmd.type === 'send_message' && cmd.text) {
          void sendChat(String(cmd.text));
        } else if (cmd.type === 'interrupt') {
          triggerInterrupt();
        } else if (cmd.type === 'set_theme' && (cmd.theme === 'light' || cmd.theme === 'dark')) {
          document.documentElement.setAttribute('data-ta-theme', cmd.theme);
        } else if (cmd.type === 'set_lang' && (cmd.lang === 'zh' || cmd.lang === 'en')) {
          applyLanguage(cmd.lang);
        } else if (cmd.type === 'reset_context') {
          void startNewChat();
        }
      },
    });
    bridge.attach();
    // Announce bridge readiness immediately BEFORE /status & /session to avoid token-mode deadlock
    bridge.emit('talkalive:bridge_ready', { roleId: surfaceMode.roleId, mode: surfaceMode.mode });
  }

  if (surfaceMode.enableKiosk) {
    kioskChrome = mountKioskChrome(document, {
      lang: currentLang,
      onSubmitToken: async (tok) => {
        const res = await kioskCtrl.pairWithToken(tok);
        if (res.ok) {
          window.location.reload();
        }
        return res;
      },
      onResetVisitor: () => {
        kioskCtrl?.markActivity();
      },
    });
    kioskCtrl = new KioskController({
      idleResetS: surfaceMode.idleResetS,
      onLockChange: (locked, reason) => kioskChrome?.setLocked(locked, reason),
      onCountdownTick: (rem) => kioskChrome?.setCountdown(rem, KIOSK_COUNTDOWN_WARN_S),
      onAutoReset: () => {
        void startNewChat();
      },
      onPendingRoleSwitch: (nextRoleId) => {
        if (nextRoleId && nextRoleId !== currentRoleId) {
          window.location.reload();
        }
      },
      isIdle: () => !isGenerating && !(media?.isAudioActive?.()),
      hasConversation: () => Boolean(els.chatLog && !els.chatLog.classList.contains('hidden') && els.chatLog.children.length > 0),
      getCurrentRoleId: () => currentRoleId,
    });
    if (surfaceMode.rejectedQueryDeviceToken) {
      window.history?.replaceState?.(null, '', '/?kiosk=1');
      kioskCtrl.setLocked(true, 'query_token_forbidden');
      return;
    }
    if (surfaceMode.hashDeviceToken) {
      const pairRes = await kioskCtrl.pairWithHashToken(
        surfaceMode.hashDeviceToken,
        window.location.pathname + window.location.search,
        window.location.hash,
      );
      if (!pairRes.ok) return;
    } else {
      const existing = await kioskCtrl.checkExistingSession();
      if (!existing.ok && existing.status === 401) return;
    }
    for (const evtName of ['pointerdown', 'keydown', 'touchstart']) {
      document.addEventListener(evtName, () => kioskCtrl?.markActivity(), { passive: true });
    }
    kioskCtrl.startHeartbeat();
    kioskCtrl.startIdleWatch();
  }

  const stResp = await fetch('/api/v1/status', {
    credentials: 'same-origin',
    headers: getRuntimeAuthHeaders(),
  });
  if (!stResp.ok) {
    const errPayload = await stResp.json().catch(() => ({}));
    if (stResp.status === 401 && surfaceMode.enableBridge) {
      if (!hadTokenAtStart && embedSessionToken) {
        void retryEmbedBootstrap();
      } else {
        awaitingEmbedToken = true;
        bridge?.emit('talkalive:token_required', { roleId: surfaceMode.roleId, status: 401 });
      }
      return;
    }
    bridge?.emit('talkalive:error', { status: stResp.status, code: errPayload.code || 'STATUS_FAILED', message: errPayload.message || 'Unauthorized' });
    throw new Error(errPayload.message || `HTTP ${stResp.status}`);
  }
  const st = await stResp.json();
  if (st.auth_mode === 'token' && surfaceMode.enableBridge && !hadTokenAtStart) {
    if (!embedSessionToken) {
      awaitingEmbedToken = true;
      bridge?.emit('talkalive:token_required', { roleId: surfaceMode.roleId, authMode: 'token' });
    } else {
      // Token arrived via postMessage while unauthenticated /status was in flight;
      // exit cleanly so bootstrapRunner performs a single authenticated rerun (never double-POST /session).
      void retryEmbedBootstrap();
    }
    return;
  }
  activeLipsyncBackend = st.active?.lipsync || 'mock';
  gpuLipsyncBackend = activeLipsyncBackend !== 'mock' ? activeLipsyncBackend : '';
  userForcedMock = activeLipsyncBackend === 'mock';
  activeTtsProvider = st.active?.tts || 'edge_tts';
  activeTtsVoice = st.tts?.voice || '';
  toolsEnabled = Boolean(st.active?.tools && st.active.tools !== 'off');
  ttsEnabled = activeTtsProvider !== 'off';
  hasLlmKey = Boolean(st.has_llm_key);
  syncModePopoverContent();

  asrActive = surfaceMode.mic === 'off' ? false : ((st.active?.asr || 'off') !== 'off');
  updateMicButton();

  const urlParams = new URLSearchParams(window.location.search || '');
  const queryRoleId = surfaceMode.roleId || urlParams.get('role') || urlParams.get('role_id') || '';
  const shouldOpenBg = surfaceMode.showBgControls && urlParams.get('open_bg') === '1';

  demoAvatars = st.demo_avatars && typeof st.demo_avatars === 'object' ? st.demo_avatars : {};
  runtimeModeInfo = st.runtime_mode || null;
  studioRoles = Array.isArray(st.roles) ? st.roles : [];
  currentRoleId = (queryRoleId && studioRoles.some((r) => r.id === queryRoleId))
    ? queryRoleId
    : (st.default_role_id || studioRoles[0]?.id || '');
  const defaultRole = studioRoles.find((r) => r.id === currentRoleId);
  if (surfaceMode.enableKiosk && defaultRole?.embed_config?.kiosk_idle_reset_s && !urlParams.has('idle_reset')) {
    kioskCtrl?.setIdleResetSeconds(defaultRole.embed_config.kiosk_idle_reset_s);
  }
  const fallbackReadyKey = Object.keys(demoAvatars).find((k) => isAvatarAvailableForStage(k))
    || Object.keys(demoAvatars)[0]
    || 'female';
  currentAvatarKey = (defaultRole?.avatar_key && isAvatarAvailableForStage(defaultRole.avatar_key))
    ? defaultRole.avatar_key
    : (isAvatarAvailableForStage(st.default_avatar) ? st.default_avatar : fallbackReadyKey);
  const initialManifest = demoAvatars[currentAvatarKey] || st.demo_avatar || {};
  baseProfile = st.profile;
  let initialProfile = buildProfileForManifest(baseProfile, initialManifest);
  if (currentRoleId) {
    try {
      const emoResp = await fetch(`/api/v1/emotions?role_id=${encodeURIComponent(currentRoleId)}`);
      if (emoResp.ok) {
        const emoData = await emoResp.json();
        const resolvedProfile = extractEmotionProfilePayload(emoData);
        if (resolvedProfile) initialProfile = resolvedProfile;
      }
    } catch {
      // fallback to manifest-derived profile
    }
  }

  syncStagePoster(currentAvatarKey);
  syncMuteIcon();

  keepalive = new StageKeepaliveController({
    kioskMode: surfaceMode.enableKiosk,
    isGpuMode: () => isGpuWebRTCMode(),
    isDocumentHidden: () => Boolean(typeof document !== 'undefined' && document.hidden),
    isMediaLive: () => media?.mode === 'livetalking',
    connectWebRTC: () => connectLiveSessionWebRTC(),
    disconnectWebRTC: (opts) => media?.disconnectWebRTC(opts),
    stopShowcaseOnBackground: () => {
      stopShowcasePlayback({
        snapToIdle: media?.mode === 'mock',
        restoreLive: media?.mode === 'livetalking',
        showNotice: false,
      });
    },
    onUnexpectedDrop: () => {
      stopShowcasePlayback({ snapToIdle: true, restoreLive: false, showNotice: false });
      stopVirtualPlayback();
      setGenerating(false);
      currentEmo = 'neutral';
      syncNameplate();
      fadePosterWhenVideoReady();
    },
    onLinkStateChange: () => {
      updateRuntimeModeBadge();
    },
    sendWsPing: (ts) => {
      if (!ws || ws.readyState !== WebSocket.OPEN) return false;
      try {
        ws.send(JSON.stringify({ type: 'ping', ts }));
        return true;
      } catch {
        return false;
      }
    },
    reconnectWs: () => {
      if (wsShouldReconnect && sessionId) connectWebSocket();
    },
    onWsSessionGone: async () => {
      try {
        await createFreshBackendSession(isGpuWebRTCMode() ? activeLipsyncBackend : 'mock');
        return true;
      } catch {
        return false;
      }
    },
    isWsOpenOrConnecting: () => Boolean(
      ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING),
    ),
  });

  media = new TalkAliveMediaClient({
    videoEl: els.avatarVideo,
    canvasEl: els.avatarCanvas,
    manifest: initialManifest,
    assetBaseUrl: initialManifest.asset_base_url || '/assets/demo-avatar',
    iceServers: st.ice_servers,
    lang: currentLang,
    disconnectedGraceMs: WEBRTC_DISCONNECTED_GRACE_MS,
    onWebRTCStateChange: (ev) => {
      keepalive?.handleWebRTCStateEvent(ev);
      if (ev?.state === 'connected') renderIceDiagnosticCard(null);
    },
    onIceDiagnostic: (diag) => {
      renderIceDiagnosticCard(diag);
    },
    onWeakNetwork: (weak) => {
      renderWeakNetBanner(weak);
    },
    onSpeakingEnded: () => {
      setGenerating(false);
      controller?.ended(activeTurnId);
    },
  });
  media.setForceTransparent(surfaceMode.forceTransparent);
  media.setAuthHeadersProvider(() => getRuntimeAuthHeaders());
  media.setSoundEnabled(ttsEnabled);

  renderSwitchMenu();
  updateRuntimeModeBadge();
  applyLanguage(currentLang);

  const sessResp = await fetch('/api/v1/session', {
    method: 'POST',
    credentials: 'same-origin',
    headers: getRuntimeAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      backend: isGpuWebRTCMode() ? activeLipsyncBackend : 'mock',
      avatar_id: initialProfile.idle_avatar_id,
      channel: surfaceMode.mode === 'standard' ? 'stage' : surfaceMode.mode,
      ...(currentRoleId ? { role_id: currentRoleId } : {}),
    }),
  });
  if (!sessResp.ok) {
    const errPayload = await sessResp.json().catch(() => ({}));
    if (sessResp.status === 401 && surfaceMode.enableBridge) {
      if (!hadTokenAtStart && embedSessionToken) {
        void retryEmbedBootstrap();
      } else {
        awaitingEmbedToken = true;
        bridge?.emit('talkalive:token_required', { roleId: currentRoleId || surfaceMode.roleId, status: 401 });
      }
      return;
    }
    bridge?.emit('talkalive:error', { status: sessResp.status, code: errPayload.code || 'SESSION_FAILED', message: errPayload.message || 'Session denied' });
    throw new Error(errPayload.message || `HTTP ${sessResp.status}`);
  }
  const sess = await sessResp.json();
  sessionId = sess.session_id;
  // Prefer the session-scoped ICE list: anonymous /status only exposes STUN in public token mode.
  media.setIceServers(sess.ice_servers);

  mountController(initialProfile);
  media.setMockAvatar(initialProfile.idle_avatar_id);
  if (sess.webrtc_required) {
    const ok = await keepalive.connectLive({ reason: 'bootstrap', resetAttempts: true });
    if (!ok) {
      appendMessage('error', `${t('workerFallbackPrefix')}${t('workerFallbackSuffix')}`);
      media.disconnectWebRTC({ reason: 'connect_failed', silent: true });
    } else if (typeof document !== 'undefined' && document.hidden) {
      keepalive.handleVisibilityChange();
    }
  } else {
    keepalive.setInitialMode(false);
  }
  connectWebSocket();
  applyRoleBackgroundConfig(defaultRole?.background_config || null);
  if (shouldOpenBg) openBgPopover();
  const readyRoleName = defaultRole ? localizeSeedText(defaultRole.name, currentLang) : '';
  const readyPosterUrl = getAvatarPosterUrl({ avatar_key: currentAvatarKey, manifest: initialManifest });
  bridge?.emit('talkalive:ready', {
    sessionId,
    roleId: currentRoleId,
    roleName: readyRoleName,
    avatarPoster: readyPosterUrl,
    mode: surfaceMode.mode,
  });
}

// Background Strip Event Bindings (session-only temporary preview)
els.stageBgBtn?.addEventListener('click', (e) => {
  e.stopPropagation();
  if (!isCurrentAvatarGreenScreen()) return;
  const willOpen = els.stageBgStrip?.classList.contains('hidden');
  if (willOpen) openBgPopover();
  else closeBgPopover();
});
els.stageBgStrip?.addEventListener('click', (e) => e.stopPropagation());
els.stageBgAutoBtn?.addEventListener('click', async (e) => {
  e.stopPropagation();
  if (!isCurrentAvatarGreenScreen()) return;
  if (stageBgCarousel.isRunning()) {
    stopStageBgCarousel();
    return;
  }
  if (bgAssets.length === 0) {
    await loadBgAssets();
    if (!isCurrentAvatarGreenScreen()) return;
  }
  const topFive = bgAssets.slice(0, 5);
  if (topFive.length === 0) {
    showStageToast(t('stageBgEmptyHint'), 'warn');
    return;
  }
  stageBgCarousel.setBackgrounds(topFive);
  stageBgCarousel.syncSelected(getEffectiveStageBgId());
  stageBgCarousel.start({ advanceIfOriginal: true });
});

// Event bindings
els.runtimeModeTopBadge?.addEventListener('click', (e) => {
  e.stopPropagation();
  const linkState = keepalive?.getLinkState();
  if (isGpuWebRTCMode() && (linkState === 'disconnected' || linkState === 'paused_background')) {
    void triggerManualWebRTCReconnect();
    return;
  }
  const willOpen = els.modePopover.classList.contains('hidden');
  closeSwitchMenu();
  els.modePopover.classList.toggle('hidden', !willOpen);
  els.runtimeModeTopBadge.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
});

els.stageReconnectPill?.addEventListener('click', (e) => {
  e.stopPropagation();
  void triggerManualWebRTCReconnect();
});

els.stageIceDismissBtn?.addEventListener('click', (e) => {
  e.stopPropagation();
  renderIceDiagnosticCard(null);
});

els.stageIceFallbackBtn?.addEventListener('click', (e) => {
  e.stopPropagation();
  userForcedMock = true;
  renderIceDiagnosticCard(null);
  renderWeakNetBanner(null);
  keepalive?.manualDisconnect({ reason: 'switch_mock', switchToMock: true });
  updateRuntimeModeBadge();
});

els.stageIceResumeBtn?.addEventListener('click', async (e) => {
  e.stopPropagation();
  const diag = activeIceDiag;
  renderIceDiagnosticCard(null);
  if (diag?.canResumePlayback && media) {
    await media.resumePlayback();
    return;
  }
  void triggerManualWebRTCReconnect();
});

els.stageSwitchBtn?.addEventListener('click', (e) => {
  e.stopPropagation();
  const willOpen = els.stageSwitchMenu.classList.contains('hidden');
  closeModePopover();
  els.stageSwitchMenu.classList.toggle('hidden', !willOpen);
  els.stageSwitchBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
});

els.stageMuteBtn?.addEventListener('click', () => {
  ttsEnabled = !ttsEnabled;
  syncMuteIcon();
  if (!ttsEnabled) media?.stopAudio();
});

document.addEventListener('click', (e) => {
  if (!els.modePopover?.contains(e.target) && !els.runtimeModeTopBadge?.contains(e.target)) {
    closeModePopover();
  }
  if (!els.stageSwitchMenu?.contains(e.target) && !els.stageSwitchBtn?.contains(e.target)) {
    closeSwitchMenu();
  }
  if (!els.stageBgStrip?.contains(e.target) && !els.stageBgBtn?.contains(e.target)) {
    closeBgPopover();
  }
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    closeModePopover();
    closeSwitchMenu();
    closeBgPopover();
  }
});

els.langZhBtn?.addEventListener('click', () => applyLanguage('zh'));
els.langEnBtn?.addEventListener('click', () => applyLanguage('en'));

els.sendBtn?.addEventListener('click', () => sendChat(els.chatInput.value));
els.chatInput?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendChat(els.chatInput.value);
  }
});
els.interruptBtn?.addEventListener('click', triggerInterrupt);
els.newChatBtn?.addEventListener('click', () => void startNewChat());
els.micBtn?.addEventListener('click', toggleMicRecording);
els.rehearsalBannerBtn?.addEventListener('click', triggerRehearsal);
els.quickPromptShowcase?.addEventListener('click', triggerRehearsal);

for (const btn of document.querySelectorAll('.quick-prompt')) {
  btn.onclick = () => runQuickPromptCard(btn.dataset.promptKey || '', btn.dataset.prompt || '');
}

void bootstrapRunner.start();
