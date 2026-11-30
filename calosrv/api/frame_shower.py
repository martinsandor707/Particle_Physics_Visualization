"""Assemble the translated and local responses of ``GET /api/projections``.

``coord_system=trans`` and ``coord_system=local`` co-register every *shower*
on its own entry point (and, in the local frame, its own incident direction),
so the two showers of each event lie on top of each other at the origin. The
envelope is the canonical one - ``meta``, ``panels``, ``centroids``,
``selection``, ``filter``, ``overlays``, ``slab`` and a ``frame`` block - read
by the same frontend code; what differs is said in the frame block and the
notices:

* **No separation.** Both showers sit at the origin by construction, so the
  voxel centroid pairs carry ``offset_mm`` (the A-B offset of the superimposed
  centroids, not a separation) and ``separation_mm`` is null. D stays the
  laboratory ``centroid_AB_distance``.
* **``frame_mean``** replaces the canonical ensemble axes: the per-event
  centroid offsets from P0 in this frame, each with its sample SD and its
  Student-t 95% interval of the mean, gated by the low-N table.
* **Directions.** The translated frame does not rotate, so every shower keeps
  its laboratory azimuth - near-uniform - and only individual trajectories are
  drawn, from the origin, for at most 50 events. In the local frame every
  incident direction is +w by construction; nothing is drawn.
* **``coordinates``** names where the frame coordinates came from - the file's
  own columns (default) or the SE(3) motion applied to the laboratory lattice
  inside the scan (``query/frame_sql.py``) - and the largest difference
  between the two over the selection, beside the ingest-time figure.

**One shower per event.** A single-shower experiment is served by the same
code: one shower is superimposed per event, so its one ``energy_voxel``
centroid has no partner and no offset, ``frame_mean`` and the coherence carry
``a`` only, and the notices never mention 'A+B' hits, the separation D or
events without one.

Order of work, window floors, kernel gates and the whole-response budget are
the canonical frame's (``frame_canonical.py``).
"""

from __future__ import annotations

from typing import Any

import duckdb

from ..config import Settings
from ..db.registry import ExperimentRecord
from ..errors import ValidationError
from ..grid import frame as frame_mod
from ..grid import layer_groups
from ..grid.frame import KIND_LOCAL, KIND_TRANS
from ..models.common import ApiMeta, Timer, envelope
from ..text import fmt_signed, typographic
from ..query import canonical, centroids, density, negative_depth, reconstruct, sampling, summary, window
from ..query import frame_sql, layer_profile
from ..query import planes as planes_mod
from ..query import shower_frames
from ..query import showers as showers_mod
from ..query import stagger as stagger_mod
from ..query.filters import FilterSpec
from ..query.shower_frames import ShowerBundle, ShowerStats
from .frame_canonical import (
    COMB_MEASURED_ON, _attenuation_notice, _floor_notice, _reference_notice, pooled_notice,
    serve_within_budget,
)

FRAME_TITLE = {KIND_TRANS: "per-shower translated", KIND_LOCAL: "local"}

DEPTH_KIND = {KIND_TRANS: "native_layers", KIND_LOCAL: "uniform_bins"}


def _panel_names(symbols: dict[str, str]) -> dict[str, str]:
    x, y, z = symbols["x"], symbols["y"], symbols["z"]
    return {"xy": f"{x}{y}", "yz": f"{y}{z}", "xz": f"{x}{z}"}


def _fmt(v: float | None) -> str:
    return fmt_signed(v, 2, plus=True)


