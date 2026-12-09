"""The capability contract: one owner of what each experiment kind can serve.

``query/capabilities.py`` decides every gate, ``query/filters.py`` builds the
selection of the axes a kind has, and ``query/showers.py`` names its per-shower
columns. These tests pin the three together, the catalogue's capability block
against its checked-in contract, and the two-shower selection byte for byte
against the release before the single-shower kinds existed.
"""

from __future__ import annotations

import json
import re

import duckdb
import pandas as pd
import pytest

import contract_check
from calosrv.db import ddl, schemas
from calosrv.db.registry import STATUS_READY, ExperimentRecord
from calosrv.errors import CapabilityError, ValidationError
from calosrv.query import capabilities, experiments, filters, showers


def _record(schema, **extra) -> ExperimentRecord:
    base = dict(table_name=f"t_{schema.name}", status=STATUS_READY,
                schema_name=schema.name, schema_version=schema.version,
                derived_version=schemas.DERIVED_VERSION[schema.kind],
                n_events=100, e1_min=0.5, e1_max=19.9)
    if schema.kind == ddl.KIND_TWO_SHOWER:
        base.update(e2_min=0.6, e2_max=19.8, d_min=10.0, d_max=5000.0)
    base.update(extra)
    return ExperimentRecord(**base)


SINGLE_HITS = _record(schemas.STANDALONE_HITS)
SINGLE_EVENTS = _record(schemas.STANDALONE_EVENTS)
TWO = _record(schemas.HITS_ALL_MODELS)


# --------------------------------------------------------- capabilities --

def test_every_gate_is_decided_with_a_reason():
    for record in (SINGLE_HITS, SINGLE_EVENTS, TWO):
        caps = capabilities.of(record)
        assert set(caps.gates) == set(capabilities.ALL_GATES)
        for gate, open_ in caps.gates.items():
            assert open_ or caps.reasons.get(gate), (record.kind, gate)


def test_no_card_is_advertised_before_its_route_exists():
    for record in (SINGLE_HITS, SINGLE_EVENTS, TWO):
        caps = capabilities.of(record)
        assert {g for g, open_ in caps.gates.items() if open_} <= capabilities.IMPLEMENTED


def test_single_shower_kinds_never_offer_two_shower_views():
    for record in (SINGLE_HITS, SINGLE_EVENTS):
        caps = capabilities.of(record)
        assert not caps.can("frame-canonical")
        assert caps.models == () and not caps.can("energy")
        assert caps.filters == ("e1",) and caps.showers == ("a",)
    assert "two showers" in capabilities.of(SINGLE_HITS).reasons["frame-canonical"]
    assert "no hits" in capabilities.of(SINGLE_EVENTS).reasons["xy"]


def test_xgboost_is_shut_without_an_analysis_and_says_why():
    """Without the model-run worker (no app), no kind opens the gate, and each says why.

    The hit kinds name the aggregate kind the models need; an aggregate whose
    source file names no species and seed says so; one that names them waits
    for the worker. ``model_runs`` stays empty, so Page 2's notice shows.
    """
    for record in (SINGLE_HITS, TWO):
        caps = capabilities.of(record)
        assert not caps.can("xgboost") and "single_shower_events" in caps.reasons["xgboost"]
        assert caps.as_dict()["model_runs"] == []
    caps = capabilities.of(SINGLE_EVENTS)
    assert not caps.can("xgboost") and "source file is not recorded" in caps.reasons["xgboost"]
    import dataclasses

    named = dataclasses.replace(SINGLE_EVENTS, source_files=[
        "electron_standalone_N100000_M0_20GeV_reg_balanced_aggr_s1_v3.parquet"])
    caps = capabilities.of(named)
    assert not caps.can("xgboost") and "not checked this experiment yet" in caps.reasons["xgboost"]
    # On the aggregate kind the performance cards draw the XGBoost series, so they
    # are shut with its reason - still naming the missing networks.
    for card in capabilities.XGB_SERIES_CARDS:
        assert not caps.can(card)
        assert "network" in caps.reasons[card] and "not checked" in caps.reasons[card]
    # Two-shower data keeps the networks' gates.
    assert capabilities.of(TWO).can("perf-bins")


