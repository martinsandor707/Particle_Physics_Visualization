# calosrv changes for the packaged 10× hit data

This report lists every change calosrv needs once the 10× tables arrive in `ingest/` in the format of
[parquet_packaging_10x.md](parquet_packaging_10x.md), which defines the files. The measurements behind both reports are in
`data/dev/design/storage-10x/final-report.md`; the result files are under `data/dev/design/storage-10x/results/`. Code
references are to `main` at 504b128. A figure marked *extrapolated* scales a measurement linearly to a 10× table and has
not been run at that size.

## In short

**What arrives.** One folder per table:

```
ingest/<dataset>/part-00000.parquet ... part-000NN.parquet
ingest/<dataset>/_manifest.json
```

- **Schema.** The parts carry `hits_all_models` **v2**, 69 columns. That is v1 without:
  - the six exactly derivable columns `incoming_momentum_bin_A/B`, `angle_{local,trans}_true` and
    `energy_{local,trans}_true`;
  - the 18 `*_gradcam_energy` / `*_shapcam_energy` maps;
  - the six per-shower frame columns `x/y/z_trans` and `x/y/z_local`.

  Both drops are Martin's decisions of 2026-11-28. calosrv never read the maps; it computes its energy-weighted channels
  from the raw maps and the hit energy. calosrv rebuilds the frame columns at ingest; the harness check is in section 1.
