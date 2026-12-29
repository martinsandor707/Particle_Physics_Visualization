"""Reading the v3 tables: manifests, schema checks, and the readouts' lockstep stream of whole pairs.

A table is one dataset folder, ``v3_<species>_<readout>/``. Its manifest is the only list of its parts (a folder is
never globbed: a stale part can sit beside the listed ones). A table may also be one Parquet file,
``v3_<species>_<readout>.parquet``: the folder's parts joined byte for byte into one file (column chunks, row groups
and statistics as written; only the footer rebuilt), with no manifest. Then (:func:`read_single_file`):

- the columns and their types are checked against the v3 layout from the file's own footer;
- the readout and its widths come from the file name and :data:`schema.READOUTS`, with nothing to check them against
  but the data: a token must carry one value (``accum_attention``'s ``max_token_spread``, 0 expected);
- the row count comes from the footer, the event range from the row groups' ``event_number`` statistics, and the
  number of events is not known before the stream (the lockstep checks below hold row for row either way);
- ``--verify-sha256`` records the file's SHA-256, with nothing to verify it against.

A folder is used when both exist. The three readouts of a species hold the same rows in the same order and differ
only in their network columns, so they are streamed together, row for row:

- each table is read as one ordered stream: its parts in manifest order, each part's row groups in file order
  (``pyarrow.parquet.ParquetFile.iter_batches``, ordered by construction; only the requested columns are read);
- the streams advance in lockstep, ``batch_rows`` rows at a time; every chunk checks that ``event_number``,
  ``particle_origin`` and ``cellID`` agree row for row across the readouts, and stops with :class:`MisalignedReadouts`
  where they do not; the parts of two readouts need not split at the same rows;
- a pair cut by a chunk boundary is carried into the next chunk, so every chunk handed on holds whole pairs;
- the order the accumulators rely on is checked on every chunk: ``event_number`` non-decreasing over the whole stream
  and, within an event, the 'A' rows before the 'B' rows; ``particle_origin`` must be 'A' or 'B'; no column may hold
  a null.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Sequence

import numpy as np

from . import schema

#: Columns every readout's stream carries, to check the rows are the same rows.
KEY_COLUMNS = ("event_number", "particle_origin", "cellID")


def positive_int(text: str) -> int:
    """argparse type of ``--threads``: an integer of at least 1 (0 would read as "no cap", a negative as a crash)."""
    import argparse

    try:
        n = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {text!r}") from None
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {n}")
    return n


def cap_threads(threads: int) -> None:
    """Hold the process to ``threads``: Arrow's CPU pool and DuckDB's default connection.

    ``import duckdb`` opens DuckDB's default connection with one worker per core: 223 idle threads on a 224-core
    server. Nothing here queries it, but capping it keeps the process's thread count to what ``--threads`` says.
    """
    import duckdb
    import pyarrow

    pyarrow.set_cpu_count(int(threads))
    default = duckdb.default_connection
    (default() if callable(default) else default).execute(f"SET threads = {int(threads)}")


class SourceError(RuntimeError):
    """A table that cannot be read as the v3 layout describes it."""


class MisalignedReadouts(SourceError):
    """Two readouts of one species whose rows differ."""


# ----------------------------------------------------------------------------------------------- manifests --

@dataclass(frozen=True)
class Part:
    file: str
    path: Path
    rows: int
    event_min: int | None       # None: a single file whose row groups carry no statistics
    event_max: int | None
    sha256: str | None
    bytes: int | None


@dataclass(frozen=True)
class Table:
    """One dataset folder and its manifest."""

    species: str
    readout: str
    path: Path
    manifest: dict
    parts: tuple[Part, ...]
    widths: tuple[int, ...]

    #: SHA-256 digests computed by :func:`verify_sha256` where there was none to verify against (single files).
    computed_sha256: dict = field(default_factory=dict, compare=False)

    @property
    def single_file(self) -> bool:
        return self.manifest.get("layout") == SINGLE_FILE

    @property
    def rows(self) -> int:
        return int(self.manifest["rows"])

    @property
    def events(self) -> int | None:
        """The number of events (pairs); None for a single file, where it is known only after the stream."""
        e = self.manifest.get("events")
        return None if e is None else int(e)

    @property
    def event_range(self) -> tuple[int, int] | None:
        """The first and last event number; None when a single file's row groups carry no statistics."""
        if any(p.event_min is None or p.event_max is None for p in self.parts):
            return None
        return min(p.event_min for p in self.parts), max(p.event_max for p in self.parts)

    def provenance(self) -> dict:
        m = self.manifest
        er = self.event_range
        return {"path": str(self.path), "layout": m.get("layout", "folder"), "tool": m.get("tool"),
                "created": m.get("created"), "synthetic": bool(m.get("synthetic", False)), "rows": self.rows,
                "events": self.events, "event_range": None if er is None else list(er), "widths": list(self.widths),
                "widths_from": m.get("widths_from", "manifest"),
                "parts": [{"file": p.file, "rows": p.rows, "event_min": p.event_min, "event_max": p.event_max,
                           "bytes": p.bytes, "sha256": p.sha256,
                           "sha256_computed": self.computed_sha256.get(p.file)} for p in self.parts],
                "manifest_checks": m.get("checks", {}),
                "file_metadata": m.get("file_metadata", {})}


