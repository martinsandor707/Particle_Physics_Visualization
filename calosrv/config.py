"""Runtime configuration, resolved once from the process environment.

Every tunable the deployment can change lives here, so the set of environment
variables the container honours is auditable in one file.
"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from .text import typographic

log = logging.getLogger(__name__)

#: DuckDB's memory ceiling when nothing says otherwise: no ``DUCKDB_MEMORY_GB``,
#: no ``CONTAINER_MEMORY_GB`` and no container limit the process can read.
#:
#: ``memory_limit`` covers DuckDB's buffer manager only - not the Python heap,
#: NumPy conversion of results (about 3.5x the final array size) or the bundle
#: caches - so the container is given about 4 GB on top of this (compose's
#: default container is 20 GiB, which :func:`duckdb_memory_for_container`
#: turns into this same 16). The 99-column raw data lives in the Parquet
#: archive, not in the database, so the buffer pool holds only the hot tables.
DEFAULT_MEMORY_GB = 16

#: What the container keeps outside DuckDB's buffer manager: the Python heap,
#: NumPy conversions of query results and the bundle caches. In the 10x
#: storage study's 5x ingest, peak RSS ran 1.4-1.7 GB above a 6 GB
#: ``memory_limit`` (7.4-7.7 GB), so 4 GB leaves room for the caches on top.
CONTAINER_HEADROOM_GB = 4

#: An explicit ``DUCKDB_MEMORY_GB`` is warned about only below this headroom:
#: the floor the deployment tests hold every shipped profile to. The laptop
#: profile keeps 4 GB of DuckDB in a 7 GiB container on purpose, measured to
#: ingest the production file there, and must boot without a warning.
OVERRIDE_HEADROOM_WARN_GB = 3

#: The smallest memory ceiling derived from a container size: 2 GB is what the
#: test suite runs every booted server at, so nothing below it is exercised.
MIN_DERIVED_MEMORY_GB = 2

#: Where a container's memory limit is read from: cgroup v2's unified tree,
#: or cgroup v1's memory controller beneath it.
CGROUP_ROOT = Path("/sys/fs/cgroup")
MEMINFO_PATH = Path("/proc/meminfo")

#: cgroup v1 writes "no limit" as a huge page-aligned number
#: (9223372036854771712 on x86-64) rather than a word; anything at or above
#: a petabyte is read as that sentinel.
CGROUP_UNLIMITED_BYTES = 2 ** 50

#: The drag preview's fixed-size sample: at most this many hits, whatever the
#: experiment's size (``CALOSRV_PREVIEW_CAP_ROWS``). A 10% sample of a
#: 240 M-hit file is 24 M rows per drag, which no longer answers inside the
#: debounce; below 100 M hits the cap is above 10% and changes nothing.
DEFAULT_PREVIEW_CAP_ROWS = 10_000_000

#: Above this ceiling the host is assumed to be a shared production box where
#: leaving half the cores for other tenants matters more than query latency.
LARGE_MEMORY_GB = 64

#: Hard cap on DuckDB worker threads. Beyond ~32 the hash-aggregate in
#: ``query/projections.py`` is bound by memory bandwidth, not by cores.
MAX_THREADS = 32

#: The environment layer of the admin panel's defaults (``calosrv/admin``), one
#: variable per field. It sits beneath what the panel saves and above the
#: built-in view: a deployment can ship its team's defaults here, and the panel
#: can still override them at runtime. Values are validated by the admin store,
#: which ignores an invalid one with a warning rather than refusing to boot.
DEFAULT_ENV_VARS: tuple[tuple[str, str], ...] = (
    ("default_dataset", "CALOSRV_DEFAULT_DATASET"),
    ("default_coord_system", "CALOSRV_DEFAULT_COORD_SYSTEM"),
    ("default_model", "CALOSRV_DEFAULT_MODEL"),
    ("default_channel", "CALOSRV_DEFAULT_CHANNEL"),
    ("default_display_mode", "CALOSRV_DEFAULT_DISPLAY_MODE"),
    ("default_rho_norm", "CALOSRV_DEFAULT_RHO_NORM"),
)


def _raw_env(name: str) -> str | None:
    """A variable's stripped value, or ``None`` when it is unset or empty.

    Compose passes ``DUCKDB_MEMORY_GB=${DUCKDB_MEMORY_GB:-}``, so an operator
    who sets nothing hands the process an *empty* variable. That must mean
    "not set", exactly as an absent one does, never "invalid".
    """
    raw = os.getenv(name)
    if raw is None:
        return None
    raw = raw.strip()
    return raw or None


def _warn(warnings: list[str] | None, message: str) -> None:
    if warnings is not None:
        warnings.append(typographic(message))


def _int_env(name: str, default: int, warnings: list[str] | None = None,
             minimum: int | None = None) -> int:
    """Read an integer environment variable, falling back on any bad value.

    The spec calls for an *integer* memory ceiling, so ``'16GB'`` or ``'16.5'``
    are rejected rather than coerced into something surprising. A bad value is
    never fatal: the server boots on the default, and the substitution is added
    to ``warnings`` so that it is logged rather than silent. An empty value is
    the same as an unset one.
    """
    raw = _raw_env(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        _warn(warnings, f"{name}={raw!r} is not an integer; using {default}.")
        return default
    if minimum is not None and value < minimum:
        _warn(warnings, f"{name}={raw!r} is below {minimum}; using {default}.")
        return default
    return value


def _float_env(name: str, default: float | None, warnings: list[str] | None = None,
               minimum: float = 0.0, inclusive: bool = False) -> float | None:
    """Read a finite float above ``minimum`` (or at it, when ``inclusive``).

    Like :func:`_int_env`, a bad value falls back to ``default`` with a warning
    and an empty value is the same as an unset one.
    """
    raw = _raw_env(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        _warn(warnings, f"{name}={raw!r} is not a number; using {_describe(default)}.")
        return default
    if not math.isfinite(value) or value < minimum or (value == minimum and not inclusive):
        bound = f"at least {minimum:g}" if inclusive else f"above {minimum:g}"
        _warn(warnings, f"{name}={raw!r} must be {bound}; using {_describe(default)}.")
        return default
    return value


def _describe(value: float | None) -> str:
    return "no value" if value is None else f"{value:g}"


# ------------------------------------------------- memory, from the container --


def host_memory_bytes(meminfo: Path = MEMINFO_PATH) -> int | None:
    """``MemTotal`` from ``/proc/meminfo``, in bytes; ``None`` when unreadable."""
    try:
        for line in meminfo.read_text(encoding="ascii").splitlines():
            if line.startswith("MemTotal:"):
                parts = line.split()
                return int(parts[1]) * 1024 if len(parts) >= 2 else None
    except (OSError, ValueError):
        return None
    return None


def read_cgroup_memory_limit(cgroup_root: Path = CGROUP_ROOT,
                             meminfo: Path = MEMINFO_PATH) -> int | None:
    """The memory limit of the cgroup this process runs in, in bytes, or ``None``.

    Inside a container the process sees its own cgroup at the root of
    ``/sys/fs/cgroup``: cgroup v2 writes the limit to ``memory.max`` (the word
    ``max`` when there is none), cgroup v1 to ``memory/memory.limit_in_bytes``,
    where "no limit" is a huge number instead. A limit at or above
    :data:`CGROUP_UNLIMITED_BYTES`, or above the host's physical memory, does
    not constrain anything and is read as none, in either version: sizing
    DuckDB from it would hand the buffer manager memory the host does not have.
    Outside a container neither file exists and the answer is ``None``. The
    paths are parameters so the tests can point them at a temporary tree.
    """
    candidates = (cgroup_root / "memory.max", cgroup_root / "memory" / "memory.limit_in_bytes")
    for path in candidates:
        try:
            raw = path.read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):   # unreadable, or not a cgroup file at all
            continue
        if raw == "max":
            return None
        try:
            limit = int(raw)
        except ValueError:
            continue
        if limit <= 0 or limit >= CGROUP_UNLIMITED_BYTES:
            return None
        host = host_memory_bytes(meminfo)
        if host is not None and limit > host:
            return None
        return limit
    return None


def duckdb_memory_for_container(container_gb: float) -> int:
    """DuckDB's ceiling for a container of ``container_gb`` GiB.

    ``max(2, floor(C - 4))``: the container keeps :data:`CONTAINER_HEADROOM_GB`
    for what the buffer manager does not account for. 20 gives today's 16,
    32 gives 28, 64 gives 60 and 128 gives 124. Below 4 GiB the 2 GB floor would
    reach the container itself, an OOM kill rather than a slow query, so such a
    container gives half of itself, at least 1 GB (a warning says it is too small).
    """
    if container_gb < CONTAINER_HEADROOM_GB:
        return max(1, math.floor(container_gb / 2))
    return max(MIN_DERIVED_MEMORY_GB, math.floor(container_gb - CONTAINER_HEADROOM_GB))


@dataclass(frozen=True)
class MemoryResolution:
    """Where DuckDB's memory ceiling came from, and what was said about it."""

    memory_gb: int
    container_memory_gb: float | None
    source: str
    warnings: tuple[str, ...]