def test_resolution_scaling_is_open_on_every_kind_as_the_page_1_resolution_is():
    """The res-scaling card reads the event table of any kind: its gate is response-res's."""
    assert "res-scaling" in capabilities.PAGE2_CARDS
    assert "res-scaling" in capabilities.SINGLE_SHOWER_READY
    assert "res-scaling" in capabilities.IMPLEMENTED
    for record in (SINGLE_HITS, SINGLE_EVENTS, TWO):
        caps = capabilities.of(record)
        assert caps.can("res-scaling") and caps.can("response-res"), record.kind
        assert "res-scaling" not in caps.reasons
        assert caps.as_dict()["pages"]["models"]
    # Shut with the rest when the experiment is not ready, and says why.
    import dataclasses

    pending = capabilities.of(dataclasses.replace(TWO, status="ingesting"))
    assert not pending.can("res-scaling") and "Not ready" in pending.reasons["res-scaling"]


def test_capability_block_matches_contract():
    for record in (SINGLE_HITS, SINGLE_EVENTS, TWO):
        block = capabilities.of(record).as_dict()
        contract_check.check(json.loads(json.dumps(block)), "experiments", at="capabilities")


def test_described_lists_are_always_present():
    for record in (SINGLE_HITS, SINGLE_EVENTS):
        payload = experiments.describe(record)
        for key in ("frames", "coord_systems", "models", "channels"):
            assert payload[key] == [], key
        assert payload["kind"] == record.kind
        assert payload["schema"]["n_columns"] == record.schema.n_columns


def test_require_raises_the_problem_contract():
    with pytest.raises(CapabilityError) as err:
        capabilities.require(SINGLE_HITS, "frame-canonical", field="coord_system")
    problem = err.value.to_problem()
    contract_check.check(problem, "capability_problem")
    assert problem["field"] == "coord_system" and problem["capability"] == "frame-canonical"
    assert problem["kind"] == ddl.KIND_SINGLE_HITS and problem["status"] == 422
    with pytest.raises(ValueError):
        capabilities.require(TWO, "no-such-card")


def test_the_event_inspector_needs_the_frame_extents_as_well_as_the_lattice(record):
    """It draws the per-shower frames, so a record without their extents is refused, not a 500."""
    import dataclasses

    assert record.lattice is not None and record.frame_bounds is not None
    assert capabilities.of(record).can("event-inspector")
    unbounded = dataclasses.replace(record, frame_bounds=None)
    caps = capabilities.of(unbounded)
    assert not caps.can("event-inspector") and not caps.can("frame-trans")
    assert caps.reasons["event-inspector"] == caps.reasons["frame-trans"]
    assert caps.can("frame-lab") and caps.can("xy") and caps.can("window-axis")
    with pytest.raises(CapabilityError) as err:
        capabilities.require(unbounded, "event-inspector")
    assert err.value.to_problem()["capability"] == "event-inspector"


def test_stale_two_shower_experiment_names_the_rebuild():
    stale = _record(schemas.HITS_ALL_MODELS, derived_version=1)
    caps = capabilities.of(stale)
    assert caps.derived["status"] == "stale" and "Rebuild" in caps.derived["notice"]


#: The panels that read Group-1 or the layer and profile tables.
TABLE_PANELS = ("profile-w", "profile-r", "negative-depth", "feat-table", "feat-corr", "feat-hist",
                "feat-hist2d")


def test_a_version_2_two_shower_experiment_stays_served_and_says_what_a_rebuild_applies():
    """Version 3 changes rules, not tables: a version-2 experiment keeps every panel open."""
    assert schemas.DERIVED_VERSION[ddl.KIND_TWO_SHOWER] == 3
    for schema in (schemas.HITS_ALL_MODELS, schemas.HITS_ALL_MODELS_V2):
        record = _record(schema, derived_version=2)
        caps = capabilities.of(record)
        assert caps.derived["status"] == "stale" and caps.derived["current"] == 3
        assert all(caps.can(name) for name in TABLE_PANELS), {
            name: caps.reasons.get(name) for name in TABLE_PANELS}
        assert caps.as_dict()["group1_frames"] == ["lab", "trans", "local"]
        notice = caps.derived["notice"]
        assert "derived tables v2, current v3" in notice and "served as before" in notice
        assert "Admin Settings › Rebuild derived tables" in notice
        assert "within 1 µm of its shower's axis or entry point" in notice
        assert "−0.0 is read as +0.0" in notice and "-0.0" not in notice
        assert ("per-shower frames are rebuilt" in notice) == schema.frames_rebuilt
    # The current version carries no notice; version 1 still shuts the panels.
    assert capabilities.of(_record(schemas.HITS_ALL_MODELS_V2)).derived["notice"] is None
    old = capabilities.of(_record(schemas.HITS_ALL_MODELS, derived_version=None))
    for name in TABLE_PANELS:
        assert not old.can(name) and "layer and profile tables" in old.reasons[name], name
    assert "served as before" not in old.derived["notice"]


