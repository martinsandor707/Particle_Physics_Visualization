# Drop folder for automatic ingest

Every CSV or Parquet file placed directly in this folder, and every dataset
folder (below), becomes an experiment the next time the server starts, or when **Scan now** is pressed in the
**Admin Settings** panel. The dashboard's container reads it through a
read-only mount at `/app/ingest` (`CALOSRV_AUTO_INGEST_DIR` in
`docker-compose.yml`), so the dashboard never modifies or deletes anything
here, and a Parquet file or dataset folder is **read in place**: the ingest never
copies it into its archive. The one writer is the `hf-sync` service, which `docker compose up`
runs before the dashboard: at every start it downloads this folder's files from
the Hugging Face dataset, and later it fetches only what changed there. It never
deletes a file and never touches this note.

- **Name.** The experiment is named after the file: `Production-20k (v2).parquet`
  becomes `production_20k_v2`, and a name starting with a digit gets `exp_` in
  front. Choose the file name to choose the experiment name.
- **Long names.** A name over 48 characters keeps its first word and as many of
  its last words as fit, around a six-character fingerprint of the whole name,
  so files that differ only at the end stay apart:
  `electron_standalone_N100000_M0_20GeV_reg_balanced_aggr_s1_v3.parquet`
  becomes `electron_m0_20gev_reg_balanced_aggr_s1_v3_82c5d8`, and
  `electron_standalone_N100000_M0_20GeV_reg_balanced_s1_v3.parquet` becomes
  `electron_m0_20gev_reg_balanced_s1_v3_25e581`. A name of 48 characters or
  fewer is unchanged.
