import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import zlib from 'node:zlib';
import {
  AVATAR_SCENE_META,
  AVATAR_SCENE_ORDER,
  buildAvatarSelectOptionsHtml,
  buildCurlHeartbeat,
  buildKbSelectOptionsHtml,
  buildRoleSelectOptionsHtml,
  buildVoiceSelectOptionsHtml,
  cleanupAdminSessions,
  closeAdminSession,
  computeAvatarBakeViewModel,
  computeAvatarFacetCounts,
  createApiClient,
  escapeHtml,
  extractManifestFromZipBytes,
  filterAvatars,
  formatAvatarMediaSpec,
  formatBytes,
  formatLightboxTime,
  getAvatarDisplayName,
  getAvatarPosterUrl,
  getAvatarScene,
  getAvatarSceneLabel,
  parseTalkAliveManifestPreview,
  readManifestFromZipFile,
  getAvatarShowcaseClips,
  getAvatarStyleKind,
  getAvatarTag,
  getEmotionProfileLabel,
  getVoiceDisplayLabel,
  hasAvatarShowcaseClips,
  isAvatarGreenScreen,
  isAvatarSelectable,
  listAdminSessions,
  parseApiError,
  resolveActiveKnowledgePlugin,
} from '../web/admin/api.js';
import { DICT, getLang, setLang, t } from '../web/admin/i18n.js';
import {
  buildPageNumbers,
  clampPage,
  paginateItems,
  renderPaginationHtml,
  shouldShowTableChrome,
} from '../web/admin/pagination.js';
import {
  BUILTIN_SEED_EN_MAP,
  formatIdleDuration,
  formatModelConfigDisplayName,
  localizeSeedText,
} from '../web/admin/views/shared.js';

test('escapeHtml neutralizes XSS vectors completely', () => {
  const dirty = '<script>alert("xss")</script><img src=x onerror=\'boom()\'>&';
  const clean = escapeHtml(dirty);
  assert.equal(clean.includes('<'), false);
  assert.equal(clean.includes('>'), false);
  assert.equal(clean.includes('"'), false);
  assert.equal(clean.includes("'"), false);
  assert.match(clean, /&lt;script&gt;/);
  assert.match(clean, /&amp;$/);
});

test('i18n defaults to zh, drops account login keys, and switches cleanly between zh and en', () => {
  const mem = new Map();
  const storage = {
    getItem: (k) => (mem.has(k) ? mem.get(k) : null),
    setItem: (k, v) => mem.set(k, v),
  };
  assert.equal(getLang(storage), 'zh');
  assert.equal(t('navRoles', 'zh'), '角色管理');
  assert.equal(t('navRoles', 'en'), 'Roles');
  assert.equal(setLang('en', storage), 'en');
  assert.equal(getLang(storage), 'en');

  for (const removed of ['logout', 'setupTitle', 'setupSub', 'loginTitle', 'loginSub', 'username', 'password', 'loginBtn', 'setupBtn']) {
    assert.equal(removed in DICT.zh, false, `Unexpected legacy auth key in zh: ${removed}`);
    assert.equal(removed in DICT.en, false, `Unexpected legacy auth key in en: ${removed}`);
  }
  assert.ok('tokenPromptTitle' in DICT.zh && 'tokenPromptTitle' in DICT.en);

  for (const key of Object.keys(DICT.zh)) {
    assert.ok(key in DICT.en, `Missing English translation key: ${key}`);
    assert.equal(/livetalking/i.test(DICT.zh[key]), false, `Unexpected LiveTalking in zh.${key}`);
    assert.equal(/livetalking/i.test(DICT.en[key]), false, `Unexpected LiveTalking in en.${key}`);
  }
});

test('createApiClient attaches X-Admin-Token without CSRF and triggers onUnauthorized on 401', async () => {
  const seen = [];
  let unauthCalled = 0;

  const client = createApiClient({
    fetchImpl: async (url, opts) => {
      seen.push({
        url,
        method: opts.method,
        csrf: opts.headers.get('X-CSRF-Token'),
        token: opts.headers.get('X-Admin-Token'),
        body: opts.body,
      });
      if (url === '/ok') {
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      if (url === '/unauth') {
        return new Response(JSON.stringify({ code: 'ADMIN_TOKEN_REQUIRED', message: 'token required' }), { status: 401 });
      }
      return new Response('{}', { status: 200 });
    },
    onUnauthorized: () => { unauthCalled += 1; },
  });

  assert.equal('setCsrfToken' in client, false);
  assert.equal('getCsrfToken' in client, false);

  client.setAdminToken('ta-tok-123');
  const ok = await client.post('/ok', { name: 'Demo' });
  assert.equal(ok.ok, true);
  assert.equal(seen[0].csrf, null);
  assert.equal(seen[0].token, 'ta-tok-123');
  assert.equal(seen[0].method, 'POST');

  await client.get('/ok');
  assert.equal(seen[1].token, 'ta-tok-123');

  await assert.rejects(() => client.get('/unauth'), (err) => err.code === 'ADMIN_TOKEN_REQUIRED');
  assert.equal(unauthCalled, 1);

  await assert.rejects(() => client.get('/unauth', { skipAuthRedirect: true }), (err) => err.code === 'ADMIN_TOKEN_REQUIRED');
  assert.equal(unauthCalled, 1);
});

test('format helpers and parseApiError handle structured and missing payloads', () => {
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(2048), '2.0 KiB');
  assert.equal(formatBytes(2 * 1024 * 1024), '2.00 MiB');

  const e1 = parseApiError(422, { code: 'INVALID_FILENAME', message: 'bad name' });
  assert.deepEqual(e1, { status: 422, code: 'INVALID_FILENAME', message: 'bad name' });

  const e2 = parseApiError(500, null);
  assert.equal(e2.code, 'HTTP_500');

  const curl = buildCurlHeartbeat('http://127.0.0.1:8000', 'tad_abc123', 'role_default');
  assert.match(curl, /Authorization: Bearer tad_abc123/);
  assert.match(curl, /\/api\/v1\/device\/heartbeat/);
  assert.match(curl, /role_default/);
});

test('favicon assets and html links use approved Plan B 5-bar T logo and server drops legacy serif T', () => {
  const faviconSvg = fs.readFileSync(new URL('../web/admin/favicon.svg', import.meta.url), 'utf8');
  assert.match(faviconSvg, /viewBox="0 0 64 64"/);
  assert.match(faviconSvg, /rx="16"/);
  assert.match(faviconSvg, /fill="#000000"/);
  assert.match(faviconSvg, /fill="#FFFFFF"/);
  assert.equal((faviconSvg.match(/<rect\b/g) || []).length, 6, 'Expected 1 rounded square + 5 waveform bars');

  const logoPngPath = new URL('../web/admin/talkalive-logo-512.png', import.meta.url);
  assert.ok(fs.existsSync(logoPngPath) && fs.statSync(logoPngPath).size > 1000, 'talkalive-logo-512.png must exist');

  const adminHtml = fs.readFileSync(new URL('../web/admin/index.html', import.meta.url), 'utf8');
  const testHtml = fs.readFileSync(new URL('../web/index.html', import.meta.url), 'utf8');
  for (const [label, html] of [['web/admin/index.html', adminHtml], ['web/index.html', testHtml]]) {
    const head = html.match(/<head[\s\S]*?<\/head>/i)?.[0] || '';
    assert.ok(head.includes('<link rel="icon" type="image/svg+xml" href="/admin/static/favicon.svg?v=43" />'), `${label} missing Plan B favicon link v=43`);
    assert.ok(head.includes('<link rel="apple-touch-icon" sizes="180x180" href="/admin/static/apple-touch-icon-180.png" />'), `${label} missing apple-touch-icon link`);
  }

  const serverPy = fs.readFileSync(new URL('../runtime/server.py', import.meta.url), 'utf8');
  assert.equal(serverPy.includes('Georgia,serif'), false, 'Legacy serif T favicon must be removed from runtime/server.py');
  assert.match(serverPy, /rx="16"\s+fill="#000000"/, 'Server /favicon.ico must use Plan B rounded black badge');
  assert.match(serverPy, /translate\(11\.5 11\.5\)\s+scale\(0\.64\)/, 'Server /favicon.ico must use Plan B 5-bar T mark');
});