def resolve_memory(duckdb_raw: str | None, container_raw: str | None,
                   cgroup_bytes: int | None) -> MemoryResolution:
    """Resolve DuckDB's memory ceiling from the three places it can come from.

    The container's size is the smaller of ``CONTAINER_MEMORY_GB`` and the
    cgroup limit the process can read, because the kernel enforces the cgroup
    whatever the variable claims. ``DUCKDB_MEMORY_GB``, when set, is an explicit
    override and is honoured, with a warning when it leaves the container less
    than :data:`CONTAINER_HEADROOM_GB`; it is lowered only when it reaches the
    container's whole size, which can only end in an OOM kill. Otherwise the
    ceiling follows the container (:func:`duckdb_memory_for_container`), and
    with no container size at all it is :data:`DEFAULT_MEMORY_GB`. An invalid
    value never stops the boot: it is read as unset, with a warning.
    """
    warnings: list[str] = []

    container_var: float | None = None
    if container_raw is not None:
        try:
            container_var = float(container_raw)
        except ValueError:
            container_var = None
        if container_var is None or not math.isfinite(container_var) or container_var <= 0:
            _warn(warnings, f"CONTAINER_MEMORY_GB={container_raw!r} is not a number of GiB "
                            "above 0; it is ignored.")
            container_var = None

    cgroup_gb = cgroup_bytes / 1024 ** 3 if cgroup_bytes is not None else None

    if container_var is not None and cgroup_gb is not None:
        if container_var > cgroup_gb:
            _warn(warnings, f"CONTAINER_MEMORY_GB={container_var:g} is larger than the "
                            f"container's cgroup limit of {cgroup_gb:.2f} GiB; the cgroup "
                            "limit is used.")
            container_gb, container_source = cgroup_gb, "cgroup"
        else:
            container_gb, container_source = container_var, "CONTAINER_MEMORY_GB"
    elif container_var is not None:
        container_gb, container_source = container_var, "CONTAINER_MEMORY_GB"
    elif cgroup_gb is not None:
        container_gb, container_source = cgroup_gb, "cgroup"
    else:
        container_gb, container_source = None, "default"

    explicit: int | None = None
    if duckdb_raw is not None:
        try:
            explicit = int(duckdb_raw)
        except ValueError:
            explicit = None
        if explicit is None or explicit < 1:
            _warn(warnings, f"DUCKDB_MEMORY_GB={duckdb_raw!r} is not an integer of at "
                            "least 1; it is ignored.")
            explicit = None

    if explicit is not None:
        memory_gb, source = explicit, "DUCKDB_MEMORY_GB"
        if container_gb is not None:
            if explicit >= container_gb:
                memory_gb = duckdb_memory_for_container(container_gb)
                _warn(warnings, f"DUCKDB_MEMORY_GB={explicit} is not below the container's "
                                f"{container_gb:g} GiB, which can only end in an OOM kill; "
                                f"lowered to {memory_gb}.")
            elif container_gb - explicit < OVERRIDE_HEADROOM_WARN_GB:
                _warn(warnings, f"DUCKDB_MEMORY_GB={explicit} leaves the {container_gb:g} GiB "
                                f"container less than {OVERRIDE_HEADROOM_WARN_GB} GB for the "
                                "Python heap, NumPy conversions and the bundle caches "
                                f"({CONTAINER_HEADROOM_GB} GB is the recommended headroom).")
    elif container_gb is not None:
        memory_gb, source = duckdb_memory_for_container(container_gb), container_source
        if container_gb - memory_gb < CONTAINER_HEADROOM_GB:
            _warn(warnings, f"A container of {container_gb:g} GiB cannot keep "
                            f"{CONTAINER_HEADROOM_GB} GB beside DuckDB's {memory_gb} GB minimum.")
    else:
        memory_gb, source = DEFAULT_MEMORY_GB, "default"

    return MemoryResolution(memory_gb=memory_gb, container_memory_gb=container_gb,
                            source=source, warnings=tuple(warnings))


