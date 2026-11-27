/**
 * TalkAlive browser-side [emo:*] sanitizer and 5-core-emotion + multi-variant rotation state machine.
 *
 * Enforces:
 * - Streaming tag & Unicode Emoji stripping (128-char malformed-tag buffer cap)
 * - Immediate frame-0 start from resting poses (neutral / nod / thinking)
 * - Multi-variant weighted rotation for explain (explain_base / explain_left / explain_right / explain + nod)
 * - N-1 frame-anchor transition scheduling with hold & cooldown guards
 * - Consecutive heavy-action prevention (forbid_consecutive_heavy)
 * - Remaining speech tail-window guard (fallback to neutral/idle if clip exceeds remaining speech)
 * - Optional thinking timeout guard (default thinking_trigger_ms=0 disables auto-timeout)
 * - Instant barge-in return to neutral/idle (immediate: true)
 */

const EMOTION_TAG_RE = /[\[(]emo:[^\[()\]\r\n]*(?:[\])]|(?=[\[(\r\n]))/gi;
const PENDING_TAG_RE = /[\[(](?:e(?:m(?:o(?::[^\[()\]\r\n]*)?)?)?)?(?![\s\S])/i;
const PENDING_EMOJI_RE = /(?:[0-9#*]️?|[\uD800-\uDBFF])(?![\s\S])/;
const EMOJI_RE = /[0-9#*]️?⃣|(?:(?![0-9#*])\p{Emoji})|[\p{Extended_Pictographic}‍︎️⃣\u{E0020}-\u{E007F}]/gu;

const MAX_PENDING_CHARS = 128;
const DEFAULT_CHARS_PER_SEC = 4;

export class EmotionTextFilter {
  pending = '';
  dropping = '';

  feed(chunk, { final = false } = {}) {
    let text = this.pending + String(chunk ?? '');
    this.pending = '';

    if (this.dropping) {
      const end = text.search(this.dropping === ']' ? /[\]\r\n]/ : /[)\r\n]/);
      if (end < 0) return '';
      text = text.slice(end + Number(text[end] === this.dropping));
      this.dropping = '';
    }

    const suffix = text.match(PENDING_TAG_RE) || text.match(PENDING_EMOJI_RE);
    if (suffix && (!final || /^[\[(]emo/i.test(suffix[0]))) {
      text = text.slice(0, suffix.index);
      if (!final) {
        if (suffix[0].length <= MAX_PENDING_CHARS) {
          this.pending = suffix[0];
        } else {
          this.dropping = suffix[0][0] === '[' ? ']' : ')';
        }
      }
    }

    return text.replace(EMOTION_TAG_RE, '').replace(EMOJI_RE, '');
  }
}

function effectiveTextChars(text) {
  return [...new EmotionTextFilter().feed(text, { final: true }).trim()].length;
}

function isHeavyVariant(variant) {
  return Boolean(variant?.is_heavy);
}

function remainingSpeechMs(playback, played, received) {
  if (!playback) return Infinity;
  const { sampleRate, totalSamples, generationCompleted, speechSegments = [], answer = '' } = playback;
  if (!(sampleRate > 0)) return Infinity;
  if (totalSamples !== null && totalSamples !== undefined) {
    return (Math.max(0, totalSamples - played) * 1000) / sampleRate;
  }
  if (!generationCompleted || !speechSegments.length) return Infinity;

  const latest = speechSegments.at(-1);
  const last = latest.endSample === null ? speechSegments.at(-2) : latest;
  const prefixEnd = last?.displayEnd ?? 0;
  const prefixSamples = last?.endSample ?? 0;
  const prefixChars = [...answer.slice(0, prefixEnd).trim()].length;
  const remainingChars = [...answer.slice(prefixEnd).trim()].length;
  const rate =
    prefixChars >= 8 && prefixSamples > 0
      ? Math.min(DEFAULT_CHARS_PER_SEC, (prefixChars * sampleRate) / prefixSamples)
      : DEFAULT_CHARS_PER_SEC;
  const estimatedTotal = prefixSamples + (remainingChars * sampleRate) / rate;
  return ((Math.max(estimatedTotal, received, played) - played) * 1000) / sampleRate;
}

export class EmotionController {
  constructor(
    profile,
    {
      setAvatar,
      onStateChange = () => {},
      now = () => performance.now(),
      schedule = (fn, ms) => globalThis.setTimeout(fn, ms),
      unschedule = (id) => globalThis.clearTimeout(id),
      warn = (err) => console.warn('[TalkAlive] avatar switch failed', err),
      random = Math.random,
    } = {},
  ) {
    this.profile = profile;
    this.setAvatar = setAvatar;
    this.onStateChange = onStateChange;
    this.now = now;
    this.schedule = schedule;
    this.unschedule = unschedule;
    this.warn = warn;
    this.random = random;

    this.policy = profile.policy;
    this.idle = profile.fallback.default_idle_emo;
    this.speaking = profile.fallback.default_speaking_emo;
    this.restingPoses = new Set(profile.resting_poses ?? ['neutral', 'nod', 'thinking']);

    this.current = profile.emotions[this.idle].variants[0];
    this.currentEmo = this.idle;
    this.currentImmediate = true;
    this.startedAt = now();
    this.timers = new Map();
    this.lastStart = new Map();
    this.lastVariantStart = new Map();
    this.previousReply = null;
    this.rotation = null;
    this.turn = null;
    this.goal = null;
    this.flight = null;
    this.uncertain = false;
    this.disposed = false;
    this.seqCounter = 0;
  }

  snapshot() {
    return {
      currentEmo: this.currentEmo,
      currentAvatarId: this.current?.avatar_id ?? this.profile.idle_avatar_id,
      queuedEmo: this.goal?.emo ?? null,
      queuedAvatarId: this.goal?.variant?.avatar_id ?? null,
      lastHeavy: isHeavyVariant(this.previousReply),
      immediate: this.currentImmediate,
    };
  }

  _notify() {
    this.onStateChange(this.snapshot());
  }

  clear(name) {
    if (this.timers.has(name)) this.unschedule(this.timers.get(name));
    this.timers.delete(name);
  }

  later(name, ms, fn) {
    this.clear(name);
    this.timers.set(
      name,
      this.schedule(() => {
        this.timers.delete(name);
        if (!this.disposed) fn();
      }, Math.max(0, ms)),
    );
  }

  begin(turnId) {
    if (this.disposed || this.turn?.id === turnId) return;
    this.clear('thinking');
    this.clear('return');
    this.clear('switch');
    this.goal = null;
    this.turn = {
      id: turnId,
      seq: 0,
      samples: 0,
      received: 0,
      cue: null,
      cues: [],
      lastStartSample: -1,
      ended: false,
      text: '',
      textChars: null,
      segmentChars: undefined,
      refreshMotion: false,
      tailIdle: false,
      thinkingArmed: false,
      playback: null,
    };
    this.watch();
  }

  thinking(turnId) {
    const turn = this.turn;
    if (
      turn?.id !== turnId ||
      turn.ended ||
      turn.thinkingArmed ||
      turn.samples > 0 ||
      turn.cue ||
      !Object.hasOwn(this.profile.emotions, 'thinking')
    ) {
      return;
    }
    const delay = this.policy.thinking_trigger_ms ?? 0;
    if (!(delay > 0)) return;
    turn.thinkingArmed = true;
    this.later('thinking', delay, () => this.target('thinking'));
  }

  emotion({ turn_id, seq, emo, text_chars, text, start_sample }) {
    const turn = this.turn;
    if (
      !turn ||
      turn.id !== turn_id ||
      turn.ended ||
      !Number.isSafeInteger(seq) ||
      seq <= turn.seq ||
      !Object.hasOwn(this.profile.emotions, emo)
    ) {
      return;
    }
    const aligned = start_sample !== undefined;
    if (aligned && (!Number.isSafeInteger(start_sample) || start_sample <= turn.lastStartSample)) {
      return;
    }
    turn.seq = seq;
    const chars =
      Number.isSafeInteger(text_chars) && text_chars >= 0
        ? text_chars
        : typeof text === 'string'
          ? effectiveTextChars(text)
          : null;

    if (aligned) {
      turn.lastStartSample = start_sample;
      turn.cues.push({ emo, chars, start: start_sample });
      if (turn.samples > start_sample) this.applyCue(turn, false);
    } else if (!turn.tailIdle) {
      this.clear('thinking');
      turn.cue = emo;
      if (chars !== null) turn.textChars = chars;
      turn.refreshMotion = false;
      if (turn.samples > 0) this.target(emo, { reply: true, refresh: true });
    }
  }

  applyCue(turn, first) {
    let active;
    while (turn.cues.length && turn.cues[0].start < turn.samples) {
      active = turn.cues.shift();
    }
    if (!active) return false;
    const changed = turn.cue !== active.emo;
    turn.cue = active.emo;
    turn.segmentChars = active.chars;
    turn.refreshMotion = false;
    if (turn.tailIdle) return true;
    if (first || changed || (this.currentEmo === this.idle && !this.goal && !this.flight)) {
      this.target(active.emo, { reply: true, refresh: true, onset: first, segment: true });
    }
    return true;
  }

  updateText(turnId, text) {
    const turn = this.turn;
    if (turn?.id !== turnId || turn.ended || typeof text !== 'string' || turn.text === text) return;
    const prev = turn.textChars ?? 0;
    turn.text = text;
    turn.textChars = effectiveTextChars(text);
    if (turn.segmentChars !== undefined) return;
    const action = this.profile.emotions[turn.cue || this.speaking];
    const minimum = Math.max(
      action.min_text_chars ?? 0,
      Math.min(...action.variants.map((v) => v.min_text_chars ?? 0)),
    );
    if ((prev < minimum && turn.textChars >= minimum) || (this.shortText(prev) && !this.shortText(turn.textChars))) {
      turn.refreshMotion = true;
    }
  }

  shortText(textChars) {
    return textChars !== null && textChars <= (this.policy.short_text_max_chars ?? 12);
  }

  progress(turnId, samples, playback = null, received = samples) {
    const turn = this.turn;
    if (turn?.id !== turnId || turn.ended || !Number.isSafeInteger(samples) || samples <= turn.samples) return;
    this.clear('thinking');
    const first = turn.samples === 0;
    turn.samples = samples;
    turn.playback = playback;
    turn.received = received;

    const cueAdvanced = this.applyCue(turn, first);
    if (turn.tailIdle || (cueAdvanced && (this.goal || this.flight))) {
      this.watch();
      return;
    }

    if (!cueAdvanced && (first || turn.refreshMotion || (this.currentEmo === this.idle && !this.goal && !this.flight))) {
      this.target(turn.cue || this.speaking, { reply: true, refresh: turn.refreshMotion, onset: first });
      turn.refreshMotion = false;
    } else if (!this.goal && !this.flight && this.currentEmo !== this.idle) {
      const age = this.now() - this.startedAt;
      const tail = this.current.duration_ms - this.policy.tail_lead_ms;
      const action = this.profile.emotions[this.rotation || this.currentEmo];
      if (age >= tail && this.rotation) {
        const avoidHeavyLoop = this.policy.forbid_consecutive_heavy !== false && isHeavyVariant(this.current);
        if (avoidHeavyLoop || age >= this.policy.long_speech_beat_ms) {
          this.target(this.rotation, { reply: true, rotate: true });
        }
      } else if (age >= tail && action?.repeat_mode === 'once_then_explain') {
        this.target(this.speaking, { reply: true });
      }
    }
    this.watch();
  }

  ended(turnId) {
    if (this.turn?.id !== turnId || this.turn.ended) return;
    this.turn.ended = true;
    this.clear('thinking');
    this.clear('watch');
    this.clear('switch');
    this.goal = null;
    this.later('return', this.policy.tail_return_delay_ms, () => this.target(this.idle, { hard: true }));
  }

  interrupt(turnId, { hard = true } = {}) {
    if (turnId && this.turn && this.turn.id !== turnId) return;
    this.turn = null;
    for (const name of [...this.timers.keys()]) this.clear(name);
    this.target(this.idle, { hard });
  }

  manualSelect(emo) {
    if (!Object.hasOwn(this.profile.emotions, emo)) return;
    this.target(emo, { hard: true, reply: false });
  }

  dispose() {
    this.disposed = true;
    this.goal = null;
    this.turn = null;
    for (const name of [...this.timers.keys()]) this.clear(name);
  }

  watch() {
    this.clear('watch');
    if (this.currentEmo === this.idle || this.turn?.ended || this.goal?.emo === this.idle) return;
    const remaining = Math.max(0, this.current.duration_ms - this.policy.tail_lead_ms - (this.now() - this.startedAt));
    this.later('watch', remaining + this.policy.watchdog_buffer_ms, () => this.target(this.idle));
  }

  selectVariant(emo, rotate, reply) {
    const actions = this.profile.emotions;
    const idleEntry = { emo: this.idle, variant: actions[this.idle].variants[0], rotation: null };
    if (emo === this.idle) return idleEntry;
    const action = actions[emo];
    if (!action) return idleEntry;

    const textChars = this.turn?.segmentChars ?? this.turn?.textChars ?? null;
    const short = reply && this.shortText(textChars);
    const explanation = emo === this.speaking || emo === 'explain';
    const chars = textChars ?? 0;
    const blockHeavy =
      short || (reply && this.policy.forbid_consecutive_heavy !== false && isHeavyVariant(this.previousReply));
    const now = this.now();

    const eligible = (name, rotation = null, isFallback = false) => {
      if (!Object.hasOwn(actions, name) || name === this.idle) return [];
      const candidate = actions[name];
      if (
        reply &&
        (chars < (candidate.min_text_chars ?? 0) ||
          (name !== this.currentEmo && now - (this.lastStart.get(name) ?? -Infinity) < (candidate.cooldown_ms ?? 0)))
      ) {
        return [];
      }
      return candidate.variants
        .filter((variant) => {
          if (rotate && variant === this.current) return false;
          if (!reply) return true;
          const minChars = variant.min_text_chars ?? 0;
          return (
            chars >= minChars &&
            (!short || !explanation || minChars === 0) &&
            (!(blockHeavy || isFallback) || !isHeavyVariant(variant)) &&
            (variant === this.current ||
              now - (this.lastVariantStart.get(variant.avatar_id) ?? -Infinity) >= (variant.cooldown_ms ?? 0))
          );
        })
        .map((variant) => ({ emo: name, variant, rotation }));
    };

    const rotation = reply && !short && action.repeat_mode === 'alternate_variants' ? emo : null;
    const shortFallback = action.short_text_fallback ?? this.policy.short_text_emo;
    const preferFallback = short && Boolean(action.short_text_fallback || explanation);

    if (preferFallback && shortFallback === this.idle) return idleEntry;
    let pool = preferFallback && shortFallback && shortFallback !== emo ? eligible(shortFallback) : [];

    if (!pool.length) {
      const names = rotate ? [emo, ...(action.rotation_emotions ?? [])] : [emo];
      pool = names.flatMap((name) => eligible(name, rotation));
    }
    if (!pool.length && rotate && !isHeavyVariant(this.current)) return null;
    if (!pool.length && reply) {
      for (const fb of new Set([shortFallback, this.policy.short_text_emo, 'nod', this.speaking])) {
        if (fb === this.idle) return idleEntry;
        if (!fb || fb === emo) continue;
        pool = eligible(fb, null, true);
        if (pool.length) break;
      }
    }
    if (!pool.length) return idleEntry;

    let pick = this.random() * pool.reduce((sum, entry) => sum + entry.variant.weight, 0);
    for (const entry of pool) {
      pick -= entry.variant.weight;
      if (pick < 0) return entry;
    }
    return pool[0];
  }

  target(emo, { hard = false, rotate = false, reply = false, refresh = false, onset = false, segment = false } = {}) {
    if (this.disposed || (!hard && !rotate && !refresh && this.goal?.requested === emo)) return;
    const selected = this.selectVariant(emo, rotate, reply);
    if (!selected) return;
    this.clear('switch');
    const fromResting = this.restingPoses.has(this.currentEmo) && selected.emo !== this.idle;
    const goal = {
      ...selected,
      requested: emo,
      hard,
      reply,
      onset,
      segment,
      immediate: hard || onset || fromResting,
      retries: 0,
    };
    this.goal = goal;
    if (goal.emo === this.idle) this.clear('watch');
    this._notify();
    this.apply(goal);
  }

  safeDelay(goal) {
    if (goal.hard || goal.onset || this.restingPoses.has(this.currentEmo)) return 0;
    const age = this.now() - this.startedAt;
    if (goal.segment && goal.emo !== this.currentEmo) {
      return Math.max(
        0,
        Math.min(this.policy.min_hold_ms, this.current.duration_ms / 2) - age,
        this.policy.min_switch_interval_ms - age,
      );
    }
    const sameRotation = goal.rotation && goal.rotation === this.rotation;
    const cooldown =
      goal.emo === this.idle || goal.emo === this.currentEmo || sameRotation
        ? 0
        : (this.lastStart.get(goal.emo) ?? -Infinity) + this.policy.same_emo_cooldown_ms - this.now();
    const hold = Math.max(0, this.policy.min_hold_ms - age, this.policy.min_switch_interval_ms - age, cooldown);
    const duration = this.current.duration_ms;
    const phase = (age + hold) % duration;
    // Schedule switch to land on the N-1 frame anchor window of the active clip.
    return hold + Math.max(0, duration - this.policy.tail_lead_ms - phase);
  }

  markStarted(goal) {
    this.current = goal.variant;
    this.currentEmo = goal.emo;
    this.currentImmediate = goal.immediate;
    this.rotation = goal.rotation;
    this.startedAt = this.now();
    this.lastStart.set(goal.emo, this.startedAt);
    this.lastVariantStart.set(goal.variant.avatar_id, this.startedAt);
    this._notify();
  }

  async apply(goal) {
    if (this.goal !== goal || this.disposed || (this.flight && !goal.hard)) return;
    if (
      !this.flight &&
      !this.uncertain &&
      this.current === goal.variant &&
      (!goal.immediate || this.currentImmediate)
    ) {
      this.goal = null;
      this.rotation = goal.rotation;
      this._notify();
      return;
    }

    const delay = this.safeDelay(goal);
    if (delay > 0) {
      this.later('switch', Math.ceil(delay), () => this.apply(goal));
      return;
    }

    const turn = this.turn;
    if (goal.reply && goal.emo !== this.idle && turn?.playback) {
      const duration = this.current.duration_ms;
      const anchorWait =
        goal.immediate || this.restingPoses.has(this.currentEmo) ? 0 : duration - ((this.now() - this.startedAt) % duration);
      if (remainingSpeechMs(turn.playback, turn.samples, turn.received) - anchorWait < goal.variant.duration_ms) {
        turn.tailIdle = true;
        this.target(this.idle);
        return;
      }
    }

    const flight = (this.flight = {});
    if (goal.reply && goal.emo !== this.idle) this.previousReply = goal.variant;
    const seq = ++this.seqCounter;

    try {
      await this.setAvatar(goal.variant.avatar_id, { immediate: goal.immediate, seq });
      if (this.disposed || this.flight !== flight) return;
      this.uncertain = false;
      this.markStarted(goal);
      if (this.goal === goal) this.goal = null;
    } catch (error) {
      if (this.disposed || this.flight !== flight) return;
      this.warn(error);
      this.uncertain = true;
      if (goal.emo !== this.idle) this.markStarted(goal);
      if (this.goal === goal) {
        const backoff = this.policy.idle_retry_ms[goal.retries++];
        if (goal.emo === this.idle && backoff !== undefined && (!error.status || error.status >= 500)) {
          this.later('switch', backoff, () => this.apply(goal));
        } else {
          this.goal = null;
        }
      }
    } finally {
      if (!this.disposed && this.flight === flight) {
        this.flight = null;
        if (this.goal && this.goal !== goal) this.apply(this.goal);
        if (goal.emo !== this.idle) this.watch();
        this._notify();
      }
    }
  }
}
