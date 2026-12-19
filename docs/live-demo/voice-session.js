/**
 * TalkAlive Live Demo — Dual-mode Voice Dialogue Controller (Record + Continuous Call with Barge-In).
 *
 * Modes:
 *   - text   : Standard text input (default)
 *   - record : Half-duplex push/tap-to-record (idle -> recording -> transcribing -> speaking -> idle)
 *   - call   : Full-duplex continuous call with barge-in (idle -> connecting -> listening -> transcribing -> speaking -> listening)
 *
 * Transports:
 *   - Static Pages mode (default): Web Speech API (zh-CN / en-US) + Web Speech Synthesis
 *   - CPU Backend mode (optional runtimeUrl): POST /api/v1/asr/transcribe (sensevoice_local) + POST /api/v1/tts/preview (edge_tts)
 *
 * Pure ES module with dependency injection for deterministic `node --test` unit testing.
 */

export const VOICE_MODES = ['text', 'record', 'call'];

export function detectVoiceLang(text, fallbackLang = 'zh') {
  const sample = String(text || '');
  const hasCjk = /[\u4e00-\u9fff]/.test(sample);
  const hasLatin = /[a-zA-Z]/.test(sample);
  if (hasCjk) return 'zh-CN';
  if (hasLatin) return 'en-US';
  return fallbackLang === 'en' ? 'en-US' : 'zh-CN';
}

export function pickSpeechVoice(voices, bcp47) {
  if (!Array.isArray(voices) || voices.length === 0) return null;
  const target = String(bcp47 || 'zh-CN').toLowerCase();
  const prefix = target.split('-')[0];
  return (
    voices.find((v) => String(v.lang || '').toLowerCase() === target) ||
    voices.find((v) => String(v.lang || '').toLowerCase().startsWith(prefix)) ||
    null
  );
}

export function getVoiceErrorMessage(code, lang = 'zh') {
  const en = {
    permission_denied: 'Microphone permission denied. Allow mic access in browser settings or switch back to Text.',
    unsupported: 'This browser does not support Web Speech recognition (recommend Chrome / Edge). You can still use Text or connect a self-hosted SenseVoice backend.',
    unsupported_call: 'Continuous Call mode requires Web Speech continuous recognition. Please switch to Record or Text mode.',
    no_speech: 'No speech detected. Try speaking closer to the mic or switch to Text.',
    backend_unavailable: 'Voice backend unreachable. Check the runtime URL in Settings, or switch back to browser Web Speech / Text.',
    network: 'Speech recognition network error. Retry or switch to Text mode.',
  };
  const zh = {
    permission_denied: '麦克风权限被拒绝，请在浏览器设置中开启权限，或切回「文字」输入。',
    unsupported: '当前浏览器不支持语音识别（推荐 Chrome / Edge），可切回「文字」输入，或在设置中连接自建 SenseVoice 后端。',
    unsupported_call: '当前浏览器不支持持续通话所需的连续语音识别，建议切换为「录音」或「文字」模式。',
    no_speech: '未检测到有效语音，请靠近麦克风重试或切回「文字」输入。',
    backend_unavailable: '语音后端暂不可达，请检查设置中的后端地址，或切回浏览器原生语音 / 文字模式。',
    network: '语音识别网络异常，请重试或切回「文字」输入。',
  };
  const dict = lang === 'en' ? en : zh;
  return dict[code] || dict.network;
}

