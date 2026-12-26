/**
 * Models & Plugins UX v2 — Pure Light Precision (?v=43).
 * 2-layer architecture:
 *   1. 6 user-friendly category tabs (2 lines each, no technical counts/abbreviations)
 *   2. Single unified "My Connections" list with pinned active item + quiet quick-add strip
 * Plus a 5-item independent capability switch list for Built-in Tools and a 2-step slide-over wizard drawer.
 */

import { escapeHtml } from '/admin/static/api.js?v=43';
import { t } from '/admin/static/i18n.js?v=43';
import {
  DEFAULT_PAGE_SIZE,
  bindPaginationEvents,
  clampPage,
  paginateItems,
  renderPaginationHtml,
  shouldShowTableChrome,
} from '/admin/static/pagination.js?v=43';
import { formatModelConfigDisplayName } from '/admin/static/views/shared.js?v=43';

export const V2_SLOTS = [
  { id: 'llm', labelKey: 'slotLlm', addKey: 'addBtnLlm', drawerKey: 'drawerAddLlm' },
  { id: 'tts', labelKey: 'slotTts', addKey: 'addBtnTts', drawerKey: 'drawerAddTts' },
  { id: 'asr', labelKey: 'slotAsr', addKey: 'addBtnAsr', drawerKey: 'drawerAddAsr' },
  { id: 'lipsync', labelKey: 'slotLipsync', addKey: 'addBtnLipsync', drawerKey: 'drawerAddLipsync' },
  { id: 'knowledge', labelKey: 'slotKnowledge', addKey: 'addBtnKnowledge', drawerKey: 'drawerAddKnowledge' },
  { id: 'tools', labelKey: 'slotTools' },
];

const ALWAYS_KEYLESS_PROVIDERS = new Set([
  'off',
  'mock',
  'local_docs',
  'default',
  'sensevoice_local',
  'kokoro_local',
  'funasr_server',
  'livetalking',
]);

const LOOPBACK_URL_RE = /^(?:https?|wss?):\/\/(?:127\.0\.0\.1|localhost|\[?::1\]?|0\.0\.0\.0)(?::|\/|$)/i;
const VIRTUAL_ROW_ID = '__virtual_runtime__';

/**
 * Vendor catalog mapping all 6 slots and 24 underlying adapters into calm,
 * user-friendly grouped cards (Pure Light Precision monogram badges).
 */
