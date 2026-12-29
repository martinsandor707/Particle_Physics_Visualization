# AI4EIC 2026 figures from the v3 dashboard tables

These scripts draw the figures and headline numbers that issue EgyipTomi425/particle#6 asks for in the AI4EIC talk
at Duke (16 Dec 2026, draft `CalorimeterAIDukeNovitzky_draft.pdf`). They read the nine v3 dashboard tables, and
they work without the dashboard holding the v3 data.

They live outside `calosrv/`. They import a few pure pieces of it, such as the statistics, the fit solver and the
D-frame sample checks, and never change it.

| Figure | Slide | What | Drawn by |
|---|---|---|---|
| F1 | 6 (left) | σ/E against p for contained and leaking showers: three networks, the energy sum ÷ sampling fraction (the no-ML baseline), the reference curve, ratio panel; Tamás's calibrated sum is in the numbers only | `plot.py`, matplotlib |
| F2 | 11 | the dashboard's D-frame cards, far and close pairs | `dashboard_look/render_dframe.py`, the dashboard itself |
| F3 | 12 | split-deposit error per 5-GeV/c bin, three separation panels | `plot.py`, the dashboard's own card builder (Node) |
| F4 | 13 | the η landscape of all 13-channel partitions, with the named readouts | `plot.py`, matplotlib |
| F5 | new (14) | which layers matter for two nearby showers, per separation class | `plot.py`, matplotlib |
| F6 | 15 | two pions, both contained: ePIC 7 against hw#1 against 60 layers, ratio to the isolated pion | `plot.py`, matplotlib |
| F7 | new | energy (contained showers), position and angle resolution against p, with each no-ML baseline that exists; per species and as a 3 × 3 | `plot.py`, matplotlib |
| F8 | new | where the summed readouts' networks look, in each shower's Local frame: hw#1's and ePIC 7's energy-weighted Grad-CAM and Shap-CAM against each readout's own channel boundaries, on the depth view (u–w), for a single particle and an A/B pair | `plot.py`, matplotlib, from `extract_extra.py`'s hits |

The headline numbers of slides 6, 9, 11, 13, 14 and 15 are written to `numbers.json` and `numbers.md`, each with
its definition, N and 95% interval.

## Running

Two passes run where the data are; everything else runs anywhere.

```
v3 tables (118.7 GB) --extract.py--> aggregates/ (MBs) --plot.py--> out/ (figures + numbers)
                                       |   \--> <species>/dashboard_sample.parquet --render_dframe.py--> f2/
                                       \--select_f8.py--> f8_events/
v3 tables + f8_events/ --extract_extra.py--> <species>/{f8_singles,f8_pairs,theta_lw,face_cells}.parquet,
                                             copied into aggregates/<species>/ with its f8_events.parquet
```

### 1. On the data server: `extract.py`

It needs this repository's `figures/ai4eic_2026/` and `calosrv/` (for the `calosrv` imports) and
[uv](https://docs.astral.sh/uv/). The script declares its own dependencies (numpy, pyarrow, duckdb).

- **Without uv,** a virtual environment serves: `python -m venv <env>`, then
  `<env>/bin/pip install -r figures/ai4eic_2026/requirements-server.txt` (the versions the tests ran with), and
  `<env>/bin/python figures/ai4eic_2026/extract.py …` in place of `uv run …`.
- **Without a checkout,** a `git archive` of a commit holding just those two folders serves (about 2.6 MB). Set
  `AI4EIC_GIT_COMMIT` to that commit when running it, so that `provenance.json` names it; it says where the commit
  came from (`git_commit_from`).
- **Threads.** `--threads` sets Arrow's decoding pool, which the three streams share, and DuckDB's, which runs
  before and after them. Set `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS` and `MKL_NUM_THREADS` to 1 as well, so that
  numpy adds no pool of its own. `import duckdb` opens DuckDB's default connection with one worker per core (223
  idle threads on a 224-core server); nothing queries it, and `--threads` caps it too. The run's own connections
  take the cap when they open.
- **Huge pages.** Run with `NUMPY_MADVISE_HUGEPAGE=0`. By default numpy asks the kernel for transparent huge pages
  for every large array, and a kernel whose THP defrag setting is `madvise` then compacts memory synchronously
  whenever no free huge page is at hand. On a shared server whose memory is mostly page cache, that made a run
  spend 87% of its CPU time in the kernel and stream six times slower (2026-12-11). The setting changes how memory
  is mapped, never a result.
  - **It does not reach Arrow's allocator.** pyarrow's memory pool keeps its own 1 GiB arenas, which ask for huge
    pages too. With numpy's switch off, the same run's kernel time fell from 87% to about half of its CPU time,
    and compaction stalls on the server fell from about 190 a second to 0–20.
  - **Memory follows the file.** While it streams one Parquet file, the run's memory grows with the bytes it has
    read: 50 GB at 93% of the proton tables, 66 B per row against the three files' 67.7 B per row on disk (56 GB),
    42 GB of it in Arrow's arenas. A table in one file therefore needs about its size on disk in memory. A dataset
    folder opens each part as a file of its own, which should release it part by part; that is not measured on the
    server.

```bash
# first, a small real sample: check the run time, the alignment and the checks, and look at the figures
NUMPY_MADVISE_HUGEPAGE=0 uv run figures/ai4eic_2026/extract.py --root /path/to/dashboard_v3 --out aggregates_sample/ \
    --limit-pairs 2000

# then the full run
NUMPY_MADVISE_HUGEPAGE=0 uv run figures/ai4eic_2026/extract.py --root /path/to/dashboard_v3 --out aggregates/ \
    [--threads 16] [--memory-limit 32GB] [--temp-dir /scratch/duckdb] [--batch-rows 2000000] [--examples 8]
```

