import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createVoiceSession,
  detectVoiceLang,
  getVoiceErrorMessage,
  pickSpeechVoice,
} from '../docs/live-demo/voice-session.js';

class FakeSpeechRecognition {
  static instances = [];
  constructor() {
    this.lang = '';
    this.continuous = false;
    this.interimResults = false;
    this.maxAlternatives = 1;
    this.started = false;
    this.stopped = false;
    this.aborted = false;
    this.onresult = null;
    this.onerror = null;
    this.onend = null;
    FakeSpeechRecognition.instances.push(this);
  }
  start() {
    this.started = true;
  }
  stop() {
    this.stopped = true;
    this.onend?.();
  }
  abort() {
    this.aborted = true;
  }
  emitResult(text, { isFinal = true } = {}) {
    this.onresult?.({
      resultIndex: 0,
      results: [{ isFinal, 0: { transcript: text } }],
    });
  }
  emitError(errorCode) {
    this.onerror?.({ error: errorCode });
  }
}

class FakeUtterance {
  constructor(text) {
    this.text = text;
    this.lang = '';
    this.voice = null;
    this.onend = null;
    this.onerror = null;
  }
}

function makeFakeSynthesis() {
  const state = { spoken: [], cancelled: 0 };
  return {
    state,
    getVoices: () => [
      { name: 'Tingting', lang: 'zh-CN' },
      { name: 'Samantha', lang: 'en-US' },
    ],
    speak(utt) {
      state.spoken.push(utt);
    },
    cancel() {
      state.cancelled += 1;
    },
  };
}

test('detectVoiceLang and pickSpeechVoice select Chinese/English voices accurately', () => {
  assert.equal(detectVoiceLang('你好世界'), 'zh-CN');
  assert.equal(detectVoiceLang('Hello TalkAlive'), 'en-US');
  assert.equal(detectVoiceLang('12345', 'en'), 'en-US');
  const voices = [
    { name: 'Tingting', lang: 'zh-CN' },
    { name: 'Samantha', lang: 'en-US' },
  ];
  assert.equal(pickSpeechVoice(voices, 'zh-CN').name, 'Tingting');
  assert.equal(pickSpeechVoice(voices, 'en-US').name, 'Samantha');
  assert.equal(pickSpeechVoice(voices, 'en-GB').name, 'Samantha');
});

test('Record mode (half-duplex): idle -> recording -> transcribing -> speaking -> idle with self-echo guard', async () => {
  FakeSpeechRecognition.instances = [];
  const synth = makeFakeSynthesis();
  const states = [];
  const transcripts = [];
  let nowMs = 1000;

  const session = createVoiceSession({
    getLang: () => 'zh',
    getBackendUrl: () => '',
    SpeechRecognitionCtor: FakeSpeechRecognition,
    speechSynthesisApi: synth,
    SpeechSynthesisUtteranceCtor: FakeUtterance,
    nowFn: () => nowMs,
    onStateChange: (s) => states.push(s.state),
    onTranscript: (t) => transcripts.push(t),
  });

  session.setMode('record');
  assert.equal(session.getState(), 'idle');

  const ok = await session.startRecording();
  assert.equal(ok, true);
  assert.equal(session.getState(), 'recording');
  const rec = FakeSpeechRecognition.instances[0];
  assert.equal(rec.lang, 'zh-CN');
  assert.equal(rec.continuous, false);

  rec.emitResult('你好，介绍一下 TalkAlive', { isFinal: true });
  assert.equal(session.getState(), 'transcribing');
  assert.equal(transcripts.length, 1);
  assert.equal(transcripts[0].text, '你好，介绍一下 TalkAlive');

  const speakPromise = session.speakText('你好！欢迎体验 TalkAlive。');
  assert.equal(session.getState(), 'speaking');
  assert.equal(synth.state.spoken.length, 1);
  assert.equal(synth.state.spoken[0].voice.lang, 'zh-CN');

  // Self-echo during speaking in record mode must be ignored
  rec.emitResult('欢迎体验', { isFinal: true });
  assert.equal(transcripts.length, 1);

  synth.state.spoken[0].onend();
  await speakPromise;
  assert.equal(session.getState(), 'idle');
  assert.ok(states.includes('recording'));
  assert.ok(states.includes('transcribing'));
  assert.ok(states.includes('speaking'));
  session.dispose();
});

