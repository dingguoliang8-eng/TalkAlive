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
