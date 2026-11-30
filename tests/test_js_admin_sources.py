"""Admin Settings › Source files: `controls/admin.js` builds its rows under Node.

The section compares each experiment with the file it was ingested from
(`GET /api/admin/experiments`, `tests/contracts/admin_experiments.json`,
recorded in `tests/fixtures/payloads/admin_experiments.json`). `sourceRows`,
`sourceBadge`, `sourceJobText`, `sourceAction` and `sourcesSummary` are pure
functions of that payload, so every state is proved here without a browser.

The recording holds whatever the booted server happened to have, which may be
only untracked or unchanged rows. Every variant is therefore derived in the
script from `payload.experiments[0]`, so the tests do not depend on what the
recording contains. Skipped without `node`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "calosrv" / "static" / "js"
RECORDING = ROOT / "tests" / "fixtures" / "payloads" / "admin_experiments.json"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

_SCRIPT = r"""
import fs from 'node:fs';
const [adminUrl, recording] = JSON.parse(process.argv[1]);
const admin = await import(adminUrl);
const payload = JSON.parse(fs.readFileSync(recording, 'utf8'));
const base = payload.experiments[0];

const ROOT = '/app/ingest';
const recorded = { bytes: 2873386592, modified: '2026-10-28T16:47:08+00:00' };
const current = { bytes: 2911002110, modified: '2026-11-11T19:40:31+00:00' };
const OFFER = { available: true, reason: null };
const refuse = (reason) => ({ available: false, reason });

/** One experiment, derived from the recording's first. */
function variant({ status = 'ready', state = 'changed', origin = 'drop_folder', settling = false, job = null,
  reingest = OFFER, retry = refuse('Only a failed experiment is retried.'), detail = 'A sentence.',
  file = 'hits_all_models.parquet', name = 'Changed one', table = 'changed_one' } = {}) {
  const e = JSON.parse(JSON.stringify(base));
  e.table_name = table;
  e.display_name = name;
  e.status = status;
  e.error = status === 'failed' ? 'Ingestion was interrupted before it completed.' : null;
  e.source_changed = state === 'changed';
  e.source = { origin, file, path: `${ROOT}/${file}`, state, basis: 'recorded', settling, recorded, current, detail };
  e.actions = { reingest, retry };
  e.job = job;
  return e;
}
const job = (mode, status, over = {}) => ({ job_id: 'j1', mode, status, progress: 0.42, stage_label: '', error: null,
  finished_at: null, ...over });
const rows = (...experiments) => admin.sourceRows({ roots: payload.roots, experiments });
const one = (e) => rows(e)[0];

const out = {};

// The recording itself reads into one row per experiment, in order.
out.recorded = admin.sourceRows(payload).map((r) => [r.table_name, r.name, r.state, r.badge, r.actions]);
out.recordedNames = payload.experiments.map((e) => [e.table_name, e.display_name]);
out.empty = [admin.sourceRows(null), admin.sourceRows({}), admin.sourceRows(undefined), admin.sourceRows({ experiments: null })];

// A row's model.
const changed = one(variant());
out.model = Object.fromEntries(['table_name', 'name', 'file', 'path', 'status', 'state', 'source_changed', 'settling',
  'detail', 'badge', 'job', 'error'].map((k) => [k, changed[k]]));
out.modelActions = changed.actions;
out.noSource = (() => { const e = variant(); delete e.source; const r = one(e); return [r.state, r.badge, r.file]; })();

// Badges, one per rule.
const badge = (o) => one(variant(o)).badge;
out.badges = {
  changed: badge({ state: 'changed' }),
  unchanged: badge({ state: 'unchanged' }),
  touched: badge({ state: 'touched' }),
  missing: badge({ state: 'missing' }),
  upload: badge({ state: 'untracked', origin: 'upload' }),
  seed: badge({ state: 'untracked', origin: 'seed' }),
  none: badge({ state: 'untracked', origin: 'drop_folder' }),
  cli: badge({ state: 'untracked', origin: 'cli' }),
  failed: badge({ status: 'failed', state: 'unchanged' }),
  failedAndChanged: badge({ status: 'failed', state: 'changed' }),
  queuedReingest: badge({ job: job('reingest', 'queued') }),
  runningReingest: badge({ job: job('reingest', 'running') }),
  runningRetry: badge({ status: 'failed', job: job('retry', 'running') }),
  runningOther: badge({ state: 'unchanged', job: job('create_new', 'running') }),
  queuedOther: badge({ state: 'unchanged', job: job('append', 'queued') }),
  doneJobChanged: badge({ job: job('reingest', 'done') }),
  failedJobOnReady: badge({ state: 'unchanged', job: job('reingest', 'failed', { error: 'x' }) }),
};

// Job lines, every mode and status.
const text = (j) => admin.sourceJobText(one(variant({ job: j })));
out.jobText = {
  none: text(null),
  queued: text(job('reingest', 'queued', { progress: 0 })),
  queuedRetry: text(job('retry', 'queued', { progress: 0 })),
  runningReingest: text(job('reingest', 'running')),
  runningRetry: text(job('retry', 'running')),
  runningOther: text(job('create_new', 'running')),
  runningZero: text(job('reingest', 'running', { progress: 0 })),
  doneReingest: text(job('reingest', 'done', { progress: 1 })),
  doneRetry: text(job('retry', 'done', { progress: 1 })),
  doneOther: text(job('create_new', 'done', { progress: 1 })),
  failedReingest: text(job('reingest', 'failed', { error: 'The schema changed.' })),
  failedReingestNoStop: text(job('reingest', 'failed', { error: 'boom' })),
  failedReingestNoError: text(job('reingest', 'failed')),
  failedReingestServer: text(job('reingest', 'failed', { error: "The re-ingest of 'x' from x.parquet failed "
    + "(boom) and was rolled back; the experiment is served as it was." })),
  failedReingestCommitted: text(job('reingest', 'failed', { error: "The new data of 'x' are committed, but its "
    + 'archive manifest could not be switched (EIO): the server completes it at its next start. Do not rebuild '
    + 'or append to it before then.' })),
  failedReingestRefused: text(job('reingest', 'failed', {
    error: "Experiment 'x' changed since the re-ingest was requested; nothing was done." })),
  failedReingestPending: text(job('reingest', 'failed', {
    error: "A re-ingest of 'x' is half-finished; restart the server to complete it." })),
  failedReingestInterrupted: text(job('reingest', 'failed', {
    error: 'The ingest worker was interrupted before the job finished.' })),
  failedRetry: text(job('retry', 'failed', { error: 'No space left.' })),
  failedOther: text(job('create_new', 'failed', { error: 'Bad schema.' })),
  failedOtherNoError: text(job('create_new', 'failed')),
  queuedRebuild: text(job('rebuild', 'queued', { progress: 0 })),
  runningRebuild: text(job('rebuild', 'running')),
  doneRebuild: text(job('rebuild', 'done', { progress: 1 })),
  failedRebuild: text(job('rebuild', 'failed', { error: 'No space left.' })),
  failedRebuildNoError: text(job('rebuild', 'failed')),
  runningAppend: text(job('append', 'running')),
  doneAppend: text(job('append', 'done', { progress: 1 })),
  failedAppend: text(job('append', 'failed', { error: 'Bad schema.' })),
};

