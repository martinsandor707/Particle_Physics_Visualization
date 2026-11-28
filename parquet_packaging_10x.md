# Packaging the 10× calorimeter hit data as Parquet

Instructions for whoever produces the two-shower hit files (the 99-column `hits_all_models` layout). They describe how to
turn the CSV exports into the Parquet folders that the dashboard's ingest folder and its Hugging Face dataset take. The
figures come from tests on the current pion file, run 2026-11-26 to 2026-11-28. Every number says what it was measured
on, and estimates are marked as such.

## In short

A 1.5 TB CSV export holds about 1.66 billion hits. The script in section 3 turns it into a folder of Parquet files of
about **101 GB** (134 GB for 2.0 TB of CSV). That is 14.9× smaller than the CSV and 4.4× smaller than the current pion
Parquet file. Every value the dashboard reads is kept as it stores it today, except the per-shower frame coordinates,
which it rebuilds to within 1 µm.

The script applies five changes, in this order:

1. **Sort** the rows by `(event_number, particle_origin, z, cellID)`.
2. **Store the floats as float32**, except `energy`, which stays float64, and use the smallest integer types that hold
   the values.
3. **Drop 30 columns:**
   - six that are exact copies or exact functions of other columns;
   - the 18 energy-weighted attention maps (`*_gradcam_energy`, `*_shapcam_energy`), which the dashboard computes itself
     from the raw maps and the hit energy;
   - the six per-shower frame coordinates (`x/y/z_trans`, `x/y/z_local`), which the dashboard rebuilds from the absolute
     coordinates when it ingests the file.
4. **Write −0.0 as +0.0.**
5. **Encode each column** with the encoding measured best for it, compress with ZSTD level 9, and cut the table into
   parts of about 10 GB, listed in a manifest.

Then deliver the folder unchanged. Either upload it to the Hugging Face dataset the project names, or copy it into the
server's ingest folder (section 2.6).

**Until the dashboard has been updated** to read the 69-column layout and dataset folders, run the script with
`--all-columns --shard-gb 0`. That keeps all 99 columns in one file, which today's dashboard ingests (tested), at
about 58 GB more per 1.5 TB.

---

## 1. Perceptual & Statistical Audit

For a packaging step, the audit asks what each change does to the stored values and to the file size. Nothing here
changes how the dashboard draws: it computes every axis, interval and colour scale from the values, and section 1.2
shows that those values stay as the dashboard stores them.

### 1.1 File size, step by step

Each row adds one change to the rows above it. The script applies them in this order, except that it drops all 30
columns in one step; the 18 maps and the frame coordinates come last here, so that their saving is measured at the final
settings.

| Step | Change | What it does to the data | Bytes per hit | Size for 1.5 TB of CSV | Change from the step above | Size for 2.0 TB of CSV | Measured on |
|---|---|---|---|---|---|---|---|
| 0 | CSV as exported (pandas `to_csv`, default float format) | — | 904.08 | 1,500.0 GB | — | 2,000.0 GB | sample |
| 1 | The same table written as Parquet: float64, CSV row order, ZSTD 3, row groups of 1,048,576 rows | nothing (lossless) | 233.83 | 388.0 GB | −1,112.0 GB (−74.1%) | 517.3 GB | sample |
| 2 | Rows sorted by `(event_number, particle_origin, z, cellID)` | nothing (row order only) | 140.63 | 233.3 GB | −154.7 GB (−39.9%) | 311.1 GB | full file |
| 3 | float32 for every float column except `energy`; int32 `event_number`, int16 `overlap` | float32 rounding, at most 6 × 10⁻⁸ relative, which the dashboard applies anyway | 112.66 | 186.9 GB | −46.4 GB (−19.9%) | 249.2 GB | full file |
| 4 | The six derivable columns dropped | nothing (recomputed exactly) | 112.59 | 186.8 GB | −0.1 GB (−0.06%) | 249.1 GB | difference measured at the final settings |
| 5 | Per-column encodings, ZSTD level 9 | nothing (lossless) | 95.51 | 158.5 GB | −28.3 GB (−15.2%) | 211.3 GB | sample |
| 6 | −0.0 written as +0.0 | the sign of zero only; every value compares equal | 95.23 | 158.0 GB | −0.5 GB (−0.29%) | 210.7 GB | sample |
| 7 | The 18 energy-weighted attention maps dropped (project decision) | the networks' voxel-weighted maps leave the file; the dashboard never reads them (section 1.2) | 71.02 | 117.8 GB | −40.2 GB (−25.4%) | 157.1 GB | their share measured on the full file at the final settings |
| 8 | The six frame coordinates dropped (rebuilt at ingest) | the dashboard rebuilds them within 0.92 µm (section 1.2) | 60.61 | 100.6 GB | −17.3 GB (−14.7%) | 134.1 GB | their share measured on the full file at the final settings |
| | **All changes** | | **60.61** | **100.6 GB** | **−1,399.4 GB (−93.3%): 14.9× smaller** | **134.1 GB** | |

**Units and bases.**
- **Units.** Bytes per hit are bytes per CSV row. GB means 10⁹ bytes.
- **Hit counts.** 1.5 TB at 904.08 bytes per hit is 1.659 × 10⁹ hits, and 2.0 TB is 2.212 × 10⁹.
- **Sizes follow the hits, not the CSV bytes.** A CSV written with another float format holds the same hits in more or
  fewer bytes, while the Parquet size stays the same.
- **"Full file"** is the whole pion file: 21,278,865 hits in 20,000 events. **"Sample"** is its 10% event sample:
  2,001 events and 2,138,224 hits, stratified by both momenta, the overlap class and the separation.
- **Sample against full file.** The two agree within 1% on sorted layouts (step 3: 113.31 bytes per hit on the sample
  against 112.66 on the full file). A second 10% sample, of every tenth event, gave 95.27 at step 6. The whole pion file
  packaged by the script measured 60.45 bytes per hit (1.286 GB): 70.86 with the frame coordinates kept, 95.07 with the
  18 maps kept too.

**Reading the steps.**
- **Step 1 is a sample figure.** A full file in CSV order compresses somewhat less. For comparison, the current pion
  Parquet file is float64 in CSV order, written by pyarrow at its own ZSTD level, and takes 267.48 bytes per hit
  (443.8 GB at 1.5 TB).
- **The steps interact.** Dropping the six derivable columns before sorting would save 7.1 bytes per hit (11.8 GB). After
  sorting it saves 0.07, because sorted copies compress to almost nothing.
- **The 18 maps compress worse than the average column.** They are 14.5% of the CSV (131 bytes per hit) and 25% of the
  packaged file (24.21 bytes per hit). The six frame coordinates take 10.41 bytes per hit (full file).
- **Other species.** With all columns, the sorted float32 layout measured between ×0.97 (proton) and ×1.16 (electron) of
  pion. The 69-column layout was measured on pion only, so treat 98–117 GB per 1.5 TB (130–156 GB per 2.0 TB) as a
  rough range.

**Where the 61 bytes per hit go** at the final settings. These are per-column estimates on the pion sample; they sum to
60.6 against the measured 60.5.

| Column group | Columns | Bytes per hit | Share |
|---|---|---|---|
| Attention maps (`*_gradcam`, `*_shapcam`) | 18 | 37.3 | 62% |
| Segmentation (`segmentation_*_pred`, `segmentation_*_true`) | 6 | 8.5 | 14% |
| `energy` (float64) | 1 | 7.2 | 12% |
| Identifiers and lattice (`event_number`, `overlap`, `cellID`, `x`, `y`, `z`) | 6 | 3.6 | 6% |
| Contribution times (`earliest_contribution_time_A/B`) | 2 | 3.5 | 6% |
| Per-event and per-shower values (angle and energy predictions and truths, incident momentum, θ, φ, centroids, distances) | 35 | 0.4 | 0.6% |
| `particle_origin` | 1 | about 0.01 | — |

### 1.2 Why each change is safe

**Sorting.**
- **Row order carries no information.** The dashboard groups every computation by event and by shower. In the CSV the
  rows of an event are scattered: in the pion file only 0.01% of neighbouring rows belong to the same event.
- **What sorting does.** Each event's rows come together. Within an event, each shower's rows do (`particle_origin` is the
  second key), in layer and cell order. The 35 per-event and per-shower columns then repeat in long runs, and they shrink
  from 56.5 to 0.5 bytes per hit (sample).
- **The order is fully determined.** The key is unique for every row, because a cell appears once per event and origin.
  The same input therefore gives byte-identical files, whatever the bucket size or number of sweeps (tested, section 4).
- **The dashboard gains too.** It ingests sorted files faster and with less temporary disk: 5.9 GB of spill instead of
  53.7 GB at five times the pion file. It also reads single events 2–8× faster.

**float32.**
- **The error bound.** float32 keeps 24 significant bits, so the relative rounding error is at most 6 × 10⁻⁸.
- **Nothing the dashboard keeps is lost.** The dashboard already converts every one of these columns to float32 when it
  ingests a file.
- **In physical units:**
  - a coordinate of a few metres moves by at most 0.24 µm, against a cell width of 48 mm;
  - an attention, segmentation or prediction value in [0, 1], written to six decimals, keeps all six decimals (error at
    most 3 × 10⁻⁸);
  - an angle near 0.6 rad moves by at most 3 × 10⁻⁸ rad;
  - a momentum near 10 GeV moves by at most 5 × 10⁻⁷ GeV.
- **`energy` stays float64.** Per-hit energies span about 15 decades (5.7 × 10⁻¹⁶ to 0.28 GeV) and are summed over
  millions of hits. float32 energy was run through the dashboard and changed what it shows (bins, estimators and
  colours), so it is excluded.