test('Call mode (full-duplex): continuous listening, barge-in interrupts TTS, mute & hangup work', async () => {
  FakeSpeechRecognition.instances = [];
  const synth = makeFakeSynthesis();
  const bargeIns = [];
  const transcripts = [];
  let nowMs = 5000;

  const session = createVoiceSession({
    getLang: () => 'en',
    getBackendUrl: () => '',
    SpeechRecognitionCtor: FakeSpeechRecognition,
    speechSynthesisApi: synth,
    SpeechSynthesisUtteranceCtor: FakeUtterance,
    nowFn: () => nowMs,
    onBargeIn: (ev) => bargeIns.push(ev),
    onTranscript: (t) => transcripts.push(t),
  });

  session.setMode('call');
  const connected = session.connectCall();
  assert.equal(connected, true);
  assert.equal(session.getState(), 'listening');
  const rec = FakeSpeechRecognition.instances[0];
  assert.equal(rec.continuous, true);
  assert.equal(rec.lang, 'en-US');

  // Start speaking reply
  void session.speakText('TalkAlive separates 9-state motion from lip sync.');
  assert.equal(session.getState(), 'speaking');

  // User starts talking mid-sentence -> MUST trigger immediate barge-in and cancel TTS
  rec.emitResult('Stop, tell me about CPU mode', { isFinal: false });
  assert.equal(bargeIns.length, 1);
  assert.ok(synth.state.cancelled >= 1);
  assert.equal(session.getState(), 'listening');

  // Mute blocks transcript delivery
  assert.equal(session.toggleMute(), true);
  rec.emitResult('should be muted', { isFinal: true });
  assert.equal(transcripts.length, 0);

  // Unmute allows transcript
  assert.equal(session.toggleMute(), false);
  rec.emitResult('How does CPU mode work?', { isFinal: true });
  assert.equal(transcripts.length, 1);

  // Hang up returns cleanly to idle and aborts recognizer
  session.disconnectCall();
  assert.equal(session.getState(), 'idle');
  assert.equal(session.snapshot().connected, false);
  assert.equal(rec.aborted, true);
  session.dispose();
});

test('Echo cooldown suppresses speaker bleed matching just-spoken text', () => {
  FakeSpeechRecognition.instances = [];
  const synth = makeFakeSynthesis();
  const transcripts = [];
  let nowMs = 10000;

  const session = createVoiceSession({
    getLang: () => 'zh',
    getBackendUrl: () => '',
    SpeechRecognitionCtor: FakeSpeechRecognition,
    speechSynthesisApi: synth,
    SpeechSynthesisUtteranceCtor: FakeUtterance,
    nowFn: () => nowMs,
    echoCooldownMs: 400,
    onTranscript: (t) => transcripts.push(t),
  });

  session.setMode('call');
  session.connectCall();
  const rec = FakeSpeechRecognition.instances[0];

  void session.speakText('欢迎体验开源数字人引擎');
  synth.state.spoken[0].onend();
  nowMs += 100; // within 400ms cooldown
  rec.emitResult('欢迎体验', { isFinal: true });
  assert.equal(transcripts.length, 0);

  nowMs += 500; // past cooldown
  rec.emitResult('现在说说部署', { isFinal: true });
  assert.equal(transcripts.length, 1);
  session.dispose();
});

test('Permission denied and unsupported browser emit localized bilingual errors', async () => {
  const errors = [];
  const unsupported = createVoiceSession({
    getLang: () => 'zh',
    getBackendUrl: () => '',
    SpeechRecognitionCtor: null,
    speechSynthesisApi: null,
    onError: (e) => errors.push(e),
  });
  unsupported.setMode('record');
  assert.equal(await unsupported.startRecording(), false);
  assert.equal(errors[0].code, 'unsupported');
  assert.match(errors[0].message, /不支持语音识别/);

  unsupported.setMode('call');
  assert.equal(unsupported.connectCall(), false);
  assert.equal(errors[1].code, 'unsupported_call');

  FakeSpeechRecognition.instances = [];
  const denied = createVoiceSession({
    getLang: () => 'en',
    getBackendUrl: () => '',
    SpeechRecognitionCtor: FakeSpeechRecognition,
    speechSynthesisApi: makeFakeSynthesis(),
    onError: (e) => errors.push(e),
  });
  denied.setMode('record');
  await denied.startRecording();
  FakeSpeechRecognition.instances[0].emitError('not-allowed');
  assert.equal(errors[2].code, 'permission_denied');
  assert.match(errors[2].message, /Microphone permission denied/);
  assert.match(getVoiceErrorMessage('backend_unavailable', 'zh'), /语音后端/);
});

