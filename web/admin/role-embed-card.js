/**
 * Role Embed & OBS Configuration Card (UI-06c) + Full Role Clone Dialog (UI-06b).
 * Extracted out of role-workbench.js per PRD v2.1 §2.1 single-file split red line.
 */

import { escapeHtml } from '/admin/static/api.js?v=43';

const STRICT_ORIGIN_RE = /^https?:\/\/[^/*\s?#]+(?::\d{1,5})?$/i;

export function isValidEmbedOrigin(raw) {
  const cleaned = String(raw || '').trim().replace(/\/+$/, '');
  if (!cleaned || cleaned.includes('*')) return false;
  if (!STRICT_ORIGIN_RE.test(cleaned)) return false;
  try {
    const u = new URL(cleaned);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return false;
    if (u.pathname && u.pathname !== '/') return false;
    if (u.search || u.hash || u.username || u.password) return false;
    return true;
  } catch {
    return false;
  }
}

export function normalizeEmbedOrigin(raw) {
  const cleaned = String(raw || '').trim().replace(/\/+$/, '');
  if (!isValidEmbedOrigin(cleaned)) return '';
  return new URL(cleaned).origin;
}

export function buildRoleEmbedSnippet({
  origin = typeof location !== 'undefined' ? location.origin : 'https://your-host.example.com',
  roleId = 'role_default',
  mode = 'fab',
  theme = 'light',
  position = 'bottom-right',
  mic = 'off',
  lang = 'zh',
} = {}) {
  const cleanOrigin = String(origin || 'https://your-host.example.com').replace(/\/+$/, '');
  const encRole = encodeURIComponent(roleId || 'role_default');
  if (mode === 'obs') {
    return `${cleanOrigin}/?embed=1&transparent=1&mic=off&controls=0&role=${encRole}`;
  }
  const safeTheme = theme === 'dark' ? 'dark' : 'light';
  const safePos = position === 'bottom-left' ? 'bottom-left' : 'bottom-right';
  const safeMic = mic === 'on' ? 'on' : 'off';
  const safeLang = lang === 'en' ? 'en' : 'zh';
  return [
    `<script src="${cleanOrigin}/talkalive-embed.js" defer></script>`,
    `<talkalive-stage`,
    `  server="${cleanOrigin}"`,
    `  role="${roleId || 'role_default'}"`,
    `  mode="${mode}"`,
    `  theme="${safeTheme}"`,
    `  position="${safePos}"`,
    `  mic="${safeMic}"`,
    `  lang="${safeLang}"`,
    `></talkalive-stage>`,
  ].join('\n');
}

export function openCloneRoleModal({
  role,
  api,
  lang = 'zh',
  openModal,
  closeModal,
  toast,
  showError,
  onCloned = () => {},
}) {
  const en = lang === 'en';
  const defaultName = `${role.name} (2)`;
  openModal(en ? 'Clone Role (Full Config)' : '复制角色（全量配置）', `
    <form id="taCloneRoleForm">
      <p class="ta-clone-hint">${escapeHtml(en
        ? 'Deep-copies system prompt, avatar, voice, 4-slot model bindings, knowledge base, emotion overrides, background, allowed origins, and embed settings.'
        : '将完整深拷贝提示词、形象、音色、4 槽位模型绑定、知识库、情绪覆盖、背景图、域名白名单与嵌入配置（新角色不会覆盖默认角色）。')}</p>
      <div class="field">
        <label for="taCloneNameInput">${escapeHtml(en ? 'New Role Name' : '新角色名称')}</label>
        <input class="input" id="taCloneNameInput" name="name" maxlength="120" value="${escapeHtml(defaultName)}" required />
      </div>
      <div class="modal-footer">
        <button type="button" class="btn" id="taCloneCancelBtn">${escapeHtml(en ? 'Cancel' : '取消')}</button>
        <button type="submit" class="btn btn-primary" id="taCloneConfirmBtn">${escapeHtml(en ? 'Confirm Clone' : '确认复制')}</button>
      </div>
    </form>
  `, (body) => {
    body.querySelector('#taCloneCancelBtn').onclick = closeModal;
    body.querySelector('#taCloneRoleForm').onsubmit = async (e) => {
      e.preventDefault();
      const submitBtn = body.querySelector('#taCloneConfirmBtn');
      const nameVal = String(body.querySelector('#taCloneNameInput')?.value || '').trim();
      submitBtn.disabled = true;
      try {
        const res = await api.post(`/api/v1/admin/roles/${encodeURIComponent(role.id)}/clone`, {
          ...(nameVal ? { name: nameVal } : {}),
        });
        closeModal();
        const cloned = res?.role;
        toast(en
          ? `Cloned full role config: ${cloned?.name || defaultName}`
          : `已复制完整角色配置：${cloned?.name || defaultName}`);
        await onCloned(cloned);
      } catch (err) {
        submitBtn.disabled = false;
        showError(err);
      }
    };
  });
}

export function mountRoleEmbedCard(slotEl, {
  role,
  api,
  lang = 'zh',
  toast,
  showError,
  onSaved = () => {},
}) {
  if (!slotEl || !role) return;
  const en = lang === 'en';
  const initCfg = role.embed_config && typeof role.embed_config === 'object' ? { ...role.embed_config } : {};

  let activeMode = ['obs', 'fab', 'compact', 'full'].includes(initCfg.default_mode)
    ? initCfg.default_mode
    : 'fab';
  let theme = initCfg.theme === 'dark' ? 'dark' : 'light';
  let position = initCfg.position === 'bottom-left' ? 'bottom-left' : 'bottom-right';
  let mic = initCfg.mic === 'on' ? 'on' : 'off';
  let kioskIdleResetS = Number(initCfg.kiosk_idle_reset_s || 60);
  let idleIcebreakerS = Number(initCfg.idle_icebreaker_s || 0);
  let origins = Array.isArray(role.allowed_origins)
    ? role.allowed_origins.map((v) => ({ value: String(v), valid: isValidEmbedOrigin(v) }))
    : [];
  const initPrompts = Array.isArray(role.quick_prompts) ? role.quick_prompts : [];
  let prompts = [
    String(initPrompts[0] || ''),
    String(initPrompts[1] || ''),
    String(initPrompts[2] || ''),
  ];

  const isGreenScreen = role.avatar_background_preset === 'green_screen';

  const render = () => {
    const snippet = buildRoleEmbedSnippet({
      origin: typeof location !== 'undefined' ? location.origin : 'https://your-host.example.com',
      roleId: role.id,
      mode: activeMode,
      theme,
      position,
      mic,
      lang,
    });
    const hasInvalidOrigin = origins.some((o) => !o.valid);

    slotEl.innerHTML = `
      <section class="wb-card ta-embed-cfg-card" id="taRoleEmbedCard">
        <div class="ta-embed-cfg-head">
          <div>
            <h2 class="ta-embed-cfg-title">${escapeHtml(en ? 'Embed Widget & OBS Transparent Source' : '嵌入与 OBS 直播源')}</h2>
            <p class="ta-embed-cfg-sub">${escapeHtml(en
              ? 'Generate zero-build <talkalive-stage> embed snippets or Alpha-transparent OBS Browser Source URLs with strict origin allowlists.'
              : '一键生成零构建 <talkalive-stage> 悬浮球代码或 OBS 真透明直播源链接，支持域名白名单与快捷追问配置。')}</p>
          </div>
          <div class="plp-seg" role="tablist" aria-label="${escapeHtml(en ? 'Embed mode' : '嵌入形态')}">
            ${[
              ['obs', en ? 'OBS Transparent' : 'OBS 透明源'],
              ['fab', en ? 'Floating (fab)' : '悬浮球 (fab)'],
              ['compact', en ? 'Compact Card' : '紧凑卡 (compact)'],
              ['full', en ? 'Full Drawer' : '大窗 (full)'],
            ].map(([m, label]) => `
              <button type="button" class="plp-seg-btn ${activeMode === m ? 'active' : ''}" data-embed-mode="${m}">${escapeHtml(label)}</button>
            `).join('')}
          </div>
        </div>

        <div class="ta-embed-cfg-grid">
          <div class="ta-embed-cfg-col">
            <div class="field">
              <label>${escapeHtml(en ? 'Allowed Origins (Strict Allowlist)' : '允许嵌入的域名白名单（allowed_origins）')}</label>
              <div class="ta-origin-input-row">
                <input type="text" class="input mono" id="taOriginInput" placeholder="https://example.com" />
                <button type="button" class="btn btn-sm" id="taAddOriginBtn">${escapeHtml(en ? 'Add' : '添加')}</button>
              </div>
              <div class="field-help">${escapeHtml(en
                ? 'Must start with http:// or https:// with no path or wildcard (*).'
                : '须为严格 http(s)://host[:port]，禁止路径或通配符 *；缺失或 null Origin 在公网短效 Token 模式下将被 403 拒绝。')}</div>
              <div class="ta-origin-chips" id="taOriginChips">
                ${origins.length === 0
                  ? `<span class="ta-origin-empty">${escapeHtml(en ? 'No origin restrictions configured' : '尚未添加域名白名单')}</span>`
                  : origins.map((item, idx) => `
                    <span class="ta-origin-chip mono ${item.valid ? '' : 'is-invalid'}" title="${escapeHtml(item.valid ? item.value : (en ? 'Invalid origin format' : '非法 Origin 格式'))}">
                      <span>${escapeHtml(item.value)}</span>
                      <button type="button" class="ta-origin-del" data-del-origin="${idx}" aria-label="Remove">×</button>
                    </span>
                  `).join('')}
              </div>
            </div>

            <div class="form-row">
              <div class="field">
                <label>${escapeHtml(en ? 'Theme' : '主题风格')}</label>
                <select class="select" id="taEmbedTheme">
                  <option value="light" ${theme === 'light' ? 'selected' : ''}>${escapeHtml(en ? 'Light' : '温白浅色 (light)')}</option>
                  <option value="dark" ${theme === 'dark' ? 'selected' : ''}>${escapeHtml(en ? 'Dark' : '精密暗色 (dark)')}</option>
                </select>
              </div>
              <div class="field">
                <label>${escapeHtml(en ? 'Position' : '挂载位置')}</label>
                <select class="select" id="taEmbedPos">
                  <option value="bottom-right" ${position === 'bottom-right' ? 'selected' : ''}>${escapeHtml(en ? 'Bottom Right' : '右下角')}</option>
                  <option value="bottom-left" ${position === 'bottom-left' ? 'selected' : ''}>${escapeHtml(en ? 'Bottom Left' : '左下角')}</option>
                </select>
              </div>
            </div>

            <div class="form-row">
              <div class="field">
                <label>${escapeHtml(en ? 'Default Microphone' : '默认麦克风权限')}</label>
                <select class="select" id="taEmbedMic">
                  <option value="off" ${mic === 'off' ? 'selected' : ''}>${escapeHtml(en ? 'Off (Zero prompt)' : '关闭（零权限弹窗）')}</option>
                  <option value="on" ${mic === 'on' ? 'selected' : ''}>${escapeHtml(en ? 'On' : '开启')}</option>
                </select>
              </div>
              <div class="field">
                <label>${escapeHtml(en ? 'Kiosk Auto-Reset (s)' : 'Kiosk 静默归位 (秒)')}</label>
                <input type="number" class="input mono" id="taEmbedKioskReset" min="15" max="600" value="${escapeHtml(kioskIdleResetS)}" />
              </div>
            </div>

            <div class="field">
              <label>${escapeHtml(en ? '3 Quick Prompt Cards (Stage & Kiosk)' : '3 条快捷追问卡（前台 / Kiosk 动态渲染）')}</label>
              <div class="ta-prompts-stack">
                ${prompts.map((p, idx) => `
                  <input type="text" class="input" data-quick-prompt="${idx}" maxlength="160" placeholder="${escapeHtml(en ? `Prompt ${idx + 1}` : `快捷追问 ${idx + 1}`)}" value="${escapeHtml(p)}" />
                `).join('')}
              </div>
            </div>

            <div class="ta-embed-cfg-actions">
              <button type="button" class="btn btn-primary btn-sm" id="taSaveEmbedCfgBtn" ${hasInvalidOrigin ? 'disabled' : ''}>
                ${escapeHtml(en ? 'Save Embed & Prompts' : '保存嵌入与追问配置')}
              </button>
              ${hasInvalidOrigin ? `<span class="ta-embed-err-inline">${escapeHtml(en ? 'Remove invalid origin chips first' : '请先移除红色非法域名项')}</span>` : ''}
            </div>
          </div>

          <div class="ta-embed-cfg-col">
            <div class="field">
              <label>${escapeHtml(activeMode === 'obs'
                ? (en ? 'OBS Browser Source URL (Alpha Transparent)' : 'OBS Browser Source 透明链接')
                : (en ? 'Zero-Build Embed Snippet' : '零构建官网嵌入代码'))}</label>
              <pre class="ta-code-box mono" id="taEmbedCodeBox">${escapeHtml(snippet)}</pre>
              <div class="ta-embed-copy-row">
                <button type="button" class="btn btn-primary btn-sm" id="taCopyEmbedBtn">
                  ${escapeHtml(activeMode === 'obs' ? (en ? 'Copy OBS URL' : '复制 OBS 链接') : (en ? 'Copy Embed Code' : '一键复制代码'))}
                </button>
              </div>
            </div>

            ${activeMode === 'obs' ? `
              <div class="callout ${isGreenScreen ? '' : 'callout-warn'}">
                ${escapeHtml(isGreenScreen
                  ? (en
                    ? 'Current avatar is green-screen ready: forceTransparent=true locks WebGL2 chroma-keying with Alpha=0 and 0 microphone prompts.'
                    : '当前角色绑定形象为绿幕底片：OBS 链接自动锁定 forceTransparent=true，保持真 Alpha=0 输出且零麦克风权限弹窗。')
                  : (en
                    ? 'Notice: Current avatar is not a green-screen pack. Stage background stays transparent, while solid backdrop pixels remain visible.'
                    : '提示：当前形象非绿幕底片，OBS 链接仅透明化舞台容器背景，建议切换绿幕形象以获得完整人像透明抠像。'))}
              </div>
            ` : `
              <div class="callout">
                ${escapeHtml(en
                  ? 'Public deployment security: mint a short-lived tast_* token server-side via POST /api/v1/session/token (TALKALIVE_ADMIN_TOKEN only) and pass it via el.setToken(token).'
                  : '公网安全提醒：对外挂载请由业务后端持 TALKALIVE_ADMIN_TOKEN 调用 POST /api/v1/session/token 签发短效 tast_* 票据，并通过 el.setToken(token) 注入，严禁暴露 Admin Token。')}
              </div>
            `}
          </div>
        </div>
      </section>
    `;

    slotEl.querySelectorAll('[data-embed-mode]').forEach((btn) => {
      btn.onclick = () => {
        activeMode = btn.dataset.embedMode;
        render();
      };
    });

    const addOrigin = () => {
      const inp = slotEl.querySelector('#taOriginInput');
      const raw = String(inp?.value || '').trim();
      if (!raw) return;
      const valid = isValidEmbedOrigin(raw);
      const val = valid ? normalizeEmbedOrigin(raw) : raw;
      if (!origins.some((o) => o.value === val)) {
        origins = [...origins, { value: val, valid }];
      }
      render();
    };

    slotEl.querySelector('#taAddOriginBtn')?.addEventListener('click', addOrigin);
    slotEl.querySelector('#taOriginInput')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        addOrigin();
      }
    });
    slotEl.querySelectorAll('[data-del-origin]').forEach((btn) => {
      btn.onclick = () => {
        const idx = Number(btn.dataset.delOrigin);
        origins = origins.filter((_, i) => i !== idx);
        render();
      };
    });

    slotEl.querySelector('#taEmbedTheme')?.addEventListener('change', (e) => {
      theme = e.target.value === 'dark' ? 'dark' : 'light';
      render();
    });
    slotEl.querySelector('#taEmbedPos')?.addEventListener('change', (e) => {
      position = e.target.value === 'bottom-left' ? 'bottom-left' : 'bottom-right';
      render();
    });
    slotEl.querySelector('#taEmbedMic')?.addEventListener('change', (e) => {
      mic = e.target.value === 'on' ? 'on' : 'off';
      render();
    });
    slotEl.querySelector('#taEmbedKioskReset')?.addEventListener('input', (e) => {
      kioskIdleResetS = Math.max(15, Math.min(600, Number(e.target.value) || 60));
    });
    slotEl.querySelectorAll('[data-quick-prompt]').forEach((inp) => {
      inp.addEventListener('input', () => {
        const idx = Number(inp.dataset.quickPrompt);
        prompts[idx] = inp.value;
      });
    });

    slotEl.querySelector('#taCopyEmbedBtn')?.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(snippet);
        toast(en ? 'Copied to clipboard' : '已复制到剪贴板');
      } catch {
        toast(en ? 'Copy failed — select manually' : '复制失败，请手动复制');
      }
    });

    slotEl.querySelector('#taSaveEmbedCfgBtn')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const cleanOrigins = origins.filter((o) => o.valid).map((o) => o.value);
        const cleanPrompts = prompts.map((p) => p.trim()).filter(Boolean);
        const nextEmbedCfg = {
          ...initCfg,
          default_mode: activeMode,
          theme,
          position,
          mic,
          kiosk_idle_reset_s: Math.max(15, Math.min(600, Number(kioskIdleResetS) || 60)),
          idle_icebreaker_s: Math.max(0, Number(idleIcebreakerS) || 0),
        };
        const res = await api.put(`/api/v1/admin/roles/${encodeURIComponent(role.id)}`, {
          allowed_origins: cleanOrigins,
          quick_prompts: cleanPrompts,
          embed_config: nextEmbedCfg,
        });
        toast(en ? 'Embed & prompt settings saved' : '嵌入与快捷追问配置已保存');
        await onSaved(res?.role);
      } catch (err) {
        showError(err);
      } finally {
        btn.disabled = false;
      }
    });
  };

  render();
}
