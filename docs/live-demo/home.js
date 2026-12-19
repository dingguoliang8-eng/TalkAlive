/**
 * TalkAlive Showcase Landing Page (Route A — index.html)
 * Pure ES module, zero build, zero framework.
 */

const LANG_STORAGE_KEY = 'talkalive_live_demo_lang';

const HERO_AVATARS = {
  female: {
    idle: './assets/demo-avatar/demo_idle.mp4',
    welcome: './assets/demo-avatar/showcase/zh_rehearsal_1_welcome.mp4',
    welcomeEn: './assets/demo-avatar/showcase/en_rehearsal_1_welcome.mp4',
    specZh: '展厅 · 女主 · HD',
    specEn: 'Showroom · Female · HD',
  },
  male: {
    idle: './assets/demo-avatar-male/demo_male_idle.mp4',
    welcome: './assets/demo-avatar-male/showcase/zh_rehearsal_1_welcome.mp4',
    welcomeEn: './assets/demo-avatar-male/showcase/en_rehearsal_1_welcome.mp4',
    specZh: '展厅 · 男主 · HD',
    specEn: 'Showroom · Male · HD',
  },
  '3d': {
    idle: './assets/demo-avatar-3d/demo_3d_idle.mp4',
    welcome: './assets/demo-avatar-3d/showcase/zh_rehearsal_1_welcome.mp4',
    welcomeEn: './assets/demo-avatar-3d/showcase/en_rehearsal_1_welcome.mp4',
    specZh: '3D 卡通 · HD',
    specEn: 'Stylized 3D · HD',
  },
};

