import {seats, stanceLabels, verdictLabels, discussionRounds, requirementTrail, reportMarkdown} from './insights.js';

const phases = [
  ['S0', '想法提出', 'N01–N03'], ['S1', '多体讨论', 'N04–N11'],
  ['S2', '建设方案', 'N12'], ['S3', '多方评价', 'N13'],
  ['S4', '需求规格', 'N14'], ['S5', '需求签收', 'N15'], ['DEV', '实现与交付', 'DEV'],
];

const views = {
  workflow: '工作流', discussion: '群体讨论', trace: '运行记录', delivery: '需求与交付',
};

const statusLabels = {
  ready: '待推进', running: '进行中', waiting_human: '可确认或交给 AI', blocked: '待处理',
  paused: '已暂停', completed: '已完成', failed: '失败', cancelled: '已取消',
  pending: '未开始', planned: '未开始', current: '进行中', active: '进行中',
  done: '已完成', success: '已完成', passed: '通过', open: '待处理', resolved: '已处理',
  submitted: '已提交', sealed: '已封存', skipped: '已跳过', deferred: '待验证', not_started: '未开始',
};

const nodeTitles = {
  N01: '整理想法', N02: '定题确认', N03: '派单与简报冻结', N04: '独立提案',
  N05: '观点归类', N06: '交叉质询', N07: '反例与风险', N08: '分歧分流',
  N09: '价值取舍', N10: '归纳候选方向', N11: '收敛门禁', N12: '编写建设方案',
  N13: '方案评价', N14: '形成需求规格', N15: '最终需求签收', 'DEV-C': '编码',
  'DEV-T': '测试', 'DEV-R': '评审', 'DEV-A': '交付验收',
};

const roleNames = {
  product: '产品 Agent', user: '用户 Agent', tech: '技术 Agent', technical: '技术 Agent',
  technology: '技术 Agent',
  challenger: '质疑 Agent', recorder: '记录 Agent', organizer: '编排 Agent', host: '主持人',
  coding: '编码 Agent', testing: '测试 Agent', review: '评审 Agent', reviewer: '评审 Agent',
  evidence: '证据 Agent', evaluation: '评价 Agent', requirements: '需求 Agent',
};

const actions = {
  advance: '只推进下一步', approve: '确认当前事项', return: '退回修订',
  run_guided: '推进到下一次确认', run_auto: '交给 AI 自动推进', delegate: '这一步交给 AI',
  resume_automation: '从断点继续',
  pause_after_step: '本步结束后暂停',
  select_candidate: '选择方案', edit_requirement: '保存草案修改',
  resolve_objection: '提交异议处置', pause: '暂停运行', resume: '继续运行', retry: '重新尝试', cancel: '结束运行',
  reject: '拒绝通过', request_changes: '请求修订', deliver: '确认交付',
};

const state = {
  info: null, runs: [], run: null, replay: null, selectedEvent: null, eventFilter: 'all',
  traceStage: 'all', traceQuery: '', traceLimit: 30, seat: 'product', discussionRound: null,
  view: 'workflow', busy: false, loaded: false, error: '', action: null, actionVersion: null, toastTimer: null,
};
const backgroundActions = new Set(['run_auto', 'run_guided', 'resume_automation']);

const root = document.querySelector('#main');
const navigation = document.querySelector('#navigation');
const runList = document.querySelector('#run-list');
const newRunDialog = document.querySelector('#new-run');
const actionDialog = document.querySelector('#action-dialog');
const actionForm = document.querySelector('#action-form');
const localTime = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' });
const number = new Intl.NumberFormat('zh-CN');

const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
})[char]);

function array(value) { return Array.isArray(value) ? value : []; }
function statusText(status) { return statusLabels[status] || String(status || '—'); }
function phaseName(stage) { return phases.find(([id]) => id === stage)?.[1] || stage || '—'; }
function nodeName(node) { return nodeTitles[node] || node || '—'; }
function roleName(role) { return roleNames[role] || role || '未标记角色'; }
const tierNames = { economy: '轻量模型', balanced: '常规模型', strong: '推理模型' };
const difficultyNames = { low: '简单', medium: '中等', high: '复杂' };
function date(value) {
  if (!value) return '—';
  const time = new Date(value);
  return Number.isNaN(time.getTime()) ? String(value) : localTime.format(time);
}

function statusTone(status) {
  if (['done', 'completed', 'success', 'passed', 'resolved', 'submitted'].includes(status)) return 'good';
  if (['waiting_human', 'blocked', 'paused', 'open'].includes(status)) return 'warn';
  if (['failed', 'cancelled'].includes(status)) return 'bad';
  return ['running', 'current', 'active'].includes(status) ? 'info' : '';
}

function badge(content, tone = '') { return `<span class="badge ${tone}">${escape(content)}</span>`; }
function statusBadge(status) { return badge(statusText(status), statusTone(status)); }
function runStatusBadge(run) {
  if (run.pause_requested) return badge('正在收尾', 'warn');
  return run.automatic_active ? badge('后台执行中', 'info') : statusBadge(run.status);
}
function blank(message) { return `<div class="empty"><p>${escape(message)}</p></div>`; }
function panel(title, body, suffix = '') {
  return `<section class="panel"><header class="panel-head"><h2>${escape(title)}</h2>${suffix}</header>${body}</section>`;
}
function details(entries) {
  return `<dl class="detail-grid">${entries.map(([label, value]) => `<dt>${escape(label)}</dt><dd>${escape(value ?? '—')}</dd>`).join('')}</dl>`;
}
function structured(value) { return `<pre>${escape(JSON.stringify(value, null, 2))}</pre>`; }
function showObject(value) {
  if (typeof value === 'string') return `<p class="artifact-content">${escape(value)}</p>`;
  return value === undefined || value === null ? blank('暂无内容。') : structured(value);
}

function eventDetails(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return showObject(value);
  return `<dl class="detail-grid">${Object.entries(value).map(([key, field]) => {
    if (field && typeof field === 'object') return `<dt>${escape(key)}</dt><dd>${structured(field)}</dd>`;
    return `<dt>${escape(key)}</dt><dd>${escape(field ?? '—')}</dd>`;
  }).join('')}</dl>`;
}

function actionSet(run) {
  return new Set(array(run?.allowed_actions).map(action => typeof action === 'string' ? action : action?.action));
}

function unwrap(payload) { return payload?.run || payload; }
function apiRun(id) { return `/api/runs/${encodeURIComponent(id)}`; }

async function api(path, options = {}) {
  const response = await fetch(path, { cache: 'no-store', ...options, headers: {
    Accept: 'application/json', ...(options.body && { 'Content-Type': 'application/json' }), ...options.headers,
  } });
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const message = payload?.error?.message || payload?.message || `请求未完成（HTTP ${response.status}）`;
    throw Object.assign(new Error(message), { status: response.status, code: payload?.error?.code });
  }
  if (payload === null) throw new Error('服务没有返回可读取的记录。');
  return payload;
}

function toast(message) {
  const box = document.querySelector('#toast');
  box.textContent = message;
  box.hidden = false;
  window.clearTimeout(state.toastTimer);
  state.toastTimer = window.setTimeout(() => { box.hidden = true; }, 3800);
}

function readView() {
  const value = window.location.hash.slice(1);
  return Object.hasOwn(views, value) ? value : 'workflow';
}

function switchView(name) {
  if (!Object.hasOwn(views, name)) return;
  state.view = name;
  if (window.location.hash !== `#${name}`) window.history.replaceState(null, '', `#${name}`);
  render();
  root.focus({ preventScroll: true });
  window.scrollTo({ top: 0, behavior: 'instant' });
}

function syncRun(run) {
  if (state.run?.id !== run.id) {
    Object.assign(state, {traceStage:'all', traceQuery:'', traceLimit:30, eventFilter:'all', selectedEvent:null,
      seat:'product', discussionRound:null});
  }
  if (state.run?.id === run.id && state.run.version > run.version) return;
  state.run = run;
  window.sessionStorage.setItem('workflow-run', run.id);
  const existing = state.runs.findIndex(item => item.id === run.id);
  if (existing >= 0) state.runs.splice(existing, 1, run);
  else state.runs.unshift(run);
  state.runs.sort((a, b) => String(b.updated_at || b.created_at || '').localeCompare(String(a.updated_at || a.created_at || '')));
  observeActiveRun();
}

