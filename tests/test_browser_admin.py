"""The Admin Settings panel, driven in Chromium the way an operator uses it.

Saving a default must change what a *new* session opens on and nothing else: a
link that carries view state keeps it, and the session that saved keeps its
own view. The unit tests prove the rules (``test_admin_config.py``,
``test_js_behaviour.py``); this proves the panel wires them to the page.

Opt-in (``CALOSRV_BROWSER_TESTS=1``), like the tooltip check: it needs
Playwright's Chromium.

Source files (``test_a_changed_file_is_re_ingested_from_the_panel``,
``test_a_failed_experiment_is_retried_from_the_panel``) are driven end to end
in both themes: a file dropped in the folder and ingested, changed on disk,
compared again, then re-ingested - or failed in the registry, then retried.
``GET /api/admin/experiments`` and the POST route are the backend's
(``tests/test_reingest.py``); the pure row models are ``test_js_admin_sources.py``.
The chip test serves a payload with one row per chip kind through ``page.route`` and
lets ``admin.js`` build the rows, so the classes it emits are what is measured.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("CALOSRV_BROWSER_TESTS") != "1",
    reason="set CALOSRV_BROWSER_TESTS=1 to run the Chromium admin-panel check",
)
#: --dist loadgroup (README's testing section): one worker runs this module's tests and boots its server once.
#: A test with a group mark of its own is sent apart: xdist joins its name to this one.
pytestmark = [pytestmark, pytest.mark.xdist_group("admin")]

RECORDING = Path(__file__).resolve().parent / "fixtures" / "payloads" / "admin_experiments.json"

FIELDS = ("default_dataset", "default_coord_system", "default_model", "default_channel",
          "default_display_mode", "default_rho_norm")


@pytest.fixture
def clean(live_server):
    """Every test starts from nothing saved."""
    import httpx

    httpx.post(f"{live_server['base']}/api/admin/config",
               json={field: None for field in FIELDS}, timeout=10).raise_for_status()
    return live_server


def _page(p, base, fragment="", scheme="dark"):
    browser = p.chromium.launch()
    page = browser.new_page(color_scheme=scheme, viewport={"width": 1600, "height": 900})
    page.goto(f"{base}/{fragment}")
    page.wait_for_function("() => document.getElementById('plot-xy')?.querySelector('canvas')",
                           timeout=30_000)
    return browser, page


def _checked(page, name):
    return page.eval_on_selector(f'input[name="{name}"]:checked', "el => el.value")


def _frame(page):
    """The frame key the two-tier control reflects (main.js `syncFrameControl`)."""
    return page.get_attribute("#ctl-frame", "data-frame")


def _chip(page, field):
    return page.inner_text(f'#admin-modal [data-field="{field}"] .chip').strip()


def _open_panel(page):
    page.click("#open-admin")
    page.wait_for_function(
        "() => document.querySelector('#admin-modal [data-field=\"default_coord_system\"] .chip')"
        "?.textContent.trim()"
    )


def _choose(page, field, value):
    page.check(f'#admin-modal [data-field="{field}"] input[value="{value}"]')


def test_saving_in_the_panel_changes_what_a_new_session_opens_on(clean):
    with clean["playwright"].sync_playwright() as p:
        browser, page = _page(p, clean["base"])
        _open_panel(page)
        assert _chip(page, "default_coord_system") == "built-in"
        assert _chip(page, "default_dataset") == "built-in"

        _choose(page, "default_coord_system", "trans")
        _choose(page, "default_channel", "gradcam")
        assert _chip(page, "default_coord_system") == "not saved"
        page.click("#admin-save")
        page.wait_for_function(
            "() => document.getElementById('admin-status').textContent.startsWith('Saved')")
        assert _chip(page, "default_coord_system") == "set here"
        # The session that saved keeps its own view.
        assert _frame(page) == "lab"
        browser.close()

        browser, page = _page(p, clean["base"])
        assert (_frame(page), _checked(page, "channel")) == ("trans", "gradcam")
        assert "frame=trans" in page.evaluate("() => window.location.hash")
        # The legacy per-shower frame has no radio of its own: a saved default
        # reveals the hidden sub-option so the control reflects the state.
        assert page.evaluate("() => document.getElementById('frame-sub-trans').hidden") is False
        assert page.is_checked('input[name="frame-sub"][value="trans"]')
        browser.close()

        browser, page = _page(p, clean["base"], "#frame=lab")
        assert (_frame(page), _checked(page, "channel")) == ("lab", "density")
        assert page.evaluate("() => document.getElementById('frame-sub-trans').hidden") is True
        browser.close()


def test_use_current_view_fills_the_form_with_the_view_on_screen(clean):
    with clean["playwright"].sync_playwright() as p:
        browser, page = _page(p, clean["base"], "#frame=canonical&channel=shapcam&model=energy")
        _open_panel(page)
        page.click("#admin-use-current")
        form = page.evaluate("""() => Object.fromEntries(
            [...document.querySelectorAll('#admin-modal input[type=radio]:checked')]
              .map((el) => [el.name, el.value]))""")
        assert form["admin-default_coord_system"] == "canonical"
        assert form["admin-default_channel"] == "shapcam"
        assert form["admin-default_model"] == "energy"
        assert _chip(page, "default_coord_system") == "not saved"
        browser.close()


def test_reset_removes_the_saved_value(clean):
    import httpx

    httpx.post(f"{clean['base']}/api/admin/config", json={"default_coord_system": "local"},
               timeout=10).raise_for_status()
    with clean["playwright"].sync_playwright() as p:
        browser, page = _page(p, clean["base"], "#frame=lab")
        _open_panel(page)
        assert _chip(page, "default_coord_system") == "set here"
        page.click('#admin-modal [data-field="default_coord_system"] [data-reset]')
        assert _chip(page, "default_coord_system") == "reset on save"
        page.click("#admin-save")
        page.wait_for_function(
            "() => document.getElementById('admin-status').textContent.startsWith('Saved')")
        assert _chip(page, "default_coord_system") == "built-in"
        browser.close()


def test_the_panels_frame_choices_are_the_sidebar_tree_composed(clean):
    with clean["playwright"].sync_playwright() as p:
        browser, page = _page(p, clean["base"])
        _open_panel(page)
        labels = page.evaluate("""() => Object.fromEntries(
            [...document.querySelectorAll('#admin-modal input[name="admin-default_coord_system"]')]
              .map((el) => [el.value, el.closest('label').textContent.replace(/\\s+/g, ' ').trim()]))""")
        assert labels["lab"].startswith("Absolute (detector coordinates)")
        assert labels["canonical"].startswith("Separation-Aligned (D-Frame) › Translated")
        assert labels["local"].startswith("Separation-Aligned (D-Frame) › Local (shower-fixed)")
        assert labels["trans"].startswith("Per-shower translated (legacy")
        browser.close()


def test_escape_closes_the_panel_and_returns_focus(clean):
    with clean["playwright"].sync_playwright() as p:
        browser, page = _page(p, clean["base"])
        _open_panel(page)
        assert page.evaluate("() => document.getElementById('admin-modal').hidden") is False
        page.keyboard.press("Escape")
        assert page.evaluate("() => document.getElementById('admin-modal').hidden") is True
        assert page.evaluate("() => document.activeElement.id") == "open-admin"
        browser.close()


def test_scan_now_ingests_a_file_dropped_into_the_folder(clean):
    """The live server's drop folder starts empty; a file dropped in is one click away."""
    import shutil

    from conftest import SEED_CSV

    with clean["playwright"].sync_playwright() as p:
        browser, page = _page(p, clean["base"])
        _open_panel(page)
        assert "no CSV or Parquet files found" in page.inner_text("#admin-ingest-where")
        shutil.copyfile(SEED_CSV, clean["drop"] / "panel_drop.csv")
        page.click("#admin-scan")
        page.wait_for_function(
            "() => [...document.querySelectorAll('#admin-ingest-rows tr')].some((row) =>"
            " row.cells[0].textContent === 'panel_drop.csv'"
            " && row.cells[2].textContent === 'ingested — ready')",
            timeout=60_000,
        )
        # The experiment joins the header's list without a reload.
        page.wait_for_function(
            "() => !!document.querySelector('#experiment-select option[value=\"panel_drop\"]')",
            timeout=30_000,
        )
        browser.close()