#: ``Table.manifest["layout"]`` of a table read from one Parquet file.
SINGLE_FILE = "single_file"


def read_table(root: Path | str, species: str, readout: str) -> Table:
    """The table ``<root>/v3_<species>_<readout>``: a dataset folder's manifest read and checked against the v3
    layout, or, where there is no folder, the single file ``v3_<species>_<readout>.parquet`` (:func:`read_single_file`).
    """
    path = Path(root) / schema.table_dir_name(species, readout)
    single = Path(root) / (schema.table_dir_name(species, readout) + ".parquet")
    if not path.is_dir() and single.is_file():
        return read_single_file(single, species, readout)
    mpath = path / schema.MANIFEST_NAME
    if not mpath.is_file():
        raise SourceError(f"{path}: no {schema.MANIFEST_NAME}" + ("" if path.is_dir() else
                                                                  f" (and no single file {single.name})"))
    try:
        m = json.loads(mpath.read_text())
    except json.JSONDecodeError as exc:
        raise SourceError(f"{mpath}: not JSON ({exc})") from None
    where = f"{path.name}/{schema.MANIFEST_NAME}"
    if m.get("schema") != schema.SCHEMA_NAME or m.get("schema_version") != schema.SCHEMA_VERSION:
        raise SourceError(f"{where}: schema {m.get('schema')!r} v{m.get('schema_version')!r}, expected "
                          f"{schema.SCHEMA_NAME!r} v{schema.SCHEMA_VERSION}")
    names = [c["name"] if isinstance(c, dict) else c for c in m.get("columns", [])]
    if names != list(schema.COLUMNS):
        missing = sorted(set(schema.COLUMNS) - set(names))
        extra = sorted(set(names) - set(schema.COLUMNS))
        raise SourceError(f"{where}: columns differ from the v3 layout (missing {missing}, extra {extra}, "
                          f"or another order)")
    ro = m.get("readout") or {}
    if str(ro.get("name")) != readout:
        raise SourceError(f"{where}: readout {ro.get('name')!r}, expected {readout!r} from the folder name")
    widths = tuple(int(w) for w in ro.get("layers_per_channel", ()))
    if widths != schema.READOUTS[readout]:
        raise SourceError(f"{where}: layers_per_channel {list(widths)} differ from {readout}'s "
                          f"{list(schema.READOUTS[readout])}")
    parts = []
    for p in m.get("parts", []):
        f = path / p["file"]
        if Path(p["file"]).name != p["file"]:
            raise SourceError(f"{where}: part {p['file']!r} is not a file name in the folder")
        if not f.is_file():
            raise SourceError(f"{where}: part {p['file']} is listed but missing")
        parts.append(Part(file=p["file"], path=f, rows=int(p["rows"]), event_min=int(p["event_min"]),
                          event_max=int(p["event_max"]), sha256=p.get("sha256"), bytes=p.get("bytes")))
    if not parts:
        raise SourceError(f"{where}: no parts")
    if sum(p.rows for p in parts) != int(m["rows"]):
        raise SourceError(f"{where}: the parts' rows sum to {sum(p.rows for p in parts)}, the manifest says "
                          f"{m['rows']}")
    for a, b in zip(parts, parts[1:]):
        if not a.event_max < b.event_min:
            raise SourceError(f"{where}: parts {a.file} and {b.file} overlap or are out of order "
                              f"({a.event_max} >= {b.event_min}); parts must hold whole pairs in event order")
    return Table(species=species, readout=readout, path=path, manifest=m, parts=tuple(parts), widths=widths)


