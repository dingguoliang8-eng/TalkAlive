import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import {
  buildQueryString,
  getCombo,
  isPublicStateEntry,
  parseQuerySelection,
  renderCliTemplate,
  resolveCascadeSelection,
} from '../docs/live-demo/catalog.js';

const CATALOG_PATH = path.resolve(process.cwd(), 'docs/live-demo/catalog.json');
const catalog = JSON.parse(fs.readFileSync(CATALOG_PATH, 'utf8'));

test('Legacy ?avatar=female|male|3d URLs map accurately to new 3-tuple', () => {
  const f = parseQuerySelection('?avatar=female', catalog);
  assert.equal(f.model, 'gflow');
  assert.equal(f.scene, 'showroom');
  assert.equal(f.avatar, 'female');

  const m = parseQuerySelection('?avatar=male', catalog);
  assert.equal(m.model, 'gflow');
  assert.equal(m.scene, 'showroom');
  assert.equal(m.avatar, 'male');

  const d3 = parseQuerySelection('?avatar=3d', catalog);
  assert.equal(d3.model, 'gflow');
  assert.equal(d3.scene, '3d');
  assert.equal(d3.avatar, '3d');
});

test('Model/scene aliases resolve and unknown query values fall back without throwing', () => {
  const parsed = parseQuerySelection('?model=qwen&scene=livestream_host&view=compare&state=heart&cmp=gflow,muse,wan', catalog);
  assert.equal(parsed.model, 'aliyun');
  assert.equal(parsed.scene, 'livestream');
  assert.equal(parsed.view, 'compare');
  assert.equal(parsed.state, 'heart');
  assert.deepEqual(parsed.cmp, ['gflow', 'muse2api', 'aliyun']);

  const bad = parseQuerySelection('?model=nonexistent&scene=bogus&view=weird', catalog);
  assert.equal(bad.model, 'gflow');
  assert.equal(bad.scene, 'showroom');
  assert.equal(bad.view, 'stage');
});

test('Cascade fallback from missing combo (muse2api showroom male) redirects with notice', () => {
  const res = resolveCascadeSelection(catalog, {
    model: 'muse2api',
    scene: 'showroom',
    avatar: 'male',
    view: 'stage',
  });
  assert.notEqual(res.combo.status, 'missing');
  assert.equal(res.selection.model, 'muse2api');
  assert.equal(res.selection.scene, 'showroom');
  assert.equal(res.selection.avatar, 'female');
  assert.ok(res.fallbackNotice.length > 0);

  // Round-trip query serialization
  const qs = buildQueryString(res.selection);
  assert.equal(qs, '?model=muse2api&scene=showroom&avatar=female');
});

test('Aliyun livestream exposes ONLY 4 QC-passed states publicly; gflow 1080p upscaled is never marked native', () => {
  const aliyun = getCombo(catalog, 'aliyun', 'livestream', 'female');
  assert.equal(aliyun.status, 'partial');
  const publicAliyun = Object.entries(aliyun.states)
    .filter(([, entry]) => isPublicStateEntry(entry))
    .map(([id]) => id)
    .sort();
  assert.deepEqual(publicAliyun, ['heart', 'idle', 'pitch_b', 'welcome']);

  // Non-qualified states must have no preview video
  for (const sid of ['pitch_a', 'point_cart', 'showcase', 'happy']) {
    assert.equal(aliyun.states[sid].preview, undefined);
  }

  const gflow = getCombo(catalog, 'gflow', 'livestream', 'female');
  for (const entry of Object.values(gflow.states)) {
    const upscaled = entry.full.find((r) => r.res_tag === '1080p 升频');
    assert.ok(upscaled, 'Expected 1080p upscaled ref');
    assert.equal(upscaled.native, false);
  }
});

test('CLI template rendering substitutes placeholders cleanly and contains zero real secrets', () => {
  for (const combo of catalog.combos) {
    const rendered = renderCliTemplate(catalog, combo);
    assert.ok(rendered.yamlText.length > 20);
    assert.ok(rendered.cmdText.length > 10);
    assert.ok(!rendered.fullText.includes('{scene_preset}'));
    assert.ok(!rendered.fullText.includes('{character_id}'));
    assert.ok(!/sk-[A-Za-z0-9]{12,}/.test(rendered.fullText));
  }
});