- **Integer types:**
  - `event_number` is int32, up to 2.1 × 10⁹;
  - `overlap` is int16;
  - `cellID` is int64, because its values reach 5.06 × 10⁹, beyond int32;
  - the momentum bins, when kept, are uint8 (values 0–19).

  A value that does not fit stops the run; nothing is truncated.

**The six derivable columns.**

| Dropped column | Always equal to |
|---|---|
| `angle_local_true`, `angle_trans_true` | `angle_absolute_true` |
| `energy_local_true`, `energy_trans_true` | `energy_absolute_true` |
| `incoming_momentum_bin_A` | ⌊`incoming_momentum_A`⌋, the integer part |
| `incoming_momentum_bin_B` | ⌊`incoming_momentum_B`⌋ |

- **Why they are exact.** The true angle and energy describe the particle, not the frame, so the three frames carry one
  value. The bins are the integer part of the momentum.
- **Checked twice.** On the full proton, pion, electron and muon files there were 0 exceptions. The script checks every row
  again, on the stored float32 momentum. If any row breaks a rule it stops and says how many rows did, so nothing is
  dropped silently. Re-run with `--all-columns` in that case.
- **The dashboard reads the bins and checks the truths**, so it must recompute them from a 69-column file. That update is
  described in the companion report for the dashboard team. Until it is in place, use `--all-columns`.

**The 18 energy-weighted attention maps.**
- **What they are.** For each network and frame, the attention map times the energy of the network's own voxel,
  normalised to a peak of 1 per shower (energy and angle networks) or per event (segmentation).
- **The dashboard does not use them.**
  - It draws its energy-weighted channels from the raw maps and the hit energy, summed per bin: E × Grad-CAM, and
    E × Shap-CAM with the positive and negative parts kept apart.
  - Summed over hits, the file's values would count a voxel's energy once per hit and lose the events' relative scale,
    which is why the dashboard never reads them.
  - Tested: with these 18 columns and the two time columns replaced by zeros, every table and figure the dashboard
    produced stayed identical.
- **Dropping them is the project's decision (2026-11-28).** They take 24.2 bytes per hit, a quarter of the packaged file:
  40 GB per 1.5 TB of CSV.
- **What is lost.** They cannot be rebuilt from the kept columns, because the file does not record which hits form a
  network voxel; the best rebuild matches 87–99.9% of rows to six decimals.
  - The packaged folder is therefore no longer a complete copy of the export.
  - If these maps may be needed later, keep the CSV exports, or the means to regenerate them.
  - `--all-columns` keeps them.

**The six per-shower frame coordinates.**
- **What they are.** `x/y/z_trans` give each hit's position relative to its own shower's entry point P0. `x/y/z_local`
  are the same positions turned by the shower's incident angles (θ, φ), so that the shower runs along z.