const I18N = {
  zh: {
    htmlLang: 'zh-CN',
    pageTitle: 'TalkAlive — 开源实时数字人引擎',
    navStage: '展厅',
    navScenes: '场景',
    navBuild: '自建教程',
    navTry: '立即体验',
    langToggle: 'EN',
    heroEyebrow: 'Apache-2.0 · 开源实时数字人引擎',
    heroTitle: '让每一张照片，<br />开口即生。',
    heroSub: '从展厅讲解、带货直播到风格化 3D 卡通，打开浏览器即可体验自然表情切换、中英双语对话与实时打断。',
    heroTry: '立即体验',
    heroInputPlaceholder: '输入一句话或直接开口说话…',
    heroRecordTitle: '进入录音对话',
    heroCallTitle: '进入持续通话',
    heroSendTitle: '发送并打开体验台',
    pillFemale: '展厅女主',
    pillMale: '展厅男主',
    pill3d: '3D 卡通',
    galleryEyebrow: 'Scenes',
    galleryTitle: '三类典型场景，一套引擎驱动',
    gallerySub: '同一套角色动作编排与语音交互流程，覆盖企业展厅、直播带货与风格化角色表达。',
    galleryCompareLink: '同态并排对比',
    cardShowroomTitle: '展厅写实 · 女 / 男',
    cardShowroomDesc: '9 态无缝动作与 24 条有声片段，支持自然迎宾、讲解切换与实时对话打断。',
    cardLiveTitle: '带货直播 · 动作演绎',
    cardLiveDesc: '覆盖迎宾、讲解、展示、比心等高频直播肢体动作，支持同态画质并排对比。',
    card3dTitle: '3D 卡通 · 风格化',
    card3dDesc: '面向教育陪伴与内容 IP 的风格化 3D 角色包，支持中英双语实时互动。',
    cardActionTry: '进入体验台',
    cardActionPreview: '查看动作与对比',
    buildEyebrow: 'Self-Host',
    buildTitle: '3 步，用一张照片部署自己的数字人',
    buildSub: '完全开源、本地可控。准备好正脸照片与项目配置即可生成多态角色包并启动服务。',
    step1Title: '准备一张正脸照片',
    step1Desc: '光线均匀、表情自然的半身或胸像照片，无需绿幕棚拍。',
    step2Title: '生成多态角色包',
    step2Desc: '使用 avatar-pack 自动生成多角度讲解、迎宾与待机循环动作资产。',
    step3Title: '一键启动服务',
    step3Desc: '通过 Docker Compose 或本地 Python 启动，随时在体验台填入你的后端地址。',
    copyBtn: '复制命令',
    copiedBtn: '已复制',
    ctaTitle: '打开体验台，立刻开始对话',
    ctaSub: '支持文字、半双工录音与持续通话打断；也可在内存态填入自己的 OpenAI 兼容接口自由对话。',
    ctaBtn: '打开体验台',
    footerTagline: '开源实时数字人引擎，连接多态动作编排与自然语音对话。',
    footerColProduct: '产品体验',
    footerStudio: '体验台',
    footerCompare: '同态并排对比',
    footer3d: '3D 卡通角色',
    footerColDocs: '文档与源码',
    footerReadme: '快速开始指南',
    footerDeploy: '部署文档',
    footerColLicense: '开源协议',
    footerThirdParty: '第三方声明',
    footerNote: '纯静态展示站 · 自带 Key 仅存浏览器内存',
  },
  en: {
    htmlLang: 'en',
    pageTitle: 'TalkAlive — Open-Source Realtime Digital Human',
    navStage: 'Stage',
    navScenes: 'Scenes',
    navBuild: 'Self-Host',
    navTry: 'Open Studio',
    langToggle: '中文',
    heroEyebrow: 'Apache-2.0 · Open-Source Realtime Digital Human',
    heroTitle: 'Bring every portrait<br />to voice.',
    heroSub: 'Explore showroom presenters, livestream gestures, and stylized 3D characters with live bilingual speech and barge-in right in your browser.',
    heroTry: 'Open Studio',
    heroInputPlaceholder: 'Type a line or start talking…',
    heroRecordTitle: 'Open in Record mode',
    heroCallTitle: 'Open in Call mode',
    heroSendTitle: 'Send & open Studio',
    pillFemale: 'Showroom Female',
    pillMale: 'Showroom Male',
    pill3d: 'Stylized 3D',
    galleryEyebrow: 'Scenes',
    galleryTitle: 'Three scenes, one open engine',
    gallerySub: 'Unified motion choreography and voice interaction across showroom, livestream, and stylized 3D personas.',
    galleryCompareLink: 'Compare side-by-side',
    cardShowroomTitle: 'Showroom · Female / Male',
    cardShowroomDesc: '9-state seamless motion with 24 spoken demo clips, welcoming intros, and instant interruption.',
    cardLiveTitle: 'Livestream · Gestures',
    cardLiveDesc: 'Welcome, pitch, showcase, and heart gestures ready for side-by-side resolution comparison.',
    card3dTitle: 'Stylized 3D Character',
    card3dDesc: 'Expressive 3D character pack built for interactive education and creative IP storytelling.',
    cardActionTry: 'Open in Studio',
    cardActionPreview: 'Explore & compare',
    buildEyebrow: 'Self-Host',
    buildTitle: 'Deploy yours in 3 steps from a single photo',
    buildSub: 'Open source and self-hosted. Turn one portrait into a multi-state avatar pack and launch locally.',
    step1Title: 'Prepare one portrait',
    step1Desc: 'A clear, evenly lit front-facing photo works without a green screen studio.',
    step2Title: 'Build the avatar pack',
    step2Desc: 'Generate multi-angle explain, welcome, and seamless idle loops with avatar-pack.',
    step3Title: 'Launch your runtime',
    step3Desc: 'Start via Docker Compose or local Python and connect your URL inside Studio anytime.',
    copyBtn: 'Copy command',
    copiedBtn: 'Copied',
    ctaTitle: 'Step into Studio and start talking',
    ctaSub: 'Switch between text, half-duplex record, and continuous call with barge-in, or bring your own OpenAI-compatible key in memory.',
    ctaBtn: 'Open Studio',
    footerTagline: 'Open-source realtime digital human engine uniting motion choreography with live voice.',
    footerColProduct: 'Product',
    footerStudio: 'Studio',
    footerCompare: 'Side-by-side compare',
    footer3d: 'Stylized 3D',
    footerColDocs: 'Docs & Source',
    footerReadme: 'Quickstart guide',
    footerDeploy: 'Deployment docs',
    footerColLicense: 'License',
    footerThirdParty: 'Third-party notices',
    footerNote: 'Static showcase · BYOK keys stay in browser memory only',
  },
};