test('CPU backend mode posts recording to /api/v1/asr/transcribe and handles unreachable backend', async () => {
  const transcripts = [];
  const errors = [];

  class FakeMediaRecorder {
    constructor() {
      this.state = 'inactive';
      this.ondataavailable = null;
      this.onstop = null;
    }
    start() {
      this.state = 'recording';
    }
    stop() {
      this.state = 'inactive';
      this.ondataavailable?.({ data: new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/webm' }) });
      this.onstop?.();
    }
  }

  let shouldFail = false;
  const fakeFetch = async (url) => {
    assert.equal(url, 'http://127.0.0.1:8000/api/v1/asr/transcribe');
    if (shouldFail) throw new Error('ECONNREFUSED');
    return {
      ok: true,
      json: async () => ({ ok: true, text: '你好 SenseVoice' }),
    };
  };

  const session = createVoiceSession({
    getLang: () => 'zh',
    getBackendUrl: () => 'http://127.0.0.1:8000',
    mediaDevicesApi: {
      getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }),
    },
    MediaRecorderCtor: FakeMediaRecorder,
    fetchFn: fakeFetch,
    onTranscript: (t) => transcripts.push(t),
    onError: (e) => errors.push(e),
  });

  session.setMode('record');
  assert.equal(await session.startRecording(), true);
  assert.equal(session.snapshot().transport, 'cpu_backend');
  session.stopRecording();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(transcripts.length, 1);
  assert.equal(transcripts[0].text, '你好 SenseVoice');
  assert.equal(transcripts[0].transport, 'cpu_backend');

  shouldFail = true;
  await session.startRecording();
  session.stopRecording();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(errors[0].code, 'backend_unavailable');
  session.dispose();
});

test('speakText revokes object URL and cleans activeAudioEl when audio.play() throws', async () => {
  const revoked = [];
  const origCreate = URL.createObjectURL;
  const origRevoke = URL.revokeObjectURL;
  URL.createObjectURL = () => 'blob:fake-tts-audio';
  URL.revokeObjectURL = (u) => revoked.push(u);

  let spokenText = '';
  let paused = false;
  class FailingAudio {
    constructor(src) {
      this.src = src;
      this.onended = null;
      this.onerror = null;
    }
    pause() {
      paused = true;
    }
    async play() {
      throw new Error('NotAllowedError: autoplay blocked');
    }
  }
  class FakeUtterance {
    constructor(text) {
      this.text = text;
    }
  }
  const fakeSynth = {
    getVoices: () => [{ lang: 'zh-CN', name: 'Ting-Ting' }],
    cancel: () => {},
    speak: (utt) => {
      spokenText = utt.text;
      utt.onend?.();
    },
  };

  try {
    const session = createVoiceSession({
      getLang: () => 'zh',
      getBackendUrl: () => 'http://127.0.0.1:8000',
      fetchFn: async () => ({
        ok: true,
        status: 200,
        blob: async () => new Blob([new Uint8Array([1, 2])], { type: 'audio/mpeg' }),
      }),
      AudioCtor: FailingAudio,
      speechSynthesisApi: fakeSynth,
      SpeechSynthesisUtteranceCtor: FakeUtterance,
    });
    const ok = await session.speakText('你好，欢迎体验 TalkAlive');
    assert.equal(ok, true);
    assert.equal(paused, true);
    assert.deepEqual(revoked, ['blob:fake-tts-audio']);
    assert.equal(spokenText, '你好，欢迎体验 TalkAlive');
    session.dispose();
  } finally {
    URL.createObjectURL = origCreate;
    URL.revokeObjectURL = origRevoke;
  }
});