- **Input.** `--root` holds the nine tables of the species proton, pion and electron and the readouts `60`, `hw1`
  and `epic7`, each in one of two forms:
  - a folder `v3_<species>_<readout>/` holding `part-NNNNN.parquet` and `_manifest.json`. The manifest is the only
    list of parts; nothing globs the folder;
  - a single file `v3_<species>_<readout>.parquet`, the parts joined into one (as a byte-for-byte concatenation of
    the parts' row groups writes it). Its manifest is taken from the file's own footer: the rows, the row groups and
    the event range from the `event_number` statistics; the readout's channel widths are the schema's. The file's
    key-value metadata go to `provenance.json`. With `--verify-sha256` its hash is computed and recorded, since
    there is no manifest hash to check it against.
  - Where both forms exist, the folder is read.
  - The tables are only read.
- **How.** Per species, the three readouts are streamed together, row for row, in whole pairs.
  - Before the pass, the three manifests must agree on rows, events and event range, each compared among the
    tables that know it: a single file's events, and its range where its row groups carry no statistics, are known
    only after the stream, which compares every row.
  - Every batch checks that event, origin and cell agree across the readouts, and stops with an error if they do
    not.
  - hw#1 and ePIC 7 supply only their network columns.
- **Output** (`--out`):
  - `<species>/{showers,pairs,oracle,attention}.npz` and `<species>/meta.json`. `attention.npz` holds the per-layer
    shares of the F8 of 2026-12-11, which no figure draws now; its token check (one value per token) still runs;
  - `<species>/dashboard_sample.parquet`, slide 11's sample: up to 2,000 pairs per separation class
    (`--sample-pairs`);
  - `provenance.json`: every manifest, the script's commit and versions, the settings, run times and every
    check's result. It is written after every species, so a run that stops leaves the completed species
    described (`"finished": null`); `--resume` then keeps them and runs the rest, but only for the same commit,
    with a clean tree, and the same settings (root, readouts, `--limit-pairs`, `--sample-pairs`, `--examples`,
    `--seed`, `--oracle-block`). Anything else is refused;
  - `extract.log`.
- **Checks.** Each check is reported in `provenance.json` and the log. A failed check does not stop the run; it
  is named at the end.
  - `energy_absolute_true` = p to 10⁻⁵ GeV, and `angle_absolute_true` = θ to 2 × 10⁻⁶ rad (calosrv's own ingest
    tolerances);
  - the stored centroid against one recomputed from the rows;
  - the deposit the true share t gives each shower, Σ E·t (A) or Σ E·(1 − t) (B) over the pair, against its own
    Σ E, to four float32 steps (4 × 2⁻²⁴) of the pair's deposit.
    - **Why the pair's deposit:** t is the cell's A share stored as float32, so a shower's Σ E·t carries up to one
      float32 step of the pair's deposit. A near-empty shower beside a large partner cannot absorb that.
    - **Measured** on the full v3 tables (2026-12-11): four showers of 0.1–86 keV, beside partners of 2.4 MeV to
      2.1 GeV, were off by 5 × 10⁻⁵ to 1.1 × 10⁻⁴ of their own deposit (0.01–4.5 eV). That is under 0.1 step of
      their pair's, and 0.50 step is the largest over every shower. On the dashboard samples, t is the cell's
      A share E_A / (E_A + E_B) to within half a float32 step on every shared cell, and exactly 1 or 0 elsewhere.
    - That run, made before this change, records the check under its old name, relative to the shower's own
      deposit, as failed;
  - the per-shower network columns constant within each shower;
  - the oracle's direct O60 and O1 against its own sums.
- **Exit code.** 0 when every species was written, 1 when a table cannot be read as the v3 layout describes it.
- **Cost, measured on the laptop** on 3,000 synthetic proton pairs (5.26 M rows): 7.0 s, about 0.75 M rows of the
  60-layer table per second end to end, peak RSS 3.3 GB at 2 M-row batches.
  - Extrapolated to the real tables (1.72 × 10⁹ rows over the three species): about 40 minutes at that rate.
  - **This is an extrapolation.** Real pairs hold more rows and more shared towers than the synthetic ones; the
    `--limit-pairs 2000` run measures it.
  - **Measured on the server** (2026-12-11, the nine v3 tables as single files, `--threads 14`,
    `NUMPY_MADVISE_HUGEPAGE=0`): 1.72 × 10⁹ rows in 2 h 10 min. Proton took 80 min (826 M rows; 2.4 × 10⁵ rows/s
    for the first 450 M, then 0.8–1.9 × 10⁵), pion 42 min (728 M rows) and electron 8.5 min (161 M rows).
  - Memory follows `--batch-rows`, and with a table in one file also the file's size (above): lower `--batch-rows`
    if the server is short of memory.

Copy `aggregates/` back (a few hundred MB at most, most of it the dashboard samples).

### 1b. On the data server, a second pass: `extract_extra.py`

Three things the aggregates do not hold (2026-12-12): F8 needs every hit of the showers it draws, F7's classical
angle needs every shower's hits, and the containment rule needs the face's cells.

1. **Choose F8's events,** anywhere, from the aggregates alone, by the rules of `ai4eic/f8_select.py` (F8, below):

   ```bash
   uv run figures/ai4eic_2026/select_f8.py --agg aggregates/ --out f8_events/ [--f8-bin 40]
   ```

   It writes `f8_events/<species>/f8_events.parquet` (event number; origin A, B or both; single or pair) and
   `selection_info.json`.
2. **Extract,** on the data server:

   ```bash
   uv run figures/ai4eic_2026/extract_extra.py --root /path/to/dashboard_v3 --events f8_events/ --out extra/ \
       [--threads 14] [--memory-limit 64GB] [--temp-dir /scratch/duckdb]
   ```

   DuckDB reads the tables, joining the readouts on (event, origin, cell). Per species it writes:
   - `f8_singles.parquet`: every hit of the chosen single showers, with the energy and angle networks' Grad-CAM
     and Shap-CAM in every readout;
   - `f8_pairs.parquet`: every hit of the chosen pairs, both showers, with the true A share and the segmentation
     network's Grad-CAM, Shap-CAM and A share in every readout;
   - `theta_lw.parquet`: one row per shower of the whole table, the polar angle of its plain energy-weighted
     centroid and of its log-weighted centroid for every (w0, N) of a grid (F7's angle baseline);
   - `face_cells.parquet`: the distinct (x, y) of every hit, the face the containment rule rasterises.

   It also writes `extra_provenance.json` (the events file's SHA-256, the parts read, every output's SHA-256) and
   `extract_extra.log`.
3. **Copy back** each species' four files, and its `f8_events.parquet`, into `aggregates/<species>/`.
   - plot.py chooses F8's events again from the aggregates, and refuses to draw F8 when its choice differs from
     the file's. That happens when `--f8-bin` is not the bin the events were chosen for.

- **Without these files**, plot.py still draws every figure but F8. F7's angle row draws no classical baseline,
  and says so. Containment takes the face from the dashboard samples, which give the same 8,752 cells on the v3
  tables.
- **Measured on the server** (2026-12-12, `--threads 14`): 2 min 38 s for the three species, proton 74 s, pion
  66 s, electron 18 s. The script that ran is the committed `extract_extra.py`, byte for byte (its SHA-256 is in
  `extra_provenance.json`).

### 2. Anywhere: `plot.py`

```bash
uv run figures/ai4eic_2026/plot.py --agg aggregates/ --out out/ \
    [--species proton pion electron] [--figures f1 f3 f4 f5 f6 f7 f8] [--f3-metric median_rel|rmse] [--f8-bin 40]
```

- **Needs:** uv, and for F3 Node (`node` on the path; ECharts is vendored at
  `calosrv/static/js/vendor/echarts.min.js`) and `rsvg-convert`, which turns F3's SVG into its PNG. Without
  either, F3 fails with a message saying so and the other figures are still drawn.
- **Writes:**
  - `out/<figure>/`: each figure as PDF, SVG and a 300-dpi PNG; F3 as the dashboard's own SVG and a PNG;
  - a companion table `<figure>_fit_terms.{svg,png}` wherever a figure carries fits (below);
  - `out/numbers.json` and `out/numbers.md`;
  - `out/plot.log` and `out/written.json` (every file written, every failure).
- **Exit code.** 0 when every figure was drawn, 1 when one failed (the others and the numbers are still written),
  2 when the aggregates cannot be read.
- **The files per figure**, in `out/<figure>/`. A matplotlib stem is written as `.pdf`, `.svg` and a 300-dpi `.png`.

  | Figure | Stems |
  |---|---|
  | F1 | `f1_<species>` (two columns, contained and leaking; ratio to the energy sum ÷ sampling fraction), `f1_<species>_vs_literature` (contained; ratio to the reference curve), `f1_<species>_fit_terms` |
  | F3 | `f3_<species>_d0-20`, `_d100-200`, `_d500-1000`: the dashboard's SVG, its PNG at 3.125× and the card's payload (`.payload.json`) |
  | F4 | `f4_<species>` (the landscape), `f4_<species>_by_d` (η against the separation classes) |
  | F5 | `f5_<species>` (per separation class), `f5_<species>_layouts` (slide 14's layout chart) |
  | F6 | `f6_<species>`, `f6_<species>_fit_terms` |
  | F7 | `f7_<species>`, and `f7_grid` (every species, 3 × 3) when more than one species is drawn |
  | F8 | `f8_<species>_single_<net>_xz` (net: `energy`, `angle`; the mean over the selected showers), `f8_<species>_single_<net>_event_xz` (one shower), `f8_<species>_pair_xz` (one pair) |

### 3. On the laptop: slide 11's D-frame cards (F2)

```bash
.venv/bin/python figures/ai4eic_2026/dashboard_look/render_dframe.py \
    --sample proton=aggregates/proton/dashboard_sample.parquet --out out/f2 \
    [--classes far:900:1100 close:0:80] [--scratch data/dev/scratch_ai4eic] [--keep-scratch]
```

- It runs in the repository's `.venv`, which has calosrv's dependencies and Playwright's Chromium.
- **What it does:**
  - It boots calosrv in a thread on a free port of its own, with a fresh data folder under
    `data/dev/scratch_ai4eic/<species>/` and the sample as its seed.
  - It opens the Physics page in the D-frame for each class, in the light theme, and saves the two cards.
  - It uses no Docker: a running dashboard container, port 8000 and `data/calorimeter.duckdb` are never touched.
- **The experiment** is always named `experiment_baseline`, which the picker shows as "Baseline (demonstration
  dataset)". The saved cards do not show the picker.
- **Two different renderings per card. Never put them side by side on one slide.**
  - `f2_<species>_<class>_xy.png` and `_xz.png` are 3× screenshots of the cards as the dashboard shows them, with
    the title, the "6 layers · 120 mm · ⟨D_entry⟩" line, the controls and the light theme's ramp. These match
    today's slide 11.
  - `f2_<species>_<class>_<panel>_export.svg` and `.png` are the card's own Export ("double column, 175 mm"): the
    print figure, with the standard ramp on white and the plot area only.
- `f2_<species>.json` records the events shown per class, the D range the page read back and the sample's
  SHA-256.

### 4. The deck

```bash
uv run figures/ai4eic_2026/deck/build_deck.py --figures out/ --f2 f2/ --agg aggregates/ \
    --out CalorimeterAIDukeNovitzky_v4.pdf --check \
    [--draft CalorimeterAIDukeNovitzky_draft.pdf] [--pages review/]
```

- **What it does.** It rebuilds the talk from its Keynote export (`--draft`, by default
  `CalorimeterAIDukeNovitzky_draft.pdf` at the repository root, 19 slides) with this package's figures in place
  of the old ones, and adds eleven slides: 30 pages. The draft is read and never written to.
- **Needs:** uv; `rsvg-convert` to place F3's SVG as vectors (without it the builder places F3's PNG and says so).
  `--figures` is `plot.py`'s output folder, `--f2` `render_dframe.py`'s (default `<figures>/f2`) and `--agg`
  `extract.py`'s, read for `provenance.json` only.
- **Exit code.** 0 when the deck was written and, with `--check`, passed; 1 when the check failed (the deck is
  still written, for inspection); 2 when an input is missing or the draft is not the one the plan describes. A
  missing figure is an error that names the file, and nothing is written.
- **The slide plan** is data at the top of `build_deck.py` (`PLAN`), one entry per slide: the marks to remove, the
  marks to move, a label to set anew, and each figure with the box it is fitted into. A figure keeps its aspect
  ratio. Nothing new may lie over text, the logo or another mark the slide keeps, or the build stops and names both.

  | New page | From | What changes |
  |---|---|---|
  | 1–5, 7–9 | draft 1–5, 7–9 | nothing: not one byte of the page |
  | 6 | draft 6 | the left plot and its "Moriczka" mark → `f1/f1_pion.pdf`; the right plot, the table and the caption stay, and a caption line under them says "Above: all showers, contained and leaking" |
  | 10 | new | "Energy, position and angle against particle energy": `f7/f7_grid.pdf` |
  | 11 | new | "Single pion: where the energy network looks": `f8/f8_pion_single_energy_xz.pdf`, with the F8 note |
  | 12 | new | "Single pion: where the angle network looks": `f8/f8_pion_single_angle_xz.pdf`, with the F8 note |
  | 13 | draft 10 | the page number |
  | 14 | draft 11 | the two screenshot stacks → `f2/proton/f2_proton_far_{xy,xz}.png` and `_close_{xy,xz}.png`, the 3× screenshots, never the `_export` files |
  | 15 | draft 12 | the three cascaded screenshots → `f3/f3_proton_d0-20`, `_d100-200`, `_d500-1000`, side by side on one baseline; the D labels and the two messages move with them, the middle label reads "100-200mm" (it read "20-50mm"), the arrows are redrawn |
  | 16 | draft 13 | the η landscape → `f4/f4_pion.pdf` |
  | 17 | draft 14 | the left composite → `f5/f5_pion_layouts.pdf` |
  | 18 | new | "Which layers matter for two nearby showers": `f5/f5_pion.pdf` |
  | 19 | new | "Two pions: where the segmentation network looks": `f8/f8_pion_pair_xz.pdf`, with the F8 note |
  | 20 | draft 15 | the vector figure and its "Moriczka" mark → `f6/f6_pion.pdf`; the caption stays |
  | 21–24 | draft 16–19 | the page number |
  | 25 | new | "Backup: energy resolution, proton and electron": `f1/f1_proton.pdf`, `f1/f1_electron.pdf` |
  | 26 | new | "Backup: layer mixing against separation": `f4/f4_pion_by_d.pdf` |
  | 27 | new | "Backup: results from summing, two protons": `f6/f6_proton.pdf` |
  | 28 | new | "Backup: results from summing, two electrons": `f6/f6_electron.pdf` |
  | 29 | new | "Backup: one pion, energy network": `f8/f8_pion_single_energy_event_xz.pdf`, with the F8 note |
  | 30 | new | "Backup: one pion, angle network": `f8/f8_pion_single_angle_event_xz.pdf`, with the F8 note |

- **Only the pion's F8 is in the deck.** The proton's and the electron's are in `out/f8/`.
- **The F8 note** (Martin, 2026-12-13), two caption lines under every F8 figure: "Note: hw#1 and ePIC 7 are
  separate models from the original network on 60 layers, each trained on its own channels." and "Their attention
  differs from that network's because the aggregated channels moved it." The figure's box ends at y = 890 pt to
  make room (`F8_BOX`, `F8_NOTES`).
- **The transverse slides are gone** (Martin, 2026-12-13): F8 draws no u–v view, and the deck's two transverse
  slides went with it.

- **Page 15 (draft slide 12) is three cards side by side, not the draft's cascade.** The new cards are 1.5 : 1 where the old
  screenshots were 3 : 1, so a cascade would cover a card's high-momentum bars or its axis title. The three
  cards also share one y range, and bars compare across cards only on one baseline.
- **How a draft slide is changed.** The builder edits the page's content stream: it cuts the bytes that draw a
  removed image, path or text, rewrites the coordinates of a moved mark and the string of the page number, and
  leaves every other byte as Keynote wrote it. It uses no redaction, which would take every image and text
  touching a rectangle. Figures in PDF and SVG are placed as vectors; F2's cards are PNG.
- **A label set anew** (a plan entry's `retext`). The draft's D labels are a filled box, a clip a little larger,
  and a text block centred in the box. The builder finds the one block reading the old text, typesets the new text
  in the block's own Graphik-Regular subset and size with the draft's kerning, centres it where the old text was,
  and widens the box and its clip by the width the text gains, keeping their margins. It refuses a block that
  sets more than a font, a matrix and a string, a matrix that is skewed, unevenly scaled or offset, a box not drawn
  left to right, a label not centred in its box, an empty text, and a widened box that would leave the page or, on
  the edited slide, reach over anything the draft did not already draw the label over. Page 15's middle label
  reads "100-200mm" for F3's new class, with the ASCII hyphen of its neighbours "0-20mm" and "500-1000mm".
- **New slides** copy draft page 15: its ground, its logo, its page number's place and its title's size, centre
  and baseline. Page 1 carries a small centred "1" of its own, which is kept.
- **Caption lines** (a plan entry's `notes`). A line is set as the draft sets its captions: its Graphik-Regular
  subset where it holds the glyphs, at 24 pt, in the draft's caption grey `#68706D` (5.1 : 1 on white); the
  subset has few capitals and no u, # or full stop, so slide 6's line and the F8 note are set in the installed
  sans (the build says which). It is held to the same rule as everything new: it may lie over nothing the slide
  keeps. Slide 6's says that the right side, Tamás's figure and table, is over all showers, where F1 splits them;
  the F8 slides carry the F8 note (above).
- **Fonts.**
  - Titles of new slides and every page number are set in the draft's own embedded subsets (Canela-Bold,
    Graphik-Regular), with the pair kerning read from the draft's titles. A subset holds only the glyphs the
    draft used: Canela-Bold has no j, q, 9, J, K, X or Y, and the titles above avoid them.
  - A title with a glyph the subset lacks is set in an installed bold serif instead (Noto Serif Display, then
    C059, else PyMuPDF's built-in Times Bold), and the build says which.
  - A title wider than 1,760 pt is set smaller to fit, as Keynote does, and the build says so (page 10: 81.2 pt
    for 84 pt).
- **The synthetic label.** When `provenance.json` marks any table `"synthetic": true`, every slide that shows one
  of this package's figures carries "Synthetic preview data — not a result": 24 pt, `#B42318` (5.6 : 1 on
  white), under its figure and never over it. With no synthetic table no label is drawn. Without
  `provenance.json` the builder refuses to run: the figures' origin would be unknown. The label is set in Nimbus
  Sans (PyMuPDF's built-in Helvetica), because the draft's Graphik-Regular subset has no S, u or em dash.
- **The check** (`--check`, `fidelity.py`) holds the deck to four things, per page:
  - it prints its own page number, once;
  - it carries the label exactly when the provenance is synthetic and it shows a figure, and the label lies over
    no figure; a removed text ("Moriczka") is gone;
  - **fidelity:** the slide and its draft page are rendered at 100 dpi, the rectangles the build changed are
    masked (each grown by 2 px for antialiasing), and outside them no pixel may differ at all;
  - **no remnant:** inside a rectangle whose old figure was removed, wherever nothing new was placed, the slide
    shows its bare ground. The masks hide this from the comparison above.
- **`--pages`** writes one PNG per page (60 dpi) and `contact_sheet.png`. Read them before a deck goes out: the
  check cannot judge whether a figure is legible.
- **Tests:** `tests/test_deck.py` (add `pymupdf,fonttools` to the `--with` list of the test command below). It is
  skipped where the draft, PyMuPDF or a figure set is absent. By default it builds from the full run's folders
  (`data/dev/scratch_ai4eic/h200/out_full5`, `full2` and `f2_full2`); `AI4EIC_DECK_FIGURES`, `AI4EIC_DECK_AGG`
  and `AI4EIC_DECK_F2` name others.

## Definitions

- **Momentum bins.** 5-GeV/c bins [lo, lo + 5) for lo = 5 … 75, with p = 80 in the top bin; F3 also keeps 0–5.
  - A bin is drawn at E = 1/⟨1/√p⟩², the dashboard's rule, so a bin on a fitted a/√E line sits on it.
  - Markers of different series are dodged by ±0.6 GeV/c, which the figure says. The fits use the exact positions.
  - **The 70–80 GeV/c bins sit at the training-range edge.** They are shaded, labelled "training-range edge (not
    fitted)", and left out of every fit and summary.
- **Resolution.** σ68(p̂/p − 1) with σ68 = (q84 − q16)/2, type-7 quantiles: Tamás's definition, used on slide 6.
  - p̂ is the network's output, or for an energy sum a calibrated estimate from the deposit (below).
  - The median response, median(p̂/p) − 1, is reported beside every σ68 in `numbers.json`. It is a bias σ68 does
    not show; the bounded-range networks pull inward at the edges of their range.
- **Containment** (`ai4eic/containment.py`; 2026-12-12, after Novitzky asked why the energy sum's σ/E rises with
  p). A shower is *contained* when its true axis, the ray from the detector origin along (θ, φ), lies inside the
  active area at every one of the 60 layers; otherwise it *leaks*.
  - **Why.** Every shower points at the detector origin, and the face is a ring. The data cover θ = 3–36°, so a
    shower above about 28° leaves through the outer side before the back face, at every momentum. A hadron that
    leaks loses energy, the sum's low tail grows with p, and its σ68 with it.
  - **The face** is rasterised at 10 mm from the occupied cell centres (`face_cells.parquet`): a pixel is covered
    within 36 mm of a cell centre, half the diagonal of the largest pitch, and a gap inside the ring is filled. The
    axis at layer l is (z_l tan θ cos φ, z_l tan θ sin φ), with z_l the stored layer z.
  - **Where it is used.** F1 draws contained and leaking showers side by side. F6 takes pairs whose two showers are
    both contained, F7's energy row the contained showers, and F8 contained showers and pairs. Slide 6's right
    side, Tamás's figure and table, stays over all showers, and the slide says so.
  - **Measured** (full run, 2026-12-12): 36% of each species' de-duplicated showers leak (proton 35.9%, pion
    35.9%, electron 36.1%), 35.5–36.5% in every 5-GeV/c bin. F6 keeps 126,953 of the proton's 265,090 pairs
    (48%), 135,398 of the pion's 269,508 (50%) and 171,839 of the electron's 303,888 (57%); `f6.<species>.slots`.
- **The energy sum's calibration.** Two calibrations of the visible energy E_vis appear. Both are cross-fitted on
  the de-duplicated test showers: two folds split by a hash of the shower's (p, θ, φ), each shower calibrated by
  the fold it is not in.
  - **The sampling fraction, the no-ML baseline** (`stats.sampling_fraction`, `singles.sf_calibration`). p̂ =
    E_vis/f, with f the median of E_vis/p over the contained showers of the other fold: one number per species and
    fold. It corrects the scale only, so what a shower leaks stays in its error. It is F1's baseline and the
    denominator of F1's ratio panel, every curve of F6 (on the split deposit Ê for the split readouts), and F7's
    energy baseline. Its value per species is in `numbers.md` (`sampling_fraction.<species>`).
  - **Tamás's calibration,** his `evis` rule: the median ln p in quantile bins of ln E_vis, linearly interpolated,
    with min(400, max(20, N/50)) bins. It maps each deposit to the momentum the typical shower of that deposit
    has, so it also absorbs the typical leak. Slide 6's right side and its table use it. No figure draws it since
    Martin's decision of 2026-12-13 (it was F1's grey open circles); its σ68, medians and the gains against it stay
    in `numbers.json`.
    - Beyond the end bins, ln p̂ continues with slope 1, a constant response; Tamás's interpolation clamps there.
      The showers this touches are counted.
    - He calibrated on the training split, which these tables do not hold.
  - F6 uses the same two out-of-fold sampling fractions, assigned by the same key. Its isolated pion is therefore
    exactly F1's contained "energy sum ÷ sampling fraction" curve, restricted to those showers.
