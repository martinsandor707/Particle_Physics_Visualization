# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "matplotlib", "duckdb>=1.1", "pyarrow"]
# ///
"""Draw the AI4EIC 2026 figures and the slides' headline numbers from extract.py's aggregates. Runs anywhere.

    uv run figures/ai4eic_2026/plot.py --agg aggregates/ --out out/ \
        [--species proton pion electron] [--figures f1 f3 f4 f5 f6 f7 f8] [--f3-metric median_rel] [--f8-bin 40]

Reads ``--agg`` (extract.py's output: ``<species>/{showers,pairs,oracle,attention}.npz``, ``meta.json``,
``provenance.json``; and extract_extra.py's: ``<species>/{f8_singles,f8_pairs,f8_events,theta_lw,face_cells}.parquet``)
and writes:

- ``out/<figure>/``: every figure as PDF, SVG and a 300-dpi PNG (F3 as the dashboard's own SVG and a PNG);
- ``out/numbers.json`` and ``out/numbers.md``: every headline number with its definition, N and 95% interval;
- ``out/plot.log``.

Slide 11's D-frame pictures (F2) are drawn by the dashboard itself, from the sample extract.py wrote:
``dashboard_look/render_dframe.py`` (README). F8 draws the hw#1 and ePIC 7 networks' energy-weighted Grad-CAM and
Shap-CAM in the Local frame of the ``--f8-bin`` 10-GeV/c bin (40–50 by default), on the u–w (depth) view with each
readout's own channel boundaries: for single showers (the mean over the bin's selection, and one shower) and for one
A/B pair; the bin must be the one extract_extra.py extracted.

Exit code 0 when every requested figure was drawn, 1 when one failed (the others and the numbers are still
written), 2 when the aggregates cannot be read.
"""

from __future__ import annotations

import argparse
import importlib
import json
import logging
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from ai4eic import aggregates, numbers, schema  # noqa: E402

LOG = logging.getLogger("ai4eic.plot")

#: Figure id -> its module in ai4eic/ (each has make(sp, out_dir, nb); F7 also make_grid(species, out_dir, nb)).
FIGURES = {"f1": "fig_f1", "f3": "fig_f3", "f4": "fig_f4", "f5": "fig_f5", "f6": "fig_f6", "f7": "fig_f7",
           "f8": "fig_f8"}


def _header(agg: Path, species: list[aggregates.Species]) -> str:
    prov = aggregates.provenance(agg)
    lines = [f"From the aggregates in `{agg}`."]
    if prov:
        lines.append(f"extract.py at commit {prov.get('git_commit') or '?'}"
                     f"{' (uncommitted changes)' if prov.get('git_dirty') else ''}, "
                     f"run {prov.get('started') or '?'} to "
                     f"{prov.get('finished') or 'unfinished (the species below completed)'}.")
    for sp in species:
        info = prov.get("species", {}).get(sp.name, {}) if prov else {}
        failed = info.get("checks_failed")
        lines.append(f"- {sp.name}: {sp.n_pairs:,} pairs ({sp.n_slots:,} shower slots), readouts "
                     f"{', '.join(sp.readouts)}" + (f"; checks failed: {', '.join(failed)}" if failed else "") +
                     (f"; limited to {sp.meta.get('limit_pairs'):,} pairs" if sp.meta.get("limited") else ""))
        if sp.n_pairs:
            r = sp.reuse()
            twice = r["pairs_holding_one_shower_twice"]
            jk = ("the oracle's jackknife over groups of pairs and of showers" if "W_touch_groups" in sp.oracle else
                  "the oracle's jackknife over groups of pairs only (these aggregates have no shower groups)")
            lines.append(f"  - showers shared between pairs: {r['showers']:,} distinct showers, "
                         f"{r['mean_pairs_per_shower']:.2f} pairs per shower on average, at most "
                         f"{r['max_pairs_per_shower']:,}; Σk²/Σk = {r['sum_k2_over_sum_k']:.2f} (1 without sharing)"
                         + (f"; {twice:,} pairs hold one shower twice" if twice else "") +
                         f". Pair intervals: the two-way bootstrap over pairs and showers, and {jk} (README).")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--agg", type=Path, default=Path("aggregates"), help="extract.py's output folder")
    ap.add_argument("--out", type=Path, default=Path("out"), help="where the figures and numbers go")
    ap.add_argument("--species", nargs="+", default=None, choices=schema.SPECIES)
    ap.add_argument("--figures", nargs="+", default=list(FIGURES), choices=list(FIGURES))
    ap.add_argument("--f3-metric", default="median_rel", choices=("median_rel", "rmse"),
                    help="slide 12's quantity: the card's Median rel. (default) or RMSE")
    ap.add_argument("--f8-bin", type=float, default=40.0,
                    help="F8's showers come from the 10-GeV/c bin holding this momentum (GeV/c); extract_extra.py must "
                         "have extracted the same bin")
    a = ap.parse_args(argv)

    a.out.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(a.out / "plot.log", mode="w")])
    logging.getLogger("fontTools").setLevel(logging.WARNING)   # the PDF backend's font subsetting, one line per table
    names = a.species or aggregates.available(a.agg)
    if not names:
        LOG.error("no aggregates under %s (run extract.py first)", a.agg)
        return 2
    try:
        species = [aggregates.load(a.agg, n) for n in names]
    except (FileNotFoundError, ValueError) as exc:
        LOG.error("%s", exc)
        return 2

    nb = numbers.Numbers()
    failed: list[str] = []
    written: dict[str, list[str]] = {}
    for fig in a.figures:
        try:
            mod = importlib.import_module(f"ai4eic.{FIGURES[fig]}")
        except ModuleNotFoundError as exc:
            LOG.error("%s: module ai4eic.%s not found (%s)", fig, FIGURES[fig], exc)
            failed.append(fig)
            continue
        out = a.out / fig
        for sp in species:
            t0 = time.monotonic()
            try:
                kw = {"metric": a.f3_metric} if fig == "f3" else {"bin_gev": a.f8_bin} if fig == "f8" else {}
                paths = mod.make(sp, out, nb, **kw)
                written.setdefault(fig, []).extend(str(p) for p in paths)
                LOG.info("%s %s: %d files in %.1f s", fig, sp.name, len(paths), time.monotonic() - t0)
            except Exception:  # noqa: BLE001  (one figure's failure must not stop the others)
                LOG.error("%s %s failed:\n%s", fig, sp.name, traceback.format_exc())
                failed.append(f"{fig}:{sp.name}")
        if fig == "f7" and hasattr(mod, "make_grid") and len(species) > 1:
            try:
                paths = mod.make_grid(species, out, nb)
                written.setdefault(fig, []).extend(str(p) for p in paths)
            except Exception:  # noqa: BLE001
                LOG.error("f7 grid failed:\n%s", traceback.format_exc())
                failed.append("f7:grid")

    nb.write(a.out, header=_header(a.agg, species))
    (a.out / "written.json").write_text(json.dumps({"figures": written, "failed": failed}, indent=1))
    if failed:
        LOG.error("failed: %s", ", ".join(failed))
        return 1
    LOG.info("done: %d files, numbers in %s", sum(len(v) for v in written.values()), a.out / "numbers.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
