/*
 * Copyright 2026 Qianyun, Inc., All rights reserved.
 * Desensitization preview, OCR box editor, manual redaction canvas,
 * library pre-desensitization modal, and human confirmation workbench.
 */

export const DEFAULT_DESENS_POLICY = {
  policy_version: '1.2.0',
  forced_categories: [
    { title: '1. 企业与机构身份', examples: '委托单位、生产单位、试验/检测单位、客户名称、受检方等' },
    { title: '2. 供应链与供应商身份', examples: '材质/材料/表面处理/一级供应商等' },
    { title: '3. 联系信息与详细地址', examples: '委托方地址、试验/实验室/中心地址、联系人、手机、座机、传真、邮箱等' },
    { title: '4. 主机厂与保密车型/项目', examples: '车厂、OEM、车型、车型项目号、整车项目、项目名称、保密代号等' },
    { title: '5. 样品/零件保密名称与描述', examples: '样品名称、规格、零件名称、被测件名称等' },
    { title: '6. 个人身份与手写签名', examples: '编制/审核/批准人姓名与手写签名、身份证号、工号等' },
    { title: '7. 图片与视觉敏感元素', examples: '机构/客户 Logo、手写签名图、扫描件/照片敏感文字与车标、EXIF 路径' },
    { title: '8. 文档隐藏元数据与批注', examples: '作者/公司属性、批注/修订者姓名、源本地路径' },
  ],
  retained_whitelist: [
    { title: '编号与版本标识', examples: '报告编号、委托单号、合同号、软硬件版本号' },
    { title: '样品与零件编码', examples: '样品编号、零件号（Part No.）、批次号、样品数量' },
    { title: '标准与测试技术内容', examples: '检测项目、标准号与版本、方法、评判要求、工艺' },
    { title: '设备与日期时间链', examples: '设备名称/内部编号、校准有效期、收样/检测/签发日期' },
    { title: '实测数据、印章与照片主体', examples: '实测数值/单位/结论、检测章、照片中样品标签与缺陷主体' },
  ],
};

function defaultEscapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