- **Single-shower samples (F1, F7's energy and angle).** The energy and angle networks ran on each shower alone,
  so a shower repeated across pairs carries one prediction. These figures use the showers de-duplicated by
  (p, θ, φ). F1 splits them by containment; F7's energy row takes the contained ones, exactly F1's contained
  points.
  - A repeated key must carry the same E_vis, p̂ and θ̂. A key with differing values is a collision: counted,
    and both kept.
- **Split deposit.** Ê_A = Σ E·s over the pair's rows, Ê_B = E_tot − Ê_A, with s the segmentation network's A
  share. It is per readout.
  - **The split error (F3)** is |Ê − E|/E against the shower's true deposit E.
  - **F6's split estimate** is f(Ê). A split deposit Ê ≤ 0 is a shower the split lost entirely: p̂ = 0, which stays
    in σ68 and is counted.
- **Position (F7).** R68 is the 68% containment radius of the transverse distance between the split centroid and
  the true centroid, in mm.
  - **The split centroid** weights the pair's rows by E·s (A) or E·(1 − s) (B). x and y are the tower's; z is
    the readout channel's centre, the mean of its layers' stored z, because a summed readout does not know a
    hit's layer.
  - Where Ê ≤ 0 it is undefined, and it is counted as missing.
  - **The sample.** It is measured on pairs with D < 100 mm, where the split matters. A fixed band keeps the
    separation mix from drifting with p.
  - A slot with no visible deposit has no true centroid. It is left out of every series and counted apart
    (`f7.empty_slots`), never as a lost split.
  - **No baseline.** No split exists without a network, so the position row has no no-ML series, and the panel
    says so.
- **Angle (F7).** σ68(θ̂ − θ) in mrad.
  - **The no-ML baseline** (`ai4eic/classical_theta.py`) is θ of the shower's log-weighted centroid, seen from
    the origin: θ̂ = atan2(√((Σwx)² + (Σwy)²), Σwz), with weights w = max(0, w0 + ln(E_i/E_shower)) over the hits
    less than N layers behind the shower's first populated layer. Every shower points at the origin, so any point
    of its axis has the shower's θ; the log weighting damps the halo.
  - **Cross-fitted.** On each fold, every (w0, N) of the grid (w0 = 3.5 … 6.5, N = 10, 15, 20, 30, 60) is
    bias-corrected (the median residual in eight quantile bins of θ̂) and scored by its σ68; the best one, with its
    correction, estimates the other fold's showers. No shower's estimate was tuned on itself.
  - **No weighted hit.** Where none of a shower's first N layers carries a weight (a hadron that starts late
    leaves only MIP hits there), the shower takes its plain centroid's θ, and such showers are counted.