// finishedJobs: which re-ingest or retry jobs ended between two reads.
const withJob = (table, j, over = {}) => ({ ...one(variant({ table, name: table, job: j, ...over })) });
const entries = (map) => [...map.entries()];
const fin = (previous, ...rs) => {
  const before = previous === null ? null : new Map(previous);
  const r = admin.finishedJobs(before, rs);
  return { finished: r.finished.map((f) => [f.row.table_name, f.job.job_id, f.job.status]), active: entries(r.active),
    inputKept: before === null ? null : entries(before) };
};
const run = (mode, status, id) => job(mode, status, { job_id: id });
out.finished = {
  // Seen running on one read and done on the next, though nobody here started it (another tab, a reload).
  seenThenDone: [fin(null, withJob('a', run('reingest', 'running', 'j1'))),
    fin([['a', 'j1']], withJob('a', run('reingest', 'done', 'j1')))],
  seenQueuedRetryThenFailed: [fin(null, withJob('a', run('retry', 'queued', 'j2'))),
    fin([['a', 'j2']], withJob('a', run('retry', 'failed', 'j2')))],
  // Seeded by the POST reply alone (the Map is filled before the first read).
  seededByThePost: fin([['a', 'j3']], withJob('a', run('reingest', 'done', 'j3'))),
  // Once per job id: the same finished job on the next read is not reported again.
  once: (() => {
    const first = fin([['a', 'j1']], withJob('a', run('reingest', 'done', 'j1')));
    return [first.finished.length, fin(first.active, withJob('a', run('reingest', 'done', 'j1'))).finished.length];
  })(),
  // A job that was already over when the page first read it was never seen active.
  alreadyDone: fin(null, withJob('a', run('reingest', 'done', 'j1'))),
  // Still running: kept, not reported.
  stillRunning: fin([['a', 'j1']], withJob('a', run('reingest', 'running', 'j1'))),
  // Other modes are not this section's to report.
  rebuildIgnored: fin(null, withJob('a', run('rebuild', 'running', 'j4'))),
  rebuildThenDone: fin([['a', 'j1']], withJob('a', run('rebuild', 'done', 'j4'))),
  createNewIgnored: fin(null, withJob('a', run('create_new', 'queued', 'j5'))),
  // The tracked job was replaced by another one, whose outcome is not the tracked job's.
  superseded: fin([['a', 'j1']], withJob('a', run('reingest', 'done', 'j9'))),
  // The experiment's job is gone (the registry was cleared): forgotten.
  noJob: fin([['a', 'j1']], withJob('a', null)),
  // Two experiments, one finished and one running; a third unseen row changes nothing.
  mixed: fin([['a', 'j1'], ['b', 'j2'], ['gone', 'j7']], withJob('a', run('reingest', 'done', 'j1')),
    withJob('b', run('retry', 'running', 'j2')), withJob('c', null)),
  nullRows: [admin.finishedJobs(null, null), admin.finishedJobs(undefined, undefined)]
    .map((r) => [r.finished, entries(r.active)]),
};

// nextSourceRead: when to read the files again.
const next = (rs, roots, open) => admin.nextSourceRead(rs, roots, open);
const settlingRow = (extra) => one(variant({ settling: true, reingest: refuse('Just written.'), ...extra }));
out.next = {
  idle: next(rows(variant({ state: 'unchanged' })), { settle_s: 30 }, true),
  job: next(rows(variant({ job: job('reingest', 'running') })), { settle_s: 30 }, true),
  queued: next(rows(variant({ job: job('retry', 'queued') })), { settle_s: 30 }, true),
  settling: next([settlingRow()], { settle_s: 30 }, true),
  settlingDefault: next([settlingRow()], { settle_s: 30 }),
  settlingNoRoots: next([settlingRow()], null, true),
  settlingZero: next([settlingRow()], { settle_s: 0 }, true),
  settlingFraction: next([settlingRow()], { settle_s: 2.5 }, true),
  jobOutranksSettling: next([settlingRow({ job: job('reingest', 'running') })], { settle_s: 30 }, true),
  closed: next([settlingRow()], { settle_s: 30 }, false),
  closedJob: next(rows(variant({ job: job('reingest', 'running') })), { settle_s: 30 }, false),
  none: [next([], null, true), next(null, null, true)],
};

// Actions.
const act = (o, starting) => admin.sourceAction(one(variant(o)), starting);
const failedOffer = { status: 'failed', state: 'unchanged', reingest: refuse('A failed experiment is retried, not re-ingested.'),
  retry: OFFER };
out.actions = {
  changed: act({}),
  changedStartingSet: act({}, new Set(['changed_one'])),
  changedStartingArray: act({}, ['changed_one']),
  changedOtherStarting: act({}, new Set(['another'])),
  changedBusy: act({ job: job('reingest', 'running') }),
  changedSettling: act({ settling: true, reingest: refuse('The file was modified 4 s ago; Re-ingest is offered once it has been unchanged for 30 s.') }),
  changedMissingFile: act({ file: 'x.parquet' }),
  failed: act(failedOffer),
  failedStarting: act(failedOffer, new Set(['changed_one'])),
  failedBusy: act({ ...failedOffer, job: job('retry', 'queued') }),
  failedUnavailable: act({ ...failedOffer, retry: refuse('Its source file hits_all_models.parquet is not in /app/ingest; ingest it again from Upload dataset with Replace ticked.') }),
  unchanged: act({ state: 'unchanged' }),
  touched: act({ state: 'touched' }),
  missing: act({ state: 'missing' }),
  untracked: act({ state: 'untracked', origin: 'upload' }),
  noArg: admin.sourceAction(one(variant())),
};
out.noReason = act({ reingest: { available: false, reason: null } });

