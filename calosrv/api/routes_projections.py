"""``GET /api/projections`` - the three spatial panels.

The frontend never receives raw hit rows. What it gets is three quantised
rasters plus the constants needed to read physical values back out of them,
which for the native lattice is around 35 KB in total.

What an experiment cannot serve is refused before any scan, through the
capability owner (``query/capabilities.py``), with a 422 naming the request
field: an aggregated experiment has no hits at all, a single-shower one has no
D-frame (``frame``) and no networks, so only the density channel
(``channel``). A single-shower experiment's ``model`` is accepted and has
nothing to select.

**Layer groups.** Every response carries a top-level ``depth_layers`` block
(``query/layer_profile.py``): the frame's depth numbering, its native edges as
stored, the selection's exact energy per layer and, where depth counts from
each shower's own first layer, the reach. ``depth_groups`` (13 sizes summing
to the lattice's layer count) pools the YZ and XZ depth axis into those groups
at render time, from the unpooled cached bundle; the Local frame has no common
layer grid and refuses it (422, ``field=depth_groups``). Over the 100 KB
contract the block yields before the raster: the guard trims its per-layer
arrays and reach (``layer_profile.trim_body``) and measures the same plan
again before it lowers R.
"""

from __future__ import annotations

import dataclasses

from fastapi import APIRouter, Query

from ..grid import layer_groups
from ..grid.resolution import (
    DEFAULT_RESOLUTION,
    DISPLAY_MODES,
    MAX_RESOLUTION,
    MIN_RESOLUTION,
    MODE_NATIVE,
    plan_resolution,
)
from ..db import ddl
from ..db.registry import ExperimentRecord
from ..encode.scale import SCALE_MODES, MODE_DECADES
from ..errors import ValidationError
from ..models.common import ApiMeta, Timer, envelope
from ..query import cache as cache_mod
from ..query import capabilities
from ..query import centroids, density, frame_sql, layer_profile, panels, planes, projections, sampling
from ..query import stagger as stagger_mod
from ..query import summary
from . import frame_canonical
from .deps import CursorDep, FilterDep, RecordDep, SettingsDep

router = APIRouter()


def _require(record: ExperimentRecord, frame: str, coord_system: str, channel: str) -> None:
    """Refuse a view the experiment's data cannot serve, naming the request field.

    The panels need hits; the D-frame needs two showers per event
    (``frame``); a frame needs what it is built from - the lattice, or the
    per-shower extents measured at ingest (``coord_system``); an attention
    channel needs the networks' outputs (``channel``).
    """
    caps = capabilities.require(record, "xy", "yz", "xz")
    if frame == frame_canonical.FRAME_CANONICAL:
        capabilities.require(record, "frame-canonical", field="frame")
    capabilities.require(record, f"frame-{coord_system}", field="coord_system")
    capabilities.require_choice(record, "channel", channel, caps.channels, "channel")


def _depth_groups(record: ExperimentRecord, coord_system: str, text: str | None) -> tuple[int, ...] | None:
    """The validated layer-group sizes, or None when the depth axis stays native.

    Refused with ``coord_system=local``: every shower's layers there are tilted
    by its own (θ, φ), so the superimposed showers share no layer grid to pool.
    """
    if text is None:
        return None
    if coord_system == "local":
        raise ValidationError(
            "depth_groups pools the depth axis into detector layer groups, but the Local frame has "
            "no common layer grid: each shower's layers are tilted by its own (θ, φ). Pool in the "
            "absolute frame, the D-frame or the per-shower translated frame instead.",
            field=layer_groups.FIELD,
        )
    return layer_groups.parse_counts(text, record.lattice.z.n)


def pooled_notice(pool: layer_groups.PooledAxis) -> str:
    """The sentence that says the absolute frame's depth panels are pooled, and by which operator."""
    text = (
        f"Depth pooled into {pool.n_dst} layer groups ({layer_groups.format_counts(pool.counts)}) at "
        "the lattice's stored cell edges: each group bin holds the group's energy in GeV per layer "
        f"pitch ({pool.pitch_mm:g} mm), Σ E · p / ΔZ, a weighted mean of its layers, so no bin "
        "exceeds the per-layer peak and the energy is conserved. The colour scale and its clipping "
        "counts are measured on the pooled rasters; the comb is still measured on the native raster."
    )
    if pool.beyond:
        text += (f" Group(s) {', '.join(str(m) for m in pool.beyond)} lie wholly beyond this depth "
                 "axis and are not drawn.")
    return text