function detectInitialLang() {
  const params = new URLSearchParams(window.location.search);
  const q = (params.get('lang') || '').toLowerCase();
  if (q === 'en' || q === 'zh') return q;
  try {
    const saved = localStorage.getItem(LANG_STORAGE_KEY);
    if (saved === 'en' || saved === 'zh') return saved;
  } catch {
    // ignore storage restrictions
  }
  return 'zh';
}

function detectInitialAvatar() {
  const params = new URLSearchParams(window.location.search);
  const raw = (params.get('avatar') || '').toLowerCase();
  return Object.hasOwn(HERO_AVATARS, raw) ? raw : 'female';
}

let currentLang = detectInitialLang();
let currentAvatar = detectInitialAvatar();
let soundOn = false;

const heroVideo = document.getElementById('heroStageVideo');
const heroSpec = document.getElementById('heroStageSpec');
const heroMuteBtn = document.getElementById('heroMuteBtn');
const heroMuteIconOff = document.getElementById('heroMuteIconOff');
const heroMuteIconOn = document.getElementById('heroMuteIconOn');
const langBtn = document.getElementById('homeLangBtn');
const mobileMenuBtn = document.getElementById('mobileMenuBtn');
const mobileDrawer = document.getElementById('mobileDrawer');
const heroComposer = document.getElementById('heroComposer');
const heroInput = document.getElementById('heroInput');
const heroRecordBtn = document.getElementById('heroRecordBtn');
const heroCallBtn = document.getElementById('heroCallBtn');
const heroCliCopyBtn = document.getElementById('homeCliCopyBtn');
const heroCliCode = document.getElementById('homeCliCode');

function buildStudioUrl(extra = {}) {
  const params = new URLSearchParams();
  params.set('avatar', currentAvatar);
  params.set('lang', currentLang);
  for (const [k, v] of Object.entries(extra)) {
    if (v) params.set(k, v);
  }
  return `./studio.html?${params.toString()}`;
}

function updateStudioLinks() {
  const navTry = document.getElementById('navStudioBtn');
  const heroTry = document.getElementById('heroTryBtn');
  if (navTry) navTry.href = buildStudioUrl();
  if (heroTry) heroTry.href = buildStudioUrl();
}

function applyLanguage(lang) {
  currentLang = lang === 'en' ? 'en' : 'zh';
  const dict = I18N[currentLang];
  document.documentElement.lang = dict.htmlLang;
  document.title = dict.pageTitle;
  try {
    localStorage.setItem(LANG_STORAGE_KEY, currentLang);
  } catch {
    // ignore
  }

  for (const el of document.querySelectorAll('[data-i18n]')) {
    const key = el.dataset.i18n;
    if (dict[key]) el.textContent = dict[key];
  }
  for (const el of document.querySelectorAll('[data-i18n-html]')) {
    const key = el.dataset.i18nHtml;
    if (dict[key]) el.innerHTML = dict[key];
  }
  for (const el of document.querySelectorAll('[data-i18n-placeholder]')) {
    const key = el.dataset.i18nPlaceholder;
    if (dict[key]) el.setAttribute('placeholder', dict[key]);
  }
  for (const el of document.querySelectorAll('[data-i18n-title]')) {
    const key = el.dataset.i18nTitle;
    if (dict[key]) el.setAttribute('title', dict[key]);
  }
  if (langBtn) langBtn.textContent = dict.langToggle;
  updateHeroSpec();
  updateStudioLinks();
}

