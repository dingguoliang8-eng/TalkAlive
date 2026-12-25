/**
 * Lightweight zero-build API client and safe DOM utilities for TalkAlive Studio.
 */

export function escapeHtml(raw) {
  return String(raw ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

export function formatIsoTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString();
}

export function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KiB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MiB`;
}

export function parseApiError(status, payload) {
  if (payload && typeof payload === 'object') {
    return {
      status,
      code: String(payload.code || `HTTP_${status}`),
      message: String(payload.message || payload.detail || `Request failed (${status})`),
    };
  }
  return {
    status,
    code: `HTTP_${status}`,
    message: `Request failed (${status})`,
  };
}

export function buildCurlHeartbeat(origin, token, roleId = '') {
  const body = JSON.stringify({ client_version: '1.0.0', ...(roleId ? { role_id: roleId } : {}) });
  return `curl -X POST "${origin}/api/v1/device/heartbeat" \\\n  -H "Authorization: Bearer ${token}" \\\n  -H "Content-Type: application/json" \\\n  -d '${body}'`;
}

export function createApiClient({
  fetchImpl = (...args) => fetch(...args),
  onUnauthorized = () => {
    if (typeof location !== 'undefined') location.href = '/admin/login';
  },
  onSetupRequired = () => {
    if (typeof location !== 'undefined') location.href = '/setup';
  },
} = {}) {
  let csrfToken = '';

  async function request(path, options = {}) {
    const method = String(options.method || 'GET').toUpperCase();
    const headers = new Headers(options.headers || {});
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method) && csrfToken) {
      headers.set('X-CSRF-Token', csrfToken);
    }
    let body = options.body;
    if (body && !(body instanceof FormData) && typeof body === 'object') {
      headers.set('Content-Type', 'application/json');
      body = JSON.stringify(body);
    }

    const resp = await fetchImpl(path, {
      ...options,
      method,
      headers,
      body,
      credentials: 'same-origin',
    });

    if (options.rawResponse) {
      if (!resp.ok) {
        let errPayload = null;
        try {
          errPayload = await resp.json();
        } catch {
          errPayload = null;
        }
        throw parseApiError(resp.status, errPayload);
      }
      return resp;
    }

    let payload = null;
    try {
      payload = await resp.json();
    } catch {
      payload = null;
    }

    if (!resp.ok) {
      const err = parseApiError(resp.status, payload);
      if (resp.status === 401 && !options.skipAuthRedirect) onUnauthorized(err);
      if (resp.status === 403 && err.code === 'SETUP_REQUIRED' && !options.skipAuthRedirect) {
        onSetupRequired(err);
      }
      throw err;
    }
    return payload;
  }

  return {
    getCsrfToken: () => csrfToken,
    setCsrfToken: (token) => {
      csrfToken = String(token || '');
    },
    get: (path, opts) => request(path, { ...opts, method: 'GET' }),
    post: (path, body, opts) => request(path, { ...opts, method: 'POST', body }),
    put: (path, body, opts) => request(path, { ...opts, method: 'PUT', body }),
    patch: (path, body, opts) => request(path, { ...opts, method: 'PATCH', body }),
    del: (path, opts) => request(path, { ...opts, method: 'DELETE' }),
    raw: (path, opts) => request(path, { ...opts, rawResponse: true }),
  };
}