// Summaries.
const sum = (...experiments) => admin.sourcesSummary(rows(...experiments), payload.roots);
const failedRow = variant({ status: 'failed', state: 'unchanged', ...failedOffer, name: 'F', table: 'f' });
const changedRow = (t) => variant({ table: t, name: t });
out.summary = {
  oneChangedOneFailed: admin.sourcesSummary(rows(changedRow('a'), failedRow, variant({ state: 'unchanged', table: 'c' })),
    { drop_folder: ROOT, local: ROOT, settle_s: 30 }),
  twoChanged: admin.sourcesSummary(rows(changedRow('a'), changedRow('b')), { drop_folder: ROOT }),
  onlyFailed: admin.sourcesSummary(rows(failedRow), { drop_folder: ROOT }),
  clean: admin.sourcesSummary(rows(variant({ state: 'unchanged' }), variant({ state: 'untracked', origin: 'seed', table: 's' })),
    { drop_folder: ROOT }),
  touchedIsClean: admin.sourcesSummary(rows(variant({ state: 'touched' })), { drop_folder: ROOT }),
  noExperiments: admin.sourcesSummary([], { drop_folder: ROOT }),
  noRoots: admin.sourcesSummary(rows(variant({ state: 'unchanged' })), { drop_folder: null, local: null }),
  localOnly: admin.sourcesSummary(rows(variant({ state: 'unchanged' })), { drop_folder: null, local: '/app/local' }),
  noRootsObject: admin.sourcesSummary(rows(variant({ state: 'unchanged' })), null),
};

// ---- Dataset folders, references, the live stage line, logs, Rebuild, the picker (W4-ADMIN-UI).
const folder = (over = {}) => ({ parts: 16, bytes: 101_200_000_000, present: 16, incomplete: false, ...over });
const withSource = (o, extra) => { const e = variant(o); e.source = { ...e.source, ...extra }; return e; };
const dsRow = (dataset, o = {}) => one(withSource({ file: 'pion_hits_10x/', state: 'unchanged', ...o }, { dataset }));
out.folder = {
  whole: [dsRow(folder()).fileText, dsRow(folder()).incomplete],
  short: [dsRow(folder({ present: 15, incomplete: true })).fileText, dsRow(folder({ present: 15, incomplete: true })).incomplete],
  none: dsRow(folder({ present: 0, incomplete: true })).incomplete,
  onePart: dsRow(folder({ parts: 1, bytes: 4_500_000_000 })).fileText,
  small: [admin.sizeText(999_999_999), admin.sizeText(1_000_000_000), admin.sizeText(250_000), admin.sizeText(12_345_678),
    admin.sizeText(99_999), admin.sizeText(100_000), admin.sizeText(null)],
  file: [one(variant({ state: 'unchanged' })).fileText, one(variant({ state: 'unchanged' })).incomplete,
    one(variant({ state: 'unchanged' })).dataset],
  thousands: admin.datasetFileText('big/', folder({ parts: 12345, bytes: 5e9 })),
};

const refRow = (reference) => { const e = variant({ state: 'unchanged' }); e.reference = reference; return one(e); };
out.reference = {
  ok: refRow({ parts: 16, state: 'ok', detail: '16 parts are read in place from /app/ingest/pion_hits_10x/.' }).reference,
  changed: refRow({ parts: 16, state: 'changed', detail: 'Part 3 changed since the ingest. It is served as ingested; Rebuild and Append are blocked until a Re-ingest.' }).reference,
  missing: refRow({ parts: 16, state: 'missing', detail: 'Part 3 is missing.' }).reference,
  none: refRow(null).reference,
  unknownState: refRow({ parts: 1, state: 'odd', detail: 'x' }).reference,
  absent: one(variant()).reference,
};

// The live stage line, and the durations it uses.
out.durations = [0, 0.4, 45, 59.6, 60, 90, 719, 720, 3599, 3600, 6060, 7200, 36000.4, -1, null, NaN]
  .map((v) => [v, admin.durationText(v)]);
const live = (over = {}) => job('create_new', 'running', { stage_label: 'Archiving the Parquet parts', stage_detail: 'copying part 3 of 16',
  stage_index: 4, stage_count: 11, stage_elapsed_s: 720, elapsed_s: 6060, ...over });
out.stage = {
  full: admin.stageLine(live()),
  noDetail: admin.stageLine(live({ stage_detail: null })),
  noClocks: admin.stageLine(live({ stage_elapsed_s: null, elapsed_s: null })),
  seconds: admin.stageLine(live({ stage_elapsed_s: 45, elapsed_s: 45 })),
  noLabel: admin.stageLine(live({ stage_label: '' })),
  nothing: [admin.stageLine(null), admin.stageLine({})],
};
const liveText = (j) => admin.sourceJobText(one(variant({ job: j })));
out.liveJob = {
  create: liveText(live()),
  retry: liveText(live({ mode: 'retry' })),
  rebuild: liveText(live({ mode: 'rebuild' })),
  reingest: liveText(live({ mode: 'reingest' })),
  queued: liveText(live({ status: 'queued', progress: 0 })),
  // A job that names no stage keeps today's wording.
  unstaged: liveText(job('create_new', 'running')),
  // A finished job keeps today's wording, whatever stage fields it carries.
  done: liveText(live({ status: 'done', progress: 1 })),
  failed: liveText(live({ status: 'failed', error: 'No space left.' })),
};

// The logs: the newest job of each table, and the rows of tables that only have a log.
const logEntry = (job_id, table_name, status, over = {}) => ({ job_id, table_name, mode: 'create_new', status,
  started_at: '2026-11-29T20:02:00+00:00', finished_at: status === 'running' ? null : '2026-11-29T21:10:00+00:00', bytes: 2048,
  url: `/api/admin/ingest-logs/${job_id}`, json_url: `/api/admin/ingest-logs/${job_id}?format=json`, ...over });
