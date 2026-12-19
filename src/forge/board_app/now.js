// The Now screen: what needs you, the parts and fixes in flight as one-line cards in five stages or a
// queue, the stories with their parts and owners (or, in Me, this laptop's live runs), and four figures.
// Every item stays reachable: a long stage or list ends in a button that opens all of it beside the cards.

const STAGES = [['planned', 'Planned'], ['building', 'Building'], ['review', 'Review'], ['ready', 'Ready'],
  ['merged', 'Merged']];
const STAGE_OF = {
  unstarted: 'planned', started: 'planned', 'Not started': 'planned', Waiting: 'planned', 'Can start now': 'planned',
  working: 'building', fixing: 'building', 'checks failed': 'building',
  reviewing: 'review', 'waiting for checks': 'review', hotspot: 'review',
  ready: 'ready', merged: 'merged', done: 'merged',
};
const VERB = { approval: 'Approve', 'worker question': 'Answer', 'owner question': 'Answer', merge: 'Merge', 'failed run': 'Fix', 'checks failed': 'Fix' }; // every other wait: Decide
const KINDS = [['all', 'All'], ['task', 'Story parts'], ['fix', 'Fixes']];
const RUN = { work: 'Building', worker: 'Building', review: 'Reviewing', read: 'Reading the plan', test: 'Testing', ask: 'Answering a question' };
const CARDS = 4; // per stage, then "and N more"
const STORIES = 5;
const ASKS = 3;
const MERGED = 3;
const WEEK = 7 * 86400 * 1000;

let Board;
let kind = 'all';
let list = null; // {key, title, entries}: a full list open beside the cards

export function install(board) {
  Board = board;
  const sheet = document.createElement('link');
  sheet.rel = 'stylesheet';
  sheet.href = `now.css${location.search}`;
  document.head.append(sheet);
  Board.screens.now = render;
}

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (name === 'class') node.className = value;
    else if (name === 'onclick') node.addEventListener('click', value);
    else node.setAttribute(name, value === true ? '' : value);
  }
  node.append(...children.flat().filter((child) => child != null && child !== false));
  return node;
}

const same = (a, b) => Boolean(a && b) && a.replace(/^@/, '').toLowerCase() === b.replace(/^@/, '').toLowerCase();
const key = (id) => id.split('/')[0];

function hours(seconds) {
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  if (seconds < 48 * 3600) return `${+(seconds / 3600).toFixed(1)} h`;
  return `${+(seconds / 86400).toFixed(1)} d`;
}

