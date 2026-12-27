import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..');

test('stage-modes parses standard, embed, obs (forceTransparent lock), and kiosk capabilities', async () => {
  const { parseStageSurfaceMode } = await import(
    pathToFileURL(path.join(REPO_ROOT, 'web/stage-modes.js')).href
  );

  const std = parseStageSurfaceMode('', '');
  assert.equal(std.mode, 'standard');
  assert.equal(std.forceTransparent, false);
  assert.equal(std.showHeader, true);
  assert.equal(std.showAdminEntry, true);
  assert.equal(std.allowWsRoleSwitch, true);

  const obs = parseStageSurfaceMode('?embed=1&transparent=1&mic=off&controls=0&role=role_host', '');
  assert.equal(obs.mode, 'obs');
  assert.equal(obs.forceTransparent, true);
  assert.equal(obs.mic, 'off');
  assert.equal(obs.controls, false);
  assert.equal(obs.showHeader, false);
  assert.equal(obs.showAdminEntry, false);
  assert.equal(obs.enableBridge, true);
  assert.equal(obs.allowWsRoleSwitch, false);
  assert.equal(obs.roleId, 'role_host');

  const emb = parseStageSurfaceMode('?embed=1&controls=1&theme=dark&lang=en&role=role_c', '#token=tast_abc');
  assert.equal(emb.mode, 'embed');
  assert.equal(emb.forceTransparent, false);
  assert.equal(emb.mic, 'off'); // embed defaults mic off
  assert.equal(emb.controls, true);
  assert.equal(emb.theme, 'dark');
  assert.equal(emb.lang, 'en');
  assert.equal(emb.initialToken, 'tast_abc');
  assert.equal(emb.enableBridge, true);
  assert.equal(emb.allowWsRoleSwitch, false);
});

test('stage-bridge enforces exact origin validation and talkalive:v1 namespace', async () => {
  const { StagePostMessageBridge, TALKALIVE_BRIDGE_NAMESPACE } = await import(
    pathToFileURL(path.join(REPO_ROOT, 'web/stage-bridge.js')).href
  );

  assert.equal(TALKALIVE_BRIDGE_NAMESPACE, 'talkalive:v1');

  const posted = [];
  const fakeParent = {
    postMessage(msg, targetOrigin) {
      posted.push({ msg, targetOrigin });
    },
  };
  let listeners = [];
  const fakeWindow = {
    parent: fakeParent,
    addEventListener(type, fn) {
      if (type === 'message') listeners.push(fn);
    },
    removeEventListener(type, fn) {
      listeners = listeners.filter((x) => x !== fn);
    },
  };

  const received = [];
  const bridge = new StagePostMessageBridge({
    win: fakeWindow,
    expectedOrigin: 'https://partner.example.com',
    onCommand: (cmd) => received.push(cmd),
  });
  bridge.attach();

  // Foreign origin MUST be ignored
  listeners[0]({
    origin: 'https://evil.example.com',
    data: { namespace: 'talkalive:v1', type: 'set_token', token: 'tast_stolen' },
  });
  assert.equal(received.length, 0);

  // Wrong namespace MUST be ignored
  listeners[0]({
    origin: 'https://partner.example.com',
    data: { namespace: 'other', type: 'set_token', token: 'tast_1' },
  });
  assert.equal(received.length, 0);

  // Exact origin + talkalive:v1 namespace accepted
  listeners[0]({
    origin: 'https://partner.example.com',
    data: { namespace: 'talkalive:v1', type: 'set_token', token: 'tast_good' },
  });
  assert.equal(received.length, 1);
  assert.equal(received[0].token, 'tast_good');

  // Outgoing events use exact expectedOrigin, NEVER '*'
  bridge.emit('talkalive:ready', { roleId: 'role_default' });
  assert.equal(posted.length, 1);
  assert.equal(posted[0].targetOrigin, 'https://partner.example.com');
  assert.equal(posted[0].msg.namespace, 'talkalive:v1');
  assert.equal(posted[0].msg.type, 'talkalive:ready');

  bridge.detach();
});