# --------------------------------------------------------------- Source files

THEMES = ("dark", "light")


def _ingest_copy(page, drop, name):
    """Drop a copy of the seed into the folder as `<name>.parquet`, Scan now, wait until it is an experiment."""
    from conftest import SEED_FILE

    shutil.copyfile(SEED_FILE, drop / f"{name}.parquet")
    page.click("#admin-scan")
    page.wait_for_function(
        "(file) => [...document.querySelectorAll('#admin-ingest-rows tr')].some((row) =>"
        " row.cells[0].textContent === file && row.cells[2].textContent === 'ingested — ready')",
        arg=f"{name}.parquet", timeout=60_000,
    )


def _row(name):
    return f'#admin-sources-rows tr[data-table="{name}"]'


def _check_again(page, name, badge):
    """Press Check again until the experiment's row carries `badge`."""
    page.click("#admin-sources-refresh")
    page.wait_for_function(
        "([selector, text]) => document.querySelector(selector + ' .chip')?.textContent.trim() === text",
        arg=[_row(name), badge], timeout=30_000,
    )


def _status_has(page, text):
    page.wait_for_function(
        "(text) => document.getElementById('admin-status').textContent.includes(text)",
        arg=text, timeout=120_000,
    )


@pytest.mark.parametrize("scheme", THEMES)
def test_a_changed_file_is_re_ingested_from_the_panel(clean, scheme, tmp_path):
    """Changed on disk -> "Source updated on disk" -> Re-ingest (disabled at once) -> "Current", "Re-ingested - ready"."""
    import duckdb

    from conftest import SEED_FILE

    name = f"reingest_{scheme}"
    drop = clean["drop"]
    with clean["playwright"].sync_playwright() as p:
        browser, page = _page(p, clean["base"], scheme=scheme)
        _open_panel(page)
        _ingest_copy(page, drop, name)
        _check_again(page, name, "Current")
        assert page.query_selector(f'{_row(name)} button') is None

        # The same rows, another compression: a valid file of another size, written after it was ingested.
        rewritten = tmp_path / f"{name}.parquet"
        duckdb.connect().execute(
            f"COPY (SELECT * FROM read_parquet('{SEED_FILE}')) TO '{rewritten}' (FORMAT parquet, COMPRESSION snappy)")
        assert rewritten.stat().st_size != (drop / f"{name}.parquet").stat().st_size
        shutil.copyfile(rewritten, drop / f"{name}.parquet")

        _check_again(page, name, "Source updated on disk")
        assert page.get_attribute(_row(name), "data-state") == "changed"
        assert "Size" in page.inner_text(f"{_row(name)} .source-detail")
        # Looking re-ingested nothing: the row shows the original ingest's job, not a re-ingest.
        assert "Re-ingest" not in (page.text_content(f"{_row(name)} .source-job") or "")

        # The click renders the row again before the request is answered: the new button is already disabled.
        disabled = page.evaluate(
            """(name) => {
                document.querySelector(`button[data-reingest="${name}"]`).click();
                return document.querySelector(`button[data-reingest="${name}"]`)?.disabled ?? null;
            }""", name)
        assert disabled is True
        page.wait_for_function(
            "(selector) => document.querySelector(selector + ' .chip')?.textContent.trim() === 'Current'"
            " && document.querySelector(selector + ' .source-job')?.textContent.trim() === 'Re-ingested — ready'",
            arg=_row(name), timeout=120_000,
        )
        _status_has(page, f"{name} was re-ingested from {name}.parquet.")
        assert page.query_selector(f'{_row(name)} button') is None
        browser.close()


