export const seats = [
  {role: 'product', label: '产品与用户', mark: '产'},
  {role: 'technology', label: '技术可行性', mark: '技'},
  {role: 'evidence', label: '证据与资源', mark: '证'},
  {role: 'challenger', label: '独立质疑', mark: '疑'},
];
export const stanceLabels = {support: '赞同', conditional: '有条件赞同', oppose: '反对'};
export const verdictLabels = {ready: '可进入试做', conditional: '有条件可试做', unverified: '可行性待验证', revise: '需要修订'};

// Review artifacts keep earlier rounds even after the current blackboard moves on.
export function discussionRounds(run) {
  const artifacts = run.artifacts || [];
  const start = artifacts.findLastIndex(a => a.kind === 'proposals');
  const rounds = new Map();
  if (run.proposal_release || run.proposals?.length) {
    for (const a of artifacts.slice(start + 1)) {
      if (a.kind !== 'review_round') continue;
      const stances = a.content?.stances || [];
      const round = stances[0]?.round;
      if (round) rounds.set(round, {round, stances, objections: a.content.objections || [], version:a.version});
    }
  }
  const round = run.round || 1;
  rounds.set(round, {round, stances: run.stances || [], objections: run.objections || [], version:rounds.get(round)?.version});
  return [...rounds.values()].sort((a, b) => a.round - b.round);
}

// C-1 and P-1 can recur after reframing. Resolve them within the frozen plan's own revision.
export function requirementTrail(run, baselineId, requirementId) {
  const artifacts = run.artifacts || [];
  const baseline = artifacts.find(a => a.id === baselineId && a.kind === 'baseline');
  const row = baseline?.content.requirements?.find(r => r.id === requirementId);
  if (!row) return null;
  const planIndex = artifacts.findIndex(a => a.kind === 'plan' && a.id === baseline.content.plan_id);
  const plan = artifacts[planIndex];
  const upstream = artifacts.slice(0, Math.max(0, planIndex));
  const revision = upstream.slice(upstream.findLastIndex(a => a.kind === 'brief_baseline') + 1);
  const claim = revision.findLast(a => a.kind === 'claim_pool')?.content.items?.find(c => c.id === row.source_id);
  const proposals = revision.findLast(a => a.kind === 'proposals')?.content.items || [];
  const objections = revision.findLast(a => a.kind === 'review_round')?.content.objections || [];
  return {row, baseline, plan, claim, proposals: proposals.filter(p => claim?.source_ids?.includes(p.id)),
    objections: objections.filter(o => claim && o.claim_id === claim.id)};
}

const line = value => String(value ?? '').replace(/\r?\n/g, ' ').trim();
const items = rows => rows.length ? rows.map(value => `- ${line(value)}`).join('\n') : '当前快照暂无记录。';

export function reportMarkdown(run, roleName, statusText) {
  const artifacts = run.artifacts || [];
  const baseline = artifacts.findLast(a => a.kind === 'baseline');
  const spec = artifacts.findLast(a => a.kind === 'specification');
  const current = spec && (!baseline || spec.version > baseline.version) ? spec : baseline || spec;
  const report = run.feasibility;
  const content = [
    `# ${line(run.title)} · 运行简报`,
    `运行 ${run.id} · 快照 v${run.version}${run.replay ? ' · 历史回放' : ''} · ${statusText(run.status)} · ${run.stage} / ${run.node}`,
    '## 原始需求', run.idea || '本快照尚无输入。',
    '## 讨论记录', ...discussionRounds(run).flatMap(round => [
      `### 第 ${round.round} 轮`, items(round.stances.map(s => `${roleName(s.role)} · ${stanceLabels[s.stance] || s.stance}：${s.rationale}`)),
    ]),
    '## 异议与处置', items((run.objections || []).map(o => `${o.id} · ${statusText(o.status)} · ${o.summary}${o.resolution ? ' — ' + o.resolution : ''}`)),
    '## 方案与确认', items((run.decisions || []).map(d => `${d.node} · ${d.actor || '未记录操作者'} · ${d.note || d.action}`)),
    `## ${current?.kind === 'baseline' ? '已签收需求' : '需求草案'}${current ? ' · ' + current.id : ''}`,
    items((current?.content.requirements || []).map(r => `${r.id} ${r.title}。验收条件：${r.acceptance}。来源 ${r.source_id}`)),
    '## 交付可行性', report ? `${verdictLabels[report.verdict] || report.verdict}。核验范围为设计与模拟验收记录，实际产品效果须通过试做验证。` : '当前快照尚未形成可行性报告。',
  ];
  if (report) content.push(items(report.checks.map(c => `${c.passed ? '通过' : '需修订'} · ${c.label}（${c.evidence.join('、')}）`)),
    '## 待验证事项', items([...new Set([...(report.pending || []), ...(report.validation || [])])]));
  return content.join('\n\n') + '\n';
}
