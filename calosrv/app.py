"""FastAPI application factory.

Owns startup and shutdown: opening the database, reconciling it, seeding the
baseline experiment on a first boot, and mounting the static frontend.
"""

from __future__ import annotations

import hashlib
import logging
import re
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .admin.store import DefaultsStore
from .config import Settings, load_settings
from .db import bootstrap as bootstrap_mod
from .db.connection import get_database, reset_database
from .errors import ApiError, NotFoundError, ValidationError
from .text import typographic
from .ingest import jobs as jobs_mod
from .ingest import source_state
from .logging_setup import configure_logging, log_boot_banner
from .api import (
    routes_admin,
    routes_correlations,
    routes_distributions,
    routes_energy,
    routes_event,
    routes_features,
    routes_prediction,
    routes_primaries,
    routes_profiles,
    routes_resolution,
    routes_response,
    routes_selection_cells,
    routes_statistics,
    routes_window_axis,
    routes_experiments,
    routes_health,
    routes_ingest_logs,
    routes_performance,
    routes_projections,
    routes_upload,
    routes_voxels,
    routes_xgboost,
)

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"

#: Matches the asset URLs in index.html, so they can be given a version stamp.
_ASSET_URL = re.compile(r'(src|href)="(/static/[^"?]+)"')


def asset_fingerprint(directory: Path = STATIC_DIR) -> str:
    """A short hash over the static tree's paths, sizes and modification times.

    This is the fix for a genuinely nasty class of failure. The page and its
    scripts are separate downloads with independent cache lifetimes, so a
    browser can hold a *stale* script against *fresh* markup. When that happened
    here the cached script still expected the readout elements that the numeric
    inputs replaced, and threw

        TypeError: Cannot set properties of null (setting 'textContent')

    during module initialisation - before ECharts was configured or any data
    fetched, so the whole interface was dead with no visible cause. The stale
    stylesheet likewise lacked the rules for the new inputs and buttons, which
    is why they rendered as browser-default white boxes.

    Stamping every asset URL with a hash of the tree means the markup can only
    ever reference the scripts and styles it was built against: change any file
    and every URL changes with it, so there is no combination of caches that can
    produce a mismatched pair.
    """
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        stat = path.stat()
        digest.update(str(path.relative_to(directory)).encode())
        digest.update(str(stat.st_size).encode())
        digest.update(str(int(stat.st_mtime)).encode())
    return digest.hexdigest()[:12]


#: Relative ES module specifiers, e.g. ``from './state.js'`` or
#: ``import('./panels/energy.js')``. Anchored on the quote so a matching string
#: in a comment or a template literal is not rewritten.
_JS_IMPORT = re.compile(
    r"""(\bfrom\s*|\bimport\s*\(?\s*)(['"])(\.{1,2}/[^'"?]+?\.js)(['"])"""
)


class VersionedStaticFiles(StaticFiles):
    """Static files, with the module graph stamped and cached deliberately.

    Two things happen here, and the second is the one that actually closes the
    hole.

    **Caching.** A request carrying the ``v`` stamp is safe to keep forever: if
    the file changes the stamp changes, so the URL changes too. An unstamped
    request must revalidate, so a stale copy is never served silently.

    **Rewriting.** Only the entry points can be stamped by the markup; a module
    reached through ``import './state.js'`` is requested by the browser at a
    bare URL of its own. Stamping the entry point alone therefore leaves the
    rest of the graph on whatever each browser already had - which produced

        TypeError: state.isTouched is not a function

    when a page holding a fresh ``main.js`` imported a ``state.js`` cached
    before that method existed. Revalidation headers do not rescue it either,
    because an entry cached *before* those headers existed is still governed by
    the heuristic freshness it was stored under.

    So every relative specifier inside a served script is rewritten to carry the
    same stamp. The whole graph then hangs off one version: either every module
    is the new one, or the URL differs and the browser must fetch it.
    """

    def __init__(self, *args, fingerprint: str = "", **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.fingerprint = fingerprint

    async def get_response(self, path: str, scope):
        stamped = "v=" in scope.get("query_string", b"").decode()

        # Vendored libraries are skipped: they are large, they carry no relative
        # imports of ours, and rewriting a minified bundle risks more than it
        # gains.
        if self.fingerprint and path.endswith(".js") and "vendor" not in path:
            full = Path(self.directory) / path
            if full.is_file():
                source = full.read_text(encoding="utf-8")
                rewritten = _JS_IMPORT.sub(
                    rf"\1\2\3?v={self.fingerprint}\4", source
                )
                return Response(
                    rewritten,
                    media_type="text/javascript; charset=utf-8",
                    headers={
                        "Cache-Control": (
                            "public, max-age=31536000, immutable" if stamped
                            else "no-cache"
                        ),
                    },
                )

        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable" if stamped else "no-cache"
        )
        return response