- **Separation D** is `centroid_AB_distance`: the 3-D distance between the two showers' absolute-frame centroids.
- **The overlap oracle (F4, F5).** It works on truth only, over the towers where both showers deposit.
  - **W(i, j)** is the sum over pairs of Σ over shared towers of min(ΣE_A, ΣE_B)/E_tot for layers [i, j).
  - **O(P)** sums W over a partition's 13 intervals; O60 = Σ W(l, l + 1), O1 = W(0, 60).
  - **η** = (O − O60)/(O1 − O60): 0 at 60 layers, 1 for one channel.
  - **The landscape** is an exact histogram of all C(59, 12) = 1,119,487,075,980 thirteen-channel partitions,
    computed by a dynamic program over quantised partial costs (`ai4eic/partitions.py`). Each partition's bin is
    exact to within 0.05 of a bin.
  - **Seam importance** Δη_b = [W(b−1, b+1) − W(b−1, b) − W(b, b+1)]/(O1 − O60) is the η a readout loses by summing
    layers b−1 and b.
- **MAE_w60** is the energy-weighted error of the A share at 60-layer granularity, s against t per hit row. Two
  forms are computed from the per-pair sums:
  - the mean over pairs of ΣE|s − t|/ΣE;
  - the ratio of the sums over all pairs.
  - Both take the two-way bootstrap over pairs and showers ("Pairs share showers", below), from one set of
    resamples: the ratio form is the ratio of each resample's sums.
  - **Which form a slide quotes: the mean over pairs.** It matches Tamás's table to its four printed decimals for
    every species and readout, and per overlap class (full run, 2026-12-11; Validation targets). Both forms are
    reported, and `numbers.md` gives each one's difference from his table.
  - **About the manifest's check.** The packer's `checks.mae_w60_from_rows_max` is not an MAE. It is the largest
    difference between MAE_w60 recomputed from the rows and the packer's final scoring, required ≤ 10⁻⁶. It
    confirms that the scoring used the per-pair mean form.
- **Reference curves.** π± σ/E = 38.9/√E ⊕ 6.0 and e± σ/E = 21.4/√E ⊕ 4.2 (σ/E in %, E in GeV), from Martin's
  figure "σ/E comparison per particle", whose legend prints them as the first seed's fits (S1; totals 9.3% and
  5.8%). Martin, 2026-12-13: they replace the ECCE curves 27.2/√E ⊕ 1.0 and 14.0/√E ⊕ 0.4.
  - **No interval is reported** for either curve, and none is drawn.
  - They are drawn dotted, in ink, labelled with the equation as the source legend prints it (without "S1"): π±
    on the hadron figures, e± on the electron one.
  - The figure gives no proton curve, so the proton figures draw the π± curve labelled "hadron reference: π±
    (no proton curve given)".
  - The source figure's grey "HCal YR requirement" band is not drawn.

### Intervals and gates

Every plotted aggregate carries a 95% interval. Which kind depends on what was resampled:

| Sample | Interval | Used by |
|---|---|---|
| de-duplicated single showers | exact bootstrap of the quantiles, 2,000 replicates, seed 42 | F1, F7 energy and angle |
| anything measured on pairs (split errors, centroids, F6's ratios, slide 11's numbers, MAE_w60) | two-way bootstrap: 1,000 resamples of the pairs and 1,000 of the showers, paired across series and bins | F3, F6, F7 position |
| oracle quantities (η, seam importance, mixing shares) | dyadic-robust jackknife over 32 pair groups and 32 shower groups, Student-t with ν = 31 | F4, F5 |

- **Why pairs are resampled whole.** Ê_A − E_A = −(Ê_B − E_B), so the two showers of a pair are not independent.
  Where pairs are resampled, N_pairs is recorded beside N_showers.
