"""Slide 11 (F2): the dashboard's own D-frame cards, drawn by calosrv itself on a sample of the v3 pairs.

Runs on the laptop, in the repository's ``.venv`` (calosrv's dependencies and Playwright's Chromium; no pyarrow):

    .venv/bin/python figures/ai4eic_2026/dashboard_look/render_dframe.py \\
        --sample proton=proton_sample.parquet [--sample pion=…] --out figures/ai4eic_2026/out/f2 \\
        [--classes far:900:1100 close:0:80] [--scratch data/dev/scratch_ai4eic] [--keep-scratch]

``--sample`` is a file written by ``ai4eic/sample.py`` (calosrv's v2 hit layout). Per species:

1. calosrv is booted in a thread on a free port of its own (no Docker; Martin's container, port 8000 and
   ``data/calorimeter.duckdb`` are never touched), with a fresh data dir ``<scratch>/<species>/`` that this script
   creates and marks as its own, the sample as the seed (always named ``experiment_baseline``), every
   ``CALOSRV_DEFAULT_*`` and every other boot variable a shell could set cleared, and an empty XGBoost models
   folder, so no model scan starts a job. It waits until the seed is ready, or stops with its error and log.
2. Chromium opens ``/#table_name=experiment_baseline&frame=canonical&d_min=…&d_max=…`` per class, in a fresh context
   with the light colour scheme and no stored theme, so the page is light; device scale factor 3.
   The page drops both D bounds silently when one lies outside the data's snapped domain, so each class's bounds are
   first clamped to that domain [⌊min D⌋, ⌈max D⌉] of the sample (this changes no selection: the sample holds no
   event outside its classes), and the range the page shows is read back and the selected event count compared with
   the sample's own count in that range; any difference stops the run.
3. It waits for the D-frame title ("D–Y′ …"), both plots drawn and not busy, and the event count; then a pause.
4. Writes, per class, into ``<out>/<species>/``:
   - ``f2_<species>_<class>_xy.png`` / ``_xz.png``: 3× element screenshots of the two cards, as the slide shows
     them (the light screen theme, the card's title and controls). Each card is first let end below its own plot
     (``align-self: start``) rather than stretch to its grid row's taller neighbour; the plots' size is checked
     unchanged;
   - ``f2_<species>_<class>_<panel>_export.svg`` / ``.png``: the card's own Export menu, "SVG — double column
     (175 mm)" and "PNG 300 DPI — double column": the print figure (standard ramp on white, plot area only).
     Never put an export beside a screenshot on one slide; they are two different renderings;
   - ``f2_<species>.json``: per class the events shown, the D range read back, the files; the sample's sha256.

The scratch dir is deleted after a successful species unless ``--keep-scratch``; after a failure it is kept for
its ingest log. An existing ``<scratch>/<species>/`` is reused (emptied) only if this script created it.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from ai4eic import REPO_ROOT  # noqa: E402  (puts the repository root, and calosrv, on sys.path)
from ai4eic.sample import DEFAULT_CLASSES, D_COLUMN  # noqa: E402

BASELINE = "experiment_baseline"
DEFAULT_SCRATCH = REPO_ROOT / "data" / "dev" / "scratch_ai4eic"
OWNER_MARK = ".render_dframe_owned"
PANELS = ("xy", "xz")
EXPORTS = {"svg": "SVG — double column (175 mm)", "png": "PNG 300 DPI — double column"}
VIEWPORT = {"width": 1600, "height": 1000}
SCALE = 3
D_STEP = 1.0  # the D slider's step (static/js/state.js SLIDER_STEP.d), by which its domain snaps outward

#: Boot variables a developer's shell might export (tests/conftest.py _BOOT_ENV), cleared for the scratch server.
_BOOT_ENV = (
    "CALOSRV_AUTO_INGEST_DIR", "CALOSRV_AUTO_INGEST_SETTLE_S", "CALOSRV_CONFIG_PATH", "CALOSRV_LOCAL_INGEST_DIR",
    "CALOSRV_MODEL_DIR", "CONTAINER_MEMORY_GB", "DUCKDB_THREADS", "CALOSRV_MAX_TEMP_GB", "CALOSRV_PREVIEW_CAP_ROWS",
    "CALOSRV_SPACE_CHECK_MULTIPLIER", "CALOSRV_DB_PATH", "CALOSRV_SEED_CSV", "CALOSRV_DATA_DIR", "PORT",
    "CALOSRV_SERVER_URL", "CALOSRV_HOST", "DUCKDB_MEMORY_GB",
)


class RenderError(RuntimeError):
    pass


# ------------------------------------------------------------------- copies of tests/conftest.py's helpers --
# Copied, never imported: importing tests/conftest.py writes a seed CSV into the repository.

def _listening_socket(port: int = 0):
    """A TCP socket bound on 127.0.0.1 (port 0: a free one), held until the server stops."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
    except OSError:
        sock.close()
        raise
    return sock


