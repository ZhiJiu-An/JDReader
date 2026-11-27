const $ = (id) => document.getElementById(id);
const VIEW_KEY = 'jdreader_view_v1';
const STAGES = ['已投递', '沟通中', '面试中', '已发 Offer', '已关闭'];
const DONE_STATUS = ['已面', '已面谈', '已面试', '已通过', '已挂'];

const state = {
  view: 'fetch',
  jds: [], jdKey: null, jdActive: null, jdQuery: '',
  jdCompany: '', jdCity: '', jdSalary: '',
  conversations: [], followups: [], interviews: [], applications: [],
  trackRows: [], trackSelected: new Set(),
  tab: 'follow', sort: 'days', date: 'all', days: 'all',
  dashboard: null, settings: null, pendingInterview: null,
  busy: false,
};

const HEADING_RE = /^(岗位职责|工作职责|职位描述|任职要求|任职资格|职位要求|岗位要求|优先考虑|加分项|我们希望你|工作内容|职责描述|技能要求|福利待遇|公司介绍|岗位亮点)\s*[:：]?$/;

const TITLES = {
  fetch: ['JD 抓取', '粘贴链接，取出岗位的完整描述'],
  history: ['JD 历史', '已归档的岗位，随时回看原文'],
  track: ['信息追踪', '会话状态与跟进节奏'],
  interview: ['面试追踪', '记录每一轮面试与倒计时'],
};

const esc = (text) => String(text == null ? '' : text)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

const keyOf = (job) => job.job_id || job.url;

function toast(text) {
  const el = $('toast');
  el.textContent = text;
  el.classList.add('show');
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.remove('show'), 1800);
}

function setStatus(kind, text) {
  const el = $('status');
  el.classList.toggle('busy', kind === 'busy');
  el.classList.toggle('error', kind === 'error');
  el.classList.toggle('warn', kind === 'warn');
  $('statusText').textContent = text;
}

async function api(url, options) {
  const res = await fetch(url, options);
  let data = null;
  try { data = await res.json(); } catch (e) {}
  if (!data) throw new Error('本地服务响应异常（HTTP ' + res.status + '）');
  if (!data.ok && data.error && res.status >= 500) throw new Error(data.error);
  return data;
}