- **Gates.**
  - A value is reported from N = 2.
  - An interval, a drawn mark and a fit need N ≥ 20 per bin, counted in pairs where pairs are resampled. A weaker
    bin is not drawn and is counted.
  - η, the mixing shares and the seam importance rest on the pairs that share a tower, since a pair with none adds
    0 to every W. They are gated on those pairs (`pairs_with_shared_tower`), never on all pairs. A per-pair mean
    (O60 per pair, the energy fraction) is gated on all pairs.
  - An interval is withheld when more than 2.5% of its bootstrap replicates are undefined (a resample that leaves
    a bin empty), and a jackknife gives none when any leave-one-out value is undefined. The defined replicates
    alone would condition the interval, and a dropped group would leave the others' identical values, a zero width.
    `numbers.md` gives the reason beside the value, and a figure that leaves such a point out says so at its
    place.
- **Ranges.** Axis ranges are set by points with N ≥ 20 only; a point beyond is marked at the edge and counted.
  Bars and densities start at zero, and every ratio panel has a y = 1 rule.

#### Pairs share showers

The v3 test pairs are built from a pool of test showers, about two pairs per shower on average and many more for
the showers that make the high-overlap pairs. Two pairs that share a shower are not independent: they share its
deposit, its network outputs and its isolated-shower estimate. A bootstrap that resamples pairs misses that
covariance, and its intervals come out too narrow.

- **Not connected components.** Grouping every pair with every other pair it shares a shower with would merge
  nearly all pairs into one component at this reuse, which leaves nothing to resample.
- **The two-way bootstrap** (`stats.cluster_quantiles` and `cluster_means` with `showers`, `stats.summarise`).
  - Each statistic gets two sets of replicates: B resamples of the pairs, and B pigeonhole resamples of the
    showers, in which every shower is drawn with replacement and every pair is weighted by the product of its two
    showers' draws (Owen 2007).
  - The variance is the dyadic-robust V = max(V_pig − 2·V_pair, V_pair) (Fafchamps & Gubert 2007; Aronow, Samii &
    Assenova 2015). The pigeonhole variance counts each pair's own variance twice more than the pair bootstrap,
    so subtracting 2·V_pair leaves the pairs' variance plus their covariance through shared showers.
  - The interval is the pair bootstrap's percentile interval widened about the value by f = √(V/V_pair), so it
    keeps its shape. The SE is √V. f is recorded with every such number (`dyadic_inflation`).
  - Where the pair replicates are all equal and the shower ones are not, no factor can widen a zero-width
    interval, and none is given; the number says why.
  - A pair holding one shower twice (both slots under one key) depends on that shower alone, so it takes its
    draw once (`stats.pigeonhole_weights`): squared, its weight would average about 2 where every other pair's
    averages about 1. `numbers.md` counts such pairs.
  - Seeds: the pair set takes the call's seed, the shower set that seed with 99 appended.
- **The oracle's jackknife** (F4, F5). `extract.py` keeps W per pair group (a hash of the event number) and per
  shower group (a hash of the shower's (p, θ, φ)): a pair joins the shower groups of both its showers, once when
  both fall in one group. Deleting a shower group removes every pair that touches it. The variance is
  max(V_shower − V_pair, V_pair): deleting a shower group removes each pair's own variance once more than deleting
  a pair group does. Aggregates written before the shower groups existed fall back to the pair groups alone, and
  the legends and `numbers.md` say "pairs only".
- **Calibration.** On simulated pairs y = b_A + b_B + e with unit shower and pair variances, 300 pairs, 400
  simulations, against the exact variance (Σk² + P)/P² of the pair mean (k: the pairs holding each shower). The
  jackknife columns use 32 pair groups and 32 shower groups drawn at random, as the oracle's hashes do:

  | Shower reuse | Σk²/Σk | Pair bootstrap | Two-way bootstrap | Pair-group jackknife | Dyadic jackknife |
  |---|---|---|---|---|---|
  | none (600 showers) | 1.0 | 1.00 | 1.13 | 1.01 | 1.30 |
  | light (300 showers, ~2 pairs each) | 2.95 | 0.43 | 0.95 | 0.43 | 1.04 |
  | heavy (60 showers, ~10 pairs each) | 10.96 | 0.13 | 0.92 | 0.13 | 0.99 |

  Resampling pairs alone would understate the variance 2.3× at v3's level of reuse, and 8× where a few showers
  make many pairs. Both dyadic estimators are within 8% wherever showers are shared. Where nothing is shared they
  are conservative, the jackknife more so (its 32 groups give noisier variances, and the max() keeps the larger):
  its interval is then about 14% wider than it needs to be. `tests/test_stats.py` holds the heavy case of both.
- **How much the real pairs share.** `numbers.md` opens with each species' distinct showers, the mean and largest
  number of pairs per shower and Σk²/Σk. F3's payloads carry the same per separation class (`shower_reuse`).
- **What it does not cover.** Two distinct showers under one (p, θ, φ) key count as one, which can only add
  dependence, never remove it. The de-duplicated single-shower figures (F1, F7's energy and angle) are unaffected:
  each shower appears once there.
- **References.**
  - A. B. Owen, "The pigeonhole bootstrap", *Ann. Appl. Stat.* 1 (2007) 386–411.
  - M. Fafchamps and F. Gubert, "The formation of risk sharing networks", *J. Dev. Econ.* 83 (2007) 326–350.
  - P. M. Aronow, C. Samii and V. A. Assenova, "Cluster-robust variance estimation for dyadic data", *Polit.
    Anal.* 23 (2015) 564–577.

### Fits

σ/E = a/√E ⊕ b, with a², b² ≥ 0. It is fitted in z = (σ/E)² against u = 1/E, as the dashboard's resolution card
fits.

- **The solver.** Weighted non-negative least squares by face enumeration, built from calosrv's own
  `stats/resolution_fit.py` pieces: ν = n − free terms, the PDG scale factor S and the misfit rule are calosrv's.
- **The weights** follow the dashboard's pooled law: se = c·ŷ/√N with c the median √N·SE/value over the fitted
  bins. A bin's own error never weights it.
- **What is reported.** a and b ± SE (scaled by S). A held term is exactly 0 and reads "b = 0 (held)".
- **How a fit is drawn.**
  - Over the bins it was fitted to, from the first one's position to the last one's: never extrapolated.
  - A misfit (S > 5) is drawn faded and said.
  - A fit that did not converge is not drawn, and the figure says so.
  - A curve never sets the range. A fit or reference curve that rises above the top, which the points' whiskers
    set, is cut there and marked with a caret where it meets the edge, and counted with its true peak
    (`clipped_curves.<species>` for F1, `f6.<species>.<class>.clipped_curves` for F6).
- **The terms are never drawn in the plot.** At slide sizes they would cover the curves. They go to `numbers.md`
  and to the companion table image `<figure>_fit_terms.{svg,png}`, which a slide can place beside the plot.

## Style

- **The deck's matplotlib style** (Tamás's `v3_figures.py`): DejaVu Sans; ink `#0b0b0b`, secondary `#52514e`,
  grid `#ecebe6` (y only), face `#fcfcfb`, spines `#c3c2b7`. The legend sits outside at the bottom.
  - Type is set for projection, above his report sizes: ticks 11 pt, labels and legend 12 pt, titles 13 pt.
    A test holds every figure to 11 pt or more.
- **Readouts** keep one identity on every figure:

  | Readout | Colour | Marker |
  |---|---|---|
  | 60 layers | blue `#2a78d6` | circle |
  | hw#1 | orange `#d95f02` | square |
  | ePIC 7 | green `#1b9e77` | diamond |
  | energy sum ÷ sampling fraction | dark grey `#3d3d3d` | filled circle, dashed fit |
  | log-weighted centroid θ | dark grey `#3d3d3d` | triangle |
  | reference curve | ink `#0b0b0b` | dotted, no marker |

  - Each clears 3:1 on white.
  - Every pair is at least 14.8 CIEDE2000 apart under normal vision, deuteranopia and protanopia (measured
    2026-12-13). The closest is the sampling-fraction sum against the reference curves' ink (14.9, normal vision),
    a dashed line with filled circles against a dotted line with none; then hw#1 against ePIC 7 (18.8,
    protanopia). Ink is at least 41.1 from every readout.
  - The closest pairs are also told apart by marker or dash.
  - Tamás's calibrated sum (grey `#666666`, open circles) is drawn on no figure since 2026-12-13.