test('Long playback echo guard suppresses mid-sentence speaker bleed while allowing real barge-in', async () => {
  const bargeIns = [];
  class MockRec {
    constructor() {
      this.onresult = null;
      this.onerror = null;
      this.onend = null;
      MockRec.last = this;
    }
    start() {}
    stop() {}
    abort() {}
  }
  const fakeSynth = {
    getVoices: () => [],
    cancel: () => {},
    speak: () => {}, // stay in speaking state
  };
  class FakeUtterance {
    constructor(text) {
      this.text = text;
    }
  }
  let clock = 1000;
  const session = createVoiceSession({
    getLang: () => 'zh',
    SpeechRecognitionCtor: MockRec,
    speechSynthesisApi: fakeSynth,
    SpeechSynthesisUtteranceCtor: FakeUtterance,
    nowFn: () => clock,
    onBargeIn: (info) => bargeIns.push(info),
  });

  session.connectCall();
  // Start a long utterance
  session.speakText('欢迎体验开源实时数字人引擎，你可以随时切换场景和动作进行对话测试');
  clock += 3000; // well into playback

  // Speaker bleed from the middle of the spoken sentence must NOT trigger barge-in
  MockRec.last.onresult({
    resultIndex: 0,
    results: [{ isFinal: false, 0: { transcript: '随时切换场景和动作' } }],
  });
  assert.equal(bargeIns.length, 0);

  // Genuine user interruption MUST trigger barge-in
  MockRec.last.onresult({
    resultIndex: 0,
    results: [{ isFinal: false, 0: { transcript: '等一下我想问部署问题' } }],
  });
  assert.equal(bargeIns.length, 1);
  assert.equal(session.getState(), 'listening');
  session.dispose();
});