def resolve_thread_override(raw: str | None, cpu_cores: int,
                            warnings: list[str] | None = None) -> int | None:
    """``DUCKDB_THREADS`` as an integer from 1 to the core count, or ``None``.

    A value outside that range is not clamped but ignored with a warning, so
    the derived count (:func:`resolve_threads`) applies, as for any other
    invalid value.
    """
    if raw is None:
        return None
    try:
        threads = int(raw)
    except ValueError:
        threads = 0
    if not 1 <= threads <= cpu_cores:
        _warn(warnings, f"DUCKDB_THREADS={raw!r} is not an integer from 1 to {cpu_cores} "
                        "(the host's cores); the derived thread count is used.")
        return None
    return threads


def resolve_threads(memory_gb: int, cpu_cores: int | None = None) -> int:
    """Thread count for DuckDB, protecting host CPU and memory.

    A large memory ceiling implies a big shared production host, so only half
    the cores are claimed. A small ceiling implies a dedicated or development
    box, where all but one core is fair game. Either way the count never exceeds
    the memory ceiling in GB: every thread holds its own CSV buffers, row-group
    write buffers and aggregate partitions, and DuckDB's guidance is at least
    1 GB per thread. 23 threads on 16 GB is what the previous rule allowed.
    """
    cores = cpu_cores if cpu_cores is not None else (os.cpu_count() or 4)
    if memory_gb >= LARGE_MEMORY_GB:
        wanted = cores // 2
    else:
        wanted = cores - 1
    return min(MAX_THREADS, max(2, memory_gb), max(2, wanted))