const logs = {
  logs: [
    logEntry('aaaaaaaaaaaaaaaa', 'changed_one', 'done'),
    logEntry('bbbbbbbbbbbbbbbb', 'first_failed', 'failed'),
    logEntry('cccccccccccccccc', 'first_unknown', 'unknown', { json_url: null, finished_at: null }),
    logEntry('dddddddddddddddd', 'first_interrupted', 'interrupted'),
    // Deleted after a failed re-ingest: a log of another mode is no first ingest (review W5 #6).
    logEntry('2222222222222222', 'deleted_after_reingest', 'failed', { mode: 'reingest' }),
    logEntry('eeeeeeeeeeeeeeee', 'deleted_later', 'done'),
    logEntry('ffffffffffffffff', 'first_running', 'running'),
    logEntry('1111111111111111', 'changed_one', 'failed', { started_at: '2026-11-01T10:00:00+00:00' }),
  ],
  latest: { changed_one: 'aaaaaaaaaaaaaaaa', first_failed: 'bbbbbbbbbbbbbbbb', first_unknown: 'cccccccccccccccc',
    first_interrupted: 'dddddddddddddddd', deleted_later: 'eeeeeeeeeeeeeeee', first_running: 'ffffffffffffffff',
    deleted_after_reingest: '2222222222222222' },
};
const served = { roots: payload.roots, experiments: [variant()] };
out.logs = {
  unread: one(variant()).log,
  withLogs: admin.sourceRows(served, logs)[0].log,
  noLog: admin.sourceRows({ roots: payload.roots, experiments: [variant({ table: 'no_log', name: 'No log' })] }, logs)[0].log,
  noJsonSummary: admin.logLinks(logs, 'first_unknown'),
  // A job under way links its own log, not the previous job's (review W5 #5).
  activeJob: admin.logLinks(logs, 'changed_one', { job_id: '3333333333333333', status: 'running',
    log: { url: '/api/admin/ingest-logs/3333333333333333', json_url: '/api/admin/ingest-logs/3333333333333333?format=json' } }),
  finishedJob: admin.logLinks(logs, 'changed_one', { job_id: '3333333333333333', status: 'done',
    log: { url: '/api/admin/ingest-logs/3333333333333333', json_url: null } }).url,
  emptyList: admin.logLinks({ logs: [], latest: {} }, 'x'),
  noTitle: admin.NO_LOG_TITLE,
  byId: [admin.logEntry(logs, 'bbbbbbbbbbbbbbbb')?.table_name, admin.logEntry(logs, 'nope'), admin.logEntry(null, 'x'), admin.logEntry(logs, null)],
};
const only = admin.logOnlyRows(served, logs);
out.logOnly = {
  tables: only.map((r) => r.table_name),
  chips: Object.fromEntries(only.map((r) => [r.table_name, r.badge])),
  rows: only.map((r) => [r.table_name, r.logOnly, r.mode, r.log.url, r.log.json_url]),
  detail: Object.fromEntries(only.map((r) => [r.table_name, r.detail])),
  // A table that has an experiment row is never a log-only row, whatever its log says.
  withRow: admin.logOnlyRows({ experiments: [variant({ table: 'first_failed', name: 'F' })] }, logs).map((r) => r.table_name),
  none: [admin.logOnlyRows(null, null), admin.logOnlyRows({}, { logs: [], latest: {} }), admin.logOnlyRows(served, null)],
  // A first ingest the server still has queued or running has a log and no summary: not "unfinished".
  liveSet: admin.logOnlyRows(served, logs, new Set(['cccccccccccccccc'])).map((r) => r.table_name),
  liveMap: admin.logOnlyRows(served, logs, new Map([['bbbbbbbbbbbbbbbb', 'first_failed']])).map((r) => r.table_name),
};
out.unsettled = {
  complete: admin.unsettledLogs(logs, ['changed_one']),
  noSummary: admin.unsettledLogs(logs, ['first_unknown']),
  running: admin.unsettledLogs(logs, ['first_running']),
  noLog: admin.unsettledLogs(logs, ['nowhere']),
  unread: admin.unsettledLogs(null, ['changed_one']),
  none: [admin.unsettledLogs(logs, []), admin.unsettledLogs(logs, null)],
  bounds: [admin.LOG_SETTLE_READS, admin.LOG_SETTLE_MS],
};

// Which jobs ended since the last read: the logs list is read again for them, never every poll.
const busyRow = (t, j) => ({ table_name: t, job: j });
out.ended = {
  first: (() => { const r = admin.endedJobTables(null, [busyRow('a', job('create_new', 'running')), busyRow('b', null)]);
    return [r.ended, [...r.busy]]; })(),
  stillRunning: (() => { const r = admin.endedJobTables(new Map([['a', 'j1']]), [busyRow('a', job('create_new', 'running'))]);
    return [r.ended, [...r.busy]]; })(),
  done: (() => { const r = admin.endedJobTables(new Map([['a', 'j1']]), [busyRow('a', job('create_new', 'done'))]);
    return [r.ended, [...r.busy]]; })(),
  failedRebuild: admin.endedJobTables(new Map([['a', 'j1']]), [busyRow('a', job('rebuild', 'failed'))]).ended,
  neverBusy: admin.endedJobTables(new Map(), [busyRow('a', job('create_new', 'done'))]).ended,
  gone: admin.endedJobTables(new Map([['a', 'j1']]), []).ended,
  noJob: admin.endedJobTables(new Map([['a', 'j1']]), [busyRow('a', null)]).ended,
  nulls: [admin.endedJobTables(null, null).ended, admin.endedJobTables(undefined, undefined).ended],
};

// Rebuild derived tables: the server's verdict is the button's.
const rebuildRow = (rebuild) => ({ actions: { rebuild } });
out.rebuild = {
  available: admin.rebuildAction(rebuildRow(OFFER)),
  refused: admin.rebuildAction(rebuildRow(refuse('Part 3 changed since the ingest. It is served as ingested; Rebuild and Append are blocked until a Re-ingest.'))),
  refusedNoReason: admin.rebuildAction(rebuildRow({ available: false, reason: null })),
  busy: admin.rebuildAction(rebuildRow(OFFER), true),
  busyAndRefused: admin.rebuildAction(rebuildRow(refuse('A job for it is queued or running.')), true),
  notRead: [admin.rebuildAction(undefined), admin.rebuildAction({}), admin.rebuildAction(null, false)],
};