// Everything the screen shows, for the Team view or only the viewer's items in the Me view.
function facts(snapshot) {
  const viewer = Board.view === 'me' ? snapshot.viewer || '' : null;
  const mine = (row) => viewer === null || [row.owner, row.developer_login, row.started_by_login].some((who) => same(who, viewer));
  const stories = snapshot.items.filter((row) => row.kind === 'story');
  const rows = snapshot.items.flatMap((row) => (row.kind === 'story' ? row.children : [row]));
  const known = new Set(rows.map((row) => row.id));
  const maps = (snapshot.dependency_maps || []).filter((map) => map.id !== 'fixes');
  const readiness = new Map(maps.flatMap((map) => map.parts.map((part) => [part.id, part.status])));
  // Parts no one has started are on the plan only; they wait in Planned beside the started ones.
  const planned = maps.filter((map) => map.stage !== 'done').flatMap((map) => map.parts)
    .filter((part) => !known.has(part.id) && STAGE_OF[part.status] === 'planned')
    .map((part) => ({ id: part.id, kind: 'task', title: part.title, owner: part.owner, stage: part.status }));
  const owners = new Map([
    ...maps.flatMap((map) => map.parts.map((part) => ({ ...part, owner: part.owner || map.owner }))),
    ...rows.filter((row) => row.owner || row.developer_login || row.started_by_login),
  ].map((row) => [row.id, row]));
  const cards = [...rows, ...planned].map((row) => row.stage === 'unstarted'
    ? { ...row, stage: readiness.get(row.id) || row.stage } : row)
    .filter(mine).filter((row) => kind === 'all' || row.kind === kind);
  const queue = (snapshot.queue || []).filter((row) => viewer === null || mine(owners.get(row.key) || {}));
  const stages = Object.fromEntries(STAGES.map(([name]) => [name, []]));
  for (const row of cards) stages[STAGE_OF[row.stage] || 'planned'].push(row);
  stages.planned.sort((a, b) => (b.stage === 'Can start now') - (a.stage === 'Can start now'));
  stages.merged.sort((a, b) => (b.merged_at || '').localeCompare(a.merged_at || ''));
  const recent = stages.merged.filter((row) => Date.now() - Date.parse(row.merged_at) < WEEK);
  stages.merged = recent; // one set: the header, the titles and "and N more" all count the last 7 days
  const counted = snapshot.team.counts.finished_last_7_days;
  const timed = recent.filter((row) => row.total_seconds != null);
  const waited = timed.reduce((sum, row) => sum + (row.time_breakdown.waiting_for_owner || 0)
    + (row.time_breakdown.nothing_running || 0), 0);
  const total = timed.reduce((sum, row) => sum + row.total_seconds, 0);
  const waitingKnown = timed.every((row) => row.time_breakdown.waiting_for_owner != null
    || row.time_breakdown.nothing_running != null);
  const ids = new Set([...stories.filter(mine), ...cards].map((row) => row.id));
  return {
    viewer, stages, queue, owners, signoff: snapshot.signoff || { line: '', open: [] },
    asks: snapshot.team.needs_you.filter((ask) => viewer === null || ask.kind === 'run'
      || (ask.question && ask.recipient_login ? same(ask.recipient_login, viewer) : ids.has(ask.id))), // a failed run has no owner
    nightlyFullRun: snapshot.team.nightly_full_run || null,
    merged: viewer === null ? (kind === 'all' ? counted.parts + counted.fixes : counted[kind === 'task' ? 'parts' : 'fixes'])
      : recent.length,
    dailyMedian: snapshot.daily_start_to_merge?.[Board.view === 'me' ? 'me' : 'team']?.[kind]?.line
      || 'No measured merges today (UTC)',
    waiting: total && waitingKnown ? `${+(100 * waited / total).toFixed(1)}%` : 'unknown',
    red: cards.filter((row) => row.gates?.ci?.status === 'red' && STAGE_OF[row.stage] !== 'merged').length,
    stories: maps.filter((map) => !['done', 'needs a spec'].includes(map.stage))
      .map((map) => ({ ...map, owner: stories.find((row) => row.id === map.id)?.owner || map.owner }))
      .filter(mine),
    runs: (snapshot.lanes?.agents?.entries || []).filter((run) => run.repo_root === snapshot.repo_root),
  };
}

function open(item) {
  return () => Board.openDrawer(item.id);
}

function card(row, focus = `card:${row.id}`) {
  const note = row.stage === 'Can start now' ? 'can start' : row.stage === 'checks failed' ? 'checks failed' : null;
  const idle = row.stalled && typeof row.idle_seconds === 'number' ? `idle ${hours(row.idle_seconds)}` : null;
  return el('button', { type: 'button', class: 'chip', 'data-tone': STAGE_OF[row.stage] || 'planned',
    'data-stage': row.stage, 'data-focus': focus, onclick: open(row) },
  el('span', { class: 'chip-title', title: row.title }, row.title),
  el('span', { class: 'chip-meta' }, el('span', { class: 'key' }, row.kind === 'fix' ? 'Fix' : key(row.id)),
    note && el('span', { class: 'now-tag', 'data-note': note }, note),
    idle && el('span', { class: 'now-tag', 'data-note': 'idle' }, idle)));
}

function mergedButton(row, focus) {
  const detail = row.kind === 'task' ? [row.part_position, row.story_status].filter(Boolean) : [];
  return el('button', { type: 'button', class: 'merged-button', title: row.title, 'data-focus': focus, onclick: open(row) },
    row.title, detail.length > 0 && el('span', { class: 'merged-detail' },
      detail.join(' · '), ' · ', el('span', { class: 'key' }, key(row.id))));
}

function more(name, title, entries, shown) {
  if (entries.length <= shown) return null;
  return el('button', { type: 'button', class: 'now-more', 'data-focus': `more:${name}`, 'aria-haspopup': 'dialog',
    onclick: () => { list = { key: name, title, entries }; Board.screens.now(...last); } },
  `and ${entries.length - shown} more`);
}

