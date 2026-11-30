"""The accepted input schemas: detection, refusal sentences and per-kind facts.

Pure checks - no database. The real electron head Parquet files are read when present
(they are gitignored), so the exact producer headers are pinned too.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from calosrv.db import ddl, naming, schemas
from calosrv.errors import IngestError

REPO = Path(__file__).resolve().parent.parent
HIT_HEAD = REPO / "electron_standalone_N100000_M0_20GeV_reg_balanced_s1_v3_head.parquet"
AGGR_HEAD = REPO / "electron_standalone_N100000_M0_20GeV_reg_balanced_aggr_s1_v3_head.parquet"


@pytest.mark.parametrize("schema", schemas.SCHEMAS, ids=lambda s: s.label)
def test_each_schema_is_recognised_by_its_exact_header_and_name_set(schema):
    assert schemas.detect_header("f.csv", schema.names) is schema
    assert schemas.detect_names("f.parquet", reversed(schema.names)) is schema


def test_the_four_layouts_have_the_documented_widths_and_kinds():
    widths = {s.label: (s.n_columns, s.kind) for s in schemas.SCHEMAS}
    assert widths == {
        "hits_all_models": (99, ddl.KIND_TWO_SHOWER),
        "hits_all_models v2": (69, ddl.KIND_TWO_SHOWER),
        "standalone_hits v3": (21, ddl.KIND_SINGLE_HITS),
        "standalone_events v3": (59, ddl.KIND_SINGLE_EVENTS),
    }
    assert schemas.DEFAULT is schemas.HITS_ALL_MODELS and schemas.DEFAULT.label == "hits_all_models"


def _packer_names() -> dict:
    """``pack_hits.py``'s column constants, read with ``ast``: the module imports pyarrow,
    which this environment does not carry, so it is never imported."""
    import ast

    source = (REPO / "tools" / "pack_hits.py").read_text(encoding="utf-8")
    wanted = {"MODELS", "FRAMES", "FIELDS", "input_columns", "INPUT", "DERIVED", "NOT_CARRIED",
              "FRAME_COLUMNS", "output_columns"}
    body = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            body.append(node)
        elif isinstance(node, ast.Assign):
            targets = {t.id for t in node.targets if isinstance(t, ast.Name)}
            targets |= {e.id for t in node.targets if isinstance(t, ast.Tuple) for e in t.elts}
            if targets & wanted:
                body.append(node)
    namespace: dict = {}
    exec(compile(ast.Module(body=body, type_ignores=[]), "pack_hits.py", "exec"), namespace)
    return namespace


def test_v2_is_the_packers_default_layout_in_its_order():
    packer = _packer_names()
    assert schemas.HITS_ALL_MODELS_V2.names == tuple(packer["output_columns"](False))
    assert schemas.HITS_ALL_MODELS.names == tuple(packer["output_columns"](True))
    assert set(ddl.DERIVED_ON_READ) == set(packer["DERIVED"])
    assert list(ddl.NOT_CARRIED_V2) == packer["NOT_CARRIED"]
    assert ddl.FRAME_REBUILT == packer["FRAME_COLUMNS"]
    # Every carried column keeps v1's type, and the view adds back what it leaves out.
    v1 = schemas.HITS_ALL_MODELS.types
    assert all(v1[name] == sql_type for name, sql_type in schemas.HITS_ALL_MODELS_V2.columns)
    v2 = schemas.HITS_ALL_MODELS_V2
    assert dict(v2.derived_on_read) == ddl.DERIVED_ON_READ and v2.frames_rebuilt
    assert v2.normalise_zero and schemas.HITS_ALL_MODELS.normalise_zero
    assert not schemas.STANDALONE_HITS.normalise_zero and not schemas.STANDALONE_EVENTS.normalise_zero
    assert v2.nan_as_null == ddl.NULLABLE_COLUMNS


def test_v2_is_detected_by_its_name_set_and_its_exact_header():
    v2 = schemas.HITS_ALL_MODELS_V2
    assert schemas.detect_names("packed.parquet", sorted(v2.names)) is v2
    assert schemas.detect_header("packed.csv", v2.names) is v2
    assert schemas.detect_names("full.parquet", sorted(schemas.HITS_ALL_MODELS.names)) \
        is schemas.HITS_ALL_MODELS
    assert schemas.detect_header("full.csv", schemas.HITS_ALL_MODELS.names) is schemas.HITS_ALL_MODELS
    assert schemas.get("hits_all_models", 2) is v2 and schemas.get("hits_all_models", 1).version == 1
    assert schemas.same_kind(v2, schemas.HITS_ALL_MODELS)
    assert not schemas.same_kind(v2, schemas.STANDALONE_HITS)
    # The oldest layout of each kind: v1 for two showers.
    assert schemas.of_kind(ddl.KIND_TWO_SHOWER) is schemas.HITS_ALL_MODELS


@pytest.mark.parametrize("schema", [schemas.HITS_ALL_MODELS, schemas.HITS_ALL_MODELS_V2],
                         ids=lambda s: s.label)
def test_a_two_shower_file_with_a_stray_column_names_its_own_layout_and_the_hint(schema):
    names = [*schema.names, "voxel_fA_pred"]
    for detect, file_name in ((schemas.detect_names, "stray.parquet"),
                              (schemas.detect_header, "stray.csv")):
        with pytest.raises(IngestError) as info:
            detect(file_name, names)
        detail = info.value.detail
        assert (f"does not match the {schema.label} input schema ({schema.n_columns} columns; "
                "unexpected columns: voxel_fA_pred)") in detail
        assert "retired v37" in detail and schemas.accepted_sentence() in detail
        assert info.value.extra["schema"] == {"name": "hits_all_models", "version": schema.version,
                                              "kind": ddl.KIND_TWO_SHOWER}


def test_a_v2_file_missing_one_column_is_reported_against_v2():
    names = [n for n in schemas.HITS_ALL_MODELS_V2.names if n != "overlap"]
    with pytest.raises(IngestError) as info:
        schemas.detect_names("short.parquet", names)
    assert "does not match the hits_all_models v2 input schema (69 columns; missing columns: overlap)" \
        in info.value.detail


@pytest.mark.parametrize("path, schema", [(HIT_HEAD, schemas.STANDALONE_HITS),
                                          (AGGR_HEAD, schemas.STANDALONE_EVENTS)])
def test_the_producer_headers_are_the_pinned_schemas(path, schema):
    if not path.is_file():
        pytest.skip(f"{path.name} is not present")
    import duckdb

    escaped = str(path).replace("'", "''")
    names = [row[0] for row in duckdb.connect().execute(
        f"DESCRIBE SELECT * FROM read_parquet('{escaped}')").fetchall()]
    assert schemas.detect_names(path.name, names) is schema


@pytest.mark.parametrize("schema", schemas.SCHEMAS, ids=lambda s: s.label)
def test_a_reordered_header_is_refused_naming_its_schema(schema):
    names = list(schema.names)
    names[3], names[4] = names[4], names[3]
    with pytest.raises(IngestError, match="different order") as info:
        schemas.detect_header("order.csv", names)
    assert schema.label in info.value.detail


def test_a_header_one_column_short_names_its_schema_and_the_missing_column():
    names = [n for n in schemas.STANDALONE_HITS.names if n != "daughter_type"]
    with pytest.raises(IngestError) as info:
        schemas.detect_header("short.csv", names)
    detail = info.value.detail
    assert "does not match the standalone_hits v3 input schema (21 columns; missing columns: daughter_type)" in detail
    assert info.value.extra["schema"]["name"] == "standalone_hits"


def test_an_unrecognisable_header_is_reported_against_hits_all_models():
    with pytest.raises(IngestError) as info:
        schemas.detect_header("alpha.csv", ["alpha", "beta"])
    assert "does not match the hits_all_models input schema" in info.value.detail
    assert len(info.value.extra["expected"]) == 99
    assert schemas.accepted_sentence() in info.value.detail


def test_the_v37_sentence_stays_short_and_names_the_retired_schema():
    """Three of the 99 names are present, and they are shared by the 21-column schema too."""
    with pytest.raises(IngestError) as info:
        schemas.detect_header("v37.csv", ["event_number", "x", "energy", "voxel_fA_pred"])
    message = info.value.detail
    assert "(96 in all)" in message and "retired v37" in message
    assert len(message) < 500


def test_a_v2_aggregate_is_named_as_such():
    v2 = ["event_id", "incoming_momentum", "incoming_theta", "incoming_phi", "incoming_momentum_bin",
          "width", "height", "depth", "num_hits", "total_hit_energy", "gnn_logical_node", "energy"]
    with pytest.raises(IngestError) as info:
        schemas.detect_header("aggr_v2.csv", v2)
    assert "standalone_events v3" in info.value.detail
    assert "v2 aggregated file" in info.value.detail


def test_distinctive_columns_never_overlap_and_shared_ones_decide_nothing():
    """Signatures are per kind: v1 and v2 share 69 names, so per layout v2 would have none."""
    kinds = list(dict.fromkeys(s.kind for s in schemas.SCHEMAS))
    sigs = [schemas.kind_signature(k) for k in kinds]
    for i, a in enumerate(sigs):
        assert a
        for b in sigs[i + 1:]:
            assert not a & b
    assert schemas.signature(schemas.HITS_ALL_MODELS_V2) == schemas.signature(schemas.HITS_ALL_MODELS)
    assert schemas.nearest(["event_number", "x", "y", "z", "energy"]) is schemas.DEFAULT


def test_the_accepted_sentence_names_every_schema():
    sentence = schemas.accepted_sentence()
    for schema in schemas.SCHEMAS:
        assert f"{schema.label} ({schema.n_columns} columns)" in sentence
    assert sentence == (
        "Accepted inputs: hits_all_models (99 columns), hits_all_models v2 (69 columns), "
        "standalone_hits v3 (21 columns) and standalone_events v3 (59 columns).")


def test_the_upload_advert_lists_every_schema_with_its_columns():
    advert = schemas.advertised()
    assert [a["name"] for a in advert] == [s.name for s in schemas.SCHEMAS]
    assert [len(a["columns"]) for a in advert] == [99, 69, 21, 59]
    assert [(a["label"], a["version"]) for a in advert][:2] == [("hits_all_models", 1),
                                                                ("hits_all_models v2", 2)]


def test_registry_keys_resolve_and_unknown_ones_do_not():
    assert schemas.get("hits_all_models", 1) is schemas.HITS_ALL_MODELS
    assert schemas.get("hits_all_models", 2) is schemas.HITS_ALL_MODELS_V2
    assert schemas.get("standalone_events", 3) is schemas.STANDALONE_EVENTS
    assert schemas.get("standalone_events", 2) is None
    assert schemas.get(None, None) is None


def test_derived_status_per_kind():
    assert schemas.DERIVED_VERSION[ddl.KIND_TWO_SHOWER] == 3
    assert schemas.derived_status(ddl.KIND_TWO_SHOWER, None) == "stale"
    assert schemas.derived_status(ddl.KIND_TWO_SHOWER, 2) == "stale"
    assert schemas.derived_status(ddl.KIND_TWO_SHOWER, 3) == "current"
    assert schemas.derived_status(ddl.KIND_SINGLE_HITS, 1) == "current"
    assert schemas.derived_status(None, 1) == "unknown"


def test_required_tables_per_kind():
    assert schemas.required_tables("x", ddl.KIND_SINGLE_EVENTS, 1, False) == {"event_x"}
    assert schemas.required_tables("x", ddl.KIND_TWO_SHOWER, None, True) == {
        "proj_x", "event_x", "proj_x_s10"}
    for version in (2, 3):
        assert schemas.required_tables("x", ddl.KIND_TWO_SHOWER, version, False) == {
            "proj_x", "event_x", "layers_x", "profiles_x"}
    assert schemas.required_tables("x", ddl.KIND_SINGLE_HITS, 1, True) == {
        "proj_x", "event_x", "proj_x_s10", "layers_x", "profiles_x"}


def test_new_tables_are_managed_and_dropped_with_their_experiment():
    tables = naming.all_tables("x")
    assert {"layers_x", "profiles_x"} <= set(tables)
    assert naming.experiment_of("profiles_x") == "x" and naming.experiment_of("layers_x") == "x"


def test_group1_has_seventy_columns_per_shower_with_unique_names():
    one, two = ddl.group1_columns(("a",)), ddl.group1_columns(("a", "b"))
    assert len(one) == 70 and len(two) == 140
    assert len({n for n, _ in two}) == 140
    assert ddl.group1_column("sd_r", "b", "loc") == "sd_r_b_loc"
    with pytest.raises(ValueError):
        ddl.group1_column("sd_r", "c", "loc")
    # No Group-1 name collides with an existing event column.
    assert not {n for n, _ in two} & set(ddl.EVENT_COLUMN_NAMES)


def test_derived_version_3_adds_six_direction_counts_per_shower_and_drops_proj_ovl():
    counts = ddl.group1_direction_columns(("a", "b"))
    assert len(counts) == 12 and ddl.group1_direction_column("n_phi", "a", "loc") == "n_phi_a_loc"
    assert ddl.EVENT_COLUMNS_V3 == ddl.EVENT_COLUMNS_V2 + counts
    assert len({n for n, _ in ddl.EVENT_COLUMNS_V3}) == len(ddl.EVENT_COLUMNS_V3)
    assert not {n for n, _ in counts} & {n for n, _ in ddl.EVENT_SINGLE_COLUMNS}
    assert "ovl" not in ddl.PROJ_COLUMN_NAMES and "ovl" in ddl.EVENT_COLUMN_NAMES
    with pytest.raises(ValueError):
        ddl.group1_direction_column("n_r", "a", "loc")
