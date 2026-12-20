/**
 * TalkAlive Live Demo — Lightweight Pure-Frontend Web Audio VAD.
 *
 * Uses AudioContext + AnalyserNode with:
 *   - RMS energy + zero-crossing rate (ZCR) + optional 300-3400Hz voice-band ratio
 *   - Dual-threshold hysteresis (onset / offset)
 *   - Frame duration debouncing (minSpeechMs / silenceHangoverMs)
 *   - Playback-aware echo protection (elevated threshold during speaking & echoCooldownMs)
 *   - AEC degradation linkage (extra boost when track.getSettings().echoCancellation === false)
 *   - Optional external `vadEngine` plugin hook (e.g. Silero VAD WASM in the future)
 *
 * Zero external CDN weights, zero dependencies, fully unit-testable in Node.
 */

export const DEFAULT_VAD_CONFIG = Object.freeze({
  onsetThreshold: 0.045,
  offsetThreshold: 0.024,
  speakingThresholdMultiplier: 2.2,
  aecDegradedMultiplier: 1.4,
  minSpeechMs: 120,
  silenceHangoverMs: 650,
  echoCooldownMs: 350,
  zcrMin: 0.015,
  zcrMax: 0.45,
  voiceBandRatioMin: 0.22,
  fftSize: 512,
  sampleIntervalMs: 30,
});

/**
 * Compute Root Mean Square (RMS) energy and Zero-Crossing Rate (ZCR) for time-domain samples.
 */
export function computeRmsAndZcr(samples) {
  const len = samples?.length || 0;
  if (len === 0) return { rms: 0, zcr: 0 };
  let sumSq = 0;
  let crossings = 0;
  let prev = samples[0] || 0;
  sumSq += prev * prev;
  for (let i = 1; i < len; i += 1) {
    const val = samples[i] || 0;
    sumSq += val * val;
    if ((val >= 0 && prev < 0) || (val < 0 && prev >= 0)) {
      crossings += 1;
    }
    prev = val;
  }
  return {
    rms: Math.sqrt(sumSq / len),
    zcr: len > 1 ? crossings / (len - 1) : 0,
  };
}

/**
 * Compute energy ratio inside the human speech band (300Hz - 3400Hz) from FFT magnitude bins.
 */
export function computeVoiceBandRatio(freqBins, sampleRate = 16000) {
  const len = freqBins?.length || 0;
  if (len === 0 || !(sampleRate > 0)) return 1;
  const nyquist = sampleRate / 2;
  const binHz = nyquist / len;
  let total = 0;
  let voice = 0;
  for (let i = 0; i < len; i += 1) {
    const v = freqBins[i] || 0;
    total += v;
    const hz = (i + 0.5) * binHz;
    if (hz >= 300 && hz <= 3400) {
      voice += v;
    }
  }
  return total > 0 ? voice / total : 0;
}

/**
 * Create a stateful dual-threshold hysteresis VAD detector.
 * Call `processFrame(frame, nowMs)` periodically with `{ samples }` or precomputed `{ rms, zcr, bandRatio }`.
 */
export function createAudioVad(options = {}) {
  const cfg = { ...DEFAULT_VAD_CONFIG, ...(options.config || {}) };
  const isSpeaking = options.isSpeaking || (() => false);
  const getLastSpeakingEndedAt = options.getLastSpeakingEndedAt || (() => -Infinity);
  const isEchoCancellationActive = options.isEchoCancellationActive || (() => null);
  const onSpeechStart = options.onSpeechStart || (() => {});
  const onSpeechEnd = options.onSpeechEnd || (() => {});
  const onStateChange = options.onStateChange || (() => {});

  let inSpeech = false;
  let candidateStartMs = null;
  let speechStartMs = null;
  let silenceStartMs = null;

  function activeMultiplier(nowMs) {
    const speakingNow = Boolean(isSpeaking());
    const inCooldown = !speakingNow && nowMs - getLastSpeakingEndedAt() < cfg.echoCooldownMs;
    if (!speakingNow && !inCooldown) return 1;
    let mult = cfg.speakingThresholdMultiplier;
    if (isEchoCancellationActive() === false) {
      mult *= cfg.aecDegradedMultiplier;
    }
    return mult;
  }

  function processFrame(frame = {}, nowMs = Date.now()) {
    const hasSamples = frame.samples && frame.samples.length > 0;
    const computed = hasSamples ? computeRmsAndZcr(frame.samples) : null;
    const rms = Number.isFinite(frame.rms) ? frame.rms : (computed ? computed.rms : 0);
    const zcr = Number.isFinite(frame.zcr) ? frame.zcr : (computed ? computed.zcr : 0);
    const hasBand = frame.freqBins && frame.freqBins.length > 0;
    const bandRatio = Number.isFinite(frame.bandRatio)
      ? frame.bandRatio
      : (hasBand ? computeVoiceBandRatio(frame.freqBins, frame.sampleRate) : null);

    const speakingNow = Boolean(isSpeaking());
    const mult = activeMultiplier(nowMs);
    const effOnset = cfg.onsetThreshold * mult;
    const effOffset = cfg.offsetThreshold * mult;

    if (!inSpeech) {
      const zcrOk = zcr >= cfg.zcrMin && zcr <= cfg.zcrMax;
      const bandOk = bandRatio === null || bandRatio >= cfg.voiceBandRatioMin;
      const isCandidate = rms >= effOnset && zcrOk && bandOk;

      if (isCandidate) {
        if (candidateStartMs === null) {
          candidateStartMs = nowMs;
        }
        if (nowMs - candidateStartMs >= cfg.minSpeechMs) {
          inSpeech = true;
          speechStartMs = candidateStartMs;
          silenceStartMs = null;
          const info = {
            rms,
            zcr,
            bandRatio,
            duringPlayback: speakingNow,
            threshold: effOnset,
          };
          onSpeechStart(info);
          onStateChange({ speaking: true, rms, threshold: effOffset });
        }
      } else {
        candidateStartMs = null;
      }
      return { inSpeech, rms, zcr, bandRatio, threshold: effOnset };
    }

    // Inside active speech: stay active while energy >= offset threshold
    if (rms >= effOffset) {
      silenceStartMs = null;
    } else {
      if (silenceStartMs === null) {
        silenceStartMs = nowMs;
      }
      if (nowMs - silenceStartMs >= cfg.silenceHangoverMs) {
        const durationMs = speechStartMs !== null ? Math.max(0, nowMs - speechStartMs) : 0;
        inSpeech = false;
        candidateStartMs = null;
        speechStartMs = null;
        silenceStartMs = null;
        onSpeechEnd({ durationMs });
        onStateChange({ speaking: false, rms, threshold: effOnset });
      }
    }
    return { inSpeech, rms, zcr, bandRatio, threshold: effOffset };
  }

  function reset() {
    inSpeech = false;
    candidateStartMs = null;
    speechStartMs = null;
    silenceStartMs = null;
  }

  return {
    processFrame,
    reset,
    isSpeakingDetected: () => inSpeech,
    getConfig: () => ({ ...cfg }),
  };
}