// A failed full test run has no item to open: its row says whether a fix is under way and opens the run on GitHub.
// The run's address is in the row's drawing (data-url), so a newer failed run with the same words replaces the row.
function ask(entry) {
  const verb = VERB[entry.reason] || 'Decide';
  const run = entry.kind === 'run';
  const place = run ? (entry.fixing ? 'Fix in progress' : 'Full test run') : entry.kind === 'fix' ? 'Fix' : key(entry.id);
  return el('button', { type: 'button', class: 'ask', 'data-focus': `ask:${entry.id}:${entry.reason}`,
    'data-url': run && entry.url,
    onclick: run && entry.url ? () => window.open(entry.url, '_blank', 'noopener') : open(entry) },
    el('span', { class: 'ask-head' }, el('span', { class: 'verb' }, verb), el('span', { class: 'key' }, place)),
    el('span', { class: 'ask-title', title: entry.title }, entry.title),
    entry.reason === 'checks failed' && el('span', { class: 'ask-why' }, entry.detail),
    entry.question && el('span', { class: 'ask-why' }, entry.question,
      entry.question_accepted ? null : ' Desktop notice pending.'));
}

function nightly(shown) {
  const status = shown.nightlyFullRun;
  if (!status?.title) return null;
  return el('section', { class: 'ask', 'aria-label': status.title },
    el('span', { class: 'ask-title' }, status.title),
    el('span', { class: 'ask-why' }, status.detail),
    status.url && el('a', { class: 'now-more', href: status.url, target: '_blank', rel: 'noopener noreferrer',
      'data-focus': 'nightly-full-run-link' }, status.link_label || 'Open GitHub Actions'));
}

function strip(shown) {
  const count = shown.asks.length;
  return el('section', { class: 'needs', 'aria-label': 'Needs you' },
    el('p', { class: 'needs-count' }, shown.viewer ? el('span', { class: 'now-who' }, `@${shown.viewer.replace(/^@/, '')}`) : null,
      el('strong', {}, String(count)), ' ', count === 1 ? 'needs you' : 'need you'),
    shown.viewer === '' ? el('p', { class: 'note' }, 'Your GitHub login is unknown, so no item shows as yours.') : null,
    shown.asks.slice(0, ASKS).map(ask),
    more('asks', 'Needs you', shown.asks, ASKS));
}

// What is open before a prototype's sign-off, or before production once it is signed off: one quiet line, then each item with the phrase that fixes it.
function signoff(shown) {
  const { line, open: items } = shown.signoff;
  if (!line) return null;
  return el('section', { class: 'signoff', 'aria-label': line.startsWith('Before production') ? 'Open before production' : 'Open before sign-off' },
    el('p', { class: 'signoff-line' }, line),
    el('ul', {}, items.map((entry) => el('li', {}, el('span', { class: 'signoff-item' }, entry.item),
      el('span', { class: 'signoff-say' }, `Say: "${entry.say}"`)))));
}

function switcher() {
  return el('div', { role: 'group', 'aria-label': 'Show', class: 'kinds' }, KINDS.map(([name, words]) =>
    el('button', { type: 'button', 'aria-pressed': String(kind === name), 'data-focus': `kind:${name}`,
      onclick: () => { kind = name; Board.screens.now(...last); } }, words)));
}

function viewSwitcher(view) {
  return el('div', { role: 'group', 'aria-label': 'View', class: 'views' },
    [['now', 'Stages'], ['queue', 'Queue']].map(([name, label]) =>
      el('button', { type: 'button', 'aria-pressed': String(view === name), 'data-focus': `view:${name}`,
        onclick: () => Board.navigate(name) }, label)));
}

function queueActionLabel(row) {
  return row.state === 'Needs you' ? 'Needs you:' : row.state === 'Held' ? 'Held:'
    : row.state === 'Waiting' ? 'Blocked:' : 'Next:';
}

function queueFallback(row, owner) {
  if (!row) return null;
  return {
    id: row.key, kind: row.kind === 'Story part' ? 'task' : 'fix', title: row.title,
    owner: owner?.owner || owner?.developer || owner?.developer_login || owner?.started_by_login,
    status: row.state, queue_only: true, full: true,
    queue_action_label: queueActionLabel(row), queue_action: row.action,
  };
}

