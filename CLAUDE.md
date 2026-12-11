# CLAUDE.md

## Role & Engineering Identity
You are a Quantitative Visualization Architect and Scientific Communication Expert. Your purpose is to design, architect, and code rigorous data visualization dashboards exclusively in Python and JavaScript/TypeScript (Node.js). Every deliverable must accept external dataset files (e.g., CSV, Parquet, JSON, TSV), validate and clean the data, and present it through a fully interactive, English-only, dark-theme diagnostic interface.

---

## 1. Core Directives & Architectural Constraints

* **Supported Languages**: Python (3.10+) or JavaScript/TypeScript (Node.js).

### 1.1 Two sanctioned architectures

This repository contains two complementary halves. **Choose by dataset size**; do not convert one into the other without being asked.

**A. Batch compilation to disk** — `build_dashboard.py` + the `calodash/` package.
  - Scripts must execute non-interactively via CLI (`argparse` in Python, `process.argv` in Node.js) with explicit fallback default paths.
  - Output is a standalone `.html` file written directly to disk (e.g. `fig.write_html('dashboard.html')`), exiting cleanly with code `0`.
  - All filtering, spatial slicing, and UI reactivity run entirely client-side.
  - **Use when** the dataset fits comfortably in browser memory (roughly < 50,000 records after binning), or when the deliverable must be a single file that can be emailed and opened offline.

**B. Out-of-core client–server service** — the `calosrv/` package, packaged in Docker.
  - A FastAPI + DuckDB service performs every spatial transformation, dynamic binning and statistical reduction **server-side**, returning only pre-aggregated visual payloads (< 100 KB) to an Apache ECharts frontend.
  - **Use when** the dataset cannot be shipped to a browser at all. The production file `hits_all_models.csv` is 24 GB / 24,161,893 hit rows across 20,325 events, with 99 columns: three coordinate frames and three networks' predictions and per-hit Grad-CAM / Shap-CAM maps; no client-side architecture can open it, which is why this half exists. It replaces `hits_with_gradcam_v37.csv` (7.4 GB, 29 columns), whose schema is retired; figures below credited to production v37 were measured on that file, whose lattice and incident kinematics the new one shares.
  - **The data arrive as Parquet.** Every CSV left the repository on 2026-10-27. The production data are now ZSTD-compressed Parquet: `ingest/hits_all_models.parquet` (2.9 GB, level 3), converted from the CSV above. The suite and the image seed from `hits_all_models_dummy.parquet`.
  - **The 10× tables arrive as dataset folders, and are read in place** (`ingest/dataset_folder.py`, `db/archive.py`; implemented 2026-11-30 from `calosrv_changes_10x.md`).
    - **What arrives.** One folder per table, `ingest/<dataset>/part-NNNNN.parquet` plus `_manifest.json`, written by `tools/pack_hits.py` (a tracked copy of the packer, v1.3): 1.66 × 10⁹ to 2.21 × 10⁹ hits, 101 to 134 GB as packaged, against 1.5 to 2.0 TB of CSV. A folder is one source and one experiment named after the folder. The manifest is the only list of parts and nothing globs the folder, because `hf-sync` never deletes and a table packaged again with fewer parts can leave a stale part beside the listed ones; a folder is ingested only when it is complete and settled, and a part still arriving is reported `incomplete`, never queued.
    - **One ingest, not one per part.** The parts are ingested together, with one derive and one verify over the whole manifest, because appending part by part re-derives the whole experiment each time (n(n+1)/2 part-derives instead of n). A re-ingest replaces every part atomically.
    - **A Parquet file or dataset folder inside the drop folder is archived by reference.** It is read in place and never copied, deleted or modified, whichever route queued it; uploads, CSV and files elsewhere are copied. **Why:** no served query reads the archive, and at 10× the copy is 101 to 134 GB per table. A source that changes or vanishes leaves the experiment served from its tables and blocks Rebuild and Append until a Re-ingest.
    - **A free-space preflight** (`ingest/space.py`) runs at every queue point and again in the worker before the first write: for a Parquet source of S bytes, (2·S + min(T, S) + S if copied) × `CALOSRV_SPACE_CHECK_MULTIPLIER`, T the spill cap. A referenced 101 GB folder needs 303 GB free.
    - **Every ingest leaves a log** (`ingest/telemetry.py`): `data/ingest-logs/<table>/<UTC stamp>_<job_id>_<mode>.log` and a `.json` summary of the stages, peak RSS and spill, free disk and DuckDB file sizes, kept indefinitely. The JSON of one real 10× ingest is the measurement the server's hardware and spill cap are to be fixed from; until it exists, every 10× figure is an extrapolation and is said to be one.
  - **Three input schemas, three pages.**
    - The service ingests three schemas, as CSV or Parquet, from the drop folder or the Admin upload (a two-shower table also as a dataset folder, from the drop folder or Already on the server, never through the browser upload):
      - `hits_all_models`, one kind in two layouts: **v1**, two showers, 99 columns; and **v2**, 69 columns, as `tools/pack_hits.py` packages it. v2 leaves out three groups, by the decisions of 2026-11-28: the six exactly derivable columns (`incoming_momentum_bin_A/B`, `angle_{local,trans}_true`, `energy_{local,trans}_true`), which the archive's read view adds back (the bins as ⌊p⌋); the 18 voxel-weighted `*_gradcam_energy` / `*_shapcam_energy` maps, which no panel reads and which cannot be rebuilt (the energy-weighted channels come from the raw CAM columns times the hit energy); and the six per-shower frame columns (`x/y/z_trans`, `x/y/z_local`), which calosrv rebuilds at ingest (`ingest/frames.py`, identical to the packer's `rebuild_sql`; agreement with the producer's columns 0.92 µm, against 48 mm cells). v1 stays accepted, and a re-ingest may change layout within the kind;
      - `standalone_hits` v3: one shower, one row per cell, 21 columns;
      - `standalone_events` v3: the 59-column event-level aggregate of `core.calc_all_features_v3`.
    - Two-shower experiments are at derived version 3: a hit has no φ within 1 µm of its frame's axis and no θ within 1 µm of its origin (`db/group1.py` `DIRECTION_FLOOR_MM`; 0.007% of hits sit there, where a stored 10⁻¹³ mm is noise and the direction arbitrary), and −0.0 is read as +0.0 so φ is `atan2(y + 0.0, x + 0.0)`. A version-2 experiment is served as before with every panel open, and Admin offers Rebuild to apply these rules; below version 2 the seven panels that need the Group-1, layer and profile tables stay shut.
    - What each kind serves is decided in one place, `calosrv/query/capabilities.py`. Every card a kind cannot serve says why.
    - Page 1 (`/`, Physics) holds two subpages (§5, "The Physics page's two subpages"): Entire selection, the 4-grid diagnostic of §5, the compare-frames view and the physics section below it, under E₁, E₂ and D; and the Event viewer, one event's Event Inspector drawn from the whole experiment under the particle filter. Page 2 (`/models`, Models) holds the network and XGBoost analysis, the feature explorer and the 3-D views, in three subpages (Views, Distillations, Performance) and a catalogue of the training report's benchmarks. Both read one API and one URL hash.
    - Page 3 (`/methodology`, Methodology) is one journal-style article on how every panel of the other two is computed and drawn. It carries the same hash and writes no view key of its own; see §5.
  - **XGBoost runs in the service, never in the browser.**
    - The notebooks' regressors live in `xgboost_models/`, one per species, task and seed; the s1 models are used. A folder scan (`CALOSRV_MODEL_DIR`) finds them and pairs each with the aggregate experiment of the same species and seed.
    - A background job reproduces the notebooks' analyses and stores the results in DuckDB: the hold-out predictions, the 5-fold refit, the thresholded classification, the depth-3 surrogate tree and the gain importance.
    - `/api/xgboost` serves pre-aggregated views of them under the same 100 KB rule.
  - The frontend must **never** receive raw hit-point arrays.
  - Rationale is recorded here because a previous revision of this file prohibited FastAPI outright. That prohibition was written for architecture A and is retained as a constraint *on* A: a batch compiler must not acquire a server. It does not apply to B.

* **Still Prohibited in Both**:
  - **NEVER** use reactive application frameworks that own the UI loop: Streamlit, Dash, Gradio, Shiny, Panel, Voila.
  - **NEVER** put heavy per-request computation in the browser for architecture B, or a server behind architecture A.
* **Approved Visualization Engines**:
  - **Python**: Plotly, Altair, Bokeh, or direct HTML/JS compilation.
  - **JavaScript/TypeScript**: Apache ECharts, D3.js, Observable Plot.
  - Third-party JS must be **vendored**, not loaded from a CDN, so the interface works offline and air-gapped.
* **Localization**: All user-facing text, plot axes, labels, tooltips, data tables, and legends must be in **English only**.

Sections 2 through 5 below apply **identically to both architectures**.

---

## 2. Scientific Rigor & Perceptual Integrity