function updateHeroSpec() {
  const preset = HERO_AVATARS[currentAvatar] || HERO_AVATARS.female;
  if (heroSpec) {
    heroSpec.textContent = currentLang === 'en' ? preset.specEn : preset.specZh;
  }
}

function switchHeroAvatar(avatarKey) {
  if (!Object.hasOwn(HERO_AVATARS, avatarKey)) return;
  currentAvatar = avatarKey;
  const preset = HERO_AVATARS[avatarKey];
  for (const btn of document.querySelectorAll('[data-hero-avatar]')) {
    btn.classList.toggle('active', btn.dataset.heroAvatar === avatarKey);
  }
  if (heroVideo) {
    const nextSrc = soundOn
      ? (currentLang === 'en' ? preset.welcomeEn : preset.welcome)
      : preset.idle;
    heroVideo.src = nextSrc;
    heroVideo.muted = !soundOn;
    heroVideo.play().catch(() => {});
  }
  updateHeroSpec();
  updateStudioLinks();
}

function toggleHeroSound() {
  soundOn = !soundOn;
  const preset = HERO_AVATARS[currentAvatar] || HERO_AVATARS.female;
  if (heroMuteBtn) {
    heroMuteBtn.setAttribute('aria-pressed', String(soundOn));
    heroMuteBtn.setAttribute('aria-label', soundOn ? '静音' : '开启声音');
    heroMuteBtn.setAttribute('title', soundOn ? '静音' : '开启声音');
  }
  heroMuteIconOff?.classList.toggle('hidden', soundOn);
  heroMuteIconOn?.classList.toggle('hidden', !soundOn);
  if (heroVideo) {
    heroVideo.src = soundOn
      ? (currentLang === 'en' ? preset.welcomeEn : preset.welcome)
      : preset.idle;
    heroVideo.muted = !soundOn;
    heroVideo.play().catch(() => {});
  }
}

if (langBtn) {
  langBtn.onclick = () => applyLanguage(currentLang === 'zh' ? 'en' : 'zh');
}

if (heroMuteBtn) {
  heroMuteBtn.onclick = toggleHeroSound;
}

for (const btn of document.querySelectorAll('[data-hero-avatar]')) {
  btn.onclick = () => switchHeroAvatar(btn.dataset.heroAvatar);
}

if (mobileMenuBtn && mobileDrawer) {
  mobileMenuBtn.onclick = () => {
    const isHidden = mobileDrawer.classList.toggle('hidden');
    mobileMenuBtn.setAttribute('aria-expanded', String(!isHidden));
  };
  for (const link of mobileDrawer.querySelectorAll('a')) {
    link.onclick = () => {
      mobileDrawer.classList.add('hidden');
      mobileMenuBtn.setAttribute('aria-expanded', 'false');
    };
  }
}

if (heroComposer) {
  heroComposer.onsubmit = (e) => {
    e.preventDefault();
    const q = (heroInput?.value || '').trim();
    window.location.href = buildStudioUrl(q ? { q } : {});
  };
}

if (heroRecordBtn) {
  heroRecordBtn.onclick = () => {
    window.location.href = buildStudioUrl({ mode: 'record' });
  };
}

if (heroCallBtn) {
  heroCallBtn.onclick = () => {
    window.location.href = buildStudioUrl({ mode: 'call' });
  };
}

if (heroCliCopyBtn && heroCliCode) {
  heroCliCopyBtn.onclick = async () => {
    const text = heroCliCode.textContent || '';
    const span = heroCliCopyBtn.querySelector('span');
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement('textarea');
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    if (span) {
      span.textContent = I18N[currentLang].copiedBtn;
      setTimeout(() => {
        span.textContent = I18N[currentLang].copyBtn;
      }, 1800);
    }
  };
}

applyLanguage(currentLang);
switchHeroAvatar(currentAvatar);
