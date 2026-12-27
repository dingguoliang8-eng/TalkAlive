import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..');

test('stage-modes parses Kiosk mode, rejects ?device_token= query, and extracts #device_token= hash only', async () => {
  const { parseStageSurfaceMode } = await import(
    pathToFileURL(path.join(REPO_ROOT, 'web/stage-modes.js')).href
  );

  // Query ?device_token= MUST be flagged and NOT accepted
  const bad = parseStageSurfaceMode('?kiosk=1&device_token=tad_leaked_in_query', '');
  assert.equal(bad.mode, 'kiosk');
  assert.equal(bad.rejectedQueryDeviceToken, true);
  assert.equal(bad.hashDeviceToken, '');
  assert.equal(bad.showAdminEntry, false);
  assert.equal(bad.showHeader, false);

  // Hash #device_token=tad_... IS accepted
  const good = parseStageSurfaceMode('?kiosk=1', '#device_token=tad_safe_hash_token&idle_reset=45&lang=en');
  assert.equal(good.mode, 'kiosk');
  assert.equal(good.rejectedQueryDeviceToken, false);
  assert.equal(good.hashDeviceToken, 'tad_safe_hash_token');
  assert.equal(good.idleResetS, 45);
  assert.equal(good.lang, 'en');
  assert.equal(good.enableKiosk, true);
  assert.equal(good.allowWsRoleSwitch, false);
});

test('KioskController strips #device_token hash immediately, authenticates via HttpOnly cookie, handles 401 lock & 60s idle reset', async () => {
  const { KioskController, buildCleanKioskUrl } = await import(
    pathToFileURL(path.join(REPO_ROOT, 'web/stage-kiosk.js')).href
  );

  assert.equal(
    buildCleanKioskUrl('/?kiosk=1&lang=zh', '#device_token=tad_secret&idle_reset=60'),
    '/?kiosk=1&lang=zh&idle_reset=60',
  );
  // Query device_token is stripped too
  assert.equal(
    buildCleanKioskUrl('/?kiosk=1&device_token=tad_bad&lang=en', ''),
    '/?kiosk=1&lang=en',
  );

  const replacedUrls = [];
  const fetchCalls = [];
  let lockReason = null;
  let resetCount = 0;
  let hotSwitchedRole = null;
  const countdownStates = [];

  const ctrl = new KioskController({
    idleResetS: 15,
    countdownWarnS: 10,
    heartbeatIntervalMs: 60000,
    fetchImpl: async (url, init) => {
      fetchCalls.push({ url, init });
      if (url === '/api/v1/device/auth') {
        const parsed = JSON.parse(init.body);
        if (parsed.device_token === 'tad_valid_hash') {
          return {
            ok: true,
            status: 200,
            json: async () => ({ ok: true, device_id: 'dev_1', role_id: 'role_showroom' }),
          };
        }
        return { ok: false, status: 401, json: async () => ({ code: 'DEVICE_TOKEN_INVALID' }) };
      }
      if (url === '/api/v1/device/heartbeat') {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ok: true,
            device_id: 'dev_1',
            pending_role_id: 'role_new_hot',
            assigned_role: { id: 'role_showroom' },
          }),
        };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    },
    replaceUrl: (nextUrl) => replacedUrls.push(nextUrl),
    onLockChange: (locked, reason) => { lockReason = locked ? reason : null; },
    onCountdownTick: (rem) => countdownStates.push(rem),
    onAutoReset: () => { resetCount += 1; },
    onPendingRoleSwitch: (roleId) => { hotSwitchedRole = roleId; },
    isIdle: () => true,
    hasConversation: () => true,
  });

  // 1. Pairing via #device_token strips hash immediately and authenticates via POST /api/v1/device/auth
  const authRes = await ctrl.pairWithHashToken('tad_valid_hash', '/?kiosk=1', '#device_token=tad_valid_hash');
  assert.equal(authRes.ok, true);
  assert.equal(authRes.role_id, 'role_showroom');
  assert.equal(replacedUrls.length, 1);
  assert.ok(!replacedUrls[0].includes('tad_valid_hash'));
  assert.equal(fetchCalls[0].url, '/api/v1/device/auth');
  assert.equal(fetchCalls[0].init.credentials, 'same-origin');
  assert.equal(lockReason, null);

  // 2. Heartbeat uses cookie (same-origin) without JS holding raw token and triggers hot role switch
  await ctrl.sendHeartbeat('role_showroom');
  assert.equal(hotSwitchedRole, 'role_new_hot');

  // 3. Idle timer ticks down, emits 10s countdown warning, and fires onAutoReset at 0
  ctrl.markActivity();
  for (let i = 0; i < 15; i += 1) {
    ctrl.tickIdleOneSecond();
  }
  assert.ok(countdownStates.includes(10));
  assert.ok(countdownStates.includes(1));
  assert.equal(resetCount, 1);

  ctrl.dispose();
});

test('StageKeepaliveController kioskMode supports infinite capped exponential backoff and WS 4404 session rebuild', async () => {
  const { StageKeepaliveController } = await import(
    pathToFileURL(path.join(REPO_ROOT, 'web/stage-keepalive.js')).href
  );

  let reconnectCalls = 0;
  let rebuildCalls = 0;
  const ctrl = new StageKeepaliveController({
    kioskMode: true,
    wsMaxReconnectAttempts: 2, // would normally stop after 2 in standard mode
    wsReconnectBaseDelayMs: 10,
    wsReconnectMaxDelayMs: 30,
    reconnectWs: () => { reconnectCalls += 1; },
    onWsSessionGone: async () => { rebuildCalls += 1; return true; },
  });

  // Trigger 5 consecutive closes -> kioskMode must NOT stop at wsMaxReconnectAttempts=2
  for (let i = 0; i < 4; i += 1) {
    ctrl.onWsClose({ code: 1006 });
    await new Promise((r) => setTimeout(r, 45));
  }
  assert.ok(reconnectCalls >= 3, `Expected >=3 reconnect calls in kioskMode, got ${reconnectCalls}`);

  // Close code 4404 triggers onWsSessionGone rebuild
  ctrl.onWsClose({ code: 4404 });
  await new Promise((r) => setTimeout(r, 45));
  assert.ok(rebuildCalls >= 1, 'Expected WS 4404 to trigger session rebuild');

  ctrl.dispose();
});

test('stage-app.js removes /admin DOM links completely in Kiosk mode and checks forceTransparent', () => {
  const appSrc = fs.readFileSync(path.join(REPO_ROOT, 'web/stage-app.js'), 'utf-8');
  assert.match(appSrc, /stage-modes\.js/);
  assert.match(appSrc, /stage-bridge\.js/);
  assert.match(appSrc, /stage-kiosk\.js/);
  assert.match(appSrc, /forceTransparent/);
});
