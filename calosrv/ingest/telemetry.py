"""A persistent log of every ingest job, and the measurements the server's hardware is chosen from.

A 10x ingest runs for hours on a machine whose RAM and disk are not fixed yet.
Two things follow. An operator watching it must be able to tell that it is
alive and where it is, long after the browser that submitted it was closed; and
every ingest, finished or failed, must leave a record of what it cost - wall
time, peak resident memory and spill per stage, the final database size - since
that record is the measurement the hardware will be sized from.

So each job writes two files under ``settings.ingest_log_dir/<table_name>/``,
sharing the stem ``<YYYYmmddTHHMMSSZ>_<job_id>_<mode>``:

* ``.log`` - human-readable, one timestamped UTC line per event: a header with
  the source and the resource settings, every stage transition with the wall
  time of the stage it closes, every record the ``calosrv`` loggers emit from
  the worker thread, a heartbeat every :data:`HEARTBEAT_INTERVAL_S`, and a
  summary (with the full traceback when the job failed);
* ``.json`` - the same facts, machine-readable. It is rewritten atomically at
  every stage transition and heartbeat, not only at the end, so a job the kernel
  kills for memory still leaves the peaks it reached before it died.

The resources are read by a sampler thread from ``/proc/self/status``, the
spill folder, the data volume and the database file sizes. It never touches the
DuckDB connection, which belongs to the worker and is not thread-safe.

The logs are kept indefinitely: they are kilobytes each, and the history of what
past ingests cost is the point of keeping them.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import shutil
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Settings
from ..db import naming
from ..errors import ApiError
from ..fsutil import atomic_write_text

log = logging.getLogger(__name__)

#: Seconds between two resource samples. Short enough to catch a stage's peak
#: within a few seconds, long enough that the sampler costs nothing measurable.
SAMPLE_INTERVAL_S = 5.0

#: Seconds between two heartbeat lines (and JSON rewrites) in a running job.
HEARTBEAT_INTERVAL_S = 60.0

#: Seconds between two detail lines of one stage. A stage's first detail is
#: always written and its last is kept in the JSON's stage record; between
#: them, a caller that reports every row group cannot flood the log.
DETAIL_LOG_INTERVAL_S = 1.0

#: The logger whose records, from the worker thread, go into a job's log.
CAPTURED_LOGGER = "calosrv"

#: A log record carrying this attribute is not copied into the job's log: the
#: telemetry writes that line itself, with more in it (the stage transition).
SKIP_RECORD_ATTR = "calosrv_telemetry_skip"

LOG_SUFFIX = ".log"
JSON_SUFFIX = ".json"

#: The file stamp: the job's start, in UTC, sortable as text.
STAMP_FORMAT = "%Y%m%dT%H%M%SZ"

#: A job id as ``JobStore`` makes it: 16 lower-case hex digits. Anything else
#: names no log, which is what keeps a download path-safe.
JOB_ID_PATTERN = re.compile(r"^[0-9a-f]{16}$")

_MODE_PATTERN = re.compile(r"^[a-z][a-z_]*$")
_STEM_PATTERN = re.compile(
    r"^(?P<stamp>\d{8}T\d{6}Z)_(?P<job_id>[0-9a-f]{16})_(?P<mode>[a-z][a-z_]*)$")

#: The stage open from the moment the worker picks the job up until the
#: pipeline reports its first stage: waiting for the write lock, applying the
#: spill cap, and - for a refused file - everything that happened at all.
START_STAGE = ("start", "Starting: waiting for the write lock and applying the spill cap")

#: What the log says of a job still running when its log closes.
INTERRUPTED_MESSAGE = "The ingest worker was interrupted before the job finished."

#: The stage after a committed change: warming the caches and queueing the
#: model analysis. Not one of the recipe's stages, so it never shows in the
#: job's progress, but its wall time is real and is not the commit's.
AFTER_COMMIT_STAGE = ("after_commit", "Warming the caches and queueing the model analysis")


# ------------------------------------------------------------------ paths --


def logs_root(settings: Settings) -> Path:
    return Path(settings.ingest_log_dir)


def log_urls(job_id: str) -> dict[str, str]:
    """Where the Admin panel downloads a job's log and its JSON summary."""
    url = f"/api/admin/ingest-logs/{job_id}"
    return {"job_id": job_id, "url": url, "json_url": f"{url}?format=json"}


