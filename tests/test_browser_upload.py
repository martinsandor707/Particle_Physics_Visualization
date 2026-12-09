"""The upload form inside Admin Settings, in Chromium: refusals asked before
sending, a Parquet upload end to end, and an ingest that outlives the panel.

Opt-in (``CALOSRV_BROWSER_TESTS=1``), like the other browser checks.
"""

from __future__ import annotations

import os

import pytest

from conftest import SEED_CSV

pytestmark = pytest.mark.skipif(
    os.environ.get("CALOSRV_BROWSER_TESTS") != "1",
    reason="set CALOSRV_BROWSER_TESTS=1 to run the Chromium upload-dialog check",
)
#: --dist loadgroup (README's testing section): one worker runs this module's tests and boots its server once.
#: A test with a group mark of its own is sent apart: xdist joins its name to this one.
pytestmark = [pytestmark, pytest.mark.xdist_group("upload")]


def _page(p, base):
    browser = p.chromium.launch()
    page = browser.new_page(color_scheme="dark", viewport={"width": 1600, "height": 900})
    page.goto(f"{base}/")
    page.wait_for_function("() => document.getElementById('plot-xy')?.querySelector('canvas')",
                           timeout=30_000)
    page.click("#open-admin")
    page.wait_for_function(
        "() => document.querySelector('#admin-modal [data-field=\"default_coord_system\"] .chip')"
        "?.textContent.trim()"
    )
    # The form readies itself on every open: the upload-info guidance arrives.
    page.wait_for_function(
        "() => !document.getElementById('upload-warning').hidden"
        " && document.getElementById('upload-warning').textContent.length > 0"
    )
    return browser, page


def _visible(page, selector):
    return page.evaluate(f"() => !document.querySelector('{selector}').hidden")


def test_a_taken_name_asks_for_replace_before_anything_is_sent(live_server):
    with live_server["playwright"].sync_playwright() as p:
        browser, page = _page(p, live_server["base"])
        assert not _visible(page, "#upload-replace-row")
        page.fill("#upload-table", "experiment_baseline")
        assert _visible(page, "#upload-replace-row")
        assert "experiment_baseline" in page.inner_text("#upload-replace-text")
        page.set_input_files("#upload-file", str(SEED_CSV))
        page.click("#upload-submit")
        assert "already exists" in page.inner_text("#upload-warning")
        assert not _visible(page, "#upload-progress-row"), "nothing may be sent"
        browser.close()


def test_an_append_needs_an_existing_experiment_and_shows_the_offset(live_server):
    with live_server["playwright"].sync_playwright() as p:
        browser, page = _page(p, live_server["base"])
        assert not _visible(page, "#upload-offset-row")
        page.check('input[name="upload-mode"][value="append"]')
        assert _visible(page, "#upload-offset-row")
        page.fill("#upload-table", "never_there")
        page.set_input_files("#upload-file", str(SEED_CSV))
        page.click("#upload-submit")
        assert "Cannot append to never_there" in page.inner_text("#upload-warning")
        browser.close()


def test_a_parquet_upload_is_ingested_and_opened(live_server, tmp_path):
    import duckdb

    from calosrv.ingest import csv_spec

    source = tmp_path / "browser_demo.parquet"
    duckdb.connect().execute(
        f"COPY (SELECT * FROM {csv_spec.read_csv_expression(SEED_CSV)}) TO '{source}' "
        "(FORMAT parquet)"
    )
    with live_server["playwright"].sync_playwright() as p:
        browser, page = _page(p, live_server["base"])
        page.fill("#upload-table", "browser_parquet")
        page.fill("#upload-display", "Parquet from the browser")
        page.set_input_files("#upload-file", str(source))
        assert "Ingestion needs about" in page.inner_text("#upload-file-info")
        page.click("#upload-submit")
        page.wait_for_function(
            "() => document.getElementById('upload-status').textContent.startsWith('Ingested')",
            timeout=60_000,
        )
        page.wait_for_function(
            "() => document.getElementById('experiment-select').value === 'browser_parquet'",
            timeout=30_000,
        )
        label = page.eval_on_selector(
            '#experiment-select option[value="browser_parquet"]', "el => el.textContent")
        assert label.startswith("Parquet from the browser")
        browser.close()