def _text(v: bytes, limit: int = 4000) -> str:
    t = v.decode("utf-8", errors="replace")
    return t if len(t) <= limit else t[:limit] + f"… ({len(t)} characters)"


def read_single_file(path: Path | str, species: str, readout: str) -> Table:
    """A table held in one Parquet file (the parts joined, no manifest): its footer checked against the v3 layout."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    path = Path(path)
    if readout not in schema.READOUTS:
        raise SourceError(f"{path.name}: unknown readout {readout!r}")
    try:
        pf = pq.ParquetFile(path)
    except Exception as exc:  # noqa: BLE001  (pyarrow raises several types for a file it cannot read)
        raise SourceError(f"{path}: not a readable Parquet file ({type(exc).__name__}: {exc})") from None
    md = pf.metadata
    names = list(pf.schema_arrow.names)
    if names != list(schema.COLUMNS):
        missing = sorted(set(schema.COLUMNS) - set(names))
        extra = sorted(set(names) - set(schema.COLUMNS))
        raise SourceError(f"{path.name}: columns differ from the v3 layout (missing {missing}, extra {extra}, "
                          f"or another order)")
    col = names.index("event_number")
    if not pa.types.is_integer(pf.schema_arrow.field("event_number").type):
        raise SourceError(f"{path.name}: event_number is {pf.schema_arrow.field('event_number').type}, not an integer")
    emin = emax = None
    for i in range(md.num_row_groups):
        st = md.row_group(i).column(col).statistics
        if st is None or not st.has_min_max:
            emin = emax = None
            break
        emin = int(st.min) if emin is None else min(emin, int(st.min))
        emax = int(st.max) if emax is None else max(emax, int(st.max))
    kv = {k.decode("utf-8", errors="replace"): _text(v) for k, v in (md.metadata or {}).items()
          if k != b"ARROW:schema"}
    manifest = {"layout": SINGLE_FILE, "schema": schema.SCHEMA_NAME, "schema_version": schema.SCHEMA_VERSION,
                "columns": list(schema.COLUMNS), "readout": {"name": readout,
                                                            "layers_per_channel": list(schema.READOUTS[readout])},
                "widths_from": "file name (schema.READOUTS); checked by the tokens' spread",
                "rows": int(md.num_rows), "events": None, "row_groups": int(md.num_row_groups),
                "tool": f"single Parquet file, no manifest (created_by {md.created_by!r})", "created": None,
                "file_metadata": kv}
    part = Part(file=path.name, path=path, rows=int(md.num_rows), event_min=emin, event_max=emax, sha256=None,
                bytes=path.stat().st_size)
    return Table(species=species, readout=readout, path=path, manifest=manifest, parts=(part,),
                 widths=tuple(schema.READOUTS[readout]))


def check_files(table: Table) -> None:
    """Every part's Parquet footer: the row count the manifest gives and the v3 columns with their types."""
    import pyarrow.parquet as pq

    for p in table.parts:
        md = pq.ParquetFile(p.path)
        if md.metadata.num_rows != p.rows:
            raise SourceError(f"{table.path.name}/{p.file}: {md.metadata.num_rows} rows, manifest says {p.rows}")
        sch = md.schema_arrow
        names = list(sch.names)
        if names != list(schema.COLUMNS):
            raise SourceError(f"{table.path.name}/{p.file}: columns differ from the v3 layout")
        for f in sch:
            want = schema.arrow_type(f.name)
            got = str(f.type)
            if got.startswith("dictionary<values=string") or got == "large_string":
                got = "string"
            if got != want:
                raise SourceError(f"{table.path.name}/{p.file}: column {f.name} is {got}, expected {want}")