@router.get("/api/projections", summary="Pre-aggregated XY, YZ and XZ projections")
def get_projections(
    con: CursorDep,
    record: RecordDep,
    spec: FilterDep,
    settings: SettingsDep,
    resolution: int = Query(
        DEFAULT_RESOLUTION,
        ge=MIN_RESOLUTION,
        le=MAX_RESOLUTION,
        description="Destination grid fineness R, used in continuous mode only.",
    ),
    display: str = Query(
        MODE_NATIVE,
        description=(
            "native: one bin per real calorimeter cell (hardware truth); in a "
            "co-registered frame, the raw 20 mm accumulation bins (the audit view). "
            "continuous: in the absolute (detector) frame, a uniform grid at resolution "
            "R built by area-weighted voxel splatting; in a co-registered frame, a "
            "conservative kernel reconstruction of the transverse axes only (Gaussian "
            "σ = 10 mm below 50 events, bilinear tent from 50), depth never smoothed. "
            "The default is native everywhere; the interface always sends it explicitly."
        ),
    ),
    coord_system: str = Query(
        "lab",
        description=(
            "lab: the absolute (detector) frame (default). trans: the per-shower "
            "translated frame (legacy): every hit shifted by its own shower's entry "
            "point P0, no rotation. local: Separation-Aligned (D-Frame), Local "
            "(shower-fixed): shifted as trans, then rotated by the shower's own "
            "R(theta, phi). Also selects which network's CAM columns are read (lab "
            "uses the absolute-frame networks)."
        ),
    ),
    model: str = Query(
        "segmentation",
        description=(
            "angle | energy | segmentation: the network whose CAM maps are shown. A "
            "single-shower experiment has no networks: the value is accepted and selects nothing."
        ),
    ),
    channel: str | None = Query(
        None,
        description=(
            "density (default), gradcam, gradcam_energy (sum of E x Grad-CAM), shapcam "
            "(signed), shapcam_energy (sum of E x Shap-CAM, signed). The attention channels "
            "need the networks' outputs: a single-shower experiment offers density only."
        ),
    ),
    mode: str | None = Query(
        None,
        description="Deprecated alias of channel, kept for existing links.",
    ),
    weighting: str = Query(
        panels.WEIGHTING_ENERGY,
        description=(
            "How a mean CAM channel is averaged per cell. energy-weighted by "
            "default; count-weighted is dominated by sub-femto-GeV dust hits."
        ),
    ),
    scale_mode: str = Query(MODE_DECADES, description="decades | percentile | fixed"),
    lock_scale: bool = Query(
        True,
        description=(
            "Anchor the colour ramp to the experiment's global maximum so that "
            "moving a slider changes the image rather than the scale."
        ),
    ),
    preview: bool = Query(
        False,
        description=(
            "Serve from the drag-preview hash sample (10%, or fewer above 100 M hits). "
            "The response is marked exact=false."
        ),
    ),
    frame: str = Query(
        frame_canonical.FRAME_LAB,
        description=(
            "lab: the absolute (detector) frame (default). canonical: Separation-Aligned "
            "(D-Frame), Translated: every selected event is co-registered by a "
            "rigid-body motion so that its shower entry points lie at ∓D_entry/2 on x′ "
            "(which the entry panel writes as D) and the front face at z′ = 0, and the "
            "panels show the ensemble-averaged energy density. Requires "
            "coord_system=lab: the D-frame is built from absolute (detector) coordinates, and "
            "two showers per event: a single-shower experiment refuses it (422, field=frame)."
        ),
    ),
    rho_norm: str = Query(
        density.NORM_SELECTION,
        description=(
            "Co-registered frames only. selection: colours relative to this "
            "selection's peak density. dataset: relative to the whole experiment's "
            "peak, so colours are comparable across selections. The reference is "
            "always reported in GeV/mm^2/event."
        ),
    ),
    anchor: str = Query(
        frame_sql.ANCHOR_BACKPROJECTED,
        description=(
            "frame=canonical only. Which entry point anchors the D-frame: backprojected "
            "(default), each shower's 3-D centroid back-projected to the front face along "
            "its incident direction; or p0, each shower's own first-layer entry point P0 "
            "(the reference notebook's origin) back-projected the same way. The response "
            "reports the transverse distance between the two definitions whichever is used."
        ),
    ),
    coordinates: str = Query(
        frame_sql.SOURCE_FILE,
        description=(
            "coord_system=trans|local only. file (default): the panels are binned from "
            "the file's own x/y_trans and x/y/z_local columns. computed: from the SE(3) "
            "motion (the shower's P0 and R(theta, phi)) applied to the laboratory lattice "
            "inside the scan, which needs no such columns. Either way the response reports "
            "the largest difference between the two over the selection."
        ),
    ),
    depth_groups: str | None = Query(
        None,
        description=(
            "Pool the depth axis of the YZ and XZ panels into 13 contiguous layer groups "
            "('Longitudinal Channels'): 13 positive integers joined by '.', summing to the "
            "experiment's lattice layer count (e.g. 5.5.5.5.5.5.5.5.4.4.4.4.4 for 60 layers). "
            "Absolute frame (both display modes), frame=canonical and coord_system=trans; refused "
            "with coord_system=local, which has no common layer grid. Omitted: native layers."
        ),
    ),
):
    timer = Timer()

    if channel is not None and mode is not None and channel != mode:
        raise ValidationError(
            f"channel={channel!r} and the deprecated mode={mode!r} disagree; send channel only.",
            field="channel",
        )
    channel = channel or mode or panels.CHANNEL_DENSITY

    for name, value, allowed in (
        ("frame", frame, frame_canonical.FRAMES),
        ("coord_system", coord_system, ddl.COORD_SYSTEMS),
        ("model", model, ddl.MODELS),
        ("channel", channel, panels.CHANNELS),
        ("rho_norm", rho_norm, density.NORMS),
        ("display", display, DISPLAY_MODES),
        ("weighting", weighting, panels.WEIGHTINGS),
        ("scale_mode", scale_mode, SCALE_MODES),
        ("anchor", anchor, frame_sql.ANCHORS),
        ("coordinates", coordinates, frame_sql.SOURCES),
    ):
        if value not in allowed:
            raise ValidationError(
                f"{name} must be one of {', '.join(allowed)}; got {value!r}.", field=name,
            )
    if frame == frame_canonical.FRAME_CANONICAL and coord_system != "lab":
        raise ValidationError(
            "frame=canonical (the D-frame) is built from absolute (detector) coordinates; "
            f"it requires coord_system=lab, not {coord_system!r}.",
            field="coord_system",
        )
    if anchor != frame_sql.ANCHOR_BACKPROJECTED and frame != frame_canonical.FRAME_CANONICAL:
        raise ValidationError(
            "anchor chooses the D-frame's entry-point definition and applies to "
            f"frame=canonical only; got anchor={anchor!r} with frame={frame!r}.",
            field="anchor",
        )
    if coordinates != frame_sql.SOURCE_FILE and coord_system == "lab":
        raise ValidationError(
            "coordinates chooses a per-shower frame's coordinate source and applies to "
            f"coord_system=trans|local only; got coordinates={coordinates!r} with "
            f"coord_system={coord_system!r}.",
            field="coordinates",
        )
    _require(record, frame, coord_system, channel)
    counts = _depth_groups(record, coord_system, depth_groups)

    if coord_system != "lab":
        from . import frame_shower

        return frame_shower.build_response(
            con, record, spec, settings, kind=coord_system,
            resolution=resolution, display=display, channel=channel, model=model,
            weighting=weighting, rho_norm=rho_norm, preview=preview, timer=timer,
            lock_scale=lock_scale, scale_mode=scale_mode, coordinates=coordinates,
            depth_groups=counts,
        )

    if frame == frame_canonical.FRAME_CANONICAL:
        # `lock_scale` and `scale_mode` are lab-frame ramp controls; the
        # canonical ramp is relative to a stated reference chosen by rho_norm.
        return frame_canonical.build_response(
            con, record, spec, settings,
            resolution=resolution, display=display, channel=channel,
            weighting=weighting, rho_norm=rho_norm, preview=preview, timer=timer,
            lock_scale=lock_scale, scale_mode=scale_mode, model=model, anchor=anchor,
            depth_groups=counts,
        )

    decision = sampling.decide(record, preview, settings.sample_percent,
                               cap_rows=settings.preview_cap_rows)
    plan = plan_resolution(record.lattice, display, resolution)

    cache = cache_mod.get_cache(settings.cache_entries)
    base = (*spec.cache_key(), decision.sampled)

    def compute():
        bundle = projections.fetch_native(
            con, record, spec, sampled=decision.sampled, model=model
        )
        if decision.sampled:
            projections.scale_sample(bundle, decision.percent)
        return bundle

    bundle = None
    was_cached = False
    if channel == panels.CHANNEL_DENSITY:
        # Density reads no CAM plane, so any network's bundle of this selection serves it.
        bundle = cache.get_any([(*base, m) for m in (model, *ddl.MODELS) ])
        was_cached = bundle is not None
    if bundle is None:
        bundle, was_cached = cache.get_or_compute((*base, model), compute)

    # Layer groups pool the depth panels at render time; the bundle above, and
    # every cache key, stay the native layers.
    pool = None
    if counts is not None:
        pool = layer_groups.pooled_operator(
            record.lattice.z.edges, counts, pitch_mm=layer_profile.layer_pitch(record))
    depth_block = layer_profile.depth_layers(
        "lab", record, edges=record.lattice.z.edges,
        profile=layer_profile.bundle_profile(bundle, "yz", channel, layer_profile.NUMBERING_DETECTOR),
        pool=pool, is_contiguous=layer_profile.lattice_contiguous(record),
    )

    centroid_sets = {k: v.as_dict() for k, v in centroids.compute(bundle).items()}
    selection = summary.summarise(con, record, spec)
    centroid_sets["truth_dataset"] = selection.as_dict()["centroid_dataset"]

    # One bin per cell keeps every 1-D bin populated, but the XY panel is a
    # product of two axes and the populated (x, y) pairs are not the full
    # product on a staggered detector. Measure it and say so rather than let a
    # geometric comb be read as shower structure.
    stagger = stagger_mod.detect(bundle.xy.planes["e"])

    # Only transient, actionable messages reach the banner. The persistent
    # explanatory notices - the staggered-lattice comb, the resolution plan's
    # caveats, the undefined-D exclusion - are delivered in `meta` and rendered
    # as info popovers beside the control they concern, so they stop consuming
    # the top of the plot area on every request.
    warnings: list[str] = []
    if decision.sampled:
        warnings.append(decision.reason)

    # Depth-panel direction overlays. The measured axes are always valid; the
    # per-event trajectories are only drawn when few enough to read, because
    # incident azimuth does not average (see summary.angular_coherence).
    coherence = summary.angular_coherence(con, record, spec)
    # Where those directions point, measured against each shower's own
    # position: the reason the azimuth is uniform, and what licenses the
    # windowed ensemble axis (query/window_axis.py).
    pointing = summary.pointing(con, record, spec)
    few_events = 0 < selection.n_events <= summary.MAX_TRAJECTORY_EVENTS

    # The two overlays are complements, not layers, and only one is honest at a
    # time. Individual trajectories are exact but unreadable in bulk. The
    # measured axis is an *ensemble* centroid per depth layer: with thousands of
    # events it converges on where the beam actually sits, but across a handful
    # of showers that are in different places it averages positions that have no
    # common centre and wanders the full width of the detector. So below the
    # trajectory threshold the individual lines are drawn and the ensemble axis
    # is withheld; above it, the reverse.
    paths = summary.trajectories(con, record, spec) if few_events else []
    axes = (
        {}
        if few_events
        else {name: panels.shower_axes(bundle, name) for name in ("yz", "xz")}
    )
    cam = planes.cam_note(model, "lab", channel)

    def assemble(plan_used, rendered, budget_notes: list[str]) -> dict:
        notices: list[dict[str, str]] = []
        for note in plan_used.warnings:
            notices.append({"scope": "resolution", "text": note})
        for note in budget_notes:
            notices.append({"scope": "resolution", "text": note})
        if stagger.staggered and plan_used.mode == MODE_NATIVE:
            notices.append({"scope": "resolution", "text": stagger.note})
        if selection.n_events_no_d and not spec.include_undefined_d:
            notices.append({
                "scope": "separation",
                "text": (
                    f"{selection.n_events_no_d:,} selected event(s) have no defined "
                    "A-B separation and are excluded."
                ),
            })
        if cam is not None:
            notices.append({"scope": "channel", "text": cam["note"]})
        if pool is not None:
            notices.append({"scope": "resolution", "text": pooled_notice(pool)})
        notes = {
            "frame": frame_canonical.FRAME_LAB,
            "coord_system": "lab",
            "model": model,
            "resolution": plan_used.as_dict(),
            "channel": channel,
            "weighting": weighting,
            "sample_percent": decision.percent if decision.sampled else 100.0,
            "stagger": stagger.as_dict(),
            "notices": notices,
            "cache": cache.info(),
        }
        if cam is not None:
            notes["cam"] = cam
        meta = ApiMeta(
            table_name=record.table_name,
            exact=bundle.exact,
            query_ms=bundle.query_ms,
            total_ms=timer.elapsed_ms,
            cached=was_cached,
            warnings=warnings,
            notes=notes,
        )
        return envelope(
            meta,
            panels=rendered,
            centroids=centroid_sets,
            selection=selection.as_dict(),
            filter=spec.as_dict(),
            overlays={
                "axes": axes,
                "trajectories": paths,
                "coherence": coherence,
                "pointing": pointing,
                "max_trajectory_events": summary.MAX_TRAJECTORY_EVENTS,
            },
            slab={
                "mm": record.lattice.slab_mm,
                "layers": record.lattice.slab_iz + 1,
                "z_front": record.lattice.z.lo,
                "note": (
                    "The XY panel sums the entrance slab: the first "
                    f"{record.lattice.slab_iz + 1} sampling layers, "
                    f"{record.lattice.slab_mm:.0f} mm from the front face at "
                    f"z = {record.lattice.z.lo:.1f} mm."
                ),
            },
            depth_layers=depth_block,
        )

    def render(plan_used):
        return panels.render_all(
            bundle,
            plan_used,
            channel=channel,
            weighting=weighting,
            global_vmax=record.cell_e_max,
            lock_scale=lock_scale,
            scale_mode=scale_mode,
            depth_pool=pool,
        )

    body = assemble(plan, render(plan), [])
    size = density.budget_size(body)
    # Over the contract, the layer block yields before the raster (brief §9.1):
    # trim it and measure the same plan again. Every later candidate keeps it
    # trimmed.
    trimmed = size >= density.RESPONSE_LIMIT and layer_profile.trim_body(body)
    if trimmed:
        size = density.budget_size(body)

    def build(plan_used, budget_notes: list[str], coarsened: bool = False) -> dict:
        built = assemble(plan_used, render(plan_used), budget_notes)
        if trimmed:
            layer_profile.trim_body(built, coarsened=coarsened)
        return built

    if size < density.RESPONSE_LIMIT or plan.mode == MODE_NATIVE:
        if size >= density.RESPONSE_LIMIT:
            # The native lattice is the hardware truth and has no coarser form;
            # it is served as measured, and says so.
            body = build(plan, [
                f"The native-lattice response measured {size:,} bytes against the "
                f"{density.RESPONSE_LIMIT:,}-byte contract and is served as it is."
            ])
        return body

    # Continuous display over the contract: lower R along the guard's own
    # sequence, re-rendering from the cached bundle and measuring each candidate
    # exactly as it is served, and disclose every step.
    notes: list[str] = []
    r = plan.r_x
    for _attempt in range(density.MAX_ATTEMPTS):
        new_r = density.next_resolution(r, resolution)
        if new_r == r:
            break
        notes.append(
            f"Resolution lowered from R = {r} to R = {new_r} to keep the response under "
            f"the 100 KB contract ({size:,} bytes at R = {r})."
        )
        r = new_r
        candidate = dataclasses.replace(
            plan_resolution(record.lattice, display, r), requested=resolution
        )
        body = build(candidate, list(notes), coarsened=True)
        size = density.budget_size(body)
        if size < density.RESPONSE_LIMIT:
            return body
    if r == plan.r_x:
        # No coarser R was left to try: the plan is served as measured.
        return build(plan, [f"The response is still {size:,} bytes at R = {r} and is served as it is."])
    return build(candidate, [
        *notes, f"The response is still {size:,} bytes at R = {r} and is served as it is."
    ], coarsened=True)