function queueRow(row) {
  const storyKey = row.kind === 'Story part' ? row.key.split('/')[0] : '';
  const stateTone = {
    Building: 'moving',
    'Can start now': 'ready',
    'In review': 'moving',
    Waiting: 'waiting',
    'Needs you': 'needs-you',
    'Testing together': 'moving',
    Held: 'stuck',
    Merged: 'ready',
  }[row.state] || 'waiting';
  const actionLabel = queueActionLabel(row);
  return el('li', { class: 'queue-row', 'data-group': row.group || null },
    el('span', { class: 'queue-place', 'aria-label': `Position ${row.place}` }, String(row.place)),
    el('div', { class: 'queue-item' },
      el('button', { type: 'button', class: 'queue-title', 'data-focus': `queue:${row.key}`,
        onclick: () => {
          const snapshot = Board.snapshot || last[1];
          const current = snapshot?.queue?.find((one) => one.key === row.key);
          Board.openDrawer(row.key, queueFallback(current, lastFacts?.owners.get(row.key)));
        } }, row.title),
      el('p', { class: 'queue-meta' }, row.kind === 'Story part' ? 'Part' : row.kind,
        storyKey ? [' · ', el('span', { class: 'key' }, storyKey)] : null),
      row.group && el('p', { class: 'queue-group' }, `Test group ${row.group}`)),
    el('div', { class: 'queue-labels' },
      el('span', { class: 'queue-state', 'data-tone': stateTone }, row.state),
      row.moved && el('span', { class: 'queue-moved' }, 'Moved by you')),
    el('p', { class: 'queue-action' }, el('strong', {}, actionLabel), ' ', row.action));
}

function queue(shown) {
  const rows = shown.queue.filter((row) => kind === 'all'
    || (kind === 'task' && row.kind === 'Story part') || (kind === 'fix' && row.kind === 'Fix'));
  return el('section', { class: 'queue', 'aria-label': 'Queue', tabindex: '0', 'data-focus': 'queue:rows' },
    el('h2', {}, 'Queue ', el('span', { class: 'count' }, `${rows.length} ${rows.length === 1 ? 'item' : 'items'}`)),
    el('p', { class: 'queue-instructions' },
      el('span', { 'aria-hidden': 'true' }, '>_'),
      el('span', {}, 'Forge starts the first item that can start. To change the order, run ',
        el('code', {}, 'forge next --move <item> --before <other>'), ' in the terminal. This page only shows the order.')),
    rows.length ? el('div', { class: 'queue-list' },
      el('div', { class: 'queue-columns', 'aria-hidden': 'true' },
        el('span', {}, '#'), el('span', {}, 'Item'), el('span', {}, 'State'), el('span', {}, 'What happens next')),
      el('ol', { class: 'queue-rows', role: 'list' }, rows.map(queueRow)))
      : el('p', { class: 'queue-empty' }, shown.viewer === ''
        ? 'Your GitHub login is unknown, so the Queue cannot show your items.'
        : shown.viewer !== null ? 'No queued items are assigned to you.'
          : kind === 'all' ? 'No items are in the queue.' : 'No items match this filter.'));
}

function stage([name, title], shown) {
  const rows = shown.stages[name];
  const head = el('h2', {}, title, el('span', { class: 'count' }, String(name === 'merged' ? shown.merged : rows.length)));
  if (name === 'merged') {
    return el('section', { class: 'stage', 'aria-label': title }, head,
      rows.length ? el('ul', { class: 'done' }, rows.slice(0, MERGED).map((row) => el('li', {},
        mergedButton(row, `card:${row.id}`))))
        : el('p', { class: 'note' }, 'None.'),
      more(name, title, rows, MERGED));
  }
  return el('section', { class: 'stage', 'aria-label': title }, head,
    rows.length ? el('ul', { class: 'cards' }, rows.slice(0, CARDS).map((row) => el('li', {}, card(row))))
      : el('p', { class: 'note' }, 'None.'),
    more(name, title, rows, CARDS));
}

function story(map) {
  return el('li', {}, el('button', { type: 'button', class: 'story', 'data-focus': `story:${map.id}`, onclick: open(map) },
    el('span', { class: 'story-title', title: map.title }, map.title),
    el('span', { class: 'parts', role: 'img',
      'aria-label': `${map.parts.filter((part) => part.status === 'Merged').length} of ${map.parts.length} parts merged` }, map.parts.map((part) =>
      el('span', { 'data-status': part.status }))),
    el('span', { class: 'chip-meta' }, el('span', { class: 'key' }, map.id),
      el('span', { class: 'owner' }, map.owner ? `@${map.owner.replace(/^@/, '')}` : 'No owner yet'))));
}

