// The Insights page: Executive summary KPI strip, AI spend and efficiency panel, Quality and
// rework panel, and per-developer efficiency columns in People (from page=cto), "Where time went"
// totals for a chosen UTC date range (using the shared timeBreakdown bar and table from item.js),
// merged work per week stacked by person in alphabetical order with the team's merges around Forge
// on top, and heaviest merges.

const TOKEN = location.search;
const { h, day, load, plain, rows } = await import(`./releases.js${TOKEN}`);
const { timeBreakdown } = await import(`./item.js${TOKEN}`);
const FINISHED = ['merged', 'done'];
const COLOURS = 6; // --person-1 to --person-6 in pages.css, reused in turn
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const PRESETS = [
  ['last-7-days', 'Last 7 days'],
  ['last-30-days', 'Last 30 days'],
  ['this-release', 'This release'],
  ['custom', 'Custom'],
];
const CTO_CATEGORIES = [
  'Test / proof',
  'Not done / scope',
  'Simpler / over-engineering',
  'Correctness / bug',
  'Docs / sync',
  'Other',
];

const ACTIVITY_ORDER = ['build', 'review', 'read'];
const ACTIVITY_LABELS = {
  build: 'Build',
  review: 'Review',
  read: 'Cold read',
};

let lastPeopleView = null;

const cto = {
  status: 'idle', // 'idle' | 'loading' | 'ready' | 'error'
  data: null,
  error: '',
  refreshError: '',
  asked: 0,
  inFlight: null, // null | 'foreground' | 'background'
  pendingRefresh: false,
  snapshotVersion: null,
};

const range = {
  preset: 'last-7-days',
  from: '',
  to: '',
  status: 'idle', // 'idle' | 'loading' | 'ready' | 'invalid' | 'error'
  data: null,
  error: '',
  refreshError: '',
  asked: 0,
  inFlight: null, // null | 'foreground' | 'background'
  pendingRefresh: false,
  snapshotVersion: null,
};

const login = (value) => (value || '').replace(/^@/, '').toLowerCase();
const merged = (week) => (week ? week.through + week.around : 0);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

function svgIcon(paths, size = 14) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('width', String(size));
  svg.setAttribute('height', String(size));
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  for (const d of paths) {
    const path = document.createElementNS(ns, 'path');
    path.setAttribute('d', d);
    svg.append(path);
  }
  return svg;
}

function fullDay(iso) {
  if (!iso) return 'unknown';
  const at = new Date(iso.length === 10 ? `${iso}T00:00:00Z` : iso);
  if (Number.isNaN(at.getTime())) return 'unknown';
  return `${at.getUTCDate()} ${MONTHS[at.getUTCMonth()]} ${at.getUTCFullYear()}`;
}

function kindCounts(counts) {
  const parts = [
    counts?.story ? plural(counts.story, 'story', 'stories') : null,
    counts?.task ? plural(counts.task, 'part', 'parts') : null,
    counts?.fix ? plural(counts.fix, 'fix', 'fixes') : null,
  ].filter(Boolean);
  return parts.length ? ` (${parts.join(', ')})` : '';
}

function itemMeta(item) {
  const when = item.merged_at ? `finished ${day(item.merged_at)}` : 'finished';
  if (item.kind === 'story') return `Story · ${item.id} · ${when}`;
  if (item.kind === 'task') return `Part · ${item.id.split('/')[0]} · ${when}`;
  return `Fix · ${when}`;
}

function formatCycle(seconds) {
  if (typeof seconds !== 'number' || Number.isNaN(seconds) || seconds < 0) return 'unknown';
  const totalMinutes = Math.round(seconds / 60);
  if (totalMinutes < 1) return 'under 1m';
  if (totalMinutes < 60) return `${totalMinutes}m`;
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  return `${hours}h ${minutes}m`;
}

function formatPct(value) {
  if (typeof value !== 'number' || Number.isNaN(value)) return 'unknown';
  return Number.isInteger(value) ? `${value}%` : `${value.toFixed(1)}%`;
}

