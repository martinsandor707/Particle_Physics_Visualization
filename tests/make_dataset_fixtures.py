"""Build the dataset-folder fixtures with the real packer, ``tools/pack_hits.py`` v1.3.

    uv run --no-project --with duckdb==1.5.5 --with pyarrow==23.0.1 --with numpy==2.4.6 \\
        python tests/make_dataset_fixtures.py

The packer needs pyarrow, which the project's environment does not carry, hence ``uv run``.
The 1000-row demonstration file (two events) is written out as the 99-column CSV the packer
reads, then packed twice:

* ``tests/fixtures/dataset_v2_dummy/``: the default layout, ``hits_all_models`` v2, 69 columns;
* ``tests/fixtures/dataset_v1_dummy/``: ``--all-columns``, v1, 99 columns.

One departure from a production run, and the manifest records it (``row_group_rows``): row
groups of 128 rows instead of 1,048,576. The packer closes a part only at a bucket boundary
after the part has grown past ``--shard-gb``, and a part grows only by whole row groups, so at
the full size two events would always share one part. With one bucket per event and 128-row
groups each event becomes its own part, and every part holds several row groups: real
two-part datasets, written by the packer's own code with its own encodings and checks.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import duckdb

REPO = Path(__file__).resolve().parent.parent
SEED = REPO / "hits_all_models_dummy.parquet"
PACKER = REPO / "tools" / "pack_hits.py"
SCRATCH = REPO / "data" / "dev" / "scratch_10x" / "fixtures"
FIXTURES = REPO / "tests" / "fixtures"
ROW_GROUP_ROWS = 128

#: (fixture folder, extra packer arguments)
FOLDERS = (
    ("dataset_v2_dummy", []),
    ("dataset_v1_dummy", ["--all-columns"]),
)


def _packer():
    spec = importlib.util.spec_from_file_location("pack_hits", PACKER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def main() -> int:
    ph = _packer()
    ph.ROW_GROUP_ROWS = ROW_GROUP_ROWS
    shutil.rmtree(SCRATCH, ignore_errors=True)
    SCRATCH.mkdir(parents=True)
    csv = SCRATCH / "hits_all_models_dummy.csv"
    con = duckdb.connect()
    columns = ", ".join(_quote(c) for c in ph.INPUT)
    con.execute(f"COPY (SELECT {columns} FROM read_parquet('{SEED}')) TO '{csv}' (HEADER, DELIMITER ',')")
    con.close()

    for dataset, extra in FOLDERS:
        out = SCRATCH / "packed"
        argv = ["pack_hits.py", "convert", "--input", str(csv), "--out", str(out), "--dataset", dataset,
                "--work", str(SCRATCH / "work"), "--memory-gb", "2", "--threads", "2",
                "--bucket-events", "1", "--shard-gb", "0.000001", *extra]
        sys.argv = argv
        if ph.main() != 0:
            return 1
        sys.argv = ["pack_hits.py", "verify", str(out / dataset), "--full-order"]
        if ph.main() != 0:
            return 1
        target = FIXTURES / dataset
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(out / dataset, target)
        print(f"wrote {target.relative_to(REPO)}: {sorted(p.name for p in target.iterdir())}")
    shutil.rmtree(SCRATCH, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