@dataclass(frozen=True)
class Settings:
    """Immutable view of the environment, built once at import of ``app``."""

    memory_gb: int
    threads: int
    cpu_cores: int
    port: int
    host: str

    db_path: Path
    data_dir: Path
    staging_dir: Path
    temp_dir: Path
    seed_csv: Path | None

    #: Debounce contract advertised to the frontend, in milliseconds.
    debounce_ms: int

    #: Number of native-resolution matrix bundles held in the LRU. Each bundle
    #: is roughly 1.8 MB, so 128 entries cost ~230 MB of resident memory - which
    #: is part of why the container needs headroom above ``memory_gb``.
    cache_entries: int

    #: Bernoulli sampling fraction, as a percentage, for the drag-preview tier.
    sample_percent: float

    #: Reject an upload unless the filesystem has this multiple of the incoming
    #: file size free. Peak usage is staging CSV + hit table + proj table + WAL.
    disk_headroom_factor: float

    #: Uploads at or above this size trigger the frontend's large-file warning.
    large_upload_warn_bytes: int

    #: Directory the server may ingest from directly, by path.
    #:
    #: This is the escape hatch for multi-gigabyte datasets already on the host:
    #: the file is read in place instead of being pushed through HTTP. It is
    #: confined to one configured root, and every requested path is resolved and
    #: checked against it, so the endpoint cannot be used to read arbitrary
    #: files the server process happens to have access to. The container's
    #: default is /app/ingest, the same read-only mount the drop folder scans.
    local_ingest_dir: Path | None

    #: Base URL the ingest CLI uses to reach a running server.
    server_url: str

    cors_origins: tuple[str, ...] = field(default=())

    #: Immutable Parquet archive of every ingested CSV, one directory per
    #: experiment. Readable by other processes while the server holds the
    #: DuckDB lock, which is what lets a notebook work beside the dashboard.
    archive_dir: Path = Path("/app/data/archive")

    #: Free-space multiple required before an ``ingest-local`` of a file already
    #: on the host (no staging copy): the archive, the derived tables and spill.
    local_headroom_factor: float = 1.0

    #: The same for a Parquet source, which arrives already compressed: its
    #: archive comes out near its own size and the database near it again, where
    #: a CSV's are an eighth. Provisional until measured on the production file;
    #: an uploaded Parquet file adds one staged copy on top.
    parquet_headroom_factor: float = 2.5

    #: Test-only escape hatch for the RAM-backed-storage refusal
    #: (``CALOSRV_ALLOW_RAM_STORAGE=1``). Never set by the container.
    allow_ram_storage: bool = False

    #: Where the admin panel saves its defaults. A JSON file on the data volume
    #: rather than a DuckDB table, because an ingest holds DuckDB's write lock
    #: for minutes and a save must not wait behind it.
    config_path: Path = Path("/app/data/config.json")

    #: The ``CALOSRV_DEFAULT_*`` variables that were set, as (field, raw value)
    #: pairs - unvalidated here; see :data:`DEFAULT_ENV_VARS`.
    env_defaults: tuple[tuple[str, str], ...] = ()

    #: The drop folder scanned at every start (``calosrv/ingest/autoingest.py``).
    #: Unset by default, so nothing is ingested unless a deployment asks: compose
    #: points it at the repository's ./ingest, mounted read-only at /app/ingest.
    #: A path that does not exist is kept, so the Admin Settings panel can say so.
    auto_ingest_dir: Path | None = None

    #: A file modified more recently than this many seconds is skipped as still
    #: being written; the next scan picks it up.
    auto_ingest_settle_s: int = 30

    #: Entries in the canonical-frame bundle cache. A canonical bundle spans a
    #: grid of up to 350 x 138 transverse bins across six planes - two to four
    #: megabytes against roughly two for a lab bundle - so it gets a smaller
    #: budget of its own rather than competing with the lab bundles.
    canonical_cache_entries: int = 32

    #: The folder of shipped XGBoost models, scanned for
    #: ``xgboost_<species>/standalone_<task>_s<seed>_model.json``
    #: (``calosrv/modelruns/discovery.py``). See :func:`resolve_model_dir`.
    model_dir: Path = Path("/app/xgboost_models")

    #: Threads the model analysis gives XGBoost: half the cores, so the server
    #: keeps answering while a cross-validation refit runs.
    model_threads: int = 1

    #: The container's memory in GiB, as resolved by :func:`resolve_memory`: the
    #: smaller of ``CONTAINER_MEMORY_GB`` and the cgroup limit, ``None`` when
    #: neither exists (outside a container, with nothing set).
    container_memory_gb: float | None = None

    #: What set ``memory_gb``: ``"DUCKDB_MEMORY_GB"`` (the explicit override),
    #: ``"CONTAINER_MEMORY_GB"``, ``"cgroup"`` or ``"default"``.
    memory_source: str = "default"

    #: What set ``threads``: ``"DUCKDB_THREADS"`` or ``"derived"``.
    threads_source: str = "derived"

    #: Every substitution and doubt the environment produced, already logged
    #: once by :func:`load_settings`; kept so the boot banner can repeat them.
    config_warnings: tuple[str, ...] = ()

    #: Upper bound on DuckDB's spill, in GB of 10^9 bytes
    #: (``CALOSRV_MAX_TEMP_GB``); ``None`` leaves the cap at half the spill
    #: filesystem's free space (``db/settings.py`` ``temp_cap_bytes``).
    max_temp_gb: float | None = None

    #: The drag preview's fixed-size sample, in hits (``CALOSRV_PREVIEW_CAP_ROWS``).
    preview_cap_rows: int = DEFAULT_PREVIEW_CAP_ROWS

    #: Scales the free space required before an ingest
    #: (``CALOSRV_SPACE_CHECK_MULTIPLIER``); 0 skips the check.
    space_check_multiplier: float = 1.0

    #: One log file per ingest job, on the data volume, so a failure hours into
    #: a 10x ingest can be read after the container's log has rotated.
    ingest_log_dir: Path = Path("/app/data/ingest-logs")

    @property
    def memory_limit_sql(self) -> str:
        return f"{self.memory_gb}GB"