- **The dashboard rebuilds them when it ingests the file** (the project's decision, 2026-11-28).
  - It computes them from `x, y, z`, P0 and θ, φ, and stores the result in its own tables where it stores your columns
    today, so every view is as fast as before.
  - P0 is the energy-weighted (x, y) centroid of the shower's first populated layer, at that layer's z. 'A+B' rows count
    for both showers and sit at the origin of both frames.
  - This is the rule the dashboard's ingest checks have always tested your columns against.
- **Measured on the full pion file**, rebuilt from the packaged float32 values in 0.9 s:

  | Column | Largest difference | float32 values that differ |
  |---|---|---|
  | `x_trans` | 0.73 µm | 38.9% |
  | `y_trans` | 0.92 µm | 38.8% |
  | `z_trans` | 0 | 0% |
  | `x_local` | 0.79 µm | 64.1% |
  | `y_local` | 0.58 µm | 61.2% |
  | `z_local` | 0.37 µm | 23.0% |

  Every exact zero is reproduced. The differences sit in the last digits because the producer worked from unrounded
  positions; the cells are 48 mm wide.
- **What the dashboard shows**, checked on its own tables and 3,546 requests on the 10% sample, rebuilt against stored
  coordinates:
  - **No filter changes** (13,328 slider positions), and no default view changes beyond the dashboard's own run-to-run
    noise.
  - **115 colour cells change by more than one step**, all in the raw "Native Grid" audit display. 114 of them are in the
    separation-aligned frame anchored on the entry points, an option rather than the default, which follows the rebuilt
    P0.
  - **The feature explorer's hit-direction statistics moved:** the azimuth and polar angle of hits, and correlations with
    them by up to 0.035.
    - The cause is 0.007% of the hits, which sit exactly on their shower's axis or entry point, where a direction is
      undefined.
    - The stored coordinates there carry floating-point noise of 10⁻¹³ mm, and the rebuilt ones are exactly zero.
    - The dashboard team's report includes the fix (no direction within 1 µm of the axis), after which a single,
      degenerate event still changes.
- **The script checks it on every bucket.** If any rebuilt value differs from yours by more than 0.01 mm, the run stops;
  re-run with `--all-columns`. The manifest records the largest difference per column.
- **What is lost:** your own values below about 1 µm; the rebuilt ones agree to that.

**Negative zero.**
- **Only the sign bit differs.** In floating point, −0.0 and +0.0 compare equal. The exports hold many negative zeros:
  1,443,177 among the kept float values of the 2.1 million test hits.
- **The one place the sign matters is an azimuth.** The dashboard computes azimuths as atan2(y, x). For a hit on the axis
  (y = ±0) with x < 0, the result is +π for +0.0 and −π for −0.0.
- **Why a sorted file needs the fix.** The database engine the dashboard ingests with merges the two zeros when it writes
  dictionary-encoded pages: the first zero of a page sets the sign of the rest. From a sorted file, the azimuth of such a
  hit would therefore change from one ingest of the same file to the next.
- **The fix.** Writing every zero as +0.0 gives one answer every time (+π). It changes no value, and the file shrinks by
  0.29%.

**Encodings, compression and parts.**
- **Exact.** Encodings and ZSTD compression return every bit.
- **One encoding per column**, the one that came out smallest when every option was measured on the sorted pion file:
  - dictionary for 11 columns: those whose values repeat, such as `x`, `z`, `overlap`, `particle_origin` and 7 of the
    attention maps;
  - PLAIN for 55;
  - BYTE_STREAM_SPLIT for 3: `energy` and the two contribution times.
- **ZSTD level 9 instead of 3.** It costs time only when writing. Measured on the full pion file, with only the level
  changed, on version 1.2's 75-column layout (frame coordinates still in). The decoding times were measured on the
  layout that still held the 18 maps.

  | | ZSTD 9 | ZSTD 3 |
  |---|---|---|
  | Bytes per hit | 70.86 | 77.40 |
  | Size for 1.5 TB of CSV | 118 GB | 128 GB |
  | Packing (pass 2) | 52 s | 30 s |
  | Decoding every column with DuckDB, 8 threads (warm / cold) | 1.31 / 1.54 s | 1.32 / 1.56 s |
  | The same on one thread | 6.80 / 7.87 s | 6.67 / 7.74 s |

  - **Decoding stays within 2%.** ZSTD decodes at about the same speed whatever level wrote the data; the level only
    changes how long the writer searches for matches.
  - **The dashboard never reads these files while serving.** It reads them only when it ingests them.
  - **At 10× scale**, level 9 adds about 30–40 min of packing per table and saves 11–15 GB per table.
  - **If packing time matters more than storage**, level 3 is a sound choice: set `compression_level=3` in the script's
    `writer_options`.
- **Parts.** Row groups hold 1,048,576 rows. A part holds about 10 GB of whole events in increasing event order, so a cut
  download costs one part, not the table.

**Undefined values.** Some events have no shower-A deposit: 57 in the production file. There, the shower-A centroid and
the A–B distances do not exist and must be empty (NULL). The script writes them as NULL and turns a NaN there into NULL.
In any other float column, a missing or non-finite value makes `verify` fail.

### 1.3 What not to do

- **Do not store `energy` as float32.** Tested: it changes the dashboard's results.
- **Do not round the attention maps or the segmentation values below float32**, whether to fewer bits or fewer decimals.
  Every variant tested changed the dashboard's results, and bit-rounding even made the dashboard's own files larger.
- **Do not drop the two `earliest_contribution_time_*` columns.** The dashboard does not draw them today, but they are
  genuine per-shower timing that nothing else in the file holds. They take 3.5 bytes per hit, about 6 GB per 1.5 TB, and
  dropping them is a decision for the project, not a packaging step.
- **Do not use BYTE_STREAM_SPLIT on integer columns.** The dashboard's DuckDB 1.5.5 cannot read it, and the script refuses
  it.
- **Do not write the files with DuckDB `COPY` without the `x + 0.0` step.** DuckDB's writer merges the signs of zero.
- **Do not write NaN for an undefined centroid.** Leave the field empty, or let the script convert it.
- **Do not let two files of one table share event numbers.** The script refuses this. `--event-offset-per-file` exists for
  files that cannot be renumbered.
- **Do not rename, merge or edit parts after packaging.** The manifest lists each part by name, size and checksum.
- **Do not change how the frame coordinates are defined** (P0's rule or the rotation) without telling the project. The
  script then refuses to drop them, and the dashboard would rebuild something else.

### 1.4 Further reductions, considered and not applied

| Option | Bytes per hit | Size for 1.5 TB of CSV | Why not now |
|---|---|---|---|
| The six-decimal columns stored as exact integers × 10⁶ | about 55.0 | about 91 GB | The dashboard would need a decoder, for 9% |
| The 21 centroid columns rebuilt from the hits (shower A from its rows; B from its rows and the 'A+B' rows; the separation within 0.001 µm) | 0.2 less | 0.35 GB less | Not worth a change: values repeated per event already cost almost nothing |
| `cellID` dropped and restored from a 0.5 MB geometry table | 1.9 less | 3.1 GB less | Needs a dashboard change |

---

## 2. Execution & Data Requirements

### 2.1 Environment

- **Packages.** Python 3.10 or newer, duckdb 1.5.5, pyarrow 23.0.1 and numpy 2.4. Tested with Python 3.11 and numpy
  2.4.6. Nothing else is needed, and the run needs no network.
- **Use the same versions for every table.** The contents do not depend on them, but the bytes do, and so do the
  checksums.

**Install** in a virtual environment:

```bash
python -m venv .venv && .venv/bin/pip install duckdb==1.5.5 pyarrow==23.0.1 numpy==2.4.6
```

Or, without a virtual environment, run the script through uv:

```bash
uv run --no-project --with duckdb==1.5.5 --with pyarrow==23.0.1 --with numpy==2.4.6 python pack_hits.py --help
```

### 2.2 Input

**Header.** One or more CSV files per table, comma-separated, whose header line holds exactly these 99 names in this
order. The script checks every header before it reads any data.

```text
event_number, overlap, cellID, x, y, z, x_local, y_local, z_local, x_trans, y_trans, z_trans, energy, particle_origin,
earliest_contribution_time_A, earliest_contribution_time_B, incoming_momentum_A, incoming_momentum_B,
incoming_momentum_bin_A, incoming_momentum_bin_B, incoming_theta_A, incoming_theta_B, incoming_phi_A, incoming_phi_B,
centroid_A_x, centroid_A_y, centroid_A_z, centroid_B_x, centroid_B_y, centroid_B_z, centroid_AB_distance,
centroid_A_x_trans, centroid_A_y_trans, centroid_A_z_trans, centroid_B_x_trans, centroid_B_y_trans, centroid_B_z_trans,
centroid_AB_distance_trans, centroid_A_x_local, centroid_A_y_local, centroid_A_z_local, centroid_B_x_local,
centroid_B_y_local, centroid_B_z_local, centroid_AB_distance_local,
then 54 columns: for each MODEL in angle, energy, segmentation, and within it each FRAME in absolute, local, trans:
MODEL_FRAME_pred, MODEL_FRAME_true, MODEL_FRAME_gradcam, MODEL_FRAME_gradcam_energy, MODEL_FRAME_shapcam,
MODEL_FRAME_shapcam_energy
(angle_absolute_pred, angle_absolute_true, ..., angle_trans_shapcam_energy, energy_absolute_pred, ...,
segmentation_trans_shapcam_energy)
```

- **Values.**
  - Numbers take a `.` decimal point. An empty field means missing, and `nan` is read as NaN.
  - `particle_origin` is `A`, `B` or `A+B`.
  - Units are as today: mm, GeV and rad.
- **Event numbers** must be unique across all the files of one table. If every file starts at 0, either renumber them
  when you generate them, or pass `--event-offset-per-file N`.
  - File k, counted from 0 in sorted path order, then gets k × N added. N must exceed the largest event number of any
    file.
  - The manifest records every file's offset.
- **Row order:** any. The script sorts.

### 2.3 Output

```text
OUT/<dataset>/
    part-00000.parquet
    part-00001.parquet
    ...
    _manifest.json
```

- **The dataset name** becomes the experiment's name in the dashboard: lower case, with anything other than letters and
  digits turned into `_`, at most 48 characters. Name it after the particle and the generation, for example
  `pion_hits_10x`.
- **Parts.**
  - Each part holds whole events, in increasing event order, with its rows sorted.
  - Every row group holds 1,048,576 rows except the last of each part.
  - A part closes at the first bucket boundary after it passes `--shard-gb` (default 10 GB), so it can exceed that by up
    to one bucket.
  - `--shard-gb 0` writes a single part.
- **Columns:** 69, or 99 with `--all-columns`.

  | Columns | Parquet type | Encoding |
  |---|---|---|
  | `event_number` | int32 | PLAIN |
  | `overlap` | int16 | dictionary |
  | `cellID` | int64 | PLAIN |
  | `particle_origin` | string | dictionary |
  | `energy` | double | BYTE_STREAM_SPLIT |
  | `incoming_momentum_bin_A`, `_B` (only with `--all-columns`) | uint8 | dictionary |
  | the 18 `*_gradcam_energy`, `*_shapcam_energy`, the four local and trans truths and the six frame coordinates (only with `--all-columns`) | float | per column |
  | the other 64 columns | float | per column: 9 dictionary, 53 PLAIN, 2 BYTE_STREAM_SPLIT (the script's `ENCODING` table) |

- **`_manifest.json` records:**
  - the schema (`hits_all_models`, version 2 for 69 columns, 1 for 99), and every column with its type and encoding;
  - the dropped derivable columns and their rules, and the columns not carried with the reason;
  - the six frame columns rebuilt at ingest, their rule, and the check's largest difference per column;
  - the sort key, the zero and NaN rules, the compression and the row-group size;
  - the total rows and events, and every part with its rows, event range, bytes and SHA-256;
  - every input file with its bytes, rows, events, event range and offset;
  - the staging settings, the tool and library versions, and the creation time.

### 2.4 Running it

```bash
# 1. Pilot on one CSV file: checks the files, the machine and the size per hit
python pack_hits.py convert --input /data/csv/run_000.csv --out /data/pilot --dataset pilot \
                            --work /scratch --memory-gb 16 --threads 8
python pack_hits.py verify /data/pilot/pilot --full-order

# 2. The table (quote the glob, so the script expands it, not the shell)
python pack_hits.py convert --input '/data/csv/run_*.csv' --out /data/packed --dataset pion_hits_10x \
                            --work /scratch --memory-gb 16 --threads 8 --bucket-events 22000
python pack_hits.py verify /data/packed/pion_hits_10x
```

- **Check the pilot's size.** The last line of `convert` gives the bytes per hit. Expect about 61 for pion-like data (95
  with `--all-columns`), and roughly 59–70 across species. A much larger figure points to wrong input types.
- **Every refusal** names its cause and leaves neither staging nor a partial output behind.

**What `convert` does.**

| Pass | Reads | Does |
|---|---|---|
| 0, scan | `event_number` of every CSV | counts rows and events per file; refuses empty or shared event numbers; plans the buckets |
| 1, staging | every CSV, once per sweep | types the values, normalises zeros, checks the six derivable columns, writes event-range buckets to `--work` |
| 2, packing | one bucket at a time | checks that the six frame columns rebuild within 0.01 mm, sorts, drops 30 columns (unless `--all-columns`), writes the parts with their encodings, deletes the bucket |

- **A bucket** is a range of `--bucket-events` consecutive event numbers.
- **A sweep** writes at most `--open-files` buckets (default 100). Beyond that, DuckDB 1.5.5 splits every bucket into many
  small files: in a test, 300 buckets gave 3,242 files and took four times as long. So more buckets take more sweeps, and
  every sweep reads the CSVs again.

### 2.5 Resources

**Bucket size by machine.** These figures assume pion's 1,064 hits per event, so 1.56 M events for 1.5 TB and 2.08 M for
2.0 TB, numbered without gaps. For other data, scale by your hits per event.

| Machine RAM | `--memory-gb` | `--bucket-events` | Pass-2 peak (estimate) | Buckets, 1.5 / 2.0 TB | Sweeps, 1.5 / 2.0 TB |
|---|---|---|---|---|---|
| 16 GB | 8 | 8,000 | 7.7 GB | 195 / 260 | 2 / 3 |
| 32 GB | 16 | 22,000 | 18.6 GB | 71 / 95 | 1 / 1 |
| 64 GB | 32 | 40,000 | 32.6 GB | 39 / 52 | 1 / 1 |

- **Memory, passes 0 and 1.** DuckDB stays near `--memory-gb`, and can exceed it by 20–30%. With 100 open buckets and 8
  threads, a synthetic 90-column test peaked at 4.4–4.9 GB.
- **Memory, pass 2:** about 1.5 GB plus 0.73 kB per hit in the largest bucket. One bucket of 2.1 M hits peaked at
  2.96 GB, against 1.49 GB with buckets of 105 k hits. That was measured with 93 columns, so the 69-column layout needs
  less. Applying this to larger buckets assumes it stays linear. The frame check adds a DuckDB connection limited to
  4 GB.

**Disk.**

| What | Size | When |
|---|---|---|
| The CSV files | 1.5–2.0 TB | read by passes 0 and 1; never modified |
| Staging under `--work` | 0.32 × the CSV: about 480 GB for 1.5 TB, 640 GB for 2.0 TB (measured 288 bytes per hit on the full pion file) | full at the end of pass 1, then deleted bucket by bucket |
| Output | about 101 GB for 1.5 TB, 134 GB for 2.0 TB | grows during pass 2 while staging shrinks |
| DuckDB spill (`--work/<dataset>.work/duckdb_tmp`) | small in the tests | passes 0 and 1 |

Besides the CSV, plan for the staging size plus a margin.

**Time.** These are extrapolated linearly, on a laptop (Intel i7-14650HX, 8 DuckDB threads, NVMe SSD): passes 0 and 1
from a 1.9 GB CSV test, pass 2 from the full pion file. Use the pilot to calibrate them: passes 0 and 1 scale with the CSV
bytes, pass 2 with the hits.

| Pass | Measured rate | 1.5 TB | 2.0 TB |
|---|---|---|---|
| 0, scan | about 1.9 GB of CSV per second | about 13 min | about 18 min |
| 1, staging, per sweep | 1.3–1.9 GB of CSV per second | 13–19 min | 18–26 min |
| 2, packing and the frame check (on one core: pyarrow compresses each part on one thread) | about 2.9 µs per hit | about 79 min | about 106 min |
| Checksums (SHA-256 of the parts) | — | a few minutes | a few minutes |
| **Total, one sweep** | | **about 1.9 h** | **about 2.5 h** |

Spinning disks or network storage slow passes 0 and 1 to the read speed of the CSV.

### 2.6 Delivery

Ask the project which route to use.

**A. Hugging Face.** Upload the folder into the dataset repository the project names, at `ingest/<dataset>/`. Build a
local folder that mirrors the repository, then use the resumable uploader (check its options with
`hf upload-large-folder --help`):

```bash
mkdir -p /data/upload/ingest && mv /data/packed/pion_hits_10x /data/upload/ingest/
hf upload-large-folder <owner>/<dataset-repo> /data/upload --repo-type dataset
```

- **File limits.** Hugging Face recommends under 200 GB per file (the parts are about 10 GB) and under 100,000 files per
  repository.
- **Storage.** A Free account holds 100 GB of private storage in total, across all its repositories; public storage is
  best-effort. One 1.5 TB table packs to about 101 GB, at the 100 GB limit (about 95 GB if the two time columns went
  too), so the project decides the account, the visibility or the plan.

**B. Copy to the server.** Copy the folder into the server's ingest folder unchanged, with the manifest last. The
dashboard reads a folder only once every part the manifest lists is present, but this order is safe in any case:

```bash
rsync -a --partial --exclude _manifest.json /data/packed/pion_hits_10x/ server:/srv/dashboard/ingest/pion_hits_10x/
rsync -a /data/packed/pion_hits_10x/_manifest.json server:/srv/dashboard/ingest/pion_hits_10x/
```

**C. Today's dashboard, until it reads dataset folders.**
1. Run with `--all-columns --shard-gb 0`.
2. Copy the single part into the ingest folder as `<dataset>.parquet`. The dashboard names an experiment after the file
   name, so `part-00000` would become the name.
3. Keep the manifest beside the copy as a record.

Expect one file of about 158–211 GB. Hugging Face's sync then fetches it in one piece with no resume, and at 2.0 TB of CSV
it exceeds the 200 GB per file that Hugging Face recommends.

---

## 3. Executable Script

`pack_hits.py`, version 1.3, complete and self-contained. Copy it into a file named `pack_hits.py` and run it as shown in
section 2.4. This is exactly the file the tests in section 4 ran.

```python
#!/usr/bin/env python3
"""pack_hits.py: package two-shower calorimeter hit CSVs (the 99-column `hits_all_models` layout) as sorted,
typed, compressed Parquet shards, ready for calosrv's ingest folder and for Hugging Face.

    python pack_hits.py convert --input 'run_*.csv' --out OUT_ROOT --dataset pion_hits_10x --work WORK_DIR \\
                                [--memory-gb 16] [--threads 8] [--bucket-events 4000] [--open-files 100] \\
                                [--shard-gb 10] [--event-offset-per-file N] [--all-columns]
    python pack_hits.py verify OUT_ROOT/pion_hits_10x [--full-order]

convert reads the data three times:
  0. Scan. DuckDB reads only `event_number` from every CSV file: rows and event range per file, and a refusal when an
     event number occurs in more than one file (distinct events would be merged; --event-offset-per-file N renumbers
     file k's events by k * N to keep them apart).
  1. Staging. DuckDB streams the CSV files with pinned column types, casts every float column except `energy` to
     float32 after normalising -0.0 to +0.0 (`x + 0.0`), turns NaN into NULL in the columns where an undefined value is
     legitimate, computes the derivability checks of the columns it will drop, and writes the rows into event-range
     buckets (Parquet, ZSTD 1) under WORK_DIR. One sweep over the CSVs writes at most --open-files buckets: beyond its
     open-file limit DuckDB 1.5.5 splits every bucket into many small files, so more buckets take more sweeps.
  2. Packing. pyarrow reads one bucket at a time in event order, verifies the checks, rebuilds the six per-shower frame
     columns (x/y/z_trans, x/y/z_local) from x, y, z, energy and the shower's angles in a DuckDB query and compares them
     with the stored columns (refusing above 0.01 mm), drops the six derivable columns, the six frame columns and the
     18 energy-weighted attention maps (unless --all-columns: then no frame check and all 99 columns are kept), sorts
     by (event_number, particle_origin, z, cellID), and appends to the current shard with the per-column encodings below at ZSTD level 9 and 1,048,576-row
     groups. A new shard starts once the current one exceeds --shard-gb (0 = one file); shards hold whole events.
  Each bucket is deleted once packed. The row counts of the three passes must agree. Then it writes
  OUT_ROOT/DATASET/_manifest.json (schema, sort key, rules, rows, events, event range and SHA-256 of every part, rows
  and events of every input) and deletes WORK_DIR.

verify re-reads a packaged dataset and checks schema, counts, event ranges, sort order, signed zeros, non-finite
values and checksums. It exits non-zero on any failure.

Tested with Python 3.11, duckdb 1.5.5, pyarrow 23.0.1, numpy 2.4.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import glob
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

TOOL_VERSION = "1.3"
ROW_GROUP_ROWS = 1 << 20
STAGING_ROW_GROUP_ROWS = 1 << 14     # small staging row groups keep DuckDB's open bucket writers small in memory
SORT_KEY = ("event_number", "particle_origin", "z", "cellID")
INT32_MIN, INT32_MAX = -(1 << 31), (1 << 31) - 1
FRAME_TOLERANCE_MM = 0.01            # the tolerance of calosrv's own frame checks

# ------------------------------------------------------------------ schema --
MODELS, FRAMES = ("angle", "energy", "segmentation"), ("absolute", "local", "trans")
FIELDS = ("pred", "true", "gradcam", "gradcam_energy", "shapcam", "shapcam_energy")


def input_columns() -> list[str]:
    """The 99 input columns, in the CSV's order."""
    cols = ["event_number", "overlap", "cellID"]
    for suffix in ("", "_local", "_trans"):
        cols += [f"{a}{suffix}" for a in "xyz"]
    cols += ["energy", "particle_origin", "earliest_contribution_time_A", "earliest_contribution_time_B",
             "incoming_momentum_A", "incoming_momentum_B", "incoming_momentum_bin_A", "incoming_momentum_bin_B",
             "incoming_theta_A", "incoming_theta_B", "incoming_phi_A", "incoming_phi_B"]
    for suffix in ("", "_trans", "_local"):
        for shower in "AB":
            cols += [f"centroid_{shower}_{a}{suffix}" for a in "xyz"]
        cols.append(f"centroid_AB_distance{suffix}")
    for m in MODELS:
        for f in FRAMES:
            cols += [f"{m}_{f}_{k}" for k in FIELDS]
    return cols


INPUT = input_columns()
assert len(INPUT) == 99
INTEGER_IN = {"event_number": "BIGINT", "overlap": "INTEGER", "cellID": "BIGINT",
              "incoming_momentum_bin_A": "INTEGER", "incoming_momentum_bin_B": "INTEGER"}
TEXT_IN = {"particle_origin"}
FLOATS = [c for c in INPUT if c not in INTEGER_IN and c not in TEXT_IN]   # 93, energy included
#: Undefined (NULL) is legitimate only here: no shower-A centroid in events where shower A deposited nothing.
NULLABLE = {c for c in INPUT if c.startswith("centroid_A_") or c.startswith("centroid_AB_distance")}
#: Exactly derivable, so dropped: the local/trans truths repeat the absolute ones; the bins are floor(momentum).
DERIVED = {
    "angle_local_true": "angle_absolute_true", "angle_trans_true": "angle_absolute_true",
    "energy_local_true": "energy_absolute_true", "energy_trans_true": "energy_absolute_true",
    "incoming_momentum_bin_A": "floor(incoming_momentum_A)", "incoming_momentum_bin_B": "floor(incoming_momentum_B)",
}
#: Not carried, by the project's decision (2026-11-28): the networks' attention maps times their own voxel energy,
#: normalised to a peak of 1 per shower or event. The dashboard never reads them (it computes its energy-weighted channels
#: from the raw maps and the hit energy), and they cannot be rebuilt from the kept columns (voxel membership is not stored).
NOT_CARRIED = [c for c in INPUT if c.endswith("_gradcam_energy") or c.endswith("_shapcam_energy")]
assert len(NOT_CARRIED) == 18
NOT_CARRIED_REASON = ("project decision 2026-11-28: not read by the dashboard, which computes its energy-weighted "
                      "channels from the raw maps and the hit energy; not rebuildable from the kept columns")

#: Rebuilt by calosrv at ingest, so dropped (decision of the project lead, 2026-11-28): the per-shower translated and
#: local coordinates. pass 2 checks the rebuild against the stored columns, bucket by bucket (rebuild_sql below).
FRAME_COLUMNS = ("x_trans", "y_trans", "z_trans", "x_local", "y_local", "z_local")
REBUILD_RULE = ("P0 = energy-weighted (x, y) centroid of the shower's first populated layer, at that layer's z; 'A+B' rows "
                "count for both showers and sit at the origin; trans = (x, y, z) - P0 of the row's shower; "
                "local = R(theta, phi) applied to trans, calosrv's verify.py convention")


def rebuild_sql(relation: str, key: str = "rn") -> str:
    """SELECT key, x_trans ... z_local (REAL) for every row of ``relation``, which must expose ``key``, event_number,
    particle_origin, x, y, z, energy, incoming_theta_A/B and incoming_phi_A/B.

    P0 of a shower: the energy-weighted (x, y) centroid of its first populated layer (z0 = min z over its rows), at z0.
    Rows defining shower A: particle_origin <> 'B'; shower B: <> 'A' ('A+B' rows count for both), with a finite position
    and energy > 0. The centroid is taken as xr + sum(E (x - xr)) / sum(E) with xr = min x of that layer, so a layer whose
    hits share one x gives P0x = xr exactly. trans = (x - P0x, y - P0y, z - z0) for an 'A' row with P0 of A, a 'B' row with
    P0 of B; an 'A+B' row is the origin. local = R(theta, phi) trans with the row's own shower angles:
      xl = xt cos(th) cos(ph) + yt cos(th) sin(ph) - zt sin(th);  yl = -xt sin(ph) + yt cos(ph)
      zl = xt sin(th) cos(ph) + yt sin(th) sin(ph) + zt cos(th)
    Inputs are taken at the stored precision (positions, angles REAL; energy DOUBLE); arithmetic is DOUBLE; each result
    is normalised (+ 0.0) and stored as REAL.
    """
    real = lambda c: f"CAST(CAST({c} AS REAL) AS DOUBLE)"
    usable = "isfinite(x) AND isfinite(y) AND isfinite(z) AND energy IS NOT NULL AND isfinite(energy) AND energy > 0"
    return f"""
    WITH h AS (
        SELECT {key} AS k, event_number AS ev, particle_origin AS o, {real('x')} AS x, {real('y')} AS y, {real('z')} AS z,
               CAST(energy AS DOUBLE) AS e,
               {real('incoming_theta_A')} AS tha, {real('incoming_theta_B')} AS thb,
               {real('incoming_phi_A')} AS pha, {real('incoming_phi_B')} AS phb
        FROM {relation}
    ),
    s AS (
        SELECT ev, 'a' AS sh, x, y, z, e FROM h WHERE o <> 'B' AND {usable.replace('energy', 'e')}
        UNION ALL
        SELECT ev, 'b' AS sh, x, y, z, e FROM h WHERE o <> 'A' AND {usable.replace('energy', 'e')}
    ),
    lay AS (SELECT ev, sh, min(z) AS z0 FROM s GROUP BY ev, sh),
    ref AS (SELECT s.ev, s.sh, lay.z0, min(s.x) AS xr, min(s.y) AS yr
            FROM s JOIN lay USING (ev, sh) WHERE s.z = lay.z0 GROUP BY s.ev, s.sh, lay.z0),
    p0 AS (SELECT s.ev, s.sh, ref.z0 AS pz,
                  ref.xr + sum((s.x - ref.xr) * s.e) / sum(s.e) AS px,
                  ref.yr + sum((s.y - ref.yr) * s.e) / sum(s.e) AS py
           FROM s JOIN ref USING (ev, sh) WHERE s.z = ref.z0 GROUP BY s.ev, s.sh, ref.z0, ref.xr, ref.yr),
    t AS (
        SELECT h.k, h.o,
               CASE WHEN h.o = 'A+B' THEN 0.0 ELSE h.x - p0.px END AS xt,
               CASE WHEN h.o = 'A+B' THEN 0.0 ELSE h.y - p0.py END AS yt,
               CASE WHEN h.o = 'A+B' THEN 0.0 ELSE h.z - p0.pz END AS zt,
               CASE WHEN h.o = 'A' THEN h.tha ELSE h.thb END AS th,
               CASE WHEN h.o = 'A' THEN h.pha ELSE h.phb END AS ph
        FROM h LEFT JOIN p0 ON p0.ev = h.ev AND p0.sh = CASE WHEN h.o = 'A' THEN 'a' ELSE 'b' END
    )
    SELECT k AS {key},
           CAST(xt + 0.0 AS REAL) AS x_trans, CAST(yt + 0.0 AS REAL) AS y_trans, CAST(zt + 0.0 AS REAL) AS z_trans,
           CAST(xt * cos(th) * cos(ph) + yt * cos(th) * sin(ph) - zt * sin(th) + 0.0 AS REAL) AS x_local,
           CAST(-xt * sin(ph) + yt * cos(ph) + 0.0 AS REAL) AS y_local,
           CAST(xt * sin(th) * cos(ph) + yt * sin(th) * sin(ph) + zt * cos(th) + 0.0 AS REAL) AS z_local
    FROM t
    """


def frame_check_sql() -> str:
    """Per frame column: max |difference| (DOUBLE), rows whose float32 value differs, rows over the tolerance (a NULL on
    one side only counts as over). Reads the registered table `chk` (stored columns + key rn) against its rebuild."""
    aggs = []
    for c in FRAME_COLUMNS:
        d = f"(CAST(r.{c} AS DOUBLE) - CAST(c.{c} AS DOUBLE))"
        aggs += [f"max(abs({d}))", f"count(*) FILTER (WHERE r.{c} IS DISTINCT FROM c.{c})",
                 f"count(*) FILTER (WHERE (r.{c} IS NULL) <> (c.{c} IS NULL) OR "
                 f"coalesce(abs({d}) > {FRAME_TOLERANCE_MM}, false))"]
    return f"SELECT {', '.join(aggs)} FROM chk c JOIN ({rebuild_sql('chk', 'rn')}) r ON c.rn = r.rn"


ARROW_TYPE = {"event_number": pa.int32(), "overlap": pa.int16(), "cellID": pa.int64(),
              "incoming_momentum_bin_A": pa.uint8(), "incoming_momentum_bin_B": pa.uint8(),
              "particle_origin": pa.string(), "energy": pa.float64()}


def output_columns(all_columns: bool) -> list[str]:
    """69 columns by default; all 99 (schema v1, the layout today's dashboard reads) with --all-columns."""
    return [c for c in INPUT if all_columns or (c not in DERIVED and c not in NOT_CARRIED and c not in FRAME_COLUMNS)]


def output_schema(all_columns: bool) -> pa.Schema:
    return pa.schema([pa.field(c, ARROW_TYPE.get(c, pa.float32()), nullable=True) for c in output_columns(all_columns)])


#: Best Parquet encoding per column, measured on the sorted pion reference at ZSTD 9 (float32 columns, energy float64).
#: "dict" = dictionary, "plain" = PLAIN, "bss" = BYTE_STREAM_SPLIT (float columns only: DuckDB 1.5.5 cannot read it on
#: integer columns). Columns not listed get a dictionary.
ENCODING = {
    "x": "dict", "y": "plain", "z": "dict", "x_local": "bss", "y_local": "plain", "z_local": "bss",
    "x_trans": "plain", "y_trans": "plain", "z_trans": "dict", "energy": "bss",
    "earliest_contribution_time_A": "bss", "earliest_contribution_time_B": "bss",
    "event_number": "plain", "cellID": "plain", "overlap": "dict",
    "angle_local_gradcam": "dict", "angle_local_gradcam_energy": "dict", "angle_local_shapcam_energy": "dict",
    "angle_trans_gradcam_energy": "dict", "angle_trans_shapcam_energy": "dict",
    "energy_local_gradcam_energy": "dict", "energy_local_shapcam": "dict", "energy_local_shapcam_energy": "dict",
    "energy_trans_gradcam_energy": "dict", "energy_trans_shapcam": "dict", "energy_trans_shapcam_energy": "dict",
    "segmentation_local_gradcam": "dict", "segmentation_local_gradcam_energy": "dict",
    "segmentation_local_shapcam": "dict", "segmentation_local_shapcam_energy": "dict",
    "segmentation_trans_gradcam": "dict", "segmentation_trans_shapcam": "dict",
}
DEFAULT_PLAIN = {c for c in FLOATS if c not in ENCODING}   # every other float column: PLAIN
PARQUET_NAME = {"plain": "PLAIN", "bss": "BYTE_STREAM_SPLIT"}


def encoding_of(col: str) -> str:
    return ENCODING.get(col, "plain" if col in DEFAULT_PLAIN else "dict")


def writer_options(schema: pa.Schema) -> dict:
    dict_cols, colenc = [], {}
    for f in schema:
        enc = encoding_of(f.name)
        if enc == "dict":
            dict_cols.append(f.name)
        else:
            if enc == "bss" and not pa.types.is_floating(f.type):
                raise SystemExit(f"BYTE_STREAM_SPLIT on non-float column {f.name}: DuckDB cannot read it")
            colenc[f.name] = PARQUET_NAME[enc]
    return dict(compression="zstd", compression_level=9, use_dictionary=dict_cols, column_encoding=colenc,
                write_statistics=True, version="2.6")


# ----------------------------------------------------------------- helpers --
def q(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def check_headers(files: list[Path]) -> None:
    for path in files:
        with path.open(newline="", encoding="utf-8", errors="replace") as handle:
            header = [h.strip() for h in next(csv.reader(handle), [])]
        if header != INPUT:
            missing = [c for c in INPUT if c not in header]
            extra = [c for c in header if c not in INPUT]
            raise SystemExit(f"{path}: header is not the 99-column hits_all_models layout in order "
                             f"(missing {missing[:5]}, unexpected {extra[:5]}, {len(header)} columns)")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(16 << 20):
            h.update(chunk)
    return h.hexdigest()


def csv_source(files: list[Path], with_filename: bool) -> str:
    """read_csv over every input with the 99 pinned column types (never the type sniffer)."""
    types = ", ".join(f"{q(c)}: {q(INTEGER_IN.get(c, 'VARCHAR' if c in TEXT_IN else 'DOUBLE'))}" for c in INPUT)
    paths = "[" + ", ".join(q(f) for f in files) + "]"
    return (f"read_csv({paths}, header = true, auto_detect = false, delim = ',', quote = '\"', nullstr = '', "
            f"columns = {{{types}}}{', filename = true' if with_filename else ''})")


def event_expr(files: list[Path], offset_per_file: int) -> str:
    """The output event number: the input's, plus k * offset_per_file for the k-th input file (k from 0)."""
    if not offset_per_file:
        return "event_number"
    paths = "[" + ", ".join(q(f) for f in files) + "]"
    return f"(event_number + (list_position({paths}, filename) - 1) * {int(offset_per_file)})"


# ----------------------------------------------------------------- convert --
def scan_events(con: duckdb.DuckDBPyConnection, files: list[Path], offset_per_file: int, bucket_events: int) -> dict:
    """Pass 0: rows, events and event range per input file; refuse missing and shared event numbers."""
    con.execute(f"CREATE TEMP TABLE ev AS SELECT filename, {event_expr(files, offset_per_file)} AS event, "
                f"count(*) AS n FROM {csv_source(files, True)} GROUP BY ALL")
    missing = con.execute("SELECT coalesce(sum(n), 0) FROM ev WHERE event IS NULL").fetchone()[0]
    if missing:
        raise SystemExit(f"{missing:,} row(s) have an empty event_number")
    n_shared = con.execute("SELECT count(*) FROM (SELECT event FROM ev GROUP BY event HAVING count(*) > 1)").fetchone()[0]
    if n_shared:
        examples = con.execute("SELECT event, list(filename ORDER BY filename) FROM ev GROUP BY event "
                               "HAVING count(*) > 1 ORDER BY event LIMIT 3").fetchall()
        shown = "; ".join(f"event {e} in {', '.join(Path(f).name for f in fs)}" for e, fs in examples)
        raise SystemExit(f"{n_shared:,} event number(s) occur in more than one input file ({shown}). Their rows would be "
                         "merged into one event. Renumber the events so that every file has its own numbers, or pass "
                         "--event-offset-per-file N with N above the largest event number of any file.")
    lo, hi = con.execute("SELECT min(event), max(event) FROM ev").fetchone()
    if lo < INT32_MIN or hi > INT32_MAX:
        raise SystemExit(f"event numbers {lo}..{hi} do not fit in int32; use a smaller --event-offset-per-file")
    per_file = {f: dict(rows=int(n), events=int(e), event_min=int(a), event_max=int(b)) for f, n, e, a, b in con.execute(
        "SELECT filename, sum(n), count(*), min(event), max(event) FROM ev GROUP BY filename").fetchall()}
    # DuckDB's integer division truncates toward zero; pass 1 computes the bucket with the same operator.
    buckets = [b for (b,) in con.execute(f"SELECT DISTINCT event // {int(bucket_events)} AS b FROM ev ORDER BY b").fetchall()]
    rows, events = con.execute("SELECT sum(n), count(DISTINCT event) FROM ev").fetchone()
    con.execute("DROP TABLE ev")
    return dict(rows=int(rows), events=int(events), event_min=int(lo), event_max=int(hi), buckets=buckets,
                per_file=per_file)


def pass1_sql(files: list[Path], bucket_events: int, offset_per_file: int) -> str:
    event = event_expr(files, offset_per_file)
    sel = [f"CAST({event} AS INTEGER) AS event_number", "CAST(overlap AS SMALLINT) AS overlap",
           "CAST(cellID AS BIGINT) AS cellID", "particle_origin",
           "CAST(incoming_momentum_bin_A AS UTINYINT) AS incoming_momentum_bin_A",
           "CAST(incoming_momentum_bin_B AS UTINYINT) AS incoming_momentum_bin_B"]
    for c in FLOATS:
        target = "DOUBLE" if c == "energy" else "FLOAT"
        value = f"CAST({ident(c)} + 0.0 AS {target})"          # -0.0 + 0.0 = +0.0 (IEEE 754)
        if c in NULLABLE:
            value = f"CASE WHEN isnan({ident(c)}) THEN NULL ELSE {value} END"
        sel.append(f"{value} AS {ident(c)}")
    # Derivability, judged at the stored (float32) precision, so the drop is exact for what is kept.
    sel += [
        "(incoming_momentum_bin_A IS NOT DISTINCT FROM CAST(floor(CAST(incoming_momentum_A AS FLOAT)) AS INTEGER)) AS _ok_bin_a",
        "(incoming_momentum_bin_B IS NOT DISTINCT FROM CAST(floor(CAST(incoming_momentum_B AS FLOAT)) AS INTEGER)) AS _ok_bin_b",
        " AND ".join(f"(CAST({ident(c)} AS FLOAT) IS NOT DISTINCT FROM CAST({ident(src)} AS FLOAT))"
                     for c, src in DERIVED.items() if not src.startswith("floor")) + " AS _ok_truth",
        f"CAST({event} // {int(bucket_events)} AS INTEGER) AS _bucket",
    ]
    return f"SELECT {', '.join(sel)} FROM {csv_source(files, bool(offset_per_file))}"


def convert(a: argparse.Namespace) -> int:
    files = sorted({Path(p).resolve() for pattern in a.input for p in glob.glob(pattern)})
    if not files:
        raise SystemExit(f"no input files match {a.input}")
    check_headers(files)
    out = Path(a.out).resolve() / a.dataset
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} exists and is not empty")
    created = not out.exists()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(a.work).resolve() / f"{a.dataset}.work"
    shutil.rmtree(work, ignore_errors=True)
    (work / "duckdb_tmp").mkdir(parents=True)
    try:
        return _convert(a, files, out, work)
    except BaseException:              # a refusal or an error leaves neither staging nor a partial dataset behind
        shutil.rmtree(work, ignore_errors=True)
        if created:
            shutil.rmtree(out, ignore_errors=True)
        else:                          # the folder was empty when we started: remove only what we wrote
            for child in out.iterdir():
                child.unlink()
        raise


def _convert(a: argparse.Namespace, files: list[Path], out: Path, work: Path) -> int:
    t0 = time.time()
    con = duckdb.connect()
    con.execute(f"SET memory_limit = '{int(a.memory_gb)}GB'")
    con.execute(f"SET threads = {int(a.threads)}")
    con.execute(f"SET temp_directory = {q(work / 'duckdb_tmp')}")
    con.execute("SET preserve_insertion_order = false")
    con.execute(f"SET partitioned_write_max_open_files = {int(a.open_files)}")

    log(f"pass 0: scanning event numbers in {len(files)} CSV file(s), {sum(f.stat().st_size for f in files) / 1e9:.2f} GB")
    scan = scan_events(con, files, a.event_offset_per_file, a.bucket_events)
    buckets = scan["buckets"]
    sweeps = [buckets[i:i + a.open_files] for i in range(0, len(buckets), a.open_files)]
    log(f"pass 0 done at {time.time() - t0:.0f} s: {scan['rows']:,} rows, {scan['events']:,} events "
        f"({scan['event_min']}..{scan['event_max']}), {len(buckets)} bucket(s) in {len(sweeps)} sweep(s)")

    base = pass1_sql(files, a.bucket_events, a.event_offset_per_file)
    staged = 0
    for k, group in enumerate(sweeps):
        sql = base if len(sweeps) == 1 else f"SELECT * FROM ({base}) WHERE _bucket BETWEEN {group[0]} AND {group[-1]}"
        staged += con.execute(f"COPY ({sql}) TO {q(work / f'sweep_{k:03d}')} (FORMAT parquet, PARTITION_BY (_bucket), "
                              f"COMPRESSION zstd, COMPRESSION_LEVEL 1, ROW_GROUP_SIZE {STAGING_ROW_GROUP_ROWS})").fetchone()[0]
        log(f"pass 1 sweep {k + 1}/{len(sweeps)} done at {time.time() - t0:.0f} s")
    con.close()
    if staged != scan["rows"]:
        raise SystemExit(f"pass 1 staged {staged:,} rows, pass 0 counted {scan['rows']:,}")
    bucket_dirs = sorted((int(d.name.split("=", 1)[1]), d) for s in work.glob("sweep_*") for d in s.iterdir()
                         if d.name.startswith("_bucket="))
    split = sum(1 for _, d in bucket_dirs if len(list(d.glob("*.parquet"))) > 1)
    if split:
        log(f"note: {split} bucket(s) were written as several files (DuckDB's open-file limit); correct, but slower")

    schema = output_schema(a.all_columns)
    options = writer_options(schema)
    limit = int(a.shard_gb * 1e9) if a.shard_gb > 0 else None
    parts, writer, current, rows_in_part, ev_lo, ev_hi = [], None, None, 0, None, None
    total_rows = 0
    events: set[int] = set()
    carry: pa.Table | None = None      # rows short of a full row group, written with the next bucket
    check_con = None
    check = {c: {"max_abs_mm": 0.0, "float32_differs": 0, "rows_over_tolerance": 0} for c in FRAME_COLUMNS}
    if not a.all_columns:
        check_con = duckdb.connect()
        check_con.execute("SET memory_limit = '4GB'")
        check_con.execute(f"SET threads = {int(a.threads)}")
        check_con.execute(f"SET temp_directory = {q(work / 'duckdb_tmp')}")
        check_con.execute("SET preserve_insertion_order = false")
        check_sql = frame_check_sql()
        check_inputs = ["event_number", "particle_origin", "x", "y", "z", "energy", "incoming_theta_A", "incoming_theta_B",
                        "incoming_phi_A", "incoming_phi_B", *FRAME_COLUMNS]

    def close_part() -> None:
        nonlocal writer, current, rows_in_part, ev_lo, ev_hi, carry
        if writer is None:
            return
        if carry is not None and carry.num_rows:
            writer.write_table(carry, row_group_size=ROW_GROUP_ROWS)
        carry = None
        writer.close()
        parts.append({"file": current.name, "rows": rows_in_part, "event_min": ev_lo, "event_max": ev_hi,
                      "bytes": current.stat().st_size})
        log(f"  wrote {current.name}: {rows_in_part:,} rows, events {ev_lo}-{ev_hi}, {current.stat().st_size / 1e9:.3f} GB")
        writer, current, rows_in_part, ev_lo, ev_hi = None, None, 0, None, None

    for _, bucket_dir in bucket_dirs:
        tbl = pq.read_table(bucket_dir)
        if not a.all_columns:
            bad = {k: int(pc.sum(pc.invert(tbl[k])).as_py() or 0) for k in ("_ok_bin_a", "_ok_bin_b", "_ok_truth")}
            if any(bad.values()):
                raise SystemExit(f"{bucket_dir.name}: derivable columns differ from their rule in {bad} row(s); they are "
                                 "not exactly derivable here. Re-run with --all-columns (99 columns).")
        if check_con is not None:
            chk = tbl.select(check_inputs).append_column("rn", pa.array(np.arange(tbl.num_rows, dtype=np.int64)))
            check_con.register("chk", chk)
            r = check_con.execute(check_sql).fetchone()
            check_con.unregister("chk")
            del chk
            for i, c in enumerate(FRAME_COLUMNS):
                m, differs, over = r[3 * i:3 * i + 3]
                check[c]["max_abs_mm"] = max(check[c]["max_abs_mm"], float(m or 0.0))
                check[c]["float32_differs"] += int(differs)
                check[c]["rows_over_tolerance"] += int(over)
            over_rows = {c: v["rows_over_tolerance"] for c, v in check.items() if v["rows_over_tolerance"]}
            if over_rows:
                worst = {c: check[c]["max_abs_mm"] for c in over_rows}
                raise SystemExit(f"{bucket_dir.name}: the rebuilt frame columns differ from the stored ones by more than "
                                 f"{FRAME_TOLERANCE_MM} mm in {over_rows} row(s) (max |difference| in mm so far: {worst}); "
                                 "calosrv could not rebuild them from the kept columns. Re-run with --all-columns "
                                 "(99 columns).")
        tbl = tbl.select(schema.names)
        tbl = tbl.sort_by([(c, "ascending") for c in SORT_KEY])
        tbl = tbl.cast(schema)
        if writer is None:
            current = out / f"part-{len(parts):05d}.parquet"
            writer = pq.ParquetWriter(current.as_posix(), schema, **options)
        ev = tbl["event_number"]
        # Whole row groups only; the remainder waits for the next bucket (or the part's end), so every row group but
        # the last of a part holds ROW_GROUP_ROWS rows. Buckets hold whole events, so parts always end on an event.
        block = pa.concat_tables([carry, tbl]) if carry is not None and carry.num_rows else tbl
        full = (block.num_rows // ROW_GROUP_ROWS) * ROW_GROUP_ROWS
        if full:
            writer.write_table(block.slice(0, full), row_group_size=ROW_GROUP_ROWS)
        carry = block.slice(full)
        lo, hi = pc.min(ev).as_py(), pc.max(ev).as_py()
        ev_lo = lo if ev_lo is None else min(ev_lo, lo)
        ev_hi = hi if ev_hi is None else max(ev_hi, hi)
        events.update(np.unique(ev.to_numpy()).tolist())
        rows_in_part += tbl.num_rows
        total_rows += tbl.num_rows
        del tbl, block
        shutil.rmtree(bucket_dir)      # staging shrinks as the output grows, so the peak disk use stays near staging
        if limit is not None and current.stat().st_size >= limit:
            close_part()
    close_part()
    if check_con is not None:
        check_con.close()
    shutil.rmtree(work, ignore_errors=True)
    if total_rows != scan["rows"] or len(events) != scan["events"]:
        raise SystemExit(f"pass 2 wrote {total_rows:,} rows / {len(events):,} events, "
                         f"pass 0 counted {scan['rows']:,} / {scan['events']:,}")

    log("checksums ...")
    for p in parts:
        p["sha256"] = sha256(out / p["file"])
    manifest = {
        "schema": "hits_all_models", "schema_version": 1 if a.all_columns else 2,
        "columns": [{"name": f.name, "type": str(f.type), "encoding": encoding_of(f.name)} for f in schema],
        "dropped_derivable": {} if a.all_columns else {c: f"= {src}" for c, src in DERIVED.items()},
        "rebuilt_at_ingest": [] if a.all_columns else list(FRAME_COLUMNS),
        "rebuild_rule": REBUILD_RULE,
        "rebuild_check": {} if a.all_columns else {"tolerance_mm": FRAME_TOLERANCE_MM, "columns": check},
        "not_carried": [] if a.all_columns else NOT_CARRIED,
        "not_carried_reason": "" if a.all_columns else NOT_CARRIED_REASON,
        "derivation_rules_checked_at": "float32 precision of the stored columns; 0 exceptions",
        "sort_key": list(SORT_KEY), "zero_sign": "-0.0 normalised to +0.0 in every float column",
        "nan_as_null": sorted(NULLABLE), "compression": "zstd level 9", "row_group_rows": ROW_GROUP_ROWS,
        "rows": total_rows, "events": len(events), "parts": parts,
        "rows_checked": "CSV rows (pass 0) = staged rows (pass 1) = written rows (pass 2)",
        "event_offset_per_file": int(a.event_offset_per_file),
        "inputs": [{"file": f.name, "bytes": f.stat().st_size, **scan["per_file"][str(f)],
                    "event_offset": i * int(a.event_offset_per_file)} for i, f in enumerate(files)],
        "staging": {"bucket_events": int(a.bucket_events), "buckets": len(buckets), "sweeps": len(sweeps)},
        "tool": {"name": "pack_hits.py", "version": TOOL_VERSION, "duckdb": duckdb.__version__,
                 "pyarrow": pa.__version__, "python": sys.version.split()[0]},
        "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    (out / "_manifest.json").write_text(json.dumps(manifest, indent=1))
    size = sum(p["bytes"] for p in parts)
    log(f"done in {time.time() - t0:.0f} s: {total_rows:,} rows, {len(events):,} events, {len(parts)} part(s), "
        f"{size / 1e9:.3f} GB ({size / max(total_rows, 1):.2f} B/hit)")
    return 0


# ------------------------------------------------------------------ verify --
def verify(a: argparse.Namespace) -> int:
    root = Path(a.dataset_dir).resolve()
    man = json.loads((root / "_manifest.json").read_text())
    want = output_schema(man["schema_version"] == 1)
    failures: list[str] = []

    def fail(msg: str) -> None:
        failures.append(msg)
        log(f"FAIL {msg}")

    rows, prev_hi = 0, None
    for p in man["parts"]:
        path = root / p["file"]
        meta = pq.ParquetFile(path)
        got = meta.schema_arrow
        if [(f.name, f.type) for f in got] != [(f.name, f.type) for f in want]:
            fail(f"{p['file']}: schema differs from the expected {len(want)} columns")
        if meta.metadata.num_rows != p["rows"]:
            fail(f"{p['file']}: {meta.metadata.num_rows} rows, manifest says {p['rows']}")
        rows += meta.metadata.num_rows
        ev_idx = got.get_field_index("event_number")
        for g in range(meta.metadata.num_row_groups):
            st = meta.metadata.row_group(g).column(ev_idx).statistics
            if prev_hi is not None and st.min < prev_hi:
                fail(f"{p['file']} row group {g}: event_number {st.min} < previous maximum {prev_hi}")
            prev_hi = st.max
        groups = range(meta.metadata.num_row_groups) if a.full_order else sorted({0, meta.metadata.num_row_groups - 1})
        for g in groups:
            t = meta.read_row_group(g, columns=list(SORT_KEY))
            keys = [t[c].to_numpy(zero_copy_only=False) for c in SORT_KEY]
            order = np.lexsort(keys[::-1])
            if not np.array_equal(order, np.arange(len(order))):
                fail(f"{p['file']} row group {g}: rows are not sorted by {SORT_KEY}")
        if sha256(path) != p["sha256"]:
            fail(f"{p['file']}: SHA-256 differs from the manifest")
    if rows != man["rows"]:
        fail(f"{rows} rows in the parts, manifest says {man['rows']}")
    if "inputs" in man and all("rows" in i for i in man["inputs"]) and sum(i["rows"] for i in man["inputs"]) != man["rows"]:
        fail(f"the inputs hold {sum(i['rows'] for i in man['inputs'])} rows, the parts {man['rows']}")

    con = duckdb.connect()
    rel = "read_parquet([" + ", ".join(q(root / p["file"]) for p in man["parts"]) + "])"
    floats = [f.name for f in want if pa.types.is_floating(f.type)]
    aggs = ["count(*)", "count(DISTINCT event_number)",
            "count(*) FILTER (WHERE particle_origin NOT IN ('A', 'B', 'A+B') OR particle_origin IS NULL)"]
    aggs += [f"count(*) FILTER (WHERE {ident(c)} = 0 AND signbit({ident(c)}))" for c in floats]
    aggs += [f"count(*) FILTER (WHERE NOT isfinite({ident(c)}))" for c in floats]
    aggs += [f"count(*) FILTER (WHERE {ident(c)} IS NULL)" for c in floats if c not in NULLABLE]
    r = con.execute(f"SELECT {', '.join(aggs)} FROM {rel}").fetchone()
    n, n_ev, bad_origin = r[0], r[1], r[2]
    k = len(floats)
    negzero = {c: v for c, v in zip(floats, r[3:3 + k]) if v}
    nonfinite = {c: v for c, v in zip(floats, r[3 + k:3 + 2 * k]) if v}
    nulls = {c: v for c, v in zip([c for c in floats if c not in NULLABLE], r[3 + 2 * k:]) if v}
    if n != man["rows"] or n_ev != man["events"]:
        fail(f"scan: {n} rows / {n_ev} events, manifest says {man['rows']} / {man['events']}")
    if bad_origin:
        fail(f"{bad_origin} rows with particle_origin outside A, B, A+B")
    if negzero:
        fail(f"negative zeros left: {negzero}")
    if nonfinite:
        fail(f"non-finite values: {nonfinite}")
    if nulls:
        fail(f"NULL in columns that must be defined: {nulls}")
    log(f"verified {len(man['parts'])} part(s), {n:,} rows, {n_ev:,} events: "
        f"{'OK' if not failures else str(len(failures)) + ' failure(s)'}")
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("convert", help="CSV -> sorted, typed Parquet shards")
    c.add_argument("--input", nargs="+", required=True, help="CSV paths or glob patterns (quote the globs)")
    c.add_argument("--out", required=True, help="output root; the dataset is written to OUT/DATASET/")
    c.add_argument("--dataset", required=True, help="dataset folder name, e.g. pion_hits_10x")
    c.add_argument("--work", required=True, help="scratch folder for the staged buckets (about 0.32 x the CSV size)")
    c.add_argument("--memory-gb", type=int, default=16, help="DuckDB memory limit for passes 0 and 1")
    c.add_argument("--threads", type=int, default=8)
    c.add_argument("--bucket-events", type=int, default=4000,
                   help="events per bucket; pass-2 memory grows with the hits per bucket")
    c.add_argument("--open-files", type=int, default=100,
                   help="buckets written per sweep over the CSVs (DuckDB's default open-file limit); "
                        "more buckets take more sweeps, each re-reading the CSVs")
    c.add_argument("--shard-gb", type=float, default=10.0, help="start a new part above this size; 0 = one file")
    c.add_argument("--event-offset-per-file", type=int, default=0,
                   help="add k * N to the event numbers of the k-th input file (sorted by path), to separate files "
                        "whose event numbers repeat; 0 = keep the numbers")
    c.add_argument("--all-columns", action="store_true",
                   help="write all 99 input columns (schema v1, the layout today's dashboard reads) instead of the "
                        "69-column layout")
    v = sub.add_parser("verify", help="check a packaged dataset")
    v.add_argument("dataset_dir")
    v.add_argument("--full-order", action="store_true", help="check the sort order in every row group")
    a = ap.parse_args()
    if a.cmd == "convert" and (a.open_files < 1 or a.bucket_events < 1 or a.event_offset_per_file < 0):
        ap.error("--open-files and --bucket-events must be positive, --event-offset-per-file not negative")
    return convert(a) if a.cmd == "convert" else verify(a)


if __name__ == "__main__":
    raise SystemExit(main())
```

---

## 4. Data Integrity Checklist

**Checked automatically by `convert`, on every run:**
- [x] Every CSV header holds the 99 names in order (before any data are read).
- [x] No row has an empty `event_number`, and no event number occurs in more than one input file (pass 0, before the long
  passes).
- [x] The output event numbers fit in int32.
- [x] The six dropped columns follow their rules on every row, at the stored float32 precision. Otherwise the run stops
  and nothing is dropped.
- [x] The six frame columns rebuild within 0.01 mm on every row, by the rule the dashboard uses. Otherwise the run stops.
- [x] Rows counted in the CSV (pass 0) = rows staged (pass 1) = rows written (pass 2), and the events agree.
- [x] Any refusal or error removes the staging and the partial output.

**Checked by `verify`.** Run it after every `convert`, and again wherever the folder lands.
- [x] **Every part:**
  - the 69 (or 99) columns, with the expected types;
  - its rows equal the manifest's;
  - event ranges increase across row groups and parts;
  - its rows are in key order: the first and last row group of every part are checked, every row group with
    `--full-order`;
  - its SHA-256 equals the manifest's.
- [x] **The whole dataset:**
  - rows and events equal the manifest's, and the inputs' rows equal the parts' rows;
  - `particle_origin` holds only `A`, `B` and `A+B`;
  - no −0.0 is left, and no NaN or ±Inf;
  - no empty value outside the undefined-centroid columns.
- `verify` exits 0 only when every check passes.

**Before delivering:**
- [ ] The pilot and its `verify --full-order` passed.
- [ ] The bytes per hit are roughly 59–70 (95 with `--all-columns`). If not, check the input types and the sort.
- [ ] `verify` passed on the full table.
- [ ] The manifest travels with the parts, and nothing was renamed (route C excepted, where the single part is renamed).
- [ ] Every table was packed with the same tool and library versions. The manifest records them.

**Optional spot check against your own CSV**, on the pilot. It joins the CSV with the packaged parts and should print 0
mismatches. Run it from the folder that holds `pack_hits.py`:

```python
import importlib.util, json, sys
from pathlib import Path
import duckdb
spec = importlib.util.spec_from_file_location("ph", "pack_hits.py"); ph = importlib.util.module_from_spec(spec); spec.loader.exec_module(ph)
csvs, ds = [Path(sys.argv[1]).resolve()], Path(sys.argv[2])          # usage: python spot_check.py run_000.csv /data/pilot/pilot
man = json.loads((ds / "_manifest.json").read_text())
con = duckdb.connect()
con.execute(f"CREATE VIEW s AS SELECT * FROM {ph.csv_source(csvs, False)}")
con.execute("CREATE VIEW p AS SELECT * FROM read_parquet([" + ", ".join(ph.q(ds / x['file']) for x in man['parts']) + "])")
checks = []
for c in [x["name"] for x in man["columns"]]:
    if c in ph.FLOATS:
        want = f"CAST(s.{ph.ident(c)} + 0.0 AS {'DOUBLE' if c == 'energy' else 'FLOAT'})"
        if c in ph.NULLABLE:
            want = f"CASE WHEN isnan(s.{ph.ident(c)}) THEN NULL ELSE {want} END"
        checks.append(f"count(*) FILTER (WHERE NOT ({want} IS NOT DISTINCT FROM p.{ph.ident(c)}))")
    else:
        checks.append(f"count(*) FILTER (WHERE NOT (s.{ph.ident(c)} IS NOT DISTINCT FROM p.{ph.ident(c)}))")
n, bad = con.execute(f"SELECT count(*), {' + '.join(checks)} FROM s JOIN p USING (event_number, cellID, particle_origin)").fetchone()
print(f"{n:,} of {con.execute('SELECT count(*) FROM s').fetchone()[0]:,} rows joined; mismatches over {len(checks)} columns: {bad}")
```

This spot check assumes `--event-offset-per-file` was not used.

**What the script was tested on (2026-11-28).**
- **Version 1.1** kept the 18 maps and the frame coordinates; **version 1.2** the frame coordinates.
- **Versions 1.2 and 1.3** changed only which columns are written and added the frame check, so the earlier rows still
  describe the code they did not touch.

| Test | Result |
|---|---|
| v1.3, default layout (69 columns), 800 pion events (842,227 hits) in two CSV files | 60.66 bytes per hit, `verify --full-order` passed; 0 mismatches over every kept column and the six derivable ones; frame coordinates rebuilt from the packaged parts within 0.47 µm of the source's; byte-identical between 1 and 10 sweeps |
| v1.3, one frame value moved by 1 mm | refused, naming the column and the row count; nothing left behind |
| v1.3, the whole pion file | 60.45 bytes per hit (1.286 GB), 73 s; largest rebuilt-frame difference 0.92 µm, 0 rows over 0.01 mm |
| v1.3, `--all-columns --shard-gb 0` (99 columns) | 95.70 bytes per hit, `verify --full-order` passed |
| The dashboard with rebuilt frame coordinates | see section 1.2 |
| v1.2, default layout (75 columns), 800 pion events (842,227 hits) in two CSV files | 71.07 bytes per hit, `verify --full-order` passed, 0 mismatches over 152 checks (every kept column, and the six dropped derivable columns re-derived); output byte-identical between 1 and 10 sweeps |
| v1.2, the whole pion file | 70.86 bytes per hit (1.508 GB), 64 s |
| v1.2, `--all-columns --shard-gb 0` (99 columns) | 95.70 bytes per hit, 0 mismatches over 192 checks; ingested by today's unmodified dashboard (ok, 6.0 s, no warnings) |
| v1.1 inputs | 2,000 pion events (2,101,063 hits) as three CSV files whose event ranges overlap but share no number, plus a fourth file reusing 150 of the first file's event numbers |
| v1.1, defaults (93 columns) | 95.27 bytes per hit, 8 s, peak memory 1.6 GB, `verify --full-order` passed |
| Forced to 2 or 3 sweeps; buckets of 1,000 to 100,000 events | output byte-identical to the default run |
| Event numbers shared between files | refused in pass 0 within a second, naming the files; nothing left behind |
| The same files with `--event-offset-per-file 100000` | passed; the manifest gives each file's offset and range |
| Values against the source CSV | every row joined one to one; 0 mismatches over 188 checks: every kept float column by value and by sign of zero, the integer and text columns, and the six dropped columns re-derived from the kept ones |
| Negative zeros | 1,443,177 in the source's kept float values; 0 in the output |
| v1.1, 99 columns in one file | 95.34 bytes per hit; ingested by today's unmodified dashboard (ok, 12.7 s, no warnings) |
| Several parts (`--shard-gb 0.05`) | 2 parts of whole events, every row group but each part's last at 1,048,576 rows, 0 mismatches |

**Display integrity.** The project's checklist for every tool asks about axes, uncertainty, colour scales and standalone
running.
- **Axes, uncertainty and colour scales.** Apart from the frame coordinates the dashboard rebuilds (within 0.92 µm,
  section 1.2), the packaging changes no stored value beyond the float32 rounding the dashboard already applies. The
  dashboard computes all three from those values.
- **Sorting** changes the order in which the dashboard sums floating-point numbers. That moves some of its results at
  round-off level, and in a full-file test it flipped one threshold-based mark. The dashboard team's report covers this.
- **Standalone execution.** One file, no network. It exits 0 on success and non-zero with a message on any refusal, and
  leaves no partial output.