def _comb_report(bundle: ShowerBundle, n_events: int) -> dict[str, Any]:
    """The footprint comb, measured on the raw uncropped accumulation rasters.

    Along both transverse axes of the entrance-slab raster - the translated
    and local frames do not rotate the lattice onto a common orientation the
    way the canonical frame does, so neither axis can be assumed clean - and,
    in the local frame, along w of both depth rasters, where rotated 20.5 mm
    layers are binned at the layer pitch. Each axis reports the occupancy
    lag-1 (``stagger.detect``) and the energy lag-1 of the column sums and the
    brightest row (``stagger.intensity_lag1``); any below the threshold is a
    comb.
    """
    symbols = bundle.symbols
    xy = bundle.xy.planes["e"]
    axes: dict[str, dict[str, float | None]] = {}
    for name, matrix in (("x", xy), ("y", xy.T)):
        occupancy = stagger_mod.detect(matrix)
        energy = stagger_mod.intensity_lag1(matrix)
        axes[name] = {"occupancy": occupancy.lag1, "energy_columns": energy["columns"],
                      "energy_core_row": energy["core_row"]}
    if bundle.kind == KIND_LOCAL:
        for name, matrix in (("z_yz", bundle.yz.planes["e"]), ("z_xz", bundle.xz.planes["e"])):
            energy = stagger_mod.intensity_lag1(matrix)
            axes[name] = {"occupancy": None, "energy_columns": energy["columns"],
                          "energy_core_row": energy["core_row"]}

    def worst(values: dict[str, float | None]) -> float | None:
        present = [v for v in values.values() if v is not None]
        return min(present) if present else None

    lag1 = {"x": worst(axes["x"]), "y": worst(axes["y"])}
    if bundle.kind == KIND_LOCAL:
        present = [v for v in (worst(axes["z_yz"]), worst(axes["z_xz"])) if v is not None]
        lag1["z"] = min(present) if present else None
    combed = [name for name, v in lag1.items() if v is not None and v < stagger_mod.COMB_THRESHOLD]
    measured = ", ".join(f"{symbols[name]} {_fmt(v)}" for name, v in lag1.items())

    splat = (
        "each cell's footprint is integrated exactly by area-weighted box overlap"
        if bundle.kind == KIND_TRANS else
        f"each cell was split into {bundle.subsample_k} × {bundle.subsample_k} × {bundle.k_z} "
        "rotated sub-deposits"
    )
    if all(v is None for v in lag1.values()):
        note = (
            f"Cell-footprint comb not measurable on this {FRAME_TITLE[bundle.kind]} window: too "
            "few bins for the lag-1 statistics."
        )
    elif combed:
        note = (
            f"A cell-footprint comb is measurable on the raw {FRAME_TITLE[bundle.kind]} "
            f"accumulation grid, before any display smoothing, along "
            f"{' and '.join(symbols[name] for name in combed)} (worst lag-1 per axis: {measured}); "
            f"{splat} over {n_events:,} event(s). Native Grid shows it as measured; Continuous "
            "Field smooths it for display, which hides it rather than removing it. It is "
            "detector segmentation, not shower structure."
        )
    else:
        note = (
            f"No cell-footprint comb measured on the raw {FRAME_TITLE[bundle.kind]} accumulation "
            f"grid, before any display smoothing (worst lag-1 per axis: {measured}); {splat}."
        )
    return {
        "staggered": bool(combed),
        "combed_axes": combed,
        "lag1": lag1,
        "axes": axes,
        "threshold": stagger_mod.COMB_THRESHOLD,
        "measured_on": COMB_MEASURED_ON,
        "note": note,
    }


def _superimposed_pairs(pairs: dict[str, centroids.CentroidPair], symbols: dict[str, str]) -> dict[str, Any]:
    """Voxel centroid pairs with the A-B distance renamed to what it is here.

    A single shower's centroid has no partner, so no offset either.
    """
    out = {}
    for key, pair in pairs.items():
        data = pair.as_dict()
        if pair.b is None:
            data["offset_mm"] = None
            out[key] = data
            continue
        data["offset_mm"] = data.pop("separation_mm")
        data["separation_mm"] = None
        data["offset_note"] = (
            f"A-B offset of the two superimposed ensemble centroids in the {symbols['x']}{symbols['y']} "
            "plane, each relative to its own shower's entry point: not a separation, which "
            "is D, the absolute-frame 3-D centroid distance."
        )
        out[key] = data
    return out