def _inside(path: Path, root: Path) -> bool:
    """True when ``path``, symlinks resolved, lies inside ``root``."""
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):
        return False


def _valid_table_name(name: str) -> bool:
    try:
        naming.validate_experiment_name(name)
    except ApiError:
        return False
    return True


def log_paths(settings: Settings, table_name: str, job_id: str, mode: str,
              started: dt.datetime) -> tuple[Path, Path]:
    """The ``.log`` and ``.json`` of one job; raises ``ValueError`` for anything not path-safe."""
    name = naming.validate_experiment_name(table_name)
    if not JOB_ID_PATTERN.match(job_id):
        raise ValueError(f"not a job id: {job_id!r}")
    if not _MODE_PATTERN.match(mode):
        raise ValueError(f"not a job mode: {mode!r}")
    root = logs_root(settings)
    stamp = started.astimezone(dt.timezone.utc).strftime(STAMP_FORMAT)
    stem = f"{stamp}_{job_id}_{mode}"
    log_path = root / name / f"{stem}{LOG_SUFFIX}"
    if not _inside(log_path, root):
        raise ValueError(f"the log of {name!r} would lie outside {root}")
    return log_path, root / name / f"{stem}{JSON_SUFFIX}"


def _table_folders(root: Path, table_name: str | None) -> list[Path]:
    if not root.is_dir():
        return []
    if table_name is not None:
        candidates = [root / table_name]
    else:
        candidates = sorted(root.iterdir())
    return [folder for folder in candidates
            if _valid_table_name(folder.name) and folder.is_dir() and _inside(folder, root)]


def find_log(settings: Settings, job_id: str, fmt: str = "log") -> tuple[Path, str] | None:
    """The file of ``job_id`` in ``fmt`` (``log`` or ``json``) and its table, or None.

    Only a well-formed job id is looked up, only inside the logs root, and a
    file whose resolved path leaves the root (a symlink planted in it) is never
    returned.
    """
    if not JOB_ID_PATTERN.match(job_id or "") or fmt not in ("log", "json"):
        return None
    root = logs_root(settings)
    for folder in _table_folders(root, None):
        for path in sorted(folder.glob(f"*_{job_id}_*{LOG_SUFFIX}")):
            match = _STEM_PATTERN.match(path.stem)
            if match is None or match["job_id"] != job_id:
                continue
            wanted = path if fmt == "log" else path.with_suffix(JSON_SUFFIX)
            if wanted.is_file() and _inside(wanted, root):
                return wanted, folder.name
    return None


def _stamp_iso(stamp: str) -> str:
    return dt.datetime.strptime(stamp, STAMP_FORMAT).replace(tzinfo=dt.timezone.utc).isoformat()


def list_logs(settings: Settings, table_name: str | None = None) -> dict[str, Any]:
    """Every job log on disk, newest first, and the newest job of each table.

    Read from the folder, not from the job store or the registry, so the list
    survives a restart and holds a table whose first ingest failed before any
    registry row was written. Status and times come from each job's JSON; a log
    without one (written by a process that died before its first JSON) reports
    ``unknown``.
    """
    root = logs_root(settings)
    entries: list[dict[str, Any]] = []
    for folder in _table_folders(root, table_name):
        for path in folder.glob(f"*{LOG_SUFFIX}"):
            match = _STEM_PATTERN.match(path.stem)
            if match is None or not path.is_file() or not _inside(path, root):
                continue
            summary_path = path.with_suffix(JSON_SUFFIX)
            summary: dict[str, Any] = {}
            if summary_path.is_file() and _inside(summary_path, root):
                try:
                    summary = json.loads(summary_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    summary = {}
            urls = log_urls(match["job_id"])
            entries.append({
                "job_id": match["job_id"],
                "table_name": folder.name,
                "mode": match["mode"],
                "status": summary.get("status") or "unknown",
                "started_at": summary.get("started_at") or _stamp_iso(match["stamp"]),
                "finished_at": summary.get("finished_at"),
                "bytes": path.stat().st_size,
                "url": urls["url"],
                "json_url": urls["json_url"] if summary else None,
                "_stamp": match["stamp"],
            })
    entries.sort(key=lambda e: (e["_stamp"], e["started_at"] or ""), reverse=True)
    latest: dict[str, str] = {}
    for entry in entries:
        latest.setdefault(entry["table_name"], entry["job_id"])
        del entry["_stamp"]
    return {"logs": entries, "latest": latest}


# ------------------------------------------------------------ measurement --


@dataclass(frozen=True)
class Sample:
    """One reading of the process and the disks; None where the reading failed."""

    rss_bytes: int | None
    hwm_bytes: int | None
    spill_bytes: int | None
    free_bytes: int | None
    db_bytes: int | None
    wal_bytes: int | None


def read_rss() -> tuple[int | None, int | None]:
    """The process's resident set and its high-water mark, from ``/proc/self/status``.

    ``VmHWM`` is the process-lifetime peak, so it includes earlier jobs and the
    server's own warm caches; a stage's peak is the largest ``VmRSS`` sampled in
    it, which is why both are kept.
    """
    rss = hwm = None
    try:
        with open("/proc/self/status", encoding="ascii", errors="replace") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1]) * 1024
                elif line.startswith("VmHWM:"):
                    hwm = int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return rss, hwm


