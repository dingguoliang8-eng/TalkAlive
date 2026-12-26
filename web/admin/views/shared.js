/**
 * Shared view helpers, icons, formatting utilities, and non-invasive EN builtin seed mapping
 * for TalkAlive Studio views and Stage console (?v=43).
 */

import { escapeHtml } from '../api.js?v=43';

/**
 * Non-invasive display-only EN translations for SQLite builtin Chinese seed strings.
 * Only applied when UI language is `en` and the exact string matches a builtin seed;
 * never mutates database records or user-edited custom names.
 */
export const BUILTIN_SEED_EN_MAP = {
  '默认助手': 'Default Assistant',
  '开箱即用默认角色（绑定演示形象与中文晓晓音色）': 'Out-of-the-box default role (demo avatar + Xiaoxiao voice)',
  '你好！欢迎体验 TalkAlive 实时数字人。': 'Hello! Welcome to TalkAlive real-time digital human.',
  '你好，欢迎体验 TalkAlive 实时数字人引擎。': 'Hello! Welcome to TalkAlive real-time digital human runtime.',
  '展厅女顾问': 'Showroom Hostess',
  '展厅男顾问': 'Showroom Host',
  '白西装讲解员': 'White-Suit Presenter',
  '暖光桌播主播': 'Warm Studio Host',
  '美妆种草主播': 'Beauty Livestream Host',
  '国风 3D 少女': 'Stylized 3D Host',
  'Ollama 本地模型模板': 'Ollama Local Model',
  'Ollama 本地模型': 'Ollama Local Model',
  'OpenAI 兼容 LLM 模板': 'OpenAI-Compatible LLM',
  'OpenAI 兼容 LLM': 'OpenAI-Compatible LLM',
  'SenseVoice 本地识别模板': 'SenseVoice Local ASR',
  'SenseVoice 本地识别': 'SenseVoice Local ASR',
  'GPU 实时口型 Worker 模板': 'GPU Lip-Sync Worker',
  'GPU 实时口型 Worker': 'GPU Lip-Sync Worker',
  'RAGFlow 知识库模板': 'RAGFlow Knowledge Base',
  'RAGFlow 知识库': 'RAGFlow Knowledge Base',
  '关闭语音识别（纯文字）': 'ASR Disabled (Text Only)',
  'Edge-TTS（中文晓晓）': 'Edge-TTS (Xiaoxiao)',
  '静音字幕（关闭 TTS）': 'Muted Subtitles (TTS Off)',
  'Mock 渲染（纯 CPU 演练）': 'Mock Renderer (CPU Rehearsal)',
  '内置本地知识库': 'Built-in Local KB',
  '内置工具集（时间 / 搜索 / 天气 / 新闻）': 'Built-in Tools (Time / Search / Weather / News)',
  '关闭工具调用': 'Tools Disabled',
};

export function localizeSeedText(raw, lang = 'zh') {
  const s = String(raw ?? '');
  if (lang !== 'en') return s;
  const trimmed = s.trim();
  if (!trimmed) return s;
  if (Object.prototype.hasOwnProperty.call(BUILTIN_SEED_EN_MAP, trimmed)) {
    return BUILTIN_SEED_EN_MAP[trimmed];
  }
  return s;
}

/**
 * Format a model config title for list display:
 * - In EN: maps builtin Chinese seed titles to clean English without touching DB.
 * - In ZH: strips redundant trailing "模板" on enabled configs so active rows read cleanly.
 */
export function formatModelConfigDisplayName(mcOrName, lang = 'zh', opts = {}) {
  const isObj = mcOrName && typeof mcOrName === 'object';
  const raw = String(isObj ? (mcOrName.name || '') : (mcOrName || '')).trim();
  const isEnabled = opts.isEnabled !== undefined ? Boolean(opts.isEnabled) : Boolean(isObj && mcOrName.is_enabled);
  if (!raw) return '';
  if (lang === 'en') {
    const mapped = localizeSeedText(raw, 'en');
    if (mapped !== raw) return mapped;
    if (isEnabled && raw.endsWith('模板')) {
      const stripped = raw.replace(/模板$/u, '').trim();
      return localizeSeedText(stripped, 'en') || stripped || raw;
    }
    return mapped;
  }
  if (isEnabled && raw.endsWith('模板')) {
    return raw.replace(/模板$/u, '').trim() || raw;
  }
  return raw;
}

export function formatShortTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatClockTime(date = new Date()) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function formatIdleDuration(seconds, lang = 'zh') {
  const n = Math.max(0, Math.floor(Number(seconds || 0)));
  if (n < 60) return lang === 'en' ? `${n}s` : `${n} 秒`;
  const m = Math.floor(n / 60);
  const s = n % 60;
  if (m < 60) {
    return lang === 'en'
      ? (s > 0 ? `${m}m ${s}s` : `${m}m`)
      : (s > 0 ? `${m} 分 ${s} 秒` : `${m} 分钟`);
  }
  const h = Math.floor(m / 60);
  const remM = m % 60;
  return lang === 'en'
    ? (remM > 0 ? `${h}h ${remM}m` : `${h}h`)
    : (remM > 0 ? `${h} 小时 ${remM} 分` : `${h} 小时`);
}

export function getFileExtBadge(filename) {
  const name = String(filename || '').trim();
  const dot = name.lastIndexOf('.');
  const ext = dot >= 0 ? name.slice(dot + 1).toUpperCase() : 'DOC';
  return ext.slice(0, 4) || 'DOC';
}

export function highlightQuerySafe(text, query) {
  const raw = String(text ?? '');
  const q = String(query ?? '').trim();
  if (!q) return escapeHtml(raw);
  const lower = raw.toLowerCase();
  const qLower = q.toLowerCase();
  const parts = [];
  let cursor = 0;
  while (cursor < raw.length) {
    const idx = lower.indexOf(qLower, cursor);
    if (idx === -1) {
      parts.push(escapeHtml(raw.slice(cursor)));
      break;
    }
    if (idx > cursor) parts.push(escapeHtml(raw.slice(cursor, idx)));
    parts.push(`<mark>${escapeHtml(raw.slice(idx, idx + q.length))}</mark>`);
    cursor = idx + q.length;
  }
  return parts.join('');
}

export function formatGpuShortName(name) {
  return String(name || '').replace(/^NVIDIA\s+GeForce\s+/i, '').replace(/^NVIDIA\s+/i, '').trim() || 'GPU';
}

export function formatGpuMemGb(mb) {
  const n = Number(mb || 0);
  if (!n) return '';
  const gb = n / 1024;
  return Number.isInteger(Math.round(gb * 10) / 10) && Math.abs(gb - Math.round(gb)) < 0.08
    ? `${Math.round(gb)} GB`
    : `${gb.toFixed(1)} GB`;
}

export function formatWorkerHostPort(url) {
  if (!url) return '';
  try {
    const u = new URL(url);
    return u.host || url;
  } catch {
    return String(url).replace(/^https?:\/\//i, '');
  }
}

export const KB_BOOK_ICON = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 4.5h9.5A2.5 2.5 0 0 1 17 7v12.5H7.5A2.5 2.5 0 0 0 5 22V4.5Z"/><path d="M17 7h1.5A1.5 1.5 0 0 1 20 8.5V19h-3"/><path d="M8.5 9.5h5M8.5 13h4"/></svg>';
export const SEARCH_ICON_14 = '<svg class="search-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>';
export const SEARCH_ICON_13 = '<svg class="search-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>';