@pytest.mark.parametrize("scheme", THEMES)
def test_a_failed_experiment_is_retried_from_the_panel(clean, scheme):
    """Failed in the registry -> "Ingestion failed" + Retry ingest -> the row ends ready."""
    from calosrv.db import registry
    from calosrv.db.connection import get_database

    name = f"retry_{scheme}"
    with clean["playwright"].sync_playwright() as p:
        browser, page = _page(p, clean["base"], scheme=scheme)
        _open_panel(page)
        _ingest_copy(page, clean["drop"], name)

        with get_database().write_lock() as con:
            registry.set_status(con, name, "failed", "Ingestion was interrupted before it completed.")
        _check_again(page, name, "Ingestion failed")
        assert page.is_enabled(f'{_row(name)} button[data-retry="{name}"]')
        assert page.inner_text(f'{_row(name)} button[data-retry="{name}"]') == "Retry ingest"
        assert page.query_selector(f'{_row(name)} button[data-reingest]') is None

        page.click(f'{_row(name)} button[data-retry="{name}"]')
        page.wait_for_function(
            "(selector) => document.querySelector(selector + ' .chip')?.textContent.trim() === 'Current'"
            " && document.querySelector(selector + ' .source-job')?.textContent.trim() === 'Ingested — ready'",
            arg=_row(name), timeout=120_000,
        )
        _status_has(page, f"{name} was ingested again from {name}.parquet.")
        with get_database().read_cursor() as con:
            assert con.execute('SELECT status FROM "experiment" WHERE table_name = ?', [name]).fetchone() == ("ready",)
        browser.close()


def _rgb(text):
    """The three channels of a computed `rgb(...)` / `rgba(...)` colour."""
    numbers = [float(n) for n in re.findall(r"[\d.]+", text)]
    assert len(numbers) in (3, 4), text
    return numbers[:3]