def verify_sha256(table: Table) -> None:
    """Every part's SHA-256 against the manifest (reads every byte: opt-in); a single file's is recorded."""
    import hashlib

    for p in table.parts:
        if not p.sha256 and not table.single_file:
            raise SourceError(f"{table.path.name}/{p.file}: the manifest gives no sha256")
        h = hashlib.sha256()
        with open(p.path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 24), b""):
                h.update(block)
        if table.single_file:
            table.computed_sha256[p.file] = h.hexdigest()
        elif h.hexdigest() != p.sha256:
            raise SourceError(f"{table.path.name}/{p.file}: sha256 differs from the manifest")


def check_species(tables: dict[str, Table]) -> None:
    """The readouts of one species must describe the same rows: rows, events and event range agree.

    Each is compared among the tables that know it: a single file's events, and its range where its row groups carry
    no statistics, are known only after the stream (which compares every row's keys), so it sits those out while the
    others are still held to one another.
    """
    for what in ("rows", "events", "event_range"):
        known = [(t, getattr(t, what)) for t in tables.values() if getattr(t, what) is not None]
        for t, v in known[1:]:
            ref, want = known[0]
            if v != want:
                raise MisalignedReadouts(f"{t.path.name} and {ref.path.name} differ in "
                                         f"{what.replace('_', ' ')}: {v} != {want}")


# ------------------------------------------------------------------------------------------------- streams --

def _to_numpy(batch, columns: Sequence[str]) -> dict[str, np.ndarray]:
    import pyarrow.compute as pc

    out = {}
    for name in columns:
        col = batch.column(name)
        if col.null_count:
            raise SourceError(f"column {name} holds {col.null_count} nulls")
        if name == "particle_origin":
            is_a = pc.equal(col, "A").to_numpy(zero_copy_only=False)
            is_b = pc.equal(col, "B").to_numpy(zero_copy_only=False)
            if not np.all(is_a | is_b):
                bad = col.filter(pc.invert(pc.or_(pc.equal(col, "A"), pc.equal(col, "B"))))
                raise SourceError(f"particle_origin other than 'A' or 'B' in {len(bad)} rows, e.g. {bad[0]!s}")
            out["is_b"] = is_b
        else:
            out[name] = col.to_numpy(zero_copy_only=False)
    return out


class TableStream:
    """One table's rows in order, as numpy arrays; ``take(n)`` returns the next ``n`` rows (fewer at the end).

    ``particle_origin`` is returned as the boolean array ``is_b``.
    """

    def __init__(self, table: Table, columns: Sequence[str], read_rows: int = 1 << 20):
        self.table = table
        self.columns = tuple(dict.fromkeys(columns))
        self._read_rows = int(read_rows)
        self._iter = self._batches()
        self._buf: list[dict[str, np.ndarray]] = []
        self._buf_rows = 0
        self.exhausted = False
        self.rows_read = 0

    def _batches(self):
        import pyarrow.parquet as pq

        for part in self.table.parts:
            pf = pq.ParquetFile(part.path)
            for b in pf.iter_batches(batch_size=self._read_rows, columns=list(self.columns), use_threads=True):
                yield _to_numpy(b, self.columns)

    def take(self, n: int) -> dict[str, np.ndarray]:
        while self._buf_rows < n and not self.exhausted:
            try:
                d = next(self._iter)
            except StopIteration:
                self.exhausted = True
                break
            rows = len(next(iter(d.values())))
            if rows:
                self._buf.append(d)
                self._buf_rows += rows
        if not self._buf:
            return {k: np.empty(0) for k in self._names()}
        cat = {k: np.concatenate([d[k] for d in self._buf]) if len(self._buf) > 1 else self._buf[0][k]
               for k in self._buf[0]}
        total = self._buf_rows
        if total > n:
            out = {k: v[:n] for k, v in cat.items()}
            rest = {k: v[n:] for k, v in cat.items()}
            self._buf, self._buf_rows = [rest], total - n
        else:
            out = cat
            self._buf, self._buf_rows = [], 0
        got = len(next(iter(out.values())))
        self.rows_read += got
        return out

    def _names(self):
        return ["is_b" if c == "particle_origin" else c for c in self.columns]


def _rows(d: dict[str, np.ndarray]) -> int:
    return len(d["event_number"])