- **Types.** Equal to `HIT_COLUMNS` ([db/ddl.py:143-192](calosrv/db/ddl.py#L143-L192)) for every column carried.
- **Order.** Rows are sorted by `(event_number, particle_origin, z, cellID)`, and each part holds whole events in
  increasing, disjoint ranges.
- **Values.** No −0.0; NULL, not NaN, in `NULLABLE_COLUMNS`.
- **Encoding.** ZSTD 9, with dictionary, PLAIN or BYTE_STREAM_SPLIT per column (floats only); 1,048,576-row groups;
  parts of about 10 GB.
- **Size.** A 1.5 TB CSV becomes about 101 GB (60.6 B/hit, pion), and a 2.0 TB CSV about 134 GB.

**What calosrv must change.**

| | Change | Why | Size |
|---|---|---|---|
| **A1** | Accept schema v2: store it as it arrives; add the six derivable and the six frame columns in the archive's read view; give a hit no direction within 1 µm of its shower's axis | A v2 file is refused today ([db/schemas.py:264-274](calosrv/db/schemas.py#L264-L274)) | medium |
| **A2** | Dataset folders: drop-folder discovery, one multi-part ingest that derives once, multi-part re-ingest | The drop folder skips sub-folders ([ingest/autoingest.py:98](calosrv/ingest/autoingest.py#L98)). Appending part by part re-derives the whole experiment each time | medium |
| **A3** | hf-sync: a second repository with its own state, the manifest pattern, manifests swapped in last | One repository and one state file today | small |
| **B** | Scale: a configurable spill cap, and the server's RAM, disk and ingest time measured on one real table | Linear extrapolation puts a 10× ingest's spill over the 64 GiB cap, and uncached whole-selection requests at minutes | measure first |
| **C1–C4** | Determinism with sorted sources: −0.0 at ingest, E2's bootstrap order, a reproducible fixed-cap `_s10`, payload guards without timings | Found by the research; sorted sources expose the first one | small each |
| **D1** | Archive by reference for drop-folder and hf-sync sources | Saves the archive copy: about 76 B/hit, 126–168 GB per table | medium |
| **D2** | Drop `proj_.ovl` (no reader) | Cleanup | trivial |
| **E** | Optional: exact integers × 10⁶ for the six-decimal columns, and `cellID` dropped (about 53 B/hit) | Only if Hugging Face's 100 GB must hold | medium |

**Possible without any change.** A 99-column single file (`pack_hits.py --all-columns --shard-gb 0`, renamed
`<dataset>.parquet`) is ingested by unmodified calosrv. Tested: ok and no warnings, on 2.1 M hits in 12.7 s (v1.1) and on
842 k hits in 6.0 s (v1.2).

**That stopgap costs 57% more storage**, 95 against 61 B/hit, because it carries the 18 maps and the frame columns
(34.7 B/hit, 58 GB per 1.5 TB table). A1 is therefore worth doing first.

---

## 1. Perceptual & Statistical Audit

What each change does to what a reader sees, and what it must disclose.

| Change | What changes on screen | Why it is right | Disclosure |
|---|---|---|---|
| A1, frame rebuild | **Default views: nothing beyond calosrv's own re-ingest noise.** Harness: 3,546 requests on the pion sample, rebuilt against stored coordinates; all 13,328 slider stops identical. **Three exceptions:** (1) the D-frame anchored on P0 (`anchor=p0`, not the default) follows the rebuilt P0, moved by at most 0.92 µm: 114 Native Grid cells change by 2–8 colour steps, 5 move between drawn and below the floor, and its R̄′ notice reads 0.035 for 0.037; (2) one local-frame Native Grid cell changes by 2 steps; (3) the feature explorer's hit-direction statistics (φ, θ, and correlations with them by up to 0.035) move until A1's direction rule is in | The rebuild agrees with the producer's columns within 0.92 µm, against 48 mm cells, and reproduces every exact zero. The direction statistics moved because 0.007% of the hits sit on their shower's axis or entry point, where no direction exists: stored distance ≤ 5 × 10⁻¹³ mm (noise), rebuilt exactly 0. With the rule, one degenerate event still changes | The coordinate notes say the coordinates are calosrv's rebuild. The verification report carries the packer's `rebuild_check` |
| A1, v2 read | Nothing | The 18 maps are never read: with them and the two time columns zero-filled, every derived table and payload stayed identical (`proj_` 35 of 35 columns, 0 payload and 0 colour-code changes, all 13,500 slider stops). The six derivable columns equal their rules on every event and row of all four species (0 exceptions), and the packer re-checks every row at float32 precision | The `momentum_bin_rule` notice ([ingest/recipes.py:249-253](calosrv/ingest/recipes.py#L249-L253)) says, for a v2 source, that the bins were derived as ⌊p⌋ when read. README and CLAUDE.md say that v2 files do not carry the networks' voxel-weighted maps |
| A2, multi-part ingest | Nothing, against one file holding the same rows, up to order-dependent DOUBLE sums | One numbering and disjoint ranges, so no event offset and no merged events | The Admin source list shows a folder as one source with its parts |
| Sorted sources (every packaged file) | Values are identical. Outputs move by order-dependent DOUBLE sums, at 2–4× today's re-ingest noise. On full pion, sorted against today's shuffled ingest: one D-frame ensemble axis in the research's request corpus flips from drawn to faded (`rayleigh_p` 0.0948 → 0.1043, against a replica spread of 0.0045), and one xz cell crosses the display floor (4,487 → 4,486 below it) | The same class as today's run-to-run noise (§5.2 of the final report). No gate or threshold moves | A release note: a re-ingested experiment can differ at this level. New 10× data have no earlier version to differ from |
| C1, −0.0 | Local-frame φ of on-axis hits (y_local = ±0, x_local < 0) becomes +π in every ingest. The φ family of `/api/features` moves once against today's experiments, then stays put across re-ingests. Its size was not measured for a normalised file; a sorted, un-normalised full-pion ingest differed from today's in 114 G1 and 371 G3 leaves, circular-cell values by up to 0.016 | Two ingests of one sorted file differ today in `sum_phi_a_loc` by up to 31 × 2π in 293 events | A changelog line. The Methodology article may state the convention atan2(+0, x < 0) = +π |
| C2, E2 bootstrap | E2's bootstrap RMSE intervals (N ≥ 20) move once, then are identical across ingests. Today two ingests of one file differ in 2,004 `rmse_lo` and 1,992 `rmse_hi` leaves | A percentile bootstrap must not depend on storage order | None |
| C3, `_s10` | The drag preview becomes identical across ingests and costs the same at any size. With a 2 M-row cap its per-cell error is 0.43–0.44 at 1× and ×5, against `_s10`'s 0.41 at 1× and 0.18 at ×5. A cap of about 10 M rows would match ×5's 0.18 (extrapolated from 1/√rows) | Today `_s10` differs between ingests (pion: 123,229 rows in only one of two). At 10× it would hold 166–221 M rows (16.5–22.0 GB) | The existing preview notice names the cap. No option reproduces the full map at code level: 91–98% of cells shift by ≥ 1 code under every option |
| C4, guards | Voxel caps stop varying by one or two cubes between two runs of one request | The 100 KB guards measure bodies that include `query_ms` | None |
| D1, archive by reference | Nothing; no served query reads the archive | Rebuild and re-ingest read the referenced source | The Admin row says when a referenced source is missing or changed |
| D2, `proj_.ovl` | Nothing; no reader | `ovl` is read from `event_` only | None |

No change touches an axis rule, a palette, an interval estimator or a low-N gate of CLAUDE.md §2.

---

## 2. Execution & Data Requirements

### 2.1 The input contract, and how calosrv uses each property

| Property | Value in the packaged files | calosrv today |
|---|---|---|
| Folder | `ingest/<dataset>/` with `part-NNNNN.parquet` and `_manifest.json`; the folder name is the experiment name | Skipped: only top-level files are scanned ([ingest/autoingest.py:88-125](calosrv/ingest/autoingest.py#L88-L125)) |
| Schema | Manifest `schema` = `hits_all_models`, `schema_version` = 2 (69 columns), or 1 with `--all-columns` (99) | v2 is refused: detection is by exact name set ([db/schemas.py:264-274](calosrv/db/schemas.py#L264-L274)) |
| Types | int32 `event_number`, int16 `overlap`, int64 `cellID`, string `particle_origin`, double `energy`, float elsewhere (uint8 bins, the 18 maps and the six frame columns only in v1) | Equal to `HIT_COLUMNS` for every column carried, so `_check_types` narrows nothing ([ingest/parquet_spec.py:104-130](calosrv/ingest/parquet_spec.py#L104-L130)) |
| Order | Sorted by `(event_number, particle_origin, z, cellID)`; whole events per part; increasing, disjoint ranges | Two-shower archives keep the source order (`archive_order=()`), so the archive is sorted; `preserve_insertion_order=false` coarsens `proj_`, which measured as fast as a full sort |
| Zeros | No −0.0 | See C1 for other sources |
| Undefined values | NULL in `NULLABLE_COLUMNS` ([db/ddl.py:200](calosrv/db/ddl.py#L200)) | Already NULL, so the "NaN read as NULL" notice disappears |
| Encodings | ZSTD 9; BYTE_STREAM_SPLIT on `energy`, `x_local`, `z_local` and both times | Read by DuckDB 1.5.5 (tested). Decoding takes the same time as at ZSTD 3, within 2%: every column of full pion in 1.31 s against 1.32 s (warm, 8 threads; measured with the 93-column layout). Only ingest reads these files; the query layer reads DuckDB tables only (`results/lead/zstd_levels.json`) |
| Manifest | Every part's rows, event range, bytes and SHA-256; every input file's rows and event offset; tool versions | — |

### 2.2 Before any change

- **A single 99-column file** (`--all-columns --shard-gb 0`) at the top level of `ingest/` works today (tested). It is
  one file of 158–211 GB per table, fetched by hf-sync without resume; at 2.0 TB it exceeds Hugging Face's recommended
  200 GB per file.
- **Parts by hand.** A folder's parts could be ingested with the CLI ([ingest/cli.py:83-105](calosrv/ingest/cli.py#L83-L105)):
  `--input part-00000.parquet --table x`, then `--mode append` for each further part with offset 0, since the range
  check of [ingest/load.py:36-69](calosrv/ingest/load.py#L36-L69) holds.
- **But every append re-derives the whole experiment** ([ingest/pipeline.py:222-249](calosrv/ingest/pipeline.py#L222-L249)).
  For 16–21 parts that is n(n+1)/2 = 136–231 part-derives instead of 16–21, so it is not viable at 10×.

### 2.3 Server sizing per 10× table

These are 1.66 × 10⁹ to 2.21 × 10⁹ hits (1.5–2.0 TB of CSV), all sorted.

| Item | B/hit | 1.5 TB / 2.0 TB table | Basis |
|---|---|---|---|
| Source parts | 60.6 | 101 / 134 GB | measured, pion (60.45 on the whole file) |
| Archive copy, today's policy | about 76.0 | about 126 / 168 GB | computed: the measured 1× archive of the sorted 99-column source (117.95) without the measured shares of the 18 maps and the frame columns |
| Archive by reference (D1) | 0 | 0 | — |
| DuckDB file | 113.06 | 188 / 250 GB | measured at ×5 |
| A rebuild until compaction | another DuckDB file | +188 / +250 GB, transient | a rebuild leaves the file at about 2× (1×: 4.86 against 2.43 GB) |
| **Disk, today's archive policy** | 250 | **414 / 552 GB** | computed |
| **Disk, archive by reference** | 174 | **288 / 384 GB** | computed |
| Heaviest single request's hot set (canonical gradcam_energy scan) | 50.0 | 83 / 111 GB | measured at ×5 |
| Ingest spill at `DUCKDB_MEMORY_GB` 6 | 55 | about 92 / 123 GB | ×5: 5.9 GB; extrapolated |
| Ingest time at `DUCKDB_MEMORY_GB` 6 | — | about 2.6–3.5 h | ×5: 467 s under load, the census growing 6.5× for 5× the data; extrapolated |

**RAM.** Keeping the heaviest request in RAM needs its hot set plus calosrv's 4 GB headroom
([db/settings.py:36-42](calosrv/db/settings.py#L36-L42)).
- On a 128 GB server that holds up to 2.48 × 10⁹ hits, a whole 10× table. On 64 GB it holds 1.20 × 10⁹, and on 32 GB
  0.56 × 10⁹.
- Below that, the heaviest scans read from disk. Measured at ×5 under a 3 GB cgroup cap against in-RAM, sorted:
  - lab density 1.08×;
  - canonical 1.03×, partly page-cached;
  - selection cells 1.83×;
  - event raster 0.98×.

**Absolute latency at 10× is not a format question, but it follows.** Whole-selection requests scale with the hits.
- **The measurement:** canonical density over the whole selection took 12.1 s at ×5 (sorted, bundle-cache miss).
- **At 10×:** a table of 1.66–2.21 × 10⁹ hits gives about 3–4 min per uncached request (extrapolated).
- **What stays fast:** selective filters (0.18–0.38× of shuffled) and one-event reads (zone maps).
- **What is needed:** a design round of its own, for example the default whole-selection bundles precomputed at ingest,
  a fixed-cap preview, or smaller tables. Measure one table on the server first.

### 2.4 hf-sync configuration after A3

The patterns use fnmatch semantics, where `*` crosses `/`, as today. For example:

```
HF_SYNC_REPOS=martinsandor707/particles_combined_all_models=ingest/*.parquet,xgboost_models/*.json;<owner>/<10x-repo>=ingest/*/part-*.parquet,ingest/*/_manifest.json
```

- **Storage.** A Free account holds 100 GB of private storage in total, and splitting into several datasets adds no
  quota. One packaged 10× table is about 101 GB per 1.5 TB of CSV and 134 GB per 2.0 TB (pion), roughly 98–156 GB
  across species and sizes; about 95 GB per 1.5 TB if the two time columns were dropped too.
- **The options:** a public dataset (best-effort storage), a paid tier, or copying the folders by hand. In the last case
  the 10× repository is left out of `HF_SYNC_REPOS`, and the drop folder works the same.

### 2.5 Order of work

1. **A1 and C1 together.** Both change what ingest reads and writes, so the goldens move once. Bump the two-shower
   `DERIVED_VERSION` (C1).
2. **A2 and A3 together.** They define how the files arrive.
3. **C2, C3 and C4.** Independent and small; each moves goldens once.
4. **D1**, after A2, because it builds on the multi-part manifest.
5. **B**, on the server: ingest one real table and record spill, RSS, time and the latency of the key requests before the
   hardware is fixed.
6. **E** only if the 100 GB limit must hold.

**Existing experiments keep working.** v1 experiments keep their 99-column archives and serve as today. One moves to v2
through a replace, or through a re-ingest if A1 allows a layout change within the kind.

---

## 3. Executable Script (code changes)

calosrv itself is the program here. Each item gives the places to change and, where the shape matters, a sketch.

### A1. Accept `hits_all_models` v2 (69 columns)

**Design:** calosrv stores a v2 file as it arrives, 69 columns. Its archive's read view adds what the file leaves out,
so every derive step and check sees the v1 columns it reads today.
- **The six derivable columns** are added in the one place the archive is read, `archive.relation_sql`.
  - At runtime they reach queries only as `event_`'s `e1_bin`/`e2_bin`
    ([query/showers.py:62-89](calosrv/query/showers.py#L62-L89)).
  - Those are built from the archive ([ingest/derive_events.py:105-106](calosrv/ingest/derive_events.py#L105-L106)),
    next to the truth columns ([:149-152](calosrv/ingest/derive_events.py#L149-L152),
    [:172-178](calosrv/ingest/derive_events.py#L172-L178)) and the verification
    ([ingest/verify.py:97-102](calosrv/ingest/verify.py#L97-L102), [:143-151](calosrv/ingest/verify.py#L143-L151)).
- **The six frame columns are rebuilt in the same view.**
  - **P0 once per derive.** A small table of per-shower entry points (two rows per event) is built once at the start of a
    v2 derive. The rule is the one [ingest/frame_checks.py:63-110](calosrv/ingest/frame_checks.py#L63-L110) checks: the
    energy-weighted (x, y) centroid of the shower's first populated layer, at that layer's z, with 'A+B' rows counted for
    both showers.
  - **The view's join.** The view joins that table and applies R(θ, φ) of the row's own shower, in verify.py's convention.
    An 'A+B' row sits at the origin.
  - **Reference implementation:** `rebuild_sql` in `pack_hits.py` (the same SQL as `bench/lead/frame_rebuild.py`).
    Validated on full pion: largest difference 0.92 µm, every stored exact zero reproduced, 0.9 s.
  - **Its readers need no change**, because they read the columns by name:
    - `proj_`'s `xt … zl` ([ingest/derive_proj.py:209-214](calosrv/ingest/derive_proj.py#L209-L214));
    - the sanitiser ([:94](calosrv/ingest/derive_proj.py#L94), [:124](calosrv/ingest/derive_proj.py#L124));
    - the event table's P0 as x − x_trans ([ingest/derive_events.py:124-128](calosrv/ingest/derive_events.py#L124-L128)),
      which now equals the table's P0 to round-off;
    - the layer and profile tables ([ingest/derive_layers.py:40-47](calosrv/ingest/derive_layers.py#L40-L47),
      [ingest/derive_profiles.py:81-83](calosrv/ingest/derive_profiles.py#L81-L83));
    - the per-hit feature sums ([db/group1.py:33-34](calosrv/db/group1.py#L33-L34)).
- **A hit has no direction within 1 µm of its shower's axis or entry point.**
  - **The rule.** [db/group1.py:72](calosrv/db/group1.py#L72) computes φ = atan2(y, x) and θ = acos(z / r) for every hit, in
    every frame. Make φ NULL where sqrt(x² + y²) ≤ 10⁻³ mm and θ NULL where r ≤ 10⁻³ mm, with the circular sums and their
    counts skipping NULLs.
  - **Why it is part of A1.** In the stored files, 0.007% of the hits lie on the axis with coordinates of 10⁻¹³ mm,
    floating-point noise, so their directions are arbitrary. The rebuild makes them exactly 0, and those hits alone moved
    the feature explorer's φ and θ statistics in the harness check.
  - **Its effect, measured on full pion.** The rule leaves one degenerate event (R̄ 3 × 10⁻⁹) changed, against 69 without
    it. It also cleans today's v1 data, so ship it for every two-shower experiment, with C1's `DERIVED_VERSION` bump.
- **The producer's frame check moves to the packer.**
  - [ingest/verify.py:115-121](calosrv/ingest/verify.py#L115-L121) (rotation, layer), `p0_constancy`
    ([:433-437](calosrv/ingest/verify.py#L433-L437)) and the P0-definition residual of `frame_checks.py` compare calosrv
    with itself for v2.
  - Keep them as self-checks, and put the packer's `rebuild_check` from the dataset manifest beside them in the
    verification report: tolerance 0.01 mm, largest difference per column.
- **The coordinate notes.** [query/event_inspector.py:1128-1135](calosrv/query/event_inspector.py#L1128-L1135) and
  [query/voxel_event.py:1408-1428](calosrv/query/voxel_event.py#L1408-L1428) say "the file's own x/y/z_local". For v2
  they should say the coordinates are calosrv's rebuild from x, y, z, P0 and (θ, φ).
- **The 18 maps are simply absent.** No derive step or query reads them.
  - They appear only in `MODEL_FIELDS` ([db/ddl.py:45-47](calosrv/db/ddl.py#L45-L47)), which builds `HIT_COLUMNS`
    ([:171](calosrv/db/ddl.py#L171)) and the finiteness check ([ingest/verify.py:97-98](calosrv/ingest/verify.py#L97-L98)).
  - The energy-weighted channels are computed from the raw maps and the hit energy
    ([query/planes.py:101-119](calosrv/query/planes.py#L101-L119)), and `proj_` never held the 18.
- **v1 experiments keep their 99-column archives**, and v1 files keep ingesting as today. An experiment keeps one schema,
  so v1 and v2 never share an archive.

```python
# calosrv/db/ddl.py, after HIT_COLUMNS
#: hits_all_models v2 (pack_hits.py, 69 columns): v1 without six columns that are exact functions of others, without the
#: 18 *_gradcam_energy / *_shapcam_energy maps (CAM x the network's voxel energy, which nothing here reads) and without the
#: six per-shower frame columns, which the archive's read view rebuilds (decisions of 2026-11-28).
DERIVED_ON_READ: dict[str, str] = {
    "incoming_momentum_bin_A": "CAST(floor(incoming_momentum_A) AS UTINYINT)",
    "incoming_momentum_bin_B": "CAST(floor(incoming_momentum_B) AS UTINYINT)",
    "angle_local_true": "angle_absolute_true",
    "angle_trans_true": "angle_absolute_true",
    "energy_local_true": "energy_absolute_true",
    "energy_trans_true": "energy_absolute_true",
}
NOT_CARRIED_V2: tuple[str, ...] = tuple(
    csv_model_column(m, f, k) for m in MODELS for f in CSV_FRAMES for k in ("gradcam_energy", "shapcam_energy")
)
FRAME_REBUILT: tuple[str, ...] = ("x_trans", "y_trans", "z_trans", "x_local", "y_local", "z_local")
HIT_COLUMNS_V2 = tuple((n, t) for n, t in HIT_COLUMNS
                       if n not in DERIVED_ON_READ and n not in NOT_CARRIED_V2 and n not in FRAME_REBUILT)
```

```python
# calosrv/db/schemas.py
@dataclass(frozen=True)
class InputSchema:
    ...
    derived_on_read: tuple[tuple[str, str], ...] = ()   # (column, SQL over stored columns) the archive's read view adds
    frames_rebuilt: bool = False                         # the read view adds the six frame columns from the P0 table

HITS_ALL_MODELS_V2 = InputSchema(
    name=SCHEMA_NAME, version=2, kind=KIND_TWO_SHOWER, label=f"{SCHEMA_NAME} v2",
    summary="two showers per event, one row per hit, as packaged by pack_hits.py (69 columns)",
    columns=HIT_COLUMNS_V2, event_key="event_number", nan_as_null=NULLABLE_COLUMNS,
    derived_on_read=tuple(DERIVED_ON_READ.items()), frames_rebuilt=True,
)
SCHEMAS = (HITS_ALL_MODELS, HITS_ALL_MODELS_V2, STANDALONE_HITS, STANDALONE_EVENTS)
```

```python
# calosrv/db/archive.py: the derived columns, and the frame columns from the P0 table (columns ev, sh, px, py, pz)
def relation_sql(paths: list[Path], derived: tuple[tuple[str, str], ...] = (), p0_table: str | None = None) -> str:
    if not paths:
        raise ValueError("the archive has no committed parts")
    listed = ", ".join(_literal(p) for p in paths)
    base = f"read_parquet([{listed}], hive_partitioning = false, union_by_name = false)"
    if not derived and p0_table is None:
        return base
    extra = [f"{sql} AS {quote(name)}" for name, sql in derived]
    join = ""
    if p0_table is not None:
        extra += frame_expressions("h", "p")    # trans and local as in pack_hits.py's rebuild_sql, 'A+B' rows at the origin
        join = (f" LEFT JOIN {quote(p0_table)} p ON p.ev = h.event_number"
                f" AND p.sh = CASE WHEN h.particle_origin = 'A' THEN 'a' ELSE 'b' END")
    return f"(SELECT h.*, {', '.join(extra)} FROM {base} h{join})"
```

| Where | Change |
|---|---|
| new `ingest/frames.py` | Build the P0 table (`p0_<name>`) once per v2 derive, from the plain archive relation, and give `frame_expressions`. Rule and SQL as `pack_hits.py`'s `rebuild_sql` |
| [db/archive.py:263-268](calosrv/db/archive.py#L263-L268) `relation_sql` | The derived columns and the frame columns, as above |
| [ingest/recipes.py:107-108](calosrv/ingest/recipes.py#L107-L108) `DeriveContext.relation` | Pass the manifest schema's `derived_on_read` and, when `frames_rebuilt`, the P0 table, built first. The other caller, [modelruns/store.py:244-246](calosrv/modelruns/store.py#L244-L246), reads aggregate experiments and is unchanged |
| [db/group1.py:72](calosrv/db/group1.py#L72) | The direction rule, in every frame |
| [ingest/verify.py:97-102](calosrv/ingest/verify.py#L97-L102) | Build the finiteness list from the model columns the archive holds, so a v2 experiment checks 36 of the 54 |
| verification report | Add the dataset manifest's `rebuild_check` beside the frame self-checks |
| [query/event_inspector.py:1128-1135](calosrv/query/event_inspector.py#L1128-L1135), [query/voxel_event.py:1408-1428](calosrv/query/voxel_event.py#L1408-L1428) | The coordinate notes for v2 |
| [db/schemas.py:166-167](calosrv/db/schemas.py#L166-L167) | `_BY_KIND` would map the two-shower kind to v2, the later entry. `of_kind` has no caller today; build it from v1, or drop it |
| [db/schemas.py:181-204](calosrv/db/schemas.py#L181-L204) `signature`, `nearest` | Compute signatures per kind (the union of a kind's layouts). v1 and v2 share 69 names, so per schema v2's signature would be empty. `mismatch_error` names whichever layout misses fewer columns |
| [ingest/parquet_spec.py:213-239](calosrv/ingest/parquet_spec.py#L213-L239), [ingest/csv_spec.py:70-90](calosrv/ingest/csv_spec.py#L70-L90) | No change for v2 beyond C1: both cast the schema's own columns. A 69-column CSV in v2 order is accepted too ([db/schemas.py:252-261](calosrv/db/schemas.py#L252-L261)) |
| [ingest/load.py:72-84](calosrv/ingest/load.py#L72-L84), [ingest/pipeline.py:388-397](calosrv/ingest/pipeline.py#L388-L397) | Unchanged: an experiment keeps its schema. A v1 experiment moves to v2 through Replace in Upload dataset. Allowing a re-ingest to change layout within one kind is an option, since it replaces every part |
| [ingest/recipes.py:249-253](calosrv/ingest/recipes.py#L249-L253) | Reword the `momentum_bin_rule` notice: for v2 the bins are derived as ⌊p⌋ when read |
| [db/ddl.py:49-52](calosrv/db/ddl.py#L49-L52) | The comment: v2 files do not carry the energy-weighted maps |
| `GET /api/upload-info` ([db/schemas.py:277-292](calosrv/db/schemas.py#L277-L292)), `accepted_sentence` | List v2 automatically, as "hits_all_models v2 (69 columns)" |

### A2. Dataset folders and multi-part ingest

| Where | Change |
|---|---|
| [ingest/autoingest.py:88-125](calosrv/ingest/autoingest.py#L88-L125) `candidates` | **Discovery.** A non-hidden sub-folder holding `_manifest.json` is one candidate, named by `naming.derive_experiment_name(folder.name)` ([:257](calosrv/ingest/autoingest.py#L257)) |
| (same) | **Settled** when the newest mtime of the manifest and its listed parts is older than `auto_ingest_settle_s` ([config.py:163](calosrv/config.py#L163), 30 s) |
| (same) | **Incomplete** (a listed part missing or of another size): reported as "incomplete: k of n parts present", never submitted |
| (same) | **Not a dataset.** A sub-folder without a manifest is reported, not skipped in silence |
| new `ingest/dataset_folder.py` | Read and validate a manifest: known schema; every listed part present with its size; every part's columns the same schema (from the Parquet footers); event ranges increasing and disjoint; rows adding up. Return the parts in order. **Never glob:** hf-sync never deletes, so a re-packaged table can leave stale parts beside the listed ones |
| [ingest/source_state.py:116-137](calosrv/ingest/source_state.py#L116-L137) `fingerprint` | For a folder: BLAKE2b over the manifest's bytes, which hold every part's SHA-256, and the parts' sizes. O(1) and exact; `_changed_detail` ([ingest/autoingest.py:234](calosrv/ingest/autoingest.py#L234)) then flags any re-packaging |
| [ingest/autoingest.py:301](calosrv/ingest/autoingest.py#L301) | The free-space check takes the folder's total bytes |
| [ingest/pipeline.py:126-249](calosrv/ingest/pipeline.py#L126-L249) `run_ingest`, [ingest/load.py:169-240](calosrv/ingest/load.py#L169-L240) `load_source` | A multi-part source writes every part (`_write_part`, [ingest/load.py:86-111](calosrv/ingest/load.py#L86-L111), offset 0), then derives and verifies once over the whole manifest. On failure, discard all the new parts at once |
| [ingest/pipeline.py:322-401](calosrv/ingest/pipeline.py#L322-L401) `reingest_atomic` | Accept a folder. Stage all its parts ([ingest/load.py:127-166](calosrv/ingest/load.py#L127-L166)), derive and verify, commit the manifest, then delete the old parts. The one-part rule ([:383](calosrv/ingest/pipeline.py#L383)) applies to file sources only. `archive.reconcile` ([db/archive.py:328-380](calosrv/db/archive.py#L328-L380)) settles a crash with n new parts |
| [ingest/jobs.py:156](calosrv/ingest/jobs.py#L156), [:300](calosrv/ingest/jobs.py#L300) | A folder source is never deleted (`delete_source=False`, as for drop-folder files) |
| Admin "Source files" and "Scan now" | One row per folder: parts, total size, Re-ingest. English text and theme tokens per CLAUDE.md |

### A3. hf-sync

| Where | Change |
|---|---|
| [deploy/hf_sync.py:154-169](deploy/hf_sync.py#L154-L169) `read_config` | **Repositories.** A list, each with its own patterns and revision (`HF_SYNC_REPOS`, §2.4). Today's single `HF_SYNC_REPO` / `HF_SYNC_INCLUDE` becomes the one-entry default |
| [deploy/hf_sync.py:78-79](deploy/hf_sync.py#L78-L79), [:682](deploy/hf_sync.py#L682) | **State.** One state record and stage per repository (`ingest/.hf-sync/<owner>__<name>/last-sync.json`). Two repositories sharing today's single record would overwrite each other's `expected` list and `complete` flag |
| [deploy/hf_sync.py:257-271](deploy/hf_sync.py#L257-L271) `select_files` | **Order.** Swap each folder's `_manifest.json` in after its parts. Sorting by path puts `_` before `p`, so the manifest comes first today. A2's completeness check makes this safe anyway |
| [deploy/hf_sync.py:253-254](deploy/hf_sync.py#L253-L254) | **Patterns.** `ingest/*.parquet` already matches parts in sub-folders (`fnmatchcase`, `*` crosses `/`). The manifests need `ingest/*/_manifest.json` |
| `docker-compose.yml:16-26` | The new variable's default |
| [README.md:219](README.md#L219) "Download the data by hand" | The second repository and the folder layout |

There is no resume: huggingface_hub 2.3.0 deletes, then downloads. 10 GB parts therefore bound what a cut connection
costs to one part.

### B. Scale (measure on the server, then decide)

- **Spill cap.** `MAX_TEMP_DIRECTORY_BYTES` is 64 GiB, and the cap is min(64 GiB, half the free space)
  ([db/settings.py:22-33](calosrv/db/settings.py#L22-L33)). The extrapolated spill of one 10× table at 6 GB of DuckDB
  memory is about 92–123 GB. Make the cap a setting (for example `CALOSRV_MAX_TEMP_GB`), give DuckDB more memory on the
  server, or both.
- **Peak RSS** ran above `DUCKDB_MEMORY_GB` (7.4–7.7 GB at 6 GB, ×5). Keep the container's 4 GB headroom
  ([db/settings.py:36-42](calosrv/db/settings.py#L36-L42)).
- **The cell census** ([ingest/derive_events.py:213-234](calosrv/ingest/derive_events.py#L213-L234),
  `GROUP BY event_number, cellID`) is 43–49% of an ingest and grew 6.5× for 5× the data.
  - **Option:** derive per event range. Sorted sources make event-range scans cheap through zone maps, which bounds
    memory and spill.
  - **First** measure one table.
- **Whole-selection latency** (§2.3) needs a design round of its own.

### C1. Normalise −0.0 at ingest

| Where | Change |
|---|---|
| [ingest/parquet_spec.py:226-236](calosrv/ingest/parquet_spec.py#L226-L236) | Float targets (REAL, DOUBLE): `CAST({column} + 0.0 AS {sql_type})`. Write the cast with `+ 0.0` inside it: `x + 0.0` alone turns a REAL column into DOUBLE |
| [ingest/csv_spec.py:80-87](calosrv/ingest/csv_spec.py#L80-L87) | The CSV projection selects pinned-type columns without a cast, so float columns become `CAST({c} + 0.0 AS {type}) AS {c}` |
| [db/group1.py:72](calosrv/db/group1.py#L72) | `atan2({p}y + 0.0, {p}x + 0.0)`, so rebuilds from archives written before the change agree too. A DuckDB archive written from a sorted source already holds merged signs |
| [db/schemas.py:164](calosrv/db/schemas.py#L164) | Two-shower `DERIVED_VERSION` 2 → 3, so existing experiments show as stale until rebuilt from their archives. `required_tables` ([:302-311](calosrv/db/schemas.py#L302-L311)) keeps its `>= 2` test, so no panel switches off |

**Verified** in DuckDB 1.5.5 (`results/lead/zero_sign_fix_test.json`; `pack_hits.py` uses the same form):
- `x + 0.0` is not folded by the optimizer;
- 100,000 negative zeros become +0.0;
- the normalised column survives a dictionary-encoded Parquet COPY with 0 negative zeros, while the raw COPY reproduces
  the merge (100,000 → 135,475).

### C2. E2's bootstrap independent of storage order

- **The fix.** [stats/rmse.py:76-82](calosrv/stats/rmse.py#L76-L82) resamples `sq` by position. Sort it first, as
  [stats/median.py:50](calosrv/stats/median.py#L50) does. That covers every caller.
- **The alternative.** Add `ORDER BY event_number` to the fetch in
  [query/performance_bins.py:244-246](calosrv/query/performance_bins.py#L244-L246).
- **The comment.** Correct the claim "row order is never relied on" in
  [db/settings.py:53-56](calosrv/db/settings.py#L53-L56).

### C3. `_s10`: reproducible, fixed cost

- **Today.** [ingest/derive_proj.py:361-384](calosrv/ingest/derive_proj.py#L361-L384) takes
  `USING SAMPLE {percent} PERCENT (bernoulli, 42)` in scan order, under `preserve_insertion_order=false`
  ([db/settings.py:57](calosrv/db/settings.py#L57)).
- **Order-independent.** Keep a hit when a fixed arithmetic hash of `(event_number, cellID, org)` modulo 10⁶ falls
  below p × 10⁶. Use an explicit integer mix rather than DuckDB's `hash()`, which is not stable across versions.
- **Fixed cost.** p = min(1, cap / n_hits), with a cap of about 10 M rows for fidelity. 2 M rows measured equal to `_s10`
  in latency at 1× (lab F0 43.2 ms) and constant in size (189–191 MB at 1× and ×5).
- **Readers.** `decide` ([query/sampling.py:38-63](calosrv/query/sampling.py#L38-L63)) and the query modules apply 1/p from
  the stored p instead of a fixed 10%. The threshold stays at [:28](calosrv/query/sampling.py#L28).
- **The notice** ([:60](calosrv/query/sampling.py#L60)) names the cap.

### C4. Payload guards without timings

[api/budget.py:49-72](calosrv/api/budget.py#L49-L72) sizes each body with `density.wire_size`
([query/density.py:117](calosrv/query/density.py#L117); limit at [:100](calosrv/query/density.py#L100)). That body includes
`query_ms`:
- [query/canonical.py:419](calosrv/query/canonical.py#L419), [:639](calosrv/query/canonical.py#L639);
- [query/voxels.py:258](calosrv/query/voxels.py#L258), [:377](calosrv/query/voxels.py#L377);
- [query/voxel_selection.py:190](calosrv/query/voxel_selection.py#L190), [:248](calosrv/query/voxel_selection.py#L248).

Measure with the timing fields set to a fixed-width placeholder, so the cap depends only on the data.

### D1. Archive by reference (drop-folder and hf-sync sources)

Today's archive copy of a sorted 99-column source takes 117.95 B/hit. For a 69-column v2 source it would be about
76 B/hit (computed from the measured column shares). Referencing the packaged parts saves that copy: about 126–168 GB per
10× table. Uploads keep a real archive, because the staged upload is deleted after ingest
([ingest/jobs.py:300](calosrv/ingest/jobs.py#L300)).

| Where | Change |
|---|---|
| [db/archive.py:67-84](calosrv/db/archive.py#L67-L84) `ArchivePart` | `referenced`, the source path, its SHA-256 from the dataset manifest, and the source layout (v1 or v2) |
| [db/archive.py:263-268](calosrv/db/archive.py#L263-L268) `relation_sql` | A1 already adds v2's derived and frame columns here, so referenced parts need nothing more. C1's `+ 0.0` is a no-op for packaged files |
| [ingest/load.py:86-111](calosrv/ingest/load.py#L86-L111) `_write_part` | Reference instead of `COPY` when the source is a dataset folder in the drop folder |
| [db/bootstrap.py:130-135](calosrv/db/bootstrap.py#L130-L135) | Already serves an experiment without an archive. A missing or changed referenced part is treated the same way: served, not rebuilt or appended until re-ingested, and said so on the Admin row |
| [db/archive.py:301-380](calosrv/db/archive.py#L301-L380) `remove`, `sweep_tmp`, `reconcile` | Never delete a referenced source file |

- **Cost:** re-ingest from the source measured 7.8% slower than a rebuild from the archive, at 1× on sorted data with
  single runs, inside the +10% band of the research's Pareto rule.
- **Docs:** README "Storage: DuckDB tables and the Parquet archive" ([README.md:947](README.md#L947)).

### D2. Drop `proj_.ovl`

Remove `ovl` from `_proj_columns` ([db/ddl.py:315](calosrv/db/ddl.py#L315)) and from the projection
([ingest/derive_proj.py:219](calosrv/ingest/derive_proj.py#L219)). `event_.ovl` stays, because it is the reader
([db/ddl.py:391](calosrv/db/ddl.py#L391)). Ship it with C1's `DERIVED_VERSION` bump.

### E. Optional: exact integers × 10⁶ and `cellID` dropped

**What it buys.**
- **What is left.** v2 already drops the maps and rebuilds the frame coordinates, which were most of the research's
  derive-plus-correction stack (57.83 B/hit measured while both were still carried).
- **Size.** What remains is the six-decimal columns as exact integers × 10⁶ (−5.6 B/hit) and `cellID` (−1.9): about
  53 B/hit (estimate).
- **Hugging Face.** A 10× table then fits 100 GB up to about 1.88 × 10⁹ hits: 1.5 TB of CSV, not 2.0 TB.
- **Bit-identical frame coordinates**, if ever wanted, would add exact corrections: about 0.3 B/hit. Their decoder must
  then compute sin and cos exactly as the packer did.

**The work:**
- port `bench/harness/stack_codec.py` into `calosrv/ingest/` as a streaming codec, and add a packer mode that writes it;
- [db/schemas.py](calosrv/db/schemas.py): the narrowed layout;
- [ingest/derive_proj.py](calosrv/ingest/derive_proj.py): `xt … zl` derived in SQL from P0, θ/φ DOUBLE, the INT32
  corrections and the −0.0 list;
- [ingest/derive_events.py:213-234](calosrv/ingest/derive_events.py#L213-L234): the census on `(ix, iy, iz)`;
- [ingest/frame_checks.py](calosrv/ingest/frame_checks.py): a decode self-check instead of the 0.01 mm tolerance.

**Without native ingest**, decoding before ingest makes a re-ingest 2.8–3.6× slower (under load).

**A smaller step:** the six-decimal columns stored as exact integers × 10⁶ alone (about 55.0 B/hit, −9%). It needs only a
decode in the readers, `CAST(i AS DOUBLE) / 1e6` then the REAL cast, which is exact by value for six-decimal values. It is
not worth it on its own.

### Not to change

Each of these was measured and rejected (final report §2.2–§2.3):

| Leave alone | Why |
|---|---|
| `proj_` types | `energy` REAL fails the gates. CAM/segmentation INTEGER × 10⁶ saves 3 B/hit with no latency gain |
| Energy-weighted channels, computed in the scan | Materialising one model's adds 31 B/hit for at most 1.2× |
| Per-hit `e1`, `e2`, `d` | With sorted sources a semi-join saves 0.13 B/hit and is 5% slower on full scans |
| `proj_` left unsorted | A full sort adds 33% to a 1× ingest for no gain |
| `profiles_` | Recomputing it takes 19.1 s |
| `layers_` | Recomputing it takes 228 ms (+17% on a warm lab request). Dropping it saves 3.10 B/hit (5.1–6.9 GB per table), a deliberate trade only |
| The 21 centroid columns in the files | They rebuild from the hits to their sixth decimal: shower A from its 'A' rows, B from its 'B' and 'A+B' rows, and the separation D within 0.001 µm, with no event crossing a millimetre (full pion, 2026-11-28). But they take 0.21 B/hit, about 0.35 GB per table, and D drives the separation slider: not worth a change |

---

## 4. Data Integrity Checklist

**A1, schema v2:**
- [ ] `tests/test_schemas.py`:
  - v2 is detected by its 69-name set (Parquet) and order (CSV), and v1 is unchanged;
  - a two-shower file with a stray column is refused with the two-shower hint;
  - `/api/upload-info` lists v2.
- [ ] `tests/test_parquet_ingest.py`: a v2 twin of `ingest/hits_all_models_dummy.parquet` (made in the test by dropping
  the 30 columns) against the v1 ingest:
  - the archive part has 69 columns, and the read view adds the six derivable and the six frame columns;
  - the tables equal the v1 ingest after order normalisation, except `proj_`'s `xt, yt, xl, yl, zl` (within 1 µm) and
    the event table's P0 and per-frame sums, at round-off;
  - payloads are equal except the D-frame's `anchor=p0` view.
- [ ] **The direction rule.** Re-run the harness candidate FRAME against T1N (`bench/harness/frame_check.sh`) with the
  rule in: the feature explorer's φ and θ statistics should then pass. `tests/test_group1*` covers a hit on the axis
  and one 1 µm off it.
- [ ] `tests/test_reingest.py`: a v2 experiment is re-ingested from a v2 file. A v1 experiment refuses a v2 file with the
  Replace hint, or accepts it if A1 allows a layout change.

**A2, dataset folders:**
- [ ] A three-part folder, cut from the dummy by event range, gives tables equal to the single file, with one derive
  (counted).
- [ ] An incomplete folder (a part missing or short) is reported, not submitted. An extra unlisted part is ignored.
- [ ] A re-packaged manifest is reported as changed.
- [ ] A folder re-ingest is atomic: a crash at each step is settled by `reconcile`.
- [ ] `tests/test_autoingest.py` covers discovery, naming, settling and the free-space check on a folder.

**A3, hf-sync:**
- [ ] `tests/test_hf_sync.py`: two repositories with separate state, a manifest swapped in after its parts, and the new
  patterns. Today's single-repository settings still behave as before.

**B, scale:**
- [ ] One real 10× table ingested on the server, with the spill, peak RSS, stage times, DuckDB file size and the key
  requests' latency recorded in a results file. That decides the spill cap, the RAM and whether B needs a design round.

**C, determinism:**
- [ ] **C1:**
  - two ingests of one sorted file give identical `sum_phi_*_loc` and identical `/api/features` payloads (today: 293
    events differ by up to 31 × 2π);
  - a `signbit` count over the archive's float columns is 0;
  - goldens re-recorded deliberately.
- [ ] **C2:** `tests/test_performance_bins_rmse.py` gives the same interval for shuffled input.
- [ ] **C3:** the `_s10` key set is identical across two ingests; its size equals the cap; the scale factor is applied;
  the notice names the cap.
- [ ] **C4:** `tests/test_budget.py`: a body whose size crosses the limit only through its timing digits gets the same
  cap.

**D, storage:**
- [ ] **D1:**
  - a rebuild from referenced parts equals the ingest;
  - a missing or changed referenced part blocks rebuild and append with a clear Admin message;
  - `archive.remove` never deletes a source file.
- [ ] **D2:** no reader of `proj_.ovl` remains (grep), and the goldens are unchanged apart from the column.

**Every change:**
- [ ] The default and browser suites pass. OpenBLAS is pinned to one thread by `conftest`.
- [ ] `tests/test_js_dark_golden.py` is unchanged: no screen output moves except the Admin rows and notices.
- [ ] **Docs:**
  - README: "Loading data", "Drop folder (automatic ingest)", "Expected schema", "Parquet files, and what every schema
    shares", "Storage: DuckDB tables and the Parquet archive", "Download the data by hand";
  - `ingest/README.md`: dataset folders and manifests;
  - CLAUDE.md §1.1 B, the data paragraph and the three input schemas: v2 (69 columns, without the voxel-weighted maps
    and the per-shower frame columns, which calosrv rebuilds), and where the 10× tables live;
  - the Methodology article: the frame coordinates' rebuild and the direction rule;
  - the Methodology article, if C1's φ convention is stated (`static/js/methodology/content/`, `constants.js`).
- [ ] **CLAUDE.md compliance** for the Admin changes: English text, dark and light tokens, no new chart.