function postJSON(url, payload) {
  return api(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

function showFetchError(message) {
  const box = $('fetchError');
  if (!message) { box.classList.add('hidden'); box.textContent = ''; return; }
  box.textContent = message;
  box.classList.remove('hidden');
}

/* ---------------- 视图切换 ---------------- */
function switchView(name, remember) {
  if (!TITLES[name]) name = 'fetch';
  state.view = name;
  document.querySelectorAll('.nav-item').forEach((btn) => {
    if (btn.dataset.view === name) btn.setAttribute('aria-current', 'page');
    else btn.removeAttribute('aria-current');
  });
  document.querySelectorAll('.view').forEach((view) => {
    view.classList.toggle('active', view.id === 'view-' + name);
  });
  $('pageTitle').textContent = TITLES[name][0];
  $('pageSub').textContent = TITLES[name][1];
  if (remember) {
    try { localStorage.setItem(VIEW_KEY, name); } catch (e) {}
    if (location.hash !== '#' + name) history.replaceState(null, '', '#' + name);
  }
  if (name === 'history') { loadJdFacets(); loadJds(); }
  if (name === 'track') loadTrack();
  if (name === 'interview') loadInterviews();
}

/* ---------------- JD 卡片 ---------------- */
function renderJd(text) {
  const inline = (line) => esc(line).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
  return String(text || '').split('\n').map((line) => {
    const trimmed = line.trim();
    if (!trimmed) return '<div class="jd-gap"></div>';
    if (HEADING_RE.test(trimmed) || (trimmed.length <= 18 && /[:：]$/.test(trimmed))) {
      return `<div class="jd-h">${esc(trimmed)}</div>`;
    }
    return `<div class="jd-p">${inline(line)}</div>`;
  }).join('');
}

function applicationForJob(job) {
  const key = keyOf(job);
  return state.applications.find((app) => app.job_id && app.job_id === key);
}

function dossierHTML(app) {
  if (app) {
    return `<select class="dossier-select" data-app-stage="${app.id}" title="投递阶段">`
      + STAGES.map((stage) => `<option${stage === app.stage ? ' selected' : ''}>${stage}</option>`).join('')
      + '</select>';
  }
  return '<button class="btn ghost" data-action="dossier">加入投递档案</button>';
}

function jobCardHTML(record) {
  const job = record.job || {};
  const facts = [
    ['城市', job.city], ['经验', job.experience], ['学历', job.education], ['规模', job.company_size],
  ].filter((pair) => pair[1]).map((pair) => `<div><dt>${pair[0]}</dt><dd>${esc(pair[1])}</dd></div>`).join('');
  const hr = [job.hr_name, job.hr_title, job.hr_active].filter(Boolean).join(' · ');
  const welfare = (job.welfare || []).map((tag) => `<span>${esc(tag)}</span>`).join('');
  const labels = (job.labels || []).map((tag) =>
    `<span class="chip" data-copy="${esc(tag)}">${esc(tag)}</span>`).join('');
  const app = applicationForJob(job);
  return `
    <article class="card job">
      <div class="job-head">
        <div>
          <h2 class="job-title">${esc(job.title || '未命名岗位')}${job.salary ? `<span class="salary">${esc(job.salary)}</span>` : ''}</h2>
          <div class="job-company">${esc([job.company, job.company_industry, job.city].filter(Boolean).join(' · '))}</div>
          ${hr ? `<div class="job-company">招聘者：${esc(hr)}</div>` : ''}
        </div>
        <div style="display:flex;gap:6px;flex:0 0 auto">
          <span class="pill saved">已入库</span>
        </div>
      </div>
      ${facts ? `<dl class="facts">${facts}</dl>` : ''}
      ${welfare ? `<div class="welfare">${welfare}</div>` : ''}
      ${labels ? `<div class="welfare">${labels}</div>` : ''}
      <div class="jd">
        <h3>职位描述</h3>
        <div class="jd-text">${renderJd(job.jd)}</div>
      </div>
      <div class="job-actions">
        <button class="btn" data-action="copy-md">复制 Markdown</button>
        <button class="btn ghost" data-action="copy-jd">复制 JD 原文</button>
        <button class="btn ghost" data-action="copy-json">复制 JSON</button>
        <button class="btn ghost" data-action="download">下载 .md</button>
        <button class="btn ghost" data-action="refetch">重新采集</button>
        <button class="btn ghost" data-action="delete">删除本地记录</button>
        ${dossierHTML(app)}
        <span class="stamp">采集于 ${esc(job.fetched_at || '')}</span>
      </div>
      <div class="job-actions" style="border-top:0;padding-top:6px;margin-top:6px">
        <span class="stamp">${esc(job.address || '')}</span>
        <span class="stamp" style="margin-left:auto"><a href="${esc(job.url || '#')}" target="_blank" rel="noreferrer" style="color:var(--brass-dark)">打开原页面 ↗</a></span>
      </div>
    </article>`;
}

/* ---------------- JD 抓取 ---------------- */
function parseUrls(text) {
  return [...new Set(String(text || '').split(/[\s,，]+/).filter((item) => /^https?:\/\//i.test(item)))];
}

async function collect(urls) {
  if (state.busy) return;
  state.busy = true;
  const button = $('fetchBtn');
  button.disabled = true;
  button.textContent = '采集中…';
  showFetchError('');
  const saved = [];
  const failures = [];
  try {
    for (let i = 0; i < urls.length; i += 1) {
      const prefix = urls.length > 1 ? `采集中 ${i + 1}/${urls.length} · ` : '';
      setStatus('busy', prefix + '读取中…');
      $('fetchResult').innerHTML = `<div class="card"><div class="loading"><span class="spinner"></span><span>${esc(prefix)}正在读取岗位页…</span></div></div>`;
      try {
        const data = await postJSON('/api/fetch', { url: urls[i] });
        if (!data.ok) throw new Error(data.error || '采集失败');
        saved.push({ key: keyOf(data.job), job: data.job, markdown: data.markdown });
      } catch (err) {
        failures.push(`${urls[i]}：${err.message || err}`);
      }
    }
    await loadJds();
    await loadJdFacets();
    if (saved.length) {
      state.jdKey = saved[0].key;
      state.jdActive = saved[0];
      renderHistory();
    }
    $('fetchResult').innerHTML = state.jdActive ? jobCardHTML(state.jdActive)
      : '<div class="card detail-empty">采集成功后会在这里显示完整 JD</div>';
    if (failures.length) {
      showFetchError(failures.join('\n'));
      setStatus(saved.length ? 'busy' : 'error',
        saved.length ? `成功 ${saved.length} 条，失败 ${failures.length} 条` : '采集失败');
    } else {
      setStatus('ok', urls.length > 1 ? `完成 ${saved.length} 条` : '就绪');
    }
  } finally {
    state.busy = false;
    button.disabled = false;
    button.textContent = '采集 JD';
  }
}

function onFetch() {
  const urls = parseUrls($('urlInput').value);
  if (!urls.length) { showFetchError('请粘贴至少一个以 http 开头的岗位链接'); return; }
  collect(urls);
}

async function handleJobAction(action) {
  const record = state.jdActive;
  if (!record) return;
  const job = record.job || {};
  if (action === 'copy-md') { copyText(record.markdown, 'Markdown'); return; }
  if (action === 'copy-jd') { copyText(job.jd, 'JD 原文'); return; }
  if (action === 'copy-json') { copyText(JSON.stringify(job, null, 2), 'JSON'); return; }
  if (action === 'download') { download(record); return; }
  if (action === 'refetch') { switchView('fetch'); await collect([job.url]); return; }
  if (action === 'dossier') {
    await createApplication({ job_id: keyOf(job), company: job.company || '', title: job.title || '' });
    return;
  }
  if (action === 'delete') { await deleteJd(record); }
}

async function deleteJd(record) {
  if (!window.confirm('仅删除本地记录，不影响平台上的岗位。确定删除这条 JD？')) return;
  const data = await postJSON('/api/jds/delete', { job_id: record.key });
  if (!data.ok) { toast(data.error || '删除失败'); return; }
  state.jdActive = null;
  state.jdKey = null;
  await loadJds();
  if (state.view === 'fetch') {
    $('fetchResult').innerHTML = '<div class="card detail-empty">采集成功后会在这里显示完整 JD</div>';
  }
  toast('已删除本地记录');
}

function download(record) {
  const name = String((record.job || {}).title || 'job').replace(/[\\/:*?"<>|]/g, '_') + '.md';
  const blob = new Blob([record.markdown || ''], { type: 'text/markdown;charset=utf-8' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
  toast('已下载 ' + name);
}

async function copyText(text, label) {
  if (!text) { toast('没有可复制的内容'); return; }
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    const area = document.createElement('textarea');
    area.value = text;
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    try { document.execCommand('copy'); } catch (err) { toast('复制失败，请手动选择'); return; }
    document.body.removeChild(area);
  }
  toast(label + '已复制');
}

/* ---------------- JD 历史 ---------------- */
function fillSelect(select, placeholder, values, current) {
  select.innerHTML = `<option value="">${esc(placeholder)}</option>` + values.map((value) =>
    `<option value="${esc(value)}">${esc(value)}</option>`).join('');
  select.value = values.includes(current) ? current : '';
  return select.value;
}

async function loadJdFacets() {
  try {
    const data = await api('/api/jds/facets');
    if (!data.ok) return;
    state.jdCompany = fillSelect($('jdCompany'), '全部公司', data.companies || [], state.jdCompany);
    state.jdCity = fillSelect($('jdCity'), '全部城市', data.cities || [], state.jdCity);
  } catch (e) {}
}

async function loadJds() {
  try {
    const params = new URLSearchParams();
    if (state.jdQuery) params.set('q', state.jdQuery);
    if (state.jdCompany) params.set('company', state.jdCompany);
    if (state.jdCity) params.set('city', state.jdCity);
    if (state.jdSalary) params.set('salary', state.jdSalary);
    const query = params.toString();
    const data = await api('/api/jds' + (query ? '?' + query : ''));
    if (!data.ok) throw new Error(data.error || '读取 JD 历史失败');
    state.jds = data.items || [];
    $('navJdCount').textContent = data.total || 0;
    if (state.jdKey && !state.jds.some((item) => item.job_id === state.jdKey)) {
      state.jdKey = null;
      state.jdActive = null;
    }
    renderHistory();
    if (state.view === 'history') {
      if (!state.jdKey && state.jds.length) await openJd(state.jds[0].job_id);
      else if (!state.jds.length) {
        $('jdDetail').innerHTML = '<div class="card detail-empty">没有匹配的记录，试试精简筛选条件</div>';
      }
    }
  } catch (err) {
    toast(err.message || '读取 JD 历史失败');
  }
}

function renderHistory() {
  const list = $('jdList');
  $('jdListNum').textContent = `${state.jds.length} 条`;
  if (!state.jds.length) {
    list.innerHTML = '<li class="detail-empty" style="min-height:160px">没有匹配的记录，试试重置筛选</li>';
    return;
  }
  list.innerHTML = state.jds.map((item) => `
    <li>
      <button class="jd-item${item.job_id === state.jdKey ? ' on' : ''}" data-jd="${esc(item.job_id)}">
        <span class="mini-seal">${esc(String(item.company || item.title || '?').slice(0, 1))}</span>
        <span>
          <b>${esc(item.title || '未命名岗位')}</b>
          <small>${esc([item.company, item.city].filter(Boolean).join(' · '))}</small>
          ${item.salary ? `<span class="pay">${esc(item.salary)}</span>` : ''}
        </span>
      </button>
    </li>`).join('');
}

async function openJd(key) {
  try {
    const data = await api('/api/jds/' + encodeURIComponent(key));
    if (!data.ok) throw new Error(data.error || '读取 JD 失败');
    state.jdKey = key;
    state.jdActive = { key, job: data.job, markdown: data.markdown };
    renderHistory();
    if (state.view === 'history') $('jdDetail').innerHTML = jobCardHTML(state.jdActive);
  } catch (err) {
    toast(err.message || String(err));
  }
}

/* ---------------- 投递档案 ---------------- */
async function loadApplications() {
  const data = await api('/api/applications');
  if (data.ok) state.applications = data.items || [];
}

async function createApplication(payload) {
  const data = await postJSON('/api/applications', payload);
  if (!data.ok) { toast(data.error || '建档失败'); return; }
  await loadApplications();
  toast(data.created ? '已加入投递档案' : '这条已在档案中');
  rerender();
}

async function updateStage(select) {
  const itemId = Number(select.dataset.appStage);
  const data = await postJSON('/api/applications/update', { id: itemId, stage: select.value });
  if (!data.ok) { toast(data.error || '更新失败'); return; }
  await loadApplications();
  toast('档案阶段已更新：' + select.value);
  rerender();
}

function rerender() {
  if (state.view === 'fetch' && state.jdActive) $('fetchResult').innerHTML = jobCardHTML(state.jdActive);
  if (state.view === 'history' && state.jdActive) $('jdDetail').innerHTML = jobCardHTML(state.jdActive);
  if (state.view === 'track') renderTrackTable();
}

/* ---------------- 信息追踪 ---------------- */
function daysSince(dateText) {
  const match = String(dateText || '').match(/(\d{4})-(\d{2})-(\d{2})/);
  if (!match) return 0;
  const then = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.max(0, Math.round((today - then) / 86400000));
}

function isFollowed(row) {
  const at = row.followed_up_at || '';
  if (!at) return false;
  const last = row.last_time || '';
  return !last || last <= at;
}

async function loadTrack() {
  try {
    const [dash, conv, apps] = await Promise.all([
      api('/api/dashboard'),
      api('/api/conversations?limit=1000'),
      api('/api/applications'),
    ]);
    if (!dash.ok) throw new Error(dash.error || '读取会话失败');
    state.dashboard = dash;
    state.followups = dash.followups || [];
    state.interviews = dash.interviews || [];
    state.conversations = conv.ok ? (conv.items || []) : [];
    state.applications = apps.ok ? (apps.items || []) : [];
    renderTrackStats();
    $('lastSync').textContent = dash.last_sync
      ? `${dash.last_sync.at} · 采集 ${dash.last_sync.total} 条 · 新增 ${dash.last_sync.new_count} 条`
      : '尚未同步';
    renderTabs();
    renderTrackTable();
    renderNextInterview();
    $('navTrackCount').textContent = dash.total || 0;
    $('navIvCount').textContent = (dash.interviews || []).length;
    if (state.jdActive && (state.view === 'fetch' || state.view === 'history')) rerender();
    if (state.view === 'interview') renderInterviews();
  } catch (err) {
    toast(err.message || '读取追踪数据失败');
  }
}

function renderTrackStats() {
  const dash = state.dashboard || {};
  $('statDelivery').textContent = dash.delivery ?? 0;
  $('statRead').textContent = dash.read ?? 0;
  $('statApplied').textContent = dash.applied ?? 0;
  $('statFollow').textContent = state.followups.length;
  $('statToday').textContent = dash.today_active ?? 0;
  $('statTotal').textContent = dash.total ?? 0;
}

function renderTabs() {
  const dash = state.dashboard || {};
  $('tabFollow').textContent = state.followups.length;
  $('tabDelivery').textContent = dash.delivery || 0;
  $('tabApplied').textContent = dash.applied || 0;
  $('tabRead').textContent = dash.read || 0;
  $('tabReplied').textContent = dash.replied || 0;
  document.querySelectorAll('#trackTabs .tab').forEach((tab) => {
    tab.classList.toggle('on', tab.dataset.filter === state.tab);
  });
}

function trackSourceRows() {
  if (state.tab === 'follow') return state.followups.map((row) => ({ ...row, followed: false }));
  return state.conversations
    .filter((row) => {
      const status = row.status || '';
      if (state.tab === 'replied') {
        return status !== 'status-delivery' && status !== 'status-read' && status !== 'status-applied';
      }
      if (state.tab === 'applied') return status === 'status-applied';
      return status === (state.tab === 'delivery' ? 'status-delivery' : 'status-read');
    })
    .map((row) => ({
      key: row.key, name: row.name, company: row.company, title: row.title,
      status: row.status || '',
      status_text: row.status_text || (row.status === 'status-read' ? '已读未回'
        : row.status === 'status-delivery' ? '送达未看'
        : row.status === 'status-applied' ? '已投递' : '已回复'),
      last_msg: row.last_msg, last_time: row.last_time,
      days: daysSince(row.last_time), urgency: '',
      followed: isFollowed(row),
    }));
}

function applyFilters(rows) {
  return rows.filter((row) => {
    if (state.days !== 'all') {
      if (state.days === '3' ? row.days < 3 : String(row.days) !== state.days) return false;
    }
    if (state.date === 'all') return true;
    if (!row.last_time) return false;
    const gap = daysSince(row.last_time);
    if (state.date === 'today') return gap === 0;
    if (state.date === '3d') return gap <= 2;
    if (state.date === '7d') return gap <= 6;
    return gap >= 7;
  });
}

function sortRows(rows) {
  const text = (value) => String(value || '');
  if (state.sort === 'company') return rows.sort((a, b) => text(a.company).localeCompare(text(b.company), 'zh'));
  if (state.sort === 'new') return rows.sort((a, b) => text(b.last_time).localeCompare(text(a.last_time)));
  if (state.sort === 'old') return rows.sort((a, b) => text(a.last_time).localeCompare(text(b.last_time)));
  return rows.sort((a, b) => b.days - a.days || text(b.last_time).localeCompare(text(a.last_time)));
}

function dossierCell(row) {
  const app = state.applications.find((item) => item.conversation_key === row.key);
  if (app) {
    return `<select class="dossier-select" data-app-stage="${app.id}">`
      + STAGES.map((stage) => `<option${stage === app.stage ? ' selected' : ''}>${stage}</option>`).join('')
      + '</select>';
  }
  return `<button class="app-new" data-app-new="${esc(row.key)}">建档</button>`;
}

function updateSelectionBar() {
  const visible = new Set(state.trackRows.map((row) => row.key));
  [...state.trackSelected].forEach((key) => { if (!visible.has(key)) state.trackSelected.delete(key); });
  const count = state.trackSelected.size;
  $('selCount').textContent = `已选 ${count} 条`;
  const all = $('trackSelectAll');
  if (all) {
    const checked = state.trackRows.filter((row) => state.trackSelected.has(row.key)).length;
    all.checked = state.trackRows.length > 0 && checked === state.trackRows.length;
    all.indeterminate = checked > 0 && checked < state.trackRows.length;
  }
}

function renderTrackTable() {
  const rows = sortRows(applyFilters(trackSourceRows()));
  state.trackRows = rows;
  const tbody = $('trackBody');
  $('trackFoot').textContent = `${rows.length} 条 · ${$('sortSel').selectedOptions[0] ? $('sortSel').selectedOptions[0].textContent : ''}`;
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="8" style="padding:30px 10px;text-align:center;color:var(--faint)">当前筛选没有记录</td></tr>';
    updateSelectionBar();
    return;
  }
  tbody.innerHTML = rows.map((row) => {
    const kind = row.status === 'status-read' ? 'read'
      : row.status === 'status-delivery' ? 'delivery'
      : row.status === 'status-applied' ? 'applied' : 'replied';
    const daysClass = row.days >= 3 ? 'hot' : row.days >= 1 ? 'warm' : 'calm';
    return `<tr>
      <td class="check"><input type="checkbox" class="row-check" data-key="${esc(row.key)}"${state.trackSelected.has(row.key) ? ' checked' : ''} aria-label="选择会话"></td>
      <td><span class="pill ${kind}">${esc(row.status_text)}</span>${row.followed ? '<span class="pill followed">已跟进</span>' : ''}</td>
      <td class="who"><b>${esc(row.name || '')}</b><small>${esc(row.company || '')}</small></td>
      <td>${esc(row.title || '')}</td>
      <td class="msg">${esc(row.last_msg || '')}</td>
      <td>${esc(row.last_time || '')}</td>
      <td class="days ${daysClass}">${row.days} 天</td>
      <td>${dossierCell(row)}</td>
    </tr>`;
  }).join('');
  updateSelectionBar();
}

async function markSelected(followed) {
  if (!state.trackSelected.size) { toast('请先勾选会话'); return; }
  const keys = [...state.trackSelected];
  try {
    const data = await postJSON('/api/followups', { keys, followed });
    if (!data.ok) { toast(data.error || '操作失败'); return; }
    state.trackSelected.clear();
    toast(followed ? `已标记 ${data.updated} 条为已跟进` : `已取消 ${data.updated} 条标记`);
    await loadTrack();
  } catch (err) {
    toast(err.message || '操作失败');
  }
}

function parseWhen(text) {
  const match = String(text || '').match(/(?:(\d{4})-)?(\d{1,2})[-/月](\d{1,2})日?(?:\s*(\d{1,2}):(\d{2}))?/);
  if (!match) return null;
  const now = new Date();
  const year = match[1] ? Number(match[1]) : now.getFullYear();
  const month = Number(match[2]) - 1;
  const day = Number(match[3]);
  const hour = Number(match[4] || 0);
  const minute = Number(match[5] || 0);
  let date = new Date(year, month, day, hour, minute);
  if (!match[1] && date.getTime() < Date.now() - 180 * 86400000) {
    date = new Date(year + 1, month, day, hour, minute);
  }
  return date;
}

function dayDiff(date) {
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const target = new Date(date.getFullYear(), date.getMonth(), date.getDate());
  return Math.round((target - today) / 86400000);
}

function countdownText(text) {
  const date = parseWhen(text);
  if (!date) return '—';
  const diff = dayDiff(date);
  if (diff === 0) return '今天';
  if (diff > 0) return `${diff} 天后`;
  return `已过 ${-diff} 天`;
}

function isDone(status) {
  return DONE_STATUS.includes(status);
}

function renderNextInterview() {
  const upcoming = (state.interviews || [])
    .map((item) => ({ item, date: parseWhen(item.when_text) }))
    .filter((row) => row.date && dayDiff(row.date) >= 0 && !isDone(row.item.status))
    .sort((a, b) => a.date - b.date)[0];
  $('nextIv').textContent = upcoming
    ? `${upcoming.item.company || ''} · ${upcoming.item.round || ''} · ${upcoming.item.when_text || ''} · ${countdownText(upcoming.item.when_text)}`
    : '暂无待面试安排';
}

async function sync(full) {
  setStatus('busy', full ? '全量采集中…' : '增量采集中…');
  const buttons = [$('syncQuick'), $('syncFull')];
  buttons.forEach((btn) => { btn.disabled = true; });
  try {
    const data = await postJSON('/api/sync', { full });
    if (!data.ok) throw new Error(data.error || '同步失败');
    toast(`采集 ${data.total} 条，新增 ${data.new} 条${data.notifications ? `，提醒 ${data.notifications} 条` : ''}`);
    await loadTrack();
    setStatus('ok', '就绪');
  } catch (err) {
    toast(err.message || String(err));
    setStatus('error', '同步失败');
  } finally {
    buttons.forEach((btn) => { btn.disabled = false; });
  }
}

/* ---------------- 面试追踪 ---------------- */
function renderInterviews() {
  const items = state.interviews || [];
  const waiting = items.filter((item) => !isDone(item.status));
  const soon = items.filter((item) => {
    const date = parseWhen(item.when_text);
    return date && dayDiff(date) >= 0 && dayDiff(date) <= 7;
  });
  $('ivStatWait').textContent = waiting.length;
  $('ivStatSoon').textContent = soon.length;
  $('ivStatDone').textContent = items.length - waiting.length;
  $('ivStatAll').textContent = items.length;
  $('navIvCount').textContent = items.length;

  const tbody = $('ivTableBody');
  if (!items.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="iv-empty">还没有面试记录，点击右上角新增</td></tr>';
    return;
  }
  tbody.innerHTML = items.map((item) => {
    const status = item.status || '待确认';
    const options = [...new Set(['待确认', '已面', '已挂', status])];
    return `<tr>
      <td class="co"><b>${esc(item.company || '未填写公司')}</b><small>${esc(item.title || '')}</small></td>
      <td>${esc(item.round || '')}</td>
      <td>${esc(item.when_text || '')}</td>
      <td><select class="dossier-select" data-iv-status="${item.id}">`
        + options.map((value) => `<option${value === status ? ' selected' : ''}>${value}</option>`).join('')
      + `</select></td>
      <td class="note" title="${esc(item.note || '')}">${esc(item.note || '')}</td>
      <td>${countdownText(item.when_text)}</td>
      <td class="act"><button class="danger" data-iv-delete="${item.id}">删除</button></td>
    </tr>`;
  }).join('');
}

function loadInterviews() {
  if (state.dashboard) renderInterviews();
  else loadTrack();
}

function openInterviewModal() {
  ['ivCompany', 'ivTitle', 'ivRound', 'ivDate', 'ivTime', 'ivNote'].forEach((id) => { $(id).value = ''; });
  $('ivStatus').value = '待确认';
  $('ivModal').showModal();
  $('ivCompany').focus();
}

async function saveInterview() {
  const payload = {
    company: $('ivCompany').value.trim(),
    title: $('ivTitle').value.trim(),
    round: $('ivRound').value.trim(),
    when_text: [$('ivDate').value.trim(), $('ivTime').value.trim()].filter(Boolean).join(' '),
    status: $('ivStatus').value,
    note: $('ivNote').value.trim(),
  };
  if (!payload.company) { toast('至少填写公司名'); $('ivCompany').focus(); return; }
  const data = await postJSON('/api/interviews', payload);
  if (!data.ok) { toast(data.error || '保存失败'); return; }
  $('ivModal').close();
  toast('已添加面试记录');
  await loadTrack();
}

function askDeleteInterview(id) {
  const item = (state.interviews || []).find((row) => row.id === id);
  state.pendingInterview = id;
  $('ivConfirmText').innerHTML = item
    ? `将从本地删除 <b>${esc(item.company || '未填写公司')}</b> 的这条面试记录，不影响平台数据。`
    : '将从本地删除这条面试记录，不影响平台数据。';
  $('ivConfirm').showModal();
}

async function deleteInterview() {
  if (!state.pendingInterview) return;
  const data = await postJSON('/api/interviews/delete', { id: state.pendingInterview });
  state.pendingInterview = null;
  $('ivConfirm').close();
  if (!data.ok) { toast(data.error || '删除失败'); return; }
  toast('已删除');
  await loadTrack();
}

async function updateInterviewStatus(select) {
  const data = await postJSON('/api/interviews/update', {
    id: Number(select.dataset.ivStatus),
    status: select.value,
  });
  if (!data.ok) { toast(data.error || '更新失败'); return; }
  toast('状态已更新');
  await loadTrack();
}

/* ---------------- 自动同步与提醒 ---------------- */
async function loadSettings() {
  try {
    const data = await api('/api/settings');
    if (!data.ok) return;
    state.settings = data.settings;
    $('autoSync').checked = data.settings.auto_sync === '1';
    const interval = String(data.settings.auto_interval || '15');
    $('autoInterval').value = ['5', '10', '15', '30', '60'].includes(interval) ? interval : '15';
    $('readDays').value = data.settings.read_days || '1';
    $('alertDays').value = data.settings.alert_days || '3';
    $('appliedDays').value = data.settings.applied_days || '3';
    renderAutoState();
  } catch (e) {}
}

function renderAutoState() {
  const settings = state.settings || {};
  const el = $('autoState');
  if (settings.auto_sync !== '1') {
    el.classList.remove('on');
    el.textContent = settings.auto_error ? `自动同步已暂停：${settings.auto_error}` : '';
    return;
  }
  const paused = Number(settings.auto_paused_until || 0);
  if (paused > Date.now() / 1000) {
    el.classList.remove('on');
    el.textContent = `已暂停至 ${new Date(paused * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}`;
    return;
  }
  el.classList.add('on');
  el.textContent = `每 ${settings.auto_interval || 15} 分钟自动同步`;
}

async function patchSettings(patch, message) {
  try {
    const data = await postJSON('/api/settings', patch);
    if (!data.ok) { toast(data.error || '设置保存失败'); return; }
    state.settings = data.settings;
    renderAutoState();
    if (message) toast(message);
  } catch (err) {
    toast(err.message || '设置保存失败');
  }
}

async function saveThresholds() {
  const payload = {
    read_days: $('readDays').value.trim(),
    alert_days: $('alertDays').value.trim(),
    applied_days: $('appliedDays').value.trim(),
  };
  try {
    const data = await postJSON('/api/settings', payload);
    if (!data.ok) { toast(data.error || '阈值保存失败'); return; }
    state.settings = data.settings;
    $('readDays').value = data.settings.read_days;
    $('alertDays').value = data.settings.alert_days;
    $('appliedDays').value = data.settings.applied_days;
    toast('跟进阈值已保存');
    await loadTrack();
  } catch (err) {
    toast(err.message || '阈值保存失败');
  }
}

async function pollNotifications() {
  try {
    const data = await api('/api/notifications');
    if (!data.ok || !data.items.length) return;
    const ids = [];
    data.items.slice().reverse().forEach((item) => {
      if ('Notification' in window && Notification.permission === 'granted') {
        new Notification('JDReader', { body: item.text });
      } else {
        toast(item.text);
      }
      ids.push(item.id);
    });
    await postJSON('/api/notifications/ack', { ids });
  } catch (e) {}
}

/* ---------------- Chrome 状态 ---------------- */
async function checkStatus(force) {
  try {
    const data = await api('/api/status' + (force ? '?refresh=1' : ''));
    $('status').title = data.message || '';
    if (!data.chrome) setStatus('error', 'Chrome 未就绪');
    else if (!data.loggedIn) setStatus('warn', '等待登录');
    else setStatus('ok', 'Chrome 已连接');
  } catch (e) {
    setStatus('error', '服务未就绪');
  }
}

/* ---------------- 事件绑定 ---------------- */
function bindEvents() {
  document.querySelectorAll('.nav-item').forEach((btn) => {
    btn.addEventListener('click', () => switchView(btn.dataset.view, true));
  });
  document.addEventListener('click', (event) => {
    const jump = event.target.closest('[data-goto]');
    if (jump) switchView(jump.dataset.goto, true);
  });
  window.addEventListener('hashchange', () => {
    const name = location.hash.replace('#', '');
    if (TITLES[name] && name !== state.view) switchView(name, false);
  });

  $('status').addEventListener('click', () => checkStatus(true));

  $('fetchBtn').addEventListener('click', onFetch);
  $('urlInput').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.metaKey && !event.ctrlKey) {
      event.preventDefault();
      onFetch();
    }
  });

  ['fetchResult', 'jdDetail'].forEach((id) => {
    $(id).addEventListener('click', (event) => {
      const chip = event.target.closest('.chip[data-copy]');
      if (chip) { copyText(chip.dataset.copy, '关键词'); return; }
      const button = event.target.closest('button[data-action]');
      if (button) handleJobAction(button.dataset.action);
    });
    $(id).addEventListener('change', (event) => {
      const select = event.target.closest('[data-app-stage]');
      if (select) updateStage(select);
    });
  });

  $('jdSearch').addEventListener('input', (event) => {
    const value = event.target.value.trim();
    clearTimeout($('jdSearch')._timer);
    $('jdSearch')._timer = setTimeout(() => {
      state.jdQuery = value;
      state.jdKey = null;
      state.jdActive = null;
      loadJds();
    }, 250);
  });
  $('jdList').addEventListener('click', (event) => {
    const item = event.target.closest('[data-jd]');
    if (item) openJd(item.dataset.jd);
  });
  ['jdCompany', 'jdCity', 'jdSalary'].forEach((id) => {
    $(id).addEventListener('change', () => {
      state.jdCompany = $('jdCompany').value;
      state.jdCity = $('jdCity').value;
      state.jdSalary = $('jdSalary').value;
      state.jdKey = null;
      state.jdActive = null;
      loadJds();
    });
  });
  $('jdFilterReset').addEventListener('click', () => {
    state.jdQuery = '';
    state.jdCompany = '';
    state.jdCity = '';
    state.jdSalary = '';
    $('jdSearch').value = '';
    $('jdCompany').value = '';
    $('jdCity').value = '';
    $('jdSalary').value = '';
    state.jdKey = null;
    state.jdActive = null;
    loadJds();
  });

  document.querySelectorAll('#trackTabs .tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      state.tab = tab.dataset.filter;
      renderTabs();
      renderTrackTable();
    });
  });
  ['sortSel', 'dateSel', 'daysSel'].forEach((id) => {
    $(id).addEventListener('change', () => {
      state.sort = $('sortSel').value;
      state.date = $('dateSel').value;
      state.days = $('daysSel').value;
      renderTrackTable();
    });
  });
  $('filterReset').addEventListener('click', () => {
    state.sort = 'days';
    state.date = 'all';
    state.days = 'all';
    $('sortSel').value = 'days';
    $('dateSel').value = 'all';
    $('daysSel').value = 'all';
    renderTrackTable();
  });
  $('trackBody').addEventListener('click', async (event) => {
    const button = event.target.closest('[data-app-new]');
    if (!button) return;
    const row = state.trackRows.find((item) => item.key === button.dataset.appNew);
    if (!row) return;
    await createApplication({
      conversation_key: row.key,
      company: row.company || '',
      title: row.title || '',
    });
  });
  $('trackBody').addEventListener('change', (event) => {
    const select = event.target.closest('[data-app-stage]');
    if (select) { updateStage(select); return; }
    const check = event.target.closest('.row-check');
    if (!check) return;
    if (check.checked) state.trackSelected.add(check.dataset.key);
    else state.trackSelected.delete(check.dataset.key);
    updateSelectionBar();
  });
  $('trackSelectAll').addEventListener('change', (event) => {
    state.trackSelected.clear();
    if (event.target.checked) state.trackRows.forEach((row) => state.trackSelected.add(row.key));
    renderTrackTable();
  });
  $('markFollowed').addEventListener('click', () => markSelected(true));
  $('unmarkFollowed').addEventListener('click', () => markSelected(false));
  $('saveThresholds').addEventListener('click', saveThresholds);

  $('syncQuick').addEventListener('click', () => sync(false));
  $('syncFull').addEventListener('click', () => sync(true));
  $('exportBtn').addEventListener('click', () => {
    window.location.href = '/api/export.xlsx';
    toast('已开始下载');
  });
  $('autoSync').addEventListener('change', async (event) => {
    if (event.target.checked && 'Notification' in window && Notification.permission === 'default') {
      try { await Notification.requestPermission(); } catch (e) {}
    }
    patchSettings({ auto_sync: event.target.checked ? '1' : '0' },
      event.target.checked ? '已开启自动同步' : '已关闭自动同步');
  });
  $('autoInterval').addEventListener('change', () => {
    patchSettings({ auto_interval: $('autoInterval').value }, '自动同步间隔已更新');
  });
  $('autoPause').addEventListener('click', () => {
    patchSettings({ auto_paused_until: String(Math.floor(Date.now() / 1000) + 3600) }, '已暂停自动同步 1 小时');
  });

  $('ivNew').addEventListener('click', openInterviewModal);
  $('ivSave').addEventListener('click', saveInterview);
  $('ivClose').addEventListener('click', () => $('ivModal').close());
  $('ivCancel').addEventListener('click', () => $('ivModal').close());
  $('ivTableBody').addEventListener('change', (event) => {
    const select = event.target.closest('[data-iv-status]');
    if (select) updateInterviewStatus(select);
  });
  $('ivTableBody').addEventListener('click', (event) => {
    const button = event.target.closest('[data-iv-delete]');
    if (button) askDeleteInterview(Number(button.dataset.ivDelete));
  });
  $('ivConfirmCancel').addEventListener('click', () => {
    state.pendingInterview = null;
    $('ivConfirm').close();
  });
  $('ivConfirmDelete').addEventListener('click', deleteInterview);
}

/* ---------------- 初始化 ---------------- */
function init() {
  bindEvents();
  loadSettings();
  const saved = (() => { try { return localStorage.getItem(VIEW_KEY); } catch (e) { return null; } })();
  const hash = location.hash.replace('#', '');
  switchView(TITLES[hash] ? hash : (TITLES[saved] ? saved : 'fetch'), false);
  loadJdFacets();
  loadJds();
  loadTrack();
  checkStatus();
  pollNotifications();
  setInterval(pollNotifications, 30000);
  setInterval(() => { if (state.view === 'track') loadTrack(); }, 60000);
  $('urlInput').focus();
}

init();