export function friendlyDesensError(rawError) {
  const s = String(rawError || '').trim();
  if (!s) return '文档脱敏处理未完成，请点击「重新执行文档脱敏」重试。';
  if (/Local desensitization failed|Isolated desensitize_report subprocess exited/i.test(s)) {
    return '本地文档脱敏处理异常（未向外部大模型发送任何数据），请点击「重新执行文档脱敏」重试。';
  }
  if (/WinError\s*(5|32)|拒绝访问|Permission denied/i.test(s)) {
    return '文档脱敏写入时遇到临时文件占用冲突，请点击「重新执行文档脱敏」重试。';
  }
  if (/readable PDF,\s*DOCX,\s*DOC,\s*or\s*WPS|readable PDF or DOCX/i.test(s)) {
    return '待审核主文档格式不受支持或文件无法读取，请上传可读的 PDF、Word (.docx/.doc) 或 WPS (.wps) 文档。';
  }
  const stripped = s
    .replace(/[A-Za-z]:\\[^'"\r\n]+/g, '')
    .replace(/\/(?:opt|var|tmp|home|root|Users)\/[^'"\s\r\n]+/g, '')
    .replace(/\[(?:WinError|Errno)\s*\d+\]\s*/g, '')
    .replace(/[:：]\s*['"]?\s*['"]?\s*$/g, '')
    .trim();
  return stripped.length >= 4 ? stripped : '文档脱敏处理异常，请点击「重新执行文档脱敏」重试。';
}

function formatSingleStageErrorHint(segment) {
  const seg = String(segment || '').trim();
  if (!seg) return '';
  if (/ModelBindingError|vision_model_not_configured/i.test(seg)) {
    const cleaned = seg.replace(/^ModelBindingError\s*[:：·-]?\s*/i, '').trim();
    return cleaned || '当前未绑定可用模型，请在模型配置管理中检查模型状态与策略白名单';
  }
  if (/HTTP\s*402|402\s+Payment\s+Required|余额.*不足|信用额度不足|可用额度不足|insufficient\s+credits|payment\s+required/i.test(seg)) {
    return 'AI 模型账户余额或可用额度不足（HTTP 402），请联系管理员充值或切换可用模型';
  }
  const resetMatch = seg.match(/预计约\s*[\d.]+\s*(?:小时|分钟)后(?:恢复|重置配额)/);
  if (/ModelRateLimitError|RateLimitError|ModelQuotaExceededError|model_quota|HTTP\s*429|触发上游限流|配额已达上限|配额已用尽/i.test(seg)) {
    const resetSuffix = resetMatch ? `，${resetMatch[0]}` : '';
    return `AI 模型服务触发限流或配额已达上限（HTTP 429${resetSuffix}），请稍后重试或联系管理员切换可用模型`;
  }
  const isVisual = /visual/i.test(seg);
  if (/TimeoutError|ReadTimeout|APITimeoutError|visual_model_timeout|text_model_timeout|模型响应超时/i.test(seg)) {
    return isVisual ? '图像识别模型响应超时，请稍后重试' : 'AI 模型服务响应超时，请稍后重试';
  }
  if (/visual_model_incomplete|text_model_incomplete|模型输出中断/i.test(seg)) {
    return isVisual
      ? '图像识别输出未完整返回（长度受限或连接中断），建议重试'
      : 'AI 模型输出未完整返回（长度受限或连接中断），建议重试';
  }
  if (/visual_model_empty|text_model_empty|模型返回空内容/i.test(seg)) {
    return isVisual ? '图像识别服务返回空结果，请稍后重试' : 'AI 模型服务返回空结果，请稍后重试';
  }
  if (/visual_model_unavailable|text_model_unavailable|provider_model_unavailable/i.test(seg)) {
    return isVisual
      ? '当前未配置可用的视觉识别模型，请联系管理员检查模型配置'
      : '当前未配置可用的 AI 文本模型，请联系管理员检查模型配置';
  }
  if (/ConnectError|APIConnectionError|RemoteProtocolError/i.test(seg)) {
    return '无法连接上游 AI 模型服务，请检查网络或模型服务地址后重试';
  }
  if (/visual_model_failed/i.test(seg)) {
    return '图像识别模型调用异常（上游服务暂不可用或请求受限），请稍后重试或检查模型状态';
  }
  if (/text_model_failed/i.test(seg)) {
    return 'AI 文本模型调用异常（上游服务暂不可用或请求受限），请稍后重试或检查模型状态';
  }
  if (/ProviderHttpRuntimeError|RuntimeError/i.test(seg)) {
    const parenMatch = seg.match(/[（(]([^）)]*[\u4e00-\u9fff][^）)]*)[）)]/);
    if (parenMatch && parenMatch[1]) {
      return `AI 模型服务调用异常（${parenMatch[1].trim()}），请稍后重试`;
    }
    return 'AI 模型服务调用异常，请稍后重试或检查模型服务状态';
  }
  return seg;
}

export function formatStageErrorHint(rawHint) {
  const text = String(rawHint || '').trim();
  if (!text) return '';
  const out = [];
  for (const part of text.split(/[；;]+/)) {
    const formatted = formatSingleStageErrorHint(part);
    if (formatted && !out.includes(formatted)) {
      out.push(formatted);
    }
  }
  return out.join('；');
}

export function renderDesensScopeSummaryHtml(policyInfo = null, options = {}) {
  const esc = options.escapeHtml || defaultEscapeHtml;
  const info = policyInfo && Array.isArray(policyInfo.forced_categories) ? policyInfo : DEFAULT_DESENS_POLICY;
  const forced = info.forced_categories || DEFAULT_DESENS_POLICY.forced_categories;
  const retained = info.retained_whitelist || DEFAULT_DESENS_POLICY.retained_whitelist;
  const summaryTitle = options.summaryTitle
    || `脱敏内容说明：自动脱敏 ${forced.length} 大类敏感信息，保留 ${retained.length} 类检测技术信息`;
  const bodyHtml = `
    <div class="desens-scope-grid">
      <div class="desens-scope-col desens-scope-forced">
        <h4>自动脱敏范围（${forced.length} 大类）</h4>
        <ul>${forced.map(c => `<li><strong>${esc(c.title)}</strong>：<span>${esc(c.examples)}</span></li>`).join('')}</ul>
      </div>
      <div class="desens-scope-col desens-scope-retained">
        <h4>明确保留的内容（${retained.length} 大类 · 保障审核准确）</h4>
        <ul>${retained.map(c => `<li><strong>${esc(c.title)}</strong>：<span>${esc(c.examples)}</span></li>`).join('')}</ul>
      </div>
    </div>
  `;
  if (options.collapsible === false) {
    return `
      <div class="desens-scope-box">
        <div class="desens-scope-head">
          <strong>${esc(summaryTitle)}</strong>
          <span class="desens-scope-tag">本地自动处理</span>
        </div>
        ${bodyHtml}
      </div>
    `;
  }
  return `
    <details class="desens-scope-details"${options.open ? ' open' : ''}>
      <summary>
        <span>${esc(summaryTitle)}</span>
        <span class="desens-scope-toggle-hint">点击展开/收起明细</span>
      </summary>
      ${bodyHtml}
    </details>
  `;
}

export function desensitizationBadgeInfo(standard) {
  const status = String(standard?.desensitization_status || '');
  const summary = (standard && typeof standard.desensitization_summary === 'object' && standard.desensitization_summary) || {};
  const warnings = Number(summary.residual_warning_count || 0);
  if (status === 'preparing') {
    return { cls: 'desens-pill-preparing', text: '脱敏中…', ready: false };
  }
  if (status === 'failed') {
    return { cls: 'desens-pill-failed', text: '脱敏失败', ready: false };
  }
  if (summary.library_confirmed) {
    return { cls: 'desens-pill-confirmed', text: '已脱敏', ready: true };
  }
  if (status === 'pending_review' || warnings > 0) {
    return { cls: 'desens-pill-warn', text: warnings > 0 ? `待核对(${warnings}告警)` : '待核对', ready: false };
  }
  if (status === 'ready') {
    return { cls: 'desens-pill-ready', text: '已脱敏', ready: true };
  }
  return { cls: 'desens-pill-none', text: '未脱敏', ready: false };
}

export function summarizeBundleProgress(manifest) {
  const items = Array.isArray(manifest?.items) ? manifest.items : [];
  const active = items.filter(i => !i.excluded);
  const excluded = items.filter(i => i.excluded);
  const countCat = cat => {
    const list = active.filter(i => i.category === cat);
    return { total: list.length, reviewed: list.filter(i => i.reviewed).length };
  };
  const report = countCat('report');
  const attachment = countCat('attachment');
  const image = countCat('image');
  const standard = countCat('standard');
  const standardReused = active.filter(i => i.category === 'standard' && i.reused_pre_desensitized).length;
  const totalWarnings = active.reduce((acc, i) => acc + (Array.isArray(i.residual_warnings) ? i.residual_warnings.length : 0), 0);
  const totalRedactions = active.reduce((acc, i) => acc + (Number(i.redaction_count) || 0), 0);
  const unreviewed = active.filter(i => !i.reviewed);
  return {
    total: items.length,
    active: active.length,
    excluded: excluded.length,
    report,
    attachment,
    image,
    standard,
    standardReused,
    totalWarnings,
    totalRedactions,
    unreviewedCount: unreviewed.length,
    allReviewed: report.total >= 1 && unreviewed.length === 0,
  };
}

export function canConfirmBundle(manifest, declarationChecked) {
  if (!manifest || !declarationChecked) return false;
  const prog = summarizeBundleProgress(manifest);
  return prog.allReviewed;
}

export function isEagerPdfPage(pageNo, activePage = 1, eagerRadius = 1) {
  const p = Math.max(1, Number(pageNo) || 1);
  const active = Math.max(1, Number(activePage) || 1);
  return Math.abs(p - active) <= Math.max(0, Number(eagerRadius) ?? 1);
}

export function computeVisiblePdfPage(scrollContainer, rowElements = null) {
  if (!scrollContainer) return 1;
  const rows = rowElements || Array.from(scrollContainer.querySelectorAll('[data-pdf-page-row]'));
  if (!rows.length) return 1;
  const readPageNo = row => Number(row?.dataset?.pdfPageRow || row?.getAttribute?.('data-pdf-page-row')) || 1;
  const firstPage = readPageNo(rows[0]);
  const lastPage = readPageNo(rows[rows.length - 1]);
  const scrollTop = Number(scrollContainer.scrollTop || 0);
  const clientHeight = Number(scrollContainer.clientHeight || 0);
  const scrollHeight = Number(scrollContainer.scrollHeight || 0);
  if (scrollTop <= 4) return firstPage;
  if (clientHeight > 0 && scrollHeight > clientHeight && (scrollHeight - (scrollTop + clientHeight)) <= 6) {
    return lastPage;
  }
  const containerRect = typeof scrollContainer.getBoundingClientRect === 'function'
    ? scrollContainer.getBoundingClientRect()
    : { top: 0, height: clientHeight || 600 };
  const viewportHeight = containerRect.height || clientHeight || 600;
  const anchorY = containerRect.top + Math.min(180, viewportHeight * 0.38);

  let bestPage = firstPage;
  let bestDist = Infinity;
  for (const row of rows) {
    const p = readPageNo(row);
    const rect = typeof row.getBoundingClientRect === 'function'
      ? row.getBoundingClientRect()
      : { top: 0, bottom: 0 };
    if (rect.top <= anchorY && rect.bottom >= anchorY) {
      return p;
    }
    const dist = rect.bottom < anchorY ? (anchorY - rect.bottom) : (rect.top - anchorY);
    if (dist < bestDist) {
      bestDist = dist;
      bestPage = p;
    }
  }
  return bestPage;
}

function bindPdfPreviewImageResilience(img, baseSrcHint = '') {
  if (!img || typeof img.addEventListener !== 'function' || img._pdfLoadBound) return;
  img._pdfLoadBound = true;
  if (baseSrcHint) img._pdfBaseSrc = baseSrcHint;

  const getStage = () => (typeof img.closest === 'function' ? img.closest('.desens-canvas-stage') : null);
  const clearRetryUi = stage => {
    if (img._pdfRetryTimer) {
      clearTimeout(img._pdfRetryTimer);
      img._pdfRetryTimer = null;
    }
    if (stage && typeof stage.querySelector === 'function') {
      const overlay = stage.querySelector('.desens-page-retry-overlay');
      if (overlay && typeof overlay.remove === 'function') overlay.remove();
    }
  };

  img.addEventListener('load', () => {
    const stage = getStage();
    clearRetryUi(stage);
    img._pdfRetryCount = 0;
    if (stage && stage.classList) {
      stage.classList.remove('is-unloaded');
      stage.classList.remove?.('is-load-failed');
    }
  });

  img.addEventListener('error', () => {
    const stage = getStage();
    const base = img._pdfBaseSrc || (typeof img.getAttribute === 'function' ? img.getAttribute('src') : '') || img.src || '';
    if (!img._pdfBaseSrc && base) img._pdfBaseSrc = base;
    const attempt = (Number(img._pdfRetryCount) || 0) + 1;
    img._pdfRetryCount = attempt;
    if (base && attempt <= 3) {
      const delayMs = 1200 * attempt;
      if (img._pdfRetryTimer) clearTimeout(img._pdfRetryTimer);
      img._pdfRetryTimer = setTimeout(() => {
        const sep = base.includes('?') ? '&' : '?';
        img.src = `${base}${sep}_retry=${attempt}_${Date.now()}`;
      }, delayMs);
      return;
    }
    if (stage && stage.classList) {
      stage.classList.remove('is-unloaded');
      stage.classList.add?.('is-load-failed');
    }
    if (stage && typeof stage.appendChild === 'function' && globalThis.document?.createElement) {
      clearRetryUi(stage);
      const box = globalThis.document.createElement('div');
      box.className = 'desens-page-retry-overlay';
      const btn = globalThis.document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-sm desens-page-retry-btn';
      btn.textContent = '页面预览加载超时，点击重试';
      btn.addEventListener('click', ev => {
        ev.stopPropagation();
        clearRetryUi(stage);
        img._pdfRetryCount = 0;
        stage.classList?.remove?.('is-load-failed');
        stage.classList?.add?.('is-unloaded');
        if (base) {
          const sep = base.includes('?') ? '&' : '?';
          img.src = `${base}${sep}_retry=manual_${Date.now()}`;
        }
      });
      box.appendChild(btn);
      stage.appendChild(box);
    }
  });
}

export function hydratePdfPageRow(rowEl) {
  if (!rowEl || typeof rowEl.querySelectorAll !== 'function') return;
  for (const img of rowEl.querySelectorAll('img')) {
    const lazySrc = typeof img.getAttribute === 'function' ? img.getAttribute('data-lazy-src') : '';
    if (lazySrc) {
      bindPdfPreviewImageResilience(img, lazySrc);
      img.src = lazySrc;
      img.removeAttribute('data-lazy-src');
      img.classList?.remove('is-lazy');
    } else if (img.complete && Number(img.naturalWidth || 0) > 0) {
      const stage = typeof img.closest === 'function' ? img.closest('.desens-canvas-stage') : null;
      if (stage && stage.classList) stage.classList.remove('is-unloaded');
    } else {
      const curSrc = (typeof img.getAttribute === 'function' ? img.getAttribute('src') : '') || img.src || '';
      bindPdfPreviewImageResilience(img, curSrc);
    }
  }
}

function hydrateAroundPage(scrollContainer, centerPage, radius = 2) {
  if (!scrollContainer || typeof scrollContainer.querySelector !== 'function') return;
  const c = Math.max(1, Number(centerPage) || 1);
  for (let p = Math.max(1, c - radius); p <= c + radius; p += 1) {
    const row = scrollContainer.querySelector(`[data-pdf-page-row="${p}"]`);
    if (row) hydratePdfPageRow(row);
  }
}

export function scrollToPdfPage(scrollContainer, pageNo, options = {}) {
  if (!scrollContainer || typeof scrollContainer.querySelector !== 'function') return false;
  const smooth = options.smooth !== false;
  const targetPage = Math.max(1, Number(pageNo) || 1);
  const row = scrollContainer.querySelector(`[data-pdf-page-row="${targetPage}"]`);
  if (!row) return false;
  hydrateAroundPage(scrollContainer, targetPage, 1);
  scrollContainer._pdfProgrammaticTarget = targetPage;
  scrollContainer._pdfProgrammaticUntil = Date.now() + (smooth ? 450 : 90);
  const containerRect = typeof scrollContainer.getBoundingClientRect === 'function'
    ? scrollContainer.getBoundingClientRect()
    : { top: 0 };
  const rowRect = typeof row.getBoundingClientRect === 'function'
    ? row.getBoundingClientRect()
    : { top: Number(row.offsetTop || 0) };
  const nextTop = Math.max(0, Number(scrollContainer.scrollTop || 0) + (rowRect.top - containerRect.top) - 6);
  if (typeof scrollContainer.scrollTo === 'function') {
    scrollContainer.scrollTo({ top: nextTop, behavior: smooth ? 'smooth' : 'auto' });
  } else {
    scrollContainer.scrollTop = nextTop;
  }
  return true;
}

export function attachPdfScrollViewer(scrollContainer, options = {}) {
  if (!scrollContainer || typeof scrollContainer.querySelectorAll !== 'function') return () => {};
  if (typeof scrollContainer._pdfScrollCleanup === 'function') {
    scrollContainer._pdfScrollCleanup();
  }
  const rows = Array.from(scrollContainer.querySelectorAll('[data-pdf-page-row]'));
  if (!rows.length) return () => {};
  const initialPage = Math.max(1, Number(options.initialPage) || 1);
  const onPageChange = typeof options.onPageChange === 'function' ? options.onPageChange : null;
  let currentPage = initialPage;
  let rafId = 0;
  let tickPending = false;
  const scheduleFrame = typeof globalThis.requestAnimationFrame === 'function'
    ? globalThis.requestAnimationFrame.bind(globalThis)
    : (fn => setTimeout(fn, 16));
  const cancelFrame = typeof globalThis.cancelAnimationFrame === 'function'
    ? globalThis.cancelAnimationFrame.bind(globalThis)
    : clearTimeout;

  hydrateAroundPage(scrollContainer, initialPage, 1);

  let observer = null;
  if (typeof globalThis.IntersectionObserver === 'function') {
    observer = new globalThis.IntersectionObserver(entries => {
      for (const entry of entries) {
        if (entry.isIntersecting || entry.intersectionRatio > 0) {
          hydratePdfPageRow(entry.target);
          observer?.unobserve(entry.target);
        }
      }
    }, {
      root: scrollContainer,
      rootMargin: '900px 0px 1200px 0px',
      threshold: 0.01,
    });
    for (const row of rows) observer.observe(row);
  }

  const clearProgrammaticLock = () => {
    scrollContainer._pdfProgrammaticUntil = 0;
  };

  const handleScrollTick = () => {
    const visible = computeVisiblePdfPage(scrollContainer, rows);
    hydrateAroundPage(scrollContainer, visible, 2);
    const lockedUntil = Number(scrollContainer._pdfProgrammaticUntil || 0);
    if (lockedUntil > Date.now()) {
      if (visible === scrollContainer._pdfProgrammaticTarget) {
        scrollContainer._pdfProgrammaticUntil = 0;
      } else {
        return;
      }
    }
    if (visible !== currentPage) {
      currentPage = visible;
      if (onPageChange) onPageChange(visible);
    }
  };

  const onScroll = () => {
    if (tickPending) return;
    tickPending = true;
    rafId = scheduleFrame(() => {
      tickPending = false;
      rafId = 0;
      handleScrollTick();
    });
  };

  if (typeof scrollContainer.addEventListener === 'function') {
    scrollContainer.addEventListener('scroll', onScroll, { passive: true });
    scrollContainer.addEventListener('wheel', clearProgrammaticLock, { passive: true });
    scrollContainer.addEventListener('touchstart', clearProgrammaticLock, { passive: true });
  }

  if (initialPage > 1) {
    scrollToPdfPage(scrollContainer, initialPage, { smooth: false });
    scheduleFrame(() => {
      if (rows[0]?.isConnected !== false) {
        scrollToPdfPage(scrollContainer, initialPage, { smooth: false });
      }
    });
  } else {
    scrollContainer.scrollTop = 0;
  }

  const cleanup = () => {
    tickPending = false;
    if (rafId) {
      cancelFrame(rafId);
      rafId = 0;
    }
    if (observer) {
      observer.disconnect();
      observer = null;
    }
    if (typeof scrollContainer.removeEventListener === 'function') {
      scrollContainer.removeEventListener('scroll', onScroll);
      scrollContainer.removeEventListener('wheel', clearProgrammaticLock);
      scrollContainer.removeEventListener('touchstart', clearProgrammaticLock);
    }
    scrollContainer._pdfScrollCleanup = null;
  };
  scrollContainer._pdfScrollCleanup = cleanup;
  return cleanup;
}

const IMAGE_EXT_SET = new Set(['.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff', '.gif']);

function isVisualPreviewItem(item) {
  const ext = String(item?.extension || '').toLowerCase();
  return ext === '.pdf' || item?.category === 'image' || IMAGE_EXT_SET.has(ext);
}

export function renderDocxSheetHtml(data, escapeHtml = defaultEscapeHtml) {
  if (!data || data.preview_type !== 'docx') {
    return `<pre class="desens-text-pre">${escapeHtml(data?.content || '')}</pre>`;
  }
  const isDesensMode = data.mode !== 'original';
  const hasExactMask = Boolean(data.exact_cell_mask);
  const formatCellHtml = text => escapeHtml(text || '').replace(/\n/g, '<br>');
  const isMaskedCell = cell => {
    if (cell && cell.masked) return true;
    const t = String(cell?.text || '').trim();
    if (t.includes('[已脱敏]') || t.includes('[已移除]') || t.includes('[已物理移除]')) return true;
    return !hasExactMask && t === 'N/A';
  };

  const renderTable = (tbl, nested = false) => {
    const rows = tbl?.rows || [];
    if (!rows.length) return '';
    const trs = rows.map(row => {
      const tds = (row || []).map(cell => {
        const cs = Number(cell.colspan || 1) > 1 ? ` colspan="${Number(cell.colspan)}"` : '';
        const rs = Number(cell.rowspan || 1) > 1 ? ` rowspan="${Number(cell.rowspan)}"` : '';
        const txt = String(cell.text || '');
        const subs = Array.isArray(cell.subtables) ? cell.subtables.map(st => renderTable(st, true)).join('') : '';
        const imgTag = cell.has_image
          ? `<span class="desens-docx-img-chip">${isDesensMode ? '图片内容' : '原件内嵌图'}</span>`
          : '';
        const cls = isDesensMode && isMaskedCell(cell) ? ' class="desens-cell-masked"' : '';
        const innerParts = [
          imgTag,
          txt ? `<div class="desens-docx-cell-text">${formatCellHtml(txt)}</div>` : '',
          subs,
        ].filter(Boolean).join('');
        return `<td${cs}${rs}${cls}>${innerParts || '&nbsp;'}</td>`;
      }).join('');
      return `<tr>${tds}</tr>`;
    }).join('');
    return `<table class="desens-docx-table${nested ? ' is-nested' : ''}"><tbody>${trs}</tbody></table>`;
  };

  const headers = (data.headers || []).map(h => {
    if (typeof h === 'string') return `<div class="desens-docx-hdr-line">${formatCellHtml(h)}</div>`;
    if (h && h.type === 'table') return renderTable(h, false);
    return `<div class="desens-docx-hdr-line">${h?.has_image ? '<span class="desens-docx-img-chip">页眉图</span> ' : ''}${formatCellHtml(h?.text || '')}</div>`;
  }).filter(Boolean).join('');

  const blocks = (data.blocks || []).map(b => {
    if (b.type === 'table') return renderTable(b, false);
    return `<p class="desens-docx-para">${formatCellHtml(b.text || '')}</p>`;
  }).filter(Boolean).join('');

  if (!headers && !blocks) {
    return `<pre class="desens-text-pre">${escapeHtml(data.content || '')}</pre>`;
  }
  return `
    <div class="desens-docx-sheet">
      ${headers ? `<div class="desens-docx-header">${headers}</div>` : ''}
      <div class="desens-docx-body">${blocks}</div>
    </div>
  `;
}

export function createDesensitizationController(deps) {
  const {
    api,
    apiBase,
    escapeHtml,
    formatTime,
    showToast,
    notifyCore,
    showConfirm,
    openManagementDialog,
    closeManagementDialog,
    loadDocuments,
    loadStandards,
    switchView,
    openMaterialSetup,
    findDocument,
    state,
    els,
  } = deps;

  const wb = {
    documentId: '',
    queue: [],
    manifest: null,
    pollTimer: null,
    filter: 'all', // all | warnings | unreviewed
    selectedItemId: '',
    viewMode: 'item', // item | image_wall
    compareMode: false,
    showOcrBoxes: true,
    drawMode: false,
    page: 1,
    zoom: 100,
    sheetIndex: 0,
    busy: false,
    previewRequestVersion: 0,
    cachedPreview: null,
    // Standard modal state
    stdId: '',
    stdData: null,
    stdMode: 'desensitized',
    stdPage: 1,
    stdSheetIndex: 0,
    stdDrawMode: false,
    stdShowOcr: true,
    stdBusy: false,
    // Receipt modal state
    receiptDocId: '',
    // Cached authoritative policy info from GET /desensitization/policy
    policyInfo: null,
  };

  async function ensurePolicyInfo() {
    if (wb.policyInfo) return wb.policyInfo;
    try {
      const data = await api('/desensitization/policy');
      if (data && Array.isArray(data.forced_categories)) {
        wb.policyInfo = data;
        return wb.policyInfo;
      }
    } catch (_) {
      // Fall back to canonical bundled policy summary
    }
    return DEFAULT_DESENS_POLICY;
  }

  function clearPoll() {
    if (wb.pollTimer) {
      window.clearTimeout(wb.pollTimer);
      wb.pollTimer = null;
    }
  }

  function currentItem() {
    if (!wb.manifest?.items) return null;
    return wb.manifest.items.find(i => i.item_id === wb.selectedItemId) || null;
  }

  function itemPreviewUrl(documentId, itemId, { mode = 'desensitized', page = 1, sha = '' } = {}) {
    const params = new URLSearchParams({ mode, page: String(page) });
    if (sha) params.set('v', sha.slice(0, 12));
    return `${apiBase()}/documents/${encodeURIComponent(documentId)}/desensitization/items/${encodeURIComponent(itemId)}/preview?${params}`;
  }

  function standardPreviewUrl(standardId, { mode = 'desensitized', page = 1, imageId = '', sha = '' } = {}) {
    const params = new URLSearchParams({ mode, page: String(page) });
    if (imageId) params.set('image_id', imageId);
    if (sha) params.set('v', sha.slice(0, 12));
    return `${apiBase()}/standards/${encodeURIComponent(standardId)}/desensitization/preview?${params}`;
  }

  async function openSpecModal(policyInfo = null) {
    const info = policyInfo || wb.manifest?.policy_info || wb.stdData?.policy_info || await ensurePolicyInfo();
    const forced = info?.forced_categories || DEFAULT_DESENS_POLICY.forced_categories;
    const retained = info?.retained_whitelist || DEFAULT_DESENS_POLICY.retained_whitelist;
    els.desensSpecBody.innerHTML = `
      <p class="muted" style="margin:0 0 12px;">送审文档、表格与图片在提交 AI 审核前，均在本地自动完成以下脱敏处理并由人工核对确认。</p>
      <div class="desens-spec-grid">
        <div class="desens-spec-col desens-spec-forced">
          <h3>必须脱敏范围（8 大类 · 物理擦除）</h3>
          <ul>${forced.map(c => `<li><strong>${escapeHtml(c.title)}</strong><span>${escapeHtml(c.examples)}</span></li>`).join('')}</ul>
        </div>
        <div class="desens-spec-col desens-spec-retained">
          <h3>明确保留白名单（保障审核准确率）</h3>
          <ul>${retained.map(c => `<li><strong>${escapeHtml(c.title)}</strong><span>${escapeHtml(c.examples)}</span></li>`).join('')}</ul>
          <div class="desens-spec-tip"><strong>目视兜底提示：</strong>纯图形车标、强反光潦草手写字或保密外观轮廓，请使用工作台「+ 追加敏感词」「上传替换版」或对单张图片点击「排除出本次送审」。</div>
        </div>
      </div>
    `;
    els.desensSpecModal.hidden = false;
  }

  function closeSpecModal() {
    if (els.desensSpecModal) els.desensSpecModal.hidden = true;
  }

  // -------------------------------------------------------------------------
  // Confirmation Workbench (Track B)
  // -------------------------------------------------------------------------

  async function openConfirmWorkbench(documentId, queue = []) {
    clearPoll();
    wb.documentId = String(documentId);
    wb.queue = Array.isArray(queue) ? queue.filter(id => String(id) !== wb.documentId) : [];
    wb.manifest = null;
    wb.filter = 'all';
    wb.selectedItemId = '';
    wb.viewMode = 'item';
    wb.compareMode = false;
    wb.drawMode = false;
    wb.page = 1;
    wb.zoom = 100;
    wb.sheetIndex = 0;
    wb.busy = false;
    if (els.desensDeclarationCheck) els.desensDeclarationCheck.checked = false;
    if (els.desensDownloadZip) {
      els.desensDownloadZip.hidden = true;
      els.desensDownloadZip.disabled = true;
    }

    els.auditView.hidden = true;
    els.standardsView.hidden = true;
    els.setupView.hidden = true;
    els.desensitizationConfirmView.hidden = false;
    els.page.classList.add('is-setup', 'is-workbench');
    els.page.classList.remove('is-library');
    state.view = 'audit';

    const doc = findDocument(wb.documentId);
    els.desensDocName.textContent = doc?.file_name || '';
    updateQueueBadge();
    await fetchWorkbenchState();
  }

  function updateQueueBadge() {
    if (!els.desensQueueBadge) return;
    if (wb.queue.length > 0) {
      els.desensQueueBadge.hidden = false;
      els.desensQueueBadge.textContent = `批量队列：剩余 ${wb.queue.length} 份待确认`;
    } else {
      els.desensQueueBadge.hidden = true;
    }
  }

  async function fetchWorkbenchState() {
    clearPoll();
    const docId = wb.documentId;
    if (!docId || els.desensitizationConfirmView.hidden) return;
    try {
      const data = await api(`/documents/${encodeURIComponent(docId)}/desensitization`);
      if (wb.documentId !== docId || els.desensitizationConfirmView.hidden) return;
      els.desensDocName.textContent = data.file_name || els.desensDocName.textContent || '';
      if (data.status === 'running') {
        showToast('该文档已完成脱敏确认并正在执行 AI 审核', 'info');
        const nextId = wb.queue.shift();
        if (nextId) {
          void loadDocuments();
          await openMaterialSetup(nextId, wb.queue);
        } else {
          els.desensitizationConfirmView.hidden = true;
          els.page.classList.remove('is-workbench');
          switchView('audit');
          void loadDocuments();
        }
        return;
      }
      if (data.status === 'preparing') {
        if (els.desensDownloadZip) {
          els.desensDownloadZip.hidden = true;
          els.desensDownloadZip.disabled = true;
        }
        els.desensPreparingPanel.hidden = false;
        els.desensWorkbenchBody.hidden = true;
        els.desensPreparingBar.style.width = `${Math.max(8, Math.min(98, Number(data.progress) || 15))}%`;
        els.desensPreparingMessage.textContent = data.message || '正在本地执行脱敏与敏感残留扫描…';
        if (els.desensPreparingScope && !els.desensPreparingScope.innerHTML) {
          els.desensPreparingScope.innerHTML = renderDesensScopeSummaryHtml(wb.policyInfo, {
            collapsible: false,
            escapeHtml,
            summaryTitle: '正在自动脱敏以下内容',
          });
        }
        wb.pollTimer = window.setTimeout(fetchWorkbenchState, 1500);
        return;
      }
      if (data.status === 'failed') {
        wb.manifest = null;
        if (els.desensDownloadZip) {
          els.desensDownloadZip.hidden = true;
          els.desensDownloadZip.disabled = true;
        }
        els.desensPreparingPanel.hidden = true;
        els.desensWorkbenchBody.hidden = false;
        const errMsg = friendlyDesensError(data.error);
        els.desensGateBanner.innerHTML = `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <span class="error-line">脱敏生成失败：${escapeHtml(errMsg)}</span>
            <button type="button" class="btn btn-sm btn-primary" data-desens-retry-prepare>重新执行文档脱敏</button>
          </div>
        `;
        if (els.desensItemGroups) els.desensItemGroups.innerHTML = '';
        if (els.desensPreviewHeader) els.desensPreviewHeader.innerHTML = '';
        if (els.desensPreviewToolbar) els.desensPreviewToolbar.innerHTML = '';
        if (els.desensWarningsBar) els.desensWarningsBar.hidden = true;
        if (els.desensPreviewPager) els.desensPreviewPager.hidden = true;
        if (els.desensItemFooter) els.desensItemFooter.innerHTML = '';
        if (els.desensPreviewBody) {
          els.desensPreviewBody.innerHTML = `
            <div style="padding:32px 24px;text-align:center;">
              <p class="error-line" style="margin-bottom:12px;">${escapeHtml(errMsg)}</p>
              <button type="button" class="btn btn-primary" data-desens-retry-prepare>重新执行文档脱敏</button>
            </div>
          `;
        }
        renderSignoffBar();
        showToast(errMsg, 'error');
        return;
      }
      els.desensPreparingPanel.hidden = true;
      els.desensWorkbenchBody.hidden = false;
      if (els.desensDownloadZip) {
        els.desensDownloadZip.hidden = false;
        els.desensDownloadZip.disabled = false;
      }
      wb.manifest = data;
      if (!wb.selectedItemId || !data.items.some(i => i.item_id === wb.selectedItemId)) {
        const firstReport = data.items.find(i => i.category === 'report');
        wb.selectedItemId = firstReport ? firstReport.item_id : (data.items[0]?.item_id || '');
      }
      renderWorkbench();
      await loadSelectedItemPreview();
    } catch (error) {
      if (wb.documentId !== docId) return;
      if (error?.status === 401 || error?.sessionExpired) {
        clearPoll();
      }
      els.desensPreparingPanel.hidden = true;
      els.desensWorkbenchBody.hidden = false;
      els.desensGateBanner.innerHTML = `<span class="error-line">加载脱敏确认清单失败：${escapeHtml(error.message)}</span>`;
      if (!error?.sessionExpired) {
        showToast(error.message, 'error');
      }
    }
  }

  function renderWorkbench() {
    const m = wb.manifest;
    if (!m) return;
    const prog = summarizeBundleProgress(m);

    // Top confirmation banner
    els.desensGateBanner.innerHTML = `
      <div class="desens-gate-title">脱敏确认：以下为本次将发送给大模型的【全部】内容。未点击底部「确认符合脱敏规范并开始 AI 审核」前，系统不会向任何外部大模型发送任何数据进行审核。</div>
    `;
    if (els.desensWorkbenchScope) {
      els.desensWorkbenchScope.hidden = true;
      els.desensWorkbenchScope.innerHTML = '';
    }

    // OCR degraded notice
    if (m.summary?.ocr_models_unavailable) {
      els.desensOcrBanner.hidden = false;
      els.desensOcrBanner.innerHTML = '⚠️ 离线 OCR 模型文件尚未部署，扫描件与照片需在右侧通过「目视核验 + 上传替换版」或「排除出本次送审」完成兜底确认。';
    } else {
      els.desensOcrBanner.hidden = true;
    }

    // Prior identical bundle confirmation reuse banner
    if (m.matches_prior_confirmation && m.prior_confirmation) {
      const p = m.prior_confirmation;
      els.desensPriorBanner.hidden = false;
      els.desensPriorBanner.innerHTML = `
        <div><strong>检测到一致的已确认脱敏记录</strong>（曾由 ${escapeHtml(p.confirmed_by || '当前用户')} 于 ${escapeHtml(formatTime(p.confirmed_at))} 确认）。如复审无需修改，可直接复用上次确认。</div>
        <button type="button" class="btn btn-primary btn-sm" id="desensReusePriorBtn">复用上次确认并立即审核</button>
      `;
    } else {
      els.desensPriorBanner.hidden = true;
    }

    // Filter tabs
    const allItems = m.items || [];
    const warnCount = allItems.filter(i => !i.excluded && (i.residual_warnings || []).length > 0).length;
    const unrevCount = allItems.filter(i => !i.excluded && !i.reviewed).length;
    els.desensFilterTabs.innerHTML = [
      ['all', `全部 (${allItems.length})`],
      ['warnings', `有告警 (${warnCount})`],
      ['unreviewed', `未核对 (${unrevCount})`],
    ].map(([key, label]) => `<button type="button" class="desens-tab${wb.filter === key ? ' is-active' : ''}" data-desens-filter="${key}">${escapeHtml(label)}</button>`).join('');

    const matchesFilter = item => {
      if (wb.filter === 'warnings') return !item.excluded && (item.residual_warnings || []).length > 0;
      if (wb.filter === 'unreviewed') return !item.excluded && !item.reviewed;
      return true;
    };

    const renderItemRow = item => {
      const active = wb.viewMode === 'item' && item.item_id === wb.selectedItemId;
      const warns = (item.residual_warnings || []).length;
      let icon = '○';
      let iconCls = 'is-pending';
      if (item.excluded) { icon = '🚫'; iconCls = 'is-excluded'; }
      else if (item.reviewed) { icon = '✓'; iconCls = 'is-done'; }
      else if (warns > 0) { icon = '⚠'; iconCls = 'is-warn'; }
      else if (item.reused_pre_desensitized && item.library_confirmed) { icon = '⚡'; iconCls = 'is-reused'; }
      const subParts = [];
      if (item.category === 'image') {
        subParts.push(item.redaction_count ? `图片 · 已打码 ${item.redaction_count} 处` : '图片 · 未检出敏感文字');
      } else {
        if (item.page_count) subParts.push(`${item.page_count} 页`);
        if (item.redaction_count) subParts.push(`脱敏 ${item.redaction_count} 处`);
      }
      if (warns > 0) subParts.push(`${warns} 告警`);
      if (item.excluded) subParts.push('已排除');
      else if (item.replaced_by_user) subParts.push('人工替换版');
      else if (item.reused_pre_desensitized) subParts.push(item.library_confirmed ? '已脱敏确认' : '已脱敏');
      return `
        <button type="button" class="desens-item-row${active ? ' is-selected' : ''}${item.excluded ? ' is-excluded' : ''}" data-desens-item="${escapeHtml(item.item_id)}">
          <span class="desens-item-icon ${iconCls}">${icon}</span>
          <span class="desens-item-meta">
            <strong title="${escapeHtml(item.file_name)}">${escapeHtml(item.file_name)}</strong>
            <small>${escapeHtml(subParts.join(' · ') || '待核对')}</small>
          </span>
        </button>
      `;
    };

    const cnNums = ['一', '二', '三', '四'];
    const groups = [
      { cat: 'report', title: '一、待审核主文档', label: '待审核主文档' },
      { cat: 'attachment', title: '二、补充附件', label: '补充附件' },
      { cat: 'standard', title: '三、共享检测标准', label: '共享检测标准' },
      { cat: 'image', title: '四、文档嵌图', label: '文档嵌图' },
    ];

    const visibleGroups = groups.filter(g => g.cat === 'report' || allItems.some(i => i.category === g.cat));
    els.desensItemGroups.innerHTML = visibleGroups.map((g, idx) => {
      const groupItems = allItems.filter(i => i.category === g.cat);
      const visibleItems = groupItems.filter(matchesFilter);
      const displayTitle = `${cnNums[idx] || (idx + 1)}、${g.label}`;
      const hasUnreviewed = groupItems.some(i => !i.excluded && !i.reviewed);
      const actionBtns = [];
      if (g.cat === 'image' && groupItems.length > 0) {
        actionBtns.push(`<button type="button" class="action desens-group-btn" data-open-image-wall>${wb.viewMode === 'image_wall' ? '当前：缩略图总览' : '缩略图总览'}</button>`);
      }
      if (hasUnreviewed) {
        actionBtns.push(`<button type="button" class="action desens-group-btn" data-bulk-confirm-group="${escapeHtml(g.cat)}">全部完成脱敏确认</button>`);
      }
      return `
        <div class="desens-group">
          <div class="desens-group-head">
            <span>${escapeHtml(displayTitle)} (${groupItems.length})</span>
            ${actionBtns.length ? `<span class="desens-group-actions">${actionBtns.join('')}</span>` : ''}
          </div>
          <div class="desens-group-list">
            ${visibleItems.length ? visibleItems.map(renderItemRow).join('') : '<p class="desens-group-empty">当前筛选无项目</p>'}
          </div>
        </div>
      `;
    }).join('');

    renderPreviewChrome();
    renderSignoffBar();
  }

  function renderPreviewChrome() {
    if (wb.viewMode === 'image_wall') {
      const imgs = (wb.manifest?.items || []).filter(i => i.category === 'image');
      const hasUnrevImg = imgs.some(i => !i.excluded && !i.reviewed);
      els.desensPreviewHeader.innerHTML = `<div><strong>文档嵌图总览（共 ${imgs.length} 张）</strong><p class="muted" style="margin:2px 0 0;">快速目视浏览文档内嵌图与图片附件；点击任一图片查看详情，或排除非必需图片。</p></div>`;
      els.desensPreviewToolbar.innerHTML = [
        hasUnrevImg ? '<button type="button" class="btn btn-primary btn-sm" data-desens-action="bulk-confirm-images">✓ 全部完成脱敏确认</button>' : '',
        '<button type="button" class="btn btn-sm" data-desens-action="add-terms">+ 追加全局敏感词</button>',
      ].filter(Boolean).join('');
      els.desensWarningsBar.hidden = true;
      els.desensPreviewPager.hidden = true;
      els.desensItemFooter.innerHTML = '';
      return;
    }

    const item = currentItem();
    if (!item) {
      els.desensPreviewHeader.innerHTML = '<strong>请选择左侧待核验文件</strong>';
      els.desensPreviewToolbar.innerHTML = '';
      els.desensWarningsBar.hidden = true;
      els.desensPreviewPager.hidden = true;
      els.desensItemFooter.innerHTML = '';
      return;
    }

    const catLabels = { report: '待审核主文档', attachment: '补充附件', image: '文档嵌图', standard: '共享检测标准' };
    const ocrCount = (item.ocr_boxes || []).length;
    const manualCount = (item.manual_boxes || []).length;
    const warns = item.residual_warnings || [];
    els.desensPreviewHeader.innerHTML = `
      <div>
        <strong>${escapeHtml(item.file_name)}</strong>
        <span class="desens-cat-tag">${escapeHtml(catLabels[item.category] || item.category)}</span>
        ${item.reused_pre_desensitized ? '<span class="desens-reuse-tag">已脱敏</span>' : ''}
        ${item.replaced_by_user ? '<span class="desens-replace-tag">人工替换版</span>' : ''}
        <p class="muted" style="margin:3px 0 0;">脱敏 ${item.redaction_count || 0} 处${ocrCount > 0 ? ` · OCR 框 ${ocrCount}` : ''}${manualCount > 0 ? ` · 手动涂黑框 ${manualCount}` : ''} · 疑似残留 ${warns.length} 处</p>
      </div>
    `;

    const isVisual = isVisualPreviewItem(item);
    const tools = [];
    if (item.has_original_compare) {
      tools.push(`<button type="button" class="btn btn-sm${!wb.compareMode ? ' btn-primary' : ''}" data-desens-action="mode-single">脱敏结果</button>`);
      tools.push(`<button type="button" class="btn btn-sm${wb.compareMode ? ' btn-primary' : ''}" data-desens-action="mode-compare">原件/脱敏对照</button>`);
    }
    if (isVisual && !item.excluded && ocrCount > 0) {
      tools.push(`<button type="button" class="btn btn-sm${wb.showOcrBoxes ? ' is-toggled' : ''}" data-desens-action="toggle-ocr">👁 ${wb.showOcrBoxes ? '隐藏' : '显示'}OCR框 (${ocrCount})</button>`);
    }
    tools.push(`<button type="button" class="btn btn-sm" data-desens-action="add-terms">+ 追加敏感词${(wb.manifest?.custom_terms || []).length ? ` (${wb.manifest.custom_terms.length})` : ''}</button>`);
    tools.push(`<button type="button" class="btn btn-sm" data-desens-action="download-item">⬇ 下载脱敏件</button>`);
    if (!item.excluded) {
      tools.push(`<button type="button" class="btn btn-sm" data-desens-action="replace-item">⬆ 上传替换版</button>`);
    }
    els.desensPreviewToolbar.innerHTML = tools.join('');

    // Residual warnings bar
    if (warns.length > 0 && !item.excluded) {
      els.desensWarningsBar.hidden = false;
      els.desensWarningsBar.innerHTML = `
        <div class="desens-warnings-head">⚠️ 检测到 ${warns.length} 处疑似敏感残留（请核实或一键加入敏感词涂黑）：</div>
        <ul class="desens-warnings-list">
          ${warns.slice(0, 12).map((w, idx) => `
            <li>
              <span>${w.page ? `<button type="button" class="action" data-jump-page="${Number(w.page)}">第 ${Number(w.page)} 页</button> · ` : (w.location ? `${escapeHtml(w.location)} · ` : '')}${escapeHtml(w.reason || '')}：<code>${escapeHtml(w.snippet || '')}</code></span>
              ${w.suggested_term ? `<button type="button" class="action" data-quick-term="${escapeHtml(w.suggested_term)}" data-warn-idx="${idx}">[一键加入敏感词]</button>` : ''}
            </li>
          `).join('')}
        </ul>
      `;
    } else {
      els.desensWarningsBar.hidden = true;
    }

    // PDF pagination bar
    if (item.extension === '.pdf' && (item.page_count || 0) > 1) {
      const warnPages = [...new Set(warns.map(w => Number(w.page)).filter(p => p >= 1))].sort((a, b) => a - b);
      els.desensPreviewPager.hidden = false;
      els.desensPreviewPager.innerHTML = `
        <button type="button" class="btn btn-sm" data-page-nav="prev" ${wb.page <= 1 ? 'disabled' : ''}>◀ 上一页</button>
        <span>第 <input type="number" id="desensPageInput" class="desens-page-input" min="1" max="${item.page_count}" value="${wb.page}"> / ${item.page_count} 页</span>
        <button type="button" class="btn btn-sm" data-page-nav="next" ${wb.page >= item.page_count ? 'disabled' : ''}>下一页 ▶</button>
        ${warnPages.length ? `<button type="button" class="action" data-jump-page="${warnPages[0]}">跳至有告警页 (P${warnPages[0]})</button>` : ''}
        <span class="desens-zoom-group">
          <button type="button" class="action" data-zoom="-20">－</button>
          <span>${wb.zoom}%</span>
          <button type="button" class="action" data-zoom="20">＋</button>
        </span>
      `;
    } else {
      els.desensPreviewPager.hidden = true;
    }

    // Per-item footer
    const footerBtns = [];
    if (!item.excluded) {
      footerBtns.push(`<button type="button" class="btn ${item.reviewed ? '' : 'btn-primary'}" data-desens-action="toggle-reviewed">${item.reviewed ? '✓ 已标记符合脱敏规范（点击撤销）' : '✓ 标记本项符合脱敏规范'}</button>`);
    }
    if (item.excludable) {
      footerBtns.push(`<button type="button" class="btn ${item.excluded ? '' : 'danger-button'}" data-desens-action="toggle-excluded">${item.excluded ? '↩ 恢复参与本次送审' : '🚫 排除出本次送审'}</button>`);
    }
    els.desensItemFooter.innerHTML = footerBtns.join('');
  }

  function renderSignoffBar() {
    const m = wb.manifest;
    if (!m) return;
    const prog = summarizeBundleProgress(m);
    const parts = [
      `主报告 ${prog.report.reviewed}/${prog.report.total}${prog.report.reviewed === prog.report.total ? ' ✓' : ''}`,
      prog.attachment.total ? `补充附件 ${prog.attachment.reviewed}/${prog.attachment.total}${prog.attachment.reviewed === prog.attachment.total ? ' ✓' : ''}` : '',
      `共享标准 ${prog.standard.reviewed}/${prog.standard.total}${prog.standard.reviewed === prog.standard.total ? ' ✓' : ''}`,
      prog.image.total ? `文档嵌图 ${prog.image.reviewed}/${prog.image.total}${prog.image.reviewed === prog.image.total ? ' ✓' : ''}` : '',
      prog.excluded ? `已排除 ${prog.excluded} 项` : '',
    ].filter(Boolean);
    const bulkAllBtn = prog.unreviewedCount > 0
      ? ' <button type="button" class="action" data-bulk-confirm-all>全部完成脱敏确认</button>'
      : '';
    els.desensSignoffProgress.innerHTML = `脱敏确认进度：${escapeHtml(parts.join(' · '))}${bulkAllBtn}`;
    const ready = canConfirmBundle(m, Boolean(els.desensDeclarationCheck?.checked));
    if (els.desensConfirmOnlyButton) els.desensConfirmOnlyButton.disabled = !ready || wb.busy;
    els.desensConfirmButton.disabled = !ready || wb.busy;
  }

  async function loadSelectedItemPreview() {
    if (!wb.manifest) return;
    if (wb.viewMode === 'image_wall') {
      renderImageWall();
      return;
    }
    const item = currentItem();
    if (!item) return;
    if (item.excluded) {
      els.desensPreviewBody.innerHTML = '<div class="desens-excluded-placeholder"><strong>本项已标记为「排除出本次送审」</strong><p class="muted">确认放行后，本文件不会被发送给任何外部大模型。如需恢复，请点击下方「恢复参与本次送审」。</p></div>';
      return;
    }
    const reqVer = ++wb.previewRequestVersion;
    const isVisual = isVisualPreviewItem(item);
    if (isVisual) {
      renderVisualPreviewStage(item);
      return;
    }
    els.desensPreviewBody.innerHTML = '<p class="muted" style="padding:24px;">正在加载脱敏文档…</p>';
    try {
      const fetchJson = async mode => {
        const res = await fetch(itemPreviewUrl(wb.documentId, item.item_id, { mode, sha: item.desensitized_sha256 }), { credentials: 'same-origin' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      };
      const desData = await fetchJson('desensitized');
      const effectiveCompare = wb.compareMode && Boolean(item.has_original_compare);
      const origData = effectiveCompare ? await fetchJson('original') : null;
      if (reqVer !== wb.previewRequestVersion) return;
      wb.cachedPreview = { desData, origData };
      renderStructuredPreview(desData, origData);
    } catch (error) {
      if (reqVer !== wb.previewRequestVersion) return;
      els.desensPreviewBody.innerHTML = `<p class="error-line" style="padding:20px;">预览加载失败：${escapeHtml(error.message)}</p>`;
    }
  }

  function renderImageWall() {
    const imgs = (wb.manifest?.items || []).filter(i => i.category === 'image');
    if (!imgs.length) {
      els.desensPreviewBody.innerHTML = '<p class="muted" style="padding:24px;">本次送审无独立图片或嵌图。</p>';
      return;
    }
    els.desensPreviewBody.innerHTML = `
      <div class="desens-image-wall">
        ${imgs.map(img => {
          const url = itemPreviewUrl(wb.documentId, img.item_id, { mode: 'desensitized', sha: img.desensitized_sha256 });
          const ocrCount = (img.ocr_boxes || []).filter(b => b.enabled !== false).length;
          return `
            <div class="desens-wall-card${img.excluded ? ' is-excluded' : ''}${img.reviewed ? ' is-reviewed' : ''}">
              <div class="desens-wall-thumb" data-desens-item="${escapeHtml(img.item_id)}">
                <img src="${escapeHtml(url)}" alt="${escapeHtml(img.file_name)}" loading="lazy" />
                ${img.excluded ? '<span class="desens-wall-mask">已排除</span>' : ''}
              </div>
              <div class="desens-wall-info">
                <strong title="${escapeHtml(img.file_name)}">${escapeHtml(img.file_name)}</strong>
                <small>OCR遮挡 ${ocrCount} 处${(img.manual_boxes || []).length ? ` · 手动框 ${(img.manual_boxes || []).length}` : ''}</small>
                <div class="desens-wall-actions">
                  <button type="button" class="action" data-desens-item="${escapeHtml(img.item_id)}">查看详情</button>
                  ${!img.excluded ? `<button type="button" class="action" data-wall-review="${escapeHtml(img.item_id)}">${img.reviewed ? '已核对✓' : '标记已核对'}</button>` : ''}
                  <button type="button" class="action danger" data-wall-exclude="${escapeHtml(img.item_id)}">${img.excluded ? '恢复' : '排除'}</button>
                </div>
              </div>
            </div>
          `;
        }).join('')}
      </div>
    `;
  }

  function buildBoxesOverlayHtml(item, pageNo) {
    const overlays = [];
    const disabledSet = new Set(item.disabled_box_ids || []);
    if (wb.showOcrBoxes) {
      for (const box of (item.ocr_boxes || [])) {
        if (item.extension === '.pdf' && Number(box.page || 1) !== Number(pageNo)) continue;
        if (!Array.isArray(box.bbox) || box.bbox.length !== 4) continue;
        const [x0, y0, x1, y1] = box.bbox;
        const isDisabled = disabledSet.has(box.box_id) || box.enabled === false;
        const title = `${box.reason || 'OCR 命中'}${isDisabled ? '（已撤销，点击恢复遮挡）' : '（点击撤销误遮）'}`;
        overlays.push(`
          <button type="button" class="desens-box desens-box-ocr${isDisabled ? ' is-disabled' : ''}"
            data-toggle-ocr-box="${escapeHtml(box.box_id)}"
            title="${escapeHtml(title)}"
            style="left:${(x0 * 100).toFixed(2)}%;top:${(y0 * 100).toFixed(2)}%;width:${((x1 - x0) * 100).toFixed(2)}%;height:${((y1 - y0) * 100).toFixed(2)}%;">
            <span class="desens-box-label">${isDisabled ? '已撤销' : 'OCR'}</span>
          </button>
        `);
      }
    }
    for (const mb of (item.manual_boxes || [])) {
      if (item.extension === '.pdf' && Number(mb.page || 1) !== Number(pageNo)) continue;
      if (!Array.isArray(mb.bbox) || mb.bbox.length !== 4) continue;
      const [x0, y0, x1, y1] = mb.bbox;
      overlays.push(`
        <div class="desens-box desens-box-manual"
          style="left:${(x0 * 100).toFixed(2)}%;top:${(y0 * 100).toFixed(2)}%;width:${((x1 - x0) * 100).toFixed(2)}%;height:${((y1 - y0) * 100).toFixed(2)}%;">
          <span class="desens-box-label">手动涂黑</span>
          <button type="button" class="desens-box-del" data-remove-manual-box="${escapeHtml(mb.box_id)}" title="删除此手动涂黑框">&times;</button>
        </div>
      `);
    }
    return overlays.join('');
  }

  function syncWorkbenchPagerInPlace(totalPages) {
    if (!els.desensPreviewPager || els.desensPreviewPager.hidden) return;
    const prevBtn = els.desensPreviewPager.querySelector('[data-page-nav="prev"]');
    const nextBtn = els.desensPreviewPager.querySelector('[data-page-nav="next"]');
    const pageInput = els.desensPreviewPager.querySelector('#desensPageInput');
    if (prevBtn) prevBtn.disabled = wb.page <= 1;
    if (nextBtn) nextBtn.disabled = wb.page >= totalPages;
    if (pageInput && globalThis.document?.activeElement !== pageInput) {
      pageInput.value = String(wb.page);
    }
  }

  function renderVisualPreviewStage(item) {
    const isMultiPagePdf = item.extension === '.pdf' && Number(item.page_count || 0) > 1;
    const widthStyle = `width:${wb.zoom}%;`;
    const effectiveCompare = wb.compareMode && Boolean(item.has_original_compare);

    if (!isMultiPagePdf) {
      if (typeof els.desensPreviewBody?._pdfScrollCleanup === 'function') {
        els.desensPreviewBody._pdfScrollCleanup();
      }
      const desUrl = itemPreviewUrl(wb.documentId, item.item_id, { mode: 'desensitized', page: 1, sha: item.desensitized_sha256 });
      const origUrl = effectiveCompare ? itemPreviewUrl(wb.documentId, item.item_id, { mode: 'original', page: 1, sha: item.source_sha256 }) : '';
      const overlaysHtml = buildBoxesOverlayHtml(item, 1);

      const desColLabel = (item.ocr_boxes || []).length > 0 ? '脱敏后送审版（可点 OCR 框撤销误遮）' : '脱敏后送审版';
      const desPane = `
        <div class="desens-visual-col">
          ${effectiveCompare ? `<div class="desens-col-label">${desColLabel}</div>` : ''}
          <div class="desens-canvas-stage is-unloaded${wb.drawMode ? ' is-drawing' : ''}" data-redactable="1" data-page-no="1" style="${widthStyle}">
            <img class="desens-pdf-page-img" src="${escapeHtml(desUrl)}" alt="${escapeHtml(item.file_name)}" draggable="false" />
            <div class="desens-box-layer">${overlaysHtml}</div>
            <div class="desens-drag-rect" hidden></div>
          </div>
        </div>
      `;
      const origPane = effectiveCompare ? `
        <div class="desens-visual-col">
          <div class="desens-col-label">原始文件（仅本地对照，永不发给模型）</div>
          <div class="desens-canvas-stage is-unloaded" style="${widthStyle}">
            <img class="desens-pdf-page-img" src="${escapeHtml(origUrl)}" alt="原件" draggable="false" />
          </div>
        </div>
      ` : '';

      els.desensPreviewBody.innerHTML = `<div class="desens-visual-grid${effectiveCompare ? ' is-compare' : ''}">${origPane}${desPane}</div>`;
      hydratePdfPageRow(els.desensPreviewBody);
      return;
    }

    const totalPages = Math.max(1, Number(item.page_count) || 1);
    wb.page = Math.max(1, Math.min(totalPages, Number(wb.page) || 1));
    const warnPagesSet = new Set((item.residual_warnings || []).map(w => Number(w.page)).filter(p => p >= 1));
    const desColLabel = (item.ocr_boxes || []).length > 0 ? '脱敏后送审版（可点 OCR 框撤销误遮）' : '脱敏后送审版';
    const compareHeaderHtml = effectiveCompare ? `
      <div class="desens-pdf-compare-head">
        <div class="desens-col-label">原始文件（仅本地对照，永不发给模型）</div>
        <div class="desens-col-label">${desColLabel}</div>
      </div>
    ` : '';

    const pageRows = [];
    for (let p = 1; p <= totalPages; p += 1) {
      const eager = isEagerPdfPage(p, wb.page, 1);
      const desUrl = itemPreviewUrl(wb.documentId, item.item_id, { mode: 'desensitized', page: p, sha: item.desensitized_sha256 });
      const origUrl = effectiveCompare ? itemPreviewUrl(wb.documentId, item.item_id, { mode: 'original', page: p, sha: item.source_sha256 }) : '';
      const overlaysHtml = buildBoxesOverlayHtml(item, p);
      const desImgAttr = eager ? `src="${escapeHtml(desUrl)}"` : `data-lazy-src="${escapeHtml(desUrl)}"`;
      const origImgAttr = eager ? `src="${escapeHtml(origUrl)}"` : `data-lazy-src="${escapeHtml(origUrl)}"`;

      const origCol = effectiveCompare ? `
        <div class="desens-visual-col">
          <div class="desens-canvas-stage is-unloaded" style="${widthStyle}">
            <img class="desens-pdf-page-img${eager ? '' : ' is-lazy'}" ${origImgAttr} alt="原件 第 ${p} 页" draggable="false" />
          </div>
        </div>
      ` : '';
      const desCol = `
        <div class="desens-visual-col">
          <div class="desens-canvas-stage is-unloaded${wb.drawMode ? ' is-drawing' : ''}" data-redactable="1" data-page-no="${p}" style="${widthStyle}">
            <img class="desens-pdf-page-img${eager ? '' : ' is-lazy'}" ${desImgAttr} alt="${escapeHtml(item.file_name)} 第 ${p} 页" draggable="false" />
            <div class="desens-box-layer">${overlaysHtml}</div>
            <div class="desens-drag-rect" hidden></div>
          </div>
        </div>
      `;

      pageRows.push(`
        <div class="desens-pdf-page-row" data-pdf-page-row="${p}">
          <div class="desens-pdf-page-meta">
            <span>第 ${p} / ${totalPages} 页</span>
            ${warnPagesSet.has(p) ? '<span class="desens-page-warn-pill">⚠️ 疑似敏感残留</span>' : ''}
          </div>
          <div class="desens-visual-grid${effectiveCompare ? ' is-compare' : ''}">${origCol}${desCol}</div>
        </div>
      `);
    }

    els.desensPreviewBody.innerHTML = `<div class="desens-pdf-scroll-stack" data-pdf-item-id="${escapeHtml(item.item_id)}">${compareHeaderHtml}${pageRows.join('')}</div>`;
    attachPdfScrollViewer(els.desensPreviewBody, {
      totalPages,
      initialPage: wb.page,
      onPageChange: nextPage => {
        if (wb.page !== nextPage) {
          wb.page = nextPage;
          syncWorkbenchPagerInPlace(totalPages);
        }
      },
    });
  }

  function renderStructuredPreview(desData, origData) {
    const item = currentItem();
    const renderOne = (data, label) => {
      if (!data) return '';
      if (data.preview_type === 'spreadsheet') {
        const sheets = data.sheets || [];
        const sIdx = Math.min(wb.sheetIndex, Math.max(0, sheets.length - 1));
        const sheet = sheets[sIdx];
        const tabs = sheets.map((s, i) => `<button type="button" class="desens-sheet-tab${i === sIdx ? ' is-active' : ''}" data-sheet-index="${i}">${escapeHtml(s.name)}</button>`).join('');
        const rowsHtml = sheet ? (sheet.rows || []).map(r => `<tr>${r.map(c => `<td class="${String(c).includes('[已脱敏]') ? 'desens-cell-masked' : ''}">${escapeHtml(c)}</td>`).join('')}</tr>`).join('') : '';
        return `
          <div class="desens-struct-col">
            ${label ? `<div class="desens-col-label">${escapeHtml(label)}</div>` : ''}
            <div class="desens-sheet-tabs">${tabs}</div>
            <div class="desens-sheet-scroll"><table class="desens-sheet-table"><tbody>${rowsHtml}</tbody></table></div>
            ${sheet?.truncated ? `<p class="muted" style="font-size:12px;">仅预览前 120 行（共 ${sheet.total_rows} 行），可点击上方「下载脱敏件」查看完整工作簿。</p>` : ''}
          </div>
        `;
      }
      if (data.preview_type === 'docx') {
        return `
          <div class="desens-struct-col">
            ${label ? `<div class="desens-col-label">${escapeHtml(label)}</div>` : ''}
            ${renderDocxSheetHtml(data, escapeHtml)}
          </div>
        `;
      }
      return `
        <div class="desens-struct-col">
          ${label ? `<div class="desens-col-label">${escapeHtml(label)}</div>` : ''}
          <pre class="desens-text-pre">${escapeHtml(data.content || '')}</pre>
          ${data.truncated ? `<p class="muted" style="font-size:12px;">内容较长，仅展示前 60,000 字符。</p>` : ''}
        </div>
      `;
    };
    const diffs = (desData.diff_preview || []).slice(0, 60);
    let diffHtml = '';
    if (diffs.length) {
      const rows = diffs.map(d => {
        const loc = [d.location, d.sheet, d.cell, d.line ? `第 ${d.line} 行` : '', d.field ? `「${d.field}」` : '']
          .filter(Boolean).join(' · ') || '文档内容';
        const beforeTxt = d.before ? d.before : (d.before_len ? `原内容（${d.before_len} 字符）` : '已擦除敏感项');
        const afterTxt = d.after || '[已脱敏]';
        return `
          <tr>
            <td class="pr-nowrap">${escapeHtml(loc)}</td>
            <td class="desens-diff-before">${escapeHtml(beforeTxt)}</td>
            <td class="pr-nowrap"><code>${escapeHtml(afterTxt)}</code></td>
            <td class="muted">${escapeHtml(d.reason || '按脱敏规范自动处理')}</td>
          </tr>
        `;
      }).join('');
      diffHtml = `
        <details class="desens-diff-details" open>
          <summary>脱敏前后对照表（共 ${diffs.length} 处脱敏变更，原件内容仅在本地展示用于核对）</summary>
          <div class="desens-diff-table-wrap">
            <table class="desens-diff-table">
              <thead><tr><th>位置 / 字段</th><th>脱敏前原件内容（仅本地核对）</th><th>脱敏后送审内容</th><th>脱敏说明</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
        </details>
      `;
    } else if (item?.category === 'attachment') {
      diffHtml = `
        <div class="desens-diff-clean-note">✓ 本份补充附件未检出需替换的敏感字段（如有隐藏属性/批注作者已自动清除）；您也可点击上方「原件/脱敏对照」或「+ 追加敏感词」核验。</div>
      `;
    }
    els.desensPreviewBody.innerHTML = `
      ${diffHtml}
      <div class="desens-struct-grid${origData ? ' is-compare' : ''}">
        ${origData ? renderOne(origData, '原始文件（仅本地对照，永不发给模型）') : ''}
        ${renderOne(desData, origData ? '脱敏后送审版' : '')}
      </div>
    `;
  }

  function bindDelegatedCanvasDrag(containerEl, isDrawEnabledFn, onBoxDrawn) {
    if (!containerEl || containerEl._redactDragBound) return;
    containerEl._redactDragBound = true;

    let activeStage = null;
    let dragRect = null;
    let startX = 0;
    let startY = 0;

    const getRel = (stageEl, evt) => {
      const rect = stageEl.getBoundingClientRect();
      return {
        x: Math.max(0, Math.min(1, (evt.clientX - rect.left) / Math.max(1, rect.width))),
        y: Math.max(0, Math.min(1, (evt.clientY - rect.top) / Math.max(1, rect.height))),
      };
    };

    const onMouseMove = evt => {
      if (!activeStage || !dragRect) return;
      const pt = getRel(activeStage, evt);
      const x0 = Math.min(startX, pt.x);
      const y0 = Math.min(startY, pt.y);
      dragRect.style.left = `${x0 * 100}%`;
      dragRect.style.top = `${y0 * 100}%`;
      dragRect.style.width = `${Math.abs(pt.x - startX) * 100}%`;
      dragRect.style.height = `${Math.abs(pt.y - startY) * 100}%`;
    };

    const onMouseUp = async evt => {
      if (!activeStage) return;
      const stageEl = activeStage;
      const rectEl = dragRect;
      activeStage = null;
      dragRect = null;
      window.removeEventListener('mousemove', onMouseMove);
      window.removeEventListener('mouseup', onMouseUp);
      if (rectEl) rectEl.hidden = true;
      const pt = getRel(stageEl, evt);
      const x0 = Math.min(startX, pt.x);
      const y0 = Math.min(startY, pt.y);
      const x1 = Math.max(startX, pt.x);
      const y1 = Math.max(startY, pt.y);
      if ((x1 - x0) >= 0.01 && (y1 - y0) >= 0.01) {
        const pageNo = Math.max(1, Number(stageEl.dataset.pageNo) || 1);
        await onBoxDrawn([x0, y0, x1, y1], pageNo);
      }
    };

    containerEl.addEventListener('mousedown', evt => {
      if (evt.button !== 0 || !isDrawEnabledFn()) return;
      if (evt.target.closest('button')) return;
      const stageEl = evt.target.closest('.desens-canvas-stage[data-redactable="1"]');
      if (!stageEl || !containerEl.contains(stageEl)) return;
      evt.preventDefault();
      activeStage = stageEl;
      dragRect = stageEl.querySelector('.desens-drag-rect');
      const pt = getRel(stageEl, evt);
      startX = pt.x;
      startY = pt.y;
      if (dragRect) {
        dragRect.hidden = false;
        dragRect.style.left = `${startX * 100}%`;
        dragRect.style.top = `${startY * 100}%`;
        dragRect.style.width = '0%';
        dragRect.style.height = '0%';
      }
      window.addEventListener('mousemove', onMouseMove);
      window.addEventListener('mouseup', onMouseUp);
    });
  }

  async function withRedactionProgressOverlay({ title, message }, workFn) {
    const modal = els.desensBusyModal;
    let pct = 15;
    let timer = null;
    const setStage = (nextPct, nextMsg) => {
      pct = Math.max(pct, Math.min(100, Math.round(nextPct)));
      if (els.desensBusyBar) els.desensBusyBar.style.width = `${pct}%`;
      if (els.desensBusyPct) els.desensBusyPct.textContent = `${pct}%`;
      if (nextMsg && els.desensBusyMessage) els.desensBusyMessage.textContent = nextMsg;
    };
    const blockScroll = evt => {
      evt.preventDefault();
    };
    const onBeforeUnload = evt => {
      evt.preventDefault();
      evt.returnValue = '';
    };
    if (modal) {
      if (els.desensBusyTitle) els.desensBusyTitle.textContent = title || '正在重新执行脱敏…';
      if (els.desensBusyMessage) els.desensBusyMessage.textContent = message || '后台正在处理脱敏内容，请稍候，请勿离开当前页面…';
      if (els.desensBusyBar) els.desensBusyBar.style.width = '15%';
      if (els.desensBusyPct) els.desensBusyPct.textContent = '15%';
      modal.hidden = false;
      modal.addEventListener('wheel', blockScroll, { passive: false });
      modal.addEventListener('touchmove', blockScroll, { passive: false });
      globalThis.document?.body?.classList?.add('is-desens-busy-locked');
      globalThis.window?.addEventListener?.('beforeunload', onBeforeUnload);
      timer = setInterval(() => {
        if (pct < 86) {
          setStage(pct + Math.max(1, Math.round((88 - pct) * 0.14)));
        }
      }, 180);
    }
    try {
      const res = await workFn(setStage);
      if (modal) {
        setStage(100, '脱敏预览已更新完成');
        await new Promise(resolve => setTimeout(resolve, 90));
      }
      return res;
    } finally {
      if (timer) clearInterval(timer);
      if (modal) {
        modal.removeEventListener('wheel', blockScroll);
        modal.removeEventListener('touchmove', blockScroll);
        modal.hidden = true;
      }
      globalThis.document?.body?.classList?.remove('is-desens-busy-locked');
      globalThis.window?.removeEventListener?.('beforeunload', onBeforeUnload);
    }
  }

  async function mutateRedactions(payload) {
    if (wb.busy || !wb.documentId) return;
    wb.busy = true;
    const isTermEdit = Boolean(payload && ('custom_terms' in payload || 'add_terms' in payload));
    const addBtn = els.desensPreviewToolbar?.querySelector('[data-desens-action="add-terms"]');
    if (addBtn && isTermEdit) {
      addBtn.disabled = true;
      addBtn.classList?.add('is-loading');
    }
    renderSignoffBar();
    const overlayTitle = isTermEdit ? '正在应用自定义敏感词并重新脱敏…' : '正在更新脱敏涂黑并刷新预览…';
    const overlayMsg = isTermEdit
      ? '后台正在跨全文、表格与嵌图物理擦除敏感词，请稍候，请勿离开当前页面…'
      : '后台正在重新生成脱敏文件并校验残留风险，请稍候，请勿离开当前页面…';
    try {
      await withRedactionProgressOverlay({ title: overlayTitle, message: overlayMsg }, async setStage => {
        wb.manifest = await api(`/documents/${encodeURIComponent(wb.documentId)}/desensitization/redactions`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        setStage(92, '后台脱敏已完成，正在刷新预览画面…');
        renderWorkbench();
        await loadSelectedItemPreview();
      });
      const fb = wb.manifest?.redaction_feedback;
      if (fb && isTermEdit) {
        const activeList = fb.custom_terms || [];
        const hits = Number(fb.custom_term_hits || 0);
        if (!activeList.length) {
          showToast('已清空自定义敏感词并恢复默认脱敏预览', 'info');
        } else if (hits > 0) {
          showToast(`已应用自定义敏感词，共擦除 ${hits} 处匹配内容`, 'success');
        } else {
          showToast('已保存敏感词，当前文档与附件文字/图片OCR中未检出该词', 'info');
        }
      } else {
        showToast('已更新脱敏结果', 'success');
      }
    } catch (error) {
      renderPreviewChrome();
      showToast(error.message, 'error');
    } finally {
      wb.busy = false;
      renderSignoffBar();
    }
  }

  async function patchItem(itemId, payload) {
    if (wb.busy || !wb.documentId) return;
    wb.busy = true;
    try {
      wb.manifest = await api(`/documents/${encodeURIComponent(wb.documentId)}/desensitization/items/${encodeURIComponent(itemId)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      renderWorkbench();
      if (payload.excluded !== undefined) await loadSelectedItemPreview();
    } catch (error) {
      showToast(error.message, 'error');
    } finally {
      wb.busy = false;
      renderSignoffBar();
    }
  }

  function openCustomTermsDialog(currentTerms, onSave) {
    const body = `
      <label>自定义敏感词（每行或逗号/顿号分隔，将跨全文、表格及嵌图物理擦除）：
        <textarea id="desensCustomTermsInput" rows="5" placeholder="例如：某主机厂简称&#10;保密车型项目号&#10;内部项目名称">${escapeHtml((currentTerms || []).join('\n'))}</textarea>
      </label>
      <p class="muted" style="margin:6px 0 0;">保存后将立即应用并更新预览，请勿填入标准号、样品编号或设备编号。</p>
    `;
    openManagementDialog('追加自定义敏感词', body, async () => {
      const raw = els.managementBody.querySelector('#desensCustomTermsInput')?.value || '';
      const parts = raw.split(/[\r\n,，;；、]+/).map(s => s.trim()).filter(Boolean);
      const invalidShort = parts.filter(s => s.length === 1 && s.charCodeAt(0) <= 127);
      if (invalidShort.length > 0) {
        showToast(`单个英文字母或数字「${invalidShort[0]}」过短，请输入至少 2 个字符（或单个汉字）`, 'error');
        return;
      }
      const terms = parts.filter(s => s.length >= 2 || (s.length === 1 && s.charCodeAt(0) > 127));
      closeManagementDialog();
      await onSave(terms);
    }, '应用并重新脱敏');
    setTimeout(() => els.managementBody?.querySelector('#desensCustomTermsInput')?.focus(), 0);
  }

  async function submitConfirm({ acknowledgedResidualRisks = false, reusePrior = false, startAudit = true } = {}) {
    if (wb.busy || !wb.manifest) return;
    const m = wb.manifest;
    const prog = summarizeBundleProgress(m);
    if (!reusePrior && prog.totalWarnings > 0 && !acknowledgedResidualRisks) {
      const warnItems = (m.items || []).filter(i => !i.excluded && (i.residual_warnings || []).length > 0);
      const listHtml = warnItems.map(i => `<li><strong>${escapeHtml(i.file_name)}</strong>：${(i.residual_warnings || []).slice(0, 5).map(w => `${escapeHtml(w.reason || '')}（<code>${escapeHtml(w.snippet || '')}</code>）`).join('；')}</li>`).join('');
      const nextHint = startAudit
        ? '如确认均为非敏感信息，点击「已核实非敏感，确认放行」将正式启动 AI 审核；否则请取消并返回继续脱敏。'
        : '如确认均为非敏感信息，点击「已核实非敏感，确认放行」将保存脱敏确认（可稍后在列表勾选批量提交审核）；否则请取消并返回继续脱敏。';
      openManagementDialog(
        '确认疑似敏感残留项',
        `<p>当前仍有 <strong>${prog.totalWarnings}</strong> 处疑似敏感残留告警未清除，请逐项确认是否均为非敏感技术信息：</p><ul class="desens-confirm-warn-list">${listHtml}</ul><p class="muted">${nextHint}</p>`,
        async () => {
          closeManagementDialog();
          await submitConfirm({ acknowledgedResidualRisks: true, reusePrior, startAudit });
        },
        '已核实非敏感，确认放行',
      );
      return;
    }

    wb.busy = true;
    els.desensConfirmButton.disabled = true;
    if (els.desensConfirmOnlyButton) els.desensConfirmOnlyButton.disabled = true;
    const activeBtn = (!startAudit && els.desensConfirmOnlyButton) ? els.desensConfirmOnlyButton : els.desensConfirmButton;
    activeBtn.classList?.add('is-loading');
    activeBtn.textContent = startAudit ? '正在校验并启动 AI 审核…' : '正在保存脱敏确认…';
    try {
      const confirmedItems = (m.items || []).filter(i => !i.excluded).map(i => ({
        item_id: i.item_id,
        desensitized_sha256: i.desensitized_sha256,
      }));
      await api(`/documents/${encodeURIComponent(wb.documentId)}/desensitization/confirm`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          attempt_id: m.attempt_id,
          bundle_sha256: m.bundle_sha256,
          confirmed_items: confirmedItems,
          acknowledged_declaration: true,
          acknowledged_residual_risks: acknowledgedResidualRisks || prog.totalWarnings === 0,
          reuse_prior_confirmation: reusePrior,
          start_audit: startAudit,
        }),
      });
      const okMsg = startAudit
        ? '脱敏已人工确认并正式开始 AI 审核'
        : '已完成脱敏确认，可在列表勾选后批量提交审核';
      showToast(okMsg, 'success');
      notifyCore(okMsg, 'success');
      clearPoll();
      const nextId = wb.queue.shift();
      if (nextId) {
        void loadDocuments();
        const nextDoc = typeof findDocument === 'function' ? findDocument(nextId) : null;
        const nextPrepared = nextDoc && ['preparing', 'awaiting_confirmation'].includes(
          String(nextDoc.desensitization_status || nextDoc.status || ''),
        );
        if (!startAudit || nextPrepared) {
          await openConfirmWorkbench(nextId, wb.queue);
        } else {
          await openMaterialSetup(nextId, wb.queue);
        }
      } else {
        els.desensitizationConfirmView.hidden = true;
        els.page.classList.remove('is-workbench');
        switchView('audit');
        void loadDocuments();
      }
    } catch (error) {
      showToast(error.message, 'error');
      await fetchWorkbenchState();
    } finally {
      wb.busy = false;
      els.desensConfirmButton.classList?.remove('is-loading');
      els.desensConfirmButton.textContent = '确认符合脱敏规范并开始 AI 审核';
      if (els.desensConfirmOnlyButton) {
        els.desensConfirmOnlyButton.classList?.remove('is-loading');
        els.desensConfirmOnlyButton.textContent = '确认脱敏（稍后批量审核）';
      }
      renderSignoffBar();
    }
  }

  async function cancelWorkbench(returnToSetup = false) {
    clearPoll();
    const docId = wb.documentId;
    if (docId) {
      try {
        await api(`/documents/${encodeURIComponent(docId)}/desensitization/cancel`, { method: 'POST' });
      } catch (_) {
        // Non-fatal if already cancelled
      }
    }
    els.desensitizationConfirmView.hidden = true;
    els.page.classList.remove('is-workbench');
    if (returnToSetup && docId) {
      await openMaterialSetup(docId, wb.queue);
    } else {
      wb.queue = [];
      switchView('audit');
      void loadDocuments();
    }
  }

  // -------------------------------------------------------------------------
  // Track A: Standard Library Pre-Desensitization Modal
  // -------------------------------------------------------------------------

  async function openStandardDesensModal(standardId) {
    wb.stdId = String(standardId);
    wb.stdData = null;
    wb.stdMode = 'desensitized';
    wb.stdPage = 1;
    wb.stdSheetIndex = 0;
    wb.stdDrawMode = false;
    wb.stdShowOcr = true;
    wb.stdBusy = false;
    els.standardDesensTitle.textContent = '标准库脱敏核验';
    els.standardDesensSubtitle.textContent = '正在加载脱敏状态…';
    els.standardDesensBody.innerHTML = '<p class="muted" style="padding:20px;"><span class="loading-inline">正在读取脱敏结果…</span></p>';
    els.confirmStandardDesensBtn.hidden = true;
    els.standardDesensModal.hidden = false;
    await ensurePolicyInfo();
    await reloadStandardDesens(true);
  }

  async function reloadStandardDesens(autoPrepare = false) {
    const sid = wb.stdId;
    if (!sid || els.standardDesensModal.hidden) return;
    try {
      const data = await api(`/standards/${encodeURIComponent(sid)}/desensitization${autoPrepare ? '?prepare=1' : ''}`);
      if (wb.stdId !== sid || els.standardDesensModal.hidden) return;
      wb.stdData = data;
      els.standardDesensTitle.textContent = `标准库脱敏：${data.file_name || ''}`;
      const badge = desensitizationBadgeInfo({
        desensitization_status: data.desensitization_status,
        desensitization_summary: {
          library_confirmed: data.library_confirmed,
          residual_warning_count: (data.residual_warnings || []).length,
        },
      });
      els.standardDesensSubtitle.textContent = `${badge.text} · 脱敏 ${data.redaction_count || 0} 处 · 告警 ${(data.residual_warnings || []).length} 处${data.confirmed_by ? ` · 库级确认：${data.confirmed_by} (${formatTime(data.confirmed_at)})` : ''}`;
      els.confirmStandardDesensBtn.hidden = !data.can_manage || !data.prepared;
      els.confirmStandardDesensBtn.textContent = data.library_confirmed ? '重新确认库级脱敏合规' : '确认库级脱敏合规';
      await renderStandardDesensBody();
    } catch (error) {
      els.standardDesensBody.innerHTML = `<p class="error-line">加载失败：${escapeHtml(error.message)}</p>`;
    }
  }

  async function renderStandardDesensBody() {
    const d = wb.stdData;
    if (!d) return;
    const warns = d.residual_warnings || [];
    const isPdf = d.extension === '.pdf';
    const isImg = ['.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff', '.gif'].includes(d.extension);

    const effectiveStdMode = d.can_manage ? wb.stdMode : 'desensitized';
    const toolbar = `
      <div class="desens-preview-toolbar" style="margin-bottom:10px;">
        <button type="button" class="btn btn-sm${effectiveStdMode === 'desensitized' ? ' btn-primary' : ''}" data-std-action="mode-des">脱敏结果</button>
        ${d.can_manage ? `<button type="button" class="btn btn-sm${effectiveStdMode === 'original' ? ' btn-primary' : ''}" data-std-action="mode-orig">原件对照</button>` : ''}
        ${d.can_manage ? `<button type="button" class="btn btn-sm" data-std-action="add-terms">+ 自定义敏感词${(d.custom_terms || []).length ? ` (${d.custom_terms.length})` : ''}</button>` : ''}
        ${d.can_manage ? '<button type="button" class="btn btn-sm" data-std-action="replace">⬆ 上传替换版</button>' : ''}
      </div>
    `;
    const warnHtml = warns.length ? `
      <div class="desens-warnings-bar" style="margin-bottom:10px;">
        <div class="desens-warnings-head">⚠️ 检测到 ${warns.length} 处疑似敏感残留：</div>
        <ul class="desens-warnings-list">
          ${warns.slice(0, 10).map(w => `<li><span>${escapeHtml(w.location || '')} · ${escapeHtml(w.reason || '')}：<code>${escapeHtml(w.snippet || '')}</code></span>${d.can_manage && w.suggested_term ? `<button type="button" class="action" data-std-quick-term="${escapeHtml(w.suggested_term)}">[一键加入敏感词]</button>` : ''}</li>`).join('')}
        </ul>
      </div>
    ` : '';

    let previewHtml = '';
    const isMultiStdPdf = isPdf && Number(d.page_count || 0) > 1;
    if (isPdf || isImg) {
      const sha = effectiveStdMode === 'original' ? d.source_sha256 : d.desensitized_sha256;
      if (!isMultiStdPdf) {
        const url = standardPreviewUrl(d.standard_id, { mode: effectiveStdMode, page: 1, sha });
        previewHtml = `
          <div class="desens-canvas-stage${wb.stdDrawMode ? ' is-drawing' : ''}" data-redactable="1" data-page-no="1" style="max-width:720px;margin:0 auto;">
            <img src="${escapeHtml(url)}" alt="${escapeHtml(d.file_name)}" draggable="false" />
            <div class="desens-drag-rect" hidden></div>
          </div>
        `;
      } else {
        const totalPages = Math.max(1, Number(d.page_count) || 1);
        wb.stdPage = Math.max(1, Math.min(totalPages, Number(wb.stdPage) || 1));
        const rowsHtml = [];
        for (let p = 1; p <= totalPages; p += 1) {
          const eager = isEagerPdfPage(p, wb.stdPage, 1);
          const url = standardPreviewUrl(d.standard_id, { mode: effectiveStdMode, page: p, sha });
          const imgAttr = eager ? `src="${escapeHtml(url)}"` : `data-lazy-src="${escapeHtml(url)}"`;
          rowsHtml.push(`
            <div class="desens-pdf-page-row" data-pdf-page-row="${p}">
              <div class="desens-pdf-page-meta"><span>第 ${p} / ${totalPages} 页</span></div>
              <div class="desens-canvas-stage is-unloaded${wb.stdDrawMode ? ' is-drawing' : ''}" data-redactable="1" data-page-no="${p}" style="max-width:720px;margin:0 auto;">
                <img class="desens-pdf-page-img${eager ? '' : ' is-lazy'}" ${imgAttr} alt="${escapeHtml(d.file_name)} 第 ${p} 页" draggable="false" />
                <div class="desens-drag-rect" hidden></div>
              </div>
            </div>
          `);
        }
        previewHtml = `
          <div class="desens-preview-pager" style="margin-bottom:8px;">
            <button type="button" class="btn btn-sm" data-std-page="prev" ${wb.stdPage <= 1 ? 'disabled' : ''}>◀ 上一页</button>
            <span>第 <input type="number" class="desens-page-input" data-std-page-input min="1" max="${totalPages}" value="${wb.stdPage}"> / ${totalPages} 页</span>
            <button type="button" class="btn btn-sm" data-std-page="next" ${wb.stdPage >= totalPages ? 'disabled' : ''}>下一页 ▶</button>
          </div>
          <div class="standard-pdf-scroll-box" data-std-pdf-scroll>
            <div class="desens-pdf-scroll-stack">${rowsHtml.join('')}</div>
          </div>
        `;
      }
    } else {
      const res = await fetch(standardPreviewUrl(d.standard_id, { mode: effectiveStdMode, sha: d.desensitized_sha256 }), { credentials: 'same-origin' });
      const j = await res.json();
      if (j.preview_type === 'spreadsheet') {
        const sheets = j.sheets || [];
        const sIdx = Math.min(wb.stdSheetIndex, Math.max(0, sheets.length - 1));
        const sh = sheets[sIdx];
        previewHtml = `
          <div class="desens-sheet-tabs">${sheets.map((s, i) => `<button type="button" class="desens-sheet-tab${i === sIdx ? ' is-active' : ''}" data-std-sheet="${i}">${escapeHtml(s.name)}</button>`).join('')}</div>
          <div class="desens-sheet-scroll"><table class="desens-sheet-table"><tbody>${(sh?.rows || []).map(r => `<tr>${r.map(c => `<td class="${String(c).includes('[已脱敏]') ? 'desens-cell-masked' : ''}">${escapeHtml(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
        `;
      } else if (j.preview_type === 'docx') {
        previewHtml = renderDocxSheetHtml(j, escapeHtml);
      } else {
        previewHtml = `<pre class="desens-text-pre">${escapeHtml(j.content || '')}</pre>`;
      }
    }

    const scopeHtml = renderDesensScopeSummaryHtml(d.policy_info || wb.policyInfo, {
      collapsible: true,
      open: !d.prepared || warns.length > 0,
      escapeHtml,
    });
    els.standardDesensBody.innerHTML = `${scopeHtml}${toolbar}${warnHtml}<div class="standard-desens-preview">${previewHtml}</div>`;
    if (isMultiStdPdf) {
      const totalPages = Math.max(1, Number(d.page_count) || 1);
      const scrollBox = els.standardDesensBody.querySelector('[data-std-pdf-scroll]');
      attachPdfScrollViewer(scrollBox, {
        totalPages,
        initialPage: wb.stdPage,
        onPageChange: nextPage => {
          wb.stdPage = nextPage;
          syncStdPagerInPlace(totalPages);
        },
      });
    }
  }

  function syncStdPagerInPlace(totalPages) {
    if (!els.standardDesensBody) return;
    const prevBtn = els.standardDesensBody.querySelector('[data-std-page="prev"]');
    const nextBtn = els.standardDesensBody.querySelector('[data-std-page="next"]');
    const input = els.standardDesensBody.querySelector('[data-std-page-input]');
    if (prevBtn) prevBtn.disabled = wb.stdPage <= 1;
    if (nextBtn) nextBtn.disabled = wb.stdPage >= totalPages;
    if (input && globalThis.document?.activeElement !== input) input.value = String(wb.stdPage);
  }

  function syncReceiptPagerInPlace(box, totalPages) {
    if (!box) return;
    const prevBtn = box.querySelector('[data-receipt-page="prev"]');
    const nextBtn = box.querySelector('[data-receipt-page="next"]');
    const input = box.querySelector('[data-receipt-page-input]');
    if (prevBtn) prevBtn.disabled = wb.receiptPage <= 1;
    if (nextBtn) nextBtn.disabled = wb.receiptPage >= totalPages;
    if (input && globalThis.document?.activeElement !== input) input.value = String(wb.receiptPage);
  }

  async function applyStandardRedaction(payload) {
    if (wb.stdBusy || !wb.stdId) return;
    wb.stdBusy = true;
    const isTermEdit = Boolean(payload && ('custom_terms' in payload || 'add_terms' in payload));
    try {
      await withRedactionProgressOverlay({
        title: isTermEdit ? '正在应用标准库自定义敏感词…' : '正在更新标准库脱敏缓存…',
        message: '后台正在更新共享标准脱敏文件，请稍候，请勿离开当前页面…',
      }, async setStage => {
        wb.stdData = await api(`/standards/${encodeURIComponent(wb.stdId)}/desensitization/redactions`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        setStage(92, '正在刷新标准脱敏预览…');
        await renderStandardDesensBody();
      });
      void loadStandards();
      showToast('标准脱敏已更新', 'success');
    } catch (error) {
      showToast(error.message, 'error');
    } finally {
      wb.stdBusy = false;
    }
  }

  async function executeStandardsBackfill(selectedIds) {
    try {
      const payload = selectedIds.length
        ? { force: false, standard_ids: selectedIds }
        : { force: false };
      const res = await api('/standards/desensitization/backfill', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const queued = Number(res.queued || 0);
      const skipped = Number(res.skipped_already_desensitized || 0);
      if (queued > 0 && skipped > 0) {
        showToast(`已对 ${queued} 份未脱敏文档启动脱敏并编译（已跳过 ${skipped} 份已脱敏文档）`, 'success');
      } else if (queued > 0) {
        showToast(`已对 ${queued} 份未脱敏文档启动脱敏并编译`, 'success');
      } else {
        showToast('所选或当前文档均已脱敏，脱敏操作仅对未脱敏文档生效', 'info');
      }
      if (queued > 0 && state.selectedStandards) state.selectedStandards.clear();
      await loadStandards();
    } catch (error) {
      showToast(error.message, 'error');
    }
  }

  async function triggerStandardsBackfill() {
    const selectedIds = state.selectedStandards ? [...state.selectedStandards] : [];
    const loadedById = new Map((state.standards || []).map(row => [String(row.id), row]));
    const isRowDesens = row => {
      const s = String(row?.desensitization_status || '');
      return s === 'ready' || s === 'pending_review' || Boolean(row?.desensitization_summary?.library_confirmed);
    };
    let scopeSummary = '将对标准库中所有<strong>未脱敏</strong>文档执行「先脱敏、再编译」（已脱敏文档将自动跳过）。';
    if (selectedIds.length > 0) {
      const known = selectedIds.map(id => loadedById.get(id)).filter(Boolean);
      const knownUndesens = known.filter(r => !isRowDesens(r)).length;
      const knownSkip = known.length - knownUndesens;
      if (known.length === selectedIds.length) {
        scopeSummary = `将对已勾选的 <strong>${knownUndesens}</strong> 份未脱敏文档执行「先脱敏、再编译」${knownSkip ? `（自动跳过 ${knownSkip} 份已脱敏文档）` : ''}。`;
      } else {
        scopeSummary = `将对已勾选的 ${selectedIds.length} 份文档中的<strong>未脱敏</strong>文档执行「先脱敏、再编译」（已脱敏文档将自动跳过）。`;
      }
    }
    const policy = await ensurePolicyInfo();
    const dialogHtml = `
      <p class="desens-scope-dialog-intro">${scopeSummary}</p>
      ${renderDesensScopeSummaryHtml(policy, {
        collapsible: false,
        escapeHtml,
        summaryTitle: '将对以下内容执行自动脱敏',
      })}
      <p class="muted" style="margin:8px 0 0;font-size:12px;">注：仅完成脱敏且编译通过的文档会标记为「可使用」并允许参与审核；脱敏完成后可点击「已脱敏」标签预览或追加自定义敏感词。</p>
    `;
    openManagementDialog(
      '文档脱敏说明与确认',
      dialogHtml,
      async () => {
        closeManagementDialog();
        await executeStandardsBackfill(selectedIds);
      },
      '开始脱敏并编译',
    );
  }

  // -------------------------------------------------------------------------
  // Confirmation Receipt Modal
  // -------------------------------------------------------------------------

  async function openReceiptModal(documentId, initialItemId = '') {
    wb.receiptDocId = String(documentId);
    wb.receiptData = null;
    wb.receiptSelectedId = String(initialItemId || '');
    wb.receiptPage = 1;
    wb.receiptPageCount = 1;
    wb.receiptSheetIndex = 0;
    wb.receiptStructuredCache = Object.create(null);
    const titleEl = els.receiptModal?.querySelector('#receiptModalTitle');
    if (titleEl) titleEl.textContent = '已脱敏送审材料';
    els.receiptModalBody.innerHTML = '<p class="muted"><span class="loading-inline">正在加载已脱敏送审材料…</span></p>';
    els.receiptDownloadZip.hidden = true;
    els.receiptModal.hidden = false;
    try {
      const data = await api(`/documents/${encodeURIComponent(documentId)}/desensitization/receipt`);
      const r = data.receipt;
      if (!r) throw new Error('未找到脱敏材料记录');
      wb.receiptData = r;
      if (titleEl) titleEl.textContent = `已脱敏送审材料（共 ${Number(r.included_count || 0)} 份）`;
      els.receiptDownloadZip.hidden = false;
      renderReceiptModalBody();
    } catch (error) {
      els.receiptModalBody.innerHTML = `<p class="error-line">${escapeHtml(error.message)}</p>`;
    }
  }

  function renderReceiptModalBody() {
    const r = wb.receiptData;
    const documentId = wb.receiptDocId;
    if (!r || !documentId) return;
    const docBase = `${apiBase()}/documents/${encodeURIComponent(documentId)}`;
    const catMap = { report: '主报告', attachment: '补充附件', image: '文档嵌图', standard: '共享标准' };
    const excCount = Number(r.excluded_count || 0);
    els.receiptModalBody.innerHTML = `
      <div class="desens-receipt-meta">
        <div><span>确认人：</span><strong>${escapeHtml(r.confirmed_by || '')}</strong></div>
        <div><span>确认时间：</span>${escapeHtml(formatTime(r.confirmed_at))}</div>
        <div><span>送审材料：</span><strong>${Number(r.included_count || 0)} 份</strong>${excCount > 0 ? `（已排除 ${excCount} 项）` : ''}</div>
        ${(r.custom_terms || []).length ? `<div><span>追加敏感词：</span>${escapeHtml(r.custom_terms.join('、'))}</div>` : ''}
      </div>
      <div id="receiptInlinePreview" class="receipt-inline-preview" ${wb.receiptSelectedId ? '' : 'hidden'}></div>
      <table class="result-table receipt-items-table" style="margin-top:12px;">
        <thead><tr><th class="pr-nowrap">类别</th><th>脱敏材料名称（点击可在线查看）</th><th class="pr-nowrap">脱敏处理</th><th class="pr-nowrap">查看 / 下载</th></tr></thead>
        <tbody>
          ${(r.items || []).map(i => {
            const iid = String(i.item_id || '');
            const isSelected = !i.excluded && iid && wb.receiptSelectedId === iid;
            const redCnt = Number(i.redaction_count || 0);
            const redTxt = i.excluded ? '已排除' : (redCnt > 0 ? `脱敏 ${redCnt} 处` : '已脱敏');
            const dlUrl = iid ? `${docBase}/desensitization/items/${encodeURIComponent(iid)}/download` : '';
            const nameCell = (!i.excluded && iid)
              ? `<button type="button" class="desens-files-link receipt-name-btn" data-receipt-preview="${escapeHtml(iid)}">${escapeHtml(i.file_name)}</button>`
              : `<span class="muted">${escapeHtml(i.file_name)}</span>`;
            const actions = i.excluded ? '<span class="muted">未送审</span>' : [
              iid ? `<button type="button" class="action receipt-preview-btn${isSelected ? ' is-active' : ''}" data-receipt-preview="${escapeHtml(iid)}">${isSelected ? '收起预览' : '在线查看'}</button>` : '',
              dlUrl ? `<a class="progress-doc-link" href="${escapeHtml(dlUrl)}" target="_blank" rel="noopener">下载</a>` : '',
            ].filter(Boolean).join(' · ');
            return `
              <tr class="${isSelected ? 'is-selected-row' : ''}">
                <td class="pr-nowrap"><span class="progress-track-badge track-semantic">${escapeHtml(catMap[i.category] || i.category)}</span></td>
                <td>${nameCell}</td>
                <td class="pr-nowrap">${escapeHtml(redTxt)}</td>
                <td class="pr-nowrap">${actions || '—'}</td>
              </tr>
            `;
          }).join('')}
        </tbody>
      </table>
    `;
    if (wb.receiptSelectedId) {
      void loadReceiptItemPreview();
    }
  }

  async function loadReceiptItemPreview() {
    const r = wb.receiptData;
    const documentId = wb.receiptDocId;
    const iid = wb.receiptSelectedId;
    const box = els.receiptModalBody?.querySelector('#receiptInlinePreview');
    if (!r || !documentId || !iid || !box) return;
    const item = (r.items || []).find(it => String(it.item_id || '') === iid);
    if (!item || item.excluded) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    const docBase = `${apiBase()}/documents/${encodeURIComponent(documentId)}`;
    const dlUrl = `${docBase}/desensitization/items/${encodeURIComponent(iid)}/download`;
    const shaShort = encodeURIComponent((item.desensitized_sha256 || '').slice(0, 10));
    const buildReceiptPageUrl = p => `${docBase}/desensitization/items/${encodeURIComponent(iid)}/preview?mode=desensitized&page=${p}&sha=${shaShort}`;
    const probeApiUrl = buildReceiptPageUrl(1);
    box.innerHTML = `<div class="receipt-preview-head"><strong>${escapeHtml(item.file_name)}</strong><span class="muted loading-inline">正在加载脱敏内容预览…</span></div>`;
    try {
      const cacheKey = `${documentId}:${iid}:meta`;
      let cached = wb.receiptStructuredCache[cacheKey];
      if (!cached) {
        const res = await fetch(probeApiUrl, { credentials: 'same-origin' });
        if (!res.ok) throw new Error(`预览加载失败 (HTTP ${res.status})`);
        const ctype = String(res.headers.get('content-type') || '').toLowerCase();
        if (ctype.includes('application/json')) {
          cached = { kind: 'json', data: await res.json() };
        } else {
          const totalPages = Math.max(1, Number(res.headers.get('x-page-count') || item.page_count || 1));
          cached = { kind: 'image', url: probeApiUrl, totalPages };
        }
        wb.receiptStructuredCache[cacheKey] = cached;
      }
      if (wb.receiptSelectedId !== iid) return;
      const headRight = [
        `<a class="progress-doc-link" href="${escapeHtml(dlUrl)}" target="_blank" rel="noopener">⬇ 下载该脱敏件</a>`,
        `<button type="button" class="action" data-receipt-close-preview>关闭预览</button>`,
      ].filter(Boolean).join(' · ');
      let pagerHtml = '';
      let bodyHtml = '';
      let isMultiPdf = false;
      if (cached.kind === 'image') {
        wb.receiptPageCount = Math.max(1, Number(cached.totalPages) || 1);
        wb.receiptPage = Math.max(1, Math.min(wb.receiptPageCount, Number(wb.receiptPage) || 1));
        isMultiPdf = wb.receiptPageCount > 1;
        if (!isMultiPdf) {
          bodyHtml = `
            <div class="desens-canvas-stage" style="max-width:760px;margin:0 auto;">
              <img src="${escapeHtml(buildReceiptPageUrl(1))}" alt="${escapeHtml(item.file_name)}" />
            </div>
          `;
        } else {
          pagerHtml = `
            <div class="desens-preview-pager receipt-pdf-pager">
              <button type="button" class="btn btn-sm" data-receipt-page="prev" ${wb.receiptPage <= 1 ? 'disabled' : ''}>◀ 上一页</button>
              <span>第 <input type="number" class="desens-page-input" data-receipt-page-input min="1" max="${wb.receiptPageCount}" value="${wb.receiptPage}"> / ${wb.receiptPageCount} 页</span>
              <button type="button" class="btn btn-sm" data-receipt-page="next" ${wb.receiptPage >= wb.receiptPageCount ? 'disabled' : ''}>下一页 ▶</button>
            </div>
          `;
          const rowsHtml = [];
          for (let p = 1; p <= wb.receiptPageCount; p += 1) {
            const eager = isEagerPdfPage(p, wb.receiptPage, 1);
            const pUrl = buildReceiptPageUrl(p);
            const imgAttr = eager ? `src="${escapeHtml(pUrl)}"` : `data-lazy-src="${escapeHtml(pUrl)}"`;
            rowsHtml.push(`
              <div class="desens-pdf-page-row" data-pdf-page-row="${p}">
                <div class="desens-pdf-page-meta"><span>第 ${p} / ${wb.receiptPageCount} 页</span></div>
                <div class="desens-canvas-stage is-unloaded" style="max-width:780px;margin:0 auto;">
                  <img class="desens-pdf-page-img${eager ? '' : ' is-lazy'}" ${imgAttr} alt="${escapeHtml(item.file_name)} 第 ${p} 页" draggable="false" />
                </div>
              </div>
            `);
          }
          bodyHtml = `<div class="desens-pdf-scroll-stack">${rowsHtml.join('')}</div>`;
        }
      } else {
        const j = cached.data || {};
        if (j.preview_type === 'spreadsheet') {
          const sheets = j.sheets || [];
          const sIdx = Math.min(wb.receiptSheetIndex, Math.max(0, sheets.length - 1));
          const sh = sheets[sIdx];
          bodyHtml = `
            <div class="desens-sheet-tabs">${sheets.map((s, idx) => `<button type="button" class="desens-sheet-tab${idx === sIdx ? ' is-active' : ''}" data-receipt-sheet="${idx}">${escapeHtml(s.name)}</button>`).join('')}</div>
            <div class="desens-sheet-scroll"><table class="desens-sheet-table"><tbody>${(sh?.rows || []).map(row => `<tr>${row.map(c => `<td class="${String(c).includes('[已脱敏]') ? 'desens-cell-masked' : ''}">${escapeHtml(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
            ${sh?.truncated ? `<p class="muted" style="font-size:12px;margin:6px 0 0;">仅预览前 120 行（共 ${sh.total_rows} 行），点击「下载该脱敏件」可查看完整工作簿。</p>` : ''}
          `;
        } else if (j.preview_type === 'docx') {
          bodyHtml = renderDocxSheetHtml(j, escapeHtml);
        } else {
          bodyHtml = `<pre class="desens-text-pre">${escapeHtml(j.content || '')}</pre>`;
        }
      }
      box.innerHTML = `
        <div class="receipt-preview-head">
          <strong>📄 ${escapeHtml(item.file_name)}（脱敏后内容预览）</strong>
          <div class="receipt-preview-actions">${headRight}</div>
        </div>
        ${pagerHtml}
        <div class="receipt-preview-stage${isMultiPdf ? ' is-pdf-scroll' : ''}" data-receipt-pdf-scroll>${bodyHtml}</div>
      `;
      if (isMultiPdf) {
        const scrollStage = box.querySelector('[data-receipt-pdf-scroll]');
        attachPdfScrollViewer(scrollStage, {
          totalPages: wb.receiptPageCount,
          initialPage: wb.receiptPage,
          onPageChange: nextPage => {
            wb.receiptPage = nextPage;
            syncReceiptPagerInPlace(box, wb.receiptPageCount);
          },
        });
      }
    } catch (err) {
      box.innerHTML = `<div class="receipt-preview-head"><strong>${escapeHtml(item.file_name)}</strong><button type="button" class="action" data-receipt-close-preview>关闭</button></div><p class="error-line">${escapeHtml(err.message || String(err))}</p>`;
    }
  }

  // -------------------------------------------------------------------------
  // Event Binding
  // -------------------------------------------------------------------------

  function bindDesensitizationEvents() {
    els.desensBackToSetup?.addEventListener('click', () => cancelWorkbench(true));
    els.desensCancelButton?.addEventListener('click', () => cancelWorkbench(false));
    els.desensCancelPreparing?.addEventListener('click', () => cancelWorkbench(false));
    els.desensSpecButton?.addEventListener('click', () => openSpecModal());
    els.libraryDesensSpecLink?.addEventListener('click', () => openSpecModal());
    els.closeDesensSpec?.addEventListener('click', closeSpecModal);
    els.closeDesensSpecIcon?.addEventListener('click', closeSpecModal);
    els.desensSpecModal?.addEventListener('click', e => { if (e.target === els.desensSpecModal) closeSpecModal(); });

    els.desensDownloadZip?.addEventListener('click', () => {
      if (!wb.documentId || !wb.manifest) {
        showToast('脱敏包尚未生成完成，请等待文档脱敏完成后再下载。', 'info');
        return;
      }
      window.open(`${apiBase()}/documents/${encodeURIComponent(wb.documentId)}/desensitization/download-zip`, '_blank', 'noopener');
    });

    els.desensDeclarationCheck?.addEventListener('change', () => renderSignoffBar());
    els.desensConfirmOnlyButton?.addEventListener('click', () => submitConfirm({ startAudit: false }));
    els.desensConfirmButton?.addEventListener('click', () => submitConfirm({ startAudit: true }));

    els.desensPriorBanner?.addEventListener('click', e => {
      if (e.target.closest('#desensReusePriorBtn')) {
        if (els.desensDeclarationCheck) els.desensDeclarationCheck.checked = true;
        renderSignoffBar();
        submitConfirm({ reusePrior: true, acknowledgedResidualRisks: true });
      }
    });

    els.desensFilterTabs?.addEventListener('click', e => {
      const btn = e.target.closest('[data-desens-filter]');
      if (!btn) return;
      wb.filter = btn.dataset.desensFilter;
      renderWorkbench();
    });

    els.desensItemGroups?.addEventListener('click', async e => {
      if (e.target.closest('[data-open-image-wall]')) {
        wb.viewMode = 'image_wall';
        renderWorkbench();
        await loadSelectedItemPreview();
        return;
      }
      const bulkBtn = e.target.closest('[data-bulk-confirm-group]');
      if (bulkBtn) {
        await patchItem('_bulk_group', { category: bulkBtn.dataset.bulkConfirmGroup, reviewed: true });
        return;
      }
      if (e.target.closest('[data-bulk-mark-standards]')) {
        await patchItem('_bulk_group', { category: 'standard', reviewed: true });
        return;
      }
      const row = e.target.closest('[data-desens-item]');
      if (!row) return;
      wb.viewMode = 'item';
      wb.selectedItemId = row.dataset.desensItem;
      wb.page = 1;
      wb.sheetIndex = 0;
      wb.drawMode = false;
      renderWorkbench();
      await loadSelectedItemPreview();
    });

    els.desensSignoffProgress?.addEventListener('click', async e => {
      if (e.target.closest('[data-bulk-confirm-all]')) {
        await patchItem('_bulk_group', { category: 'all', reviewed: true });
      }
    });

    bindDelegatedCanvasDrag(
      els.desensPreviewBody,
      () => Boolean(wb.drawMode && !wb.busy && currentItem() && !currentItem().excluded),
      async (bbox, pageNo) => {
        const item = currentItem();
        if (!item) return;
        wb.page = pageNo;
        await mutateRedactions({
          item_id: item.item_id,
          add_manual_box: { page: pageNo, bbox, reason: '人工框选涂黑' },
        });
      },
    );

    bindDelegatedCanvasDrag(
      els.standardDesensBody,
      () => Boolean(wb.stdDrawMode && !wb.stdBusy && wb.stdData?.can_manage),
      async (bbox, pageNo) => {
        const d = wb.stdData;
        if (!d) return;
        wb.stdPage = pageNo;
        const boxes = [...(d.manual_boxes || []), { page: pageNo, bbox, reason: '库级手动涂黑' }];
        await applyStandardRedaction({ manual_boxes: boxes });
      },
    );

    els.desensPreviewToolbar?.addEventListener('click', async e => {
      const btn = e.target.closest('[data-desens-action]');
      if (!btn) return;
      const action = btn.dataset.desensAction;
      if (action === 'bulk-confirm-images') {
        await patchItem('_bulk_group', { category: 'image', reviewed: true });
        if (wb.viewMode === 'image_wall') renderImageWall();
        return;
      }
      const item = currentItem();
      if (action === 'mode-single') { wb.compareMode = false; renderPreviewChrome(); await loadSelectedItemPreview(); }
      else if (action === 'mode-compare') { wb.compareMode = true; renderPreviewChrome(); await loadSelectedItemPreview(); }
      else if (action === 'toggle-ocr') { wb.showOcrBoxes = !wb.showOcrBoxes; renderPreviewChrome(); await loadSelectedItemPreview(); }
      else if (action === 'add-terms') {
        openCustomTermsDialog(wb.manifest?.custom_terms || [], terms => mutateRedactions({ custom_terms: terms, force_reapply: true }));
      } else if (action === 'download-item' && item) {
        window.open(`${apiBase()}/documents/${encodeURIComponent(wb.documentId)}/desensitization/items/${encodeURIComponent(item.item_id)}/download`, '_blank', 'noopener');
      } else if (action === 'replace-item' && item) {
        els.desensReplaceFileInput.value = '';
        els.desensReplaceFileInput.accept = item.extension || '';
        els.desensReplaceFileInput.click();
      }
    });

    els.desensReplaceFileInput?.addEventListener('change', async () => {
      const file = els.desensReplaceFileInput.files?.[0];
      const item = currentItem();
      if (!file || !item) return;
      const replaceBtn = els.desensPreviewToolbar?.querySelector('[data-desens-action="replace-item"]');
      if (replaceBtn) {
        replaceBtn.disabled = true;
        replaceBtn.classList?.add('is-loading');
      }
      const form = new FormData();
      form.append('file', file);
      try {
        await withRedactionProgressOverlay({
          title: '正在上传替换脱敏件并扫描残留风险…',
          message: '后台正在校验替换文件与脱敏合规状态，请稍候，请勿离开当前页面…',
        }, async setStage => {
          wb.manifest = await api(`/documents/${encodeURIComponent(wb.documentId)}/desensitization/items/${encodeURIComponent(item.item_id)}/replace`, {
            method: 'POST',
            body: form,
          });
          setStage(92, '正在刷新替换后预览…');
          wb.page = 1;
          renderWorkbench();
          await loadSelectedItemPreview();
        });
        showToast('已替换为上传的脱敏件', 'success');
      } catch (error) {
        showToast(error.message, 'error');
      } finally {
        if (replaceBtn) {
          replaceBtn.classList?.remove('is-loading');
          replaceBtn.disabled = false;
        }
      }
    });

    els.desensWarningsBar?.addEventListener('click', async e => {
      const jump = e.target.closest('[data-jump-page]');
      if (jump) {
        const item = currentItem();
        wb.page = Math.max(1, Math.min(item?.page_count || 1, Number(jump.dataset.jumpPage) || 1));
        syncWorkbenchPagerInPlace(item?.page_count || 1);
        if (!scrollToPdfPage(els.desensPreviewBody, wb.page, { smooth: true })) {
          renderPreviewChrome();
          await loadSelectedItemPreview();
        }
        return;
      }
      const quick = e.target.closest('[data-quick-term]');
      if (quick) {
        await mutateRedactions({ add_terms: [quick.dataset.quickTerm] });
      }
    });

    els.desensPreviewBody?.addEventListener('click', async e => {
      const sheetBtn = e.target.closest('[data-sheet-index]');
      if (sheetBtn && wb.cachedPreview) {
        wb.sheetIndex = Number(sheetBtn.dataset.sheetIndex) || 0;
        renderStructuredPreview(wb.cachedPreview.desData, wb.cachedPreview.origData);
        return;
      }
      const ocrBtn = e.target.closest('[data-toggle-ocr-box]');
      if (ocrBtn && currentItem()) {
        const pageRow = e.target.closest('[data-pdf-page-row]');
        if (pageRow) wb.page = Number(pageRow.dataset.pdfPageRow) || wb.page;
        await mutateRedactions({ item_id: currentItem().item_id, toggle_box_id: ocrBtn.dataset.toggleOcrBox });
        return;
      }
      const delManual = e.target.closest('[data-remove-manual-box]');
      if (delManual && currentItem()) {
        const pageRow = e.target.closest('[data-pdf-page-row]');
        if (pageRow) wb.page = Number(pageRow.dataset.pdfPageRow) || wb.page;
        await mutateRedactions({ item_id: currentItem().item_id, remove_manual_box_id: delManual.dataset.removeManualBox });
        return;
      }
      const wallReview = e.target.closest('[data-wall-review]');
      if (wallReview) {
        const target = (wb.manifest?.items || []).find(i => i.item_id === wallReview.dataset.wallReview);
        if (target) await patchItem(target.item_id, { reviewed: !target.reviewed });
        renderImageWall();
        return;
      }
      const wallExc = e.target.closest('[data-wall-exclude]');
      if (wallExc) {
        const target = (wb.manifest?.items || []).find(i => i.item_id === wallExc.dataset.wallExclude);
        if (target) await patchItem(target.item_id, { excluded: !target.excluded });
        renderImageWall();
        return;
      }
      const openItem = e.target.closest('[data-desens-item]');
      if (openItem) {
        wb.viewMode = 'item';
        wb.selectedItemId = openItem.dataset.desensItem;
        wb.page = 1;
        renderWorkbench();
        await loadSelectedItemPreview();
      }
    });

    els.desensPreviewPager?.addEventListener('click', async e => {
      const item = currentItem();
      if (!item) return;
      const totalPages = Math.max(1, Number(item.page_count) || 1);
      const nav = e.target.closest('[data-page-nav]');
      if (nav) {
        wb.page = nav.dataset.pageNav === 'prev' ? Math.max(1, wb.page - 1) : Math.min(totalPages, wb.page + 1);
        syncWorkbenchPagerInPlace(totalPages);
        if (!scrollToPdfPage(els.desensPreviewBody, wb.page, { smooth: true })) {
          renderPreviewChrome();
          await loadSelectedItemPreview();
        }
        return;
      }
      const jump = e.target.closest('[data-jump-page]');
      if (jump) {
        wb.page = Math.max(1, Math.min(totalPages, Number(jump.dataset.jumpPage) || 1));
        syncWorkbenchPagerInPlace(totalPages);
        if (!scrollToPdfPage(els.desensPreviewBody, wb.page, { smooth: true })) {
          renderPreviewChrome();
          await loadSelectedItemPreview();
        }
        return;
      }
      const zoomBtn = e.target.closest('[data-zoom]');
      if (zoomBtn) {
        wb.zoom = Math.max(60, Math.min(180, wb.zoom + Number(zoomBtn.dataset.zoom)));
        renderPreviewChrome();
        const stages = els.desensPreviewBody?.querySelectorAll('.desens-pdf-scroll-stack .desens-canvas-stage');
        if (stages?.length) {
          for (const st of stages) st.style.width = `${wb.zoom}%`;
          scrollToPdfPage(els.desensPreviewBody, wb.page, { smooth: false });
        } else {
          await loadSelectedItemPreview();
        }
      }
    });

    els.desensPreviewPager?.addEventListener('change', async e => {
      if (e.target.id === 'desensPageInput' && currentItem()) {
        const totalPages = Math.max(1, Number(currentItem().page_count) || 1);
        wb.page = Math.max(1, Math.min(totalPages, Number(e.target.value) || 1));
        e.target.value = String(wb.page);
        syncWorkbenchPagerInPlace(totalPages);
        if (!scrollToPdfPage(els.desensPreviewBody, wb.page, { smooth: true })) {
          renderPreviewChrome();
          await loadSelectedItemPreview();
        }
      }
    });

    els.desensItemFooter?.addEventListener('click', async e => {
      const btn = e.target.closest('[data-desens-action]');
      const item = currentItem();
      if (!btn || !item) return;
      if (btn.dataset.desensAction === 'toggle-reviewed') {
        await patchItem(item.item_id, { reviewed: !item.reviewed });
      } else if (btn.dataset.desensAction === 'toggle-excluded') {
        await patchItem(item.item_id, { excluded: !item.excluded });
      }
    });

    els.desensitizationConfirmView?.addEventListener('click', async e => {
      const retryBtn = e.target.closest('[data-desens-retry-prepare]');
      if (!retryBtn || !wb.documentId || retryBtn.disabled) return;
      retryBtn.disabled = true;
      retryBtn.classList?.add('is-loading');
      try {
        await api(`/documents/${encodeURIComponent(wb.documentId)}/desensitization/prepare`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ force_desensitize: true }),
        });
        void loadDocuments?.();
        await fetchWorkbenchState();
      } catch (err) {
        showToast(friendlyDesensError(err.message), 'error');
        if (typeof openMaterialSetup === 'function') {
          await openMaterialSetup(wb.documentId, wb.queue);
        }
      } finally {
        retryBtn.disabled = false;
        retryBtn.classList?.remove('is-loading');
      }
    });

    // Standard Pre-Desensitization Modal events
    const closeStdModal = () => { if (els.standardDesensModal) els.standardDesensModal.hidden = true; };
    els.closeStandardDesens?.addEventListener('click', closeStdModal);
    els.closeStandardDesensIcon?.addEventListener('click', closeStdModal);
    els.standardDesensModal?.addEventListener('click', e => { if (e.target === els.standardDesensModal) closeStdModal(); });

    els.standardDesensBody?.addEventListener('click', async e => {
      const btn = e.target.closest('[data-std-action]');
      if (btn && wb.stdData) {
        const act = btn.dataset.stdAction;
        if (act === 'mode-des') { wb.stdMode = 'desensitized'; await renderStandardDesensBody(); }
        else if (act === 'mode-orig') { wb.stdMode = 'original'; await renderStandardDesensBody(); }
        else if (act === 'add-terms') {
          openCustomTermsDialog(wb.stdData.custom_terms || [], terms => applyStandardRedaction({ custom_terms: terms }));
        } else if (act === 'replace') {
          els.standardDesensReplaceInput.value = '';
          els.standardDesensReplaceInput.accept = wb.stdData.extension || '';
          els.standardDesensReplaceInput.click();
        }
        return;
      }
      const quick = e.target.closest('[data-std-quick-term]');
      if (quick && wb.stdData) {
        const merged = [...new Set([...(wb.stdData.custom_terms || []), quick.dataset.stdQuickTerm])];
        await applyStandardRedaction({ custom_terms: merged });
        return;
      }
      const pNav = e.target.closest('[data-std-page]');
      if (pNav && wb.stdData) {
        const totalPages = Math.max(1, Number(wb.stdData.page_count) || 1);
        wb.stdPage = pNav.dataset.stdPage === 'prev' ? Math.max(1, wb.stdPage - 1) : Math.min(totalPages, wb.stdPage + 1);
        syncStdPagerInPlace(totalPages);
        const scrollBox = els.standardDesensBody?.querySelector('[data-std-pdf-scroll]');
        if (!scrollToPdfPage(scrollBox, wb.stdPage, { smooth: true })) {
          await renderStandardDesensBody();
        }
        return;
      }
      const sBtn = e.target.closest('[data-std-sheet]');
      if (sBtn) {
        wb.stdSheetIndex = Number(sBtn.dataset.stdSheet) || 0;
        await renderStandardDesensBody();
      }
    });

    els.standardDesensBody?.addEventListener('change', async e => {
      if (e.target.matches?.('[data-std-page-input]') && wb.stdData) {
        const totalPages = Math.max(1, Number(wb.stdData.page_count) || 1);
        wb.stdPage = Math.max(1, Math.min(totalPages, Number(e.target.value) || 1));
        e.target.value = String(wb.stdPage);
        syncStdPagerInPlace(totalPages);
        const scrollBox = els.standardDesensBody?.querySelector('[data-std-pdf-scroll]');
        if (!scrollToPdfPage(scrollBox, wb.stdPage, { smooth: true })) {
          await renderStandardDesensBody();
        }
      }
    });

    els.standardDesensReplaceInput?.addEventListener('change', async () => {
      const file = els.standardDesensReplaceInput.files?.[0];
      if (!file || !wb.stdId) return;
      const replaceBtn = els.standardDesensBody?.querySelector('[data-std-action="replace"]');
      if (replaceBtn) {
        replaceBtn.disabled = true;
        replaceBtn.classList?.add('is-loading');
      }
      const form = new FormData();
      form.append('file', file);
      showToast('正在上传替换标准预脱敏件…', 'info');
      try {
        wb.stdData = await api(`/standards/${encodeURIComponent(wb.stdId)}/desensitization/replace`, { method: 'POST', body: form });
        await renderStandardDesensBody();
        void loadStandards();
        showToast('已更新标准预脱敏件', 'success');
      } catch (error) {
        showToast(error.message, 'error');
      } finally {
        if (replaceBtn) {
          replaceBtn.classList?.remove('is-loading');
          replaceBtn.disabled = false;
        }
      }
    });

    els.confirmStandardDesensBtn?.addEventListener('click', async () => {
      if (!wb.stdId || !wb.stdData) return;
      els.confirmStandardDesensBtn.disabled = true;
      els.confirmStandardDesensBtn.classList?.add('is-loading');
      try {
        wb.stdData = await api(`/standards/${encodeURIComponent(wb.stdId)}/desensitization/confirm`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            desensitized_sha256: wb.stdData.desensitized_sha256,
            acknowledged_residual_risks: true,
          }),
        });
        showToast('已确认该标准库级脱敏合规，后续审核将零等待复用', 'success');
        void loadStandards();
        await reloadStandardDesens(false);
      } catch (error) {
        showToast(error.message, 'error');
      } finally {
        els.confirmStandardDesensBtn.classList?.remove('is-loading');
        els.confirmStandardDesensBtn.disabled = false;
      }
    });

    // Receipt Modal events
    const closeReceiptModal = () => {
      if (els.receiptModal) els.receiptModal.hidden = true;
      wb.receiptSelectedId = '';
    };
    els.closeReceipt?.addEventListener('click', closeReceiptModal);
    els.closeReceiptIcon?.addEventListener('click', closeReceiptModal);
    els.receiptModal?.addEventListener('click', e => { if (e.target === els.receiptModal) closeReceiptModal(); });
    els.receiptDownloadZip?.addEventListener('click', () => {
      if (!wb.receiptDocId) return;
      window.open(`${apiBase()}/documents/${encodeURIComponent(wb.receiptDocId)}/desensitization/download-zip`, '_blank', 'noopener');
    });
    els.receiptModalBody?.addEventListener('click', e => {
      const prevBtn = e.target.closest('[data-receipt-preview]');
      if (prevBtn) {
        const targetId = prevBtn.dataset.receiptPreview;
        if (wb.receiptSelectedId === targetId) {
          wb.receiptSelectedId = '';
        } else {
          wb.receiptSelectedId = targetId;
          wb.receiptPage = 1;
          wb.receiptSheetIndex = 0;
        }
        renderReceiptModalBody();
        return;
      }
      if (e.target.closest('[data-receipt-close-preview]')) {
        wb.receiptSelectedId = '';
        renderReceiptModalBody();
        return;
      }
      const pBtn = e.target.closest('[data-receipt-page]');
      if (pBtn) {
        const totalPages = Math.max(1, Number(wb.receiptPageCount) || 1);
        wb.receiptPage = pBtn.dataset.receiptPage === 'prev'
          ? Math.max(1, wb.receiptPage - 1)
          : Math.min(totalPages, wb.receiptPage + 1);
        const box = els.receiptModalBody?.querySelector('#receiptInlinePreview');
        syncReceiptPagerInPlace(box, totalPages);
        const scrollStage = box?.querySelector('[data-receipt-pdf-scroll]');
        if (!scrollToPdfPage(scrollStage, wb.receiptPage, { smooth: true })) {
          void loadReceiptItemPreview();
        }
        return;
      }
      const sBtn = e.target.closest('[data-receipt-sheet]');
      if (sBtn) {
        wb.receiptSheetIndex = Number(sBtn.dataset.receiptSheet) || 0;
        void loadReceiptItemPreview();
      }
    });

    els.receiptModalBody?.addEventListener('change', e => {
      if (e.target.matches?.('[data-receipt-page-input]')) {
        const totalPages = Math.max(1, Number(wb.receiptPageCount) || 1);
        wb.receiptPage = Math.max(1, Math.min(totalPages, Number(e.target.value) || 1));
        e.target.value = String(wb.receiptPage);
        const box = els.receiptModalBody?.querySelector('#receiptInlinePreview');
        syncReceiptPagerInPlace(box, totalPages);
        const scrollStage = box?.querySelector('[data-receipt-pdf-scroll]');
        if (!scrollToPdfPage(scrollStage, wb.receiptPage, { smooth: true })) {
          void loadReceiptItemPreview();
        }
      }
    });
  }

  return {
    bindDesensitizationEvents,
    openConfirmWorkbench,
    openStandardDesensModal,
    openReceiptModal,
    openSpecModal,
    triggerStandardsBackfill,
    clearPoll,
  };
}