test('admin and test page preserve core DOM hooks, include #devices in sidebar, and keep #settings route alive', () => {
  const adminHtml = fs.readFileSync(new URL('../web/admin/index.html', import.meta.url), 'utf8');
  for (const id of [
    'brandSub', 'runtimeModeBadge', 'runtimeModeText', 'navTestPage',
    'langZhBtn', 'langEnBtn', 'sidebarNav', 'navGroupWorkspace', 'navGroupIntegrations',
    'navRoles', 'navAvatars', 'navKb', 'navModels', 'navDevices',
    'viewRoot', 'modalRoot', 'toastRoot',
  ]) {
    assert.ok(adminHtml.includes(`id="${id}"`), `Missing admin DOM id: ${id}`);
  }
  for (const removedId of ['navVoices', 'navGroupSystem', 'navSettings', 'navGroupPlugins', 'navGroupResources']) {
    assert.equal(adminHtml.includes(`id="${removedId}"`), false, `Removed nav id must not exist in sidebar: ${removedId}`);
  }
  assert.equal(adminHtml.includes('data-view="voices"'), false, 'Voices nav button must be removed');
  assert.equal(adminHtml.includes('data-group="system"'), false, 'System nav group must be removed');
  assert.equal(adminHtml.includes('data-view="devices"'), true, 'Devices nav button must be restored in sidebar');
  assert.equal(adminHtml.includes('data-view="settings"'), false, 'Settings nav button must be removed');
  assert.equal((adminHtml.match(/class="nav-group"/g) || []).length, 2, 'Sidebar must have exactly 2 unique nav groups');
  assert.equal((adminHtml.match(/class="nav-item\b/g) || []).length, 5, 'Sidebar must have 5 nav items (including #devices)');
  assert.notEqual(t('navGroupIntegrations', 'zh'), t('navModels', 'zh'), 'Group label must not duplicate nav item label in zh');
  assert.notEqual(t('navGroupIntegrations', 'en'), t('navModels', 'en'), 'Group label must not duplicate nav item label in en');
  assert.equal(adminHtml.includes('class="topbar"'), false, 'Topbar must be removed in full-height sidebar layout');
  assert.match(adminHtml, /styles\.css\?v=43/);
  assert.match(adminHtml, /app\.js\?v=43/);

  const appJs = fs.readFileSync(new URL('../web/admin/app.js', import.meta.url), 'utf8');
  assert.match(appJs, /voices.*roles|clean === 'voices'/, 'Direct #voices route must redirect cleanly');
  assert.match(appJs, /clean === 'knowledge'/, '#knowledge route alias must redirect to #kb');
  assert.equal(appJs.includes('avatarPhase1Notice'), false, 'Top Phase 1 yellow banner must be removed from #avatars view');
  assert.ok(appJs.includes("else if (view === 'devices')"), 'Direct #devices route must stay handled');
  assert.ok(appJs.includes("else if (view === 'settings')"), 'Direct #settings route must stay handled');
  assert.equal(appJs.includes('navGroupSystem'), false, 'app.js must drop removed navGroupSystem reference');
  assert.equal(appJs.includes('navDevices'), true, 'app.js must bind restored navDevices');
  assert.equal(appJs.includes('navSettings'), false, 'app.js must drop removed navSettings reference');

  const settingsStart = appJs.indexOf('async function renderSettings()');
  const settingsEnd = appJs.indexOf('// ── Optional Single-Token Modal', settingsStart);
  assert.ok(settingsStart > 0 && settingsEnd > settingsStart, 'Could not locate renderSettings block');
  const settingsSrc = appJs.slice(settingsStart, settingsEnd);
  assert.equal(settingsSrc.includes('/api/v1/admin/migrations'), false, 'renderSettings must not fetch migrations UI data');
  assert.equal(settingsSrc.includes('migDetails'), false, 'renderSettings must not render migrations details block');
  assert.equal(settingsSrc.includes('数据库迁移'), false, 'renderSettings must not render migrations heading');
  assert.equal(settingsSrc.includes("idPrefix: 'mig'"), false, 'renderSettings must not render migrations pagination');
  assert.ok(settingsSrc.includes('id="settingsForm"'), 'Direct #settings route should still render basic settings form');

  const testHtml = fs.readFileSync(new URL('../web/index.html', import.meta.url), 'utf8');
  for (const id of [
    'noKeyBanner', 'noKeyText', 'noKeyAdminLink', 'rehearsalBannerBtn',
    'studioAdminLink', 'avatarVideo', 'avatarCanvas', 'chatLog',
    'chatInput', 'sendBtn', 'interruptBtn', 'micBtn', 'newChatBtn',
  ]) {
    assert.ok(testHtml.includes(`id="${id}"`), `Missing test page DOM id: ${id}`);
  }
  for (const zombieId of ['roleSelectWrap', 'avatarSelectWrap', 'backendSelect', 'ttsSelect', 'settingsBtn', 'settingsModal']) {
    assert.equal(testHtml.includes(`id="${zombieId}"`), false, `Zombie control must be removed from web/index.html: ${zombieId}`);
  }
  assert.equal(testHtml.includes('点击右上角「LLM 设置」'), false);
  assert.equal(testHtml.includes('Open "LLM Settings" in the top-right corner'), false);
  assert.ok(testHtml.includes('href="/admin#models/llm"'));
  assert.ok(testHtml.includes('<script type="module" src="./stage-app.js?v=43"></script>'));
});

test('pagination helpers clamp pages, slice arrays, build page numbers, and render standard bar', () => {
  assert.equal(clampPage(1, 0, 10), 1);
  assert.equal(clampPage(0, 25, 10), 1);
  assert.equal(clampPage(3, 25, 10), 3);
  // Deletion empties page 3 -> automatically step back to page 2
  assert.equal(clampPage(3, 20, 10), 2);
  assert.equal(clampPage(5, 25, 20), 2);

  const items = Array.from({ length: 23 }, (_, i) => `item-${i + 1}`);
  const p2 = paginateItems(items, 2, 10);
  assert.equal(p2.page, 2);
  assert.equal(p2.total, 23);
  assert.equal(p2.totalPages, 3);
  assert.equal(p2.start, 11);
  assert.equal(p2.end, 20);
  assert.deepEqual(p2.items, items.slice(10, 20));

  const p3 = paginateItems(items, 99, 10);
  assert.equal(p3.page, 3);
  assert.deepEqual(p3.items, ['item-21', 'item-22', 'item-23']);

  assert.deepEqual(buildPageNumbers(1, 1), [1]);
  assert.deepEqual(buildPageNumbers(2, 5), [1, 2, 3, 4, 5]);
  const longPages = buildPageNumbers(6, 12);
  assert.equal(longPages[0], 1);
  assert.equal(longPages[longPages.length - 1], 12);
  assert.ok(longPages.includes(6));
  assert.ok(longPages.includes('...'));

  const htmlZh = renderPaginationHtml(p2, { idPrefix: 'mc', lang: 'zh' });
  assert.match(htmlZh, /共 23 条/);
  for (const size of ['10', '20', '50']) {
    assert.match(htmlZh, new RegExp(`value="${size}"`));
  }
  assert.match(htmlZh, /上一页/);
  assert.match(htmlZh, /下一页/);
  assert.match(htmlZh, /data-pg-page="2"[^>]*aria-current="page"/);

  const htmlEn = renderPaginationHtml(paginateItems([], 1, 10), { idPrefix: 'dev', lang: 'en' });
  assert.match(htmlEn, /Total 0/);
  assert.match(htmlEn, /Prev/);
  assert.match(htmlEn, /Next/);
});

test('admin and test console implement Pure Light Precision tokens, full-width main area, frameless avatars, and streamlined models hub', () => {
  const adminCss = fs.readFileSync(new URL('../web/admin/styles.css', import.meta.url), 'utf8');
  const testCss = fs.readFileSync(new URL('../web/test-page.css', import.meta.url), 'utf8');
  const modelsJs = fs.readFileSync(new URL('../web/admin/models.js', import.meta.url), 'utf8');
  const wbJs = fs.readFileSync(new URL('../web/admin/role-workbench.js', import.meta.url), 'utf8');
  const appJs = fs.readFileSync(new URL('../web/admin/app.js', import.meta.url), 'utf8');
  const rolesJs = fs.readFileSync(new URL('../web/admin/views/roles.js', import.meta.url), 'utf8');
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  const kbJs = fs.readFileSync(new URL('../web/admin/views/kb.js', import.meta.url), 'utf8');
  const devicesJs = fs.readFileSync(new URL('../web/admin/views/devices.js', import.meta.url), 'utf8');
  const sharedJs = fs.readFileSync(new URL('../web/admin/views/shared.js', import.meta.url), 'utf8');
  const stageAppJs = fs.readFileSync(new URL('../web/stage-app.js', import.meta.url), 'utf8');
  const testHtml = fs.readFileSync(new URL('../web/index.html', import.meta.url), 'utf8');

  // Cache-busting ?v=43 consistency across web/admin/*, web/admin/views/*, web/stage-app.js, and web/index.html
  const lbJs = fs.readFileSync(new URL('../web/admin/views/avatar-demo-lightbox.js', import.meta.url), 'utf8');
  assert.match(appJs, /api\.js\?v=43/);
  assert.match(appJs, /i18n\.js\?v=43/);
  assert.match(appJs, /models\.js\?v=43/);
  assert.match(appJs, /role-workbench\.js\?v=43/);
  assert.match(appJs, /views\/roles\.js\?v=43/);
  assert.match(appJs, /views\/avatars\.js\?v=43/);
  assert.match(appJs, /views\/kb\.js\?v=43/);
  assert.match(appJs, /views\/devices\.js\?v=43/);
  assert.match(avatarsJs, /background-editor\.js\?v=43/);
  assert.match(avatarsJs, /avatar-demo-lightbox\.js\?v=43/);
  assert.match(lbJs, /api\.js\?v=43/);
  assert.match(lbJs, /i18n\.js\?v=43/);
  assert.match(lbJs, /chroma-key\.js\?v=43/);
  assert.match(lbJs, /bg-carousel\.js\?v=43/);
  assert.match(modelsJs, /api\.js\?v=43/);
  assert.match(modelsJs, /i18n\.js\?v=43/);
  assert.match(modelsJs, /pagination\.js\?v=43/);
  assert.match(wbJs, /api\.js\?v=43/);
  assert.match(wbJs, /i18n\.js\?v=43/);
  assert.match(testHtml, /test-page\.css\?v=43/);
  assert.match(testHtml, /favicon\.svg\?v=43/);
  assert.match(testHtml, /stage-app\.js\?v=43/);
  assert.match(stageAppJs, /api\.js\?v=43/);
  assert.match(stageAppJs, /chroma-key\.js\?v=43/);
  assert.match(stageAppJs, /bg-carousel\.js\?v=43/);
  assert.match(stageAppJs, /webrtc-client\.js\?v=43/);
  assert.match(stageAppJs, /stage-keepalive\.js\?v=43/);
  for (const staleVer of ['?v=42', '?v=41', '?v=35', '?v=34', '?v=33', '?v=32', '?v=31', '?v=30', '?v=29', '?v=22', '?v=21', '?v=20', '?v=19', '?v=18', '?v=16']) {
    for (const [label, src] of [
      ['app.js', appJs], ['roles.js', rolesJs], ['avatars.js', avatarsJs],
      ['avatar-demo-lightbox.js', lbJs],
      ['kb.js', kbJs], ['devices.js', devicesJs], ['shared.js', sharedJs],
      ['models.js', modelsJs], ['role-workbench.js', wbJs],
      ['stage-app.js', stageAppJs], ['web/index.html', testHtml],
    ]) {
      assert.equal(src.includes(staleVer), false, `Stale ${staleVer} must not remain in ${label}`);
    }
  }

  // Viewport-locked sidebar + independent scrollable main area
  assert.match(adminCss, /\.studio-shell\s*\{[\s\S]*?height:\s*100vh/, 'Shell must lock height: 100vh');
  assert.match(adminCss, /\.studio-shell\s*\{[\s\S]*?overflow:\s*hidden/, 'Shell must lock overflow: hidden');
  assert.match(adminCss, /\.main-area\s*\{[\s\S]*?overflow-y:\s*auto/, 'Main stage must scroll independently');

  // Refined global form controls (select chevron, textarea resize: none)
  assert.match(adminCss, /\.select\s*\{[\s\S]*?appearance:\s*none/, 'Select must remove native appearance');
  assert.match(adminCss, /height:\s*38px/, 'Select controls must use 38px height');
  assert.match(adminCss, /\.textarea\s*\{[\s\S]*?resize:\s*none/, 'Textarea must disable resize handle');
  assert.match(adminCss, /\.textarea\s*\{[\s\S]*?min-height:\s*168px/, 'Textarea must use 168px min-height');

  // Direction B core tokens (Pure Light Precision) + full-width main stage
  assert.equal(adminCss.includes('#f6f7fb'), false, 'Legacy grey canvas #f6f7fb must be removed');
  assert.equal(adminCss.includes('#4f46e5'), false, 'Legacy indigo accent #4f46e5 must be removed');
  assert.equal(adminCss.includes('radial-gradient'), false, 'Background gradient glows must be removed');
  assert.match(adminCss, /grid-template-columns:\s*236px\s+minmax\(0,\s*1fr\)/, 'Shell must use 236px sidebar + main stage');
  assert.match(adminCss, /\.sidebar\s*\{[\s\S]*?background:\s*#F5F5F7/, 'Sidebar must use #F5F5F7');
  assert.match(adminCss, /\.main-area\s*\{[\s\S]*?max-width:\s*none/, 'Main stage must fill full width');
  assert.match(adminCss, /\.main-area\s*\{[\s\S]*?width:\s*100%/, 'Main stage must specify width: 100%');
  assert.equal(adminCss.includes('max-width: 1240px'), false, 'Old 1240px cap must be removed from .main-area');
  assert.match(adminCss, /\.main-area\s*\{[\s\S]*?padding:\s*28px\s+32px\s+48px/, 'Main stage padding required');
  assert.match(adminCss, /\.btn-primary\s*\{[\s\S]*?background:\s*#000000/, 'Primary button must use #000000');
  assert.match(adminCss, /border:\s*1\.5px\s+solid\s+#000000/, 'Precision black focus border required');

  // Role cards (136px left portrait, hairline border, no box shadow)
  assert.match(adminCss, /\.role-card-grid[\s\S]*?minmax\(430px,\s*1fr\)/, 'Role grid should use minmax(430px, 1fr)');
  assert.match(adminCss, /\.role-card\s*\{[\s\S]*?grid-template-columns:\s*136px\s+minmax\(0,\s*1fr\)/, 'Role card should use left 136px portrait + right text');
  assert.ok(rolesJs.includes('role-card-media'), 'Role card should render left media container');

  // 3:4 Portrait Gallery Avatars + static poster + 420px detail drawer (no bottom grey buttons)
  assert.match(adminCss, /\.avatar-card-grid[\s\S]*?repeat\(4,\s*minmax\(0,\s*1fr\)\)/, 'Avatar grid should use 4 columns on desktop');
  assert.match(adminCss, /\.avatar-card\s*\{[\s\S]*?border:\s*0/, 'Avatar card must be frameless without outer box border');
  assert.match(adminCss, /\.avatar-preview-wrap[\s\S]*?aspect-ratio:\s*3\s*\/\s*4/, 'Avatar gallery frames must use 3 / 4 portrait ratio');
  assert.match(adminCss, /object-position:\s*center\s+15%/, 'Avatar portraits must frame faces with center 15%');
  assert.match(adminCss, /\.avatar-drawer\s*\{[\s\S]*?width:\s*420px/, 'Avatar detail drawer must be 420px wide');
  assert.equal(avatarsJs.includes('class="avatar-card-foot"'), false, 'Bottom grey buttons must be removed from avatar gallery cards');
  assert.ok(avatarsJs.includes('avatar-drawer'), 'Avatars view must render slide-over detail drawer');
  assert.ok(avatarsJs.includes('getAvatarPosterUrl'), 'Avatars view must render static idle poster images');
  assert.ok(avatarsJs.includes('用此形象新建角色'), 'Avatar drawer must include create-role CTA');

  // Models & Plugins UX v2 (?v=32): 2-layer structure (6 user-friendly categories + single unified list) + 2-step wizard
  assert.equal(modelsJs.includes('models-slot-rail'), false, 'Vertical slot rail must be removed from #models');
  assert.equal(modelsJs.includes('active-engine-card'), false, 'Separate green active-engine-card must be removed in UX v2');
  assert.equal(modelsJs.includes('provider-grid'), false, 'Bottom adapter card wall must be removed in UX v2');
  assert.ok(modelsJs.includes('v2-slot-strip'), 'Models v2 must render 6-category switcher strip');
  assert.ok(modelsJs.includes('v2-slot-tab'), 'Models v2 must render 2-line category tabs');
  assert.ok(modelsJs.includes('v2-config-list'), 'Models v2 must render single unified My Connections list');
  assert.ok(modelsJs.includes('v2-quick-add-grid'), 'Models v2 must render quiet quick-add strip');
  assert.ok(modelsJs.includes('v2-vendor-grid'), 'Models v2 wizard Step 1 must render grouped vendor grid');
  assert.ok(modelsJs.includes('v2-all-adapters'), 'Models v2 wizard Step 1 must expose collapsible all protocol adapters');
  assert.ok(modelsJs.includes('v2-adv-details'), 'Models v2 wizard Step 2 must fold advanced parameters');
  assert.ok(modelsJs.includes('v2-wizard-steps'), 'Models v2 wizard must render 2-step indicator');
  assert.ok(modelsJs.includes('isHiddenSeedTemplate'), 'Models v2 must filter unconfigured mc_seed_* templates');
  assert.ok(modelsJs.includes('openDrawer'), 'Models v2 must reuse slide-over drawer');
  assert.equal(DICT.zh.slotLlm, '对话模型');
  assert.equal(DICT.zh.slotTts, '语音合成');
  assert.equal(DICT.zh.slotAsr, '语音识别');
  assert.equal(DICT.zh.slotLipsync, '口型驱动');
  assert.equal(DICT.zh.slotKnowledge, '知识库');
  assert.equal(DICT.zh.slotTools, '工具');
  assert.equal(DICT.zh.modelsDesc, '', 'modelsDesc must be empty in UX v2');
  assert.equal(DICT.en.modelsDesc, '', 'modelsDesc must be empty in UX v2 (en)');
  assert.equal(t('modelsDesc', 'zh'), '', 't(modelsDesc) must return empty string, not fallback key');
  assert.equal(t('modelsDesc', 'en'), '', 't(modelsDesc, en) must return empty string, not fallback key');
  assert.ok(modelsJs.includes('myConfigsTitle'), 'Models v2 must render My Connections title');
  assert.ok(modelsJs.includes('badgeInUse'), 'Models v2 must label active item with badgeInUse');
  assert.ok(modelsJs.includes('badgeDefaultSource'), 'Models v2 must label yaml/env default source gently');
  assert.ok(modelsJs.includes('wizardTestAndEnable'), 'Models v2 must offer Test & Enable primary CTA');
  assert.ok(modelsJs.includes('wizardOneClickEnable'), 'Models v2 must offer One-Click Enable for keyless/off');
  assert.ok(modelsJs.includes('wizardSaveOnly'), 'Models v2 must offer Save Only secondary action');
  assert.ok(modelsJs.includes('wizardStillSaveOnly'), 'Models v2 must switch secondary action to Save Anyway after probe failure');
  assert.ok(modelsJs.includes('modelsMemoryNote'), 'Models v2 must show bottom memory-key reassurance');
  assert.ok(modelsJs.includes('id="mcSearchInput"'), 'Models v2 must keep conditional search input');
  assert.ok(modelsJs.includes('shouldShowTableChrome'), 'Models v2 must gate pagination chrome by >= 10 count');
  assert.equal(shouldShowTableChrome(0), false);
  assert.equal(shouldShowTableChrome(2), false);
  assert.equal(shouldShowTableChrome(9), false);
  assert.equal(shouldShowTableChrome(10), true);
  assert.equal(shouldShowTableChrome(25), true);
  assert.ok(modelsJs.includes('data-v2-menu='), 'Models v2 row actions must collapse secondary actions into ... menu');
  assert.ok(modelsJs.includes('paginateItems'), 'Models v2 list must support pagination when >= 10');
  assert.ok(modelsJs.includes('renderPaginationHtml'), 'Models v2 list must render pagination bar when >= 10');
  assert.equal(modelsJs.includes('CORE SLOTS'), false, 'Uppercase wide eyebrow label must be removed');
  assert.equal(modelsJs.includes('custom_headers'), false, 'Unsupported custom_headers must not be sent in MVP');
  assert.equal(adminCss.includes('position: sticky;\n  right: 0;'), false, 'Sticky overlapping last column must be removed');
  assert.match(adminCss, /\.v2-slot-strip\s*\{/);
  assert.match(adminCss, /\.v2-config-list\s*\{/);
  assert.match(adminCss, /\.v2-vendor-grid\s*\{/);
  assert.match(adminCss, /\.v2-adv-details\s*\{/);
  assert.match(adminCss, /\.drawer-panel\s*\{/);

  // Pagination wired across #kb and #devices (migrations table removed from UI)
  assert.ok(kbJs.includes("idPrefix: 'kbList'"), 'KB local list table must wire pagination');
  assert.ok(kbJs.includes("idPrefix: 'kbDoc'"), 'KB documents table must wire pagination');
  assert.ok(kbJs.includes("idPrefix: 'kbRf'"), 'KB RAGFlow datasets table must wire pagination');
  assert.ok(devicesJs.includes("idPrefix: 'dev'"), 'Devices table must wire pagination');
  assert.equal(appJs.includes("idPrefix: 'mig'"), false, 'Settings migrations table pagination must be removed');

  // Unified pure white test console (/): no top grey strip, clickable mode popover, large stage, welcome cards, floating composer
  assert.equal(testCss.includes('#f6f7fb'), false, 'Test console legacy grey canvas must be removed');
  assert.equal(testCss.includes('#4f46e5'), false, 'Test console legacy indigo accent must be removed');
  assert.equal(testCss.includes('radial-gradient'), false, 'Test console gradient glow must be removed');
  assert.match(testCss, /\.test-header\s*\{[\s\S]*?height:\s*52px/, 'Test console header must be 52px single-line hairline');
  assert.equal(testHtml.includes('class="nokey-banner'), false, 'Full-width top grey warning banner must be removed from /');
  assert.ok(testHtml.includes('id="modePopover"'), 'Mode badge must open clickable popover');
  assert.ok(testHtml.includes('id="welcomeStage"'), 'Right panel must include centered welcome prompt stage');
  assert.equal((testHtml.match(/class="prompt-card(?:\s|")/g) || []).length, 3, 'Welcome stage must show 3 clickable prompt cards');
  assert.ok(testHtml.includes('id="stageNameplate"'), 'Stage must include bottom-left frosted nameplate');
  assert.equal(testHtml.includes('id="rehearsalInlineBtn"'), false, 'Duplicate inline rehearsal button must be removed');
  assert.equal(testHtml.includes('>ASR 已关闭<'), false, 'Hardcoded ASR off grey text block must be removed');
  assert.match(testCss, /\.studio-admin-btn|\.hdr-btn-secondary/, 'Admin link must use secondary outlined button');
  assert.match(testCss, /\.workspace\s*\{[\s\S]*?max-width:\s*1180px/, 'Workspace stage must center within 1180px');
  assert.match(testCss, /\.stage-frame\s*\{[\s\S]*?border-radius:\s*20px/, 'Stage portrait must use 20px border radius');
  assert.match(testCss, /\.chat-footer\s*\{[\s\S]*?border-radius:\s*16px/, 'Composer must use floating 16px capsule');
});

test('roles list hosts hero banner and strictly 3 kv items while role workbench uses single white card, 50/50 left-label grid, and capability-driven voice clone modal', () => {
  const rolesSrc = fs.readFileSync(new URL('../web/admin/views/roles.js', import.meta.url), 'utf8');
  const wbJs = fs.readFileSync(new URL('../web/admin/role-workbench.js', import.meta.url), 'utf8');
  const adminCss = fs.readFileSync(new URL('../web/admin/styles.css', import.meta.url), 'utf8');

  assert.ok(rolesSrc.includes('data-role-banner'), 'Roles list must include data-role-banner container');
  assert.ok(rolesSrc.includes('data-role-banner-img'), 'Roles list must include role-banner img hook');
  assert.ok(rolesSrc.includes('/admin/static/role-banner.png?v=43'), 'Roles list banner must target /admin/static/role-banner.png?v=43');
  assert.ok(rolesSrc.includes('id="newRoleBtn"'), 'Roles list must include + New Role button');

  // Role card strictly 3 items: 数字人形象 / 音色 / 知识库 (NO 模型链路)
  assert.equal((rolesSrc.match(/class="role-kv-item"/g) || []).length, 3, 'Role card must render strictly 3 kv items');
  assert.equal(rolesSrc.includes('roleModelOverride'), false, 'Role card must drop 模型链路 field');
  assert.equal(rolesSrc.includes('模型链路'), false, 'Role card must not show 模型链路 text');
  assert.match(adminCss, /\.role-kv-grid\s*\{[\s\S]*?repeat\(3,\s*minmax\(0,\s*1fr\)\)/, 'Role card kv grid must use 3 balanced columns');

  // Role workbench: single white rounded card + header divider + 50/50 left-label right-control grid
  assert.equal(wbJs.includes('data-role-banner'), false, 'Role workbench must not render large hero banner');
  assert.equal(wbJs.includes('data-role-banner-img'), false, 'Role workbench must not render large banner img');
  assert.equal(wbJs.includes('role-banner.png'), false, 'Role workbench must not reference role-banner.png');
  assert.ok(wbJs.includes('class="wb-card"'), 'Role workbench must render single white rounded card');
  assert.match(adminCss, /\.wb-card\s*\{[\s\S]*?border-radius:\s*16px/, 'Workbench card must use 16px radius');
  assert.match(adminCss, /\.wb-card\s*\{[\s\S]*?background:\s*#FFFFFF/, 'Workbench card must use #FFFFFF background');
  assert.match(adminCss, /\.wb-card\s*\{[\s\S]*?border:\s*1px\s+solid\s+#E5E5EA/, 'Workbench card must use hairline #E5E5EA border');
  assert.match(adminCss, /\.wb-card\s*\{[\s\S]*?width:\s*100%/, 'Workbench card must fill full width');
  assert.match(adminCss, /\.wb-card-head\s*\{[\s\S]*?border-bottom:\s*1px\s+solid\s+#ECECEF/, 'Workbench card header must use #ECECEF divider');
  assert.match(adminCss, /\.wb-grid\s*\{[\s\S]*?grid-template-columns:\s*minmax\(0,\s*1fr\)\s+minmax\(0,\s*1fr\)/, 'Workbench form must use 50/50 dual columns');
  assert.match(adminCss, /@media\s*\(max-width:\s*1024px\)/, 'Workbench grid must collapse to single column under 1024px');
  assert.match(adminCss, /\.wb-form-row\s*\{[\s\S]*?grid-template-columns:\s*(?:74|76|80|82|84)px\s+minmax\(0,\s*1fr\)/, 'Workbench rows must use fixed left-label right-control alignment');

  assert.ok(wbJs.includes('id="wbBackBtn"'), 'Role workbench must include close/back button');
  assert.ok(wbJs.includes('id="wbHeaderAvatar"'), 'Role workbench must include compact 36x36 header avatar');
  assert.ok(wbJs.includes('id="wbHeaderName"'), 'Role workbench must include live-synced header title');
  assert.ok(wbJs.includes('id="wbHeaderStatus"'), 'Role workbench must include live-synced header status badge');
  assert.ok(wbJs.includes('保存后新会话生效'), 'Role workbench header must show subtle save hint');
  assert.ok(wbJs.includes('id="wbRehearsalLink"'), 'Role workbench header must include rehearsal link');
  assert.ok(wbJs.includes('id="wbGoGalleryLink"'), 'Role workbench avatar picker must include gallery link');
  assert.ok(wbJs.includes('id="wbPromptCount"'), 'Role workbench prompt must include character counter');
  assert.match(wbJs, /MAX_PROMPT_LEN\s*=\s*3000/, 'Role workbench prompt max length must be 3000');
  assert.ok(wbJs.includes('/${MAX_PROMPT_LEN}'), 'Role workbench prompt counter must show N/3000');
  assert.ok(wbJs.includes('未启用知识库插件 · 去启用 →'), 'KB unenabled hint must be single concise line');
  assert.equal(wbJs.includes('当前未绑定知识库。'), false, 'Redundant empty grey KB placeholder box must be removed');
  assert.equal(wbJs.includes('wbKbNoneHint'), false, 'Redundant wbKbNoneHint grey box must be removed');
  assert.equal(wbJs.includes('wbVoiceLinkBox'), false, 'Old nested grey voice card should be flattened into row');
  assert.match(adminCss, /\.wb-avatar-stage\s*\{[\s\S]*?aspect-ratio:\s*3\s*\/\s*4/, 'Workbench avatar preview must stay 3:4 portrait');

  assert.match(adminCss, /\.wb-banner\s*\{[\s\S]*?height:\s*180px/, 'Role banner must be 180px tall');
  assert.match(adminCss, /\.wb-banner\s*\{[\s\S]*?border-radius:\s*16px/, 'Role banner must have 16px border radius');
  assert.match(adminCss, /\.wb-banner-img\s*\{[\s\S]*?object-fit:\s*contain/, 'Banner img must use object-fit: contain');
  assert.match(adminCss, /\.wb-banner-img\s*\{[\s\S]*?object-position:\s*right center/, 'Banner img must align right center');
  assert.match(adminCss, /\.wb-banner-img\[hidden\]\s*\{[\s\S]*?display:\s*none/, 'Hidden placeholder banner img must stay hidden');
  assert.match(adminCss, /\.wb-banner\.has-image\s*\{[\s\S]*?#CDCDCD[\s\S]*?#EAEAEA/, 'Banner gradient backing must remain #CDCDCD -> #EAEAEA');
  assert.ok(wbJs.includes('id="wbResetBtn"'), 'Role workbench must include Reset button');
  assert.ok(wbJs.includes('已重置'), 'Reset action must show Chinese reset toast');
  assert.equal(/<video[^>]*\bcontrols\b/.test(wbJs), false, 'Native <video controls> bar must be removed');
  assert.equal(wbJs.includes('<details class="card wb-advanced"'), false, 'Engine chain must be visible directly, not collapsed in <details>');
  assert.ok(wbJs.includes('id="wbPreviewMotionBtn"'));
  assert.ok(wbJs.includes('class="toggle-switch"'));

  for (const name of ['asr_config_id', 'llm_config_id', 'lipsync_config_id', 'tts_config_id']) {
    assert.ok(wbJs.includes(name), `Role workbench missing engine field: ${name}`);
  }
  assert.ok(wbJs.includes("'wbTtsConfigSel'"), 'Missing TTS instance selector');
  assert.ok(wbJs.includes('id="wbVoiceSel"'), 'Missing linked voice selector');
  assert.ok(wbJs.includes('id="wbPreviewVoiceBtn"'), 'Missing voice preview button');
  for (const preset of ['alloy', 'echo', 'fable', 'onyx', 'nova', 'shimmer']) {
    assert.ok(wbJs.includes(`'${preset}'`), `Missing built-in OpenAI TTS voice option: ${preset}`);
  }

  // Capability-driven voice clone button & modal (NO hardcoded f5_tts / qwen3_tts checks)
  assert.ok(wbJs.includes('supports_voice_clone'), 'Role workbench must read supports_voice_clone capability flag');
  assert.equal(/activeTtsProvider\s*===\s*'f5_tts'/.test(wbJs), false, 'Role workbench must not hardcode f5_tts for clone gating');
  assert.equal(/activeTtsProvider\s*===\s*'qwen3_tts'/.test(wbJs), false, 'Role workbench must not hardcode qwen3_tts for clone gating');
  assert.ok(wbJs.includes('id="wbCloneVoiceBtn"'), 'Role workbench must render conditional + 克隆音色 button');
  assert.ok(wbJs.includes('id="wbDeleteVoiceBtn"'), 'Role workbench must render lightweight delete button for custom cloned voices');
  assert.ok(wbJs.includes('/api/v1/admin/voices/clone'), 'Clone modal must submit to POST /api/v1/admin/voices/clone');
  assert.ok(wbJs.includes('<audio controls'), 'Clone modal must include local audio preview player');
  assert.ok(wbJs.includes('建议 5–15 秒纯净人声干声'), 'Clone modal must guide clean dry voice upload');
  assert.ok(wbJs.includes('请确认已获得该声音的合法使用授权'), 'Clone modal must display authorization notice');
  assert.ok(wbJs.includes('id="wbKbTypeSel"'), 'Missing KB type selector');
  assert.ok(wbJs.includes('id="wbKbDropdown"'), 'Missing KB multi-select dropdown');
  assert.ok(wbJs.includes('models/knowledge'), 'Missing link to models/knowledge for RAGFlow setup');
});

test('resolveActiveKnowledgePlugin picks enabled local_docs or ragflow exclusively and ignores disabled/off entries', () => {
  assert.equal(resolveActiveKnowledgePlugin([]), null);
  assert.equal(
    resolveActiveKnowledgePlugin([
      { id: 'a', slot: 'knowledge', provider_id: 'local_docs', is_enabled: false },
      { id: 'b', slot: 'knowledge', provider_id: 'ragflow', is_enabled: false },
      { id: 'c', slot: 'knowledge', provider_id: 'off', is_enabled: true },
      { id: 'd', slot: 'llm', provider_id: 'openai_compat', is_enabled: true },
    ]),
    null
  );
  assert.equal(
    resolveActiveKnowledgePlugin([
      { id: 'k1', slot: 'knowledge', provider_id: 'local_docs', is_enabled: true, is_default: false },
      { id: 'k2', slot: 'knowledge', provider_id: 'ragflow', is_enabled: false, is_default: false },
    ])?.id,
    'k1'
  );
  assert.equal(
    resolveActiveKnowledgePlugin([
      { id: 'k1', slot: 'knowledge', provider_id: 'local_docs', is_enabled: true, is_default: false },
      { id: 'k2', slot: 'knowledge', provider_id: 'ragflow', is_enabled: true, is_default: true },
    ])?.id,
    'k2'
  );
});

test('knowledge view and role workbench follow single enabled knowledge plugin without inline connection forms', () => {
  const kbSrc = fs.readFileSync(new URL('../web/admin/views/kb.js', import.meta.url), 'utf8');
  const wbJs = fs.readFileSync(new URL('../web/admin/role-workbench.js', import.meta.url), 'utf8');

  // Connection config forms/switches MUST be completely removed from #kb
  assert.equal(kbSrc.includes('cfgRagflowBtn'), false, '#kb must not render RAGFlow config modal button');
  assert.equal(kbSrc.includes('ragflowForm'), false, '#kb must not include RAGFlow URL/Key config form');
  assert.equal(kbSrc.includes('data-kb-prov-use'), false, '#kb must not include engine enable/switch buttons');
  assert.equal(kbSrc.includes('/providers/knowledge/activate'), false, '#kb must not call provider activate endpoint');
  assert.equal(kbSrc.includes('/knowledge/ragflow/test'), false, '#kb must not call RAGFlow connection test endpoint');
  assert.equal(kbSrc.includes('/api/v1/admin/providers'), false, '#kb must source active plugin from model-configs only');

  // Single-source linkage, Pure Light Precision split workspace & all 3 plugin states
  assert.ok(kbSrc.includes('/api/v1/admin/model-configs'), '#kb must fetch model-configs');
  assert.ok(kbSrc.includes('resolveActiveKnowledgePlugin'), '#kb must use shared plugin selector');
  assert.ok(kbSrc.includes('/api/v1/admin/knowledge/ragflow/datasets'), '#kb must fetch RAGFlow datasets when ragflow is active');
  assert.ok(kbSrc.includes('engine-strip'), '#kb must render 44px engine status strip');
  assert.ok(kbSrc.includes('kb-workspace'), '#kb must render split workspace when populated');
  assert.ok(kbSrc.includes('kb-list-pane'), '#kb must render left KB list pane');
  assert.ok(kbSrc.includes('kb-detail-pane'), '#kb must render right KB detail pane');
  assert.ok(kbSrc.includes('kb-nav-card'), '#kb must render KB navigation cards');
  assert.ok(kbSrc.includes('retrieval-bar'), '#kb must render inline retrieval test bar');
  assert.ok(kbSrc.includes('hit-list'), '#kb must expand retrieval hits inline');
  assert.equal(kbSrc.includes('kbSearchModalForm'), false, '#kb retrieval must expand inline instead of forcing modal');
  assert.ok(kbSrc.includes('ext-badge'), '#kb document rows must show file extension badges');
  assert.ok(kbSrc.includes('empty-panel'), '#kb empty/disabled states must render clean empty-panel');
  assert.ok(kbSrc.includes('shouldShowTableChrome'), '#kb must hide pagination/checkbox chrome under 10 rows');
  assert.ok(kbSrc.includes('id="goKbPluginsBtn"'), '#kb must keep redirect link to models/knowledge');
  assert.ok(kbSrc.includes('id="kbBatchBar"'), 'Local KB list must support conditional multi-select batch bar');
  assert.ok(kbSrc.includes('data-kb-batch="delete"'), 'Local KB list must support batch delete');
  assert.ok(kbSrc.includes('id="kbNewDocBtn"'), 'Document sub-view must include create document action');
  assert.ok(kbSrc.includes('id="kbOpenSearchBtn"'), 'Document workspace must provide retrieval test trigger');
  assert.ok(kbSrc.includes('id="kbDocSearch"'), 'Document workspace must keep doc search hook');
  assert.ok(kbSrc.includes('id="rfRefreshBtn"'), 'RAGFlow view must provide refresh button');
  assert.ok(kbSrc.includes('当前已启用 RAGFlow 插件，但暂未拉取到数据集，请前往「模型与插件 → 知识库」检查连接配置。'));
  assert.ok(kbSrc.includes('当前未启用任何知识库插件。请前往「模型与插件 → 知识库」启用本地知识库或 RAGFlow。'));

  // Role workbench sync
  assert.ok(wbJs.includes('resolveActiveKnowledgePlugin'), 'Role workbench must reuse resolveActiveKnowledgePlugin');
  assert.ok(wbJs.includes('id="wbKbPluginNotice"'), 'Role workbench must render plugin status hint container');
  assert.ok(wbJs.includes('去启用'), 'Role workbench must guide user to enable knowledge plugin when none active');
});

test('all 6 builtin avatar posters exist in web/admin/posters and display helpers hide raw internal IDs', () => {
  const manifestDirs = [
    'assets/demo-avatar',
    'assets/demo-avatar-male',
    'assets/demo-avatar-3d',
    'assets/demo-avatar-gflow-livestream',
    'assets/demo-avatar-qwen-livestream',
    'assets/demo-avatar-qwen-showroom',
  ];
  for (const dir of manifestDirs) {
    const manifest = JSON.parse(fs.readFileSync(new URL(`../${dir}/manifest.json`, import.meta.url), 'utf8'));
    const idleId = manifest.states.idle.avatar_id;
    const posterPath = new URL(`../web/admin/posters/${idleId}.jpg`, import.meta.url);
    assert.ok(fs.existsSync(posterPath), `Missing poster file: web/admin/posters/${idleId}.jpg`);
    const sz = fs.statSync(posterPath).size;
    assert.ok(sz > 5000 && sz < 400000, `Poster size out of expected HD JPEG range for ${idleId}: ${sz}`);
  }

  assert.equal(getAvatarDisplayName({ avatar_key: 'gflow-livestream', display_name: 'gflow_livestream_host_v2' }, 'zh'), '暖光桌播主播');
  assert.equal(getAvatarDisplayName({ avatar_key: 'qwen-livestream', display_name: 'qwen_livestream_host_v2' }, 'zh'), '美妆种草主播');
  assert.equal(getAvatarDisplayName({ avatar_key: 'qwen-showroom', display_name: 'qwen_showroom_presenter_v2' }, 'zh'), '白西装讲解员');
  assert.equal(getAvatarDisplayName({ avatar_key: 'female', display_name: '我的自定义主播' }, 'zh'), '我的自定义主播');
  assert.equal(getAvatarDisplayName({ avatar_key: 'stylized_3d', display_name: '3D 卡通形象' }, 'en'), 'Stylized 3D Host');
  assert.equal(getAvatarDisplayName({ avatar_key: 'female', display_name: '展厅女顾问' }, 'en'), 'Showroom Hostess');
  assert.equal(getAvatarDisplayName({ avatar_key: 'male', display_name: '展厅男顾问' }, 'en'), 'Showroom Host');
  assert.equal(getAvatarDisplayName({ avatar_key: 'qwen-showroom', display_name: '白西装讲解员' }, 'en'), 'White-Suit Presenter');
  assert.equal(getAvatarDisplayName({ avatar_key: 'gflow-livestream', display_name: '暖光桌播主播' }, 'en'), 'Warm Studio Host');
  assert.equal(getAvatarDisplayName({ avatar_key: 'qwen-livestream', display_name: '美妆种草主播' }, 'en'), 'Beauty Livestream Host');
  assert.equal(getAvatarTag({ avatar_key: 'gflow-livestream', avatar_style: 'realistic', state_count: 8 }, 'zh'), '写实 · 8 态');
  assert.equal(getAvatarTag({ avatar_key: 'stylized_3d', avatar_style: 'stylized_3d', state_count: 9 }, 'zh'), '3D · 9 态');
  assert.equal(getAvatarPosterUrl({ manifest: { states: { idle: { avatar_id: 'demo_idle' } } } }), '/admin/posters/demo_idle.jpg?v=43');
  assert.equal(getAvatarPosterUrl({ avatar_key: 'qwen-showroom' }), '/admin/posters/qwen_sr_idle.jpg?v=43');
  assert.equal(getAvatarPosterUrl({ avatar_key: 'custom_unknown', manifest: { states: { idle: { avatar_id: 'custom_idle' } } } }), '');
  assert.equal(getEmotionProfileLabel('demo_9state', 'zh'), '标准九态表情');
  assert.equal(getEmotionProfileLabel('demo_9state', 'en'), 'Standard 9-State');
  assert.equal(getVoiceDisplayLabel({ provider: 'edge_tts', provider_voice: 'zh-CN-XiaoxiaoNeural', display_name: '晓晓（中文女声 · 默认）' }, 'zh'), '晓晓 · 中文女声');
  assert.equal(getVoiceDisplayLabel({ provider: 'edge_tts', provider_voice: 'en-US-AriaNeural', display_name: 'Aria (English Female)' }, 'zh'), 'Aria · 英文女声');
  assert.equal(getVoiceDisplayLabel({ provider: 'kokoro_local', provider_voice: 'zf_001' }, 'zh'), 'Kokoro 暖声女声');
  assert.equal(getVoiceDisplayLabel({ provider: 'kokoro_local', provider_voice: 'zf_001' }, 'en'), 'Kokoro Warm Female');
});

test('p1_7 and item 11: effective runtime slots sync #models/#kb and clarify TTS-voice mismatch', () => {
  // resolveActiveKnowledgePlugin falls back to effective_runtime_slots when DB is empty
  const fromYaml = resolveActiveKnowledgePlugin([], {
    knowledge: { enabled: true, provider: 'local_docs', base_url: 'examples/knowledge', source: 'yaml' },
  });
  assert.equal(fromYaml?.provider_id, 'local_docs');
  assert.equal(fromYaml?.source, 'yaml');

  const offYaml = resolveActiveKnowledgePlugin([], {
    knowledge: { enabled: false, provider: 'off', source: 'yaml' },
  });
  assert.equal(offYaml, null);

  const modelsJs = fs.readFileSync(new URL('../web/admin/models.js', import.meta.url), 'utf8');
  assert.ok(modelsJs.includes('effective_runtime_slots'), '#models must read effective_runtime_slots');
  assert.ok(modelsJs.includes('VIRTUAL_ROW_ID') && modelsJs.includes('badgeDefaultSource'), '#models v2 must synthesize active default-source row with duplicate/edit actions');

  const kbJs = fs.readFileSync(new URL('../web/admin/views/kb.js', import.meta.url), 'utf8');
  assert.ok(kbJs.includes('mcData.effective_runtime_slots'), '#kb must pass effective_runtime_slots into resolveActiveKnowledgePlugin');

  const wbJs = fs.readFileSync(new URL('../web/admin/role-workbench.js', import.meta.url), 'utf8');
  assert.ok(wbJs.includes('hasTtsVoiceMismatch'), 'role-workbench must detect TTS/voice provider mismatch');
  assert.ok(wbJs.includes('当前默认 TTS 为') && wbJs.includes('为该角色指定'), 'role-workbench must explain TTS/voice mismatch clearly');
});

test('p2_9: docker-compose binds loopback by default and omits OPENAI_BASE_URL 3-slot clobber', () => {
  const compose = fs.readFileSync(new URL('../docker-compose.yml', import.meta.url), 'utf8');
  assert.match(compose, /127\.0\.0\.1:\$\{TALKALIVE_PORT:-8000\}:8000/);
  assert.match(compose, /127\.0\.0\.1:\$\{LIVETALKING_PORT:-8010\}:8010/);
  assert.match(compose, /--listenhost 0\.0\.0\.0/);
  assert.match(compose, /TALKALIVE_ADMIN_TOKEN/);
  assert.equal(/^\s+OPENAI_BASE_URL:/m.test(compose), false, 'OPENAI_BASE_URL must not be passed in docker-compose env');
});

test('avatar drawer omits placeholder dash when resolution is missing', () => {
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  const drawerIdx = avatarsJs.indexOf('const fpsText =');
  assert.ok(drawerIdx > 0, 'Avatar drawer format block must exist');
  const drawerBlock = avatarsJs.slice(Math.max(0, drawerIdx - 200), drawerIdx + 200);
  assert.equal(drawerBlock.includes(": '—'"), false, 'Avatar drawer must not fall back to dash placeholder before fps');
  assert.match(avatarsJs, /const\s+formatText\s*=\s*resText\s*\?\s*`\$\{resText\}\s*·\s*\$\{fpsText\}`\s*:\s*fpsText;/);
  assert.ok(avatarsJs.includes('${escapeHtml(formatText)}'), 'Avatar drawer must render computed formatText');
});

test('stage 4 polish: 375px header rules, navGen stale guard, neutral boot badge, devicesTitle parity, and drawer pill guard', () => {
  const testCss = fs.readFileSync(new URL('../web/test-page.css', import.meta.url), 'utf8');
  assert.match(testCss, /@media\s*\(\s*max-width:\s*440px\s*\)/);
  assert.match(testCss, /#runtimeModeTopText\s*\{\s*display:\s*none;/);
  assert.match(testCss, /#connText\s*\{\s*display:\s*none;/);

  const adminHtml = fs.readFileSync(new URL('../web/admin/index.html', import.meta.url), 'utf8');
  assert.equal(adminHtml.includes('Mock 演练'), false, 'Admin initial HTML must not flash Mock 演练 before status resolves');
  assert.ok(adminHtml.includes('检测中…'), 'Admin initial HTML must show neutral Checking label');

  assert.equal(t('devicesTitle', 'zh'), '设备与状态');
  assert.equal(t('devicesTitle', 'en'), 'Devices & Status');
  assert.equal(t('navDevices', 'zh'), t('devicesTitle', 'zh'));
  assert.equal(t('navDevices', 'en'), t('devicesTitle', 'en'));

  const appJs = fs.readFileSync(new URL('../web/admin/app.js', import.meta.url), 'utf8');
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  assert.ok(appJs.includes('const gen = ++navGen;'), 'switchView must increment navGen');
  assert.ok(appJs.includes('if (isStale()) return;'), 'async render views must guard stale responses');
  assert.equal(avatarsJs.includes("activeState?.label || '—'"), false, 'avatar drawer must omit empty dash state pill');
  assert.ok(avatarsJs.includes('hasStateLabel ?'), 'avatar drawer must conditionally render state pill');

  const modelsJs = fs.readFileSync(new URL('../web/admin/models.js', import.meta.url), 'utf8');
  const wbJs = fs.readFileSync(new URL('../web/admin/role-workbench.js', import.meta.url), 'utf8');
  assert.ok(modelsJs.includes('if (isStale()) return;'), 'renderModelsHub must guard stale responses');
  assert.ok(wbJs.includes('if (isStale()) return;'), 'renderRoleWorkbench must guard stale responses');
});

test('avatar scene classification, #avatars filter/grouping UI, optgroup selects, and ?v=43 hygiene', () => {
  assert.deepEqual(AVATAR_SCENE_ORDER, ['showroom_presenter', 'livestream_host', 'stylized_3d', 'custom']);
  assert.equal(AVATAR_SCENE_META.showroom_presenter.zh, '展厅讲解');
  assert.equal(AVATAR_SCENE_META.showroom_presenter.en, 'Showroom');
  assert.equal(AVATAR_SCENE_META.livestream_host.zh, '直播带货');
  assert.equal(AVATAR_SCENE_META.livestream_host.en, 'Livestream');
  assert.equal(AVATAR_SCENE_META.stylized_3d.zh, '3D 风格化');
  assert.equal(AVATAR_SCENE_META.stylized_3d.en, 'Stylized 3D');
  assert.equal(AVATAR_SCENE_META.custom.zh, '自定义');
  assert.equal(AVATAR_SCENE_META.custom.en, 'Custom');

  // Builtin avatar scene mapping
  assert.equal(getAvatarScene({ avatar_key: 'female' }), 'showroom_presenter');
  assert.equal(getAvatarScene({ avatar_key: 'male' }), 'showroom_presenter');
  assert.equal(getAvatarScene({ avatar_key: 'qwen-showroom' }), 'showroom_presenter');
  assert.equal(getAvatarScene({ avatar_key: 'gflow-livestream' }), 'livestream_host');
  assert.equal(getAvatarScene({ avatar_key: 'qwen-livestream' }), 'livestream_host');
  assert.equal(getAvatarScene({ avatar_key: 'stylized_3d' }), 'stylized_3d');

  // Priority: manifest.scene_preset > manifest.scene > av.scene > builtin meta > custom
  assert.equal(
    getAvatarScene({ avatar_key: 'female', scene: 'stylized_3d', manifest: { scene: 'showroom_presenter', scene_preset: 'livestream_host' } }),
    'livestream_host'
  );
  assert.equal(
    getAvatarScene({ avatar_key: 'custom_1', scene: 'showroom_presenter', manifest: { scene: 'livestream_host' } }),
    'livestream_host'
  );
  assert.equal(
    getAvatarScene({ avatar_key: 'custom_2', scene: 'stylized_3d' }),
    'stylized_3d'
  );
  // Unmatched custom imports fall into custom even if avatar_style is stylized_3d
  assert.equal(
    getAvatarScene({ avatar_key: 'my_custom', source_type: 'imported', avatar_style: 'stylized_3d' }),
    'custom'
  );
  assert.equal(getAvatarSceneLabel('showroom_presenter', 'zh'), '展厅讲解');
  assert.equal(getAvatarSceneLabel('livestream_host', 'en'), 'Livestream');

  // Grouped <select> optgroups omit empty custom group
  const optsHtml = buildAvatarSelectOptionsHtml([
    { id: 'a1', avatar_key: 'female', display_name: '展厅女顾问' },
    { id: 'a2', avatar_key: 'gflow-livestream', display_name: '暖光桌播主播' },
    { id: 'a3', avatar_key: 'stylized_3d', display_name: '国风 3D 少女' },
  ], 'a2', 'zh', { includeTag: true });
  assert.match(optsHtml, /<optgroup label="展厅讲解">/);
  assert.match(optsHtml, /<optgroup label="直播带货">/);
  assert.match(optsHtml, /<optgroup label="3D 风格化">/);
  assert.equal(optsHtml.includes('label="自定义"'), false, 'Empty custom optgroup must be omitted');
  assert.match(optsHtml, /value="a2" selected/);

  // #avatars filter pills, grouped headers, drawer scene row
  const appJs = fs.readFileSync(new URL('../web/admin/app.js', import.meta.url), 'utf8');
  const rolesJs = fs.readFileSync(new URL('../web/admin/views/roles.js', import.meta.url), 'utf8');
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  const kbJs = fs.readFileSync(new URL('../web/admin/views/kb.js', import.meta.url), 'utf8');
  const devicesJs = fs.readFileSync(new URL('../web/admin/views/devices.js', import.meta.url), 'utf8');
  const sharedJs = fs.readFileSync(new URL('../web/admin/views/shared.js', import.meta.url), 'utf8');
  const wbJs = fs.readFileSync(new URL('../web/admin/role-workbench.js', import.meta.url), 'utf8');
  const adminCss = fs.readFileSync(new URL('../web/admin/styles.css', import.meta.url), 'utf8');
  const apiJs = fs.readFileSync(new URL('../web/admin/api.js', import.meta.url), 'utf8');
  const adminHtml = fs.readFileSync(new URL('../web/admin/index.html', import.meta.url), 'utf8');
  const modelsJs = fs.readFileSync(new URL('../web/admin/models.js', import.meta.url), 'utf8');
  const testHtml = fs.readFileSync(new URL('../web/index.html', import.meta.url), 'utf8');
  const stageAppJs = fs.readFileSync(new URL('../web/stage-app.js', import.meta.url), 'utf8');

  assert.ok(avatarsJs.includes('avatar-scene-bar'), '#avatars must render scene filter pill bar');
  assert.ok(avatarsJs.includes('data-scene-filter='), '#avatars filter pills must carry data-scene-filter');
  assert.ok(avatarsJs.includes('avatar-scene-section'), '#avatars All view must group by scene section');
  assert.ok(avatarsJs.includes("t('avatarScene', lang)"), 'Avatar drawer must show Scene row');
  assert.ok(rolesJs.includes('buildAvatarSelectOptionsHtml'), 'Role modals must use grouped avatar optgroups');
  assert.ok(wbJs.includes('buildAvatarSelectOptionsHtml'), 'Role workbench avatar select must use grouped optgroups');
  assert.match(adminCss, /\.avatar-scene-bar\s*\{/);
  assert.match(adminCss, /\.avatar-scene-pill\s*\{/);
  assert.match(adminCss, /\.avatar-scene-section\s*\{/);
  assert.ok('avatarScene' in DICT.zh && 'avatarScene' in DICT.en);
  assert.ok('avatarSceneAll' in DICT.zh && 'avatarSceneAll' in DICT.en);

  const lbJs = fs.readFileSync(new URL('../web/admin/views/avatar-demo-lightbox.js', import.meta.url), 'utf8');
  const bgEdJs = fs.readFileSync(new URL('../web/admin/background-editor.js', import.meta.url), 'utf8');
  const emoEdJs = fs.readFileSync(new URL('../web/admin/emotion-editor.js', import.meta.url), 'utf8');
  const bgCarouselJs = fs.readFileSync(new URL('../web/bg-carousel.js', import.meta.url), 'utf8');
  const keepaliveJs = fs.readFileSync(new URL('../web/stage-keepalive.js', import.meta.url), 'utf8');

  for (const [name, src] of [
    ['web/admin/api.js', apiJs],
    ['web/admin/app.js', appJs],
    ['web/admin/views/roles.js', rolesJs],
    ['web/admin/views/avatars.js', avatarsJs],
    ['web/admin/views/avatar-demo-lightbox.js', lbJs],
    ['web/admin/views/kb.js', kbJs],
    ['web/admin/views/devices.js', devicesJs],
    ['web/admin/views/shared.js', sharedJs],
    ['web/admin/models.js', modelsJs],
    ['web/admin/role-workbench.js', wbJs],
    ['web/admin/background-editor.js', bgEdJs],
    ['web/admin/emotion-editor.js', emoEdJs],
    ['web/admin/index.html', adminHtml],
    ['web/index.html', testHtml],
    ['web/stage-app.js', stageAppJs],
    ['web/stage-keepalive.js', keepaliveJs],
    ['web/bg-carousel.js', bgCarouselJs],
  ]) {
    for (const stale of ['?v=19', '?v=20', '?v=21', '?v=22', '?v=29', '?v=30', '?v=31', '?v=32', '?v=33', '?v=34', '?v=35', '?v=36', '?v=37', '?v=38', '?v=39', '?v=40', '?v=41', '?v=42']) {
      assert.equal(src.includes(stale), false, `Stale ${stale} found in ${name}`);
    }
  }
  assert.match(apiJs, /getAvatarPosterUrl\(av,\s*version\s*=\s*'43'\)/);
});

test('#avatars 3D orthogonal filters (scene x background x style), facet counts, empty reset, and modal z-index', () => {
  const sample = [
    { id: '1', avatar_key: 'female', avatar_style: 'realistic', background_preset: 'real_scene' },
    { id: '2', avatar_key: 'male', avatar_style: 'realistic', background_preset: 'green_screen' },
    { id: '3', avatar_key: 'qwen-showroom', avatar_style: 'realistic', background_preset: 'unknown' },
    { id: '4', avatar_key: 'gflow-livestream', avatar_style: 'realistic', background_preset: 'real_scene' },
    { id: '5', avatar_key: 'stylized_3d', avatar_style: 'stylized_3d', background_preset: 'real_scene' },
    { id: '6', avatar_key: 'custom_3d_gs', source_type: 'imported', scene: 'custom', style: '3d', is_green_screen: true },
  ];

  assert.equal(isAvatarGreenScreen(sample[0]), false);
  assert.equal(isAvatarGreenScreen(sample[1]), true);
  assert.equal(isAvatarGreenScreen(sample[5]), true);
  assert.equal(getAvatarStyleKind(sample[0]), 'real');
  assert.equal(getAvatarStyleKind(sample[4]), '3d');
  assert.equal(getAvatarStyleKind(sample[5]), '3d');

  // Orthogonal filtering combinations
  assert.equal(filterAvatars(sample, { scene: 'all', bg: 'all', style: 'all' }).length, 6);
  assert.deepEqual(
    filterAvatars(sample, { scene: 'all', bg: 'green_screen', style: 'all' }).map((a) => a.id),
    ['2', '6'],
  );
  assert.deepEqual(
    filterAvatars(sample, { scene: 'all', bg: 'real_scene', style: '3d' }).map((a) => a.id),
    ['5'],
  );
  assert.deepEqual(
    filterAvatars(sample, { scene: 'showroom_presenter', bg: 'green_screen', style: 'real' }).map((a) => a.id),
    ['2'],
  );
  assert.deepEqual(
    filterAvatars(sample, { scene: 'livestream_host', bg: 'green_screen', style: 'all' }),
    [],
  );

  // Facet counts update orthogonally based on the other two active dimensions
  const counts = computeAvatarFacetCounts(sample, { scene: 'showroom_presenter', bg: 'green_screen', style: 'all' });
  assert.equal(counts.sceneTotal, 2); // green_screen across all scenes: id 2 & id 6
  assert.equal(counts.byScene.get('showroom_presenter'), 1);
  assert.equal(counts.byScene.get('livestream_host'), 0);
  assert.equal(counts.byScene.get('custom'), 1);
  assert.equal(counts.byBg.all, 3); // showroom_presenter across all bg: id 1, 2, 3
  assert.equal(counts.byBg.real_scene, 2);
  assert.equal(counts.byBg.green_screen, 1);
  assert.equal(counts.byStyle.all, 1); // showroom_presenter + green_screen: id 2
  assert.equal(counts.byStyle.real, 1);
  assert.equal(counts.byStyle['3d'], 0);

  // DOM hooks, empty reset button, live refresh, and z-index layering
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  const adminCss = fs.readFileSync(new URL('../web/admin/styles.css', import.meta.url), 'utf8');
  assert.ok(avatarsJs.includes('avatar-filter-bar'), '#avatars must render unified single-row .avatar-filter-bar');
  assert.ok(avatarsJs.includes('data-bg-filter='), '#avatars must render background segmented controls');
  assert.ok(avatarsJs.includes('id="avatarStyleFilter"'), '#avatars must render style filter select');
  assert.ok(avatarsJs.includes('id="resetAvatarFiltersBtn"'), '#avatars empty state must offer reset filters button');
  assert.ok(avatarsJs.includes('avatar-3d-badge'), '#avatars must support non-redundant 3D badge');
  assert.ok(avatarsJs.includes('const has3dInTag = /\\b3D\\b/i.test(tagLine)'), '3D badge must detect tag text that already shows 3D');
  assert.ok(avatarsJs.includes('is3dAv && !has3dInTag'), '3D badge must avoid duplicating tag text that already shows 3D');
  assert.ok(avatarsJs.includes('refreshAvatarListView();'), 'marking/unmarking green screen must refresh list & counts live');
  assert.equal(avatarsJs.includes("avatarSceneFilter = 'all';\n  }"), false, 'scene filter must not silently auto-reset');

  for (const key of [
    'avatarBgFilter', 'avatarBgAll', 'avatarBgReal', 'avatarBgGreen',
    'avatarStyleFilter', 'avatarStyleAll', 'avatarStyleReal', 'avatarStyle3d',
    'avatarFilterEmptyTitle', 'avatarFilterEmptyDesc', 'avatarResetFilters',
  ]) {
    assert.ok(key in DICT.zh && key in DICT.en, `i18n missing ${key}`);
  }

  // Modal layering above drawer (70) and bg editor (220), no native blue ring on unmark link
  const modalZ = adminCss.match(/\.modal-backdrop\s*\{[^}]*z-index:\s*(\d+)/);
  const drawerZ = adminCss.match(/\.avatar-drawer-backdrop\s*\{[^}]*z-index:\s*(\d+)/);
  const bgModalZ = adminCss.match(/\.bg-modal-backdrop\s*\{[^}]*z-index:\s*(\d+)/);
  assert.ok(modalZ && drawerZ && bgModalZ, 'z-index rules must exist for modal, drawer, and bg modal');
  assert.ok(Number(modalZ[1]) > Number(bgModalZ[1]) && Number(bgModalZ[1]) > Number(drawerZ[1]), 'modal-backdrop must sit above bg-modal and avatar-drawer');
  assert.match(adminCss, /\.drawer-bg-unmark-link\s*\{[^}]*outline:\s*none/);
});

test('importForm hides avatar_key, exposes scene selector with 4 options, and links stylized_3d', () => {
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  const formStart = avatarsJs.indexOf('<form id="importForm">');
  assert.ok(formStart > 0, '#importForm must exist');
  const formEnd = avatarsJs.indexOf('</form>', formStart);
  assert.ok(formEnd > formStart, '#importForm closing tag must exist');
  const formHtml = avatarsJs.slice(formStart, formEnd + '</form>'.length);

  assert.equal(formHtml.includes('name="avatar_key"'), false, '#importForm must not contain name="avatar_key"');
  assert.equal(formHtml.includes('avatar_key'), false, '#importForm must not expose avatar_key');
  assert.equal(formHtml.includes("t('avatarKey'"), false, '#importForm must not reference avatarKey label');
  assert.ok(formHtml.includes('name="scene"'), '#importForm must contain name="scene" select');
  for (const sceneValue of ['showroom_presenter', 'livestream_host', 'stylized_3d', 'custom']) {
    assert.ok(
      formHtml.includes(`value="${sceneValue}"`),
      `#importForm scene select must include ${sceneValue}`
    );
  }
  assert.ok(avatarsJs.includes("sceneSelect.value === 'stylized_3d'"), '#importForm must gently link stylized_3d scene to avatar_style');
  assert.ok(avatarsJs.includes("styleSelect.value = 'stylized_3d'"), '#importForm must set avatar_style to stylized_3d on scene switch');
  assert.ok('avatarSceneType' in DICT.zh && 'avatarSceneType' in DICT.en, 'i18n must define avatarSceneType');
});

test('devices view implements Pure Light Precision 4 KPI cards, collapsible details, status filter, popover menu, and light-gray snippet', () => {
  const devSrc = fs.readFileSync(new URL('../web/admin/views/devices.js', import.meta.url), 'utf8');
  const adminCss = fs.readFileSync(new URL('../web/admin/styles.css', import.meta.url), 'utf8');

  assert.ok(devSrc.includes('kpi-grid-4'), '#devices must render 4-card KPI grid');
  assert.ok(devSrc.includes('kpi-card-value'), '#devices KPI values must share unified baseline class');
  assert.ok(devSrc.includes('memory_total_mb'), '#devices must display GPU memory_total_mb');
  assert.ok(devSrc.includes('driver_version'), '#devices must display GPU driver_version');
  assert.ok(devSrc.includes('status_code'), '#devices must display worker HTTP status_code');
  assert.ok(devSrc.includes('default_avatar'), '#devices details must show worker default_avatar');
  assert.ok(devSrc.includes('detail-fold'), '#devices must include collapsible node details row');
  assert.ok(devSrc.includes('id="refreshDevicesBtn"'), '#devices header must include manual refresh button');
  assert.ok(devSrc.includes('id="newDeviceBtn"'), '#devices header must keep unique primary register button');
  assert.equal(devSrc.includes('id="emptyDeviceBtn"'), false, '#devices empty state must not duplicate black primary button');
  assert.ok(devSrc.includes('data-dev-filter='), '#devices must include segmented status filter pills');
  assert.ok(devSrc.includes('id="devSearchInput"'), '#devices must include search input');
  assert.ok(devSrc.includes('data-dev-menu='), '#devices row actions must collapse rotate/revoke/delete into ... menu');
  assert.equal(devSrc.includes('btn btn-sm btn-danger" data-action="revoke"'), false, '#devices row must not show inline danger revoke button');
  assert.equal(devSrc.includes('btn btn-sm btn-danger" data-action="del"'), false, '#devices row must not show inline danger delete button');
  assert.ok(devSrc.includes('snippet-panel'), '#devices must include collapsible heartbeat snippet panel');
  assert.ok(devSrc.includes('<YOUR_DEVICE_TOKEN>'), '#devices snippet must use placeholder token only');
  assert.ok(devSrc.includes('data-snippet-lang='), '#devices snippet must support curl/js/python toggle');
  assert.ok(devSrc.includes('shouldShowTableChrome'), '#devices must gate pagination chrome by >= 10 items');
  assert.match(adminCss, /\.kpi-grid-4\s*\{/);
  assert.match(adminCss, /\.kpi-card-value\s*\{/);
  assert.match(adminCss, /\.snippet-panel\s*\{/);
  assert.match(adminCss, /\.snippet-body\s+pre\s*\{/);
});

test('tools tab renders 5 independent capability switches and foreground chat renders XSS-safe tool pills', () => {
  const modelsJs = fs.readFileSync(new URL('../web/admin/models.js', import.meta.url), 'utf8');
  const i18nJs = fs.readFileSync(new URL('../web/admin/i18n.js', import.meta.url), 'utf8');
  const stageAppJs = fs.readFileSync(new URL('../web/stage-app.js', import.meta.url), 'utf8');
  const testCss = fs.readFileSync(new URL('../web/test-page.css', import.meta.url), 'utf8');

  // 5 independent capabilities declared in models.js
  for (const key of ['get_current_time', 'web_search', 'get_weather', 'get_news', 'http_webhook']) {
    assert.ok(modelsJs.includes(`'${key}'`), `Missing tool capability key ${key} in models.js`);
  }
  assert.ok(modelsJs.includes('Google News / Bing RSS'), 'web_search subtitle must mention keyless multi-source Google News / Bing RSS');
  assert.equal(modelsJs.includes('免 Key 默认 (DuckDuckGo)'), false, 'Outdated DuckDuckGo zh copy must be removed');
  assert.equal(modelsJs.includes('Leave empty for keyless DuckDuckGo'), false, 'Outdated DuckDuckGo en copy must be removed');
  assert.ok(modelsJs.includes('Open-Meteo'), 'get_weather subtitle must mention Open-Meteo keyless default');
  assert.ok(modelsJs.includes('中新网 RSS'), 'get_news subtitle must mention Chinanews RSS keyless default');
  assert.ok(modelsJs.includes('白名单'), 'http_webhook subtitle must mention allowlist requirement');
  assert.ok(modelsJs.includes('resolveToolsSlotState'), 'models.js must export resolveToolsSlotState');
  assert.ok(modelsJs.includes('buildToolCapabilities'), 'models.js must export buildToolCapabilities');
  assert.ok(modelsJs.includes('data-tool-toggle='), 'Tools view must expose per-tool Switch toggles');
  assert.ok(modelsJs.includes('data-tool-cfg='), 'Tools view must expose per-tool Configure buttons');
  assert.ok(modelsJs.includes('toolsRestoreBtn'), 'Tools view must offer one-click restore when slot is off');
  assert.ok(modelsJs.includes('toolsDisableAllBtn'), 'Tools view must retain disable-all control');
  assert.ok(modelsJs.includes('toolsActiveCount'), 'Tools slot tab must display active tool count summary');
  assert.ok(i18nJs.includes('toolsActiveCount') && i18nJs.includes('toolsRestoreBtn'), 'i18n must include tools copy keys');

  // Foreground chat tool.start / tool.end status pills (separate DOM node, textContent XSS-safe)
  assert.ok(stageAppJs.includes("kind === 'tool.start'"), 'stage-app.js must handle tool.start');
  assert.ok(stageAppJs.includes("kind === 'tool.end'"), 'stage-app.js must handle tool.end');
  assert.ok(stageAppJs.includes('tool-status-bar'), 'stage-app.js must place tool pills in separate .tool-status-bar');
  assert.ok(stageAppJs.includes('pill.textContent = formatToolStartLabel'), 'tool start pill must use textContent');
  assert.ok(stageAppJs.includes('pill.textContent = formatToolEndLabel'), 'tool end pill must use textContent');
  assert.ok(stageAppJs.includes('insertBefore(bar, bubbleTextSpan)'), 'tool pill bar must be inserted before subtitle text span');
  assert.ok(stageAppJs.includes('controller.thinking(meta.turn_id || activeTurnId)'), 'tool.start must keep controller.thinking');
  assert.match(testCss, /\.tool-pill\.is-running/);
  assert.match(testCss, /\.tool-pill\.is-done/);
  assert.match(testCss, /\.tool-pill\.is-error/);
  assert.ok(testCss.includes('white-space: pre-wrap;'), 'test-page.css must preserve line breaks in chat bubbles');
  assert.ok(stageAppJs.includes('function renderAssistantRichText'), 'stage-app.js must safely format assistant Markdown');
  assert.ok(stageAppJs.includes('activeBubbleNeedsBreak'), 'stage-app.js must separate pre-tool filler from post-tool answer');
  assert.equal(/renderAssistantRichText[\s\S]{0,2000}\.innerHTML\s*=/.test(stageAppJs), false, 'renderAssistantRichText must not assign innerHTML');
});

test('v1.0.0 stage 2: remove redundant tools add button, 4 new UI panels, and WebGL2 red lines', () => {
  const modelsJs = fs.readFileSync(new URL('../web/admin/models.js', import.meta.url), 'utf8');
  assert.match(modelsJs, /slotMeta\.id === 'tools' \? '' : `<button type="button" class="btn btn-primary" id="addModelCfgBtn">/);

  const emoJs = fs.readFileSync(new URL('../web/admin/emotion-editor.js', import.meta.url), 'utf8');
  assert.match(emoJs, /openEmotionEditor/);
  assert.match(emoJs, /\/api\/v1\/admin\/emotion-profile\/preview/);
  assert.match(emoJs, /isLocked = Boolean\(row\.is_idle \|\| row\.is_default_speaking\)/);
  assert.match(emoJs, /emo-detail-row/);
  assert.match(emoJs, /emo-weight-bar-fill/);
  assert.match(emoJs, /emo-more-count/);
  assert.match(emoJs, /emoFallbackToggle/);
  assert.match(emoJs, /emoPromptToggle/);
  assert.match(emoJs, /let openPrompt = false;/);
  assert.match(emoJs, /let openFallback = false;/);
  assert.match(emoJs, /let openAdv = false;/);
  assert.match(emoJs, /source === 'manifest_auto' && !isBuiltin/);
  assert.equal(emoJs.includes('window.prompt('), false, 'Inline alias form must replace window.prompt()');
  assert.equal(emoJs.includes('emo-alias-fold'), false, 'Legacy inline alias fold must be removed from main table');
  assert.equal(emoJs.includes('emo-role-sel'), false, 'Legacy special role column must be removed from main table');
  assert.equal(emoJs.includes('clip-weight-input'), false, 'Legacy inline weight input must be removed from main table');

  const adminCss = fs.readFileSync(new URL('../web/admin/styles.css', import.meta.url), 'utf8');
  assert.match(adminCss, /\.emo-table thead th:nth-child\(1\)\s*\{\s*width:\s*162px;/);
  assert.match(adminCss, /\.emo-table thead th:nth-child\(3\)\s*\{\s*width:\s*204px;/);
  assert.match(adminCss, /\.emo-table thead th:nth-child\(4\)\s*\{\s*width:\s*118px;/);
  assert.equal(adminCss.includes('.emo-alias-fold'), false);
  assert.equal(adminCss.includes('.emo-role-sel'), false);
  assert.equal(adminCss.includes('.clip-weight-input'), false);

  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  assert.match(avatarsJs, /import-dropzone/);
  assert.match(avatarsJs, /name="background_preset"/);
  assert.match(avatarsJs, /data-dtab="preview"/);
  assert.match(avatarsJs, /data-dtab="emotion"/);
  assert.match(avatarsJs, /data-dtab="background"/);
  assert.match(avatarsJs, /data-dtab="bake"/);
  assert.match(avatarsJs, /drawerMarkGreenBtn/);
  assert.match(avatarsJs, /openAvatarBackgroundEditor/);
  assert.match(avatarsJs, /avatar-gs-badge/);
  assert.match(avatarsJs, /HDTF、S3FD、FaceParsing/);
  assert.match(avatarsJs, /isBuiltin:\s*currentAv\.source_type === 'builtin'/);

  const bgEditorJs = fs.readFileSync(new URL('../web/admin/background-editor.js', import.meta.url), 'utf8');
  assert.match(bgEditorJs, /bgModalCanvas/);
  assert.match(bgEditorJs, /bgModalCloseBtn/);
  assert.match(bgEditorJs, /bgModalCancelBtn/);
  assert.equal(bgEditorJs.includes('bgModalSaveTopBtn'), false, 'Background modal header must not duplicate Save button');
  assert.equal(bgEditorJs.includes('bgModalRestoreTopBtn'), false, 'Background modal header must not duplicate Restore button');
  assert.equal(bgEditorJs.includes('bgModalCancelTopBtn'), false, 'Background modal header must not duplicate Cancel button');
  assert.match(bgEditorJs, /bg-lock-badge/);
  assert.match(bgEditorJs, /spill:\s*0\.65/);
  assert.match(bgEditorJs, /avatars\/\$\{encodeURIComponent\(avatarId\)\}\/background/);

  const wbJs = fs.readFileSync(new URL('../web/admin/role-workbench.js', import.meta.url), 'utf8');
  assert.match(wbJs, /wb-emo-row-box/);
  assert.match(wbJs, /wb-bg-row/);
  assert.equal(wbJs.includes('wb-bg-card'), false, 'Legacy .wb-bg-card must be replaced by .wb-bg-row');
  assert.equal(wbJs.includes('sliderSpill'), false, 'Role workbench must never expose chroma sliders');
  assert.match(wbJs, /wbBgPickerPopover/);
  assert.match(wbJs, /openEmotionEditor/);
  assert.match(wbJs, /isBuiltin:\s*avatars\.find/);

  const testHtml = fs.readFileSync(new URL('../web/index.html', import.meta.url), 'utf8');
  assert.match(testHtml, /stageBgStrip/);
  assert.equal(testHtml.includes('bgPopoverCard'), false, 'Legacy bloated #bgPopoverCard must be removed from /');
  assert.equal(testHtml.includes('sliderSimilarity'), false, 'Stage / must never expose chroma sliders');

  const ckJs = fs.readFileSync(new URL('../web/chroma-key.js', import.meta.url), 'utf8');
  assert.equal(ckJs.includes('MediaStreamTrackProcessor'), false, 'MediaStreamTrackProcessor is forbidden');
  assert.match(ckJs, /readyState >= 2/);
  assert.match(ckJs, /u_texA/);
  assert.match(ckJs, /u_texB/);
  assert.match(ckJs, /u_fadeAlpha/);
  assert.match(ckJs, /webglcontextlost/);
  assert.match(ckJs, /green_excess/);
  assert.match(ckJs, /blue_excess/);
  assert.match(ckJs, /cap_g/);
  assert.match(ckJs, /spill:\s*0\.65/);

  const webrtcJs = fs.readFileSync(new URL('../web/webrtc-client.js', import.meta.url), 'utf8');
  assert.match(webrtcJs, /standby\.crossOrigin = 'anonymous'/);

  const testCss = fs.readFileSync(new URL('../web/test-page.css', import.meta.url), 'utf8');
  assert.match(testCss, /\.stage-frame\.is-chroma-active video[\s\S]*opacity:\s*0\s*!important/);
  assert.equal(/\.stage-frame\.is-chroma-active video[\s\S]*display:\s*none/.test(testCss), false);
});

test('v31: foreground 3 showcase cards, #avatars preview voiced demo, and Bake tab single-clip/binding upgrade', () => {
  const indexHtml = fs.readFileSync(new URL('../web/index.html', import.meta.url), 'utf8');
  const stageAppJs = fs.readFileSync(new URL('../web/stage-app.js', import.meta.url), 'utf8');
  const webrtcJs = fs.readFileSync(new URL('../web/webrtc-client.js', import.meta.url), 'utf8');
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  const apiJs = fs.readFileSync(new URL('../web/admin/api.js', import.meta.url), 'utf8');
  const adminCss = fs.readFileSync(new URL('../web/admin/styles.css', import.meta.url), 'utf8');

  // Task A.1: Foreground 3 cards voiced showcase playback + real get_current_time + sound/interrupt/fallback
  assert.ok(stageAppJs.includes('showcase_clips'), 'stage-app.js must read manifest.showcase_clips');
  assert.ok(stageAppJs.includes('playSpokenClip'), 'stage-app.js must invoke media.playSpokenClip for voiced showcase');
  assert.ok(stageAppJs.includes('/api/v1/demo/time'), 'stage-app.js must trigger real /api/v1/demo/time in time showcase');
  assert.ok(stageAppJs.includes('stopShowcasePlayback'), 'stage-app.js must expose stopShowcasePlayback for interrupt/switch');
  assert.ok(stageAppJs.includes('setSoundEnabled'), 'stage-app.js must sync mute state to media.setSoundEnabled');
  assert.ok(webrtcJs.includes('onMutedFallback'), 'webrtc-client.js playSpokenClip must report autoplay muted fallback');

  // Task A.2: #avatars drawer Preview tab voiced Demo player + HD release link + cleanup
  assert.ok(apiJs.includes('getAvatarHdDemoUrl'), 'api.js must export getAvatarHdDemoUrl');
  assert.ok(apiJs.includes('demo-assets-v1'), 'api.js must map demo-assets-v1 HD release URLs');
  assert.ok(avatarsJs.includes('drawerPlayDemoBtn'), '#avatars preview tab must render Play Full Demo (Audio) button');
  assert.ok(avatarsJs.includes('播放完整 Demo（有声）'), '#avatars preview tab must label voiced demo button');
  assert.ok(avatarsJs.includes('停止 / 返回单态预览'), '#avatars preview tab must allow stopping demo back to single-state preview');
  assert.ok(avatarsJs.includes('stopDrawerDemo'), 'closing drawer or clicking state chip must stop drawer demo and release audio');

  // Task B.3: #avatars drawer Bake tab upgrade (+ Add Clip / Re-bake All / per-state Bake / Emotion binding link)
  assert.ok(avatarsJs.includes('bakeAddClipBtn'), '#avatars bake tab must have primary + Add Clip button');
  assert.ok(avatarsJs.includes('+ 添加底片'), '#avatars bake tab must label + 添加底片');
  assert.ok(avatarsJs.includes('全量重烘'), '#avatars bake tab must downgrade & rename Re-bake to 全量重烘');
  assert.ok(avatarsJs.includes('内置模板为只读'), '#avatars bake tab must explain builtin read-only protection');
  assert.ok(avatarsJs.includes('bakeAddClipForm'), '#avatars bake tab must include inline add-clip upload form');
  assert.ok(avatarsJs.includes('/clips'), '#avatars bake tab must submit clips to POST .../clips');
  assert.ok(avatarsJs.includes('state_bindings'), '#avatars bake tab must render emotion state_bindings');
  assert.ok(avatarsJs.includes('未绑定 · 去绑定 ↗'), '#avatars bake tab must show clickable unbound emotion link');
  assert.ok(avatarsJs.includes('data-bake-state='), '#avatars bake tab must have per-state Bake buttons');
  assert.ok(avatarsJs.includes('states: [stateId]'), '#avatars bake tab inline button must pass single-state array');
  assert.match(adminCss, /\.drawer-demo-bar\s*\{/);
  assert.match(adminCss, /\.bake-unbind-link\s*\{/);
  assert.match(adminCss, /\.bake-add-clip-panel\s*\{/);

  // Cache-busting ?v=43 consistency (zero ?v=41..?v=33 residue) + GPU/WebRTC showcase overlay hooks
  assert.ok(stageAppJs.includes('function hasCurrentShowcaseClips()'), 'stage-app.js must define hasCurrentShowcaseClips');
  assert.ok(stageAppJs.includes('function isMockShowcaseEligible()'), 'stage-app.js must preserve isMockShowcaseEligible');
  assert.match(stageAppJs, /triggerRehearsal\(\)\s*\{[\s\S]*?hasCurrentShowcaseClips\(\)/, 'triggerRehearsal must allow showcase playback in GPU/livetalking mode');
  assert.match(stageAppJs, /media\.mode !== 'mock' && media\.mode !== 'livetalking'/, 'playShowcaseSequence must accept both mock and livetalking modes');
  assert.ok(stageAppJs.includes('media.stopSpokenClip({ restoreLive: true })'), 'finishShowcase must restore live stream in livetalking mode');
  assert.ok(webrtcJs.includes('_playLiveOverlaySpokenClip'), 'webrtc-client.js must implement live overlay playback without disconnecting WebRTC');
  assert.match(apiJs, /getAvatarPosterUrl\(av,\s*version\s*=\s*'43'\)/);
  assert.equal(indexHtml.includes('?v=38'), false, 'Stale ?v=38 in web/index.html');
  assert.equal(stageAppJs.includes('?v=38'), false, 'Stale ?v=38 in web/stage-app.js');
  assert.equal(indexHtml.includes('?v=37'), false, 'Stale ?v=37 in web/index.html');
  assert.equal(stageAppJs.includes('?v=37'), false, 'Stale ?v=37 in web/stage-app.js');
  assert.equal(indexHtml.includes('?v=36'), false, 'Stale ?v=36 in web/index.html');
  assert.equal(stageAppJs.includes('?v=36'), false, 'Stale ?v=36 in web/stage-app.js');
  assert.equal(indexHtml.includes('?v=35'), false, 'Stale ?v=35 in web/index.html');
  assert.equal(stageAppJs.includes('?v=35'), false, 'Stale ?v=35 in web/stage-app.js');
  assert.equal(indexHtml.includes('?v=34'), false, 'Stale ?v=34 in web/index.html');
  assert.equal(stageAppJs.includes('?v=34'), false, 'Stale ?v=34 in web/stage-app.js');
  assert.equal(indexHtml.includes('?v=33'), false, 'Stale ?v=33 in web/index.html');
  assert.equal(stageAppJs.includes('?v=33'), false, 'Stale ?v=33 in web/stage-app.js');
});

test('wave 3: frontend modular split, dead CSS cleanup, 5 visual fixes, 5 UX upgrades, and EN seed localization', async () => {
  const indexHtml = fs.readFileSync(new URL('../web/index.html', import.meta.url), 'utf8');
  const stageAppJs = fs.readFileSync(new URL('../web/stage-app.js', import.meta.url), 'utf8');
  const testCss = fs.readFileSync(new URL('../web/test-page.css', import.meta.url), 'utf8');
  const appJs = fs.readFileSync(new URL('../web/admin/app.js', import.meta.url), 'utf8');
  const rolesJs = fs.readFileSync(new URL('../web/admin/views/roles.js', import.meta.url), 'utf8');
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  const devicesJs = fs.readFileSync(new URL('../web/admin/views/devices.js', import.meta.url), 'utf8');
  const wbJs = fs.readFileSync(new URL('../web/admin/role-workbench.js', import.meta.url), 'utf8');
  const modelsJs = fs.readFileSync(new URL('../web/admin/models.js', import.meta.url), 'utf8');
  const adminCss = fs.readFileSync(new URL('../web/admin/styles.css', import.meta.url), 'utf8');

  // 1. Modular split line budgets & hygiene
  assert.ok(indexHtml.split('\n').length < 250, `web/index.html must be < 250 lines, got ${indexHtml.split('\n').length}`);
  assert.ok(appJs.split('\n').length < 650, `web/admin/app.js must be < 650 lines, got ${appJs.split('\n').length}`);
  assert.equal(rolesJs.includes('__talkaliveCreateRoleAvatarId'), false, 'window.__talkaliveCreateRoleAvatarId must be removed');
  assert.equal(appJs.includes('__talkaliveCreateRoleAvatarId'), false, 'window.__talkaliveCreateRoleAvatarId must be removed');
  assert.ok(avatarsJs.includes('roles?new=1&avatar='), 'avatars drawer must pass preset avatar via URL hash params');
  assert.ok(appJs.includes("queryParams.get('new') === '1'"), 'app.js must parse #roles?new=1&avatar=... query params');
  assert.ok(appJs.includes("clean === 'knowledge'"), '#knowledge route alias must route to #kb');

  // Dead CSS classes removed
  for (const deadCls of ['.kb-list-table', '.dev-seam-card', '.badge-cloud', '.col-kb-name', '.mc-table', '.wb-inline-tts-row']) {
    assert.equal(adminCss.includes(deadCls), false, `Dead CSS class ${deadCls} must be deleted`);
  }

  // 2. 5 visual defect fixes
  // 2.1 role-workbench: 2 independent rows for TTS + Voice, adaptive textarea for description
  assert.equal(wbJs.includes('wb-inline-tts-row'), false, 'TTS & Voice must not share cramped single row');
  assert.ok(wbJs.includes('class="wb-voice-row"'), 'Voice + Preview must occupy its own full-width row');
  assert.ok(wbJs.includes('<textarea class="textarea wb-desc-area" id="wbDescInput"'), 'Description must use multi-line adaptive textarea');
  // 2.2 Stage: no dual green dots when connected, friendly voice name, high-contrast stage buttons
  assert.ok(stageAppJs.includes("els.connDot.classList.toggle('hidden', isHealthyConnected)"), 'Top-right #connDot must hide when connected to eliminate dual green dots');
  assert.match(testCss, /\.stage-icon-btn\s*\{[\s\S]*?border:\s*1px\s+solid\s+rgba\(0,\s*0,\s*0,\s*0\.16\)/, 'Stage floating buttons must have dark outer border contrast');
  // 2.3 #roles card: 2-line prompt summary, compact micro-tags, direct 演练 ↗ link
  assert.ok(rolesJs.includes('role-card-prompt'), '#roles card must show 2-line prompt summary');
  assert.ok(rolesJs.includes('role-micro-tags'), '#roles card must show compact micro-tags');
  assert.ok(rolesJs.includes('/?role=${encodeURIComponent(r.id)}'), '#roles card must include direct /?role=<id> rehearsal link');
  // 2.4 #models: kokoro_local friendly label, model name in subtitle, strip trailing 模板 when enabled
  assert.ok(modelsJs.includes("eff.provider === 'kokoro_local'") && modelsJs.includes("'Kokoro 本地'") && modelsJs.includes("'Kokoro Local'"), '#models must map kokoro_local to friendly bilingual name');
  assert.ok(modelsJs.includes('cleanModel, row.endpoint'), '#models row subtitle must include model name');
  assert.equal(formatModelConfigDisplayName({ name: 'Ollama 本地模型模板', is_enabled: true }, 'zh'), 'Ollama 本地模型');
  assert.equal(formatModelConfigDisplayName({ name: 'Ollama 本地模型模板', is_enabled: false }, 'zh'), 'Ollama 本地模型模板');
  assert.equal(formatModelConfigDisplayName({ name: 'Ollama 本地模型模板', is_enabled: true }, 'en'), 'Ollama Local Model');
  // 2.5 #avatars drawer: 3-column equal-width grid for 9-state chips
  assert.match(adminCss, /\.drawer-state-chips\s*\{[\s\S]*?grid-template-columns:\s*repeat\(3,\s*minmax\(0,\s*1fr\)\)/, 'Avatar drawer 9-state chips must use 3-column equal-width grid');

  // 3. 5 UX + 2 delight upgrades
  // 3.1 New chat & explicit Stop/Interrupt button
  assert.ok(indexHtml.includes('id="newChatBtn"') && stageAppJs.includes('async function startNewChat()'), 'Stage must support New Chat screen clear & backend session reset');
  assert.ok(indexHtml.includes('id="interruptBtnText"') && stageAppJs.includes("interruptLabel: '停止'"), 'Stage must display explicit Stop/Interrupt button with visible label');
  // 3.2 ?role=<id> deep-link + Role-only switch menu (no quick avatar switching)
  assert.ok(stageAppJs.includes("urlParams.get('role')"), 'Stage must read ?role=<id> on load');
  assert.ok(stageAppJs.includes('function syncRoleUrlParam'), 'Stage must sync ?role=<id> on role switch');
  assert.ok(stageAppJs.includes("switchTitle: '切换角色'"), 'Stage switch button tooltip must say 切换角色');
  assert.equal(stageAppJs.includes('switchAvatarsHead'), false, 'Stage switch menu must not render Quick Switch Avatar group');
  assert.equal(stageAppJs.includes('dataset.switchAvatar'), false, 'Stage switch menu must only switch by role, not raw avatar');
  // 3.3 Card 3 live web search upgrade
  assert.ok(stageAppJs.includes("quickSearchTitle: '查一下今天 AI 热点'"), 'Card 3 must upgrade to live AI news search when LLM + tools enabled');
  assert.ok(stageAppJs.includes('const useLiveSearch = Boolean(hasLlmKey && toolsEnabled)'), 'Card 3 must gate live search on hasLlmKey && toolsEnabled');
  // 3.4 #devices online sessions governance API + UI
  const calls = [];
  const mockApi = createApiClient({
    fetchImpl: async (url, opts) => {
      calls.push({ url, method: opts.method });
      return new Response(JSON.stringify({ ok: true, sessions: [], total: 0, removed: 1, remaining: 0 }), { status: 200 });
    },
  });
  await mockApi.listAdminSessions();
  await mockApi.closeAdminSession('sess_abc');
  await mockApi.cleanupAdminSessions();
  await listAdminSessions(mockApi);
  await closeAdminSession(mockApi, 'sess_xyz');
  await cleanupAdminSessions(mockApi);
  assert.deepEqual(calls, [
    { url: '/api/v1/admin/sessions', method: 'GET' },
    { url: '/api/v1/admin/sessions/sess_abc', method: 'DELETE' },
    { url: '/api/v1/admin/sessions/cleanup', method: 'POST' },
    { url: '/api/v1/admin/sessions', method: 'GET' },
    { url: '/api/v1/admin/sessions/sess_xyz', method: 'DELETE' },
    { url: '/api/v1/admin/sessions/cleanup', method: 'POST' },
  ]);
  assert.ok(devicesJs.includes('id="activeSessionsKpiCard"') && devicesJs.includes('id="devSessionsPanel"'), '#devices must wire clickable active sessions KPI card and panel');
  assert.ok(devicesJs.includes('id="cleanupSessionsBtn"') && devicesJs.includes('data-close-session='), '#devices must support single-session release and idle cleanup');
  assert.equal(formatIdleDuration(45, 'zh'), '45 秒');
  assert.equal(formatIdleDuration(125, 'en'), '2m 5s');

  // 3.5 Non-invasive EN builtin seed localization
  assert.equal(localizeSeedText('默认助手', 'en'), 'Default Assistant');
  assert.equal(localizeSeedText('默认助手', 'zh'), '默认助手');
  assert.equal(localizeSeedText('展厅女顾问', 'en'), 'Showroom Hostess');
  assert.equal(localizeSeedText('展厅男顾问', 'en'), 'Showroom Host');
  assert.equal(localizeSeedText('白西装讲解员', 'en'), 'White-Suit Presenter');
  assert.equal(localizeSeedText('暖光桌播主播', 'en'), 'Warm Studio Host');
  assert.equal(localizeSeedText('美妆种草主播', 'en'), 'Beauty Livestream Host');
  assert.equal(localizeSeedText('国风 3D 少女', 'en'), 'Stylized 3D Host');
  assert.equal(localizeSeedText('Ollama 本地模型模板', 'en'), 'Ollama Local Model');
  assert.equal(localizeSeedText('OpenAI 兼容 LLM 模板', 'en'), 'OpenAI-Compatible LLM');
  assert.equal(localizeSeedText('SenseVoice 本地识别模板', 'en'), 'SenseVoice Local ASR');
  assert.equal(localizeSeedText('GPU 实时口型 Worker 模板', 'en'), 'GPU Lip-Sync Worker');
  assert.equal(localizeSeedText('你好！欢迎体验 TalkAlive 实时数字人。', 'en'), 'Hello! Welcome to TalkAlive real-time digital human.');
  assert.equal(localizeSeedText('我的自定义角色名', 'en'), '我的自定义角色名', 'User custom names must stay untouched in EN mode');
  assert.ok(Object.keys(BUILTIN_SEED_EN_MAP).length >= 15);
});

test('plan A (#avatars): showcase gate helpers, i18n keys, z-index hierarchy, and 9:16 voiced demo lightbox contracts', () => {
  // 1. Capability gate & clip URL resolution helpers
  assert.equal(hasAvatarShowcaseClips(null), false);
  assert.equal(hasAvatarShowcaseClips({}), false);
  assert.equal(hasAvatarShowcaseClips({ manifest: {} }), false);
  assert.equal(hasAvatarShowcaseClips({ manifest: { showcase_clips: [] } }), false);
  assert.equal(hasAvatarShowcaseClips({ manifest: { showcase_clips: [{ id: 'x', emo: 'welcome' }, { file: '   ' }] } }), false);
  assert.equal(
    hasAvatarShowcaseClips({
      storage_dir: 'assets/demo-avatar',
      manifest: {
        asset_base_url: '/assets/demo-avatar/',
        showcase_clips: [
          { id: 'c1', emo: 'welcome', file: 'zh_rehearsal_1_welcome.mp4', text_zh: '你好', duration_ms: 4010 },
          { id: 'bad', emo: 'nod' },
        ],
      },
    }),
    true,
  );

  const clips = getAvatarShowcaseClips({
    storage_dir: 'assets/demo-avatar',
    manifest: {
      asset_base_url: '/assets/demo-avatar/',
      showcase_clips: [
        { id: 'c1', emo: 'welcome', file: 'zh_rehearsal_1_welcome.mp4', text_zh: '你好', duration_ms: 4010 },
        { id: 'c2', state: 'explain_base', file: 'zh rehearsal 2.mp4', text_zh: '讲解' },
        { id: 'skip', emo: 'idle', file: '' },
      ],
    },
  });
  assert.equal(clips.length, 2);
  assert.equal(clips[0].url, '/assets/demo-avatar/showcase/zh_rehearsal_1_welcome.mp4');
  assert.equal(clips[1].url, '/assets/demo-avatar/showcase/zh%20rehearsal%202.mp4');

  // 2. Media spec & time formatting (never leaks internal avatar_pack / id)
  assert.equal(
    formatAvatarMediaSpec({
      id: 'av_internal_123',
      avatar_key: 'female',
      fps: 25,
      manifest: { avatar_pack: 'gflow_showroom_female_v2', resolution: [540, 960] },
    }),
    '540×960 · 25fps',
  );
  assert.equal(formatAvatarMediaSpec({ width: 720, height: 1280, fps: 30 }), '720×1280 · 30fps');
  assert.equal(formatAvatarMediaSpec({ fps: 25 }), '25fps');
  assert.equal(formatLightboxTime(6.9, 'floor'), '0:06');
  assert.equal(formatLightboxTime(11.69, 'round'), '0:12');
  assert.equal(formatLightboxTime(65.2, 'floor'), '1:05');
  assert.equal(formatLightboxTime(NaN, 'floor'), '0:00');
  assert.equal(formatLightboxTime(-3, 'round'), '0:00');

  // 3. Bilingual i18n copy keys (Spec Section 5)
  const expectedCopy = {
    avatarDemoBadge: ['Demo', 'Demo'],
    avatarHoverConfig: ['打开配置', 'Configure'],
    demoHdLink: ['高清版 ↗', 'HD MP4 ↗'],
    demoOpenConfig: ['打开配置 →', 'Configure →'],
    demoAutoplayMuted: ['浏览器限制自动出声，已静音播放', 'Autoplay audio blocked — playing muted'],
    demoPrevSegment: ['上一段', 'Previous segment'],
    demoNextSegment: ['下一段', 'Next segment'],
    demoPlay: ['播放', 'Play'],
    demoPause: ['暂停', 'Pause'],
    demoMute: ['静音', 'Mute'],
    demoUnmute: ['取消静音', 'Unmute'],
  };
  for (const [key, [zhVal, enVal]] of Object.entries(expectedCopy)) {
    assert.equal(DICT.zh[key], zhVal, `i18n zh.${key} mismatch`);
    assert.equal(DICT.en[key], enVal, `i18n en.${key} mismatch`);
  }

  // 4. CSS z-index stratification & card/lightbox style contracts (Spec Sections 1-3)
  const adminCss = fs.readFileSync(new URL('../web/admin/styles.css', import.meta.url), 'utf8');
  const getZ = (selectorRe, label) => {
    const m = adminCss.match(new RegExp(`${selectorRe}\\s*\\{[^}]*z-index:\\s*(\\d+)`));
    assert.ok(m, `Missing z-index rule for ${label}`);
    return Number(m[1]);
  };
  assert.equal(getZ('\\.avatar-corner-dot', '.avatar-corner-dot'), 2);
  assert.equal(getZ('\\.avatar-hover-scrim', '.avatar-hover-scrim'), 2);
  assert.equal(getZ('\\.avatar-hover-hint', '.avatar-hover-hint'), 3);
  assert.equal(getZ('\\.avatar-gs-badge', '.avatar-gs-badge'), 4);
  assert.equal(getZ('\\.avatar-3d-badge', '.avatar-3d-badge'), 4);
  assert.equal(getZ('\\.avatar-bake-pill', '.avatar-bake-pill'), 4);
  assert.equal(getZ('\\.avatar-demo-chip', '.avatar-demo-chip'), 5);
  assert.equal(getZ('\\.avatar-drawer-backdrop', '.avatar-drawer-backdrop'), 70);
  assert.equal(getZ('\\.emo-modal-backdrop', '.emo-modal-backdrop'), 220);
  assert.equal(getZ('\\.bg-modal-backdrop', '.bg-modal-backdrop'), 220);
  assert.equal(getZ('\\.demo-lightbox-backdrop', '.demo-lightbox-backdrop'), 250);
  assert.equal(getZ('\\.clip-preview-popover', '.clip-preview-popover'), 260);
  assert.equal(getZ('\\.modal-backdrop', '.modal-backdrop'), 280);
  assert.equal(getZ('\\.toast-root', '.toast-root'), 320);

  assert.equal(adminCss.includes('.avatar-hover-pill'), false, 'Legacy centered .avatar-hover-pill must be removed');
  assert.match(adminCss, /\.demo-lightbox-stage\s*\{[\s\S]*?aspect-ratio:\s*9\s*\/\s*16/);
  assert.match(adminCss, /\.demo-lightbox-stage\s*\{[\s\S]*?820px/);

  // 5. DOM & lifecycle contracts in index.html, app.js, avatars.js, avatar-demo-lightbox.js
  const adminHtml = fs.readFileSync(new URL('../web/admin/index.html', import.meta.url), 'utf8');
  const appJs = fs.readFileSync(new URL('../web/admin/app.js', import.meta.url), 'utf8');
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  const lbJs = fs.readFileSync(new URL('../web/admin/views/avatar-demo-lightbox.js', import.meta.url), 'utf8');

  assert.ok(adminHtml.includes('id="demoLightboxSlot"'), 'admin/index.html must mount dedicated #demoLightboxSlot');
  assert.ok(appJs.includes('cleanupAvatarsView'), 'app.js must call cleanupAvatarsView on route switch');
  assert.ok(avatarsJs.includes('hasAvatarShowcaseClips'), 'avatars.js must gate .avatar-demo-chip with hasAvatarShowcaseClips');
  assert.ok(avatarsJs.includes('avatar-demo-chip'), 'avatars.js must render .avatar-demo-chip');
  assert.ok(avatarsJs.includes('avatar-hover-scrim') && avatarsJs.includes('avatar-hover-hint'), 'avatars.js must render bottom-left hover hint + scrim');
  assert.equal(avatarsJs.includes('avatar-hover-pill'), false, 'avatars.js must remove legacy .avatar-hover-pill');
  assert.ok(avatarsJs.includes('e.stopPropagation()'), 'avatars.js demo chip must stopPropagation to prevent opening drawer');
  assert.ok(avatarsJs.includes('openAvatarDemoLightbox'), 'avatars.js must invoke openAvatarDemoLightbox');
  assert.ok(avatarsJs.includes('export function cleanupAvatarsView'), 'avatars.js must export cleanupAvatarsView');

  assert.ok(lbJs.includes('lightboxToken'), 'lightbox must guard async video callbacks with re-entrancy token');
  assert.ok(lbJs.includes('playOpToken') && lbJs.includes("err.name === 'AbortError'"), 'lightbox must ignore AbortError / stale play promises when user pauses mid-load');
  assert.ok(lbJs.includes('demoAutoplayMuted'), 'lightbox must show toast on autoplay-blocked muted fallback');
  assert.ok(lbJs.includes('video.pause()') && lbJs.includes('video.muted = true') && lbJs.includes("video.removeAttribute('src')") && lbJs.includes('video.load()'), 'closeDemoLightbox must completely release audio/src');
  assert.ok(lbJs.includes("e.key === 'Escape'"), 'lightbox must close cleanly on Escape');
  assert.ok(lbJs.includes('demoLbConfigBtn'), 'lightbox must include Configure → jump button');
});

test('v35 stage keepalive: WebRTC drop recovery, visibilitychange GPU yield, WS ping/pong wiring, and badge states', () => {
  const indexHtml = fs.readFileSync(new URL('../web/index.html', import.meta.url), 'utf8');
  const stageAppJs = fs.readFileSync(new URL('../web/stage-app.js', import.meta.url), 'utf8');
  const webrtcJs = fs.readFileSync(new URL('../web/webrtc-client.js', import.meta.url), 'utf8');
  const keepaliveJs = fs.readFileSync(new URL('../web/stage-keepalive.js', import.meta.url), 'utf8');
  const testCss = fs.readFileSync(new URL('../web/test-page.css', import.meta.url), 'utf8');

  // 1. WebRTC peer state monitoring & stale pc isolation
  assert.ok(webrtcJs.includes('connectionstatechange'), 'webrtc-client.js must listen to connectionstatechange');
  assert.ok(webrtcJs.includes('iceconnectionstatechange'), 'webrtc-client.js must listen to iceconnectionstatechange');
  assert.ok(webrtcJs.includes('this.pc !== pc'), 'webrtc-client.js must guard stale peer connection callbacks');
  assert.ok(webrtcJs.includes('onWebRTCStateChange'), 'webrtc-client.js must accept onWebRTCStateChange callback');

  // 2. Stage keepalive controller wiring, visibilitychange, WS ping/pong & cleanup
  assert.ok(stageAppJs.includes("import {\n  StageKeepaliveController"), 'stage-app.js must import StageKeepaliveController');
  assert.ok(stageAppJs.includes("document.addEventListener('visibilitychange'"), 'stage-app.js must bind visibilitychange');
  assert.ok(stageAppJs.includes("type: 'ping'"), 'stage-app.js must send lightweight WS ping');
  assert.ok(stageAppJs.includes("if (kind === 'pong') return;"), 'stage-app.js must silently handle WS pong');
  assert.ok(stageAppJs.includes('keepalive?.dispose()'), 'stage-app.js cleanupSessionOnClose must dispose keepalive timers');
  assert.ok(stageAppJs.includes('连接已断开 · 点击重连'), 'stage-app.js must expose clickable disconnect reconnect copy');
  assert.ok(stageAppJs.includes('已暂停（后台）'), 'stage-app.js must expose background paused status copy');
  assert.ok(keepaliveJs.includes("reason: 'background_paused'"), 'stage-keepalive.js must disconnect with background_paused reason');

  // 3. UI badge & reconnect pill styles
  assert.ok(indexHtml.includes('id="stageReconnectPill"'), 'web/index.html must include clickable stageReconnectPill');
  assert.match(testCss, /\.mode-badge-reconnecting\s*\{/);
  assert.match(testCss, /\.mode-badge-paused\s*\{/);
  assert.match(testCss, /\.mode-badge-disconnected\s*\{/);
  assert.match(testCss, /\.stage-reconnect-pill\s*\{/);
});

test('v36 bake truth model: unbaked, partial, ready, uploaded, activeJob override, mock_preview, gpu offline, and button labels', () => {
  const mkAvatar = (key, prefix, overrides = {}) => ({
    id: `avatar_${key}`,
    avatar_key: key,
    source_type: 'builtin',
    is_enabled: true,
    bake_status: 'ready',
    bake_engine: 'musetalk 1.5',
    manifest: {
      states: Object.fromEntries(
        ['idle', 'welcome', 'thinking', 'explain_base', 'explain_left', 'explain_right', 'explain', 'happy', 'nod'].map((sid) => [
          sid,
          { avatar_id: `${prefix}_${sid}`, video: `${prefix}_${sid}.mp4`, label_zh: sid },
        ]),
      ),
    },
    ...overrides,
  });

  const maleAv = mkAvatar('male', 'demo_male');
  const femaleAv = mkAvatar('female', 'demo');

  // 1. GPU online + worker_baked_ids = [] -> 0/9 unbaked, 0%, NOT green Ready, primary button = 立即烘焙
  const vmUnbaked = computeAvatarBakeViewModel({
    avatar: maleAv,
    bakeRes: { active_job: null, jobs: [], state_bindings: {}, worker_online: true, worker_baked_known: true, worker_baked_ids: [] },
    gpuAvailable: true,
    lang: 'zh',
  });
  assert.equal(vmUnbaked.readyCount, 0);
  assert.equal(vmUnbaked.totalCount, 9);
  assert.equal(vmUnbaked.displayPct, 0);
  assert.equal(vmUnbaked.allReady, false);
  assert.notEqual(vmUnbaked.badgeCls, 'badge-ok');
  assert.equal(vmUnbaked.badgeText, '未烘焙');
  assert.equal(vmUnbaked.startButtonMode, 'bake_now');
  assert.equal(vmUnbaked.startButtonLabel, '立即烘焙');
  assert.equal(vmUnbaked.startButtonPrimary, true);
  assert.equal(vmUnbaked.jobStates.every((s) => s.status === 'unbaked' && s.statusLabel === '未烘焙' && s.statusCls !== 'is-ok' && s.progress === 0), true);

  // 2. GPU online + 3/9 baked -> partial 33%, button = 立即烘焙 with 6 target states
  const vmPartial = computeAvatarBakeViewModel({
    avatar: maleAv,
    bakeRes: {
      active_job: null,
      jobs: [],
      state_bindings: {},
      worker_online: true,
      worker_baked_known: true,
      worker_baked_ids: ['demo_male_idle', 'demo_male_welcome', 'demo_male_nod'],
    },
    gpuAvailable: true,
    lang: 'zh',
  });
  assert.equal(vmPartial.readyCount, 3);
  assert.equal(vmPartial.displayPct, 33);
  assert.equal(vmPartial.allReady, false);
  assert.equal(vmPartial.startButtonLabel, '立即烘焙');
  assert.equal(vmPartial.targetBakeStates.length, 6);
  assert.equal(vmPartial.targetBakeStates.includes('idle'), false);
  assert.equal(vmPartial.targetBakeStates.includes('thinking'), true);

  // 3. GPU online + 9/9 baked -> Ready 100%, badge-ok, button = 全量重烘
  const allDemoIds = ['idle', 'welcome', 'thinking', 'explain_base', 'explain_left', 'explain_right', 'explain', 'happy', 'nod'].map((s) => `demo_${s}`);
  const vmReady = computeAvatarBakeViewModel({
    avatar: femaleAv,
    bakeRes: { active_job: null, jobs: [], state_bindings: {}, worker_online: true, worker_baked_known: true, worker_baked_ids: allDemoIds },
    gpuAvailable: true,
    lang: 'zh',
  });
  assert.equal(vmReady.readyCount, 9);
  assert.equal(vmReady.displayPct, 100);
  assert.equal(vmReady.allReady, true);
  assert.equal(vmReady.badgeCls, 'badge-ok');
  assert.equal(vmReady.badgeText, 'Ready');
  assert.equal(vmReady.startButtonMode, 'rebake_all');
  assert.equal(vmReady.startButtonLabel, '全量重烘');
  assert.equal(vmReady.startButtonPrimary, false);
  assert.equal(vmReady.targetBakeStates, null);

  // 4. Priority 1 & 2: activeJob overrides everything; uploaded clip overrides worker_baked_known
  const customAv = mkAvatar('custom1', 'custom1', {
    source_type: 'local_import',
    manifest: {
      states: {
        idle: { avatar_id: 'custom1_idle', video: 'idle.mp4', label_zh: '待机' },
        wave_bye: { avatar_id: 'custom1_wave_bye', video: 'wave.mp4', label_zh: '挥手', bake_status: 'uploaded' },
        nod: { avatar_id: 'custom1_nod', video: 'nod.mp4', label_zh: '点头' },
      },
    },
  });
  const vmActive = computeAvatarBakeViewModel({
    avatar: customAv,
    bakeRes: {
      active_job: {
        id: 'job_1',
        status: 'baking',
        progress_pct: 45,
        stage: 'latents',
        current_state: 'idle',
        states: [{ state_id: 'idle', status: 'baking', progress: 45 }],
      },
      jobs: [],
      state_bindings: {},
      worker_online: true,
      worker_baked_known: true,
      worker_baked_ids: ['custom1_wave_bye'], // uploaded still wins at priority 2!
    },
    gpuAvailable: true,
    lang: 'zh',
  });
  const bySid = Object.fromEntries(vmActive.jobStates.map((s) => [s.state_id, s]));
  assert.equal(bySid.idle.status, 'baking');
  assert.equal(bySid.idle.statusLabel, 'Baking 45%');
  assert.equal(bySid.wave_bye.status, 'uploaded');
  assert.equal(bySid.wave_bye.statusLabel, '待烘焙');
  assert.equal(bySid.nod.status, 'unbaked');
  assert.equal(bySid.nod.statusLabel, '未烘焙');

  // 5. Mock mode -> 演练免烘 (not Ready)
  const vmMock = computeAvatarBakeViewModel({
    avatar: maleAv,
    bakeRes: { active_job: null, jobs: [], state_bindings: {}, worker_online: false, worker_baked_known: false, worker_baked_ids: [] },
    gpuAvailable: false,
    lang: 'zh',
  });
  assert.equal(vmMock.badgeText, '演练免烘');
  assert.notEqual(vmMock.badgeCls, 'badge-ok');
  assert.equal(vmMock.jobStates.every((s) => s.status === 'mock_preview' && s.statusLabel === '演练免烘'), true);
  assert.equal(vmMock.workerOfflineHint, '');

  // 6. GPU mode + Worker offline -> 待确认 + light hint
  const vmOffline = computeAvatarBakeViewModel({
    avatar: maleAv,
    bakeRes: { active_job: null, jobs: [], state_bindings: {}, worker_online: false, worker_baked_known: false, worker_baked_ids: [] },
    gpuAvailable: true,
    lang: 'zh',
  });
  assert.equal(vmOffline.badgeText, '待确认');
  assert.notEqual(vmOffline.badgeCls, 'badge-ok');
  assert.equal(vmOffline.jobStates.every((s) => s.status === 'unknown' && s.statusLabel === '待确认'), true);
  assert.ok(vmOffline.workerOfflineHint.includes('未连接 GPU Worker，暂无法核对真实烘焙状态'));
});

test('v36 disabled/needs-bake selectors and UI contracts across avatars, roles, workbench, and devices', () => {
  // 1. Avatar dropdown: disabled & needs_bake disabled for new pick, preserved when currentId matches
  const sampleAvatars = [
    { id: 'av_ready', avatar_key: 'female', display_name: '展厅女顾问', is_enabled: true, needs_bake: false, effective_enabled: true },
    { id: 'av_unbaked', avatar_key: 'male', display_name: '展厅男顾问', is_enabled: true, needs_bake: true, effective_enabled: false },
    { id: 'av_off', avatar_key: 'custom_off', display_name: '已停用主播', is_enabled: false, needs_bake: false, effective_enabled: false },
  ];
  assert.equal(isAvatarSelectable(sampleAvatars[0]), true);
  assert.equal(isAvatarSelectable(sampleAvatars[1]), false);
  assert.equal(isAvatarSelectable(sampleAvatars[2]), false);

  const createHtml = buildAvatarSelectOptionsHtml(sampleAvatars, '', 'zh', { disableUnavailable: true });
  assert.match(createHtml, /value="av_ready"[^>]*selected/);
  assert.match(createHtml, /value="av_unbaked"[^>]*disabled[^>]*>[^<]*\(需烘焙\)/);
  assert.match(createHtml, /value="av_off"[^>]*disabled[^>]*>[^<]*\(已停用\)/);

  // Edit mode preserving historical disabled avatar: av_off stays selectable & selected, av_unbaked stays disabled
  const editHtml = buildAvatarSelectOptionsHtml(sampleAvatars, 'av_off', 'zh', { disableUnavailable: true, currentId: 'av_off' });
  assert.match(editHtml, /value="av_off"[^>]*selected[^>]*>[^<]*\(已停用\)/);
  assert.equal(/value="av_off"[^>]*disabled/.test(editHtml), false);
  assert.match(editHtml, /value="av_unbaked"[^>]*disabled/);

  // 2. Voice, KB, and Role dropdowns disable inactive items while preserving currentId
  const vcHtml = buildVoiceSelectOptionsHtml(
    [
      { id: 'vc_on', display_name: '晓晓', provider_voice: 'zh-CN-XiaoxiaoNeural', is_enabled: true },
      { id: 'vc_off', display_name: '旧音色', provider_voice: 'old_v', is_enabled: false },
    ],
    'vc_off',
    'zh',
    { disableUnavailable: true, currentId: 'vc_off' },
  );
  assert.match(vcHtml, /value="vc_off"[^>]*selected[^>]*>[^<]*\(已停用\)/);
  assert.equal(/value="vc_off"[^>]*disabled/.test(vcHtml), false);

  const vcCreateHtml = buildVoiceSelectOptionsHtml(
    [
      { id: 'vc_off', display_name: '旧音色', provider_voice: 'old_v', is_enabled: false },
      { id: 'vc_on', display_name: '晓晓', provider_voice: 'zh-CN-XiaoxiaoNeural', is_enabled: true },
    ],
    '',
    'zh',
    { disableUnavailable: true },
  );
  assert.match(vcCreateHtml, /value="vc_off"[^>]*disabled[^>]*>[^<]*\(已停用\)/);
  assert.match(vcCreateHtml, /value="vc_on"[^>]*selected/);

  const kbHtml = buildKbSelectOptionsHtml(
    [
      { id: 'kb_on', name: '产品手册', is_enabled: true },
      { id: 'kb_off', name: '旧知识库', is_enabled: false },
    ],
    '',
    'zh',
    { disableUnavailable: true, emptyLabel: '不绑定' },
  );
  assert.match(kbHtml, /value="kb_off"[^>]*disabled[^>]*>[^<]*\(已停用\)/);

  const roleHtml = buildRoleSelectOptionsHtml(
    [
      { id: 'r_on', name: '默认角色', is_enabled: true },
      { id: 'r_off', name: '下线角色', is_enabled: false },
    ],
    '',
    'zh',
    { disableUnavailable: true },
  );
  assert.match(roleHtml, /value="r_off"[^>]*disabled[^>]*>[^<]*\(已停用\)/);
  assert.match(roleHtml, /value="r_on"[^>]*selected/);

  // 3. Static wiring checks on avatars.js, roles.js, role-workbench.js, devices.js
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  const rolesJs = fs.readFileSync(new URL('../web/admin/views/roles.js', import.meta.url), 'utf8');
  const wbJs = fs.readFileSync(new URL('../web/admin/role-workbench.js', import.meta.url), 'utf8');
  const devicesJs = fs.readFileSync(new URL('../web/admin/views/devices.js', import.meta.url), 'utf8');

  assert.ok(avatarsJs.includes('computeAvatarBakeViewModel'), 'avatars.js must call computeAvatarBakeViewModel');
  assert.ok(avatarsJs.includes('需烘焙'), 'avatars.js must display 需烘焙 badge for unbaked GPU avatars');
  assert.ok(avatarsJs.includes('需先在烘焙页完成全部底片烘焙'), 'avatars.js drawer must explain why enable/create-role is disabled');
  assert.ok(avatarsJs.includes('立即烘焙'), 'avatars.js must render 立即烘焙 when states need bake');
  assert.ok(rolesJs.includes('disableUnavailable: true'), 'roles.js must disable unavailable avatars/voices/kbs');
  assert.ok(wbJs.includes('disableUnavailable: true'), 'role-workbench.js must disable unavailable avatars');
  assert.ok(devicesJs.includes('buildRoleSelectOptionsHtml'), 'devices.js must disable inactive roles in picker');
});

test('kokoro_local default model_dir aligns with backend and dead tools i18n keys are removed', () => {
  for (const deadKey of ['addBtnTools', 'drawerAddTools']) {
    assert.equal(deadKey in DICT.zh, false, `Dead i18n key must not remain in zh: ${deadKey}`);
    assert.equal(deadKey in DICT.en, false, `Dead i18n key must not remain in en: ${deadKey}`);
  }

  const modelsJs = fs.readFileSync(new URL('../web/admin/models.js', import.meta.url), 'utf8');
  assert.equal(modelsJs.includes("'models/kokoro'"), false, 'models.js must not use stale models/kokoro path');
  assert.equal(modelsJs.includes('"models/kokoro"'), false, 'models.js must not use stale models/kokoro placeholder');
  assert.ok(
    modelsJs.includes('weights/kokoro-onnx/kokoro-int8-multi-lang-v1_1'),
    'models.js must align kokoro_local default model_dir with backend config',
  );
  assert.equal(modelsJs.includes('addBtnTools'), false, 'models.js must not reference removed addBtnTools');
  assert.equal(modelsJs.includes('drawerAddTools'), false, 'models.js must not reference removed drawerAddTools');
});

test('red-team P1 fixes (?v=38): flat /api/v1/emotions parsing, public /api/v1/backgrounds, role_id propagation, and bake completion refresh', () => {
  const stageAppJs = fs.readFileSync(new URL('../web/stage-app.js', import.meta.url), 'utf8');
  const webrtcJs = fs.readFileSync(new URL('../web/webrtc-client.js', import.meta.url), 'utf8');
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');

  // P1-2: flat /api/v1/emotions payload is parsed cleanly (not gated on non-existent data.profile)
  assert.ok(stageAppJs.includes('function extractEmotionProfilePayload(data)'), 'stage-app.js must define extractEmotionProfilePayload');
  assert.equal(stageAppJs.includes('if (data?.profile &&'), false, 'stage-app.js must not require nested data.profile wrapper');
  assert.equal(stageAppJs.includes('if (emoData?.profile)'), false, 'stage-app.js bootstrap must not require nested emoData.profile wrapper');

  // P1-3: role_id propagated to ASR transcribe, WS reconnect URL, and Mock TTS preview
  assert.ok(stageAppJs.includes('/api/v1/asr/transcribe?role_id='), 'stage-app.js must pass role_id to /api/v1/asr/transcribe');
  assert.ok(stageAppJs.includes('?role_id=${encodeURIComponent(currentRoleId)}'), 'stage-app.js must pass role_id on WS URL');
  assert.ok(stageAppJs.includes('playTTSPreview(msg.text, ttsEnabled, { roleId: currentRoleId })'), 'stage-app.js must pass roleId to playTTSPreview');
  assert.ok(webrtcJs.includes('payload.role_id = String(opts.roleId)'), 'webrtc-client.js must forward role_id in /api/v1/tts/preview');

  // P1-4: stage background switcher uses public read-only /api/v1/backgrounds
  assert.ok(stageAppJs.includes("fetch('/api/v1/backgrounds')"), 'stage-app.js must load public /api/v1/backgrounds');
  assert.equal(stageAppJs.includes("fetch('/api/v1/admin/backgrounds')"), false, 'stage-app.js must not call admin-only backgrounds route');

  // P1-5: bake completion refreshes currentAv before rendering terminal bake state
  assert.ok(avatarsJs.includes('transitionedToTerminal'), 'avatars.js must detect bake polling transition to terminal state');
  assert.ok(avatarsJs.includes('const avRes = await api.get(`/api/v1/admin/avatars/${encodeURIComponent(currentAv.id)}`)'), 'avatars.js must refresh currentAv on bake completion');
});

test('new chat (?v=38): clears context in-place without disconnecting WebRTC or WebSocket', () => {
  const stageAppJs = fs.readFileSync(new URL('../web/stage-app.js', import.meta.url), 'utf8');
  const startIdx = stageAppJs.indexOf('async function startNewChat()');
  assert.ok(startIdx >= 0, 'startNewChat must exist in stage-app.js');
  const fnBlock = stageAppJs.slice(startIdx, startIdx + 1800);
  assert.ok(fnBlock.includes("type: 'reset_context'"), 'startNewChat must send reset_context over open WS');
  assert.ok(fnBlock.includes('/reset'), 'startNewChat must fall back to POST /api/v1/session/:id/reset when WS is closed');
  assert.equal(fnBlock.includes('disconnectWebRTC'), false, 'startNewChat must not disconnect WebRTC');
  assert.equal(fnBlock.includes('prevWs?.close'), false, 'startNewChat must not close WebSocket');
  assert.equal(fnBlock.includes('/close'), false, 'startNewChat must not close session');
  assert.equal(fnBlock.includes("fetch('/api/v1/session'"), false, 'startNewChat must not recreate session');
  assert.ok(stageAppJs.includes("kind === 'context.cleared'"), 'stage-app.js must handle context.cleared event');
  assert.ok(stageAppJs.includes('clearedTurnIds'), 'stage-app.js must drop trailing packets from cleared turn IDs');
});

function buildTestZipBuffer(entries) {
  const locals = [];
  const centrals = [];
  let offset = 0;
  for (const { name, data, method = 0 } of entries) {
    const nameBytes = Buffer.from(name, 'utf8');
    const rawBytes = Buffer.isBuffer(data) ? data : Buffer.from(data, 'utf8');
    const compBytes = method === 8 ? zlib.deflateRawSync(rawBytes) : rawBytes;

    const lfh = Buffer.alloc(30 + nameBytes.length);
    lfh.writeUInt32LE(0x04034b50, 0);
    lfh.writeUInt16LE(20, 4);
    lfh.writeUInt16LE(0, 6);
    lfh.writeUInt16LE(method, 8);
    lfh.writeUInt32LE(0, 14);
    lfh.writeUInt32LE(compBytes.length, 18);
    lfh.writeUInt32LE(rawBytes.length, 22);
    lfh.writeUInt16LE(nameBytes.length, 26);
    lfh.writeUInt16LE(0, 28);
    nameBytes.copy(lfh, 30);

    const cd = Buffer.alloc(46 + nameBytes.length);
    cd.writeUInt32LE(0x02014b50, 0);
    cd.writeUInt16LE(20, 4);
    cd.writeUInt16LE(20, 6);
    cd.writeUInt16LE(0, 8);
    cd.writeUInt16LE(method, 10);
    cd.writeUInt32LE(0, 16);
    cd.writeUInt32LE(compBytes.length, 20);
    cd.writeUInt32LE(rawBytes.length, 24);
    cd.writeUInt16LE(nameBytes.length, 28);
    cd.writeUInt32LE(offset, 42);
    nameBytes.copy(cd, 46);

    locals.push(lfh, compBytes);
    centrals.push(cd);
    offset += lfh.length + compBytes.length;
  }
  const cdBuf = Buffer.concat(centrals);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt32LE(centrals.length, 8);
  eocd.writeUInt16LE(centrals.length, 8);
  eocd.writeUInt16LE(centrals.length, 10);
  eocd.writeUInt32LE(cdBuf.length, 12);
  eocd.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, cdBuf, eocd]);
}

test('one-click import (?v=41): manifest.poster priority, ZIP_STORED/ZIP_DEFLATED reader, and preview parser', async () => {
  const adminCss = fs.readFileSync(new URL('../web/admin/styles.css', import.meta.url), 'utf8');
  const avatarsJs = fs.readFileSync(new URL('../web/admin/views/avatars.js', import.meta.url), 'utf8');
  assert.match(adminCss, /\.callout-ok\s*\{/);
  assert.ok(avatarsJs.includes('readManifestFromZipFile'), 'avatars.js must call readManifestFromZipFile');
  assert.ok(avatarsJs.includes('parseTalkAliveManifestPreview'), 'avatars.js must call parseTalkAliveManifestPreview');
  assert.ok(avatarsJs.includes("kind === 'ok'"), 'avatars.js setPrecheck must handle ok kind');

  // 1. manifest.poster priority + traversal guard
  assert.equal(
    getAvatarPosterUrl({
      avatar_key: 'demo_girl',
      storage_dir: 'data/avatars/demo_girl',
      manifest: { poster: 'poster.jpg', asset_base_url: '/data/avatars/demo_girl' },
    }),
    '/data/avatars/demo_girl/poster.jpg',
  );
  assert.equal(
    getAvatarPosterUrl({
      avatar_key: 'demo_evil',
      storage_dir: 'data/avatars/demo_evil',
      manifest: { poster: '../secret.jpg', asset_base_url: '/data/avatars/demo_evil' },
    }),
    '',
  );

  // 2. ZIP_STORED fast path at offset 0 (via Blob slice)
  const storedManifest = {
    schema_version: '1.2',
    talkalive_import_bundle: true,
    prebuilt_25fps_cfr: true,
    display_name: '展厅绿幕女顾问',
    scene_preset: 'showroom_explain',
    avatar_style: 'realistic',
    lip_mode: 'closed_lips',
    background_preset: 'green_screen',
    chroma_key_recommended: true,
    fps: 25,
    states: { idle: { video: 'a_idle.mp4' }, welcome: { video: 'a_welcome.mp4' } },
  };
  const storedZip = buildTestZipBuffer([
    { name: 'manifest.json', data: JSON.stringify(storedManifest), method: 0 },
    { name: 'a_idle.mp4', data: Buffer.alloc(1024, 1), method: 0 },
  ]);
  const parsedStored = await readManifestFromZipFile(new Blob([storedZip]));
  assert.deepEqual(parsedStored, storedManifest);
  const previewStored = parseTalkAliveManifestPreview(parsedStored, 'zh');
  assert.equal(previewStored.display_name, '展厅绿幕女顾问');
  assert.equal(previewStored.scene, 'showroom_presenter');
  assert.equal(previewStored.background_preset, 'green_screen');
  assert.equal(previewStored.state_count, 2);
  assert.ok(previewStored.message.includes('已识别 TalkAlive 标准形象包'));
  assert.ok(previewStored.message.includes('纯绿幕'));

  // 3. ZIP_DEFLATED fallback inside subdirectory via EOCD -> Central Directory
  const deflatedManifest = {
    schema_version: '1.2',
    talkalive_import_bundle: true,
    display_name: '3D 实景主播',
    scene: 'stylized_3d',
    avatar_style: 'stylized_3d',
    background_preset: 'real_scene',
    fps: 30,
    states: { idle: { video: 'b_idle.mp4' } },
  };
  const deflatedZip = buildTestZipBuffer([
    { name: 'pack/other.txt', data: 'noop', method: 0 },
    { name: 'pack/manifest.json', data: JSON.stringify(deflatedManifest), method: 8 },
  ]);
  const parsedDeflatedBytes = await extractManifestFromZipBytes(new Uint8Array(deflatedZip));
  assert.deepEqual(parsedDeflatedBytes, deflatedManifest);
  const parsedDeflatedBlob = await readManifestFromZipFile(new Blob([deflatedZip]));
  assert.deepEqual(parsedDeflatedBlob, deflatedManifest);
  const previewDeflated = parseTalkAliveManifestPreview(parsedDeflatedBlob, 'zh');
  assert.equal(previewDeflated.scene, 'stylized_3d');
  assert.equal(previewDeflated.avatar_style, 'stylized_3d');
  assert.equal(previewDeflated.lip_mode, 'animated_talk');
  assert.equal(previewDeflated.background_preset, 'real_scene');
  assert.ok(previewDeflated.message.includes('固定实景'));
});

test('gpu stage switch menu (?v=43): switches strictly by role and filters out unbaked avatars when GPU WebRTC mode is active', () => {
  const stageAppJs = fs.readFileSync(new URL('../web/stage-app.js', import.meta.url), 'utf8');
  assert.ok(stageAppJs.includes('function isAvatarAvailableForStage(key)'), 'stage-app.js must define isAvatarAvailableForStage');
  assert.ok(
    stageAppJs.includes("av.needs_bake === true || av.effective_enabled === false"),
    'isAvatarAvailableForStage must exclude needs_bake/effective_enabled=false avatars in GPU mode',
  );
  assert.ok(
    stageAppJs.includes('!r.avatar_key || isAvatarAvailableForStage(r.avatar_key) || r.id === currentRoleId'),
    'renderSwitchMenu must filter roles via isAvatarAvailableForStage',
  );
  assert.equal(stageAppJs.includes('dataset.switchAvatar'), false, 'renderSwitchMenu must not expose quick avatar switching');
  assert.ok(stageAppJs.includes('function isZeroBakeAvatar('), 'stage-app.js must classify zero-bake 3D avatars');
  assert.ok(stageAppJs.includes("reason: 'switch_zero_bake'"), 'switching to zero-bake 3D must release GPU WebRTC cleanly');
  assert.ok(stageAppJs.includes("reason: 'switch_realistic'"), 'switching back to baked realistic avatar must reconnect GPU WebRTC');
});

test('green-screen demo auto-carousel (?v=43): lightbox + stage / contracts, Red Line #2 CSS, i18n, and cleanup hooks', () => {
  const adminCss = fs.readFileSync(new URL('../web/admin/styles.css', import.meta.url), 'utf8');
  const lbJs = fs.readFileSync(new URL('../web/admin/views/avatar-demo-lightbox.js', import.meta.url), 'utf8');
  const stageAppJs = fs.readFileSync(new URL('../web/stage-app.js', import.meta.url), 'utf8');
  const indexHtml = fs.readFileSync(new URL('../web/index.html', import.meta.url), 'utf8');
  const testCss = fs.readFileSync(new URL('../web/test-page.css', import.meta.url), 'utf8');

  // Bilingual i18n keys for lightbox green-screen carousel
  for (const key of ['demoBgAuto', 'demoBgAutoActive', 'demoBgAutoTitle', 'demoBgOriginal', 'demoBgOriginalShort', 'demoBgEmpty', 'demoBgWebglFallback']) {
    assert.ok(key in DICT.zh && key in DICT.en, `Missing bilingual i18n key: ${key}`);
  }

  // Admin lightbox WebGL2 Red Line #2 & lifecycle hooks
  assert.match(adminCss, /\.demo-lightbox-stage\.is-chroma-active\s+\.demo-lightbox-media\s*\{[^}]*opacity:\s*0\s*!important/);
  assert.equal(/\.demo-lightbox-stage\.is-chroma-active\s+\.demo-lightbox-media\s*\{[^}]*display:\s*none/.test(adminCss), false);
  assert.ok(lbJs.includes('isAvatarGreenScreen(av)'), 'lightbox must strictly gate green-screen carousel via isAvatarGreenScreen(av)');
  assert.ok(lbJs.includes('crossorigin="anonymous"'), 'lightbox video must set crossorigin="anonymous" for WebGL2 texImage2D');
  assert.ok(lbJs.includes('ChromaKeyCompositor'), 'lightbox must integrate ChromaKeyCompositor');
  assert.ok(lbJs.includes('BackgroundCarouselController'), 'lightbox must integrate BackgroundCarouselController');
  assert.ok(lbJs.includes("window.addEventListener('pagehide'"), 'lightbox must clean up on pagehide');
  assert.ok(lbJs.includes("window.addEventListener('beforeunload'"), 'lightbox must clean up on beforeunload');

  // Stage / auto-carousel DOM, CSS & zero-DB-write hooks
  assert.ok(indexHtml.includes('id="stageBgAutoBtn"'));
  assert.ok(stageAppJs.includes('stageBgCarousel.dispose()'));
  assert.ok(stageAppJs.includes('stopStageBgCarousel()'));
  assert.match(testCss, /\.stage-bg-auto-btn\s*\{/);
  assert.match(testCss, /\.stage-bg-layer-slot\s*\{[\s\S]*transition:\s*opacity/);
});