def _seed_candidates(data_dir: Path) -> list[Path]:
    """Where to look for the baseline seed file, in priority order.

    ``/app/seed`` is baked into the image by the Dockerfile. The repository-root
    path lets the server run outside a container straight from a checkout.
    ``CALOSRV_SEED_CSV`` keeps its name for existing deployments; it accepts a
    CSV or a Parquet file, as every ingest does.
    """
    override = os.getenv("CALOSRV_SEED_CSV", "").strip()
    if override:
        return [Path(override)]
    repo_root = Path(__file__).resolve().parent.parent
    return [
        Path("/app/seed/hits_all_models_dummy.parquet"),
        data_dir / "hits_all_models_dummy.parquet",
        repo_root / "hits_all_models_dummy.parquet",
    ]


#: The models folder inside the container: compose mounts the repository's
#: ./xgboost_models read-only at /app/xgboost_models, and the image does not
#: copy the models.
CONTAINER_MODEL_DIR = Path("/app/xgboost_models")


def resolve_model_dir(repo_root: Path | None = None) -> Path:
    """The XGBoost models folder: ``CALOSRV_MODEL_DIR``, else the checkout's, else the mount's.

    Outside Docker the server runs from a checkout, whose ``xgboost_models`` sits
    beside ``calosrv``; inside the image ``calosrv`` lives at /app with no models
    beside it, and the models folder is mounted at /app/xgboost_models. A folder
    that does not exist is still returned, so the Admin Settings panel can say so.
    """
    override = os.getenv("CALOSRV_MODEL_DIR", "").strip()
    if override:
        return Path(override)
    root = repo_root if repo_root is not None else Path(__file__).resolve().parent.parent
    checkout = root / "xgboost_models"
    if checkout.is_dir() or not CONTAINER_MODEL_DIR.is_dir():
        return checkout
    return CONTAINER_MODEL_DIR