def test_escape_from_the_upload_form_closes_the_panel_and_returns_focus(live_server):
    with live_server["playwright"].sync_playwright() as p:
        browser, page = _page(p, live_server["base"])
        assert page.evaluate("() => document.activeElement.id") == "admin-dataset"
        page.focus("#upload-table")
        page.keyboard.press("Escape")
        assert page.evaluate("() => document.getElementById('admin-modal').hidden") is True
        assert page.evaluate("() => document.activeElement.id") == "open-admin"
        browser.close()


def test_clear_form_empties_the_fields_after_a_refusal(live_server):
    with live_server["playwright"].sync_playwright() as p:
        browser, page = _page(p, live_server["base"])
        page.fill("#upload-table", "experiment_baseline")
        assert _visible(page, "#upload-replace-row")
        page.click("#upload-submit")
        assert "already exists" in page.inner_text("#upload-warning")
        page.click("#upload-clear")
        assert page.input_value("#upload-table") == ""
        assert not _visible(page, "#upload-replace-row")
        assert "already exists" not in page.inner_text("#upload-warning")
        browser.close()


def test_an_upload_survives_closing_and_reopening_the_panel(live_server, tmp_path):
    import duckdb

    from calosrv.ingest import csv_spec

    source = tmp_path / "browser_reopen.parquet"
    duckdb.connect().execute(
        f"COPY (SELECT * FROM {csv_spec.read_csv_expression(SEED_CSV)}) TO '{source}' "
        "(FORMAT parquet)"
    )
    with live_server["playwright"].sync_playwright() as p:
        browser, page = _page(p, live_server["base"])
        page.fill("#upload-table", "browser_reopen")
        page.set_input_files("#upload-file", str(source))
        page.click("#upload-submit")
        page.keyboard.press("Escape")
        assert page.evaluate("() => document.getElementById('admin-modal').hidden") is True
        # Reopened while the job runs: the form is still busy, so nothing is reset.
        page.click("#open-admin")
        assert _visible(page, "#upload-progress-row")
        assert page.is_disabled("#upload-submit") and page.is_disabled("#upload-clear")
        page.wait_for_function(
            "() => !document.getElementById('upload-progress-row').hidden"
            " && document.getElementById('upload-status').textContent.startsWith('Ingested')",
            timeout=60_000,
        )
        page.wait_for_function(
            "() => document.getElementById('experiment-select').value === 'browser_reopen'",
            timeout=30_000,
        )
        assert not page.is_disabled("#upload-clear")
        browser.close()


# ------------------------------------------- Dataset folders and the live stage line (W4-ADMIN-UI)

DATASET = "/app/ingest/pion_hits_10x"
STAGE_JOB_ID = "ab12ab12ab12ab12"


def _served_files():
    return {"root": "/app/ingest", "enabled": True, "files": [
        {"path": "/app/ingest/small.parquet", "relative": "small.parquet", "size_bytes": 2_911_002_110, "modified": 3.0,
         "format": "parquet"},
        {"path": DATASET, "relative": "pion_hits_10x/", "size_bytes": 101_200_000_000, "modified": 2.0,
         "format": "dataset", "parts": 16},
        {"path": "/app/ingest/short_10x", "relative": "short_10x/", "size_bytes": 0, "modified": 1.0,
         "format": "dataset", "parts": 16, "problem": "The dataset folder is incomplete: 15 of 16 parts present."},
    ]}