- **Schemas.** Three are recognised, from the file's content rather than its
  name: `hits_all_models` (two showers per event, v1 with 99 columns or v2 with
  69, the layout `tools/pack_hits.py` writes), `standalone_hits`
  v3 (21 columns, one shower per event, one row per cell) and `standalone_events`
  v3 (59 columns, the producer's event-level aggregate). An aggregate becomes an
  experiment with no hits, no lattice and no frames: the Physics page shows its
  response and distribution cards and the Models page its analysis. A file of
  any other schema is listed with the reason and left alone.
- **The four s1 aggregates are ingested from here.** The electron, muon, pion
  and proton files `<species>_standalone_N100000_M0_20GeV_reg_balanced_aggr_s1_v3.parquet`
  (59 columns each, ZSTD-3 Parquet) are `standalone_events` files, ingested like
  any other and named by the rule above (`electron_…_82c5d8`, `muon_…_0df210`,
  `pion_…_3f0dfc`, `proton_…_12ed5c`). The electron file omits the 249 events with
  a single hit.
- **Dataset folders (the 10× tables).** A two-shower table of 10⁹ hits and more
  is a sub-folder written by `tools/pack_hits.py`:

  ```
  ingest/pion_hits_10x/
      part-00000.parquet
      part-00001.parquet
      ...
      _manifest.json
  ```

  The folder is **one source and one experiment**, named after the folder by the
  rules above. The manifest lists the parts (each `part-NNNNN.parquet`, with its
  rows, event range, size and SHA-256, in increasing and disjoint event ranges)
  and is the only list: a part file it does not list is ignored, never globbed.
  The service checks the manifest (schema, part names, event ranges, row sums)
  and each part against it (present at its exact size, footer columns and types,
  rows, event range), then ingests all the parts together, with one derive and
  one verify, and re-ingests them atomically.
- **Copying a folder by hand: parts first, the manifest last.** The scan waits
  until the newest of the manifest and its listed parts is older than the settle
  time, and treats a folder with a part missing or short as **`incomplete`**
  ("incomplete: k of n parts present", reported and never queued). Copying the
  manifest last means no manifest ever stands in front of parts still arriving.
  Check the parts on the server against the manifest with
  `jq -r '.parts[] | "\(.sha256)  \(.file)"' _manifest.json | sha256sum -c -`
  (the README's [Copying a dataset folder to a server by
  hand](../README.md#copying-a-dataset-folder-to-a-server-by-hand) has the whole
  recipe, with `ssh`, `scp` or `tar` and no `rsync` or root). `hf-sync` does it in
  this order too: it swaps each folder's manifest in after its parts, and holds it
  back if a part failed.
- **What the scan reports for a folder.** `incomplete` (above); `not_dataset` for
  a sub-folder with no `_manifest.json`, which is left alone; a twin is
  recognised by the manifest's digest, so a copy of a folder under another name is
  not ingested twice. A folder found incomplete is not scanned again by itself:
  press **Scan now**, or restart. The scan **never deletes** a folder or a part.
- **Replacing a 1× file by its 10× folder.** A drop-folder file `<stem>.parquet`
  whose experiment is ready, and a complete, settled folder `<stem>/` of the same
  name beside it: the scan offers the folder as `changed`, and **Re-ingest** in
  Admin Settings loads it in place of the file.
- **Parquet.** Every dataset in the repository is ZSTD-3 Parquet. CSV is still
  accepted, and its columns must then come in the schema's exact order; a Parquet
  file may carry them in any order.
- **Downloaded, not in git.** The nine Parquet files are kept in the public
  Hugging Face dataset
  <https://huggingface.co/datasets/martinsandor707/particles_combined_all_models>,
  and the `hf-sync` service downloads them into this folder at every start (the
  README's Quick start; `HF_SYNC=0` turns it off, and downloads by hand still
  work). Any file you add stays on your computer: git ignores it, and nothing
  uploads it.
- **`.hf-sync/`.** A hidden folder the sync keeps here, one folder per synced
  repository, `<owner>__<name>/`: `stage/`, where every download is written and
  checked before it is swapped into place with one rename (so a file in this
  folder is never half-written, whatever stops the sync), and `last-sync.json`,
  its record of the last sync. An older `last-sync.json` directly in `.hf-sync/`
  is moved into the folder of the repository it names (when that repository is
  configured) and adopted without re-hashing. The scan ignores it. Deleting it is safe: the next start checks every file once against the
  dataset, by its content, and adopts those that match.
- **Nothing is replaced by itself.** A file whose experiment already exists, in
  any state, is skipped, and so is a file already ingested under another name
  (same file name and size). A file whose experiment is ready and whose content
  has changed since (the dataset was updated) is reported as changed, and is
  re-ingested only when you press **Re-ingest** in Admin Settings → Source
  files, which keeps the experiment served from its old data until the new data
  verify. A failed experiment is retried there with **Retry ingest**. To replace
  an experiment from scratch, use the Upload dataset section of Admin Settings
  and tick Replace.
- **Read in place, never copied.** A Parquet file or dataset folder here is not
  copied into the service's archive; its record points at it (the file's relative
  path, size and a sampled fingerprint). So it must stay where it is: if a file
  or a part is changed or removed after its ingest, the experiment keeps serving
  from its tables, Rebuild and Append are blocked, and Admin Settings says so
  until a **Re-ingest** reads the source again. A CSV is copied as before. At 10×
  this saves the archive copy, 101 to 134 GB per table.
- **Disk.** Before an ingest starts the service checks the free space on its data
  volume: for a Parquet source of S bytes, (2·S + min(T, S) + S if copied) ×
  `CALOSRV_SPACE_CHECK_MULTIPLIER`, T being the spill cap. A referenced 101 GB
  folder needs 303 GB free, a 134 GB one 402 GB.
- **Large files.** Hard-link rather than copy: `ln ~/datasets/run_2026_10.parquet
  run_2026_10.parquet` costs no disk (the two paths must be on one filesystem).
  A file modified in the last
  30 seconds is taken to be still copying; the server scans again by itself
  once it has been unchanged that long.
- **Skipped.** Hidden files, temporary names (`.part`, `.tmp`, …) and anything
  that is not `.csv`, `.parquet` or a dataset folder. A sub-folder without a
  manifest is reported as `not_dataset`, not ingested. A file that fails the schema
  check is listed in the panel with the reason, and left alone.

The files themselves are ignored by git; only this note is tracked.
