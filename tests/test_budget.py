"""The shared measured size guard (``calosrv/api/budget.py``)."""

from __future__ import annotations

import threading

import pytest

from calosrv.api import budget
from calosrv.models.common import ApiMeta, envelope
from calosrv.query import density


def _build(cap: int, notices: list[str]) -> dict:
    """A body of ``cap`` ten-character items, its steps said in the warnings."""
    return envelope(ApiMeta(table_name="t", warnings=list(notices)), items=["x" * 10] * cap)


def _halve(cap: int, size: int, limit: int) -> int | None:
    return cap // 2 if cap > 1 else None


def _say(old: int, new: int, size: int, limit: int) -> str:
    return f"cap {old} -> {new} ({size:,} bytes over {limit:,})"


def test_a_body_that_fits_is_served_untouched(monkeypatch):
    monkeypatch.setattr(density, "RESPONSE_LIMIT", 10_000)
    body = budget.serve_measured(_build, 100, _halve, _say)
    assert len(body["items"]) == 100 and body["meta"]["warnings"] == []


def test_each_step_is_said_in_the_body_it_produced(monkeypatch):
    monkeypatch.setattr(density, "RESPONSE_LIMIT", 2_000)
    body = budget.serve_measured(_build, 1_000, _halve, _say)
    n = len(body["items"])
    assert density.wire_size(body) < 2_000 and n < 1_000
    steps = body["meta"]["warnings"]
    assert steps[0].startswith("cap 1000 -> 500 (")
    assert steps[-1].split(" (")[0].endswith(str(n))
    # One sentence per halving, nothing else.
    assert len(steps) == (1_000 // n).bit_length() - 1


def test_an_overrun_is_served_with_the_size_that_carries_it(monkeypatch):
    monkeypatch.setattr(density, "RESPONSE_LIMIT", 120)
    body = budget.serve_measured(_build, 64, _halve, _say, attempts=2,
                                 remedy="fewer items bring it under")
    size = density.wire_size(body)
    assert size >= 120
    final = body["meta"]["warnings"][-1]
    assert f"still {size:,} bytes" in final and "fewer items bring it under" in final
    assert len(body["meta"]["warnings"]) == 3      # two steps, then the overrun


def test_nothing_smaller_stops_the_guard_at_once(monkeypatch):
    monkeypatch.setattr(density, "RESPONSE_LIMIT", 10)
    body = budget.serve_measured(_build, 1, _halve, _say)
    (final,) = body["meta"]["warnings"]
    assert f"still {density.wire_size(body):,} bytes" in final


@pytest.mark.parametrize("limit", [50, 400, 5_000])
def test_the_limit_is_read_at_call_time(monkeypatch, limit):
    monkeypatch.setattr(density, "RESPONSE_LIMIT", limit)
    body = budget.serve_measured(_build, 2_000, _halve, _say, attempts=20)
    assert density.wire_size(body) < limit or "still" in body["meta"]["warnings"][-1]


# ------------------------------------------------- budget_size (C4) --


def _timed(query_ms: float, total_ms: float, cached: bool, cap: int = 100) -> dict:
    body = _build(cap, [])
    body["meta"].update(query_ms=query_ms, total_ms=total_ms, cached=cached)
    return body


def test_budget_size_is_an_upper_bound_that_ignores_the_timings_and_cached():
    fast, slow = _timed(1.0, 2.0, True), _timed(12345.678, 23456.789, False)
    assert density.wire_size(fast) < density.wire_size(slow)
    assert density.budget_size(fast) == density.budget_size(slow)
    for body in (fast, slow):
        assert density.budget_size(body) >= density.wire_size(body)
    # Equal to the exact size once the timings and the flag are the placeholders.
    placeholder = _timed(99999999.999, 99999999.999, False)
    assert density.budget_size(fast) == density.wire_size(placeholder)


def test_every_timing_key_at_any_depth_is_replaced_and_wire_size_stays_exact():
    body = {"meta": {"query_ms": 1.5, "total_ms": 2.5, "cached": True},
            "deep": [{"elapsed_ms": 0.5, "inner": {"query_ms": 3.0, "cached": False}}],
            "cached": "not a boolean", "total_ms": None}
    wide = {"meta": {"query_ms": 99999999.999, "total_ms": 99999999.999, "cached": False},
            "deep": [{"elapsed_ms": 99999999.999, "inner": {"query_ms": 99999999.999, "cached": False}}],
            "cached": "not a boolean", "total_ms": None}
    assert density.budget_size(body) == density.wire_size(wide)
    # The cache counters of meta.cache grow with every request served: widest too.
    counted = {"meta": {"cache": {"name": "lab", "entries": 3, "hits": 9, "misses": 1, "bytes": 5}}}
    assert density.budget_size(counted) == density.budget_size(
        {"meta": {"cache": {"name": "lab", "entries": 12, "hits": 1234567, "misses": 10, "bytes": 99}}})
    assert density.budget_size(counted) >= density.wire_size(counted)
    # The source is not mutated, and wire_size still measures what it is given.
    assert body["meta"]["query_ms"] == 1.5 and body["meta"]["cached"] is True
    assert density.wire_size(body) == len(
        '{"meta":{"query_ms":1.5,"total_ms":2.5,"cached":true},"deep":[{"elapsed_ms":0.5,'
        '"inner":{"query_ms":3.0,"cached":false}}],"cached":"not a boolean","total_ms":null}'.encode())


def test_a_body_that_crosses_the_limit_only_through_its_timings_gets_one_decision(monkeypatch):
    """Without budget_size, query_ms 1.0 fits and 12345.678 does not: two runs, two answers."""
    probe = _timed(1.0, 1.0, False, cap=100)
    exact_fast = density.wire_size(probe)
    exact_slow = density.wire_size(_timed(12345.678, 12345.678, True, cap=100))
    assert exact_fast < exact_slow

    def build_at(timing: float, cached: bool):
        def build(cap: int, notices: list[str]) -> dict:
            body = _build(cap, notices)
            body["meta"].update(query_ms=timing, total_ms=timing, cached=cached)
            return body
        return build

    outcomes = []
    for limit in (exact_fast + 1, exact_slow - 1, density.budget_size(probe) + 1):
        monkeypatch.setattr(density, "RESPONSE_LIMIT", limit)
        runs = [budget.serve_measured(build_at(timing, cached), 100, _halve, _say)
                for timing, cached in ((1.0, False), (12345.678, True))]
        fast, slow = runs
        assert len(fast["items"]) == len(slow["items"])
        assert fast["meta"]["warnings"] == slow["meta"]["warnings"]
        outcomes.append(len(fast["items"]))
    # The first two limits sit between the two exact sizes: both runs step down.
    # The last is above the budget size: both runs fit untouched.
    assert outcomes[0] < 100 and outcomes[1] < 100 and outcomes[2] == 100


#: The start-up cache warmers (``query/warming.py``).
_WARMERS = ("canonical-warm", "shower-frame-warm")


def _join_warmers(timeout_s: float = 120.0) -> None:
    """Wait for the start-up cache warmers to finish.

    The voxel body quotes the 2-D Local panels' comb once their bundle is in
    the cache (``routes_voxels._comb``), about 1,000 bytes. A warmer filling
    that cache between two serves changes the body, and with it the cap, for
    a reason that has nothing to do with the timings this test is about.
    """
    for thread in threading.enumerate():
        if thread.name in _WARMERS:
            thread.join(timeout_s)
            assert not thread.is_alive(), f"the {thread.name} thread did not finish"


def test_the_voxel_cap_does_not_depend_on_the_timings(client, monkeypatch):
    from calosrv.api import routes_voxels  # noqa: F401  (the route under test)
    from calosrv.models import common

    _join_warmers()

    def serve(total_ms: float) -> dict:
        monkeypatch.setattr(common.Timer, "elapsed_ms", property(lambda self: total_ms))
        response = client.get("/api/voxels", params={"frame": "local"})
        assert response.status_code == 200, response.text
        return response.json()

    full = serve(1.0)
    monkeypatch.setattr(density, "RESPONSE_LIMIT", density.wire_size(full) - 2_000)
    runs = [serve(ms) for ms in (1.0, 12345.678, 0.001)]
    caps = [run["budget"]["cap"] for run in runs]
    assert caps[0] < full["budget"]["n_drawn"] and len(set(caps)) == 1
    notices = [[n for n in run["meta"]["notices"] if "voxel cap" in n] for run in runs]
    assert notices[0] and notices[0] == notices[1] == notices[2]
    for run in runs:
        assert density.wire_size(run) < density.RESPONSE_LIMIT