test('talkalive-embed.js builds Shadow DOM widget for fab/compact/full, light/dark themes, and strict targetOrigin', async () => {
  const src = fs.readFileSync(path.join(REPO_ROOT, 'web/talkalive-embed.js'), 'utf-8');
  // Must use Shadow DOM & exact targetOrigin (never postMessage(..., '*'))
  assert.match(src, /attachShadow\(\s*\{\s*mode:\s*['"]open['"]\s*\}\s*\)/);
  assert.match(src, /customElements\.define\(\s*['"]talkalive-stage['"]/);
  assert.doesNotMatch(src, /postMessage\([^)]*['"]\*['"]/);
  assert.match(src, /prefers-reduced-motion:\s*reduce/);
  assert.match(src, /\.ta-embed-fab/);
  assert.match(src, /\.ta-embed-card/);
  assert.match(src, /\.ta-embed-full-drawer/);
  assert.match(src, /\.ta-embed-error-view/);
  assert.match(src, /:host\(\[theme="dark"\]\)/);

  const mod = (() => {
    const fn = new Function(src);
    fn();
    return globalThis.__TalkAliveEmbed;
  })();
  const url1 = mod.buildEmbedIframeUrl({
    server: 'https://studio.example.com',
    role: 'role_concierge',
    mode: 'compact',
    lang: 'en',
    transparent: false,
    mic: 'off',
    theme: 'dark',
    parentOrigin: 'https://partner.example.com',
  });
  assert.ok(url1.startsWith('https://studio.example.com/?'));
  assert.ok(url1.includes('embed=1'));
  assert.ok(url1.includes('role=role_concierge'));
  assert.ok(url1.includes('theme=dark'));
  assert.ok(url1.includes('mic=off'));
  assert.ok(url1.includes('parent_origin=https%3A%2F%2Fpartner.example.com'));
  // Token MUST NOT be placed in iframe query string
  const urlWithTok = mod.buildEmbedIframeUrl({
    server: 'https://studio.example.com',
    role: 'role_concierge',
    token: 'tast_secret_123',
  });
  assert.ok(!urlWithTok.includes('tast_secret_123'));
  assert.equal(mod.resolveStrictServerOrigin('https://studio.example.com/sub/path'), 'https://studio.example.com');
  assert.equal(mod.resolveStrictServerOrigin('javascript:alert(1)'), '');
});

test('webrtc-client _drawMockAvatar clears to true Alpha=0 when forceTransparent is enabled', () => {
  const rtcSrc = fs.readFileSync(path.join(REPO_ROOT, 'web/webrtc-client.js'), 'utf-8');
  assert.match(rtcSrc, /this\.forceTransparent/);
  assert.match(rtcSrc, /ctx\.clearRect\(0,\s*0,\s*w,\s*h\)/);
});

test('P0/P1/P2 fixes: embed handshake avoids token deadlock, syncs dynamic roleName title, and polishes CSS', () => {
  const embedSrc = fs.readFileSync(path.join(REPO_ROOT, 'web/talkalive-embed.js'), 'utf-8');
  const stageSrc = fs.readFileSync(path.join(REPO_ROOT, 'web/stage-app.js'), 'utf-8');
  const adminCss = fs.readFileSync(path.join(REPO_ROOT, 'web/admin/styles.css'), 'utf-8');
  const stageV11Css = fs.readFileSync(path.join(REPO_ROOT, 'web/stage-v1-1.css'), 'utf-8');

  // P0: talkalive-embed.js sends set_token on iframe load & bridge_ready / token_required (not only after ready)
  assert.match(embedSrc, /talkalive:bridge_ready/);
  assert.match(embedSrc, /talkalive:token_required/);
  assert.match(embedSrc, /addEventListener\(\s*['"]load['"]/);
  // P0: stage-app.js emits bridge_ready early, retries bootstrap on set_token, and sends X-TalkAlive-Embed-Origin
  assert.match(stageSrc, /talkalive:bridge_ready/);
  assert.match(stageSrc, /X-TalkAlive-Embed-Origin/);
  assert.match(stageSrc, /X-TalkAlive-Surface/);
  assert.match(stageSrc, /retryEmbedBootstrap/);

  // P1: talkalive-embed.js does NOT hardcode '官网导购客服' and updates title dynamically from payload.roleName
  assert.ok(!embedSrc.includes("'官网导购客服'"), 'talkalive-embed.js must not hardcode 官网导购客服');
  assert.match(embedSrc, /payload\.roleName/);
  assert.match(stageSrc, /roleName:/);

  // P2: CSS code box wraps cleanly & kiosk prompt cards vertically center text
  assert.match(adminCss, /\.ta-code-box[\s\S]*white-space:\s*pre-wrap[\s\S]*overflow-wrap:\s*anywhere/);
  assert.match(stageV11Css, /\.ta-kiosk-prompt-card[\s\S]*justify-content:\s*center/);
});
