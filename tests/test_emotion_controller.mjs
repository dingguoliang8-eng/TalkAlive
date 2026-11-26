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

test('EmotionTextFilter strips [emo:*], (emo:*), emoji, and caps malformed tags at 128 chars', () => {
  const flt = new EmotionTextFilter();
  let out = flt.feed('[em') + flt.feed('o:welcome] 你好😊！') + flt.feed('(emo:happy) 开心🎉');
  out += flt.feed('[emo:' + 'x'.repeat(140) + 'rest]正常');
  out += flt.feed('', { final: true });
  assert.equal(out, ' 你好！ 开心正常');
});

test('EmotionController enforces immediate onset from resting pose, heavy guard, and instant idle on interrupt', async () => {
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
    random: () => 0.1,
  });

  ctrl.begin('t1');
  ctrl.emotion({ turn_id: 't1', seq: 1, emo: 'welcome', text: '欢迎来到 TalkAlive 开源实时数字人框架，体验九态动作！' });
  ctrl.progress('t1', 320, { sampleRate: 16000, totalSamples: 160000, generationCompleted: false, speechSegments: [], answer: '' });
  await Promise.resolve();

  // First speaking onset from idle resting pose is immediate
  assert.equal(calls.length, 1);
  assert.equal(calls[0].avatarId, 'demo_welcome');
  assert.equal(calls[0].immediate, true);

  // Heavy action guard: immediately requesting another heavy action ('happy') while speaking
  // must respect non-consecutive heavy guard or fallback to non-heavy
  clock += 5000;
  ctrl.emotion({ turn_id: 't1', seq: 2, emo: 'happy', text: '这是一段足够长的文本用于测试重动作防连发保护机制。' });
  await Promise.resolve();
  // Drain scheduled switch timers if any
  for (const [id, entry] of [...scheduled.entries()]) {
    if (entry.runAt <= clock + 5000) {
      clock = Math.max(clock, entry.runAt);
      scheduled.delete(id);
      entry.fn();
      await Promise.resolve();
    }
  }
  const lastAvatar = calls.at(-1).avatarId;
  assert.notEqual(lastAvatar, 'demo_happy', 'must not chain heavy demo_happy right after heavy demo_welcome');

  // Interrupt snaps back to idle immediately
  ctrl.interrupt('t1');
  await Promise.resolve();
  assert.equal(calls.at(-1).avatarId, 'demo_idle');
  assert.equal(calls.at(-1).immediate, true);
  ctrl.dispose();
});