test('VAD dual-threshold hysteresis, minSpeechMs, silenceHangoverMs, speaking boost, and echoCooldownMs', async () => {
  const {
    computeRmsAndZcr,
    computeVoiceBandRatio,
    createAudioVad,
    attachMediaStreamVad,
  } = await import('../docs/live-demo/vad.js');

  // Compute RMS & ZCR on a simple alternating sine-like wave
  const wave = new Float32Array(256);
  for (let i = 0; i < wave.length; i += 1) {
    wave[i] = Math.sin((2 * Math.PI * 10 * i) / wave.length) * 0.2;
  }
  const { rms, zcr } = computeRmsAndZcr(wave);
  assert.ok(rms > 0.13 && rms < 0.15, `expected rms ~0.141, got ${rms}`);
  assert.ok(zcr > 0.05 && zcr < 0.12, `expected zcr ~0.078, got ${zcr}`);

  // Voice band ratio (300-3400Hz) on synthetic spectrum
  const bins = new Uint8Array(64);
  for (let i = 2; i < 20; i += 1) bins[i] = 200;
  const bandRatio = computeVoiceBandRatio(bins, 16000);
  assert.ok(bandRatio > 0.9, `expected high voice band ratio, got ${bandRatio}`);

  const events = [];
  let isSpeaking = false;
  let lastSpeakingEndedAt = -10000;
  let aecActive = true;

  const vad = createAudioVad({
    config: {
      onsetThreshold: 0.05,
      offsetThreshold: 0.025,
      speakingThresholdMultiplier: 2.0,
      aecDegradedMultiplier: 1.5,
      minSpeechMs: 90,
      silenceHangoverMs: 200,
      echoCooldownMs: 350,
      zcrMin: 0.01,
      zcrMax: 0.5,
      voiceBandRatioMin: 0.2,
    },
    isSpeaking: () => isSpeaking,
    getLastSpeakingEndedAt: () => lastSpeakingEndedAt,
    isEchoCancellationActive: () => aecActive,
    onSpeechStart: (info) => events.push({ type: 'start', ...info }),
    onSpeechEnd: (info) => events.push({ type: 'end', ...info }),
  });

  // Below onset -> stays idle
  vad.processFrame({ rms: 0.03, zcr: 0.1, bandRatio: 0.6 }, 0);
  vad.processFrame({ rms: 0.03, zcr: 0.1, bandRatio: 0.6 }, 150);
  assert.equal(events.length, 0);

  // Brief spike shorter than minSpeechMs -> no trigger
  vad.processFrame({ rms: 0.08, zcr: 0.1, bandRatio: 0.6 }, 200);
  vad.processFrame({ rms: 0.01, zcr: 0.1, bandRatio: 0.6 }, 250);
  assert.equal(events.length, 0);

  // Sustained speech >= minSpeechMs -> triggers start
  vad.processFrame({ rms: 0.08, zcr: 0.1, bandRatio: 0.6 }, 300);
  vad.processFrame({ rms: 0.08, zcr: 0.1, bandRatio: 0.6 }, 395);
  assert.equal(events.length, 1);
  assert.equal(events[0].type, 'start');
  assert.equal(events[0].duringPlayback, false);

  // Hysteresis: level between offset (0.025) and onset (0.05) keeps speech active
  vad.processFrame({ rms: 0.035, zcr: 0.1, bandRatio: 0.6 }, 600);
  assert.equal(events.length, 1);

  // Drop below offset but < silenceHangoverMs (200ms) -> still active
  vad.processFrame({ rms: 0.01, zcr: 0.1, bandRatio: 0.6 }, 700);
  vad.processFrame({ rms: 0.01, zcr: 0.1, bandRatio: 0.6 }, 850);
  assert.equal(events.length, 1);

  // Silence >= silenceHangoverMs -> triggers end
  vad.processFrame({ rms: 0.01, zcr: 0.1, bandRatio: 0.6 }, 920);
  assert.equal(events.length, 2);
  assert.equal(events[1].type, 'end');

  // During playback (speaking=true): onset raised 2.0x -> 0.10, so 0.08 must NOT trigger
  isSpeaking = true;
  vad.processFrame({ rms: 0.08, zcr: 0.1, bandRatio: 0.6 }, 1100);
  vad.processFrame({ rms: 0.08, zcr: 0.1, bandRatio: 0.6 }, 1250);
  assert.equal(events.length, 2);

  // Degraded AEC (false): onset raised 2.0 * 1.5 = 3.0x -> 0.15, so 0.12 must NOT trigger
  aecActive = false;
  vad.processFrame({ rms: 0.12, zcr: 0.1, bandRatio: 0.6 }, 1300);
  vad.processFrame({ rms: 0.12, zcr: 0.1, bandRatio: 0.6 }, 1450);
  assert.equal(events.length, 2);

  // Loud genuine interruption (0.18 > 0.15) DOES trigger during playback
  vad.processFrame({ rms: 0.18, zcr: 0.1, bandRatio: 0.6 }, 1500);
  vad.processFrame({ rms: 0.18, zcr: 0.1, bandRatio: 0.6 }, 1620);
  assert.equal(events.length, 3);
  assert.equal(events[2].type, 'start');
  assert.equal(events[2].duringPlayback, true);
  vad.reset();

  // Echo cooldown after playback ends: threshold stays elevated within echoCooldownMs
  isSpeaking = false;
  aecActive = true;
  lastSpeakingEndedAt = 2000;
  vad.processFrame({ rms: 0.08, zcr: 0.1, bandRatio: 0.6 }, 2100);
  vad.processFrame({ rms: 0.08, zcr: 0.1, bandRatio: 0.6 }, 2250);
  assert.equal(events.length, 3);

  // After cooldown expires -> normal onset (0.05) triggers again
  vad.processFrame({ rms: 0.08, zcr: 0.1, bandRatio: 0.6 }, 2400);
  vad.processFrame({ rms: 0.08, zcr: 0.1, bandRatio: 0.6 }, 2520);
  assert.equal(events.length, 4);
  assert.equal(events[3].type, 'start');

  // External vadEngine plugin hook is honored
  let pluginStarted = false;
  let pluginStopped = false;
  const externalHandle = attachMediaStreamVad({
    stream: { getTracks: () => [] },
    vadEngine: {
      start: () => {
        pluginStarted = true;
        return { stop: () => { pluginStopped = true; } };
      },
    },
  });
  assert.equal(pluginStarted, true);
  assert.equal(externalHandle.isUsingExternalEngine(), true);
  externalHandle.stop();
  assert.equal(pluginStopped, true);
});

test('AEC constraints requested & track.getSettings() honestly reported; voiceSource distinguishes edge_tts vs browser_preview', async () => {
  let capturedConstraints = null;
  class FakeMediaRecorder {
    constructor() {
      this.state = 'inactive';
      this.ondataavailable = null;
      this.onstop = null;
    }
    start() {
      this.state = 'recording';
    }
    stop() {
      this.state = 'inactive';
      this.ondataavailable?.({ data: new Blob([new Uint8Array([1, 2])], { type: 'audio/webm' }) });
      this.onstop?.();
    }
  }
  const track = {
    stop() {},
    getSettings: () => ({ echoCancellation: false, noiseSuppression: true, autoGainControl: true }),
  };

  let backendUrl = '';
  const session = createVoiceSession({
    getLang: () => 'zh',
    getBackendUrl: () => backendUrl,
    mediaDevicesApi: {
      getUserMedia: async (constraints) => {
        capturedConstraints = constraints;
        return { getAudioTracks: () => [track], getTracks: () => [track] };
      },
    },
    MediaRecorderCtor: FakeMediaRecorder,
    fetchFn: async () => ({ ok: true, json: async () => ({ text: '测试' }) }),
  });

  // Without backend -> browser_preview (never falsely labeled edge_tts)
  assert.equal(session.snapshot().voiceSource, 'browser_preview');

  // With backend -> edge_tts
  backendUrl = 'http://127.0.0.1:8000';
  assert.equal(session.snapshot().voiceSource, 'edge_tts');

  session.setMode('record');
  await session.startRecording();
  assert.deepEqual(capturedConstraints, {
    audio: {
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    },
  });
  const aec = session.snapshot().aec;
  assert.equal(aec.measured, true);
  assert.equal(aec.echoCancellation, false);
  assert.equal(aec.noiseSuppression, true);
  assert.equal(aec.autoGainControl, true);
  assert.equal(aec.degraded, true);
  session.stopRecording();
  await new Promise((r) => setTimeout(r, 20));
  session.dispose();
});

