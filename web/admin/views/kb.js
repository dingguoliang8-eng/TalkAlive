/**
 * Knowledge Base View (#kb) — Pure Light Precision Split Workspace (?v=43).
 * Follows the single enabled knowledge plugin from model-configs (local_docs BM25 or read-only RAGFlow).
 */

import {
  escapeHtml,
  formatBytes,
  resolveActiveKnowledgePlugin,
} from '/admin/static/api.js?v=43';
import { t } from '/admin/static/i18n.js?v=43';
import {
  DEFAULT_PAGE_SIZE,
  bindPaginationEvents,
  clampPage,
  paginateItems,
  renderPaginationHtml,
  shouldShowTableChrome,
} from '/admin/static/pagination.js?v=43';
import {
  KB_BOOK_ICON,
  SEARCH_ICON_13,
  SEARCH_ICON_14,
  formatShortTime,
  getFileExtBadge,
  highlightQuerySafe,
} from '/admin/static/views/shared.js?v=43';

let selectedKbId = null;
let kbListPage = 1;
let kbListPageSize = DEFAULT_PAGE_SIZE;
let kbListSearch = '';
const kbSelectedIds = new Set();
let kbDocPage = 1;
let kbDocPageSize = DEFAULT_PAGE_SIZE;
let kbDocSearch = '';
let kbInlineQuery = '';
let kbInlineHits = null;
let kbRfPage = 1;
let kbRfPageSize = DEFAULT_PAGE_SIZE;
let kbRfSearch = '';

export function resetKbSelection() {
  selectedKbId = null;
}