def model_threads(cpu_cores: int | None = None) -> int:
    """XGBoost threads for the model analysis: ``max(1, cores // 2)``."""
    cores = cpu_cores if cpu_cores is not None else (os.cpu_count() or 2)
    return max(1, cores // 2)


def load_settings() -> Settings:
    """Resolve settings from the environment and create the data directories.

    Nothing here stops the boot: an invalid value falls back to its default,
    and the substitution is logged as a warning and kept in
    ``Settings.config_warnings``.
    """
    warnings: list[str] = []
    cpu_cores = os.cpu_count() or 4

    memory = resolve_memory(_raw_env("DUCKDB_MEMORY_GB"), _raw_env("CONTAINER_MEMORY_GB"),
                            read_cgroup_memory_limit(CGROUP_ROOT, MEMINFO_PATH))
    warnings.extend(memory.warnings)
    thread_override = resolve_thread_override(_raw_env("DUCKDB_THREADS"), cpu_cores, warnings)
    threads = (thread_override if thread_override is not None
               else resolve_threads(memory.memory_gb, cpu_cores))

    data_dir = Path(os.getenv("CALOSRV_DATA_DIR", "/app/data"))
    staging_dir = data_dir / "staging"
    temp_dir = data_dir / "tmp"
    archive_dir = data_dir / "archive"
    ingest_log_dir = data_dir / "ingest-logs"
    for directory in (data_dir, staging_dir, temp_dir, archive_dir, ingest_log_dir):
        directory.mkdir(parents=True, exist_ok=True)

    seed = next((path for path in _seed_candidates(data_dir) if path.is_file()), None)

    raw_origins = os.getenv("CALOSRV_CORS_ORIGINS", "").strip()
    origins = tuple(o.strip() for o in raw_origins.split(",") if o.strip())

    raw_local = os.getenv("CALOSRV_LOCAL_INGEST_DIR", "/app/ingest").strip()
    local_dir = Path(raw_local).resolve() if raw_local else None
    if local_dir is not None and not local_dir.is_dir():
        local_dir = None

    port = _int_env("PORT", 8000, warnings)

    config_path = Path(os.getenv("CALOSRV_CONFIG_PATH", "").strip() or data_dir / "config.json")
    raw_auto = os.getenv("CALOSRV_AUTO_INGEST_DIR", "").strip()
    env_defaults = tuple(
        (field_name, os.environ[variable].strip())
        for field_name, variable in DEFAULT_ENV_VARS
        if os.getenv(variable, "").strip()
    )

    max_temp_gb = _float_env("CALOSRV_MAX_TEMP_GB", None, warnings)
    preview_cap_rows = _int_env("CALOSRV_PREVIEW_CAP_ROWS", DEFAULT_PREVIEW_CAP_ROWS, warnings,
                                minimum=1)
    space_check_multiplier = _float_env("CALOSRV_SPACE_CHECK_MULTIPLIER", 1.0, warnings,
                                        inclusive=True)
    debounce_ms = _int_env("CALOSRV_DEBOUNCE_MS", 150, warnings)
    cache_entries = _int_env("CALOSRV_CACHE_ENTRIES", 128, warnings)
    canonical_cache_entries = max(1, _int_env("CALOSRV_CANONICAL_CACHE_ENTRIES", 32, warnings))
    auto_ingest_settle_s = max(0, _int_env("CALOSRV_AUTO_INGEST_SETTLE_S", 30, warnings))

    for message in warnings:
        log.warning("%s", message)

    return Settings(
        memory_gb=memory.memory_gb,
        threads=threads,
        cpu_cores=cpu_cores,
        port=port,
        host=os.getenv("CALOSRV_HOST", "0.0.0.0"),
        db_path=Path(os.getenv("CALOSRV_DB_PATH", str(data_dir / "calorimeter.duckdb"))),
        data_dir=data_dir,
        staging_dir=staging_dir,
        temp_dir=temp_dir,
        seed_csv=seed,
        debounce_ms=debounce_ms,
        cache_entries=cache_entries,
        sample_percent=10.0,
        disk_headroom_factor=3.0,
        large_upload_warn_bytes=512 * 1024 * 1024,
        local_ingest_dir=local_dir,
        server_url=os.getenv("CALOSRV_SERVER_URL", f"http://127.0.0.1:{port}"),
        cors_origins=origins,
        canonical_cache_entries=canonical_cache_entries,
        archive_dir=archive_dir,
        allow_ram_storage=os.getenv("CALOSRV_ALLOW_RAM_STORAGE", "").strip() == "1",
        config_path=config_path,
        env_defaults=env_defaults,
        auto_ingest_dir=Path(raw_auto) if raw_auto else None,
        auto_ingest_settle_s=auto_ingest_settle_s,
        model_dir=resolve_model_dir(),
        model_threads=model_threads(cpu_cores),
        container_memory_gb=memory.container_memory_gb,
        memory_source=memory.source,
        threads_source="DUCKDB_THREADS" if thread_override is not None else "derived",
        config_warnings=tuple(warnings),
        max_temp_gb=max_temp_gb,
        preview_cap_rows=preview_cap_rows,
        space_check_multiplier=space_check_multiplier,
        ingest_log_dir=ingest_log_dir,
    )