test('Call mode without SpeechRecognition uses Web Audio VAD fallback for barge-in and backend ASR recording', async () => {
  const bargeIns = [];
  const transcripts = [];
  let vadCallbacks = null;
  let vadStopped = false;

  class FakeMediaRecorder {
    constructor() {
      this.state = 'inactive';
      this.ondataavailable = null;
      this.onstop = null;
    }
    start() {
      this.state = 'recording';
    }
    stop() {
      this.state = 'inactive';
      this.ondataavailable?.({ data: new Blob([new Uint8Array([9, 8, 7])], { type: 'audio/webm' }) });
      this.onstop?.();
    }
  }

  const synth = makeFakeSynthesis();
  const track = {
    stop() {},
    getSettings: () => ({ echoCancellation: true, noiseSuppression: true, autoGainControl: true }),
  };

  const session = createVoiceSession({
    getLang: () => 'zh',
    getBackendUrl: () => 'http://127.0.0.1:8000',
    SpeechRecognitionCtor: null,
    speechSynthesisApi: synth,
    SpeechSynthesisUtteranceCtor: FakeUtterance,
    mediaDevicesApi: {
      getUserMedia: async () => ({ getAudioTracks: () => [track], getTracks: () => [track] }),
    },
    MediaRecorderCtor: FakeMediaRecorder,
    fetchFn: async (url) => {
      if (url.endsWith('/asr/transcribe')) {
        return { ok: true, json: async () => ({ text: 'VAD 打断成功' }) };
      }
      return { ok: false, status: 503 };
    },
    attachVadFn: (opts) => {
      vadCallbacks = opts;
      return {
        stop: () => { vadStopped = true; },
        setEchoCancellationActive: () => {},
        isUsingExternalEngine: () => false,
      };
    },
    onBargeIn: (ev) => bargeIns.push(ev),
    onTranscript: (t) => transcripts.push(t),
  });

  session.setMode('call');
  const ok = await session.connectCall();
  assert.equal(ok, true);
  assert.equal(session.getState(), 'listening');
  assert.equal(session.snapshot().vadActive, true);
  assert.equal(session.snapshot().aec.echoCancellation, true);
  assert.equal(session.snapshot().aec.degraded, false);

  // Start speaking reply (backend TTS fails -> falls back to speechSynthesis)
  const sp = session.speakText('这是一段正在播报的测试语音');
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(session.getState(), 'speaking');

  // VAD detects user speech during playback -> triggers barge_in & starts recording utterance
  vadCallbacks.onSpeechStart({ rms: 0.16, duringPlayback: true });
  assert.equal(bargeIns.length, 1);
  assert.ok(synth.state.cancelled >= 1);
  assert.equal(session.getState(), 'listening');

  // VAD detects end of utterance -> stops recorder -> uploads -> emits transcript
  vadCallbacks.onSpeechEnd({ durationMs: 800 });
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(transcripts.length, 1);
  assert.equal(transcripts[0].text, 'VAD 打断成功');

  synth.state.spoken[0]?.onend?.();
  await sp;
  session.disconnectCall();
  assert.equal(vadStopped, true);
  session.dispose();
});