def _frame_mean(stats: ShowerStats, kind: str) -> dict[str, Any]:
    """Mean per-event centroid of each shower in this frame, with SD and t-interval.

    Shower B's slots are null for a single-shower experiment, and every
    shower's for an empty selection, which has no centroid to mark.
    """
    n = stats.n_events

    def point(shower: str) -> dict[str, Any] | None:
        if shower not in stats.mean or n == 0:
            return None
        m = stats.mean[shower]
        return {"x": m["x"].mean, "y": m["y"].mean, "z": m["z"].mean, "energy": None}

    def per(shower: str, attr: str) -> dict[str, float | None] | None:
        if shower not in stats.mean or n == 0:
            return None
        return {axis: getattr(stats.mean[shower][axis], attr) for axis in "xyz"}

    two = len(stats.showers) > 1
    if n == 0:
        dof = None
    elif n < 2:
        own = "centroids" if two else "centroid"
        dof = f"N = 1: a single event's own {own}; no dispersion or interval is defined."
    elif n < frame_mod.PROVISIONAL_N:
        dof = (
            f"N = {n}: SD with ddof = 1 and a Student-t 95% interval on {n - 1} degree(s) of "
            "freedom; weak evidence, labelled provisional."
        )
    else:
        dof = f"N = {n}: SD with ddof = 1 and a Student-t 95% interval on {n - 1} degrees of freedom."
    column = "centroid_*_trans" if kind == KIND_TRANS else "centroid_*_local"
    whose = "each shower's" if two else "the shower's"
    # One event has no ensemble to average: its marker is that event's own
    # centroid, and is labelled so wherever the label travels.
    if n == 0:
        label = "No event in the selection: no centroid"
    elif n < 2:
        label = (f"This single event's own centroid ({column}), relative to {whose} entry point: "
                 "not an ensemble mean")
    else:
        label = f"Mean per-event centroid ({column}), relative to {whose} entry point"
    return {
        "label": label,
        "a": point("a"),
        "b": point("b"),
        "separation_mm": None,
        "n": n,
        "sd": {"a": per("a", "sd"), "b": per("b", "sd")},
        "ci95_half": {"a": per("a", "ci95_half"), "b": per("b", "ci95_half")},
        "dof_note": dof,
    }


def _coordinates_block(bundle: ShowerBundle, record: ExperimentRecord, kind: str) -> dict[str, Any]:
    """Where the panels' coordinates came from, and how far the two sources differ."""
    source = bundle.coordinate_source
    residual = bundle.coordinate_residual_mm
    tolerance = shower_frames.COORDINATE_TOLERANCE_MM
    values = ((record.ingest_report or {}).get("verification") or {}).get("values") or {}
    ingest = values.get(shower_frames.INGEST_RESIDUAL_KEY[kind])
    columns = "x/y_trans and the own-shower layer" if kind == KIND_TRANS else "x/y/z_local"
    motion = (
        "the shower's entry point P0 subtracted from the laboratory position"
        if kind == KIND_TRANS else
        "R(θ, φ) of the shower applied to the laboratory position about its entry point P0"
    )
    if residual is None:
        measured = "no hit was scanned, so no residual was measured"
    else:
        # The residuals are tiny, so `.3g` writes an exponent: its sign takes
        # the typographic minus like every other rendered number.
        measured = typographic(
            f"over this selection the two differ by at most {residual:.3g} mm"
            + (f" (ingest-wide {float(ingest):.3g} mm)" if ingest is not None else "")
            + (", within the " if residual <= tolerance else ", above the ")
            + f"{tolerance:g} mm tolerance"
        )
    if source == frame_sql.SOURCE_FILE:
        text = (
            f"Coordinates: the file's own {columns}, as every response of this frame binned "
            f"them; the same motion ({motion}) was applied to every hit inside the scan as a "
            f"cross-check, and {measured}."
        )
    else:
        text = (
            f"Coordinates: recomputed inside the scan as {motion}; the file's own {columns} "
            f"were not used for binning, and {measured}."
        )
    return {
        "source": source,
        "residual_max_mm": residual,
        "tolerance_mm": tolerance,
        "ingest_residual_mm": float(ingest) if ingest is not None else None,
        "ingest_residual_key": shower_frames.INGEST_RESIDUAL_KEY[kind],
        "within_tolerance": None if residual is None else bool(residual <= tolerance),
        "note": text,
    }