def _contrast(a, b):
    def luminance(rgb):
        lin = [(c / 255 / 12.92) if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    hi, lo = sorted((luminance(_rgb(a)), luminance(_rgb(b))), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _chip_rows():
    """One experiment per chip kind, derived from the recording's first, as `GET /api/admin/experiments` would send them."""
    base = json.loads(RECORDING.read_text())
    first = base["experiments"][0]
    offer = {"available": True, "reason": None}
    refused = {"available": False, "reason": "Nothing to do."}

    def variant(table, status, state, job=None, reingest=refused, retry=refused):
        e = copy.deepcopy(first)
        e["table_name"], e["display_name"] = table, f"Chip {table}"
        e["status"] = status
        e["error"] = "Ingestion was interrupted before it completed." if status == "failed" else None
        e["source_changed"] = state == "changed"
        e["source"] = {"origin": "drop_folder", "file": f"{table}.parquet", "path": f"/app/ingest/{table}.parquet",
                       "state": state, "basis": "recorded", "settling": False, "recorded": None, "current": None,
                       "detail": f"The detail of {table}."}
        e["actions"] = {"reingest": reingest, "retry": retry}
        e["job"] = job
        return e

    def job(mode, status, error=None):
        return {"job_id": f"job-{mode}-{status}", "mode": mode, "status": status, "progress": 0.42,
                "stage_label": "", "error": error, "finished_at": None}

    experiments = [
        variant("chip_changed", "ready", "changed", reingest=offer),
        variant("chip_failed", "failed", "unchanged", job("retry", "failed", "No space left on the device."),
                retry=offer),
        variant("chip_busy", "ready", "changed", job("reingest", "running")),
        variant("chip_current", "ready", "unchanged"),
        variant("chip_muted", "ready", "touched"),
    ]
    return {"roots": {**base["roots"], "settle_s": 30}, "experiments": experiments}


#: The five chip kinds, the row each is served on, the badge `admin.js` words for it and its token.
CHIPS = {
    "changed": ("chip_changed", "Source updated on disk", "--warn"),
    "failed": ("chip_failed", "Ingestion failed", "--danger"),
    "busy": ("chip_busy", "Re-ingesting", "--accent"),
    "current": ("chip_current", "Current", None),
    "muted": ("chip_muted", "Timestamp changed; sampled content the same", None),
}


@pytest.mark.parametrize("scheme", THEMES)
def test_the_state_chips_use_their_tokens_and_read_on_the_modal_ground(clean, scheme):
    """`admin.js` builds one row of each kind from the served payload; its classes carry the tokens, 4.5:1 on the modal."""
    served = _chip_rows()
    with clean["playwright"].sync_playwright() as p:
        browser, page = _page(p, clean["base"], scheme=scheme)
        # The panel's own read is answered with one row per chip kind: the rows are built by controls/admin.js.
        page.route(re.compile(r"/api/admin/experiments(\?.*)?$"),
                   lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(served)))
        _open_panel(page)
        page.wait_for_selector("#admin-sources-rows tr[data-table=\"chip_muted\"]", timeout=30_000)
        assert page.is_visible("#admin-sources-table")
        rendered = page.evaluate(
            """(chips) => {
                const colourOf = (value) => {
                  const probe = document.createElement('span');
                  probe.style.color = value;
                  document.body.append(probe);
                  const colour = getComputedStyle(probe).color;
                  probe.remove();
                  return colour;
                };
                const colour = (el) => (el ? getComputedStyle(el).color : null);
                const row = (table) => document.querySelector(`#admin-sources-rows tr[data-table="${table}"]`);
                const found = {};
                for (const [kind, [table]] of Object.entries(chips)) {
                  const chip = row(table)?.querySelector('.chip');
                  found[kind] = chip && { text: chip.textContent.trim(), state: chip.dataset.state,
                    colour: colour(chip) };
                }
                const state = (table) => row(table).querySelector('.source-state');
                return {
                  ground: getComputedStyle(document.querySelector('#admin-modal .modal')).backgroundColor,
                  groundToken: colourOf('var(--canvas-alt)'),
                  chips: found,
                  tokens: Object.fromEntries(['--warn', '--danger', '--accent'].map((t) => [t, colourOf(`var(${t})`)])),
                  detail: colour(state('chip_changed').querySelector('.source-detail')),
                  job: colour(state('chip_busy').querySelector('.source-job')),
                  jobText: state('chip_busy').querySelector('.source-job')?.textContent,
                  failedJob: colour(state('chip_failed').querySelector('.source-job.admin-error')),
                  failedJobText: state('chip_failed').querySelector('.source-job.admin-error')?.textContent,
                  danger: colourOf('var(--danger)'),
                  rowStates: Object.fromEntries(Object.values(chips).map(([table]) => [table, row(table).dataset.state])),
                };
            }""", {kind: [table] for kind, (table, _text, _token) in CHIPS.items()})
        assert rendered["ground"] == rendered["groundToken"], "the modal ground is --canvas-alt"
        for kind, (_table, text, token) in CHIPS.items():
            chip = rendered["chips"][kind]
            assert chip is not None, f"admin.js built no row for the {kind} chip"
            assert (chip["state"], chip["text"]) == (kind, text), kind
            if token:
                assert chip["colour"] == rendered["tokens"][token], f"{kind} chip is not {token}"
            assert _contrast(chip["colour"], rendered["ground"]) >= 4.5, f"{kind} chip {chip['colour']}"
        assert rendered["jobText"].startswith("Re-ingesting (42%)")
        assert rendered["failedJobText"] == "Retry failed: No space left on the device."
        for key in ("detail", "job", "failedJob"):
            assert _contrast(rendered[key], rendered["ground"]) >= 4.5, key
        assert rendered["failedJob"] == rendered["danger"]
        # Each row carries the state it was served with.
        assert rendered["rowStates"] == {"chip_changed": "changed", "chip_failed": "unchanged", "chip_busy": "changed",
                                         "chip_current": "unchanged", "chip_muted": "touched"}
        browser.close()



# -------------------------------------------- Logs, dataset folders, references (W4-ADMIN-UI)


def _log_dir():
    """The server's ingest-log folder: the live server is in this process and reads CALOSRV_DATA_DIR."""
    from calosrv.config import load_settings

    return Path(load_settings().ingest_log_dir)


def _write_log(table, job_id, mode, status=None, stamp="20261129T200200Z"):
    """A job's `.log` and, when `status` is given, its JSON summary, as `telemetry` leaves them."""
    folder = _log_dir() / table
    folder.mkdir(parents=True, exist_ok=True)
    stem = folder / f"{stamp}_{job_id}_{mode}"
    stem.with_suffix(".log").write_text(f"Ingest log of {table}, job {job_id}.\nFailed: the file is not a dataset.\n",
                                        encoding="utf-8")
    if status:
        stem.with_suffix(".json").write_text(json.dumps({
            "job_id": job_id, "table_name": table, "mode": mode, "status": status,
            "started_at": "2026-11-29T20:02:00+00:00", "finished_at": "2026-11-29T21:10:00+00:00",
            "stages": []}), encoding="utf-8")
    return folder


def _wait_row(page, table):
    page.wait_for_selector(_row(table), timeout=30_000)


def test_an_ingested_experiment_offers_its_log_and_summary(clean):
    """Each row gets Download log and JSON, as `<a download href>`; the `.log` is an attachment that answers 200."""
    import httpx

    name = "log_links"
    with clean["playwright"].sync_playwright() as p:
        browser, page = _page(p, clean["base"])
        _open_panel(page)
        _ingest_copy(page, clean["drop"], name)
        # The row is read again when its job ends, so the links arrive without Check again.
        page.wait_for_selector(f'{_row(name)} a[data-log-json]', timeout=60_000)
        links = page.eval_on_selector_all(
            f"{_row(name)} .source-logs a",
            "els => els.map((a) => ({text: a.textContent, href: a.getAttribute('href'), download: a.hasAttribute('download')}))")
        assert [l["text"] for l in links] == ["Download log", "JSON"]
        assert all(l["download"] and l["href"].startswith("/api/admin/ingest-logs/") for l in links)
        assert links[1]["href"].endswith("?format=json")

        log = httpx.get(clean["base"] + links[0]["href"], timeout=10)
        assert log.status_code == 200
        assert log.headers["content-disposition"].startswith("attachment")
        assert log.headers["content-disposition"].endswith(".log\"")
        summary = httpx.get(clean["base"] + links[1]["href"], timeout=10)
        assert summary.status_code == 200 and summary.headers["content-disposition"].startswith("attachment")
        assert summary.json()["table_name"] == name

        # Every row either links or says it has no log; never an anchor without an href.
        assert page.evaluate("() => document.querySelectorAll('#admin-sources-rows a:not([href])').length") == 0
        for note in page.eval_on_selector_all(
                '#admin-sources-rows .source-logs span', "els => els.map((e) => e.title)"):
            assert note == "No ingest log yet: logs are kept from this version on."
        browser.close()


def test_the_logs_list_is_not_read_on_every_poll(clean):
    """A running job is followed every 1.5 s; the logs list is read at load and when the job ends, not on those polls."""
    served = _w4_payload()
    served_logs = _w4_logs()
    for e in served["experiments"]:
        e["job"] = {**e["job"], "status": "running", "progress": 0.3} if e["job"] else None
    with clean["playwright"].sync_playwright() as p:
        browser, page = _page(p, clean["base"])
        counts = {"experiments": 0, "logs": 0}

        def experiments(route):
            counts["experiments"] += 1
            route.fulfill(status=200, content_type="application/json", body=json.dumps(served))

        def logs(route):
            counts["logs"] += 1
            route.fulfill(status=200, content_type="application/json", body=json.dumps(served_logs))

        page.route(re.compile(r"/api/admin/experiments(\?.*)?$"), experiments)
        page.route(re.compile(r"/api/admin/ingest-logs(\?.*)?$"), logs)
        _open_panel(page)
        page.wait_for_selector(_row("w4_folder"), timeout=30_000)
        # Route handlers run only inside Playwright calls, so the wait is Playwright's own.
        page.wait_for_timeout(4500)  # three polls of the running jobs
        assert counts["experiments"] >= 3, counts
        assert counts["logs"] == 1, counts

        # The jobs end: the next poll sees it and reads the logs again, once.
        for e in served["experiments"]:
            if e["job"]:
                e["job"] = {**e["job"], "status": "done", "progress": 1.0}
        for _ in range(40):  # up to 8 s, in steps Playwright dispatches the route handlers in
            if counts["logs"] >= 2:
                break
            page.wait_for_timeout(200)
        assert counts["logs"] == 2, counts
        reads = counts["experiments"]
        page.wait_for_timeout(3200)  # nothing is active any more: the polling stops
        assert counts["experiments"] == reads and counts["logs"] == 2, counts
        browser.close()


def test_a_first_ingest_that_failed_has_a_row_of_its_own_with_its_log(clean):
    """No registry row exists for it: the row comes from the log folder alone."""
    import httpx

    failed, unknown = "first_failed_demo", "first_unknown_demo"
    folders = [_write_log(failed, "b0b0b0b0b0b0b0b0", "create_new", "failed"),
               _write_log(unknown, "c1c1c1c1c1c1c1c1", "create_new", None, stamp="20261129T190000Z")]
    try:
        with clean["playwright"].sync_playwright() as p:
            browser, page = _page(p, clean["base"])
            _open_panel(page)
            _wait_row(page, failed)
            assert page.inner_text(f"{_row(failed)} .chip").strip() == "first ingest failed"
            assert page.get_attribute(f"{_row(failed)} .chip", "data-state") == "failed"
            assert "started 2026-11-29 20:02 UTC" in page.inner_text(f"{_row(failed)} .source-detail")
            assert page.query_selector(f"{_row(failed)} button") is None
            links = page.eval_on_selector_all(
                f"{_row(failed)} .source-logs a", "els => els.map((a) => [a.textContent, a.getAttribute('href')])")
            assert [l[0] for l in links] == ["Download log", "JSON"]
            reply = httpx.get(clean["base"] + links[0][1], timeout=10)
            assert reply.status_code == 200 and "is not a dataset" in reply.text

            # A log with no summary: "did not finish", the log alone.
            _wait_row(page, unknown)
            assert page.inner_text(f"{_row(unknown)} .chip").strip() == "first ingest did not finish"
            assert page.eval_on_selector_all(f"{_row(unknown)} .source-logs a", "els => els.map((a) => a.textContent)") == [
                "Download log"]
            assert "did not finish" in page.inner_text("#admin-sources-where")
            browser.close()
    finally:
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)


