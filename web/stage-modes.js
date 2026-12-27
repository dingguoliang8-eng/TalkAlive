/**
 * TalkAlive v1.1 Unified Stage Surface Mode Matrix (standard | embed | obs | kiosk).
 * Single source of truth for URL/Hash mode parsing and capability flags.
 */

export const SURFACE_MODES = Object.freeze({
  STANDARD: 'standard',
  EMBED: 'embed',
  OBS: 'obs',
  KIOSK: 'kiosk',
});

function parseHashParams(rawHash) {
  const cleaned = String(rawHash || '').replace(/^#/, '').trim();
  if (!cleaned) return new URLSearchParams();
  return new URLSearchParams(cleaned);
}

function clampInt(val, min, max, fallback) {
  const n = Number.parseInt(String(val ?? ''), 10);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, n));
}

function normalizeOriginSafe(raw) {
  const s = String(raw || '').trim();
  if (!s || s.toLowerCase() === 'null') return '';
  try {
    const u = new URL(s);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return '';
    return u.origin;
  } catch {
    return '';
  }
}

export function parseStageSurfaceMode(
  search = typeof window !== 'undefined' ? window.location?.search : '',
  hash = typeof window !== 'undefined' ? window.location?.hash : '',
) {
  const qs = new URLSearchParams(String(search || ''));
  const hs = parseHashParams(hash);

  const isKiosk = qs.get('kiosk') === '1' || qs.get('kiosk') === 'true';
  const isEmbed = !isKiosk && (qs.get('embed') === '1' || qs.get('embed') === 'true');
  const transparentParam = qs.get('transparent') === '1' || qs.get('transparent') === 'true';
  const isObs = isEmbed && transparentParam && (qs.get('controls') === '0' || qs.get('controls') === 'false' || qs.get('obs') === '1' || !qs.has('controls'));

  let mode = SURFACE_MODES.STANDARD;
  if (isKiosk) mode = SURFACE_MODES.KIOSK;
  else if (isObs) mode = SURFACE_MODES.OBS;
  else if (isEmbed) mode = SURFACE_MODES.EMBED;

  const forceTransparent = mode === SURFACE_MODES.OBS || (mode === SURFACE_MODES.EMBED && transparentParam);

  let controls = true;
  if (mode === SURFACE_MODES.OBS) {
    controls = qs.get('controls') === '1';
  } else if (mode === SURFACE_MODES.EMBED) {
    controls = qs.get('controls') !== '0' && qs.get('controls') !== 'false';
  }

  const rawMic = String(qs.get('mic') || '').trim().toLowerCase();
  let mic = 'auto';
  if (mode === SURFACE_MODES.OBS) {
    mic = 'off';
  } else if (mode === SURFACE_MODES.EMBED) {
    mic = rawMic === 'on' ? 'on' : 'off';
  } else if (mode === SURFACE_MODES.KIOSK) {
    mic = rawMic === 'off' ? 'off' : 'on';
  } else if (rawMic === 'on' || rawMic === 'off') {
    mic = rawMic;
  }

  const rawTheme = String(qs.get('theme') || hs.get('theme') || 'light').trim().toLowerCase();
  const theme = rawTheme === 'dark' ? 'dark' : 'light';

  const rawLang = String(qs.get('lang') || hs.get('lang') || '').trim().toLowerCase();
  const lang = rawLang.startsWith('en') ? 'en' : (rawLang.startsWith('zh') ? 'zh' : '');

  const enableBridge = mode === SURFACE_MODES.EMBED || mode === SURFACE_MODES.OBS;
  const roleId = String(qs.get('role') || qs.get('role_id') || '').trim();
  const parentOrigin = enableBridge ? normalizeOriginSafe(qs.get('parent_origin') || '') : '';
  const idleResetS = clampInt(qs.get('idle_reset') || hs.get('idle_reset'), 15, 600, 60);

  // Security red line: NEVER accept ?device_token= in URL query (logs leak).
  const rejectedQueryDeviceToken = qs.has('device_token') && Boolean(String(qs.get('device_token') || '').trim());
  const hashDeviceToken = String(hs.get('device_token') || '').trim();

  // Short-lived tast_* token:
  // - In embed/standard/kiosk modes (or OBS with parentOrigin bridge), URL #token= injection is FORBIDDEN;
  //   embed tokens MUST arrive via parent postMessage verified against ev.source === window.parent && ev.origin.
  // - Top-level OBS Browser Source (no parent window / no parent_origin) may supply #token=tast_*.
  const hashToken = String(hs.get('token') || hs.get('session_token') || '').trim();
  const queryToken = String(qs.get('token') || qs.get('session_token') || '').trim();
  const allowUrlSessionToken = mode === SURFACE_MODES.OBS && !parentOrigin;
  const initialToken = allowUrlSessionToken
    ? ((hashToken.startsWith('tast_') ? hashToken : '') || (queryToken.startsWith('tast_') ? queryToken : ''))
    : '';
  const hadQueryToken = Boolean(queryToken);

  return Object.freeze({
    mode,
    embed: mode === SURFACE_MODES.EMBED,
    obs: mode === SURFACE_MODES.OBS,
    kiosk: mode === SURFACE_MODES.KIOSK,
    standard: mode === SURFACE_MODES.STANDARD,
    forceTransparent,
    controls,
    mic,
    theme,
    lang,
    roleId,
    parentOrigin,
    idleResetS,
    showHeader: mode === SURFACE_MODES.STANDARD,
    showAdminEntry: mode === SURFACE_MODES.STANDARD,
    showRoleSwitcher: mode === SURFACE_MODES.STANDARD,
    showBgControls: mode === SURFACE_MODES.STANDARD,
    showHud: mode === SURFACE_MODES.STANDARD || (mode === SURFACE_MODES.EMBED && qs.get('hud') === '1'),
    enableBridge,
    enableKiosk: mode === SURFACE_MODES.KIOSK,
    allowWsRoleSwitch: mode === SURFACE_MODES.STANDARD,
    rejectedQueryDeviceToken,
    hashDeviceToken,
    initialToken,
    hadQueryToken,
  });
}

export function applySurfaceModeDocumentClasses(doc, surfaceMode) {
  if (!doc?.documentElement || !doc?.body || !surfaceMode) return;
  const html = doc.documentElement;
  const body = doc.body;
  html.setAttribute('data-ta-mode', surfaceMode.mode);
  html.setAttribute('data-ta-theme', surfaceMode.theme);
  body.classList.toggle('ta-mode-obs', surfaceMode.obs);
  body.classList.toggle('ta-mode-embed', surfaceMode.embed);
  body.classList.toggle('ta-mode-kiosk', surfaceMode.kiosk);
  body.classList.toggle('ta-force-transparent', surfaceMode.forceTransparent);
  body.classList.toggle('ta-no-controls', !surfaceMode.controls);
  if (surfaceMode.forceTransparent) {
    html.style.background = 'transparent';
    body.style.background = 'transparent';
  }
}
