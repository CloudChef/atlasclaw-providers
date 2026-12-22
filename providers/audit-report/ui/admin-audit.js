/*
 *  Copyright 2026 Qianyun, Inc., All rights reserved.
 *  管理员系统审计中心（文档脱敏与审核台账 + 全量操作审计日志 + 脱敏内容在线调阅）.
 */

export function formatTimeWithSeconds(value) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const pad = n => String(n).padStart(2, '0');
  return `${date.getFullYear()}年${pad(date.getMonth() + 1)}月${pad(date.getDate())}日 ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

export function desensStatusBadge(doc) {
  const st = String(doc?.desensitization_status || 'none');
  if (st === 'confirmed') return { cls: 'desens-pill-confirmed', text: '已脱敏' };
  if (st === 'awaiting_confirmation') return { cls: 'desens-pill-warn', text: '待确认脱敏' };
  if (st === 'preparing') return { cls: 'desens-pill-preparing', text: '脱敏处理中' };
  return { cls: 'desens-pill-none', text: '未脱敏' };
}

export function auditStatusBadge(doc) {
  const st = String(doc?.audit_status || 'pending');
  if (st === 'completed') {
    const isPass = doc?.verdict === '通过' && !Number(doc?.findings_total || 0);
    return {
      cls: isPass ? 'status-completed' : 'admin-verdict-issues',
      text: isPass ? '审核通过' : `发现问题 (${Number(doc?.findings_total || 0)})`,
    };
  }
  if (st === 'running') return { cls: 'status-running', text: '审核中' };
  if (st === 'failed') return { cls: 'status-failed', text: '审核失败' };
  return { cls: 'status-pending', text: '未审核' };
}

export function categoryBadgeClass(category) {
  return {
    document: 'admin-cat-submission',
    submission: 'admin-cat-submission',
    desensitization: 'admin-cat-desensitization',
    audit: 'admin-cat-audit',
    library: 'admin-cat-library',
    update: 'admin-cat-update',
    deletion: 'admin-cat-deletion',
    authorization: 'admin-cat-authorization',
  }[String(category || '')] || 'admin-cat-default';
}

export function formatModelCallsSummary(doc) {
  const total = Number(doc?.model_calls_total || 0);
  const text = Number(doc?.model_calls_text || 0);
  const visual = Number(doc?.model_calls_visual || 0);
  const st = String(doc?.audit_status || 'pending');
  if (total <= 0 && st !== 'completed' && st !== 'running' && st !== 'failed') {
    return null;
  }
  if (total <= 0 && st !== 'completed') {
    return null;
  }
  return {
    total,
    text,
    visual,
    headline: `共 ${total} 次`,
    subline: `文本 ${text} · 图像 ${visual}`,
  };
}

export function createAdminAuditController(deps) {
  const {
    api, apiBase, serverUrl, escapeHtml, formatTime, formatDurationHuman, showToast, fileBadge, els,
    attachPdfScrollViewer, scrollToPdfPage, isEagerPdfPage, renderDocxSheetHtml,
  } = deps;
  const resolveUrl = value => {
    if (!value) return '';
    if (typeof serverUrl === 'function') return serverUrl(String(value)) || String(value);
    return String(value);
  };
  const checkEagerPage = typeof isEagerPdfPage === 'function'
    ? isEagerPdfPage
    : ((p, active = 1) => Math.abs(Number(p) - Number(active)) <= 1);

  const adm = {
    subview: 'documents', // 'documents' | 'events'
    q: '',
    actor: '',
    desensStatus: '',
    auditStatus: '',
    lifecycle: '',
    category: '',
    dateFrom: '',
    dateTo: '',
    datePreset: 'all',
    docPage: 1,
    docPageSize: 20,
    docTotal: 0,
    docItems: [],
    eventPage: 1,
    eventPageSize: 30,
    eventTotal: 0,
    eventItems: [],
    overview: null,
    overviewPromise: null,
    loading: false,
    loadError: '',
    reqVersion: 0,
    searchTimer: null,
    // Detail modal state
    detailDocId: '',
    detailData: null,
    previewItemId: '',
    previewPage: 1,
    previewPageCount: 1,
    previewSheetIndex: 0,
    previewCache: Object.create(null),
  };

  function localDateString(date) {
    const pad = n => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }

  function applyDatePreset(preset) {
    adm.datePreset = preset;
    const now = new Date();
    if (preset === 'today') {
      const s = localDateString(now);
      adm.dateFrom = s;
      adm.dateTo = s;
    } else if (preset === '7d') {
      const start = new Date(now.getTime() - 6 * 86400000);
      adm.dateFrom = localDateString(start);
      adm.dateTo = localDateString(now);
    } else if (preset === '30d') {
      const start = new Date(now.getTime() - 29 * 86400000);
      adm.dateFrom = localDateString(start);
      adm.dateTo = localDateString(now);
    } else {
      adm.dateFrom = '';
      adm.dateTo = '';
    }
    if (els.adminDateFrom) els.adminDateFrom.value = adm.dateFrom;
    if (els.adminDateTo) els.adminDateTo.value = adm.dateTo;
    syncDatePresetButtons();
  }

  function syncDatePresetButtons() {
    if (!els.adminAuditView) return;
    els.adminAuditView.querySelectorAll('[data-admin-date-preset]').forEach(btn => {
      btn.classList.toggle('is-active', btn.dataset.adminDatePreset === adm.datePreset);
    });
  }

  function syncSubviewControls() {
    const isDocs = adm.subview === 'documents';
    if (els.adminAuditView) {
      els.adminAuditView.querySelectorAll('[data-admin-subview]').forEach(btn => {
        const active = btn.dataset.adminSubview === adm.subview;
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-selected', active ? 'true' : 'false');
      });
    }
    if (els.adminAuditSearch) {
      els.adminAuditSearch.placeholder = isDocs
        ? '搜索文档名称、报告编号、提交人、脱敏确认人、结论…'
        : '搜索文档/标准名称、操作人、授权角色、操作摘要…';
    }
    if (els.adminDesensFilter) els.adminDesensFilter.hidden = !isDocs;
    if (els.adminAuditStatusFilter) els.adminAuditStatusFilter.hidden = !isDocs;
    if (els.adminLifecycleFilter) els.adminLifecycleFilter.hidden = !isDocs;
    if (els.adminCategoryFilter) els.adminCategoryFilter.hidden = isDocs;
    if (els.adminDocTableWrap) els.adminDocTableWrap.hidden = !isDocs;
    if (els.adminEventTableWrap) els.adminEventTableWrap.hidden = isDocs;
  }

  function buildExportUrl() {
    const params = new URLSearchParams({
      kind: adm.subview === 'documents' ? 'documents' : 'events',
    });
    if (adm.q.trim()) params.set('q', adm.q.trim());
    if (adm.actor) params.set('actor', adm.actor);
    if (adm.dateFrom) params.set('date_from', adm.dateFrom);
    if (adm.dateTo) params.set('date_to', adm.dateTo);
    if (adm.subview === 'documents') {
      if (adm.desensStatus) params.set('desens_status', adm.desensStatus);
      if (adm.auditStatus) params.set('audit_status', adm.auditStatus);
      if (adm.lifecycle) params.set('lifecycle', adm.lifecycle);
    } else if (adm.category) {
      params.set('category', adm.category);
    }
    return `${apiBase()}/admin/audit/export?${params.toString()}`;
  }

  function renderKpis() {
    if (!els.adminAuditKpis) return;
    const s = adm.overview?.summary || {};
    els.adminAuditKpis.innerHTML = `
      <div class="admin-kpi-card">
        <span class="admin-kpi-label">提交文档总数</span>
        <strong class="admin-kpi-value">${Number(s.total_documents || 0)}</strong>
        <span class="admin-kpi-sub">正常在库 ${Number(s.active_documents || 0)} · 已删除归档 ${Number(s.deleted_documents || 0)}</span>
      </div>
      <div class="admin-kpi-card">
        <span class="admin-kpi-label">脱敏合规统计</span>
        <strong class="admin-kpi-value is-green">${Number(s.desensitized_confirmed || 0)} <small>份已脱敏</small></strong>
        <span class="admin-kpi-sub">待确认 ${Number(s.desensitized_pending || 0)} · 未脱敏 ${Number(s.undesensitized || 0)}</span>
      </div>
      <div class="admin-kpi-card">
        <span class="admin-kpi-label">AI 审核结果统计</span>
        <strong class="admin-kpi-value is-blue">${Number(s.audited_completed || 0)} <small>份已完成</small></strong>
        <span class="admin-kpi-sub">通过 ${Number(s.audited_pass || 0)} · 发现问题 ${Number(s.audited_issues || 0)} · 失败 ${Number(s.audited_failed || 0)}</span>
      </div>
      <div class="admin-kpi-card">
        <span class="admin-kpi-label">AI 模型调用统计</span>
        <strong class="admin-kpi-value">${Number(s.model_calls_total || 0)} <small>次调用</small></strong>
        <span class="admin-kpi-sub">文本 ${Number(s.model_calls_text || 0)} 次 · 图像 ${Number(s.model_calls_visual || 0)} 次</span>
      </div>
      <div class="admin-kpi-card">
        <span class="admin-kpi-label">全量操作审计流水</span>
        <strong class="admin-kpi-value">${Number(s.total_events || 0)} <small>条记录</small></strong>
        <span class="admin-kpi-sub">今日操作 ${Number(s.today_events || 0)} · 删除/授权变更 ${Number(s.sensitive_ops_count || 0)}</span>
      </div>
    `;
    if (els.adminAuditActorFilter) {
      const actors = adm.overview?.actors || [];
      const current = adm.actor;
      els.adminAuditActorFilter.innerHTML = `<option value="">全部操作人 / 提交人</option>${actors.map(name => `<option value="${escapeHtml(name)}"${name === current ? ' selected' : ''}>${escapeHtml(name)}</option>`).join('')}`;
    }
  }

  function renderDocumentsTable() {
    if (!els.adminDocRows || !els.adminDocEmpty) return;
    const items = adm.docItems || [];
    els.adminDocEmpty.hidden = items.length > 0;
    const table = els.adminDocTableWrap?.querySelector('table');
    if (table) table.hidden = items.length === 0;
    els.adminDocRows.innerHTML = items.map(doc => {
      const docId = String(doc.document_id || '');
      const dBadge = desensStatusBadge(doc);
      const aBadge = auditStatusBadge(doc);
      const badgeHtml = typeof fileBadge === 'function' ? fileBadge(doc.file_name) : '';
      const deletedTag = doc.deleted
        ? `<span class="admin-lifecycle-pill is-deleted" title="删除人：${escapeHtml(doc.deleted_by || '—')} · 删除时间：${escapeHtml(formatTime(doc.deleted_at) || '—')}">已删除归档</span>`
        : '';
      const subMeta = [
        doc.pages ? `${doc.pages} 页` : '',
        doc.report_no ? `编号 ${doc.report_no}` : '',
        doc.deleted ? `${doc.deleted_by || '用户'} 删除于 ${formatTime(doc.deleted_at)}` : '',
      ].filter(Boolean).join(' · ');

      const desensDetail = [];
      if (doc.confirmed_by) desensDetail.push(`确认人：${escapeHtml(doc.confirmed_by)}`);
      if (doc.confirmed_at) desensDetail.push(escapeHtml(formatTime(doc.confirmed_at)));
      if (doc.desensitized || doc.redaction_count > 0) {
        desensDetail.push(`脱敏 ${Number(doc.redaction_count || 0)} 处 · ${Number(doc.included_item_count || 1)} 份送审`);
      }

      const contentActions = [];
      if (doc.has_desensitized_bundle || doc.has_desensitized_pdf) {
        contentActions.push(`<button type="button" class="desens-files-link admin-strong-link" data-admin-open-preview="${escapeHtml(docId)}">查看脱敏内容</button>`);
        const subLinks = [];
        if (doc.urls?.desensitized_pdf) {
          subLinks.push(`<a class="progress-doc-link" href="${escapeHtml(resolveUrl(doc.urls.desensitized_pdf))}" target="_blank" rel="noopener">脱敏PDF ↗</a>`);
        }
        if (doc.urls?.desensitized_zip) {
          subLinks.push(`<a class="progress-doc-link" href="${escapeHtml(resolveUrl(doc.urls.desensitized_zip))}" target="_blank" rel="noopener">脱敏包ZIP</a>`);
        }
        if (subLinks.length) contentActions.push(`<span class="admin-sub-links">${subLinks.join(' · ')}</span>`);
      } else {
        contentActions.push('<span class="muted">未生成脱敏件</span>');
      }

      const auditTimeStr = formatTime(doc.audit_completed_at || doc.audit_started_at);
      const durStr = doc.audit_duration_seconds != null ? formatDurationHuman(doc.audit_duration_seconds) : '';
      const auditTimeHtml = auditTimeStr
        ? `<div>${escapeHtml(auditTimeStr)}</div>${durStr ? `<small class="muted">耗时 ${escapeHtml(durStr)}</small>` : ''}`
        : '<span class="muted">—</span>';

      const mcInfo = formatModelCallsSummary(doc);
      const modelCallsHtml = mcInfo
        ? `<div><strong>${escapeHtml(mcInfo.headline)}</strong></div><div class="admin-cell-sub">${escapeHtml(mcInfo.subline)}</div>`
        : '<span class="muted">—</span>';

      const gs = doc.grade_summary || {};
      const gradeLine = doc.audit_status === 'completed' && Number(doc.findings_total || 0) > 0
        ? `<small class="muted">A级 ${Number(gs.A || 0)} · B级 ${Number(gs.B || 0)} · C级 ${Number(gs.C || 0)}</small>`
        : (doc.audit_status === 'failed' && doc.error_message ? `<small class="admin-err-hint" title="${escapeHtml(doc.error_message)}">${escapeHtml(doc.error_message.slice(0, 36))}</small>` : '');
      const reportLinks = [];
      if (doc.urls?.report_html) {
        reportLinks.push(`<a class="progress-doc-link" href="${escapeHtml(resolveUrl(doc.urls.report_html))}" target="_blank" rel="noopener">审核问题报告 ↗</a>`);
      }
      if (doc.urls?.report_docx) {
        reportLinks.push(`<a class="progress-doc-link" href="${escapeHtml(resolveUrl(doc.urls.report_docx))}" target="_blank" rel="noopener">Word 报告</a>`);
      }

      return `
        <tr class="${doc.deleted ? 'is-deleted-row' : ''}">
          <td class="admin-doc-name-cell">
            <div class="admin-doc-title-row">
              ${badgeHtml}
              <button type="button" class="desens-files-link admin-doc-title-btn" data-admin-open-detail="${escapeHtml(docId)}" title="${escapeHtml(doc.file_name)}">${escapeHtml(doc.file_name)}</button>
              ${deletedTag}
            </div>
            ${subMeta ? `<div class="admin-cell-sub">${escapeHtml(subMeta)}</div>` : ''}
          </td>
          <td class="pr-nowrap">
            <div><strong>${escapeHtml(doc.owner_name || '—')}</strong></div>
            <div class="admin-cell-sub">${escapeHtml(formatTime(doc.submitted_at) || '—')}</div>
          </td>
          <td>
            <span class="desens-pill ${dBadge.cls}">${escapeHtml(dBadge.text)}</span>
            ${desensDetail.length ? `<div class="admin-cell-sub">${desensDetail.join('<br>')}</div>` : ''}
          </td>
          <td class="pr-nowrap">
            <div class="admin-stack-links">${contentActions.join('')}</div>
          </td>
          <td class="pr-nowrap">${auditTimeHtml}</td>
          <td class="pr-nowrap">${modelCallsHtml}</td>
          <td>
            <div><span class="status ${aBadge.cls}">${escapeHtml(aBadge.text)}</span></div>
            ${gradeLine ? `<div>${gradeLine}</div>` : ''}
            ${reportLinks.length ? `<div class="admin-sub-links">${reportLinks.join(' · ')}</div>` : ''}
          </td>
          <td class="pr-nowrap">
            <button type="button" class="action" data-admin-open-detail="${escapeHtml(docId)}">详情与记录</button>
          </td>
        </tr>
      `;
    }).join('');
    renderPager();
  }

  function formatEventExtraTags(ev) {
    const d = ev?.details || {};
    const tags = [];
    if (Array.isArray(d.role_names) && d.role_names.length) {
      tags.push(`授权角色：${d.role_names.join('、')}`);
    } else if (ev.action === 'standard.access_update' && Array.isArray(d.role_ids) && d.role_ids.length === 0) {
      tags.push('已清空全部角色授权');
    }
    if (Array.isArray(d.tag_names) && d.tag_names.length) {
      tags.push(`标签：${d.tag_names.join('、')}`);
    }
    if (d.verdict) {
      tags.push(`结论：${d.verdict}`);
    }
    if (d.model_calls_total != null && Number(d.model_calls_total) > 0) {
      tags.push(`模型调用：${Number(d.model_calls_total)} 次（文本 ${Number(d.model_calls_text || 0)} / 图像 ${Number(d.model_calls_visual || 0)}）`);
    }
    return tags;
  }

  function renderEventsTable() {
    if (!els.adminEventRows || !els.adminEventEmpty) return;
    const items = adm.eventItems || [];
    els.adminEventEmpty.hidden = items.length > 0;
    const table = els.adminEventTableWrap?.querySelector('table');
    if (table) table.hidden = items.length === 0;
    els.adminEventRows.innerHTML = items.map(ev => {
      const catCls = categoryBadgeClass(ev.category);
      const docId = String(ev.document_id || (ev.target_type === 'document' ? ev.target_id : '') || '');
      const targetHtml = docId
        ? `<button type="button" class="desens-files-link" data-admin-open-detail="${escapeHtml(docId)}">${escapeHtml(ev.target_name || docId)}</button>`
        : `<span>${escapeHtml(ev.target_name || '—')}</span>`;
      const statusBadge = ev.status === 'failed'
        ? ' <span class="admin-op-failed">失败</span>'
        : '';
      const extraTags = formatEventExtraTags(ev);
      return `
        <tr>
          <td class="pr-nowrap admin-mono-time">${escapeHtml(formatTimeWithSeconds(ev.timestamp))}</td>
          <td class="pr-nowrap">
            <div><strong>${escapeHtml(ev.actor_name || '系统')}</strong></div>
            ${ev.client_ip ? `<div class="admin-cell-sub">${escapeHtml(ev.client_ip)}</div>` : ''}
          </td>
          <td class="pr-nowrap"><span class="admin-cat-badge ${catCls}">${escapeHtml(ev.category_label || ev.category)}</span></td>
          <td class="pr-nowrap"><strong>${escapeHtml(ev.action_label || ev.action)}</strong>${statusBadge}</td>
          <td class="admin-target-cell">${targetHtml}</td>
          <td class="admin-summary-cell">
            <div>${escapeHtml(ev.summary || '')}</div>
            ${extraTags.length ? `<div class="admin-event-tags">${extraTags.map(tag => `<span class="tag-chip">${escapeHtml(tag)}</span>`).join('')}</div>` : ''}
          </td>
        </tr>
      `;
    }).join('');
    renderPager();
  }

  function renderPager() {
    const isDocs = adm.subview === 'documents';
    const total = isDocs ? adm.docTotal : adm.eventTotal;
    const page = isDocs ? adm.docPage : adm.eventPage;
    const pageSize = isDocs ? adm.docPageSize : adm.eventPageSize;
    const pages = Math.max(1, Math.ceil(total / pageSize));
    if (els.adminAuditCount) {
      els.adminAuditCount.textContent = isDocs ? `共 ${total} 份审计文档记录` : `共 ${total} 条操作审计日志`;
    }
    if (els.adminAuditPageLabel) {
      els.adminAuditPageLabel.textContent = `第 ${page} / ${pages} 页`;
    }
    if (els.adminAuditPrev) els.adminAuditPrev.disabled = page <= 1;
    if (els.adminAuditNext) els.adminAuditNext.disabled = page >= pages;
    if (els.adminAuditPageSize) els.adminAuditPageSize.value = String(pageSize);
  }

  function renderLoadingState() {
    if (!adm.overview && els.adminAuditKpis) {
      els.adminAuditKpis.innerHTML = ['提交文档总数', '脱敏合规统计', 'AI 审核结果统计', 'AI 模型调用统计', '全量操作审计流水']
        .map(label => `
          <div class="admin-kpi-card">
            <span class="admin-kpi-label">${escapeHtml(label)}</span>
            <strong class="admin-kpi-value"><span class="loading-inline">加载中…</span></strong>
            <span class="admin-kpi-sub">正在同步系统审计台账</span>
          </div>
        `).join('');
    }
    if (els.adminAuditCount) {
      els.adminAuditCount.textContent = '正在加载系统审计数据…';
    }
    const isDocs = adm.subview === 'documents';
    if (isDocs && !adm.docItems.length && els.adminDocRows) {
      if (els.adminDocEmpty) els.adminDocEmpty.hidden = true;
      const table = els.adminDocTableWrap?.querySelector('table');
      if (table) table.hidden = false;
      els.adminDocRows.innerHTML = '<tr><td colspan="8" style="text-align:center;padding:28px;"><span class="loading-inline">正在加载文档脱敏与审核台账…</span></td></tr>';
    } else if (!isDocs && !adm.eventItems.length && els.adminEventRows) {
      if (els.adminEventEmpty) els.adminEventEmpty.hidden = true;
      const table = els.adminEventTableWrap?.querySelector('table');
      if (table) table.hidden = false;
      els.adminEventRows.innerHTML = '<tr><td colspan="6" style="text-align:center;padding:28px;"><span class="loading-inline">正在加载全量操作审计日志…</span></td></tr>';
    }
  }

  function renderErrorState(message) {
    const isDocs = adm.subview === 'documents';
    const rowsEl = isDocs ? els.adminDocRows : els.adminEventRows;
    const emptyEl = isDocs ? els.adminDocEmpty : els.adminEventEmpty;
    const wrapEl = isDocs ? els.adminDocTableWrap : els.adminEventTableWrap;
    const colspan = isDocs ? 8 : 6;
    if (emptyEl) emptyEl.hidden = true;
    const table = wrapEl?.querySelector('table');
    if (table) table.hidden = false;
    if (rowsEl) {
      rowsEl.innerHTML = `<tr><td colspan="${colspan}" style="text-align:center;padding:28px;color:#b91c1c;">加载系统审计记录失败：${escapeHtml(message || '网络或服务异常')}（请点击右上角「刷新」重试）</td></tr>`;
    }
    if (els.adminAuditCount) {
      els.adminAuditCount.textContent = '加载系统审计记录失败';
    }
  }

  function ensureOverview(force = false) {
    if (!force && adm.overview) {
      renderKpis();
      return Promise.resolve(adm.overview);
    }
    if (!force && adm.overviewPromise) {
      return adm.overviewPromise;
    }
    const p = api('/admin/audit/overview')
      .then(res => {
        adm.overview = res;
        renderKpis();
        return res;
      })
      .finally(() => {
        if (adm.overviewPromise === p) adm.overviewPromise = null;
      });
    adm.overviewPromise = p;
    return p;
  }

  async function loadAdminAudit({ refreshOverview = true } = {}) {
    const ver = ++adm.reqVersion;
    adm.loading = true;
    adm.loadError = '';
    syncSubviewControls();
    syncDatePresetButtons();
    renderLoadingState();
    try {
      const overviewTask = ensureOverview(Boolean(refreshOverview)).catch(err => {
        // Keep overview failure non-fatal to the main table if table succeeds, unless both fail
        if (!adm.overview && ver === adm.reqVersion) {
          showToast(`加载审计统计概览失败：${err.message}`, 'error');
        }
        return null;
      });
      let listTask;
      if (adm.subview === 'documents') {
        const params = new URLSearchParams({
          page: String(adm.docPage),
          page_size: String(adm.docPageSize),
        });
        if (adm.q.trim()) params.set('q', adm.q.trim());
        if (adm.actor) params.set('owner', adm.actor);
        if (adm.desensStatus) params.set('desens_status', adm.desensStatus);
        if (adm.auditStatus) params.set('audit_status', adm.auditStatus);
        if (adm.lifecycle) params.set('lifecycle', adm.lifecycle);
        if (adm.dateFrom) params.set('date_from', adm.dateFrom);
        if (adm.dateTo) params.set('date_to', adm.dateTo);
        listTask = api(`/admin/audit/documents?${params.toString()}`).then(res => {
          if (ver !== adm.reqVersion) return;
          adm.docItems = res.items || [];
          adm.docTotal = Number(res.total || 0);
          adm.docPage = Number(res.page || 1);
        });
      } else {
        const params = new URLSearchParams({
          page: String(adm.eventPage),
          page_size: String(adm.eventPageSize),
        });
        if (adm.q.trim()) params.set('q', adm.q.trim());
        if (adm.actor) params.set('actor', adm.actor);
        if (adm.category) params.set('category', adm.category);
        if (adm.dateFrom) params.set('date_from', adm.dateFrom);
        if (adm.dateTo) params.set('date_to', adm.dateTo);
        listTask = api(`/admin/audit/events?${params.toString()}`).then(res => {
          if (ver !== adm.reqVersion) return;
          adm.eventItems = res.items || [];
          adm.eventTotal = Number(res.total || 0);
          adm.eventPage = Number(res.page || 1);
        });
      }
      await Promise.all([listTask, overviewTask]);
      if (ver !== adm.reqVersion) return;
      adm.loading = false;
      if (adm.overview) renderKpis();
      if (adm.subview === 'documents') renderDocumentsTable();
      else renderEventsTable();
    } catch (error) {
      if (ver === adm.reqVersion) {
        adm.loading = false;
        adm.loadError = error?.message || '未知错误';
        renderErrorState(adm.loadError);
        showToast(`加载系统审计记录失败：${adm.loadError}`, 'error');
      }
    }
  }

  // ---------------------------------------------------------------------------
  // Document Detail + Desensitized Content Viewer + Full Lifecycle Timeline
  // ---------------------------------------------------------------------------

  async function openDocumentDetail(documentId, autoPreview = false) {
    if (!els.adminAuditDetailModal || !els.adminAuditDetailBody) return;
    adm.detailDocId = String(documentId || '');
    adm.detailData = null;
    adm.previewItemId = '';
    adm.previewPage = 1;
    adm.previewPageCount = 1;
    adm.previewSheetIndex = 0;
    adm.previewCache = Object.create(null);

    if (els.adminAuditDetailTitle) els.adminAuditDetailTitle.textContent = '文档合规审计详情';
    if (els.adminAuditDetailSubtitle) els.adminAuditDetailSubtitle.textContent = '正在加载审计台账与脱敏材料…';
    els.adminAuditDetailBody.innerHTML = '<p class="muted" style="padding:20px;"><span class="loading-inline">正在读取文档脱敏记录与操作流水…</span></p>';
    els.adminAuditDetailModal.hidden = false;

    try {
      const data = await api(`/admin/audit/documents/${encodeURIComponent(adm.detailDocId)}`);
      if (adm.detailDocId !== String(documentId) || els.adminAuditDetailModal.hidden) return;
      adm.detailData = data;
      const doc = data.document || {};
      if (els.adminAuditDetailTitle) {
        els.adminAuditDetailTitle.textContent = `合规审计详情：${doc.file_name || adm.detailDocId}`;
      }
      if (els.adminAuditDetailSubtitle) {
        const subParts = [
          `提交人：${doc.owner_name || '—'}`,
          `提交时间：${formatTime(doc.submitted_at) || '—'}`,
          doc.deleted ? `已删除归档（${doc.deleted_by || '用户'} · ${formatTime(doc.deleted_at)}）` : '当前状态：正常在库',
        ];
        els.adminAuditDetailSubtitle.textContent = subParts.join(' · ');
      }
      if (autoPreview) {
        const firstAvail = (data.desensitized_items || []).find(it => it.available && !it.excluded);
        if (firstAvail) adm.previewItemId = String(firstAvail.item_id);
      }
      renderDocumentDetailBody();
    } catch (error) {
      els.adminAuditDetailBody.innerHTML = `<p class="error-line" style="padding:18px;">加载失败：${escapeHtml(error.message)}</p>`;
    }
  }

  function closeDocumentDetail() {
    adm.detailDocId = '';
    adm.detailData = null;
    adm.previewItemId = '';
    if (els.adminAuditDetailModal) els.adminAuditDetailModal.hidden = true;
  }

  function renderDocumentDetailBody() {
    const data = adm.detailData;
    if (!data || !els.adminAuditDetailBody) return;
    const doc = data.document || {};
    const items = data.desensitized_items || [];
    const events = data.events || [];
    const dBadge = desensStatusBadge(doc);
    const aBadge = auditStatusBadge(doc);
    const gs = doc.grade_summary || {};
    const catMap = { report: '主报告', attachment: '补充附件', image: '文档嵌图', standard: '共享标准' };

    const topActions = [
      doc.urls?.desensitized_pdf ? `<a class="btn btn-sm" href="${escapeHtml(resolveUrl(doc.urls.desensitized_pdf))}" target="_blank" rel="noopener">新窗口打开脱敏 PDF ↗</a>` : '',
      doc.urls?.desensitized_zip ? `<a class="btn btn-sm" href="${escapeHtml(resolveUrl(doc.urls.desensitized_zip))}" target="_blank" rel="noopener">⬇ 打包下载脱敏包</a>` : '',
      doc.urls?.report_html ? `<a class="btn btn-sm btn-primary" href="${escapeHtml(resolveUrl(doc.urls.report_html))}" target="_blank" rel="noopener">查看审核问题报告 ↗</a>` : '',
      doc.urls?.report_docx ? `<a class="btn btn-sm" href="${escapeHtml(resolveUrl(doc.urls.report_docx))}" target="_blank" rel="noopener">⬇ 下载 Word 报告</a>` : '',
    ].filter(Boolean).join('');

    const materialsList = (doc.materials_used || []).length
      ? (doc.materials_used || []).map(name => `<span class="tag-chip">${escapeHtml(name)}</span>`).join('')
      : '<span class="muted">未记录配套标准资料</span>';

    const itemsSection = items.length ? `
      <div id="adminInlinePreview" class="receipt-inline-preview" ${adm.previewItemId ? '' : 'hidden'}></div>
      <table class="result-table receipt-items-table" style="margin-top:10px;">
        <thead>
          <tr>
            <th class="pr-nowrap">材料类别</th>
            <th>脱敏材料名称（点击在线调阅脱敏内容）</th>
            <th class="pr-nowrap">脱敏处理摘要</th>
            <th class="pr-nowrap">调阅 / 下载</th>
          </tr>
        </thead>
        <tbody>
          ${items.map(it => {
            const iid = String(it.item_id || '');
            const isSelected = Boolean(iid && adm.previewItemId === iid);
            const canPreview = Boolean(it.available && !it.excluded && iid);
            const redInfo = it.excluded
              ? '已排除（未送审）'
              : `${it.redaction_count > 0 ? `脱敏 ${it.redaction_count} 处` : '已脱敏'}${it.reused_pre_desensitized ? ' · 标准库预脱敏复用' : ''}`;
            const nameHtml = canPreview
              ? `<button type="button" class="desens-files-link receipt-name-btn" data-admin-item-preview="${escapeHtml(iid)}">${escapeHtml(it.file_name)}</button>`
              : `<span class="muted">${escapeHtml(it.file_name)}</span>`;
            const rowActions = !canPreview
              ? `<span class="muted">${it.excluded ? '未送审' : '无归档副本'}</span>`
              : [
                `<button type="button" class="action receipt-preview-btn${isSelected ? ' is-active' : ''}" data-admin-item-preview="${escapeHtml(iid)}">${isSelected ? '收起内容' : '查看脱敏内容'}</button>`,
                it.download_url ? `<a class="progress-doc-link" href="${escapeHtml(resolveUrl(it.download_url))}" target="_blank" rel="noopener">下载脱敏件</a>` : '',
              ].filter(Boolean).join(' · ');
            return `
              <tr class="${isSelected ? 'is-selected-row' : ''}">
                <td class="pr-nowrap"><span class="progress-track-badge track-semantic">${escapeHtml(catMap[it.category] || it.category || '材料')}</span></td>
                <td>${nameHtml}</td>
                <td class="pr-nowrap">${escapeHtml(redInfo)}</td>
                <td class="pr-nowrap">${rowActions}</td>
              </tr>
            `;
          }).join('')}
        </tbody>
      </table>
    ` : '<p class="muted" style="margin:8px 0;">该文档尚未生成可调阅的脱敏材料包。</p>';

    const timelineHtml = events.length ? `
      <ol class="admin-timeline">
        ${events.map(ev => {
          const catCls = categoryBadgeClass(ev.category);
          return `
            <li class="admin-timeline-item">
              <div class="admin-timeline-head">
                <span class="admin-cat-badge ${catCls}">${escapeHtml(ev.category_label || ev.category)}</span>
                <strong>${escapeHtml(ev.action_label || ev.action)}</strong>
                <span class="admin-timeline-actor">操作人：${escapeHtml(ev.actor_name || '系统')}${ev.client_ip ? ` (${escapeHtml(ev.client_ip)})` : ''}</span>
                <time class="admin-mono-time">${escapeHtml(formatTimeWithSeconds(ev.timestamp))}</time>
              </div>
              <div class="admin-timeline-summary">${escapeHtml(ev.summary || '')}</div>
            </li>
          `;
        }).join('')}
      </ol>
    ` : '<p class="muted">暂无关联的操作审计事件。</p>';

    els.adminAuditDetailBody.innerHTML = `
      <div class="admin-compliance-notice">
        <span>🔒 <strong>合规审计隔离保障</strong>：管理员在此仅调阅经脱敏处理的送审副本及审核报告，系统严格隔离原始未脱敏原件${doc.deleted ? '（该文档已被用户删除，原始未脱敏件已物理销毁，以下为保留的合规脱敏归档）' : ''}。</span>
        ${topActions ? `<div class="admin-detail-top-actions">${topActions}</div>` : ''}
      </div>

      <div class="admin-detail-meta-grid">
        <div class="admin-meta-box">
          <h4>提交与存续信息</h4>
          <div><span>提交用户：</span><strong>${escapeHtml(doc.owner_name || '—')}</strong></div>
          <div><span>提交时间：</span>${escapeHtml(formatTimeWithSeconds(doc.submitted_at))}</div>
          <div><span>文档页数：</span>${doc.pages ? `${Number(doc.pages)} 页` : '—'}${doc.report_no ? ` · 报告号 ${escapeHtml(doc.report_no)}` : ''}</div>
          <div><span>存续状态：</span>${doc.deleted ? `<span class="admin-lifecycle-pill is-deleted">已删除（${escapeHtml(doc.deleted_by || '用户')} · ${escapeHtml(formatTime(doc.deleted_at))}）</span>` : '<span class="admin-lifecycle-pill is-active">正常在库</span>'}</div>
        </div>
        <div class="admin-meta-box">
          <h4>脱敏与人工确认</h4>
          <div><span>脱敏状态：</span><span class="desens-pill ${dBadge.cls}">${escapeHtml(dBadge.text)}</span></div>
          <div><span>脱敏确认人：</span><strong>${escapeHtml(doc.confirmed_by || '—')}</strong></div>
          <div><span>确认时间：</span>${escapeHtml(formatTimeWithSeconds(doc.confirmed_at))}</div>
          <div><span>脱敏摘要：</span>脱敏 ${Number(doc.redaction_count || 0)} 处 · 送审 ${Number(doc.included_item_count || 0)} 份${doc.bundle_sha256 ? ` · <code>${escapeHtml(doc.bundle_sha256.slice(0, 12))}</code>` : ''}</div>
        </div>
        <div class="admin-meta-box">
          <h4>审核时间与结果</h4>
          <div><span>审核状态：</span><span class="status ${aBadge.cls}">${escapeHtml(aBadge.text)}</span></div>
          <div><span>开始时间：</span>${escapeHtml(formatTimeWithSeconds(doc.audit_started_at))}</div>
          <div><span>完成时间：</span>${escapeHtml(formatTimeWithSeconds(doc.audit_completed_at))}${doc.audit_duration_seconds != null ? `（耗时 ${escapeHtml(formatDurationHuman(doc.audit_duration_seconds))}）` : ''}</div>
          <div><span>模型调用：</span>${formatModelCallsSummary(doc) ? `<strong>共 ${Number(doc.model_calls_total || 0)} 次</strong>（文本 ${Number(doc.model_calls_text || 0)} 次 · 图像 ${Number(doc.model_calls_visual || 0)} 次）` : '—'}</div>
          <div><span>问题分级：</span>${doc.audit_status === 'completed' ? `共 ${Number(doc.findings_total || 0)} 项（A级 ${Number(gs.A || 0)} · B级 ${Number(gs.B || 0)} · C级 ${Number(gs.C || 0)}）` : (doc.error_message ? escapeHtml(doc.error_message) : '—')}</div>
        </div>
      </div>

      <section class="admin-detail-section">
        <h3>本次审核关联的标准与参考资料</h3>
        <div class="tag-list">${materialsList}</div>
      </section>

      <section class="admin-detail-section">
        <h3>脱敏后的文档内容调阅（共 ${items.filter(i => !i.excluded).length} 份送审副本）</h3>
        ${itemsSection}
      </section>

      <section class="admin-detail-section">
        <h3>文档全生命周期操作记录（${events.length} 条）</h3>
        ${timelineHtml}
      </section>
    `;

    if (adm.previewItemId) {
      void loadAdminItemPreview();
    }
  }

  function syncAdminPagerInPlace(box, totalPages) {
    if (!box) return;
    const prevBtn = box.querySelector('[data-admin-preview-page="prev"]');
    const nextBtn = box.querySelector('[data-admin-preview-page="next"]');
    const input = box.querySelector('[data-admin-page-input]');
    if (prevBtn) prevBtn.disabled = adm.previewPage <= 1;
    if (nextBtn) nextBtn.disabled = adm.previewPage >= totalPages;
    if (input && globalThis.document?.activeElement !== input) input.value = String(adm.previewPage);
  }

  async function loadAdminItemPreview() {
    const data = adm.detailData;
    const docId = adm.detailDocId;
    const iid = adm.previewItemId;
    const box = els.adminAuditDetailBody?.querySelector('#adminInlinePreview');
    if (!data || !docId || !iid || !box) return;
    const item = (data.desensitized_items || []).find(it => String(it.item_id || '') === iid);
    if (!item || !item.available || item.excluded) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    const shaShort = encodeURIComponent((item.desensitized_sha256 || '').slice(0, 10));
    const resolvedPreviewBase = resolveUrl(item.preview_url);
    const buildAdminPageUrl = p => `${resolvedPreviewBase}?page=${p}&sha=${shaShort}`;
    const probeUrl = buildAdminPageUrl(1);
    box.innerHTML = `<div class="receipt-preview-head"><strong>📄 ${escapeHtml(item.file_name)}</strong><span class="muted loading-inline">正在加载脱敏后内容预览…</span></div>`;

    try {
      const cacheKey = `${docId}:${iid}:meta`;
      let cached = adm.previewCache[cacheKey];
      if (!cached) {
        const res = await fetch(probeUrl, { credentials: 'same-origin' });
        if (!res.ok) throw new Error(`预览加载失败 (HTTP ${res.status})`);
        const ctype = String(res.headers.get('content-type') || '').toLowerCase();
        if (ctype.includes('application/json')) {
          cached = { kind: 'json', data: await res.json() };
        } else {
          const totalPages = Math.max(1, Number(res.headers.get('x-page-count') || item.page_count || 1));
          cached = { kind: 'image', url: probeUrl, totalPages };
        }
        adm.previewCache[cacheKey] = cached;
      }
      if (adm.previewItemId !== iid) return;

      const headActions = [
        item.category === 'report' && data.document?.urls?.desensitized_pdf
          ? `<a class="progress-doc-link" href="${escapeHtml(resolveUrl(data.document.urls.desensitized_pdf))}" target="_blank" rel="noopener">新窗口打开完整脱敏 PDF ↗</a>`
          : '',
        item.download_url
          ? `<a class="progress-doc-link" href="${escapeHtml(resolveUrl(item.download_url))}" target="_blank" rel="noopener">⬇ 下载该脱敏件</a>`
          : '',
        '<button type="button" class="action" data-admin-close-inline-preview>收起预览</button>',
      ].filter(Boolean).join(' · ');

      let pagerHtml = '';
      let stageHtml = '';
      let isMultiPdf = false;
      if (cached.kind === 'image') {
        adm.previewPageCount = Math.max(1, Number(cached.totalPages) || 1);
        adm.previewPage = Math.max(1, Math.min(adm.previewPageCount, Number(adm.previewPage) || 1));
        isMultiPdf = adm.previewPageCount > 1;
        if (!isMultiPdf) {
          stageHtml = `
            <div class="desens-canvas-stage" style="max-width:780px;margin:0 auto;">
              <img src="${escapeHtml(buildAdminPageUrl(1))}" alt="${escapeHtml(item.file_name)}" />
            </div>
          `;
        } else {
          pagerHtml = `
            <div class="desens-preview-pager receipt-pdf-pager">
              <button type="button" class="btn btn-sm" data-admin-preview-page="prev" ${adm.previewPage <= 1 ? 'disabled' : ''}>◀ 上一页</button>
              <span>第 <input type="number" class="desens-page-input" data-admin-page-input min="1" max="${adm.previewPageCount}" value="${adm.previewPage}"> / ${adm.previewPageCount} 页</span>
              <button type="button" class="btn btn-sm" data-admin-preview-page="next" ${adm.previewPage >= adm.previewPageCount ? 'disabled' : ''}>下一页 ▶</button>
            </div>
          `;
          const rowsHtml = [];
          for (let p = 1; p <= adm.previewPageCount; p += 1) {
            const eager = checkEagerPage(p, adm.previewPage, 1);
            const pUrl = buildAdminPageUrl(p);
            const imgAttr = eager ? `src="${escapeHtml(pUrl)}"` : `data-lazy-src="${escapeHtml(pUrl)}"`;
            rowsHtml.push(`
              <div class="desens-pdf-page-row" data-pdf-page-row="${p}">
                <div class="desens-pdf-page-meta"><span>第 ${p} / ${adm.previewPageCount} 页</span></div>
                <div class="desens-canvas-stage is-unloaded" style="max-width:780px;margin:0 auto;">
                  <img class="desens-pdf-page-img${eager ? '' : ' is-lazy'}" ${imgAttr} alt="${escapeHtml(item.file_name)} 第 ${p} 页" draggable="false" />
                </div>
              </div>
            `);
          }
          stageHtml = `<div class="desens-pdf-scroll-stack">${rowsHtml.join('')}</div>`;
        }
      } else {
        const j = cached.data || {};
        if (j.preview_type === 'spreadsheet') {
          const sheets = j.sheets || [];
          const sIdx = Math.min(adm.previewSheetIndex, Math.max(0, sheets.length - 1));
          const sh = sheets[sIdx];
          stageHtml = `
            <div class="desens-sheet-tabs">${sheets.map((s, idx) => `<button type="button" class="desens-sheet-tab${idx === sIdx ? ' is-active' : ''}" data-admin-preview-sheet="${idx}">${escapeHtml(s.name)}</button>`).join('')}</div>
            <div class="desens-sheet-scroll"><table class="desens-sheet-table"><tbody>${(sh?.rows || []).map(row => `<tr>${row.map(c => `<td class="${String(c).includes('[已脱敏]') ? 'desens-cell-masked' : ''}">${escapeHtml(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
            ${sh?.truncated ? `<p class="muted" style="font-size:12px;margin:6px 0 0;">仅展示前 120 行（共 ${sh.total_rows} 行），点击「下载该脱敏件」可查看完整工作簿。</p>` : ''}
          `;
        } else if (j.preview_type === 'docx' && typeof renderDocxSheetHtml === 'function') {
          stageHtml = renderDocxSheetHtml(j, escapeHtml);
        } else {
          stageHtml = `<pre class="desens-text-pre">${escapeHtml(j.content || '')}</pre>`;
        }
      }

      box.innerHTML = `
        <div class="receipt-preview-head">
          <strong>📄 ${escapeHtml(item.file_name)}（脱敏后内容在线调阅）</strong>
          <div class="receipt-preview-actions">${headActions}</div>
        </div>
        ${pagerHtml}
        <div class="receipt-preview-stage admin-preview-stage${isMultiPdf ? ' is-pdf-scroll' : ''}" data-admin-pdf-scroll>${stageHtml}</div>
      `;
      if (isMultiPdf && typeof attachPdfScrollViewer === 'function') {
        const scrollStage = box.querySelector('[data-admin-pdf-scroll]');
        attachPdfScrollViewer(scrollStage, {
          totalPages: adm.previewPageCount,
          initialPage: adm.previewPage,
          onPageChange: nextPage => {
            adm.previewPage = nextPage;
            syncAdminPagerInPlace(box, adm.previewPageCount);
          },
        });
      }
    } catch (error) {
      box.innerHTML = `<div class="receipt-preview-head"><strong>${escapeHtml(item.file_name)}</strong><button type="button" class="action" data-admin-close-inline-preview>关闭</button></div><p class="error-line" style="padding:10px 14px;">${escapeHtml(error.message)}</p>`;
    }
  }

  function resetFilters() {
    adm.q = '';
    adm.actor = '';
    adm.desensStatus = '';
    adm.auditStatus = '';
    adm.lifecycle = '';
    adm.category = '';
    adm.docPage = 1;
    adm.eventPage = 1;
    if (els.adminAuditSearch) els.adminAuditSearch.value = '';
    if (els.adminAuditActorFilter) els.adminAuditActorFilter.value = '';
    if (els.adminDesensFilter) els.adminDesensFilter.value = '';
    if (els.adminAuditStatusFilter) els.adminAuditStatusFilter.value = '';
    if (els.adminLifecycleFilter) els.adminLifecycleFilter.value = '';
    if (els.adminCategoryFilter) els.adminCategoryFilter.value = '';
    applyDatePreset('all');
    void loadAdminAudit({ refreshOverview: false });
  }

  function bindAdminAuditEvents() {
    if (!els.adminAuditView) return;

    els.adminAuditView.addEventListener('click', event => {
      const subBtn = event.target.closest('[data-admin-subview]');
      if (subBtn) {
        const next = subBtn.dataset.adminSubview;
        if (next && next !== adm.subview) {
          adm.subview = next;
          void loadAdminAudit({ refreshOverview: false });
        }
        return;
      }
      const presetBtn = event.target.closest('[data-admin-date-preset]');
      if (presetBtn) {
        applyDatePreset(presetBtn.dataset.adminDatePreset);
        adm.docPage = 1;
        adm.eventPage = 1;
        void loadAdminAudit({ refreshOverview: false });
        return;
      }
      const previewBtn = event.target.closest('[data-admin-open-preview]');
      if (previewBtn) {
        void openDocumentDetail(previewBtn.dataset.adminOpenPreview, true);
        return;
      }
      const detailBtn = event.target.closest('[data-admin-open-detail]');
      if (detailBtn) {
        void openDocumentDetail(detailBtn.dataset.adminOpenDetail, false);
      }
    });

    els.adminAuditSearch?.addEventListener('input', () => {
      adm.q = els.adminAuditSearch.value || '';
      adm.docPage = 1;
      adm.eventPage = 1;
      window.clearTimeout(adm.searchTimer);
      adm.searchTimer = window.setTimeout(() => {
        void loadAdminAudit({ refreshOverview: false });
      }, 240);
    });

    els.adminAuditActorFilter?.addEventListener('change', () => {
      adm.actor = els.adminAuditActorFilter.value || '';
      adm.docPage = 1;
      adm.eventPage = 1;
      void loadAdminAudit({ refreshOverview: false });
    });

    els.adminDesensFilter?.addEventListener('change', () => {
      adm.desensStatus = els.adminDesensFilter.value || '';
      adm.docPage = 1;
      void loadAdminAudit({ refreshOverview: false });
    });

    els.adminAuditStatusFilter?.addEventListener('change', () => {
      adm.auditStatus = els.adminAuditStatusFilter.value || '';
      adm.docPage = 1;
      void loadAdminAudit({ refreshOverview: false });
    });

    els.adminLifecycleFilter?.addEventListener('change', () => {
      adm.lifecycle = els.adminLifecycleFilter.value || '';
      adm.docPage = 1;
      void loadAdminAudit({ refreshOverview: false });
    });

    els.adminCategoryFilter?.addEventListener('change', () => {
      adm.category = els.adminCategoryFilter.value || '';
      adm.eventPage = 1;
      void loadAdminAudit({ refreshOverview: false });
    });

    const onDateInputChange = () => {
      adm.dateFrom = els.adminDateFrom?.value || '';
      adm.dateTo = els.adminDateTo?.value || '';
      adm.datePreset = (!adm.dateFrom && !adm.dateTo) ? 'all' : 'custom';
      syncDatePresetButtons();
      adm.docPage = 1;
      adm.eventPage = 1;
      void loadAdminAudit({ refreshOverview: false });
    };
    els.adminDateFrom?.addEventListener('change', onDateInputChange);
    els.adminDateTo?.addEventListener('change', onDateInputChange);

    els.adminFilterReset?.addEventListener('click', resetFilters);
    els.adminAuditRefresh?.addEventListener('click', () => {
      void loadAdminAudit({ refreshOverview: true });
    });
    els.adminAuditExportCsv?.addEventListener('click', () => {
      const link = window.document.createElement('a');
      link.href = buildExportUrl();
      link.rel = 'noopener';
      window.document.body.appendChild(link);
      link.click();
      link.remove();
    });

    els.adminAuditPrev?.addEventListener('click', () => {
      if (adm.subview === 'documents' && adm.docPage > 1) {
        adm.docPage -= 1;
        void loadAdminAudit({ refreshOverview: false });
      } else if (adm.subview === 'events' && adm.eventPage > 1) {
        adm.eventPage -= 1;
        void loadAdminAudit({ refreshOverview: false });
      }
    });

    els.adminAuditNext?.addEventListener('click', () => {
      if (adm.subview === 'documents') {
        const pages = Math.max(1, Math.ceil(adm.docTotal / adm.docPageSize));
        if (adm.docPage < pages) {
          adm.docPage += 1;
          void loadAdminAudit({ refreshOverview: false });
        }
      } else {
        const pages = Math.max(1, Math.ceil(adm.eventTotal / adm.eventPageSize));
        if (adm.eventPage < pages) {
          adm.eventPage += 1;
          void loadAdminAudit({ refreshOverview: false });
        }
      }
    });

    els.adminAuditPageSize?.addEventListener('change', () => {
      const val = Number(els.adminAuditPageSize.value) || 20;
      if (adm.subview === 'documents') {
        adm.docPageSize = val;
        adm.docPage = 1;
      } else {
        adm.eventPageSize = val;
        adm.eventPage = 1;
      }
      void loadAdminAudit({ refreshOverview: false });
    });

    // Detail modal events
    els.closeAdminAuditDetail?.addEventListener('click', closeDocumentDetail);
    els.closeAdminAuditDetailIcon?.addEventListener('click', closeDocumentDetail);
    els.adminAuditDetailModal?.addEventListener('click', event => {
      if (event.target === els.adminAuditDetailModal) closeDocumentDetail();
    });

    els.adminAuditDetailBody?.addEventListener('click', event => {
      const itemBtn = event.target.closest('[data-admin-item-preview]');
      if (itemBtn) {
        const iid = String(itemBtn.dataset.adminItemPreview || '');
        if (adm.previewItemId === iid) {
          adm.previewItemId = '';
        } else {
          adm.previewItemId = iid;
          adm.previewPage = 1;
          adm.previewSheetIndex = 0;
        }
        renderDocumentDetailBody();
        return;
      }
      if (event.target.closest('[data-admin-close-inline-preview]')) {
        adm.previewItemId = '';
        renderDocumentDetailBody();
        return;
      }
      const pgBtn = event.target.closest('[data-admin-preview-page]');
      if (pgBtn) {
        const totalPages = Math.max(1, Number(adm.previewPageCount) || 1);
        if (pgBtn.dataset.adminPreviewPage === 'prev' && adm.previewPage > 1) adm.previewPage -= 1;
        if (pgBtn.dataset.adminPreviewPage === 'next' && adm.previewPage < totalPages) adm.previewPage += 1;
        const box = els.adminAuditDetailBody?.querySelector('#adminInlinePreview');
        syncAdminPagerInPlace(box, totalPages);
        const scrollStage = box?.querySelector('[data-admin-pdf-scroll]');
        if (typeof scrollToPdfPage !== 'function' || !scrollToPdfPage(scrollStage, adm.previewPage, { smooth: true })) {
          void loadAdminItemPreview();
        }
        return;
      }
      const shBtn = event.target.closest('[data-admin-preview-sheet]');
      if (shBtn) {
        adm.previewSheetIndex = Number(shBtn.dataset.adminPreviewSheet || 0);
        void loadAdminItemPreview();
      }
    });

    els.adminAuditDetailBody?.addEventListener('change', event => {
      if (event.target.matches?.('[data-admin-page-input]')) {
        const totalPages = Math.max(1, Number(adm.previewPageCount) || 1);
        adm.previewPage = Math.max(1, Math.min(totalPages, Number(event.target.value) || 1));
        event.target.value = String(adm.previewPage);
        const box = els.adminAuditDetailBody?.querySelector('#adminInlinePreview');
        syncAdminPagerInPlace(box, totalPages);
        const scrollStage = box?.querySelector('[data-admin-pdf-scroll]');
        if (typeof scrollToPdfPage !== 'function' || !scrollToPdfPage(scrollStage, adm.previewPage, { smooth: true })) {
          void loadAdminItemPreview();
        }
      }
    });
  }

  return {
    bindAdminAuditEvents,
    loadAdminAudit,
    openDocumentDetail,
    closeDocumentDetail,
  };
}
