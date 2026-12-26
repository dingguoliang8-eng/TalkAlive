/**
 * Lightweight zero-dependency pagination helper for TalkAlive Studio tables.
 * Original Apache-2.0 utility usable in both browser ES modules and Node tests.
 */

export const DEFAULT_PAGE_SIZE = 10;
export const PAGE_SIZE_OPTIONS = [10, 20, 50];

export function shouldShowTableChrome(totalItems, threshold = DEFAULT_PAGE_SIZE) {
  return Number(totalItems || 0) >= Number(threshold || DEFAULT_PAGE_SIZE);
}

function esc(raw) {
  return String(raw ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

export function normalizePageSize(pageSize) {
  const n = Number(pageSize);
  return PAGE_SIZE_OPTIONS.includes(n) ? n : DEFAULT_PAGE_SIZE;
}

export function clampPage(page, totalItems, pageSize = DEFAULT_PAGE_SIZE) {
  const size = normalizePageSize(pageSize);
  const total = Math.max(0, Number(totalItems) || 0);
  const totalPages = Math.max(1, Math.ceil(total / size));
  const raw = Math.floor(Number(page) || 1);
  if (raw < 1) return 1;
  if (raw > totalPages) return totalPages;
  return raw;
}

export function paginateItems(items, page = 1, pageSize = DEFAULT_PAGE_SIZE) {
  const list = Array.isArray(items) ? items : [];
  const size = normalizePageSize(pageSize);
  const total = list.length;
  const totalPages = Math.max(1, Math.ceil(total / size));
  const safePage = clampPage(page, total, size);
  const offset = (safePage - 1) * size;
  const slice = list.slice(offset, offset + size);
  return {
    items: slice,
    page: safePage,
    pageSize: size,
    total,
    totalPages,
    start: total === 0 ? 0 : offset + 1,
    end: total === 0 ? 0 : offset + slice.length,
  };
}

export function buildPageNumbers(currentPage, totalPages) {
  const total = Math.max(1, Math.floor(Number(totalPages) || 1));
  const cur = Math.min(total, Math.max(1, Math.floor(Number(currentPage) || 1)));
  if (total <= 7) {
    return Array.from({ length: total }, (_, i) => i + 1);
  }
  const pages = [1];
  const left = Math.max(2, cur - 1);
  const right = Math.min(total - 1, cur + 1);
  if (left > 2) pages.push('...');
  for (let p = left; p <= right; p += 1) pages.push(p);
  if (right < total - 1) pages.push('...');
  pages.push(total);
  return pages;
}

export function renderPaginationHtml(meta, { idPrefix = 'pg', lang = 'zh' } = {}) {
  const en = lang === 'en';
  const total = Number(meta?.total || 0);
  const page = Number(meta?.page || 1);
  const pageSize = normalizePageSize(meta?.pageSize);
  const totalPages = Math.max(1, Number(meta?.totalPages || 1));
  const pageItems = buildPageNumbers(page, totalPages);
  const prefix = esc(idPrefix);

  const sizeOptions = PAGE_SIZE_OPTIONS
    .map((sz) => `<option value="${sz}" ${sz === pageSize ? 'selected' : ''}>${en ? `${sz} / page` : `${sz} 条/页`}</option>`)
    .join('');

  const buttons = pageItems.map((entry) => {
    if (entry === '...') {
      return '<span class="pg-ellipsis" aria-hidden="true">…</span>';
    }
    const isActive = entry === page;
    return `<button type="button" class="pg-btn ${isActive ? 'active' : ''}" data-pg-prefix="${prefix}" data-pg-page="${entry}"${isActive ? ' aria-current="page"' : ''}>${entry}</button>`;
  }).join('');

  return `
    <div class="pg-bar" data-pg-bar="${prefix}">
      <div class="pg-meta">
        <span class="pg-total">${en ? `Total ${total}` : `共 ${total} 条`}</span>
        <select class="pg-size-select" id="${prefix}PageSize" data-pg-size="${prefix}" aria-label="${en ? 'Rows per page' : '每页条数'}">
          ${sizeOptions}
        </select>
      </div>
      <div class="pg-controls" role="navigation" aria-label="${en ? 'Pagination' : '分页导航'}">
        <button type="button" class="pg-btn pg-nav" data-pg-prefix="${prefix}" data-pg-page="${Math.max(1, page - 1)}" ${page <= 1 ? 'disabled' : ''}>${en ? 'Prev' : '上一页'}</button>
        ${buttons}
        <button type="button" class="pg-btn pg-nav" data-pg-prefix="${prefix}" data-pg-page="${Math.min(totalPages, page + 1)}" ${page >= totalPages ? 'disabled' : ''}>${en ? 'Next' : '下一页'}</button>
      </div>
    </div>
  `;
}

export function bindPaginationEvents(container, { idPrefix = 'pg', meta, onPageChange, onPageSizeChange } = {}) {
  if (!container) return;
  const bar = container.querySelector(`[data-pg-bar="${idPrefix}"]`);
  if (!bar) return;

  const sizeSel = bar.querySelector(`[data-pg-size="${idPrefix}"]`);
  if (sizeSel && typeof onPageSizeChange === 'function') {
    sizeSel.addEventListener('change', () => {
      onPageSizeChange(normalizePageSize(sizeSel.value));
    });
  }

  if (typeof onPageChange === 'function') {
    bar.querySelectorAll(`button[data-pg-prefix="${idPrefix}"][data-pg-page]`).forEach((btn) => {
      btn.addEventListener('click', () => {
        if (btn.disabled) return;
        const target = clampPage(btn.dataset.pgPage, meta?.total ?? 0, meta?.pageSize ?? DEFAULT_PAGE_SIZE);
        if (target !== meta?.page) onPageChange(target);
      });
    });
  }
}
