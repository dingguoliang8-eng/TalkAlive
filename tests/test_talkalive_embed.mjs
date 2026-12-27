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

  const std = parseStageSurfaceMode('?role=role_a&parent_origin=https%3A%2F%2Fcustomer.example.com', '#token=tast_should_ignore');
  assert.equal(std.mode, 'standard');
  assert.equal(std.forceTransparent, false);
  assert.equal(std.showHeader, true);
  assert.equal(std.showAdminEntry, true);
  assert.equal(std.allowWsRoleSwitch, true);
  assert.equal(std.parentOrigin, '');
  assert.equal(std.initialToken, '');

  const obs = parseStageSurfaceMode('?embed=1&transparent=1&mic=off&controls=0&role=role_host', '#token=tast_obs');
  assert.equal(obs.mode, 'obs');
  assert.equal(obs.forceTransparent, true);
  assert.equal(obs.mic, 'off');
  assert.equal(obs.controls, false);
  assert.equal(obs.showHeader, false);
  assert.equal(obs.showAdminEntry, false);
  assert.equal(obs.enableBridge, true);
  assert.equal(obs.allowWsRoleSwitch, false);
  assert.equal(obs.roleId, 'role_host');
  assert.equal(obs.initialToken, 'tast_obs');

  const emb = parseStageSurfaceMode('?embed=1&controls=1&theme=dark&lang=en&role=role_c&parent_origin=https%3A%2F%2Fpartner.example.com', '#token=tast_abc');
  assert.equal(emb.mode, 'embed');
  assert.equal(emb.forceTransparent, false);
  assert.equal(emb.mic, 'off'); // embed defaults mic off
  assert.equal(emb.controls, true);
  assert.equal(emb.theme, 'dark');
  assert.equal(emb.lang, 'en');
  assert.equal(emb.parentOrigin, 'https://partner.example.com');
  assert.equal(emb.initialToken, ''); // embed forbids URL #token= injection (must arrive via postMessage)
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
    source: fakeParent,
    origin: 'https://evil.example.com',
    data: { namespace: 'talkalive:v1', type: 'set_token', token: 'tast_stolen' },
  });
  assert.equal(received.length, 0);

  // Wrong source (not window.parent) MUST be ignored even if origin matches
  listeners[0]({
    source: { other: true },
    origin: 'https://partner.example.com',
    data: { namespace: 'talkalive:v1', type: 'set_token', token: 'tast_wrong_source' },
  });
  assert.equal(received.length, 0);

  // Wrong namespace MUST be ignored
  listeners[0]({
    source: fakeParent,
    origin: 'https://partner.example.com',
    data: { namespace: 'other', type: 'set_token', token: 'tast_1' },
  });
  assert.equal(received.length, 0);

  // Exact origin + window.parent source + talkalive:v1 namespace accepted
  listeners[0]({
    source: fakeParent,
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

  // Round-2 P0/P1 invariants in stage-app.js
  assert.match(stageSrc, /wsParams\.set\(\s*['"]surface['"]\s*,\s*surfaceMode\.mode\s*\)/);
  assert.match(stageSrc, /surfaceMode\.enableBridge\s*&&\s*surfaceMode\.parentOrigin/);
  assert.match(stageSrc, /hadTokenAtStart/);
  assert.match(stageSrc, /createEmbedBootstrapRunner/);
});

test('P0-2 embed handshake timing race: async /status RTT + 1ms set_token calls POST /api/v1/session strictly once without talkalive:error', async () => {
  const { StagePostMessageBridge, createEmbedBootstrapRunner } = await import(
    pathToFileURL(path.join(REPO_ROOT, 'web/stage-bridge.js')).href
  );

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let messageListener = null;
  const hostEvents = [];
  const sessionCalls = [];
  const statusCalls = [];
  let activeSessionCount = 0;

  let embedSessionToken = '';
  let sessionId = null;
  let awaitingEmbedToken = false;
  let bridge = null;

  const fakeParent = {
    postMessage(msg, targetOrigin) {
      hostEvents.push({ msg, targetOrigin });
      // Host immediately responds to bridge_ready with set_token after 1ms (while /status is still in flight)
      if (msg.type === 'talkalive:bridge_ready') {
        setTimeout(() => {
          messageListener?.({
            source: fakeParent,
            origin: 'https://partner.example.com',
            data: { namespace: 'talkalive:v1', type: 'set_token', token: 'tast_race_token_1' },
          });
        }, 1);
        // Simulate iframe load event sending duplicate set_token at 3ms
        setTimeout(() => {
          messageListener?.({
            source: fakeParent,
            origin: 'https://partner.example.com',
            data: { namespace: 'talkalive:v1', type: 'set_token', token: 'tast_race_token_1' },
          });
        }, 3);
      }
    },
  };
  const fakeWindow = {
    parent: fakeParent,
    addEventListener(type, fn) {
      if (type === 'message') messageListener = fn;
    },
    removeEventListener(type, fn) {
      if (type === 'message' && messageListener === fn) messageListener = null;
    },
  };

  const fakeFetch = async (url, init = {}) => {
    const auth = init.headers?.Authorization || '';
    if (url === '/api/v1/status') {
      statusCalls.push({ auth });
      await sleep(25); // Slow async RTT so set_token arrives mid-flight
      return {
        ok: true,
        status: 200,
        json: async () => ({ auth_mode: 'token', roles: [{ id: 'role_a', name: 'Role A' }] }),
      };
    }
    if (url === '/api/v1/session') {
      sessionCalls.push({ auth });
      await sleep(10);
      if (auth !== 'Bearer tast_race_token_1') {
        return { ok: false, status: 401, json: async () => ({ code: 'AUTH_REQUIRED', message: 'Unauthorized' }) };
      }
      if (activeSessionCount >= 1) {
        return { ok: false, status: 409, json: async () => ({ code: 'SESSION_CONCURRENCY_LIMIT', message: 'Concurrency limit' }) };
      }
      activeSessionCount += 1;
      return { ok: true, status: 200, json: async () => ({ session_id: 'sess_race_1', ice_servers: [] }) };
    }
    throw new Error(`Unexpected URL ${url}`);
  };

  const runner = createEmbedBootstrapRunner({
    hasSession: () => Boolean(sessionId),
    onError: (err) => {
      throw err;
    },
    run: async () => {
      const hadTokenAtStart = Boolean(embedSessionToken);
      if (!bridge) {
        bridge = new StagePostMessageBridge({
          win: fakeWindow,
          expectedOrigin: 'https://partner.example.com',
          onCommand: (cmd) => {
            if (cmd.type === 'set_token' && cmd.token) {
              const nextTok = String(cmd.token).trim();
              const changed = nextTok !== embedSessionToken;
              embedSessionToken = nextTok;
              if (!sessionId && (awaitingEmbedToken || changed || runner.isInFlight())) {
                awaitingEmbedToken = false;
                void runner.requestRetry();
              }
            }
          },
        });
        bridge.attach();
        bridge.emit('talkalive:bridge_ready', { roleId: 'role_a', mode: 'embed' });
      }

      const headers = embedSessionToken ? { Authorization: `Bearer ${embedSessionToken}` } : {};
      const stResp = await fakeFetch('/api/v1/status', { headers });
      const st = await stResp.json();
      if (st.auth_mode === 'token' && !hadTokenAtStart) {
        if (!embedSessionToken) {
          awaitingEmbedToken = true;
          bridge.emit('talkalive:token_required', { roleId: 'role_a', authMode: 'token' });
        } else {
          void runner.requestRetry();
        }
        return;
      }

      const sessResp = await fakeFetch('/api/v1/session', { method: 'POST', headers });
      if (!sessResp.ok) {
        const errPayload = await sessResp.json();
        bridge.emit('talkalive:error', { status: sessResp.status, code: errPayload.code, message: errPayload.message });
        throw new Error(errPayload.message);
      }
      const sess = await sessResp.json();
      sessionId = sess.session_id;
      bridge.emit('talkalive:ready', { sessionId, roleId: 'role_a', mode: 'embed' });
    },
  });

  await runner.start();

  assert.equal(sessionId, 'sess_race_1');
  assert.equal(sessionCalls.length, 1, `Expected POST /api/v1/session strictly 1 time, got ${sessionCalls.length}`);
  assert.equal(sessionCalls[0].auth, 'Bearer tast_race_token_1');
  assert.equal(statusCalls.length, 2);
  assert.equal(statusCalls[0].auth, '');
  assert.equal(statusCalls[1].auth, 'Bearer tast_race_token_1');
  const errorEvents = hostEvents.filter((e) => e.msg.type === 'talkalive:error');
  const readyEvents = hostEvents.filter((e) => e.msg.type === 'talkalive:ready');
  assert.equal(errorEvents.length, 0, `Expected zero talkalive:error events, got ${JSON.stringify(errorEvents)}`);
  assert.equal(readyEvents.length, 1);

  bridge?.detach();
});