/**
 * Attach Web Audio AnalyserNode VAD (or an optional external `vadEngine` plugin) to a MediaStream.
 */
export function attachMediaStreamVad(options = {}) {
  const {
    stream,
    config = {},
    vadEngine = null,
    isSpeaking = () => false,
    getLastSpeakingEndedAt = () => -Infinity,
    isEchoCancellationActive = () => null,
    onSpeechStart = () => {},
    onSpeechEnd = () => {},
    onStateChange = () => {},
    nowFn = () => Date.now(),
  } = options;

  let aecOverride = null;
  const effectiveAec = () => (aecOverride !== null ? aecOverride : isEchoCancellationActive());

  // Optional external plugin hook (e.g., future Silero VAD WASM integration)
  if (vadEngine && typeof vadEngine.start === 'function') {
    const pluginHandle = vadEngine.start(stream, {
      config,
      isSpeaking,
      getLastSpeakingEndedAt,
      isEchoCancellationActive: effectiveAec,
      onSpeechStart,
      onSpeechEnd,
      onStateChange,
    });
    return {
      vad: pluginHandle?.vad || null,
      isUsingExternalEngine: () => true,
      setEchoCancellationActive: (val) => {
        aecOverride = val;
        pluginHandle?.setEchoCancellationActive?.(val);
      },
      stop: () => {
        try {
          pluginHandle?.stop?.();
        } catch {
          // ignore plugin stop errors
        }
      },
    };
  }

  const AudioCtx =
    options.audioContextCtor !== undefined
      ? options.audioContextCtor
      : (globalThis.AudioContext || globalThis.webkitAudioContext || null);

  if (!stream || !AudioCtx) {
    return null;
  }

  const cfg = { ...DEFAULT_VAD_CONFIG, ...config };
  const vad = createAudioVad({
    config: cfg,
    isSpeaking,
    getLastSpeakingEndedAt,
    isEchoCancellationActive: effectiveAec,
    onSpeechStart,
    onSpeechEnd,
    onStateChange,
  });

  let ctx = null;
  let source = null;
  let analyser = null;
  let timer = null;
  let stopped = false;

  try {
    ctx = new AudioCtx();
    source = ctx.createMediaStreamSource(stream);
    analyser = ctx.createAnalyser();
    analyser.fftSize = cfg.fftSize;
    analyser.smoothingTimeConstant = 0.2;
    source.connect(analyser);

    const timeBuf = new Float32Array(analyser.fftSize);
    const freqBuf = new Uint8Array(analyser.frequencyBinCount);

    timer = setInterval(() => {
      if (stopped) return;
      try {
        analyser.getFloatTimeDomainData(timeBuf);
        analyser.getByteFrequencyData(freqBuf);
        vad.processFrame(
          {
            samples: timeBuf,
            freqBins: freqBuf,
            sampleRate: ctx.sampleRate || 16000,
          },
          nowFn(),
        );
      } catch {
        // ignore transient analyser read errors during teardown
      }
    }, cfg.sampleIntervalMs);
  } catch {
    if (timer) clearInterval(timer);
    try { ctx?.close?.(); } catch { /* ignore */ }
    return null;
  }

  return {
    vad,
    isUsingExternalEngine: () => false,
    setEchoCancellationActive: (val) => {
      aecOverride = val;
    },
    stop: () => {
      if (stopped) return;
      stopped = true;
      if (timer) {
        clearInterval(timer);
        timer = null;
      }
      vad.reset();
      try { source?.disconnect?.(); } catch { /* ignore */ }
      try { analyser?.disconnect?.(); } catch { /* ignore */ }
      try { ctx?.close?.(); } catch { /* ignore */ }
    },
  };
}