def _start_uvicorn(app, sock, timeout_s: float = 60.0):
    """Serve ``app`` on ``sock`` in a daemon thread; return ``(server, thread)`` once uvicorn says it started."""
    import uvicorn

    port = int(sock.getsockname()[1])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + timeout_s
    while not server.started:
        alive = thread.is_alive()
        if not alive or time.monotonic() > deadline:
            cause = "its thread ended" if not alive else f"it had not started after {timeout_s:.0f} s"
            server.should_exit = True
            thread.join(timeout=10)
            sock.close()
            raise RuntimeError(f"the server on 127.0.0.1:{port} never started: {cause}")
        time.sleep(0.02)
    return server, thread


# ------------------------------------------------------------------------------------------------ scratch --

def own_scratch(path: Path) -> Path:
    """A fresh, empty dir at ``path``: created here, or emptied only if this script created it before."""
    path = Path(path)
    if path.exists():
        if not (path / OWNER_MARK).is_file():
            raise RenderError(f"{path} exists and was not created by render_dframe.py; remove it or choose "
                              "another --scratch")
        shutil.rmtree(path)
    path.mkdir(parents=True)
    (path / OWNER_MARK).write_text("created by figures/ai4eic_2026/dashboard_look/render_dframe.py\n")
    return path


def remove_scratch(path: Path) -> None:
    if (Path(path) / OWNER_MARK).is_file():
        shutil.rmtree(path)


@contextlib.contextmanager
def boot_env(data_dir: Path, sample: Path, memory_gb: float):
    """The scratch server's environment, restored on exit."""
    names = set(_BOOT_ENV) | {k for k in os.environ if k.startswith("CALOSRV_DEFAULT_")}
    saved = {k: os.environ.get(k) for k in names}
    for k in names:
        os.environ.pop(k, None)
    models = data_dir / "xgboost_models_empty"
    models.mkdir(exist_ok=True)
    os.environ.update({
        "CALOSRV_DATA_DIR": str(data_dir), "CALOSRV_SEED_CSV": str(sample), "CALOSRV_MODEL_DIR": str(models),
        "CALOSRV_LOCAL_INGEST_DIR": "", "DUCKDB_MEMORY_GB": f"{memory_gb:g}",
    })
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# ------------------------------------------------------------------------------------------------- server --