def _mocked_page(p, base, job_bodies):
    """The panel open with a server file list holding a dataset folder, and a job that stays in a stage.

    `job_bodies` is a list the job route reads from; the form's `POST /api/ingest-local` is answered with
    the job and its fields are kept in the returned `sent` list.
    """
    import json
    import re

    browser = p.chromium.launch()
    page = browser.new_page(color_scheme="dark", viewport={"width": 1600, "height": 900})
    sent = []
    page.route(re.compile(r"/api/local-files$"), lambda r: r.fulfill(
        status=200, content_type="application/json", body=json.dumps(_served_files())))

    def ingest(route):
        sent.append(route.request.post_data)
        route.fulfill(status=202, content_type="application/json", body=json.dumps(
            {"job": {"job_id": STAGE_JOB_ID, "status": "queued"}, "poll": f"/api/upload/{STAGE_JOB_ID}"}))

    page.route(re.compile(r"/api/ingest-local$"), ingest)
    page.route(re.compile(rf"/api/upload/{STAGE_JOB_ID}$"), lambda r: r.fulfill(
        status=200, content_type="application/json", body=json.dumps(job_bodies[-1])))
    page.goto(f"{base}/")
    page.wait_for_function("() => document.getElementById('plot-xy')?.querySelector('canvas')", timeout=30_000)
    page.click("#open-admin")
    page.wait_for_function("() => document.getElementById('upload-server-file').options.length > 1")
    return browser, page, sent


def _job(**over):
    return {"job_id": STAGE_JOB_ID, "table_name": "pion_10x", "mode": "create_new", "status": "running", "progress": 0.3,
            "stage": "archive", "stage_label": "Archiving the Parquet parts", "stage_detail": "referencing part 3 of 16",
            "stage_index": 4, "stage_count": 11, "stage_elapsed_s": 720.0, "elapsed_s": 6060.0, "error": None,
            "warnings": [], "result": {}, **over}


def test_a_dataset_folder_is_one_entry_ingested_by_its_path_and_its_stage_is_shown(live_server):
    bodies = [_job()]
    with live_server["playwright"].sync_playwright() as p:
        browser, page, sent = _mocked_page(p, live_server["base"], bodies)
        labels = page.eval_on_selector_all(
            "#upload-server-file option", "els => els.map((o) => [o.value, o.textContent.trim(), o.disabled])")
        assert labels == [
            ["/app/ingest/small.parquet", "small.parquet — 2.9 GB", False],
            [DATASET, "pion_hits_10x/ · 16 parts · 101.2 GB", False],
            ["/app/ingest/short_10x", "short_10x/ — The dataset folder is incomplete: 15 of 16 parts present.", True],
        ]
        # An incomplete folder is listed with the server's sentence and never offered.
        page.check('input[name="upload-source"][value="server"]')
        page.select_option("#upload-server-file", DATASET)
        page.fill("#upload-table", "pion_10x")
        page.click("#upload-submit")
        page.wait_for_function(
            "() => document.getElementById('upload-status').textContent.includes('referencing part 3 of 16')",
            timeout=15_000)
        assert page.inner_text("#upload-status") == (
            "Archiving the Parquet parts · referencing part 3 of 16 · 12 min in this stage · 1 h 41 min in all")
        from urllib.parse import parse_qs

        assert len(sent) == 1, sent
        form = parse_qs(sent[0])
        assert form["path"] == [DATASET] and form["table_name"] == ["pion_10x"] and form["event_offset"] == ["0"], form

        # The stage moves on: the line follows it, with the clocks.
        bodies.append(_job(stage_label="Deriving events", stage_detail=None, stage_index=7, stage_elapsed_s=45.0,
                           elapsed_s=7200.0))
        page.wait_for_function(
            "() => document.getElementById('upload-status').textContent === 'Deriving events · 45 s in this stage · 2 h in all'",
            timeout=15_000)
        browser.close()


def test_a_dataset_folder_refuses_an_event_offset_before_anything_is_sent(live_server):
    with live_server["playwright"].sync_playwright() as p:
        browser, page, sent = _mocked_page(p, live_server["base"], [_job()])
        page.check('input[name="upload-source"][value="server"]')
        page.select_option("#upload-server-file", DATASET)
        page.fill("#upload-table", "experiment_baseline")
        page.check('input[name="upload-mode"][value="append"]')
        page.fill("#upload-offset", "5")
        page.click("#upload-submit")
        assert "event offset to 0" in page.inner_text("#upload-warning")
        assert sent == []
        browser.close()
