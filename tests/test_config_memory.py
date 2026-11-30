"""DuckDB's memory, threads and spill cap, resolved from one container size.

The server the 10x data will run on is not chosen yet, so its memory must be
sized by one number: the container's (``CONTAINER_MEMORY_GB``, or the cgroup
limit the process reads). These tests pin the rule that turns that number into
DuckDB's ceiling, the explicit ``DUCKDB_MEMORY_GB`` override kept for existing
deployments, the ``DUCKDB_THREADS`` override, the spill cap that no longer stops
at a fixed 64 GiB, and the settings the later waves of the round read. Nothing
here needs a container: the cgroup reader takes its root paths as parameters
and is pointed at a temporary tree.
"""

from __future__ import annotations

import duckdb
import pytest

from calosrv import config
from calosrv.config import (
    DEFAULT_PREVIEW_CAP_ROWS,
    duckdb_memory_for_container,
    load_settings,
    read_cgroup_memory_limit,
    resolve_memory,
    resolve_threads,
)
from calosrv.db import settings as db_settings

GIB = 1024 ** 3

#: Every variable load_settings reads that these tests vary.
_VARIABLES = ("DUCKDB_MEMORY_GB", "CONTAINER_MEMORY_GB", "DUCKDB_THREADS", "CALOSRV_MAX_TEMP_GB",
              "CALOSRV_PREVIEW_CAP_ROWS", "CALOSRV_SPACE_CHECK_MULTIPLIER")


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A clean environment with a throw-away data directory and no cgroup."""
    for name in _VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CALOSRV_DATA_DIR", str(tmp_path / "data"))
    empty = tmp_path / "no-cgroup"
    empty.mkdir()
    monkeypatch.setattr(config, "CGROUP_ROOT", empty)
    return monkeypatch


def _meminfo(tmp_path, gib: float):
    path = tmp_path / "meminfo"
    path.write_text(f"MemTotal:       {int(gib * 1024 * 1024)} kB\nMemFree:  1000 kB\n")
    return path


def _cgroup_v2(tmp_path, value: str):
    root = tmp_path / "cg2"
    root.mkdir()
    (root / "memory.max").write_text(value + "\n")
    return root


def _cgroup_v1(tmp_path, value: str):
    root = tmp_path / "cg1"
    (root / "memory").mkdir(parents=True)
    (root / "memory" / "memory.limit_in_bytes").write_text(value + "\n")
    return root


# ------------------------------------------------------------- the rule --


@pytest.mark.parametrize("container, duckdb_gb", [(20, 16), (32, 28), (64, 60), (128, 124)])
def test_duckdb_gets_the_container_less_four_gigabytes(container, duckdb_gb):
    assert duckdb_memory_for_container(container) == duckdb_gb
    resolved = resolve_memory(None, str(container), None)
    assert (resolved.memory_gb, resolved.source, resolved.warnings) == (
        duckdb_gb, "CONTAINER_MEMORY_GB", ())
    assert resolved.container_memory_gb == container


def test_a_small_container_keeps_the_two_gigabyte_floor_and_says_so():
    assert duckdb_memory_for_container(5) == 2
    assert duckdb_memory_for_container(7.5) == 3
    resolved = resolve_memory(None, "5", None)
    assert resolved.memory_gb == 2
    assert len(resolved.warnings) == 1 and "4 GB" in resolved.warnings[0]


def test_nothing_set_and_no_container_gives_the_default_sixteen():
    resolved = resolve_memory(None, None, None)
    assert (resolved.memory_gb, resolved.container_memory_gb, resolved.source,
            resolved.warnings) == (16, None, "default", ())


# --------------------------------------------------------- the cgroup --


def test_cgroup_v2_reads_bytes_and_max_means_no_limit(tmp_path):
    meminfo = _meminfo(tmp_path, 64)
    root = _cgroup_v2(tmp_path, str(20 * GIB))
    assert read_cgroup_memory_limit(root, meminfo) == 20 * GIB
    (root / "memory.max").write_text("max\n")
    assert read_cgroup_memory_limit(root, meminfo) is None


def test_cgroup_v1_reads_bytes_and_ignores_its_unlimited_sentinel(tmp_path):
    meminfo = _meminfo(tmp_path, 64)
    root = _cgroup_v1(tmp_path, str(32 * GIB))
    assert read_cgroup_memory_limit(root, meminfo) == 32 * GIB
    limit = root / "memory" / "memory.limit_in_bytes"
    limit.write_text("9223372036854771712\n")
    assert read_cgroup_memory_limit(root, meminfo) is None
    limit.write_text(f"{2 ** 50}\n")
    assert read_cgroup_memory_limit(root, meminfo) is None


@pytest.mark.parametrize("make", [_cgroup_v1, _cgroup_v2])
def test_a_limit_above_the_hosts_memory_constrains_nothing(tmp_path, make):
    root = make(tmp_path, str(48 * GIB))
    assert read_cgroup_memory_limit(root, _meminfo(tmp_path, 32)) is None
    assert read_cgroup_memory_limit(root, _meminfo(tmp_path, 64)) == 48 * GIB


def test_no_cgroup_files_means_no_limit(tmp_path):
    assert read_cgroup_memory_limit(tmp_path / "absent", tmp_path / "absent-meminfo") is None
    assert read_cgroup_memory_limit(tmp_path, _meminfo(tmp_path, 32)) is None


def test_the_cgroup_sizes_duckdb_when_the_variable_is_unset(tmp_path, env):
    env.setattr(config, "CGROUP_ROOT", _cgroup_v2(tmp_path, str(32 * GIB)))
    env.setattr(config, "MEMINFO_PATH", _meminfo(tmp_path, 64))
    settings = load_settings()
    assert (settings.memory_gb, settings.container_memory_gb, settings.memory_source) == (
        28, 32.0, "cgroup")
    assert settings.memory_limit_sql == "28GB"


# ------------------------------------------- the variable and the cgroup --


def test_the_smaller_of_the_variable_and_the_cgroup_wins():
    smaller_variable = resolve_memory(None, "20", 32 * GIB)
    assert (smaller_variable.memory_gb, smaller_variable.source, smaller_variable.warnings) == (
        16, "CONTAINER_MEMORY_GB", ())
    larger_variable = resolve_memory(None, "64", 32 * GIB)
    assert (larger_variable.memory_gb, larger_variable.source) == (28, "cgroup")
    assert larger_variable.container_memory_gb == 32
    assert len(larger_variable.warnings) == 1
    assert "CONTAINER_MEMORY_GB=64" in larger_variable.warnings[0]


# ----------------------------------------------- the explicit override --


def test_an_explicit_ceiling_is_honoured_and_warned_below_three_gigabytes_of_headroom():
    roomy = resolve_memory("16", "20", None)
    assert (roomy.memory_gb, roomy.source, roomy.warnings) == (16, "DUCKDB_MEMORY_GB", ())
    # The shipped laptop profile: 3 GB of headroom, the deployment floor, boots quietly.
    laptop = resolve_memory("4", "7", None)
    assert (laptop.memory_gb, laptop.source, laptop.warnings) == (4, "DUCKDB_MEMORY_GB", ())
    short = resolve_memory("5", "7", None)
    assert short.memory_gb == 5
    assert len(short.warnings) == 1 and "less than 3 GB" in short.warnings[0]
    tight = resolve_memory("19", "20", None)
    assert tight.memory_gb == 19 and len(tight.warnings) == 1


@pytest.mark.parametrize("explicit", ["20", "40"])
def test_an_explicit_ceiling_is_lowered_only_when_it_reaches_the_container(explicit):
    resolved = resolve_memory(explicit, "20", None)
    assert (resolved.memory_gb, resolved.source) == (16, "DUCKDB_MEMORY_GB")
    assert len(resolved.warnings) == 1 and "OOM" in resolved.warnings[0]


def test_an_explicit_ceiling_without_a_container_size_is_taken_as_given():
    resolved = resolve_memory("100", None, None)
    assert (resolved.memory_gb, resolved.container_memory_gb, resolved.source,
            resolved.warnings) == (100, None, "DUCKDB_MEMORY_GB", ())


def test_the_explicit_ceiling_is_clamped_against_the_cgroup_too(tmp_path, env):
    env.setattr(config, "CGROUP_ROOT", _cgroup_v1(tmp_path, str(8 * GIB)))
    env.setattr(config, "MEMINFO_PATH", _meminfo(tmp_path, 32))
    env.setenv("DUCKDB_MEMORY_GB", "16")
    settings = load_settings()
    assert (settings.memory_gb, settings.memory_source) == (4, "DUCKDB_MEMORY_GB")
    assert any("OOM" in message for message in settings.config_warnings)


def test_empty_strings_are_unset(env):
    """Compose passes `${DUCKDB_MEMORY_GB:-}`: an empty value used to fall back silently to 16."""
    for name in _VARIABLES:
        env.setenv(name, "")
    settings = load_settings()
    assert (settings.memory_gb, settings.memory_source, settings.container_memory_gb) == (
        16, "default", None)
    assert settings.threads_source == "derived"
    assert settings.max_temp_gb is None
    assert settings.preview_cap_rows == DEFAULT_PREVIEW_CAP_ROWS
    assert settings.space_check_multiplier == 1.0
    assert settings.config_warnings == ()
    env.setenv("CONTAINER_MEMORY_GB", "32")
    assert load_settings().memory_gb == 28, "an empty DUCKDB_MEMORY_GB leaves the container rule"


def test_the_test_suites_explicit_two_gigabytes_keeps_working(env):
    env.setenv("DUCKDB_MEMORY_GB", "2")
    settings = load_settings()
    assert (settings.memory_gb, settings.memory_source, settings.config_warnings) == (
        2, "DUCKDB_MEMORY_GB", ())


# ----------------------------------------------------------- threads --


def test_duckdb_threads_overrides_the_derived_count(env):
    env.setenv("DUCKDB_MEMORY_GB", "16")
    derived = load_settings()
    assert derived.threads_source == "derived"
    assert derived.threads == resolve_threads(16, derived.cpu_cores)
    env.setenv("DUCKDB_THREADS", "1")
    pinned = load_settings()
    assert (pinned.threads, pinned.threads_source, pinned.config_warnings) == (
        1, "DUCKDB_THREADS", ())


@pytest.mark.parametrize("raw", ["0", "-2", "eight", "100000"])
def test_an_invalid_thread_count_falls_back_with_a_warning(env, raw):
    env.setenv("DUCKDB_MEMORY_GB", "16")
    env.setenv("DUCKDB_THREADS", raw)
    settings = load_settings()
    assert settings.threads_source == "derived"
    assert settings.threads == resolve_threads(16, settings.cpu_cores)
    assert len(settings.config_warnings) == 1 and "DUCKDB_THREADS" in settings.config_warnings[0]
    if raw == "-2":
        assert "'−2'" in settings.config_warnings[0], "a negative number is set with U+2212"


# ---------------------------------------------------------- the spill --


def test_the_spill_cap_is_half_the_free_space_with_no_ceiling(env):
    settings = load_settings()
    assert db_settings.temp_cap_bytes(settings, free=10 * GIB) == 5 * GIB
    assert db_settings.temp_cap_bytes(settings, free=2000 * GIB) == 1000 * GIB, \
        "no 64 GiB ceiling: a 10x ingest spills about 92-123 GB"
    assert db_settings.temp_cap_bytes(settings, free=GIB) == GIB, "never below 1 GiB"
    assert db_settings.temp_cap_bytes(settings, free=0) == GIB
    assert not hasattr(db_settings, "MAX_TEMP_DIRECTORY_BYTES")


def test_calosrv_max_temp_gb_bounds_the_cap(env):
    env.setenv("CALOSRV_MAX_TEMP_GB", "200")
    settings = load_settings()
    assert settings.max_temp_gb == 200.0
    assert db_settings.temp_cap_bytes(settings, free=2000 * GIB) == 200 * 10 ** 9
    assert db_settings.temp_cap_bytes(settings, free=100 * GIB) == 50 * GIB
    env.setenv("CALOSRV_MAX_TEMP_GB", "0.5")
    assert db_settings.temp_cap_bytes(load_settings(), free=2000 * GIB) == 5 * 10 ** 8, \
        "an operator's bound wins over the floor"


def test_the_cap_measures_the_spill_filesystem_and_takes_effect(env):
    settings = load_settings()
    con = duckdb.connect()
    applied = db_settings.apply_temp_cap(con, settings)
    assert applied >= GIB
    assert applied == pytest.approx(db_settings.temp_cap_bytes(settings), rel=0.01)
    reported = con.execute("SELECT current_setting('max_temp_directory_size')").fetchone()[0]
    assert reported and reported != "0 bytes"


# ------------------------------------------- invalid values and the rest --


@pytest.mark.parametrize("name, raw", [
    ("DUCKDB_MEMORY_GB", "16GB"), ("DUCKDB_MEMORY_GB", "0"), ("DUCKDB_MEMORY_GB", "16.5"),
    ("CONTAINER_MEMORY_GB", "20g"), ("CONTAINER_MEMORY_GB", "-4"), ("CONTAINER_MEMORY_GB", "nan"),
    ("CALOSRV_MAX_TEMP_GB", "0"), ("CALOSRV_MAX_TEMP_GB", "lots"),
    ("CALOSRV_PREVIEW_CAP_ROWS", "0"), ("CALOSRV_PREVIEW_CAP_ROWS", "1e7"),
    ("CALOSRV_SPACE_CHECK_MULTIPLIER", "-1"), ("CALOSRV_SPACE_CHECK_MULTIPLIER", "inf"),
])
def test_an_invalid_value_falls_back_with_a_warning(env, name, raw):
    env.setenv(name, raw)
    settings = load_settings()
    assert (settings.memory_gb, settings.memory_source) == (16, "default")
    assert settings.max_temp_gb is None
    assert settings.preview_cap_rows == DEFAULT_PREVIEW_CAP_ROWS
    assert settings.space_check_multiplier == 1.0
    assert len(settings.config_warnings) == 1 and name in settings.config_warnings[0]
    assert "-" not in settings.config_warnings[0], "a negative number in a warning is set with U+2212"


def test_the_new_settings_read_their_values(env):
    env.setenv("CALOSRV_PREVIEW_CAP_ROWS", "2500000")
    env.setenv("CALOSRV_SPACE_CHECK_MULTIPLIER", "0")
    settings = load_settings()
    assert settings.preview_cap_rows == 2_500_000
    assert settings.space_check_multiplier == 0.0, "0 skips the free-space check"


def test_the_new_settings_defaults_and_the_ingest_log_folder(env, tmp_path):
    settings = load_settings()
    assert DEFAULT_PREVIEW_CAP_ROWS == 10_000_000
    assert settings.preview_cap_rows == DEFAULT_PREVIEW_CAP_ROWS
    assert settings.space_check_multiplier == 1.0
    assert settings.max_temp_gb is None
    assert settings.ingest_log_dir == tmp_path / "data" / "ingest-logs"
    assert settings.ingest_log_dir.is_dir(), "created at load, as staging, tmp and archive are"


def test_warnings_are_logged_at_load(env, caplog):
    env.setenv("DUCKDB_THREADS", "many")
    with caplog.at_level("WARNING", logger="calosrv.config"):
        settings = load_settings()
    assert [record.getMessage() for record in caplog.records] == list(settings.config_warnings)


def test_a_container_smaller_than_the_headroom_gives_half_of_itself():
    """Review W5 #9: the 2 GB floor must not reach the container itself."""
    assert duckdb_memory_for_container(3) == 1
    assert duckdb_memory_for_container(1.5) == 1
    assert duckdb_memory_for_container(4) == 2
    assert duckdb_memory_for_container(5) == 2


def test_a_cgroup_file_of_garbage_bytes_is_read_as_no_limit(tmp_path):
    """Review W5 #10: a non-ASCII memory.max does not crash the boot."""
    from calosrv.config import read_cgroup_memory_limit

    (tmp_path / "memory.max").write_bytes(b"\xff\xfe\x00garbage")
    assert read_cgroup_memory_limit(tmp_path) is None