- **Every series names its method.** A network is "network, 60 layers" (or hw#1, ePIC 7); the baselines are
  "energy sum ÷ sampling fraction (no ML)" and "log-weighted centroid θ (no ML)". F6's are "ePIC 7 layout, network
  split (traditional layout)", "hw#1 layout, network split (data-driven layout)", "60 layers, network split
  (reference)" and "isolated single π: energy sum, no split, no ML".
- **Sizes** suit a 16:9 slide: 12.5 × 4.6 in full width, 6.2 × 4.6 in half width; F6 12.5 × 6.2 in; F7 12.5 × 4.2 in
  per species, and its 3 × 3 version 12.5 × 8 in. PNGs are 300 dpi.
- **Minus signs** are U+2212, and a value that rounds to zero is printed without a sign.
- **A subtitle** (`style.subtitle`) sits under the title in secondary ink, at the legend's size. F6 uses it to say
  what its curves are.
- **The layout check.** Every matplotlib figure is checked as it is saved (`style.save`). After two draws, every
  text, tick label and legend is tested against every other for overlap, and against the canvas for leaving it.
  - **It is run at the resolutions the files are laid out at:** 72 dpi, as matplotlib lays out a PDF or an SVG,
    and 300 dpi for the PNG. Each problem names the resolutions it was found at.
  - A problem is logged as a warning in `plot.log` and kept in `style.LAYOUT_REPORT`.
  - The figure tests hold every figure to none.
- **The ticks are fixed before a figure is saved** (`style.freeze_ticks`). matplotlib chooses how many ticks to
  draw from an axis' length, and constrained layout sets the length from the tick labels. Near a threshold the two
  alternate from one draw to the next.
  - On F1's top panel the ticks went from 2 apart, with the label '12' at the axis end, to 2.5 apart, with the
    wider '10.0'. Each file was laid out for one set of ticks and drawn with the other, so in the PNG a y label ran
    off the canvas.
  - With fixed ticks the layout settles. F6 fixes its ticks before each measurement of its headroom loop, so the
    loop measures the layout its files have.
- **Slides 11 and 12 take the dashboard's own look.**
  - F3 is drawn by the dashboard's per-bin card builder, `calosrv/static/js/panels/perf_bins.js`, under its print
    theme (`dashboard_look/perf_bins.mjs`). Three things differ from the card:
    - the x ticks are every 10 GeV/c, where the card's rule gives 2 GeV over 0–80;
    - the x axis is named "Incident momentum p [GeV/c]", where the card writes GeV;
    - the 60-layer series is recoloured in the SVG, from the dashboard's purple to the deck's blue.
  - F2 is the dashboard itself.

**The plot engine is an exception to the repository's CLAUDE.md.** Its list of approved Python engines (Plotly,
Altair, Bokeh, HTML/JS) does not include matplotlib. Martin allowed matplotlib for these conference figures
(2026-12-10), because the deck's existing figures are matplotlib. The dashboard's own look is reproduced where a
slide shows the dashboard.

## Deviations from the dashboard's rules

These are recorded on purpose:

- **F3 changes the card's intervals and its range.**
  - The card's i.i.d. intervals are replaced by the two-way bootstrap over pairs and showers, since pooling A and
    B puts both showers of a pair in one series and the pairs share showers. A bin with N_pairs < 20 gets no
    interval and is drawn faded, as the card draws any point without one.
  - The three classes share one y range, set by the points with N_pairs ≥ 20 across them. A weaker point beyond it
    is clipped by the card's own caret and counted.
  - The card's MAE and bias are left out of the payload, because their intervals would be the i.i.d. ones.
- **F4 is full width, and its lines are not Okabe–Ito.**
  - It is 12.5 in wide, against Tamás's 7.5 × 3.6 in: the labels of close lines need a lane of their own above the
    histogram.
  - The named partitions' colours are chosen for ≥ 3:1 on the face and on the landscape's fill, and ≥ 12 CIEDE2000
    between every pair under normal vision, deuteranopia and protanopia (`oracle_view.colour_report`). hw#1 keeps
    the deck's readout orange, and the dash pattern is a second cue.
- **F5 clips wide intervals.** A row's range is set by each point's upper 95% end where its interval is well
  measured (half-width at most the value), else by the point alone. A wider interval is clipped at the axis, marked
  and counted, so one ill-measured layer never sets the scale.
- **F6 makes room for its boxes.** Each top panel's "+x% vs single" box sits in its upper right corner. The shared
  top is raised until no marker, whisker or fit sits under any box, so the range is somewhat taller than its points
  need. After 12 raises it gives up: the covered marks are logged, kept in the layout report and counted
  (`f6.<species>.box_overlap`).
- **F6 counts the bins it leaves out.** A bin with values but without 20 pairs and an interval is not drawn; each
  series' such bins, with N, N_pairs and the reason, are in `f6.<species>.<class>.<series>.not_drawn`. The box's
  median excess is taken over the drawn bins only, the same bins as the plot and the fit; a bootstrap replicate in
  which any of them is undefined is undefined, and counts against the 2.5% rule.
- **F7 prints no N per bin** on the plot: there is no room. Each bin's N, and N_pairs for position, is in
  `numbers.json`.
- **F8 may end its depth window before the back face.** A u–w window runs at least from the calorimeter's front
  face to its back face along the axis. Where that would draw panels shorter than 1.1 in at the deck's width (the
  electrons' short, narrow showers), w ends instead where both summed readouts' channels close past the 99th
  percentile of the energy and of every map. The subtitle says so, names the back face's w and gives the energy
  beyond the window; the legend names the back face only where its slanted line still enters the window. On the full
  run only the electrons' u–w views are cut, at w = 460 mm against a back face at w ≈ 1,307 mm, with 0.4–1.0% of
  their energy beyond the window.
- **Fit terms** are in a companion table rather than on the plot (above).

## Open questions for the real data

The synthetic previews cannot settle these. Each is to be read on the real sample.