def folder_bytes(path: Path, depth: int = 4) -> int | None:
    """The total size of the files under ``path``; DuckDB creates and deletes them as it spills,
    so a file that vanishes between listing and stat is simply not counted."""
    total = 0
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                    elif depth > 0 and entry.is_dir(follow_symlinks=False):
                        total += folder_bytes(Path(entry.path), depth - 1) or 0
                except OSError:
                    continue
    except OSError:
        return None
    return total


def _file_bytes(path: Path) -> int | None:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0
    except OSError:
        return None


def wal_path(db_path: Path) -> Path:
    return db_path.with_name(db_path.name + ".wal")


def take_sample(settings: Settings) -> Sample:
    rss, hwm = read_rss()
    try:
        free = shutil.disk_usage(settings.data_dir).free
    except OSError:
        free = None
    return Sample(
        rss_bytes=rss, hwm_bytes=hwm,
        spill_bytes=folder_bytes(Path(settings.temp_dir)),
        free_bytes=free,
        db_bytes=_file_bytes(Path(settings.db_path)),
        wal_bytes=_file_bytes(wal_path(Path(settings.db_path))),
    )


def human_bytes(value: int | None) -> str:
    if value is None:
        return "n/a"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1000 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1000
    return f"{size:.2f} TB"  # pragma: no cover - the loop always returns