def test_single_shower_gates_still_follow_their_own_current_version():
    for schema in (schemas.STANDALONE_HITS,):
        caps = capabilities.of(_record(schema))
        assert caps.derived["status"] == "current"
        assert all(caps.can(name) for name in TABLE_PANELS)
    caps = capabilities.of(_record(schemas.STANDALONE_EVENTS))
    assert all(caps.can(name) for name in ("feat-table", "feat-corr", "feat-hist", "feat-hist2d"))
    assert not caps.can("profile-w") and "no hits" in caps.reasons["profile-w"]


# -------------------------------------------------------------- catalogue --

def test_catalogue_matches_contract_and_deduplicates_lattices(client):
    response = client.get("/api/experiments")
    payload = response.json()
    contract_check.check(payload, "experiments")
    assert len(response.content) < 100_000
    for experiment in payload["experiments"]:
        lattice = experiment.get("lattice")
        if lattice is None:
            continue
        assert lattice["id"] in payload["lattices"]
        assert "coords" not in lattice["x"]
        assert "coords" in payload["lattices"][lattice["id"]]["x"]


def test_contract_validator_reports_violations():
    errors = contract_check.errors({"a": 1, "hits": []},
                                   {"type": "object", "required": ["a", "b"],
                                    "properties": {"a": {"type": "string"}},
                                    "propertyNames": {"not": {"enum": ["hits"]}}})
    assert any("missing required key 'b'" in e for e in errors)
    assert any("expected string" in e for e in errors)
    assert any("forbidden" in e for e in errors)
    for name in contract_check.names():
        assert contract_check.load(name)["$defs"]["filter"]


# ---------------------------------------------------------------- filters --

def _placeholders(sql: str) -> set[str]:
    return set(re.findall(r"\$(\w+)", sql))


@pytest.mark.parametrize("record", [TWO, SINGLE_HITS, SINGLE_EVENTS], ids=lambda r: r.kind)
def test_where_sql_and_params_are_in_lockstep(record):
    for undefined in ((False, True) if record.kind == ddl.KIND_TWO_SHOWER else (False,)):
        spec = filters.build(record, include_undefined_d=undefined)
        assert _placeholders(spec.where_sql("p")) == set(spec.params())
        # Rows: inside, outside on E1, and (two-shower) undefined D.
        columns = {"e1": [1.0, 25.0]}
        expected = 1
        if "e2" in spec.axes:
            columns = {"e1": [1.0, 25.0, 1.0], "e2": [1.0, 1.0, 1.0], "d": [20.0, 20.0, None]}
            expected = 2 if undefined else 1
        con = duckdb.connect()
        con.register("t", pd.DataFrame(columns))
        # The SQL names only columns this kind's table has, and DuckDB accepts
        # exactly these parameters.
        n = con.execute(f"SELECT count(*) FROM t p WHERE {spec.where_sql('p')}",
                        spec.params()).fetchone()[0]
        assert n == expected


def test_two_shower_selection_is_byte_identical_to_the_previous_release():
    spec = filters.build(TWO, e1_min=1.0, e1_max=5.0, d_min=20.0, d_max=40.0)
    assert spec.where_sql() == (
        "e1 BETWEEN $e1_min AND $e1_max AND e2 BETWEEN $e2_min AND $e2_max "
        "AND d IS NOT NULL AND d BETWEEN $d_min AND $d_max")
    assert spec.where_sql("p") == (
        "p.e1 BETWEEN $e1_min AND $e1_max AND p.e2 BETWEEN $e2_min AND $e2_max "
        "AND p.d IS NOT NULL AND p.d BETWEEN $d_min AND $d_max")
    undefined = filters.build(TWO, include_undefined_d=True)
    assert undefined.where_sql() == (
        "e1 BETWEEN $e1_min AND $e1_max AND e2 BETWEEN $e2_min AND $e2_max "
        "AND (d IS NULL OR d BETWEEN $d_min AND $d_max)")
    assert list(spec.params().items()) == [
        ("e1_min", 1.0), ("e1_max", 5.0), ("e2_min", 0.6), ("e2_max", 19.8),
        ("d_min", 20.0), ("d_max", 40.0)]
    assert spec.cache_key() == (TWO.table_name, 1.0, 5.0, 0.6, 19.8, 20.0, 40.0, False)
    assert spec.as_dict() == {"e1": [1.0, 5.0], "e2": [0.6, 19.8], "d": [20.0, 40.0],
                              "include_undefined_d": False}
    assert spec.clamped(TWO) == spec