def _get_json(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


def _ingest_log_tail(data_dir: Path, lines: int = 40) -> str:
    logs = sorted((data_dir / "ingest-logs").glob("**/*.log"), key=lambda p: p.stat().st_mtime)
    if not logs:
        return "(no ingest log)"
    return f"{logs[-1]}:\n" + "\n".join(logs[-1].read_text(errors="replace").splitlines()[-lines:])


@contextlib.contextmanager
def scratch_server(sample: Path, data_dir: Path, *, memory_gb: float = 4.0, ingest_timeout_s: float = 900.0):
    """calosrv on a free port, seeded from ``sample``; yields its base URL once the seed is ready."""
    from calosrv.app import create_app
    from calosrv.config import load_settings
    from calosrv.db.connection import reset_database
    from calosrv.ingest.jobs import reset_job_store
    from calosrv.query.cache import reset_cache

    def reset():
        reset_database()
        reset_job_store()
        reset_cache()

    with boot_env(data_dir, sample, memory_gb):
        reset()
        sock = _listening_socket()
        server = thread = None
        try:
            server, thread = _start_uvicorn(create_app(load_settings()), sock)
            base = f"http://127.0.0.1:{sock.getsockname()[1]}"
            deadline = time.monotonic() + ingest_timeout_s
            record = None
            while time.monotonic() < deadline:
                try:
                    payload = _get_json(f"{base}/api/experiments")
                    record = next((e for e in payload["experiments"] if e.get("table_name") == BASELINE), None)
                except OSError:
                    record = None
                if record and record.get("status") == "ready":
                    break
                if record and record.get("status") == "failed":
                    raise RenderError(f"the seed ingest failed: {record.get('error')}\n{_ingest_log_tail(data_dir)}")
                time.sleep(0.5)
            else:
                raise RenderError(f"the seed was not ready after {ingest_timeout_s:.0f} s (last record: "
                                  f"{record})\n{_ingest_log_tail(data_dir)}")
            yield base, record
        finally:
            if server is not None:
                server.should_exit = True
                thread.join(timeout=30)
            sock.close()
            reset()


# ------------------------------------------------------------------------------------------------ classes --

def sample_events(sample: Path) -> list[tuple[int, float]]:
    """(event, D) of every event of the sample, D as DOUBLE of the stored REAL (as calosrv's event table holds)."""
    con = duckdb.connect()
    try:
        lit = "'" + str(sample).replace("'", "''") + "'"
        return [(int(e), float(d)) for e, d in con.execute(
            f"SELECT event_number, max(CAST({D_COLUMN} AS DOUBLE)) FROM read_parquet({lit}) "
            "GROUP BY event_number ORDER BY event_number").fetchall()]
    finally:
        con.close()


def page_bounds(classes: dict, events: list[tuple[int, float]]) -> dict:
    """Per class: the URL's D bounds (the class clamped to the page's snapped domain) and the events they select."""
    ds = [d for _, d in events if d is not None and math.isfinite(d)]
    if not ds:
        raise RenderError("the sample has no event with a D")
    dom = (math.floor(min(ds) / D_STEP) * D_STEP, math.ceil(max(ds) / D_STEP) * D_STEP)
    out = {}
    for name, (lo, hi) in classes.items():
        in_class = [e for e, d in events if lo <= d < hi]
        url_lo, url_hi = max(float(lo), dom[0]), min(float(hi), dom[1])
        selected = [e for e, d in events if url_lo <= d <= url_hi]
        if not in_class:
            raise RenderError(f"class {name!r} [{lo}, {hi}) holds no event of the sample")
        if sorted(selected) != sorted(in_class):
            raise RenderError(f"class {name!r}: the page's closed range [{url_lo}, {url_hi}] would select "
                              f"{len(selected)} events, the class [{lo}, {hi}) holds {len(in_class)}")
        out[name] = {"class": [lo, hi], "url": [url_lo, url_hi], "n_expected": len(in_class),
                     "d_events": [min(d for e, d in events if e in set(in_class)),
                                  max(d for e, d in events if e in set(in_class))]}
    return out


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else repr(float(x))


# ------------------------------------------------------------------------------------------------ browser --

_READY = """() => {
  const title = document.getElementById('title-xy')?.textContent || '';
  const drawn = (id) => {
    const el = document.getElementById(id);
    const inst = el && window.echarts && echarts.getInstanceByDom(el);
    return Boolean(el && !el.classList.contains('is-busy') && el.querySelector('canvas')
      && inst && (inst.getOption().series || []).length > 0);
  };
  const events = (document.getElementById('stat-events')?.textContent || '').replace(/[^0-9]/g, '');
  return title.startsWith('D–Y′') && drawn('plot-xy') && drawn('plot-xz') && events.length > 0;
}"""

_READBACK = """() => ({
  title_xy: document.getElementById('title-xy')?.textContent.trim(),
  title_xz: document.getElementById('title-xz')?.textContent.trim(),
  tag_xy: document.getElementById('tag-xy')?.textContent.trim(),
  events: document.getElementById('stat-events')?.textContent.trim(),
  d_num: [document.getElementById('d-num-lo')?.value, document.getElementById('d-num-hi')?.value],
  theme: document.documentElement.dataset.theme || null,
  hash: window.location.hash,
})"""


_PLOT_BOXES = """(panels) => panels.map((p) => {
  const r = document.getElementById(`plot-${p}`).getBoundingClientRect();
  return [r.width, r.height];
})"""

_FIT_CARDS = """(panels) => panels.forEach((p) => {
  document.querySelector(`.card[data-panel="${p}"]`).style.alignSelf = 'start';
})"""


def _fit_cards(page) -> None:
    """Let each card end below its own plot instead of stretching to its grid row's taller neighbour.

    The 2x2 grid stretches a card to its row: the XZ card shares a row with the energy card and would otherwise be
    screenshotted with ~1000 px of empty card below the plot. The plots have a fixed CSS height, so only the
    card's box changes; that is checked, and the run stops if a plot moved by more than half a pixel.
    """
    before = page.evaluate(_PLOT_BOXES, list(PANELS))
    page.evaluate(_FIT_CARDS, list(PANELS))
    page.wait_for_timeout(300)
    after = page.evaluate(_PLOT_BOXES, list(PANELS))
    if any(abs(a - b) > 0.5 for pa, pb in zip(after, before) for a, b in zip(pa, pb)):
        raise RenderError(f"fitting the cards to their content resized a plot: {before} -> {after}")


def _wait_ready(page, timeout_s: float, settle_ms: int) -> None:
    page.wait_for_function(_READY, timeout=timeout_s * 1000)
    with contextlib.suppress(Exception):
        page.wait_for_load_state("networkidle", timeout=timeout_s * 1000)
    page.wait_for_timeout(settle_ms)
    page.wait_for_function(_READY, timeout=timeout_s * 1000)


def _export(page, panel: str, label: str, path: Path) -> None:
    page.locator(f'button.mini[data-export="{panel}"]').click()
    page.wait_for_selector(".menu")
    with page.expect_download(timeout=60_000) as download:
        page.click(f".menu-item:has-text('{label}')")
    download.value.save_as(str(path))


def render_species(base: str, species: str, bounds: dict, out_dir: Path, *, timeout_s: float = 120.0,
                   settle_ms: int = 1500, chromium_args=()) -> dict:
    from playwright.sync_api import sync_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    result = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=list(chromium_args))
        try:
            for name, b in bounds.items():
                context = browser.new_context(color_scheme="light", device_scale_factor=SCALE, viewport=VIEWPORT,
                                              accept_downloads=True)
                page = context.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                url = (f"{base}/#table_name={BASELINE}&frame=canonical"
                       f"&d_min={_num(b['url'][0])}&d_max={_num(b['url'][1])}")
                page.goto(url)
                _wait_ready(page, timeout_s, settle_ms)
                back = page.evaluate(_READBACK)
                shown = [float(v) if v not in (None, "") else math.nan for v in back["d_num"]]
                n_shown = int(re.sub(r"[^0-9]", "", back["events"]))
                problems = []
                if back["theme"] != "light":
                    problems.append(f"theme is {back['theme']!r}, not light")
                if not all(abs(s - u) <= D_STEP / 2 for s, u in zip(shown, b["url"])):
                    problems.append(f"the page shows D {back['d_num']}, the link asked for {b['url']} "
                                    "(a bound outside the data resets both)")
                if n_shown != b["n_expected"]:
                    problems.append(f"the page selects {n_shown} events, the sample holds {b['n_expected']} "
                                    f"in [{b['url'][0]}, {b['url'][1]}]")
                if errors:
                    problems.append(f"page errors: {errors}")
                if problems:
                    raise RenderError(f"{species}/{name}: " + "; ".join(problems))
                files = {}
                _fit_cards(page)
                for panel in PANELS:
                    shot = out_dir / f"f2_{species}_{name}_{panel}.png"
                    page.locator(f'.card[data-panel="{panel}"]').screenshot(path=str(shot))
                    files[f"{panel}_screenshot"] = shot.name
                for panel in PANELS:
                    for fmt, label in EXPORTS.items():
                        path = out_dir / f"f2_{species}_{name}_{panel}_export.{fmt}"
                        _export(page, panel, label, path)
                        files[f"{panel}_export_{fmt}"] = path.name
                if errors:
                    raise RenderError(f"{species}/{name}: page errors while exporting: {errors}")
                result[name] = {"url": url, "class_d": b["class"], "d_requested": b["url"],
                                "d_shown": back["d_num"],
                                "d_of_events": b["d_events"], "events_shown": n_shown,
                                "title_xy": back["title_xy"], "title_xz": back["title_xz"],
                                "tag_xy": back["tag_xy"], "files": files}
                context.close()
        finally:
            browser.close()
    return result