def build_response(
    con: duckdb.DuckDBPyConnection,
    record: ExperimentRecord,
    spec: FilterSpec,
    settings: Settings,
    *,
    kind: str,
    resolution: int,
    display: str,
    channel: str,
    model: str,
    weighting: str,
    rho_norm: str,
    preview: bool,
    timer: Timer,
    lock_scale: bool | None = None,
    scale_mode: str = "decades",
    coordinates: str = frame_sql.SOURCE_FILE,
    depth_groups: tuple[int, ...] | None = None,
) -> dict[str, Any]:
    """The full translated- or local-frame response, budgeted as it goes on the wire.

    ``depth_groups`` pools the translated frame's relative layers into layer
    groups at render time; the route refuses it in the Local frame, which has
    no common layer grid.
    """
    if depth_groups is not None and kind == KIND_LOCAL:  # pragma: no cover - the route refuses first
        raise ValidationError("the Local frame has no common layer grid to pool",
                              field=layer_groups.FIELD)
    if kind not in frame_mod.SHOWER_KINDS:  # pragma: no cover - the route validates first
        raise ValidationError(f"not a per-shower frame: {kind!r}", field="coord_system")
    if coordinates not in frame_sql.SOURCES:  # pragma: no cover - the route validates first
        raise ValidationError(f"unknown coordinate source: {coordinates!r}", field="coordinates")
    if record.frame_bounds is None or record.lattice is None:
        raise ValidationError(
            f"Experiment {record.table_name!r} has no per-shower frame extents; re-ingest it "
            "to use the per-shower translated and local frames.",
            field="coord_system",
        )
    lattice = record.lattice
    decision = sampling.decide(record, preview, settings.sample_percent,
                               cap_rows=settings.preview_cap_rows)
    footprint = canonical.cell_footprint(con, record)
    # Two showers per event, or one: what the notices may say about 'A+B'
    # hits, the separation D and the events without one.
    two = len(showers_mod.of(record)) == 2
    # C9 in the Local frame, where w is the depth it is defined on: the hits
    # upstream of each shower's entry point, from the event table's Group-1
    # sums. Computed once, outside the budget guard's re-renders; a stale
    # experiment gets available: false and the reason.
    negative_w = negative_depth.summarise(con, record, spec) if kind == KIND_LOCAL else None
    symbols = shower_frames.SYMBOLS[kind]
    names = _panel_names(symbols)
    title = FRAME_TITLE[kind]

    if channel == planes_mod.CHANNEL_DENSITY:
        bundle, stats, grid, k, was_cached = shower_frames.density_bundle_for(
            con, record, spec, settings, kind, footprint, decision.sampled, decision.percent, model,
            source=coordinates)
    else:
        bundle, stats, grid, k, was_cached = shower_frames.bundle_for(
            con, record, spec, settings, kind, footprint, decision.sampled, decision.percent, model,
            source=coordinates)
    coordinate_block = _coordinates_block(bundle, record, kind)

    kernel = reconstruct.choose_kernel(display, stats.n_events)
    comb = _comb_report(bundle, stats.n_events)
    fit = window.fit_window(bundle)
    reference = None
    if rho_norm == density.NORM_DATASET:
        reference = shower_frames.dataset_reference(con, record, settings, kind, footprint)

    depth_edges = grid.axis("z").edges
    pool = None if depth_groups is None else layer_groups.pooled_operator(depth_edges, depth_groups)
    if kind == KIND_TRANS:
        depth_block = layer_profile.depth_layers(
            kind, record, edges=depth_edges,
            profile=layer_profile.bundle_profile(
                bundle, "xz", channel, layer_profile.NUMBERING_RELATIVE,
                outside_gev=bundle.energy_outside, plane_outside=bundle.plane_outside),
            reach_block=layer_profile.reach(con, record, spec, grid.n_z),
            pool=pool, is_contiguous=True,
        )
    else:
        n_relative = int(record.frame_bounds.n_layers_trans)
        depth_block = layer_profile.depth_layers(
            kind, record, edges=None,
            profile=layer_profile.layer_table_profile(con, record, spec, n_relative),
            reach_block=layer_profile.reach(con, record, spec, n_relative),
        )

    def render(limit: int, **resume: Any) -> dict[str, Any]:
        return density.render_canonical(
            bundle, fit, display, resolution, channel, weighting, rho_norm, reference,
            limit=limit, kernel=kernel, symbols=symbols, depth_pool=pool, **resume,
        )

    rendered = render(density.PAYLOAD_LIMIT)

    centroid_sets = _superimposed_pairs(centroids.compute(bundle), symbols)
    centroid_sets["frame_mean"] = _frame_mean(stats, kind)

    selection_dict = summary.summarise(con, record, spec).as_dict()
    selection_dict["centroid_dataset"]["label"] = (
        f"Dataset centroid{'s' if two else ''} (absolute-frame per-event average; not drawn in "
        f"the {title} frame - see centroids.frame_mean)"
    )

    if kind == KIND_TRANS:
        coherence = summary.angular_coherence(con, record, spec)
        coherence["note"] = (
            "The per-shower translated frame does not rotate, so every shower keeps its "
            "absolute-frame incident direction and the azimuth keeps its absolute-frame "
            "distribution (resultant length above): no averaged direction is drawn. "
            "Individual trajectories are drawn from the origin for at most "
            f"{summary.MAX_TRAJECTORY_EVENTS} events."
        )
        trajectories = (
            shower_frames.trajectories_from_origin(con, record, spec, summary.MAX_TRAJECTORY_EVENTS)
            if stats.n_events <= summary.MAX_TRAJECTORY_EVENTS else []
        )
        overlays: dict[str, Any] = {
            "axes": {},
            "trajectories": trajectories,
            "coherence": coherence,
            "max_trajectory_events": summary.MAX_TRAJECTORY_EVENTS,
        }
    else:
        coherence = None
        overlays = {}

    warnings: list[str] = []
    if decision.sampled:
        warnings.append(decision.reason)

    cam_view = planes_mod.view(channel)
    depth_axis = grid.axis("z")
    depth_edges = depth_axis.edges
    layer = float(record.frame_bounds.layer_pitch_mm)

    def assemble(rendered: dict[str, Any], budget_notes: list[str]) -> dict[str, Any]:
        notices: list[dict[str, str]] = []
        for note in (*rendered["resolution"]["warnings"], *rendered["notices"], *budget_notes):
            notices.append({"scope": "resolution", "text": note})
        if pool is not None:
            notices.append({"scope": "resolution", "text": pooled_notice(pool)})
        notices.append({"scope": "frame", "text": (
            f"{title.capitalize()} frame: {stats.n_events:,} event(s), {stats.n_showers:,} showers "
            "superimposed at their own entry points"
            + (", each rotated so its incident direction is +w" if kind == KIND_LOCAL else "")
            + ". ⟨ρ⟩ is energy per event and per mm², so it sums both showers of an event."
        ) if two else (
            f"{title.capitalize()} frame: {stats.n_showers:,} shower(s), one per event, superimposed "
            "at their own entry points"
            + (", each rotated so its incident direction is +w" if kind == KIND_LOCAL else "")
            + ". ⟨ρ⟩ is energy per event and per mm²."
        )})
        notices.append({"scope": "frame", "text": comb["note"]})
        notices.append({"scope": "frame", "text": _floor_notice(channel, display, rendered["panels"], names)})
        # The coordinates note travels once, in frame.coordinates.note; the client
        # puts it into the frame dot after the floor notice (frame_views.frameNotices).
        if stats.n_excluded_no_frame:
            notices.append({"scope": "frame", "text": (
                f"{stats.n_excluded_no_frame:,} selected event(s) have no A-B separation (no "
                f"shower-A centroid); they are excluded from N and from every {title} panel."
            ) if two else (
                f"{stats.n_excluded_no_frame:,} selected event(s) have no incident direction or "
                f"entry point P0; they are excluded from N and from every {title} panel."
            )})
        if spec.include_undefined_d:
            notices.append({"scope": "separation", "text": (
                "Events with an undefined A-B separation are not co-registered in the "
                f"{title} frame: including them changes nothing in its panels."
            )})
        if stats.n_ab:
            notices.append({"scope": "frame", "text": (
                f"{stats.n_ab:,} hit(s) labelled 'A+B' sit at the origin of this frame and are "
                "counted with shower B."
            )})
        if cam_view.is_cam:
            notices.append({"scope": "frame", "text": planes_mod.cam_note(model, kind, channel)["note"]})
            zero = stats.cam_zero.get(cam_view.cam, 0)
            if zero:
                notices.append({"scope": "frame", "text": (
                    f"{zero:,} selected event(s) have an all-zero map from the {model} network in "
                    f"the {title} frame; they contribute energy but no attention."
                )})
        if rho_norm == density.NORM_DATASET:
            ref_k = rendered["rho"].get("ref_k")
            if kind == KIND_LOCAL and ref_k and ref_k != k:
                notices.append({"scope": "frame", "text": (
                    f"The dataset reference peak was measured with {ref_k} × {ref_k} × "
                    f"{bundle.k_z} sub-deposits per cell and this selection with {k} × {k} × "
                    f"{bundle.k_z}; a peak is a maximum statistic, so the two differ by the "
                    "footprint discretisation and colours are comparable only to that extent."
                )})
            attenuation = None if cam_view.is_cam else _attenuation_notice(rendered["rho"])
            if attenuation:
                for prime, sym in (("X′Y′", names["xy"]), ("Y′Z′", names["yz"]), ("X′Z′", names["xz"])):
                    attenuation = attenuation.replace(prime, sym)
                notices.append({"scope": "frame", "text": attenuation})
        reference = _reference_notice(channel, rendered["rho"].get("norm", rho_norm), grid.pitch)
        if reference:
            notices.append({"scope": "frame", "text": reference})
        if lock_scale is False or scale_mode != "decades":
            notices.append({"scope": "frame", "text": (
                "lock_scale and scale_mode are absolute-frame ramp controls and are ignored "
                f"here: the {title} ramp is relative to the reference chosen by rho_norm."
            )})
        # An empty selection has no evidence to call weak, and no mean centroid.
        if fit.provisional and stats.n_events:
            notices.append({"scope": "frame", "text": (
                f"With {stats.n_events} event(s) the fitted display ranges and the mean centroids "
                "rest on weak evidence and are labelled provisional."
            )})
        if kind == KIND_LOCAL:
            notices.append({"scope": "frame", "text": (
                "w is each shower's incident direction by construction; no ensemble axis or "
                "Rayleigh statistic is drawn because none could carry information."
            )})

        frame_block: dict[str, Any] = {
            "kind": kind,
            "anchor": "own_shower_entry_point",
            "anchor_note": (
                "Each hit is shifted by its own shower's entry point P0 - the energy-weighted "
                "x, y centroid of that shower's first populated layer, at that layer's depth"
                + (" - and rotated by that shower's R(θ, φ), so its incident direction is +w"
                   if kind == KIND_LOCAL else "")
                + (". D (the slider) is the absolute-frame 3-D centroid distance." if two else
                   ". One shower per event: there is no separation D.")
            ),
            "symbols": symbols,
            "pitch_mm": grid.pitch,
            "depth_mm": float(depth_edges[-1] - depth_edges[0]),
            "depth": {
                "policy": DEPTH_KIND[kind],
                "text": bundle.depth_policy,
                "pitch_mm": layer,
                "n": grid.n_z,
                "range_mm": [float(depth_edges[0]), float(depth_edges[-1])],
            },
            "footprint_mm": [footprint[0], footprint[1]],
            "splat": {
                "regime": bundle.splat_regime,
                "k": None if kind == KIND_TRANS else k,
                "k_z": None if kind == KIND_TRANS else bundle.k_z,
                "budget_rows": frame_mod.SUBSAMPLE_ROW_BUDGET,
            },
            "subsample_k": None if kind == KIND_TRANS else k,
            "rows_scanned": int(round(stats.n_hits * (decision.percent / 100.0 if decision.sampled else 1.0))),
            "window": {
                **grid.as_dict(),
                "planned_from": "dataset energy-weighted 10⁻⁴ and 0.9999 quantiles plus half a footprint",
                "energy_outside_gev": bundle.energy_outside,
                "energy_fraction_outside": round(bundle.energy_fraction_outside, 8),
                "hits_outside": bundle.n_outside,
            },
            "fit": fit.as_dict(),
            **stats.as_dict(),
            "d_dataset": {
                "mean": stats.d_dataset.mean,
                "ci95_half": stats.d_dataset.ci95_half,
                "sd": stats.d_dataset.sd,
                "n": stats.d_dataset.n,
            },
            "coordinates": coordinate_block,
            "comb": comb,
            "rho": rendered["rho"],
            "reconstruction": rendered["reconstruction"],
            "notes": [],
        }
        if coherence is not None:
            frame_block["coherence"] = {"r_a": coherence.get("r_a"), "r_b": coherence.get("r_b"),
                                        "n": coherence.get("n")}
        if negative_w is not None:
            frame_block["negative_w"] = negative_w

        meta = ApiMeta(
            table_name=record.table_name,
            exact=bundle.exact,
            query_ms=bundle.query_ms,
            total_ms=timer.elapsed_ms,
            cached=was_cached,
            warnings=warnings,
            notes={
                "frame": kind,
                "coord_system": kind,
                "coordinates": coordinates,
                "model": model,
                "resolution": rendered["resolution"],
                "channel": channel,
                "weighting": weighting,
                **({"cam": planes_mod.cam_note(model, kind, channel)} if cam_view.is_cam else {}),
                "sample_percent": decision.percent if decision.sampled else 100.0,
                # No meta.stagger: it was an exact copy of frame.comb, whose
                # measured_on CLAUDE.md names (review R-4). The lab frame keeps it.
                "notices": notices,
                "cache": shower_frames.cache_for(settings, kind).info(),
            },
        )

        slab_layers = lattice.slab_iz + 1
        return envelope(
            meta,
            panels=rendered["panels"],
            centroids=centroid_sets,
            selection=selection_dict,
            filter=spec.as_dict(),
            overlays=overlays,
            slab={
                "mm": slab_layers * layer,
                "layers": slab_layers,
                "z_front": 0.0,
                "note": (
                    f"The {names['xy']} panel sums each shower's entrance slab: its own first "
                    f"{slab_layers} sampling layers ({slab_layers * layer:.0f} mm), counted from "
                    "the layer holding its entry point"
                    + (", projected onto the plane perpendicular to its incident direction."
                       if kind == KIND_LOCAL else ".")
                ),
            },
            frame=frame_block,
            depth_layers=depth_block,
        )

    return serve_within_budget(assemble, render, rendered, display)