// The summary with log-only rows, and the labels of the scan table (admin.js RESULT is private: read via the page test).
out.summaryLogOnly = {
  one: admin.sourcesSummary(rows(variant({ state: 'unchanged' })), { drop_folder: ROOT }, 1),
  two: admin.sourcesSummary(rows(changedRow('a')), { drop_folder: ROOT }, 2),
  onlyLogs: admin.sourcesSummary([], { drop_folder: ROOT }, 1),
  zero: admin.sourcesSummary(rows(variant({ state: 'unchanged' })), { drop_folder: ROOT }, 0),
};

// The upload form's list of server files.
out.picker = [
  { path: '/app/ingest/x.parquet', relative: 'x.parquet', size_bytes: 2_911_002_110, format: 'parquet' },
  { path: '/app/ingest/y.csv', relative: 'sub/y.csv', size_bytes: 52_000, format: 'csv' },
  { path: '/app/ingest/pion_hits_10x', relative: 'pion_hits_10x/', size_bytes: 101_200_000_000, format: 'dataset', parts: 16 },
  { path: '/app/ingest/one', relative: 'one/', size_bytes: 4_500_000_000, format: 'dataset', parts: 1 },
  { path: '/app/ingest/short', relative: 'short/', size_bytes: 0, format: 'dataset', parts: 16,
    problem: 'The dataset folder is incomplete: 15 of 16 parts present.' },
  { path: '/app/ingest/bad', relative: 'bad/', size_bytes: 0, format: 'dataset', parts: null, problem: 'The manifest cannot be read.' },
].map(admin.serverFileOption);
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def out() -> dict:
    args = json.dumps([(JS / "controls" / "admin.js").as_uri(), str(RECORDING)])
    done = subprocess.run([NODE, "--input-type=module", "-e", _SCRIPT, args], capture_output=True, text=True,
                          timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_recording_reads_into_one_row_per_experiment(out):
    assert [[r[0], r[1]] for r in out["recorded"]] == out["recordedNames"]
    for _table, _name, state, badge, actions in out["recorded"]:
        assert state in ("unchanged", "touched", "changed", "missing", "untracked")
        assert badge["kind"] in ("changed", "failed", "busy", "current", "muted")
        # ``rebuild`` joined with archive references (Wave 3): its reason says when a broken
        # reference blocks it.
        assert set(actions) == {"reingest", "retry", "rebuild"}


def test_a_missing_or_empty_payload_gives_no_rows(out):
    assert out["empty"] == [[], [], [], []]


def test_a_row_carries_what_the_table_and_the_buttons_need(out):
    assert out["model"] == {
        "table_name": "changed_one", "name": "Changed one", "file": "hits_all_models.parquet",
        "path": "/app/ingest/hits_all_models.parquet", "status": "ready", "state": "changed",
        "source_changed": True, "settling": False, "detail": "A sentence.",
        "badge": {"text": "Source updated on disk", "kind": "changed"}, "job": None, "error": None,
    }
    assert out["modelActions"]["reingest"] == {"available": True, "reason": None}
    assert out["modelActions"]["retry"]["available"] is False
    # An experiment the server sends no source block for is untracked, never an error.
    state, badge, file = out["noSource"]
    assert (state, file) == ("untracked", None)
    assert badge == {"text": "No source recorded", "kind": "muted"}


def test_every_badge(out):
    b = out["badges"]
    assert b["changed"] == {"text": "Source updated on disk", "kind": "changed"}
    assert b["unchanged"] == {"text": "Current", "kind": "current"}
    assert b["touched"] == {"text": "Timestamp changed; sampled content the same", "kind": "muted"}
    assert b["missing"] == {"text": "Source file not found", "kind": "muted"}
    assert b["upload"] == {"text": "Uploaded: no file on the server to compare", "kind": "muted"}
    assert b["seed"] == {"text": "Demonstration dataset: ships in the image", "kind": "muted"}
    assert b["none"] == {"text": "No source recorded", "kind": "muted"}
    assert b["cli"] == {"text": "No source recorded", "kind": "muted"}
    assert b["failed"] == {"text": "Ingestion failed", "kind": "failed"}


def test_a_failed_experiment_is_failed_before_it_is_changed(out):
    assert out["badges"]["failedAndChanged"] == {"text": "Ingestion failed", "kind": "failed"}


def test_an_active_job_outranks_every_other_rule(out):
    b = out["badges"]
    assert b["queuedReingest"] == {"text": "Re-ingesting", "kind": "busy"}
    assert b["runningReingest"] == {"text": "Re-ingesting", "kind": "busy"}
    assert b["runningRetry"] == {"text": "Retrying", "kind": "busy"}
    assert b["runningOther"] == {"text": "Ingesting", "kind": "busy"}
    assert b["queuedOther"] == {"text": "Ingesting", "kind": "busy"}


def test_a_finished_job_leaves_the_badge_to_the_state(out):
    b = out["badges"]
    assert b["doneJobChanged"]["kind"] == "changed"
    # A rolled-back re-ingest leaves the experiment as it was: ready and current.
    assert b["failedJobOnReady"] == {"text": "Current", "kind": "current"}


def test_every_job_line(out):
    t = out["jobText"]
    assert t["none"] == ""
    assert t["queued"] == t["queuedRetry"] == "Waiting for the ingest worker"
    assert t["runningReingest"] == "Re-ingesting (42%) — served from its previous data until the new tables verify"
    assert t["runningZero"].startswith("Re-ingesting (0%)")
    assert t["runningRetry"] == "Retrying (42%)"
    assert t["runningOther"] == "Ingesting (42%)"
    assert t["doneReingest"] == "Re-ingested — ready"
    assert t["doneRetry"] == t["doneOther"] == "Ingested — ready"
    assert t["failedReingest"] == "Re-ingest failed: The schema changed. It is served as it was."
    assert t["failedReingestNoStop"] == "Re-ingest failed: boom. It is served as it was."
    assert t["failedReingestNoError"] == "Re-ingest failed: see the server log. It is served as it was."
    # The worker's message already says it was rolled back: shown once, not repeated.
    assert t["failedReingestServer"] == ("The re-ingest of 'x' from x.parquet failed (boom) and was rolled "
                                         "back; the experiment is served as it was.")
    # A committed re-ingest whose manifest is pending is NOT served as it was: never say so.
    assert t["failedReingestCommitted"].startswith("The new data of 'x' are committed")
    assert "served as it was" not in t["failedReingestCommitted"]
    # Messages that already say what became of the experiment are shown as they are.
    assert t["failedReingestRefused"] == ("Experiment 'x' changed since the re-ingest was requested; "
                                          "nothing was done.")
    assert t["failedReingestPending"] == ("A re-ingest of 'x' is half-finished; restart the server to "
                                          "complete it.")
    assert t["failedReingestInterrupted"] == "The ingest worker was interrupted before the job finished."
    assert t["failedRetry"] == "Retry failed: No space left."
    assert t["failedOther"] == "Failed: Bad schema."
    assert t["failedOtherNoError"] == "Failed: see the server log"


def test_a_rebuild_or_append_job_is_not_called_an_ingest(out):
    t = out["jobText"]
    assert t["queuedRebuild"] == "Waiting for the ingest worker"
    assert t["runningRebuild"] == "Rebuilding (42%)"
    assert t["doneRebuild"] == "Rebuilt — ready"
    assert t["failedRebuild"] == "Rebuild failed: No space left."
    assert t["failedRebuildNoError"] == "Rebuild failed: see the server log"
    assert t["runningAppend"] == "Appending (42%)"
    assert t["doneAppend"] == "Appended — ready"
    assert t["failedAppend"] == "Append failed: Bad schema."
    for key in ("runningRebuild", "doneRebuild", "failedRebuild", "runningAppend", "doneAppend", "failedAppend"):
        assert "ngest" not in t[key], key


def test_a_job_seen_active_on_any_read_is_reported_when_it_ends(out):
    f = out["finished"]
    # Another tab started it, or the page was reloaded during it: nothing was posted here.
    seen, ended = f["seenThenDone"]
    assert seen == {"finished": [], "active": [["a", "j1"]], "inputKept": None}
    assert ended["finished"] == [["a", "j1", "done"]] and ended["active"] == []
    seen, ended = f["seenQueuedRetryThenFailed"]
    assert seen["active"] == [["a", "j2"]]
    assert ended["finished"] == [["a", "j2", "failed"]] and ended["active"] == []
    # The POST reply seeds the Map, so a job that ends before the first read is still reported.
    assert f["seededByThePost"]["finished"] == [["a", "j3", "done"]]


def test_a_finished_job_is_reported_once_and_only_if_it_was_seen_active(out):
    f = out["finished"]
    assert f["once"] == [1, 0]
    assert f["alreadyDone"]["finished"] == [] and f["alreadyDone"]["active"] == []
    assert f["stillRunning"]["finished"] == [] and f["stillRunning"]["active"] == [["a", "j1"]]


def test_only_a_reingest_or_a_retry_is_followed(out):
    f = out["finished"]
    for key in ("rebuildIgnored", "createNewIgnored"):
        assert f[key]["finished"] == [] and f[key]["active"] == [], key
    # A rebuild that replaced the tracked job ends the tracking without reporting a re-ingest.
    assert f["rebuildThenDone"]["finished"] == [] and f["rebuildThenDone"]["active"] == []
    assert f["superseded"]["finished"] == [] and f["superseded"]["active"] == []
    assert f["noJob"]["finished"] == [] and f["noJob"]["active"] == []


def test_finished_jobs_leaves_its_input_alone_and_tolerates_nothing(out):
    f = out["finished"]
    mixed = f["mixed"]
    assert mixed["finished"] == [["a", "j1", "done"]]
    # A name this read did not carry is left as it was.
    assert mixed["active"] == [["b", "j2"], ["gone", "j7"]]
    assert mixed["inputKept"] == [["a", "j1"], ["b", "j2"], ["gone", "j7"]]
    assert f["nullRows"] == [[[], []], [[], []]]


def test_the_next_read_follows_a_job_and_a_settling_file(out):
    n = out["next"]
    assert n["idle"] is None
    assert n["job"] == n["queued"] == 1500
    # settle_s + 1 s, so the file has just become re-ingestable when it is read.
    assert n["settling"] == n["settlingDefault"] == 31_000
    assert n["settlingNoRoots"] == n["settlingZero"] == 1_000
    assert n["settlingFraction"] == 3_500
    assert n["jobOutranksSettling"] == 1500
    assert n["closed"] is None and n["closedJob"] is None
    assert n["none"] == [None, None]


def test_a_changed_experiment_gets_re_ingest_enabled_by_the_server(out):
    a = out["actions"]["changed"]
    assert a["kind"] == "reingest" and a["label"] == "Re-ingest" and a["disabled"] is False
    assert a["title"] == ("Rebuild this experiment from hits_all_models.parquet in one transaction: it stays "
                          "served from its previous data until the new tables verify, and a failure leaves it as it was.")


def test_the_button_is_disabled_while_its_request_or_job_runs(out):
    a = out["actions"]
    for key in ("changedStartingSet", "changedStartingArray", "changedBusy"):
        assert a[key]["kind"] == "reingest" and a[key]["disabled"] is True, key
        assert a[key]["title"] == "A job for this experiment is queued or running.", key
    # Another experiment's request leaves this one alone.
    assert a["changedOtherStarting"]["disabled"] is False


def test_an_unavailable_action_is_disabled_and_says_why(out):
    a = out["actions"]
    assert a["changedSettling"]["disabled"] is True
    assert a["changedSettling"]["title"].startswith("The file was modified 4 s ago; Re-ingest is offered once")
    assert a["failedUnavailable"]["kind"] == "retry" and a["failedUnavailable"]["disabled"] is True
    assert a["failedUnavailable"]["title"].endswith("with Replace ticked.")
    # A refusal without a reason still gets a sentence.
    assert out["noReason"]["disabled"] is True and out["noReason"]["title"]


def test_a_failed_experiment_gets_retry_ingest(out):
    a = out["actions"]["failed"]
    assert a["kind"] == "retry" and a["label"] == "Retry ingest" and a["disabled"] is False
    assert a["title"] == ("Ingest it again from hits_all_models.parquet; the tables and archive files of the "
                          "failed attempt are dropped first.")
    assert out["actions"]["failedStarting"]["disabled"] is True
    assert out["actions"]["failedBusy"]["disabled"] is True


def test_every_other_row_has_no_button(out):
    for key in ("unchanged", "touched", "missing", "untracked"):
        assert out["actions"][key] == {"kind": None, "label": "", "disabled": True, "title": ""}, key
    assert out["actions"]["noArg"]["kind"] == "reingest"


def test_the_summary_line(out):
    s = out["summary"]
    assert s["oneChangedOneFailed"] == (
        "Drop folder /app/ingest · 1 experiment has a newer file on disk · 1 failed. Nothing is re-ingested until "
        "its button is pressed; a re-ingest runs on the ingest worker, and the experiment stays served from its "
        "previous data until the new tables have verified.")
    assert s["twoChanged"].startswith("Drop folder /app/ingest · 2 experiments have a newer file on disk. Nothing")
    assert "failed" not in s["twoChanged"].split("Nothing")[0]
    assert s["onlyFailed"].startswith("Drop folder /app/ingest · 1 failed. Nothing")
    assert "newer file" not in s["onlyFailed"]


def test_the_summary_line_when_nothing_changed_and_nothing_failed(out):
    s = out["summary"]
    clean = "Every experiment with a tracked source matches its file on disk."
    assert s["clean"] == f"Drop folder /app/ingest · {clean}"
    # A touched file (same content, newer time) is not a change.
    assert s["touchedIsClean"].endswith(clean)
    assert s["noExperiments"] == "Drop folder /app/ingest · No experiment to compare with its source file."


def test_the_summary_line_names_the_folder_it_has(out):
    s = out["summary"]
    assert s["noRoots"].startswith("No drop folder is set · ")
    assert s["noRootsObject"].startswith("No drop folder is set · ")
    assert s["localOnly"].startswith("Local folder /app/local · ")


# ------------------------------------------------------------- W4-ADMIN-UI


def test_a_dataset_folder_is_one_row_with_its_parts_and_size(out):
    f = out["folder"]
    assert f["whole"] == ["pion_hits_10x/ · 16 parts · 101.2 GB", None]
    assert f["onePart"] == "pion_hits_10x/ · 1 part · 4.5 GB"
    # Counts take the page's thousands separator (the locale of the test machine decides which).
    assert f["thousands"] in ("big/ · 12,345 parts · 5.0 GB", "big/ · 12\u202f345 parts · 5.0 GB",
                              "big/ · 12.345 parts · 5.0 GB", "big/ · 12 345 parts · 5.0 GB")
    # A plain file reads as its own name, with no chip.
    assert f["file"] == ["hits_all_models.parquet", None, None]


def test_an_incomplete_folder_says_how_many_parts_are_present(out):
    f = out["folder"]
    assert f["short"] == ["pion_hits_10x/ · 16 parts · 101.2 GB", "incomplete: 15 of 16 parts present"]
    assert f["none"] == "incomplete: 0 of 16 parts present"


def test_sizes_are_gigabytes_of_ten_to_the_ninth_as_the_server_writes_them(out):
    # `ingest/dataset_folder.py` size_text: GB from 10^9, MB below, two decimals from 100 000, else bytes.
    assert out["folder"]["small"] == ["1000.0 MB", "1.0 GB", "0.25 MB", "12.3 MB", "99,999 bytes", "0.10 MB", ""]


def test_each_reference_state_has_its_own_mark(out):
    r = out["reference"]
    # Read in place: a quiet note with the sentence as its title, never a chip, never a second line.
    assert r["ok"] == {"text": "read in place", "kind": "note", "showDetail": False,
                       "title": "16 parts are read in place from /app/ingest/pion_hits_10x/."}
    # Changed is a warn chip, missing a danger chip; both put the server's sentence in the row.
    assert (r["changed"]["text"], r["changed"]["kind"], r["changed"]["showDetail"]) == ("source changed", "changed", True)
    assert "Rebuild and Append are blocked until a Re-ingest" in r["changed"]["title"]
    assert r["missing"] == {"text": "source missing", "kind": "failed", "showDetail": True,
                            "title": "Part 3 is missing."}
    assert r["none"] is None and r["unknownState"] is None and r["absent"] is None


def test_durations_read_in_seconds_minutes_and_hours(out):
    d = dict((str(k), v) for k, v in out["durations"])
    assert d["0"] == "0 s" and d["45"] == "45 s" and d["0.4"] == "0 s"
    assert d["59.6"] == "1 min" and d["60"] == "1 min" and d["90"] == "2 min"
    assert d["719"] == "12 min" and d["720"] == "12 min" and d["3599"] == "1 h"
    assert d["3600"] == "1 h" and d["6060"] == "1 h 41 min" and d["7200"] == "2 h" and d["36000.4"] == "10 h"
    # Nothing for a duration that is not one.
    assert d["-1"] == "" and d["None"] == ""


def test_a_running_job_line_names_the_stage_its_detail_and_both_clocks(out):
    s = out["stage"]
    assert s["full"] == ("Archiving the Parquet parts · copying part 3 of 16 · 12 min in this stage · "
                         "1 h 41 min in all")
    assert s["noDetail"] == "Archiving the Parquet parts · 12 min in this stage · 1 h 41 min in all"
    assert s["noClocks"] == "Archiving the Parquet parts · copying part 3 of 16"
    assert s["seconds"] == "Archiving the Parquet parts · copying part 3 of 16 · 45 s in this stage · 45 s in all"
    assert s["noLabel"] == "" and s["nothing"] == ["", ""]


def test_the_row_shows_that_line_while_a_job_runs_and_keeps_todays_wording_otherwise(out):
    j = out["liveJob"]
    line = ("Archiving the Parquet parts · copying part 3 of 16 · 12 min in this stage · 1 h 41 min in all")
    assert j["create"] == line and j["retry"] == line and j["rebuild"] == line
    # A re-ingest keeps saying what it is served from while it runs.
    assert j["reingest"] == f"{line} — served from its previous data until the new tables verify"
    assert j["queued"] == "Waiting for the ingest worker"
    assert j["unstaged"] == "Ingesting (42%)"
    assert j["done"] == "Ingested — ready"
    assert j["failed"] == "Failed: No space left."


def test_a_row_offers_the_log_of_its_tables_newest_job(out):
    log = out["logs"]
    assert log["unread"] is None, "nothing is claimed before the logs list has been read"
    assert log["withLogs"] == {"available": True, "job_id": "aaaaaaaaaaaaaaaa", "status": "done",
                               "url": "/api/admin/ingest-logs/aaaaaaaaaaaaaaaa",
                               "json_url": "/api/admin/ingest-logs/aaaaaaaaaaaaaaaa?format=json"}
    assert log["noLog"] == {"available": False, "title": "No ingest log yet: logs are kept from this version on."}
    assert log["noTitle"] == log["noLog"]["title"]
    # A job that wrote no summary has the log alone.
    assert log["noJsonSummary"]["json_url"] is None and log["noJsonSummary"]["url"].endswith("cccccccccccccccc")
    assert log["emptyList"]["available"] is False
    assert log["byId"] == ["first_failed", None, None, None]
    assert log["activeJob"]["url"] == "/api/admin/ingest-logs/3333333333333333"
    assert log["activeJob"]["json_url"].endswith("3333333333333333?format=json")
    assert log["finishedJob"] == "/api/admin/ingest-logs/aaaaaaaaaaaaaaaa"


def test_a_table_whose_first_ingest_failed_gets_a_row_of_its_own(out):
    only = out["logOnly"]
    # Failed, unknown and interrupted yes; done (deleted later) and running no; changed_one has a row.
    assert only["tables"] == ["first_failed", "first_unknown", "first_interrupted"]
    assert only["chips"]["first_failed"] == {"text": "first ingest failed", "kind": "failed"}
    assert only["chips"]["first_unknown"] == {"text": "first ingest did not finish", "kind": "failed"}
    assert only["chips"]["first_interrupted"] == {"text": "first ingest did not finish", "kind": "failed"}
    assert only["rows"][0] == ["first_failed", True, "create_new", "/api/admin/ingest-logs/bbbbbbbbbbbbbbbb",
                               "/api/admin/ingest-logs/bbbbbbbbbbbbbbbb?format=json"]
    assert only["rows"][1][4] is None
    assert only["detail"]["first_failed"] == ("Ingest log of the ingest, started 2026-11-29 20:02 UTC, "
                                              "finished 2026-11-29 21:10 UTC.")
    assert only["detail"]["first_interrupted"].startswith("Ingest log of the ingest, started")
    assert "deleted_after_reingest" not in only["tables"], "only a first ingest leaves a log-only row"
    assert "finished" not in only["detail"]["first_unknown"]
    assert only["withRow"] == ["first_unknown", "first_interrupted"], "a table with an experiment row is not log-only"
    assert only["none"] == [[], [], []]


def test_the_logs_are_read_again_only_when_a_job_has_ended(out):
    e = out["ended"]
    assert e["first"] == [[], [["a", "j1"]]]
    assert e["stillRunning"] == [[], [["a", "j1"]]]
    assert e["done"] == [["a"], []]
    assert e["failedRebuild"] == ["a"], "any mode: every job writes a log"
    assert e["neverBusy"] == [] and e["gone"] == [] and e["noJob"] == ["a"]
    assert e["nulls"] == [[], []]


def test_rebuild_is_shut_with_the_servers_reason(out):
    r = out["rebuild"]
    assert r["available"] == {"disabled": False, "reason": None,
                              "title": "Re-derive every table of this experiment from its Parquet archive, atomically."}
    sentence = ("Part 3 changed since the ingest. It is served as ingested; Rebuild and Append are blocked until a "
                "Re-ingest.")
    assert r["refused"] == {"disabled": True, "title": sentence, "reason": sentence}
    assert r["refusedNoReason"]["disabled"] is True and r["refusedNoReason"]["reason"]
    # Its own rebuild under way says so, and does not repeat the server's "a job is active".
    assert r["busy"] == {"disabled": True, "title": "A rebuild of this experiment is under way.", "reason": None}
    assert r["busyAndRefused"]["reason"] is None
    assert all(n["disabled"] is False for n in r["notRead"]), "before the sources are read, Rebuild is as it was"


def test_the_summary_counts_first_ingests_that_did_not_finish(out):
    s = out["summaryLogOnly"]
    assert s["zero"] == "Drop folder /app/ingest · Every experiment with a tracked source matches its file on disk."
    assert s["one"] == ("Drop folder /app/ingest · Every experiment with a tracked source matches its file on disk. "
                        "1 first ingest did not finish, with no experiment (log below).")
    assert "2 first ingests did not finish" in s["two"] and "1 experiment has a newer file on disk" in s["two"]
    assert s["onlyLogs"] == "Drop folder /app/ingest · 1 first ingest did not finish, with no experiment (log below)."


def test_the_server_file_picker_lists_a_dataset_folder_as_one_entry(out):
    parquet, csv, dataset, one_part, short, bad = out["picker"]
    assert parquet == {"value": "/app/ingest/x.parquet", "format": "parquet", "label": "x.parquet — 2.9 GB",
                       "disabled": False, "title": ""}
    assert csv["label"] == "sub/y.csv — 52,000 bytes" and csv["format"] == "csv"
    assert dataset["value"] == "/app/ingest/pion_hits_10x" and dataset["format"] == "dataset"
    assert dataset["label"] == "pion_hits_10x/ · 16 parts · 101.2 GB" and dataset["disabled"] is False
    assert one_part["label"] == "one/ · 1 part · 4.5 GB"
    # A folder with a part missing, or a manifest that cannot be read, is listed with the server's sentence, not offered.
    assert short["disabled"] is True and short["label"].endswith("incomplete: 15 of 16 parts present.")
    assert short["title"] == "The dataset folder is incomplete: 15 of 16 parts present."
    assert bad["disabled"] is True and "manifest cannot be read" in bad["label"]


def test_a_first_ingest_the_server_still_runs_is_not_called_unfinished(out):
    only = out["logOnly"]
    assert only["liveSet"] == ["first_failed", "first_interrupted"]
    assert only["liveMap"] == ["first_unknown", "first_interrupted"]


def test_a_log_is_complete_only_with_its_summary_and_an_end(out):
    u = out["unsettled"]
    assert u["complete"] == []
    # Listed before its summary is written, still running, absent, or the list not read: read again.
    assert u["noSummary"] == ["first_unknown"] and u["running"] == ["first_running"]
    assert u["noLog"] == ["nowhere"] and u["unread"] == ["changed_one"]
    assert u["none"] == [[], []]
    assert u["bounds"] == [5, 1500]