test('speakText lifecycle callbacks (onStart / onEnd / onError), avatar mapping, and EmotionController guard', async () => {
  const {
    mapVoiceStateToAvatarState,
    shouldGuardEmotionSwitch,
  } = await import('../docs/live-demo/voice-session.js');

  // Avatar mapping: recording/transcribing -> thinking (fallback idle if missing), speaking -> explain, listening/idle -> idle
  const fullStates = { idle: {}, thinking: {}, explain: {} };
  const noThinkStates = { idle: {}, explain: {} };
  assert.equal(mapVoiceStateToAvatarState('recording', fullStates), 'thinking');
  assert.equal(mapVoiceStateToAvatarState('transcribing', fullStates), 'thinking');
  assert.equal(mapVoiceStateToAvatarState('recording', noThinkStates), 'idle');
  assert.equal(mapVoiceStateToAvatarState('speaking', fullStates), 'explain');
  assert.equal(mapVoiceStateToAvatarState('listening', fullStates), 'idle');
  assert.equal(mapVoiceStateToAvatarState('idle', fullStates), 'idle');

  // EmotionController guard blocks switches during EITHER spoken clip OR voiceSession speaking
  assert.equal(shouldGuardEmotionSwitch({ isPlayingSpokenClip: true, voiceState: 'idle' }), true);
  assert.equal(shouldGuardEmotionSwitch({ isPlayingSpokenClip: false, voiceState: 'speaking' }), true);
  assert.equal(shouldGuardEmotionSwitch({ isPlayingSpokenClip: false, voiceState: 'listening' }), false);
  assert.equal(shouldGuardEmotionSwitch({ isPlayingSpokenClip: false, voiceState: 'speaking', isUserInterrupting: true }), false);
  assert.equal(shouldGuardEmotionSwitch({ isPlayingSpokenClip: true, voiceState: 'speaking', isManualEmotionPick: true }), false);

  // speakText fires onStart then onError when speechSynthesis errors
  const events = [];
  const synth = makeFakeSynthesis();
  const session = createVoiceSession({
    getLang: () => 'zh',
    getBackendUrl: () => '',
    speechSynthesisApi: synth,
    SpeechSynthesisUtteranceCtor: FakeUtterance,
  });

  const p = session.speakText('测试生命周期回调', {
    onStart: (meta) => events.push({ ev: 'start', source: meta.voiceSource }),
    onEnd: () => events.push({ ev: 'end' }),
    onError: (err) => events.push({ ev: 'error', reason: err?.reason }),
  });
  synth.state.spoken[0].onerror({ error: 'synthesis-failed' });
  const ok = await p;
  assert.equal(ok, false);
  assert.deepEqual(events, [
    { ev: 'start', source: 'browser_preview' },
    { ev: 'error', reason: 'synthesis-failed' },
  ]);

  // Verify static showcase page uses pre-rendered spoken clips (no browser mic/SpeechSynthesis) while preserving core voice-session guard
  const fs = await import('node:fs');
  const path = await import('node:path');
  const liveDemoSrc = fs.readFileSync(path.resolve(process.cwd(), 'docs/live-demo/live-demo.js'), 'utf8');
  assert.ok(!liveDemoSrc.includes('setTimeout(advanceToNext, Math.max(900, chunkOffset + 150))'));
  assert.ok(liveDemoSrc.includes('_isPlayingSpokenClip'));
  assert.ok(!liveDemoSrc.includes("from './voice-session.js'"));
  assert.ok(liveDemoSrc.includes('immediate: false'));
  session.dispose();
});

test('Call mode with active SpeechRecognition does not double-transcribe via VAD recorder', async () => {
  FakeSpeechRecognition.instances = [];
  let asrCalls = 0;
  let vadOpts = null;
  let recorderStarted = false;

  class FakeMediaRecorder {
    constructor() { this.state = 'inactive'; }
    start() { recorderStarted = true; this.state = 'recording'; }
    stop() { this.state = 'inactive'; this.onstop?.(); }
  }
  const track = {
    stop() {},
    getSettings: () => ({ echoCancellation: true, noiseSuppression: true, autoGainControl: true }),
  };

  const session = createVoiceSession({
    getLang: () => 'zh',
    getBackendUrl: () => 'http://127.0.0.1:8000',
    SpeechRecognitionCtor: FakeSpeechRecognition,
    mediaDevicesApi: {
      getUserMedia: async () => ({ getAudioTracks: () => [track], getTracks: () => [track] }),
    },
    MediaRecorderCtor: FakeMediaRecorder,
    fetchFn: async (url) => {
      if (url.endsWith('/asr/transcribe')) asrCalls += 1;
      return { ok: true, json: async () => ({ text: 'dup' }) };
    },
    attachVadFn: (opts) => {
      vadOpts = opts;
      return { stop() {}, setEchoCancellationActive() {}, isUsingExternalEngine: () => false };
    },
  });

  session.setMode('call');
  assert.equal(session.connectCall(), true);
  await new Promise((r) => setTimeout(r, 15));
  assert.ok(vadOpts);
  vadOpts.onSpeechStart({ rms: 0.2, duringPlayback: false });
  vadOpts.onSpeechEnd({ durationMs: 500 });
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(recorderStarted, false);
  assert.equal(asrCalls, 0);
  session.dispose();
});