def human_seconds(seconds: float | None) -> str:
    if seconds is None:
        return "n/a"
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, secs = divmod(int(round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min {secs} s" if hours else f"{minutes} min {secs} s"


def _max(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else max(a, b)


def _min(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else min(a, b)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _iso(moment: dt.datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


def _line_stamp(moment: dt.datetime) -> str:
    return moment.astimezone(dt.timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z")


def _json_default(value: Any) -> Any:
    """NumPy scalars, paths and datetimes as JSON; anything else as its text."""
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return item()
        except (TypeError, ValueError):
            pass
    if isinstance(value, dt.datetime):
        return value.isoformat()
    return str(value)


def _finite(value: Any) -> Any:
    """Replace non-finite floats with None, recursively: JSON has no NaN."""
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else None
    if isinstance(value, dict):
        return {str(k): _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    return value


# -------------------------------------------------------------- the stages --


@dataclass
class _Stage:
    key: str
    label: str
    started_at: dt.datetime
    t0: float
    detail: str | None = None
    seconds: float | None = None
    peak_rss_bytes: int | None = None
    peak_spill_bytes: int | None = None
    min_free_bytes: int | None = None

    def elapsed(self) -> float:
        return self.seconds if self.seconds is not None else time.perf_counter() - self.t0

    def fold(self, sample: Sample) -> None:
        self.peak_rss_bytes = _max(self.peak_rss_bytes, sample.rss_bytes)
        self.peak_spill_bytes = _max(self.peak_spill_bytes, sample.spill_bytes)
        self.min_free_bytes = _min(self.min_free_bytes, sample.free_bytes)

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "label": self.label, "detail": self.detail,
            "started_at": _iso(self.started_at), "seconds": round(self.elapsed(), 3),
            "peak_rss_bytes": self.peak_rss_bytes, "peak_spill_bytes": self.peak_spill_bytes,
            "min_free_bytes": self.min_free_bytes,
        }


class _WorkerHandler(logging.Handler):
    """Copies the ``calosrv`` records of one thread - the job's worker - into the job's log.

    Filtered by thread, because the request threads and the model-run worker log
    through the same loggers while the ingest runs, and their lines are not this
    job's.
    """

    def __init__(self, telemetry: JobTelemetry, thread_id: int) -> None:
        super().__init__(level=logging.NOTSET)
        self._telemetry = telemetry
        self._thread_id = thread_id
        self.setFormatter(logging.Formatter())

    def filter(self, record: logging.LogRecord) -> bool:
        return record.thread == self._thread_id and not getattr(record, SKIP_RECORD_ATTR, False)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = record.getMessage()
            if record.exc_info:
                text = f"{text}\n{self.formatter.formatException(record.exc_info)}"
            moment = dt.datetime.fromtimestamp(record.created, dt.timezone.utc)
            self._telemetry.write(f"{record.levelname:<7} {record.name}: {text}", moment)
        except Exception:  # noqa: BLE001 - a log line must never fail the job
            pass


# ------------------------------------------------------------- the telemetry --


def _placement_text(referenced: Any) -> str:
    """How the archive holds the source, as the header's source line says it (unknown: nothing)."""
    if referenced is True:
        return "; read in place, not copied"
    if referenced is False:
        return "; copied into the archive"
    return ""


class JobTelemetry:
    """The log of one job, around the worker's run of it.

    Use as a context manager on the worker thread::

        with JobTelemetry(job, settings, source_path=staged.path) as tele:
            ...                          # stage(), detail(), record_error() as it runs

    Entering never raises and neither does leaving: a log that cannot be written
    (a full disk, an unwritable folder) is reported once to the server log and
    the job runs without one. An exception escaping the block is recorded with
    its traceback and propagates unchanged.
    """

    def __init__(self, job: Any, settings: Settings, *, source_path: Path | None = None,
                 sample_interval_s: float | None = None,
                 heartbeat_interval_s: float | None = None) -> None:
        self.job = job
        self.settings = settings
        self.source_path = source_path
        self.sample_interval_s = SAMPLE_INTERVAL_S if sample_interval_s is None else sample_interval_s
        self.heartbeat_interval_s = (HEARTBEAT_INTERVAL_S if heartbeat_interval_s is None
                                     else heartbeat_interval_s)
        self.log_path: Path | None = None
        self.json_path: Path | None = None
        self.started_at: dt.datetime = job.started_at or _now()
        self.finished_at: dt.datetime | None = None
        self.stages: list[_Stage] = []
        self.peak_rss_bytes: int | None = None
        self.peak_spill_bytes: int | None = None
        self.hwm_bytes: int | None = None
        self.temp_cap_bytes: int | None = None
        self.temp_cap_applied = False
        self.error: dict[str, Any] | None = None
        #: The status the log reports when the job store has not settled one:
        #: the log closes before ``JobStore._finish``, so a job still
        #: ``running`` at the close is one that something interrupted.
        self._status_override: str | None = None
        self.source: dict[str, Any] = {}
        self.settings_block: dict[str, Any] = {}
        self._handle = None
        self._handler: _WorkerHandler | None = None
        self._lock = threading.RLock()
        self._json_lock = threading.Lock()
        self._stop = threading.Event()
        self._sampler: threading.Thread | None = None
        self._last_heartbeat = time.monotonic()
        self._last_detail_line: float | None = None
        self._closed = False

    # -- lifecycle --

    def __enter__(self) -> JobTelemetry:
        try:
            self._open()
        except Exception:  # noqa: BLE001 - the job runs without a log rather than not at all
            log.exception("Could not open the ingest log of job %s (%s); the job runs without one",
                          getattr(self.job, "job_id", "?"), getattr(self.job, "table_name", "?"))
            self._release()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc is not None and self.error is None:
            self.record_error(exc, tb)
        self.close()
        return False

    @property
    def active(self) -> bool:
        return self._handle is not None and not self._closed

    def _open(self) -> None:
        job = self.job
        self.log_path, self.json_path = log_paths(
            self.settings, job.table_name, job.job_id, job.mode, self.started_at)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        # Line-buffered: a process killed for memory still leaves every line up
        # to its last heartbeat on the disk.
        self._handle = open(self.log_path, "a", encoding="utf-8", buffering=1)
        job.log_path = self.log_path
        job.telemetry = self
        self.source = self._describe_source()
        self.settings_block = self._describe_settings()
        self._write_header()
        first = take_sample(self.settings)
        self.hwm_bytes = first.hwm_bytes
        self._begin_stage(*START_STAGE, detail=None, sample=first)
        self._handler = _WorkerHandler(self, threading.get_ident())
        logging.getLogger(CAPTURED_LOGGER).addHandler(self._handler)
        self.write_json()
        self._sampler = threading.Thread(target=self._sample_loop, daemon=True,
                                         name=f"calosrv-ingest-telemetry-{job.job_id}")
        self._sampler.start()

    def close(self) -> None:
        """Stop the sampler, close the open stage, write the summary and the final JSON."""
        if self._closed:
            return
        try:
            self._stop.set()
            if self._sampler is not None:
                self._sampler.join(timeout=max(5.0, 2 * self.sample_interval_s))
            if self._handle is not None:
                self.finished_at = getattr(self.job, "finished_at", None) or _now()
                sample = self._safe_sample()
                with self._lock:
                    if sample is not None:
                        self._fold(sample)
                    if self.stages and self.stages[-1].seconds is None:
                        self.stages[-1].seconds = round(self.stages[-1].elapsed(), 3)
                status = getattr(self.job, "status", None)
                if status in ("queued", "running"):
                    self._status_override = "failed"
                    if self.error is None:
                        self.error = {"message": INTERRUPTED_MESSAGE, "type": None,
                                      "traceback": None}
                elif self.error is None and status == "failed":
                    self.error = {"message": getattr(self.job, "error", None), "type": None,
                                  "traceback": None}
                self._write_summary(sample)
                self.write_json(final=True)
        except Exception:  # noqa: BLE001 - closing a log must never fail the job
            log.exception("Could not finish the ingest log of job %s",
                          getattr(self.job, "job_id", "?"))
        finally:
            self._release()

    def _release(self) -> None:
        """Remove the handler, close the file and detach from the job, whatever happened."""
        self._closed = True
        self._stop.set()
        if self._handler is not None:
            logging.getLogger(CAPTURED_LOGGER).removeHandler(self._handler)
            self._handler = None
        if self._handle is not None:
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None
        if getattr(self.job, "telemetry", None) is self:
            self.job.telemetry = None

    # -- what the worker reports --

    def stage(self, key: str, label: str, detail: str | None = None) -> None:
        """A stage transition: close the stage before it and open ``key``."""
        if not self.active:
            return
        try:
            self._begin_stage(key, label, detail=detail, sample=self._safe_sample())
            self.write_json()
        except Exception:  # noqa: BLE001
            pass

    def detail(self, detail: str) -> None:
        """Where the open stage is, e.g. "part 3 of 16"; logged once per change."""
        if not self.active:
            return
        try:
            with self._lock:
                current = self.stages[-1] if self.stages else None
                if current is None or current.detail == detail:
                    return
                current.detail = detail
                now = time.monotonic()
                if (self._last_detail_line is not None
                        and now - self._last_detail_line < DETAIL_LOG_INTERVAL_S):
                    return
                self._last_detail_line = now
            self.write(f"  {current.key}: {detail} "
                       f"({human_seconds(current.elapsed())} into the stage)")
        except Exception:  # noqa: BLE001
            pass

    def temp_cap(self, cap_bytes: int) -> None:
        """The spill cap ``db.settings.apply_temp_cap`` set at this job's start."""
        self.temp_cap_bytes = int(cap_bytes)
        self.temp_cap_applied = True
        self.settings_block["temp_cap_bytes"] = self.temp_cap_bytes
        self.settings_block["temp_cap_applied"] = True
        if self.active:
            self.write(f"Spill cap set for this job: {human_bytes(cap_bytes)} "
                       f"(max_temp_directory_size = {cap_bytes} B)")

    def record_error(self, exc: BaseException, tb=None) -> None:
        """Keep the exception and its full traceback for the summary and the JSON."""
        message = getattr(exc, "detail", None) or str(exc) or type(exc).__name__
        text = "".join(traceback.format_exception(type(exc), exc, tb or exc.__traceback__))
        self.error = {"message": str(message), "type": type(exc).__name__, "traceback": text}

    # -- writing --

    def write(self, text: str, moment: dt.datetime | None = None) -> None:
        """One timestamped line; continuation lines indented under it."""
        handle = self._handle
        if handle is None:
            return
        stamp = _line_stamp(moment or _now())
        lines = str(text).splitlines() or [""]
        body = f"{stamp}  {lines[0]}\n" + "".join(f"{' ' * (len(stamp) + 2)}{line}\n"
                                                   for line in lines[1:])
        with self._lock:
            try:
                handle.write(body)
            except (OSError, ValueError):
                pass

    def document(self, final: bool = False) -> dict[str, Any]:
        job = self.job
        with self._lock:
            stages = [stage.as_dict() for stage in self.stages]
        result = getattr(job, "result", None) or {}
        archive = result.get("archive") or {}
        db_path = Path(self.settings.db_path)
        status = self._status_override or getattr(job, "status", None)
        return _finite({
            "job_id": job.job_id,
            "table_name": job.table_name,
            "mode": job.mode,
            "status": status,
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at) if final else None,
            "kind": getattr(job, "kind", None),
            "schema": getattr(job, "schema", None) or result.get("schema"),
            "source": self.source,
            "settings": self.settings_block,
            "stages": stages,
            "peaks": {"rss_bytes": self.peak_rss_bytes, "spill_bytes": self.peak_spill_bytes,
                      "process_rss_hwm_bytes": self.hwm_bytes},
            "result": {
                "n_hits": result.get("n_hits"),
                "n_events": result.get("n_events"),
                "archive": {"parts": archive.get("parts"), "rows": archive.get("rows"),
                            "bytes": archive.get("bytes")},
                "db_file_bytes": _file_bytes(db_path),
                "wal_bytes": _file_bytes(wal_path(db_path)),
                "checks": result.get("checks") or {},
                "warnings": list(getattr(job, "warnings", None) or []),
                "timings": result.get("timings") or [],
            },
            "error": self.error,
        })

    def write_json(self, final: bool = False) -> None:
        if self.json_path is None:
            return
        try:
            text = json.dumps(self.document(final=final), indent=2, default=_json_default,
                              ensure_ascii=False)
            # Two threads (the worker at a transition, the sampler at a
            # heartbeat) share one temporary sibling: serialise them.
            with self._json_lock:
                atomic_write_text(self.json_path, text + "\n")
        except Exception:  # noqa: BLE001
            pass

    # -- internals --

    def _describe_source(self) -> dict[str, Any]:
        """The source block: what the submitter knew (``job.source_meta``) over what a stat shows."""
        job = self.job
        path = self.source_path
        block: dict[str, Any] = {"name": getattr(job, "source_name", None),
                                 "path": str(path) if path is not None else None,
                                 "kind": None, "bytes": getattr(job, "size_bytes", None) or None,
                                 "parts": None, "origin": getattr(job, "origin", None)}
        if path is not None:
            try:
                if path.is_dir():
                    files = [p for p in sorted(path.iterdir()) if p.is_file()]
                    parquet = [p for p in files if p.suffix == ".parquet"]
                    block.update(kind="dataset", parts=len(parquet) or len(files),
                                 bytes=sum(p.stat().st_size for p in (parquet or files)))
                elif path.is_file():
                    block.update(kind="file", parts=1, bytes=path.stat().st_size)
            except OSError:
                pass
        meta = getattr(job, "source_meta", None)
        if isinstance(meta, dict):
            block.update(meta)
        return block

    def _describe_settings(self) -> dict[str, Any]:
        import duckdb

        from .. import __version__
        from ..db import settings as db_settings

        s = self.settings
        try:
            cap = db_settings.temp_cap_bytes(s)
        except Exception:  # noqa: BLE001
            cap = None
        self.temp_cap_bytes = cap
        return {
            "memory_gb": getattr(s, "memory_gb", None),
            "memory_source": getattr(s, "memory_source", None),
            "container_memory_gb": getattr(s, "container_memory_gb", None),
            "threads": getattr(s, "threads", None),
            "threads_source": getattr(s, "threads_source", None),
            "temp_cap_bytes": cap,
            "temp_cap_applied": False,
            "max_temp_gb": getattr(s, "max_temp_gb", None),
            "preview_cap_rows": getattr(s, "preview_cap_rows", None),
            "data_dir": str(getattr(s, "data_dir", "")),
            "temp_dir": str(getattr(s, "temp_dir", "")),
            "db_path": str(getattr(s, "db_path", "")),
            "config_warnings": list(getattr(s, "config_warnings", ()) or ()),
            "duckdb_version": duckdb.__version__,
            "calosrv_version": __version__,
        }

    def _write_header(self) -> None:
        job, src, st = self.job, self.source, self.settings_block
        container = st.get("container_memory_gb")
        schema = getattr(job, "schema", None)
        lines = [
            f"Ingest job {job.job_id}: {job.mode} of {job.table_name!r}",
            f"Submitted {_iso(getattr(job, 'submitted_at', None))}, started {_iso(self.started_at)}",
            f"Source: {src.get('path') or src.get('name')} ({src.get('kind') or 'unknown kind'}, "
            f"{human_bytes(src.get('bytes'))}, {src.get('parts') or 'unknown'} part(s); "
            f"origin {src.get('origin') or 'not recorded'}"
            + _placement_text(src.get("referenced")) + ")",
            f"Schema: {_schema_text(schema) if schema else 'recognised during validation'}",
            f"DuckDB memory limit: {st.get('memory_gb')} GB ({st.get('memory_source')}); "
            f"container memory: {f'{container:g} GiB' if container is not None else 'no limit found'}",
            f"DuckDB threads: {st.get('threads')} ({st.get('threads_source')})",
            f"Spill cap now: {human_bytes(st.get('temp_cap_bytes'))} "
            f"({'CALOSRV_MAX_TEMP_GB=' + format(st['max_temp_gb'], 'g') if st.get('max_temp_gb') is not None else 'half the spill filesystem free space, at least 1 GiB'})",
            f"Preview cap: {st.get('preview_cap_rows')} rows",
            f"Data: {st.get('data_dir')}; spill: {st.get('temp_dir')}; database: {st.get('db_path')}",
            f"DuckDB {st.get('duckdb_version')}, calosrv {st.get('calosrv_version')}",
        ]
        for warning in st.get("config_warnings") or ():
            lines.append(f"Configuration warning: {warning}")
        for line in lines:
            self.write(line)

    def _safe_sample(self) -> Sample | None:
        try:
            return take_sample(self.settings)
        except Exception:  # noqa: BLE001
            return None

    def _fold(self, sample: Sample) -> None:
        self.peak_rss_bytes = _max(self.peak_rss_bytes, sample.rss_bytes)
        self.peak_spill_bytes = _max(self.peak_spill_bytes, sample.spill_bytes)
        self.hwm_bytes = _max(self.hwm_bytes, sample.hwm_bytes)
        if self.stages:
            self.stages[-1].fold(sample)

    def _begin_stage(self, key: str, label: str, detail: str | None,
                     sample: Sample | None) -> None:
        now = _now()
        with self._lock:
            previous = self.stages[-1] if self.stages else None
            if sample is not None and previous is not None:
                previous.fold(sample)
            if previous is not None and previous.seconds is None:
                previous.seconds = round(previous.elapsed(), 3)
            stage = _Stage(key=key, label=label, started_at=now, t0=time.perf_counter(),
                           detail=detail)
            self.stages.append(stage)
            self._last_detail_line = None
            if sample is not None:
                self._fold(sample)
        closing = (f" ({previous.key} took {human_seconds(previous.seconds)})"
                   if previous is not None else "")
        index = len(self.stages)
        self.write(f"Stage {index}: {key} - {label}"
                   f"{': ' + detail if detail else ''}{closing}")

    def _sample_loop(self) -> None:
        while not self._stop.wait(self.sample_interval_s):
            try:
                sample = take_sample(self.settings)
                with self._lock:
                    self._fold(sample)
                if time.monotonic() - self._last_heartbeat >= self.heartbeat_interval_s:
                    self._last_heartbeat = time.monotonic()
                    self._heartbeat(sample)
                    self.write_json()
            except Exception:  # noqa: BLE001 - the sampler must never take the job down
                continue

    def _heartbeat(self, sample: Sample) -> None:
        with self._lock:
            stage = self.stages[-1] if self.stages else None
            in_stage = stage.elapsed() if stage else None
        where = (f"{stage.key} ({stage.label}{', ' + stage.detail if stage.detail else ''})"
                 if stage else "none")
        self.write(
            f"heartbeat: stage {where} for {human_seconds(in_stage)}; "
            f"RSS {human_bytes(sample.rss_bytes)} (peak {human_bytes(self.peak_rss_bytes)}); "
            f"spill {human_bytes(sample.spill_bytes)} (peak {human_bytes(self.peak_spill_bytes)}); "
            f"free on the data volume {human_bytes(sample.free_bytes)}; "
            f"DuckDB file {human_bytes(sample.db_bytes)} + WAL {human_bytes(sample.wal_bytes)}")

    def _write_summary(self, sample: Sample | None) -> None:
        job = self.job
        doc = self.document(final=True)
        res = doc["result"]
        archive = res["archive"]
        total = ((self.finished_at - self.started_at).total_seconds()
                 if self.finished_at and self.started_at else None)
        checks = res.get("checks") or {}
        failed = sorted(k for k, v in checks.items() if v == "FAIL")
        warned = sorted(k for k, v in checks.items() if v == "WARN")
        lines = [
            "---- summary ----",
            f"Status: {doc['status']}"
            + (" (interrupted before the job finished)" if self._status_override
               else f" ({job.stage_label})" if getattr(job, "stage_label", None) else ""),
            f"Wall time: {human_seconds(total)}",
            f"Kind: {doc.get('kind') or 'unknown'}; schema: {_schema_text(doc.get('schema'))}",
            f"Hits: {_count(res.get('n_hits'))}; events: {_count(res.get('n_events'))}",
            f"Archive: {_count(archive.get('parts'))} part(s), {_count(archive.get('rows'))} rows, "
            f"{human_bytes(archive.get('bytes'))}"
            + (" (the source is read in place; the archive keeps no copy)"
               if self.source.get("referenced") is True else ""),
            f"DuckDB file: {human_bytes(res.get('db_file_bytes'))}; "
            f"WAL: {human_bytes(res.get('wal_bytes'))}",
            f"Peaks during the job: RSS {human_bytes(self.peak_rss_bytes)}, spill "
            f"{human_bytes(self.peak_spill_bytes)}; process RSS high-water mark "
            f"{human_bytes(self.hwm_bytes)}",
            f"Spill cap: {human_bytes(self.temp_cap_bytes)}"
            + ("" if self.temp_cap_applied else " (computed, not applied)"),
            f"Verification: {len(checks)} check(s)"
            + (f"; failed: {', '.join(failed)}" if failed else "")
            + (f"; warned: {', '.join(warned)}" if warned else "")
            + ("; all passed" if checks and not failed and not warned else ""),
        ]
        warnings = res.get("warnings") or []
        lines.append(f"Warnings: {len(warnings)}" if warnings else "Warnings: none")
        lines.extend(f"  - {w}" for w in warnings)
        lines.append(f"{'stage':<14}{'seconds':>12}{'peak RSS':>14}{'peak spill':>14}"
                     f"{'min free':>14}  detail")
        for stage in doc["stages"]:
            lines.append(
                f"{stage['key']:<14}{stage['seconds']:>12.3f}"
                f"{human_bytes(stage['peak_rss_bytes']):>14}"
                f"{human_bytes(stage['peak_spill_bytes']):>14}"
                f"{human_bytes(stage['min_free_bytes']):>14}  {stage['detail'] or ''}")
        for line in lines:
            self.write(line)
        if self.error is not None:
            self.write(f"Error: {self.error.get('message')}")
            if self.error.get("traceback"):
                self.write("Traceback:\n" + self.error["traceback"].rstrip())


def _schema_text(schema: Any) -> str:
    """``hits_all_models v1 (99 columns)`` from the job result's schema block; a label as it is."""
    if isinstance(schema, dict):
        text = f"{schema.get('name')} v{schema.get('version')}"
        return f"{text} ({schema['n_columns']} columns)" if schema.get("n_columns") else text
    return str(schema) if schema else "unknown"


def _count(value: Any) -> str:
    return f"{value:,}" if isinstance(value, int) else "n/a"
