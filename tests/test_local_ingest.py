"""Path confinement for server-side ingestion.

An endpoint that opens a server-side path by name is a file-disclosure
primitive unless it is constrained, so the containment check gets its own tests
rather than being covered incidentally.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from calosrv.config import load_settings
from calosrv.errors import IngestError, NotFoundError, ValidationError
from calosrv.ingest import dataset_folder, local

from test_dataset_folder import copy_fixture


@pytest.fixture
def rooted(tmp_path, monkeypatch):
    """A settings object whose ingest root is a temporary directory."""
    root = tmp_path / "host"
    (root / "nested").mkdir(parents=True)
    (root / "good.csv").write_text("a,b\n1,2\n")
    (root / "nested" / "deep.csv").write_text("a,b\n1,2\n")
    (root / "notes.md").write_text("not a dataset")

    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.csv"
    secret.write_text("classified\n")

    monkeypatch.setenv("CALOSRV_LOCAL_INGEST_DIR", str(root))
    monkeypatch.setenv("CALOSRV_DATA_DIR", str(tmp_path / "data"))
    settings = load_settings()
    return settings, root, secret


def test_file_inside_the_root_resolves(rooted):
    settings, root, _ = rooted
    assert local.resolve_local_path(settings, str(root / "good.csv")) == root / "good.csv"


def test_relative_paths_resolve_against_the_root(rooted):
    settings, root, _ = rooted
    assert local.resolve_local_path(settings, "nested/deep.csv") == root / "nested" / "deep.csv"


def test_absolute_path_outside_the_root_is_refused(rooted):
    settings, _, secret = rooted
    with pytest.raises(ValidationError):
        local.resolve_local_path(settings, str(secret))


def test_dot_dot_traversal_is_refused(rooted):
    """``..`` must be collapsed before the containment check, not after."""
    settings, _, _ = rooted
    with pytest.raises(ValidationError):
        local.resolve_local_path(settings, "../outside/secret.csv")
    with pytest.raises(ValidationError):
        local.resolve_local_path(settings, "nested/../../outside/secret.csv")


def test_symlink_escape_is_refused(rooted):
    """Resolution must follow symlinks, or a link defeats the whole check."""
    settings, root, secret = rooted
    link = root / "link.csv"
    try:
        link.symlink_to(secret)
    except OSError:  # pragma: no cover - unprivileged Windows
        pytest.skip("symlinks unavailable")
    with pytest.raises(ValidationError):
        local.resolve_local_path(settings, str(link))


def test_missing_file_is_a_clear_404(rooted):
    settings, _, _ = rooted
    with pytest.raises(NotFoundError):
        local.resolve_local_path(settings, "absent.csv")


def test_non_csv_is_refused(rooted):
    settings, _, _ = rooted
    with pytest.raises(IngestError):
        local.resolve_local_path(settings, "notes.md")


def test_a_parquet_file_resolves_and_is_listed_as_one(rooted):
    settings, root, _ = rooted
    (root / "run7.parquet").write_bytes(b"PAR1" + b"\0" * 8 + b"PAR1")
    assert local.resolve_local_path(settings, "run7.parquet") == root / "run7.parquet"
    listed = {entry["relative"]: entry["format"] for entry in local.list_local_files(settings)}
    assert listed["run7.parquet"] == "parquet"
    assert listed["good.csv"] == "csv"


def test_directory_is_refused(rooted):
    settings, _, _ = rooted
    with pytest.raises(ValidationError, match="is a folder without _manifest.json"):
        local.resolve_local_path(settings, "nested")


def test_a_dataset_folder_resolves_by_path_and_is_listed_once(rooted):
    settings, root, _ = rooted
    folder = copy_fixture(root / "packed" / "pion_10x")
    shutil.copyfile(folder / "part-00000.parquet", folder / "part-00009.parquet")  # unlisted
    assert local.resolve_local_path(settings, "packed/pion_10x") == folder
    listed = local.list_local_files(settings)
    inside = [e for e in listed if e["relative"].startswith("packed/pion_10x")]
    total = dataset_folder.read(folder).total_bytes
    assert len(inside) == 1, "a folder is one entry; its parts, listed or not, are not entries"
    assert {k: inside[0][k] for k in ("path", "relative", "size_bytes", "format", "parts")} == {
        "path": str(folder), "relative": "packed/pion_10x/", "size_bytes": total,
        "format": "dataset", "parts": 2}
    assert "problem" not in inside[0]
    (folder / "part-00001.parquet").unlink()
    (entry,) = [e for e in local.list_local_files(settings) if e["format"] == "dataset"]
    assert entry["problem"] == "The dataset folder is incomplete: 1 of 2 parts present."
    hidden = copy_fixture(root / ".cache" / "hidden_fold")
    assert all(not e["relative"].startswith(".cache") for e in local.list_local_files(settings))
    assert hidden.is_dir()


def test_listing_hides_vendor_directories(rooted):
    """A repository checkout is full of CSVs nobody wants to ingest."""
    settings, root, _ = rooted
    noise = root / ".venv" / "lib" / "site-packages"
    noise.mkdir(parents=True)
    (noise / "fixture.csv").write_text("x\n1\n")
    (root / "__pycache__").mkdir()
    (root / "__pycache__" / "cached.csv").write_text("x\n1\n")

    listed = {entry["relative"] for entry in local.list_local_files(settings)}
    assert "good.csv" in listed
    assert "nested/deep.csv" in listed
    assert not any("site-packages" in name or "__pycache__" in name for name in listed)


def test_the_listing_keeps_the_newest_files_when_it_truncates(rooted):
    """The limit applies after sorting, so a long listing keeps the latest files."""
    settings, root, _ = rooted
    for age, name in enumerate(["newest.csv", "middle.csv", "oldest.csv"]):
        path = root / name
        path.write_text("a,b\n1,2\n")
        stamp = 2_000_000_000 - age * 1000
        os.utime(path, (stamp, stamp))
    listed = [entry["relative"] for entry in local.list_local_files(settings, limit=2)]
    assert listed == ["newest.csv", "middle.csv"]


def test_disabled_when_no_root_is_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("CALOSRV_LOCAL_INGEST_DIR", str(tmp_path / "does-not-exist"))
    monkeypatch.setenv("CALOSRV_DATA_DIR", str(tmp_path / "data"))
    settings = load_settings()
    assert settings.local_ingest_dir is None
    assert local.list_local_files(settings) == []
    with pytest.raises(ValidationError):
        local.resolve_local_path(settings, "anything.csv")


def test_the_containment_rule_is_one_function(tmp_path):
    root = (tmp_path / "root").resolve()
    (root / "a").mkdir(parents=True)
    assert local.is_inside(root, root) and local.is_inside(root, root / "a" / "f.csv")
    assert not local.is_inside(root, tmp_path.resolve())
    assert not local.is_inside(root, (tmp_path / "root2" / "f.csv").resolve())


def test_the_container_defaults_are_the_scoped_mounts(monkeypatch, tmp_path):
    """compose mounts ./ingest at /app/ingest and ./xgboost_models at /app/xgboost_models."""
    from pathlib import Path

    from calosrv import config

    assert config.CONTAINER_MODEL_DIR == Path("/app/xgboost_models")
    assert config.Settings.__dataclass_fields__["model_dir"].default == Path("/app/xgboost_models")
    monkeypatch.setenv("CALOSRV_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("CALOSRV_LOCAL_INGEST_DIR", raising=False)
    seen = []
    real_is_dir = Path.is_dir

    def is_dir(self):
        seen.append(str(self))
        return real_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", is_dir)
    config.load_settings()
    assert "/app/ingest" in seen and "/app/host" not in seen
    monkeypatch.setenv("CALOSRV_LOCAL_INGEST_DIR", str(tmp_path))
    assert config.load_settings().local_ingest_dir == tmp_path.resolve()