export async function renderKb(ctx) {
  const {
    api,
    viewRoot,
    getLang,
    isStale = () => false,
    openModal,
    closeModal,
    openPopoverMenu,
    closePopoverMenu,
    confirmDialog,
    toast,
    showError,
    onRouteChange,
  } = ctx;

  closePopoverMenu();
  const lang = getLang();
  const en = lang === 'en';
  const mcData = await api.get('/api/v1/admin/model-configs');
  if (isStale()) return;
  const activePlugin = resolveActiveKnowledgePlugin(mcData.model_configs || [], mcData.effective_runtime_slots);

  const bindPluginLink = () => {
    viewRoot.querySelector('#goKbPluginsBtn')?.addEventListener('click', () => onRouteChange('models/knowledge'));
    viewRoot.querySelector('#kbGoEnableBtn')?.addEventListener('click', () => onRouteChange('models/knowledge'));
    viewRoot.querySelector('#rfGoConfigBtn')?.addEventListener('click', () => onRouteChange('models/knowledge'));
  };

  // Case C: No knowledge plugin enabled
  if (!activePlugin) {
    selectedKbId = null;
    kbInlineQuery = '';
    kbInlineHits = null;
    viewRoot.innerHTML = `
      <div class="plp-page-header">
        <div>
          <h1 class="page-title">${escapeHtml(t('kbTitle', lang))}</h1>
          <p class="page-desc">${escapeHtml(t('kbDesc', lang))}</p>
        </div>
        <div class="plp-header-actions">
          <button type="button" class="btn btn-outline-ink btn-sm" id="goKbPluginsBtn">${escapeHtml(en ? 'Configure Knowledge Plugin' : '配置知识库插件')}</button>
        </div>
      </div>
      <div class="empty-panel">
        <div class="empty-icon">${KB_BOOK_ICON}</div>
        <h2 class="empty-title">${escapeHtml(en ? 'No knowledge plugin enabled' : '尚未启用知识库插件')}</h2>
        <p class="empty-sub">${escapeHtml(en
          ? 'No knowledge plugin is enabled yet. Go to Models & Plugins → Knowledge to enable Local KB or RAGFlow.'
          : '当前未启用任何知识库插件。请前往「模型与插件 → 知识库」启用本地知识库或 RAGFlow。')}</p>
        <div style="margin-top:4px">
          <button type="button" class="btn btn-primary" id="kbGoEnableBtn">${escapeHtml(en ? 'Go to Models & Plugins →' : '前往模型与插件 →')}</button>
        </div>
      </div>
    `;
    bindPluginLink();
    return;
  }

  // Case B: RAGFlow enabled (read-only synced datasets, never mixes local KBs)
  if (activePlugin.provider_id === 'ragflow') {
    selectedKbId = null;
    kbInlineQuery = '';
    kbInlineHits = null;
    const rfData = await api.get('/api/v1/admin/knowledge/ragflow/datasets').catch((err) => ({
      ok: false,
      datasets: [],
      errors: [err?.message || String(err)],
    }));
    if (isStale()) return;
    const datasets = Array.isArray(rfData.datasets) ? rfData.datasets : [];
    const rfErrors = Array.isArray(rfData.errors) ? rfData.errors : [];
    const rfUrl = activePlugin.params?.base_url || 'http://127.0.0.1:9380';

    const engineStrip = `
      <div class="engine-strip">
        <div class="engine-strip-left">
          <span class="plp-dot plp-dot-ok" aria-hidden="true"></span>
          <strong style="color:#000">${escapeHtml(en ? 'RAGFlow (Read-only Sync)' : 'RAGFlow（只读同步）')}</strong>
          <span class="engine-sep">|</span>
          <span class="engine-meta mono">${escapeHtml(rfUrl)}</span>
          <span class="engine-meta">· ${escapeHtml(en ? 'Manage documents in your RAGFlow console' : '增删文档请在 RAGFlow 控制台操作')}</span>
        </div>
        <div class="engine-strip-right">
          <button type="button" class="plp-link-btn" id="rfSyncLinkBtn">${escapeHtml(en ? 'Refresh sync' : '刷新同步')}</button>
          <button type="button" class="plp-link-btn" id="goKbPluginsBtn">${escapeHtml(en ? 'Switch engine →' : '切换引擎 →')}</button>
        </div>
      </div>
    `;

    viewRoot.innerHTML = `
      <div class="plp-page-header">
        <div>
          <h1 class="page-title">${escapeHtml(t('kbTitle', lang))}</h1>
          <p class="page-desc">${escapeHtml(en
            ? 'External RAGFlow engine is active. Datasets below are synced read-only.'
            : '当前已启用外接 RAGFlow 引擎，以下数据集为只读同步。')}</p>
        </div>
        <div class="plp-header-actions">
          <div class="search-wrap mc-search-wrap">
            ${SEARCH_ICON_14}
            <input type="search" class="input" id="kbRfSearch" placeholder="${escapeHtml(en ? 'Search dataset name / ID…' : '搜索数据集名称 / ID…')}" value="${escapeHtml(kbRfSearch)}" />
          </div>
          <button type="button" class="btn btn-sm" id="rfRefreshBtn">${escapeHtml(en ? 'Refresh' : '刷新')}</button>
        </div>
      </div>
      ${engineStrip}
      <div id="kbRfBodySlot"></div>
    `;
    bindPluginLink();
    viewRoot.querySelector('#rfRefreshBtn')?.addEventListener('click', () => void renderKb(ctx));
    viewRoot.querySelector('#rfSyncLinkBtn')?.addEventListener('click', () => void renderKb(ctx));

    const renderRfTable = () => {
      const slot = viewRoot.querySelector('#kbRfBodySlot');
      if (!slot) return;
      if (datasets.length === 0) {
        slot.innerHTML = `
          <div class="empty-panel">
            <div class="empty-icon">${KB_BOOK_ICON}</div>
            <h2 class="empty-title">${escapeHtml(en ? 'No RAGFlow datasets synced' : '暂未拉取到 RAGFlow 数据集')}</h2>
            <p class="empty-sub">${escapeHtml(en
              ? 'RAGFlow is enabled, but no datasets were returned. Please check the connection in Models & Plugins → Knowledge.'
              : '当前已启用 RAGFlow 插件，但暂未拉取到数据集，请前往「模型与插件 → 知识库」检查连接配置。')}</p>
            ${rfErrors.length ? `<div class="field-help mono">${escapeHtml(rfErrors[0])}</div>` : ''}
            <div style="margin-top:4px;display:flex;gap:8px;flex-wrap:wrap;justify-content:center">
              <button type="button" class="btn btn-primary btn-sm" id="rfGoConfigBtn">${escapeHtml(en ? 'Go to Config' : '去配置')}</button>
              <button type="button" class="btn btn-sm" id="rfRetryBtn">${escapeHtml(en ? 'Retry' : '重试刷新')}</button>
            </div>
          </div>
        `;
        slot.querySelector('#rfGoConfigBtn')?.addEventListener('click', () => onRouteChange('models/knowledge'));
        slot.querySelector('#rfRetryBtn')?.addEventListener('click', () => void renderKb(ctx));
        return;
      }

      const kw = kbRfSearch.trim().toLowerCase();
      const filtered = kw
        ? datasets.filter((d) => `${d.name || ''} ${d.id || ''} ${d.config_name || ''}`.toLowerCase().includes(kw))
        : datasets;
      const showChrome = shouldShowTableChrome(filtered.length, DEFAULT_PAGE_SIZE);
      if (!showChrome) kbRfPage = 1;
      kbRfPage = clampPage(kbRfPage, filtered.length, kbRfPageSize);
      const rfMeta = paginateItems(filtered, kbRfPage, kbRfPageSize);

      slot.innerHTML = `
        <div class="plp-table-wrap">
          <table class="plp-table">
            <thead>
              <tr>
                <th>${escapeHtml(en ? 'Dataset Name' : '数据集名称')}</th>
                <th>${escapeHtml(en ? 'Instance' : '来源实例')}</th>
                <th style="text-align:right">${escapeHtml(en ? 'Docs' : '文档数')}</th>
                <th style="text-align:right">${escapeHtml(en ? 'Chunks' : '切片数')}</th>
                <th style="text-align:right">${escapeHtml(en ? 'Status' : '状态')}</th>
              </tr>
            </thead>
            <tbody>
              ${rfMeta.items.length === 0
                ? `<tr><td colspan="5" class="table-empty-cell">${escapeHtml(en ? 'No datasets match your search.' : '未找到匹配的数据集。')}</td></tr>`
                : rfMeta.items.map((ds) => `
                  <tr>
                    <td>
                      <div class="plp-row-title">${escapeHtml(ds.name || '—')}</div>
                      <div class="plp-row-sub mono">${escapeHtml(ds.id || '—')}</div>
                    </td>
                    <td style="color:var(--ta-text-secondary)">${escapeHtml(ds.config_name || activePlugin.name || 'RAGFlow')}</td>
                    <td style="text-align:right" class="plp-num">${escapeHtml(ds.document_count ?? 0)}</td>
                    <td style="text-align:right" class="plp-num">${escapeHtml(Number(ds.chunk_count ?? 0).toLocaleString())}</td>
                    <td style="text-align:right"><span class="plp-pill"><span class="plp-dot plp-dot-ok" aria-hidden="true"></span>${escapeHtml(en ? 'Synced' : '已同步')}</span></td>
                  </tr>
                `).join('')}
            </tbody>
          </table>
        </div>
        ${showChrome ? renderPaginationHtml(rfMeta, { idPrefix: 'kbRf', lang }) : ''}
      `;
      if (showChrome) {
        bindPaginationEvents(slot, {
          idPrefix: 'kbRf',
          meta: rfMeta,
          onPageChange: (nextPage) => { kbRfPage = nextPage; renderRfTable(); },
          onPageSizeChange: (nextSize) => { kbRfPageSize = nextSize; kbRfPage = 1; renderRfTable(); },
        });
      }
    };

    const rfSearchEl = viewRoot.querySelector('#kbRfSearch');
    if (rfSearchEl) {
      let composing = false;
      const apply = () => { kbRfSearch = rfSearchEl.value; kbRfPage = 1; renderRfTable(); };
      rfSearchEl.addEventListener('compositionstart', () => { composing = true; });
      rfSearchEl.addEventListener('compositionend', () => { composing = false; apply(); });
      rfSearchEl.addEventListener('input', () => { if (!composing) apply(); });
      rfSearchEl.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); apply(); } });
    }
    renderRfTable();
    return;
  }

  // Case A: local_docs enabled (BM25)
  const data = await api.get('/api/v1/admin/knowledge-bases');
  if (isStale()) return;
  const kbs = data.knowledge_bases || [];
  const docsDir = activePlugin.params?.docs_dir || activePlugin.params?.base_url || 'examples/knowledge';

  const existingKbIds = new Set(kbs.map((k) => k.id));
  for (const id of Array.from(kbSelectedIds)) {
    if (!existingKbIds.has(id)) kbSelectedIds.delete(id);
  }

  const openKbForm = (initial = null) => {
    openModal(initial ? (en ? 'Edit Knowledge Base' : '编辑知识库') : t('newKb', lang), `
      <form id="kbForm">
        <div class="field"><label>${escapeHtml(t('kbName', lang))}</label><input class="input" name="name" required value="${escapeHtml(initial?.name || '')}" /></div>
        <div class="field"><label>${escapeHtml(t('kbDescription', lang))}</label><input class="input" name="description" value="${escapeHtml(initial?.description || '')}" /></div>
        <div class="field"><label>${escapeHtml(t('kbTopK', lang))}</label><input class="input" name="top_k" type="number" min="1" max="20" value="${escapeHtml(initial?.top_k ?? 3)}" /></div>
        <div class="modal-footer">
          <button type="button" class="btn" id="cancelBtn">${escapeHtml(t('cancel', lang))}</button>
          <button type="submit" class="btn btn-primary">${escapeHtml(initial ? t('save', lang) : t('create', lang))}</button>
        </div>
      </form>
    `, (body) => {
      body.querySelector('#cancelBtn').onclick = closeModal;
      body.querySelector('#kbForm').onsubmit = async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const payload = {
          name: String(fd.get('name') || '').trim(),
          description: String(fd.get('description') || '').trim(),
          top_k: Number(fd.get('top_k') || 3),
        };
        try {
          if (initial) {
            await api.put(`/api/v1/admin/knowledge-bases/${encodeURIComponent(initial.id)}`, payload);
            toast(en ? 'Updated' : '已保存');
          } else {
            const res = await api.post('/api/v1/admin/knowledge-bases', payload);
            selectedKbId = res.knowledge_base.id;
            kbDocPage = 1;
            kbDocSearch = '';
            kbInlineQuery = '';
            kbInlineHits = null;
          }
          closeModal();
          await renderKb(ctx);
        } catch (err) { showError(err); }
      };
    });
  };

  const engineStrip = `
    <div class="engine-strip">
      <div class="engine-strip-left">
        <span class="plp-dot plp-dot-ok" aria-hidden="true"></span>
        <strong style="color:#000">${escapeHtml(en ? 'Local KB (BM25)' : '本地知识库（BM25）')}</strong>
        <span class="engine-sep">|</span>
        <span class="engine-meta">${escapeHtml(en ? 'Dir ' : '目录 ')}<span class="mono">${escapeHtml(docsDir)}</span> · ${escapeHtml(en ? 'Default Top K 3 · UTF-8 .md / .txt / .json (≤ 2 MiB)' : '默认 Top K 3 · 支持 UTF-8 .md / .txt / .json（≤ 2 MiB）')}</span>
      </div>
      <div class="engine-strip-right">
        <button type="button" class="plp-link-btn" id="goKbPluginsBtn">${escapeHtml(en ? 'Switch engine →' : '切换引擎 →')}</button>
      </div>
    </div>
  `;

  if (kbs.length === 0) {
    selectedKbId = null;
    kbInlineQuery = '';
    kbInlineHits = null;
    viewRoot.innerHTML = `
      <div class="plp-page-header">
        <div>
          <h1 class="page-title">${escapeHtml(t('kbTitle', lang))}</h1>
          <p class="page-desc">${escapeHtml(t('kbDesc', lang))}</p>
        </div>
        <div class="plp-header-actions">
          <button type="button" class="btn btn-primary" id="newKbBtn">${escapeHtml(t('newKb', lang))}</button>
        </div>
      </div>
      ${engineStrip}
      <div class="empty-panel">
        <div class="empty-icon">${KB_BOOK_ICON}</div>
        <h2 class="empty-title">${escapeHtml(en ? 'No knowledge bases yet' : '尚未创建知识库')}</h2>
        <p class="empty-sub">${escapeHtml(en
          ? 'Create one to upload FAQs, scripts, and business docs. Bind it to any role for real-time retrieval.'
          : '创建后可挂载 FAQ、接待话术与业务文档，绑定到任意角色即可在实时对话中检索引用。')}</p>
        <div class="steps-row">
          <span class="step-chip"><span class="step-num">1</span>${escapeHtml(en ? 'Create KB' : '新建知识库')}</span>
          <span class="step-arrow">→</span>
          <span class="step-chip"><span class="step-num">2</span>${escapeHtml(en ? 'Upload or write docs' : '上传或编写文档')}</span>
          <span class="step-arrow">→</span>
          <span class="step-chip"><span class="step-num">3</span>${escapeHtml(en ? 'Inline hit test & bind role' : '实时测试命中与绑定角色')}</span>
        </div>
      </div>
    `;
    bindPluginLink();
    viewRoot.querySelector('#newKbBtn')?.addEventListener('click', () => openKbForm(null));
    return;
  }

  if (!selectedKbId || !kbs.some((k) => k.id === selectedKbId)) {
    selectedKbId = kbs[0].id;
    kbDocPage = 1;
    kbDocSearch = '';
    kbInlineQuery = '';
    kbInlineHits = null;
  }
  const activeKb = kbs.find((k) => k.id === selectedKbId) || kbs[0];
  const docsResp = await api.get(`/api/v1/admin/knowledge-bases/${encodeURIComponent(activeKb.id)}/docs`);
  if (isStale()) return;
  const docs = docsResp.docs || [];

  viewRoot.innerHTML = `
    <div class="plp-page-header">
      <div>
        <h1 class="page-title">${escapeHtml(t('kbTitle', lang))}</h1>
        <p class="page-desc">${escapeHtml(t('kbDesc', lang))}</p>
      </div>
      <div class="plp-header-actions">
        <button type="button" class="btn btn-primary" id="newKbBtn">${escapeHtml(t('newKb', lang))}</button>
      </div>
    </div>
    ${engineStrip}
    <div class="kb-workspace">
      <aside class="kb-list-pane" aria-label="${escapeHtml(en ? 'Knowledge Base List' : '知识库列表')}">
        <div class="search-wrap">
          ${SEARCH_ICON_13}
          <input type="search" class="input" id="kbListSearch" placeholder="${escapeHtml(en ? 'Search knowledge bases…' : '搜索知识库…')}" value="${escapeHtml(kbListSearch)}" />
        </div>
        <div id="kbBatchSlot"></div>
        <div id="kbListTableSlot"></div>
      </aside>
      <section class="kb-detail-pane" aria-label="${escapeHtml(activeKb.name)}">
        <div class="kb-detail-head">
          <div style="min-width:0">
            <h2 class="kb-detail-title">${escapeHtml(activeKb.name)}</h2>
            <p class="kb-detail-sub">${escapeHtml(activeKb.description || t('kbDocLimit', lang))}</p>
            <div class="kb-detail-meta plp-num">
              <span class="plp-pill plp-pill-muted">${escapeHtml(en ? `${docs.length} doc(s)` : `${docs.length} 份文档`)}</span>
              <span class="plp-pill plp-pill-muted">Top K = ${escapeHtml(activeKb.top_k)}</span>
              <span>${escapeHtml(en ? 'Updated ' : '更新于 ')}${escapeHtml(formatShortTime(activeKb.updated_at || activeKb.created_at))}</span>
            </div>
          </div>
          <div class="kb-detail-actions">
            <button type="button" class="btn btn-sm" id="kbNewDocBtn">${escapeHtml(en ? '+ New Doc' : '+ 新建文档')}</button>
            <label class="btn btn-sm btn-outline-ink" style="cursor:pointer">
              ${escapeHtml(t('uploadDoc', lang))}
              <input type="file" id="kbUploadInput" accept=".md,.txt,.json" style="display:none" />
            </label>
            <button type="button" class="plp-icon-btn" id="kbMoreBtn" data-popover-trigger="kb-more" aria-label="${escapeHtml(en ? 'More actions' : '更多操作')}" aria-haspopup="menu">⋯</button>
          </div>
        </div>

        <form class="retrieval-bar" id="kbRetrievalForm">
          <div class="search-wrap">
            ${SEARCH_ICON_13}
            <input type="search" class="input" id="kbQueryInput" placeholder="${escapeHtml(en ? 'Enter a query to test recall inline, e.g. refund policy' : '输入测试问题实时验证召回，例如：退款政策')}" value="${escapeHtml(kbInlineQuery)}" />
          </div>
          ${kbInlineHits !== null || kbInlineQuery ? `<button type="button" class="btn btn-sm" id="kbClearHitBtn">${escapeHtml(en ? 'Clear' : '清空')}</button>` : ''}
          <button type="submit" class="btn btn-sm btn-outline-ink" id="kbOpenSearchBtn">${escapeHtml(en ? 'Test Recall' : '测试命中')}</button>
        </form>
        <div id="kbHitsRoot"></div>

        <div class="doc-section-head">
          <span>${escapeHtml(en ? 'Documents' : '文档列表')} · <span class="plp-num">${escapeHtml(en ? `${docs.length} total` : `共 ${docs.length} 条`)}</span></span>
          <div class="search-wrap doc-search-inline">
            ${SEARCH_ICON_13}
            <input type="search" class="input" id="kbDocSearch" placeholder="${escapeHtml(en ? 'Filter filename…' : '筛选文件名…')}" value="${escapeHtml(kbDocSearch)}" />
          </div>
        </div>
        <div id="kbDocTableSlot"></div>
      </section>
    </div>
  `;

  bindPluginLink();
  viewRoot.querySelector('#newKbBtn')?.addEventListener('click', () => openKbForm(null));

  const renderInlineHits = () => {
    const hitsRoot = viewRoot.querySelector('#kbHitsRoot');
    if (!hitsRoot) return;
    if (kbInlineHits === null) {
      hitsRoot.innerHTML = '';
      return;
    }
    if (!kbInlineHits.length) {
      hitsRoot.innerHTML = `<div class="hit-list"><div class="hit-card"><div class="hit-body" style="margin:0">${escapeHtml(t('kbNoHits', lang))}</div></div></div>`;
      return;
    }
    hitsRoot.innerHTML = `
      <div class="hit-list">
        ${kbInlineHits.map((h) => `
          <div class="hit-card">
            <div class="hit-head">
              <span class="plp-pill plp-pill-muted mono">${escapeHtml(h.source || '')}</span>
              <strong style="color:#000">${escapeHtml(h.title || '')}</strong>
              <span class="hit-score">score ${escapeHtml(h.score)}</span>
            </div>
            <p class="hit-body">${highlightQuerySafe(h.content || '', kbInlineQuery)}</p>
          </div>
        `).join('')}
      </div>
    `;
  };

  viewRoot.querySelector('#kbRetrievalForm')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const inp = viewRoot.querySelector('#kbQueryInput');
    const q = String(inp?.value || '').trim();
    if (!q) {
      inp?.focus();
      return;
    }
    kbInlineQuery = q;
    const btn = viewRoot.querySelector('#kbOpenSearchBtn');
    if (btn) btn.disabled = true;
    try {
      const res = await api.post(`/api/v1/admin/knowledge-bases/${encodeURIComponent(activeKb.id)}/search`, { query: q });
      kbInlineHits = Array.isArray(res.hits) ? res.hits : [];
      renderInlineHits();
      if (!viewRoot.querySelector('#kbClearHitBtn')) {
        const clearBtn = document.createElement('button');
        clearBtn.type = 'button';
        clearBtn.className = 'btn btn-sm';
        clearBtn.id = 'kbClearHitBtn';
        clearBtn.textContent = en ? 'Clear' : '清空';
        clearBtn.onclick = () => {
          kbInlineQuery = '';
          kbInlineHits = null;
          if (inp) inp.value = '';
          clearBtn.remove();
          renderInlineHits();
        };
        viewRoot.querySelector('#kbOpenSearchBtn')?.before(clearBtn);
      }
    } catch (err) {
      showError(err);
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  viewRoot.querySelector('#kbClearHitBtn')?.addEventListener('click', () => {
    kbInlineQuery = '';
    kbInlineHits = null;
    const inp = viewRoot.querySelector('#kbQueryInput');
    if (inp) inp.value = '';
    viewRoot.querySelector('#kbClearHitBtn')?.remove();
    renderInlineHits();
  });

  const openNewDocModal = () => {
    openModal(en ? 'New Document' : '新建文档', `
      <form id="kbNewDocForm">
        <div class="field"><label>${escapeHtml(en ? 'Filename (.md / .txt / .json)' : '文件名（.md / .txt / .json）')}</label><input class="input mono" name="filename" required placeholder="faq.md" /></div>
        <div class="field"><label>${escapeHtml(en ? 'Content (UTF-8)' : '文档内容（UTF-8）')}</label><textarea class="textarea mono" name="content" style="min-height:240px" required placeholder="${escapeHtml(en ? 'Write FAQ or Markdown notes…' : '输入常见问题或业务说明…')}"></textarea></div>
        <div class="modal-footer">
          <button type="button" class="btn" id="cancelBtn">${escapeHtml(t('cancel', lang))}</button>
          <button type="submit" class="btn btn-primary">${escapeHtml(t('create', lang))}</button>
        </div>
      </form>
    `, (body) => {
      body.querySelector('#cancelBtn').onclick = closeModal;
      body.querySelector('#kbNewDocForm').onsubmit = async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const filename = String(fd.get('filename') || '').trim();
        const content = String(fd.get('content') || '');
        const uploadFd = new FormData();
        uploadFd.append('file', new File([content], filename, { type: 'text/plain;charset=utf-8' }));
        try {
          await api.post(`/api/v1/admin/knowledge-bases/${encodeURIComponent(activeKb.id)}/docs`, uploadFd);
          closeModal();
          toast(en ? 'Document created' : '已创建文档');
          await renderKb(ctx);
        } catch (err) { showError(err); }
      };
    });
  };

  const openDocEditModal = async (docId) => {
    try {
      const res = await api.get(`/api/v1/admin/knowledge-bases/${encodeURIComponent(activeKb.id)}/docs/${encodeURIComponent(docId)}`);
      const doc = res.doc;
      openModal(doc.filename, `
        <form id="docEditForm">
          <div class="field"><label>${escapeHtml(en ? 'Filename' : '文件名')}</label><input class="input mono" name="filename" value="${escapeHtml(doc.filename)}" required /></div>
          <div class="field"><label>${escapeHtml(en ? 'Content (UTF-8)' : '文档内容（UTF-8）')}</label><textarea class="textarea mono" name="content" style="min-height:260px"></textarea></div>
          <div class="modal-footer">
            <button type="button" class="btn" id="cancelBtn">${escapeHtml(t('cancel', lang))}</button>
            <button type="submit" class="btn btn-primary">${escapeHtml(t('save', lang))}</button>
          </div>
        </form>
      `, (body) => {
        body.querySelector('textarea[name="content"]').value = doc.content || '';
        body.querySelector('#cancelBtn').onclick = closeModal;
        body.querySelector('#docEditForm').onsubmit = async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          try {
            await api.put(`/api/v1/admin/knowledge-bases/${encodeURIComponent(activeKb.id)}/docs/${encodeURIComponent(doc.id)}`, {
              filename: String(fd.get('filename') || '').trim(),
              content: String(fd.get('content') || ''),
            });
            closeModal();
            toast(en ? 'Saved' : '已保存');
            await renderKb(ctx);
          } catch (err) { showError(err); }
        };
      });
    } catch (err) { showError(err); }
  };

  const deleteKbById = async (kbId) => {
    if (!kbId || !(await confirmDialog(t('confirmDelete', lang), { danger: true }))) return;
    try {
      await api.del(`/api/v1/admin/knowledge-bases/${encodeURIComponent(kbId)}`);
      kbSelectedIds.delete(kbId);
      if (selectedKbId === kbId) selectedKbId = null;
      kbInlineQuery = '';
      kbInlineHits = null;
      await renderKb(ctx);
    } catch (err) { showError(err); }
  };

  viewRoot.querySelector('#kbNewDocBtn')?.addEventListener('click', openNewDocModal);
  viewRoot.querySelector('#kbUploadInput')?.addEventListener('change', async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    try {
      await api.post(`/api/v1/admin/knowledge-bases/${encodeURIComponent(activeKb.id)}/docs`, fd);
      toast(en ? 'Uploaded' : '已上传');
      await renderKb(ctx);
    } catch (err) { showError(err); }
  });
  viewRoot.querySelector('#kbMoreBtn')?.addEventListener('click', (e) => {
    e.stopPropagation();
    openPopoverMenu(e.currentTarget, [
      { label: en ? 'Edit Name & Top K' : '编辑名称与 Top K', onClick: () => openKbForm(activeKb) },
      { sep: true },
      { label: en ? 'Delete Knowledge Base' : '删除知识库', id: 'delKbBtn', dataAttr: `data-del-kb="${escapeHtml(activeKb.id)}"`, danger: true, onClick: () => void deleteKbById(activeKb.id) },
    ]);
  });

  const renderKbListPane = () => {
    const kw = kbListSearch.trim().toLowerCase();
    const filtered = kw
      ? kbs.filter((k) => `${k.name || ''} ${k.description || ''}`.toLowerCase().includes(kw))
      : kbs;
    const showChrome = shouldShowTableChrome(filtered.length, DEFAULT_PAGE_SIZE);
    if (!showChrome) {
      kbSelectedIds.clear();
      kbListPage = 1;
    }
    kbListPage = clampPage(kbListPage, filtered.length, kbListPageSize);
    const listMeta = paginateItems(filtered, kbListPage, kbListPageSize);

    const batchSlot = viewRoot.querySelector('#kbBatchSlot');
    if (batchSlot) {
      if (showChrome && kbSelectedIds.size > 0) {
        batchSlot.innerHTML = `
          <div class="mc-batch-bar" id="kbBatchBar" style="padding:6px 8px">
            <span class="mc-batch-count">${escapeHtml(en ? `${kbSelectedIds.size} selected` : `已选 ${kbSelectedIds.size} 项`)}</span>
            <div class="mc-batch-actions">
              <button type="button" class="btn btn-sm btn-danger" data-kb-batch="delete">${escapeHtml(en ? 'Delete' : '批量删除')}</button>
              <button type="button" class="btn btn-sm" data-kb-batch="clear">${escapeHtml(en ? 'Clear' : '取消')}</button>
            </div>
          </div>
        `;
        batchSlot.querySelectorAll('button[data-kb-batch]').forEach((btn) => {
          btn.onclick = async () => {
            if (btn.dataset.kbBatch === 'clear') {
              kbSelectedIds.clear();
              renderKbListPane();
              return;
            }
            const ids = Array.from(kbSelectedIds);
            if (!ids.length) return;
            const ok = await confirmDialog(
              en ? `Delete ${ids.length} selected knowledge base(s)?` : `确认批量删除选中的 ${ids.length} 个知识库吗？此操作不可撤销。`,
              { danger: true }
            );
            if (!ok) return;
            let okCount = 0;
            let failCount = 0;
            for (const id of ids) {
              try {
                await api.del(`/api/v1/admin/knowledge-bases/${encodeURIComponent(id)}`);
                kbSelectedIds.delete(id);
                okCount += 1;
              } catch { failCount += 1; }
            }
            toast(
              failCount === 0
                ? (en ? `Deleted ${okCount}` : `已删除 ${okCount} 项`)
                : (en ? `Deleted ${okCount}, failed ${failCount}` : `已删除 ${okCount} 项，失败 ${failCount} 项`),
              failCount === 0 ? 'ok' : 'error'
            );
            await renderKb(ctx);
          };
        });
      } else {
        batchSlot.innerHTML = '';
      }
    }

    const slot = viewRoot.querySelector('#kbListTableSlot');
    if (!slot) return;
    if (listMeta.items.length === 0) {
      slot.innerHTML = `<div class="field-help" style="padding:14px 8px;text-align:center">${escapeHtml(en ? 'No matching knowledge bases.' : '未找到匹配的知识库。')}</div>`;
      return;
    }
    slot.innerHTML = `
      <div class="kb-nav-list">
        ${listMeta.items.map((k) => `
          <div class="kb-nav-item">
            ${showChrome ? `<input type="checkbox" class="table-checkbox" data-kb-select="${escapeHtml(k.id)}" aria-label="${escapeHtml(k.name)}" ${kbSelectedIds.has(k.id) ? 'checked' : ''} />` : ''}
            <button type="button" class="kb-nav-card ${k.id === activeKb.id ? 'active' : ''}" data-open-kb="${escapeHtml(k.id)}">
              <div class="kb-nav-top">
                <span class="kb-nav-name" title="${escapeHtml(k.name)}">${escapeHtml(k.name)}</span>
                <span class="kb-nav-count">${escapeHtml(k.doc_count || 0)}</span>
              </div>
              <div class="kb-nav-desc" title="${escapeHtml(k.description || '')}">${escapeHtml(k.description || (en ? 'No description' : '暂无描述'))}</div>
            </button>
          </div>
        `).join('')}
      </div>
      ${showChrome ? renderPaginationHtml(listMeta, { idPrefix: 'kbList', lang }) : ''}
    `;

    slot.querySelectorAll('input[data-kb-select]').forEach((chk) => {
      chk.onchange = () => {
        if (chk.checked) kbSelectedIds.add(chk.dataset.kbSelect);
        else kbSelectedIds.delete(chk.dataset.kbSelect);
        renderKbListPane();
      };
    });
    slot.querySelectorAll('[data-open-kb]').forEach((btn) => {
      btn.onclick = () => {
        if (btn.dataset.openKb === selectedKbId) return;
        selectedKbId = btn.dataset.openKb;
        kbDocPage = 1;
        kbDocSearch = '';
        kbInlineQuery = '';
        kbInlineHits = null;
        void renderKb(ctx);
      };
    });
    if (showChrome) {
      bindPaginationEvents(slot, {
        idPrefix: 'kbList',
        meta: listMeta,
        onPageChange: (nextPage) => { kbListPage = nextPage; renderKbListPane(); },
        onPageSizeChange: (nextSize) => { kbListPageSize = nextSize; kbListPage = 1; renderKbListPane(); },
      });
    }
  };

  const renderDocList = () => {
    const slot = viewRoot.querySelector('#kbDocTableSlot');
    if (!slot) return;
    const kw = kbDocSearch.trim().toLowerCase();
    const filteredDocs = kw ? docs.filter((d) => String(d.filename || '').toLowerCase().includes(kw)) : docs;
    const showChrome = shouldShowTableChrome(filteredDocs.length, DEFAULT_PAGE_SIZE);
    if (!showChrome) kbDocPage = 1;
    kbDocPage = clampPage(kbDocPage, filteredDocs.length, kbDocPageSize);
    const kbDocMeta = paginateItems(filteredDocs, kbDocPage, kbDocPageSize);

    if (kbDocMeta.items.length === 0) {
      slot.innerHTML = `
        <div class="empty-panel" style="padding:32px 20px;margin-top:6px">
          <div class="empty-sub">${escapeHtml(kbDocSearch.trim() ? (en ? 'No matching documents.' : '未找到匹配的文档。') : t('kbNoDocs', lang))}</div>
        </div>
      `;
      return;
    }

    slot.innerHTML = `
      <div class="doc-list">
        ${kbDocMeta.items.map((d) => `
          <div class="doc-row">
            <span class="ext-badge">${escapeHtml(getFileExtBadge(d.filename))}</span>
            <div class="doc-main">
              <div class="doc-name" title="${escapeHtml(d.filename)}">${escapeHtml(d.filename)}</div>
              ${d.excerpt || d.preview ? `<div class="doc-excerpt">${escapeHtml(d.excerpt || d.preview)}</div>` : ''}
            </div>
            <div class="doc-size">${escapeHtml(formatBytes(d.size_bytes))}</div>
            <div class="doc-time">${escapeHtml(formatShortTime(d.updated_at))}</div>
            <div class="doc-actions">
              <button type="button" class="btn btn-sm" data-doc-edit="${escapeHtml(d.id)}">${escapeHtml(t('kbEditDoc', lang))}</button>
              <button type="button" class="plp-icon-btn" data-doc-menu="${escapeHtml(d.id)}" data-popover-trigger="doc-${escapeHtml(d.id)}" aria-label="${escapeHtml(en ? 'More actions' : '更多操作')}" aria-haspopup="menu">⋯</button>
            </div>
          </div>
        `).join('')}
      </div>
      ${showChrome ? renderPaginationHtml(kbDocMeta, { idPrefix: 'kbDoc', lang }) : ''}
    `;

    slot.querySelectorAll('button[data-doc-edit]').forEach((btn) => {
      btn.onclick = () => void openDocEditModal(btn.dataset.docEdit);
    });
    slot.querySelectorAll('button[data-doc-menu]').forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const docId = btn.dataset.docMenu;
        openPopoverMenu(btn, [
          { label: en ? 'Edit Document' : '在线编辑', onClick: () => void openDocEditModal(docId) },
          { sep: true },
          {
            label: en ? 'Delete Document' : '删除文档',
            dataAttr: `data-doc-del="${escapeHtml(docId)}"`,
            danger: true,
            onClick: async () => {
              if (!(await confirmDialog(t('confirmDelete', lang), { danger: true }))) return;
              try {
                await api.del(`/api/v1/admin/knowledge-bases/${encodeURIComponent(activeKb.id)}/docs/${encodeURIComponent(docId)}`);
                await renderKb(ctx);
              } catch (err) { showError(err); }
            },
          },
        ]);
      };
    });

    if (showChrome) {
      bindPaginationEvents(slot, {
        idPrefix: 'kbDoc',
        meta: kbDocMeta,
        onPageChange: (nextPage) => { kbDocPage = nextPage; renderDocList(); },
        onPageSizeChange: (nextSize) => { kbDocPageSize = nextSize; kbDocPage = 1; renderDocList(); },
      });
    }
  };

  const listSearchEl = viewRoot.querySelector('#kbListSearch');
  if (listSearchEl) {
    let composing = false;
    const apply = () => { kbListSearch = listSearchEl.value; kbListPage = 1; renderKbListPane(); };
    listSearchEl.addEventListener('compositionstart', () => { composing = true; });
    listSearchEl.addEventListener('compositionend', () => { composing = false; apply(); });
    listSearchEl.addEventListener('input', () => { if (!composing) apply(); });
    listSearchEl.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); apply(); } });
  }

  const docSearchEl = viewRoot.querySelector('#kbDocSearch');
  if (docSearchEl) {
    let composing = false;
    const apply = () => { kbDocSearch = docSearchEl.value; kbDocPage = 1; renderDocList(); };
    docSearchEl.addEventListener('compositionstart', () => { composing = true; });
    docSearchEl.addEventListener('compositionend', () => { composing = false; apply(); });
    docSearchEl.addEventListener('input', () => { if (!composing) apply(); });
    docSearchEl.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); apply(); } });
  }

  renderKbListPane();
  renderInlineHits();
  renderDocList();
}
