"""Ingest a file that is already on the server, by path.

Why this exists. DuckDB's lock is held on the *database file*, across
processes - not merely within one. So a second process cannot open the database
while the server has it, and an "offline" CLI run against a live server fails
outright with a lock error. The single-writer constraint is real, and the only
way to honour it is to have the process that already owns the database do the
work.

So a path-based ingest is a request to the server, which runs it on the same
background worker every upload uses. The multi-gigabyte file still never
traverses HTTP; only its path does.

Security. An endpoint that opens an arbitrary server-side path is a file
disclosure primitive if left unconstrained. Every requested path is resolved -
following symlinks and collapsing ``..`` - and then checked to be inside the one
configured root. Nothing outside that directory can be reached, whatever the
caller sends. A dataset folder (``dataset_folder.py``) is accepted by path as
one source; its manifest can name only plain part files inside it.
"""

from __future__ import annotations

import logging
from pathlib import Path

from ..config import Settings
from ..errors import IngestError, NotFoundError, ValidationError
from . import dataset_folder

log = logging.getLogger(__name__)

#: The suffixes listed as candidate datasets. ``.txt`` is still accepted by
#: path, as before, but not offered: a repository is full of text files.
LISTED_SUFFIXES = (".csv", ".parquet")

#: Directories never worth listing as candidate datasets.
_SKIP_DIRECTORIES = frozenset(
    {
        "node_modules", "__pycache__", "site-packages", "dist-info",
        "venv", "env", "build", "dist", "data", "tmp", "staging",
    }
)


def is_inside(root_resolved: Path, resolved: Path) -> bool:
    """Whether ``resolved`` is ``root_resolved`` or lies below it; both already resolved.

    The one containment rule: the local ingest, and the source-file check that
    decides whether a recorded file can be found again, both apply it after
    ``resolve()`` has collapsed ``..`` and followed symlinks.
    """
    return resolved == root_resolved or root_resolved in resolved.parents


def resolve_local_path(settings: Settings, raw: str) -> Path:
    """Resolve ``raw`` inside the allowed ingest directory, or raise."""
    root = settings.local_ingest_dir
    if root is None:
        raise ValidationError(
            "Server-side ingestion by path is not enabled: no local ingest "
            "directory is configured (CALOSRV_LOCAL_INGEST_DIR).",
            field="path",
        )

    candidate = Path(raw.strip())
    if not candidate.is_absolute():
        candidate = root / candidate

    # resolve() collapses '..' and follows symlinks, so the containment check
    # below cannot be defeated by either.
    resolved = candidate.resolve()
    root_resolved = root.resolve()

    if not is_inside(root_resolved, resolved):
        raise ValidationError(
            f"Path must be inside {root_resolved}; {resolved} is not.",
            field="path",
            allowed_root=str(root_resolved),
        )

    if not resolved.exists():
        raise NotFoundError(f"No such file on the server: {resolved}")
    if resolved.is_dir():
        if dataset_folder.is_dataset_folder(resolved):
            return resolved
        raise ValidationError(
            f"{resolved} is a folder without {dataset_folder.MANIFEST_NAME}: only a dataset "
            "folder written by tools/pack_hits.py is ingested as a folder.", field="path")
    if not resolved.is_file():
        raise ValidationError(f"{resolved} is not a regular file.", field="path")
    if resolved.suffix.lower() not in LISTED_SUFFIXES + (".txt",):
        raise IngestError(
            f"Unsupported file type {resolved.suffix or '(none)'!r}; "
            "expected a .csv or .parquet file."
        )
    return resolved


def _hidden(parts: tuple[str, ...]) -> bool:
    """Whether a path below the root runs through a directory never worth listing."""
    return any(part.startswith(".") or part in _SKIP_DIRECTORIES for part in parts)


def _dataset_entry(root: Path, folder: Path) -> dict:
    """One listing entry for a whole dataset folder: its listed parts, never its files."""
    entry = {"path": str(folder), "relative": f"{folder.relative_to(root).as_posix()}/",
             "format": dataset_folder.FORMAT}
    try:
        dataset = dataset_folder.read(folder)
    except IngestError as exc:
        modified = (folder / dataset_folder.MANIFEST_NAME).stat().st_mtime
        return {**entry, "size_bytes": 0, "modified": modified, "parts": None,
                "problem": exc.detail}
    present, total, _problems = dataset_folder.presence(dataset)
    entry.update(size_bytes=int(dataset.total_bytes),
                 modified=dataset_folder.newest_mtime_ns(dataset) / 1e9, parts=total)
    if present < total:
        entry["problem"] = (f"The dataset folder is "
                            f"{dataset_folder.incomplete_text(present, total)}.")
    return entry


def list_local_files(settings: Settings, limit: int = 200) -> list[dict]:
    """CSV and Parquet files, and dataset folders, available for server-side ingestion, newest first.

    A dataset folder is one entry (``format`` ``dataset``, ``relative`` ending in
    ``/``, the listed parts' total size and count); the files inside it are not
    listed on their own.
    """
    root = settings.local_ingest_dir
    if root is None:
        return []

    entries = []
    try:
        # One walk of the tree, which may be a whole repository checkout: the
        # manifests that make their folders datasets, and the candidate files.
        walked = [p for p in root.rglob("*")
                  if p.name == dataset_folder.MANIFEST_NAME or p.suffix.lower() in LISTED_SUFFIXES]
        folders = sorted(
            p.parent for p in walked
            if p.name == dataset_folder.MANIFEST_NAME and p.is_file()
            and not _hidden(p.parent.relative_to(root).parts))
        for folder in folders:
            try:
                entries.append(_dataset_entry(root, folder))
            except OSError:
                continue
        inside = set(folders)
        candidates = (p for p in walked if p.suffix.lower() in LISTED_SUFFIXES)
        for path in sorted(candidates):
            relative = path.relative_to(root)
            # The ingest root is often a whole repository checkout, which
            # contains thousands of irrelevant CSVs inside virtual environments
            # and test fixtures. Listing those buries the datasets a physicist
            # is actually looking for.
            if _hidden(relative.parts[:-1]):
                continue
            # A dataset folder's parts are its entry, not entries of their own.
            if any(parent in inside for parent in path.parents):
                continue
            if path.is_dir():
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append(
                {
                    "path": str(path),
                    "relative": str(path.relative_to(root)),
                    "size_bytes": stat.st_size,
                    "modified": stat.st_mtime,
                    # By suffix, for the listing only; the ingest reads the content.
                    "format": "parquet" if path.suffix.lower() == ".parquet" else "csv",
                }
            )
    except OSError as exc:  # pragma: no cover - unreadable mount
        log.warning("Could not list %s: %s", root, exc)

    # Sort before truncating: cutting first kept whichever files the directory
    # walk happened to reach, not the newest ones the docstring promises.
    entries.sort(key=lambda e: e["modified"], reverse=True)
    return entries[:limit]