function rail(shown) {
  if (shown.viewer !== null) {
    return el('section', { class: 'rail', 'aria-label': 'Live', tabindex: '0', 'data-focus': 'rail' }, el('h2', {}, 'Live'),
      shown.runs.length ? el('ul', { class: 'runs' }, shown.runs.map((run) => el('li', {},
        el('span', { class: 'story-title', title: run.title }, run.title || 'unknown'),
        el('span', { class: 'chip-meta' }, RUN[run.kind] || 'Running'))))
        : el('p', { class: 'note' }, 'Nothing runs on this laptop now.'));
  }
  return el('section', { class: 'rail', 'aria-label': 'Stories', tabindex: '0', 'data-focus': 'rail' }, el('h2', {}, 'Stories'),
    shown.stories.length ? el('ul', { class: 'stories' }, shown.stories.slice(0, STORIES).map(story))
      : el('p', { class: 'note' }, 'No story is building. A story shows here once it is approved.'),
    more('stories', 'Stories', shown.stories, STORIES));
}

function figures(shown) {
  const figure = (value, words, tone) => el('p', { 'data-tone': tone }, el('strong', {}, String(value)), ' ', words);
  return el('section', { class: 'now-figures', 'aria-label': 'Figures' },
    figure(shown.merged, 'merged, 7 days'),
    el('p', {}, shown.dailyMedian),
    figure(shown.waiting, 'waiting on people', 'needs-you'),
    figure(shown.red, 'red checks', shown.red ? 'stuck' : null));
}

function full(shown) {
  if (!list) return null;
  const close = () => { const back = `more:${list.key}`; list = null; Board.screens.now(...last); refocus(back); };
  const entries = list.key === 'asks' ? shown.asks : list.key === 'stories' ? shown.stories : shown.stages[list.key];
  const panel = el('section', { class: 'list', role: 'dialog', 'aria-modal': 'false', 'aria-labelledby': 'now-list-title' },
    el('header', {}, el('h2', { id: 'now-list-title', tabindex: '-1', 'data-focus': 'list' }, `${list.title}, all ${entries.length}`),
      el('button', { type: 'button', class: 'now-close', 'data-focus': 'list-close', onclick: close }, 'Close')),
    el('ul', {}, entries.map((entry) => el('li', {},
      list.key === 'merged' && entry.kind === 'task' ? mergedButton(entry, `list:${entry.id}`)
        : list.key === 'asks' ? ask(entry) : list.key === 'stories' ? story(entry).firstChild
          : card(entry, `list:${entry.id}`)))));
  panel.addEventListener('keydown', (event) => { if (event.key === 'Escape') close(); });
  return panel;
}

function refocus(name, options) {
  document.querySelector(`[data-focus="${CSS.escape(name)}"]`)?.focus(options);
}

let last = [];
let lastFacts = null;

function render(main, snapshot) {
  const view = location.hash === '#queue' ? 'queue' : 'now';
  if (view === 'queue') list = null;
  const scroll = snapshot !== last[1] ? main.querySelector('.queue')?.scrollTop : null;
  last = [main, snapshot];
  const focused = document.activeElement?.dataset?.focus;
  const opening = list && !document.querySelector('.now .list');
  const shown = facts(snapshot);
  lastFacts = shown;
  const screen = el('div', { class: 'now' },
    strip(shown),
    nightly(shown),
    signoff(shown),
    el('div', { class: 'work' },
      el('section', { class: 'pipeline', 'aria-label': 'In flight' },
        el('div', { class: 'queue-controls' }, viewSwitcher(view), switcher()),
        view === 'queue' ? queue(shown) : el('div', { class: 'stages' }, STAGES.map((entry) => stage(entry, shown)))),
      full(shown) || rail(shown)),
    figures(shown));
  Board.show(screen);
  if (scroll) screen.querySelector('.queue').scrollTop = scroll;
  if (opening) refocus('list');
  else if (focused && document.activeElement?.dataset?.focus !== focused) refocus(focused, { preventScroll: true }); // a redraw replaced it
}