- **F3's 0–5 GeV/c bin.** On synthetic pairs it sets the shared y range, at about 25% against under 5% elsewhere.
  If it does on real pairs too, the panels could start at 5 GeV/c, as every other figure does.
  - **Read on the full run** (2026-12-11): it does not. Proton D 0–20 mm holds 19–20% at 0–5 GeV/c against 25%
    at 5–10, and the shared top, 40%, is set by D 20–50 mm's 5–10 GeV/c bin (33%, its whisker to 35%). The bin
    stays.
  - **With D 100–200 mm as the middle class** (Martin, 2026-12-13: a separation where the split's error has begun
    to grow but A and B are still separable). Over all momenta the proton's split error is 7.77 / 7.10 / 6.75%
    (ePIC 7 / hw#1 / 60 layers, 54,371 pairs), between D 0–20 mm's 15.7 / 15.1 / 14.9% (1,988 pairs) and
    D 500–1000 mm's 0.83 / 0.82 / 0.79% (35,201 pairs); D 20–50 mm, the class it replaces, measured 14.4 / 13.5 /
    12.9%, close to D 0–20 mm's. Its 0–5 GeV/c bin now sets the shared top: 52.7% (ePIC 7, its whisker to 58.1%),
    45.3% (hw#1) and 42.3% (60 layers), so the top is 60%. From 5 GeV/c the largest upper end is 33.9%
    (D 0–20 mm), which would give 40%. The bin stays; starting the panels at 5 GeV/c is Martin's call.
- **F5's shared row ranges.** One noisy class can squash a row's other classes.
  - **Read on the full run:** none does. The noisiest class, D ≥ 500 mm, stays within the range the others set.
- **F4's label lane.** On synthetic pairs it is nine rows tall.
  - **Read on the full run:** nine rows on real pairs too, every label legible.
- **F6's electron ratio axis** reaches 8 on synthetic pairs.
  - **Read on the full run** (2026-12-12; contained pairs, the sampling-fraction sum): it tops at 1.2 on real
    pairs. The largest electron ratio, D 100–200 mm at 5–10 GeV/c (60 layers), is 1.14, its whisker reaching 1.19.
- **MAE_w60's quoted form** (above).
  - **Read on the full run:** the mean over pairs, which matches Tamás's table (Validation targets).

## The numbers (`numbers.json`, `numbers.md`)

| Slide | Numbers |
|---|---|
| 6 | σ68 of the energy sums and of each network, and the gains, over 0–80, 5–80 and 5–70 GeV/c: over all showers (the slide's table), and over the contained and the leaking ones; the leaking share and the sampling fraction |
| 9 | polar-angle σ68 per readout |
| 11 | the "4.3%" family: median \|Ê_A/E_A − 1\| of shower A over shared-tower pairs (the metric of the draft's "4.3%"), and of the smaller shower over shared-tower pairs and over all pairs; MAE_w60 per readout |
| 13 | η of every named partition, with its jackknife interval |
| 14 | MAE_w60 for 60 / hw#1 / ePIC 7, overall and per overlap class (0 / 10 / 20 / 30 / 40+%) |
| 15 | the "+x% vs single π" values per readout and separation class |
| F8 | per figure: the showers averaged, each row's peak, the bins below the colour floor and the drawn bins beyond the window (with the largest relative to the row's peak), the energy beyond the window, the comb statistic; the selection |

- **Numbers the v3 tables cannot give** are listed as unavailable, with the reason. The draft slide 11's
  "4.3%", "was 21.4%" and "−34%" come from Tamás's final comparison of 2026-12-02 (proton, hw#1, the 15,000
  test pairs of the earlier balanced set): the x-y network's shower energy error on shared-tower events, the
  retrained old architecture's, and the change in MAE_w60 between the two. v3 holds no old architecture, so
  only the first has a v3 counterpart, shower A's error (5.0% in his v3 table, Validation targets).
- `numbers.md` opens with the aggregates' provenance: extract.py's commit, the run's dates, the pairs per species
  and any check that failed.

## Validation targets

Tamás's v3 results: `lib/readout/results/v3/final_test.md` and the v3 part of his `lib/readout/README.md`. His
single-shower numbers are on his 300,000 test showers per species. His pair numbers are on his test pairs, which
these tables are: their pair counts, 265,090 / 269,508 / 303,888, are his test pairs'. Every value below was measured
on the full run of 2026-12-11.

### MAE_w60 (slides 11 and 14)

- **His table** (60 layers / hw#1 / ePIC 7): proton 0.1232 / 0.1288 / 0.1364, pion 0.1091 / 0.1137 / 0.1280,
  electron 0.0434 / 0.0462 / 0.0559.
- **Measured, the mean over pairs:** all nine values, to their four printed decimals. A slide quotes this form. The
  ratio of sums is 0.003 to 0.009 lower (proton 0.1204 / 0.1250 / 0.1322, pion 0.1062 / 0.1098 / 0.1237, electron
  0.0356 / 0.0378 / 0.0471), and it stays in the JSON.
- **By overlap class** (0 / 10 / 20 / 30 / 40+%, `mae_w60.<species>.<readout>.overlap<c>`): all 45 values match his
  per-class columns to their printed decimals.
- **No A/B flip is needed.** He scores each pair in the better of its two A/B labellings. The tables' shares, scored
  as stored, reproduce his numbers.

### Shower A's energy on shared-tower pairs (slide 11)

- **His table** ("median abs rel E_A, shared tower"; 60 layers / hw#1 / ePIC 7): proton 4.7 / 5.0 / 5.4%, pion
  4.4 / 4.6 / 5.6%, electron 1.1 / 1.0 / 1.3%.
- **Measured** (`a_split_error.<species>.<readout>.shared`, on 209,500 / 210,502 / 243,806 shared-tower pairs):
  proton 4.70 / 5.04 / 5.45%, pion 4.41 / 4.64 / 5.55%, electron 1.10 / 1.02 / 1.29%. All nine round to his values.
- **It is the metric of the draft's "4.3%"** (The numbers, above). Its v3 value for slide 11 is 5.0% (proton,
  hw#1).
- **The smaller shower** loses more. Its median error over the same pairs is 6.9 / 7.2 / 7.8% (proton), 6.7 / 6.9 /
  8.2% (pion) and 1.7 / 1.5 / 2.0% (electron). Over all pairs it is 4.1 / 4.3 / 4.6%, 3.8 / 3.9 / 4.5% and
  1.0 / 0.8 / 1.0%.

### Momentum σ68 (slide 6)

| σ68(p̂/p − 1) | energy sum (Tamás's calibration) | 60 layers | hw#1 | ePIC 7 |
|---|---|---|---|---|
| proton | 19.39% | 7.68% | 8.36% | 8.61% |
| pion | 19.05% | 8.10% | 8.71% | 8.92% |
| electron | 7.90% | 4.41% | 4.84% | 5.36% |

- **Measured** on the distinct showers the pairs hold, contained and leaking: 296,689 (proton), 298,103 (pion) and
  299,452 (electron). This is slide 6's table, which stays over all showers as Tamás's does.

  | σ68(p̂/p − 1) | energy sum (Tamás's calibration) | 60 layers | hw#1 | ePIC 7 |
  |---|---|---|---|---|
  | proton | 19.15% | 7.63% | 8.30% | 8.55% |
  | pion | 18.90% | 8.04% | 8.65% | 8.86% |
  | electron | 7.90% | 4.40% | 4.83% | 5.35% |

- **The electrons agree** within their 95% intervals. The hadrons run low: the networks by 0.05–0.06 points (2.2 to
  2.6 SE), the energy sum by 0.15 (pion, 1.8 SE) and 0.24 (proton, 3.0 SE) points.
- **Why: the showers no pair holds.** The pairs hold 98.9% (proton), 99.4% (pion) and 99.8% (electron) of his test
  showers. His set holds 3,750 showers in every 1-GeV/c bin. The pairs hold as few as 3,411 (proton, 1–2 GeV/c), so
  the missing showers sit mostly at low p, where the resolution is worst. Put back at the tails, half on each side,
  they would raise the 60-layer σ68 to 7.81% (proton), 8.16% (pion) and 4.42% (electron), each at or above his
  value: they can carry the whole gap.
- **By his p ranges** (0–10 / 10–40 / 40–80 GeV/c), 60 layers: proton 13.01 / 8.14 / 6.61% (his 13.01 / 8.18 /
  6.63%), pion 16.98 / 8.35 / 7.01% (17.15 / 8.38 / 7.04%), electron 10.34 / 4.87 / 3.34% (10.45 / 4.87 / 3.34%).
  Every range agrees within its 95% interval. The largest differences, −0.17 (pion) and −0.11 (electron) points,
  are at 0–10 GeV/c, where the missing showers are.

### Polar angle (slide 9)

- **His table** (σ68(θ̂ − θ); 60 layers / hw#1 / ePIC 7): proton 1.021 / 1.197 / 1.338 mrad, pion 0.861 / 1.025 /
  1.163 mrad, electron 0.306 / 0.331 / 0.398 mrad. The draft's slide 9 rounds the 60-layer column to 1.02 / 0.86 /
  0.31.
- **Measured:** proton 1.016 / 1.191 / 1.331 mrad, pion 0.859 / 1.022 / 1.160 mrad, electron 0.305 / 0.330 /
  0.397 mrad. Pions and electrons agree within their 95% intervals. Protons run about 0.5% low (2.3 to 2.5 SE), as
  their momentum σ68 does, and for the same reason.

### η (slide 13)

- **His table:** hw#1 0.240 / 0.251 / 0.175 and ePIC 7 0.476 / 0.484 / 0.443 (proton / pion / electron), on his
  train pairs (his `lib/readout/README.md`: "Oracle η (train pairs)"), where every other number here is on his
  test split.
- **Measured here** (full run, 2026-12-11): hw#1 0.234 / 0.243 / 0.173 and ePIC 7 0.449 / 0.453 / 0.441. The
  electrons agree. The hadrons are lower, ePIC 7 by 0.027 and 0.031.
- **Why: the overlap mix.** The hadron test split is short of 40%+ overlap pairs: 8.0% (proton) and 4.9% (pion),
  against 19.7% (electron). Those pairs share few showers, so the event split left fewer of them in val and test
  (a known limitation of issue #5's pair generation). They carry the most O1 − O60 per pair and the highest η: ePIC 7
  0.50–0.65 below D = 80 mm, against 0.45 overall.
- **The size of the effect.** Reweighted so that 24% of the pairs are 40%+, the test split gives hw#1 0.238 /
  0.250 and ePIC 7 0.465 / 0.476. That covers most of hw#1's gap and about two thirds of ePIC 7's. The 24% is
  what his train pairs would hold if the class kept its full 400,000 pairs, an assumption. The reweighting keeps
  η fixed within each D class, so it misses any difference between overlap classes at one D.
- **On the slides,** η is the test split's, and F4's numbers name the difference from his table.

## Tests

```bash
uv run --no-project --with numpy,duckdb==1.5.5,pyarrow,matplotlib,pytest,pymupdf,fonttools \
    python -m pytest -q -p no:cacheprovider figures/ai4eic_2026/tests
```

- **The deck's tests** (`test_deck.py`) need `pymupdf` and `fonttools`, the draft deck at the repository root and the
  full run's figures (The deck, above); they are skipped when any is missing.

- **The environment.** Use `--no-project`: a plain `uv run` would sync the repository's `.venv`, which lacks
  pyarrow and matplotlib.
- **What they cover:**
  - every statistic against numpy or brute force;
  - the streaming pass against batch size and readout misalignment;
  - the oracle and its jackknife groups, pair and shower, against per-pair brute force;
  - the partitions' DP against brute force, and the landscape total of C(59, 12);
  - the cluster bootstrap's pairing, the two-way bootstrap's halves, its weights (a pair holding one shower twice
    included) and its calibration where pairs share showers, and the dyadic jackknife and its calibration;
  - every withheld interval (undefined replicates, a tied pair half, an undefined leave-one-out) says why, in
    the figure and in `numbers.md`;
  - the calibration's folds, and the sampling fraction as the other fold's median response;
  - containment on a synthetic ring face, its gap filling and its refusals (`test_containment.py`);
  - the classical θ's cross-fitting: each fold takes the other's choice and correction (`test_classical_theta.py`);
  - F8's selection: in the bin, contained, in the θ window, de-duplicated, deterministic, and the pair rule
    (`test_f8_select.py`); F8's frame, seams and splat against the dashboard's rules (`test_fig_f8.py`);
  - the constrained fit against a grid;
  - every figure's type size, colours and layout.
- **Where the data come from.** `synth.py` writes v3-like dataset folders (67 columns, manifests, whole pairs) for
  every test, so the tests run without the real tables.
- **The browser tests.** `test_render_dframe.py` runs in the repository's `.venv` (Playwright) and is skipped
  elsewhere.
- **The repository's own suite never runs these tests:** they sit outside its `testpaths`.

## F8: where the networks look, against the channel boundaries

Martin settled the figure with Novitzky on 2026-12-12. There are separate figures for a single particle and for an
A/B pair. Both show the energy-weighted Grad-CAM and Shap-CAM in the dashboard's **Local** frame, with the channel
boundaries of hw#1 (13 channels, the data-driven layout) and ePIC 7 (7 channels, the traditional layout) on the
depth views. Above all, they show how each readout adds the 60 layers together. They replace the truth and
attention figures of 2026-12-11, which read "the middle" and "the end" along absolute depth.

**Martin, 2026-12-13:** the 60-layer network's column, which carried both layouts' boundaries, is left out as too
convoluted, and so is the transverse u–v view. The hw#1 and ePIC 7 networks are separate models from the 60-layer
one, each trained on its own summed channels, so their maps differ from it and from each other: aggregating the
layers moved their attention. The deck says so under every F8 figure (the F8 note, above). The legend took the
third of the deck's width the column left, at the panels' right, so the subtitle wraps to the full width and the
panels keep their height (`LEGEND_W`); a column title wider than its panel goes onto two lines.

- **The frame** (calosrv `grid/frame.py`; `ai4eic/f8_local.py`). Every hit of a shower is moved by
  p′ = R(θ, φ)(p − P₀).
  - P₀ is the energy-weighted (x, y) of the shower's first populated layer, at that layer's z.
  - R = R_y(θ)R_z(φ), with θ and φ the shower's true direction, so the shower runs along +w.
  - The axes are u, v and w, the dashboard's x′, y′ and z′.
  - A pair is drawn whole in one shower's frame, the *frame shower*: one rigid motion moves every hit, so distances
    and the detector's planes survive it exactly.
- **The channel boundaries.** The detector's layers are planes of constant z. In a shower's frame, the plane
  z_P₀ + s is the line w = s/cos θ + u·tan θ on u–w, whatever φ.
  - A boundary between layers L − 1 and L sits at s = (z_{L−1} + z_L)/2 − z_P₀, from the stored layer z, never
    an index times a pitch.
  - hw#1's channels start at layers 0, 3, 5, 7, 9, 11, 14, 17, 20, 28, 36, 44 and 52; ePIC 7's at 0, 5, 10, 20,
    30, 40 and 50. The two layouts share the boundaries at layers 5 and 20.
  - **Drawing.** Each column carries its own readout's boundaries: hw#1's orange and dashed, ePIC 7's green and
    solid, each over a white casing. The calorimeter's front and back faces are drawn in ink.
- **Single particle** (`f8_<species>_single_<net>_xz`, with net = `energy` or `angle`). The energy and angle
  networks see one shower each.
  - **Layout.** Rows Grad-CAM × E and Shap-CAM × E; columns the hw#1 and the ePIC 7 network; the u–w view (depth);
    the legend in a column at the right.
  - **The showers** (`ai4eic/f8_select.py`). The de-duplicated single showers of the momentum bin (40–50 GeV/c
    by default, `--f8-bin`) that are contained and lie within ±0.5° of θ_c, the median θ of the bin's contained
    showers rounded to the whole degree (21° for all three species on the full run).
    1,000 are taken by a hash of their truth key, together with the one-event figure's five candidates (1,000 to
    1,002 showers on the full run). The figure keeps those whose first populated layer is the detector's first, so
    the boundaries are the readouts' own, and counts the rest.
  - **Why a θ window.** A boundary's slope on u–w is the shower's own θ, so showers of different θ share no
    boundaries, and the dashboard draws none on a Local ensemble. Within ±0.5°, every member's boundaries lie
    within 6–10 mm of those drawn at the window's centre over the drawn region (Measured, below), under one 20-mm
    bin. The subtitle states the largest offset.
  - **The two forms.** `_xz` is the mean over the selected showers. `_event_xz` shows one shower, the bin's most
    typical in p, median depth and θ, and its boundaries are exact.
- **A/B pair** (`f8_<species>_pair_xz`). The segmentation network sees both showers. One pair is drawn whole in
  its frame shower's Local frame, with each shower's true axis dotted in ink from the front face through its true
  centroid.
  - **The pair** meets four conditions:
    - both showers are contained;
    - their entry points are 100–200 mm apart (each true centroid back-projected along the true direction to the
      first layer, calosrv's `entry_anchor`);
    - both momenta lie in 20–60 GeV/c;
    - the frame shower is in the θ window.
  - **Which pair is drawn:** among the pairs with both momenta in 35–55 GeV/c whose partner lies along u
    (|u| ≥ 2|v|), the one with the most equal momenta. u–w then shows the two showers side by side, not one behind
    the other.
- **Encodings** (the dashboard's rules).
  - **Grad-CAM × E ≥ 0:** viridis on a log scale over three decades below the row's peak.
  - **Shap-CAM × E is signed:** a signed log ±(10⁻³ … 1) of the row's peak |value| on PuOr, orange negative and
    purple positive.
  - **One scale per row,** over its two readouts, so equal colours are equal values.
  - **The floor.** Bins below 10⁻³ of the peak are transparent, and counted.
  - **1:1 in millimetres.** Every panel is drawn on 20-mm bins of 4 × 4 × 2 rotated sub-deposits per cell, the
    dashboard's Local-frame splat, never point binning.
  - **The comb.** calosrv's lag-1 statistic is measured on the uncropped deposit raster. A comb reads below
    −0.10. Every F8 raster measures positive wherever the statistic is defined; across the electrons' narrow u
    windows the profiles are too short to detrend, so it is not measured there.
- **The window.**
  - **What it holds:** the 1st–99th percentile of the energy and of every map's |CAM| × E along each axis, plus
    one cell footprint across and one layer along the depth.
  - **Its shape:** for a single shower, u is symmetric about the frame's origin. A pair's u window follows its two
    showers, which need not sit either side of the origin. w runs at least from the front face to the back face
    along the axis.
  - **Widening:** it is widened to hold every bin within one decade of its row's peak, then snapped out to 20 mm.
  - **Disclosure:** what lies beyond is counted in `numbers.md`: the energy, and the drawn bins with the largest
    of them relative to the row's peak.
  - The short electron panels end earlier (Deviations, above).
- **P₀ is the dashboard's anchor, not the true entry point.**
  - **The offset.** A hadron's first layer holds about 0.1% of its energy, so that layer's energy centroid can sit
    far from the true axis. For the pions of the default bin it sits a median 27 mm from the true entry point,
    and more than 100 mm away for 13% (protons: median 32 mm, 18% beyond 100 mm; electrons: 16 mm, none).
  - **What it does to the figure.** Such a shower is drawn off the w axis, shifted along its layer planes, so
    every hit keeps its channel.
  - **The alternative.** Anchoring at the true entry point would put every shower on the axis, but it is not the
    dashboard's rule.
  - **Disclosure.** `numbers.md` gives the offsets, and the pair figure draws the true axes.
- **Measured** (full run, 2026-12-12; the windows and what lies beyond them re-measured on 2026-12-13, over the two
  readouts drawn).
  - **The showers averaged:** proton 992 of the 1,000 selected, pion 986 of 1,002 and electron all 1,001; the rest
    start after the first layer. Some 1,300–1,400 contained showers lie in each θ window, of about 23,900 in the
    bin.
  - **The pairs:** 808–952 pairs per species meet the four conditions, and 59–88 of them meet the pick rule; 300
    are extracted by hash (301–304 with the pick's candidates). Drawn: proton event 1853072 (A framed; 38.1 and
    38.0 GeV/c, entry points 154 mm apart), pion 1817699 (B framed; 37.2 and 37.1 GeV/c, 128 mm) and electron
    1873316 (B framed; 53.4 GeV/c each, 103 mm).
  - **Boundaries within the θ window:** a member's boundary lies at most 8.7–10.2 mm from the drawn one over the
    hadrons' mean u–w windows, 5.6 mm over the electrons'.
  - **The u–w windows:** the hadrons' run from w = −40 mm (the proton pair's from −100 mm) to 1,340 mm, past the
    back face at about 1,307 mm. Across, the mean views span ±420 to ±580 mm, the one-event views ±340 to ±400 mm.
    The electrons' end at w = 460 mm and span ±120 mm (mean), ±140 mm (one event) and −120 to 180 mm (the pair).
    Without the 60-layer maps the pion angle network's one-event window narrowed from ±460 to ±360 mm.
  - **Beyond the window:** 0.28–1.54% of the energy per figure, the most on the proton pair. No drawn bin beyond it
    reaches 10% of its row's peak, since the window holds every bin above that; the largest, 8.3%, is the pion
    angle network's one-event Grad-CAM × E for hw#1, in the window that narrowed.
  - **The comb:** +0.07 to +1.00 wherever it is measured.
  - **P₀ in the drawn pairs:** a pair is moved to its frame shower's P₀, and the partner's own P₀ plays no part.
    The proton pair's P₀ sits 190 mm from the frame shower's true entry point, so that shower's true axis runs at
    u = −167 mm rather than through the origin; in the pion and electron pairs it runs at u = +28 and −24 mm.