function formatTouches(value) {
  if (typeof value !== 'number' || Number.isNaN(value)) return 'unknown';
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

function formatUsd(amount) {
  if (typeof amount !== 'number' || Number.isNaN(amount)) return null;
  if (amount > 0 && amount < 0.01) return `$${amount.toFixed(4)}`;
  return `$${amount.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function formatCompactScaled(value, divisor, suffix) {
  const abs = Math.abs(value) / divisor;
  const decimals = abs >= 100 ? 0 : abs >= 10 ? 1 : 2;
  const fixed = (value / divisor).toFixed(decimals);
  const scaled = decimals > 0 ? fixed.replace(/\.?0+$/, '') : fixed;
  return `${scaled}${suffix}`;
}

function formatTokens(value) {
  if (typeof value !== 'number' || Number.isNaN(value)) return null;
  const abs = Math.abs(value);
  if (abs >= 999_500_000) return formatCompactScaled(value, 1_000_000_000, 'B');
  if (abs >= 1_000_000) return formatCompactScaled(value, 1_000_000, 'M');
  return value.toLocaleString('en-US');
}

function formatDelta(value) {
  if (typeof value !== 'number' || Number.isNaN(value)) return null;
  const formatted = Number.isInteger(value) ? String(value) : value.toFixed(1);
  return `${value > 0 ? '+' : ''}${formatted}% vs prior 3w`;
}

function costStatusLabel(status, { card = false, hasUsage = false } = {}) {
  if (status === 'complete') return 'API estimate';
  if (status === 'partial') return 'partial API estimate';
  if (status === 'on_plan') return 'on plan';
  if (card) return hasUsage ? 'pricing unavailable' : 'usage unavailable';
  return 'unavailable';
}

function equivCostStatusLabel(status) {
  if (status === 'complete') return 'API equiv.';
  if (status === 'partial') return 'partial API equiv.';
  return 'unavailable';
}

function formatReworkTax(ai) {
  if (ai.rework_tax_pct == null) return null;
  if (ai.merge_token_coverage_pct != null) {
    return `${formatPct(ai.rework_tax_pct)} of round-tagged tokens went to rework after round 1 · `
      + `${formatPct(ai.merge_token_coverage_pct)} of merge tokens round-tagged (excludes story reads)`;
  }
  const coverage = ai.rework_tax_coverage_pct != null
    ? `${formatPct(ai.rework_tax_coverage_pct)} of total tokens round-tagged`
    : 'round-tag coverage unknown';
  return `${formatPct(ai.rework_tax_pct)} of round-tagged tokens went to rework after round 1 · ${coverage}`;
}

function blockingIssuesLabel(d) {
  const caught = d.blocking_findings_caught ?? 0;
  if (d.blocking_findings_incomplete) {
    return `${caught}+ blocking issues caught before merge (incomplete)`;
  }
  return `${plural(caught, 'blocking issue', 'blocking issues')} caught before merge`;
}

function updateCtoPanels(Board) {
  const summaryLive = document.querySelector('.insights .executive-summary');
  if (summaryLive) Board.patch(summaryLive, executiveSummary(Board));
  const aiLive = document.querySelector('.insights .ai-spend');
  if (aiLive) Board.patch(aiLive, aiSpendAndEfficiency(Board));
  const qualityLive = document.querySelector('.insights .quality-rework');
  if (qualityLive) Board.patch(qualityLive, qualityAndRework(Board));
  const peopleLive = document.querySelector('.insights .people');
  if (peopleLive && lastPeopleView) Board.patch(peopleLive, people(lastPeopleView));
}

async function fetchCto(Board, { background = false } = {}) {
  if (background && cto.inFlight) {
    cto.pendingRefresh = true;
    return;
  }
  const mine = ++cto.asked;
  cto.inFlight = background ? 'background' : 'foreground';
  cto.pendingRefresh = false;
  if (!background) {
    cto.status = 'loading';
    cto.error = '';
    cto.refreshError = '';
    updateCtoPanels(Board);
  }
  try {
    const answer = await Board.read('cto', `board.json${TOKEN}&page=cto`);
    const text = await answer.text();
    if (mine !== cto.asked) return;
    if (!answer.ok) {
      let reason = '';
      try {
        reason = JSON.parse(text).error || '';
      } catch {}
      if (background && cto.data) {
        cto.status = 'ready';
        cto.refreshError = 'Could not refresh this summary. Showing the last read totals.';
      } else {
        cto.status = 'error';
        cto.error = reason || 'The board could not read the executive summary.';
        cto.refreshError = '';
        cto.data = null;
      }
      updateCtoPanels(Board);
      return;
    }
    const data = JSON.parse(text);
    if (mine !== cto.asked) return;
    cto.data = data;
    cto.status = 'ready';
    cto.error = '';
    cto.refreshError = '';
    updateCtoPanels(Board);
  } catch (error) {
    if (mine !== cto.asked) return;
    if (background && cto.data) {
      cto.status = 'ready';
      cto.refreshError = error instanceof TypeError
        ? 'The board cannot reach its server. Showing the last read totals.'
        : 'Could not refresh this summary. Showing the last read totals.';
    } else {
      cto.status = 'error';
      cto.error = error instanceof TypeError
        ? 'The board cannot reach its server. Start the board again from the terminal.'
        : 'The board could not read the executive summary.';
      cto.refreshError = '';
      cto.data = null;
    }
    updateCtoPanels(Board);
  } finally {
    if (mine === cto.asked) {
      cto.inFlight = null;
      if (cto.pendingRefresh && Board.page === 'insights') {
        cto.pendingRefresh = false;
        fetchCto(Board, { background: true });
      }
    }
  }
}

function ctoRefreshBanner(Board) {
  if (!cto.refreshError) return null;
  const retry = h('button', { type: 'button', class: 'range-action' }, 'Try again');
  retry.addEventListener('click', () => fetchCto(Board, { background: true }));
  return h('div', { class: 'range-refresh-alert', role: 'alert' },
    h('p', {}, cto.refreshError), retry);
}

function ctoErrorBox(Board, heading) {
  const retry = h('button', { type: 'button', class: 'range-action' }, 'Try again');
  retry.addEventListener('click', () => fetchCto(Board));
  return h('div', { class: 'range-state', role: 'alert' },
    h('p', { class: 'range-state-title' }, heading),
    h('p', {}, plain(cto.error) || 'Check the GitHub connection or try again.'),
    retry);
}

function kpiCard(label, value, sub, tone, extra = null) {
  return h('article', { class: `cto-card cto-tone-${tone}` },
    h('p', { class: 'cto-label' }, label),
    h('p', { class: 'cto-value' }, value),
    h('p', { class: 'cto-sub' }, sub),
    extra ? h('p', { class: 'cto-sub cto-mix' }, extra) : null);
}

function executiveSummary(Board) {
  const body = [];
  if (cto.status === 'loading' || cto.status === 'idle') {
    body.push(h('p', { class: 'range-note', 'aria-live': 'polite' }, 'Reading executive summary…'));
  } else if (cto.status === 'error' && !cto.data) {
    body.push(ctoErrorBox(Board, 'The board could not read the executive summary.'));
  } else if (cto.data) {
    const d = cto.data;
    const sampleWindow = d.items_analyzed > 0 ? ` · last ${plural(d.items_analyzed, 'PR', 'PRs')}` : '';
    const paceLabel = d.weeks_counted > 0 ? `Delivery pace · last ${plural(d.weeks_counted, 'week', 'weeks')}` : 'Delivery pace';
    const shippedValue = d.shipped_total == null ? 'unknown' : plural(d.shipped_total, 'PR merged', 'PRs merged');
    const paceParts = [
      d.merges_per_week != null ? `${d.merges_per_week}/wk` : null,
      formatDelta(d.pace_delta_pct),
      d.gated_pct != null ? `${formatPct(d.gated_pct)} through Forge` : null,
      d.merges_per_active_dev_week != null ? `${d.merges_per_active_dev_week}/dev/wk` : null,
    ].filter(Boolean);
    const shippedSub = paceParts.length ? paceParts.join(' · ') : 'unknown';

    const mix = d.merge_mix;
    const mixParts = [
      mix?.parts > 0 ? plural(mix.parts, 'story part', 'story parts') : null,
      mix?.fixes > 0 ? plural(mix.fixes, 'fix', 'fixes') : null,
      mix?.stories > 0 ? plural(mix.stories, 'story PR', 'story PRs') : null,
      mix?.outside_forge > 0 ? `${mix.outside_forge} outside Forge` : null,
      d.completed_stories_6w > 0 ? `${plural(d.completed_stories_6w, 'story', 'stories')} finished` : null,
    ].filter(Boolean);
    const shippedMix = mixParts.length ? mixParts.join(' · ') : null;

    const cycleValue = d.median_cycle_seconds == null ? 'unknown' : `${formatCycle(d.median_cycle_seconds)} median`;
    const measuredFlow = d.measured_flow_items ?? 0;
    const partialFlow = d.partial_flow_items ?? 0;
    const totalFlow = measuredFlow + partialFlow;
    const cycleParts = [
      d.median_active_seconds != null ? `${formatCycle(d.median_active_seconds)} active work` : null,
      d.median_wait_seconds != null ? `${formatCycle(d.median_wait_seconds)} waiting` : null,
      measuredFlow > 0 && d.flow_efficiency_pct != null
        ? `${formatPct(d.flow_efficiency_pct)} flow (${measuredFlow}/${totalFlow} fully timed)`
        : null,
      partialFlow > 0 && d.median_unknown_seconds != null
        ? `${formatCycle(d.median_unknown_seconds)} unmeasured`
        : null,
    ].filter(Boolean);
    const cycleSub = cycleParts.length ? cycleParts.join(' · ') : 'No cycle times yet';

    const autonomyValue = d.autonomous_merge_pct != null
      ? `${formatPct(d.autonomous_merge_pct)} low-touch`
      : 'unknown';
    const autonomyTop = [
      d.autonomous_merge_pct != null ? '≤1 human step per PR' : null,
      d.median_story_touches != null
        ? `${formatTouches(d.median_story_touches)} human ${d.median_story_touches === 1 ? 'step' : 'steps'}/story (target ≤ 3)`
        : null,
    ].filter(Boolean);
    const autonomySub = autonomyTop.length ? autonomyTop.join(' · ') : blockingIssuesLabel(d);
    const autonomyExtra = autonomyTop.length ? blockingIssuesLabel(d) : null;

    const ai = d.ai_cost || {};
    const hasUsage = (ai.total_tokens ?? 0) > 0 || ai.tokens_per_merge != null;
    const totalIsDirect = ai.total_cost_usd != null;
    const mergeIsEquiv = ai.cost_per_merge_usd == null && ai.equivalent_cost_per_merge_usd != null;
    const costValue = ai.cost_per_merge_usd != null
      ? `${formatUsd(ai.cost_per_merge_usd)} / PR`
      : mergeIsEquiv
        ? `${formatUsd(ai.equivalent_cost_per_merge_usd)}${totalIsDirect ? ' API equiv.' : ''} / PR`
        : ai.tokens_per_merge != null
          ? `${formatTokens(ai.tokens_per_merge)} tokens / PR`
          : 'unavailable';
    const costLine1 = [];
    if (totalIsDirect) {
      costLine1.push(`${formatUsd(ai.total_cost_usd)} total`);
    } else if (ai.equivalent_cost_usd != null) {
      costLine1.push(`${formatUsd(ai.equivalent_cost_usd)} total (API equiv.)`);
    }
    if (ai.total_tokens > 0) costLine1.push(`${formatTokens(ai.total_tokens)} tokens`);
    if (ai.rework_tax_pct != null) {
      const reworkCov = ai.merge_token_coverage_pct != null
        ? `${formatPct(ai.merge_token_coverage_pct)} of merge tokens tagged`
        : ai.rework_tax_coverage_pct != null
          ? `${formatPct(ai.rework_tax_coverage_pct)} of tokens tagged`
          : 'round-tagged subset';
      costLine1.push(`${formatPct(ai.rework_tax_pct)} rework (${reworkCov})`);
    }

    const costLine2 = [];
    if (totalIsDirect) {
      if (ai.story_reads_cost_usd > 0) {
        costLine2.push(`incl. ${formatUsd(ai.story_reads_cost_usd)} story plan reads`);
      } else if (ai.story_reads_equivalent_cost_usd > 0) {
        costLine2.push(`story plan reads ${formatUsd(ai.story_reads_equivalent_cost_usd)} API equiv.`);
      } else if (ai.story_reads_tokens > 0) {
        costLine2.push(`incl. ${formatTokens(ai.story_reads_tokens)} story read tokens`);
      }
    } else if (ai.equivalent_cost_usd != null && ai.story_reads_equivalent_cost_usd > 0) {
      costLine2.push(`incl. ${formatUsd(ai.story_reads_equivalent_cost_usd)} story plan reads`);
    } else if (ai.story_reads_tokens > 0) {
      costLine2.push(`incl. ${formatTokens(ai.story_reads_tokens)} story read tokens`);
    }
    if (!totalIsDirect && ai.equivalent_cost_usd != null) {
      const equivLabel = equivCostStatusLabel(ai.equivalent_cost_status);
      costLine2.push(ai.status === 'on_plan' ? `on plan · ${equivLabel}` : equivLabel);
    } else {
      costLine2.push(costStatusLabel(ai.status, { card: true, hasUsage }));
    }
    const costSub = costLine1.length ? costLine1.join(' · ') : costLine2.join(' · ');
    const costExtra = costLine1.length ? costLine2.join(' · ') : null;
    const costTone = !totalIsDirect && ai.equivalent_cost_usd != null
      ? (ai.equivalent_cost_status === 'partial' ? 'needs-you' : 'ready')
      : ai.status === 'partial' ? 'needs-you' : ai.status === 'unavailable' ? 'waiting' : 'ready';

    body.push(ctoRefreshBanner(Board));
    body.push(h('div', { class: 'cto-grid' },
      kpiCard(paceLabel, shippedValue, shippedSub, 'ready', shippedMix),
      kpiCard(`Start to merge${sampleWindow}`, cycleValue, cycleSub, 'moving'),
      kpiCard(`Autonomy & catches${sampleWindow}`, autonomyValue, autonomySub, 'needs-you', autonomyExtra),
      kpiCard(`AI cost${sampleWindow}`, costValue, costSub, costTone, costExtra)));
  }
  return h('section', {
    class: 'panel executive-summary',
    'aria-labelledby': 'executive-summary',
    'aria-busy': String(cto.status === 'loading'),
  }, h('h2', { id: 'executive-summary' }, 'Executive summary'), ...body);
}

function aiSpendAndEfficiency(Board) {
  const body = [];
  if (cto.status === 'loading' || cto.status === 'idle') {
    body.push(h('p', { class: 'range-note', 'aria-live': 'polite' }, 'Reading AI spend and efficiency records…'));
  } else if (cto.status === 'error' && !cto.data) {
    body.push(ctoErrorBox(Board, 'The board could not read the AI spend summary.'));
  } else if (cto.data) {
    const ai = cto.data.ai_cost || {};
    body.push(ctoRefreshBanner(Board));
    const totalTokens = ai.total_tokens ?? 0;
    const summaryParts = [];
    if (totalTokens > 0 || ai.total_cost_usd != null || ai.equivalent_cost_usd != null) {
      summaryParts.push(`${formatTokens(totalTokens) ?? '0'} reported tokens`);
      if (ai.total_cost_usd != null) {
        summaryParts.push(`${formatUsd(ai.total_cost_usd)} total`);
        summaryParts.push(costStatusLabel(ai.status));
      } else if (ai.equivalent_cost_usd != null) {
        summaryParts.push(`${formatUsd(ai.equivalent_cost_usd)} API equiv.`);
        const equivLabel = equivCostStatusLabel(ai.equivalent_cost_status);
        summaryParts.push(ai.status === 'on_plan' ? `on plan · ${equivLabel}` : equivLabel);
      } else {
        summaryParts.push(costStatusLabel(ai.status));
      }
      if (ai.story_reads_tokens > 0 || ai.story_reads_cost_usd != null || ai.story_reads_equivalent_cost_usd != null) {
        const readCost = ai.story_reads_cost_usd != null
          ? ` (${formatUsd(ai.story_reads_cost_usd)})`
          : ai.story_reads_equivalent_cost_usd != null
            ? ` (${formatUsd(ai.story_reads_equivalent_cost_usd)} API equiv.)`
            : '';
        summaryParts.push(`shared story cold reads: ${formatTokens(ai.story_reads_tokens ?? 0)} tokens${readCost}`);
      }
      body.push(h('p', { class: 'cto-summary' }, summaryParts.join(' · ')));
    } else {
      body.push(h('p', { class: 'cto-summary' }, 'No AI token usage reported in the analyzed merges.'));
    }

    const reworkTaxText = formatReworkTax(ai)
      || 'Rework tax unavailable — no round-tagged token receipts in the analyzed merges.';
    body.push(h('p', { class: 'cto-rework-tax' }, reworkTaxText));

    const activityMap = new Map((Array.isArray(ai.by_activity) ? ai.by_activity : []).map((row) => [row.activity, row]));
    const stageRows = ACTIVITY_ORDER.map((key) => activityMap.get(key) || {
      activity: key, tokens: 0, cost_usd: null, cost_status: 'unavailable', attempts: 0,
    });
    const maxStageTokens = Math.max(1, ...stageRows.map((row) => row.tokens || 0));
    const stageList = h('ul', { class: 'cto-stages' }, stageRows.map((row) => {
      const stageMetaParts = [row.reported_attempts === 0 ? 'unreported' : `${formatTokens(row.tokens ?? 0)} tokens`];
      if (row.cost_usd != null) {
        stageMetaParts.push(formatUsd(row.cost_usd), costStatusLabel(row.cost_status));
      } else if (row.equivalent_cost_usd != null) {
        const equivLabel = equivCostStatusLabel(row.equivalent_cost_status);
        stageMetaParts.push(
          formatUsd(row.equivalent_cost_usd),
          row.cost_status === 'on_plan' ? `on plan · ${equivLabel}` : equivLabel,
        );
      } else {
        stageMetaParts.push(costStatusLabel(row.cost_status));
      }
      const stageMeta = stageMetaParts.filter(Boolean).join(' · ');
      return h('li', {},
        h('span', { class: 'cto-cat-name' }, ACTIVITY_LABELS[row.activity] || row.activity),
        h('span', { class: 'meter cto-cat-meter', 'aria-hidden': 'true' },
          h('span', { '--w': `${((row.tokens || 0) / maxStageTokens) * 100}%` })),
        h('span', { class: 'cto-stage-meta' }, stageMeta));
    }));

    const modelRows = Array.isArray(ai.by_model) ? ai.by_model : [];
    const modelContent = modelRows.length
      ? h('div', { class: 'table-scroll', tabindex: '0', role: 'region', 'aria-label': 'Usage by model' },
        h('table', { class: 'cto-model-table' },
          h('thead', {}, h('tr', {},
            h('th', { scope: 'col' }, 'Model'),
            h('th', { scope: 'col', class: 'num' }, 'Runs'),
            h('th', { scope: 'col', class: 'num' }, 'Tokens'),
            h('th', { scope: 'col' }, 'Est. cost'))),
          h('tbody', {}, modelRows.map((row) => {
            const hasReported = row.reported_attempts != null ? row.reported_attempts > 0 : (row.tokens ?? 0) > 0;
            const tokenText = hasReported ? (formatTokens(row.tokens ?? 0) ?? '0') : 'unreported';
            const tokenTitle = hasReported && (row.tokens ?? 0) >= 1_000_000
              ? { title: `${row.tokens.toLocaleString('en-US')} tokens` }
              : {};
            const costText = row.cost_usd != null
              ? `${formatUsd(row.cost_usd)} (${costStatusLabel(row.cost_status)})`
              : row.equivalent_cost_usd != null
                ? `${formatUsd(row.equivalent_cost_usd)} (${equivCostStatusLabel(row.equivalent_cost_status)})`
                : costStatusLabel(row.cost_status);
            return h('tr', {},
              h('th', { scope: 'row', class: 'cto-model-name' }, plain(row.model) || 'unknown'),
              h('td', { class: 'num' }, String(row.attempts ?? 0)),
              h('td', { class: 'num', ...tokenTitle }, tokenText),
              h('td', {}, costText));
          }))))
      : h('p', { class: 'range-note' }, 'No model usage reported yet.');

    body.push(h('div', { class: 'cto-quality-grid' },
      h('div', { class: 'cto-quality-col' },
        h('h3', { class: 'cto-subhead' }, 'Usage by stage'),
        stageList),
      h('div', { class: 'cto-quality-col' },
        h('h3', { class: 'cto-subhead' }, 'Usage by model'),
        modelContent)));
  }
  return h('section', {
    class: 'panel ai-spend',
    'aria-labelledby': 'ai-spend-efficiency',
    'aria-busy': String(cto.status === 'loading'),
  }, h('h2', { id: 'ai-spend-efficiency' }, 'AI spend and efficiency'), ...body);
}

function reworkCounts(item) {
  const parts = [];
  if (item.extra_rounds > 0) parts.push(plural(item.extra_rounds, 'extra round', 'extra rounds'));
  if (item.ci_failures > 0) parts.push(plural(item.ci_failures, 'CI failure', 'CI failures'));
  return parts.join(' · ') || 'No rework recorded';
}

function qualityAndRework(Board) {
  const body = [];
  if (cto.status === 'loading' || cto.status === 'idle') {
    body.push(h('p', { class: 'range-note', 'aria-live': 'polite' }, 'Reading quality and rework records…'));
  } else if (cto.status === 'error' && !cto.data) {
    body.push(ctoErrorBox(Board, 'The board could not read the quality summary.'));
  } else if (cto.data) {
    const d = cto.data;
    const extraRounds = d.total_extra_rounds ?? 0;
    const ciFailures = d.total_ci_failures ?? 0;
    const cleanRate = formatPct(d.first_pass_clean_rate);
    const cleanCount = d.first_pass_clean ?? 0;
    const reviewed = d.reviewed_items ?? 0;
    const counts = d.categories || {};
    const names = [...new Set([...CTO_CATEGORIES, ...Object.keys(counts)])];
    const maxCount = Math.max(1, ...names.map((name) => counts[name] || 0));
    const ciSummary = d.ci_failed_items > 0
      ? `${plural(ciFailures, 'failed CI wait', 'failed CI waits')} (${plural(d.ci_failed_items, 'merge', 'merges')})`
      : plural(ciFailures, 'CI failure', 'CI failures');
    body.push(ctoRefreshBanner(Board));
    body.push(h('p', { class: 'cto-summary' },
      `${cleanRate} first-pass clean (${cleanCount} of ${reviewed}) · ${blockingIssuesLabel(d)} · ${plural(extraRounds, 'extra round', 'extra rounds')} · ${ciSummary}`));
    if (d.partial_history) {
      body.push(h('p', { class: 'range-note' },
        'Some older rounds only record summary counts, so category totals may be partial.'));
    }
    const categoryRows = names.map((name) => {
      const value = counts[name] || 0;
      return h('li', {},
        h('span', { class: 'cto-cat-name' }, name),
        h('span', { class: 'meter cto-cat-meter', 'aria-hidden': 'true' },
          h('span', { '--w': `${(value / maxCount) * 100}%` })),
        h('span', { class: 'cto-cat-count' }, String(value)));
    });
    const reworkItems = Array.isArray(d.rework_items) ? d.rework_items : [];
    const reworkList = reworkItems.length
      ? h('ul', { class: 'cto-rework-list' }, reworkItems.map((item) => {
        const title = plain(item.title) || 'Merged change';
        return h('li', {},
          h('details', { class: 'cto-rework-disclosure' },
            h('summary', { class: 'cto-rework-title', title }, title),
            h('p', { class: 'cto-rework-full' }, title)),
          h('span', { class: 'cto-rework-meta' }, reworkCounts(item)));
      }))
      : null;
    if (reworkList) {
      reworkList.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape') return;
        const open = event.target.closest('details[open]');
        if (!open) return;
        open.open = false;
        open.querySelector('summary')?.focus();
      });
    }
    const reworkContent = reworkList
      || h('p', { class: 'range-note' }, 'No rework rounds or CI failures in the analyzed merges.');
    body.push(h('div', { class: 'cto-quality-grid' },
      h('div', { class: 'cto-quality-col' },
        h('h3', { class: 'cto-subhead' }, 'Findings by category'),
        h('ul', { class: 'cto-categories' }, categoryRows)),
      h('div', { class: 'cto-quality-col' },
        h('h3', { class: 'cto-subhead' }, 'Most rework'),
        reworkContent)));
  }
  return h('section', {
    class: 'panel quality-rework',
    'aria-labelledby': 'quality-and-rework',
    'aria-busy': String(cto.status === 'loading'),
  }, h('h2', { id: 'quality-and-rework' }, 'Quality and rework'), ...body);
}

function rangeQueryUrl() {
  const params = new URLSearchParams({ page: 'item-time', preset: range.preset });
  if (range.preset === 'custom') {
    params.set('from', range.from);
    params.set('to', range.to);
  }
  return `board.json${TOKEN}&${params.toString()}`;
}

function updateRangePanel(Board) {
  const live = document.querySelector('.insights .time-range');
  if (live) Board.patch(live, whereTimeWent(Board));
}

async function fetchRange(Board, { background = false } = {}) {
  if (background && range.inFlight) {
    range.pendingRefresh = true;
    return;
  }
  const mine = ++range.asked;
  range.inFlight = background ? 'background' : 'foreground';
  range.pendingRefresh = false;
  if (!background) {
    range.status = 'loading';
    range.error = '';
    range.refreshError = '';
    updateRangePanel(Board);
  }
  try {
    const answer = await Board.read('item-time', rangeQueryUrl());
    const text = await answer.text();
    if (mine !== range.asked) return;
    if (!answer.ok) {
      let reason = '';
      try {
        reason = JSON.parse(text).error || '';
      } catch {}
      if (answer.status === 400) {
        range.status = 'invalid';
        range.error = reason || 'Enter both dates in YYYY-MM-DD format.';
        range.refreshError = '';
        range.data = null;
      } else if (background && range.data) {
        range.status = 'ready';
        range.refreshError = 'Could not refresh this range. Showing the last read totals.';
      } else {
        range.status = 'error';
        range.error = reason || 'The board could not read the records.';
        range.refreshError = '';
        range.data = null;
      }
      updateRangePanel(Board);
      return;
    }
    const data = JSON.parse(text);
    if (mine !== range.asked) return;
    if (background && range.data && data.incomplete && !data.items.length) {
      range.status = 'ready';
      range.refreshError = 'Could not refresh this range. Showing the last read totals.';
    } else {
      range.data = data;
      range.status = 'ready';
      range.error = '';
      range.refreshError = '';
    }
    updateRangePanel(Board);
  } catch (error) {
    if (mine !== range.asked) return;
    if (background && range.data) {
      range.status = 'ready';
      range.refreshError = error instanceof TypeError
        ? 'The board cannot reach its server. Showing the last read totals.'
        : 'Could not refresh this range. Showing the last read totals.';
    } else {
      range.status = 'error';
      range.error = error instanceof TypeError
        ? 'The board cannot reach its server. Start the board again from the terminal.'
        : 'The board could not read the records.';
      range.refreshError = '';
      range.data = null;
    }
    updateRangePanel(Board);
  } finally {
    if (mine === range.asked) {
      range.inFlight = null;
      if (range.pendingRefresh && Board.page === 'insights' && range.status !== 'invalid') {
        range.pendingRefresh = false;
        fetchRange(Board, { background: true });
      }
    }
  }
}

function selectPreset(Board, preset) {
  range.preset = preset;
  if (preset === 'custom') {
    if (!range.from || !range.to) {
      const today = new Date().toISOString().slice(0, 10);
      range.from = range.data?.from || today;
      range.to = range.data?.to || today;
    }
    if (range.status === 'ready' && range.data?.from === range.from && range.data?.to === range.to) {
      updateRangePanel(Board);
      return;
    }
  }
  fetchRange(Board);
}

function rangeItemRow(item) {
  const detail = timeBreakdown(item.item_time);
  const total = item.item_time?.total_seconds;
  const totalText = detail.querySelector('h3 strong')?.textContent
    || (total === 0 ? '0 min' : 'Time unknown');
  const miniBar = detail.querySelector('.time-bar')?.cloneNode(true) || null;
  if (miniBar) {
    miniBar.removeAttribute('role');
    miniBar.removeAttribute('aria-label');
    miniBar.setAttribute('aria-hidden', 'true');
  }
  return h('li', {},
    h('details', { class: 'range-item', 'data-item': item.id },
      h('summary', {},
        h('span', { class: 'range-chevron', 'aria-hidden': 'true' }, svgIcon(['M6 4l4 4-4 4'])),
        h('span', { class: 'range-item-info' },
          h('span', { class: 'range-item-title' }, plain(item.title) || item.id),
          h('small', { class: 'range-item-meta' }, itemMeta(item))),
        h('span', { class: 'range-item-bar', 'aria-hidden': 'true' }, miniBar),
        h('span', { class: 'range-item-total' }, totalText)),
      h('div', { class: 'range-item-detail' }, detail)));
}

function whereTimeWent(Board) {
  const presetGroup = h('div', { class: 'range-presets', role: 'group', 'aria-label': 'Date range' },
    PRESETS.map(([id, label]) => {
      const btn = h('button', { type: 'button', 'data-preset': id, 'aria-pressed': String(range.preset === id) }, label);
      btn.addEventListener('click', () => selectPreset(Board, id));
      return btn;
    }));

  const dateText = range.data?.from && range.data?.to
    ? [h('strong', {}, `${fullDay(range.data.from)} to ${fullDay(range.data.to)}`), ' · finished work only. Dates are UTC and both end days count.']
    : ['Finished work only. Dates are UTC and both end days count.'];
  const dateLine = h('p', { class: 'range-dates' },
    svgIcon(['M2.5 5.5h11', 'M5 2v2', 'M11 2v2', 'M3 3.5h10a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1z']),
    h('span', {}, ...dateText));

  let customControls = null;
  if (range.preset === 'custom') {
    const fromInput = h('input', { id: 'range-from', type: 'date', name: 'from' });
    const toInput = h('input', { id: 'range-to', type: 'date', name: 'to' });
    fromInput.value = range.from;
    toInput.value = range.to;
    fromInput.addEventListener('change', (event) => {
      range.from = event.target.value;
      fetchRange(Board);
    });
    toInput.addEventListener('change', (event) => {
      range.to = event.target.value;
      fetchRange(Board);
    });
    customControls = h('div', { class: 'range-custom' },
      h('div', { class: 'range-field' }, h('label', { for: 'range-from' }, 'From (UTC)'), fromInput),
      h('div', { class: 'range-field' }, h('label', { for: 'range-to' }, 'To (UTC)'), toInput));
  }

  const body = [];
  if (range.status === 'loading' || range.status === 'idle') {
    body.push(h('p', { class: 'range-note', 'aria-live': 'polite' }, 'Reading finished work for this range…'));
  } else if (range.status === 'invalid') {
    body.push(h('p', { class: 'range-alert', role: 'alert' }, range.error));
  } else if ((range.status === 'error' && !range.data) || (range.data?.incomplete && !range.data.items.length)) {
    const retry = h('button', { type: 'button', class: 'range-action' }, 'Try again');
    retry.addEventListener('click', () => fetchRange(Board));
    body.push(h('div', { class: 'range-state', role: 'alert' },
      h('p', { class: 'range-state-title' }, 'The board could not read the records.'),
      h('p', {}, range.error && range.error !== 'The board could not read the records.'
        ? range.error : 'Check the GitHub connection or try another range.'),
      retry));
  } else if (range.data) {
    if (range.refreshError) {
      const retry = h('button', { type: 'button', class: 'range-action' }, 'Try again');
      retry.addEventListener('click', () => fetchRange(Board, { background: true }));
      body.push(h('div', { class: 'range-refresh-alert', role: 'alert' },
        h('p', {}, range.refreshError), retry));
    }
    if (!range.data.items.length) {
      const span = range.data.from === range.data.to
        ? `on ${day(range.data.from)}` : `between ${day(range.data.from)} and ${day(range.data.to)}`;
      const fallbackPreset = range.preset === 'last-30-days' ? 'this-release' : 'last-30-days';
      const fallbackLabel = fallbackPreset === 'last-30-days' ? 'Show the last 30 days' : 'Show this release';
      const action = h('button', { type: 'button', class: 'range-action' }, fallbackLabel);
      action.addEventListener('click', () => selectPreset(Board, fallbackPreset));
      body.push(
        h('p', { class: 'range-summary' }, h('strong', { class: 'range-total' }, '0 min'), ' across 0 items'),
        h('p', {}, `No work finished ${span}. Choose a longer range.`),
        action);
    } else {
      const { items, counts, total_seconds: totalSeconds, seconds, incomplete, missing_elapsed_count: missing } = range.data;
      const allMissing = missing === items.length && totalSeconds === 0;
      const breakdown = timeBreakdown(allMissing
        ? { total_seconds: null, seconds: null }
        : { total_seconds: totalSeconds, seconds });
      const totalLabel = breakdown.querySelector('h3 strong')?.textContent
        || (allMissing ? 'Time unknown' : '0 min');
      if (breakdown.firstChild?.firstChild) breakdown.firstChild.firstChild.textContent = 'All items ';

      body.push(h('p', { class: 'range-summary' },
        h('strong', { class: 'range-total' }, totalLabel),
        ` across ${plural(items.length, 'item', 'items')}${kindCounts(counts)}`));
      if (incomplete) {
        body.push(h('p', { class: 'range-alert', 'aria-live': 'polite' },
          'Some finished work in this range could not be read. Totals show only the records the board could read.'));
      }
      if (missing > 0) {
        body.push(h('p', { class: 'range-note' },
          `${plural(missing, 'item', 'items')} in this range ${missing === 1 ? 'has' : 'have'} no recorded start or end time and ${missing === 1 ? 'is' : 'are'} not in the total above.`));
      }
      body.push(h('p', { class: 'range-explain' },
        svgIcon(['M8 14A6 6 0 1 0 8 2a6 6 0 0 0 0 12z', 'M8 7v4', 'M8 5h.01']),
        h('span', {}, 'Each item counts once. A story includes its parts so they are not added again. A part is counted on its own when its story is not finished in this range.')));
      body.push(breakdown);

      const list = h('ul', { class: 'range-list' }, items.map(rangeItemRow));
      list.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape') return;
        const open = event.target.closest('details[open]');
        if (!open) return;
        open.open = false;
        open.querySelector('summary')?.focus();
      });
      body.push(h('div', { class: 'range-items' },
        h('h3', { class: 'range-items-head' }, 'Items in this range, newest first'),
        list));
    }
  }

  return h('section', {
    class: 'panel time-range',
    'aria-labelledby': 'where-time-went',
    'aria-busy': String(range.status === 'loading'),
  }, h('h2', { id: 'where-time-went' }, 'Where time went'), presetGroup, dateLine, customControls, ...body);
}

function weekly(trends) {
  const body = [];
  if (!trends) {
    body.push(h('p', {}, 'Merged work per week: unknown. The board could not read the merged pull requests.'));
  } else if (trends.team.every((week) => week && !merged(week))) {
    body.push(h('p', {}, 'Nothing merged in the last six weeks. Merged work shows here by week and by person.'));
  } else {
    const colour = (n) => `var(--person-${(n % COLOURS) + 1})`;
    const most = Math.max(1, ...trends.team.map(merged));
    body.push(h('ul', { class: 'legend', 'aria-label': 'People' },
      trends.people.map((person, n) => h('li', { '--swatch': colour(n) }, person.name)),
      h('li', { class: 'around' }, 'around Forge')));
    body.push(h('div', { class: 'chart' },
      h('div', { class: 'bars', '--count': trends.weeks.length }, trends.weeks.map((start, w) => {
        const team = trends.team[w];
        if (!team) {
          return h('div', { role: 'img', 'aria-label': `Week of ${day(start)}: unknown` }, h('span', { class: 'total' }, 'unknown'));
        }
        const parts = trends.people.map((person) => `${person.name} ${person.weeks[w]?.through ?? 'unknown'}`);
        return h('div', { role: 'img', 'aria-label': `Week of ${day(start)}: ${merged(team)} merged (${parts.join(', ')}, around Forge ${team.around})` },
          h('span', { class: 'total', 'aria-hidden': 'true' }, merged(team)),
          h('div', { class: 'stack', 'aria-hidden': 'true', '--h': `${(merged(team) / most) * 100}%` },
            trends.people.map((person, n) => h('span', { '--n': person.weeks[w]?.through || 0, '--swatch': colour(n) })),
            h('span', { class: 'around', '--n': team.around })));
      })),
      h('div', { class: 'weeks', 'aria-hidden': 'true', '--count': trends.weeks.length }, trends.weeks.map((start) => h('span', {}, day(start))))));
  }
  return h('section', { class: 'panel', 'aria-labelledby': 'merged-per-week' }, h('h2', { id: 'merged-per-week' }, 'Merged per week'), ...body);
}

function ctoPersonIndex() {
  const byLogin = new Map();
  const byName = new Map();
  const rows = cto.status === 'ready' && Array.isArray(cto.data?.people) ? cto.data.people : [];
  for (const person of rows) {
    if (person.login) byLogin.set(login(person.login), person);
    if (person.name) byName.set(String(person.name).toLowerCase(), person);
  }
  return { byLogin, byName, rows };
}

function formatAiUsagePerMerge(ctoPerson) {
  if (!ctoPerson) return 'unknown';
  if (ctoPerson.cost_per_merge_usd != null) {
    return `${formatUsd(ctoPerson.cost_per_merge_usd)} (${costStatusLabel(ctoPerson.cost_status)})`;
  }
  if (ctoPerson.equivalent_cost_per_merge_usd != null) {
    return `${formatUsd(ctoPerson.equivalent_cost_per_merge_usd)} (${equivCostStatusLabel(ctoPerson.equivalent_cost_status)})`;
  }
  if (ctoPerson.tokens_per_merge != null) {
    return `${formatTokens(ctoPerson.tokens_per_merge)} tokens (${costStatusLabel(ctoPerson.cost_status)})`;
  }
  if (ctoPerson.cost_status === 'on_plan') return 'on plan';
  return 'unavailable';
}

function people(view) {
  lastPeopleView = view;
  const all = rows(view);
  const trends = view.team.trends;
  const found = new Map((trends?.people || []).map((person) => [login(person.login || person.name), { ...person }]));
  for (const row of all) {
    const who = login(row.owner || row.developer_login);
    if (who && !found.has(who)) found.set(who, { name: row.owner || row.developer_login, login: who });
  }
  const ctoPeople = ctoPersonIndex();
  // A week GitHub could not count in full is unknown, and so is every six-week sum that includes it.
  const counted = (weeks) => (trends && weeks?.length === trends.weeks.length && weeks.every(Boolean)
    ? weeks.reduce((sum, week) => sum + merged(week), 0) : null);
  const team = counted(trends?.team);
  const weekCount = trends?.weeks?.length || 6;
  const listed = [...found].sort((a, b) => a[1].name.localeCompare(b[1].name, undefined, { sensitivity: 'base' }) || a[0].localeCompare(b[0]));
  if (!listed.length) {
    return h('section', { class: 'panel', 'aria-labelledby': 'people' }, h('h2', { id: 'people' }, 'People'),
      h('p', {}, 'No one has merged or owns work yet. Each person who does shows here with their share of the team\'s work.'));
  }
  const mine = (who, row) => login(row.owner || row.developer_login) === who;
  return h('section', { class: 'panel people', 'aria-labelledby': 'people' }, h('h2', { id: 'people' }, 'People'),
    h('div', { class: 'table-scroll', tabindex: '0', role: 'region', 'aria-label': 'People efficiency table' },
      h('table', { class: 'people-table' },
        h('thead', {}, h('tr', {},
          h('th', { scope: 'col' }, 'Person · alphabetical'),
          h('th', { scope: 'col', class: 'num' }, 'Open'),
          h('th', { scope: 'col', class: 'num' }, 'Stories'),
          h('th', { scope: 'col', class: 'num' }, 'Shipped (6w)'),
          h('th', { scope: 'col' }, 'Share'),
          h('th', { scope: 'col', class: 'num' }, 'Median cycle'),
          h('th', { scope: 'col', class: 'num' }, 'First-pass clean'),
          h('th', { scope: 'col', class: 'num' }, 'Touches / merge'),
          h('th', { scope: 'col' }, 'AI usage / merge'))),
        h('tbody', {}, listed.map(([who, person]) => {
          const theirs = person.weeks ? counted(person.weeks) : team === null ? null : 0; // owns work, merged none
          const share = team && theirs !== null ? Math.round((theirs / team) * 100) : team === 0 ? 0 : null;
          const ctoPerson = ctoPeople.byLogin.get(who) || ctoPeople.byName.get(String(person.name).toLowerCase()) || null;
          const shippedCount = ctoPerson?.shipped_6w ?? theirs;
          const perWeek = ctoPerson?.merges_per_week != null
            ? ctoPerson.merges_per_week
            : shippedCount !== null ? Number((shippedCount / weekCount).toFixed(1)) : null;
          const shippedText = shippedCount === null ? 'unknown' : `${shippedCount} (${perWeek}/wk)`;
          const cycleText = ctoPerson ? formatCycle(ctoPerson.median_cycle_seconds) : 'unknown';
          const cleanText = ctoPerson ? formatPct(ctoPerson.first_pass_clean_rate) : 'unknown';
          const touchesText = ctoPerson ? formatTouches(ctoPerson.median_human_touches) : 'unknown';
          const aiText = formatAiUsagePerMerge(ctoPerson);
          return h('tr', {},
            h('th', { scope: 'row', class: 'who' }, person.name, ' ', h('small', {}, `@${person.login || who}`)),
            h('td', { class: 'num' }, all.filter((row) => row.kind !== 'story' && !FINISHED.includes(row.stage) && mine(who, row)).length),
            h('td', { class: 'num' }, all.filter((row) => row.kind === 'story' && row.stage !== 'done' && mine(who, row)).length),
            h('td', { class: 'num' }, shippedText),
            h('td', {}, h('span', { class: 'share' },
              h('span', { class: 'meter', 'aria-hidden': 'true' }, h('span', { '--w': `${share ?? 0}%` })),
              h('b', {}, share === null ? 'unknown' : `${share}%`))),
            h('td', { class: 'num' }, cycleText),
            h('td', { class: 'num' }, cleanText),
            h('td', { class: 'num' }, touchesText),
            h('td', {}, aiText));
        })))));
}

function heaviestMerges(usage) {
  return h('section', { class: 'panel merge-usage', 'aria-labelledby': 'heaviest-merges' },
    h('h2', { id: 'heaviest-merges' }, 'Heaviest merges'),
    h('p', {}, 'Reported tokens from merges in the last six weeks.'),
    !usage && h('p', {}, 'The board could not read merged pull requests. Check the GitHub connection.'),
    usage?.partial && h('p', {}, 'Some merges may be missing. A weekly search reached its limit.'),
    usage && !usage.groups.length && h('p', {}, usage.partial
      ? 'None of the merges the board read reported tokens.'
      : 'No recent merges reported tokens.'),
    usage?.groups.map((group, index) => {
      const id = `merge-model-${index}`;
      const columns = ['Pull request', 'Stage', 'Tokens', 'Run coverage'];
      const listed = group.rows.map((row) => h('tr', {},
        h('th', { scope: 'row' }, h('a', { href: row.url }, plain(row.title) || 'Open pull request')),
        h('td', {}, row.stage),
        h('td', { class: 'num' }, formatTokens(row.tokens) ?? '0'),
        h('td', {}, row.runs == null ? 'Run coverage unavailable' : `${row.reported} of ${row.runs} runs reported`)));
      return h('div', {},
        h('h3', { id }, group.model ?? 'Model unavailable'),
        h('div', { class: 'table-scroll' },
          h('table', { class: 'merge-usage-table', 'aria-labelledby': id },
            h('thead', {}, h('tr', {}, columns.map((label) =>
              h('th', { scope: 'col', class: label === 'Tokens' ? 'num' : '' }, label)))),
            h('tbody', {}, listed))));
    }));
}

export function install(Board) {
  Board.screens.insights = (main) => load(Board, 'insights', main, (view) => {
    const version = Board.snapshot?.snapshot?.version ?? null;
    if (cto.status === 'idle' || (cto.status === 'error' && !cto.inFlight)) {
      cto.snapshotVersion = version;
      fetchCto(Board, { background: Boolean(cto.data) });
    } else if (version !== cto.snapshotVersion || cto.refreshError) {
      cto.snapshotVersion = version;
      fetchCto(Board, { background: true });
    }
    if (range.status === 'idle' || (range.status === 'error' && !range.inFlight)) {
      range.snapshotVersion = version;
      fetchRange(Board, { background: Boolean(range.data) });
    } else if (range.status !== 'invalid' && (version !== range.snapshotVersion || range.refreshError)) {
      range.snapshotVersion = version;
      fetchRange(Board, { background: true });
    }
    return h('div', { class: 'insights' }, h('h1', { class: 'hidden' }, 'Insights'),
      executiveSummary(Board), aiSpendAndEfficiency(Board), qualityAndRework(Board),
      whereTimeWent(Board), weekly(view.team.trends), people(view), heaviestMerges(view.team.heaviest_merges));
  });
}