def test_a_first_ingest_still_running_is_not_reported_as_unfinished(clean):
    """It has a log and no summary before it has a registry row: the row appears only if the server no longer knows the job."""
    job_id, table = "d2d2d2d2d2d2d2d2", "first_running_demo"
    folder = _write_log(table, job_id, "create_new", None)
    state = {"running": True}

    def job(route):
        if state["running"]:
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"job_id": job_id, "status": "running", "progress": 0.2, "stage_label": "x"}))
        else:
            route.fulfill(status=404, content_type="application/json", body=json.dumps({"detail": "No such job."}))

    try:
        with clean["playwright"].sync_playwright() as p:
            browser, page = _page(p, clean["base"])
            page.route(re.compile(rf"/api/upload/{job_id}$"), job)
            _open_panel(page)
            page.wait_for_selector("#admin-sources-rows tr[data-table]", timeout=30_000)
            page.wait_for_timeout(2000)
            assert page.query_selector(_row(table)) is None
            state["running"] = False
            page.wait_for_selector(_row(table), timeout=15_000)
            assert page.inner_text(f"{_row(table)} .chip").strip() == "first ingest did not finish"
            browser.close()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _w4_payload():
    """Source files with every new element: a dataset folder (whole and short), the three reference states,
    a running job with its stage line, and a log on each, as `GET /api/admin/experiments` would send them."""
    base = json.loads(RECORDING.read_text())
    first = base["experiments"][0]
    offer = {"available": True, "reason": None}
    refused_rebuild = {"available": False, "reason": "Part 3 changed since the ingest. It is served as ingested; "
                       "Rebuild and Append are blocked until a Re-ingest."}

    def variant(table, state="unchanged", dataset=None, reference=None, job=None, rebuild=offer, file=None):
        e = copy.deepcopy(first)
        e["table_name"], e["display_name"] = table, f"W4 {table}"
        e["status"], e["error"], e["source_changed"] = "ready", None, False
        file = file or f"{table}.parquet"
        e["source"] = {"origin": "drop_folder", "file": file, "path": f"/app/ingest/{file}", "state": state,
                       "basis": "recorded", "settling": False, "recorded": None, "current": None,
                       "detail": f"The detail of {table}.", "dataset": dataset}
        e["reference"] = reference
        e["actions"] = {"reingest": {"available": False, "reason": "Nothing to do."},
                        "retry": {"available": False, "reason": "Nothing to do."}, "rebuild": rebuild}
        e["job"] = job
        return e

    def job(status, **over):
        return {"job_id": "feedfeedfeedfeed", "mode": "create_new", "status": status, "progress": 0.4, "stage": "archive",
                "stage_label": "Archiving the Parquet parts", "stage_detail": "referencing part 3 of 16", "stage_index": 4,
                "stage_count": 11, "stage_elapsed_s": 720.0, "elapsed_s": 6060.0, "error": None, "finished_at": None,
                "log": {"job_id": "feedfeedfeedfeed", "url": "/api/admin/ingest-logs/feedfeedfeedfeed",
                        "json_url": "/api/admin/ingest-logs/feedfeedfeedfeed?format=json"}, **over}

    whole = {"parts": 16, "bytes": 101_200_000_000, "present": 16, "incomplete": False}
    short = {"parts": 16, "bytes": 94_800_000_000, "present": 15, "incomplete": True}
    experiments = [
        variant("w4_folder", dataset=whole, file="pion_hits_10x/", job=job("done", progress=1.0, stage_label="Ingestion complete"),
                reference={"parts": 16, "state": "ok", "detail": "16 parts are read in place from /app/ingest/pion_hits_10x/; "
                           "the archive keeps no copy."}),
        variant("w4_short", dataset=short, file="short_10x/"),
        variant("w4_changed", reference={"parts": 2, "state": "changed", "detail": "Part 2 changed since the ingest. The "
                "experiment is served as ingested; Rebuild and Append are blocked until a Re-ingest."}, rebuild=refused_rebuild),
        variant("w4_missing", reference={"parts": 2, "state": "missing", "detail": "Part 1 is missing from /app/ingest. The "
                "experiment is served as ingested; Rebuild and Append are blocked until a Re-ingest."}, rebuild=refused_rebuild),
        variant("w4_running", job=job("running", job_id="0b0b0b0b0b0b0b0b",
                                      log={"job_id": "0b0b0b0b0b0b0b0b", "url": "/api/admin/ingest-logs/0b0b0b0b0b0b0b0b",
                                           "json_url": "/api/admin/ingest-logs/0b0b0b0b0b0b0b0b?format=json"})),
    ]
    # The first row's job is the one the polling test holds running; the rest finish.
    return {"roots": {**base["roots"], "settle_s": 30}, "experiments": experiments, "states": base["states"],
            "origins": base["origins"]}