test('voiceSource truthfully degrades to browser_preview on backend TTS failure and reads X-TalkAlive-TTS-Provider header', async () => {
  const origCreate = URL.createObjectURL;
  const origRevoke = URL.revokeObjectURL;
  URL.createObjectURL = () => 'blob:ok-audio';
  URL.revokeObjectURL = () => {};

  const synth = makeFakeSynthesis();
  let modeBehavior = 'fail_503';

  class FakeAudio {
    constructor(src) { this.src = src; this.onended = null; this.onerror = null; }
    pause() {}
    async play() {
      if (modeBehavior === 'play_throw') throw new Error('NotAllowedError');
    }
  }

  try {
    const session = createVoiceSession({
      getLang: () => 'zh',
      getBackendUrl: () => 'http://127.0.0.1:8000',
      AudioCtor: FakeAudio,
      speechSynthesisApi: synth,
      SpeechSynthesisUtteranceCtor: FakeUtterance,
      fetchFn: async () => {
        if (modeBehavior === 'fail_503') return { ok: false, status: 503 };
        return {
          ok: true,
          status: 200,
          headers: { get: (k) => (k.toLowerCase() === 'x-talkalive-tts-provider' ? 'f5_tts' : null) },
          blob: async () => new Blob([new Uint8Array([1, 2])], { type: 'audio/mpeg' }),
        };
      },
    });

    // 1) HTTP 503 falls back to browser preview -> badge source MUST flip to browser_preview + degraded
    const p1 = session.speakText('后端失败降级测试');
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(session.snapshot().voiceSource, 'browser_preview');
    assert.equal(session.snapshot().voiceSourceDegraded, true);
    synth.state.spoken.at(-1).onend();
    await p1;

    // 2) audio.play() throws -> falls back to browser preview + degraded
    modeBehavior = 'play_throw';
    const p2 = session.speakText('播放异常降级测试');
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(session.snapshot().voiceSource, 'browser_preview');
    assert.equal(session.snapshot().voiceSourceDegraded, true);
    synth.state.spoken.at(-1).onend();
    await p2;

    // 3) Backend succeeds with X-TalkAlive-TTS-Provider: f5_tts -> reports real provider
    modeBehavior = 'ok';
    await session.speakText('克隆声音成功测试');
    assert.equal(session.snapshot().voiceSource, 'f5_tts');
    assert.equal(session.snapshot().voiceSourceDegraded, false);
    session.dispose();
  } finally {
    URL.createObjectURL = origCreate;
    URL.revokeObjectURL = origRevoke;
  }
});

test('startBackendRecording stops leaked mic tracks if mode switched while getUserMedia is pending', async () => {
  let trackStopped = 0;
  let resolveStream;
  const pendingStream = new Promise((resolve) => { resolveStream = resolve; });

  class FakeMediaRecorder {
    constructor() { this.state = 'inactive'; }
    start() { this.state = 'recording'; }
    stop() { this.state = 'inactive'; }
  }

  const session = createVoiceSession({
    getLang: () => 'zh',
    getBackendUrl: () => 'http://127.0.0.1:8000',
    mediaDevicesApi: { getUserMedia: () => pendingStream },
    MediaRecorderCtor: FakeMediaRecorder,
  });

  session.setMode('record');
  const startPromise = session.startRecording();
  // User switches back to text before permission prompt resolves
  session.setMode('text');
  resolveStream({
    getAudioTracks: () => [{ stop: () => { trackStopped += 1; }, getSettings: () => ({}) }],
    getTracks: () => [{ stop: () => { trackStopped += 1; } }],
  });
  const ok = await startPromise;
  assert.equal(ok, false);
  assert.equal(trackStopped, 1);
  assert.equal(session.getState(), 'idle');
  session.dispose();
});
