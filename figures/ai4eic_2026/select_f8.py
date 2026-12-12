# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pyarrow", "duckdb>=1.1"]
# ///
"""Choose F8's showers and pairs from extract.py's aggregates, for extract_extra.py to extract. Runs anywhere.

    uv run figures/ai4eic_2026/select_f8.py --agg aggregates/ --out f8_events/ \
        [--species proton pion electron] [--f8-bin 40]

Writes ``--out/<species>/f8_events.parquet`` (event_number; origin 0 = A, 1 = B or −1 = both showers; kind
``single`` or ``pair``) and ``--out/selection_info.json``. The rules are ``ai4eic/f8_select.py``'s, fixed before any
map is seen. Then:

- the folder goes to the data server as extract_extra.py's ``--events``;
- each species' ``f8_events.parquet`` comes back into ``aggregates/<species>/``, beside extract_extra.py's output.
  plot.py chooses the showers again from the aggregates and refuses to draw F8 if its choice differs from the file.

``--f8-bin`` must be the one plot.py is given.

Exit code 0 when every species was written; 1 when a species has nothing to choose from.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ai4eic import aggregates, containment, f8_select, schema  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--agg", type=Path, required=True, help="extract.py's output folder")
    ap.add_argument("--out", type=Path, required=True, help="where <species>/f8_events.parquet are written")
    ap.add_argument("--species", nargs="+", default=list(schema.SPECIES), choices=schema.SPECIES)
    ap.add_argument("--f8-bin", type=float, default=f8_select.DEFAULT_BIN_GEV,
                    help="the 10-GeV/c momentum bin holding this momentum (GeV/c); plot.py's --f8-bin")
    a = ap.parse_args(argv)
    lo = f8_select.bin_low(a.f8_bin)
    try:
        face = containment.face_for(a.agg)
    except FileNotFoundError as exc:
        print(f"no face to judge containment by: {exc}", file=sys.stderr)
        return 1
    # The face decides containment, so plot.py can only choose these events again on the same face: recorded here.
    info = {"face": {"cells": face.n_cells, "filled_pixels": face.filled, "source": face.source,
                     "cover_sha256": hashlib.sha256(face.cover.tobytes()).hexdigest()}, "species": {}}
    status = 0
    for name in a.species:
        sp = aggregates.load(a.agg, name)
        try:
            sel = f8_select.select(sp, f8_select.contained_slots(sp, face), p_lo=lo)
        except ValueError as exc:
            print(f"{name}: {exc}", file=sys.stderr)
            status = 1
            continue
        (a.out / name).mkdir(parents=True, exist_ok=True)
        f8_select.write_events(a.out / name / "f8_events.parquet", sp, sel)
        info["species"][name] = {"p_lo_gev": lo, **sel.info}
        print(f"{name}: {sel.singles.size} single showers, {sel.pairs.size} pairs, θ window "
              f"{sel.theta_c_deg:g} ± {f8_select.THETA_HALF_WIDTH_DEG:g}°")
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "selection_info.json").write_text(json.dumps(info, indent=1, default=str))
    return status


if __name__ == "__main__":
    sys.exit(main())