def _w4_logs():
    def entry(job_id, table, status):
        return {"job_id": job_id, "table_name": table, "mode": "create_new", "status": status,
                "started_at": "2026-11-29T20:02:00+00:00", "finished_at": "2026-11-29T21:10:00+00:00", "bytes": 100,
                "url": f"/api/admin/ingest-logs/{job_id}", "json_url": f"/api/admin/ingest-logs/{job_id}?format=json"}

    return {"logs": [entry("feedfeedfeedfeed", "w4_folder", "done"), entry("0b0b0b0b0b0b0b0b", "w4_running", "done"),
                     entry("0a0a0a0a0a0a0a0a", "w4_gone_first", "failed")],
            "latest": {"w4_folder": "feedfeedfeedfeed", "w4_running": "0b0b0b0b0b0b0b0b",
                       "w4_gone_first": "0a0a0a0a0a0a0a0a"}}


@pytest.mark.parametrize("scheme", THEMES)
def test_folders_references_stages_and_logs_render_without_overflow_at_1024(clean, scheme):
    served, served_logs = _w4_payload(), _w4_logs()
    with clean["playwright"].sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(color_scheme=scheme, viewport={"width": 1024, "height": 800})
        page.route(re.compile(r"/api/admin/experiments(\?.*)?$"),
                   lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(served)))
        page.route(re.compile(r"/api/admin/ingest-logs(\?.*)?$"),
                   lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(served_logs)))
        page.goto(f"{clean['base']}/")
        page.wait_for_function("() => document.getElementById('plot-xy')?.querySelector('canvas')", timeout=30_000)
        _open_panel(page)
        page.wait_for_selector(_row("w4_running"), timeout=30_000)
        page.wait_for_selector(_row("w4_gone_first"), timeout=30_000)

        text = lambda sel: page.inner_text(sel).replace(" ", " ")  # noqa: E731
        assert text(f"{_row('w4_folder')} .source-file") == "pion_hits_10x/ · 16 parts · 101.2 GB"
        assert text(f"{_row('w4_short')} .source-file") == "short_10x/ · 16 parts · 94.8 GB"
        short_chips = page.eval_on_selector_all(
            f"{_row('w4_short')} .chip", "els => els.map((c) => [c.textContent.trim(), c.dataset.state])")
        assert short_chips[1] == ["incomplete: 15 of 16 parts present", "changed"], "the state chip stays first"
        # Reference ok: a quiet note, no chip beyond the state's, the sentence as its title.
        assert page.eval_on_selector_all(f"{_row('w4_folder')} .chip", "els => els.length") == 1
        note = page.query_selector(f"{_row('w4_folder')} .source-reference")
        assert note.inner_text().strip() == "read in place" and "keeps no copy" in note.get_attribute("title")
        # Changed / missing: a warn / danger chip and the sentence in the row.
        changed = page.eval_on_selector_all(
            f"{_row('w4_changed')} .chip", "els => els.map((c) => [c.textContent.trim(), c.dataset.state])")
        missing = page.eval_on_selector_all(
            f"{_row('w4_missing')} .chip", "els => els.map((c) => [c.textContent.trim(), c.dataset.state])")
        assert changed[1] == ["source changed", "changed"] and missing[1] == ["source missing", "failed"]
        assert "Rebuild and Append are blocked until a Re-ingest" in text(f"{_row('w4_changed')} .source-reference-detail")
        assert "Part 1 is missing" in text(f"{_row('w4_missing')} .source-reference-detail")
        # The live line, with the stage's index in its title.
        job = page.query_selector(f"{_row('w4_running')} .source-job")
        assert job.inner_text().strip() == ("Archiving the Parquet parts · referencing part 3 of 16 · 12 min in this stage · "
                                            "1 h 41 min in all")
        assert job.get_attribute("title") == "Stage 4 of 11"
        # The log-only row, and the log links of the folder row.
        assert page.inner_text(f"{_row('w4_gone_first')} .chip").strip() == "first ingest failed"
        assert page.eval_on_selector_all(
            f"{_row('w4_folder')} .source-logs a", "els => els.map((a) => a.textContent)") == ["Download log", "JSON"]
        # No log for the others in the list: muted text with the title, no anchor.
        assert page.get_attribute(f"{_row('w4_short')} .source-logs span", "title") == (
            "No ingest log yet: logs are kept from this version on.")

        # Both themes, 1024 px: nothing leaves the panel or the table.
        geometry = page.evaluate(
            """() => {
              const modal = document.querySelector('#admin-modal .modal');
              const box = modal.getBoundingClientRect();
              const wide = [...modal.querySelectorAll('*')].filter((el) => {
                const r = el.getBoundingClientRect();
                return r.width > 0 && (r.right > box.right + 1 || r.left < box.left - 1);
              }).map((el) => el.tagName + '.' + el.className);
              return { scroll: modal.scrollWidth, client: modal.clientWidth, wide,
                       page: document.documentElement.scrollWidth <= window.innerWidth };
            }""")
        assert geometry["scroll"] <= geometry["client"] + 1, geometry
        assert geometry["wide"] == [], geometry
        assert geometry["page"] is True

        # The new marks use the existing tokens and read on the modal ground.
        ground = page.evaluate("() => getComputedStyle(document.querySelector('#admin-modal .modal')).backgroundColor")
        colours = page.evaluate(
            """() => {
              const c = (sel) => getComputedStyle(document.querySelector(sel)).color;
              const tok = (t) => { const p = document.createElement('span'); p.style.color = `var(${t})`; document.body.append(p);
                const v = getComputedStyle(p).color; p.remove(); return v; };
              return { warn: c('#admin-sources-rows tr[data-table="w4_changed"] .source-flag .chip'),
                       danger: c('#admin-sources-rows tr[data-table="w4_missing"] .source-flag .chip'),
                       incomplete: c('#admin-sources-rows tr[data-table="w4_short"] .source-flag .chip'),
                       note: c('#admin-sources-rows tr[data-table="w4_folder"] .source-reference'),
                       none: c('#admin-sources-rows tr[data-table="w4_short"] .source-logs span'),
                       tokens: { warn: tok('--warn'), danger: tok('--danger'), muted: tok('--muted') } };
            }""")
        assert colours["warn"] == colours["tokens"]["warn"] == colours["incomplete"]
        assert colours["danger"] == colours["tokens"]["danger"]
        assert colours["note"] == colours["tokens"]["muted"] == colours["none"]
        for key in ("warn", "danger", "note", "none"):
            assert _contrast(colours[key], ground) >= 4.5, key
        browser.close()