@pytest.mark.parametrize("record", [SINGLE_HITS, SINGLE_EVENTS], ids=lambda r: r.kind)
def test_one_axis_kinds_refuse_two_shower_cuts(record):
    for name in ("e2_min", "e2_max", "d_min", "d_max"):
        with pytest.raises(ValidationError) as err:
            filters.build(record, **{name: 1.0})
        assert err.value.extra["field"] == name
    with pytest.raises(ValidationError) as err:
        filters.build(record, include_undefined_d=True)
    assert err.value.extra["field"] == "include_undefined_d"
    spec = filters.build(record, e1_min=2.0)
    assert spec.as_dict() == {"e1": [2.0, 19.9], "e2": [None, None], "d": [None, None],
                              "include_undefined_d": False}
    assert spec.cache_key() == (record.table_name, 2.0, 19.9, None, None, None, None, False)
    assert spec.clamped(record).e2_min is None


def test_one_axis_kind_refused_through_the_api_filter_names_the_field():
    from calosrv.api import deps

    with pytest.raises(ValidationError) as err:
        deps.resolve_filter(SINGLE_HITS, None, None, None, None, 5.0, None, False)
    assert err.value.extra["field"] == "d_min"


# ---------------------------------------------------------------- showers --

def test_shower_vocabulary_names_real_columns():
    event_columns = {
        ddl.KIND_TWO_SHOWER: {n for n, _ in ddl.EVENT_COLUMNS_V2},
        ddl.KIND_SINGLE_HITS: {n for n, _ in ddl.EVENT_SINGLE_COLUMNS},
        ddl.KIND_SINGLE_EVENTS: {n for n, _ in ddl.EVENT_FEATURE_COLUMNS},
    }
    for record in (TWO, SINGLE_HITS, SINGLE_EVENTS):
        names = event_columns[record.kind]
        for shower in showers.of(record):
            for attr in ("momentum", "momentum_bin", "theta", "phi", "shower_energy",
                         "w_neg_hits", "w_neg_energy"):
                column = getattr(shower, attr)
                assert column is None or column in names, (record.kind, attr, column)
            for expr in (shower.deposit, shower.hits, shower.present_sql):
                idents = set(re.findall(r"[a-z_][a-z0-9_]*", expr))
                assert idents <= names, (record.kind, expr, idents - names)
            if shower.shower_energy is not None:
                assert shower.group1("sd_r", "loc") in names


def test_shower_choices_per_kind():
    assert [s.key for s in showers.of(TWO)] == ["a", "b"]
    assert [s.key for s in showers.of(TWO, "b")] == ["b"]
    assert [s.label for s in showers.of(SINGLE_HITS)] == ["Shower"]
    assert showers.of(SINGLE_HITS, "a") == showers.of(SINGLE_HITS, "both")
    # Shower B where there is one shower per event: a capability the kind lacks.
    for record in (SINGLE_HITS, SINGLE_EVENTS):
        with pytest.raises(CapabilityError) as err:
            showers.of(record, "b")
        assert err.value.extra["field"] == "shower"
        contract_check.check(err.value.to_problem(), "capability_problem")
    # A choice outside a | b | both is the plain validation error on every kind.
    for record in (TWO, SINGLE_HITS, SINGLE_EVENTS):
        with pytest.raises(ValidationError) as invalid:
            showers.of(record, "c")
        assert not isinstance(invalid.value, CapabilityError)
        assert invalid.value.extra["field"] == "shower"
    assert showers.of(SINGLE_EVENTS)[0].origin_sql is None