export function createVoiceSession(options = {}) {
  const getLang = options.getLang || (() => 'zh');
  const getBackendUrl = options.getBackendUrl || (() => '');
  const onStateChange = options.onStateChange || (() => {});
  const onTranscript = options.onTranscript || (() => {});
  const onInterim = options.onInterim || (() => {});
  const onBargeIn = options.onBargeIn || (() => {});
  const onError = options.onError || (() => {});
  const onTimerTick = options.onTimerTick || (() => {});

  const getSpeechRecCtor = () =>
    options.SpeechRecognitionCtor !== undefined
      ? options.SpeechRecognitionCtor
      : (globalThis.SpeechRecognition || globalThis.webkitSpeechRecognition || null);

  const getSynthesis = () =>
    options.speechSynthesisApi !== undefined
      ? options.speechSynthesisApi
      : (globalThis.speechSynthesis || null);

  const fetchFn = options.fetchFn || globalThis.fetch;
  const getMediaDevices = () =>
    options.mediaDevicesApi !== undefined
      ? options.mediaDevicesApi
      : (globalThis.navigator?.mediaDevices || null);
  const getMediaRecorderCtor = () =>
    options.MediaRecorderCtor !== undefined
      ? options.MediaRecorderCtor
      : (globalThis.MediaRecorder || null);
  const getAudioCtor = () =>
    options.AudioCtor !== undefined
      ? options.AudioCtor
      : (globalThis.Audio || null);
  const nowFn = options.nowFn || (() => Date.now());
  const echoCooldownMs = Number.isFinite(options.echoCooldownMs) ? options.echoCooldownMs : 350;

  let mode = 'text'; // 'text' | 'record' | 'call'
  let state = 'idle'; // idle | connecting | recording | listening | transcribing | speaking
  let muted = false;
  let connected = false;
  let transport = 'web_speech'; // 'web_speech' | 'cpu_backend'
  let lastError = null;
  let recordStartedAt = 0;
  let timerHandle = null;
  let activeRecognition = null;
  let activeMediaRecorder = null;
  let activeMediaStream = null;
  let recordedChunks = [];
  let ttsAbortController = null;
  let activeAudioEl = null;
  let activeAudioUrl = null;
  let speakingStartedAt = 0;
  let speakingEndedAt = 0;
  let pendingInterim = '';
  let lastSpokenNorm = '';

  function snapshot() {
    const backendUrl = String(getBackendUrl() || '').trim().replace(/\/+$/, '');
    const activeTransport = backendUrl ? 'cpu_backend' : 'web_speech';
    return {
      mode,
      state,
      muted,
      connected,
      transport: activeTransport,
      elapsedSec: recordStartedAt ? Math.max(0, Math.floor((nowFn() - recordStartedAt) / 1000)) : 0,
      lastError,
      supportsWebSpeech: Boolean(getSpeechRecCtor()),
      supportsSynthesis: Boolean(getSynthesis()),
      supportsMediaRecorder: Boolean(getMediaDevices()?.getUserMedia && getMediaRecorderCtor()),
    };
  }

  function emit() {
    onStateChange(snapshot());
  }

  function setState(nextState) {
    state = nextState;
    emit();
  }

  function reportError(code) {
    const message = getVoiceErrorMessage(code, getLang());
    lastError = { code, message };
    onError({ code, message });
    emit();
  }

  function startTimer() {
    stopTimer();
    recordStartedAt = nowFn();
    onTimerTick(0);
    timerHandle = setInterval(() => {
      const sec = Math.max(0, Math.floor((nowFn() - recordStartedAt) / 1000));
      onTimerTick(sec);
      emit();
    }, 1000);
  }

  function stopTimer() {
    if (timerHandle) {
      clearInterval(timerHandle);
      timerHandle = null;
    }
    recordStartedAt = 0;
  }

  function stopRecognition() {
    const rec = activeRecognition;
    activeRecognition = null;
    if (!rec) return;
    try {
      rec.onresult = null;
      rec.onerror = null;
      rec.onend = null;
      rec.abort ? rec.abort() : rec.stop?.();
    } catch {
      // ignore abort errors
    }
  }

  function cleanupMediaStream() {
    if (activeMediaStream && typeof activeMediaStream.getTracks === 'function') {
      for (const track of activeMediaStream.getTracks()) {
        try {
          track.stop();
        } catch {
          // ignore
        }
      }
    }
    activeMediaStream = null;
    activeMediaRecorder = null;
    recordedChunks = [];
  }

  function releaseActiveAudio() {
    if (activeAudioEl) {
      try {
        activeAudioEl.pause?.();
        activeAudioEl.currentTime = 0;
        activeAudioEl.onended = null;
        activeAudioEl.onerror = null;
      } catch {
        // ignore
      }
      activeAudioEl = null;
    }
    if (activeAudioUrl) {
      try {
        URL.revokeObjectURL?.(activeAudioUrl);
      } catch {
        // ignore
      }
      activeAudioUrl = null;
    }
  }

  function stopSpeaking({ silent = false } = {}) {
    if (ttsAbortController) {
      ttsAbortController.abort();
      ttsAbortController = null;
    }
    releaseActiveAudio();
    const synth = getSynthesis();
    if (synth && typeof synth.cancel === 'function') {
      try {
        synth.cancel();
      } catch {
        // ignore
      }
    }
    speakingEndedAt = nowFn();
    if (!silent && state === 'speaking') {
      if (mode === 'call' && connected) {
        setState('listening');
      } else {
        setState('idle');
      }
    }
  }

  function normalizeEchoText(text) {
    return String(text || '')
      .toLowerCase()
      .replace(/[^\u4e00-\u9fffa-z0-9]/g, '');
  }

  function hasEchoOverlap(candidate, spoken) {
    if (!candidate || !spoken) return false;
    if (spoken.includes(candidate)) return true;
    const prefixLen = Math.min(8, spoken.length);
    if (candidate.length >= prefixLen && candidate.includes(spoken.slice(0, prefixLen))) return true;
    // Check 4-char window overlap to catch mid-sentence bleed during long utterances
    if (candidate.length >= 4 && spoken.length >= 4) {
      let matches = 0;
      const step = Math.max(1, Math.floor((candidate.length - 4) / 6));
      for (let i = 0; i <= candidate.length - 4; i += step) {
        if (spoken.includes(candidate.slice(i, i + 4))) {
          matches += 1;
          if (matches >= 2 || candidate.length <= 6) return true;
        }
      }
    }
    return false;
  }

  function isLikelyEcho(text) {
    const norm = normalizeEchoText(text);
    if (!norm) return true;
    // In record mode, completely block self-echo while speaking or transcribing
    if (mode === 'record' && (state === 'speaking' || state === 'transcribing')) {
      return true;
    }
    if (lastSpokenNorm) {
      // During active playback in call mode, guard against speaker bleed matching the spoken reply
      if (state === 'speaking' && hasEchoOverlap(norm, lastSpokenNorm)) {
        return true;
      }
      // Guard very early playback onset against brief speaker feedback burst
      if (state === 'speaking' && speakingStartedAt > 0 && nowFn() - speakingStartedAt < 250 && norm.length <= 2) {
        return true;
      }
      // Right after TTS stops, suppress residual speaker bleed matching what the avatar just said
      if (nowFn() - speakingEndedAt < echoCooldownMs && hasEchoOverlap(norm, lastSpokenNorm)) {
        return true;
      }
    }
    return false;
  }

  function triggerBargeIn(triggerText = '') {
    if (state !== 'speaking') return false;
    stopSpeaking({ silent: true });
    onBargeIn({ mode, text: triggerText });
    if (mode === 'call' && connected) {
      setState('listening');
    } else {
      setState('idle');
    }
    return true;
  }

  function mapSpeechError(err) {
    const code = String(err?.error || err?.name || '').toLowerCase();
    if (code === 'not-allowed' || code === 'service-not-allowed' || code === 'permissiondeniederror') {
      return 'permission_denied';
    }
    if (code === 'no-speech') return 'no_speech';
    return 'network';
  }

  function handleFinalTranscript(text) {
    const clean = String(text || '').trim();
    pendingInterim = '';
    if (!clean) {
      if (mode === 'record') setState('idle');
      return;
    }
    if (mode === 'record') {
      if (state === 'speaking' || state === 'transcribing') {
        return;
      }
      stopTimer();
      setState('transcribing');
      onTranscript({ text: clean, mode: 'record', transport });
      return;
    }
    if (mode === 'call' && connected) {
      if (muted) return;
      if (state === 'speaking') {
        if (isLikelyEcho(clean)) return;
        triggerBargeIn(clean);
      } else if (isLikelyEcho(clean)) {
        return;
      }
      setState('transcribing');
      onTranscript({ text: clean, mode: 'call', transport });
    }
  }

  function startWebSpeechRecognition({ continuous = false } = {}) {
    const RecCtor = getSpeechRecCtor();
    if (!RecCtor) {
      reportError(continuous ? 'unsupported_call' : 'unsupported');
      return false;
    }
    stopRecognition();
    transport = 'web_speech';
    const rec = new RecCtor();
    rec.lang = getLang() === 'en' ? 'en-US' : 'zh-CN';
    rec.continuous = continuous;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    pendingInterim = '';

    rec.onresult = (event) => {
      if (muted && mode === 'call') return;
      let interim = '';
      let finalText = '';
      const startIdx = Number.isFinite(event?.resultIndex) ? event.resultIndex : 0;
      const results = event?.results || [];
      for (let i = startIdx; i < results.length; i += 1) {
        const res = results[i];
        const piece = res?.[0]?.transcript || '';
        if (res?.isFinal) finalText += piece;
        else interim += piece;
      }

      if (interim) {
        // In call mode, interim speech from user while bot speaks triggers immediate barge-in
        if (mode === 'call' && connected && state === 'speaking' && !isLikelyEcho(interim)) {
          triggerBargeIn(interim);
        }
        if (!(mode === 'record' && (state === 'speaking' || state === 'transcribing'))) {
          pendingInterim = interim;
          onInterim(interim);
        }
      }

      if (finalText.trim()) {
        handleFinalTranscript(finalText);
      }
    };

    rec.onerror = (event) => {
      const code = mapSpeechError(event);
      stopTimer();
      if (code === 'no_speech' && mode === 'call' && connected) {
        // Silent pause during continuous call is normal — keep listening
        return;
      }
      if (mode === 'record') {
        stopRecognition();
        setState('idle');
      } else if (code === 'permission_denied') {
        disconnectCall();
      }
      reportError(code);
    };

    rec.onend = () => {
      if (activeRecognition !== rec) return;
      if (mode === 'call' && connected && !muted) {
        // Auto-restart continuous listener after browser silence timeout
        try {
          rec.start();
        } catch {
          // ignore restart race
        }
        return;
      }
      activeRecognition = null;
      stopTimer();
      if (state === 'recording') {
        if (pendingInterim.trim()) {
          handleFinalTranscript(pendingInterim);
        } else {
          setState('idle');
        }
      }
    };

    activeRecognition = rec;
    try {
      rec.start();
      if (mode === 'record') {
        startTimer();
        setState('recording');
      } else {
        setState('listening');
      }
      return true;
    } catch (err) {
      activeRecognition = null;
      stopTimer();
      reportError(mapSpeechError(err));
      setState('idle');
      return false;
    }
  }

  async function startBackendRecording() {
    const backendUrl = String(getBackendUrl() || '').trim().replace(/\/+$/, '');
    const mediaDevices = getMediaDevices();
    const RecorderCtor = getMediaRecorderCtor();
    if (!mediaDevices?.getUserMedia || !RecorderCtor) {
      return startWebSpeechRecognition({ continuous: false });
    }
    transport = 'cpu_backend';
    try {
      const stream = await mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      activeMediaStream = stream;
      recordedChunks = [];
      const recorder = new RecorderCtor(stream);
      activeMediaRecorder = recorder;
      recorder.ondataavailable = (e) => {
        if (e?.data && e.data.size > 0) recordedChunks.push(e.data);
      };
      recorder.onstop = async () => {
        stopTimer();
        const chunks = recordedChunks.slice();
        cleanupMediaStream();
        if (chunks.length === 0) {
          setState('idle');
          reportError('no_speech');
          return;
        }
        setState('transcribing');
        try {
          const blob = typeof Blob === 'function' ? new Blob(chunks, { type: chunks[0].type || 'audio/webm' }) : chunks[0];
          const form = new FormData();
          form.append('file', blob, 'recording.webm');
          const resp = await fetchFn(`${backendUrl}/api/v1/asr/transcribe`, {
            method: 'POST',
            body: form,
          });
          if (!resp.ok) {
            throw new Error(`HTTP ${resp.status}`);
          }
          const data = await resp.json();
          const text = String(data?.text || '').trim();
          if (!text) {
            setState('idle');
            reportError('no_speech');
            return;
          }
          onTranscript({ text, mode: 'record', transport: 'cpu_backend' });
        } catch {
          setState('idle');
          reportError('backend_unavailable');
        }
      };
      recorder.start();
      startTimer();
      setState('recording');
      return true;
    } catch (err) {
      cleanupMediaStream();
      stopTimer();
      const errName = String(err?.name || '').toLowerCase();
      reportError(errName.includes('notallowed') || errName.includes('permission') ? 'permission_denied' : 'unsupported');
      setState('idle');
      return false;
    }
  }

  function setMode(nextMode) {
    const normalized = VOICE_MODES.includes(nextMode) ? nextMode : 'text';
    if (normalized === mode) {
      emit();
      return;
    }
    // Tear down active recording/call when switching modes
    stopTimer();
    stopRecognition();
    if (activeMediaRecorder && activeMediaRecorder.state !== 'inactive') {
      try {
        activeMediaRecorder.stop();
      } catch {
        // ignore
      }
    }
    cleanupMediaStream();
    stopSpeaking({ silent: true });
    connected = false;
    muted = false;
    lastError = null;
    mode = normalized;
    setState('idle');
  }

  async function startRecording() {
    if (mode !== 'record') setMode('record');
    if (state === 'recording') return false;
    // Prevent self-echo: stop any TTS playback before recording
    if (state === 'speaking') stopSpeaking({ silent: true });
    lastError = null;
    const backendUrl = String(getBackendUrl() || '').trim().replace(/\/+$/, '');
    if (backendUrl) {
      return await startBackendRecording();
    }
    return startWebSpeechRecognition({ continuous: false });
  }

  function stopRecording() {
    if (state !== 'recording') return;
    stopTimer();
    if (activeMediaRecorder && activeMediaRecorder.state !== 'inactive') {
      try {
        activeMediaRecorder.stop();
      } catch {
        cleanupMediaStream();
        setState('idle');
      }
      return;
    }
    if (activeRecognition) {
      try {
        activeRecognition.stop();
      } catch {
        stopRecognition();
        setState('idle');
      }
      return;
    }
    setState('idle');
  }

  function connectCall() {
    if (mode !== 'call') setMode('call');
    if (connected) return true;
    lastError = null;
    connected = true;
    muted = false;
    setState('connecting');
    const ok = startWebSpeechRecognition({ continuous: true });
    if (!ok) {
      connected = false;
      setState('idle');
      return false;
    }
    return true;
  }

  function disconnectCall() {
    connected = false;
    muted = false;
    stopTimer();
    stopRecognition();
    cleanupMediaStream();
    stopSpeaking({ silent: true });
    setState('idle');
  }

  function toggleMute() {
    if (!connected) return false;
    muted = !muted;
    emit();
    return muted;
  }

  async function speakText(text, { onEnd, onStart } = {}) {
    const clean = String(text || '').trim();
    if (!clean) {
      onEnd?.();
      return false;
    }
    stopSpeaking({ silent: true });
    lastSpokenNorm = normalizeEchoText(clean);
    speakingStartedAt = nowFn();
    const bcp47 = detectVoiceLang(clean, getLang());
    const backendUrl = String(getBackendUrl() || '').trim().replace(/\/+$/, '');
    setState('speaking');
    onStart?.({ bcp47, transport: backendUrl ? 'cpu_backend' : 'web_speech' });

    // Try CPU backend Edge-TTS first when configured
    if (backendUrl && fetchFn) {
      const ctrl = new AbortController();
      ttsAbortController = ctrl;
      let createdUrl = null;
      let createdAudio = null;
      try {
        const resp = await fetchFn(`${backendUrl}/api/v1/tts/preview`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: clean }),
          signal: ctrl.signal,
        });
        if (resp.ok && resp.status === 200) {
          const blob = await resp.blob();
          if (ctrl.signal.aborted) return false;
          const AudioCtor = getAudioCtor();
          if (AudioCtor && typeof URL?.createObjectURL === 'function') {
            createdUrl = URL.createObjectURL(blob);
            createdAudio = new AudioCtor(createdUrl);
            activeAudioEl = createdAudio;
            activeAudioUrl = createdUrl;
            const cleanup = () => {
              if (activeAudioEl === createdAudio) {
                releaseActiveAudio();
              } else if (createdUrl) {
                try { URL.revokeObjectURL?.(createdUrl); } catch { /* ignore */ }
              }
              createdUrl = null;
              createdAudio = null;
              speakingEndedAt = nowFn();
              if (ttsAbortController === ctrl) ttsAbortController = null;
              setState(mode === 'call' && connected ? 'listening' : 'idle');
              onEnd?.();
            };
            createdAudio.onended = cleanup;
            createdAudio.onerror = cleanup;
            await createdAudio.play();
            return true;
          }
        }
      } catch (err) {
        if (activeAudioEl === createdAudio || activeAudioUrl === createdUrl) {
          releaseActiveAudio();
        } else if (createdUrl) {
          try { URL.revokeObjectURL?.(createdUrl); } catch { /* ignore */ }
        }
        if (err?.name === 'AbortError') return false;
        // Fall through to browser SpeechSynthesis gracefully
      } finally {
        if (ttsAbortController === ctrl) ttsAbortController = null;
      }
    }

    // Fallback / default: Browser Web Speech Synthesis
    const synth = getSynthesis();
    const UttCtor = options.SpeechSynthesisUtteranceCtor || globalThis.SpeechSynthesisUtterance;
    if (!synth || typeof synth.speak !== 'function' || !UttCtor) {
      speakingEndedAt = nowFn();
      setState(mode === 'call' && connected ? 'listening' : 'idle');
      onEnd?.();
      return false;
    }

    return await new Promise((resolve) => {
      const utt = new UttCtor(clean);
      utt.lang = bcp47;
      const voices = typeof synth.getVoices === 'function' ? synth.getVoices() : [];
      const chosen = pickSpeechVoice(voices, bcp47);
      if (chosen) utt.voice = chosen;
      let finished = false;
      const finish = (ok) => {
        if (finished) return;
        finished = true;
        speakingEndedAt = nowFn();
        if (state === 'speaking') {
          setState(mode === 'call' && connected ? 'listening' : 'idle');
        }
        onEnd?.();
        resolve(ok);
      };
      utt.onend = () => finish(true);
      utt.onerror = () => finish(false);
      try {
        synth.speak(utt);
      } catch {
        finish(false);
      }
    });
  }

  function finishTurn() {
    if (state === 'transcribing') {
      setState(mode === 'call' && connected ? 'listening' : 'idle');
    }
  }

  function dispose() {
    stopTimer();
    stopRecognition();
    cleanupMediaStream();
    stopSpeaking({ silent: true });
    connected = false;
    state = 'idle';
  }

  return {
    getMode: () => mode,
    getState: () => state,
    snapshot,
    setMode,
    startRecording,
    stopRecording,
    connectCall,
    disconnectCall,
    toggleMute,
    speakText,
    stopSpeaking,
    triggerBargeIn,
    finishTurn,
    dispose,
  };
}
