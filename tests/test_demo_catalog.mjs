import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import {
  buildQueryString,
  getAvailableModels,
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

test('Model/scene aliases resolve and hidden/unknown query values fall back cleanly', () => {
  const parsed = parseQuerySelection('?model=qwen&scene=livestream_host&view=compare&state=heart&cmp=gflow,wan', catalog);
  assert.equal(parsed.model, 'aliyun');
  assert.equal(parsed.scene, 'livestream');
  assert.equal(parsed.view, 'stage');
  assert.equal(parsed.state, 'heart');
  assert.equal('cmp' in parsed, false);

  const bad = parseQuerySelection('?model=muse2api&scene=bogus&view=weird', catalog);
  assert.equal(bad.model, 'gflow');
  assert.equal(bad.scene, 'showroom');
  assert.equal(bad.view, 'stage');
});

test('Public catalog enforces 1-A: no muse2api, no missing combos, no cost/qc keys, all 10 combos interactive with honest badges', () => {
  assert.deepEqual(getAvailableModels(catalog).map((m) => m.id), ['gflow', 'aliyun']);
  assert.equal(catalog.combos.length, 10);
  assert.equal(catalog.greenscreen_backgrounds.length, 5);
  for (const m of catalog.models) {
    assert.equal('cost' in m, false);
  }
  for (const cb of catalog.combos) {
    assert.notEqual(cb.model, 'muse2api');
    assert.equal(cb.status, 'interactive', `Expected interactive status on ${cb.id}`);
    assert.equal(cb.stage?.mode, 'interactive', `Expected stage.mode=interactive on ${cb.id}`);
    assert.ok(cb.stage?.manifest_url, `Expected manifest_url on ${cb.id}`);
    assert.ok(cb.showcase_hd?.url, `Expected showcase_hd.url on ${cb.id}`);
    if (cb.model === 'gflow') {
      assert.equal(cb.badge_zh, '720p 原片', `Honest 720p badge on ${cb.id}`);
    } else if (cb.model === 'aliyun') {
      assert.ok(
        cb.badge_zh === '1080p 原生' || cb.badge_zh === '1080p 绿幕',
        `Honest 1080p badge on ${cb.id}: ${cb.badge_zh}`,
      );
    }
    for (const entry of Object.values(cb.states || {})) {
      assert.equal('qc' in entry, false);
    }
  }

  const gflowLs = getCombo(catalog, 'gflow', 'livestream', 'female');
  assert.equal(gflowLs.display_code, 'GF-LS-A v2');
  const aliyunSr = getCombo(catalog, 'aliyun', 'showroom', 'female');
  assert.equal(aliyunSr.display_code, 'Qwen-SR v2');
  const gsFemale = getCombo(catalog, 'aliyun', 'greenscreen', 'female');
  assert.equal(gsFemale.greenscreen, true);
  assert.ok(gsFemale.showcase_hd.url.includes('/demo-assets-v2/'));
  const gsMale = getCombo(catalog, 'aliyun', 'greenscreen', 'male');
  assert.equal(gsMale.greenscreen, true);
  assert.ok(gsMale.showcase_hd.url.includes('/demo-assets-v2/'));
  assert.equal(getCombo(catalog, 'aliyun', '3d', '3d'), null);
  assert.deepEqual(
    catalog.combos.filter((c) => c.scene === '3d').map((c) => c.id),
    ['gflow.3d.demo_3d'],
  );
});

test('Cascade fallback from unavailable character (aliyun showroom male) redirects cleanly to available character', () => {
  const res = resolveCascadeSelection(catalog, {
    model: 'aliyun',
    scene: 'showroom',
    avatar: 'male',
    view: 'stage',
  });
  assert.equal(res.selection.model, 'aliyun');
  assert.equal(res.selection.scene, 'showroom');
  assert.equal(res.selection.avatar, 'female');
  assert.equal(buildQueryString(res.selection), '?model=aliyun&scene=showroom&avatar=female');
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