@pytest.mark.parametrize("scheme", THEMES)
def test_rebuild_is_shut_with_the_servers_reason(clean, scheme):
    """A stale experiment whose Source files row says Rebuild is not available: disabled, the reason as title and as text."""
    reason = ("Part 3 changed since the ingest. It is served as ingested; Rebuild and Append are blocked until a "
              "Re-ingest.")
    with clean["playwright"].sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(color_scheme=scheme, viewport={"width": 1024, "height": 800})

        def catalogue(route):
            body = route.fetch().json()
            for e in body["experiments"]:
                if e["table_name"] == "experiment_baseline":
                    e["capabilities"]["derived"] = {"version": 1, "current": 3, "status": "stale", "notice": "Old."}
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

        def sources(route):
            body = route.fetch().json()
            for e in body["experiments"]:
                if e["table_name"] == "experiment_baseline":
                    e["actions"]["rebuild"] = {"available": False, "reason": reason}
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

        page.route(re.compile(r"/api/experiments(\?.*)?$"), catalogue)
        page.route(re.compile(r"/api/admin/experiments(\?.*)?$"), sources)
        page.goto(f"{clean['base']}/")
        page.wait_for_function("() => document.getElementById('plot-xy')?.querySelector('canvas')", timeout=30_000)
        _open_panel(page)
        page.wait_for_function(
            "() => document.querySelector('#admin-rebuild-rows .rebuild-reason')", timeout=30_000)
        button = page.query_selector('#admin-rebuild-rows button[data-rebuild="experiment_baseline"]')
        assert button.is_disabled()
        assert button.get_attribute("title") == reason
        assert page.inner_text("#admin-rebuild-rows .rebuild-reason").strip() == reason
        ground = page.evaluate("() => getComputedStyle(document.querySelector('#admin-modal .modal')).backgroundColor")
        colour = page.evaluate("() => getComputedStyle(document.querySelector('.rebuild-reason')).color")
        assert _contrast(colour, ground) >= 4.5
        browser.close()