# ---------------------------------------------------------------------------------------------------- run --

def render(samples: dict[str, Path], out: Path, *, classes=DEFAULT_CLASSES, scratch: Path = DEFAULT_SCRATCH,
           keep_scratch: bool = False, memory_gb: float = 4.0, ingest_timeout_s: float = 900.0,
           timeout_s: float = 120.0, settle_ms: int = 1500, chromium_args=()) -> dict:
    """Render every species; returns {species: summary}. Raises :class:`RenderError` on any mismatch."""
    out, scratch = Path(out), Path(scratch)
    summaries = {}
    for species, sample in samples.items():
        sample = Path(sample).resolve()
        if not sample.is_file():
            raise RenderError(f"{species}: no sample at {sample}")
        events = sample_events(sample)
        bounds = page_bounds(dict(classes), events)
        data_dir = own_scratch(scratch / species)
        with scratch_server(sample, data_dir, memory_gb=memory_gb, ingest_timeout_s=ingest_timeout_s) as (base, rec):
            shots = render_species(base, species, bounds, out / species, timeout_s=timeout_s, settle_ms=settle_ms,
                                   chromium_args=chromium_args)
        summary = {"species": species, "sample": str(sample),
                   "sample_sha256": hashlib.sha256(sample.read_bytes()).hexdigest(),
                   "sample_events": len(events), "experiment": BASELINE,
                   "experiment_d_range": (rec.get("bounds") or {}).get("d"),
                   "experiment_schema": rec.get("schema"), "experiment_events": rec.get("n_events"),
                   "viewport": VIEWPORT, "device_scale_factor": SCALE, "color_scheme": "light",
                   "classes": shots}
        (out / species / f"f2_{species}.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
        summaries[species] = summary
        if not keep_scratch:
            remove_scratch(data_dir)
    return summaries


def _parse_sample(text: str) -> tuple[str, Path]:
    species, sep, path = text.partition("=")
    if not sep or not species or not path:
        raise argparse.ArgumentTypeError(f"--sample takes SPECIES=PATH, got {text!r}")
    return species, Path(path)


def _parse_class(text: str) -> tuple[str, tuple[float, float]]:
    try:
        name, lo, hi = text.split(":")
        return name, (float(lo), float(hi))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"a class is name:lo:hi, got {text!r}") from exc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sample", type=_parse_sample, action="append", required=True, help="SPECIES=PATH (repeatable)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--classes", type=_parse_class, nargs="+", default=None,
                    help="name:lo:hi half-open D bins in mm (default far:900:1100 close:0:80)")
    ap.add_argument("--scratch", type=Path, default=DEFAULT_SCRATCH)
    ap.add_argument("--keep-scratch", action="store_true")
    ap.add_argument("--memory-gb", type=float, default=4.0, help="the scratch server's DuckDB memory")
    ap.add_argument("--ingest-timeout", type=float, default=900.0)
    a = ap.parse_args(argv)
    classes = dict(a.classes) if a.classes else DEFAULT_CLASSES
    try:
        res = render(dict(a.sample), a.out, classes=classes, scratch=a.scratch, keep_scratch=a.keep_scratch,
                     memory_gb=a.memory_gb, ingest_timeout_s=a.ingest_timeout)
    except RenderError as exc:
        print(f"render_dframe: {exc}", file=sys.stderr)
        return 1
    for species, s in res.items():
        for name, c in s["classes"].items():
            print(f"{species} {name}: {c['events_shown']} events, D {c['d_shown'][0]}–{c['d_shown'][1]} mm, "
                  f"{c['title_xy']!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
