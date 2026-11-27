import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { EmotionController, EmotionTextFilter } from '../web/emotion-controller.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const profileJson = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, '../config/emotions.default.json'), 'utf8'),
);
const profile = profileJson.profiles[profileJson.default_profile];

function makeHarness({ random = () => 0.1 } = {}) {
  let clock = 0;
  const scheduled = new Map();
  let nextTimerId = 1;
  const calls = [];

  const ctrl = new EmotionController(profile, {
    setAvatar: async (avatarId, opts) => {
      calls.push({ avatarId, immediate: opts.immediate, at: clock });
    },
    now: () => clock,
    schedule: (fn, ms) => {
      const id = nextTimerId++;
      scheduled.set(id, { fn, runAt: clock + ms });
      return id;
    },
    unschedule: (id) => {
      scheduled.delete(id);
    },
    random,
  });

  async function advance(ms) {
    const target = clock + ms;
    while (true) {
      let nextId = null;
      let nextEntry = null;
      for (const [id, entry] of scheduled.entries()) {
        if (entry.runAt <= target && (!nextEntry || entry.runAt < nextEntry.runAt)) {
          nextId = id;
          nextEntry = entry;
        }
      }
      if (!nextEntry) break;
      clock = Math.max(clock, nextEntry.runAt);
      scheduled.delete(nextId);
      nextEntry.fn();
      await Promise.resolve();
    }
    clock = target;
  }

  return { ctrl, calls, scheduled, advance, getClock: () => clock };
}

test('EmotionTextFilter strips [emo:*], (emo:*), emoji, and caps malformed tags at 128 chars', () => {
  const flt = new EmotionTextFilter();
  let out = flt.feed('[em') + flt.feed('o:welcome] 你好😊！') + flt.feed('(emo:happy) 开心🎉');
  out += flt.feed('[emo:' + 'x'.repeat(140) + 'rest]正常');
  out += flt.feed('', { final: true });
  assert.equal(out, ' 你好！ 开心正常');
});

test('EmotionController enforces immediate onset from resting pose, heavy guard, and instant idle on interrupt', async () => {
  const { ctrl, calls, advance } = makeHarness({ random: () => 0.1 });

  ctrl.begin('t1');
  ctrl.emotion({ turn_id: 't1', seq: 1, emo: 'welcome', text: '欢迎来到 TalkAlive 开源实时数字人框架，体验顺畅的多变体动作！' });
  ctrl.progress('t1', 320, { sampleRate: 16000, totalSamples: 160000, generationCompleted: false, speechSegments: [], answer: '' });
  await Promise.resolve();

  // First speaking onset from neutral resting pose is immediate
  assert.equal(calls.length, 1);
  assert.equal(calls[0].avatarId, 'demo_welcome');
  assert.equal(calls[0].immediate, true);

  // Heavy action guard: requesting heavy 'happy' right after heavy 'welcome' must not chain demo_happy
  await advance(5000);
  ctrl.emotion({ turn_id: 't1', seq: 2, emo: 'happy', text: '这是一段足够长的文本用于测试重动作防连发保护机制。' });
  await advance(5000);
  const lastAvatar = calls.at(-1).avatarId;
  assert.notEqual(lastAvatar, 'demo_happy', 'must not chain heavy demo_happy right after heavy demo_welcome');

  // Interrupt snaps back to demo_idle immediately
  ctrl.interrupt('t1');
  await Promise.resolve();
  assert.equal(calls.at(-1).avatarId, 'demo_idle');
  assert.equal(calls.at(-1).immediate, true);
  ctrl.dispose();
});

test('Scheme A: thinking_trigger_ms=0 disables automatic timeout thinking, while explicit [emo:thinking] works', async () => {
  assert.equal(profile.policy.thinking_trigger_ms, 0);
  const { ctrl, calls, advance } = makeHarness();

  ctrl.begin('t-think');
  ctrl.thinking('t-think');
  await advance(2000);
  assert.equal(calls.length, 0, 'thinking() must not auto-trigger when thinking_trigger_ms is 0');

  // Explicit [emo:thinking] still switches immediately on speech onset
  ctrl.emotion({ turn_id: 't-think', seq: 1, emo: 'thinking', text: '让我仔细查询一下资料再回答你。' });
  ctrl.progress('t-think', 320, { sampleRate: 16000, totalSamples: 160000, generationCompleted: false, speechSegments: [], answer: '' });
  await Promise.resolve();
  assert.equal(calls.at(-1).avatarId, 'demo_thinking');
  ctrl.dispose();
});

test('Scheme A: explain rotates across multiple variants on long speech and falls back to nod on short text', async () => {
  // 1) Short text (<= 12 chars) under explain falls back to nod
  const hShort = makeHarness({ random: () => 0.1 });
  hShort.ctrl.begin('t-short');
  hShort.ctrl.emotion({ turn_id: 't-short', seq: 1, emo: 'explain', text: '好的没问题。' });
  hShort.ctrl.progress('t-short', 320, { sampleRate: 16000, totalSamples: 160000, generationCompleted: false, speechSegments: [], answer: '' });
  await Promise.resolve();
  assert.equal(hShort.calls.at(-1).avatarId, 'demo_nod');
  hShort.ctrl.dispose();

  // 2) Long text (>= 28 chars) under explain rotates across explain variants / nod at tail window
  const rolls = [0.05, 0.55, 0.85, 0.25];
  let idx = 0;
  const hLong = makeHarness({ random: () => rolls[idx++ % rolls.length] });
  const longText = 'TalkAlive 采用了五核心情绪与多变体自动轮换机制，确保长句讲解自然流畅且无跳变。';
  hLong.ctrl.begin('t-long');
  hLong.ctrl.emotion({ turn_id: 't-long', seq: 1, emo: 'explain', text: longText });
  hLong.ctrl.progress('t-long', 320, { sampleRate: 16000, totalSamples: 320000, generationCompleted: false, speechSegments: [], answer: '' });
  await Promise.resolve();
  assert.equal(hLong.calls[0].avatarId, 'demo_explain_base');

  // Advance past tail window (4000 - 600 = 3400ms) and send progress to trigger rotation
  await hLong.advance(3500);
  hLong.ctrl.progress('t-long', 56000, { sampleRate: 16000, totalSamples: 320000, generationCompleted: false, speechSegments: [], answer: '' });
  await hLong.advance(1000);

  const rotatedIds = hLong.calls.map((c) => c.avatarId);
  assert.ok(rotatedIds.length >= 2, `expected multi-variant rotation, got ${JSON.stringify(rotatedIds)}`);
  assert.notEqual(rotatedIds[1], rotatedIds[0], 'rotated variant must differ from current variant');
  assert.ok(
    ['demo_explain_left', 'demo_explain_right', 'demo_explain', 'demo_nod'].includes(rotatedIds[1]),
    `unexpected rotated variant: ${rotatedIds[1]}`,
  );
  hLong.ctrl.dispose();
});
