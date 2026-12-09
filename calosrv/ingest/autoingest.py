"""Ingest the datasets dropped into a folder: once each, and never over an existing one.

At every start - and on the Admin Settings panel's Scan now - the server looks
in ``CALOSRV_AUTO_INGEST_DIR`` (compose: the repository's ./ingest, mounted
read-only at /app/ingest) and turns each new CSV or Parquet file into an experiment named
after it. It is idempotent by construction. A file is skipped when its
experiment already exists in any form - a registry row in any status, a table,
an archive - or when the same file is already archived under another name.
Nothing is ever forced; replacing an experiment is the upload dialog's Replace,
asked for explicitly. A file that has *changed* since its experiment was
ingested from it - the hf-sync service refreshes ./ingest at every start - is
reported as such (action ``changed``) and left alone: the Source files section
of Admin Settings offers Re-ingest for it, and the scan never does.

The scan only decides and queues. The ingests run on the single worker every
upload uses, one at a time, so the server answers at once and memory holds one
ingest at a time. A file that fails its pre-flight check is reported and left
alone, rather than becoming a failed experiment at every boot. An ingest that
crashes leaves a registry row, which the next boot sees as existing, so a bad
file cannot put a restarting container into a loop.

**Dataset folders.** A sub-folder holding a ``_manifest.json`` (``tools/
pack_hits.py``'s output, ``dataset_folder.py``) is one candidate, named after
the folder, reported as ``<folder>/``. It is settled once the newest of its
manifest and its listed parts is older than the settle window, and it is
*incomplete* - reported, never queued - while a listed part is missing or not
of its listed size, which is how a folder still downloading looks. Only the
listed parts count: a stale part left by an earlier packaging is ignored. A
sub-folder without a manifest is reported as ``not_dataset`` rather than passed
over in silence, and a folder is never deleted, whatever its ingest does.

**Read in place.** A Parquet file or a dataset folder found here is archived by
reference (``archive.should_reference``): the archive keeps no copy, so the
free-space check (``space.check``) leaves the copy out, and the job's
``source_meta`` says ``referenced``. A CSV is copied into the archive as always.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import Settings
from ..db import archive, catalog, naming, registry
from ..errors import IngestError, InsufficientStorageError, ValidationError
from . import dataset_folder, formats, load, source_state, space
from .load import MODE_CREATE_NEW
from .stream import StagedFile

log = logging.getLogger(__name__)

#: The suffixes the scan picks up. ``.txt`` is accepted by the other routes but
#: not collected here: a folder of notes should not become experiments.
SCANNED_SUFFIXES = (".csv", ".parquet")

#: Names of files still being written by the usual tools.
_TEMPORARY_SUFFIXES = (".tmp", ".part", ".partial", ".crdownload", ".download")

#: Scans are serialised: two at once could each queue the same new file.
_SCAN_LOCK = threading.Lock()


@dataclass
class ScanEntry:
    """What the scan did with one file. ``action`` is one of the documented outcomes.

    ``changed`` is the one added for source tracking: the experiment exists and
    this file differs from what it was ingested from. It is a report, never a job.
    ``incomplete`` (a dataset folder with a listed part missing or short) and
    ``not_dataset`` (a sub-folder without a manifest) are reports too. A
    folder's ``file`` is its name with a trailing ``/``.
    """

    file: str
    table_name: str | None
    action: str
    detail: str = ""
    job_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"file": self.file, "table_name": self.table_name, "action": self.action,
                "detail": self.detail, "job_id": self.job_id}


@dataclass
class ScanReport:
    """One scan of the drop folder, as the Admin Settings panel shows it."""

    enabled: bool
    dir: str | None
    scanned_at: str | None = None
    entries: list[ScanEntry] = field(default_factory=list)
    #: Why the scan did not run, when it did not.
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "dir": self.dir, "scanned_at": self.scanned_at,
                "reason": self.reason, "entries": [e.as_dict() for e in self.entries]}


def _unsettled(label: str, age: float, settle_s: float) -> ScanEntry:
    return ScanEntry(
        label, None, "unsettled",
        # A clock ahead of the server's gives a negative age: "just now".
        f"Modified {max(age, 0.0):.0f} s ago. It is picked up once it has been unchanged for "
        f"{settle_s:.0f} s, by a scan that then runs by itself, or with Scan now.",
    )


#: What a submitted entry adds when its source is read in place.
READ_IN_PLACE = " It is read in place: the archive keeps no copy."

#: What a sub-folder without a manifest is told.
NOT_DATASET = (f"A folder without {dataset_folder.MANIFEST_NAME}. Only a dataset folder written "
               "by tools/pack_hits.py (its part-NNNNN.parquet files and the manifest that lists "
               "them) is ingested from a sub-folder; move a single file to the top level instead.")


def _folder_candidate(path: Path, settle_s: float, now: float) -> ScanEntry | None:
    """None when the folder is a complete, settled dataset; else the entry that says why not."""
    label = f"{path.name}/"
    if not dataset_folder.is_dataset_folder(path):
        return ScanEntry(label, None, "not_dataset", NOT_DATASET)
    try:
        dataset = dataset_folder.read(path)
    except IngestError as exc:
        return ScanEntry(label, None, "rejected", exc.detail)
    present, total, problems = dataset_folder.presence(dataset)
    if present < total:
        return ScanEntry(
            label, None, "incomplete",
            f"The dataset folder is {dataset_folder.incomplete_text(present, total)} "
            f"({'; '.join(problems)}). It is ingested once every listed part is there, by "
            "the next scan.")
    age = now - dataset_folder.newest_mtime_ns(dataset) / 1e9
    if age < settle_s:
        return _unsettled(label, age, settle_s)
    return None


def candidates(root: Path, settle_s: float, now: float) -> tuple[list[Path], list[ScanEntry]]:
    """The files and dataset folders to consider, and entries for those that cannot be yet.

    Only the folder's top level, and its sub-folders as wholes. Hidden and
    temporary names are passed over silently; a file modified in the last
    ``settle_s`` seconds is reported as still being written, and a link whose
    target the container cannot see is reported rather than skipped without a
    word. A sub-folder is a candidate when it is a complete, settled dataset
    folder; otherwise it is reported (``not_dataset``, ``incomplete``,
    ``unsettled`` or ``rejected``). Folders come first, so that a folder and a
    file deriving one name give the name to the folder.
    """
    folders: list[Path] = []
    files: list[Path] = []
    waiting: list[ScanEntry] = []
    for path in sorted(root.iterdir()):
        name = path.name
        if name.startswith((".", "~")) or name.lower().endswith(_TEMPORARY_SUFFIXES):
            continue
        try:
            is_folder = path.is_dir()
        except OSError:
            continue
        if is_folder:
            try:
                entry = _folder_candidate(path, settle_s, now)
            except OSError as exc:
                entry = ScanEntry(f"{name}/", None, "rejected", f"Could not be read: {exc}")
            if entry is None:
                folders.append(path)
            else:
                waiting.append(entry)
            continue
        if path.suffix.lower() not in SCANNED_SUFFIXES:
            continue
        if path.is_symlink() and not path.exists():
            waiting.append(ScanEntry(name, None, "rejected",
                                     "A link whose target is not visible inside the container. "
                                     "Move or hard-link the file into the folder instead."))
            continue
        try:
            if not path.is_file():
                continue
            age = now - path.stat().st_mtime
        except OSError:
            continue
        if age < settle_s:
            waiting.append(_unsettled(name, age, settle_s))
            continue
        files.append(path)
    return folders + files, waiting


def scan(database, settings: Settings, store) -> ScanReport:
    """Queue an ingest for every new file in the drop folder. Never raises."""
    root = settings.auto_ingest_dir
    if root is None:
        return ScanReport(enabled=False, dir=None, reason="CALOSRV_AUTO_INGEST_DIR is not set.")
    if not root.is_dir():
        log.warning("Automatic ingest is off: the drop folder %s does not exist", root)
        return ScanReport(enabled=False, dir=str(root),
                          reason=f"The drop folder {root} does not exist.")

    with _SCAN_LOCK:
        report = ScanReport(
            enabled=True, dir=str(root),
            scanned_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        )
        try:
            files, waiting = candidates(root, settings.auto_ingest_settle_s, time.time())
        except OSError as exc:
            report.reason = f"The drop folder could not be read: {exc}"
            log.warning("Automatic ingest: %s", report.reason)
            return report
        report.entries.extend(waiting)

        claimed: dict[str, str] = {}
        active = store.active_names()
        for path in files:
            try:
                entry = _consider(database, settings, store, path, claimed, active)
            except Exception as exc:  # noqa: BLE001 - one file must never stop the scan
                log.exception("Automatic ingest could not consider %s", path.name)
                entry = ScanEntry(_label(path), None, "rejected", f"Could not be examined: {exc}")
            report.entries.append(entry)
        report.entries.sort(key=lambda e: e.file)

    for entry in report.entries:
        if entry.action != "exists":  # that line is logged where it is decided
            log.info("Automatic ingest: %s -> %s. %s", entry.file, entry.action, entry.detail)
    return report


class SettleWatch:
    """Scan again once the files a scan found still being written have settled.

    A file modified within the settle window is taken to be still copying and
    waits. At boot that window also catches a file that has only just arrived -
    a dataset whose download finished moments before ``docker compose up`` -
    which would otherwise wait for the next start or for Scan now, so the
    README's first start could quietly leave it out. Whenever a scan leaves
    files waiting, one more scan therefore runs once they would be settled, and
    again after that while any still are; each publishes its report where the
    Admin Settings panel reads it. The scans stay idempotent, so a file that
    settled and was queued in between is reported as queued, not queued twice.
    """

    def __init__(self, database, settings: Settings, store, publish) -> None:
        self._database = database
        self._settings = settings
        self._store = store
        self._publish = publish
        self._lock = threading.Lock()
        self._running = threading.Lock()
        self._timer: threading.Timer | None = None
        self._stopped = False

    @property
    def delay_s(self) -> float:
        """One second past the settle window, so the waiting files have left it."""
        return float(self._settings.auto_ingest_settle_s) + 1.0

    def after(self, report: ScanReport) -> bool:
        """Schedule one more scan when ``report`` left files settling; whether it did."""
        waiting = [e.file for e in report.entries if e.action == "unsettled"]
        if not report.enabled or not waiting:
            return False
        with self._lock:
            if self._stopped:
                return False
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.delay_s, self._run)
            self._timer.daemon = True
            self._timer.start()
        log.info("Automatic ingest: %s still settling; scanning again in %.0f s",
                 ", ".join(waiting), self.delay_s)
        return True

    def _run(self) -> None:
        with self._running:
            with self._lock:
                if self._stopped:
                    return
                self._timer = None
            report = scan(self._database, self._settings, self._store)
            self._publish(report)
        self.after(report)

    def stop(self, timeout: float = 10.0) -> None:
        """Cancel a pending scan and wait for a running one: called at shutdown."""
        with self._lock:
            self._stopped = True
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        if self._running.acquire(timeout=timeout):
            self._running.release()


def _changed_detail(settings: Settings, record: registry.ExperimentRecord, path: Path) -> str | None:
    """The source-state sentence when ``path`` is the file the experiment came from and differs.

    None when the experiment's recorded source is another file (an upload, or a
    file of the same derived name elsewhere), or when this file matches it: the
    experiment simply exists then.
    """
    try:
        manifest = archive.read_manifest(settings, record.table_name)
    except (OSError, ValueError, TypeError, KeyError):
        manifest = None
    source = source_state.inspect(record, settings, manifest=manifest)
    if source.state != source_state.CHANGED or source.resolved is None:
        return None
    if source.resolved != path.resolve():
        return None
    return source.detail


def _label(path: Path) -> str:
    """How the report names a candidate: a file by its name, a folder as ``<name>/``."""
    return f"{path.name}/" if path.is_dir() else path.name


def _consider(database, settings: Settings, store, path: Path,
              claimed: dict[str, str], active: set[str]) -> ScanEntry:
    """Decide what to do with one file or dataset folder: name, collisions, existence, checks."""
    folder = path.is_dir()
    label = _label(path)
    try:
        # A folder's whole name: "pion_10x.v2/" is not a file with a suffix.
        name = naming.derive_experiment_name(path.name if folder else path.stem)
    except ValidationError as exc:
        hint = ("Rename the folder." if folder else
                "Rename the file, or ingest it from the Upload dataset section of Admin Settings.")
        return ScanEntry(label, None, "invalid_name", f"{exc.detail} {hint}")
    if name in claimed:
        return ScanEntry(label, name, "name_collision",
                         f"{claimed[name]} already takes the name {name!r} in this scan.")
    claimed[name] = label

    with database.read_cursor() as con:
        present = catalog.presence(con, settings, name)
        record = registry.get_experiment(con, name) if present.status is not None else None
    if present.exists:
        # The wording the operations directive specifies, for grepping the log.
        log.info("Table '%s' already exists in database catalog. Skipping automatic ingestion.",
                 name)
        detail = f"Experiment {name!r} already exists ({present.describe()})."
        if present.status == registry.STATUS_FAILED:
            detail += (" It failed earlier: use Retry ingest under Source files in Admin "
                       "Settings.")
        elif present.status == registry.STATUS_READY and record is not None:
            changed = _changed_detail(settings, record, path)
            if changed is not None:
                what = ("this dataset folder is not what it was ingested from" if folder
                        else "this file has changed since it was ingested")
                return ScanEntry(
                    label, name, "changed",
                    f"Experiment {name!r} exists, and {what}. {changed} It is never re-ingested "
                    "by itself: use Re-ingest under Source files in Admin Settings.")
        return ScanEntry(label, name, "exists", detail)
    if name in active:
        return ScanEntry(label, name, "queued",
                         f"An ingest into {name!r} is already queued or running.")
    if folder:
        return _consider_folder(database, settings, store, path, name)

    size = path.stat().st_size
    twin = catalog.archived_as(settings, path.name, size)
    if twin is not None:
        return ScanEntry(path.name, name, "same_source",
                         f"This file ({size:,} bytes) is already archived as experiment {twin!r}.")

    try:
        fmt = formats.detect_format(path)
        with database.read_cursor() as con:
            check = formats.validate(con, path, fmt)
        referenced = load.is_referenced(settings, path, fmt, check)
        space.check(settings, path, fmt, copied=not referenced, size=size, name=name,
                    source_check=check)
    except InsufficientStorageError as exc:
        return ScanEntry(path.name, name, "no_space", exc.detail)
    except IngestError as exc:
        return ScanEntry(path.name, name, "rejected", exc.detail)

    job = store.submit(
        table_name=name,
        staged=StagedFile(path=path, original_name=path.name, size_bytes=size),
        mode=MODE_CREATE_NEW,
        display_name=path.stem,
        # The file belongs to whoever dropped it; the ingest reads it in place.
        delete_source=False,
        kind=check.schema.kind,
        schema=check.schema.label,
        origin=source_state.ORIGIN_DROP_FOLDER,
        source_meta={"referenced": referenced},
    )
    rows = f", {check.rows:,} rows" if check.rows is not None else ""
    return ScanEntry(path.name, name, "submitted",
                     f"Queued as a {fmt.upper()} ingest ({size:,} bytes{rows}, "
                     f"{check.schema.label}).{READ_IN_PLACE if referenced else ''}",
                     job_id=job.job_id)


def _consider_folder(database, settings: Settings, store, path: Path, name: str) -> ScanEntry:
    """A complete, settled dataset folder whose name is free: the twin check, the checks, the job.

    The twin is the same manifest already archived under another name; its
    digest (which covers every part's SHA-256) decides, never the folder's name.
    The free-space check takes the listed parts' total size, and the folder is
    submitted to be read in place and never deleted: referenced, unless a
    listed part is a link leading out of the drop folder, which is copied.
    """
    label = f"{path.name}/"
    try:
        dataset = dataset_folder.read(path)
    except IngestError as exc:
        return ScanEntry(label, name, "rejected", exc.detail)
    twin = catalog.dataset_archived_as(settings, dataset.manifest_digest)
    if twin is not None:
        return ScanEntry(label, name, "same_source",
                         f"This dataset folder ({dataset.describe()}) is already archived as "
                         f"experiment {twin!r}.")
    try:
        with database.read_cursor() as con:
            check = formats.validate(con, path, formats.DATASET)
        referenced = load.is_referenced(settings, path, formats.DATASET, check)
        space.check(settings, path, formats.DATASET, copied=not referenced, name=name,
                    source_check=check)
    except InsufficientStorageError as exc:
        return ScanEntry(label, name, "no_space", exc.detail)
    except IngestError as exc:
        return ScanEntry(label, name, "rejected", exc.detail)

    checked = check.dataset
    job = store.submit(
        table_name=name,
        staged=StagedFile(path=path, original_name=checked.label,
                          size_bytes=int(checked.total_bytes)),
        mode=MODE_CREATE_NEW,
        display_name=path.name,
        # The folder belongs to whoever (or whatever: hf-sync) put it there; it is read in place.
        delete_source=False,
        kind=check.schema.kind,
        schema=check.schema.label,
        origin=source_state.ORIGIN_DROP_FOLDER,
        source_meta={**checked.job_meta(), "referenced": referenced},
    )
    return ScanEntry(label, name, "submitted",
                     f"Queued as a dataset folder ingest ({checked.describe()}, "
                     f"{checked.total_bytes:,} bytes, {checked.rows:,} rows)."
                     f"{READ_IN_PLACE if referenced else ''}", job_id=job.job_id)
