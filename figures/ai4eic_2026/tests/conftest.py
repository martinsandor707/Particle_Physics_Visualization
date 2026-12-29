"""Make ``ai4eic`` (and through it ``calosrv``) importable when pytest runs from the repository root."""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACKAGE_ROOT = HERE.parent          # figures/ai4eic_2026
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

import ai4eic  # noqa: E402,F401  (puts the repository root on sys.path)

import os  # noqa: E402
import shutil  # noqa: E402

import pytest  # noqa: E402

#: Pairs per species of the shared synthetic aggregates (AI4EIC_TEST_PAIRS overrides).
SYNTH_PAIRS = int(os.environ.get("AI4EIC_TEST_PAIRS", "600"))


@pytest.fixture(scope="session")
def synth_aggregates(tmp_path_factory) -> Path:
    """extract.py's and extract_extra.py's aggregates of synthetic tables for all three species, shared by the figure
    tests, made as on the server: extract.py; extract_extra.py with no F8 event (the face cells and the classical
    angles); the F8 events chosen from those aggregates (``f8_select``); extract_extra.py again for their rows.

    Read-only for the tests: a test that changes files copies them first. The tables are deleted once extracted, so
    only the aggregates (a few MB) stay in the temporary directory.
    """
    import extract
    import extract_extra
    import pyarrow as pa
    import pyarrow.parquet as pq
    import synth
    from ai4eic import aggregates, containment, f8_select, schema

    tables = tmp_path_factory.mktemp("synth_tables_all")
    synth.write_tables(tables, species=schema.SPECIES, n_pairs=SYNTH_PAIRS)
    out = tmp_path_factory.mktemp("synth_aggregates")
    for sp in schema.SPECIES:
        extract.run_species(tables, out, sp, tuple(schema.READOUTS), batch_rows=10**9, limit_pairs=None, threads=2,
                            memory_limit=None, temp_dir=None, verify=False, n_examples=2, seed=42,
                            oracle_block=500, sample_pairs=0)
    events = tmp_path_factory.mktemp("synth_f8_events")
    for sp in schema.SPECIES:
        (events / sp).mkdir()
        pq.write_table(pa.table({"event_number": pa.array([], pa.int32()), "origin": pa.array([], pa.int8()),
                                 "kind": pa.array([], pa.string())}), events / sp / "f8_events.parquet")
    extra = ["--root", str(tables), "--events", str(events), "--out", str(out), "--threads", "2"]
    assert extract_extra.main(extra) == 0
    face = containment.face_for(out)
    for sp in schema.SPECIES:
        s = aggregates.load(out, sp)
        sel = f8_select.select(s, f8_select.contained_slots(s, face))
        f8_select.write_events(events / sp / "f8_events.parquet", s, sel)
        f8_select.write_events(out / sp / "f8_events.parquet", s, sel)
    assert extract_extra.main(extra) == 0
    shutil.rmtree(tables, ignore_errors=True)
    return out


@pytest.fixture(autouse=True)
def _close_figures():
    """The figures a test opened are closed after it: pyplot keeps them, and warns past 20.

    A figure a module-scoped fixture built is set up before this fixture starts, so it stays open for the module's
    other tests. matplotlib is looked up, never imported, so a run without it (the browser test in the repository's
    .venv) works.
    """
    plt = sys.modules.get("matplotlib.pyplot")
    before = set(plt.get_fignums()) if plt is not None else set()
    yield
    plt = sys.modules.get("matplotlib.pyplot")
    if plt is not None:
        for num in set(plt.get_fignums()) - before:
            plt.close(num)