#: Experiment name used for the automatically seeded demonstration dataset.
BASELINE_TABLE = source_state.BASELINE_TABLE


def seed_baseline(database, settings: Settings) -> None:
    """Populate the demonstration experiment on a first boot.

    Seeded from the full 1000 rows of ``hits_all_models_dummy.parquet`` through
    exactly the same pipeline as a real upload - no synthetic records are
    generated. That file holds two events, both well separated, so the spatial
    panels render correctly while the reconstructed-energy panel reports its
    two-event mean and width - flagged as one degree of freedom, and quoted with
    the standard errors that make the weakness of the estimate legible - while
    drawing the events themselves rather than a fitted curve.

    Section 3 of CLAUDE.md forbids fabricating inference outputs to fill a gap;
    showing the real, small dataset and saying exactly what it can and cannot
    support is the honest alternative.
    """
    if settings.seed_csv is None or not settings.seed_csv.is_file():
        log.warning(
            "No baseline seed CSV found; the database will start empty. "
            "Upload a dataset or run: python -m calosrv.ingest --input <csv> "
            "--table <name>"
        )
        return

    from .ingest.stream import StagedFile

    staged = StagedFile(
        path=settings.seed_csv,
        original_name=settings.seed_csv.name,
        size_bytes=settings.seed_csv.stat().st_size,
    )
    store = jobs_mod.get_job_store(database)
    log.info("Seeding baseline experiment from %s", settings.seed_csv)
    store.submit(
        table_name=BASELINE_TABLE,
        staged=staged,
        mode="create_new",
        display_name="Baseline (demonstration dataset)",
        # The seed file is either baked into the image or lives in the user's
        # repository. Deleting it after reading would be destructive.
        delete_source=False,
        origin=source_state.ORIGIN_SEED,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = app.state.settings
    database = get_database(settings)
    app.state.database = database

    log_boot_banner(settings)

    with database.write_lock() as con:
        ready = bootstrap_mod.bootstrap(con, settings)
        # A demonstration experiment left over from the retired v37 schema is
        # the application's own data: replace it rather than leave it failed.
        reseed = bootstrap_mod.retire_unsupported(con, BASELINE_TABLE, settings)
        empty = bootstrap_mod.is_empty(con) or reseed

    store = jobs_mod.get_job_store(database)
    # The model-run worker exists before any ingest can finish, so an aggregate
    # experiment that becomes ready is queued for its XGBoost analysis.
    from .modelruns import jobs as modelruns_jobs

    modelruns_jobs.get_model_runs(database)
    if empty:
        seed_baseline(database, settings)

    # Files dropped into the drop folder queue behind the seed and before any
    # warming. The scan only decides and submits - the ingests run on the job
    # worker - so the server is serving within moments whatever it finds.
    from .ingest import autoingest

    app.state.auto_ingest = autoingest.scan(database, settings, store)
    # A file that arrived moments before this boot - a dataset whose download
    # had just finished - waits out the settle window. Scan again for it then,
    # rather than leaving it for the next start.
    watch = autoingest.SettleWatch(
        database, settings, store,
        publish=lambda report: setattr(app.state, "auto_ingest", report),
    )
    app.state.settle_watch = watch
    watch.after(app.state.auto_ingest)

    # The XGBoost model analysis: pair every aggregate experiment with the
    # shipped models and queue the analyses that are missing or stale. Reads
    # the registry and hashes the model files; the analyses themselves run on
    # the model-run worker, so the server is serving at once.
    modelruns_jobs.boot(database)

    if not empty:
        # Warm the co-registered frames' full-range bundles for every ready
        # experiment - canonical first, then translated and local, one scan at
        # a time: cold, each costs seconds on the production table.
        # Background and best-effort. The admin panel's default experiment goes
        # first and its default model is the one warmed, so the view a new
        # session opens on is the one already paid for.
        from .query import warming

        defaults: DefaultsStore = app.state.defaults
        first = defaults.configured("default_dataset")
        model = defaults.configured("default_model") or "segmentation"
        records = sorted((r for r in ready if r.is_ready), key=lambda r: r.table_name != first)
        # The application's own demonstration experiment is rebuilt when an
        # earlier release derived it; a user's experiment never is.
        baseline = next((r for r in records if r.table_name == BASELINE_TABLE), None)
        if baseline is not None and baseline.derived_status == "stale":
            log.info("Rebuilding %s: its derived tables are from an earlier release", BASELINE_TABLE)
            store.submit_rebuild(BASELINE_TABLE)
            records = [r for r in records if r is not baseline]
        warming.warm(database, settings, records, model=model)

    try:
        yield
    finally:
        watch.stop()
        modelruns_jobs.reset_model_runs()
        jobs_mod.reset_job_store()
        reset_database()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    configure_logging()

    # Starlette spools every upload larger than 1 MB into a temporary file in
    # TMPDIR before the route copies it to staging. On a host where /tmp is a
    # tmpfs that is RAM, so a 24 GB upload would fill memory; spool to the
    # data volume's staging directory instead (compose also sets TMPDIR).
    tempfile.tempdir = str(settings.staging_dir)
    log.info("Upload spooling directory: %s", tempfile.tempdir)

    app = FastAPI(
        title="Calorimeter Shower Reconstruction Diagnostic Server",
        version=__version__,
        description=(
            "Out-of-core diagnostic interface for calorimeter inference "
            "datasets. All spatial binning and statistical reduction runs "
            "server-side in DuckDB; the browser receives only pre-aggregated "
            "payloads."
        ),
        lifespan=lifespan,
    )
    app.state.settings = settings
    # The Admin Settings panel's defaults. Built here rather than in the
    # lifespan so every route can reach them however the app is driven.
    app.state.defaults = DefaultsStore(settings)

    # Payloads are base64 rasters and JSON arrays, both of which compress well.
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["*"],
        )

    @app.exception_handler(ApiError)
    async def api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_problem(),
            media_type="application/problem+json",
        )

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        # A parameter of the wrong type or a missing required one: the same
        # validation-error problem, naming the field, as every other refusal.
        first = (exc.errors() or [{}])[0]
        location = first.get("loc") or ()
        field = str(location[-1]) if location else None
        message = first.get("msg", "invalid value")
        given = first.get("input")
        detail = f"{field}: {message}" if field else message
        if given is not None and not isinstance(given, (dict, list)):
            detail += f"; got {given!r}"
        return await api_error_handler(request, ValidationError(typographic(detail + "."), field=field))

    for module in (
        routes_health,
        routes_experiments,
        routes_admin,
        routes_ingest_logs,
        routes_upload,
        routes_projections,
        routes_energy,
        routes_performance,
        routes_event,
        routes_window_axis,
        routes_response,
        routes_resolution,
        routes_profiles,
        routes_distributions,
        routes_correlations,
        routes_statistics,
        routes_primaries,
        routes_prediction,
        routes_features,
        routes_voxels,
        routes_selection_cells,
        routes_xgboost,
    ):
        app.include_router(module.router)

    if STATIC_DIR.is_dir():
        fingerprint = asset_fingerprint()
        app.mount(
            "/static",
            VersionedStaticFiles(directory=STATIC_DIR, fingerprint=fingerprint),
            name="static",
        )
        log.info("Static asset version: %s", fingerprint)

        def _page(filename: str) -> HTMLResponse:
            # Stamp every asset URL, and never let the page itself be cached:
            # a stale page would reference a stale stamp and defeat the whole
            # mechanism.
            path = STATIC_DIR / filename
            if not path.is_file():
                raise NotFoundError(f"{filename} is not part of this build.")
            html = path.read_text(encoding="utf-8")
            html = _ASSET_URL.sub(rf'\1="\2?v={fingerprint}"', html)
            return HTMLResponse(
                html, headers={"Cache-Control": "no-cache, must-revalidate"}
            )

        @app.get("/", include_in_schema=False)
        async def index() -> HTMLResponse:
            return _page("index.html")

        @app.get("/models", include_in_schema=False)
        async def models() -> HTMLResponse:
            # Page 2: network and XGBoost analysis, the feature explorer, the 3-D views.
            return _page("models.html")

        @app.get("/methodology", include_in_schema=False)
        async def methodology() -> HTMLResponse:
            # Page 3: the methodology of every panel, as one article.
            return _page("methodology.html")

    return app