def _concat(a: dict[str, np.ndarray] | None, b: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    if a is None or _rows(a) == 0:
        return b
    if _rows(b) == 0:
        return a
    return {k: np.concatenate([a[k], b[k]]) for k in b}


def _check_keys(chunks: dict[str, dict[str, np.ndarray]], offset: int) -> None:
    names = list(chunks)
    ref = chunks[names[0]]
    for r in names[1:]:
        for key in ("event_number", "is_b", "cellID"):
            a, b = ref[key], chunks[r][key]
            if a.shape != b.shape or not np.array_equal(a, b):
                i = int(np.flatnonzero(a != b)[0]) if a.shape == b.shape else 0
                col = "particle_origin" if key == "is_b" else key
                raise MisalignedReadouts(
                    f"readouts {names[0]} and {r} differ at row {offset + i}: {col} {a[i]!r} != {b[i]!r}")


@dataclass
class StreamStats:
    rows: int = 0
    pairs: int = 0
    chunks: int = 0
    limited: bool = False
    readouts: tuple = field(default_factory=tuple)


def lockstep(tables: dict[str, Table], columns: dict[str, Sequence[str]], *, batch_rows: int = 2_000_000,
             limit_pairs: int | None = None, stats: StreamStats | None = None,
             read_rows: int = 1 << 20) -> Iterator[dict[str, dict[str, np.ndarray]]]:
    """Whole-pair chunks of the readouts' rows, row-aligned: ``{readout: {column: array}}``.

    ``columns[readout]`` lists the columns read from that readout's table; the key columns are always added. Chunks
    hold about ``batch_rows`` rows (more when one pair is longer). ``limit_pairs`` stops after that many pairs.
    """
    if batch_rows < 1:
        raise ValueError("batch_rows must be >= 1")
    streams = {r: TableStream(t, tuple(KEY_COLUMNS) + tuple(columns.get(r, ())), read_rows)
               for r, t in tables.items()}
    stats = stats if stats is not None else StreamStats()
    stats.readouts = tuple(tables)
    ref = next(iter(tables))
    carry: dict[str, dict[str, np.ndarray]] | None = None
    last_event = None
    offset = 0                      # rows handed on or carried, for error messages
    pairs_done = 0
    while True:
        new = {r: s.take(batch_rows) for r, s in streams.items()}
        lens = {r: _rows(d) for r, d in new.items()}
        if len(set(lens.values())) != 1:
            raise MisalignedReadouts(f"the readouts end at different rows: {lens} rows after row {offset}")
        n_new = lens[ref]
        if n_new:
            _check_keys(new, offset + (_rows(carry[ref]) if carry else 0))
        end = n_new < batch_rows
        chunk = {r: _concat(carry[r] if carry else None, new[r]) for r in new}
        n = _rows(chunk[ref])
        if n == 0:
            break
        ev = chunk[ref]["event_number"]
        is_b = chunk[ref]["is_b"]
        if np.any(ev[1:] < ev[:-1]) or (last_event is not None and ev[0] <= last_event):
            raise SourceError(f"{tables[ref].path.name}: event_number decreases near row {offset}; the table must "
                              "be sorted by (event_number, particle_origin, z, cellID)")
        same = ev[1:] == ev[:-1]
        if np.any(same & is_b[:-1] & ~is_b[1:]):
            raise SourceError(f"{tables[ref].path.name}: a 'B' row precedes an 'A' row of its event near row "
                              f"{offset}")
        if end:
            cut = n
        else:
            cut = int(np.searchsorted(ev, ev[-1], side="left"))
            if cut == 0:            # one pair longer than the chunk: keep reading
                carry = chunk
                continue
        starts = np.flatnonzero(np.r_[True, ev[1:cut] != ev[:cut - 1]])
        if limit_pairs is not None and pairs_done + starts.size >= limit_pairs:
            keep = limit_pairs - pairs_done
            if keep < starts.size:
                cut = int(starts[keep])
            stats.limited = True
            end = True
            starts = starts[:keep]
        out = {r: {k: v[:cut] for k, v in chunk[r].items()} for r in chunk}
        pairs_done += starts.size
        stats.rows += cut
        stats.pairs = pairs_done
        stats.chunks += 1
        last_event = int(ev[cut - 1])
        if cut:
            yield out
        if end:
            break
        carry = {r: {k: v[cut:] for k, v in chunk[r].items()} for r in chunk}
        offset += cut