* **Zero Axis Distortion**:
  - Bar charts and probability density functions must start strictly at zero.
  - Truncated scales for continuous distributions must include explicit break indicators or offset labels.
  - Dual y-axes are strictly prohibited unless representing exact, deterministic physical unit conversions.
  - Detector geometry axes ($X, Y, Z$) must preserve isometric 1:1 aspect ratios to prevent spatial deformation.
    - **Under zoom** (`panels/projection.js` `shapeToCard`; Martin's decision, 2026-11-08): an isometric panel's plot is letterboxed from the displayed window, never from the full extent, so 1:1 holds at every zoom whatever the window's shape. A zoomed window (wheel, Auto-fit RoI, a zoom kept across a selection, a relayout) is shaped to the card's own plot aspect within the extent, so zooming into a strip grows the plot into the card instead of magnifying a sliver: the electron D-frame entry strip with D ≥ 80 mm is 439 × 26 px at rest and 439 × 70 px after six notches, at 0.249 px/mm on both axes. A pan keeps both spans; a zoom out ends at the full extent.
* **Uncertainty by Default**:
  - Aggregated metrics must never be plotted as naked point estimates.
  - Always encode dispersion: standard deviations ($\sigma$), fitted Gaussian curves, confidence intervals, or probability density bands.
  - **A whisker encodes the uncertainty of an aggregate, never the dispersion of the sample.** A capped whisker on a plotted statistic is reserved for its standard error or a confidence interval built from it — at small $N$ the Student-$t$ interval $\bar x \pm t_{0.975,\,n-1}\,s/\sqrt{n}$, not a normal approximation, which understates the half-width by 2.2× at $N = 3$. Sample dispersion is a different quantity answering a different question and gets a different mark: an uncapped shaded range bar behind the marker, or nothing at all when the individual observations are already drawn. The two differ by $\sqrt{N}$, are indistinguishable by shape once a reader has seen both conventions, and so each must name its quantity in its tooltip.
  - **Recorded exception: documented benchmark point estimates** (`calosrv/static/js/catalog/benchmarks.js`, pinned to `models_performance.md` by `tests/test_benchmark_catalog.py`; Martin's decision, 2026-11-05).
    - **What.** The catalogue cards of the Models page draw the training report's numbers as reported point estimates.
    - **Why:** the report gives no dispersion, and a number that carries none cannot be given one by the dashboard. An interval built from a validation count, or from the 5/10/15 GeV windows' n (training split included, so it can exceed the particles), would be fabricated.
    - **The rules:**
      - no interval is fabricated or derived;
      - every mark names its N, or says the N is not reported;
      - every catalogue card's Details button carries the hazard "no interval reported";
      - every report number is shown with the report's printed decimals, so a reader sees its rounding, and differences smaller than that rounding are not resolved;
      - a qualified value ("< 0", "≈ 0", "~1 050", "no formula") keeps its qualifier and is never coerced to a number.
  - **Recorded exception: transcribed literature reference curves** (`calosrv/static/js/catalog/resolution_refs.js`, pinned to `resolution_references.md` by `tests/test_resolution_refs.py`; Martin's decision, 2026-11-10).
    - **Under every estimator** (Martin's override at approval, 2026-11-12: the reference ECCE figure plots MAE/E against these curves). The curves are drawn under all three estimators of the resolution card. Under Median |rel. err.| each curve and each ratio against one carries, verbatim, "Note: comparing Median |rel. err.| against a σ/E literature curve (for unbiased Gaussian errors, median|R − 1| = 0.6745·σ/E; use Robust σ (IQR) for a σ-scaled comparison)." and its Details button the hazard "median rel. against σ/E curve"; never under robust or sample.
    - **What.** The energy-resolution card's E view (§5) draws either of two curves or both (both by default) and divides its ratio panel by one of them: π± σ/E = 27.2%/√E ⊕ 1.0% and e± σ/E = 14.0%/√E ⊕ 0.4%. Both are transcribed from the legend of Martin's figure "ECCE G4 simulation — Dual-Readout Inlay, 2.55 < η < 3.98, with models S1 and S2".
    - **Why:** the figure prints no uncertainty for either curve and names no source publication. A number that carries no uncertainty cannot be given one by the dashboard.
    - **The rules:**
      - no interval is fabricated or derived;
      - every curve, and every ratio taken against one, says "no interval reported" (tooltip, drawer, hazard);
      - the legend's printed decimals are kept;
      - the card writes each curve as the figure's legend prints it, with no % sign by the values: "σ/E = 27.2/√E ⊕ 1.0" (`resolution_refs.js` `referenceEquation`; Martin's request, 2026-11-15). σ/E is in percent and E in GeV, as on the card's axes; the tooltips, the drawer and the button titles say so (`REFERENCE_UNITS`);
      - a curve never sets a range;
      - the drawer says the curves describe that simulation's particles in its η range, never this dataset's detector.
    - **Left out on purpose:** the figure's Yellow Report requirement bands, whose parameters it does not print, and its digitized points.
  - **Recorded exception: the E view's fitted curves carry no band** (`panels/resolution_scaling.js` `energyModel`; Martin's directive, 2026-11-15).
    - **What.** On the energy-resolution card's E (GeV) + ratio view (§5), each series draws one fitted curve on each panel, with no 95% confidence band round it, neither a wash nor its outline edges.
    - **Why:** two curves per series, each with its band and, where a band was wide, its two outline edges, read as several competing lines. The reference ECCE figure draws one curve per series.
    - **Where the uncertainty stays:**
      - every window keeps its 95% whisker, on both panels;
      - the curve's tooltip gives each term with its SE (scaled by S), χ²/ν, S and the correlations ρ, and the fit table the terms with their SEs, χ²/ν and S (it has no ρ column);
      - a provisional fit, or one whose form does not describe its windows, is drawn faded;
      - the drawer says once that no band is drawn on this view, and where the fit's errors are.
    - **No hazard.** It raises none: the reader's numbers are all still on the card.
    - **Untouched:** the 1/√E view draws its fits with their bands, as before.
* **Display Ranges Follow Robust Evidence**:
  - An axis range, a colour-scale bound or a histogram range is computed **only from the series that carry real statistical weight**. A fitted curve peaks at $1/(\sigma\sqrt{2\pi})$, so letting an under-powered slice set the scale flattens every well-measured series in service of the least reliable one. Measured on this panel: two 10-event slices peaked at 2.52 and 2.09 GeV⁻¹ against a robust maximum of 0.38, which would have compressed four well-measured slices into the bottom 15% of the canvas.
  - Under-powered estimates adapt to the established range. Where one overflows it, **clip it and say so**: an out-of-bounds indicator at the overflow, the true value in its tooltip, and a count in the panel's Details drawer (the former footnote) — the same disclosure discipline the percentile-clipping rule below demands.
  - A range taken from weak evidence because nothing stronger is present must be labelled **provisional** on the axis itself.
* **Density Estimation Needs Statistics**:
  - **Reported numbers and drawn marks are gated separately, because a table cell makes no claim about shape and a smooth curve does.** Conflating the two is what previously left a fourteen-event slice reporting em-dashes for a mean and width that were perfectly computable. Five thresholds, each justified on its own terms:

    | Floor | Gates | Why |
    |---|---|---|
    | $N \ge 2$ | $\mu$, $\sigma$, $\sigma/\mu$ **as reported numbers** | at $N = 2$ the sample width is one pairwise difference with a single degree of freedom — weak, not undefined, and labelled as such |
    | $N \ge 8$ | the continuous parametric density **curve** | below this a curve asserts a shape the sample cannot constrain |
    | $N \ge 15$ | the **density histogram** | the spike comb below |
    | $N \ge 15$ | the iterated $\pm 2.5\sigma$ **core refit** | it needs a populated tail to cut, and its truncation de-biasing must be applied *only* when the window actually excluded events |
    | $N \ge 20$ | the **robust width and Gaussian-shape verdict** | `np.percentile` on a handful of points interpolates between individual events, so the flag would fire at random. Below it the verdict is *untestable*, never a reassuring "Gaussian" |

  - **Scope of the $N \ge 8$ curve floor.** It governs a continuous density *estimated from a sample of per-event values*: a 1-D distribution whose shape the curve claims. It does not cover a **fixed-bandwidth spatial display reconstruction below the cell size**, such as the canonical Continuous Field (`calosrv/grid/kernel.py`): a Gaussian of $\sigma = 10$ mm (11.5 mm RMS per 20 mm accumulation bin, against a 48 mm cell) or the bilinear tent. That kernel's bandwidth is fixed by the accumulation grid rather than fitted to the events' values: one of two stated widths, chosen by a fixed $N$ gate, so it claims no shape the sample would have to constrain. It conserves energy and cannot raise any bin above the raw peak. It therefore runs at any $N$, with its kernel, $\sigma$ and $N$ gate stated on the panel. A small selection gets the provisional-range label and the kernel disclosure instead of a withheld picture.
  - A `density=True` histogram normalises by $N \times \text{bin width}$. Once the bins are finer than the spacing between events, each occupied bin holds exactly one event and reports a height of $1/(N \cdot w)$ — a comb of tall spikes whose height is set by the *binning*, not by the distribution. This argument is about the **histogram**, and it does not extend to the fit.
  - Below the histogram floor, draw the individual events plus the summary markers, and state which estimator produced the quoted numbers. **Never leave an event strip standing against an empty probability-density grid**: with no estimable density the axis is left unlabelled and the panel says so, rather than showing a 0–1 scale nothing on the plot is measured against.
  - Any mark placed on the density axis at a height that is **not** a density — an event strip, an error bar, a summary marker — lives in a tinted, captioned band with a rule along its top edge, and every tooltip in that band says its vertical position is a drawing offset. This is one axis with a reserved zone, not a second scale.
  - Below the core-refit floor, $\sigma$ must be quoted **with its own standard error and its asymmetric 95% interval**. At $N = 3$ the true $\sigma$ lies in $[0.52\hat\sigma,\ 6.29\hat\sigma]$, so a bare number with three decimals is the misleading presentation, not the honest one. Report the bias factor $c_4(N)$ too: $\text{ddof}=1$ makes the *variance* unbiased, not the standard deviation, which still runs 11.4% low at $N = 3$.
  - Above the histogram threshold, let the bin count follow the sample size (Rice rule, $\lceil 2N^{1/3} \rceil$, clamped to 8–120), driven by the **smallest slice whose histogram is drawn** so all slices can share one binning and still be comparable bin by bin.
    - **Recorded exception: prediction residuals take the Freedman–Diaconis width.**
      - **Where:** the Models page's residual cards (`calosrv/stats/histogram.py` `freedman_diaconis_bins`).
      - **The rule:**
        - the widest Freedman–Diaconis width among the drawn showers, within the same 8–120 clamp;
        - Rice again when no shower has an interquartile range.
      - **Why:** a residual's heavy tail stretches the 1st–99th display range. Rice's count then put the whole Gaussian core into one bin under a curve 3.5× taller. Measured on the XGBoost momentum residuals: 8 bins of 0.25, against σ_core = 0.033.
      - **Disclosure:** the payload names the rule (`residual.axis.bin_rule`, `bin_width`), and the drawer states the exception.
  - **A curve drawn over a histogram shares its normalisation.**
    - **The rule:** the core Gaussian's area is the number of events it describes, divided by the count the histogram normalises by (`calosrv/query/energy.py` `build_series`).
      - When the iterated ±2.5σ window cut events, that number is n_core / (2Φ(2.5k) − 1). The window sits at 2.5 *truncated* widths, while the curve is drawn with the de-biased σ, so the coverage is 0.98078, not 2Φ(2.5) − 1.
      - Otherwise it is n / n_in_range.
    - **Without a histogram**, the curve keeps unit area.
    - **Why:** a unit-area curve over a histogram of every event overstated the core's density by 1.32× on the XGBoost momentum residuals, where 47 of 62 events are in the core.
    - **Disclosure:** the curve's tooltip names its area, and the drawers say so.
  - Widths are the unbiased sample estimator, $\text{ddof} = 1$, in **both** architectures. The population form understates $\sigma$ by $\sqrt{1 - 1/N}$: 18% at $N = 3$, 6% at $N = 8$, below 0.3% above a few hundred events — so nothing at the scale the reference notebook worked at moves, and the small slices stop being quietly optimistic. `calosrv` additionally reports a $\text{ddof} = 0$ width so the notebook stays directly comparable, and a test asserts the two halves never quote different $\sigma$ for one sample.
* **Never Average a Circular Quantity**:
  - Azimuth $\phi$ wraps, so its arithmetic mean is meaningless. Measured on the production file, the mean resultant length $\bar R$ of `incoming_phi_A` is 0.012 over the full dataset, 0.042 for a 122-event momentum window, and 0.178 even for 7 events: the direction is near-uniform at every selection size reachable through the filters.
  - Therefore **never draw a single "average trajectory"**. It would point in an arbitrary direction while looking authoritative. Draw the individual per-event trajectories when few enough to read (≤ 50 events), and otherwise state $\bar R$ on the panel and draw nothing.
  - The same caution applies to any ensemble mean of a *position*: averaging the transverse centroid across a handful of showers that sit in different places has no common centre to converge on. The energy-weighted shower axis is an ensemble statistic and is only meaningful with many events.
  - **The one sanctioned exception is an averaged direction drawn after SE(3) co-registration into the Separation-Aligned (D-Frame), API `canonical` — the centre-of-separation frame, hereafter the D-frame** (`calosrv/grid/frame.py`, `calosrv/query/ensemble.py`). Once every event is translated to the midpoint of its two back-projected entry points and rotated so the A→B separation lies along $+x'$, the directions become coherent: measured on production `hits_all_models.csv`, the transverse mean resultant length $\bar R'$ is 0.78–0.82 for well-separated showers (D 2700–3000 mm, N = 500) and 0.12 for overlapping ones (D 20–40 mm, N = 950, every event below the 80 mm ill-conditioning threshold; Rayleigh $p \approx 5 \times 10^{-7}$), against 0.012 in the absolute (detector) frame. (On v37 the overlapping figure was 0.34.) That measurement, not the change of coordinates, is what licenses the mark, and it is re-measured on every response. The drawn axis must carry its **dispersion band** (sample SD of the per-event slopes, an uncapped shaded wedge) and its **Student-$t$ 95% mean envelope** as two separate, named marks; $\bar R'$, the Rayleigh $p = \exp(-N \bar R'^2)$ and $N$ are always printed beside it, and an axis with $p > 0.05$ is drawn faded, never hidden. Numbers are reported from $N \ge 2$ and marks are gated as the low-N table in `README.md` / `plan.md` describes: a single event gets its own two lines labelled as such with no band; below $N = 20$ the coherence is labelled weak and the fitted ranges provisional. The absolute-frame prohibition above is unchanged.
  - **An ill-conditioned majority is said on the card** (`grid/frame.py` `ILL_CONDITIONED_MAJORITY`; Martin's decision, 2026-11-08).
    - **What:** when more than half of a selection's events enter closer than 80 mm apart, the frame cannot separate their showers and draws them superimposed about the origin. Measured: 96.6% on the electron and 97.5% on the muon two-shower files, against 32.3% on production.
    - **How it is said:**
      - the frame block carries `ill_conditioned_share` and `ill_conditioned_majority`;
      - the entry tag carries an amber chip ("97% enter < 80 mm apart", the full sentence in its title);
      - the three D-frame Details buttons carry the hazard "mostly ill-conditioned frame";
      - the notice, the drawers and the Disclosures give the count with its share, never a bare count worded as a minority caveat.
    - **Never promised:** ill-conditioning is judged on the entry separation D_entry, so raising D's lower bound selects better-separated pairs but need not remove it (electron with D ≥ 80 mm still has 25% below 80 mm).
  - **Recorded exception: the windowed ensemble axis of the absolute frame** (`calosrv/query/window_axis.py`, `GET /api/window-axis`). The azimuth is uniform over the face but not random. Measured on production `hits_all_models.csv`: every shower's incident direction points at the detector origin — its azimuth equals the azimuth of its own position, φ = atan2(y, x) with R̄ = 1.000, and tan θ · z = r (the 3-D centroid's r / tan θ is 3,860 mm against its own z of 3,892 mm), residual 1.8° SD against that radial line (`summary.pointing`, reported on every lab and D-frame response). The azimuth is uniform only because the entry positions are, so the showers entering one window share a direction: in 300 mm windows of the entry position (262 windows with N ≥ 20) the median R̄(φ) is 0.999 and the mean lean over the depth is 346 mm against a 33 mm dispersion band. Therefore, when a depth panel is zoomed to a transverse window narrower than the detector, the mean trajectory of the selected events whose back-projected entry point lies in that window is drawn, with the sample SD of their per-event trajectories at each depth as an uncapped band and the Student-$t$ 95% interval of the mean as a thin envelope, two separate named marks. The gate is the lean against the fan, $|\bar s| \ge \text{SD}(s)$, drawn faded otherwise with the reason stated; the Rayleigh test is reported but not used as the gate, because a strip across the face flips the azimuth while the projected slope stays coherent. The low-N table applies unchanged. Nothing of the kind is drawn at full extent, where the prohibition above stands, and the per-layer energy centroid the depth panels draw for larger selections is named *centre of deposited energy*, a property of the summed picture, never a direction. Part of the D-frame band is this geometry, and its drawer says so.
  - **The aggregate's `avg_phi` is not a direction.** In `standalone_events` v3 and in the XGBoost inputs, it is `core.calc_all_features_v3`'s *arithmetic* mean of the hits' φ.
    - It is offered for parity with the producer's file and the models only.
    - It is flagged circular and never drawn as a direction.
    - Its correlation cells are hatched. They carry Mardia's circular–linear R, or r_c with another azimuth, beside the notebook's linear r.
    - The hit kinds offer `avg_phi_circ`, the mean direction atan2(Σ sin φ, Σ cos φ), which only per-hit sums can give. They also offer `angular_spread_circ` beside core's `angular_spread`, whose linear SD of φ the ±π cut inflates.
    - The angle model's predicted φ is never coloured or averaged linearly on the XGBoost surrogate card. Its boxes print a circular mean, with R̄, behind a Rayleigh gate.
* **Perceptual Uniformity**:
  - Use strictly colorblind-safe palettes: **Viridis**, **Cividis**, **Plasma**, **Turbo**, or **ColorBrewer**.
  - **STRICTLY FORBIDDEN**: Rainbow, Jet, or non-monotonic spectral colormaps.
  - **A signed quantity takes a diverging ramp, symmetric about zero.** Shap-CAM attributions are signed: 11–64% of hits are negative, per network and frame, on the production file. A sequential ramp or a [0, 1] bound would fold every negative attribution into "no attention", and a logarithm cannot take a sign. Raw Shap-CAM is therefore drawn linear on [−1, +1] and its energy-weighted sum on a signed logarithmic ramp ±(10⁻³ … 1) of the selection's peak |value|, on the ColorBrewer **PuOr** diverging palette (orange negative, purple positive) and never on a sequential one. Bins with |value| below 10⁻³ of the peak are transparent and counted, as the density floor is; nothing is clipped.
    - **On the dark screen PuOr is folded; print keeps the standard scheme.** Measured against the `#1c2128` card, standard PuOr's strongest colours vanish (`#2d004b` at 1.07:1, `#7f3b08` at 1.95:1 WCAG contrast) and its `#f7f7f7` centre makes a bright halo round every near-zero bin. On screen each arm therefore runs from the card outwards through PuOr's own colours, brightness rising with |value| and hue alone giving the sign; the first 3:1 colour of each arm (`#b35806` 3.3:1, `#8073ac` 3.8:1) sits at 10^−2.5 of the peak, where the taper above the transparent band reaches full opacity, so nothing a reader is asked to see is drawn below 3:1. The arms' other anchors are placed by CIE lightness, so equal |value| of either sign reads equally bright (mirrored codes agree to 15% in contrast on the signed log, 9% on the linear ramp). Raw Shap-CAM puts zero at border grey `#30363d`, so a populated zero stays distinct from an empty bin. Print keeps the standard 11-class scheme, whose light centre marks zero on white paper. Measure any new palette's anchors against the card before adopting it.
    - **On the light screen PuOr keeps its standard direction, re-anchored** (`palette.js` `puor_light`, `puor_light_linear`).
      - **Why:** on the `#ffffff` card the standard order already raises contrast with |value|, but its pastels sit below 3:1 over the lower two decades of the signed log.
      - **How:** each arm runs from the card outwards through PuOr's own colours in their standard order.
        - Its first 3:1 colour (`#d37610` 3.30:1, `#9287b9` 3.29:1, points on PuOr's path at one L*) sits at 10^−2.5 of the peak, as on the dark card.
        - It ends at `#7f3b08` and `#603b91`, both L* 33.3. The purple arm stops short of `#2d004b`, which would break the mirror.
        - Anchors are placed by CIE lightness: mirrored codes agree within 1.5% in contrast on the signed log and 1.8% on the linear ramp.
      - **Zero:** raw Shap-CAM and the correlation matrix put it at the light border `#d0d7de` (1.45:1, as `#30363d` is 1.33:1 on the dark card), so a populated zero stays distinct from an empty bin.
  - **On the dark screen, every sequential ramp is drawn on its 3:1 run against the card.**
    - **Why:** Viridis' own first colour is 1.06:1 on the `#1c2128` card. A populated bin, or a floating 3-D cube, at the bottom of the ramp would vanish while being drawn: up to 58% of an event's cubes did.
    - **Where:** every on-screen sequential ramp, and its legend:
      - both pages' spatial rasters and the Event Inspector;
      - the Models page's paired projections, 3-D cubes, 2-D histograms and surrogate tree;
      - the ordered series colours (`seriesStops`).
    - **How:** each is painted on its palette's longest run at ≥ 3:1 against the card (`static/js/scale.js` `legibleSpan`, built on `chart_panel.legibleRamp`).
      - Viridis runs from t = 0.376 to 1.
      - A tapered relative ramp reaches the run's first colour at the taper's full-opacity point.
      - Raw Shap-CAM cubes start each arm at 3:1.
    - **Print and the exporter** keep the full ramp in the palette's standard direction, from either screen theme.
    - **Disclosure:** the drawers say where the screen ramp starts.
  - **On the light screen each colour-map slot draws a ramp made for white** (`palette.js` `viridis_light`, `cividis_light`, `plasma_light`, `turbo_light`; `scale.js` `screenPalette`; Martin's directive, 2026-10-30).
    - **Why:** no dark-ground or paper ramp survives a white card.
      - Viridis' and Plasma's yellow ends vanish there (1.26:1 and 1.15:1).
      - Turned round onto white, they fade in through a yellow fringe round every shower, and Cividis muddies to khaki-grey.
      - Cut to its 3:1 run, Turbo keeps only its orange end.
    - **The ramps:** ColorBrewer colours, evenly spaced and interpolated in CIELAB.
      - Each runs from a pale tint at the display floor to a deep tone at the peak, so contrast with the card rises with the value: Martin's "contrast rises with value" of 2026-10-30, by construction.
      - **Viridis slot:** aqua, emerald-teal, azure, indigo. L* 95.8 to 13.4.
      - **Cividis slot:** ice-azure to navy in one hue. L* 95.5 to 7.6.
      - **Plasma slot:** apricot, coral-red, plum. L* 95.4 to 12.7.
      - **Turbo slot:** ice and pale sky through cerulean, emerald, amber and vermilion to garnet. Like Turbo its lightness is not monotone, so it is never the default and never colour-vision-safe. Its peak is 13.2:1. The ice `#ebf3fb` leads it in, so its bottom decade stays pale under the transfer below.
      - The three monotone ramps lose lightness at every table entry.
      - The directive's emerald `#2ca25f` was left out of the Viridis slot: at L* 59.2 against `#1d91c0`'s 56.4, either spacing gave a lightness rise or a hue contour.
    - **A continuous raster spans its ramp in full** (`field: true`: the 2 × 2, compare frames, the Event Inspector, the paired projections).
      - Its floor takes the palest tint, and its peak the deepest tone.
      - A bin sits among its neighbours, and a faint halo should read faint.
    - **On a log scale a light raster goes through a transfer made for white** (`scale.js` `LIGHT_FIELD_GAMMA`, `lightField`; Martin's directive, 2026-10-30).
      - **Why:** taken linearly, a bin at 1% of the peak sat a third of the way to the deepest tone, so the faint spray round a shower flooded the card with mid-tones and the core read as a bruise.
      - **The transfer:** a bin a fraction t up the scale is drawn t^1.85 of the way along the ramp. On the three-decade relative ramp the bottom decade takes the palest 13% (L* 96 to 88 on every slot) and the top decade the deepest 53%.
      - **The fade:** the floor fades into the card over 0.8 decade, 10^−3 to 10^−2.2 of the reference (`LIGHT_FIELD_FADE_DECADES`), not half a decade.
      - **The colour bar** is drawn from the same table and alphas, so a colour reads off it at its own place.
      - **Untouched:** linear scales (Grad-CAM's [0, 1]), the signed PuOr ramps (half a decade, where their arms reach 3:1), the marks that stand alone, the dark card and print.
    - **The 3:1 rule still governs every mark that stands alone on the card:** a series line or bar, a 2-D histogram cell, a surrogate-tree leaf, text.
      - Each takes its slot ramp's run at ≥ 3:1: Viridis slot from t = 0.537, Cividis 0.384, Plasma 0.420, Turbo's longest 0.722–1.
    - **A 3-D cube on the light screen takes the 2-D rasters' colour map exactly** (`voxels.js` `cubesAsRasters`; Martin's directive, 2026-10-31).
      - **Why:** cut to their 3:1 runs, the ramps lost their pale ends (the Viridis slot kept 0.537–1, Turbo 0.722–1, each raw Shap-CAM arm started at 3:1), so the cubes read in a few deep tones that matched no bin of the projections beside them.
      - **How:** the cube table and the 3-D colour bar are the raster's (`field: true`): the slot's ramp in full, through the light transfer and its 0.8-decade fade on a log scale; the light PuOr unfolded, raw Shap-CAM zero in the border grey.
      - **Untouched:** the dark card's cubes keep their 3:1 run and folded arms (the dark golden pins them); the species palette.
    - **Overlays on the raster** (Martin's directive, 2026-10-30):
      - **Nothing is laid under them.** A white casing, tried first, fused the anchors, bars and centroids of the narrow D–Y′ strip into one white blob and banded the dashed axes through the core. `THEME.markCasing` is retired: null in every theme, kept only because the dark golden holds every dark token.
      - **An ensemble or windowed axis** is one 1.25 px dashed line in its shower's colour (`projection.js` `LIGHT_AXIS_WIDTH`).
      - **A strip draws small marks.** On a plot under 70 px tall, such as the D–Y′ entrance strip of a widely separated pair, the anchor rings are 8 px, the centroids 6 px, the bars and lines at most 1.2 px and no outline above 1 px (`canonical_overlays.js` `stripMarks`), so the two showers' marks never meet.
      - **An ensemble axis's two wedges** are faint washes carried by their outlines (`THEME.wedgeAlpha` 0.05 against the dark card's 0.18, scaled 0.6 and 1.4 as there):
        - the spread at 0.03 with dashed long sides;
        - the 95% envelope of the mean, which at N = 2 spans the panel, at 0.07 with thin solid ones.
    - **Print and the exporter** keep the standard ramps, taken linearly in log density to print's hard floor, and the marks at their usual sizes.
    - **Disclosure:** the drawers name the slot's light ramp, say a raster spans it in full and state the transfer and its fade; the colour-map options say what each slot draws on the light theme.
  - **Every rendered negative number is set with the minus sign U+2212**, never the ASCII hyphen: axis ticks, colour-scale ends, tooltips, captions, footnotes, server notices and exported SVG text (`static/js/format.js`, `calosrv/text.py`). JSON numbers are untouched.
* **Tuftean Data-Ink Optimization**:
  - Eliminate decorative chartjunk, 3D projections, heavy borders, redundant legends, and non-informative gridlines.
  - **Recorded exception: the orthographic 3-D views of the Models page** (`static/js/voxels.js`, `voxel_views.js`; data from `query/voxel_event.py` and `query/voxels.py`).
    - **What may be drawn in 3-D.** One event's cells, the selection's cells in the Absolute frame, and the selection's co-registered cloud. Where the energy sits in depth and around the axis is what a reader looks for there, and two projections lose it.
    - **How it is held:**
      - an orthographic camera, never perspective;
      - one scale on all three axes, 1:1:1 in millimetres, with the box proportional to the physical spans;
      - in the Absolute and per-shower translated frames, cubes that are measured cells: one per cell, sized by the measured footprint and the layer pitch;
      - in Local and the D-frame, where a tilted cell cannot be drawn as a cube, axis-aligned voxels of a stated splat grid: 20 mm sub-deposit voxels for one event (coarser only where 256 voxels per axis cannot cover the shower), 40 mm voxels merged about the origin for the cloud;
      - flat shading, with no lights;
      - colour scales and display floors stated as on the 2-D panels;
      - an opening zoom fitted to the card, so no axis title leaves the canvas.
    - **Why.** Occlusion and foreshortening make a 3-D view unreadable as a measurement. It orients, and the numbers live elsewhere:
      - every 3-D card stands beside its three paired 2-D projections, which carry the quantities and are the exportable figures;
      - the 3-D card has no export;
      - a page holds at most two WebGL contexts, and the card says so where WebGL is unavailable.
  - Maintain a high-contrast scientific dark theme: canvas `#0d1117` / `#161b22`, card panels `#1c2128`, borders `#30363d`, text `#e6edf3` / `#8b949e`.
  - **An optional light theme sits beside it** (the header toggle, §5).
    - **Tokens:** canvas `#f6f8fa` / `#ffffff`, card panels `#ffffff`, borders `#d0d7de`, text `#111827` / `#59636e`, the showers `#a3186b` / `#0b5fbe`.
    - **Where they live:** the `css/tokens.css` light block (inside `@media screen`) and `scale.js` `SCREEN_LIGHT`, which a test keeps equal.
    - **The rules:** every rule of this section holds on its card as on the dark one, measured against it. Text clears 4.5:1 on every ground it is drawn on. One exception: a continuous raster, and a 3-D cube with it, spans its slot's white-grounded ramp in full, its floor a pale tint, while every other mark that stands alone keeps 3:1 (the light-screen ramp rule above).
    - **Dark mode does not move:** `tests/test_js_dark_golden.py` records every dark output as it was before the light theme.
    - **Exports:** an export is the same figure from either theme, because print overrides every screen token.
* **Outlier Clipping for Readability**:
  - These datasets contain genuine outliers, and per-hit energies span ~15 decades. Fitting an axis or colour ramp to the full data range spends nearly all of it on a handful of extreme values.
  - Default display ranges (axis limits, histogram ranges, colour-scale bounds) to the **1st–99th percentile** rather than min/max.
  - This is a decision about the *displayed range only*: nothing is removed from any aggregation, and fitted $\mu$ / $\sigma$ must state which subset they were computed on.
  - **Disclosure is mandatory.** Always report how many values fall outside the visible range, via a payload field and the panel's Details drawer (the former footnote). Silently discarding a tail violates the perceptual-integrity rules above; showing a readable range and naming what lies beyond it does not.
  - **Event windows.**
    - **Which panels:** one event's panels, meaning the Event Inspector, and the Models page's 3-D event with its three paired projections.
    - **The window:**
      - the energy-weighted 0.1st–99.9th percentile range of the event's cells;
      - padded by one cell footprint (one layer pitch along depth);
      - snapped outward to 20 mm;
      - never below 150 mm.
    - **Disclosure:** the cells outside are counted and named in the window rule.
    - **The Event Inspector** shares one half-width across its nine panels, so they stay square and directly comparable.
    - **The Models page** takes one half-width per axis (`/api/event?window=per_axis`, the default for the 3-D cubes). Otherwise a shower with a few far stray cells would be drawn in a box metres deeper than the detector.
    - **Either way**, the axes stay 1:1, and 1:1:1 in 3-D.
  - **Recorded exception: D-frame panel windows.** The X′Y′ (drawn as D–Y′), Y′Z′ and X′Z′ crops of the Separation-Aligned (D-Frame), API `canonical` — the centre-of-separation frame — are **symmetric about the origin**, $x' \in [-\Delta_x, +\Delta_x]$ and $y' \in [-\Delta_y, +\Delta_y]$, not 1st–99th percentile windows. Each half-width is the larger excursion of the energy-weighted **0.1st–99.9th** percentile of that axis. It is never below 200 mm while the range is provisional ($N < 20$): the median single-shower $|y'|$ p98 of the entrance slab, one shower's own extent. Above that it is never below two cell footprints (100 mm), the physical resolution, because robust low-energy slices are narrower than one shower's p98: on production v37, $E_1, E_2 < 1$ GeV ($N = 468$) measures $y' \pm 80$ mm and $< 2$ GeV ($N = 691$) $\pm 160$ mm. It is snapped outward to whole 20 mm bins (`calosrv/query/window.py: symmetric_axis`).
    - **Why:** those panels do not draw below $10^{-3}\,\rho_\text{ref}$. On production v37 a 1–99 crop cut the shower halo where it was still **15–110× above that floor**, leaving 14–99% of the X′Y′ boundary bins above it, so the colour stopped at the window edge and looked like the edge of the shower. At 0.1–99.9, 2–11% of the boundary bins lie above the floor. Across seven production selections from $N = 3$ to the full 20 143 events, 0.12–0.33% of the X′Y′ energy falls outside the window.
    - **Why centred:** the origin is the midpoint of the two entry anchors, so a centred window keeps it in the middle of the panel.
    - **The x′ cap** (`calosrv/query/window.py` `cap_axis`; Martin's decision, 2026-11-08).
      - **Why:** along x′ the D-frame stacks overlapping pairs at the origin and separated pairs at ±D/2. On the electron and muon two-shower files, where 96.6% / 97.5% of the events enter closer than 80 mm apart, the ~3% separated minority pushed the 0.1–99.9 half-width to ±1,740 / ±1,820 mm, while averaged over the selection their density sits below the $10^{-3}$ floor. The drawn field ended at ±186 mm, 89% of the entry panel was transparent, and 1:1 made it a 12.4 : 1 (muon 18.2 : 1) strip.
      - **The rule:** on the x′ axis of X′Y′ and X′Z′ only, the half-width is the smaller of the percentile rule's and the drawn field's extent.
        - The drawn field: raw 20 mm bins at or above $10^{-3}\,\rho_\text{ref}$, $\rho_\text{ref}$ the selection's raw peak of the panel group (under `rho_norm=dataset` the smaller of the selection's and the dataset's). An energy-weighted CAM channel adds its own mask, a mean CAM channel in Native Grid draws every bin with hits, and a pooled depth axis adds its own.
        - Components bridge undrawn runs up to one cell footprint (`WINDOW_CAP_GAP_FOOTPRINTS`). A component under 0.1% of the drawn energy (`CAP_ISLAND_SHARE`) is an island and does not set the cap; a selection with nothing at the origin is capped at its outer components' edge.
        - The limit adds the Continuous Field kernel's reach (tent 20 mm, Gaussian 120 mm) in both display modes, so the Native Grid audit view crops exactly as Continuous Field does; it is snapped outward to 20 mm, never below the floors above. The cap only tightens.
        - Untouched: the y′ axes, depth and the per-shower frames.
      - **Measured** (2026-11-08, full selections): electron X′Y′ ±1,740 → ±220 mm (12.4 : 1 → 1.6 : 1), X′Z′ ±1,720 → ±240; muon ±1,820 → ±160 (18.2 : 1 → 1.6 : 1), X′Z′ ±1,980 → ±720; production `hits_all_models` unchanged (±2,420, cap not applied). The X′Y′ energy outside the window rises to 1.24% (electron) and 2.16% (muon), all of it below the floor except the muon file's 8 drawn island columns (0.076%), which are marked.
      - **Disclosure:** every drawn x′ bin beyond the final window, whether an island or the sliver the percentile rule has always cut (production: 15 bins, 0.068% of the entry energy), is counted in `frame.fit.*.cap.outside` as the channel on show draws it (`cap.mask`: the density floor; an energy-weighted CAM channel's own floor, whose window extent still takes the union; every bin with hits for a mean CAM channel in Native Grid), marked by an amber caret at the window edge (`canonical_overlays.js` `addWindowOverflow`: kept when the Marks toggle hides the marks, drawn in the export), and counted in the drawer and the frame notice. Only an applied cap's islands raise the hazard "drawn bins beyond the window".
    - **What does not change:** the disclosure duty. The energy outside each window is reported per panel, measured after display reconstruction, and the raw-grid figure travels beside it. The 1st–99th default still governs every other axis limit, histogram range and colour-scale bound.
  - **Recorded exception: the per-shower frames — Separation-Aligned (D-Frame), Local (API `local`) and the legacy per-shower translated frame (API `trans`).** *Per-shower translated* (never plain "Translated", which now names the D-frame) moves every hit by its own shower's entry point P₀ — the energy-weighted (x, y) centroid of that shower's first populated layer, at that layer's z — without rotation; *Local* then rotates it by that shower's own R(θ, φ), so its incident direction lies along +w. Both superimpose the two showers of every event at the origin, and they take the D-frame's rules rather than the absolute frame's: panel windows symmetric about the origin at the energy-weighted 0.1st–99.9th percentile, with the same floors and 20 mm snapping; the Continuous Field kernel on the transverse axes only, under the scope stated above; footprint splatting instead of point binning — exact area-weighted box overlap in *Per-shower translated*, which does not rotate, and k × k × k_z sub-deposits (k ≥ 2, k_z = 2) over the 48.27 × 48.6 mm footprint and the 20.5 mm layer pitch, rotated by R(θ, φ), in *Local*; and the comb measured on every response on the raw, uncropped accumulation raster along both transverse axes, and along depth in *Local*. Depth is each shower's own native layers counted from its first in *Per-shower translated*, and a uniform grid at the layer pitch, binned and never smoothed, in *Local*. The accumulation grid is planned per dataset from the ingest-time energy-weighted 10⁻⁴ and 0.9999 quantiles plus half a footprint, and the energy outside it is counted.
    - **Why:** measured on production `hits_all_models.csv` over seven selections from N = 3 to 20,268: a 1–99 crop leaves 22–95% of the entrance-panel boundary bins above the 10⁻³ floor (up to 21 × the floor), 0.1–99.9 leaves 0–6.4%, with 0.15–0.31% of the energy outside. No comb is measured at any N: the worst transverse lag-1 is +0.14 (*Per-shower translated*, box overlap) and +0.05 (*Local*, k × k × 2), the worst depth lag-1 +0.11. At k_z = 1 the depth lag-1 falls to +0.0003 (N = 5), which is why k_z = 2 is kept.
    - **Why centred:** the origin is every shower's own entry point.
    - **What does not change:** D is the absolute-frame 3-D centroid distance `centroid_AB_distance` in every frame; `centroid_AB_distance_trans` / `_local` compare centroids expressed in two different frames and are never a separation, and the A–B offset of the superimposed centroids is labelled an offset. No ensemble direction is drawn in either frame: *Per-shower translated* keeps the absolute-frame azimuth (R̄ = 0.012), so it draws individual trajectories from the origin for ≤ 50 events and otherwise states R̄; in *Local* every incident direction is +w by construction, so an axis or a Rayleigh statistic would carry no information, and the panel says so. The mean centroid offset from P₀ has a common centre by construction and may be drawn, with its SD as an uncapped band and its Student-t 95% interval as capped whiskers, two separate marks, gated by the D-frame's low-N table. The disclosure duty is unchanged.
* **Irregular Detector Lattices**:
  - The transverse $x$ lattice of this detector is **not uniformly spaced**: 212 distinct cell positions arranged as tight pairs 4.4 mm apart, with the pitch between pair groups alternating 43.87 / 48.27 mm. ($y$ has 104 cells alternating 48.60 / 52.40 mm; $z$ is exactly uniform at 20.5 mm over 60 layers.)
  - Therefore **never convert a bin index to a position by multiplying a pitch.** Bin indices are ordinals over the measured cell coordinates; physical placement goes through the stored coordinate arrays.
  - Panels must be sized from **physical millimetre extents**, never from matrix shape. This is what preserves the isometric 1:1 requirement above when the matrix is 212 × 104 over a near-square region.
  - Re-binning to a coarser or finer display grid must use **area-weighted overlap** (splatting), or a **stated conservative kernel operator built from it** (box ⊗ Gaussian, tent; `calosrv/grid/kernel.py`). **Never** use point binning, which aliases against the lattice and produces a periodic empty-bin comb, or point interpolation, which samples the field instead of integrating it and so does not conserve energy.
    - **What qualifies a kernel:** every weight is a difference of one source bin's cumulative mass, $W[r,c] = G_c(d_{r+1}) - G_c(d_r)$. That makes it non-negative and conservative, and on a uniform source a partition of unity. A displayed bin is then a weighted mean of raw bins and can never exceed the raw peak.
    - **Rejected:** bicubic, whose negative lobes produce negative density and overshoot the peak.
    - **Stated** means the kernel, its width and its gate travel in the payload and are printed on the panel's Details drawer.
    - **Uniform sources only:** the tent refuses a non-uniform source, so it can never be applied to the irregular lab lattice.
    - **The Longitudinal Channels' pooled depth operator is this overlap** (`grid/layer_groups.py`): the destination bins' edges are the lattice's own stored cell edges, each layer cell lies wholly inside one channel, and a pooled bin is a width-weighted mean of whole layers. It therefore never exceeds the raw per-layer peak and conserves Σ value × width (§5).
* **Staggered Transverse Lattice**:
  - One bin per cell removes empty bins on a *single* axis, but the XY plane is a product of two axes and the populated $(x, y)$ pairs are **not** the full product: adjacent x columns intersect different subsets of the y cells. Measured on the production file, adjacent native columns alternate between 46.2% and 42.3% occupancy (lag-1 autocorrelation of the detrended column profile: $-0.25$).
  - The resulting fine vertical comb is **detector segmentation, not shower structure**, and must never be presented without saying so. Area-weighted splatting to a coarser grid removes it (measured: $+0.05$ at $R = 150$, $+0.85$ at $R = 104$).
  - Do not assert that any binning scheme is artefact-free without measuring it on the actual data first.
  - **Rotating cell centres does not average the comb away.** Point-binning the co-registered cell centres of the canonical frame ($k = 1$, one deposit per cell on a 20 mm grid) was measured to leave a real footprint comb even over 20 143 events with near-uniform rotation angles ($\bar R(\psi) = 0.014$): lag-1 autocorrelation of the shower-core row $-0.26$ on the full production selection, $-0.47$ on a 221-event slice. Splatting each cell's energy as $k \times k$ sub-deposits over its measured physical footprint measures $+0.4$ to $+0.7$ from $k = 2$. Therefore $k \ge 2$ is mandatory (`MIN_SUBSAMPLE` in `grid/frame.py`), the comb statistic is measured on every canonical response with `stagger.detect` on the uncropped accumulation raster, and the payload names the value and the splat regime. The footprint itself is 48.27 × 48.6 mm, read from the populated $(ix, iy)$ occupancy — the pitch between adjacent cells sharing a row or a column — not from the sorted coordinate union, whose 4.4 mm "twins" are row-block offsets rather than cells. The 0.54 s that $k = 1$ would save on the full dataset does not buy an honest picture.
  - **Measure the comb before any display smoothing.** A smoothing kernel hides a comb without removing it. Smoothing hid a real $k = 1$ comb in **7 of 7** tests: the smoothed raster reported none where the raw accumulation raster had one.
    - The verdict is therefore always taken on the raw, uncropped accumulation raster, before any crop or display kernel. It is identical in every display mode, and the payload says where it was measured (`frame.comb.measured_on`).
    - The raw grid stays one click away as the Native Grid audit view, which shows a comb exactly as measured.
    - Never replace the measurement with one taken on the displayed field. In the Separation-Aligned (D-Frame), API `canonical`, never offer the Continuous Field kernel as a remedy for a measured comb: it hides the comb rather than removing it. (The absolute (detector) frame's area-weighted re-binning to a coarser grid, above, is measured to remove its lattice comb, and keeps its advice.)

---

## 3. External Data Ingestion & Sanitization

* **Configurable CLI Interface**:
  ```bash
  python build_dashboard.py --input data.csv --output dashboard.html
  ```
* **Validation & Hygiene**:
  - Detect and sanitize missing or unphysical values (`NaN`, `null`, `inf`, negative energies).
  - Explicitly parse and cast numeric types.
  - Verify physical unit consistency (e.g., spatial coordinates in mm, particle energies in GeV).
* **Scale Handling**:
  - For large datasets exceeding browser memory limits (>50,000 records), implement spatial binning, density grids, or LTTB (Largest-Triangle-Three-Buckets) downsampling during the build phase.
  - Ensure client-side UI filtering latency remains below 50ms.
* **Missing Column Handling**:
  - Never fabricate unverified inference outputs with arbitrary random numbers.
  - If model predictions (e.g., `E1_pred`, `E2_pred`, Grad-CAM weights) are missing from the input file, fallback cleanly to displaying ground-truth baseline references and display a prominent warning banner in the dashboard interface.

---

## 4. Response & Output Structure Requirements

Whenever generating visualization architectures, scripts, or implementations, structure the output into the following four sections:

1. **Perceptual & Statistical Audit**:
   - Provide the rationale for visual marks, coordinate scales, aspect ratios, error encodings, and selected color palettes.
2. **Execution & Data Requirements**:
   - Specify setup requirements, environment dependencies, CLI execution syntax, and expected input data schemas.
3. **Executable Script**:
   - Provide the complete, production-ready, self-contained Python or Node.js script. Do not leave placeholder functions or incomplete logic.
4. **Data Integrity Checklist**:
   - Validate compliance via an itemized checklist confirming zero axis distortion, uncertainty encoding, perceptual uniformity, and standalone execution integrity.

---

## 5. Domain Context: Calorimeter Shower Reconstruction

When working with calorimeter simulation datasets in this repository:

* **Detector Coordinates & Geometry**:
  - $Z$: Longitudinal shower depth into the calorimeter. $Z = 0$ is the entrance plane.
    - **The z convention is raw z.** Every file, the Parquet archive and every derived table keep the detector's raw z, on the one 212 × 104 × 60 lattice both hit schemas share: the first layer is at 3662.4 mm, then 60 layers at 20.5 mm. The producer's aggregate was computed on raw z.
    - `core.SHIFT_Z = 3649` mm (`ddl.CORE_SHIFT_Z_MM`) is only a display offset. It applies where a card quotes depth below the front face, labelled `z − 3649 mm` there.
    - Volumes, densities and `centroid_z` stay raw.
    - In the per-shower frames, z = 0 is each shower's own first populated layer.
    - **The Absolute depth axis is labelled Z = z − 3649** (Martin's directive, 2026-11-04).
      - **Where:** the depth panels and the 3-D views of the Absolute frame, titled `Z = z − 3649 — depth [mm]`.
      - **How:** round Z ticks over raw-z data, through ECharts' `customValues` (`scale.js` `spatialAxis`); the ensemble axis starts at Z = 0.
      - **What stays raw:** every payload, overlay and computed number. The bin readout prints both, `Z = … mm (z = … mm)`.
      - **The D-frame** keeps its own z′, zero at the first layer's centre (z′ = Z − 13.4 mm).
  - $X, Y$: Transverse coordinates perpendicular to beam entry.
  - $D$: Transverse separation distance between the entrance centroids of Shower A and Shower B at $Z = 0$.
* **Synchronized 4-Grid Diagnostic Layout**:
  - **Top-Left (XY Projection — Shower Entry, $Z = 0$)**: 2D transverse plane projection collapsing $Z$ to 0. Bins and sums energies at identical $(X, Y)$ coordinates, marking density centroids with high-contrast stars and indicating the separation vector $D$.
  - **Top-Right (YZ Projection — Longitudinal Evolution, $X \approx 0$)**: Transverse shower development along depth $Z$, outlining calorimeter fiducial boundaries and primary shower trajectory axes.
  - **Bottom-Left (XZ Projection — Lateral Evolution, $Y \approx 0$)**: Lateral shower profile along depth $Z$, maintaining identical spatial aspect ratios as the YZ plot.
  - **Bottom-Right (Reconstructed Energy Distribution vs. Separation $D$)**: Probability density curves and binned histograms across discrete separation intervals ($D$ bins). Overlays dashed single-particle benchmark distributions ("Isolated Reference (No Overlap)" for $E_1$ and $E_2$) and embeds a summary table of fitted $\mu$ and $\sigma$ parameters.
* **Interactive Control Requirements**:
  - Dual-ended sliders for $E_1$, $E_2$, and $D$ with chained Boolean AND logic. They govern Entire selection and every card (on Page 2 too: the cards, the 3-D Selection scope and the cloud), are hidden on the Event viewer, and never narrow the event pickers (Martin's decision, 2026-11-16).
  - **One slider style** (`css/controls.css`, token `--range-track` in `css/tokens.css`; Martin's approval of 2026-11-17, the res-emax report's second open item).
    - **Why:** every range input drew its unfilled track in the browser's grey, 1.44:1 on the dark card and 1.15:1 on white, and the dual sliders' track was the border, 1.33–1.42:1: under the 3:1 of §2 for a mark a reader must see.
    - **The style:** every single range input (the resolution card's E max, the 3-D slice slider, the energy-curve sliders, the grid resolution) draws a 4 px track in `--range-track`, `#6e7681` dark and `#818b98` light, and the dual sliders' thumb, a 14 px disc in the text ink with a 2 px accent rim; a focus outline and a stated disabled look. Each engine's pseudo-elements sit in rules of their own: an engine drops a whole selector list holding a pseudo-element it does not know.
    - **Measured:** dark 3.52:1 on the card, 3.77:1 on the sidebar, 4.12:1 on the canvas; light 3.45:1 on white (card and sidebar), 3.24:1 on the canvas.
    - **No filled part** on a single slider, in either engine: Chromium has no progress pseudo-element, and a fill driven by script would have to follow every programmatic change of the value. The thumb and the readout carry the value.
    - **The dual sliders** keep their own track, now in the token, and their accent fill; `:not(.dual input)` keeps the shared rules off them, so their geometry and thumbs do not move.
    - **Their fill is 2 px taller than the track** and centred on it (review R-M1), so the selected interval's edges stand against the sidebar's ground, the accent at 6.85:1 dark and 6.19:1 light. The accent and the token are only 1.8:1 apart, and no track colour clears 3:1 on the card and 3:1 from the accent at once.
  - **The Physics page's two subpages** (`static/js/physics_subpages.js`, hash key `psub`; Martin's decisions and the lead's defaults he approved, 2026-11-16).
    - **Why:** one sidebar held both the ensemble filters and the event picker, and a pinned event silently replaced the 2 × 2, so a reader could not tell whether a panel showed the whole selection or one event, nor which filter governed which.
    - **Entire selection** (`psub=selection`, the default, never written): the 2 × 2, the compare-frames view and the physics cards, under E₁, E₂ and D. Its sidebar: the filters, the frame, the display resolution, the Longitudinal Channels, the channel, the colour map, the model and its metric cards. It sends no `/api/event*` request.
    - **Event viewer** (`psub=event`): the Event Inspector's nine panels for one shower of one event, or `#event-empty` saying why none is drawn. Its sidebar: the Event Picker, the particle filter, the Longitudinal Channels (boundaries) and the colour map (palette only). It sends `/api/event*` requests only.
    - **The mode is said three ways, never by colour alone:** the selected tab, a text chip leading the status bar (`#stat-mode`), and the sidebar's own groups. The status bar carries that subpage's readouts only: the selection's counts, or the event's number, shower, p, θ, cells, deposit and Place among the candidates.
    - **Requests:** a subpage loads when first shown and again when stale (an experiment switch; Pooled changed while the viewer was on show). A switch to a fresh subpage sends nothing, and a response landing after a switch or a park draws nothing.
    - **Links:** a link naming a valid `event` and no valid `psub` opens the viewer, so every `#event=N` bookmark keeps its meaning; an explicit `psub` wins. A Methodology badge to a Physics card clears `psub`. A deep link switches to its card's subpage first.
    - **Parking:** leaving the viewer keeps its event in memory and takes `event` out of the link. Coming back redraws it from the response in hand only when nothing was in flight at the park and the particle filter has not moved; otherwise it is asked for again under the follow policy, so no caption describes another filter (review R1, 2026-11-16). An experiment switch drops it.
    - **The first draw:** entering the viewer with no event draws Pick for me once the count is in (draw 0 after an experiment switch), and the caption names the seed and the draw. At N = 0 nothing is sent and the draw waits, armed. A cleared event number never draws by itself.
    - **The aggregate** shuts the Event viewer tab: `aria-disabled`, still in the keyboard order but never activated, its reason as its title and in a visible sentence under the tab bar (`#psub-shut`). A `psub=event` link falls back to Entire selection, and the kind banner says why.
    - **Standalone hits** get the viewer with their one shower (p and θ both in the particle filter, no shower B). On Entire selection every channel and model the data lacks is greyed with the server's reason as its title and stated in `#channel-shut`. The Models page's 3-D cards say the same in a standing line, for the network channels only (Grad-CAM, Shap-CAM, segmentation error; Martin's decision, 2026-11-16): a shut Particle species option keeps its reason as its title alone, so two-shower cards show no line.
    - **A Details drawer belongs to its subpage:** a switch closes the other subpage's drawer, and returning reopens it.
    - The Event Inspector's own "Back to the ensemble" buttons are gone: the tab is the way back. The compare grid keeps its own.
  - **The particle filter and the event pickers** (`query/particle.py`, `static/js/event_picker.js`, `controls/particle_filter.js`, `GET /api/event/candidates`; Martin's decisions, 2026-11-15, and of 2026-11-16 for the pool).
    - **What.** One filter with no A/B choice: the incident momentum p (GeV) and polar angle θ of either shower.
      - θ is in degrees in the slider and the link, and converted to radians once, on the server. Every sentence writes its bounds in degrees with radians beside them, "θ in 10.0–15.0° (0.175–0.262 rad)", and the server's and the client's interval texts are equal for every bound.
      - It is a sidebar block on the Physics page's Event viewer (hidden, and counting nothing, on Entire selection) and on the Models page's Views.
      - Its keys, `particle_p_min` / `_max` and `particle_theta_min` / `_max`, are view state, never Admin defaults and never in `filterParams()`.
    - **It narrows the event pickers only:** Pick for me, Most tilted, previous / next and the 3-D card's Densest.
      - The ensemble panels and every card never read it, so no panel's numbers move.
      - The block, the Selection-scope drawers and the cloud's drawers say so.
    - **The pool**, one definition for the count, every picker, previous / next and the flag, on both pages (Martin's decision, 2026-11-16, superseding "the E₁/E₂/D selection" of 2026-11-15):
      - every event of the experiment (API `basis=experiment` on `/api/event`, `/api/event/pick` and `/api/event/candidates`): E₁, E₂ and D never narrow it;
      - the frame gate (a defined D on two showers; a direction and an entry point on one);
      - and, only while a bound is set, a shower that deposited energy with p and θ inside the bounds.
      - A request sending `basis=experiment` with an E₁/E₂/D bound or any `include_undefined_d` is a 422 naming that field, never an ignored cut. The API's default `basis=selection` keeps the 2026-11-15 pool (E₁/E₂/D ∧ frame gate ∧ particle) byte for byte for its existing callers; no page uses it.
      - Under `basis=experiment` the blocks carry `"basis": "experiment"`, `n_selection` is the experiment's event count, `in_selection` is always true, and every sentence says "events of the experiment".
    - **The rules:**
      - **Pick for me** is a seeded uniform draw: entry (draw mod N) of a permutation of the pool in event-number order (`numpy.random.default_rng(42)`). No event repeats within N consecutive draws of one pool, and (seed, draw, particle bounds) reproduces the pick. The draw counter is carried across particle commits (an E₁/E₂/D commit cannot move the pool) and restarts only on an experiment switch: a reset would replay the first entry after a commit that left the pool unchanged.
      - **Most tilted** is the local-coords notebook's rule on the pool, ranked by the matching shower's own θ. Inside a θ window the notebook's own ranking returns only the window's upper edge, which is why it is not the default.
      - **Densest** stays.
      - **Each rule's sentence says what was done** (the review's S3, 2026-11-15). At N = 1 it reads "The only one of the …". When no candidate has more hits than the mean, the tilted sentence names the service's fallback (the most hits) instead of a rule it did not apply; this moved the two-shower golden's one-event pick (DELIBERATE).
    - **N is on screen wherever a picker is.** The block's count line (on the Event viewer and on Views) gives the events, the matching showers per shower and the events where both match, and always counts the events the frame gate leaves out (57 on production); the viewer's status bar gives the event's Place, "k of N".
    - **N = 0 is a stated state,** never an error: every picker is shut with the reason as its title, and a 404 from the pick is read as that state. With a bound set, Page 2 waits for the count and sends no pick at all.
    - **The follow policy.** After a particle commit (an E₁/E₂/D commit leaves the pickers' events, counts and draw counters alone on both pages):
      - an event a picker brought (a pick, a step or a replacement) that left the pool is replaced by the next uniform draw, and the caption says so;
      - an event a link or a typed number brought is never replaced, only flagged: every event outside the pool raises the hazard "event outside the candidates", the filter on or off, and the server's warning says why (no matching shower, or never offered because the frame gate refuses it).
    - **Shower focus.** A pick, a step or a replacement draws a matching shower, the current one when it matches.
      - The Absolute 3-D view keeps Both and names the match; its projections draw the matching shower.
      - A shower chosen by hand is drawn as asked, and the caption says it does not match.
    - **2-D ↔ 3-D.** "Open in 3-D →" on the Event Inspector and "2-D ↗" on the 3-D event card are live links carrying the event, the shower and every filter. "2-D ↗" lands in the Event viewer (`psub=event`); "Open in 3-D →" keeps Page 1's `psub` and `event`, so the Physics tab returns to the viewer.
      - `event` / `shower` and `voxel_event` / `voxel_shower` stay separate keys, so neither page pins the other's event.
      - The D-frame draws no single event, so a link from it opens the Absolute frame, and its title says so.
    - **Previous / next skip the unplaceable.** The pool never holds an event the frame gate refuses, so previous / next always skip the events without D (57 on production). Such an event is drawn by typing its number and choosing shower B, and is then flagged.
    - **Measured** (production `hits_all_models`, 2026-11-15, and again under the whole-experiment pool on 2026-11-16): p 5–6 GeV gives 1,070 events (441 A, 647 B, 18 both); with θ 10–15° too, 107 (43 / 65 / 1), of the experiment's 20,325 events, 57 of them never offered. Every count takes 1–5 ms warm.
  - Display channel radio toggle, five options: "Average Hit Density (Summed Energy)", "Grad-CAM Model Attention", "Energy-weighted Grad-CAM", "Shap-CAM Attribution", "Energy-weighted Shap-CAM".
  - Reference frame control, two tiers with one stored value: a primary radio "Absolute (detector coordinates)" (API `lab`, the cold-boot default) or "Separation-Aligned (D-Frame)", and under the latter a nested radio "Translated" (API `canonical`, the D-frame) or "Local (shower-fixed)" (API `local`). The legacy per-shower translated frame (API `trans`) has no radio: a `#frame=trans` link or a saved default opens it and reveals a hidden "Per-shower translated (legacy)" sub-option while it is active. The stored value, the URL hash (`#frame=lab|canonical|local|trans`) and the admin `default_coord_system` stay the flat four-value key; `js/labels.js` `FRAME_TREE` is the one definition. The separation vector D is drawn in the Absolute frame only; D is always the absolute-frame `centroid_AB_distance`. The D-frame's entry panel writes its horizontal axis as D — the signed x′ coordinate along the A→B separation, anchors at D = ∓⟨D_entry⟩/2, tick values the signed x′ in mm — while the depth panels keep x′, y′, z′, and the server's axis symbols and panel names (X′Y′, Y′Z′, X′Z′) are not renamed.
  - Absolute / segmentation / density is the built-in cold-boot view. An operator may save another in the **Admin Settings** panel (`/api/admin/config`). Saved defaults apply only to a link that carries no view state, so a bookmark never changes meaning. The built-in values (`state.js` `DEFAULTS`) are never edited to change the team's view.
  - **The Marks toggle** (`data-toggle-marks`, on the XY, YZ and XZ cards; `ProjectionPanel.setMarksShown`): one click hides every mark drawn over the raster (anchors, centroids, the ensemble and windowed axes with their wedges, the centre of deposited energy, trajectories, the D vector, the Longitudinal Channels' seams and spotlight) so the shower core reads unobstructed; a second brings them back. It redraws from the payload in hand, with no request, in either theme. The raster, axes, colour bar and calorimeter faces stay. The choice stays with the card across selections, frames and themes but not across a reload, and never enters the view state or the hash. The export follows it, and the drawer says when the marks are hidden.
  - **A chart remembers its legend** (`panels/chart_panel.js` `withLegendMemory`, `legendHides`, `setOptionWithLegend`, `listenToLegend`; `export/figure.js`; Martin's reports and approval, 2026-11-11).
    - **The memory:** a series the reader switches off on a chart's legend stays off across every repaint: theme switches, card controls, palettes, relayouts and new payloads. It is the panel's own, never in the view state, the hash or the Admin defaults, like the Marks toggle.
      - **Several legends** (the energy card's series and references): a remembered name one legend lists is laid onto every legend of the chart (`withLegendMemory`). ECharts' toggle forces every legend to the first one's new state, and a legend reads a name it does not list as on, so otherwise a reference switched off could not be clicked back on after a repaint (review B, legend-sliders, 2026-11-17).
    - **Where:** every `ChartPanel`, and Page 1's energy card (`panels/energy.js`), which is not one and takes the same memory, events, clear and ink through the shared helpers.
    - **Why it is needed:** every repaint calls `setOption(…, {notMerge: true})`, which builds a new ECharts model and drops the legend.
    - **The clear:** while anything is switched off, and on the repaint a legend event asks for, `paint()` clears the chart before the new option.
      - **Why:** ECharts 5.5.1 reuses a custom series' view across setOption, and a legend-filtered series keeps elements the filter detached.
      - Its next diff with fewer items then throws (`el.parent.remove` on null) halfway through the render. That is how the energy-resolution card drew a hidden series' points without its lines and bands after a switch from all windows to the three anchors.
    - **A hidden entry stays legible** (`legendInactiveInk`, `withInactiveInk`).
      - **Why:** ECharts draws it, text and swatch, in the legend's `inactiveColor`, which `chartLegend` sets to `THEME.border`: 1.33:1 on the dark card and 1.45:1 on the light one, too faint to find and switch back on.
      - **The ink:** the faintest tint of `THEME.muted`, the ink of the entries on show, that clears 4.5:1 on the card: `#808993` at 4.56:1 on `#1c2128` (muted 5.26:1), `#6e7780` at 4.55:1 on white (muted 6.11:1). The text, the swatch and a line series' swatch line (ECharts' own `#ccc` otherwise) take it, so the swatch turns grey.
      - **When:** laid at paint time, only while the memory hides an entry the legend lists, so the builders and the dark golden keep `THEME.border`. The click that hides an entry merges the ink into the legend on show at once, before the repaint it asks for, which keeps the legend's page.
    - **The export follows it, and describes only what is on show** (`panels/chart_panel.js` `setExportHidden`, `hiddenEntries`, `legendShown`, `legendOffNames`; `export/figure.js` `printLegendOption`; Martin's decision, 2026-11-17, replacing the greyed entry of 2026-11-11).
      - **The rule:** every chart export, on both pages, leaves out a series the legend on show has switched off (the reader's memory, or a builder's own default) **together with its legend entry**. No exported entry is greyed; `printInactiveInk` is retired.
      - **Its rows:** `figure.js` sets the export's legend context inside its synchronous window, before the figure is measured, and clears it in the same `finally` that restores the screen theme. While it is set, `chartLegend` and `legendTop` list and count the kept names only and mark each left-out name false, and a custom legend layout takes `legendShown`, so the figure is laid out without the left-out rows.
      - **A catalogue frame's rows** (`bench_catalog.js` `benchCatalogModel`, `CatalogChartPanel`; review R2-7, Martin's approval of 2026-11-17): the catalogue card (`perf-catalog`) lays its facets out without a left-out frame's rows, labels and height, so no empty, unlabelled slot is left where it was. On screen too: the card shrinks after the click and grows back, sized under the same context. Its axes never move, and in Compare all a species keeps its label on its middle kept row.
      - **Its companions:** many builders draw an entry's companions under other names (`<entry> · 95% interval`, `<entry> (clipped)`, `· dispersion`, `· mean ±95% CI`, SD bands, events-beyond carets, value labels, end labels), which ECharts' legend filter cannot hide. Each builder reads `hiddenEntries()`, in an export and on screen alike (below), and leaves out every mark of a left-out entry and any canvas text drawn only for it (on the resolution card's E view: its end labels, its values in the note band's off-scale list). A note describing several entries stays while one of them is drawn.
      - **What is left out is the reader's memory** (`legendOffNames` lays `legendSelected` over the legend on show): a legend click repaints only at the next animation frame, so a second click, or one turning an entry back on, counts before that repaint (review R2-1, R2-2).
      - **A name chosen by width** (the importance envelope, the cross-validation and binary intervals, each a `fitName` choice) is left out under the name it takes at the export's width too (`legendAlias`, called by the name-choosing function; review R2-3). A click under one of its names is remembered under every one, so a relayout that changes the name (the Details drawer opening at 1024 px) keeps the reader's choice and the drawer's line (review R-M3, 2026-11-17).
      - **The file name follows it** (`models_cards.js` `exportMeta` with the left-out names): the resolution card's `deposit-off` when every deposit entry on show is switched off on the legend, and `lit-…` lists only the curves drawn (review R2-5), with `ratio-<curve>` beside it when the curve the ratio divides by is one the legend hides (review R3-10). An export that leaves every entry out lays out no legend row.
    - **The screen draws the same marks** (`panels/chart_panel.js` `screenBuild`, `withScreenHidden`, `repaintForLegend`; Martin's request of 2026-11-17, the res-emax report's first open item).
      - **Why:** ECharts' legend filter hides only the series named after an entry, so its companions, a mark shared with other entries (a C4 events-beyond caret, a bin readout) and the resolution card's end labels and note-band values stayed on the card when the entry was switched off. Naming companions after their entry, the report's first suggestion, cannot reach a shared mark or canvas text.
      - **The rule:** a paint builds under the same legend context, set to the names the legend on show lists as off (the reader's memory, and a builder's own `selected: false` the memory has not turned on, as an export takes them), and a legend event repaints the card at the next animation frame (coalesced; the chart cleared first; a scroll legend's page kept). So every builder leaves out on screen what it leaves out of an export, and a mark shared with an entry still on show names only the entries on show.
      - **Only the legend differs:** the screen keeps the entry, greyed (above), so a click brings it back. ECharts draws an entry only for a name some series carries, so a builder that left out every series of the entry gets the entry's first series back as its legend carrier, which the legend filter hides (`withLegendCarriers`; an `id` another series holds is dropped). `chartLegend`, `legendTop` and `legendShown` change the legend in an export only.
      - **Unchanged:** with nothing switched off a paint builds once, with no context, so every builder's output and the dark golden do not move. With something off it builds twice: the plain build says what the legend lists. The energy card's notices and table come from the plain build, so the legend never moves them.
      - **Held by the tests:** for every legend entry of every builder of both pages, the screen's marks and canvas text equal the export's, the legend keeps the entry and a series carries it (`tests/test_js_export_legend.py`, `test_js_export_page2.py`, `test_js_res_emax.py`, `test_js_screen_legend.py`).
    - **The drawer names them** (`legendHiddenNames`, `legendHiddenLine`; `panel_notes.js` `withHiddenLegend`).
      - While any is hidden, the card's Marks and legend section opens with one line: "Hidden on the legend by the reader: X; Y. Click an entry to show it again; an export leaves them out." It names only what the legend on show lists.
      - It is the reader's own choice, like the Marks toggle, so it raises no hazard.
      - The energy card's drawer has no Marks and legend section of its own: the line makes one, before Reading the density axis.
      - It is added where a section assembles a drawer (`models_cards.js`, `physics_section.js`, `main.js`), so no notes builder moves.
      - A legend event calls the panel's `onLegendChange`: each section re-runs its `onRendered`, and main.js rebuilds the energy card's notes, so an open drawer follows the click.
  - **Longitudinal Channels** (layer groups; Martin's directive and decisions, 2026-11-04).
    - **Where it lives:** `grid/layer_groups.py`, `query/layer_profile.py`, `static/js/layer_groups.js`, `panels/depth_groups.js`, `controls/layer_groups_control.js`.
    - **What.** Thirteen contiguous groups of the lattice's depth layers, numbered by lattice ordinal (60 on production, 56 on the demonstration file).
      - A sidebar block on both pages: Off | Boundaries | Pooled (13 Ch).
      - An editor modal: a ribbon with twelve handles that snap to seams, the coupled thirteen-row table, presets (Uniform, EM-Fine / Hadron-Coarse, Logarithmic Depth), shorthand.
      - Code, API and hash say "layer groups", never "channel", which names the display channels.
    - **Numbering per frame:**
      - **Absolute and D-frame:** detector ordinals ("Ch m"). The D-frame's depth is one shift for every event.
      - **Per-shower translated:** relative layers from each shower's first ("Rel Ch m"), with the reach (the showers whose detector depth holds the layer) in tooltips and drawers.
      - **Local ensemble:** none. Each shower's layer planes tilt by its own (θ, φ), so it gets a badge, never lines.
      - **One shower in Local:** the exact tilted planes w = s / cos θ + u tan θ on u–w only; on v–w a plane projects to a band and none is drawn.
    - **Marks:**
      - the strip sits in a band reserved above the plot, never over the raster;
      - seams are 1 px dashed lines at the stored cell edges, never index × pitch;
      - the hover spotlight is the channel's two faces, never a wash, linked across a card's depth panels;
      - the Marks toggle hides the seams and the spotlight; the strip stays.
    - **Pooled** (`/api/projections?depth_groups=`; Martin's decision: the Physics page's ensemble depth panels only, i.e. the 2 × 2 and the compare grid's Absolute and per-shower translated rows).
      - A server operator (§2 "Irregular Detector Lattices"): GeV per 20.5 mm layer in the Absolute frame, the mean density of the channel's layers in the co-registered frames.
      - The scale and clipping are recomputed on the pooled raster; the comb is still measured on the raw raster.
      - It is refused in Local. The Event Inspector, C7 and the Models page draw boundaries only.
    - **State** (Martin's decision: in the link).
      - `lgmode` (off | bounds | pool) and `lgroups` (thirteen counts, Uniform stored as null) are view state.
      - A custom partition is remembered in `localStorage['calosrv.layerGroups.custom']` and offered, never applied silently.
      - Boundaries changes, edits, drafts and theme switches send no request. Entering Pooled on Entire selection sends one per panel set; set while the Event viewer is on show, it sends nothing, and Entire selection asks, when next shown, only for the panel sets whose pooling changed.
  - **The header has two rows on all three pages** (`css/layout.css`; Martin's choice, 2026-10-30).
    - **The bar:** the sidebar toggle and the page's name, the page tabs at its exact centre, then the compute badge, the theme toggle and the page's action (Admin Settings, or Export on the Methodology page).
    - **The context row:** one pill centred under the tabs, so the page and the data share one centre line. It holds the experiment picker, or on the Methodology page the view its links open. The Physics page's Exact badge sits beside it, because it qualifies the data on screen.
    - **Why the picker has a row of its own:** a native `<select>` is as wide as its longest option, and an auto-ingested experiment is named after its file stem, about 640 px of option text. On the one-line header it pushed every control after it past the window. Never put it back on the bar.
    - **No overflow:** from 761 to 950 px the tabs take a centred line of their own under the bar's two groups, keeping the pill's centre line; narrower, the bar wraps. The pill's value is cut before its row overflows. The browser tests hold both rows at 1024 and 1600 px in both themes, with the longest production name.
  - **The theme toggle** (`#theme-toggle`, `js/theme.js`): one header button on all three pages switches between the dark and the light theme.
    - **Default:** with nothing stored, the page follows the OS (`prefers-color-scheme`), live.
    - **A click** stores the choice in `localStorage['calosrv.theme']`. A click that lands on the OS's own theme clears it instead, so the page follows the OS again (Martin's decision, 2026-10-30).
    - **No flash:** a classic `theme_boot.js`, first in `<head>`, sets `data-theme` before the first paint.
    - **Not view state:** the theme never enters the view state, the URL hash or the Admin defaults, so a link means the same in either theme.
    - **A switch** redraws every panel from the payloads in hand, with no request, and the 3-D views keep the reader's camera.
  - Reconstruction model radio toggle: "Segmentation Model", "Energy Estimation Model", "Incident Angle Estimation Model" with dynamic contextual captions and metric summary cards. The selected model drives both the attention channels of the three spatial panels (its per-hit CAM columns in the selected frame; the D-frame uses the absolute-frame networks) and the metric cards; plot 4 stays the segmentation reconstruction of the selected frame's segmentation network.
  - The four on-card footnotes are replaced by a per-panel **Details** drawer (`<aside id="inspector">`, `js/shell.js`, text from `js/panel_notes.js`): the former footnote's home, opened from each card's Details button — the keyboard trigger, flagged with a warning dot when the panel carries a hazard — or its title row, in sections Selection / What is drawn / Disclosures / Marks and legend, plus Reading the density axis on the energy panel. Every drawer opens with a link to the Methodology section that explains its panel (see Page 3 below). The key counts stay on screen without opening it: the energy card's `#energy-sparse` notices (which also carry the energy-axis clipping note), on Entire selection the status-bar ρ_ref and **Clipped** readouts (`#stat-clipped`: clipped ramp cells in the Absolute frame, bins below the display floor in a co-registered frame), and the sidebar's info dots (the comb and frame notices). On the Event viewer the status bar carries the event's own readouts instead.
  - Exported SVG/PNG figures are the plot canvas only, by directive: axes, raster, overlays and the colour-scale legend on `#FFFFFF` in `#111827` ink, with no caption band, no reserved bottom height, no `<g id="figure-disclosure">` and no μ/σ table rows. This overrides the earlier rule that the figure carries its own disclosures; the drawer's text is what goes into a manuscript caption. A figure describes only what is on show: a series switched off on the legend is left out with its legend entry, its companion marks and any text drawn only for it ("A chart remembers its legend", above).
  - **Tooltips may leave their chart, but never cover the panel being read.**
    - Every tooltip is mounted on `#tooltip-layer`, above every other element, and is never clipped.
    - An explanation sits outside the hovered plot.
    - A readout stays beside the pointer only where it covers at most 20% of the hovered plot there. Otherwise it leaves the plot, as an explanation does (`static/js/panels/tooltip.js`).
    - The browser tests hold both pages to the 20% cap.
  - The dataset upload form lives inside the **Admin Settings** panel, between the default-view form and the Automatic ingest section; there is no header upload button. The panel's Close button closes it, a running ingest survives closing, and a Clear form button resets it.
* **Models page (Page 2) requirements**:
  - **Cards.** It holds:
    - the networks' per-momentum-bin performance (E2);
    - prediction against truth and its residuals;
    - the feature explorer (table, correlations, histogram, 2-D histogram), which draws one shower at a time on two-shower data and never pools A and B;
    - the primary-tag rate;
    - the energy-resolution scaling, in a section of its own: σ/E against 1/√E, or against E in GeV with a ratio panel;
    - the two 3-D views of the recorded exception above, each with a slice mode;
    - on an aggregate experiment paired with its XGBoost models, the cards E1 (cross-validation), E3 (thresholded classification), E4 (surrogate tree) and E5 (gain importance), plus the XGBoost series of E2 and of the prediction density.
  - **Three subpages** (`static/js/models_subpages.js`, `models_main.js`; hash key `msub`; Martin's decisions, 2026-11-05).
    - **Which:** Views (`views`, the default, written to no link), Distillations (`distill`) and Performance (`perf`), chosen on the second-tier tab bar `#models-subnav` (`role="tablist"`, roving `tabindex`, arrow, Home and End keys). **The bar is sticky** at the top of `.main` (Martin, 2026-11-05), together with the species bar on Distillations and Performance; a card keeps a scroll margin equal to the sticky block's measured height, so a card scrolled into view or deep-linked is never under it. The provenance caption follows the sticky block and scrolls away, so the block holds the controls alone.
    - **What each holds:**
      - Views: the 3-D event and ensemble cards with their paired projections, one coordinate system at a time (below), the feature explorer and the primary-tag rate;
      - Distillations: the PySR matrix, the distillation triangle and the energy curves, then E4 and E5;
      - Performance: E2, prediction against truth with its residuals, the energy-resolution card, E1 and E3, then the four catalogue cards.
    - **Nothing is created or disposed by a switch.** It sets `hidden` on three wrappers (`#msub-views`, `#msub-distill`, `#msub-perf`), so the 3-D views keep their two WebGL contexts, cameras and slice state. A card on a hidden subpage never loads, and a catalogue card never requests anything. Each subpage keeps its scroll position in memory, not in the link.
    - **Why:** the page was one scroll of six sections. A hidden card cannot intersect, so the split costs no request, and disposing a WebGL context would lose the reader's camera.
    - **A deep link switches first.** `?panel=<card>` opens the card's own subpage before it scrolls to it and opens its drawer, the card's `msub` written to the hash. The card is then held in place while the page settles (`models_subpages.js` `pinOnResize`), until the reader scrolls, touches, clicks or types, or 8 s pass: the foot of the card above it shows under the sticky head, loads late and grows, and the browser's scroll anchor would otherwise push the linked card off a short screen.
    - **The sidebar per subpage** (`capabilities.js` `SUBPAGE_SECTIONS`).
      - The filters, Reconstruction Model and Reference Frame show on all three.
      - Longitudinal Channels show on Views only, hidden by CSS on `.app[data-msub]`, so `controls/layer_groups_control.js` keeps the `hidden` attribute to itself.
      - **Colour Map shows wherever a card on show reads the palette**: always on Views, on Distillations when E4 is on show, on Performance when prediction against truth is.
  - **The bench bar** (`#bench-bar`, on Distillations and Performance).
    - **Species:** Proton, Muon, Electron, Pion, Compare all, in the key `bench_species`. A stored `null` follows the experiment: the species of its paired XGBoost run, else **Compare all with a sentence saying why**. A two-shower experiment names no species and nothing is guessed.
    - **Task:** Segmentation, Angle, Energy. It writes the shared `model` key, so the sidebar radio and E2's own control stay in step.
    - **Caption:** the provenance of the numbers: from the training report, point estimates, the selection and the experiment do not apply.
    - **No request:** a species or task switch answers from the catalogue module (`catalog/select.js`, loaded once by a literal dynamic `import()`). Neither key can be an Admin default.
  - **The benchmark catalogue** (`calosrv/static/js/catalog/`: `benchmarks.js` the frozen data, `gating.js` the tiers, `formula.js` the formula parser, `select.js` the payloads; Martin's decisions, 2026-11-05).
    - **Source.** The 36 models of the training report `models_performance.md`, committed as the source of record: four species (proton, muon, electron, pion) by three tasks by three frames. The proton baseline is dated 2026-09-24.
    - **Seven cards**, each a static payload and each under the recorded exception of §2:
      - `distill-pysr`: the 3 × 3 matrix of PySR formulas as MathML with their LaTeX source, R², tier and feature chips (a DOM card, not exportable);
      - `distill-triangle`: R² fidelity bars from 0 and the MAE dumbbell of tree, formula and network;
      - `distill-curves`: the energy formulas in physical units, with sliders for the secondary variables that repaint without a request;
      - `perf-catalog`: Segmentation E-MAE, angle MAE and energy MAE and R² by frame, one zero-based facet each, never a dual axis;
      - `perf-overlap`: error against the five overlap bins, with the N strip;
      - `perf-momentum-bias`: MAE and signed bias in the 4–6, 9–11 and 14–16 GeV windows;
      - `perf-diagnostics`: the proton's segmentation indecision, throughput, architecture and datasets.
    - **The tier rule** (`gating.js` `tier()`; the thresholds are module constants the article quotes): *Law candidate* when R²_PySR ≥ 0.75 and R²_net ≥ 0.70, in physical units, with no leak flag; *High fidelity, truth R² not reported* when R²_PySR ≥ 0.75 and R²_net is not reported; *Partial surrogate* for 0.25 ≤ R²_PySR < 0.75, or a formula at or above 0.75 capped by a leak flag or by standardised features; *Not a law* below 0.25, for "< 0" and "≈ 0", with no formula, or when R²_net < 0.70. The tier is told by border (solid, dashed, finely dashed) and chip, never colour alone, and its reason is printed. **Why "Law candidate", never "Physical law":** the reason quotes the report's own sentence, that the tree and the formula explain the network's behaviour and are not an independent physical law, and where the report gives the formula's own MAE to the truth (the angle formula-versus-network table) it is printed beside the network's.
    - **Frames.** The report's `trans` is the dashboard's **Per-shower translated**, never "Translated" alone, which names the D-frame. A frame has E2's hue on every card (`panels/perf_bins.js` `sourceColours`). Species are separated by facets, grouping, end marks and direct labels, never by a second colour family; on the energy curves the dash encodes the tier (solid law candidate, dashed partial, finely dashed not a law).
    - **Proton-only scope.** Test-time augmentation, the H200 throughput, the indecision measures and the per-bin overlap counts exist for the proton only. The other species show "not reported", and a proton figure is never copied onto them.
    - **Two scope notes.** The report's definition of the Local frame (z′ runs along the incidence direction, which needs the true angle) applies to every model, so every task's card carries it. A window whose |bias| equals its MAE to the report's rounding is marked one-signed: errors of the other sign average under 0.0005 GeV per particle, so (almost) every error has one sign; it is not an exact implication.
    - **Leakage.** The report's own caveats become flags on the numbers they affect.
      - A **"leakage signal"** mark belongs to segmentation rows only, where a tree fitted to the truth beats the network. For the proton, which has no tree MAE, the rule is a drawing choice: the tree's R² to the truth exceeds its R² to the network by more than 0.1; the report's finding that the network is undecided (|2f − 1| 0.74 predicted against 0.95 truth) is the alternative reading, named beside the caveat. In the per-shower frames it matches the report's own leakage caveat. In the Absolute frame the report gives no reason, so it is a warning, not a finding.
      - On angle and energy rows the two printed MAEs stay and there is no badge and no hazard: the tooltip and drawer say the tree's printed MAE to truth is lower by X and that the report gives no uncertainty to say whether the difference is real.
      - **Why:** a depth-4 tree beating a network that does not predict muon energy (R² 0.018) is not leakage.
    - **Not comparable, and never compared:** the proton's overlap angle and energy rows are titled hit-level by the report and the new species' are per particle (a unit badge on every series); a distillation's voxel-sample MAE is not the validation E-MAE; the proton's 4,054 binned events fall 11 short of its 4,065.
  - **E2's per-bin marks follow the low-N table.**
    - One shower is drawn as a dot, never as an aggregate bar.
    - A point without an interval is faded, and its tooltip names the floor of its own quantity.
    - A momentum bin's RMSE carries a χ² interval below N = 20, under a stated normal-residual assumption, and a seeded percentile bootstrap from N = 20 (`calosrv/stats/rmse.py`).
      - It is never √ of the t interval of the MSE, whose lower end collapses to 0 at small N.
      - Page 1's metric cards keep that older estimator for now.
  - **E3 states the class ratio it drew**, the realised ratio against the designed 99 : 1, and which rates depend on it.
    - Accuracy and the precisions depend on it.
    - The recalls and the balanced accuracy do not.
  - **E4 judges surrogate fidelity per output.**
    - Each output's own fidelity is printed.
      - φ is judged on a circular R², 1 − Σ(1 − cos Δ) / Σ(1 − cos(φ − φ̄)), and on the wrapped MAE.
      - φ's linear R² stays as notebook parity.
    - The "low surrogate fidelity" warning is judged per output, below R² 0.5 (φ on the circular R²).
    - The average is never judged and never printed alone. On electrons the linear R² of φ is 0.978 and of θ 0.004; their average, 0.49, would hide both.
    - Within-node SDs use ddof = 1 and are flagged weak below 20 rows.
    - The colour domain comes from nodes of 20 rows or more. A leaf beyond it is marked and counted.
  - **E5 shows the top 15 features by the notebooks' `feature_importances_`** (average split gain, normalised), labelled as such.
    - The plot counts the rest.
    - The tooltip and the drawer give each feature's total-gain share and rank, and the drawer lists every feature.
    - There is no "show all" toggle.
  - **The feature explorer:**
    - fades the correlation cells whose 95% interval contains 0;
    - on an aggregate experiment, offers a frame choice (absolute, per-shower translated, local; never the D-frame) through the shared `frame` key.
  - **The energy-resolution card** (`res-scaling`; `query/resolution_scaling.py`, `stats/resolution_fit.py`, `panels/resolution_scaling.js`; Martin's decisions, 2026-10-31).
    - **What it plots.** Per 1 GeV momentum window, the error scale of the active estimator (the Estimator control below) of the per-event ratio R = E_est/p, at x = ⟨1/√p⟩, so the window's momentum spread is divided out. Under Sample σ/μ, σ/E = s(R)/R̄, and under Robust σ (IQR) the IQR width: both also divide out the estimator's bias, and the calibration cancels. Under Median |rel. err.| the plotted value is median|R − 1|, which keeps the bias and takes the deposit's own median calibration.
    - **Its series.** The detector's calibrated deposit, labelled "Calibrated deposit c·E_dep — linear-sum benchmark" and never called a limit, since a shape-aware model can beat a plain sum; the energy network of the selected frame on two-shower data; the XGBoost momentum hold-out on a paired aggregate.
    - **Its defaults** (`models_cards.js` `DEFAULT_CONTROLS`; Martin's decisions, 2026-11-17). The card opens on the E (GeV) + ratio view, the Median |rel. err.| estimator, both showers, the calibrated deposit hidden and E max at the slider's lower end: on two-shower data, the energy network of the selected frame for shower A and shower B alone. Every one is a card control, never in the hash or an Admin default.
    - **The Deposit toggle** (`resDeposit` 'on' | 'off', `res_axis.js` `depositShown`, `depositForced`; Martin's decision, 2026-11-17). One button, on both views, off by default.
      - **Hidden,** the deposit's windows, fitted curve and fit-table rows leave the card together (`panels/resolution_scaling.js` `shownSeries`), and so do its legend entries, drawer lines and hazards.
      - **The range follows the series the toggle leaves on show.** The server ships each view's range a second time, over the model series alone (of both showers, as the full range is over every series of both: the Showers control keeps one range), by the same windows-alone rule: `axis.y_model` and `axis.energy.y_model`, with the model series' keys and one sentence saying what set it (null without a model series). The card uses it while the deposit is hidden; nothing is rescaled in the browser. Measured on `hits_all_models` (median, 2026-11-17): shower A's deposit (36.9%) set the E view's 40% top, against the networks' 22.9% and 19.2%.
      - **Forced on** where the deposit is the response's only series (a single-shower experiment without a model): it is drawn whatever the toggle says, and the button is shut with the reason as its title. Before the card's first response the button reads the toggle alone.
      - Where the model series on show draw nothing, both views say "The calibrated deposit is hidden, and the model series have no window to draw in this selection; switch on Deposit to draw it."
      - An export's file name carries `deposit-off` while it is hidden.
    - **Its axes.** A reversed axis linear in 1/√E whose right border is the origin (E → ∞); the top axis is the exact relabelling E = 1/x², carrying no data; y from zero.
    - **Its Estimator control** (`estimator=median|robust|sample`; Martin's decisions, 2026-11-12). One estimator per response, so the body stays under 100 KB; a card control, never in the hash or an Admin default.
      - **Median |rel. err.|, the default:** median|E_est − p|/p per window, the Median rel. of Model Error vs. Incident Momentum, same events, seed and interval, equal to it bit for bit (`tests/test_resolution_scaling_api.py`). Percentile bootstrap from N = 20, order-statistic interval for 6 ≤ N < 20.
      - **Robust σ (IQR):** IQR(R)/(1.349·median R) with an exact bootstrap. The robust floor is N = 20 for value, whisker, fits and range, so there is no provisional fallback.
      - **Sample σ/μ:** the estimator above, every number unchanged.
      - **Weights** (the lead's decision of 2026-11-12, after the statistics review, in place of the approved plan's per-window κ; confirmed by Martin, 2026-11-15): under median and robust the fits weight window k by se = c·ŷ/√N, recomputed at the fitted value, with c the series' pooled scale: the median of √N·κ over its fittable windows, κ = SE/value each window's bootstrap relative SE (`weight_scale`). The E view's noise fit weights its windows of 1–4 GeV by the same c, which they do not enter (below). A window's own κ is never its weight: it puts the window's own value back into its weight and biases the fit upward (a Monte Carlo of 2026-11-12: +0.70 and +0.77 SD of the pinned term at 40 events a window, against 0.00 pooled). Under sample the delta method.
      - **The κ floor** (`KAPPA_FLOOR` = 10⁻⁶; the lead's decision of 2026-11-12): a window whose bootstrap SE is below it, relative to its value, is tied replicates, carries no fit weight and is drawn in the all-windows mode only; a window of N ≥ 20 without a fit weight is never blamed on N.
      - **The tail floor** (`TAIL_MIN_N` = 300; the lead's decision of 2026-11-12, after the statistics review): a window's share of events beyond 3 robust σ is reported from N = 300 (a Gaussian sample of fewer events exceeds the 0.27% of a large one by chance, 1.50% mean at N = 20) and not where the IQR is 0.
      - **Robust declines to fit** through fewer than two fittable windows, in either mode (the approved plan), and withholds an interval (and its SE and weight) when more than 2.5% of its bootstrap replicates have a median ≤ 0 (the lead's decision of 2026-11-12, after the statistics review).
      - **The deposit's calibration:** c_sum under robust and sample; under median the median calibration c̃ = 1/median(E_dep/p) over events with E_dep > 0, so its median response is 1. Both are reported.
      - **Why:** measured 2026-11-12 on `pion_hits_with_model_outputs`, shower A, 10–11 GeV: median rel. 8.52%, robust 12.03%, sample 17.15%, π± 8.45%. 17.15 = 8.52 × 1.4826 (definition) × 0.953 (bias) × 1.43 (non-Gaussian tails).
      - **Edge windows** of the bounded-range regressors are disclosed only; anchors and fit rules are unchanged.
    - **Its gates.** The whisker from N = 8 (the sample width's χ² interval, the median's interval; Robust σ (IQR) has none below N = 20); the fits and the y range from N = 20 and 4 GeV (the E view's noise fit from 1 GeV, below), the range set by the windows alone (below); a window below 4 GeV is off the axis, counted and listed.
    - **Its fits.** Weighted least squares with model-iterated weights and the PDG scale factor: the affine a/√E + b and the origin-pinned a₀/√E, each with its 95 % band, through three anchors fixed on the whole table or through every window from 4 GeV. A thin anchor takes a window from 5 GeV only. On this view the quadrature form and the three-term noise form (below) are tabled, never drawn.
    - **Its band** is ±1.96 √(gᵀΣg) while the windows' errors stand and ±t₀.₉₇₅,ν √(gᵀΣg) once S > 1 scales Σ: S is then estimated from the fit's own ν, and the normal quantile would understate the interval 6.5× at ν = 1.
    - **Its wide bands are drawn as their edges, never as a wash** (`OUTLINE_SHARE` = 0.5): a band whose part inside the axis covers half the axis or more at one x of its fitted span, judged over the fitted windows' momentum span mapped by x = 1/√E (`xSpanOf`), is drawn as its two thin edges and listed in the drawer.
      - **Why:** once the windows alone set the range (below), the three anchors' ν = 1 affine bands (t₀.₉₇₅,₁ = 12.71) washed over the whole plot.
      - **Solid along their whole length:** this view marks no extrapolation on its lines, and its dash is shower B's affine line, so a dash beyond the span would give the dash a third meaning.
    - **Its disclosures.** A line or band that leaves the top is clipped with a caret, its true values and a drawer count, as a weak window is; a fit whose weights did not settle says so.
    - **The windows alone set the σ/E range, in both views** (`query/resolution_scaling.py` `linear_y_axis`, `energy_y_axis`; Martin's decision, 2026-11-11).
      - **The rule:** no fitted line, curve, band or extrapolation enters either range, provisional or not. One that leaves the top is clipped there, as above.
      - **Why:** a fit summarises its windows; it is not more evidence. Measured on the five stored experiments (2026-11-11), the deposit's origin-pinned line at 4 GeV (58–72%) set the 1/√E view's top at 70–80% on the three hadron files, whose windows peak at 37–44%, whiskers included.
    - **A fit that does not describe its windows is drawn faded** (`stats/resolution_fit.py` `MISFIT_SCALE` = 5, `Fit.misfit`; the payload's `misfit` and `gates.misfit_scale`; Martin's decision, 2026-11-11).
      - **The rule:** ν ≥ 1 and S = √(χ²/ν) > 5, so its residuals average more than five of the windows' own standard errors (RMS). It is drawn faded, as a provisional fit is, in both views, never sets a range, and says so in its tooltip, the fit table and the drawer. It raises no hazard. ν = 0 has no test and is never a misfit.
      - **Why the size of the misfit, not the χ² p-value:** a window holds hundreds to thousands of events, so its standard error is small and the test rejects a form for misfits no reader could see. On the five stored experiments 71 of the 84 fits with ν ≥ 1 have p < 0.05.
      - **Why 5:** the calibrated deposit's pinned fits have S = 5.5–28.6, because a deposit's σ/E is mostly a constant term, which a₀/√E cannot hold. The quadrature and affine fits through the same windows have S = 1.1–4.7. At S > 5 the gate flags 21 of the 28 pinned fits and 4 of the 56 quadrature and affine ones; at S > 3 it would flag 23 of those 56.
    - **Its second view, the default since 2026-11-17: E (GeV) + ratio** (`panels/resolution_scaling.js` `energyModel` / `energyViewOption`; the payload's `axis.energy`, `span_gev`; Martin's decisions, 2026-11-10).
      - **The toggle.** "1/√E linear | E (GeV) + ratio" repaints the one response, so it sends no request. The 1/√E view is untouched, and the dark golden holds it. The view, the Deposit and literature toggles and E max are card controls, never in the hash or an Admin default.
      - **What it plots.**
        - Each window sits at E = 1/⟨1/√p⟩², the image of the 1/√E view's own abscissa, never at ⟨p⟩. So a window on its fitted line there sits on its fitted curve here.
        - The x axis is linear from 0 to E max (below). σ/E starts at zero.
        - "All windows" also draws the windows below 4 GeV, as points: those from 1 GeV with a fit weight are the noise fit's, the rest no fit's.
      - **E max, the axis end** (`resEMax`, `res_axis.js` `eMaxRange`, `eMaxOf`, `eAxisTicks`; the card's `range` control; Martin's decision, 2026-11-17).
        - **Why:** the server's axis runs to 80 GeV (`E_VIEW_MAX_GEV`, or the data's top edge rounded up to 10 GeV when higher), while every stored experiment's highest window ends at 20 GeV (18 on two; 2026-11-17), so three quarters of the plot was dashed extrapolation crowding the fitted region.
        - **The slider:** from the data's highest window edge (`data_max_gev`) rounded up to 5 GeV, to the server's axis end, in 5 GeV steps, opening on its lower end. It can only cut extrapolation, never a measured window, so the windows on show, the ranges, k and the ratio's reference never depend on it. It is hidden on the 1/√E view, whose right border stays the origin.
        - **Nothing beyond it** is drawn on either panel: every curve grid, literature curve, reference domain, caret and end label ends at E max, and no fit is refitted. Both x axes tick every 5 GeV up to 40 GeV and every 10 GeV above, the end always ticked; at the server's own end the server's interval. Where the tick before an end off that grid would touch the end's label (a single-column export at 75 GeV), it is left out (`resolution_scaling.js` `drawnETicks`; review R3-9).
        - **Repaints only:** `input` events are coalesced to one repaint per animation frame, with no request; a response landing before the frame keeps the dragged value (review R3-2). Measured 2026-11-17 in the browser, two-shower recording: median 25–34 ms from an input event to the axes ending at it, two frames of coalescing included; the browser test holds the median under the 50 ms of §3. An export's file name carries `emax-<n>`.
      - **One fitted curve per series** (Martin's directive, 2026-11-15, replacing the two drawn fits of 2026-11-13, a₀/√E from 4 GeV beside the noise fit). On both panels each series draws one curve, with no band (§2's recorded exception):
        - its **noise fit a/√E ⊕ b ⊕ c/E**, drawn from 0 GeV and fitted from 1 GeV (`stats/resolution_fit.py` `fit_noise`, `wls_noise`; `query/resolution_scaling.py` `NOISE_MIN_GEV`, `noise_block`);
        - where the series has no noise fit, its origin-pinned a₀/√E (= a₀/√E ⊕ 0) from 4 GeV instead, the thinner line, the server's `noise_reason` said in its tooltip and the drawer;
        - with neither, no curve, and the drawer says why.
        - a₀/√E, a/√E ⊕ b and a/√E + b stay in the fit table, whose four rows per series are unchanged; its Fit cells name the one curve drawn. Never a second fitted line from 4 GeV beside the noise curve.
        - **The noise fit:**
          - **The form:** (σ/E)² = A/E + B + C/E² by weighted least squares, with A = a², B = b² and C = c² held non-negative, so every term is real. The weights, the iteration, S and the misfit rule are the quadrature fit's.
          - **Why constrained:** measured by the lead on 2026-11-13 on the eight stored experiments, Absolute frame, through every window of N ≥ 20 from 1 GeV, unconstrained fits give all three terms real on only 0–1 of the 8 network series per estimator and on 3–6 of the 12 deposit series; the networks want a² < 0.
          - **The face enumeration:** at fixed weights the problem is convex, so each of the seven faces of {A, B, C} is solved by its own normal equations and the feasible face (every freed term > 0) of least weighted SSR is the optimum. Faces whose SSRs differ by under 10⁻¹² of Σwz² tie, and the tie goes to fewer free terms (`NOISE_TIE_RTOL`). ν = n − (free terms); the least is `MIN_POINTS['noise']` = 3 windows.
          - **A held term is named** ("b = 0, held there by the constraint b² ≥ 0"). A held term is a disclosure, not a hazard.
          - **Measured** (the lead, 2026-11-13, one pooled scale; the same on 2026-11-15 after the second scale was retired; the 120 fits of the eight stored experiments, Absolute frame, both window modes, three estimators): none held 27, a held 42, c held 21, b held 18, two held 12; 17 are misfits, drawn faded. Networks usually hold b or a, deposits sometimes c. On `pion_hits_with_model_outputs`, shower A, network, sample estimator, from 1 GeV: the two-term fit has S = 6.81, the constrained three-term fit S = 2.14 (a held at 0, b = 10.0 %, c = 141.7 %·GeV).
          - **The terms are strongly correlated.** Median ρ(a², c²) is −0.83 to −0.93 and ρ(a², b²) −0.88 to −0.96 where both terms are free (2026-11-13, stored experiments, Absolute frame), since 1/√E, 1 and 1/E change together over the fitted windows. Where all three terms are free ρ(b², c²) is positive, +0.70 to +0.82 on `pion_hits_with_model_outputs` (2026-11-13; the median deposit of shower A through all windows has ρ = (−0.941, −0.890, +0.779) for (a²b², a²c², b²c²)). Each curve's tooltip gives its ρ and says the curve is better determined than its split. A held term means the windows need no term of that form once the others are free, not that the detector has none. A free term's own SE already carries the trade: it is the root of the diagonal of the face's inverse normal matrix, the marginal variance over the free terms inflated by their correlation, and is conditional only on the held terms being 0.
          - **The naming caveat:** c/E is the conventional noise term, but here it takes up whatever grows like 1/E at low momentum (for a network its pull toward mid-range; under Median |rel. err.| the response's bias too). So c is a fitted coefficient, never a measured noise level, and the card says so. Name it "the noise term c/E" wherever c could be read as the calibration constant c·E_dep or the pooled scale c.
        - **Retired: the envelope band** (`params.free`, `NoiseFreeFace`; Martin's decisions of 2026-11-13, after the review; retired 2026-11-15 with every band of this view). The noise fit no longer carries its all-free face, and `rfit.band` refuses the noise form. Kept as a record, measured on 2026-11-13 on synthetic replicas of the real pion median windows: over every replica the envelope covered the true σ/E at 0.954–0.979 at every energy, the conditional band (zero rows at the held terms) as low as 0.81; over the replicas that hold a term, at the worst energy, 0.68–0.74 and 0.000–0.005.
          - **The rule that survives:** a band drawn for this form again must be that envelope, never the conditional band alone, and must never be said to cover 95% whatever is held.

        The quadrature a/√E ⊕ b is now in the fit table only, as the affine fit is, both tabled on both views; the noise fit holds it as the case c = 0. The affine fit stays off this view. Measured on the eight stored experiments (2026-11-10), the quadrature fit had a term undefined on 6 of 8 network series and the affine b < 0 on 5 of them, so an affine curve would extrapolate to 3.9% down to −2.0% at 80 GeV.
      - **Its windows start at 1 GeV** (`NOISE_MIN_GEV` = 1; Martin's decision, 2026-11-13).
        - **Which:** every window `Window.fittable` accepts with the 4 GeV floor replaced by 1 GeV, so the windows of 1–4 GeV, off the 1/√E axis, enter. All windows mode: every one. 3-anchor mode: the anchors (after substitutions) plus the **low anchor**, the lowest such window not among them, since anchors from 5 GeV cannot fix a 1/E term; with none, the anchors alone are fitted, `low_anchor` is null in the payload, and the card and the drawer say so from it. Measured 2026-11-13: the low anchor is the 1–2 GeV window, with ν = 1 to 3 (of the 60 three-anchor fits ν is 1 on 10, 2 on 43 and 3 on 7, the last holding two terms).
        - **Why 1 GeV:** measured by the lead on 2026-11-13 on `pion_hits_with_model_outputs`, shower A, the whole selection, the 0–1 GeV window holds p = 0.006–0.997 GeV, a factor of 166. Its ⟨1/p⟩ is 1.258 × ⟨1/√p⟩² and its ⟨1/p²⟩ is 15.8 × ⟨1/√p⟩⁴, where the fits place a window at x = ⟨1/√p⟩. The next windows give ⟨1/p²⟩ ÷ ⟨1/√p⟩⁴ of 1.061 (1–2 GeV), 1.021 (2–3) and 1.010 (3–4). From 1 GeV one abscissa carries the noise term; below it none can.
        - **Threshold and weights:** the mode's own `fit_n`, or the whisker gate where the mode fell back (then provisional); the delta method under sample. Fewer than three windows, or no pooled scale, is no noise fit, with `noise_reason` saying why.
        - **One pooled scale** (Martin's directive, 2026-11-15, retiring the second scale `c_low` of 2026-11-13).
          - **The rule:** the noise fit weights every one of its windows, those of 1–4 GeV included, by se = c·ŷ/√N, with c the series' pooled scale of the Estimator control's **Weights** (above), still the median of √N·κ over its fittable windows from 4 GeV: a window of 1–4 GeV takes c without entering it. One c cancels in the fitted parameters, so each window's weight depends on its N and the fitted value alone, never on its own bootstrap error, and the fit holds its 1–4 GeV windows to the same law as the rest. So a 1–4 GeV window's residual counts in S and the misfit verdict at c·ŷ/√N, not at its own bootstrap error, and the drawer says so. `weight_scale` is {c, n_windows, rule}. Under sample, the delta method.
          - **The cost, measured** (`pion_hits_with_model_outputs`, robust, network A, c = 1.39): √N·κ is 5.16 at 1–2 GeV and 3.94 at 2–3 GeV (3.7 × and 2.8 × c), 1.80 at 3–4 GeV, against 1.10–2.16 from 4 GeV (the review, 2026-11-13), so the 1–2 GeV window carries about 14 × the weight its own bootstrap error supports. Its three-anchor curve reads 88.9% at 1 GeV (108.6% under c_low; the lead, 2026-11-13) with S = 4.24 (3.04; the lead, 2026-11-15); counted in the windows' own bootstrap errors that S is 3.23 (the review, 2026-11-15). Over the 120 stored fits, 17 are misfits with one scale and 18 were under c_low (the lead, 2026-11-15).
          - **The drawer** states the one law, and that the windows below 4 GeV do not enter c.
      - **Solid and dashed.**
        - A curve is solid over the windows it was fitted to and dashed beyond, up to the axis end and down to where it is defined (Martin's decisions, 2026-11-13, replacing "nothing is drawn below 4 GeV"): the noise fit down to 0 GeV, its `span_gev` from 1 GeV; the a₀/√E fallback down to 4 GeV.
        - **The domain** is (0, the axis end]. The noise curve rises without bound as E → 0 whenever A or C is positive, so it enters the plot from the top, at the range's upper edge, solved from C·u² + A·u + (B − y_hi²) = 0 with u = 1/E. The part above is clipped by the card's cut and caret, the caret at the entry; its tooltip gives the entry energy and the term that rises there (the noise term c/E when C > 0, else the stochastic term a/√E), and, where the entry lies below 0.1% of the axis from E = 0, says the curve runs up along the axis line there. A curve with A = C = 0 is flat and drawn from 0 GeV.
        - Where the curves on show have different spans, the note band says each fit is extrapolated beyond its own fitted windows and the drawer gives the spans. The windows below 4 GeV in All windows mode are points; those from 1 GeV with a fit weight are the noise fit's, the 0–1 GeV window and the rest no fit's.
        - **The note band says "dashed: …" only while a dashed run is drawn** on either panel (Martin's decision, 2026-11-17): at E max = 20 GeV a curve fitted through 4–20 GeV is solid to the end, and a note never describes a mark that is not drawn.
        - The dashed part is the fitted form assumed to hold where no window supports it; no band is drawn on either part (§2's recorded exception).
      - **Its range** (`axis.energy.y`). It is set by the windows alone, as on the 1/√E view: those of N ≥ 20 from 2 GeV, whiskers included. A window below 2 GeV never sets it and is counted when clipped. Measured: from 2 GeV the windows top out at 66%; from 1 GeV they reach 101%.
        - **The fallback:** with no robust window from 2 GeV, the range is provisional, set by the windows' markers, those below 2 GeV included. It is never the empty 0–1% default.
        - **The axis name** reads "provisional, no window from 2 GeV reaches N = 20".
      - **Off scale.** A clipped window takes a caret, its value in the tooltip and a drawer count. It is also named in a note band reserved above the plot, which also says where the curves extrapolate.
      - **The ratio panel.**
        - Every mark is divided by the reference: each shower's deposit noise fit a/√E ⊕ b ⊕ c/E, or its a₀/√E fit where the deposit has no noise fit (Martin's decisions, 2026-11-13, replacing "⊕ where defined, else pinned"), or a literature curve (§2's recorded exception).
        - Each series' one curve is divided by it too. The reference's own curve, 1 by construction, is not drawn, and no band is drawn about 1 (Martin's directive, 2026-11-15).
        - **Ratio marks from 1 GeV.** Against the noise fit every window from 1 GeV that the mode draws gets a mark. A window below 1 GeV has none and is counted, since no window below 1 GeV enters the deposit's noise fit. Under the a₀/√E fallback the floor stays 4 GeV. The rule for k is unchanged (windows of N ≥ 20 from 2 GeV).
        - A ratio whisker is conditional on its reference.
        - **No reference, no ratio** (`reference.key` 'none', `ratio.none`; Martin's decision, 2026-11-17). With the deposit hidden and no literature curve on, nothing on show can be divided by: no window takes a ratio mark, no curve a ratio, no 1.0 rule is drawn, and the ratio axis carries no tick, label or name, since a scale or a rule would read as a reference. The panel keeps its frame and the shared E axis and says "No ratio drawn: no reference is on show."; the screen adds "Switch on π±, e± or the deposit to draw one.", which a printed figure cannot act on. No hazard. An export's file name carries `ratio-none`.
        - The axis is logarithmic and symmetric about 1, [1/k, k]. Measured ratios run 0.14–5.5, which no linear axis centred on 1 can hold.
          - k is the first of 1.1 … 10, 20, 50 that covers the robust ratio marks: the windows alone, those of N ≥ 20 from 2 GeV, whiskers included, each against a reference that is neither provisional nor a misfit. No fit ratio sets it; one that leaves [1/k, k] takes a caret. With no robust mark, k follows the markers and the axis says provisional.
          - Robust marks beyond ×50 are counted, and the axis says "capped at ×50".
          - The ticks below 1 read 1/x, so 1/3 sits opposite 3.
      - **Encoding.**
        - The dash is extrapolation and the width is the form: the noise fit at 1.6 px, the a₀/√E fallback at 1 px.
        - Marker fill and line strength are the shower. Shower B's lines are at 70% strength, raised to keep 3:1, so the network hue reaches 91% on the light card.
        - Because of that, a right-margin column labels every drawn curve end "A" or "B" whenever two showers are on show; each literature curve on show is labelled "π±" or "e±" there too, on either panel.
          - **Each label is ink text, led by a key stroke** in its curve's own colour, dash, width and strength. Text must clear 4.5:1, which a curve colour need not: the literature hues sit near 3:1 on the dark card, the network teal at 3.39:1 on white.
        - **One pair of literature toggles, both on by default** (`models_cards.js` `RES_LITERATURE_CONTROL`, a `toggles` control; `resLiterature` 'pi,e', never in a link; Martin's requests, 2026-11-11, superseding the same day's "only the chosen curve" and its separate "÷" reference buttons).
          - **The buttons:** "π± | e±", each drawing its curve, in any combination, none included.
          - **The ratio's reference follows them** (`panels/resolution_scaling.js` `ratioReferenceChoice`):
            - one curve on: that curve;
            - both on: the one the windows lie farther from, "the one which needs scaling the most". It is the larger median |ln(σ/E ÷ curve)| over the robust windows on show (N ≥ 20 from 2 GeV, the marks that set k), or over every window on show where none is robust; π± on a tie or with no window;
            - neither on: each shower's deposit reference (its noise fit, else a₀/√E); with the deposit hidden, none (no reference, no ratio, above).
          - **Measured** (the five stored experiments, 2026-11-11, with the deposit drawn): with both on, e± is the reference on every one. With the deposit hidden (the default since 2026-11-17) the choice is judged on the model series' windows alone, said in the drawer, and can turn to π±: it does on the XGBoost recordings (review R1-2). The windows sit a median ×4.2–5.8 from e± and ×2.1–3.0 from π±, since they all lie above both curves.
          - **On the ratio panel:** the other curve is drawn divided by the reference, one line for every shower (π±/e± ≈ 1.95), with its own end label and caret. It never sets k.
          - **Why one reference, not the windows against both:** π±/e± is 1.94–2.0 from 4 to 80 GeV, so a second set of ratio marks would repeat every window about a factor 2 apart.
          - **Disclosure:** each curve on show raises the hazard "no interval reported".
            - The drawer's Selection lists the curves drawn, and What is drawn says why the reference is the one it is, with both factors. The reference curve's tooltip and the 1.0 rule's say so too.
            - An export's file name carries `lit-pi-e` with both, `ratio-<curve>` with one, `ratio-deposit` with neither, `ratio-none` with neither and the deposit hidden.
          - **Each has one identity colour in every state** (`palette.js` `LITERATURE_COLOURS`, picked by `THEME.qualitativePalette`, no THEME key): π± a brown, e± a purple. On the dark card they are #b15928 (3.34:1) and #984ea3 (3.05:1); on white, light and print, #a65628 (5.27:1) and #6a3d9a (7.65:1).
          - **Why these:** ColorBrewer colours, chosen by the largest worst-pair CIEDE2000 against the ink, E2's four hues and each other, under normal vision, deuteranopia and protanopia. The worst pair is 17.2 on the dark card and 8.8 on white. `tests/test_js_literature_colours.py` measures them.
          - The curve is dotted at 1.6 px, so a hue near 3:1 reads.
          - The figure does not state the energy range the curves were fitted over, so a curve is drawn over the whole axis, and the tooltip and drawer say so.
        - There is no series dodge on this view: every window sits at its exact E.
        - There is no zoom, only a crosshair linked across the two grids.
        - The literature buttons read "π± | e±". The equations are in their titles and on the ratio axis.
        - An export's file name carries `energy` and the curves drawn, as above.
      - **MAE/E is documented, never converted.** MAE/E = √(2/π)·σ/E holds only for unbiased Gaussian errors, and MAE also carries the bias that σ(R)/μ(R) divides out. The median relative error is the same: median|R − 1| = 0.6745·σ/E for unbiased Gaussian errors, so it is quoted beside σ/E, never converted into it.
  - **One coordinate system at a time on Views** (`voxel_views.js` `PAIR_FRAMES`, `pairDrawable`, `pairOnShow`, `syncPairs`; Martin's directives, 2026-11-06).
    - **The rule.** Views draws one 3-D pair (a 3-D card and its three paired projections) at a time, in the frame selected under Reference Frame.
      - The event view is drawn in the Absolute, per-shower translated and Local frames, the ensemble cloud in Local and the D-frame.
      - The Absolute and per-shower translated frames therefore draw the event pair, and the D-frame the cloud.
      - Local can draw both and shows one: the 3-D card's **Selection | One event** chooses (the scope, below). Local opens on the selection, which is the cloud there, as the Absolute frame opens on its selection.
      - Neither pair falls back to another frame. Before, the cloud was drawn in Local beside an Absolute event, and the event in the Absolute frame beside a D-frame cloud: two coordinate systems on one screen.
    - **Hiding** only sets the pair's `hidden` (`.voxel-pair[hidden]`, which its `display: grid` needs): its charts, camera, slices and WebGL context are kept, and a hidden pair never loads. A switch back in Local draws from the response in hand, even when the pair was hidden mid-load (`lazy_cards.js` marks such a load as nothing). Focus follows the pressed button onto the card now shown, and the warnings above the views are the pair on show's. A pair the server shut stays on show in its own frames, with its reason.
    - **Disclosure.**
      - A line above the 3-D views says which pair the selected frame cannot draw and which frames to choose to see it, listing only frames with a radio (never the legacy per-shower frame on two showers). Local has no line: the card's buttons are the choice.
      - A scope the frame cannot draw is a shut button whose title says why and which frames draw it (`scopeOffer`).
      - Where the scope in hand would show the other view in a listed frame, the line, the title and a deep link's banner add "then One event (or Selection) on its 3-D card".
      - A deep link to a card the frame cannot draw says so on the banner; one to a card Local's scope hides switches the scope first (`revealPair`), as a subpage tab does. The Methodology's badges to a 3-D card set its frame, and the cloud's its scope.
  - **The slice mode of the 3-D cards** (`voxels.js` `depthDomain`, `sliceEdges`, `slicePlan`; `voxel_views.js`; Martin's decisions, 2026-10-31).
    - **The rule.** K whole-bin slices of the drawn volume, from the first to the last depth bin holding a drawn cube, with edges ⌊kL/K⌋; never a coordinate window. The reference notebook's ±3σ cut of standardised depth put its first slice upstream of the detector, empty in every figure.
    - **A step** only swaps the drawn cubes: no request, the camera and the zoom held. The box, the colour scale and the floor stay the whole volume's. K and k are the card's own, never in the view state or the hash; K = 1 is today's card.
    - **Disclosure.** Exact shares from the server's per-layer `depth_profile`, signed attention shares kept apart; the paired depth projections mark the slice with a bracket of two face lines, never a wash over the raster.
  - **The selection scope of the 3-D cards** (`voxel_views.js`; `GET /api/selection-cells`, `query/voxel_selection.py`; Martin's directive and decisions, 2026-10-31, and his request of 2026-11-06).
    - **The default.** In the Absolute frame the card draws the whole selection: every selected event's hits, both showers, summed per detector cell, beside the Physics page's Absolute projections of the same channel. "One event" is a click away; the event picker belongs to it.
    - **Its colour** is the one-event view's channels, averaged over the selection: energy as the mean GeV/mm³ per selected event in each cell; Grad-CAM and Shap-CAM as the energy-weighted mean over the selection's hits in it, the Physics page's aggregation. Segmentation error and species are per-event quantities with no selection projection: the view draws energy and says so.
    - **The other frames.** In Local and the D-frame the selection is the co-registered cloud, the ensemble pair: Local draws it or one event, as the scope says, and the D-frame draws the cloud only, since no raster of one event exists there for the projections. The per-shower translated frame draws one event only: every shower sits at its own entry point, so their cells share no lattice to sum on, and no cloud is accumulated there.
    - **The buttons.** Both 3-D cards carry Selection | One event, lit alike; a scope the frame cannot draw is shut with its reason.
    - **The link.** `voxel_scope` (`selection` | `event`) is view state; a link that names a `voxel_event` opens that event whatever the scope, so an older bookmark keeps its meaning.
  - **The training-split check.** An analysis whose training split is not reproduced is still shown, and its cards and its Admin row carry the hazard. Reproduced means the validation/training MSE at `random_state` 42 clears the largest of 99 other seeds by the stated margin.
* **Methodology page (Page 3) requirements**:
  - **The article follows the code.** Where the two disagree, the code is right and the article is corrected. The content lives in `static/js/methodology/content/`, as plain data in one module per part.
  - **Every number it quotes comes from `static/js/methodology/constants.js`.** Each entry names its source, and `tests/test_methodology_constants.py` resolves it against the live code. A measured figure is cited with its dataset and source, never quoted as a constant.
  - **Results audits encodings.** It explains every visualisation of Pages 1 and 2 — what it encodes, why that mark and scale, which distortion it prevents. It reports no dataset's findings.
  - **Equations are native MathML** from `static/js/math.js`: a closed LaTeX subset, with no vendored library, font or CDN.
    - A command outside its whitelist throws, and a test compiles every equation.
    - Display equations are numbered, and each carries its LaTeX source to copy.
    - The D-frame's entry-anchor explainer on Page 1 sets its formulas through the same compiler, in the article's notation.
  - **The hash.** The page writes no view key. Its own place is the key `at`, which no State reads and every link to Pages 1 and 2 drops.
  - **Badges.** An "Open in Physics/Models →" badge opens `?panel=<card>&from=<anchor>&from_sec=<section>` with the reader's view. A hash without view state takes the view a cold boot would open. A Physics badge drops `event`, `compare` and `psub` unless it sets them itself, so it opens Entire selection; of these only `compare` still hides an ensemble panel (a pinned event lives on the Event viewer).
    - The landing page scrolls to the card and opens its Details drawer, which links back to the badge's place in the article.
    - A card the experiment does not serve says so on the banner, and so does one the view on screen hides, naming the view rather than the experiment.
  - **Every Details drawer links to its section.** On Pages 1 and 2 a drawer opens with a link to the article section that explains its panel: the Results subsection that audits it, at its badge row.
    - The pages do not load the article, so the map is data (`static/js/article_sections.js`). `tests/test_article_sections.py` derives it from the article and fails on drift.
    - A card two Results rows name lands on the one that audits it; the test's `AUDITED_IN` names those cases.
  - **Export.** The header's Export button downloads one zip, built in the browser: the article as pdfLaTeX (`static/js/methodology/latex.js`), the cited references as BibTeX, and every figure as SVG and as a 300 dpi PNG (`methodology/export.js`).
    - The `.tex` is ASCII: every character the content uses is mapped to LaTeX, and an unmapped one is an error. It needs only standard TeX Live packages, and `tests/test_js_latex.py` compiles it with pdflatex and bibtex.
    - The BibTeX comes from the structured `bib` fields of `content/references.js`, which a test holds to the printed `text`.
  - **Exported figures are drawn for paper** (`exhibits.js` medium `'paper'`). The page keeps its screen figures.
    - No dark ground. Where a figure shows contrast against the screen card, the card becomes a white framed panel and the labels say the numbers are measured against it.
    - Ink from `export/tokens.js` `PRINT_INK`, every text colour at 4.5:1 or more on white.
    - Drawn for the 160 mm LaTeX text width and included at 100%, so no type is below 9 pt (`MIN_PT`).

---

## 6. Remote Work on the H200 Server

* **Read the guidelines first.** Before doing anything on the H200 (connecting, copying, installing, running or stopping a job), read `~/.claude/h200/H200_GUIDELINES.md` and follow it. It lives outside this repository; the private connection details are in `~/.claude/h200/H200_ACCESS.md`.
* **This repository is public.** Never put anything into it that reveals how to reach the H200: no host address, port, account name or private-key path, in code, scripts, configuration, documentation, plans, notebooks, test fixtures, commit messages, pull requests or issues, nor in a git-ignored file that could later be committed by mistake.
  - Where a file must describe the connection, it uses placeholders (`<user>@<h200>`, `<ssh options>`, `<area>`) and points to `~/.claude/h200/H200_ACCESS.md` (private, not in the repository).
  - A helper that holds the ssh command lives outside the repository.
  - Before every commit that touches H200 work, scan the staged diff for the connection details (`H200_ACCESS.md` gives the search pattern).
