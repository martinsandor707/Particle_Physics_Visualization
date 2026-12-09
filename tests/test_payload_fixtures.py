"""Recorded route payloads: one source of truth for the pytest contracts and the Node renderers.

The frontend's option builders are tested under Node against real payloads,
not hand-written shapes (the design critique's fix: backend payloads win and
the frontend adapts). Each entry below is served by a booted fixture,
validated against its contract, and stored under ``tests/fixtures/payloads/``.

The stored files must equal what the backend serves today, up to timing
fields and the byte counts a guard quotes. When a payload changes on purpose,
regenerate them:

    CALOSRV_WRITE_PAYLOAD_FIXTURES=1 .venv/bin/python -m pytest -q tests/test_payload_fixtures.py

and the Node tests read the new shape.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

import contract_check
from conftest import (
    BASELINE_TABLE, SEED_FILE, SINGLE_EVENTS_TABLE, SINGLE_HITS_TABLE, XGB_SOURCE, xgb_table,
)

OUT = Path(__file__).resolve().parent / "fixtures" / "payloads"
WRITE = os.environ.get("CALOSRV_WRITE_PAYLOAD_FIXTURES") == "1"

#: Fields that vary from run to run.
TIMING = {"query_ms", "total_ms", "elapsed_ms", "cached", "cache", "created_at", "updated_at"}
_BYTES = re.compile(r"\d[\d,]* bytes")

HITS = {"table_name": SINGLE_HITS_TABLE}
EVENTS = {"table_name": SINGLE_EVENTS_TABLE}
BASE = {"table_name": BASELINE_TABLE}
#: The uniform layer-group partition of the base lattice's 56 layers (``grid/layer_groups.py``).
BASE_UNIFORM_GROUPS = "5.5.5.5.4.4.4.4.4.4.4.4.4"
#: The aggregate ``xgb_client`` analyses with its in-test XGBoost models.
XGB = {"table_name": xgb_table(XGB_SOURCE)}
#: A particle filter the baseline's event 0 meets through shower A alone.
PARTICLE_2_3 = {"particle_p_min": 2.0, "particle_p_max": 3.0}
#: The event pickers' whole-experiment basis.
EXPERIMENT = {"basis": "experiment"}

#: name -> (fixture, path, params, contract or None)
PAYLOADS: dict[str, tuple[str, str, dict, str | None]] = {
    # Capabilities of all three kinds.
    "experiments": ("single_client", "/api/experiments", {}, "experiments"),
    # C7 profiles.
    "profiles_single_w": ("single_client", "/api/profiles", {**HITS, "depth": "w"}, "profiles"),
    "profiles_single_native": ("single_client", "/api/profiles", {**HITS, "depth": "native"},
                               "profiles"),
    "profiles_two_w": ("synthetic_client", "/api/profiles", {"depth": "w"}, "profiles"),
    # B1, B2, resolution.
    "response_single_hits": ("single_client", "/api/response", HITS, "response"),
    "response_single_events": ("single_client", "/api/response", EVENTS, "response"),
    "response_two": ("synthetic_client", "/api/response", {}, "response"),
    # B3.
    "b3_single_notebook": ("single_client", "/api/energy-distribution",
                           {**HITS, "slice_by": "momentum"}, "energy_momentum"),
    "b3_single_bins": ("single_client", "/api/energy-distribution",
                       {**HITS, "slice_by": "momentum", "p_slices": "bins"}, "energy_momentum"),
    "b3_events_bins": ("single_client", "/api/energy-distribution",
                       {**EVENTS, "slice_by": "momentum", "p_slices": "bins"}, "energy_momentum"),
    "b3_two_truth": ("synthetic_client", "/api/energy-distribution",
                     {"slice_by": "momentum", "p_slices": "bins", "series": "truth"},
                     "energy_momentum"),
    "energy_d_two": ("synthetic_client", "/api/energy-distribution", {}, None),
    # C4 distributions.
    "distribution_single_u": ("single_client", "/api/distributions", {**HITS, "quantity": "u"},
                              "distributions"),
    "distribution_single_energy": ("single_client", "/api/distributions",
                                   {**HITS, "quantity": "energy"}, "distributions"),
    "distribution_single_theta_hit": ("single_client", "/api/distributions",
                                      {**HITS, "quantity": "theta", "weighting": "hit"},
                                      "distributions"),
    "distribution_single_phi": ("single_client", "/api/distributions",
                                {**HITS, "quantity": "phi"}, "distributions"),
    "distribution_events_p": ("single_client", "/api/distributions", {**EVENTS, "quantity": "p"},
                              "distributions"),
    "distribution_two_p": ("synthetic_client", "/api/distributions", {"quantity": "p"},
                           "distributions"),
    # C8 correlations.
    "correlation_single_lab": ("single_client", "/api/correlations",
                               {**HITS, "coord_system": "lab"}, "correlations"),
    "correlation_single_local": ("single_client", "/api/correlations",
                                 {**HITS, "coord_system": "local"}, "correlations"),
    "correlation_two_lab": ("synthetic_client", "/api/correlations", {"coord_system": "lab"},
                            "correlations"),
    # C1 + C9.
    "statistics_single_lab": ("single_client", "/api/statistics",
                              {**HITS, "coord_system": "lab"}, "statistics"),
    "statistics_single_local": ("single_client", "/api/statistics",
                                {**HITS, "coord_system": "local"}, "statistics"),
    "statistics_two_local": ("synthetic_client", "/api/statistics", {"coord_system": "local"},
                             "statistics"),
    # C11.
    "primaries_single": ("single_client", "/api/primaries", HITS, "primaries"),
    # Page 2, 2-D: network E2 and prediction density (two-shower), the feature explorer.
    "perf_two_energy": ("synthetic_client", "/api/model-performance",
                        {"slice_by": "momentum_bin", "model": "energy"}, "performance_momentum"),
    "perf_two_angle": ("synthetic_client", "/api/model-performance",
                       {"slice_by": "momentum_bin", "model": "angle"}, "performance_momentum"),
    "pred_density_two_energy": ("synthetic_client", "/api/prediction-density",
                                {"model": "energy", "coord_system": "lab"}, "prediction_density"),
    "pred_density_two_angle": ("synthetic_client", "/api/prediction-density",
                               {"model": "angle", "coord_system": "lab"}, "prediction_density"),
    # σ/E against 1/√E: every kind, the unpaired aggregate without a model series. The four
    # first recordings keep their names under the sample estimator, s(R)/R̄, whose numbers the
    # Estimator control did not move (2026-11-12); the median (the default) and robust ones are
    # recorded beside them on the same clients.
    "res_scaling_two": ("synthetic_client", "/api/resolution-scaling", {"estimator": "sample"},
                        "resolution_scaling"),
    "res_scaling_single_hits": ("single_client", "/api/resolution-scaling",
                                {**HITS, "estimator": "sample"}, "resolution_scaling"),
    "res_scaling_single_events": ("single_client", "/api/resolution-scaling",
                                  {**EVENTS, "estimator": "sample"}, "resolution_scaling"),
    "res_scaling_median_two": ("synthetic_client", "/api/resolution-scaling",
                               {"estimator": "median"}, "resolution_scaling"),
    "res_scaling_median_single_hits": ("single_client", "/api/resolution-scaling",
                                       {**HITS, "estimator": "median"}, "resolution_scaling"),
    "res_scaling_median_single_events": ("single_client", "/api/resolution-scaling",
                                         {**EVENTS, "estimator": "median"}, "resolution_scaling"),
    "res_scaling_robust_two": ("synthetic_client", "/api/resolution-scaling",
                               {"estimator": "robust"}, "resolution_scaling"),
    "res_scaling_robust_single_hits": ("single_client", "/api/resolution-scaling",
                                       {**HITS, "estimator": "robust"}, "resolution_scaling"),
    "res_scaling_robust_single_events": ("single_client", "/api/resolution-scaling",
                                         {**EVENTS, "estimator": "robust"}, "resolution_scaling"),
    "features_single_catalog": ("single_client", "/api/features", {**HITS, "view": "catalog"},
                                "features"),
    "features_single_describe": ("single_client", "/api/features",
                                 {**HITS, "view": "describe", "classes": "windows"}, "features"),
    "features_single_corr": ("single_client", "/api/features",
                             {**HITS, "view": "corr", "classes": "label", "class_index": "pooled"},
                             "features"),
    "features_single_hist": ("single_client", "/api/features",
                             {**HITS, "view": "hist", "classes": "windows", "feature": "depth"},
                             "features"),
    "features_single_hist_phi": ("single_client", "/api/features",
                                 {**HITS, "view": "hist", "classes": "label",
                                  "feature": "avg_phi_circ"}, "features"),
    "features_single_hist2d": ("single_client", "/api/features",
                               {**HITS, "view": "hist2d", "classes": "label", "feature": "depth"},
                               "features"),
    "features_events_describe": ("single_client", "/api/features",
                                 {**EVENTS, "view": "describe", "classes": "bins"}, "features"),
    "features_two_corr": ("synthetic_client", "/api/features",
                          {"view": "corr", "classes": "windows", "class_index": "pooled",
                           "shower": "a"}, "features"),
    # 3-D views (Page 2): the densest event's cubes and the ensemble cloud.
    "pick_single_densest": ("single_client", "/api/event/pick", {**HITS, "rule": "densest"},
                            None),
    "event_voxels_base_lab": ("single_client", "/api/event",
                              {**BASE, "event_number": 0, "format": "voxels", "frame": "lab"},
                              "event_voxels"),
    "event_voxels_base_local_shapcam": ("single_client", "/api/event",
                                        {**BASE, "event_number": 0, "format": "voxels",
                                         "frame": "local", "shower": "a", "channel": "shapcam"},
                                        "event_voxels"),
    "event_voxels_base_canonical": ("single_client", "/api/event",
                                    {**BASE, "event_number": 0, "format": "voxels",
                                     "frame": "canonical"}, "event_voxels"),
    # Event 3 is the single-shower fixture's densest (pick_single_densest).
    "event_voxels_single_species": ("single_client", "/api/event",
                                    {**HITS, "event_number": 3, "format": "voxels", "frame": "lab",
                                     "channel": "species"}, "event_voxels"),
    "event_voxels_single_local": ("single_client", "/api/event",
                                  {**HITS, "event_number": 3, "format": "voxels",
                                   "frame": "local"}, "event_voxels"),
    "voxels_base_local": ("single_client", "/api/voxels", {**BASE, "frame": "local"}, "voxels"),
    "voxels_base_canonical_shapcam": ("single_client", "/api/voxels",
                                      {**BASE, "frame": "canonical",
                                       "channel": "shapcam_energy"}, "voxels"),
    "voxels_single_local": ("single_client", "/api/voxels", {**HITS, "frame": "local"}, "voxels"),
    "voxels_two_local": ("synthetic_client", "/api/voxels", {"frame": "local"}, "voxels"),
    # The Absolute-frame cells card on the whole selection: both showers summed, energy per event.
    "selection_cells_base": ("single_client", "/api/selection-cells", BASE, "selection_cells"),
    "selection_cells_base_shapcam": ("single_client", "/api/selection-cells",
                                     {**BASE, "channel": "shapcam"}, "selection_cells"),
    "selection_cells_single": ("single_client", "/api/selection-cells", HITS, "selection_cells"),
    # The 2 x 2 on one shower, and the Local frame's C9 block.
    "projections_single_lab": ("single_client", "/api/projections", HITS, None),
    "projections_single_local": ("single_client", "/api/projections",
                                 {**HITS, "coord_system": "local"}, None),
    "projections_base_lab": ("single_client", "/api/projections", BASE, None),
    # Layer groups: depth_layers in the per-shower translated frame and the D-frame, the pooled
    # depth axis (13 groups, the uniform partition of the base lattice's 56 layers), and one
    # event's raster frames with their layer_planes.
    "projections_base_trans": ("single_client", "/api/projections",
                               {**BASE, "coord_system": "trans"}, None),
    "projections_base_canonical": ("single_client", "/api/projections",
                                   {**BASE, "frame": "canonical"}, None),
    "projections_base_lab_pooled": ("single_client", "/api/projections",
                                    {**BASE, "depth_groups": BASE_UNIFORM_GROUPS}, None),
    "projections_base_trans_pooled": ("single_client", "/api/projections",
                                      {**BASE, "coord_system": "trans",
                                       "depth_groups": BASE_UNIFORM_GROUPS}, None),
    "event_raster_base": ("single_client", "/api/event", {**BASE, "event_number": 0}, None),
    # The particle filter (event pickers only). On the baseline's two events p 2-3 GeV selects
    # event 0 through shower A only: its raster is the one candidate; event 1's cubes are drawn as
    # asked outside the candidates, with the warning. 5-6 GeV holds no candidate (N = 0).
    "candidates_base_off": ("single_client", "/api/event/candidates", {**BASE, "event_number": 0},
                            "event_candidates"),
    "candidates_base_particle": ("single_client", "/api/event/candidates",
                                 {**BASE, **PARTICLE_2_3, "event_number": 0}, "event_candidates"),
    "candidates_base_empty": ("single_client", "/api/event/candidates",
                              {**BASE, "particle_p_min": 5.0, "particle_p_max": 6.0, "event_number": 0},
                              "event_candidates"),
    "candidates_single_theta": ("single_client", "/api/event/candidates",
                                {**HITS, "particle_theta_min": 20.0, "particle_theta_max": 25.0,
                                 "event_number": 3}, "event_candidates"),
    "pick_base_uniform": ("single_client", "/api/event/pick", {**BASE, "rule": "uniform"}, None),
    "event_raster_base_particle": ("single_client", "/api/event",
                                   {**BASE, **PARTICLE_2_3, "event_number": 0}, None),
    "event_voxels_base_lab_particle": ("single_client", "/api/event",
                                       {**BASE, **PARTICLE_2_3, "event_number": 1, "format": "voxels",
                                        "frame": "lab"}, "event_voxels"),
    # The pickers' whole-experiment basis (physics-subpages, brief §3.5): both pages' event pickers
    # draw from every event of the experiment, narrowed by the particle filter alone. Each block that
    # places the pool, and the filter echo, carries basis: 'experiment'.
    "candidates_base_experiment": ("single_client", "/api/event/candidates",
                                   {**BASE, **EXPERIMENT, "event_number": 0}, "event_candidates"),
    "candidates_base_experiment_particle": ("single_client", "/api/event/candidates",
                                            {**BASE, **EXPERIMENT, **PARTICLE_2_3, "event_number": 1},
                                            "event_candidates"),
    "candidates_single_experiment": ("single_client", "/api/event/candidates",
                                     {**HITS, **EXPERIMENT, "event_number": 3}, "event_candidates"),
    "pick_base_uniform_experiment": ("single_client", "/api/event/pick",
                                     {**BASE, **EXPERIMENT, "rule": "uniform"}, None),
    "pick_single_uniform_experiment": ("single_client", "/api/event/pick",
                                       {**HITS, **EXPERIMENT, "rule": "uniform"}, None),
    "event_raster_base_experiment": ("single_client", "/api/event",
                                     {**BASE, **EXPERIMENT, "event_number": 0}, None),
    "event_raster_single_experiment": ("single_client", "/api/event",
                                       {**HITS, **EXPERIMENT, "event_number": 3}, None),
    "event_voxels_base_lab_experiment": ("single_client", "/api/event",
                                         {**BASE, **EXPERIMENT, "event_number": 0, "format": "voxels",
                                          "frame": "lab"}, "event_voxels"),
    # XGBoost (Page 2): the catalogue with model runs, the Admin Settings list, the four
    # views (each task they apply to, requested as the shell does: no selection), and
    # the XGBoost series of E2 and of the prediction density.
    "experiments_xgb": ("xgb_client", "/api/experiments", {}, "experiments"),
    "model_runs_admin": ("xgb_client", "/api/admin/model-runs", {}, "model_runs_admin"),
    "xgb_cv_momentum": ("xgb_client", "/api/xgboost", {**XGB, "view": "cv", "task": "momentum"},
                        "xgboost_cv"),
    "xgb_cv_angle": ("xgb_client", "/api/xgboost", {**XGB, "view": "cv", "task": "angle"},
                     "xgboost_cv"),
    "xgb_binary": ("xgb_client", "/api/xgboost", {**XGB, "view": "binary"}, "xgboost_binary"),
    "xgb_surrogate_momentum": ("xgb_client", "/api/xgboost",
                               {**XGB, "view": "surrogate", "task": "momentum"}, "xgboost_surrogate"),
    "xgb_surrogate_angle": ("xgb_client", "/api/xgboost",
                            {**XGB, "view": "surrogate", "task": "angle"}, "xgboost_surrogate"),
    "xgb_importance_momentum": ("xgb_client", "/api/xgboost",
                                {**XGB, "view": "importance", "task": "momentum"},
                                "xgboost_importance"),
    "xgb_importance_angle": ("xgb_client", "/api/xgboost",
                             {**XGB, "view": "importance", "task": "angle"}, "xgboost_importance"),
    "perf_xgb_energy": ("xgb_client", "/api/model-performance",
                        {**XGB, "slice_by": "momentum_bin", "model": "energy"},
                        "performance_momentum"),
    "perf_xgb_angle": ("xgb_client", "/api/model-performance",
                       {**XGB, "slice_by": "momentum_bin", "model": "angle"},
                       "performance_momentum"),
    "pred_density_xgb_energy": ("xgb_client", "/api/prediction-density",
                                {**XGB, "model": "energy"}, "prediction_density"),
    "pred_density_xgb_theta": ("xgb_client", "/api/prediction-density",
                               {**XGB, "model": "angle", "label": "theta"}, "prediction_density"),
    "pred_density_xgb_phi": ("xgb_client", "/api/prediction-density",
                             {**XGB, "model": "angle", "label": "phi"}, "prediction_density"),
    "res_scaling_xgb": ("xgb_client", "/api/resolution-scaling", {**XGB, "estimator": "sample"},
                        "resolution_scaling"),
    "res_scaling_median_xgb": ("xgb_client", "/api/resolution-scaling",
                               {**XGB, "estimator": "median"}, "resolution_scaling"),
    "res_scaling_robust_xgb": ("xgb_client", "/api/resolution-scaling",
                               {**XGB, "estimator": "robust"}, "resolution_scaling"),
    # Admin Settings: each experiment against the file it was ingested from. The XGBoost
    # server holds the seed and five drop-folder aggregates, all unchanged.
    "admin_experiments": ("xgb_client", "/api/admin/experiments", {}, "admin_experiments"),
}


#: Per route, payload fields that depend on the moment of serving: the ensemble
#: cloud quotes the 2-D panels' comb only when their bundle is cached (the
#: boot-time warmers race the request), and the feature explorer states its own
#: served size, which counts the timing digits. Stored as served, not compared.
VOLATILE: dict[str, tuple[tuple[str, ...], ...]] = {
    "/api/voxels": (("frame", "comb"), ("frame", "comb_source")),
    "/api/features": (("meta", "budget", "bytes"),),
    # The temporary models folder, when it was scanned, and the worker's thread
    # count (half this machine's cores).
    "/api/admin/model-runs": (("models", "dir"), ("models", "scanned_at"),
                              ("worker", "nthread")),
}

#: Per route, keys dropped wherever they occur: the model-run worker's clock.
VOLATILE_KEYS: dict[str, frozenset[str]] = {
    "/api/admin/model-runs": frozenset({"queued_at", "started_at", "finished_at", "duration_s",
                                        "timings"}),
    # The byte counts of the temporary aggregates depend on the Parquet writer's version.
    "/api/admin/experiments": frozenset({"bytes"}),
}

#: Per recording, blocks that describe the serving process rather than the data:
#: the catalogue's compute block counts this machine's cores and the cache warmers
#: race the request.
VOLATILE_BY_NAME: dict[str, tuple[tuple[str, ...], ...]] = {
    "experiments": (("compute",),),
    "experiments_xgb": (("compute",),),
    # The local ingest root is a path of the machine running the suite (/app/ingest inside Docker).
    "admin_experiments": (("roots", "local"),),
}

#: Stand-ins for the values of a Source files listing that belong to one run of the suite.
_ADMIN_MODIFIED = "2026-11-11T12:00:00+00:00"


def _mask_admin_experiments(body: dict) -> dict:
    """The Source files listing with this run's temporary paths, times and job ids replaced.

    Applied to what is served and to what is stored, so it is idempotent: the folders become
    ``<drop folder>`` and ``<seed>``, every file time one fixed instant, the job ids and finish
    times fixed strings. The states, reasons and details are what the recording is for.
    """
    body = json.loads(json.dumps(body))
    drop = body["roots"].get("drop_folder")
    if drop and drop != "<drop folder>":
        body["roots"]["drop_folder"] = "<drop folder>"
    for entry in body["experiments"]:
        source = entry["source"]
        if drop and source.get("path") and source["path"].startswith(drop):
            source["path"] = "<drop folder>" + source["path"][len(drop):]
        source["detail"] = source["detail"].replace(str(SEED_FILE), "<seed>")
        if drop:
            source["detail"] = source["detail"].replace(drop, "<drop folder>")
        for key in ("recorded", "current"):
            if source.get(key) and source[key].get("modified"):
                source[key]["modified"] = _ADMIN_MODIFIED
        for action in entry["actions"].values():
            if drop and action.get("reason"):
                action["reason"] = action["reason"].replace(drop, "<drop folder>")
        job = entry.get("job")
        if job:
            real_id = job["job_id"]
            job["job_id"] = "0123456789abcdef"
            if job.get("finished_at"):
                job["finished_at"] = "2026-11-11T12:00:05+00:00"
            # The live stage fields count wall-clock seconds of this run.
            for key in ("elapsed_s", "stage_elapsed_s"):
                if job.get(key) is not None:
                    job[key] = 0.0
            # The log links carry the job id in their paths.
            log = job.get("log")
            if isinstance(log, dict):
                for key, value in list(log.items()):
                    if isinstance(value, str):
                        log[key] = value.replace(real_id, "0123456789abcdef")
    return body


def _masked(value):
    if isinstance(value, dict):
        return {k: _masked(v) for k, v in value.items() if k not in TIMING}
    if isinstance(value, list):
        return [_masked(v) for v in value]
    if isinstance(value, str):
        return _BYTES.sub("# bytes", value)
    return value


def _rounded(value):
    """Floats to 12 significant figures: DuckDB's parallel float sums differ in the last bit
    from run to run, which no reader of a payload could see."""
    if isinstance(value, float):
        return float(f"{value:.12g}")
    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_rounded(v) for v in value]
    return value


def _dropped(value, keys: frozenset[str]):
    if isinstance(value, dict):
        return {k: _dropped(v, keys) for k, v in value.items() if k not in keys}
    if isinstance(value, list):
        return [_dropped(v, keys) for v in value]
    return value


def _comparable(path: str, body: dict, name: str = "") -> dict:
    body = json.loads(json.dumps(body))
    for keys in (*VOLATILE.get(path, ()), *VOLATILE_BY_NAME.get(name, ())):
        node = body
        for key in keys[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, dict):
            node.pop(keys[-1], None)
    return _rounded(_dropped(body, VOLATILE_KEYS.get(path, frozenset())))


def _check(client, name: str) -> None:
    _, path, params, contract = PAYLOADS[name]
    reply = client.get(path, params=params)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    if contract is not None:
        contract_check.check(body, contract)
    if path == "/api/admin/experiments":
        body = _mask_admin_experiments(body)
    stored = OUT / f"{name}.json"
    if WRITE:
        OUT.mkdir(parents=True, exist_ok=True)
        kept = _masked(body)
        if path == "/api/admin/model-runs" and isinstance(kept.get("models"), dict):
            # This machine's temporary folder is not worth committing; it is not compared.
            kept["models"]["dir"] = "<the test's temporary models folder>"
        stored.write_text(json.dumps(kept, indent=1, ensure_ascii=False) + "\n",
                          encoding="utf-8")
        return
    assert stored.is_file(), f"{stored} missing: regenerate (see the module docstring)"
    recorded = _comparable(path, json.loads(stored.read_text(encoding="utf-8")), name)
    served = _comparable(path, _masked(body), name)
    assert recorded == served, (
        f"{name} changed at {_differences(recorded, served)[:5]}: regenerate the payload "
        "fixtures (see the module docstring)")


def _differences(a, b, path: str = "") -> list[str]:
    """The paths at which two payloads differ, for a readable failure."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for k in sorted(set(a) | set(b)) for d in _differences(a.get(k), b.get(k), f"{path}/{k}")]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in _differences(x, y, f"{path}[{i}]")]
    return [] if a == b else [f"{path}: {str(a)[:80]} != {str(b)[:80]}"]


def _named(fixture: str) -> list[str]:
    return [name for name, entry in PAYLOADS.items() if entry[0] == fixture]


# The booted clients are requested by name, not through getfixturevalue: the
# collection hook in conftest.py runs every booted-server test before the
# ingested-database tests by reading the fixtures a test declares, and a
# booted module that ran late would close the session's shared connection.

@pytest.mark.parametrize("name", _named("single_client"))
def test_single_client_payloads_are_current_and_satisfy_their_contract(single_client, name):
    _check(single_client, name)


@pytest.mark.parametrize("name", _named("synthetic_client"))
def test_synthetic_client_payloads_are_current_and_satisfy_their_contract(synthetic_client, name):
    _check(synthetic_client, name)


@pytest.mark.parametrize("name", _named("xgb_client"))
def test_xgb_client_payloads_are_current_and_satisfy_their_contract(xgb_client, name):
    """The XGBoost views, on their own booted server: the models are trained in-test, and
    the server waits for their analysis before it is handed to the test."""
    _check(xgb_client, name)


def test_every_payload_names_a_booted_client():
    assert {entry[0] for entry in PAYLOADS.values()} == {"single_client", "synthetic_client",
                                                          "xgb_client"}