let refreshTimer;
let observationGeneration = 0;
function observeActiveRun() {
  window.clearTimeout(refreshTimer);
  const generation = ++observationGeneration;
  const current = state.run;
  if (state.busy || !current) return;
  const active = current.automatic_active || current.status === 'running';
  refreshTimer = window.setTimeout(async () => {
    try {
      const path = active ? apiRun(current.id) : '/api/runs';
      const snapshot = await api(path);
      if (generation !== observationGeneration || state.busy) return;
      if (!active) {
        state.runs = array(snapshot.runs);
        renderSide();
        const summary = state.runs.find(run => run.id === current.id);
        if (!summary || summary.version <= current.version) { observeActiveRun(); return; }
      }
      const fresh = active ? unwrap(snapshot) : unwrap(await api(apiRun(current.id)));
      if (generation !== observationGeneration || state.busy) return;
      if (fresh.version > current.version || Boolean(fresh.pause_requested) !== Boolean(current.pause_requested)) {
        syncRun(fresh);
        if (!state.replay) renderLive();
      } else observeActiveRun();
    } catch {
      if (generation === observationGeneration) observeActiveRun();
    }
  }, document.hidden ? 5000 : active ? 950 : 4500);
}
document.addEventListener('visibilitychange', observeActiveRun);

function showProvider() {
  const label = document.querySelector('#provider-label');
  const provider = state.info?.provider;
  const name = typeof provider === 'string' ? provider : provider?.name || provider?.id;
  label.classList.toggle('offline', !name && state.loaded);
  const text = /mock|simulat|demo/i.test(name || '') ? '模拟模式' : name ? name : state.loaded ? '服务未连接' : '连接中';
  label.innerHTML = `<i aria-hidden="true"></i>${escape(text)}`;
}

