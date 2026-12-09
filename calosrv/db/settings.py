"""DuckDB session configuration.

Split from ``connection.py`` so the exact ``SET`` statements the server applies -
the part an operator tunes and a reviewer audits - sit in one short file.

Every setting here is GLOBAL in DuckDB: one database instance, one buffer
manager, one set of limits for every cursor. Nothing toggles them per query.
"""

from __future__ import annotations

import logging
import shutil

import duckdb

from ..config import Settings

log = logging.getLogger(__name__)

#: The spill cap's share of the spill filesystem's free space.
TEMP_SHARE_OF_FREE = 0.5

#: The spill cap never falls below this, however full the disk: a smaller cap
#: fails every non-trivial aggregate, where this one fails only a runaway.
MIN_TEMP_DIRECTORY_BYTES = 1024 ** 3


def temp_cap_bytes(settings: Settings, free: int | None = None) -> int:
    """DuckDB's spill cap: half the spill filesystem's free space, at least 1 GiB.

    There is no fixed ceiling any more. A 64 GiB one held at the 1x scale, but
    the 10x storage study extrapolates an ingest's spill to about 92-123 GB, so
    on a large disk a fixed ceiling would fail the ingest it was meant to
    protect. Half the free space still leaves the database and the archive room
    to grow while a runaway query fails with a clear error. An operator who
    wants a hard bound sets ``CALOSRV_MAX_TEMP_GB`` (GB of 10^9 bytes), which
    caps the result, below the 1 GiB floor too, since it is a deliberate choice.

    ``free`` is the free space in bytes; ``None`` measures it at
    ``settings.temp_dir``, and an unreadable filesystem counts as full.
    """
    if free is None:
        try:
            free = shutil.disk_usage(settings.temp_dir).free
        except OSError:
            free = 0
    cap = max(MIN_TEMP_DIRECTORY_BYTES, int(TEMP_SHARE_OF_FREE * free))
    if settings.max_temp_gb is not None:
        cap = min(cap, max(1, int(settings.max_temp_gb * 1e9)))
    return cap


def apply_temp_cap(con: duckdb.DuckDBPyConnection, settings: Settings) -> int:
    """Set ``max_temp_directory_size`` from the free space now, and return it.

    The free space changes as experiments are ingested and deleted, so a cap
    computed once at boot drifts. The ingest worker calls this at every job
    start; the setting is global, so it governs every cursor from then on.
    """
    cap = temp_cap_bytes(settings)
    con.execute(f"SET max_temp_directory_size = '{cap}B';")
    log.info("DuckDB spill cap: %.1f GB (%s)", cap / 1e9,
             f"CALOSRV_MAX_TEMP_GB={settings.max_temp_gb:g}" if settings.max_temp_gb is not None
             else "half the spill filesystem's free space, at least 1 GiB")
    return cap


def apply_session_settings(con: duckdb.DuckDBPyConnection, settings: Settings) -> None:
    """Apply the server-wide DuckDB configuration and log what took effect.

    ``memory_limit`` bounds the buffer manager only; query results converted
    to NumPy, the Python heap and the bundle caches sit outside it, which is
    why the container keeps about 4 GB of headroom above DuckDB's ceiling
    (``config.resolve_memory``).
    """
    con.execute(f"SET memory_limit = '{settings.memory_gb}GB';")
    con.execute(f"SET threads = {settings.threads};")

    # Spill to the mounted data volume, never to a tmpfs: the storage guard
    # has already refused a RAM-backed temp_dir by the time this runs. The cap
    # is half the spill filesystem's free space (at least 1 GiB, at most
    # CALOSRV_MAX_TEMP_GB), so a runaway query fails with a clear error instead
    # of filling the disk; see temp_cap_bytes.
    con.execute(f"SET temp_directory = '{settings.temp_dir.as_posix()}';")
    apply_temp_cap(con, settings)

    # With this off, a scan may return its rows in any order. Some queries did
    # depend on that order - E2's bootstrap resampled rows fetched in scan
    # order - but every query whose result depends on order now sorts or
    # hashes its own input, so turning it off costs no determinism. Preserving
    # it forces batch-ordered inserts that buffer far more per thread, which a
    # multi-gigabyte CSV-to-Parquet load cannot afford, and turning it off lets
    # the Parquet writer honour its per-row-group size.
    con.execute("SET preserve_insertion_order = false;")

    # Return freed memory to the operating system in the background, so the
    # process RSS falls after an ingest instead of sitting at its peak.
    con.execute("SET allocator_background_threads = true;")

    # A progress bar writes control characters to stdout. Harmless in a REPL,
    # corrupting in a container log.
    con.execute("SET enable_progress_bar = false;")

    # Checkpoint *less* eagerly than the 16 MiB default. Bulk inserts write row
    # groups straight to the database file, so the write-ahead log stays small
    # during an ingest anyway, and a lower threshold would only interrupt it
    # with mid-load checkpoints.
    con.execute("SET checkpoint_threshold = '1GB';")

    effective = dict(
        con.execute(
            "SELECT name, value FROM duckdb_settings() WHERE name IN ("
            "'memory_limit', 'threads', 'temp_directory', 'max_temp_directory_size', "
            "'preserve_insertion_order', 'allocator_background_threads')"
        ).fetchall()
    )
    log.info(
        "DuckDB session configured: memory_limit=%s threads=%s temp_directory=%s "
        "max_temp_directory_size=%s preserve_insertion_order=%s "
        "allocator_background_threads=%s",
        effective.get("memory_limit"), effective.get("threads"),
        effective.get("temp_directory"), effective.get("max_temp_directory_size"),
        effective.get("preserve_insertion_order"),
        effective.get("allocator_background_threads"),
    )