export const VENDOR_GROUPS = {
  llm: [
    {
      titleZh: '国内常用',
      titleEn: 'Popular in China',
      items: [
        { id: 'deepseek', name: 'DeepSeek', nameEn: 'DeepSeek', abbr: 'DS', bg: '#EEF2FF', fg: '#3730A3', descZh: '性价比高 · 中文强', descEn: 'Cost-effective · strong Chinese', mode: 'cloud', pid: 'openai_compat', baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-chat', models: ['deepseek-chat', 'deepseek-reasoner'], keyEnv: 'DEEPSEEK_API_KEY', dialect: 'thinking_object' },
        { id: 'dashscope', name: '通义千问', nameEn: 'Qwen (DashScope)', abbr: 'QW', bg: '#F5F3FF', fg: '#5B21B6', descZh: '阿里云百炼 · 响应快', descEn: 'Alibaba Bailian · low latency', mode: 'cloud', pid: 'openai_compat', baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus', models: ['qwen-plus', 'qwen-turbo', 'qwen-max'], keyEnv: 'DASHSCOPE_API_KEY', dialect: 'enable_thinking' },
        { id: 'doubao_ark', name: '火山豆包', nameEn: 'Doubao (Ark)', abbr: 'DB', bg: '#EFF6FF', fg: '#1D4ED8', descZh: '字节火山方舟', descEn: 'Volcengine Ark endpoint', mode: 'cloud', pid: 'openai_compat', baseUrl: 'https://ark.cn-beijing.volces.com/api/v3', model: 'doubao-seed-2-0-lite-260215', models: ['doubao-seed-2-0-lite-260215', 'doubao-1-5-pro-32k'], keyEnv: 'DOUBAO_API_KEY', dialect: 'thinking_object' },
        { id: 'zhipu_glm', name: '智谱 GLM', nameEn: 'Zhipu GLM', abbr: 'ZP', bg: '#ECFEFF', fg: '#155E75', descZh: '免费 Flash 额度友好', descEn: 'Generous Flash free tier', mode: 'cloud', pid: 'openai_compat', baseUrl: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4-flash', models: ['glm-4-flash', 'glm-4-plus'], keyEnv: 'ZHIPU_API_KEY', dialect: 'thinking_object' },
        { id: 'moonshot', name: '月之暗面 Kimi', nameEn: 'Moonshot Kimi', abbr: 'KM', bg: '#F4F4F5', fg: '#18181B', descZh: '长文本对话稳健', descEn: 'Strong long-context chat', mode: 'cloud', pid: 'openai_compat', baseUrl: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k', models: ['moonshot-v1-8k', 'moonshot-v1-32k'], keyEnv: 'MOONSHOT_API_KEY', dialect: 'thinking_object' },
        { id: 'siliconflow', name: '硅基流动', nameEn: 'SiliconFlow', abbr: 'SF', bg: '#F0FDF4', fg: '#166534', descZh: '开源模型聚合加速', descEn: 'Accelerated open models', mode: 'cloud', pid: 'openai_compat', baseUrl: 'https://api.siliconflow.cn/v1', model: 'Qwen/Qwen2.5-7B-Instruct', models: ['Qwen/Qwen2.5-7B-Instruct', 'deepseek-ai/DeepSeek-V3'], keyEnv: 'SILICONFLOW_API_KEY', dialect: 'enable_thinking' },
        { id: 'minimax', name: 'MiniMax', nameEn: 'MiniMax', abbr: 'MM', bg: '#FFF7ED', fg: '#9A3412', descZh: '拟人对话表现自然', descEn: 'Natural conversational tone', mode: 'cloud', pid: 'openai_compat', baseUrl: 'https://api.minimax.io/v1', model: 'MiniMax-M2', models: ['MiniMax-M2', 'abab6.5s-chat'], keyEnv: 'MINIMAX_API_KEY', dialect: 'passthrough' },
        { id: 'xfyun_spark', name: '讯飞星火', nameEn: 'iFLYTEK Spark', abbr: 'XF', bg: '#F0F9FF', fg: '#0369A1', descZh: '企业中文办公常用', descEn: 'Enterprise Chinese chat', mode: 'cloud', pid: 'openai_compat', baseUrl: 'https://spark-api-open.xf-yun.com/v1', model: 'lite', models: ['lite', 'generalv3.5'], keyEnv: 'XFYUN_API_KEY', dialect: 'none' },
      ],
    },
    {
      titleZh: '国际常用',
      titleEn: 'Global',
      items: [
        { id: 'openai', name: 'OpenAI', nameEn: 'OpenAI', abbr: 'OA', bg: '#18181B', fg: '#FFFFFF', descZh: 'GPT-4o 系列官方', descEn: 'Official GPT-4o API', mode: 'cloud', pid: 'openai_compat', baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini', models: ['gpt-4o-mini', 'gpt-4o'], keyEnv: 'OPENAI_API_KEY', dialect: 'openai_effort' },
        { id: 'anthropic', name: 'Anthropic Claude', nameEn: 'Anthropic Claude', abbr: 'CL', bg: '#FEF3C7', fg: '#92400E', descZh: '原生 Messages 接口', descEn: 'Native Messages SSE API', mode: 'cloud', pid: 'anthropic_messages', baseUrl: 'https://api.anthropic.com', model: 'claude-sonnet-4-5', models: ['claude-sonnet-4-5', 'claude-3-5-haiku-latest'], keyEnv: 'ANTHROPIC_API_KEY', dialect: 'auto' },
        { id: 'gemini', name: 'Google Gemini', nameEn: 'Google Gemini', abbr: 'GM', bg: '#EFF6FF', fg: '#1E40AF', descZh: '极速 Flash · 多模态', descEn: 'Fast Flash · multimodal', mode: 'cloud', pid: 'openai_compat', baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-flash', models: ['gemini-2.5-flash', 'gemini-2.5-pro'], keyEnv: 'GEMINI_API_KEY', dialect: 'openai_effort' },
        { id: 'openrouter', name: 'OpenRouter', nameEn: 'OpenRouter', abbr: 'OR', bg: '#F4F4F5', fg: '#27272A', descZh: '一钥调用多国模型', descEn: 'Multi-provider gateway', mode: 'cloud', pid: 'openai_compat', baseUrl: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4o-mini', models: ['openai/gpt-4o-mini', 'anthropic/claude-sonnet-4.5'], keyEnv: 'OPENROUTER_API_KEY', dialect: 'openrouter_reasoning' },
      ],
    },
    {
      titleZh: '本地部署',
      titleEn: 'Local Hosting',
      items: [
        { id: 'ollama', name: 'Ollama', nameEn: 'Ollama', abbr: 'OL', bg: '#F4F4F5', fg: '#18181B', tagZh: '免 Key', tagEn: 'No key', tagTone: 'ok', descZh: '本机一键跑开源模型', descEn: 'Run open models locally', mode: 'local', pid: 'openai_compat', baseUrl: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b', models: ['qwen2.5:7b', 'llama3.1:8b'], keyEnv: '', dialect: 'passthrough' },
        { id: 'vllm', name: 'vLLM', nameEn: 'vLLM', abbr: 'VL', bg: '#F4F4F5', fg: '#18181B', tagZh: '免 Key', tagEn: 'No key', tagTone: 'ok', descZh: '高并发 GPU 推理', descEn: 'High-throughput GPU serving', mode: 'local', pid: 'openai_compat', baseUrl: 'http://127.0.0.1:8000/v1', model: 'Qwen/Qwen2.5-7B-Instruct', models: ['Qwen/Qwen2.5-7B-Instruct'], keyEnv: '', dialect: 'chat_template_kwargs' },
        { id: 'sglang', name: 'SGLang', nameEn: 'SGLang', abbr: 'SG', bg: '#F4F4F5', fg: '#18181B', tagZh: '免 Key', tagEn: 'No key', tagTone: 'ok', descZh: '低延迟本地服务', descEn: 'Low-latency local serving', mode: 'local', pid: 'openai_compat', baseUrl: 'http://127.0.0.1:30000/v1', model: 'Qwen/Qwen2.5-7B-Instruct', models: ['Qwen/Qwen2.5-7B-Instruct'], keyEnv: '', dialect: 'chat_template_kwargs' },
        { id: 'lm_studio', name: 'LM Studio', nameEn: 'LM Studio', abbr: 'LM', bg: '#F4F4F5', fg: '#18181B', tagZh: '免 Key', tagEn: 'No key', tagTone: 'ok', descZh: '桌面端可视化运行', descEn: 'Desktop model runner', mode: 'local', pid: 'openai_compat', baseUrl: 'http://127.0.0.1:1234/v1', model: 'local-model', models: ['local-model'], keyEnv: '', dialect: 'passthrough' },
        { id: 'xinference', name: 'Xinference', nameEn: 'Xinference', abbr: 'XI', bg: '#F4F4F5', fg: '#18181B', tagZh: '免 Key', tagEn: 'No key', tagTone: 'ok', descZh: '内网集群推理框架', descEn: 'LAN cluster inference', mode: 'local', pid: 'openai_compat', baseUrl: 'http://127.0.0.1:9997/v1', model: 'qwen2.5:72b-AWQ', models: ['qwen2.5:72b-AWQ'], keyEnv: '', dialect: 'passthrough' },
      ],
    },
    {
      titleZh: '工作流与自定义',
      titleEn: 'Workflow & Custom',
      items: [
        { id: 'dify', name: 'Dify 应用 / 工作流', nameEn: 'Dify App / Workflow', abbr: 'DF', bg: '#EFF6FF', fg: '#1D4ED8', descZh: '接入已有编排工作流', descEn: 'Connect Dify chat or workflow', mode: 'hybrid', pid: 'dify', baseUrl: 'https://api.dify.ai/v1', model: 'chat-messages', models: ['chat-messages', 'workflows/run'], keyEnv: 'DIFY_API_KEY', isDify: true },
        { id: 'custom_openai', name: '自定义 OpenAI 兼容接口', nameEn: 'Custom OpenAI-Compatible', abbr: '+', bg: '#FAFAFC', fg: '#18181B', descZh: '企业网关或任意兼容地址', descEn: 'Enterprise gateway or custom URL', mode: 'hybrid', pid: 'openai_compat', baseUrl: '', model: '', models: [], keyEnv: '', dialect: 'auto', isCustom: true },
      ],
    },
  ],
  tts: [
    {
      titleZh: '免费与开箱即用',
      titleEn: 'Free & Ready',
      items: [
        { id: 'edge_tts', name: 'Edge-TTS', nameEn: 'Edge-TTS', abbr: 'ED', bg: '#F0FDF4', fg: '#166534', tagZh: '免费免 Key', tagEn: 'Free · No key', tagTone: 'ok', descZh: '自然中英文声音，开箱即用', descEn: 'Natural voices, zero setup', mode: 'keyless', pid: 'edge_tts', model: 'zh-CN-XiaoxiaoNeural' },
        { id: 'tts_off', name: '静音字幕模式', nameEn: 'Muted Subtitles', abbr: '静', bg: '#F4F4F5', fg: '#52525B', tagZh: '免配置', tagEn: 'No setup', tagTone: 'neutral', descZh: '只出文字字幕，不播声音', descEn: 'Subtitles only, no audio', mode: 'off', pid: 'off' },
      ],
    },
    {
      titleZh: '国内与国际云端',
      titleEn: 'Cloud Voices',
      items: [
        { id: 'cosyvoice_ws', name: '阿里百炼 CosyVoice', nameEn: 'DashScope CosyVoice', abbr: 'CV', bg: '#F5F3FF', fg: '#5B21B6', descZh: '低延迟流式语音合成', descEn: 'Low-latency duplex WS TTS', mode: 'cloud', pid: 'dashscope_cosyvoice_ws', wsUrl: 'wss://dashscope.aliyuncs.com/api-ws/v1/inference/', model: 'cosyvoice-v2', voice: 'longcheng_v2', models: ['longcheng_v2', 'longxiaochun_v2'], keyEnv: 'DASHSCOPE_API_KEY' },
        { id: 'doubao_tts', name: '火山豆包语音', nameEn: 'Doubao Voice TTS', abbr: 'DB', bg: '#EFF6FF', fg: '#1D4ED8', descZh: '高拟真情感播报', descEn: 'Expressive streaming voice', mode: 'cloud', pid: 'doubao_stream_tts', wsUrl: 'wss://openspeech.bytedance.com/api/v3/tts/bidirection', speaker: 'zh_female_wanwanxiaohe_moon_bigtts', models: ['zh_female_wanwanxiaohe_moon_bigtts', 'zh_female_xiaohe_uranus_bigtts'], keyEnv: 'VOLC_ACCESS_TOKEN' },
        { id: 'minimax_tts', name: 'MiniMax 语音', nameEn: 'MiniMax Voice', abbr: 'MM', bg: '#FFF7ED', fg: '#9A3412', descZh: '国内 / 国际站高速合成', descEn: 'CN / Global HTTP SSE TTS', mode: 'cloud', pid: 'minimax_http_tts', host: 'api.minimaxi.com', model: 'speech-01-turbo', voice_id: 'female-shaonv', models: ['female-shaonv', 'male-qn-qingse'], keyEnv: 'MINIMAX_API_KEY' },
        { id: 'siliconflow_tts', name: '硅基流动 CosyVoice2', nameEn: 'SiliconFlow CosyVoice2', abbr: 'SF', bg: '#F0FDF4', fg: '#166534', descZh: '兼容接口 · 性价比高', descEn: 'OpenAI-compatible TTS', mode: 'cloud', pid: 'openai_tts', baseUrl: 'https://api.siliconflow.cn/v1', model: 'FunAudioLLM/CosyVoice2-0.5B', voice: 'FunAudioLLM/CosyVoice2-0.5B:alex', models: ['FunAudioLLM/CosyVoice2-0.5B:alex', 'FunAudioLLM/CosyVoice2-0.5B:anna'], keyEnv: 'SILICONFLOW_API_KEY' },
        { id: 'openai_tts', name: 'OpenAI TTS', nameEn: 'OpenAI TTS', abbr: 'OA', bg: '#18181B', fg: '#FFFFFF', descZh: '标准多语言云端音色', descEn: 'Multilingual cloud voices', mode: 'cloud', pid: 'openai_tts', baseUrl: 'https://api.openai.com/v1', model: 'tts-1', voice: 'alloy', models: ['alloy', 'nova', 'shimmer', 'echo'], keyEnv: 'OPENAI_API_KEY' },
      ],
    },
    {
      titleZh: '本地语音克隆',
      titleEn: 'Local Voice Clone',
      items: [
        { id: 'qwen3_tts', name: 'Qwen3-TTS（本地）', nameEn: 'Qwen3-TTS (Local)', abbr: 'Q3', bg: '#F4F4F5', fg: '#18181B', tagZh: '免 Key', tagEn: 'No key', tagTone: 'ok', descZh: '自建声音克隆服务', descEn: 'Self-hosted voice clone', mode: 'local', pid: 'qwen3_tts', baseUrl: 'http://127.0.0.1:9881', model: 'qwen3-tts', speaker: '', allow_private_hosts: true },
        { id: 'f5_tts', name: 'F5-TTS（本地）', nameEn: 'F5-TTS (Local)', abbr: 'F5', bg: '#F4F4F5', fg: '#18181B', tagZh: '免 Key', tagEn: 'No key', tagTone: 'ok', descZh: '轻量本地克隆推理', descEn: 'Lightweight local clone', mode: 'local', pid: 'f5_tts', baseUrl: 'http://127.0.0.1:9880', model: 'F5-TTS', speaker: '', allow_private_hosts: true },
        { id: 'kokoro_local', name: 'Kokoro 本地', nameEn: 'Kokoro Local', abbr: 'KK', bg: '#F0FDF4', fg: '#166534', tagZh: '推荐 · 免 Key', tagEn: 'Recommended · No key', tagTone: 'ok', descZh: '纯 CPU 离线中英文合成', descEn: 'Offline CPU ZH/EN synthesis', mode: 'local', pid: 'kokoro_local', model_dir: 'weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1', voice: 'zf_001', models: ['zf_001', 'zf_002', 'zf_003', 'zm_009', 'zm_010', 'af_maple'] },
        { id: 'kokoro_fastapi', name: 'Kokoro FastAPI 服务', nameEn: 'Kokoro FastAPI', abbr: 'KF', bg: '#F4F4F5', fg: '#18181B', tagZh: '免 Key', tagEn: 'No key', tagTone: 'ok', descZh: '兼容 OpenAI 协议的本地 TTS', descEn: 'OpenAI-compatible local FastAPI TTS', mode: 'local', pid: 'openai_tts', baseUrl: 'http://127.0.0.1:8880/v1', model: 'kokoro', voice: 'af_heart', models: ['af_heart', 'zm_yunxi'] },
      ],
    },
  ],
  asr: [
    {
      titleZh: '本地与免配置',
      titleEn: 'Local & Zero-Setup',
      items: [
        { id: 'sensevoice_local', name: 'SenseVoice 本地', nameEn: 'SenseVoice Local', abbr: 'SV', bg: '#F0FDF4', fg: '#166534', tagZh: '推荐', tagEn: 'Recommended', tagTone: 'ok', descZh: '中英混合识别，免 Key', descEn: 'ZH/EN local HTTP ASR', mode: 'local', pid: 'sensevoice_local', url: 'http://127.0.0.1:50000/api/v1/asr', lang: 'auto', models: ['auto', 'zh', 'en'] },
        { id: 'funasr_server', name: 'FunASR Server', nameEn: 'FunASR Server', abbr: 'FA', bg: '#F4F4F5', fg: '#18181B', tagZh: '免 Key', tagEn: 'No key', tagTone: 'ok', descZh: '自建实时流式识别', descEn: 'Self-hosted WS ASR', mode: 'local', pid: 'funasr_server', host: '127.0.0.1', port: 10096 },
        { id: 'faster_whisper', name: 'faster-whisper 本地', nameEn: 'faster-whisper Local', abbr: 'FW', bg: '#F4F4F5', fg: '#18181B', tagZh: '免 Key', tagEn: 'No key', tagTone: 'ok', descZh: '开源高精度离线识别', descEn: 'Self-hosted Whisper API', mode: 'local', pid: 'openai_whisper', baseUrl: 'http://127.0.0.1:8000/v1', model: 'Systran/faster-whisper-large-v3', models: ['Systran/faster-whisper-large-v3'] },
        { id: 'asr_off', name: '关闭语音识别', nameEn: 'Disable ASR', abbr: '关', bg: '#F4F4F5', fg: '#52525B', tagZh: '免配置', tagEn: 'No setup', tagTone: 'neutral', descZh: '仅支持文字输入对话', descEn: 'Text input only', mode: 'off', pid: 'off' },
      ],
    },
    {
      titleZh: '云端实时识别',
      titleEn: 'Cloud Streaming ASR',
      items: [
        { id: 'doubao_asr', name: '火山豆包流式 ASR', nameEn: 'Doubao Stream ASR', abbr: 'DB', bg: '#EFF6FF', fg: '#1D4ED8', descZh: '低延迟双工流式', descEn: 'Low-latency V3 WS ASR', mode: 'cloud', pid: 'doubao_stream_asr', resource_id: 'volc.seedasr.sauc.duration', keyEnv: 'VOLC_ACCESS_TOKEN' },
        { id: 'paraformer_ws', name: '阿里百炼 Paraformer', nameEn: 'DashScope Paraformer', abbr: 'PF', bg: '#F5F3FF', fg: '#5B21B6', descZh: '实时语音转写', descEn: 'Real-time WS transcription', mode: 'cloud', pid: 'dashscope_paraformer_ws', wsUrl: 'wss://dashscope.aliyuncs.com/api-ws/v1/inference', model: 'paraformer-realtime-v2', models: ['paraformer-realtime-v2'], keyEnv: 'DASHSCOPE_API_KEY' },
        { id: 'openai_whisper', name: 'OpenAI Whisper', nameEn: 'OpenAI Whisper', abbr: 'OA', bg: '#18181B', fg: '#FFFFFF', descZh: '多语言通用识别', descEn: 'General multilingual ASR', mode: 'cloud', pid: 'openai_whisper', baseUrl: 'https://api.openai.com/v1', model: 'whisper-1', models: ['whisper-1'], keyEnv: 'OPENAI_API_KEY' },
        { id: 'groq_whisper', name: 'Groq Whisper', nameEn: 'Groq Whisper', abbr: 'GQ', bg: '#FFF7ED', fg: '#9A3412', descZh: '超高速云端转写', descEn: 'Ultra-fast transcription', mode: 'cloud', pid: 'openai_whisper', baseUrl: 'https://api.groq.com/openai/v1', model: 'whisper-large-v3-turbo', models: ['whisper-large-v3-turbo'], keyEnv: 'GROQ_API_KEY' },
      ],
    },
  ],
  lipsync: [
    {
      titleZh: '渲染模式',
      titleEn: 'Render Mode',
      items: [
        { id: 'livetalking', name: 'LiveTalking GPU 节点', nameEn: 'LiveTalking GPU Node', abbr: 'LT', bg: '#F0FDF4', fg: '#166534', tagZh: '推荐', tagEn: 'Recommended', tagTone: 'ok', descZh: 'MuseTalk 1.5 真口型驱动', descEn: 'MuseTalk 1.5 real-time lip sync', mode: 'local', pid: 'livetalking', baseUrl: 'http://127.0.0.1:8010', backend: 'musetalk-1.5' },
        { id: 'mock_ls', name: '静态演练模式', nameEn: 'Static Mock Mode', abbr: 'M', bg: '#F4F4F5', fg: '#52525B', tagZh: '免显卡', tagEn: 'CPU only', tagTone: 'neutral', descZh: '纯 CPU 九态演示资产', descEn: 'Built-in 9-state rehearsal assets', mode: 'off', pid: 'mock' },
      ],
    },
  ],
  knowledge: [
    {
      titleZh: '知识库引擎',
      titleEn: 'Knowledge Engine',
      items: [
        { id: 'local_docs', name: '内置本地知识库', nameEn: 'Built-in Local KB', abbr: 'KB', bg: '#F0FDF4', fg: '#166534', tagZh: '免部署', tagEn: 'Zero setup', tagTone: 'ok', descZh: '直接上传文档，开箱即用', descEn: 'Upload Markdown/JSON directly', mode: 'local', pid: 'local_docs', docs_dir: 'examples/knowledge', top_k: 3 },
        { id: 'ragflow', name: 'RAGFlow 外部知识库', nameEn: 'RAGFlow External KB', abbr: 'RF', bg: '#EFF6FF', fg: '#1D4ED8', descZh: '连接 Docker / 自建服务', descEn: 'Connect self-hosted RAGFlow', mode: 'cloud', pid: 'ragflow', baseUrl: 'http://127.0.0.1:9380', keyEnv: 'RAGFLOW_API_KEY' },
        { id: 'kb_off', name: '关闭知识库', nameEn: 'Disable Knowledge Base', abbr: '关', bg: '#F4F4F5', fg: '#52525B', tagZh: '免配置', tagEn: 'No setup', tagTone: 'neutral', descZh: '不检索外部业务文档', descEn: 'No document retrieval', mode: 'off', pid: 'off' },
      ],
    },
  ],
  tools: [
    {
      titleZh: '工具能力',
      titleEn: 'Tool Capabilities',
      items: [
        { id: 'builtin_tools', name: '内置工具集', nameEn: 'Built-in Tools', abbr: 'TL', bg: '#F0FDF4', fg: '#166534', tagZh: '零依赖', tagEn: 'Zero deps', tagTone: 'ok', descZh: '时间、联网搜索、天气、新闻与可选 Webhook', descEn: 'Time, web search, weather, news & webhook', mode: 'keyless', pid: 'default', timezone: 'Asia/Shanghai', time_enabled: true },
        { id: 'tools_off', name: '关闭工具调用', nameEn: 'Disable Tools', abbr: '关', bg: '#F4F4F5', fg: '#52525B', tagZh: '免配置', tagEn: 'No setup', tagTone: 'neutral', descZh: '不向模型暴露任何工具', descEn: 'Expose no tools to LLM', mode: 'off', pid: 'off' },
      ],
    },
  ],
};

export const TOOL_CAPABILITY_KEYS = [
  'get_current_time',
  'web_search',
  'get_weather',
  'get_news',
  'http_webhook',
];

function formatSearchProviderSubtitle(params, en, hasMemSearchKey = false) {
  const prov = String(params?.web_search_provider || 'auto').toLowerCase();
  if (prov === 'tavily') return hasMemSearchKey ? (en ? 'Tavily · Memory key' : 'Tavily · 内存 Key') : 'Tavily';
  if (prov === 'metaso') return hasMemSearchKey ? (en ? 'Metaso · Memory key' : '秘塔 · 内存 Key') : (en ? 'Metaso' : '秘塔');
  if (prov === 'bocha') return hasMemSearchKey ? (en ? 'Bocha · Memory key' : '博查 · 内存 Key') : (en ? 'Bocha' : '博查');
  if (prov === 'searxng') {
    const u = String(params?.searxng_url || '').trim();
    return u ? `SearXNG · ${u}` : (en ? 'SearXNG · URL needed' : 'SearXNG · 待填地址');
  }
  if (prov === 'duckduckgo') return en ? 'Keyless multi-source (Google News / Bing RSS)' : '免 Key 多源自动（Google News / Bing RSS）';
  return hasMemSearchKey
    ? (en ? 'Auto · Memory key active' : '自动 · 已配内存 Key')
    : (en ? 'Keyless multi-source (Google News / Bing RSS)' : '免 Key 多源自动（Google News / Bing RSS）');
}

function formatWeatherProviderSubtitle(params, en, hasMemWeatherKey = false) {
  const prov = String(params?.weather_provider || 'open_meteo').toLowerCase();
  if (prov === 'qweather') {
    const host = String(params?.weather_api_host || '').trim();
    if (host && hasMemWeatherKey) return en ? `QWeather · ${host}` : `和风天气 · ${host}`;
    return en ? 'QWeather · Key/Host needed' : '和风天气 · 待配 Key 与 Host';
  }
  return en ? 'Open-Meteo · No key' : 'Open-Meteo 免 Key';
}

function formatNewsSubtitle(params, en) {
  const custom = String(params?.news_rss_url || '').trim();
  if (custom) return en ? `Custom RSS · ${custom}` : `自定义 RSS · ${custom}`;
  return en ? 'Chinanews RSS · No key' : '中新网 RSS 免 Key';
}

function formatWebhookSubtitle(params, en) {
  const raw = params?.allowed_hosts;
  const hosts = Array.isArray(raw)
    ? raw.filter(Boolean)
    : String(raw || '').split(',').map((s) => s.trim()).filter(Boolean);
  if (hosts.length > 0) {
    return en
      ? `Allowlist: ${hosts.length} host${hosts.length > 1 ? 's' : ''}`
      : `已配白名单 · ${hosts.length} 个主机`;
  }
  return en ? 'Off by default · Allowlist required' : '默认关闭 · 需配白名单主机';
}

export function resolveToolsSlotState(allConfigs, effectiveSlots) {
  const toolConfigs = (allConfigs || []).filter((c) => c.slot === 'tools');
  const dbDefault = toolConfigs.find((c) => c.is_default);
  const eff = effectiveSlots?.tools || null;

  if (dbDefault) {
    if (dbDefault.provider_id === 'off' || !dbDefault.is_enabled) {
      return { slotEnabled: false, source: 'db', config: dbDefault, params: { ...(dbDefault.params || {}) } };
    }
    return { slotEnabled: true, source: 'db', config: dbDefault, params: { ...(dbDefault.params || {}) } };
  }
  if (eff) {
    const isOff = !eff.enabled || eff.provider === 'off';
    const fallbackCfg = toolConfigs.find((c) => c.provider_id === 'default') || null;
    return {
      slotEnabled: !isOff,
      source: eff.source || 'yaml',
      config: fallbackCfg,
      params: { ...(fallbackCfg?.params || {}), ...(eff.params || {}) },
    };
  }
  const fallbackCfg = toolConfigs.find((c) => c.provider_id === 'default') || null;
  return {
    slotEnabled: true,
    source: 'yaml',
    config: fallbackCfg,
    params: { ...(fallbackCfg?.params || {}) },
  };
}

export function buildToolCapabilities(params, en = false, { slotEnabled = true, secretFields = [], hasSecret = false } = {}) {
  const p = params || {};
  const hasSearchKey = hasSecret && secretFields.includes('web_search_api_key');
  const hasWeatherKey = hasSecret && secretFields.includes('weather_api_key');
  const tz = String(p.timezone || 'Asia/Shanghai').trim() || 'Asia/Shanghai';
  return [
    {
      id: 'get_current_time',
      toggleKey: 'time_enabled',
      enabled: slotEnabled && p.time_enabled !== false,
      rawEnabled: p.time_enabled !== false,
      abbr: '时',
      bg: '#F4F4F5',
      fg: '#18181B',
      name: t('toolTimeName', en ? 'en' : 'zh'),
      subtitle: en ? `No key · ${tz}` : `免 Key · ${tz}`,
      fields: ['timezone'],
    },
    {
      id: 'web_search',
      toggleKey: 'web_search_enabled',
      enabled: slotEnabled && p.web_search_enabled !== false,
      rawEnabled: p.web_search_enabled !== false,
      abbr: '搜',
      bg: '#EEF2FF',
      fg: '#3730A3',
      name: t('toolSearchName', en ? 'en' : 'zh'),
      subtitle: formatSearchProviderSubtitle(p, en, hasSearchKey),
      fields: ['web_search_provider', 'web_search_api_key', 'searxng_url'],
    },
    {
      id: 'get_weather',
      toggleKey: 'weather_enabled',
      enabled: slotEnabled && p.weather_enabled !== false,
      rawEnabled: p.weather_enabled !== false,
      abbr: '天',
      bg: '#F0F9FF',
      fg: '#0369A1',
      name: t('toolWeatherName', en ? 'en' : 'zh'),
      subtitle: formatWeatherProviderSubtitle(p, en, hasWeatherKey),
      fields: ['weather_provider', 'weather_api_key', 'weather_api_host'],
    },
    {
      id: 'get_news',
      toggleKey: 'news_enabled',
      enabled: slotEnabled && p.news_enabled !== false,
      rawEnabled: p.news_enabled !== false,
      abbr: '讯',
      bg: '#F0FDF4',
      fg: '#166534',
      name: t('toolNewsName', en ? 'en' : 'zh'),
      subtitle: formatNewsSubtitle(p, en),
      fields: ['news_rss_url'],
    },
    {
      id: 'http_webhook',
      toggleKey: 'webhook_enabled',
      enabled: slotEnabled && Boolean(p.webhook_enabled),
      rawEnabled: Boolean(p.webhook_enabled),
      abbr: 'WH',
      bg: '#FAFAFC',
      fg: '#52525B',
      name: t('toolWebhookName', en ? 'en' : 'zh'),
      subtitle: formatWebhookSubtitle(p, en),
      fields: ['allowed_hosts', 'timeout_s'],
    },
  ];
}

let persistedPageSize = DEFAULT_PAGE_SIZE;

function findVendorById(slotId, vendorId) {
  for (const g of VENDOR_GROUPS[slotId] || []) {
    const found = g.items.find((x) => x.id === vendorId);
    if (found) return found;
  }
  return null;
}

function matchVendorForConfig(slotId, providerId, baseUrl = '', model = '') {
  const groups = VENDOR_GROUPS[slotId] || [];
  const all = groups.flatMap((g) => g.items);
  const urlLow = String(baseUrl || '').trim().toLowerCase().replace(/\/+$/, '');
  if (urlLow) {
    const byUrl = all.find((v) => {
      if (v.pid !== providerId) return false;
      const vu = String(v.baseUrl || v.wsUrl || v.url || '').trim().toLowerCase().replace(/\/+$/, '');
      return vu && (urlLow === vu || urlLow.includes(new URL(vu.replace(/^ws/, 'http')).host));
    });
    if (byUrl) return byUrl;
  }
  const byPid = all.find((v) => v.pid === providerId);
  if (byPid) return byPid;
  const fallbackAbbr = String(providerId || '?').slice(0, 2).toUpperCase();
  return {
    id: `raw_${providerId}`,
    name: providerId,
    nameEn: providerId,
    abbr: fallbackAbbr,
    bg: '#F4F4F5',
    fg: '#18181B',
    mode: model === 'mock' || providerId === 'off' ? 'off' : 'hybrid',
    pid: providerId,
    baseUrl: baseUrl || '',
    model: model || '',
    isCustom: true,
  };
}

function safeUrlHostMatch(a, b) {
  try {
    const ua = new URL(String(a).replace(/^ws/, 'http'));
    const ub = new URL(String(b).replace(/^ws/, 'http'));
    return ua.host === ub.host;
  } catch {
    return false;
  }
}

function findVendorSmart(slotId, providerId, endpoint = '') {
  const all = (VENDOR_GROUPS[slotId] || []).flatMap((g) => g.items);
  const ep = String(endpoint || '').trim();
  if (ep) {
    const exact = all.find((v) => {
      if (v.pid !== providerId) return false;
      const vu = v.baseUrl || v.wsUrl || v.url || v.host || '';
      if (!vu) return false;
      if (ep.replace(/\/+$/, '').toLowerCase() === vu.replace(/\/+$/, '').toLowerCase()) return true;
      return safeUrlHostMatch(ep, vu);
    });
    if (exact) return exact;
  }
  return all.find((v) => v.pid === providerId) || matchVendorForConfig(slotId, providerId, endpoint);
}

/**
 * Hide unconfigured builtin seed templates (`mc_seed_*`) from the default list
 * so newcomers do not mistake empty templates for working configured services.
 * Records stay intact in SQLite and remain accessible through the Add wizard.
 */
export function isHiddenSeedTemplate(mc, eff) {
  if (!mc || !String(mc.id || '').startsWith('mc_seed_')) return false;
  if (mc.is_enabled || mc.is_default || mc.has_secret) return false;
  if (eff && eff.enabled && eff.provider === mc.provider_id) {
    const p = mc.params || {};
    const mcUrl = String(p.base_url || p.url || p.docs_dir || '').replace(/\/+$/, '');
    const effUrl = String(eff.base_url || '').replace(/\/+$/, '');
    const mcModel = String(p.model || p.backend || p.voice || '');
    if ((!effUrl || mcUrl === effUrl) && (!eff.model || mcModel === String(eff.model))) {
      return false;
    }
  }
  return true;
}

function classifySecretState(mc, en) {
  const source = mc?.secret_source || 'none';
  if (source === 'env') {
    return { kind: 'env', label: t('badgeEnvReady', en ? 'en' : 'zh') };
  }
  if (source === 'memory') {
    return { kind: 'memory', label: t('badgeMemoryKey', en ? 'en' : 'zh') };
  }
  const pid = String(mc?.provider_id || '').trim().toLowerCase();
  if (pid === 'edge_tts') {
    return { kind: 'keyless', label: t('badgeKeyless', en ? 'en' : 'zh') };
  }
  if (ALWAYS_KEYLESS_PROVIDERS.has(pid)) {
    return { kind: 'local', label: t('badgeKeyless', en ? 'en' : 'zh') };
  }
  const params = mc?.params || {};
  const endpoint = String(params.base_url || params.url || params.ws_url || '').trim();
  const isLocalEndpoint = LOOPBACK_URL_RE.test(endpoint);
  if (pid !== 'ragflow' && (mc?.mode === 'local' || isLocalEndpoint)) {
    return { kind: 'local', label: t('badgeKeyless', en ? 'en' : 'zh') };
  }
  return { kind: 'missing', label: t('badgeKeyNeeded', en ? 'en' : 'zh') };
}

function getSlotActiveSummary(slotId, allConfigs, effectiveSlots, en) {
  if (slotId === 'tools') {
    const state = resolveToolsSlotState(allConfigs, effectiveSlots);
    if (!state.slotEnabled) {
      return { active: false, shortName: t('badgeNotEnabled', en ? 'en' : 'zh') };
    }
    const caps = buildToolCapabilities(state.params, en, {
      slotEnabled: true,
      secretFields: state.config?.secret_fields || [],
      hasSecret: Boolean(state.config?.has_secret),
    });
    const enabledCount = caps.filter((c) => c.enabled).length;
    if (enabledCount === 0) {
      return { active: false, shortName: t('badgeNotEnabled', en ? 'en' : 'zh') };
    }
    return {
      active: true,
      shortName: t('toolsActiveCount', en ? 'en' : 'zh').replace('{n}', String(enabledCount)),
    };
  }
  const slotConfigs = allConfigs.filter((c) => c.slot === slotId);
  const dbDefault = slotConfigs.find((c) => c.is_enabled && c.is_default);
  if (dbDefault) {
    if (dbDefault.provider_id === 'off') {
      return { active: false, shortName: t('badgeNotEnabled', en ? 'en' : 'zh') };
    }
    if (dbDefault.provider_id === 'kokoro_local') {
      return { active: true, shortName: en ? 'Kokoro Local' : 'Kokoro 本地' };
    }
    const p = dbDefault.params || {};
    const ep = p.base_url || p.url || p.ws_url || p.host || p.docs_dir || '';
    const v = findVendorSmart(slotId, dbDefault.provider_id, ep);
    const display = en ? (v?.nameEn || v?.name || formatModelConfigDisplayName(dbDefault, 'en')) : (v?.name || formatModelConfigDisplayName(dbDefault, 'zh'));
    const shortName = dbDefault.provider_id === 'edge_tts' && p.voice
      ? `${String(p.voice).replace(/^zh-CN-/, '').replace(/Neural$/, '')} · Edge-TTS`
      : (p.backend || display || dbDefault.name);
    return { active: true, shortName: String(shortName) };
  }
  const eff = effectiveSlots?.[slotId];
  if (eff && eff.enabled && eff.provider && eff.provider !== 'off') {
    if (eff.provider === 'kokoro_local') {
      return { active: true, shortName: en ? 'Kokoro Local' : 'Kokoro 本地' };
    }
    const v = findVendorSmart(slotId, eff.provider, eff.base_url || '');
    const shortName = eff.provider === 'edge_tts' && eff.model
      ? `${String(eff.model).replace(/^zh-CN-/, '').replace(/Neural$/, '')} · Edge-TTS`
      : (en ? (v?.nameEn || eff.model || eff.provider) : (v?.name || eff.model || eff.provider));
    return { active: true, shortName: String(shortName) };
  }
  return { active: false, shortName: t('badgeNotEnabled', en ? 'en' : 'zh') };
}

function buildEffectivePrefill(slotId, eff) {
  const params = {};
  if (!eff) return params;
  if (eff.base_url) {
    if (slotId === 'knowledge' && eff.provider === 'local_docs') params.docs_dir = eff.base_url;
    else if (slotId === 'asr' && eff.provider === 'sensevoice_local') params.url = eff.base_url;
    else params.base_url = eff.base_url;
  }
  if (eff.model) {
    if (slotId === 'lipsync' && eff.provider === 'livetalking') params.backend = eff.model;
    else if (slotId === 'tts' && eff.provider === 'edge_tts') params.voice = eff.model;
    else params.model = eff.model;
  }
  return params;
}

function getSchemaSecretFields(schema) {
  return (schema?.config_schema || []).filter((f) => f.secret);
}

function getPrimaryEndpoint(mc) {
  const p = mc?.params || {};
  if (p.base_url) return p.base_url;
  if (p.url) return p.url;
  if (p.ws_url) return p.ws_url;
  if (p.host) return p.port ? `${p.is_ssl === false ? 'ws' : 'wss'}://${p.host}:${p.port}` : p.host;
  if (p.docs_dir) return p.docs_dir;
  if (p.model_dir) return p.model_dir;
  return '';
}

function renderAdvField(field, value, en, { enableQuicktalk = false, isEdit = false, hasFieldSecret = false } = {}) {
  const label = en ? (field.label_en || field.label) : field.label;
  const help = en ? (field.help_en || field.help) : field.help;
  const val = value === undefined || value === null ? (field.default ?? '') : value;
  const key = escapeHtml(field.key);
  const placeholder = field.secret && isEdit && hasFieldSecret
    ? escapeHtml(en ? 'Saved — leave empty to keep' : '已配置，留空保持不变')
    : escapeHtml(field.placeholder || '');

  if (field.field_type === 'boolean') {
    const checked = val === true || val === 'true' || val === 1 || val === '1' ? 'checked' : '';
    return `
      <div class="v2-adv-field v2-adv-full">
        <label class="inline-check" style="margin:2px 0;font-weight:500">
          <input type="checkbox" name="param.${key}" ${checked} />
          <span>${escapeHtml(label)}</span>
        </label>
        ${help ? `<div class="v2-field-hint" style="margin-top:2px">${escapeHtml(help)}</div>` : ''}
      </div>
    `;
  }

  let inputHtml = '';
  if (field.field_type === 'select') {
    const opts = (field.options || []).map((o) => {
      const isQt = o.value === 'quicktalk' && !enableQuicktalk;
      const lbl = isQt ? `${o.label}（${t('quicktalkGateHint', en ? 'en' : 'zh')}）` : o.label;
      return `<option value="${escapeHtml(o.value)}" ${String(val) === String(o.value) ? 'selected' : ''} ${isQt ? 'disabled' : ''}>${escapeHtml(lbl)}</option>`;
    }).join('');
    inputHtml = `<select class="v2-select" name="param.${key}">${opts}</select>`;
  } else if (field.field_type === 'textarea') {
    inputHtml = `<textarea class="v2-textarea mono" name="param.${key}" placeholder="${placeholder}">${escapeHtml(val)}</textarea>`;
  } else if (field.field_type === 'number' || field.field_type === 'integer') {
    const minAttr = field.min !== null && field.min !== undefined ? `min="${field.min}"` : '';
    const maxAttr = field.max !== null && field.max !== undefined ? `max="${field.max}"` : '';
    const stepAttr = field.step !== null && field.step !== undefined ? `step="${field.step}"` : (field.field_type === 'integer' ? 'step="1"' : 'step="any"');
    inputHtml = `<input class="v2-input mono" type="number" name="param.${key}" value="${escapeHtml(val)}" ${minAttr} ${maxAttr} ${stepAttr} />`;
  } else if (field.field_type === 'csv') {
    const csvVal = Array.isArray(val) ? val.join(', ') : String(val || '');
    inputHtml = `<input class="v2-input mono" type="text" name="param.${key}" value="${escapeHtml(csvVal)}" placeholder="${placeholder}" />`;
  } else if (field.field_type === 'password') {
    inputHtml = `<input class="v2-input mono" type="password" name="param.${key}" value="${escapeHtml(val)}" placeholder="${placeholder}" autocomplete="off" />`;
  } else {
    const inputType = field.field_type === 'url' ? 'url' : 'text';
    const extraId = ['base_url', 'ws_url', 'url', 'docs_dir', 'host'].includes(field.key) ? ' id="v2AdvBaseUrlInput"' : '';
    inputHtml = `<input class="v2-input mono"${extraId} type="${inputType}" name="param.${key}" value="${escapeHtml(val)}" placeholder="${placeholder}" />`;
  }

  const fullCls = ['base_url', 'ws_url', 'url', 'docs_dir', 'allowed_hosts', 'dataset_ids', 'language_hints'].includes(field.key) || field.field_type === 'textarea'
    ? ' v2-adv-full'
    : '';
  return `
    <div class="v2-adv-field${fullCls}">
      <label>${escapeHtml(label)}</label>
      ${inputHtml}
      ${help ? `<div class="v2-field-hint" style="margin-top:4px">${escapeHtml(help)}</div>` : ''}
    </div>
  `;
}

function collectSchemaParams(rootEl, schemaFields, baseParams, { keepBlankSecrets = false } = {}) {
  const out = { ...baseParams };
  for (const field of schemaFields) {
    const el = rootEl.querySelector(`[name="param.${field.key}"]`);
    if (!el) continue;
    if (field.field_type === 'boolean') {
      out[field.key] = Boolean(el.checked);
    } else if (field.field_type === 'integer') {
      const raw = String(el.value ?? '').trim();
      out[field.key] = raw === '' ? Number(field.default || 0) : parseInt(raw, 10);
    } else if (field.field_type === 'number') {
      const raw = String(el.value ?? '').trim();
      out[field.key] = raw === '' ? Number(field.default || 0) : parseFloat(raw);
    } else if (field.field_type === 'csv') {
      const raw = String(el.value ?? '').trim();
      out[field.key] = raw ? raw.split(',').map((s) => s.trim()).filter(Boolean) : [];
    } else if (field.secret) {
      const raw = String(el.value ?? '').trim();
      if (raw) out[field.key] = raw;
      else if (!keepBlankSecrets) delete out[field.key];
    } else {
      out[field.key] = String(el.value ?? '').trim();
    }
  }
  return out;
}

export async function renderModelsHub(ctx, initialSlot = 'llm') {
  const {
    api,
    viewRoot,
    getLang,
    openDrawer,
    closeDrawer,
    confirmDialog,
    toast,
    showError,
    onRouteChange,
    isStale = () => false,
  } = ctx;

  const activeSlot = V2_SLOTS.some((s) => s.id === initialSlot) ? initialSlot : 'llm';

  const [schemaData, configsData] = await Promise.all([
    api.get('/api/v1/admin/providers/schema'),
    api.get('/api/v1/admin/model-configs'),
  ]);
  if (isStale()) return;

  const schemasBySlot = schemaData.schemas || {};
  const enableQuicktalk = Boolean(schemaData.enable_quicktalk);
  let allConfigs = configsData.model_configs || [];
  let effectiveSlots = configsData.effective_runtime_slots || {};
  let searchQuery = '';
  let currentPage = 1;
  let pageSize = persistedPageSize;
  const selectedIds = new Set();

  let activeMenuEl = null;

  const closeRowMenu = () => {
    if (activeMenuEl) {
      activeMenuEl.remove();
      activeMenuEl = null;
    }
    document.removeEventListener('click', onGlobalMenuClick);
    document.removeEventListener('keydown', onGlobalMenuKey);
  };

  const onGlobalMenuClick = (e) => {
    if (activeMenuEl && !activeMenuEl.contains(e.target) && !e.target.closest('button[data-v2-menu]')) {
      closeRowMenu();
    }
  };

  const onGlobalMenuKey = (e) => {
    if (e.key === 'Escape') closeRowMenu();
  };

  const reloadConfigs = async () => {
    const refreshed = await api.get('/api/v1/admin/model-configs');
    if (isStale()) return;
    allConfigs = refreshed.model_configs || [];
    effectiveSlots = refreshed.effective_runtime_slots || {};
    const existingIds = new Set(allConfigs.filter((c) => c.slot === activeSlot).map((c) => c.id));
    for (const id of Array.from(selectedIds)) {
      if (!existingIds.has(id)) selectedIds.delete(id);
    }
    renderSlotStrip();
    renderMainList();
  };

  const getActiveKbLockInfo = (isEn) => {
    if (activeSlot !== 'knowledge') return { activeType: '', notice: '' };
    const slotConfigs = allConfigs.filter((c) => c.slot === 'knowledge');
    const activeRow = slotConfigs.find((c) => c.is_enabled && (c.provider_id === 'local_docs' || c.provider_id === 'ragflow'));
    if (activeRow) {
      return {
        activeType: activeRow.provider_id,
        notice: activeRow.provider_id === 'local_docs'
          ? t('kbMutexNoticeLocal', isEn ? 'en' : 'zh')
          : t('kbMutexNoticeRagflow', isEn ? 'en' : 'zh'),
      };
    }
    const effKb = effectiveSlots?.knowledge;
    if (effKb && effKb.enabled && (effKb.provider === 'local_docs' || effKb.provider === 'ragflow')) {
      return {
        activeType: effKb.provider,
        notice: effKb.provider === 'local_docs'
          ? t('kbMutexNoticeLocal', isEn ? 'en' : 'zh')
          : t('kbMutexNoticeRagflow', isEn ? 'en' : 'zh'),
      };
    }
    return { activeType: '', notice: '' };
  };

  /**
   * Build the single unified list of rows for the active slot:
   * - Filters out unconfigured mc_seed_* templates unless searching or active
   * - Synthesizes a virtual "使用中 · 默认配置" row if runtime uses yaml/env
   * - Always pins the active item to index 0
   */
  const buildUnifiedRows = (isEn) => {
    const slotConfigs = allConfigs.filter((c) => c.slot === activeSlot);
    const eff = effectiveSlots?.[activeSlot] || null;
    const kw = searchQuery.trim().toLowerCase();

    const dbRows = slotConfigs.filter((mc) => {
      if (kw) return true; // searchable if user explicitly looks up a hidden seed template
      return !isHiddenSeedTemplate(mc, eff);
    });

    const dbDefault = slotConfigs.find((c) => c.is_enabled && c.is_default);
    const rows = [];

    if (!dbDefault && eff && eff.enabled && eff.provider && eff.provider !== 'off') {
      const ep = eff.base_url || '';
      const v = findVendorSmart(activeSlot, eff.provider, ep);
      const displayName = eff.provider === 'kokoro_local'
        ? (isEn ? 'Kokoro Local' : 'Kokoro 本地')
        : (eff.model && eff.provider !== 'mock' && eff.provider !== 'local_docs'
          ? `${isEn ? (v.nameEn || v.name) : v.name} · ${eff.model}`
          : (isEn ? (v.nameEn || v.name) : v.name));
      rows.push({
        id: VIRTUAL_ROW_ID,
        isVirtual: true,
        inUse: true,
        isDefaultSource: true,
        provider_id: eff.provider,
        vendor: v,
        name: displayName,
        displayName,
        mode: v.mode || (eff.provider === 'mock' ? 'off' : 'cloud'),
        endpoint: ep || (eff.provider === 'edge_tts' ? (isEn ? 'Free cloud · No key' : '免费云端 · 免 Key') : eff.provider === 'default' ? (isEn ? 'Built-in time tool' : '本地零依赖') : ''),
        model: eff.model || '',
        rawEff: eff,
      });
    }

    for (const mc of dbRows) {
      const ep = getPrimaryEndpoint(mc);
      const v = findVendorSmart(activeSlot, mc.provider_id, ep);
      const sec = classifySecretState(mc, isEn);
      const displayName = formatModelConfigDisplayName(mc, isEn ? 'en' : 'zh');
      rows.push({
        id: mc.id,
        isVirtual: false,
        inUse: Boolean(mc.is_enabled && mc.is_default),
        isDefaultSource: false,
        provider_id: mc.provider_id,
        vendor: v,
        name: mc.name,
        displayName,
        mode: mc.mode || v.mode || 'hybrid',
        endpoint: ep,
        model: mc.params?.model || mc.params?.backend || mc.params?.voice || mc.params?.speaker || '',
        sec,
        mc,
      });
    }

    rows.sort((a, b) => {
      if (a.inUse !== b.inUse) return a.inUse ? -1 : 1;
      if (!a.isVirtual && !b.isVirtual) {
        if (Boolean(a.mc.is_enabled) !== Boolean(b.mc.is_enabled)) {
          return a.mc.is_enabled ? -1 : 1;
        }
      }
      return 0;
    });

    const totalUnfiltered = rows.length;
    const filtered = kw
      ? rows.filter((r) => `${r.name} ${r.provider_id} ${r.model} ${r.endpoint}`.toLowerCase().includes(kw))
      : rows;

    return { rows: filtered, totalUnfiltered };
  };

  const lang = getLang();
  const slotMeta = V2_SLOTS.find((s) => s.id === activeSlot) || V2_SLOTS[0];

  viewRoot.innerHTML = `
    <header class="v2-page-header">
      <h1 class="page-title">${escapeHtml(t('modelsTitle', lang))}</h1>
      ${slotMeta.id === 'tools' ? '' : `<button type="button" class="btn btn-primary" id="addModelCfgBtn">${escapeHtml(t(slotMeta.addKey, lang))}</button>`}
    </header>

    <div class="v2-slot-strip" id="mcSlotStrip" role="tablist" aria-label="${escapeHtml(t('modelsTitle', lang))}"></div>

    <section class="v2-list-section" id="mcListSection"></section>
  `;

  const renderSlotStrip = () => {
    const curLang = getLang();
    const isEn = curLang === 'en';
    const stripEl = viewRoot.querySelector('#mcSlotStrip');
    if (!stripEl) return;

    stripEl.innerHTML = V2_SLOTS.map((s) => {
      const summary = getSlotActiveSummary(s.id, allConfigs, effectiveSlots, isEn);
      const isActive = s.id === activeSlot;
      return `
        <button type="button" role="tab" aria-selected="${isActive ? 'true' : 'false'}" class="v2-slot-tab ${isActive ? 'active' : ''}" data-slot="${s.id}">
          <div class="v2-slot-tab-top">
            <span class="v2-slot-tab-name">${escapeHtml(t(s.labelKey, curLang))}</span>
            <span class="v2-dot ${summary.active ? 'v2-dot-ok' : ''}" aria-hidden="true"></span>
          </div>
          <div class="v2-slot-tab-val ${summary.active ? '' : 'is-off'}" title="${escapeHtml(summary.shortName)}">${escapeHtml(summary.shortName)}</div>
        </button>
      `;
    }).join('');

    stripEl.querySelectorAll('button[data-slot]').forEach((btn) => {
      btn.onclick = () => onRouteChange(`models/${btn.dataset.slot}`);
    });
  };

  const openRowMenu = (triggerBtn, row, kbConflictLocked, lockTitle) => {
    const curLang = getLang();
    const isEn = curLang === 'en';
    const same = activeMenuEl && activeMenuEl.dataset.v2MenuFor === row.id;
    closeRowMenu();
    if (same) return;

    const mc = row.mc;
    const menu = document.createElement('div');
    menu.className = 'v2-popover-menu';
    menu.setAttribute('role', 'menu');
    menu.dataset.v2MenuFor = row.id;
    menu.innerHTML = `
      <button type="button" class="v2-popover-item" role="menuitem" data-act="test">${escapeHtml(t('testAction', curLang))}</button>
      <button type="button" class="v2-popover-item" role="menuitem" data-act="dup">${escapeHtml(t('copyAsCustom', curLang))}</button>
      ${mc.is_enabled ? `<button type="button" class="v2-popover-item" role="menuitem" data-act="toggle">${escapeHtml(t('disableAction', curLang))}</button>` : ''}
      ${!mc.is_default && !kbConflictLocked ? `<button type="button" class="v2-popover-item" role="menuitem" data-act="default">${escapeHtml(t('setInUse', curLang))}</button>` : ''}
      <div class="v2-popover-sep" role="separator"></div>
      <button type="button" class="v2-popover-item is-danger" role="menuitem" data-act="del">${escapeHtml(t('delete', curLang))}</button>
    `;
    document.body.appendChild(menu);
    activeMenuEl = menu;

    const rect = triggerBtn.getBoundingClientRect();
    const menuRect = menu.getBoundingClientRect();
    const top = (rect.bottom + 6 + menuRect.height > window.innerHeight - 12)
      ? Math.max(12, rect.top - menuRect.height - 6)
      : rect.bottom + 6;
    const left = Math.max(12, Math.min(window.innerWidth - menuRect.width - 12, rect.right - menuRect.width));
    menu.style.top = `${top}px`;
    menu.style.left = `${left}px`;

    menu.querySelectorAll('button[data-act]').forEach((item) => {
      item.onclick = async () => {
        const act = item.dataset.act;
        closeRowMenu();
        try {
          if (act === 'test') {
            const res = await api.post(`/api/v1/admin/model-configs/${encodeURIComponent(mc.id)}/test`, {});
            toast(`${res.ok ? '✓' : '✕'} ${res.message || (res.ok ? 'OK' : 'Failed')}${res.latency_ms != null ? ` · ${res.latency_ms} ms` : ''}`, res.ok ? 'ok' : 'error');
          } else if (act === 'dup') {
            await api.post(`/api/v1/admin/model-configs/${encodeURIComponent(mc.id)}/duplicate`, {});
            toast(isEn ? 'Duplicated as custom config' : '已复制为自定义配置', 'ok');
            await reloadConfigs();
          } else if (act === 'toggle') {
            await api.post(`/api/v1/admin/model-configs/${encodeURIComponent(mc.id)}/toggle`, {});
            toast(isEn ? 'Disabled' : '已停用');
            await reloadConfigs();
          } else if (act === 'default') {
            if (kbConflictLocked) {
              toast(lockTitle, 'error');
              return;
            }
            await api.post(`/api/v1/admin/model-configs/${encodeURIComponent(mc.id)}/default`, {});
            toast(isEn ? `Switched to "${mc.name}"` : `已切换为「${mc.name}」`, 'ok');
            await reloadConfigs();
          } else if (act === 'del') {
            const ok = await confirmDialog(
              isEn ? `Delete "${mc.name}"? Roles using it will revert to global default.` : `确认删除「${mc.name}」吗？引用它的角色将自动回退为跟随全局默认。`,
              { danger: true }
            );
            if (!ok) return;
            await api.del(`/api/v1/admin/model-configs/${encodeURIComponent(mc.id)}`);
            selectedIds.delete(mc.id);
            toast(isEn ? 'Deleted' : '已删除');
            await reloadConfigs();
          }
        } catch (err) {
          showError(err);
        }
      };
    });

    setTimeout(() => {
      document.addEventListener('click', onGlobalMenuClick);
      document.addEventListener('keydown', onGlobalMenuKey);
    }, 0);
  };

  const renderToolsCapabilitiesList = (section, curLang, isEn) => {
    const state = resolveToolsSlotState(allConfigs, effectiveSlots);
    const activeCfg = state.config && state.config.provider_id === 'default' ? state.config : null;
    const baseParams = {
      time_enabled: true,
      timezone: 'Asia/Shanghai',
      web_search_enabled: true,
      web_search_provider: 'auto',
      searxng_url: '',
      weather_enabled: true,
      weather_provider: 'open_meteo',
      weather_api_host: '',
      news_enabled: true,
      news_rss_url: '',
      webhook_enabled: false,
      allowed_hosts: [],
      timeout_s: 8.0,
      ...(state.params || {}),
    };
    const caps = buildToolCapabilities(baseParams, isEn, {
      slotEnabled: state.slotEnabled,
      secretFields: activeCfg?.secret_fields || [],
      hasSecret: Boolean(activeCfg?.has_secret),
    });
    const enabledCount = caps.filter((c) => c.enabled).length;

    const persistToolsParams = async (nextParams, { activate = true, showSavedToast = true } = {}) => {
      const targetRow = allConfigs.find((c) => c.slot === 'tools' && c.provider_id === 'default' && c.is_default)
        || allConfigs.find((c) => c.slot === 'tools' && c.provider_id === 'default');
      if (targetRow) {
        await api.put(`/api/v1/admin/model-configs/${encodeURIComponent(targetRow.id)}`, {
          params: nextParams,
          is_enabled: true,
        });
        if (activate && (!targetRow.is_default || !targetRow.is_enabled)) {
          await api.post(`/api/v1/admin/model-configs/${encodeURIComponent(targetRow.id)}/default`, {});
        }
      } else {
        await api.post('/api/v1/admin/model-configs', {
          slot: 'tools',
          provider_id: 'default',
          name: isEn ? 'Built-in Tools' : '内置工具集（时间 / 搜索 / 天气 / 新闻）',
          mode: 'local',
          params: nextParams,
          is_enabled: true,
          is_default: activate,
        });
      }
      if (showSavedToast) toast(t('toolsSavedToast', curLang), 'ok');
      await reloadConfigs();
    };

    const disableAllTools = async () => {
      const offRow = allConfigs.find((c) => c.slot === 'tools' && c.provider_id === 'off');
      if (offRow) {
        await api.post(`/api/v1/admin/model-configs/${encodeURIComponent(offRow.id)}/default`, {});
      } else {
        await api.post('/api/v1/admin/model-configs', {
          slot: 'tools',
          provider_id: 'off',
          name: isEn ? 'Tools Off' : '关闭工具调用',
          mode: 'local',
          params: {},
          is_enabled: true,
          is_default: true,
        });
      }
      toast(isEn ? 'All tools disabled' : '已关闭全部工具调用');
      await reloadConfigs();
    };

    const openSingleToolDrawer = (cap) => {
      const dLang = getLang();
      const dEn = dLang === 'en';
      const defaultSchema = (schemasBySlot.tools || []).find((s) => s.provider_id === 'default');
      const schemaFields = defaultSchema?.config_schema || [];
      let localDraft = { ...baseParams };
      let showKey = false;
      let secretInput = '';

      const renderToolForm = (bodyEl) => {
        const panel = bodyEl.closest('.drawer-panel');
        if (!panel) return;
        panel.classList.add('v2-drawer-panel');
        bodyEl.className = 'v2-drawer-body';
        panel.querySelector('.v2-drawer-footer')?.remove();

        const head = panel.querySelector('.drawer-head');
        if (head) {
          head.className = 'drawer-head v2-drawer-head';
          head.innerHTML = `
            <div>
              <h3 class="v2-drawer-title">${escapeHtml(cap.name)}</h3>
              <div class="v2-svb-meta" style="margin-top:4px">${escapeHtml(cap.subtitle)}</div>
            </div>
            <button type="button" class="v2-drawer-close" id="drawerCloseBtn" aria-label="${escapeHtml(t('close', dLang))}">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12"/></svg>
            </button>
          `;
          head.querySelector('#drawerCloseBtn')?.addEventListener('click', closeDrawer);
        }

        const storedFields = Array.isArray(activeCfg?.secret_fields) ? activeCfg.secret_fields : [];
        let fieldsHtml = '';
        if (cap.id === 'get_current_time') {
          const tzVal = String(localDraft.timezone || 'Asia/Shanghai');
          const presets = ['Asia/Shanghai', 'UTC', 'America/New_York', 'Europe/London', 'Asia/Tokyo'];
          const options = presets.includes(tzVal) ? presets : [tzVal, ...presets];
          fieldsHtml = `
            <div class="v2-keyless-note">
              <span>${escapeHtml(dEn ? 'Built-in zero-dependency time lookup.' : '内置零依赖时间查询能力，免 Key 开箱即用。')}</span>
            </div>
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(dEn ? 'Default Timezone' : '默认时区')}</span></label>
              <select class="v2-select" name="param.timezone">
                ${options.map((tz) => `<option value="${escapeHtml(tz)}" ${tz === tzVal ? 'selected' : ''}>${escapeHtml(tz)}</option>`).join('')}
              </select>
            </div>
          `;
        } else if (cap.id === 'web_search') {
          const prov = String(localDraft.web_search_provider || 'auto');
          const provField = schemaFields.find((f) => f.key === 'web_search_provider');
          const hasKey = Boolean(activeCfg?.has_secret && storedFields.includes('web_search_api_key'));
          fieldsHtml = `
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(dEn ? 'Search Engine' : '搜索引擎')}</span></label>
              <select class="v2-select" name="param.web_search_provider" id="toolSearchProviderSel">
                ${(provField?.options || []).map((o) => `<option value="${escapeHtml(o.value)}" ${String(o.value) === prov ? 'selected' : ''}>${escapeHtml(o.label)}</option>`).join('')}
              </select>
            </div>
            ${['auto', 'tavily', 'metaso', 'bocha'].includes(prov) ? `
              <div class="v2-field">
                <label class="v2-field-label"><span>${escapeHtml(dEn ? 'API Key (optional, RAM only)' : 'API Key（可选，仅存内存）')}</span></label>
                <div class="v2-input-wrap">
                  <input class="v2-input mono" style="padding-right:40px" id="toolSecretInput" name="param.web_search_api_key" type="${showKey ? 'text' : 'password'}" value="${escapeHtml(secretInput)}" placeholder="${escapeHtml(hasKey ? (dEn ? 'Saved — leave empty to keep' : '已配置，留空保持不变') : (dEn ? 'Leave empty for keyless multi-source (Google News / Bing RSS)' : '留空即免 Key 多源自动（Google News / Bing RSS）'))}" autocomplete="off" />
                  <button type="button" class="v2-eye-btn" id="toolEyeBtn" title="${escapeHtml(dEn ? 'Show or hide' : '显示或隐藏')}">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>
                  </button>
                </div>
                <div class="v2-field-hint">${escapeHtml(t('memoryKeyNote', dLang))}</div>
              </div>
            ` : ''}
            ${['auto', 'searxng'].includes(prov) ? `
              <div class="v2-field">
                <label class="v2-field-label"><span>${escapeHtml(dEn ? 'SearXNG URL' : 'SearXNG 实例地址')}</span></label>
                <input class="v2-input mono" type="url" name="param.searxng_url" value="${escapeHtml(localDraft.searxng_url || '')}" placeholder="https://searx.example.com" />
                <div class="v2-field-hint">${escapeHtml(dEn ? 'Public HTTPS endpoint only (SSRF protected).' : '仅限公网地址，受 SSRF 安全防护。')}</div>
              </div>
            ` : ''}
          `;
        } else if (cap.id === 'get_weather') {
          const prov = String(localDraft.weather_provider || 'open_meteo');
          const provField = schemaFields.find((f) => f.key === 'weather_provider');
          const hasKey = Boolean(activeCfg?.has_secret && storedFields.includes('weather_api_key'));
          fieldsHtml = `
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(dEn ? 'Weather Source' : '天气数据源')}</span></label>
              <select class="v2-select" name="param.weather_provider" id="toolWeatherProviderSel">
                ${(provField?.options || []).map((o) => `<option value="${escapeHtml(o.value)}" ${String(o.value) === prov ? 'selected' : ''}>${escapeHtml(o.label)}</option>`).join('')}
              </select>
            </div>
            ${prov === 'qweather' ? `
              <div class="v2-field">
                <label class="v2-field-label"><span>${escapeHtml(dEn ? 'QWeather API Key (RAM only)' : '和风天气 API Key（仅存内存）')}</span></label>
                <div class="v2-input-wrap">
                  <input class="v2-input mono" style="padding-right:40px" id="toolSecretInput" name="param.weather_api_key" type="${showKey ? 'text' : 'password'}" value="${escapeHtml(secretInput)}" placeholder="${escapeHtml(hasKey ? (dEn ? 'Saved — leave empty to keep' : '已配置，留空保持不变') : 'QWEATHER_API_KEY')}" autocomplete="off" />
                  <button type="button" class="v2-eye-btn" id="toolEyeBtn" title="${escapeHtml(dEn ? 'Show or hide' : '显示或隐藏')}">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>
                  </button>
                </div>
                <div class="v2-field-hint">${escapeHtml(t('memoryKeyNote', dLang))}</div>
              </div>
              <div class="v2-field">
                <label class="v2-field-label"><span>${escapeHtml(dEn ? 'QWeather API Host' : '和风天气 API Host')}</span></label>
                <input class="v2-input mono" type="text" name="param.weather_api_host" value="${escapeHtml(localDraft.weather_api_host || '')}" placeholder="abc.qweatherapi.com" />
                <div class="v2-field-hint">${escapeHtml(dEn ? 'Bare domain without https://.' : '填写纯域名，不含 https://。')}</div>
              </div>
            ` : `
              <div class="v2-keyless-note">
                <span>${escapeHtml(dEn ? 'Open-Meteo works worldwide with zero API key.' : 'Open-Meteo 全球天气接口免 Key 开箱即用。')}</span>
              </div>
            `}
          `;
        } else if (cap.id === 'get_news') {
          fieldsHtml = `
            <div class="v2-keyless-note">
              <span>${escapeHtml(dEn ? 'Defaults to Chinanews official category RSS feeds (no key).' : '留空默认使用中新网官方分频道 RSS，免 Key 即用。')}</span>
            </div>
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(dEn ? 'Custom RSS URL (optional)' : '自定义 RSS 地址（可选）')}</span></label>
              <input class="v2-input mono" type="url" name="param.news_rss_url" value="${escapeHtml(localDraft.news_rss_url || '')}" placeholder="https://example.com/rss.xml" />
              <div class="v2-field-hint">${escapeHtml(dEn ? 'Public HTTP(S) feed only (SSRF protected).' : '仅限公网地址，受 SSRF 安全防护。')}</div>
            </div>
          `;
        } else if (cap.id === 'http_webhook') {
          const csvHosts = Array.isArray(localDraft.allowed_hosts)
            ? localDraft.allowed_hosts.join(', ')
            : String(localDraft.allowed_hosts || '');
          fieldsHtml = `
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(dEn ? 'Allowed Hosts (comma-separated)' : '白名单主机（逗号分隔）')}</span></label>
              <input class="v2-input mono" type="text" name="param.allowed_hosts" value="${escapeHtml(csvHosts)}" placeholder="api.example.com" />
              <div class="v2-field-hint">${escapeHtml(dEn ? 'Empty allowlist denies all outbound requests.' : '留空将拒绝一切外部请求以防 SSRF。')}</div>
            </div>
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(dEn ? 'Timeout (seconds)' : '超时时间（秒）')}</span></label>
              <input class="v2-input mono" type="number" name="param.timeout_s" min="1" max="30" step="0.5" value="${escapeHtml(localDraft.timeout_s ?? 8)}" />
            </div>
          `;
        }

        bodyEl.innerHTML = `<form id="toolSingleForm" autocomplete="off">${fieldsHtml}</form>`;

        const footer = document.createElement('div');
        footer.className = 'v2-drawer-footer';
        footer.style.justifyContent = 'flex-end';
        footer.innerHTML = `
          <div class="v2-footer-right">
            <button type="button" class="btn" id="toolDrawerCancelBtn">${escapeHtml(t('cancel', dLang))}</button>
            <button type="button" class="btn btn-primary" id="toolDrawerSaveBtn">${escapeHtml(dEn ? 'Save & Apply' : '保存并生效')}</button>
          </div>
        `;
        panel.appendChild(footer);

        const syncLocalDraft = () => {
          const form = bodyEl.querySelector('#toolSingleForm');
          if (!form) return;
          const secEl = form.querySelector('#toolSecretInput');
          if (secEl) secretInput = secEl.value;
          const selSearch = form.querySelector('[name="param.web_search_provider"]');
          if (selSearch) localDraft.web_search_provider = selSearch.value;
          const selWeather = form.querySelector('[name="param.weather_provider"]');
          if (selWeather) localDraft.weather_provider = selWeather.value;
          const tzEl = form.querySelector('[name="param.timezone"]');
          if (tzEl) localDraft.timezone = tzEl.value;
          const sxEl = form.querySelector('[name="param.searxng_url"]');
          if (sxEl) localDraft.searxng_url = sxEl.value.trim();
          const qwHostEl = form.querySelector('[name="param.weather_api_host"]');
          if (qwHostEl) localDraft.weather_api_host = qwHostEl.value.trim();
          const rssEl = form.querySelector('[name="param.news_rss_url"]');
          if (rssEl) localDraft.news_rss_url = rssEl.value.trim();
          const hostsEl = form.querySelector('[name="param.allowed_hosts"]');
          if (hostsEl) {
            localDraft.allowed_hosts = hostsEl.value.split(',').map((s) => s.trim()).filter(Boolean);
          }
          const toEl = form.querySelector('[name="param.timeout_s"]');
          if (toEl) localDraft.timeout_s = parseFloat(toEl.value) || 8.0;
        };

        bodyEl.querySelector('#toolSearchProviderSel')?.addEventListener('change', () => {
          syncLocalDraft();
          renderToolForm(bodyEl);
        });
        bodyEl.querySelector('#toolWeatherProviderSel')?.addEventListener('change', () => {
          syncLocalDraft();
          renderToolForm(bodyEl);
        });
        bodyEl.querySelector('#toolEyeBtn')?.addEventListener('click', () => {
          syncLocalDraft();
          showKey = !showKey;
          renderToolForm(bodyEl);
        });
        footer.querySelector('#toolDrawerCancelBtn')?.addEventListener('click', closeDrawer);
        footer.querySelector('#toolDrawerSaveBtn')?.addEventListener('click', async (e) => {
          const btn = e.currentTarget;
          btn.disabled = true;
          syncLocalDraft();
          const nextParams = { ...localDraft };
          if (cap.id === 'web_search' && secretInput.trim()) {
            nextParams.web_search_api_key = secretInput.trim();
          }
          if (cap.id === 'get_weather' && secretInput.trim()) {
            nextParams.weather_api_key = secretInput.trim();
          }
          try {
            await persistToolsParams(nextParams, { activate: true, showSavedToast: true });
            closeDrawer();
          } catch (err) {
            btn.disabled = false;
            showError(err);
          }
        });
      };

      openDrawer(cap.name, '', renderToolForm);
    };

    section.innerHTML = `
      ${!state.slotEnabled ? `
        <div class="v2-tools-off-banner">
          <span>${escapeHtml(t('toolsOffBanner', curLang))}</span>
          <button type="button" class="btn btn-sm btn-primary" id="toolsRestoreBtn">${escapeHtml(t('toolsRestoreBtn', curLang))}</button>
        </div>
      ` : ''}

      <div class="v2-list-head">
        <h2 class="v2-list-title">
          <span>${escapeHtml(t('toolsListTitle', curLang))}</span>
          <span class="v2-list-count">${enabledCount}/${caps.length}</span>
        </h2>
        ${state.slotEnabled ? `
          <button type="button" class="v2-link-quiet" id="toolsDisableAllBtn">${escapeHtml(t('toolsDisableAllBtn', curLang))}</button>
        ` : ''}
      </div>

      <div class="v2-config-list v2-tools-list">
        ${caps.map((cap) => `
          <div class="v2-config-row v2-tool-row ${cap.enabled ? '' : 'is-dim'}" data-tool-id="${escapeHtml(cap.id)}">
            <div class="v2-row-left">
              <div class="v2-vendor-badge" style="background:${escapeHtml(cap.bg)};color:${escapeHtml(cap.fg)}">${escapeHtml(cap.abbr)}</div>
              <div class="v2-row-main">
                <div class="v2-row-title-line">
                  <span class="v2-row-title">${escapeHtml(cap.name)}</span>
                  <span class="v2-pill ${cap.enabled ? 'v2-pill-ok' : 'v2-pill-muted'}">${escapeHtml(cap.enabled ? t('enabled', curLang) : t('disabled', curLang))}</span>
                </div>
                <div class="v2-row-sub" title="${escapeHtml(cap.subtitle)}">${escapeHtml(cap.subtitle)}</div>
              </div>
            </div>
            <div class="v2-row-actions">
              <button type="button" class="btn btn-sm" data-tool-cfg="${escapeHtml(cap.id)}">${escapeHtml(t('toolsConfigureBtn', curLang))}</button>
              <label class="toggle-switch is-compact" aria-label="${escapeHtml(cap.name)}">
                <input type="checkbox" data-tool-toggle="${escapeHtml(cap.id)}" ${cap.enabled ? 'checked' : ''} />
                <span class="toggle-track"></span>
              </label>
            </div>
          </div>
        `).join('')}
      </div>

      <div class="v2-list-footnote">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>
        <span>${escapeHtml(t('modelsMemoryNote', curLang))}</span>
      </div>
    `;

    section.querySelector('#toolsRestoreBtn')?.addEventListener('click', async (e) => {
      e.currentTarget.disabled = true;
      try {
        await persistToolsParams({ ...baseParams }, { activate: true, showSavedToast: true });
      } catch (err) {
        e.currentTarget.disabled = false;
        showError(err);
      }
    });

    section.querySelector('#toolsDisableAllBtn')?.addEventListener('click', async (e) => {
      e.currentTarget.disabled = true;
      try {
        await disableAllTools();
      } catch (err) {
        e.currentTarget.disabled = false;
        showError(err);
      }
    });

    section.querySelectorAll('input[data-tool-toggle]').forEach((input) => {
      input.onchange = async () => {
        const cap = caps.find((c) => c.id === input.dataset.toolToggle);
        if (!cap) return;
        input.disabled = true;
        try {
          const nextParams = { ...baseParams, [cap.toggleKey]: Boolean(input.checked) };
          await persistToolsParams(nextParams, { activate: true, showSavedToast: true });
        } catch (err) {
          input.checked = !input.checked;
          input.disabled = false;
          showError(err);
        }
      };
    });

    section.querySelectorAll('button[data-tool-cfg]').forEach((btn) => {
      btn.onclick = () => {
        const cap = caps.find((c) => c.id === btn.dataset.toolCfg);
        if (cap) openSingleToolDrawer(cap);
      };
    });
  };

  const renderMainList = () => {
    closeRowMenu();
    const curLang = getLang();
    const isEn = curLang === 'en';
    const section = viewRoot.querySelector('#mcListSection');
    if (!section) return;

    if (activeSlot === 'tools') {
      renderToolsCapabilitiesList(section, curLang, isEn);
      return;
    }

    const { rows, totalUnfiltered } = buildUnifiedRows(isEn);
    const { activeType: activeKbType, notice: kbNotice } = getActiveKbLockInfo(isEn);
    const showSearch = totalUnfiltered >= 5 || searchQuery.trim().length > 0;
    const showChrome = shouldShowTableChrome(rows.length, DEFAULT_PAGE_SIZE);
    if (!showChrome) {
      selectedIds.clear();
      currentPage = 1;
    }
    currentPage = clampPage(currentPage, rows.length, pageSize);
    const pageMeta = paginateItems(rows, currentPage, pageSize);
    const visibleRows = showChrome ? pageMeta.items : rows;

    // Quick-add 3 popular vendor cards when user has <= 3 visible configs
    const usedVendorIds = new Set(rows.map((r) => r.vendor?.id).filter(Boolean));
    const quickCandidates = (VENDOR_GROUPS[activeSlot] || [])
      .flatMap((g) => g.items)
      .filter((v) => !usedVendorIds.has(v.id) && v.mode !== 'off');
    const quickVendors = totalUnfiltered <= 3 ? quickCandidates.slice(0, 3) : [];

    section.innerHTML = `
      <div class="v2-list-head">
        <h2 class="v2-list-title">
          <span>${escapeHtml(t('myConfigsTitle', curLang))}</span>
          ${totalUnfiltered > 1 ? `<span class="v2-list-count">${totalUnfiltered}</span>` : ''}
        </h2>
        ${showSearch ? `
          <div class="v2-search-wrap">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
            <input type="search" id="mcSearchInput" value="${escapeHtml(searchQuery)}" placeholder="${escapeHtml(t('modelsSearchPh', curLang))}" />
          </div>
        ` : ''}
      </div>

      ${kbNotice ? `
        <div class="v2-mutex-banner">
          <span class="v2-dot v2-dot-ok" aria-hidden="true"></span>
          <span>${escapeHtml(kbNotice)}</span>
        </div>
      ` : ''}

      <div class="v2-config-list">
        ${visibleRows.length === 0 ? `
          <div class="v2-empty-box">
            <h3>${escapeHtml(searchQuery.trim()
              ? (isEn ? 'No matching connections' : '未找到匹配的配置')
              : (isEn ? `No ${t(slotMeta.labelKey, curLang)} configured yet` : `尚未配置${t(slotMeta.labelKey, curLang)}`))}</h3>
            <p>${escapeHtml(searchQuery.trim()
              ? (isEn ? 'Try a different keyword or add a new provider.' : '请尝试其他关键词，或点击下方添加新服务商。')
              : (isEn ? 'Pick a popular provider below — connect in 15 seconds.' : '点选下方常用服务，最快 15 秒即可完成连接。'))}</p>
            <button type="button" class="btn btn-primary" id="mcEmptyAddBtn">${escapeHtml(t(slotMeta.addKey, curLang))}</button>
          </div>
        ` : visibleRows.map((row) => {
          const v = row.vendor;
          const isCloud = row.mode === 'cloud';
          const isKeyless = row.mode === 'keyless' || row.provider_id === 'edge_tts' || row.provider_id === 'default';
          const cleanModel = row.model && row.model !== row.endpoint ? String(row.model) : '';
          const subParts = isKeyless
            ? [row.endpoint || (isEn ? 'Free · No key required' : '免费免 Key · 开箱即用'), cleanModel].filter((p, idx, arr) => p && arr.indexOf(p) === idx)
            : [isCloud ? (isEn ? 'Cloud API' : '云端 API') : (isEn ? 'Local' : '本地部署'), cleanModel, row.endpoint].filter((p, idx, arr) => p && arr.indexOf(p) === idx);
          const subLine = subParts.join(' · ');
          const rowTitle = row.displayName || row.name;

          const kbConflictLocked = !row.isVirtual && Boolean(
            activeSlot === 'knowledge'
            && activeKbType
            && !row.mc.is_enabled
            && (row.provider_id === 'local_docs' || row.provider_id === 'ragflow')
            && row.provider_id !== activeKbType
          );
          const lockTitle = kbConflictLocked ? kbNotice : '';

          const isMissingKey = !row.isVirtual && row.sec?.kind === 'missing';
          const isMemKey = !row.isVirtual && row.sec?.kind === 'memory';

          return `
            <div class="v2-config-row ${row.inUse ? 'is-active' : ''}" data-row-id="${escapeHtml(row.id)}">
              <div class="v2-row-left">
                <div class="v2-vendor-badge" style="background:${escapeHtml(v.bg || '#F4F4F5')};color:${escapeHtml(v.fg || '#18181B')}">${escapeHtml(v.abbr || '?')}</div>
                <div class="v2-row-main">
                  <div class="v2-row-title-line">
                    <span class="v2-row-title">${escapeHtml(rowTitle)}</span>
                    ${row.inUse ? `<span class="v2-pill v2-pill-ok">${escapeHtml(t('badgeInUse', curLang))}</span>` : ''}
                    ${row.isDefaultSource ? `<span class="v2-pill v2-pill-muted">${escapeHtml(t('badgeDefaultSource', curLang))}</span>` : ''}
                    ${isMissingKey ? `<span class="v2-pill v2-pill-warn">${escapeHtml(t('badgeKeyNeeded', curLang))}</span>` : ''}
                    ${isMemKey && !row.inUse ? `<span class="v2-pill v2-pill-muted">${escapeHtml(t('badgeMemoryKey', curLang))}</span>` : ''}
                  </div>
                  <div class="v2-row-sub" title="${escapeHtml(subLine)}">${escapeHtml(subLine)}</div>
                </div>
              </div>
              <div class="v2-row-actions">
                ${row.isVirtual ? `
                  <button type="button" class="btn btn-sm" data-row-act="test-virtual">${escapeHtml(t('testAction', curLang))}</button>
                  <button type="button" class="btn btn-sm" data-row-act="edit-virtual">${escapeHtml(t('edit', curLang))}</button>
                  <button type="button" class="btn btn-sm btn-ghost" data-row-act="dup-virtual">${escapeHtml(t('copyAsCustom', curLang))}</button>
                ` : row.inUse ? `
                  <button type="button" class="btn btn-sm" data-row-act="test" data-id="${escapeHtml(row.id)}">${escapeHtml(t('testAction', curLang))}</button>
                  <button type="button" class="btn btn-sm" data-row-act="edit" data-id="${escapeHtml(row.id)}">${escapeHtml(t('edit', curLang))}</button>
                  <button type="button" class="plp-icon-btn" data-v2-menu="${escapeHtml(row.id)}" aria-label="${escapeHtml(t('moreActions', curLang))}" aria-haspopup="menu">⋯</button>
                ` : (!row.mc.is_enabled && isMissingKey) ? `
                  <button type="button" class="btn btn-sm" data-row-act="edit" data-id="${escapeHtml(row.id)}">${escapeHtml(t('fillKeyAction', curLang))}</button>
                  <button type="button" class="plp-icon-btn" data-v2-menu="${escapeHtml(row.id)}" aria-label="${escapeHtml(t('moreActions', curLang))}" aria-haspopup="menu">⋯</button>
                ` : !row.mc.is_enabled ? `
                  <button type="button" class="btn btn-sm" data-row-act="enable" data-id="${escapeHtml(row.id)}" ${kbConflictLocked ? `disabled title="${escapeHtml(lockTitle)}"` : ''}>${escapeHtml(t('enableAction', curLang))}</button>
                  <button type="button" class="btn btn-sm btn-ghost" data-row-act="edit" data-id="${escapeHtml(row.id)}">${escapeHtml(t('edit', curLang))}</button>
                  <button type="button" class="plp-icon-btn" data-v2-menu="${escapeHtml(row.id)}" aria-label="${escapeHtml(t('moreActions', curLang))}" aria-haspopup="menu">⋯</button>
                ` : `
                  <button type="button" class="btn btn-sm" data-row-act="activate" data-id="${escapeHtml(row.id)}" ${kbConflictLocked ? `disabled title="${escapeHtml(lockTitle)}"` : ''}>${escapeHtml(t('setInUse', curLang))}</button>
                  <button type="button" class="btn btn-sm btn-ghost" data-row-act="edit" data-id="${escapeHtml(row.id)}">${escapeHtml(t('edit', curLang))}</button>
                  <button type="button" class="plp-icon-btn" data-v2-menu="${escapeHtml(row.id)}" aria-label="${escapeHtml(t('moreActions', curLang))}" aria-haspopup="menu">⋯</button>
                `}
              </div>
            </div>
          `;
        }).join('')}
      </div>

      ${showChrome ? renderPaginationHtml(pageMeta, { idPrefix: 'mc', lang: curLang }) : ''}

      ${quickVendors.length > 0 ? `
        <div class="v2-quick-add-wrap">
          <div class="v2-quick-add-head">
            <span class="v2-quick-add-label">${escapeHtml(t('quickAddTitle', curLang))}</span>
            <button type="button" class="v2-link-quiet" id="mcBrowseAllBtn">${escapeHtml(t('browseAllProviders', curLang))} ›</button>
          </div>
          <div class="v2-quick-add-grid">
            ${quickVendors.map((v) => `
              <button type="button" class="v2-quick-card" data-quick-vendor="${escapeHtml(v.id)}">
                <div class="v2-vendor-badge sm" style="background:${escapeHtml(v.bg)};color:${escapeHtml(v.fg)}">${escapeHtml(v.abbr)}</div>
                <div class="v2-quick-card-text">
                  <div class="v2-quick-card-name">${escapeHtml(isEn ? (v.nameEn || v.name) : v.name)}</div>
                  <div class="v2-quick-card-sub">${escapeHtml(isEn ? v.descEn : v.descZh)}</div>
                </div>
                <span class="v2-quick-card-plus" aria-hidden="true">+</span>
              </button>
            `).join('')}
          </div>
        </div>
      ` : ''}

      <div class="v2-list-footnote">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>
        <span>${escapeHtml(t('modelsMemoryNote', curLang))}</span>
      </div>
    `;

    // Bind search
    const searchInput = section.querySelector('#mcSearchInput');
    if (searchInput) {
      let composing = false;
      const applySearch = () => {
        searchQuery = searchInput.value;
        currentPage = 1;
        renderMainList();
      };
      searchInput.addEventListener('compositionstart', () => { composing = true; });
      searchInput.addEventListener('compositionend', () => {
        composing = false;
        applySearch();
      });
      searchInput.addEventListener('input', () => {
        if (!composing) applySearch();
      });
      searchInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          applySearch();
        }
      });
    }

    section.querySelector('#mcEmptyAddBtn')?.addEventListener('click', () => openWizard(1));
    section.querySelector('#mcBrowseAllBtn')?.addEventListener('click', () => openWizard(1));
    section.querySelectorAll('button[data-quick-vendor]').forEach((btn) => {
      btn.onclick = () => {
        const v = findVendorById(activeSlot, btn.dataset.quickVendor);
        if (v) openWizard(2, { vendor: v });
      };
    });

    section.querySelectorAll('button[data-row-act]').forEach((btn) => {
      btn.onclick = async () => {
        const act = btn.dataset.rowAct;
        const id = btn.dataset.id;
        try {
          if (act === 'test-virtual') {
            const eff = effectiveSlots?.[activeSlot];
            if (!eff) return;
            btn.disabled = true;
            const res = await api.post('/api/v1/admin/model-configs/test-draft', {
              slot: activeSlot,
              provider_id: eff.provider,
              params: buildEffectivePrefill(activeSlot, eff),
            });
            toast(`${res.ok ? '✓' : '✕'} ${res.message || (res.ok ? 'OK' : 'Failed')}${res.latency_ms != null ? ` · ${res.latency_ms} ms` : ''}`, res.ok ? 'ok' : 'error');
            btn.disabled = false;
          } else if (act === 'edit-virtual') {
            const eff = effectiveSlots?.[activeSlot];
            const v = findVendorSmart(activeSlot, eff?.provider || '', eff?.base_url || '');
            openWizard(2, {
              vendor: v,
              prefillParams: buildEffectivePrefill(activeSlot, eff),
              defaultActivate: true,
              prefillName: v.name && eff?.model ? `${v.name} · ${eff.model}` : (v.name || ''),
            });
          } else if (act === 'dup-virtual') {
            const eff = effectiveSlots?.[activeSlot];
            const v = findVendorSmart(activeSlot, eff?.provider || '', eff?.base_url || '');
            const baseName = v.name && eff?.model ? `${v.name} · ${eff.model}` : (v.name || '');
            openWizard(2, {
              vendor: v,
              prefillParams: buildEffectivePrefill(activeSlot, eff),
              defaultActivate: false,
              prefillName: isEn ? `${baseName} (Custom)` : `${baseName}（自定义）`,
            });
          } else if (act === 'test') {
            btn.disabled = true;
            const res = await api.post(`/api/v1/admin/model-configs/${encodeURIComponent(id)}/test`, {});
            toast(`${res.ok ? '✓' : '✕'} ${res.message || (res.ok ? 'OK' : 'Failed')}${res.latency_ms != null ? ` · ${res.latency_ms} ms` : ''}`, res.ok ? 'ok' : 'error');
            btn.disabled = false;
          } else if (act === 'edit') {
            const mc = allConfigs.find((c) => c.id === id);
            if (!mc) return;
            const v = findVendorSmart(activeSlot, mc.provider_id, getPrimaryEndpoint(mc));
            openWizard(2, { vendor: v, editingConfig: mc });
          } else if (act === 'activate') {
            await api.post(`/api/v1/admin/model-configs/${encodeURIComponent(id)}/default`, {});
            const mc = allConfigs.find((c) => c.id === id);
            toast(isEn ? `Switched to "${mc?.name || ''}"` : `已切换为「${mc?.name || ''}」`, 'ok');
            await reloadConfigs();
          } else if (act === 'enable') {
            await api.post(`/api/v1/admin/model-configs/${encodeURIComponent(id)}/toggle`, {});
            toast(isEn ? 'Enabled' : '已启用', 'ok');
            await reloadConfigs();
          }
        } catch (err) {
          btn.disabled = false;
          showError(err);
        }
      };
    });

    section.querySelectorAll('button[data-v2-menu]').forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const row = rows.find((r) => r.id === btn.dataset.v2Menu);
        if (!row || row.isVirtual) return;
        const kbConflictLocked = Boolean(
          activeSlot === 'knowledge'
          && activeKbType
          && !row.mc.is_enabled
          && (row.provider_id === 'local_docs' || row.provider_id === 'ragflow')
          && row.provider_id !== activeKbType
        );
        openRowMenu(btn, row, kbConflictLocked, kbConflictLocked ? kbNotice : '');
      };
    });

    if (showChrome) {
      bindPaginationEvents(section, {
        idPrefix: 'mc',
        meta: pageMeta,
        onPageChange: (nextPage) => {
          currentPage = nextPage;
          renderMainList();
        },
        onPageSizeChange: (nextSize) => {
          pageSize = nextSize;
          persistedPageSize = nextSize;
          currentPage = 1;
          renderMainList();
        },
      });
    }
  };

  // ── Two-Step Wizard Slide-Over Drawer ──
  const openWizard = (startStep = 1, {
    vendor = null,
    editingConfig = null,
    prefillParams = null,
    prefillName = '',
    defaultActivate = true,
  } = {}) => {
    const curLang = getLang();
    const isEn = curLang === 'en';
    const slotSchemas = schemasBySlot[activeSlot] || [];
    const isEdit = Boolean(editingConfig);

    let step = startStep;
    let selectedVendor = vendor;
    let advOpen = false;
    let showKeyPlain = false;
    let probeState = null; // { kind: 'loading'|'ok'|'err', text }
    let hasProbeFailed = false;
    let draftName = editingConfig?.name || prefillName || '';
    let draftApiKey = '';
    let draftApiKeyEnv = editingConfig?.api_key_env || '';
    let draftParams = {};

    const initDraftForVendor = (v, existing = null, customPrefill = null) => {
      const schema = slotSchemas.find((s) => s.provider_id === v.pid) || slotSchemas[0];
      const defaults = {};
      for (const f of schema?.config_schema || []) {
        if (!f.secret && f.default !== undefined) defaults[f.key] = f.default;
      }
      if (v.baseUrl) {
        if (schema?.config_schema?.some((f) => f.key === 'base_url')) defaults.base_url = v.baseUrl;
        else if (schema?.config_schema?.some((f) => f.key === 'url')) defaults.url = v.baseUrl;
      }
      if (v.wsUrl && schema?.config_schema?.some((f) => f.key === 'ws_url')) defaults.ws_url = v.wsUrl;
      if (v.url && schema?.config_schema?.some((f) => f.key === 'url')) defaults.url = v.url;
      if (v.host && schema?.config_schema?.some((f) => f.key === 'host')) defaults.host = v.host;
      if (v.port !== undefined && schema?.config_schema?.some((f) => f.key === 'port')) defaults.port = v.port;
      if (v.model) {
        if (schema?.config_schema?.some((f) => f.key === 'mode') && v.isDify) defaults.mode = v.model;
        else if (schema?.config_schema?.some((f) => f.key === 'model')) defaults.model = v.model;
      }
      if (v.voice && schema?.config_schema?.some((f) => f.key === 'voice')) defaults.voice = v.voice;
      if (v.voice_id && schema?.config_schema?.some((f) => f.key === 'voice_id')) defaults.voice_id = v.voice_id;
      if (v.speaker !== undefined && schema?.config_schema?.some((f) => f.key === 'speaker')) defaults.speaker = v.speaker;
      if (v.backend && schema?.config_schema?.some((f) => f.key === 'backend')) defaults.backend = v.backend;
      if (v.docs_dir && schema?.config_schema?.some((f) => f.key === 'docs_dir')) defaults.docs_dir = v.docs_dir;
      if (v.model_dir && schema?.config_schema?.some((f) => f.key === 'model_dir')) defaults.model_dir = v.model_dir;
      if (v.top_k !== undefined && schema?.config_schema?.some((f) => f.key === 'top_k')) defaults.top_k = v.top_k;
      if (v.timezone && schema?.config_schema?.some((f) => f.key === 'timezone')) defaults.timezone = v.timezone;
      if (v.time_enabled !== undefined && schema?.config_schema?.some((f) => f.key === 'time_enabled')) defaults.time_enabled = v.time_enabled;
      if (v.resource_id && schema?.config_schema?.some((f) => f.key === 'resource_id')) defaults.resource_id = v.resource_id;
      if (v.lang && schema?.config_schema?.some((f) => f.key === 'lang')) defaults.lang = v.lang;
      if (v.dialect && schema?.config_schema?.some((f) => f.key === 'thinking_dialect')) defaults.thinking_dialect = v.dialect;
      if (v.allow_private_hosts && schema?.config_schema?.some((f) => f.key === 'allow_private_hosts')) defaults.allow_private_hosts = true;

      draftParams = { ...defaults, ...(existing?.params || {}), ...(customPrefill || {}) };
      draftApiKeyEnv = existing?.api_key_env ?? (v.keyEnv || '');
      draftApiKey = '';
      if (existing) {
        draftName = existing.name || '';
      } else if (customPrefill && prefillName) {
        draftName = prefillName;
      } else {
        const autoModel = draftParams.model || draftParams.backend || draftParams.voice || '';
        draftName = autoModel && v.mode !== 'off' && v.mode !== 'keyless'
          ? `${v.name} · ${autoModel}`
          : (isEn ? (v.nameEn || v.name) : v.name);
      }
    };

    if (selectedVendor) {
      initDraftForVendor(selectedVendor, editingConfig, prefillParams);
    }

    const buildCompleteAdapterList = () => {
      const seen = new Set();
      const out = [];
      for (const s of slotSchemas) {
        seen.add(s.provider_id);
        out.push({
          provider_id: s.provider_id,
          name: isEn ? (s.display_name_en || s.display_name || s.provider_id) : (s.display_name || s.provider_id),
          protocol: s.protocol || s.provider_id,
          schema: s,
        });
      }
      return out;
    };

    const renderWizardContent = (bodyEl) => {
      const panel = bodyEl.closest('.drawer-panel');
      if (!panel) return;
      panel.classList.add('v2-drawer-panel');
      bodyEl.className = 'v2-drawer-body';

      const existingFooter = panel.querySelector('.v2-drawer-footer');
      if (existingFooter) existingFooter.remove();

      const head = panel.querySelector('.drawer-head');
      const v = selectedVendor;
      const title = isEdit
        ? `${t('edit', curLang)} · ${draftName || editingConfig?.name || ''}`
        : t(slotMeta.drawerKey, curLang);

      const stepsHtml = isEdit ? '' : `
        <div class="v2-wizard-steps">
          <span class="v2-step-node ${step === 1 ? 'active' : 'done'}">
            <span class="v2-step-num">${step === 1 ? '1' : '✓'}</span>
            <span>${escapeHtml(t('wizardStep1', curLang))}</span>
          </span>
          <span class="v2-step-sep">›</span>
          <span class="v2-step-node ${step === 2 ? 'active' : ''}">
            <span class="v2-step-num">2</span>
            <span>${escapeHtml(t('wizardStep2', curLang))}</span>
          </span>
        </div>
      `;

      if (head) {
        head.className = 'drawer-head v2-drawer-head';
        head.innerHTML = `
          <div>
            <h3 class="v2-drawer-title">${escapeHtml(title)}</h3>
            ${stepsHtml}
          </div>
          <button type="button" class="v2-drawer-close" id="drawerCloseBtn" aria-label="${escapeHtml(t('close', curLang))}">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12"/></svg>
          </button>
        `;
        head.querySelector('#drawerCloseBtn')?.addEventListener('click', closeDrawer);
      }

      if (step === 1) {
        const groups = VENDOR_GROUPS[activeSlot] || [];
        const allAdapters = buildCompleteAdapterList();
        bodyEl.innerHTML = `
          ${groups.map((g) => `
            <div class="v2-vendor-group">
              <div class="v2-vendor-group-title">${escapeHtml(isEn ? g.titleEn : g.titleZh)}</div>
              <div class="v2-vendor-grid">
                ${g.items.map((item) => {
                  const tagTxt = isEn ? (item.tagEn || '') : (item.tagZh || '');
                  return `
                    <button type="button" class="v2-vendor-card" data-pick-vendor="${escapeHtml(item.id)}">
                      <div class="v2-vendor-badge sm" style="background:${escapeHtml(item.bg)};color:${escapeHtml(item.fg)}">${escapeHtml(item.abbr)}</div>
                      <div class="v2-vc-text">
                        <div class="v2-vc-name-row">
                          <span class="v2-vc-name">${escapeHtml(isEn ? (item.nameEn || item.name) : item.name)}</span>
                          ${tagTxt ? `<span class="v2-vc-tag ${item.tagTone === 'neutral' ? 'neutral' : ''}">${escapeHtml(tagTxt)}</span>` : ''}
                        </div>
                        <div class="v2-vc-desc">${escapeHtml(isEn ? item.descEn : item.descZh)}</div>
                      </div>
                      <span class="v2-vc-chevron" aria-hidden="true">›</span>
                    </button>
                  `;
                }).join('')}
              </div>
            </div>
          `).join('')}

          <details class="v2-all-adapters" id="v2AllAdaptersDetails">
            <summary>
              <span>${escapeHtml(t('wizardAllAdapters', curLang))}（${allAdapters.length}）</span>
              <span aria-hidden="true">▾</span>
            </summary>
            <div class="v2-adapter-list">
              ${allAdapters.map((a) => `
                <button type="button" class="v2-adapter-row" data-pick-adapter="${escapeHtml(a.provider_id)}">
                  <span>${escapeHtml(a.name)}</span>
                  <span class="v2-adapter-proto">${escapeHtml(a.provider_id)} / ${escapeHtml(a.protocol)}</span>
                </button>
              `).join('')}
            </div>
          </details>
        `;

        const footer = document.createElement('div');
        footer.className = 'v2-drawer-footer';
        footer.style.justifyContent = 'flex-end';
        footer.innerHTML = `<button type="button" class="btn btn-sm" id="v2CancelBtn">${escapeHtml(t('cancel', curLang))}</button>`;
        panel.appendChild(footer);
        footer.querySelector('#v2CancelBtn')?.addEventListener('click', closeDrawer);

        bodyEl.querySelectorAll('button[data-pick-vendor]').forEach((btn) => {
          btn.onclick = () => {
            const picked = findVendorById(activeSlot, btn.dataset.pickVendor);
            if (!picked) return;
            selectedVendor = picked;
            probeState = null;
            hasProbeFailed = false;
            advOpen = false;
            showKeyPlain = false;
            initDraftForVendor(picked);
            step = 2;
            renderWizardContent(bodyEl);
          };
        });

        bodyEl.querySelectorAll('button[data-pick-adapter]').forEach((btn) => {
          btn.onclick = () => {
            const pid = btn.dataset.pickAdapter;
            const picked = findVendorSmart(activeSlot, pid);
            const rawSchema = slotSchemas.find((s) => s.provider_id === pid);
            selectedVendor = {
              ...picked,
              pid,
              name: isEn ? (rawSchema?.display_name_en || picked.nameEn || pid) : (rawSchema?.display_name || picked.name || pid),
              mode: rawSchema?.mode || picked.mode || 'hybrid',
              isCustom: pid === 'openai_compat' && !picked.baseUrl,
            };
            probeState = null;
            hasProbeFailed = false;
            advOpen = false;
            showKeyPlain = false;
            initDraftForVendor(selectedVendor);
            step = 2;
            renderWizardContent(bodyEl);
          };
        });
        return;
      }

      // ── Step 2: Minimal Form ──
      if (!v) return;
      const schema = slotSchemas.find((s) => s.provider_id === v.pid) || slotSchemas[0];
      const schemaFields = schema?.config_schema || [];
      const secretFields = getSchemaSecretFields(schema);
      const hasInlineSecrets = secretFields.length > 0;
      const isOff = v.pid === 'off' || v.pid === 'mock';
      const isKeyless = v.mode === 'keyless' || v.pid === 'edge_tts' || v.pid === 'default';
      const isLocal = !isOff && !isKeyless && (v.mode === 'local' || (editingConfig?.mode === 'local' && v.pid !== 'ragflow'));
      const modeText = isOff
        ? (isEn ? 'Built-in mode · No setup' : '内置模式 · 无需配置')
        : isKeyless
          ? (isEn ? 'Free · No API key required' : '免费免 Key · 开箱即用')
          : isLocal
            ? (isEn ? 'Local hosting · No key required' : '本地部署 · 免 Key')
            : (isEn ? 'Cloud API' : '云端 API');

      const { activeType: activeKbType, notice: kbNotice } = getActiveKbLockInfo(isEn);
      const kbConflict = activeSlot === 'knowledge'
        && activeKbType
        && (v.pid === 'local_docs' || v.pid === 'ragflow')
        && v.pid !== activeKbType;

      // Decide which fields appear on the minimal first screen vs collapsed Advanced settings
      const primaryKeys = new Set();
      let mainFieldsHtml = '';

      const renderPasswordField = (fieldName, labelText, placeholderText, hasExisting, envReady) => `
        <div class="v2-field">
          <label class="v2-field-label">
            <span>${escapeHtml(labelText)} ${(!isEdit && !envReady && !hasExisting) ? '<span class="v2-req-dot">*</span>' : ''}</span>
            ${envReady ? `<span class="v2-pill v2-pill-muted">${escapeHtml(t('badgeEnvReady', curLang))}</span>` : ''}
          </label>
          <div class="v2-input-wrap">
            <input class="v2-input mono" style="padding-right:40px" id="v2KeyInput" name="${escapeHtml(fieldName)}" type="${showKeyPlain ? 'text' : 'password'}" value="${escapeHtml(draftApiKey)}" placeholder="${escapeHtml(placeholderText)}" autocomplete="off" />
            <button type="button" class="v2-eye-btn" id="v2EyeBtn" title="${escapeHtml(isEn ? 'Show or hide' : '显示或隐藏')}">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>
            </button>
          </div>
          <div class="v2-field-hint">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>
            <span>${escapeHtml(t('memoryKeyNote', curLang))}</span>
          </div>
        </div>
      `;

      const renderModelInputWithChips = (fieldKey, labelText, currentVal, chips, placeholderText) => `
        <div class="v2-field">
          <label class="v2-field-label"><span>${escapeHtml(labelText)} <span class="v2-req-dot">*</span></span></label>
          <input class="v2-input mono" type="text" name="param.${escapeHtml(fieldKey)}" value="${escapeHtml(currentVal)}" placeholder="${escapeHtml(placeholderText)}" />
          ${chips && chips.length ? `
            <div class="v2-model-chips">
              ${chips.map((m) => `<button type="button" class="v2-chip ${String(currentVal) === String(m) ? 'active' : ''}" data-pick-chip="${escapeHtml(m)}" data-chip-field="${escapeHtml(fieldKey)}">${escapeHtml(m)}</button>`).join('')}
            </div>
          ` : ''}
        </div>
      `;

      const hasExistingSecret = Boolean(editingConfig?.has_secret);
      const envReady = editingConfig?.secret_source === 'env';
      const defaultKeyPlaceholder = hasExistingSecret || envReady
        ? (isEn ? 'Configured — leave empty to keep' : '已配置，留空保持不变')
        : (isEn ? `Enter ${v.nameEn || v.name} API key` : `请输入 ${v.name} API Key`);

      if (isOff) {
        mainFieldsHtml = `
          <div class="v2-keyless-note">
            <span>${escapeHtml(isEn
              ? 'No key or endpoint needed. Click "Enable Now" below to switch.'
              : '此模式无需填写任何密钥或地址，点击下方「一键启用」即可切换。')}</span>
          </div>
        `;
      } else if (v.pid === 'edge_tts') {
        primaryKeys.add('voice');
        const voiceField = schemaFields.find((f) => f.key === 'voice');
        mainFieldsHtml = `
          <div class="v2-keyless-note">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5"/></svg>
            <span>${escapeHtml(isEn ? 'No API key required — ready to use immediately.' : '无需申请 API Key，启用后即可直接体验。')}</span>
          </div>
          <div class="v2-field">
            <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Default voice' : '选择默认音色')}</span></label>
            <select class="v2-select" name="param.voice">
              ${(voiceField?.options || []).map((o) => `<option value="${escapeHtml(o.value)}" ${String(draftParams.voice || '') === String(o.value) ? 'selected' : ''}>${escapeHtml(o.label)}</option>`).join('')}
            </select>
          </div>
        `;
      } else if (v.pid === 'default' && activeSlot === 'tools') {
        primaryKeys.add('time_enabled');
        primaryKeys.add('timezone');
        const tzVal = String(draftParams.timezone || 'Asia/Shanghai');
        const tzPresets = ['Asia/Shanghai', 'UTC', 'America/New_York'];
        const tzOptions = tzPresets.includes(tzVal) ? tzPresets : [tzVal, ...tzPresets];
        mainFieldsHtml = `
          <div class="v2-keyless-note">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5"/></svg>
            <span>${escapeHtml(isEn ? 'Zero dependencies — built-in time lookup tool.' : '零外部依赖，内置时间查询能力开箱即用。')}</span>
          </div>
          <div class="v2-field">
            <label class="inline-check" style="font-weight:500">
              <input type="checkbox" name="param.time_enabled" ${draftParams.time_enabled !== false ? 'checked' : ''} />
              <span>${escapeHtml(isEn ? 'Enable current time lookup' : '启用当前时间查询工具')}</span>
            </label>
          </div>
          <div class="v2-field">
            <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Default timezone' : '选择默认时区')}</span></label>
            <select class="v2-select" name="param.timezone">
              ${tzOptions.map((tz) => `<option value="${escapeHtml(tz)}" ${tzVal === tz ? 'selected' : ''}>${escapeHtml(tz)}</option>`).join('')}
            </select>
          </div>
        `;
      } else if (isLocal) {
        // Local service: URL/Host + Model/Engine
        if (v.pid === 'funasr_server') {
          primaryKeys.add('host');
          primaryKeys.add('port');
          mainFieldsHtml = `
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Server Host' : '服务主机')} <span class="v2-req-dot">*</span></span></label>
              <input class="v2-input mono" type="text" name="param.host" value="${escapeHtml(draftParams.host || '127.0.0.1')}" placeholder="127.0.0.1" />
            </div>
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Port' : '端口')} <span class="v2-req-dot">*</span></span></label>
              <input class="v2-input mono" type="number" name="param.port" value="${escapeHtml(draftParams.port || 10096)}" placeholder="10096" />
              <div class="v2-field-hint">${escapeHtml(isEn ? 'TLS verification stays enabled by default; adjust in Advanced settings.' : '默认开启 TLS 校验，可在「高级设置」中调整协议模式与证书选项。')}</div>
            </div>
          `;
        } else if (v.pid === 'local_docs') {
          primaryKeys.add('docs_dir');
          mainFieldsHtml = `
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Document Directory' : '文档目录')} <span class="v2-req-dot">*</span></span></label>
              <input class="v2-input mono" type="text" name="param.docs_dir" value="${escapeHtml(draftParams.docs_dir || 'examples/knowledge')}" placeholder="examples/knowledge" />
              <div class="v2-field-hint">${escapeHtml(isEn ? 'Local BM25 retriever — no API key needed.' : '内置本地 BM25 检索，免部署零 Key。')}</div>
            </div>
          `;
        } else if (v.pid === 'livetalking') {
          primaryKeys.add('base_url');
          primaryKeys.add('backend');
          const backendField = schemaFields.find((f) => f.key === 'backend');
          mainFieldsHtml = `
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Worker Service URL' : 'Worker 服务地址')} <span class="v2-req-dot">*</span></span></label>
              <input class="v2-input mono" type="url" name="param.base_url" value="${escapeHtml(draftParams.base_url || 'http://127.0.0.1:8010')}" placeholder="http://127.0.0.1:8010" />
            </div>
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Render Engine' : '渲染引擎')} <span class="v2-req-dot">*</span></span></label>
              <select class="v2-select" name="param.backend">
                ${(backendField?.options || []).map((o) => {
                  const isQt = o.value === 'quicktalk' && !enableQuicktalk;
                  return `<option value="${escapeHtml(o.value)}" ${String(draftParams.backend || 'musetalk-1.5') === String(o.value) ? 'selected' : ''} ${isQt ? 'disabled' : ''}>${escapeHtml(o.label)}</option>`;
                }).join('')}
              </select>
              ${!enableQuicktalk ? `<div class="v2-field-hint">${escapeHtml(t('quicktalkGateHint', curLang))}</div>` : ''}
            </div>
          `;
        } else if (v.pid === 'kokoro_local') {
          primaryKeys.add('model_dir');
          primaryKeys.add('voice');
          mainFieldsHtml = `
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Model Directory' : '模型目录')} <span class="v2-req-dot">*</span></span></label>
              <input class="v2-input mono" type="text" name="param.model_dir" value="${escapeHtml(draftParams.model_dir || 'weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1')}" placeholder="weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1" />
              <div class="v2-field-hint">${escapeHtml(isEn ? 'Offline CPU TTS via optional sherpa-onnx (pip install -e ".[kokoro]") — zero API key.' : '纯 CPU 离线合成（需先安装可选依赖 pip install -e ".[kokoro]"），无需 API Key 与网络。')}</div>
            </div>
            ${renderModelInputWithChips('voice', isEn ? 'Default Voice' : '默认音色', draftParams.voice || 'zf_001', v.models || ['zf_001', 'zf_002', 'zf_003', 'zm_009', 'af_maple'], 'zf_001')}
          `;
        } else if (v.pid === 'sensevoice_local') {
          primaryKeys.add('url');
          primaryKeys.add('lang');
          mainFieldsHtml = `
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Service URL' : '服务地址')} <span class="v2-req-dot">*</span></span></label>
              <input class="v2-input mono" type="url" name="param.url" value="${escapeHtml(draftParams.url || 'http://127.0.0.1:50000/api/v1/asr')}" placeholder="http://127.0.0.1:50000/api/v1/asr" />
              <div class="v2-field-hint">${escapeHtml(isEn ? 'Local or LAN services need no API key.' : '本地或局域网服务无需填写 API Key。')}</div>
            </div>
            ${renderModelInputWithChips('lang', isEn ? 'Language' : '识别语言', draftParams.lang || 'auto', v.models || ['auto', 'zh', 'en'], 'auto')}
          `;
        } else {
          const urlKey = schemaFields.some((f) => f.key === 'base_url') ? 'base_url' : 'url';
          const modelKey = v.pid === 'f5_tts' || v.pid === 'qwen3_tts'
            ? 'speaker'
            : (v.pid === 'openai_tts' ? 'voice' : 'model');
          const modelLabel = modelKey === 'speaker'
            ? (isEn ? 'Speaker' : '说话人')
            : (modelKey === 'voice' ? (isEn ? 'Voice' : '音色') : (isEn ? 'Model Name' : '模型名称'));
          primaryKeys.add(urlKey);
          primaryKeys.add(modelKey);
          mainFieldsHtml = `
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Service URL' : '服务地址')} <span class="v2-req-dot">*</span></span></label>
              <input class="v2-input mono" type="url" name="param.${escapeHtml(urlKey)}" value="${escapeHtml(draftParams[urlKey] || '')}" placeholder="${escapeHtml(v.baseUrl || 'http://127.0.0.1:11434/v1')}" />
              <div class="v2-field-hint">${escapeHtml(isEn ? 'Local or LAN services need no API key.' : '本地或局域网服务无需填写 API Key。')}</div>
            </div>
            ${modelKey === 'speaker' ? `
              <div class="v2-field">
                <label class="v2-field-label"><span>${escapeHtml(modelLabel)}</span></label>
                <input class="v2-input mono" type="text" name="param.speaker" value="${escapeHtml(draftParams.speaker || '')}" placeholder="${escapeHtml(isEn ? 'Optional speaker ID' : '可选，默认说话人')}" />
              </div>
            ` : renderModelInputWithChips(modelKey, modelLabel, draftParams[modelKey] || '', v.models || [], v.model || v.voice || '')}
          `;
        }
      } else {
        // Cloud / Hybrid: Minimal 2-3 required fields
        const defaultUrl = draftParams.base_url || draftParams.ws_url || v.baseUrl || v.wsUrl || '';
        const showUrlFirst = Boolean(v.isCustom) || v.pid === 'ragflow';

        if (showUrlFirst) {
          const urlKey = schemaFields.some((f) => f.key === 'base_url') ? 'base_url' : 'ws_url';
          primaryKeys.add(urlKey);
          mainFieldsHtml += `
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Endpoint URL' : '接口地址')} <span class="v2-req-dot">*</span></span></label>
              <input class="v2-input mono" type="url" name="param.${escapeHtml(urlKey)}" value="${escapeHtml(draftParams[urlKey] || '')}" placeholder="${escapeHtml(v.pid === 'ragflow' ? 'http://127.0.0.1:9380' : 'https://your-gateway.example.com/v1')}" />
            </div>
          `;
        }

        // Adapter-specific extra IDs required on screen 1
        if (v.pid === 'doubao_stream_tts' || v.pid === 'doubao_stream_asr') {
          primaryKeys.add('appid');
          mainFieldsHtml += `
            <div class="v2-field">
              <label class="v2-field-label"><span>AppID <span class="v2-req-dot">*</span></span></label>
              <input class="v2-input mono" type="text" name="param.appid" value="${escapeHtml(draftParams.appid || '')}" placeholder="${escapeHtml(isEn ? 'Volcengine AppID' : '火山引擎 AppID')}" />
            </div>
          `;
        } else if (v.pid === 'minimax_http_tts') {
          primaryKeys.add('group_id');
          mainFieldsHtml += `
            <div class="v2-field">
              <label class="v2-field-label"><span>Group ID <span class="v2-req-dot">*</span></span></label>
              <input class="v2-input mono" type="text" name="param.group_id" value="${escapeHtml(draftParams.group_id || '')}" placeholder="${escapeHtml(isEn ? 'MiniMax Group ID' : 'MiniMax Group ID')}" />
            </div>
          `;
        }

        // Secret input (routed to schema secret field or top-level api_key)
        if (hasInlineSecrets) {
          const sf = secretFields[0];
          primaryKeys.add(sf.key);
          const lbl = isEn ? (sf.label_en || sf.label || 'API Key') : (sf.label || 'API Key');
          mainFieldsHtml += renderPasswordField(`param.${sf.key}`, lbl, defaultKeyPlaceholder, hasExistingSecret, envReady);
        } else {
          mainFieldsHtml += renderPasswordField('api_key', 'API Key', defaultKeyPlaceholder, hasExistingSecret, envReady);
        }

        // Model / Voice / Mode selector
        if (v.pid === 'dify') {
          primaryKeys.add('mode');
          const modeField = schemaFields.find((f) => f.key === 'mode');
          mainFieldsHtml += `
            <div class="v2-field">
              <label class="v2-field-label"><span>${escapeHtml(isEn ? 'Call Mode' : '调用模式')} <span class="v2-req-dot">*</span></span></label>
              <select class="v2-select" name="param.mode">
                ${(modeField?.options || []).map((o) => `<option value="${escapeHtml(o.value)}" ${String(draftParams.mode || 'chat-messages') === String(o.value) ? 'selected' : ''}>${escapeHtml(o.label)}</option>`).join('')}
              </select>
            </div>
          `;
        } else if (v.pid === 'ragflow' || v.pid === 'doubao_stream_asr') {
          // RAGFlow only needs URL + Key on first screen; Doubao ASR has resource_id preset
        } else if (v.pid === 'doubao_stream_tts') {
          primaryKeys.add('speaker');
          mainFieldsHtml += renderModelInputWithChips('speaker', isEn ? 'Voice Speaker' : '音色（Speaker）', draftParams.speaker || '', v.models || [], v.speaker || '');
        } else if (v.pid === 'minimax_http_tts') {
          primaryKeys.add('voice_id');
          mainFieldsHtml += renderModelInputWithChips('voice_id', isEn ? 'Voice ID' : '音色 ID', draftParams.voice_id || '', v.models || [], v.voice_id || '');
        } else if (v.pid === 'openai_tts' || v.pid === 'dashscope_cosyvoice_ws') {
          primaryKeys.add('voice');
          mainFieldsHtml += renderModelInputWithChips('voice', isEn ? 'Voice' : '音色', draftParams.voice || '', v.models || [], v.voice || '');
        } else {
          primaryKeys.add('model');
          mainFieldsHtml += renderModelInputWithChips('model', isEn ? 'Model Name' : '模型名称', draftParams.model || '', v.models || [], v.model || (isEn ? 'Enter model name' : '请输入模型名称'));
        }

        // Quiet default endpoint line (clickable "修改" expands Advanced settings)
        if (!showUrlFirst && defaultUrl) {
          mainFieldsHtml += `
            <div class="v2-prefill-line">
              <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(t('defaultEndpointLabel', curLang))}：<span class="mono">${escapeHtml(defaultUrl)}</span></span>
              <button type="button" class="v2-link-quiet" id="v2EditUrlBtn" style="flex-shrink:0">${escapeHtml(t('modifyEndpoint', curLang))}</button>
            </div>
          `;
        }
      }

      // Collapsed Advanced settings holds ALL remaining schema parameters (zero fields lost!)
      const remainingFields = schemaFields.filter((f) => !primaryKeys.has(f.key));
      const storedFields = Array.isArray(editingConfig?.secret_fields) ? editingConfig.secret_fields : [];
      const advHtml = isOff ? '' : `
        <details class="v2-adv-details" id="v2AdvDetails" ${advOpen ? 'open' : ''}>
          <summary>
            <span>${escapeHtml(t('wizardAdvanced', curLang))}</span>
            <span class="v2-adv-arrow" aria-hidden="true">▸</span>
          </summary>
          <div class="v2-adv-body">
            <div class="v2-adv-grid">
              <div class="v2-adv-field v2-adv-full">
                <label>${escapeHtml(isEn ? 'Display name (auto if blank)' : '显示名称（留空则自动生成）')}</label>
                <input class="v2-input" name="name" value="${escapeHtml(draftName)}" />
              </div>
              ${!isKeyless && !hasInlineSecrets ? `
                <div class="v2-adv-field v2-adv-full">
                  <label>${escapeHtml(isEn ? 'Env var name (recommended for servers)' : '环境变量名（可选，推荐服务器部署使用）')}</label>
                  <input class="v2-input mono" name="api_key_env" value="${escapeHtml(draftApiKeyEnv)}" placeholder="${escapeHtml(v.keyEnv || 'OPENAI_API_KEY')}" />
                </div>
              ` : ''}
              ${remainingFields.map((f) => renderAdvField(f, draftParams[f.key], isEn, {
                enableQuicktalk,
                isEdit,
                hasFieldSecret: hasExistingSecret && storedFields.includes(f.key),
              })).join('')}
            </div>
            <div class="v2-proto-readonly">
              <span>${escapeHtml(t('protoAdapterLabel', curLang))}</span>
              <span class="mono">${escapeHtml(v.pid)} / ${escapeHtml(schema?.protocol || v.pid)}</span>
            </div>
          </div>
        </details>
      `;

      const probeHtml = probeState
        ? `<div class="v2-probe-box ${probeState.kind === 'ok' ? 'ok' : (probeState.kind === 'err' ? 'err' : '')}">${escapeHtml(probeState.text)}</div>`
        : '';

      const isSimpleEnable = isOff || isKeyless;
      const primaryCta = isSimpleEnable ? t('wizardOneClickEnable', curLang) : t('wizardTestAndEnable', curLang);
      const saveOnlyLabel = hasProbeFailed ? t('wizardStillSaveOnly', curLang) : t('wizardSaveOnly', curLang);

      bodyEl.innerHTML = `
        <div class="v2-selected-vendor-bar">
          <div class="v2-svb-left">
            <div class="v2-vendor-badge sm" style="background:${escapeHtml(v.bg || '#F4F4F5')};color:${escapeHtml(v.fg || '#18181B')}">${escapeHtml(v.abbr || '?')}</div>
            <div>
              <div class="v2-svb-name">${escapeHtml(isEn ? (v.nameEn || v.name) : v.name)}</div>
              <div class="v2-svb-meta">${escapeHtml(modeText)}</div>
            </div>
          </div>
          <span class="v2-pill v2-pill-muted">${escapeHtml(t(slotMeta.labelKey, curLang))}</span>
        </div>

        ${kbConflict ? `
          <div class="v2-mutex-banner" style="margin-bottom:14px">
            <span class="v2-dot v2-dot-ok" aria-hidden="true"></span>
            <span>${escapeHtml(kbNotice)}</span>
          </div>
        ` : ''}

        <form id="v2WizardForm" autocomplete="off">
          ${mainFieldsHtml}
          ${advHtml}
        </form>
        ${probeHtml}
      `;

      const footer = document.createElement('div');
      footer.className = 'v2-drawer-footer';
      footer.innerHTML = `
        ${!isEdit ? `<button type="button" class="btn btn-sm btn-ghost" id="v2BackBtn">${escapeHtml(t('wizardChangeVendor', curLang))}</button>` : '<span></span>'}
        <div class="v2-footer-right">
          ${!isSimpleEnable ? `<button type="button" class="btn" id="v2SaveOnlyBtn">${escapeHtml(saveOnlyLabel)}</button>` : ''}
          <button type="button" class="btn btn-primary" id="v2PrimaryBtn">${escapeHtml(primaryCta)}</button>
        </div>
      `;
      panel.appendChild(footer);

      const snapshotInputs = () => {
        const form = bodyEl.querySelector('#v2WizardForm');
        if (!form) return;
        draftParams = collectSchemaParams(form, schemaFields, draftParams, { keepBlankSecrets: true });
        const keyEl = form.querySelector('#v2KeyInput');
        if (keyEl) draftApiKey = keyEl.value;
        const nameEl = form.querySelector('[name="name"]');
        if (nameEl) draftName = nameEl.value;
        const envEl = form.querySelector('[name="api_key_env"]');
        if (envEl) draftApiKeyEnv = envEl.value;
      };

      const buildPayload = (activateFlag) => {
        const form = bodyEl.querySelector('#v2WizardForm');
        const params = form ? collectSchemaParams(form, schemaFields, draftParams, { keepBlankSecrets: false }) : { ...draftParams };
        const nameEl = form?.querySelector('[name="name"]');
        const rawName = String(nameEl ? nameEl.value : draftName).trim();
        const autoModel = params.model || params.backend || params.voice || params.speaker || params.voice_id || '';
        const finalName = rawName || (autoModel && !isOff && !isKeyless ? `${v.name} · ${autoModel}` : (isEn ? (v.nameEn || v.name) : v.name));
        const envEl = form?.querySelector('[name="api_key_env"]');
        const apiKeyEnv = String(envEl ? envEl.value : draftApiKeyEnv).trim();
        const keyEl = form?.querySelector('#v2KeyInput');
        const keyVal = String(keyEl ? keyEl.value : draftApiKey).trim();

        const mode = isOff ? 'local' : (isKeyless ? (v.pid === 'edge_tts' ? 'cloud' : 'local') : (isLocal ? 'local' : (v.mode === 'hybrid' ? 'hybrid' : 'cloud')));
        const payload = {
          name: finalName,
          mode,
          params,
          api_key_env: apiKeyEnv,
        };
        if (!hasInlineSecrets && keyVal) {
          payload.api_key = keyVal;
        }
        if (hasInlineSecrets && keyVal) {
          payload.params[secretFields[0].key] = keyVal;
        }
        if (!isEdit) {
          payload.slot = activeSlot;
          payload.provider_id = v.pid;
          payload.is_enabled = Boolean(activateFlag || !kbConflict);
          payload.is_default = Boolean(activateFlag && !kbConflict);
        }
        return payload;
      };

      const persistConfig = async (activateFlag) => {
        const payload = buildPayload(activateFlag);
        if (isEdit) {
          await api.put(`/api/v1/admin/model-configs/${encodeURIComponent(editingConfig.id)}`, payload);
          if (activateFlag && !kbConflict) {
            await api.post(`/api/v1/admin/model-configs/${encodeURIComponent(editingConfig.id)}/default`, {});
          }
        } else {
          await api.post('/api/v1/admin/model-configs', payload);
        }
        return payload.name;
      };

      // Wire events
      bodyEl.querySelector('#v2AdvDetails')?.addEventListener('toggle', (e) => {
        advOpen = e.currentTarget.open;
      });
      bodyEl.querySelector('#v2EyeBtn')?.addEventListener('click', () => {
        snapshotInputs();
        showKeyPlain = !showKeyPlain;
        renderWizardContent(bodyEl);
      });
      bodyEl.querySelector('#v2EditUrlBtn')?.addEventListener('click', () => {
        snapshotInputs();
        advOpen = true;
        renderWizardContent(bodyEl);
        setTimeout(() => {
          const el = bodyEl.querySelector('#v2AdvBaseUrlInput');
          if (el) { el.focus(); el.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
        }, 40);
      });
      bodyEl.querySelectorAll('button[data-pick-chip]').forEach((chip) => {
        chip.onclick = () => {
          snapshotInputs();
          const fieldKey = chip.dataset.chipField;
          const val = chip.dataset.pickChip;
          draftParams[fieldKey] = val;
          if (!isEdit) {
            draftName = `${v.name} · ${val}`;
          }
          renderWizardContent(bodyEl);
        };
      });

      footer.querySelector('#v2BackBtn')?.addEventListener('click', () => {
        step = 1;
        probeState = null;
        hasProbeFailed = false;
        renderWizardContent(bodyEl);
      });

      footer.querySelector('#v2SaveOnlyBtn')?.addEventListener('click', async (e) => {
        const btn = e.currentTarget;
        btn.disabled = true;
        try {
          const savedName = await persistConfig(isEdit ? Boolean(editingConfig.is_default) : false);
          closeDrawer();
          toast(isEn ? `Saved "${savedName}"` : `已保存「${savedName}」`, 'ok');
          await reloadConfigs();
        } catch (err) {
          btn.disabled = false;
          probeState = { kind: 'err', text: `✕ ${err?.message || err}` };
          renderWizardContent(bodyEl);
        }
      });

      footer.querySelector('#v2PrimaryBtn')?.addEventListener('click', async (e) => {
        const btn = e.currentTarget;
        snapshotInputs();
        if (isSimpleEnable) {
          btn.disabled = true;
          try {
            const savedName = await persistConfig(defaultActivate);
            closeDrawer();
            toast(isEn ? `Enabled "${savedName}"` : `已启用「${savedName}」`, 'ok');
            await reloadConfigs();
          } catch (err) {
            btn.disabled = false;
            showError(err);
          }
          return;
        }

        // Test connection via /test-draft -> on success create/update & set default
        const payload = buildPayload(defaultActivate);
        btn.disabled = true;
        probeState = { kind: 'loading', text: t('testingConnection', curLang) };
        renderWizardContent(bodyEl);
        try {
          const testBody = {
            slot: activeSlot,
            provider_id: v.pid,
            params: payload.params,
            api_key_env: payload.api_key_env,
            api_key: payload.api_key || null,
            config_id: editingConfig?.id || null,
          };
          const res = await api.post('/api/v1/admin/model-configs/test-draft', testBody);
          if (!res.ok) {
            hasProbeFailed = true;
            probeState = {
              kind: 'err',
              text: `✕ ${res.message || (isEn ? 'Connection failed' : '连接失败')}`,
            };
            renderWizardContent(bodyEl);
            return;
          }
          probeState = {
            kind: 'ok',
            text: isEn
              ? `✓ Connected (${res.latency_ms ?? 0} ms) — enabling…`
              : `✓ 连接成功（${res.latency_ms ?? 0} ms），正在启用…`,
          };
          renderWizardContent(bodyEl);
          const savedName = await persistConfig(defaultActivate);
          setTimeout(async () => {
            closeDrawer();
            toast(isEn ? `✓ Enabled "${savedName}"` : `✓ 已启用「${savedName}」`, 'ok');
            await reloadConfigs();
          }, 420);
        } catch (err) {
          hasProbeFailed = true;
          probeState = { kind: 'err', text: `✕ ${err?.message || err}` };
          renderWizardContent(bodyEl);
        }
      });
    };

    openDrawer(t(slotMeta.drawerKey, curLang), '', renderWizardContent);
  };

  viewRoot.querySelector('#addModelCfgBtn')?.addEventListener('click', () => openWizard(1));

  renderSlotStrip();
  renderMainList();
}