function renderSide() {
  for (const button of navigation.querySelectorAll('button[data-view]')) {
    if (button.dataset.view === state.view) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  const query = document.querySelector('#run-search').value.trim().toLocaleLowerCase();
  const matches = query ? state.runs.filter(run => [run.title, run.id].some(v => String(v || '').toLocaleLowerCase().includes(query))) : state.runs.slice(0, 40);
  const focusedRun = runList.contains(document.activeElement) ? document.activeElement.dataset.run : null;
  runList.innerHTML = matches.length ? matches.map(run => {
    const current = run.id === state.run?.id;
    const running = run.automatic_active || run.status === 'running';
    const tone = statusTone(run.status);
    return `<button class="run-entry" data-run="${escape(run.id)}" aria-current="${current}" title="${escape(run.title || run.id)}" ${state.busy ? 'disabled' : ''}>`
      + `<span class="entry-dot ${running ? 'entry-active' : tone === 'good' ? 'completed' : tone === 'warn' ? 'waiting_human' : tone === 'bad' ? 'failed' : ''}" aria-hidden="true"></span>`
      + `<span class="entry-title">${escape(run.title || run.id)}</span>${running ? '<small class="entry-live">执行中</small>' : ''}</button>`;
  }).join('') : `<p class="sidebar-empty">${query ? '没有匹配的运行' : state.loaded ? '暂无运行' : '正在读取运行记录'}</p>`;
  if (focusedRun) runList.querySelector(`[data-run="${CSS.escape(focusedRun)}"]`)?.focus({preventScroll:true});
  document.querySelector('#breadcrumb').textContent = views[state.view];
  showProvider();
}

function runTitle(run, title = run.title || '工作流总览') {
  return `<header class="title-bar"><div><div class="eyebrow">${state.view === 'workflow' ? '运行概览' : escape(run.title || '当前运行')}</div><h1>${escape(title)}</h1></div>`
    + `<div class="title-meta">${runStatusBadge(run)}${badge(`快照 v${run.version ?? '—'}`)}</div></header>`;
}

function createOptions() {
  return '<label>需求怎么来<select name="input_mode"><option value="assisted">AI 讨论后给我几个方案</option><option value="own">我已经写好自己的需求</option></select></label>'
    + '<label>想法或需求 <span data-idea-hint>选填</span><textarea name="idea" rows="4" maxlength="5000" placeholder="有大概想法就写一句。留空时，AI 会先提一个议题。"></textarea></label>'
    + '<label>我想怎么参与<select name="participation"><option value="guided">AI 先推进，到选方案或定稿时让我决定</option><option value="auto">交给 AI 自动推进</option><option value="manual">我想逐步查看和推进</option></select></label>';
}

function runForm() {
  return `<form class="start-form" data-create-form><label>运行名称 <span>选填</span><input name="title" maxlength="100" placeholder="为本次工作取个名称"></label>`
    + createOptions()
    + `<p class="form-error" data-form-error role="alert" hidden></p><footer><button class="button" type="submit" ${state.busy ? 'disabled' : ''}>${state.busy ? '正在创建…' : '创建运行 ↗'}</button></footer></form>`;
}

function home() {
  const plan = `<ul class="list-lines">${phases.map(([id, label, nodes]) => `<li><span class="id">${id}</span><strong>${label}</strong><span class="phase-label">${nodes}</span></li>`).join('')}</ul>`;
  return `<section class="hero"><div class="hero-copy"><p class="eyebrow">多智能体软件工程</p><h1>从想法到交付</h1>`
    + '<p>把想法交给工作台。从多角色独立提案、分歧处理到需求签收，沿每一次变更回查依据。</p>'
    + '<button class="button button-accent" data-start-focus type="button">录入需求 <span aria-hidden="true">↘</span></button></div>'
    + '<div class="orbit" aria-hidden="true"><i class="orbit-dot dot-a"></i><i class="orbit-dot dot-b"></i><i class="orbit-dot dot-c"></i><i class="orbit-dot dot-d"></i>'
    + '<span class="orbit-label one">独立提案</span><span class="orbit-label two">分歧收敛</span><span class="orbit-label three">需求签收</span></div></section>'
    + `<div class="entry-grid">${panel('开始一条工作流', runForm())}${panel('流程结构', plan)}</div>`;
}

function allPhaseCards(run) {
  const known = new Map(array(run.phases).map(phase => [phase.id, phase]));
  return `<section class="phase-panel panel" aria-label="阶段轨迹"><header class="panel-head"><h2>阶段轨迹</h2>${badge(`${phaseName(run.stage)} · ${run.node || '—'}`, 'info')}</header><div class="phase-rail">${phases.map(([id, label, nodes]) => {
    const record = known.get(id);
    const current = id === run.stage;
    const done = ['done','completed','passed','complete','success'].includes(record?.status);
    return `<button type="button" class="phase-card ${current ? 'current' : done ? 'done' : ''}" data-trace-stage="${id}" title="查看本阶段的运行记录" ${current ? 'aria-current="step"' : ''}>`
      + `<span class="phase-id">${id} · ${nodes}</span><strong>${escape(record?.label || label)}</strong><small>${escape(current ? statusText(run.status) : done ? '已通过' : record?.status ? statusText(record.status) : '未开始')} ↗</small></button>`;
  }).join('')}</div></section>`;
}

function waitingBox(run) {
  if (run.automatic_active) return '';
  if (run.resume_mode) return `<div class="status-note warn"><strong>进度已保存，可从${escape(nodeName(run.node))}继续</strong>${escape(run.error || '')} ${run.resume_mode === 'guided' ? '继续后会在下一次选方案或需求确认时停下。' : '继续后会按原来的自动模式推进。'}</div>`;
  if (run.waiting) return `<div class="status-note warn"><strong>${escape(run.waiting.title || '可以查看并决定')}</strong>${escape(run.waiting.description || '')}</div>`;
  if (run.status === 'blocked' && run.feasibility) return '<div class="status-note warn">交付检查发现缺口。可以退回修订，并在「需求与交付」查看原因。</div>';
  if (run.status === 'blocked') return '<div class="status-note warn">当前还有待处理条件。详情见群体讨论或需求与交付页，必要时可退回修订。</div>';
  if (run.status === 'failed') return `<div class="status-note bad">${escape(run.error || '当前步骤执行失败。')} 可在运行记录查看尝试详情。</div>`;
  if (run.status === 'paused') return '<div class="status-note">工作流已暂停。继续后从当前节点推进。</div>';
  if (run.status === 'completed') return '<div class="status-note">工作流已完成。确认记录与产物可在需求与交付页查看。</div>';
  return '';
}

function actionButtons(run) {
  if (state.replay || run.replay) return '';
  const allowed = [...actionSet(run)].filter(key => !['edit_requirement', 'pause_after_step', 'resume_automation', 'resume'].includes(key) && Object.hasOwn(actions, key));
  if (!allowed.length) return '';
  return `<div class="action-row">${allowed.map(action => {
    const tone = ['advance','approve','resume','retry','run_guided'].includes(action) ? '' : ['cancel','reject'].includes(action) ? 'button-danger' : 'button-secondary';
    let label = actions[action];
    if (action === 'delegate' && run.waiting?.id === 'CHOICE') label = '采用 AI 推荐';
    if (action === 'approve' && run.node === 'N15') label = '签收这版需求';
    return `<button class="button ${tone}" data-action="${action}" type="button" ${state.busy ? 'disabled' : ''}>${escape(state.busy && action === state.action ? '处理中…' : label)}</button>`;
  }).join('')}</div>`;
}

function runtimeStrip(run) {
  if (run.replay || !(run.automatic_active || run.status === 'running' || run.status === 'paused' || run.resume_mode)) return '';
  const active = run.automatic_active || run.status === 'running';
  const mode = active ? run.automation_mode : run.resume_mode;
  const modeText = mode === 'guided' ? '在下一次选择或签收时停下' : mode === 'auto' ? '自动推进' : '单步控制';
  const status = run.pause_requested ? '正在收尾' : run.automatic_active ? '后台执行中'
    : run.status === 'running' ? '当前节点执行中' : run.status === 'paused' ? '已暂停' : '可从断点继续';
  const action = ['pause_after_step', 'resume_automation', 'resume'].find(key => actionSet(run).has(key));
  const detail = run.pause_requested ? '等待当前节点完成，随后保存进度。' : `${phaseName(run.stage)} · ${run.node_label || nodeName(run.node)} · ${modeText}`;
  return `<section class="runtime-strip ${active ? 'is-active' : 'is-held'}" aria-label="执行控制"><div class="runtime-copy"><span class="runtime-indicator" aria-hidden="true"></span><div><strong>${status}</strong><p>${escape(detail)}</p></div></div>`
    + `<div class="runtime-actions">${state.view === 'trace' ? '' : '<button type="button" class="text-button" data-go="trace">看运行记录 ↗</button>'}${action ? `<button type="button" class="button button-small${active ? ' button-secondary' : ''}" data-runtime-action="${action}" ${state.busy ? 'disabled' : ''}>${actions[action]}</button>` : ''}</div></section>`;
}

function candidatePanel(run) {
  const candidates = array(run.candidates);
  if (!candidates.length || run.input_mode !== 'assisted') return '';
  const canChoose = run.status === 'waiting_human' && run.waiting?.id === 'CHOICE' && !state.replay && !run.replay && !run.automatic_active;
  const proposed = new Map(array(run.proposals).map(p => [p.id, p]));
  const recommended = candidates.find(c => c.id === run.recommended_candidate_id);
  const row = (label, cell) => `<tr><th scope="row">${label}</th>${candidates.map(c => `<td>${cell(c)}</td>`).join('')}</tr>`;
  const table = `<div class="compare-scroll" role="region" aria-label="候选方案横向比较" tabindex="0"><table class="compare-table"><thead><tr><th scope="col">比较项目</th>${candidates.map(c => `<th scope="col"><strong>${escape(c.title || c.id)}</strong><div class="row-meta">${c.id === run.selected_candidate_id ? badge('已选方案', 'good') : ''}${c.id === run.recommended_candidate_id ? badge('AI 推荐', 'info') : ''}</div></th>`).join('')}</tr></thead><tbody>`
    + row('能解决什么', c => escape(c.summary))
    + row('需要取舍', c => escape(c.tradeoff || '暂无已记录的取舍'))
    + row('提案依据', c => array(c.sources).map(id => {
      const p = proposed.get(id);
      return p ? `<details class="compare-source" data-fold="option-${escape(c.id)}-${escape(id)}"><summary>${escape(roleName(p.role))} · ${escape(id)}</summary><p>${escape(p.title)}</p><p>${escape(p.rationale || p.summary)}</p></details>` : escape(id);
    }).join('') || '来源未记录')
    + (canChoose ? row('我的选择', c => `<button type="button" class="button button-secondary" data-candidate="${escape(c.id)}" ${state.busy ? 'disabled' : ''}>选这个方案</button>`) : '')
    + '</tbody></table></div>';
  return panel('候选方案对比', table + (recommended && run.recommendation_reason ? `<p class="recommendation-note"><strong>AI 推荐《${escape(recommended.title)}》</strong> ${escape(run.recommendation_reason)}</p>` : ''), badge(`${candidates.length} 个方向`));
}

function specLineage(run, spec) {
  const byId = new Map(array(run.artifacts).filter(a => a.kind === 'specification').map(a => [a.id, a]));
  const chain = [];
  for (let current = spec; current;) {
    chain.push(current);
    const previous = byId.get(current.content.previous_spec_id);
    if (!previous || previous.version >= current.version) break;
    current = previous;
  }
  return chain;
}

function changeHistory(run, spec, rowId) {
  const history = [];
  const chain = specLineage(run, spec);
  for (let i = 0; i + 1 < chain.length; i++) {
    const current = chain[i], previous = chain[i + 1];
    if (current.content.edited_requirement_id === rowId) {
      const before = previous.content.requirements.find(r => r.id === rowId);
      const after = current.content.requirements.find(r => r.id === rowId);
      if (before && after) history.push({from:previous.id, to:current.id, before, after});
    }
  }
  return history;
}

function revisionDetails(run, spec, rowId) {
  const changes = changeHistory(run, spec, rowId);
  if (!changes.length) return '';
  const fields = [['title','需求描述'], ['acceptance','验收条件']];
  return `<details class="revision-log" data-fold="changes-${escape(spec.id)}-${escape(rowId)}"><summary>查看 ${changes.length} 次修改</summary>${changes.map(c => `<div><small>${escape(c.from)} → ${escape(c.to)}</small>${fields.filter(([key]) => c.before[key] !== c.after[key]).map(([key,label]) => `<h4>${label}</h4><div class="revision-pair"><p><b>修改前</b>${escape(c.before[key])}</p><p><b>修改后</b>${escape(c.after[key])}</p></div>`).join('')}</div>`).join('')}</details>`;
}

function signoffPanel(run) {
  if (run.node !== 'N15') return '';
  const spec = array(run.artifacts).findLast(a => a.kind === 'specification');
  if (!spec) return '';
  const editable = actionSet(run).has('edit_requirement') && !run.replay && !state.busy;
  const rows = array(spec.content.requirements).map(row => `<li><div class="row-meta">${badge(row.id)}<small>来源 ${escape(row.source_id)}</small></div><h3>${escape(row.title)}</h3><p><strong>验收条件</strong> ${escape(row.acceptance)}</p>${revisionDetails(run,spec,row.id)}${editable ? `<button type="button" class="text-button" data-edit-row="${escape(row.id)}">修改这条需求</button>` : ''}</li>`).join('');
  return panel('签收前核对', `<ul class="signoff-list">${rows}</ul>${waitingBox(run)}${actionButtons(run)}`, badge(`草案 ${spec.id}`));
}

function modelTiers() {
  const tiers = state.info?.model_tiers;
  const entries = Array.isArray(tiers) ? tiers.map((item, index) => [item?.tier || item?.id || String(index + 1), item]) : Object.entries(tiers || {});
  if (!entries.length) return '';
  return `<div class="model-list section-gap">${entries.map(([tier, item]) => {
    const model = typeof item === 'string' ? item : item?.model || item?.id || item?.name || '—';
    return `<div class="model-item"><small>${escape(tierNames[tier] || tier)}</small><strong>${escape(model)}</strong></div>`;
  }).join('')}</div>`;
}

function usagePanel(run) {
  const usage = run.usage || {};
  const tokens = usage.total_tokens ?? (usage.input_tokens == null && usage.output_tokens == null ? null : Number(usage.input_tokens || 0) + Number(usage.output_tokens || 0));
  const estimate = usage.estimated_cost_usd;
  const metric = (label, value) => `<div class="metric"><small>${escape(label)}</small><strong>${escape(value)}</strong></div>`;
  return panel('开销与模型', `<div class="metrics">${metric('模型调用', usage.calls == null ? '—' : number.format(usage.calls))}${metric('总 Token', tokens == null ? '—' : number.format(tokens))}${metric('输入 / 输出', usage.input_tokens == null && usage.output_tokens == null ? '—' : `${number.format(usage.input_tokens || 0)} / ${number.format(usage.output_tokens || 0)}`)}${metric('费用估算', estimate == null ? '—' : `$${Number(estimate).toFixed(4)}`)}</div>`
    + modelTiers());
}

function newestEvents(run, count) { return [...array(run.events)].sort((a,b) => Number(b.seq) - Number(a.seq)).slice(0, count); }

function workPlan(run) {
  const tasks = array(run.work_plan);
  if (!tasks.length) return panel('任务拆解与编排', blank('完成议题整理后显示任务、前置关系和模型分层。'));
  const historyQuery = state.replay ? `?seq=${encodeURIComponent(state.replay.seq)}` : '';
  const exportLink = `<a class="text-button" href="${apiRun(run.id)}/workflow${historyQuery}" download="workflow.json">导出工作流 ↓</a>`;
  const taskCards = tasks.map(task => {
    const dependencies = array(task.depends_on);
    const model = state.info?.model_tiers?.[task.tier];
    return `<li class="task-card"><div class="row-meta">${badge(task.id)}${badge(difficultyNames[task.difficulty] || task.difficulty || '待估难度', task.difficulty === 'high' ? 'warn' : '')}</div>`
      + `<h3>${escape(task.title || task.id)}</h3><p>${escape(roleName(task.role))} · ${escape(tierNames[task.tier] || task.tier || '待路由')}${typeof model === 'string' ? ` · ${escape(model)}` : ''}</p>`
      + `<div class="task-dependencies"><span>前置任务</span>${dependencies.length ? dependencies.map(id => badge(id, 'info')).join('') : '<span>可独立开始</span>'}</div></li>`;
  }).join('');
  return panel('任务拆解与编排', `<ol class="task-grid">${taskCards}</ol>`, exportLink);
}

function runOverview(run) {
  const recent = newestEvents(run, 5);
  const attempts = [...array(run.attempts)].reverse().slice(0, 5);
  const spec = array(run.artifacts).findLast(a => ['baseline','specification'].includes(a.kind));
  const stats = [
    ['discussion', '公开提案', array(run.proposals).length, '份'],
    ['trace', '运行事件', array(run.events).length, '条'],
    ['delivery', spec?.kind === 'baseline' ? '已签收需求' : '草案需求', array(spec?.content.requirements).length, '条'],
  ];
  const overview = `<section class="run-cover"><header><div class="cover-caption">${escape(phaseName(run.stage))} <span>／</span> ${escape(run.node)}</div>
    <h1>${escape(run.title || '工作流总览')}</h1><div class="cover-meta">${runStatusBadge(run)}<span>快照 v${escape(run.version)} · ${escape(date(run.updated_at))}</span></div></header>
    <div class="cover-stats">${stats.map(([view,label,value,unit]) => `<button type="button" data-go="${view}"><span>${label} ↗</span><strong>${number.format(value)} <small>${unit}</small></strong></button>`).join('')}</div></section>`;
  return overview + allPhaseCards(run)
    + (run.waiting?.id === 'CHOICE' ? candidatePanel(run) : '') + signoffPanel(run)
    + `<div class="run-grid"><div class="stack">${panel('当前执行', details([['阶段', phaseName(run.stage)], ['节点', `${run.node || ''} ${run.node_label || nodeName(run.node)}`], ['运行编号', run.id], ['更新时间', date(run.updated_at)]]) + (run.node === 'N15' ? '' : waitingBox(run) + actionButtons(run)))}`
    + (run.waiting?.id === 'CHOICE' ? '' : candidatePanel(run)) + workPlan(run)
    + `${panel('输入需求', `<p class="idea">${escape(run.idea || '暂无需求文本。')}</p>`)}`
    + `${panel('最近事件', recent.length ? `<ul class="run-logs">${recent.map(e => `<li><div><strong>${escape(e.title || e.type)}</strong><small>${escape(date(e.timestamp))}</small></div><small>${escape(e.node || e.stage || '运行')}</small></li>`).join('')}</ul>` : blank('暂无执行事件。'), '<button class="text-button" data-go="trace" type="button">打开运行记录 ↗</button>')}</div>`
    + `<aside class="stack">${usagePanel(run)}${panel('执行尝试', attempts.length ? `<ul class="run-logs">${attempts.map(attempt => `<li><div><strong>${escape(roleName(attempt.role))}</strong>${statusBadge(attempt.status)}</div><small>${escape(attempt.node || '')}${attempt.model ? ` · ${escape(attempt.model)}` : ''}</small></li>`).join('')}</ul>` : blank('模型及工具启动后显示尝试。'))}</aside></div>`;
}

function currentAttempt(run, seat, kind) {
  const events = array(run.events);
  const start = events.findLast(e => e.type === 'node.started' && e.node === run.node);
  if (!start) return null;
  const dispatched = events.findLast(e => e.seq > start.seq && e.node === run.node
    && ['agent.started', 'agent.reused'].includes(e.type) && e.details?.role === seat && e.details?.kind === kind);
  if (dispatched?.type === 'agent.reused') return 'reused';
  return array(run.attempts).find(a => a.id === dispatched?.details.attempt_id)?.status || null;
}

function gateList(gates) {
  if (!gates.length) return blank('门禁计算后显示逐项结果与依据。');
  return gates.slice().reverse().map(gate => {
    const title = `${gate.id || '门禁'}${gate.node ? ` · ${gate.node}` : ''}`;
    return `<details class="artifact" ${gate === gates.at(-1) ? 'open' : ''}><summary>${escape(title)} ${gate.passed === true ? badge('通过', 'good') : gate.passed === false ? badge('未通过', 'warn') : badge('待检查')}</summary>`
      + (gate.min_support ? details([['赞同', `${gate.support_count} 席`], ['有条件赞同', `${gate.conditional_count} 席`], ['通过所需', `${gate.min_support} / ${gate.seat_count} 席`]]) :
        gate.seat_count ? details([['历史赞同', `${gate.support_count} / ${gate.seat_count} 席`]]) : '')
      + `<ul class="check-list">${array(gate.checks).map(check => `<li><span>${escape(check.label || check.name || '检查项')}</span>${badge(check.passed === true ? '通过' : check.passed === false ? '未通过' : '待核验', check.passed === true ? 'good' : check.passed === false ? 'warn' : '')}</li>`).join('')}</ul></details>`;
  }).join('');
}

function discussionStudio(run) {
  const rounds = discussionRounds(run);
  const selected = rounds.find(r => r.round === state.discussionRound) || rounds.at(-1);
  const role = seats.find(s => s.role === state.seat) || seats[0];
  const proposals = array(run.proposals);
  const proposal = proposals.find(p => p.role === role.role);
  const vote = selected.stances.find(s => s.role === role.role);
  const eligible = selected.stances.filter(s => ['support', 'conditional'].includes(s.stance)).length;
  const objections = selected.objections.filter(o => o.role === role.role && o.round === selected.round);
  const claims = array(run.claims).filter(c => proposal && array(c.source_ids).includes(proposal.id));
  let directions = array(run.candidates).length;
  if (selected.round !== run.round && selected.version) {
    const artifacts = array(run.artifacts).filter(a => a.version <= selected.version);
    const currentBrief = artifacts.findLastIndex(a => a.kind === 'brief_baseline');
    directions = array(artifacts.slice(currentBrief + 1).findLast(a => a.kind === 'candidates')?.content.candidates).length;
  }
  const roundPicker = rounds.length > 1
    ? `<label class="round-picker">立场轮次 <select data-discussion-round>${rounds.map(r => `<option value="${r.round}" ${r.round === selected.round ? 'selected' : ''}>第 ${r.round} 轮</option>`).join('')}</select></label>`
    : `<span class="studio-round">第 ${escape(selected.round)} 轮</span>`;
  const seatButtons = seats.map(s => {
    const position = selected.stances.find(p => p.role === s.role);
    const draft = proposals.find(p => p.role === s.role);
    const absentFromProposal = array(run.events).some(e => e.type === 'agent.degraded' && e.details?.kind === 'proposal'
      && e.details?.role === s.role && e.seq > (run.artifacts?.findLast(a => a.kind === 'brief_baseline')?.version || 0));
    const live = selected.round === run.round && run.status === 'running' && ['N04', 'N06'].includes(run.node)
      ? currentAttempt(run, s.role, run.node === 'N04' ? 'proposal' : 'critique') : null;
    const liveLabels = {running: '模型处理中', completed: '已提交 · 等待汇总', reused: '已复用 · 等待汇总', failed: '本次调用失败'};
    const label = liveLabels[live] || (position ? stanceLabels[position.stance] : selected.stances.length ? '本轮未表态'
      : draft ? '已公开提案' : absentFromProposal ? '提案席缺席' : '提案待公开');
    return `<button class="seat-card ${s.role}" type="button" data-seat="${s.role}" aria-pressed="${s.role === role.role}"><span class="seat-mark" aria-hidden="true">${s.mark}</span><strong>${s.label}</strong><small>${escape(label)}</small></button>`;
  }).join('');
  const note = (label, value) => value ? `<div class="seat-note"><dt>${label}</dt><dd>${escape(value)}</dd></div>` : '';
  return `<section class="studio" aria-label="四席讨论台"><div class="studio-top"><div class="studio-heading"><h2>四席讨论台</h2>${roundPicker}</div>
    <div class="consensus"><span>${selected.stances.length ? '赞同或有条件赞同' : '等待席位表态'}</span><strong>${selected.stances.length ? eligible : '—'}<small> / ${seats.length} 席</small></strong></div></div>
    <div class="studio-graph"><div class="flow-end"><span>议题简报</span></div><div class="studio-seats" role="group" aria-label="按角色查看讨论">${seatButtons}</div><div class="flow-end"><span>${array(run.claims).length ? `${array(run.claims).length} 条归纳观点 · ${directions ? `${directions} 个候选方向` : '方案待收敛'}` : '等待观点汇总'}</span></div></div>
    <div class="seat-detail" aria-label="${role.label}讨论详情"><div class="seat-story">
      <div class="row-meta"><span class="seat-byline">${role.label}</span>${proposal ? badge(proposal.id) : ''}</div>
      <h3>${escape(proposal?.title || '等待独立提案公开')}</h3>
      ${proposal ? `<p>${escape(proposal.summary)}</p>` : '<p>各席独立提交，汇合后在这里公开。</p>'}
      <dl>${note('提案依据', proposal?.rationale)}${note('风险', proposal?.risk)}</dl></div>
      <div class="seat-reading"><h4>第 ${selected.round} 轮立场</h4>${vote ? badge(stanceLabels[vote.stance], vote.stance === 'support' ? 'good' : 'warn') : badge('暂无表态')}
      ${vote ? `<p>${escape(vote.rationale)}</p>` : ''}${selected.version && !run.replay ? `<button type="button" class="text-button" data-replay="${escape(selected.version)}" ${state.busy ? 'disabled' : ''}>回看该轮发布时的快照 ↗</button>` : ''}
      ${objections.map(o => `<p class="seat-objection"><strong>${escape(o.id)} · 本轮异议</strong><br>${escape(o.summary)}</p>`).join('')}
      ${claims.length ? `<details class="seat-claims" data-fold="seat-${role.role}-claims"><summary>关联观点 · ${claims.length}</summary>${claims.map(c => `<p><b>${escape(c.id)}</b> ${escape(c.text)}</p>`).join('')}</details>` : ''}</div></div></section>`;
}

function runDiscussion(run) {
  const claims = array(run.claims);
  const objections = array(run.objections);
  const gates = array(run.gates).filter(gate => gate.id === 'G1' || gate.node === 'N11');
  const canResolve = actionSet(run).has('resolve_objection') && !state.replay;
  return runTitle(run, '群体讨论') + discussionStudio(run)
    + `<div class="run-grid"><div class="stack">${candidatePanel(run)}`
    + `${panel('观点与证据', claims.length ? `<ul class="body-list">${claims.map(claim => `<li><div class="row-meta">${badge(claim.id)}</div><strong>${escape(claim.text || claim.summary || '观点')}</strong>${array(claim.source_ids).length ? `<p class="muted-text">来源 ${escape(claim.source_ids.join('、'))}</p>` : ''}</li>`).join('')}</ul>` : blank('记录 Agent 归类后显示观点及其提案出处。'))}`
    + `${panel('异议与分流', objections.length ? `<ul class="body-list">${objections.map(item => `<li><div class="row-meta">${badge(item.id)}${badge(({ fact:'事实', value:'价值', tradeoff:'权衡' })[item.type] || item.type || '异议')}${statusBadge(item.status)}${item.blocking && item.status === 'open' ? badge('阻塞', 'warn') : ''}</div>`
      + `<strong>${escape(item.summary || '待处理异议')}</strong>${item.claim_id ? `<p class="muted-text">关联观点 ${escape(item.claim_id)}</p>` : ''}${item.resolution ? `<p class="artifact-content">${escape(item.resolution)}</p>` : ''}${canResolve && resolvable(item) ? `<button class="text-button" data-action="resolve_objection" data-objection="${escape(item.id)}" type="button" ${state.busy ? 'disabled' : ''}>处理这条异议 ↗</button>` : ''}</li>`).join('')}</ul>` : blank('暂无已登记的异议。'))}</div>`
    + `<aside class="stack">${panel('收敛决定', gateList(gates) + (run.stage === 'S1' ? waitingBox(run) + actionButtons(run) : ''), '<button type="button" class="text-button" data-trace-stage="S1">讨论记录 ↗</button>')}</aside></div>`;
}

function eventKind(event) {
  const type = String(event.type || '').toLowerCase();
  if (/gate/.test(type)) return 'gate';
  if (/human|decision|confirm|objection|approve/.test(type)) return 'human';
  if (event.stage === 'DEV' || /^DEV/.test(event.node || '')) return 'implementation';
  if (/agent|model|attempt|claim|stance|proposal/.test(type)) return 'agent';
  return 'flow';
}

function runTrace(run) {
  const labels = { all: '全部', flow: '流程', agent: 'Agent', gate: '门禁', human: '人工与分歧', implementation: '实现' };
  const events = newestEvents(run, Infinity);
  const query = state.traceQuery.trim().toLocaleLowerCase();
  const visible = events.filter(event => {
    if (state.eventFilter !== 'all' && eventKind(event) !== state.eventFilter) return false;
    if (state.traceStage !== 'all' && event.stage !== state.traceStage) return false;
    if (!query) return true;
    if (/^#\d+$/.test(query)) return String(event.seq) === query.slice(1);
    const role = event.details?.role;
    return [event.seq, event.title, event.type, event.node, nodeName(event.node), phaseName(event.stage),
      role, role && roleName(role), event.details?.attempt_id, event.details?.reason, event.details?.model]
      .filter(v => v != null).some(v => String(v).toLocaleLowerCase().includes(query));
  });
  const selected = visible.find(event => String(event.seq) === state.selectedEvent) || visible[0];
  const filters = `<form class="trace-search" data-trace-search role="search"><input type="search" name="query" aria-label="搜索运行事件" placeholder="搜节点、角色或 #事件编号" value="${escape(state.traceQuery)}" maxlength="120"><select name="stage" aria-label="筛选阶段"><option value="all">全部阶段</option>${phases.map(([id,name])=>`<option value="${id}" ${state.traceStage === id ? 'selected' : ''}>${id} · ${name}</option>`).join('')}</select><button class="button button-small" type="submit">查找</button></form>`
    + `<div class="filters" aria-label="事件筛选">${Object.entries(labels).map(([key,label]) => `<button class="filter" data-filter="${key}" type="button" aria-pressed="${state.eventFilter === key}">${label}</button>`).join('')}${query || state.traceStage !== 'all' || state.eventFilter !== 'all' ? '<button class="text-button" data-reset-trace type="button">清除筛选</button>' : ''}</div>`;
  const list = visible.length ? `<ul class="events">${visible.slice(0, state.traceLimit).map(event => `<li><button type="button" class="event-entry" data-event="${escape(event.seq)}" aria-pressed="${event === selected}"><span class="sequence">${escape(event.seq)}</span>`
    + `<span><strong>${escape(event.title || event.type)}</strong><span class="event-node">${escape(event.node || event.stage || labels[eventKind(event)])}</span></span><small>${escape(date(event.timestamp))}</small></button></li>`).join('')}</ul>` : blank('当前筛选下没有事件。');
  const more = visible.length > state.traceLimit ? `<button class="button button-secondary button-small" data-more-events type="button">再看 ${Math.min(30,visible.length-state.traceLimit)} 条</button>` : '';
  const info = selected ? details([['序号', selected.seq], ['类型', selected.type], ['阶段', phaseName(selected.stage)], ['节点', selected.node], ['时间', date(selected.timestamp)]])
    + `<div class="section-gap">${eventDetails(selected.details)}</div>`
    + (!state.replay ? `<div class="action-row"><button type="button" class="button button-secondary" data-replay="${escape(selected.seq)}" ${state.busy ? 'disabled' : ''}>回放至此</button></div>` : '') : blank('选择一条执行事件。');
  return runTitle(run, '运行记录与回放') + `<div class="run-grid">${panel('事件时间线', filters + list + more, badge(`${number.format(visible.length)} 条`))}<aside class="stack">${panel('事件详情', info)}${usagePanel(run)}</aside></div>`;
}

function artifactList(artifacts, missing) {
  return artifacts.length ? artifacts.map(item => `<details class="artifact" data-artifact-id="${escape(item.id)}" data-fold="${escape(item.id)}"><summary>${escape(item.title || item.kind || item.id || '过程产物')}<small>${escape([item.id, item.node, item.version == null ? '' : `v${item.version}`].filter(Boolean).join(' · '))}</small></summary>${artifactPreview(item)}</details>`).join('') : blank(missing);
}

function artifactPreview(item) {
  const c = item.content || {};
  let body = '';
  if (item.kind === 'plan') body = details([['范围', c.scope], ['实施思路', c.approach], ['所需资源', c.resources]]);
  if (item.kind === 'evaluation') body = array(c.reviews).map(r => `<p class="artifact-content"><strong>${escape(roleName(r.role))} · ${r.passed ? '同意推进' : '建议修订'}</strong><br>${escape(r.reason)}</p>`).join('');
  if (['specification','baseline'].includes(item.kind)) body = `<ul class="body-list">${array(c.requirements).map(r => `<li><b>${escape(r.id)} · ${escape(r.title)}</b><p>${escape(r.acceptance)}</p>${item.kind === 'baseline' ? requirementLink(item.id, r.id, '查看来源与验收 ↗') : ''}</li>`).join('')}</ul>`;
  if (item.kind === 'brief_baseline') body = details([['议题', c.summary], ['目标', array(c.goals).join('；')], ['硬约束', array(c.constraints).join('；') || '无已登记约束']]);
  return body ? `<div class="evidence-section">${body}</div><details class="raw-record"><summary>查看原始数据</summary>${showObject(c)}</details>` : showObject(c);
}

function requirementLink(baselineId, id, label = id) {
  return `<button type="button" class="evidence-link" data-baseline="${escape(baselineId)}" data-requirement="${escape(id)}">${escape(label)}</button>`;
}

function showRequirement(run, baselineId, id) {
  const trail = requirementTrail(run, baselineId, id);
  if (!trail) { toast('此快照中未找到该条需求。'); return; }
  const {row, baseline, plan, claim, proposals, objections} = trail;
  const planIsSource = plan && [plan.id, plan.content.id].includes(row.source_id);
  const source = claim ? `${claim.id} · ${claim.text}` : planIsSource ? `${plan.id} · ${plan.content.title}` : `${row.source_id} · 历史来源详情未记录`;
  const aligned = array(array(run.artifacts).findLast(a => a.kind === 'alignment' && a.content.baseline_id === baselineId)?.content?.findings)
    .filter(f => array(f.requirement_ids).includes(id));
  const checks = run.feasibility?.baseline_id === baselineId ? run.feasibility.coverage.find(r => r.id === id) : null;
  const section = (title, body) => `<section class="evidence-section"><h3>${title}</h3>${body}</section>`;
  const paragraphs = values => values.map(v => `<p>${escape(v)}</p>`).join('');
  document.querySelector('#evidence-title').textContent = row.title;
  document.querySelector('#evidence-meta').textContent = `${baseline.id} · ${row.id} · 基线 v${baseline.version}`;
  document.querySelector('#evidence-body').innerHTML = section('验收条件', paragraphs([row.acceptance]) + (checks ? badge(checks.passed ? '已关联模拟验收' : '验收记录待补', checks.passed ? 'good' : 'warn') : ''))
    + section('来自哪条方案或观点', paragraphs([source, ...proposals.map(p => `${p.id} · ${roleName(p.role)} · ${p.title}`)]))
    + (objections.length ? section('讨论中对该观点的异议', paragraphs(objections.map(o => `${o.id} · ${o.summary}`))) : '')
    + (aligned.length ? section('对应的目标', paragraphs(aligned.map(f => `${f.text} — ${f.reason}`))) : '')
    + revisionDetails(run, array(run.artifacts).find(a => a.id === baseline.content.source_id), id)
    + section('需求确认', paragraphs([`${baseline.content.confirmation?.actor || '操作者未记录'} · ${baseline.content.confirmation?.note || '当前版本已确认'}`]));
  document.querySelector('#evidence-dialog').showModal();
}

function downloadReport(run) {
  const blob = new Blob(['\uFEFF', reportMarkdown(run, roleName, statusText)], {type:'text/markdown;charset=utf-8'});
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `合流-${run.id}-v${run.version}.md`;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function feasibilityPanel(report, origin) {
  if (!report) return '';
  const statuses = { covered: '规格已覆盖', uncertain: '待实测', gap: '存在缺口' };
  const passed = array(report.coverage).filter(row => row.passed).length;
  const outcome = badge(verdictLabels[report.verdict], report.verdict === 'ready' ? 'good' : 'warn');
  const bullets = items => '<ul class="body-list">' + array(items).map(item => '<li>' + escape(item) + '</li>').join('') + '</ul>';
  const checks = array(report.checks).map(row => `<li><div>${escape(row.label)}<div class="evidence-refs"><small>依据</small> ${array(row.evidence).map(id => `<button type="button" class="evidence-link" data-show-artifact="${escape(id)}" aria-label="查看产物 ${escape(id)}">${escape(id)}</button>`).join(' ') || '暂缺'}</div></div>${badge(row.passed ? '通过' : '需修订', row.passed ? 'good' : 'bad')}</li>`).join('');
  const targets = array(report.findings).map(row => `<li>${badge(statuses[row.status], row.status === 'covered' ? 'good' : 'warn')} <strong>${escape(row.text)}</strong><p>${escape(row.reason)}</p>${array(row.requirement_ids).map(id => requirementLink(report.baseline_id, id)).join(' ')}</li>`).join('');
  const requirements = array(report.coverage).map(row => `<li>${badge(row.passed ? '已关联' : '缺少记录', row.passed ? 'good' : 'bad')} <strong>${escape(row.id)} · ${escape(row.title)}</strong><p>${escape(row.acceptance)}</p>${requirementLink(report.baseline_id,row.id,'查看来源与验收 ↗')}</li>`).join('');
  return panel('交付可行性', (origin === 'retrospective' ? '<p class="status-note">旧版运行按当前规则回看。归档时没有逐项目标核验记录。</p>' : '') + `<p class="artifact-content">对照签收基线 ${escape(report.baseline_id || '待补')}，${passed} / ${array(report.coverage).length} 条需求已关联到模拟验收。真实运行效果仍需用原型验证。</p>`
    + `<ul class="check-list">${checks}</ul>`
    + (report.repair_node ? `<p class="status-note warn">修订起点 · ${escape(nodeName(report.repair_node))}</p>` : '')
    + (targets ? `<details class="artifact"><summary>原始需求与目标逐项核验</summary><ul class="body-list">${targets}</ul><small>验收席模型 · ${escape(report.assessment_model || '未记录')}</small></details>` : '')
    + `<details class="artifact"><summary>需求与验收判据</summary><ul class="body-list">${requirements}</ul></details>`
    + `<details class="artifact" open><summary>试做时需要验证</summary>${bullets([...new Set([...array(report.validation), ...array(report.pending)])])}</details>`, outcome);
}

function runDelivery(run) {
  const artifacts = [...array(run.artifacts)].reverse();
  const isImplementation = item => /^DEV-/.test(item.node || '');
  const decisions = array(run.decisions).filter(item => ['N15','DEV-A'].includes(item.node) && ['approve','delegate'].includes(item.action));
  const demands = artifacts.filter(item => ['N14','N15'].includes(item.node));
  const others = artifacts.filter(item => !demands.includes(item) && !isImplementation(item));
  return runTitle(run, '需求与交付') + `<div class="report-tools"><a class="button button-small" href="${apiRun(run.id)}/report.docx?seq=${encodeURIComponent(run.version)}" download="合流-${escape(run.id)}-v${escape(run.version)}.docx" data-export-word>下载 Word 报告</a><button type="button" class="button button-secondary button-small" data-export-report>导出 Markdown</button></div>` + signoffPanel(run) + feasibilityPanel(run.feasibility, run.feasibility_origin)
    + `<div class="run-grid"><div class="stack">${panel('需求规格与验收条件', artifactList(demands,'需求 Agent 生成规格后显示原始版本及条目。'))}`
    + `${panel('编码、测试、评审', artifactList(artifacts.filter(isImplementation),'需求签收后，执行产物会随实现步骤登记。'))}`
    + `${panel('前序过程产物', artifactList(others,'暂无可查看的前序产物。'))}</div><aside class="stack">`
    + `${panel('需求签收与交付验收', (decisions.length ? `<ul class="body-list">${decisions.slice().reverse().map(item => `<li><div class="row-meta">${badge(item.node === 'N15' ? '需求签收' : '交付验收')}${badge(actions[item.action] || item.action || '人工决定')}</div><p class="artifact-content">${escape(item.note || '已登记')}</p><small>${escape(date(item.timestamp))}</small></li>`).join('')}</ul>` : blank('当前版本暂无需求签收或交付验收记录。')) + (run.stage === 'DEV' ? waitingBox(run) + actionButtons(run) : ''))}`
    + `${panel('判定明细', gateList(array(run.gates)))}</aside></div>`;
}

let canvasKey = '';
let pendingLiveRender = false;
let runSelection = 0;
function renderLive() {
  if (document.activeElement?.matches('[data-trace-search] input')) { pendingLiveRender = true; return; }
  render();
}

function render() {
  pendingLiveRender = false;
  renderSide();
  const prefix = state.error ? `<div class="error-banner" role="alert"><span>${escape(state.error)}</span><button type="button" class="button button-secondary button-small" data-refresh>重新读取</button></div>` : '';
  if (!state.loaded) return;
  const run = state.replay?.run || state.run;
  if (!run) {
    root.innerHTML = prefix + (state.view === 'workflow' ? home() : `<section class="loading"><h1>${views[state.view]}</h1><p>创建或选择一条工作流后查看对应记录。</p><button class="button" data-new type="button">新建运行</button></section>`);
    return;
  }
  const historic = state.replay ? `<div class="historic-banner"><span>只读回放 · 事件 #${escape(state.replay.seq)} · 快照 v${escape(run.version)}</span><button class="button button-secondary button-small" data-exit-replay type="button">回到当前运行</button></div>` : '';
  const page = ({ workflow: runOverview, discussion: runDiscussion, trace: runTrace, delivery: runDelivery })[state.view];
  const key = `${run.id}:${state.view}:${state.replay?.seq || 'live'}`;
  const foldKey = el => el.dataset.fold || el.querySelector(':scope > summary')?.textContent;
  const saved = key === canvasKey ? new Map([...root.querySelectorAll('details:not(.raw-record)')].map(el => [foldKey(el), el.open])) : new Map();
  const scrollers = '.phase-rail, .compare-scroll';
  const scrollOffsets = key === canvasKey ? [...root.querySelectorAll(scrollers)].map(el => el.scrollLeft) : [];
  const focused = key === canvasKey && root.contains(document.activeElement) ? document.activeElement : null;
  const attribute = focused?.getAttributeNames().find(a => a.startsWith('data-'));
  root.innerHTML = prefix + historic + runtimeStrip(run) + page(run);
  for (const el of root.querySelectorAll('details:not(.raw-record)')) if (saved.has(foldKey(el))) el.open = saved.get(foldKey(el));
  root.querySelectorAll(scrollers).forEach((el, index) => {
    if (scrollOffsets[index] !== undefined) el.scrollLeft = scrollOffsets[index];
    else if (el.matches('.phase-rail')) {
      const step = el.querySelector('[aria-current="step"]');
      if (step && el.scrollWidth > el.clientWidth) {
        el.scrollLeft = step.getBoundingClientRect().left - el.getBoundingClientRect().left - (el.clientWidth - step.clientWidth) / 2;
      }
    }
  });
  if (attribute) root.querySelector(`[${attribute}="${CSS.escape(focused.getAttribute(attribute))}"]`)?.focus({preventScroll:true});
  canvasKey = key;
}

async function load() {
  const selection = ++runSelection;
  state.error = '';
  const responses = await Promise.allSettled([api('/api/info'), api('/api/runs')]);
  if (selection !== runSelection) return;
  if (responses[0].status === 'fulfilled') state.info = responses[0].value;
  if (responses[1].status === 'fulfilled') {
    state.runs = array(responses[1].value.runs);
    const saved = window.sessionStorage.getItem('workflow-run');
    const selectedId = state.run?.id || state.runs.find(item => item.id === saved)?.id || state.runs[0]?.id;
    if (selectedId) {
      try {
        const run = unwrap(await api(apiRun(selectedId)));
        if (selection === runSelection) syncRun(run);
      } catch (error) { if (selection === runSelection) state.error = error.message; }
    }
  } else state.error = responses[1].reason.message;
  state.loaded = true;
  render();
}

async function selectRun(id) {
  if (state.busy) return;
  const selection = ++runSelection;
  state.error = '';
  try {
    const run = unwrap(await api(apiRun(id)));
    if (selection !== runSelection || state.busy) return;
    syncRun(run);
    state.replay = null;
    state.selectedEvent = null;
    state.eventFilter = 'all';
    switchView('workflow');
  } catch (error) {
    if (selection !== runSelection) return;
    state.error = error.message;
    render();
  }
}

function formError(form, message) {
  const output = form.querySelector('[data-form-error]');
  if (!output) return;
  output.hidden = !message;
  output.textContent = message || '';
}

async function createRun(form) {
  if (state.busy) return;
  ++runSelection;
  const values = new FormData(form);
  const title = String(values.get('title') || '').trim();
  const idea = String(values.get('idea') || '').trim();
  const inputMode = String(values.get('input_mode') || 'own');
  const participation = values.get('participation');
  if (inputMode === 'own' && !idea) { formError(form, '请写下你的需求，或选择由 AI 提出方案。'); return; }
  formError(form, '');
  const submit = form.querySelector('[type=submit]');
  submit.disabled = true;
  submit.textContent = '正在创建…';
  state.busy = true;
  let created = false;
  try {
    syncRun(unwrap(await api('/api/runs', { method: 'POST', body: JSON.stringify({ title, idea, input_mode: inputMode }) })));
    created = true;
    state.replay = null;
    state.selectedEvent = null;
    state.eventFilter = 'all';
    state.error = '';
    if (form.closest('dialog')?.open) form.closest('dialog').close();
    form.reset();
    syncIdeaField(form);
    toast('运行已创建');
    state.busy = false;
    switchView('workflow');
  } catch (error) {
    formError(form, error.message);
  } finally {
    state.busy = false;
    submit.disabled = false;
    submit.textContent = '创建运行 ↗';
  }
  if (created && participation !== 'manual') {
    await applyAction(participation === 'auto' ? 'run_auto' : 'run_guided');
  }
}

function showNewRun() {
  if (state.busy) return;
  formError(document.querySelector('#new-run-form'), '');
  newRunDialog.showModal();
}

const describedActions = new Set(['approve', 'return', 'resolve_objection', 'cancel', 'reject', 'request_changes', 'deliver', 'edit_requirement']);
const resolvable = item => item.status === 'open' && ['fact', 'tradeoff'].includes(item.type);

function showAction(key, seedObjection, rowId) {
  const run = state.run;
  if (!run || state.replay || state.busy || !actionSet(run).has(key)) return;
  if (!describedActions.has(key)) { applyAction(key); return; }
  state.action = key;
  state.actionVersion = run.version;
  const title = document.querySelector('#action-title');
  const actionLabel = key === 'approve' && run.node === 'N15' ? '签收这版需求' : actions[key];
  title.textContent = actionLabel;
  document.querySelector('#action-context').textContent = `${run.waiting?.title || nodeName(run.node)} · ${run.node || ''} · 快照 v${run.version}`;
  const editing = key === 'edit_requirement';
  const fields = document.querySelector('#edit-fields');
  fields.hidden = fields.disabled = !editing;
  document.querySelector('#action-note-label').hidden = editing;
  document.querySelector('#edit-conflict').hidden = true;
  document.querySelector('#action-submit').disabled = false;
  if (editing) {
    const spec = array(run.artifacts).findLast(a => a.kind === 'specification');
    const row = spec?.content.requirements.find(r => r.id === rowId);
    if (!row) return;
    Object.assign(actionForm.dataset, {specId:spec.id, rowId});
    actionForm.elements.req_title.value = row.title;
    actionForm.elements.req_acceptance.value = row.acceptance;
    title.textContent = `修改 ${rowId}`;
    document.querySelector('#action-context').textContent = `草案 ${spec.id}。保存后仍可继续修改，由你决定何时签收。`;
  }
  const picker = document.querySelector('#action-objection');
  const pickerLabel = document.querySelector('#action-objection-label');
  pickerLabel.hidden = key !== 'resolve_objection';
  picker.required = key === 'resolve_objection';
  picker.innerHTML = array(run.objections).filter(resolvable).map(item => `<option value="${escape(item.id)}">${escape(item.id)} · ${escape(item.summary || item.type || '')}</option>`).join('');
  if (seedObjection && Array.from(picker.options).some(option => option.value === seedObjection)) picker.value = seedObjection;
  const note = document.querySelector('#action-note');
  note.value = '';
  note.required = false;
  note.placeholder = key === 'resolve_objection'
    ? '有补充依据可以写在这里。留空时，此项会保留为待验证。'
    : '可补充你的想法或改动方向。';
  document.querySelector('#action-submit').textContent = actionLabel;
  formError(actionForm, '');
  actionDialog.showModal();
}

async function applyAction(key, form = null, candidate = null) {
  const run = state.run;
  if (!run || state.replay || state.busy || (key !== 'select_candidate' && !actionSet(run).has(key))) return;
  const data = form ? new FormData(form) : null;
  const note = String(data?.get('note') || '').trim();
  const objectionId = key === 'resolve_objection' ? data?.get('objection_id') : undefined;
  const payload = { action: key, expected_version: form ? state.actionVersion : run.version, command_id: window.crypto.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}` };
  if (note) payload.note = note;
  if (backgroundActions.has(key)) payload.background = true;
  if (key === 'pause_after_step') payload.automation_version = run.automation_started_version;
  if (objectionId) payload.objection_id = objectionId;
  if (candidate) payload.candidate_id = candidate;
  if (key === 'edit_requirement') payload.requirement_edit = {spec_id:form.dataset.specId, requirement_id:form.dataset.rowId,
    title:form.elements.req_title.value.trim(), acceptance:form.elements.req_acceptance.value.trim()};
  state.error = '';
  state.busy = true;
  state.action = key;
  render();
  const submit = form?.querySelector('[type=submit]');
  if (submit) { submit.disabled = true; submit.textContent = '正在处理…'; }
  let observing = true;
  const observer = window.setInterval(async () => {
    try {
      const snapshot = unwrap(await api(apiRun(run.id)));
      if (observing && snapshot.version > state.run.version) { syncRun(snapshot); renderLive(); }
    } catch { /* A transient observation error does not interrupt an action. */ }
  }, 1200);
  try {
    syncRun(unwrap(await api(`${apiRun(run.id)}/actions`, { method: 'POST', body: JSON.stringify(payload) })));
    if (form && actionDialog.open) actionDialog.close();
    if (backgroundActions.has(key)) toast('已提交执行，可继续查看其他页面。');
    else if (key === 'pause_after_step') toast('暂停请求已提交。');
    else toast(`已登记「${actions[key]}」`);
  } catch (error) {
    if (error.status === 409) {
      try { syncRun(unwrap(await api(apiRun(run.id)))); } catch { /* The read error is recoverable on refresh. */ }
      if (key === 'edit_requirement' && form) {
        const conflict = document.querySelector('#edit-conflict');
        const latest = array(state.run.artifacts).findLast(a => a.kind === 'specification');
        const row = latest?.content.requirements.find(r => r.id === form.dataset.rowId);
        const canMerge = row && actionSet(state.run).has(key) && specLineage(state.run, latest).some(s => s.id === form.dataset.specId);
        conflict.hidden = false;
        conflict.innerHTML = canMerge ? `<p>他处已保存新版 ${escape(latest.id)}。请对照新版内容后决定是否保留你的输入。</p>${details([['新版描述', row.title], ['新版验收', row.acceptance]])}<button type="button" class="button button-secondary" data-use-latest>已核对，基于新版继续编辑</button>` : '<p>运行已切换到其他阶段或草案。你可以复制尚未保存的文字。</p>';
        formError(form, error.message);
      } else {
        if (form && actionDialog.open) actionDialog.close();
        state.error = `${error.message} 请核对最新运行状态后再操作。`;
      }
    } else if (form) formError(form, error.message);
    else state.error = error.message;
  } finally {
    observing = false;
    window.clearInterval(observer);
    state.busy = false;
    observeActiveRun();
    if (!actionDialog.open) state.action = null;
    if (submit) { submit.disabled = key === 'edit_requirement' && !document.querySelector('#edit-conflict').hidden; submit.textContent = actions[key]; }
    render();
  }
}

async function replayTo(sequence) {
  if (!state.run || state.busy) return;
  const selection = ++runSelection;
  const runId = state.run.id;
  try {
    const run = unwrap(await api(`${apiRun(runId)}/history?seq=${encodeURIComponent(sequence)}`));
    if (selection !== runSelection || state.run.id !== runId || state.busy) return;
    state.replay = { run, seq: sequence };
    state.selectedEvent = sequence;
    state.error = '';
  } catch (error) { if (selection === runSelection) state.error = error.message; }
  render();
}

state.view = readView();
navigation.addEventListener('click', event => {
  const button = event.target.closest('[data-view]');
  if (button) switchView(button.dataset.view);
});
window.addEventListener('hashchange', () => switchView(readView()));
runList.addEventListener('click', event => {
  const button = event.target.closest('[data-run]');
  if (button) selectRun(button.dataset.run);
});
document.querySelector('#top-create').addEventListener('click', showNewRun);
document.querySelector('#sidebar-create').addEventListener('click', showNewRun);
for (const button of document.querySelectorAll('[data-dialog-close]')) {
  button.addEventListener('click', () => { if (!state.busy) button.closest('dialog').close(); });
}
for (const dialog of [newRunDialog, actionDialog]) {
  dialog.addEventListener('cancel', event => { if (state.busy) event.preventDefault(); });
}
const newRunForm = document.querySelector('#new-run-form');
document.querySelector('#run-search').addEventListener('input', renderSide);
newRunForm.querySelector('[data-create-options]').innerHTML = createOptions();
function syncIdeaField(form) {
  const own = form.elements.input_mode.value === 'own';
  const idea = form.elements.idea;
  idea.required = own;
  idea.placeholder = own ? '直接贴入你的需求，按你自己的表达方式即可。' : '有大概想法就写一句。留空时，AI 会先提一个议题。';
  form.querySelector('[data-idea-hint]').textContent = own ? '必填' : '选填';
}
function updateIdeaField(event) {
  if (event.target.name === 'input_mode') syncIdeaField(event.target.form);
}
newRunForm.addEventListener('change', updateIdeaField);
newRunForm.addEventListener('submit', event => { event.preventDefault(); createRun(event.currentTarget); });
actionForm.addEventListener('submit', event => { event.preventDefault(); applyAction(state.action, actionForm); });
actionForm.addEventListener('click', event => {
  if (!event.target.closest('[data-use-latest]')) return;
  const latest = array(state.run.artifacts).findLast(a => a.kind === 'specification');
  actionForm.dataset.specId = latest.id;
  state.actionVersion = state.run.version;
  document.querySelector('#edit-conflict').hidden = true;
  document.querySelector('#action-context').textContent = `草案 ${latest.id}。请检查保留的输入，再保存修改。`;
  document.querySelector('#action-submit').disabled = false;
  formError(actionForm, '');
});
root.addEventListener('change', event => {
  updateIdeaField(event);
  if (event.target.matches('[data-discussion-round]')) {
    state.discussionRound = Number(event.target.value);
    render();
  }
  if (event.target.matches('[data-trace-search] select')) event.target.form.requestSubmit();
});
root.addEventListener('focusout', event => {
  if (pendingLiveRender && event.target.matches('[data-trace-search] input')) {
    window.setTimeout(() => { if (pendingLiveRender) renderLive(); }, 150);
  }
});
root.addEventListener('submit', event => {
  if (event.target.matches('[data-create-form]')) { event.preventDefault(); createRun(event.target); }
  if (event.target.matches('[data-trace-search]')) {
    event.preventDefault();
    Object.assign(state, {traceQuery:event.target.elements.query.value.trim(), traceStage:event.target.elements.stage.value,
      selectedEvent:null, traceLimit:30});
    render();
  }
});
root.addEventListener('click', event => {
  const button = event.target.closest('button');
  if (!button) return;
  const run = state.replay?.run || state.run;
  if (button.dataset.seat) { state.seat = button.dataset.seat; render(); }
  if (button.dataset.editRow) { showAction('edit_requirement', null, button.dataset.editRow); return; }
  if (button.dataset.traceStage) {
    Object.assign(state, {traceStage:button.dataset.traceStage, traceLimit:30, traceQuery:'', eventFilter:'all', selectedEvent:null});
    switchView('trace');
    return;
  }
  if (button.hasAttribute('data-reset-trace')) {
    Object.assign(state, {traceStage:'all', traceLimit:30, traceQuery:'', eventFilter:'all', selectedEvent:null});
    render();
  }
  if (button.hasAttribute('data-more-events')) { state.traceLimit += 30; render(); }
  if (button.hasAttribute('data-export-report') && run) downloadReport(run);
  if (button.dataset.requirement && run) showRequirement(run,button.dataset.baseline,button.dataset.requirement);
  if (button.dataset.showArtifact) {
    const target = root.querySelector(`[data-artifact-id="${CSS.escape(button.dataset.showArtifact)}"]`);
    if (target) { target.open = true; target.querySelector('summary').focus({preventScroll:true}); target.scrollIntoView({block:'center'}); }
    else toast('此快照中未找到该份产物。');
  }
  if (button.hasAttribute('data-start-focus')) root.querySelector('[name=idea]')?.focus();
  if (button.hasAttribute('data-new')) showNewRun();
  if (button.hasAttribute('data-refresh')) load();
  if (button.dataset.go) switchView(button.dataset.go);
  if (button.dataset.action) showAction(button.dataset.action, button.dataset.objection);
  if (button.dataset.runtimeAction) showAction(button.dataset.runtimeAction);
  if (button.dataset.candidate) applyAction('select_candidate', null, button.dataset.candidate);
  if (button.hasAttribute('data-exit-replay')) { state.replay = null; render(); }
  if (button.dataset.replay) replayTo(button.dataset.replay);
  if (button.dataset.filter) { state.eventFilter = button.dataset.filter; state.selectedEvent = null; state.traceLimit = 30; render(); }
  if (button.dataset.event) { state.selectedEvent = button.dataset.event; render(); }
});

load();
