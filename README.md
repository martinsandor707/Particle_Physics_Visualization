# Particle Physics Visualization

Diagnostic tooling for calorimeter shower reconstruction on overlapping two-particle
events. The repository holds two complementary architectures; pick one by dataset size.

| | **`calosrv/`** — out-of-core server | **`calodash/`** — batch compiler |
|---|---|---|
| Deliverable | Dockerised FastAPI + DuckDB service | one standalone `.html` file |
| Dataset size | unbounded (tested at 24 GB / 24.2 M rows × 99 columns; the 10× tables are supported as dataset folders, not yet ingested at full size) | fits in browser memory |
| Aggregation | server-side in DuckDB | at build time, in pandas |
| Frontend | Apache ECharts, vendored | Plotly, embedded |
| Entry point | `docker compose up --build` | `uv run build_dashboard.py` |

Both honour the same scientific-integrity rules — see [CLAUDE.md](CLAUDE.md).

---

## Quick start

This section is for physicists who want to run the dashboard on their own
computer and have not used Git or Docker before. You need two programs and
three commands, and no account anywhere. The dashboard downloads its own data
the first time it starts, and then runs in your web browser.

### What you need

**Two programs.** Install them, then open a new terminal window so that it
finds them.

| Program | Used for | Download |
|---|---|---|
| Git | downloading the code | <https://git-scm.com/downloads> |
| Docker Desktop on Windows and macOS, or Docker Engine with the Compose plugin on Linux | downloading the data and running the dashboard | <https://docs.docker.com/get-started/get-docker/> |

Python is not needed. It is only used by the [manual download](#download-the-data-by-hand-optional),
an alternative for a computer without internet access at the start.

**Room on your computer.** About 30 GB of free disk space. These figures were
measured on the development computer with every file of `ingest` loaded:

| What | Size |
|---|---|
| the code | 0.6 GB |
| the data download: nine Parquet files in `ingest` (11,068,011,204 bytes) and the sixteen models in `xgboost_models` (16,286,071 bytes) | 11.1 GB |
| the loaded data in the project's `data` folder: `calorimeter.duckdb` (7,134,261,248 bytes) and `archive` (10,489,229,818 bytes) | 17.6 GB |
| the dashboard's Docker image | 0.6 GB |
| **together** | **about 30 GB** |

The space the load itself uses while it runs, and the new copy of a file that
an update downloads beside the old one before it swaps them, are not included:
the figures are the sizes at rest.
If the disk is smaller, the [environment variable `HF_SYNC_INCLUDE`](#configuration)
narrows the download to the files you want, for example
`ingest/hits_all_models.parquet,xgboost_models/*.json`. Docker must also be
allowed at least 8 GB of memory:

- **Windows:** Docker Desktop may use half of the computer's memory by default,
  so a computer with 16 GB is enough.
- **macOS:** in Docker Desktop, open **Settings → Resources** and set the
  memory limit to at least 8 GB.
- **Linux:** Docker may use all of the computer's memory.

### Step 1: download the code

Open a terminal: **PowerShell** on Windows, **Terminal** on macOS and Linux.
A new terminal starts in your home folder, which is a good place for the
project. Run the commands one at a time and press Enter after each:

```
git clone https://github.com/martinsandor707/Particle_Physics_Visualization.git
cd Particle_Physics_Visualization
```

1. `git clone` downloads the code into a new folder named
   `Particle_Physics_Visualization`.
2. `cd Particle_Physics_Visualization` moves into that folder. Run every later
   command from inside it.

### Step 2: start the dashboard

On Windows and macOS, start Docker Desktop first and wait until it says that it
is running. Then, in the same terminal:

```
docker compose --env-file laptop.env up --build
```

This builds two small programs and runs them one after the other.

1. **The data download.** A service named `hf-sync` downloads the data from
   the project's public Hugging Face dataset,
   <https://huggingface.co/datasets/martinsandor707/particles_combined_all_models>,
   which anyone may download without an account. It puts the nine Parquet files
   into the folder `ingest` and the sixteen XGBoost models into
   `xgboost_models`, and its lines in the terminal begin with `hf-sync:`. It
   downloads 11.1 GB the first time, so this step takes as long as your
   connection needs for that. It then stops, and the dashboard starts. If the
   download fails, the dashboard does not start: see [If something goes
   wrong](#if-something-goes-wrong).
2. **The dashboard.** When the terminal shows `Uvicorn running on
   http://0.0.0.0:8000`, open <http://localhost:8000> in your web browser.
   Leave the terminal open while you use the dashboard, because it runs for as
   long as that command does. Press Ctrl+C in the terminal to stop it.

Every later start runs the same command. The download service then only asks
Hugging Face whether anything changed, which takes seconds, and fetches nothing
that is already on your computer and unchanged.

The file `laptop.env` sets how much memory the dashboard may use, sized for a
computer that can give Docker 8 GB: a 7 GB container, of which its database
may use 4 GB.

```
CONTAINER_MEMORY_GB=7
DUCKDB_MEMORY_GB=4
```

If Docker may use 24 GB or more, you can leave out `--env-file laptop.env`. The
dashboard then runs in a 20 GB container, gives its database 16 GB and loads the
data faster. Whichever you choose, use the same command every time you start it.

**If port 8000 is taken.** Set `HOST_PORT` to another port, and open that port
instead of 8000. The variable is read from the environment. `--env-file
laptop.env` replaces the file `.env`, so with it, put `HOST_PORT` in the shell:

```
HOST_PORT=8123 docker compose --env-file laptop.env up --build
```

then open <http://localhost:8123>. On Windows PowerShell, set it first with
`$env:HOST_PORT = "8123"`. Alternatively, write `HOST_PORT=8123` in a file
named `.env` and pass both files, `--env-file .env --env-file laptop.env`.
[`.env.example`](.env.example) lists this and the other settings you can change,
each with one line of explanation. Port 8000 stays the dashboard's port inside
its container.

### Step 3: wait for the first data load

The first start takes a while, and the page opens before it has finished.

1. Docker builds the two programs. This happens once, and again after an
   update; it takes about a minute on a fast connection, longer on a slow one.
2. The data download runs, as above.
3. The dashboard loads a built-in demonstration dataset of two events within
   seconds, and the page opens on it.
4. It then loads the nine files in the `ingest` folder, one after the other:
   `hits_all_models.parquet`, the full dataset of 20,325 events; the four
   aggregates `electron_…`, `muon_…`, `pion_…` and `proton_…`, about 100,000
   single-particle events each, which the **Models** page analyses with the
   XGBoost models; and the three single-particle hit files
   `electron_…`, `muon_…` and `pion_…` `_hits_with_model_outputs.parquet`. It
   recognises `hits_all_models_dummy.parquet` as the demonstration dataset it
   already has, and skips it.

Until the full dataset is ready, a banner at the top of the page says that the
default experiment `'hits_all_models'` is queued or ingesting, and the
**Experiment** menu at the top lists it greyed out. When the terminal prints

```
Verification for 'hits_all_models': PASSED
```

reload the page and choose `hits_all_models — 20,325 events` in the
**Experiment** menu. From then on, opening <http://localhost:8000> starts on it.
On a desktop computer with `laptop.env`, the full dataset on its own was ready
94 s after the start, and the dashboard used at most 4.6 GB of memory while
loading it. The four aggregates take seconds each, and on a desktop computer the
**Models** page's analyses of them were done within a minute after that. Those
times were measured on the first five files; the three hit files of the
electron, muon and pion (8.02 GB together, the pion's 5.69 GB of them) were not
part of that measurement, and neither was the download, so allow longer than a
few minutes, and more on a laptop.

The loaded data is kept in the project's `data` folder, so later starts load
nothing again. The files in `ingest` are not ingested a second time and are
changed only by the download service when the dataset has changed. After each
start, the first view of each reference frame can take several seconds while it
is computed; later views are fast.

### Every day

Run these in the project folder.

- **Start the dashboard:** `docker compose --env-file laptop.env up`
- **Stop it:** press Ctrl+C in its terminal, or run `docker compose down` in
  another terminal.
- **Update to the newest version:**

  ```
  git pull
  docker compose --env-file laptop.env up --build
  ```

  `git pull` brings the code up to date, and `up --build` rebuilds the programs
  and starts them; the download service brings the data up to date first. A
  file that changed in the dataset is fetched again, and a file that did not is
  left alone. An experiment the dashboard has already loaded keeps showing its
  old data until you re-ingest it: see **Source files** in [Admin
  Settings](#admin-settings-the-default-view), where **Re-ingest** loads the
  new file without taking the experiment offline. Nothing is re-ingested by
  itself.
- **Start without a connection:** if the last start finished its download,
  the same command works offline. The download service says that Hugging Face
  could not be reached and starts the dashboard with the files it has.
- **Start again while it runs:** a second `docker compose up` runs the download
  service again before it looks at the dashboard. A file it updates is swapped
  into place whole, and the dashboard keeps serving what it has loaded. To
  restart the dashboard alone, without the download, use
  `docker compose --env-file laptop.env up --no-deps calorimeter-dashboard`.

A copy made before the data moved to Hugging Face has no `ingest/.hf-sync`
folder yet, and its `git pull` removes the two `hits_all_models` files from
`ingest`. Run the start command once: the download service checks each file
that is already there against the dataset (`Checking … against the dataset…`,
which reads every file once, 11.1 GB in all) and adopts it when it matches,
fetches the rest, and the dashboard loads the experiments it lacks. A file that
does not match is kept and named in the terminal (see below). Data the
dashboard has already loaded stays in its `data` folder.

### Download the data by hand (optional)

Use this on a computer that has no internet access when the dashboard starts,
or whose connection is slow or often interrupted: download the files first,
somewhere with a good connection, then start the dashboard with the download
service turned off. It needs Python 3.10 or newer, from
<https://www.python.org/downloads/>. To see which Python you have, run
`python3 --version` (`py --version` on Windows). Many Linux systems already
have a new enough one; the one macOS provides is too old, so install Python
from python.org there. If you use [uv](https://docs.astral.sh/uv/), it can take
Python's place: see the end of this section.

Hugging Face's download program, `hf`, puts each file into the folder the
dashboard reads it from. The commands below install `hf` into a separate Python
environment inside the project folder, so it changes nothing else on your
computer, and then run it. Run them in the project folder.

On **macOS and Linux**:

```
python3 -m venv .venv
.venv/bin/python -m pip install huggingface_hub==2.3.0
.venv/bin/hf download martinsandor707/particles_combined_all_models --repo-type dataset --include "ingest/*.parquet" --include "xgboost_models/*.json" --local-dir .
```

On **Windows**:

```
py -m venv .venv
.venv\Scripts\python -m pip install huggingface_hub==2.3.0
.venv\Scripts\hf download martinsandor707/particles_combined_all_models --repo-type dataset --include "ingest/*.parquet" --include "xgboost_models/*.json" --local-dir .
```

1. The first command creates the separate Python environment, a folder named
   `.venv`.
2. The second installs `hf` into it, in the version these instructions were
   tested with.
3. The third downloads the data, 11.1 GB in all: the nine data files into the
   folder `ingest`, and the sixteen XGBoost models into `xgboost_models`. It
   warns that you are sending unauthenticated requests, which is expected
   because no account is needed, and the first time it may suggest an `hf-cli`
   skill for AI agents, which you can ignore. When it has finished, it prints
   `Downloaded` and the path of the project folder.

If the download stops with an error, run the third command again. It keeps what
it already has and fetches the rest, so it is safe to repeat as often as needed.

**With uv instead of Python and pip.** If you already use
[uv](https://docs.astral.sh/uv/), one command replaces all three, and it is the
same on every system. It installs only `hf` into `.venv`, in the version the
project's `uv.lock` names, and fetches a Python if it needs one:

```
uv run --only-group dev hf download martinsandor707/particles_combined_all_models --repo-type dataset --include "ingest/*.parquet" --include "xgboost_models/*.json" --local-dir .
```

Keep `--only-group dev`: without it, uv first installs the whole dashboard,
whose XGBoost package has no ready-made build for macOS. Keep both `--include`
patterns too: without them, the download also writes the dataset's own
`.gitattributes` and `ingest/README.md` over the project's.

Then start the dashboard with the download service off, so that it does not
look for the internet:

```
HF_SYNC=0 docker compose --env-file laptop.env up --build
```

On Windows PowerShell, run `$env:HF_SYNC = "0"` first. With `HF_SYNC=0` the
service prints one line saying that it was skipped and stops, and the dashboard
starts at once. Leave `HF_SYNC` out again later to have the data kept up to
date automatically. A file placed by hand is verified once at the next such
start, and not downloaded again if it is the dataset's.

#### Copying a dataset folder to a server by hand

The 10× tables are folders of parts and a manifest
([Dataset folders](#dataset-folders-the-10-tables)), 101 to 134 GB each. Where the
server has no `rsync` and you have no root, `ssh`, `scp` and `tar` are enough. The
one rule is the **order**: parts first, `_manifest.json` last, so the scan never
sees a manifest whose parts are still arriving. (It would treat the folder as
incomplete and wait, but only the order makes that certain.) Replace `user@server`
and `/path` with the server and the repository's folder there.

1. Create the folder, named as the experiment should be (the name is the folder's):

   ```
   ssh user@server 'mkdir -p /path/ingest/pion_hits_10x'
   ```

2. Copy the parts, and leave the manifest out. Either `scp`:

   ```
   scp part-*.parquet user@server:/path/ingest/pion_hits_10x/
   ```

   or one stream, which is quicker for many parts and needs no extra tool on the server:

   ```
   tar -C <local dir> -cf - --exclude=_manifest.json . | ssh user@server 'tar -C /path/ingest/pion_hits_10x -xf -'
   ```

   A cut connection can leave the part in flight truncated under its final
   name, so a missing name is not the only sign of a gap: the check in step 3
   finds it. Copy that part again (or start the whole command again, which
   resends every part).

3. Check the parts on the server **against the manifest**. The manifest must not
   enter the folder yet, so put a second copy of it beside, not inside, the
   folder:

   ```
   scp _manifest.json user@server:pion_hits_10x_manifest.json
   ```

   Then, on the server, in the folder holding the parts, with `jq`:

   ```
   cd /path/ingest/pion_hits_10x
   jq -r '.parts[] | "\(.sha256)  \(.file)"' ~/pion_hits_10x_manifest.json | sha256sum -c -
   ```

   Without `jq`, Python does the same and reads each part in blocks:

   ```
   python3 -c "
   import hashlib, json, os
   for p in json.load(open(os.path.expanduser('~/pion_hits_10x_manifest.json')))['parts']:
       h = hashlib.sha256()
       with open(p['file'], 'rb') as f:
           for block in iter(lambda: f.read(1 << 24), b''):
               h.update(block)
       print(p['file'], 'OK' if h.hexdigest() == p['sha256'] else 'MISMATCH')
   "
   ```

   Where pyarrow is installed, `python tools/pack_hits.py verify <folder>` does
   the full check instead: schema, counts, event ranges, sort order, signed zeros,
   non-finite values and the checksums (it reads the manifest in the folder, so
   run it after step 4).

4. Copy the manifest **last**:

   ```
   scp _manifest.json user@server:/path/ingest/pion_hits_10x/
   ```

5. Press **Scan now** in Admin Settings, or restart the server: the drop folder is
   scanned at start-up and on Scan now, never on a timer, so a folder copied while
   the server runs waits for one of the two. A scan that runs after the parts and
   before the manifest reports the folder `not_dataset` and moves on; the scan
   after the manifest arrives queues it. The folder is queued once it is
   complete and settled (`CALOSRV_AUTO_INGEST_SETTLE_S`, 30 s by default); a scan
   that finds it still settling scans again by itself once the window has passed.
   It is read in place
   and never modified or deleted, so the copy you made stays the source for the
   experiment ([Archive by reference](#archive-by-reference)), and the server needs
   [free space](#free-space-check-before-an-ingest) for the tables and the spill
   but not for a second copy of the parts.

To have `hf-sync` fetch a 10× repository as well, list every repository to sync
in `HF_SYNC_REPOS`, the 1× one included ([Configuration](#configuration)): a
non-empty list replaces `HF_SYNC_REPO` and `HF_SYNC_INCLUDE`, and `hf-sync`
warns when it leaves the `HF_SYNC_REPO` repository out. It swaps each folder's manifest in after its
parts, and holds it back when a part failed. Hugging Face's downloader does not
resume (huggingface_hub 2.3.0 deletes, then downloads), so a cut connection
costs one part, not the table.

### If something goes wrong

| What you see | What to do |
|---|---|
| `python3: command not found`, `'py' is not recognized`, or `Python was not found` | Python is not installed, or the terminal was opened before it was. Install it, open a new terminal, run `cd Particle_Physics_Visualization`, and start the manual download again. With Anaconda on Windows, type `python` where step 2 says `py`. |
| `ensurepip is not available` | On Debian and Ubuntu, Python's environments come in a separate package. Install it with `sudo apt install python3-venv`, then start the manual download again. |
| `Could not find a version that satisfies the requirement huggingface_hub==2.3.0` | This Python is older than 3.10; on macOS it is probably the one Apple provides. Install a newer one from python.org, open a new terminal, and start the manual download again with `python3 -m venv --clear .venv` (`py -m venv --clear .venv` on Windows) as its first command. |
| The manual download stops with an error such as `ConnectError`, `ReadTimeout` or `Connection reset` | The connection was interrupted. Run the `hf download` command again: it keeps what it already has and fetches the rest. |
| `hf-sync:` lines ending in `error:`, and then a message that a dependency failed to start naming the `hf-sync` container, which exited with code 1 | The download service failed, so Docker did not start the dashboard (Compose words this as "dependency failed to start" with the container's name and its exit code). Scroll up to the last `hf-sync:` lines. With no connection and no earlier download they read `error: Hugging Face could not be reached (…) and nothing was ever synced to …`: connect and run the command again, or download by hand as above and start with `HF_SYNC=0`. With a download that failed they end with `error: N file(s) are missing or unfinished: …`, followed by `The previous copy of each is untouched`: run the command again to continue. Files already finished are not downloaded again; a file cut off midway starts again from its beginning, because Hugging Face's downloader does not resume. A download never writes over a dataset file: each file is downloaded into the hidden `ingest/.hf-sync/stage` folder and swapped into place only once whole, so Ctrl-C or `docker compose stop` leaves every file in place as it was. An offline start succeeds only when the last download finished and every one of its files is still on the disk at its size; `HF_SYNC=0` skips the service altogether. |
| `hf-sync: warning: ingest/… changed on this computer since the last sync; kept.`, or `… differs from the dataset; kept.` | The service never overwrites a file you changed, or one it did not put there whose content differs from the dataset's: it compares contents by hashing the file (`Checking … against the dataset…`), and adopts a file whose content matches, whatever its date. To replace a kept file with the dataset's copy, start once with `HF_SYNC_OVERWRITE=1` (`HF_SYNC_OVERWRITE=1 docker compose --env-file laptop.env up --build`). Nothing is ever deleted. |
| `git pull` stops with `Your local changes to the following files would be overwritten by merge`, naming the two `hits_all_models` files | Your copy holds data files that Git still counts as its own, for example ones copied in by hand or by the older download. Move those two files out of `ingest`, run `git pull`, then move them back. The sync at the next start checks them once and does not fetch them again. |
| `Cannot connect to the Docker daemon`, `error during connect`, or `docker` is not found | Docker is not running or not installed. Start Docker Desktop and wait until it is running. On Linux, if you see `permission denied`, put `sudo` in front of the `docker` command. |
| `port is already allocated` | Another program already uses port 8000, possibly an earlier copy of the dashboard. Run `docker compose down`, or close the other program, then start again; or keep the other program and set `HOST_PORT` to a free port, as in step 2. |
| Several minutes after the start, the **Experiment** menu still has no `hits_all_models`, even after a reload | The full dataset was not loaded. Open **Admin Settings** at the top right and look under **Automatic ingest**: the line for `hits_all_models.parquet` gives the reason. If no line names it, the file is not in the `ingest` folder: stop the dashboard and start it again, so that the download service fetches it. |
| The **Experiment** menu shows `hits_all_models — failed`, and a banner gives the reason; the terminal may also have shown `exited with code 137` | Loading usually fails because it ran out of memory. Give Docker more memory, or start with `--env-file laptop.env`, then load the dataset again: open **Admin Settings → Source files**, find `hits_all_models` and select **Retry ingest**. It reads the file in `ingest` again; no upload is needed. |

The rest of this README is for developers and operators: configuration, data
loading, the interface in detail, the API and the code layout. With the data
already in place, `docker compose up --build` on its own does everything above
with the default memory settings.

---

## Configuration

Set in `docker-compose.yml`. The host port, the memory, thread and spill
values, the preview cap, the space-check multiplier and the `HF_SYNC_*`
variables are read from the environment, so they change without
editing the file: from an env file (`docker compose --env-file laptop.env up`,
as the [Quick start](#quick-start) does) or from the shell. `--env-file`
replaces the file `.env`, which compose otherwise reads from this folder by
itself, so a setting that is in `.env` needs `--env-file .env --env-file
laptop.env`, or the shell. [`.env.example`](.env.example) lists them.

| Variable | Default | Meaning |
|---|---|---|
| `CONTAINER_MEMORY_GB` | `20` in compose; unset outside it | The container's memory in GiB, the one number a server is sized by. Compose makes it the container's `mem_limit` and `memswap_limit` (`20g`), and the service gives DuckDB `max(2, floor(C − 4))` GB of it: 20 → 16, 32 → 28, 64 → 60, 128 → 124. Unset, the service reads the container's cgroup limit (`/sys/fs/cgroup/memory.max`, or cgroup v1's `memory.limit_in_bytes`, whose "unlimited" value is ignored); with both, the smaller wins: the variable silently when it is the smaller, the cgroup limit with a warning when the variable exceeds it. With neither, as outside a container, DuckDB gets 16 GB. `laptop.env` sets `7`. |
| `DUCKDB_MEMORY_GB` | unset (follow the container) | DuckDB's memory ceiling in GB, an explicit override of the rule above, kept for existing deployments. An integer of at least 1; an empty value is unset. It is honoured as given, with a warning when it leaves the container less than 3 GB (4 GB is the recommended headroom), and lowered to `max(2, floor(C − 4))` only when it reaches the container's whole size, which could only end in an OOM kill. `laptop.env` sets `4`. |
| `CONTAINER_MEMORY_LIMIT` | unset | Compose only, kept for older `.env` files: a size such as `20g` that, when set, wins over `CONTAINER_MEMORY_GB` for `mem_limit` and `memswap_limit` (`${CONTAINER_MEMORY_LIMIT:-${CONTAINER_MEMORY_GB:-20}g}`). The service then reads the resulting limit from its cgroup. |
| `DUCKDB_THREADS` | derived | DuckDB's worker threads, an integer from 1 to the host's cores. Unset or empty, the derived count below applies; a value that is not an integer from 1 to the host's cores is ignored with a warning, and the derived count applies. |
| `CALOSRV_MAX_TEMP_GB` | unset | Upper bound on DuckDB's spill to `<data dir>/tmp`, in GB of 10⁹ bytes (a float; a deliberate choice, so it may sit below the 1 GiB floor). The cap is otherwise half the spill filesystem's free space and never below 1 GiB, with no fixed ceiling (`db/settings.py` `temp_cap_bytes`; the 64 GiB ceiling of the 1× service is gone, because the 10× study extrapolates an ingest's spill to about 92–123 GB); it is re-measured at every ingest, since the free space changes. `compute.temp_cap_bytes` in `GET /api/experiments` gives its current value. The same cap, as `min(T, S)` with `S` the source's size, is a term of the [free-space check](#free-space-check-before-an-ingest). |
| `CALOSRV_PREVIEW_CAP_ROWS` | `10000000` | The drag preview's fixed-size sample (`ingest/derive_proj.py` `build_sample`): the sample's share is f_s = min(0.10, N_cap / N) of an experiment's N hits, N_cap this value, so the preview stays at 10% below 100 M hits and holds about N_cap rows above. The share is stored on the experiment when its preview table is built (`sample_fraction`), at ingest or rebuild, so a changed cap applies to an experiment from its next ingest or rebuild; an experiment built before the hash sample reads 10%. See [Storage](#storage-duckdb-tables-and-the-parquet-archive). |
| `CALOSRV_SPACE_CHECK_MULTIPLIER` | `1` | Scales the free space an ingest requires before it starts (`ingest/space.py`); `0` skips the check. For a Parquet file or a dataset folder R = (2·S + min(T, S) + S if copied) × this value, and a CSV keeps its factor, also times this value ([free-space check](#free-space-check-before-an-ingest)). The upload form's quoted factor is multiplied by it too. |
| `HOST_PORT` | `8000` | Compose only: the host port that the container's port 8000 is published on (`"${HOST_PORT:-8000}:8000"`). Change it when 8000 is taken, and open that port. |
| `HF_SYNC` | `1` | Compose only, a variable of the `hf-sync` service. `0`, `false`, `no` or `off` (any case) skips the download: the service prints one line saying so and the dashboard starts at once. |
| `HF_SYNC_REPO` | `martinsandor707/particles_combined_all_models` | The Hugging Face dataset repository that `hf-sync` mirrors. |
| `HF_SYNC_REVISION` | `main` | The branch, tag or commit of that repository. The sync resolves it to one commit and fetches every file at that commit. |
| `HF_SYNC_REPOS` | empty | Compose only, passed to `hf-sync`: the Hugging Face dataset repositories to sync, when set, for the 10× hit tables that live in a dataset of their own. A non-empty list **replaces** `HF_SYNC_REPO` and `HF_SYNC_INCLUDE`, so list the 1× repository in it too, with its patterns, to keep it synced (e.g. `martinsandor707/particles_combined_all_models=ingest/*.parquet,xgboost_models/*.json;owner/name=ingest/*/part-*.parquet,ingest/*/_manifest.json`, the 1× repository with its default patterns); `hf-sync` warns when the `HF_SYNC_REPO` repository is not in it. `owner/name[@revision]=pattern,pattern;owner2/name2=…`, each repository with its own patterns (a 10× repository: `owner/name=ingest/*/part-*.parquet,ingest/*/_manifest.json`, since `*` crosses `/` and a manifest needs its own pattern). Each repository keeps its own state in `ingest/.hf-sync/<owner>__<name>/` (`last-sync.json`, `stage/`); a legacy `ingest/.hf-sync/last-sync.json` is adopted without re-hashing. Each folder's `_manifest.json` is swapped in after its parts, and held back, with exit code 1, when a part failed. A path two repositories both select is refused in the later one, and a malformed entry exits 1 before anything is downloaded. Empty (the default) syncs `HF_SYNC_REPO` alone, the 1× dataset; the 10× repository is never downloaded unless it is named. |
| `HF_SYNC_INCLUDE` | `ingest/*.parquet,xgboost_models/*.json` | Comma-separated patterns, matched as `hf` matches them (`*` also crosses `/`). Only paths that match and begin with `ingest/` or `xgboost_models/` are fetched, and `ingest/README.md` never. Narrow it on a small machine. |
| `HF_SYNC_OVERWRITE` | `0` | `1` lets the sync replace a local file that changed since the last sync, or that differs from the dataset's on a first sync. At `0` such a file is kept and reported. |
| `HF_SYNC_ROOT` | `/sync` | Inside the `hf-sync` container, where the two folders are mounted. Compose does not set it; the tests do. |
| `HF_TOKEN` | empty | Compose only, passed to `hf-sync`: a Hugging Face token for a private copy of the dataset. The public dataset needs none, and an empty value is read as none. |
| `PORT` | `8000` | HTTP listen port, inside the container; `HOST_PORT` publishes it. |
| `CALOSRV_DATA_DIR` | `/app/data` | Database, upload staging, DuckDB temp spill, the Parquet archive and the [ingest logs](#ingest-logs-and-telemetry) (`ingest-logs/`). |
| `CALOSRV_SEED_CSV` | — | Override the baseline seed file. The seed is Parquet now (`hits_all_models_dummy.parquet`), and the variable takes a CSV or a Parquet file, as every ingest does; the name is kept for existing deployments. Unset, the first of `/app/seed/hits_all_models_dummy.parquet`, `<data dir>/hits_all_models_dummy.parquet` and the repository root's copy that exists. |
| `CALOSRV_DB_PATH` | `<data dir>/calorimeter.duckdb` | The DuckDB database file. |
| `CALOSRV_HOST` | `0.0.0.0` | HTTP listen address. |
| `CALOSRV_CORS_ORIGINS` | unset | Comma-separated origins allowed to call the API from another site. Unset, no cross-origin middleware is installed. |
| `CALOSRV_DEBOUNCE_MS` | `150` | The debounce the server advertises to the frontend (`compute.debounce_ms` in `GET /api/experiments`). |
| `CALOSRV_SERVER_URL` | `http://127.0.0.1:<PORT>` | Where `python -m calosrv.ingest` looks for a running server to delegate to. |
| `CALOSRV_LOCAL_INGEST_DIR` | `/app/ingest` | The one root that server-side ingest (**Already on the server**, `POST /api/ingest-local`) may read. Empty, or a directory that does not exist, turns it off. |
| `CALOSRV_MODEL_DIR` | `xgboost_models/` beside `calosrv` when it exists (or when the container's mount does not); otherwise `/app/xgboost_models`, where compose mounts the repository's `./xgboost_models` read-only | The folder scanned for shipped XGBoost models (see [The XGBoost analysis](#the-xgboost-analysis)). One directory per species, `xgboost_<species>/` (lowercase letters and digits, starting with a letter), holding `standalone_<task>_s<seed>_model.json` with `<task>` `momentum` or `angle` and `<seed>` an integer. Any other `.json` in a species directory, a symbolic link, a file over 256 MB, or a file that is not an XGBoost `reg:squarederror` gbtree model with named features (one target for momentum, two for angle) is listed in Admin Settings with its reason and left out. A folder that does not exist is reported there and is not fatal. |
| `CALOSRV_CACHE_ENTRIES` | `128` | Native-resolution matrix bundles held in the LRU. |
| `CALOSRV_CANONICAL_CACHE_ENTRIES` | `32` | Entries of each co-registered bundle LRU (canonical, translated, local) and of the ensemble voxel-cloud LRU. |
| `CALOSRV_AUTO_INGEST_DIR` | unset (off) | The [drop folder](#drop-folder-automatic-ingest) scanned at every start. Compose: `/app/ingest`, the repository's `./ingest`, read-only. |
| `CALOSRV_AUTO_INGEST_SETTLE_S` | `30` | A dropped file modified more recently is taken to be still copying; the scan runs again by itself one second after the window closes. |
| `CALOSRV_CONFIG_PATH` | `<data dir>/config.json` | Where the [Admin Settings](#admin-settings-the-default-view) panel saves the default view. |
| `CALOSRV_DEFAULT_DATASET`, `…_COORD_SYSTEM`, `…_MODEL`, `…_CHANNEL`, `…_DISPLAY_MODE`, `…_RHO_NORM` | unset | The default view's environment layer, beneath what the panel saves. Compose sets `CALOSRV_DEFAULT_DATASET=hits_all_models`, the experiment the drop folder creates from the tracked `ingest/hits_all_models.parquet`. An invalid value is ignored with a warning. |
| `CALOSRV_ALLOW_RAM_STORAGE` | unset | `1` lets the database, temp and archive directories sit on tmpfs/ramfs/zram. The test suite sets it for its throw-away databases; nothing else should. |
| `TMPDIR` | `/app/data/staging` | Where Starlette spools uploads before they are staged; kept on the data volume, never in a tmpfs `/tmp`. |

**What compose mounts.** The dashboard's container has three mounts, and nothing
else of the repository is mounted: `./data` at `/app/data` (read-write: the
database, the archive, staging and `config.json`), `./ingest` at `/app/ingest`
and `./xgboost_models` at `/app/xgboost_models`, both read-only. The `hf-sync`
service mounts the two folders read-write, at `/sync/ingest` and
`/sync/xgboost_models`, and is the only thing that writes to them. It runs
before the dashboard (`depends_on` with `condition:
service_completed_successfully`, so a failed download stops the start),
never restarts (`restart: "no"`), and runs under a small init process
(`init: true`): a Python process alone as PID 1 would ignore the stop signal
that Ctrl-C and `docker compose stop` send. Its consequence for ingest: **server-side
ingest reaches only `./ingest`.** The **Already on the server** source of
**Upload dataset** and `python -m calosrv.ingest` read files under
`/app/ingest` and nowhere else on the host (the paths are confined to that one
root); a file elsewhere is uploaded from the browser, or put in `ingest` first. Both settings that name folders
(`CALOSRV_LOCAL_INGEST_DIR` and `CALOSRV_AUTO_INGEST_DIR`) point there in
compose, so the drop folder and the server-side root are one folder.

> **Size the container; DuckDB follows it, 4 GB lower, with no swap on top.**
> DuckDB's ceiling bounds its buffer manager only — not the Python heap,
> the NumPy result conversion, or the bundle caches. The caches are budgeted in
> bytes (lab and canonical 256 MB each, translated, local and voxel 128 MB
> each, the hit-level physics scans 64 MB, `query/cache.py`; the physics and
> voxel caches add no variable of their own), so the service keeps 4 GB of the
> container outside DuckDB: `CONTAINER_MEMORY_GB` (20 GiB by default, or the
> cgroup limit the service reads) gives a ceiling of `max(2, floor(C − 4))` GB,
> 16 by default, and a server whose memory is not chosen yet needs no other
> number. `compute.memory_source` in `GET /api/experiments` says which source
> set it. `docker-compose.yml` sets `mem_limit` from the same variable and
> `memswap_limit` to the same value, so the container gets no swap on top:
> on a host whose swap is zram, that swap is
> compressed RAM. Measured outside a memory cgroup, streaming the 24 GB CSV
> through the page cache pushed 6.2 GB of *other* processes' pages into zram;
> inside a 14 GB cgroup with no swap the same ingest peaked at 5.9 GB RSS with
> no swap at all.

Threads are derived unless `DUCKDB_THREADS` sets them: `min(32, max(2, cores // 2 if mem >= 64 else cores - 1))`,
and never more than the memory ceiling in GB, because every thread holds its
own CSV buffers, row-group write buffers and aggregate partitions. A large
memory ceiling implies a shared production host, so only half the cores are
claimed. `DUCKDB_THREADS` (1 to the host's cores) overrides the rule for a
host whose other tenants need a fixed share.

**Start-up refuses RAM-backed storage.** The database file, DuckDB's
`temp_directory` and the Parquet archive must sit on a disk: `db/storage_guard.py`
reads `/proc/self/mountinfo` and refuses tmpfs, ramfs and zram, because a
spill into a tmpfs `/tmp` is what once exhausted the 31 GB development machine.
Every session also sets `preserve_insertion_order = false` and
`allocator_background_threads = true`, and `duckdb` is pinned to 1.5.5.

---

## Loading data

Every dataset in the repository is a ZSTD-3 Parquet file. CSV is still accepted
everywhere a file is: the format is read from the content, and the ingest
archives either as Parquet. **Three input schemas** are recognised, one per
kind of experiment: `hits_all_models` (two showers per event, in two layouts:
v1 with 99 columns and v2 with 69), `standalone_hits` v3 (one shower per event,
one row per cell, 21 columns) and `standalone_events` v3 (the producer's
event-level aggregate, 59 columns, no hits). [Expected schema](#expected-schema)
lists them, and the [kind table](#what-each-kind-serves) says what each one can
show.

The 10× two-shower tables (1.66 × 10⁹ to 2.21 × 10⁹ hits each, 101 to 134 GB as
packaged: `calosrv_changes_10x.md`, §2.3) arrive as **dataset folders**, one
folder of Parquet parts and a manifest per table, written by
`tools/pack_hits.py`. They are read in place from the drop folder and never
copied: see [Dataset folders](#dataset-folders-the-10-tables) and
[Archive by reference](#archive-by-reference). Before any ingest of a Parquet
source starts, the service checks that the data volume can hold it
([Free-space check](#free-space-check-before-an-ingest)), and every ingest
leaves a log ([Ingest logs](#ingest-logs-and-telemetry)).

### Large files already on the server (preferred)

```bash
docker compose exec calorimeter-dashboard \
    python -m calosrv.ingest --input /app/ingest/hits_all_models.parquet --table all_models
```

The repository's `./ingest` folder is mounted read-only at `/app/ingest` (and
nothing else of the repository is mounted), so a multi-gigabyte file is read in
place and never traverses HTTP. `--input` also takes a dataset folder
(`--input /app/ingest/pion_hits_10x --table pion_hits_10x`), which is one source
and one experiment ([Dataset folders](#dataset-folders-the-10-tables)). A Parquet
file or folder under `/app/ingest` is archived by reference, with no copy
([Archive by reference](#archive-by-reference)); the timings below were measured
before that, when the archive stage wrote a copy, and the stage is now a read
of the source's footer. Measured on the 24 GB / 24,161,893-row
production **CSV** with `DUCKDB_MEMORY_GB=10` inside a 14 GB cgroup, by the
pipeline of that time: **61 s**, peak RSS 5.9 GB (DuckDB's own buffers 2.8 GB,
nothing spilled), producing a 2.5 GB database beside a 2.7 GB Parquet archive.
Stage times: archive 17 s, projection table 5 s, event table 17 s, preview
sample 5 s, verification 16 s.

Measured on the same data as the 2.87 GB **Parquet** file
(`ingest/hits_all_models.parquet`), with the current pipeline, under the same
`DUCKDB_MEMORY_GB=10` and 14 GB cgroup (10 threads; `data/dev/single/r3_production.log`,
2026-10-25): **73.0 s**, peak RSS 6.3 GiB (6,451 MiB), nothing spilled,
verification passed. The two are not like for like: this pipeline also builds
the Group-1 event columns and the `layers_` and `profiles_` tables (see
[Storage](#storage-duckdb-tables-and-the-parquet-archive)). Stage times: archive
8.3 s, projection table 5.7 s, event table with Group-1 32.5 s, layers 0.6 s,
profiles 17.7 s (1.74 × 10⁹ sub-deposits), preview sample 4.6 s, verification
3.5 s. The single-shower electron hit file (3.33 GB CSV, 11,436,422 rows,
100,000 events) measured **19.9 s** with a peak RSS of 4,374 MiB in the same
setting, 8.2 s of it the profiles (`data/dev/single/r2_hits.log`).

```
--input / -i        path to the CSV or Parquet file, or to a dataset folder (not with --rebuild)
--table / -t        experiment name (lowercase letters, digits, underscores)
--mode / -m         create_new (default) | append
--force-reingest    with create_new, replace an existing experiment of this name
--display-name      label shown in the experiment dropdown
--event-offset      shift incoming event numbers when appending
--no-sample         skip the drag-preview sample table
--rebuild           rebuild the derived tables from the experiment's Parquet archive,
                    without re-reading the source file (see Rebuilding derived tables)
--compare-features HITS EVENTS
                    check a single-shower hit experiment's features against an
                    aggregated experiment's (see Comparing features with the aggregate)
--direct            always open the database directly (see below)
--server-url        base URL of a running server
```

> **How this reaches the database.** DuckDB holds its lock on the database file
> *across processes*, not merely within one, so a second process cannot open it
> while the server is running — the attempt fails immediately rather than
> waiting its turn. The command therefore detects a running server and **posts
> the path** to `POST /api/ingest-local`, letting the server process (which
> already owns the lock) do the work on the same background worker an upload
> uses, while following the job to completion. Only the path crosses HTTP; the
> file is still read in place. With no server running it opens the database
> itself. `--direct` forces the second mode and fails loudly if the database is
> locked.

The same route is available from the interface: the **Source** selector of the
**Upload dataset** form in [Admin Settings](#admin-settings-the-default-view)
offers "Already on the server", which lists the CSV and Parquet files
under the mounted root. Paths are confined to that one directory — every request is resolved
(following symlinks, collapsing `..`) and rejected if it lands outside — so the
endpoint cannot be used to read arbitrary server files.

### Drop folder (automatic ingest)

Put a CSV or Parquet file, or a [dataset folder](#dataset-folders-the-10-tables),
in `./ingest/` and it becomes an experiment the next time the server starts, or at once with **Scan now** in the
[Admin Settings](#admin-settings-the-default-view) panel. The container reads
the folder through a read-only mount of `./ingest`
(`CALOSRV_AUTO_INGEST_DIR=/app/ingest`), so the dashboard never modifies or
deletes a file in it, and the folder stays yours on the host. The one thing that
writes there is the `hf-sync` service, which brings the dataset's files up to
date at every start (see the hidden `.hf-sync` folder below).

```bash
ln ~/datasets/run_2026_10.parquet ingest/run_2026_10.parquet   # a hard link costs no disk (same filesystem only)
```

- **The file name is the experiment name**: lower-cased, every other run of
  characters one underscore, `exp_` before a leading digit, at most 48
  characters. `Production-20k (v2).parquet` becomes `production_20k_v2`. A name
  the rules refuse (a reserved word, the `_s10` suffix) is reported, not bent.
- **A long name is shortened, not cut.** A stem that makes a name over 48
  characters keeps its first word and as many of its trailing words as fit,
  then a six-hex-digit blake2b fingerprint of the whole name. Simulation files
  differ at the end of long names (`…_s1_v3` against `…_aggr_s1_v3`), so a
  plain cut would make them one experiment. Generated by
  `calosrv.db.naming.derive_experiment_name`:
  `electron_standalone_N100000_M0_20GeV_reg_balanced_aggr_s1_v3.parquet`
  becomes `electron_m0_20gev_reg_balanced_aggr_s1_v3_82c5d8`, and
  `electron_standalone_N100000_M0_20GeV_reg_balanced_s1_v3.parquet` becomes
  `electron_m0_20gev_reg_balanced_s1_v3_25e581`. A name of 48 characters or
  fewer is unchanged, and the result still has to pass the rules above.
- **Any of the three schemas.** The schema is recognised from the file's
  content; the experiment's kind follows from it. A file of none is reported
  with the reason (see [Through the browser](#through-the-browser)).
- **Idempotent.** A file is skipped when its experiment already exists in any
  form, whether a registry row in any status, a table or an archive. That is
  logged as `Table '<name>' already exists in database catalog. Skipping
  automatic ingestion.`. A file is also skipped when:
  - a job for that name is already queued;
  - the same file (name and size) is already archived as another experiment;
  - a second file claims the same name;
  - a dataset folder whose manifest digest is already archived under another
    name (the digest covers every part's SHA-256, so a copy of the folder under
    a new name is recognised as the same data, never ingested twice).

  Nothing is ever replaced by the scan, and a file is never re-ingested by
  itself:
  - A file whose experiment is **ready** and whose content has changed since it
    was ingested (the dataset moved on, and `hf-sync` fetched the new file) is
    reported as **`changed`**, with the sentence "It is never re-ingested by
    itself: use Re-ingest under Source files in Admin Settings." It is
    **Re-ingest** there that loads it, atomically, with the experiment served
    from its old data until the new data verify.
  - A single drop-folder file `<stem>.parquet` whose experiment is ready, when
    a complete, settled dataset folder `<stem>/` of the same experiment name now
    stands beside it, is reported as **`changed`** too ("Replaced by the dataset
    folder …"), and **Re-ingest** loads the folder in place of the file, which
    becomes the recorded source. That is how a 1× file moves to its 10× folder.
  - A file whose experiment **failed** is reported with a pointer to **Retry
    ingest** in the same section.
  - **Replace** on the upload form stays the destructive route: it drops the
    experiment first.
- **Reported, not failed.** A file that fails its schema check is listed in the
  panel with the reason and left alone, instead of adding a failed experiment
  at every boot. A file modified within the settle window is taken to be still
  copying, and the scan runs again by itself one second after the window
  closes (`autoingest.SettleWatch`), so a dataset whose download finished
  moments before the start is still loaded at that start. A **dataset folder**
  is reported the same way, and its states are its own: *unsettled* while the
  newest of its manifest and its listed parts is younger than the settle time;
  **`incomplete`** ("incomplete: k of n parts present") while a listed part is
  missing or not at its listed size, which is how a folder still downloading
  looks, and never queued; **`not_dataset`** for a sub-folder without a
  `_manifest.json`. A folder found incomplete is not scanned again by itself:
  press **Scan now**, or restart.
- **Never in the way.** The scan only decides and queues. The ingests run one
  at a time on the worker an upload uses, so the server answers at once. An
  ingest that crashes leaves a failed registry row, which the next boot treats
  as existing, so a bad file cannot loop a restarting container.

The folder's top level is scanned, and each sub-folder that holds a manifest is
one dataset; nothing deeper is read, and the scan never deletes a file or a
folder. Hidden files, temporary names (`.part`, `.tmp`, …) and anything that is
not `.csv`, `.parquet` or a dataset folder are passed over. A Parquet file or
folder here is **read in place** by the ingest and never copied
([Archive by reference](#archive-by-reference)), and the scan checks the free
space ([Free-space check](#free-space-check-before-an-ingest)) before it queues
a job.

**The hidden `ingest/.hf-sync/` folder** holds the sync's own state, and the
scan never reads it. It holds one folder per synced repository,
`<owner>__<name>/`, each with its own `stage/` and `last-sync.json`; an
installation from before several repositories had one `last-sync.json` and one
`stage/` directly in `.hf-sync/`, and the first start moves them into the
folder of the repository that record names, when that repository is configured
and has no record of its own yet, without hashing its files again. The paragraphs
below describe one repository's folder.

- `stage/` (inside the repository's folder) is where Hugging Face's downloader writes, with its metadata and
  partial files. A file is checked against the dataset's size there, then
  swapped into place: a dataset file with one rename on the same disk, a model
  through a temporary name in `xgboost_models` and a rename. A file in
  `ingest` or `xgboost_models` is therefore never deleted, truncated or
  half-written, whatever stops the sync; partial files an interrupted run left
  behind are removed at the next start.
- `last-sync.json` (in the same folder) records the commit and the date, every file the sync expects
  (`expected`), whether the last run finished with all of them in place
  (`complete`), the files it kept on purpose (`kept`), and per file its size,
  modification time and etag. An offline start needs `complete` and every
  expected file at its recorded size.

A file is judged by its content when its record does not settle it. A file the
sync did not write, or one whose date moved, is hashed (SHA-256 for the Parquet
files, git's blob SHA-1 for the models) and compared with the dataset: equal, it
is adopted without a download; equal to the version the last sync wrote, it is
updated; different, it is kept and named in the log, unless
`HF_SYNC_OVERWRITE=1`. The folder is git-ignored with the rest of `ingest/`.
Deleting it is safe: the next start hashes every file once and adopts those
that match, and nothing is ever deleted from `ingest` itself.
`ingest/README.md` repeats these rules beside the files.

**The whole folder, measured.** The six files of the repository's `ingest/`
folder (the production Parquet file, the four 100,000-event aggregates and the
1000-row dummy, 3.05 GB together) were linked into a drop folder and ingested by
one start of the service on an empty data directory, with `DUCKDB_MEMORY_GB=10`
and 10 threads (the log's `memory_limit=9.3 GiB threads=10`), at commit `c6e54b1`
(`data/dev/r8/r8.json`, driver `data/dev/tools/measure_r8_drop.py`). Nothing
failed.

| Experiment | Hits | Events | Ready after boot |
|---|---|---|---|
| `experiment_baseline` (the seed) and the electron aggregate | 1,000 and none | 2 and 99,751 | 5.4 s |
| `hits_all_models` (production) | 24,161,893 | 20,325 | 80.6 s |
| muon, pion and proton aggregates | none | 99,417, 99,687 and 99,089 | 85.6 s |

The wait ended 95.7 s after the boot, once three polls five seconds apart found
nothing pending. The four model analyses (see [The XGBoost
analysis](#the-xgboost-analysis)) were queued as each aggregate became ready and
all four were done 21.2 s after that wait. The process peaked at 7,413 MiB, and the
data directory (every file under it: the database, the Parquet archive, the staging
and spill folders) holds 5,970,208,451 bytes. The catalogue measured 48,380 B with the six
experiments. The scan asked again answered `exists` for the five real files and
**`same_source`** for the dummy: "This file (141,866 bytes) is already archived
as experiment 'experiment_baseline'", so the seed was never ingested twice under
another name. A request sweep of 52 routes over the six experiments (the
production file's projections, D-frame, energy panel, 3-D cloud, features and
momentum-bin performance, and each aggregate's features, response, XGBoost views
and prediction density) answered 200 every time, the largest body 89,539 B (the
production file's Absolute projections) and the slowest request 3,172.6 ms (its
Local 3-D cloud, a cold scan).

### Dataset folders: the 10× tables

A 10× two-shower table is not one file. `tools/pack_hits.py` (a tracked copy of
the packer, v1.3, which needs pyarrow and so is run apart from the service)
writes it as one folder:

```
ingest/pion_hits_10x/
    part-00000.parquet
    part-00001.parquet
    ...
    _manifest.json
```

Each part holds whole events, in increasing and disjoint event ranges; the
manifest names the schema (`hits_all_models` v2, or v1 with `--all-columns`) and
lists every part with its rows, event range, size in bytes and SHA-256
(`parquet_packaging_10x.md` defines the files). A folder is **one source and one
experiment**, named after the folder by the rules of the
[drop folder](#drop-folder-automatic-ingest).

- **The manifest is the only list of parts.** Nothing globs the folder
  (`ingest/dataset_folder.py`): `hf-sync` never deletes, so a table packaged again
  with fewer parts can leave a stale `part-00017.parquet` beside the listed ones,
  and a glob would ingest it. A file the manifest does not list is ignored, and a
  part's name must be `part-NNNNN.parquet`, so a manifest cannot point outside
  its folder.
- **The manifest is checked, then the parts against it.**
  - The manifest: a JSON object naming an accepted two-shower layout, listing at
    least one part, each part named once with whole non-negative rows and bytes
    and an event range, the ranges increasing without overlap, and the rows
    adding up to the manifest's total.
  - The parts: every listed part present at exactly its listed size, its Parquet
    footer carrying the schema's columns with types the schema can cast, its rows
    and its event range equal to the manifest's. A part whose footer or size
    disagrees is a 400 before any job is queued.
- **One ingest for all the parts.** The parts are written into the experiment's
  archive (or, from the drop folder, referenced in place, below), and the derived
  tables are built and verified **once** over all of them. Appending part by part
  would re-derive the whole experiment at every part: for 16 to 21 parts, n(n+1)/2
  = 136 to 231 part-derives instead of 16 to 21 (`calosrv_changes_10x.md`, §2.2).
  A failure discards every new part at once. A folder keeps the event numbers its
  parts carry, so an event offset is refused (`event_offset` must be 0).
- **The scan waits for a folder to finish.** A folder is queued only when it is
  *complete* (every listed part present at its listed size) and *settled* (the
  newest of the manifest and its listed parts older than
  `CALOSRV_AUTO_INGEST_SETTLE_S`). An incomplete folder is listed as
  `incomplete`, "incomplete: k of n parts present", and a sub-folder without a
  manifest as `not_dataset`; neither is queued. A twin is recognised by the
  manifest's digest (a BLAKE2b over its bytes, which hold every part's SHA-256),
  and a folder is never deleted. A folder found incomplete is **not** scanned
  again by itself: press **Scan now**, or restart.
- **Re-ingest replaces every part** of the source, atomically, as for a file
  ([Admin Settings](#admin-settings-the-default-view)): the experiment is served
  from its old data until the new data verify. It may change layout inside the
  two-shower kind (v1 to v2 or back). A file `<stem>.parquet` replaced by a
  complete, settled folder `<stem>/` of the same experiment name is offered as
  `changed` and re-ingested in place.
- **Other doors.** `GET /api/local-files` lists a folder as one entry (`format`
  `dataset`, `relative` ending in `/`, `parts`), `POST /api/ingest-local` takes
  its path, and `python -m calosrv.ingest --input <folder> --table <name>` takes
  it as well. The browser upload takes one file, never a folder.

The order of copying matters when the folder arrives by hand: parts first, the
manifest last ([Download the data by hand](#download-the-data-by-hand-optional)).
`ingest/README.md` says the same beside the files.

### Archive by reference

The archive was always a copy of the source. For a 10× table the copy is
about 76 B per hit, 126 to 168 GB (`calosrv_changes_10x.md`, §2.3), and no served
query reads it: it feeds the derive, the verification, the XGBoost pairing and a
later rebuild. So a source that is already a durable file on the server is
**read in place** (`db/archive.py` `should_reference`):

- **Which sources.** A Parquet file or a dataset folder strictly inside the drop
  folder (`CALOSRV_AUTO_INGEST_DIR`) and outside the data directory, **whatever
  route queued it**: the scan, Re-ingest or Retry, **Already on the server**, or
  the command line. A folder is referenced only if every listed part resolves
  inside the drop folder too. Uploads (staged, then deleted), CSV files and files
  elsewhere are copied as before.
- **What happens to them.** They are read in place and never copied, deleted or
  modified. Their manifest entries are `ref-NNNNN`, never a file name, with the
  source's relative path, size and a sampled fingerprint (the first and last
  mebibyte); `read_relation` reads such a part through the same typed projection
  a copy would have been written with. Every deletion of an archive part goes
  through `unlink_owned`, which refuses a path outside the experiment's archive
  folder, so a source cannot be deleted by any code path that deletes parts.
- **A broken reference.** A source that changed or vanished after its ingest
  leaves the experiment **served from its tables**, which hold everything the
  panels read. Rebuild and Append are refused with a 409 and the sentence, until
  a **Re-ingest** reads the source again. The Admin row carries
  `reference {parts, state, detail}` (`ok`, `changed` or `missing`) and
  `actions.rebuild {available, reason}`; start-up logs a warning per broken
  experiment. A source that changes **while** it is being ingested (`hf-sync`
  can swap a file into place) fails the job before its commit, so the tables
  never mix two versions.
- **What it saves.** At 10× the archive copy: 101 to 134 GB per table, the
  source's own size, and the free-space check leaves that term out
  (`calosrv_changes_10x.md`, §2.3 lists 288 to 384 GB of disk by reference
  against 414 to 552 GB with the copy).

### Free-space check before an ingest

`ingest/space.py` asks, at every queue point (the drop-folder scan, Re-ingest and
Retry, Upload before and after staging, **Already on the server**, the command
line) and **once more in the worker before its first write**, whether the data
volume can hold the ingest. The second look is for a job queued behind a long
ingest, which must not start on a disk that has filled in the meantime. For a
Parquet file or a dataset folder of S bytes:

> R = (2·S + min(T, S) + S if copied) × m

- 2·S for the DuckDB tables the derive writes (the projection, event, layer and
  profile tables and the preview sample) and the write-ahead log;
- min(T, S) of spill allowance, T being DuckDB's spill cap (half the spill
  filesystem's free space unless `CALOSRV_MAX_TEMP_GB` bounds it) and the spill
  never exceeding about the source's size;
- S for the archive copy, only when the source is copied, not referenced;
- m is `CALOSRV_SPACE_CHECK_MULTIPLIER` (1 by default; **0 skips the check**).

A CSV keeps the factor rule it had, times m. An upload's staged copy is added
while it is not on disk yet, and what the volume already holds and the ingest
releases is credited. The 10× examples, with T at least S and m = 1: S = 101 GB
referenced needs 303 GB free, and S = 134 GB needs 402 GB
(`ingest/space.py`'s own refusal sentence is "Ingesting x needs about 402.3 GB
free on the data volume (…), but 280.5 GB is available."). A refusal is a **507**
before a job is queued, or the job's failure with the same sentence when the
worker's look catches it. `GET /api/upload-info` quotes the **worst case**: for
Parquet, (2 + 1 + 1) × m plus the staged copy, which bounds the requirement
whatever T turns out to be.

### Ingest logs and telemetry

A 10× ingest runs for hours on a machine whose RAM and disk are not fixed yet,
so every ingest, re-ingest and rebuild leaves a record (`ingest/telemetry.py`):

```
data/ingest-logs/<table>/<UTC stamp>_<job_id>_<mode>.log     one timestamped line per event
data/ingest-logs/<table>/<UTC stamp>_<job_id>_<mode>.json    the same facts, machine-readable
```

- **The log** has a header (source, resource settings), a line at every stage
  with the wall time of the stage it closes, the service's own log records from
  the worker, a **heartbeat every 60 s**, and a summary; a failed job carries
  its traceback.
- **The JSON** is rewritten atomically at every stage and heartbeat, not only at
  the end, so a job the kernel kills for memory still leaves the peaks it
  reached. It holds the stages with their wall times, **peak resident memory**,
  **peak spill**, the free disk, the **DuckDB file and WAL sizes**, the counts,
  the warnings and the error. A sampler thread reads the resources every 5 s and
  never touches the DuckDB connection.
- **Kept indefinitely**, also after the experiment is deleted: they are
  kilobytes, and the history of what ingests cost is the point.
- **Download** them with `GET /api/admin/ingest-logs` (the list, newest first,
  read from the folder, so it includes a table whose first ingest failed before
  any registry row existed, and `latest`, each table's newest job id) and `GET /api/admin/ingest-logs/{job_id}` (the
  `.log`; `?format=json` its summary). The Admin panel's Source files rows carry
  **Download log** and **JSON** links, including a table whose first ingest
  failed.
- **Live stage fields.** A running job (`GET /api/upload/{job_id}`) carries
  `stage_detail` ("part k of n" while the parts are written), the stage's
  elapsed time and the total elapsed time, which the panel shows.

The JSON is also the results file of the **planned server measurement**: ingest
one real 10× table on the server and keep its JSON before the hardware and the
spill cap are fixed (`calosrv_changes_10x.md`, §2.5, step 5). Until then the
10× ingest's spill (about 92 to 123 GB) and time (about 2.6 to 3.5 h) are
extrapolations from a 5× measurement, not measurements.

### Through the browser

The **Upload dataset** form lives inside the **Admin Settings** panel, between
the default-view form and the Automatic ingest section; there is no separate
header button any more, the header's **Admin Settings** button opens both. Its
fields are the experiment name, an optional display name, the `CREATE_NEW` /
`APPEND` mode, the event offset, the source — a file from this computer or one
already on the server — and **Replace** (`force_reingest`), with a **Clear
form** button that empties every field and re-arms **Upload & Ingest**. The
form streams a file to disk in 8 MiB chunks and hands it to a background ingest
job, polled for progress. The panel's **Close** button closes it; a running
upload or ingest survives closing the panel, and its report stays until
**Clear form** or the next open. Large uploads are permitted — external
collaborators have no shell access and this is their only route — but the form
warns that a browser upload cannot resume, and that ingestion needs about three
times a CSV's size, or five times a Parquet file's, in free disk space (the
worst case of the [free-space check](#free-space-check-before-an-ingest), with
the staged copy and the archive copy counted: an upload is always copied). The
form takes a single file; a dataset folder is ingested from the drop folder or
by **Already on the server**.

`CREATE_NEW` builds a clean, isolated experiment.

- **An existing name is refused.** Onto a name that already holds an experiment
  (in any state, including tables or an archive a crash left behind) it returns
  **409** unless **Replace** is ticked. That is `force_reingest=true` in the
  API and `--force-reingest` on the CLI.
- **Every check runs before the drop.** Replacing drops the old experiment
  before the new file is read, so a refused file never costs the experiment it
  would have replaced. A failure later in the load still does, and the form
  says so.
- **A queued name is refused even when forced.**
- **Replace stays destructive.** It drops the experiment before the new file is
  read, so a failure later in the load leaves nothing. When the file on the server has **changed** and the
  experiment should stay served meanwhile, use **Re-ingest** in Admin Settings →
  Source files instead: it keeps the old data until the new ones verify.
  Re-ingest needs room for both copies and, when there is not, answers 507 and
  points back here.
- **The form asks first.** Each of these, the file type and the naming rules
  are checked before a byte is sent.

`APPEND` adds rows, and is **rejected** if the incoming event numbers overlap
those already stored; merging two files that each number events from zero would
fuse distinct physics events. Enter an event offset to shift them clear. An
append must also match the schema of the experiment's archive.

**A file of no accepted schema is refused at once.** `POST /api/upload` and
`POST /api/ingest-local` check the CSV header, or the Parquet footer and its
typed columns, before a job is queued: a wrong-schema file is a synchronous
**400**, not a failed experiment minutes later, and a staged upload is deleted.
The problem body (`application/problem+json`) carries:

- `detail`: one sentence naming the missing and the unexpected columns against
  the schema the file most resembles, and the list of accepted inputs. "Most
  resembles" is judged by the columns that only one schema has, because the
  coordinates and `energy` say nothing about which was meant; a file that
  resembles none is reported against `hits_all_models`, which keeps the
  long-standing wording. A v37 file and a 29-column v2 aggregate get a sentence
  of their own;
- `expected`, the columns of that schema, and `found`, the file's own;
- `schema` (`name`, `version`, `kind`) and `accepted`, every accepted schema
  with its column count.

`GET /api/upload-info` lists the schemas the same way in `schemas` (each with
`name`, `version`, `kind`, `label`, `summary`, `n_columns`, `columns` and a
`note`) beside `accepted`, the one-sentence list. Its `schema` key still
describes `hits_all_models` alone, for clients that read only that.

### Rebuilding derived tables

An experiment's query tables are derived from its Parquet archive, and the
registry's `derived_version` records which layout built them (see
[Storage](#storage-duckdb-tables-and-the-parquet-archive)). An experiment built
by an earlier release is served as before, with the cards that need the newer
tables shut and the reason shown; a rebuild re-derives every table from the
archive without reading the source file again (for an archive that references
its source in place, the archive *is* that source, read where it lies):

```bash
docker compose exec calorimeter-dashboard \
    python -m calosrv.ingest --rebuild --table <name>
```

The same thing is `POST /api/admin/experiments/{name}/rebuild` and the
**Rebuild derived tables** button in the Derived tables section of
[Admin Settings](#admin-settings-the-default-view), which lists each experiment's
version and follows the job.

- **What a version-2 experiment gains.** Two-shower experiments are now at derived
  version **3** (`DERIVED_VERSION`; the other kinds stay at 1). A version-2
  experiment is **served as before, with every panel open**; its notice says a
  rebuild applies this release's rules, which are:
  - no hit has a direction within 1 µm of its shower's axis or entry point
    (`db/group1.py` `DIRECTION_FLOOR_MM`): φ is NULL there for a hit on the frame's
    z axis and θ for a hit at its origin, the sums skip it, and the means divide
    by the counts `n_phi_*` / `n_theta_*` of the hits that have one;
  - −0.0 is read as +0.0, and φ is `atan2(y + 0.0, x + 0.0)`;
  - the drag-preview sample is the hash sample of
    [Storage](#storage-duckdb-tables-and-the-parquet-archive);
  - a v2 archive's per-shower frames are rebuilt from the hits (the P₀ rebuild);
  - `proj_.ovl`, which nothing read, is not built.

  A version **below 2** still shuts the seven panels that need the Group-1,
  layer and profile tables, as before (`query/capabilities.py`).
- **The route** answers **202** with `{job, poll}` and runs on the ingest worker
  an upload uses, so one job runs at a time. It is a **404** for an unknown
  experiment, a **409** while a job for that name is queued or running (or while
  an archive part it would read is a broken reference: the source changed or is
  missing, and a Re-ingest comes first), and a **400** for an experiment with no
  archive to rebuild from. The Admin row's `actions.rebuild` says in advance
  whether the button is offered, and why not.
- **Atomic.** The rebuild runs in one transaction. Readers keep the old tables
  and the old registry row for as long as it takes, so the experiment stays
  served; it commits only if verification passes, and a rebuild that fails
  verification or raises is rolled back to exactly what was there. Until then
  the disk holds the old and the new derived tables side by side.
- **The CLI** hands the rebuild to a running server through that route and
  follows the job, as an ingest does, and opens the database itself otherwise
  (`--direct` forces that). `--no-sample` skips the preview sample.
- **Only the application's own demonstration experiment** (`experiment_baseline`)
  rebuilds itself at start-up when an earlier release derived it. A user's
  experiment never does: an operator rebuilds it. This matters for a deployment
  whose production experiment predates the new tables (derived version 1): it
  keeps serving, and the new cards stay shut until that rebuild is run.

### Comparing features with the aggregate

`python -m calosrv.ingest --compare-features HITS EVENTS` takes the names of a
single-shower hit experiment and an aggregated one. It compares, event by event,
the features the hit experiment rebuilds in SQL from its Group-1 sums with the
producer's own values in the aggregate: the 17 `calc_all_features_v3` features in
each of the three frames. The momentum, θ, φ, bin and hit count must be equal
exactly and the deposit to 10⁻¹². It opens the database itself (direct mode, so
with the server stopped) and needs no `--table`. Each feature's difference is
relative to the larger of the two values and of the feature's median magnitude,
so a centroid that is zero to rounding on both sides does not report an error
of order one. The exit code is 0 when every feature agrees to 10⁻⁹. Measured on
the electron files: 99,751 shared events, 249 in the hit file only (its
single-hit events, which the aggregate omits) and none in the aggregate only,
the worst feature at 5.2 × 10⁻¹⁴.

### Expected schema

Three schemas are accepted, one per kind of experiment (`db/ddl.py` holds their
columns and `db/schemas.py` their detection; both are the single source of
truth, and a header is checked against them before a byte is parsed):

| Schema | Kind (`kind`) | Holds | Columns |
|---|---|---|---|
| `hits_all_models` v1 | `two_shower_hits` | two showers per event; one row per hit, with three coordinate frames and three networks' predictions and per-hit CAM maps | 99 |
| `hits_all_models` v2 | `two_shower_hits` | the same, packaged by `tools/pack_hits.py`: v1 without 30 columns calosrv derives or rebuilds | 69 |
| `standalone_hits` v3 | `single_shower_hits` | one shower per event; one row per cell, with the cell's attributed particle | 21 |
| `standalone_events` v3 | `single_shower_events` | one shower per event as the producer's precomputed event features; no hits | 59 |

A **CSV** is recognised by its exact header, because the reader is positional:
the same names in another order are refused with a sentence saying so rather
than read into the wrong columns. A **Parquet** file is recognised by its set of
column names, in any order; pandas index columns are ignored. A file that is
neither is refused naming the schema it most resembles (see
[Through the browser](#through-the-browser)). The two layouts of
`hits_all_models` are one kind: v1 and v2 share 69 column names, so a file is
matched to the layout whose columns it has, and a file with a stray column is
reported against the nearer one. `GET /api/upload-info` lists both.

#### `hits_all_models` v1: two showers, 99 columns

In this exact order:

```
event_number, overlap, cellID,
x, y, z, x_local, y_local, z_local, x_trans, y_trans, z_trans,
energy, particle_origin,
earliest_contribution_time_A/B, incoming_momentum_A/B, incoming_momentum_bin_A/B,
incoming_theta_A/B, incoming_phi_A/B,
centroid_{A,B}_{x,y,z}, centroid_AB_distance            (and the same seven with
centroid_{A,B}_{x,y,z}_trans, centroid_AB_distance_trans  _trans and _local)
{angle,energy,segmentation}_{absolute,local,trans}_{pred,true,gradcam,gradcam_energy,shapcam,shapcam_energy}
```

Three coordinate systems per hit (absolute, the detector's own `x, y, z`;
*trans*, shifted by the hit's own
shower's entry point; *local*, then rotated by that shower's own R(θ, φ)), and
nine networks — three tasks × three input frames — each with a prediction,
its truth and per-hit Grad-CAM and Shap-CAM maps. Measured facts that shape
the service:

- **A cell shared by both showers is two rows**, one A and one B (1,629,316
  such cells on the production file). Only 422 rows remain labelled `'A+B'`;
  they sit at the origin of the per-shower translated and local frames and are counted
  with shower B. `cellID` is therefore not unique within an event, and row
  counts are not cell counts.
- **The segmentation truth is fractional** (E_A / E_voxel) on 45% of hits.
- **Angle and energy predictions are per shower**: one value per (event, A)
  and per (event, not A), stored in the event table rather than per hit. The
  angle networks predict θ only.
- **CAM maps are normalised per shower** (angle, energy) **or per event**
  (segmentation). Shap-CAM is signed, on [−1, +1].
- **`*_gradcam_energy` and `*_shapcam_energy` are archived and never
  plotted** (a [v2 file](#hits_all_models-v2-two-showers-69-columns) does not
  carry them at all). They are CAM × E_voxel rescaled per event or shower, so summing
  them over hits double-counts. The energy-weighted channels are computed
  from the raw CAM columns instead (see [Display channels](#display-channels)).
- **D is always `centroid_AB_distance`**, the absolute-frame 3-D centroid distance.
  `centroid_AB_distance_trans` / `_local` compare centroids expressed in two
  different frames and are not a separation (their correlation with D is 0.11
  and −0.001).

Types are pinned rather than sniffed. `energy` is DOUBLE, because per-hit
energies span fifteen decades and a single-precision accumulator loses the low
tail; every coordinate, centroid and model column is REAL. Empty fields are read
as NULL; rows with a missing coordinate or a non-positive energy are excluded
from the projections and counted in the ingest report.

#### `hits_all_models` v2: two showers, 69 columns

The layout `tools/pack_hits.py` packages (`db/ddl.py` `HIT_COLUMNS_V2`,
`db/schemas.py` `HITS_ALL_MODELS_V2`): v1's order with **thirty columns
removed**, by the decisions of 2026-11-28 (`calosrv_changes_10x.md`). The same
physics, 30 columns lighter: a 1.5 TB CSV becomes about 101 GB of Parquet
(60.6 B/hit), against 95 B/hit for the same table with all 99 columns
(`calosrv_changes_10x.md`, "In short").

| Left out of v2 | Columns | What calosrv does |
|---|---|---|
| The six exactly derivable columns | `incoming_momentum_bin_A/B`, `angle_{local,trans}_true`, `energy_{local,trans}_true` | **Added back in the archive's read view** (`DERIVED_ON_READ`): the bins as ⌊`incoming_momentum`⌋, each `_true` as the absolute-frame one. The packer checks each rule on every row before it drops the column. `momentum_bin` is therefore *derived when read*, and the ingest notice says so. |
| The 18 voxel-weighted maps | `*_gradcam_energy`, `*_shapcam_energy` for three networks × three frames (`NOT_CARRIED_V2`) | **Not rebuilt, and not read.** No panel reads them: the energy-weighted channels are computed from the raw CAM columns and the hit energy ([Display channels](#display-channels)), and the maps cannot be rebuilt, since the voxel membership they were scaled by is not stored. |
| The six per-shower frame columns | `x/y/z_trans`, `x/y/z_local` (`FRAME_REBUILT`) | **Rebuilt at ingest** (`ingest/frames.py`) from x, y, z, the energy and each shower's angles, by the rule `ingest/frame_checks.py` checks on a v1 file: P₀ is the energy-weighted (x, y) centroid of the shower's first populated layer, `trans` subtracts it, `local` applies R(θ, φ). The code is identical to `tools/pack_hits.py` `rebuild_sql`; the packer refused any file whose rebuild differs from the producer's columns by more than 0.01 mm, and the largest difference on full pion is 0.92 µm, against 48 mm cells (`calosrv_changes_10x.md`, §1). The manifest's `rebuild_check` block records it and the verification report carries it. |

The 69 columns, in file order:

```
event_number, overlap, cellID, x, y, z, energy, particle_origin,
earliest_contribution_time_A/B, incoming_momentum_A/B, incoming_theta_A/B, incoming_phi_A/B,
centroid_{A,B}_{x,y,z}, centroid_AB_distance            (and the same seven with _trans and _local)
{angle,energy,segmentation}_{absolute,local,trans}_{pred,gradcam,shapcam}
{angle,energy,segmentation}_absolute_true, segmentation_{local,trans}_true
```

- **Types** are v1's for every column carried, so no cast narrows anything: int32
  `event_number`, int16 `overlap`, int64 `cellID`, text `particle_origin`, double
  `energy`, float32 elsewhere. A Parquet file is read by name and may list them in
  any order; a 69-column CSV in this order is accepted too.
- **Values.** The packer stores **−0.0 as +0.0** in every two-shower float, and
  writes **NULL, not NaN**, where a value is legitimately undefined (the twelve
  centroid columns of an event with no shower A). calosrv reads either file the
  same way: a v1 file's −0.0 is normalised on read, and azimuths are
  `atan2(y + 0.0, x + 0.0)`, so a hit on the negative x axis has φ = +π whichever
  sign of zero it was stored with.
- **The direction rule** (both layouts, derived version 3). A hit has **no φ
  within 1 µm of its frame's axis and no θ within 1 µm of its origin**
  (`db/group1.py` `DIRECTION_FLOOR_MM`): 0.007% of the hits sit exactly on a
  shower's axis or entry point, where a stored coordinate of 10⁻¹³ mm is
  rounding noise and its direction arbitrary. φ and θ are NULL there, the sums and
  standard deviations skip the hit, and means and R̄ divide by the counts
  `n_phi_*` / `n_theta_*` in the event table (twelve columns: shower × frame ×
  φ or θ). With the rule one degenerate event still changes between the stored and
  the rebuilt frames, against 69 without it (`calosrv_changes_10x.md`, §1, A1).
- **Sorted.** Rows are sorted by `(event_number, particle_origin, z, cellID)`,
  each part holding whole events, so the archive is sorted (the ingest keeps
  the source order for two-shower data) and a filter can prune row groups by
  their `event_number` ranges.
- **v1 stays accepted.** A 99-column file ingests as it always did, and an
  experiment keeps one layout (its archive never mixes v1 and v2 parts), though
  a **Re-ingest** may change layout inside the two-shower kind.
- **The coordinates are said to be calosrv's rebuild.** The Event Inspector's and
  the 3-D event's coordinate notes say so for a v2 experiment, in place of "the
  file's own `x/y/z_local`".

#### `standalone_hits` v3: one shower, one row per cell, 21 columns

The producer's single-shower Geant4 hit file, in this exact order:

```
event_number, cellID,
x, y, z, x_local, y_local, z_local, x_trans, y_trans, z_trans,
energy, earliest_contribution_time,
incoming_momentum, incoming_theta, incoming_phi, incoming_momentum_bin,
particle_type, is_secondary, parent_type, daughter_type
```

The three coordinate systems are the same as the two-shower file's, per hit.
Types, and why:

- `x, y, z` and `earliest_contribution_time` are REAL. The producer writes
  float32 positions widened to float64, which single precision holds exactly,
  so the measured lattice is bit-identical to the production file's.
- The `_trans` and `_local` coordinates, `energy` and the incident kinematics
  are DOUBLE: they are genuine float64 values, checked against the producer's
  aggregate at 10⁻⁹, and `incoming_momentum_bin` is checked against ⌊p⌋ on
  integer boundaries that float32 rounding can cross.
- `incoming_momentum_bin` and `is_secondary` are UTINYINT; a Parquet BOOLEAN is
  accepted for `is_secondary`.
- `particle_type`, `parent_type` and `daughter_type` are free text. The
  vocabulary of `particle_type` is open (ions are written `PDG_100ZZZAAA0`),
  `daughter_type` is a `;`-joined list, and an empty field, the absent parent
  of a primary-tagged cell or an empty daughter list, is read as NULL.
- Archive parts are written `ORDER BY event_number, cellID`, so the filters
  prune row groups by zone map and the archive is deterministic.

Measured on the electron file (seed s1, 5,000 events per 1 GeV bin over 0–20 GeV
at `incoming_momentum_bin` 0–19; 11,436,422 rows, 100,000 events):

- **Its lattice is production's**: 212 × 104 × 60, the first layer at
  3662.4 mm, the cell footprint 48.27 × 48.60 mm.
- **73.83% of events have no primary-tagged row** (`is_secondary = 0`), 64–80%
  by momentum bin, so a missing primary is the usual case, not a data fault.
- **95.1% of events hold at least one hit behind their shower's entry plane**
  (`z_local < −10⁻⁶ mm`), carrying 3.98% of the energy.
- **249 events have a single hit**, whose spatial SDs are undefined.

Ingest verifies, among others, that `(event_number, cellID)` is unique, that
`incoming_momentum_bin` is ⌊`incoming_momentum`⌋ on every row, that each event
has one entry point P₀ and one set of incident kinematics, and that the local
coordinates are R(θ, φ) applied to the translated ones.

#### `standalone_events` v3: the event-level aggregate, 59 columns

One row per event, in this exact order:

```
event_id, incoming_momentum, incoming_theta, incoming_phi, incoming_momentum_bin,
num_hits, total_hit_energy,
width, height, depth, depth_range, volume, centroid_x, centroid_y, centroid_z,
  mean_r, std_r, max_r, weighted_r_mean, avg_theta, avg_phi, angular_spread
                                       (these 15, then the same 15 with _trans, then with _local)
numerical_density, energy_density      (then both again with _trans, then with _local)
energy
```

That is `core.calc_all_features_v3` from the physics group's `core.py` (kept in
`reference_ipynb_notebooks/`, which nothing imports), computed on raw z:
7 base columns, 15 features in each of three frames, two densities in each, and
a last column. `event_id` and `num_hits` are integers, the bin is UTINYINT and
every feature is DOUBLE. What the data are, measured on the electron file and
read from `core.py`:

- **The last column, `energy`, is a label and not an energy**: 1{p ≥ 2 GeV}.
  The archive keeps the file's name; the event table stores it as `energy_class`
  (UTINYINT). On the electron file 89,956 events carry label 1 and 9,795 label 0.
- **The aggregate is a censored sample.** It leaves out the 249 events with a
  single hit, whose spatial SDs are undefined: 99,751 of the 100,000 events
  remain, 4,807 to 5,000 per momentum bin (bin 0 loses 193), and the mean
  sampling fraction of bin 0 is biased high by +2.7% because single-hit showers
  deposit the least. It is never called balanced, and every panel on this kind
  says so.
- **Centroids are energy-weighted** (`core.py:491-497`); an unweighted `cx_mean`
  would be wrong. `std_r` and `angular_spread` use ddof = 1,
  `angular_spread = SD(θ) + SD(φ)`, and `num_hits` is the row count of the hit
  file. `width`, `height`, `depth` and `depth_range` are floored at 10⁻⁶ by
  `core.py`; ingest counts the values at the floor.
- **φ is circular and the file's `avg_phi` is its arithmetic mean**, so it is
  never read as a direction, and `angular_spread` carries the same flaw through
  SD(φ).
- **Ingest refuses duplicate `event_id`s** before any table is created (one
  event counted twice in every statistic) and reads a non-finite value as NULL,
  counted per column, never as zero.
- **The 29-column v2 aggregate, with its `gnn_*` node features, is not
  accepted**; the refusal says so.

An experiment of this kind has no hits, no lattice and no frames; what it
serves is in [What each kind serves](#what-each-kind-serves).

#### Parquet files, and what every schema shares

A Parquet column is read by name; only a CSV is positional. Each column is cast
to its pinned type, so a Parquet-sourced archive part is interchangeable with a
CSV-sourced one: the same types, readable together, appendable to each other.

- **Refused before anything is dropped,** naming the column:
  - a column missing, or an extra one (a pandas index column is ignored);
  - an incompatible type, such as text into a number or a floating-point event
    number;
  - integers outside the pinned range.
- **Narrowing is reported.** A DOUBLE column narrowed to the schema's REAL is
  noted in the ingest report. Float32 round-off is at most 2⁻²⁴ ≈ 6 × 10⁻⁸ of
  the value. Measured on the demonstration file:
  - lab `x, y, z` are exact, because the file prints float32 values;
  - momenta move by at most 5.9 × 10⁻⁷ GeV;
  - local coordinates move by at most 1.2 × 10⁻⁴ mm.
- **NaN.** In `hits_all_models`' twelve undefined-separation columns, NaN is
  read as NULL (as an empty CSV field is) and counted. In the aggregate a
  non-finite feature is NULL, counted per column. NaN anywhere else fails
  verification.
- **Scope.** A single file, or a [dataset folder](#dataset-folders-the-10-tables)
  whose manifest lists its parts; no globs and no hive partitions. DuckDB reads
  Parquet without pyarrow (`tools/pack_hits.py`, which writes the folders, is the
  one tool that needs it).
- **Encoding.** A packaged part is ZSTD level 9 with 1,048,576-row groups, and
  per column dictionary, PLAIN or BYTE_STREAM_SPLIT encoding (floats only). The
  read side is unaffected: decoding takes the same time as at ZSTD 3, within 2%
  (`calosrv_changes_10x.md`, §2.1), and only ingest reads these files; the query
  layer reads DuckDB tables. calosrv's own archive parts stay ZSTD 3.

The format is taken from the file's content, not its name. A Parquet file
begins and ends with `PAR1`, which also tells a half-copied file (no footer yet)
from a whole one, and a gzip or zip file is refused with a reason.

#### The z convention

Every file, the Parquet archive and every derived table keep the detector's
**raw z**, for both hit schemas: the first layer at z = 3662.4 mm, 60 layers
at 20.5 mm, on the one 212 × 104 × 60 lattice the two share. The producer's
aggregate was computed on raw z. Measured, raw z reproduces all 17
absolute-frame features to ≤ 10⁻¹¹ and `z − 3649` is off in every event, so the
Group-1 columns use raw z and reproduce the aggregate to ≤ 10⁻⁹ relative (worst
5.2 × 10⁻¹⁴ over 99,751 events).

`core.SHIFT_Z = 3649` mm (`ddl.CORE_SHIFT_Z_MM`) is only a **display offset**,
applied where a card quotes depth below the calorimeter front face and labelled
`z − 3649 mm` there: the absolute-frame z row of the statistics card, and the
Models page's `depth` feature. Volumes, densities and `centroid_z` stay raw,
and the drawer says so. The per-shower frames' z = 0 is unchanged: each
shower's first populated layer.

### What each kind serves

The kind decides the tables an experiment has and, through them, what the
interface can show (`query/capabilities.py` is the one owner of every gate):

| | `two_shower_hits` | `single_shower_hits` | `single_shower_events` |
|---|---|---|---|
| Input schema | `hits_all_models` v1 (99 columns) or v2 (69) | `standalone_hits` v3, 21 columns | `standalone_events` v3, 59 columns |
| Tables | `proj_`, `proj_…_s10`, `event_` (derived v3: 99 columns + Group-1 for both showers = 239, + 12 direction counts = 251; a derived-v2 experiment has the 239), `layers_`, `profiles_` | `proj_` (17 columns, species kept), `proj_…_s10`, `event_` (100 columns, Group-1 for one shower), `layers_`, `profiles_` | `event_` only (59 columns) |
| Showers | A and B (`'A+B'` rows count with B) | one, shower A | one, shower A |
| Filters | E₁, E₂, D | p (sent as `e1`) | p (sent as `e1`) |
| Frames | Absolute, Separation-Aligned (Translated, Local), legacy per-shower translated | Absolute, Translated (per shower, API `trans`), Local; no D-frame (it needs two showers) | none |
| Channels, networks | five channels, three networks | density only, no network | none |
| Page 1 | the 2 × 2 and all nine physics cards | the 2 × 2, whose plot 4 is the response grid, and all nine cards | a notice in place of the 2 × 2, and the five cards that read the event table |

A card the kind cannot serve is shut with the server's own sentence, never
filled with a substitute. [Page 1 for each kind of
experiment](#page-1-for-each-kind-of-experiment) says how the interface shows
that, and `GET /api/experiments` publishes every gate ([API](#api)).

### Storage: DuckDB tables and the Parquet archive

Ingest writes the source, CSV or Parquet, **once** into an immutable Parquet archive,
`${data_dir}/archive/<experiment>/part-<n>.parquet`, and builds the query
tables from it. (A Parquet file or dataset folder in the drop folder is the
exception: its manifest entry **references** the source in place instead of
holding a copy, [Archive by reference](#archive-by-reference).)

- **The archive.** One part per ingest, written as `part-<n>.parquet.tmp` and
  renamed into place, listed in a `manifest.json` that readers take instead of
  globbing. Every `COPY` uses `ROW_GROUP_SIZE 100000, COMPRESSION zstd,
  COMPRESSION_LEVEL 3`; `ROW_GROUP_SIZE` is a target, and DuckDB's parallel
  writer overshoots it by up to 2% (241 row groups of 11,448–102,040 rows on the
  production file, 2.7 GB). An append adds a part; `DELETE /api/experiments/{name}`
  removes the directory. Notebooks can read the archive while the server runs.
  A part is named by the largest index in the committed manifest plus one (0
  when there is none), so a re-ingest's new part never collides with the one it
  replaces.
  - **Dataset folders and references.** A dataset folder becomes one part per
    listed part, each recording `<dataset>/<part file>` as its source name; the
    manifest's `source_dataset` names the folder, its manifest digest, rows and
    events. A referenced part has no file here: its entry is `ref-NNNNN` with
    `source_root`, `source_relpath`, the size and a sampled digest, so no code
    that joins a part's name to the archive folder can name a source. Archive
    parts are deleted only through `unlink_owned` (below the experiment's
    folder, never a source).
  - **`manifest.json.next`.** A re-ingest writes its new part, then the manifest
    it will commit as `manifest.json.next` (atomically, with the `job_id` of the
    job), commits the database, renames the `.next` over `manifest.json` and
    deletes the old part. At every boot, before the experiments load, the
    archive is reconciled: a `.next` whose `job_id` equals the registry row's
    `source_info.job_id` was committed, so it is **rolled forward** (renamed into
    place); any other `.next` is **rolled back** (removed); and every
    `part-*.parquet` the committed manifest does not list is removed as an
    orphan. A folder whose manifest cannot be read is left alone. Each action is
    logged at WARNING. While the server runs with a `.next` waiting (the rename
    failed after the commit), a rebuild, an append or another re-ingest of that
    experiment is refused with 409 until a restart rolls it forward: each would
    otherwise read the old part, which no longer matches the tables.
- **The hot tables** live in `calorimeter.duckdb`, per kind (the
  [kind table](#what-each-kind-serves)). There is no `hit_` table any more. The
  production database measured 2.5 GB before Group-1, `layers_` and `profiles_`
  existed.
  - `proj_<name>` is one row per hit. Two-shower: 40 columns — lab lattice
    ordinals, the translated and local coordinates, energy, the 18 raw CAM
    columns, the segmentation fractions of the three frames. Single-shower: 17
    columns, the same names with the shower as shower A and the four species
    columns kept. Two-shower `proj_` is 39 columns from derived version 3, which
    stops building `ovl`, a column no reader used (40 before).
    - **The drag preview's sample is `proj_<name>_s10`**, a **hash sample** of
      (`event_number`, `ix`, `iy`, `iz`, `org`): a hit is kept when a murmur3-style
      hash of that key falls below ⌊f_s · 2³²⌋, so the sample is identical across
      ingests and storage orders (a Bernoulli sample was not, and at 10× it would
      have held 166 to 221 M rows). Its share is
      f_s = min(0.10, N_cap / N), N_cap = `CALOSRV_PREVIEW_CAP_ROWS` (10,000,000)
      and N the experiment's hits, so a table up to 100 M hits keeps 10% and a larger
      one about N_cap rows. The share is stored on the experiment
      (`sample_fraction`) and every reader scales by its inverse; an experiment
      built before the hash sample has none and reads 10%. Every payload from it
      is `exact: false`, and its notice names the rows and the cap.
  - `event_<name>` holds per-event additive sufficient statistics: for every
    network and frame on two-shower data, and on a single-shower hit experiment
    the shower-A names, the species and consistency counts and the incident
    kinematics. An aggregated experiment's is the file's 59 columns, with the
    seven base columns renamed to the shared names (`event_number`, `e1`,
    `theta_a`, `phi_a`, `e1_bin`, `n_hits`, `e_dep`) and `energy` stored as
    `energy_class`.
  - **Group-1 per-event columns** are appended to every hit kind's event table
    (from derived version 2 on two-shower data; version 3 adds twelve direction
    counts, `n_phi_*` and `n_theta_*` per shower and frame): per shower, `n_hits`, `e_dep`,
    `n_cells`, the hits and energy at negative depth, and Σ E·ρ and Σ E·ρ²;
    per shower and frame (absolute, translated, local), the x, y, z extremes,
    Σ E·x, Σ E·y, Σ E·z, Σ r, Σ r², its SD, the maximum r, Σ E·r, Σ θ, Σ θ² and
    its SD, Σ φ and its SD, and Σ cos φ, Σ sin φ. That is 70 columns per shower,
    named `{stem}_{shower}_{frame}` through `ddl.group1_column` and nowhere else.
    From them SQL rebuilds every `calc_all_features_v3` feature (`db/group1.py`).
    The SDs are stored `stddev_samp` values, because recovering them from Σr and
    Σr² loses about 10⁻⁵ to cancellation where a shower is narrow and far from
    the origin; ρ is the 2-D transverse radius √(u² + v²), never `core.py`'s 3-D
    `r_local`; the linear φ sums exist only to reproduce its arithmetic
    `avg_phi`.
  - `layers_<name>` has one row per (event, shower, own-shower layer `kt`):
    the deposit, the cell count and Σ E·u, Σ E·v, Σ E·ρ, Σ E·ρ² in the Local
    frame. `kt` is `round(z_trans / layer pitch)`, so a shower's layers count
    from its first.
  - `profiles_<name>` has one row per (event, shower, axis, bin): each shower's
    energy along its depth w (axis 0, bins of the 20.5 mm layer pitch anchored
    at w = 0) and its transverse radius ρ (axis 1, 10 mm bins 0–49 and an
    overflow bin, 50). It is the Local-frame footprint splat, k × k × k_z
    sub-deposits with k = 6 and k_z = 2 (72 per hit) over the 48.27 × 48.6 mm
    footprint and the layer pitch, rotated by R(θ, φ). Its `e_wneg` column is
    the part from hits at `z_local < −10⁻⁶ mm`, so the notebook's convention
    (drop those hits) is a subtraction rather than a second key. The comb is
    measured at ingest on the pooled profiles, against a threshold of lag-1
    < −0.10: none on the production file (+0.78 along w, +0.90 along ρ) or on the
    electron file (+0.80, +0.67).
- **The XGBoost analysis tables.** An event-level aggregate paired with shipped
  models also has six `xgb*_<name>` tables (`xgbrun_`, `xgbpred_`, `xgbfold_`,
  `xgbimp_`, `xgbbin_`, `xgbtree_`), written by the background analysis in one
  transaction and dropped with the experiment ([What it
  stores](#what-it-stores)).
- **The registry** (`experiment`) gained three columns, appended, so an older
  database migrates by `ALTER TABLE` alone. `derived_version` is the layout
  generation of the derived tables (a NULL reads as 1; the current ones are 3
  for `two_shower_hits` and 1 for the others, `db/schemas.py`
  `DERIVED_VERSION`; version 3 adds the hit-direction rule and its counts, reads
  −0.0 as +0.0 and drops `proj_.ovl`, and a version-2 experiment is served as
  before until [rebuilt](#rebuilding-derived-tables)). `capabilities` is JSON: what ingest measured that the API
  advertises, namely the cell footprint, the profile splat and its comb, the
  momentum-bin range and the rule it follows, the species facts and the
  aggregate's label rule. `source_info` is JSON (NULL on a row from before it
  existed): the provenance of the experiment's current data, which Source files
  compares with the file on disk. Its keys are `origin` (`drop_folder`, `local`,
  `upload`, `seed` or `cli`), `name`, `relpath` (to the origin's root, or null),
  `path` (as the server saw it, for display), `bytes`, `mtime_ns`, `digest`,
  `recorded_at` (UTC, seconds) and `job_id` (the job that produced the data). The
  **sampled digest** is a blake2b with a 16-byte digest over the size, the first
  1 MiB and the last 1 MiB of the file (the whole file when it is 1 MiB or less),
  taken by the ingest worker immediately before it reads the file, so a failed
  load still has it. It is a sample: a change confined to the middle of a file
  that keeps its size is caught only through its modification time, which is why
  a time that moved with an equal digest is reported as `touched` and not as
  unchanged. An append keeps the first file's record.
- **A stale derived version stays READY.** A two-shower experiment ingested
  before Group-1, `layers_` and `profiles_` existed has `derived_version` 1: it
  is served exactly as before, and bootstrap logs that a rebuild would enable
  the rest, with nothing heavy at boot. `capabilities.derived` in
  `GET /api/experiments` reports `{version, current, status, notice}`; the
  cards that need the newer tables (the two profile cards, the negative-depth
  block and, for the hit kinds, the feature explorer) are shut with that notice
  as their reason, and every other card works as before. A
  [rebuild](#rebuilding-derived-tables) is atomic. A ready experiment that lacks
  a table its kind needs is marked failed at start-up, naming the table.
- **Verification** is per kind (`verify`, `verify_single`, `verify_events`). For
  two-shower data it compares the archive's rows with the CSV's, confirms that
  P₀ is each shower's first-layer energy-weighted centroid (`p0_definition`),
  measures the two D-frame anchor definitions against each other
  (`anchor_residual`, a notice), and checks the
  data contracts the frames rely on: P₀ constant per shower (spread 0.00037 mm),
  the local coordinates equal to R(θ, φ) applied to the translated ones
  (residual 0.00066 mm), `z_trans` on whole 20.5 mm layers, the `*_true` columns
  equal to the own shower's momentum and θ, the split cells, the 'A+B' rows at
  the origin.
  A single-shower hit experiment is checked for the same frame contracts and
  for its own: unique cells, the bin rule, the species domain, the Group-1
  partition and the conservation of energy by the layers and profiles. An
  aggregated one is checked for its own consistency (the densities are the hit
  count and the deposit over the volume, the label follows 1{p ≥ 2 GeV}).
- **`python -m calosrv.ingest --rebuild -t <name>`** rebuilds the derived tables
  from the archive without re-reading the source file
  ([Rebuilding derived tables](#rebuilding-derived-tables)).

### Retired: the v37 schema

The 29-column `hits_with_gradcam_v37.csv` format is retired. An experiment
ingested under it is marked failed at start-up with the error
`unsupported schema (v37, retired): delete and re-ingest`; its tables are left
unread until it is deleted, and a retired demonstration baseline is reseeded in
the new format. The new file shares v37's lattice and incident kinematics, so
figures credited to production v37 below were measured on that file and are
kept with that provenance.

---

## Admin Settings: the default view

**Admin Settings** in the header opens a panel that sets what a new session
opens on:

- the experiment;
- the reference frame (the sidebar's two tiers composed into one list:
  *Absolute*, *Separation-Aligned (D-Frame) › Translated*, *Separation-Aligned
  (D-Frame) › Local*, and the legacy *Per-shower translated*, which has no
  sidebar radio);
- the reconstruction model;
- the display channel;
- the display mode;
- the density normalisation.

Choose them, or press **Use current view** to copy the sidebar, then press
**Save defaults**. **Open default view ↗** starts a fresh session to check the
result. The panel also holds the **Upload dataset** form (see
[Through the browser](#through-the-browser)) and shows the
[drop folder](#drop-folder-automatic-ingest)'s last scan, with live job status
and **Scan now**; its Derived tables section lists each experiment's
derived-table version and runs a [rebuild](#rebuilding-derived-tables); a
**Source files** section, between the two, compares each experiment with the
file it came from and re-ingests the ones that changed (below); its
**XGBoost model runs** section, after it, lists the [XGBoost
analysis](#the-xgboost-analysis) of every event-level aggregate and holds the
**Rescan models** action; its **Close** button closes the whole panel, and a
running ingest survives that.

Each setting resolves through four layers, highest first:

| Layer | Set by | Chip |
|---|---|---|
| URL hash | a link or bookmark carrying view state | — |
| Saved | the panel: `config.json` on the data volume, written atomically | "set here" |
| Environment | `CALOSRV_DEFAULT_*` in `docker-compose.yml` | "from environment" |
| Built-in | Absolute / segmentation / density / each frame's own display mode / selection; the oldest ready experiment | "built-in" |

- **Chips and Reset.** The chip beside every control names its layer. **Reset**
  removes the saved value, so the layer beneath shows through; like every
  change it takes effect on **Save defaults**.
- **Fallback.** A saved experiment that is not ready yields to the oldest ready
  one, and says so ("fallback").
- **Unavailable choices.** A frame, model or channel the chosen experiment does
  not serve is disabled.
- **Display mode.** The display-mode setting applies to the default frame.
  "Frame's own" keeps native in the Absolute frame and the Continuous Field
  elsewhere.

**Bookmarks never change meaning.**

- **Absent means built-in.** The interface writes into the URL hash every view
  value that differs from the built-in view, and omits the rest, so an absent
  key means "built-in".
- **Only an empty link takes the defaults.** A link with any recognised key
  opens exactly as written.
- **New links stand alone.** The first link a session writes records every
  non-built-in value, so it does not depend on the defaults either.
- **The built-in view is frozen.** It is `state.js` `DEFAULTS`, held equal to
  `calosrv/admin/schema.py` by a test. The team's view changes in the panel,
  never by editing the built-in values, which would silently re-read every
  saved link.

**Why the built-in view is the Absolute (detector) frame.**

- **It is the only frame computable from measured quantities.**
  - The legacy per-shower translated frame subtracts each shower's entry point
    P₀, recovered from its truth-labelled hits.
  - The Separation-Aligned Local frame also rotates by the truth (θ, φ).
  - The Separation-Aligned Translated frame — the D-frame — back-projects along
    the truth (θ, φ).
- **It carries the networks that apply to real data.** The network follows the
  frame, so the absolute-frame networks, the only ones whose inputs exist on
  detector data, appear only in the Absolute frame and the D-frame.
- **Any other frame can still be the team's default.** Choose it in the panel.

**Scope.** Saving never changes the view of the session that saved it. An API
call is still a function of its parameters: the defaults govern the interface's
cold boot, plus one API case, where a request naming no experiment opens the
default one.

**Source files.** The section after Automatic ingest lists every experiment
against the file it was ingested from. The `hf-sync` service updates `./ingest`
at every start, while an experiment keeps serving the data it was ingested from;
this section says which files moved on, and loads them when asked
(`GET /api/admin/experiments`, read-only; **Check again** reads it again). Each
row shows the experiment, its source file (hover: the full path, and the
recorded and current size and time), a state chip with one sentence of detail,
the newest ingest job's line, and a button.

- **A dataset folder is one row.** Its source is the folder (`<name>/`), the row
  shows its parts, its size and how many parts are present (`source.dataset`:
  `parts`, `bytes`, `present`, `incomplete`), and its fingerprint is the manifest
  digest plus the listed parts' sizes, so any re-packaging reads as `changed`
  without hashing a part. An incomplete folder says so and offers no Re-ingest.
  A file replaced by a folder of its name is `changed` with the sentence "Replaced
  by the dataset folder …".
- **Parts read in place.** An experiment whose archive references its source
  carries `reference {parts, state, detail}` (`ok`, `changed` or `missing`; each
  the first and last mebibyte of each referenced part are read once and reused while its size, times and inode are unchanged; Rebuild, Append and every commit read them again) and
  `actions.rebuild {available, reason}`. A `changed` or `missing` reference keeps
  the experiment served and blocks **Rebuild derived tables** and Append until a
  Re-ingest ([Archive by reference](#archive-by-reference)).
- **Logs.** Each row carries **Download log** and **JSON** links, the newest
  ingest job's log and its summary, including for a table whose first ingest
  failed ([Ingest logs](#ingest-logs-and-telemetry)); a running job's line shows
  its stage, `stage_detail` ("part k of n") and the stage and total elapsed times.
- **The state is told from a record kept at ingest.** The registry's
  `source_info` holds the file's size, modification time and a sampled digest
  (see [Storage](#storage-duckdb-tables-and-the-parquet-archive)); the file on
  disk now is compared with it. The file is `changed` when its size differs, or
  when the size is equal, the time moved and the sampled digest differs. A file
  whose time moved and whose size and sampled content did not is `touched`.
  The server hashes nothing but the first and last mebibyte, and only for that
  case. Experiments ingested before the record existed are compared by **size
  only**, and say so ("Recorded before source tracking: compared by size only.",
  `basis: legacy`). A later file date is no evidence of a change without a
  recorded fingerprint: the production files were rewritten as Parquet after
  their experiments were archived, at exactly the size they had. **Re-ingest**
  is offered for such a row only through the API's `force`; one re-ingest
  records the full fingerprint.
- **The five states, with the chip text the panel shows:**

  | State | Chip | Meaning |
  |---|---|---|
  | `changed` | **Source updated on disk** | size or sampled content differs from what was ingested |
  | `unchanged` | **Current** | size and modification time equal the record |
  | `touched` | **Timestamp changed; sampled content the same** | time moved; size and sampled content did not |
  | `missing` | **Source file not found** | no file of that name under the folder |
  | `untracked` | **Uploaded: no file on the server to compare**, **Demonstration dataset: ships in the image**, or **No source recorded** | an upload, the seed, or a row with no record and no matching file |

  A running job replaces the chip with **Re-ingesting**, **Retrying** or
  **Ingesting**, and a failed experiment shows **Ingestion failed**, whatever
  its file's state.
- **Re-ingest** (a ready experiment whose state is `changed`) is atomic. The new
  Parquet part is written beside the old one, the old tables are dropped and the
  new ones built inside one transaction, and the transaction commits only when
  the new data verify. Until then the experiment is **served from its previous
  data**; a failed verification or an error rolls back and leaves the registry
  row, tables, archive and `config.json` exactly as they were. It is refused,
  before a job is queued, when a job for the experiment is active, the file is
  still being copied (modified less than `CALOSRV_AUTO_INGEST_SETTLE_S`, 30 s, ago),
  the experiment was assembled from several files by append, or the file is not
  an accepted schema or not the experiment's own schema (a two-shower experiment
  may change layout, v1 to v2 or back). It needs free disk for the new tables and
  both copies of the archive that are copied, by the
  [free-space check](#free-space-check-before-an-ingest), which a referenced
  source does not charge for its archive: when there is not enough, the answer is
  **507** and points to Upload → Replace, which drops the old copy first. The worker checks again that
  the experiment is still the one the request saw: if another job (an upload
  with Replace) rewrote it meanwhile, the job fails with "changed since the
  re-ingest was requested; nothing was done." In the one window after the
  commit, if the archive's manifest cannot be switched, the job says the new
  data **are committed** and the next start completes it; until that restart a
  rebuild, an append or another re-ingest of it is refused with **409**
  ("half-finished").
- **Retry ingest** (a failed experiment) drops the partial tables and archive
  and ingests the file again, from the same folder, with no upload.
- **What is kept** through either: the experiment's name, its display name, its
  `created_at` and the Admin defaults that name it.
- **When a job finishes**, the panel and the page refresh: the experiment menu,
  the Derived tables and XGBoost model runs sections, and the experiment's
  analyses are queued again. The server's caches for the experiment are emptied.
  This holds for a re-ingest or retry started in another tab or before a reload:
  the panel follows every such job it sees running. A row whose file is still
  being written is read again once the settle time has passed, so its
  **Re-ingest** button enables itself.
- **Nothing is re-ingested automatically**: not at a boot, not by **Scan now**,
  and not by the sync. A button here, or the API route below, is the only way.

**XGBoost model runs.** Below the Derived tables, a section lists the models
folder and, per event-level aggregate experiment, its pairing with the shipped
models (species, seed and the two model files, or the reason none pairs) and
where its [analysis](#the-xgboost-analysis) stands: queued; analysing, with the
step it is on (*n* of 18); done, with its duration; failed, with the error; stale,
with what changed; waiting for the experiment; or not paired. A task whose
training split was not reproduced is named on the row, so a "done" analysis never
hides it. The list is the read-only `GET /api/admin/model-runs` (its **Refresh**
button reads it again, and it polls itself while an analysis is queued or
running). The panel reads only the shape the route serves: `runs[]`, one entry
per experiment with its pairing and its analysis flat on it, the step shown as
"*n* of 18: step label" (`step`, `steps`, `step_label`) and the duration from
`duration_s`. The older shapes it once read defensively (a bare array, nested
`pairing` and `analysis`, `seconds`, a 404 "not available in this build") are
gone, and `tests/test_js_admin_model_runs.py` pins the reader against the
recorded body. **Rescan models** is `POST /api/admin/model-runs/scan`: it rescans the
folder, re-pairs every aggregate, compares each stored analysis with everything
it was computed from, the feature and label values included, and queues every
missing or stale one; a failed analysis whose inputs have not changed is left
alone, and one already queued or running is never queued twice. **Re-analyse** on
a row (`POST /api/admin/model-runs/{table_name}/analyse`) queues that
experiment's analysis even when the stored one is current, and is disabled while
one is under way. The Models page has no Admin Settings of its own; its link goes
to `/?admin=1`.

**Trust model.** No endpoint of this service is authenticated, and the panel is
no exception. Like upload and delete, it is open to anyone who can reach the
port, which compose publishes on all interfaces. Keep the port on a trusted
network.

## The interface

**Two pages, one API and one view state.** *Physics* at `/` holds the 2 × 2
diagnostic of the next sections with the [physics section](#the-physics-section)
below it. *Models* at `/models` holds the network and feature analysis, the XGBoost
model views and the 3-D views, and is documented in [The Models
page](#the-models-page). The header's page tabs link between them, and each link carries the
view: its `href` takes `location.hash` when it is clicked, because the interface
writes the hash with `history.replaceState`, which fires no event. Both pages
read the same `/api/experiments` catalogue and the same hash. Admin Settings
live on the Physics page: the Models page's link to it goes to `/?admin=1`,
which opens the panel there and then drops the query. Everything below on the
Physics page applies to the three kinds of experiment alike, except where
[Page 1 for each kind of experiment](#page-1-for-each-kind-of-experiment) says
otherwise.

**Header** — two rows on every page. The bar holds a sidebar toggle (one icon
button, `#sidebar-toggle`, reporting `aria-expanded`) beside the page's name,
the page tabs at its centre, and at its end a compute badge showing the active
`DUCKDB_MEMORY_GB` and thread count, the theme toggle and the **Admin
Settings** button, whose panel also holds the upload form. Under the tabs, the
context row holds the experiment dropdown in one centred pill, with the
exact/preview badge beside it; on the Methodology page the pill names the view
the article's links open. The dropdown has a row of its own because a native
`<select>` is as wide as its longest option, and an auto-ingested experiment
is named after its file stem: on a one-line header it pushed every control
after it past the window. The bar is one line from 951 px up; from 761 to
950 px the tabs take a centred line of their own under its two groups, so they
keep the pill's centre line, and narrower still the bar wraps rather than
overflow.

**Sidebar** — filters for E₁ (`incoming_momentum_A`), E₂ (`incoming_momentum_B`)
and D (`centroid_AB_distance`), combined with chained boolean AND and debounced
by 150 ms; a two-tier **Reference Frame** control — a primary radio
*Absolute (detector coordinates)*, the default, or *Separation-Aligned
(D-Frame)* (`name="frame-view"`, values `absolute` | `aligned`), and under the
latter a nested radio *Translated* or *Local (shower-fixed)*
(`name="frame-sub"`, values `canonical` | `local`); entering Separation-Aligned
lands on Translated. The legacy per-shower translated frame has no radio: a
`#frame=trans` link or a saved admin default opens it and reveals a hidden
*Per-shower translated (legacy)* sub-option while it is active. The stored
value, the URL hash (`#frame=lab|canonical|local|trans`) and the admin
`default_coord_system` stay the flat four-value frame key, and `js/labels.js`
`FRAME_TREE` is the one definition of the tree (see
[Reference frames](#reference-frames)) — with a caption stating what the frame
does; the display-mode and resolution control, whose labels, default and hint
follow the frame (see [Display modes in the Separation-Aligned frames](#display-modes-in-the-separation-aligned-frames));
the five-way **display channel** selector (see [Display channels](#display-channels)),
under which a **Density normalisation** radio (relative to this selection's
peak, or to the dataset peak) appears in the co-registered frames, where it
replaces the lock-scale checkbox; the **model** selector, which drives both the
CAM channels of the spatial panels and the metric cards; and the
[metric cards](#model-performance-cards); under the Reference Frame caption a
**Compare frames side by side** checkbox. The page has two subpages, *Entire
selection* and *Event viewer*, each with its own sidebar groups, status bar and
requests (see [The Physics page's two subpages](#the-physics-pages-two-subpages)).
The **Event Picker** group (an event number, Prev / Next within the candidates, a
shower radio, *Pick for me* and *Most tilted*; see
[The Event Inspector and the compare-frames view](#the-event-inspector-and-the-compare-frames-view))
belongs to the Event viewer, and so does the **Particle Filter** block above it
(`#group-particle`; see [The particle filter](#the-particle-filter)): a
momentum slider p in GeV and an incident polar angle slider θ in degrees, which
narrow only which events the pickers offer. The Models page carries the same
block on Views.
Every control travels in the URL
hash — `frame`, `channel`, `model`, `rho_norm`, `anchor`, the four per-frame display
modes (`display_lab`, `display_trans`, `display_local`, `display_canonical`),
`compare`, `psub`, `event`, `shower` and the four particle keys (`particle_p_min`,
`particle_p_max`, `particle_theta_min`, `particle_theta_max`)
among them — and a link carrying an unknown value for any enumerated control
falls back to its default rather than to a 422. **Old canonical links:** the
D-frame (`frame=canonical`) used to be the default, which a link never wrote
down, so such links now open in the Absolute frame; add `#frame=canonical`.

**Collapsing the sidebar.** The header's icon button collapses and re-expands
the configuration sidebar. The state is kept in `localStorage`
(`calosrv.sidebar`), never in the URL: a bookmark must not carry layout. The
grid tracks snap — no CSS transition — and every chart re-lays itself out
synchronously once the class has toggled, so the XY panel stays 1:1 px/mm at
the new width rather than measuring a half-way geometry.

**The theme toggle.** The header's sun or moon button switches between the
dark and the light theme. With nothing stored it follows the OS. See
[Light and dark themes](#light-and-dark-themes).

**The Marks toggle.** Each spatial card (XY, YZ, XZ) carries a **Marks**
button (`data-toggle-marks`, `aria-pressed`). One click hides every mark drawn
over the raster: the anchors, the centroids, the ensemble and windowed axes
with their wedges, the centre of deposited energy, the trajectories and the D
vector. The shower core then reads unobstructed; a second click brings them
back (Martin's directive of 2026-10-30). The panel redraws from the payload in
hand (`ProjectionPanel.setMarksShown`), with no request, at the displayed
window. The raster, the axes, the colour bar and the calorimeter faces stay.
The choice stays with the card across selections, frames and themes, but not
across a reload, and it never enters the view state or the hash. An export
follows it, and the drawer's *Marks and legend* section says when the marks are
hidden.

**A chart remembers its legend** (Martin's reports and approval of
2026-11-11). A series switched off on a chart card's legend stays off across
every repaint: a theme switch, a card control, a new payload, a relayout. It is
the panel's own (`legendSelected`), never in the view state or the hash. Every
`ChartPanel` keeps it, and so does Page 1's energy card (`EnergyPanel`), through
the same helpers (`chart_panel.js` `listenToLegend`, `setOptionWithLegend`).
- Every repaint is `setOption(…, {notMerge: true})`, which used to drop it.
- While anything is off, and on the repaint a legend click asks for, the panel
  clears the chart before the new option. ECharts 5.5.1 otherwise diffs a
  hidden custom series against elements the legend detached and throws halfway
  through the render, drawing a hidden series' points without its lines when
  the next option has fewer windows.
- **A switched-off entry takes every mark of it along, on screen as in an
  export** (legend-sliders, Martin's request of 2026-11-17). ECharts' legend
  filter hides only the series named after the entry, so its companions (an
  interval, a dispersion, a mean, a "(clipped)" caret, an events-beyond caret,
  a bin readout naming every series) and text of its own (the resolution
  card's end labels and note-band values) used to stay on screen. Every
  builder now reads one legend context (`chart_panel.js` `hiddenEntries`): a
  paint sets it for the names the reader switched off (`screenBuild`), an
  export for the names it leaves out, and a legend click repaints the card at
  the next frame, keeping a scrolled legend's page. The screen keeps the entry
  in its legend, greyed, carried by one of its own series so a click brings it
  back; only an export drops the entry and its row. With nothing switched off
  a paint builds once, exactly as before.
- **The catalogue card lays its rows out without a switched-off frame**
  (review R2-7): its facets drop the frame's rows, labels and height, so no
  empty, unlabelled slot is left, on screen (the card shrinks and grows back)
  and in the export; the axes never move.
- A hidden entry is drawn in a legible grey, where ECharts drew it in the
  border ink (1.33:1 on the dark card): the faintest tint of the muted ink that
  clears 4.5:1 on the card, `#808993` on the dark card and `#6e7780` on the
  light one, for its text, its swatch and a line series' swatch line. The ink
  is laid only while something is hidden; the click that hides an entry merges
  it into the legend on show at once.
- The card's Details drawer names the hidden series, first in *Marks and
  legend* (on the energy card, in a section of that name before *Reading the
  density axis*), and a legend click rebuilds an open drawer. It is the
  reader's own choice, so it raises no hazard.
- An export leaves the hidden series out together with their legend entries,
  their companion marks and any canvas text that names them, and lays the
  legend rows out without them; it greys no entry (res-emax, Martin's
  decision, 2026-11-17, replacing the greyed entry of 2026-11-11). This holds
  for every chart export on both pages.

**The Details drawer.** The four on-card footnotes are gone. Each card has a
**Details** button — its title row is clickable too — that opens a right-hand
drawer (`<aside id="inspector">`, `js/shell.js`) with that panel's methodology
and statistical disclosures in sections: *Selection*, *What is drawn*,
*Disclosures*, *Marks and legend*, and for the energy panel *Reading the
density axis*. `js/panel_notes.js` builds them from the same pure functions
that wrote the footnotes — `frame_views.js` `footnotes()`,
`export/disclosure.js` `figureDisclosure()`, `exportLegend()`, `caption.js`
`describeSelection()` / `describeView()` — so nothing a footnote said has gone
anywhere else. The Details button is the keyboard trigger: it reports
`aria-expanded`, Escape closes the drawer, and focus returns to it. It carries
a warning dot when the panel holds a hazard a reader should not miss — a
provisional fitted range, a measured comb, a sampled preview, an empty frame;
on the energy panel a low-statistics series, a clipped energy range or
uncalibrated energies. Opening the drawer narrows the chart column, and every
panel re-lays itself out. Still on screen without opening it: ρ_ref and a
**Clipped** readout in the status bar (`#stat-clipped`: the entry panel's
cells clipped to the ends of the colour ramp in the Absolute frame, or its
bins below the display floor in a co-registered frame), the energy card's
low-statistics notices (`#energy-sparse`, which also carry the energy-axis
clipping note), and the sidebar's ⓘ dots (the comb and frame notices).

**One slider style** (legend-sliders, 2026-11-17). Every range input on the
three pages draws one track and one thumb (`css/controls.css`): a 4 px track in
`--range-track` (`#6e7681` dark, `#818b98` light) and a 14 px disc in the text
ink with an accent rim. The browser's own track was 1.44:1 on the dark card and
1.15:1 on white; the token clears 3:1 on every ground a slider sits on (dark:
3.52:1 on the card, 3.77:1 on the sidebar; light: 3.45:1 on white, 3.24:1 on
the canvas). A single slider draws no filled part, in either engine: its thumb
and its readout carry the value. The dual filter sliders keep their own track
and accent fill, the track in the same token; the fill is 2 px taller than the
track, so the selected interval's edges stand against the sidebar (the accent
and the track are only 1.8:1 apart).

Each filter carries **both a numeric pair and a slider, on one shared grid**.
The slider's integer domain *is* the numeric step — 0.05 GeV for the energies,
1 mm for D — with the range snapped outward to whole multiples, so typing 2.05
and dragging to 2.05 reach the same value and the URL needs no rounding. (The
earlier fixed 1000-step slider put one step at 0.0196 GeV, so a typed 2.05 could
only land on 2.0455.) Typing a lower bound above the current upper bound pushes
the upper one along rather than swapping the two.

Persistent explanations — the staggered-lattice comb, the depth-lock caveat, the
undefined-D count — appear as **ⓘ popovers beside the control they concern**.
The banner across the plots carries only transient, actionable messages and can
be dismissed; dismissal is keyed by message text, so a warning re-sent on the
next response stays dismissed.

**2×2 canvas**

1. **XY Projection — shower entry.** The entrance slab (first six sampling
   layers, 120 mm from the front face at z = 3662.4 mm). Centroid markers and the
   labelled separation vector D. Locked to a 1:1 metric aspect so D can be read
   off the picture.
2. **YZ Projection — longitudinal evolution** along depth.
3. **XZ Projection — lateral profile**, sharing the YZ colour scale so the two
   are directly comparable.
4. **Reconstructed energy vs. separation D**, with layered Gaussian fits,
   isolated-shower reference markers, and an embedded (μ, σ) table.

In a co-registered frame the three spatial panels are retitled and their axes
carry the frame's own symbols, with their meaning spelled out, so a reader
cannot mistake a co-registered picture for detector coordinates:

| Frame | Panels | Axis symbols |
|---|---|---|
| Absolute | XY / YZ / XZ | x, y, z |
| Separation-Aligned › Translated (the D-frame, API `canonical`) | D–Y′ (the server's X′Y′) / Y′Z′ / X′Z′ | the entry panel's horizontal axis is written **D**: the signed x′ coordinate along the A→B separation, with the anchors at D = ∓⟨D_entry⟩/2 and tick values in mm; y′ normal to the shower plane, z′ from the front face; the depth panels keep x′, y′, z′ |
| Separation-Aligned › Local (API `local`) | u–v / v–w / u–w | u, v lateral; w depth along the incident direction |
| Per-shower translated (legacy, API `trans`) | Δx–Δy / Δy–Δz / Δx–Δz | Δx, Δy from the shower's entry point; Δz depth from its first layer |

The server sends the symbol with each axis; the name stays `x`, `y`, `z`, and
the server's symbols and panel names (X′Y′, Y′Z′, X′Z′) are not renamed. The
D label is the one client-side exception, made in `js/axis_symbols.js` and
read from there by every consumer that names the axis — the axis title, the
hover readout, the window phrase, the drawer's provenance line, the centroid
tooltips — so the screen cannot disagree with itself about what the axis is
called. Each panel's Details drawer carries every disclosure the frame
generates; see
[Separation-Aligned (D-Frame): the Translated view (API canonical)](#separation-aligned-d-frame-the-translated-view-api-canonical) and
[Per-shower frames: Local, and the legacy translated frame](#per-shower-frames-local-and-the-legacy-translated-frame).

All three spatial panels **scroll to zoom and drag to pan**, with an *Auto-fit
RoI* button that frames the box holding 99% of the selected energy (bounded by
energy percentile, not by the outermost hit, so one stray cell cannot define the
view) and a *Reset*. A wheel notch scales both spans by the same factor about
the cursor, and the 1:1 metric aspect holds at every zoom — verified at
4.974 mm/px on both axes after four wheel notches. When the selected showers
already span the detector, as most multi-event selections do, the fit says so
rather than appearing inert.

**Zoom on an isometric panel** (`panels/projection.js`: `shapeToCard`,
`cardAspect`, `clampView`, `buildOption`). The plot is letterboxed from the
*displayed* window — the full extent at rest, the zoomed window when zoomed —
not from the full extent, so 1:1 holds whatever the window's shape. A zoomed
window (wheel, *Auto-fit RoI*, a zoom kept across a selection, a relayout or a
Longitudinal Channels band change) is shaped to the card's own plot aspect
within the extent: the narrow span is widened about the window's centre until
the span ratio is the card's, each span capped at the extent's. Zooming into a
strip therefore grows the plot into the card until the full y′ extent is on
show, and a zoom out ends at the full extent with the letterbox restored. A
pan keeps both spans. On the Absolute XY panel, a square face in a wide card,
the first notches zoom y while x stays full and the plot widens to the card.
Measured on the electron file with D ≥ 80 mm (N = 889): the D-frame entry
strip, ±2,380 × ±140 mm, is 439 × 26 px at rest and 439 × 70 px after six
wheel notches, showing x′ ±880 mm with the full y′, at 0.249 px/mm on both
axes.

### Overlay and layout behaviour shared by every frame

These fixes were found while reworking the D-frame panels. They were applied
to the Absolute frame too. The `lab` *server* payload did not change: the
golden test pins it byte for byte.

- **The colour bar colours the raster and nothing else** (`visualMap`
  `seriesIndex: 0`). Without a series index ECharts coloured *every* series by
  its data value. So the lab's pink and blue centroid diamonds came out in
  whatever ramp colour their coordinates mapped to, measured as a fill of
  `rgb(253,231,37)`, the top of Viridis. They are pink and blue again.
- **Every overlay line that names its quantity now shows its tooltip.** A
  `line` series drawn with `symbol: 'none'` never fires an item tooltip, so the
  wording CLAUDE.md requires was attached and never seen. These lines are now
  custom series from `static/js/panels/marks.js`: the spread bar, the
  separation rule, the ensemble axes, the depth-face rules and the lab's
  measured shower axes. Two settings in those series are load-bearing:
  - `clip: true`, because a custom series is unclipped by default and would
    run out of a zoomed plot across the axes;
  - `style.fill: 'none'`, because otherwise zrender fills the path. The hover
    test then covers only the 1 px stroke instead of a ±2.5 px band.

  The lab's dashed incident trajectories stay silent.
- **The bin readout answers everywhere, and an overlay adds to it on its ink.**
  The raster is `silent`, so any element under the pointer is an overlay. But a
  mark's hit area is wider than its ink: the open anchor rings hit-test their
  whole 13 px disc on the shower cores, a face rule's ±2.5 px band covers most
  of a 6.6 px first or last layer, and the axis lines run through the cores.
  Standing aside for every hit target hid the bin readout, the only place the
  exact top-k values and the below-floor wording appear, over the brightest bin
  in 10 of 12 panel × selection cases. So `marks.js: onInk` tests the pointer
  against the drawn ink: within half the stroke plus 1 px of a line, on the
  outline of an open marker, anywhere on a filled one. Off the ink the handler
  shows the bin alone. On the ink it shows the overlay's own text, read from its
  series, followed by the bin. The ensemble wedges are silent, because at small
  N they are wide areas over the data (the N = 3 Y′Z′ envelope spans
  −1172…+636 mm of a ±720 mm window). The bin readout names the wedges the
  pointer is inside instead, each with its quantity: the dispersion band as
  ± the sample SD of the per-event slopes, and the envelope as the 95% interval
  of the mean. Measured on production v37 over five selections: the brightest
  bin of each of the 15 panels shows its readout, and so do all 63 points of a
  9 × 7 grid over each plot; anchors, rules and axis lines still name
  themselves when hovered on their ink.
- **Tooltips are never clipped, and explanations leave the panel they explain.**
  A hover readout used to be cut off where it met the left sidebar. Measured in
  Chromium with the real stylesheet, it was clipped rather than stacked under
  the sidebar: `.main` is an `overflow-y: auto` scroll container, and a tooltip
  that ECharts flipped left of the pointer was cut at its padding box, 41 px
  short. The first fix, `confine: true`, kept every tip inside its own chart.
  But that pushed a rich tip back over the plot it explains. On a centroid, an
  overlay's explanation sits above the bin readout, about 360 × 180 px. Such a
  tip covered a median 35% of the plot area at 1600 × 900, up to 98% at
  1280 × 800, and often sat on the pointer.

  Every tip is now mounted on `#tooltip-layer`, a `position: fixed`,
  viewport-sized layer outside `.main` (`index.html`, `layout.css`). Nothing
  clips it there, and it draws above the sidebar and the header. The layer is
  fixed rather than plain `<body>` because ECharts hides a tip without moving
  it: on `<body>`, a hidden tip left near the old bottom edge made the document
  taller once the window shrank.

  One placement module (`static/js/panels/tooltip.js: placeTooltip`) decides
  where a tip goes, by the kind of tip rather than its size:

  - **The plain bin readout stays beside the pointer, up to 20% of the plot.**
    That is the coordinates and the bin's value: right of the pointer, or left
    at the edge. It sits there only where the box covers at most 20% of the
    hovered plot's area (`READOUT_SHARE`, `panels/tooltip.js`). A readout that
    would cover more leaves the plot and is placed as an explanation is, below.
    The cap is on overlap, not on size, so every Page 1 readout that already
    met it stays exactly where it was; on the Models page's paired projections
    the five-line readout covers about a third of the plot mid-panel, so it
    leaves. Near a plot's edge, where less of the box overlaps, it may still sit
    beside the pointer. Every `ChartPanel` readout on both pages follows the
    same rule.
  - **Every explanation leaves the hovered chart.** That covers a mark's or an
    overlay's explanation, and every tip on plot 4. It goes to the side with
    the most room: over the neighbouring panel in the two-column layout, or
    above or below in the one-column one. It stays inside the visible content
    area, then the viewport.
  - **With no room anywhere**, an explanation goes outside the plot area, and
    as a last resort to the position that covers the least of the plot.

  A threshold on the readout's own size was tried first and dropped: readout
  sizes straddled it from bin to bin, so the readout jumped to the next panel
  and back as the pointer moved. The 20% cap above is measured on the box's
  overlap with the plot, which leaves a Page 1 readout where it was. The side
  follows the layout, not the pointer. A tip neither
  glides (`transitionDuration: 0`) nor lingers (`hideDelay: 0`), and it hides
  when the content scrolls.

  One ECharts internal is involved. zrender caches the chart's client
  transforms on `___zrEVENTSAVED`, and a scroll followed by a drag once left one
  of them stale, drawing a tip 120-240 px from its place. The cache is
  dropped before every placement, and a test pins it in the vendored bundle.

  Measured on the demonstration data over 3,039 tooltips, at four viewports
  from 1024 × 768 to 1920 × 1080 in six views, before the 20% cap was added:

  - all 2,646 plain readouts sat beside the pointer;
  - none of the 393 explanations covered any part of its chart;
  - no tip was clipped, covered, off-screen or on the pointer.

  The opt-in Playwright test (`CALOSRV_BROWSER_TESTS=1 pytest
  tests/test_browser_tooltip.py`) asserts those properties, and since the cap
  it also asserts that a readout beside the pointer covers at most 20% of the
  plot and that one which left does not overlap it; `tests/test_browser_models.py`
  holds the Models page's paired projections to the same cap
  (`PROJECTION_READOUT_SHARE`). It hovers a 9 × 7
  grid, a row sweep and every centroid and anchor marker, on all four charts,
  in all four frames, at 1600 × 900, 1280 × 800 and 1024 × 768. It also
  replays three cases on their own: a scroll then a drag, a window that
  shrinks, and a scroll while a tip shows.
- **Auto-fit RoI weights bins by energy, not by colour code.** Codes are
  monotone in energy but not proportional to it. On the three-decade D-frame
  ramp a bin a tenth as bright as the peak carried two thirds of the peak's
  weight, so the "99% of the energy" box swelled towards the halo. On an
  isometric panel the fitted box is now slid inside the panel rather than
  truncated at its edge, so it keeps 1:1.
- **The isometric letterbox follows the container, not only the window.** Each
  panel has one `ResizeObserver`, debounced to an animation frame. On a resize
  it rebuilds the option from the retained payload and view, and the depth
  panels re-decide whether they can be drawn isometric. `chart.resize()` alone
  left a stale letterbox. Measured: shrinking a card from 234 to 160 px now
  keeps 1:1.

### Direction overlays on the depth panels

This section describes the **Absolute (detector) frame**. In the D-frame (next
section) both overlays give way to two ensemble axes; the legacy per-shower
translated frame draws the individual trajectories from the origin and nothing
else; the Separation-Aligned Local frame draws no direction at all (see
[Per-shower frames: Local, and the legacy translated frame](#per-shower-frames-local-and-the-legacy-translated-frame)).
In the Absolute frame the two overlays are complements, and only one is honest
at a time.

*Selections of 50 events or fewer* get the **individual incident trajectories**,
projected from each event's centroid and (θ, φ) across the fiducial depth.

*Larger selections* get the **centre of deposited energy per depth layer** —
the energy-weighted transverse centroid of the selection's summed deposit in
each layer, measured from the binned data on screen. It is a property of the
summed picture, named as such on the panel and in the drawer, and never a
direction: over many events struck at many places it traces the pooled centre
of the deposit at each depth.

> **No averaged trajectory is drawn over the whole face.** Azimuth is circular,
> and its mean resultant length R̄ is 0.012 over the full dataset, 0.042 for a
> 122-event window and 0.178 even for 7 events: the direction is near-uniform at
> every reachable selection size, so an "average" would point somewhere
> arbitrary while looking authoritative. The panel states the measured R̄
> instead. For the same reason the energy centre is withheld below the
> trajectory threshold — averaging the position of a handful of showers that
> sit in different places has no common centre to converge on.

**Where the directions point.** The azimuth is uniform over the face, but not
random. Measured on the production event table (`overlays.pointing`, printed
on the depth panels and in their drawers): every shower's incident direction
points back at the detector origin — its azimuth equals the azimuth of its own
position, φ = atan2(y, x), with a resultant length of 1.000, and tan θ · z = r
(the 3-D centroid's r / tan θ is 3,860 mm against its own z of 3,892 mm). The
residual against the radial line through the centroid is 1.8° SD. The azimuth
is uniform only because the entry positions are; conditioned on position it is
nearly deterministic.

**The windowed ensemble axis** (`GET /api/window-axis`,
`query/window_axis.py`) follows from that. When a depth panel is zoomed to a
transverse window narrower than the detector, the client asks for the selected
events whose entry point — the 3-D centroid back-projected to the front face
along its incident direction, as the per-event trajectories are drawn — lies in
the window, and draws their **mean trajectory** through their mean entry point
(dashed), the **sample SD of their per-event trajectories at each depth** as an
uncapped band (entry spread, slope spread and their covariance, exact at nine
depth stations) and the **Student-t 95 % interval of the mean** as a thin
envelope — two quantities, two marks, each named in its tooltip. Measured on
production in 300 mm windows of the entry position: 262 windows hold 20 events
or more, the median azimuth resultant is 0.999, the mean lean over the 1,210 mm
depth 346 mm against a 33 mm dispersion band, and the 95 % envelope of the mean
about 8 mm at N = 65. The **gate is the lean against the fan**: the axis is
drawn in full when |mean slope| ≥ SD of the slopes and faded otherwise, with
the reason stated ("these showers go straight on average within that fan"). A
Rayleigh test on the azimuth is reported but not used as the gate, because a
strip across the face flips the azimuth between 0 and π while every projected
slope stays coherent. One event gets its own trajectory, labelled as such and
without a band; two get a band with one degree of freedom, said so; fewer than
twenty are labelled weak. Nothing of the kind is drawn at full extent, and
Reset drops it. The request is debounced like the sliders and costs one scan
of the event table.

### Separation-Aligned (D-Frame): the Translated view (API canonical)

The **Reference Frame** control offers this view as *Separation-Aligned
(D-Frame) › Translated*, beside the Absolute one; the API calls it
`frame=canonical`, and the rest of this document calls it the D-frame
(formerly "the canonical centre-of-separation frame"). In the absolute
(detector) frame every event's two showers land wherever the particles struck,
so a multi-event selection is a smear across the 5.2 m face, and the
prohibition above holds with no exception: with φ uniform, nothing can be
averaged. The D-frame changes the premise rather than bending the rule. Every selected event is moved
by one **rigid-body motion** — an element of SE(3), so distances, transverse
widths and longitudinal profiles are preserved exactly — such that its two
showers sit at the same place as every other event's, and only then is anything
summed or averaged. Whether the result is coherent is then *measured*, and the
measurement is printed beside every mark it licenses.

**The transform.** The dataset's `centroid_A/B_*` columns are
**three-dimensional whole-shower centroids** — their z sits a median 253 mm
behind the front face — and `centroid_AB_distance` is their 3-D distance, so
neither is an entry point. Each centroid is therefore back-projected to the
front face z_f along its own incident direction:

```
entry_S = c_S − (c_S,z − z_f) · tan θ_S · (cos φ_S, sin φ_S)          S ∈ {A, B}
```

The sign is fixed by the data, not by convention: this lands a median 82 mm (A)
and 69 mm (B) from the per-event energy-weighted entrance-slab centroid, the
opposite sign 181 mm. The midpoint of the two entry points becomes the origin,
ψ = atan2(entry_B − entry_A) turns the A→B separation onto +x′ by the passive
rotation R_z(−ψ) — `x′ = cos ψ·(x − x₀) + sin ψ·(y − y₀)`,
`y′ = −sin ψ·(x − x₀) + cos ψ·(y − y₀)` — and z′ = z − z_f puts the front face
at zero. B then sits at (+D_entry/2, 0) and A at (−D_entry/2, 0); direction
vectors transform by the linear part alone. Because the rotation is per event
it cannot be applied to a cached lab bundle after the fact, so it runs **inside
DuckDB**: each hit row joins a 20 k-row CTE of frame parameters, and the
rotated position is binned with the same single-scan `GROUPING SETS` pattern as
the lab query. Bin indices become millimetres only through the coordinate
arrays measured at ingest, bound as list parameters — never by multiplying a
pitch.

The frame is checked on the data it is applied to. Per-event D-frame slab
centroids sit at y′ = +0.3 / −0.0 mm (median), and at x′ + D_entry/2 = +19 mm
(A), x′ − D_entry/2 = +17 mm (B). That x′ offset is a **mixture, not a
constant** — outward by −22 / +24 mm for D_entry > 500 mm, and +44 / +9 mm for
D_entry < 80 mm, where overlapping deposits drag the A slab centroid toward B —
so the payload reports the measured anchor–centroid offsets per selection
(`frame.anchor_offsets`) and the entry panel's Details drawer prints them.

**The anchor is a stated, measured choice.** The frame shipped anchored on
each shower's 3-D centroid back-projected to the front face along its incident
direction; the reference notebook's origin is the shower's first-layer entry
point P₀ (the energy-weighted centroid of its first populated layer, at that
layer's z). Both are in the event table, so `anchor=backprojected|p0` on
`frame=canonical` (the sidebar's *Entry anchor* radio under Translated, whose
ⓘ button opens a popup with both definitions, their formulas (MathML through
`math.js`, in the Methodology's notation), the distance measured between them
on the current selection and what switching changes;
`frame_views.js: anchorExplainer`) picks either: with `p0` the origin is the midpoint of the two P₀, each back-projected
the short distance (z₀ − z_f) tan θ to the front face, and ψ the azimuth
between them; `z′ = z − z_f` is untouched. The two definitions are measured
against each other on every dataset — at ingest (`anchor_residual` in the
verification report) and on every D-frame response (`frame.anchor_residual`,
printed by the entry panel's Details drawer and named in the export file name
as `canonical_p0`). On production `hits_all_models.csv` they land a median
46.5 mm (A) / 45.2 mm (B) apart at the face, p90 133.5 / 132.6 mm, with
9,620 / 9,382 of 20,268 showers more than one 48.6 mm cell footprint apart;
on the two-event demonstration file, 178 / 180 mm. The payload's
`frame.anchor` names the definition in use (`entry_backprojection` or
`p0_backprojection`), and D_entry is reported for whichever is in use. The
default stays the back-projected centroid.

**Part of the ensemble band is geometry.** In detector coordinates the incident
directions point at the origin (see [Direction overlays on the depth
panels](#direction-overlays-on-the-depth-panels)), so a shower's lean grows with
its radius; the dispersion band around each D-frame axis therefore mixes the
spread of entry radii across the selected events with anything physical. The
response measures the pointing residual per selection (`overlays.pointing`)
and the depth panels' drawers say so.

**D_entry is not D.** The transverse separation of the two entry points at the
face is the frame's own separation; it differs from the slider's 3-D centroid
distance by up to 726 mm per event — over the full dataset ⟨D_entry⟩ = 757 mm
against ⟨D⟩ = 842 mm (production v37: 765 / 854 mm, and 157 / 249 mm in the
D 240–260 mm slice). Both
are always printed side by side, the mean D_entry with the Student-t 95 %
interval of the mean, named as such (the payload also carries the bare standard
error; at N = 2 the two differ by a factor 12.7). The entry panel writes its
horizontal axis as **D** — the signed x′ coordinate along the A→B separation,
with the anchors at D = ∓⟨D_entry⟩/2 and tick values in mm — while D itself,
the slider's quantity, stays the absolute-frame 3-D centroid distance
`centroid_AB_distance`; the depth panels keep x′, y′ and z′. The 57 events
(0.28%) with no
A centroid have no frame and are excluded from N and counted, even when
*include undefined D* admits them elsewhere. Below D_entry = 80 mm — 32.3% of
all events — the rotation angle is dominated by the ~80 mm anchor residual and
is effectively random: those events' energy enters ⟨ρ⟩ averaged over azimuth,
and their randomly oriented directions enter the ensemble-axis statistics (R̄′,
the Rayleigh p, the dispersion band) as noise that lowers R̄′ and raises p. The
count is disclosed in the panel's Details drawer, as a share: "N of M events
(p%) enter closer than 80 mm apart". The share is not the same everywhere. It is
32.3% on production, and on the single-species files, measured on 2026-11-08
over full selections: electron 96.6% (19,998 events), muon 97.5% (19,971), pion
35.2% (19,996).

**A majority of ill-conditioned events.** The `frame` block carries
`ill_conditioned_share` (the fraction, null when no event has a frame) and
`ill_conditioned_majority` (true above `ILL_CONDITIONED_MAJORITY` = 0.5,
`grid/frame.py`). For a majority the notice and the drawers add that the frame
cannot separate these showers and draws them superimposed about the origin, and
that raising the lower bound of D selects better-separated pairs, without
promising to remove every ill-conditioned event: the judgement is on the entry
separation D_entry, the slider's D is the absolute-frame centroid distance. The
entry card's tag shows an amber chip ("97% enter < 80 mm apart", its title the
full sentence), and the three D-frame Details buttons carry the hazard *mostly
ill-conditioned frame* (`js/panel_notes.js: hazards`). The 3-D cloud's notice
(`axis_statistics=False`) states the same share without the axis sentence.
(`api/frame_canonical.py: ill_conditioned_notice`, `ill_conditioned_fields`.)

**A hit is a cell, and rotation does not smooth the lattice.** The physical
footprint is measured from the populated `(ix, iy)` occupancy of the projection
table — the pitch between adjacent cells sharing a row or a column, read from
the lowest gap cluster — as **48.27 mm in x and 48.6 mm in y**, on the
production lattice and on the demonstration file alike. The sorted union of x
coordinates shows 4.4 mm "twins" because rows come in blocks of four offset by
4.4 mm between blocks; those twins are not cells, and the ~24 mm midpoint tiles
of the one-dimensional lattice axes are bookkeeping, not footprint. (A
lattice-only fallback exists for a table with no two cells in one row; it
over-estimates a sparse lattice, which is why occupancy is preferred.) Each
cell's energy is split into k × k equal sub-deposits over that footprint before
rotation and binning into a 20 mm grid, which conserves the total exactly for
any k and leaves no hole under a rotated footprint from k = 4. The obvious
shortcut — point-binning the rotated centres (k = 1) and trusting 20 000
near-uniform rotation angles (R̄(ψ) = 0.014) to fill the gaps — was tried and
**measured**: a real comb remains, with a lag-1 autocorrelation of the
shower-core row of −0.26 over 20 143 co-registered events and −0.47 on a
221-event slice, against +0.4 to +0.7 at k ≥ 2. So k ≥ 2 is enforced, k rises
to 6 as the selection shrinks under a 3 × 10⁷ sub-row budget. The comb is
measured on **every response**, with two instruments run on the uncropped
accumulation raster:

- the occupancy lag-1 that the lab XY panel uses;
- the lag-1 of the detrended energy profiles of the brightest row and of the
  column sums. This second one is needed because a footprint splat fills every
  bin under a cell by construction, so occupancy alone cannot see a residual
  *intensity* comb.

Either below −0.10 is reported as a comb, with one fixed wording in
`meta.stagger` and `frame.comb`. The measurement is taken on the **raw grid,
before any display smoothing**, and `frame.comb.measured_on` says so. The
verdict is therefore identical in both display modes. This order matters:
smoothing was measured to hide a real k = 1 comb in 7 of 7 tests. Native Grid
shows a comb as measured. Continuous Field smooths it for display, which hides
it without removing it, so the note never advises smoothing it away. The payload
also states whether the splat is gap-free at the chosen k
(`frame.subsample_regime`: `sub-cell-sampling-gapless` or
`sub-cell-sampling-partial`). That field was called `frame.smoothing` before the
display kernels existed, and was renamed so the two cannot be confused.

**What a bin holds.** The value is the ensemble-averaged projected surface
density ⟨ρ⟩ = ΣE / (N · ΔA) in **GeV mm⁻² per event**:

- dividing by N makes selections of different size comparable;
- dividing by the bin area makes the value independent of the display
  resolution;
- every display operator conserves the sum and cannot raise any bin above the
  raw peak. Those operators are Native Grid's box merge and both Continuous
  Field kernels (see [Display modes in the Separation-Aligned frames](#display-modes-in-the-separation-aligned-frames)).
  Each is a non-negative partition of unity on the uniform grid, so a displayed
  bin is a weighted *mean* of raw 20 mm bins.

Colour is ⟨ρ⟩ / ρ_ref on a log₁₀ ramp over [−3, max(0, log₁₀ of the peak ratio)],
labelled **Average hit density (a.u.)**. The reference is always a **raw 20 mm
accumulation-grid peak** (`frame.rho.basis`), never the peak of the displayed
field. It is a proven upper bound on everything drawn, and it does not depend on
R, the kernel or the window, so a normalisation stays comparable across
selections. Which peak is chosen in the sidebar:

- the selection's own peak (default, `rho_norm=selection`, badge *Autoscaled*),
  so every selection uses the whole ramp;
- the dataset's peak (`rho_norm=dataset`, computed once from the cached
  full-range bundle), so colours compare across D slices. There, superposed
  showers reach about twice an isolated peak, and the ramp extends above 10⁰
  rather than saturating.

Because vmax always covers the peak, `clipped_high` is omitted in this mode.
`frame.rho` also reports each panel's `displayed_peak`, its `displayed_over_ref`,
and `kernel_attenuation`, the displayed peak over that panel's own raw peak.
Measured at R = 150:

| Selection | X′Y′ `kernel_attenuation` | X′Z′ `kernel_attenuation` |
|---|---|---|
| D 257–258 mm, N = 5 | 0.756 | 0.884 |
| full production range | 0.912 | 0.978 |
| Native Grid, any selection | 1.0 | 1.0 |

Under dataset normalisation a notice quotes `kernel_attenuation`, because part
of a colour difference between two selections can then be the display rather
than the physics. It does not quote `displayed_over_ref`, which is dominated by
how bright the selection is relative to the dataset. For example, the ratio is
1.95 on X′Y′ for the N = 5 slice, whose ramp top therefore rises to 10⁰·²⁹.

ρ_ref is kept in the status bar, and every panel's Details drawer states it
with its reference.
The exact `topk` values ship in physical units and `total` keeps its GeV
meaning, so the physical density can always be recovered from a picture drawn in
a.u. Tooltips show both. The top-k list is the *displayed* field, labelled
"(exact, reconstructed)" in Continuous Field, and never offers a bin that is not
drawn.

**The display floor is transparent.** Bins below 10⁻³ of ρ_ref are **not
drawn**. They used to be clamped into colour code 1, the opaque bottom of the
ramp, which painted the whole crop as a dark-purple rectangle around the
showers.

- **Codes.** A co-registered panel now reserves code 1 (`below_code`) for them. The
  ramp starts at `min_code` 2 with 253 levels, and code 0 still means empty.
- **Counts.** The payload counts the undrawn bins (`below_floor_cells`, equal to
  `scale.clipped_low`) and gives the share of the panel's in-window
  reconstructed energy they hold (`below_floor_energy_fraction`). It states the
  rule as `scale.floor: "transparent"` and `scale.floor_ratio: 0.001`.
- **The fade on screen.** A hard edge would still draw a rim. The dark end of
  Viridis against the `#1c2128` card is only 1.06:1 in WCAG contrast but
  ΔE76 ≈ 49 in colour. So the bottom half decade, 10⁻³ to 10⁻²·⁵, fades
  linearly in alpha (`THEME.floorFadeDecades` 0.5), and the field dissolves into
  the card. The legend mirrors the fade with translucent stops and reads
  "10⁻³ a.u. — fades to not drawn".
- **Nothing opaque is drawn below 3:1.** Over that fade the colour climbs from
  the palette's first colour to its first colour with 3:1 contrast against the
  card (Viridis `#2c728e`, 3.01:1, at t = 0.376), and reaches it where the fade
  turns opaque, less one code step (`TAPER_LEGIBLE` 0.97: without that step an
  8-bit code at 99.6% alpha rounded onto a 2.97:1 colour). Everything above the
  fade runs from that colour to the end of the palette's 3:1 run. This is the screen rule for
  every sequential ramp (see [Display channels](#display-channels)); print keeps
  the full ramp.
- **Print.** The token is 0 in print, which gives a hard contour. The exported
  figure carries no caption, so the drawer's floor sentence — the edge of the
  colour is the display floor, not the edge of the shower — is what the
  manuscript caption must repeat; the ramp's print title names the floor.
- **Grad-CAM** keeps the lab's fixed 0–1 scale and gets an `attention_mask`
  block instead:
  - *Continuous Field* masks attention where the *reconstructed* energy density
    is below the same floor, because the kernel tails carry attention into bins
    no measured energy reached. At N = 5, 8,753 X′Y′ bins are masked, holding
    20% of the reconstructed hit count.
  - *Native Grid* leaves only hitless bins transparent, as the lab does. The
    audit view never hides attention measured on real hits.

**Where the picture is cropped.** The accumulation window is planned from the
selection's own kinematics — `half_x = max(D_entry)/2 + M`, `half_y = M`,
`M = depth · tan θ_max + 500 mm` (twice the p90 energy-weighted RMS radius of a
shower about its axis), snapped up to whole bins — so it is lossless up to a
counted remainder: on the full production selection **±3980 × ±1380 mm**
(398 × 138 bins) with 0.008% of the energy outside. What is *sent* is narrower.
Each panel is cropped along each transverse axis to a window **symmetric about
the origin**, x′ ∈ ±Δx and y′ ∈ ±Δy (`query/window.py: symmetric_axis`).
X′Y′ uses the slab energy; the depth panels use their own full-depth energy.

1. Δ is the larger excursion of the energy-weighted **0.1st–99.9th**
   percentile.
2. It is raised to a floor. While the range is provisional (N < 20) the floor
   is **200 mm**, the median single-shower |y′| p98 of the entrance slab, so a
   handful of events cannot shrink the view below one shower's own extent.
   Above that it is **two cell footprints**, 2 × 48.6 mm snapped to 100 mm,
   the physical resolution. The robust floor is lower on purpose. D-only
   slices at N ≥ 20 measure y′ ±360 mm or more, but energy cuts go well below
   200 mm: E₁, E₂ < 2 GeV (N = 691) measures ±160 mm, < 1.5 GeV (N = 643)
   ±100 mm and < 1 GeV (N = 468) ±80 mm, which the 100 mm floor holds. A fixed
   200 mm floor would widen them 1.25–2.5× for no statistical reason.
3. It is snapped outward to whole 20 mm bins.
4. It is clamped to the accumulation window.
5. On the D-frame's x′ axes only, it is capped at the extent of the drawn field
   (*The x′ cap*, below).

The origin is the midpoint of the two anchors, so a centred window keeps it in
the middle of the panel. The X′Y′ panel's 1:1 aspect comes from the letterbox,
not from forcing a square. `frame.fit.<panel>.<row|col>` carries the
`percentile_range` before centring, `half_width`, `floored`, `clamped` and, on
the D-frame, `cap` (null except on x′; see below); the
Details drawer prints the window as `D ±480 mm` on the entry panel and
`x′ ±480 mm` on X′Z′, and names a floor or a clamp where one applied. Measured on production v37:

| Selection | N | X′Y′ window | X′Y′ energy outside (raw grid) |
|---|---|---|---|
| D 243.63–243.85 mm | 5 | ±480 × ±380 mm | 0.18% |
| D 20–40 mm | 549 | ±360 × ±380 mm | 0.33% |
| full range | 20,143 | ±2420 × ±520 mm | 0.33% |

This is a recorded exception to the CLAUDE.md 1st–99th default. The panels do
not draw below 10⁻³ ρ_ref, and a 1–99 crop cut the halo where it was still
15–110× above that floor. The colour then ended at the window edge and looked
like the edge of the shower: 14–99% of the X′Y′ boundary bins were above the
floor, against 2–11% now.

The disclosure is unchanged in kind. The energy outside each window is reported
in its Details drawer, measured *after* display reconstruction
(`energy_fraction_outside_window`), because a kernel moves a little energy
across the window edge in both directions. The raw-grid figure travels beside
it (`energy_fraction_outside_window_raw`). Across seven production selections
the two differ by at most 0.007 percentage points.

Depth is never cropped: the longitudinal profile, leakage into the back layers
included, is what the depth panels exist to show. Below 20 co-registered events
the fitted range is labelled **provisional** on the axis itself.

**The x′ cap** (`query/window.py`: `cap_axis`, `drawn_masks`, `fit_window(…,
cap_x=True)`; D-frame only). The percentile rule weighs energy, but the display
draws only bins with ⟨ρ⟩ ≥ 10⁻³ ρ_ref. On the electron and muon files most
events overlap near the origin (96.6% / 97.5% enter closer than 80 mm) and a
few per cent of well-separated pairs spread thinly along x′. The 0.1–99.9
half-width follows them, but averaged over 20,000 events nothing beyond a few
hundred millimetres clears the floor: before the cap the electron file's drawn
field ended at ±186 mm of a ±1,740 mm window, and 99.8% of its drawn entry
energy lay within ±150 mm, so about 89% of the panel's width was transparent.
So the **x′ axis of X′Y′ (its columns, drawn as D–Y′) and of X′Z′ (its rows)**
is also capped at the extent of the drawn field:

1. *Drawn bins.* Raw 20 mm bins with ⟨ρ⟩ ≥ 10⁻³ ρ_ref, ρ_ref the selection's
   raw-grid peak of the panel group (under `rho_norm=dataset`, the smaller of the
   selection's and the dataset's peaks). An energy-weighted CAM channel uses the
   union of the density mask and its own; a mean CAM channel in Native Grid draws
   every bin with hits; a pooled depth axis adds its own mask.
2. *Components.* Runs of drawn x′ bins, bridging undrawn runs of up to
   `WINDOW_CAP_GAP_FOOTPRINTS` = 1 cell footprint (48.6 mm on production,
   `grid/frame.py`).
3. *Islands.* A component holding under `CAP_ISLAND_SHARE` of the drawn energy
   (0.1%, = WINDOW_LOW_PERCENTILE / 100) does not set the cap.
4. *The limit.* The kept components' outer edge plus the Continuous Field
   kernel's reach (tent 20 mm, Gaussian `reach_bins` × 20 mm = 120 mm), added in
   both display modes so the Native Grid audit view crops exactly as Continuous
   Field does, snapped outward to 20 mm and never below the window floor.
5. *The final half-width* is min(percentile half-width, limit). **The cap only
   tightens**: a selection whose drawn field fills the percentile window is
   unchanged.

The y′ axes and depth are not capped, and the per-shower frames (Local,
per-shower translated) never cap: their showers are superimposed at their own
entry points, with no separated minority. Measured on 2026-11-08 with the
integrated code, `GET /api/projections?frame=canonical&display=continuous&channel=density`,
full selections:

| File | Events | Ill-conditioned | X′Y′ x′ half-width | Entry aspect | X′Z′ x′ | Drawn x′ bins beyond |
|---|---|---|---|---|---|---|
| electron (`electron_hits_with_model_outputs`) | 19,998 | 96.6% | ±1,740 → ±220 mm (drawn ±200 + 20 reach) | 12.4:1 → 1.6:1 | ±1,720 → ±240 | none |
| muon (`muon_hits_with_model_outputs`) | 19,971 | 97.5% | ±1,820 → ±160 mm | 18.2:1 → 1.6:1 | ±1,980 → ±720 | 8 (0.076%), marked |
| production (`hits_all_models`) | 20,268 | 32.3% | ±2,420, cap not applied (drawn ±2,580) | 4.7:1 | ±2,540, unchanged | 15 (0.068%), marked |
| pion (`pion_hits_with_model_outputs`) | 19,996 | 35.2% | ±2,360 before the change; the drawn field fills it | 4.9:1 | — | — |

The X′Y′ energy outside the window rises from 0.35% to 1.24% (electron) and from
0.43% to 2.16% (muon), all of it below the display floor except the muon
file's 8 drawn island columns (0.076%), which are marked.

**Disclosure.** Every `AxisFit` of a D-frame response carries `cap`
(`frame.fit.<panel>.<row|col>.cap`), null except on those two axes: `rule`
(`drawn_extent`), `applied`, `percentile_half_width`, `drawn_half_width`,
`reach_mm`, `limit`, `gap_mm`, `floor_ratio`, `rho_ref`, `mask` and `outside`,
the drawn x′ bins left beyond the final window per side (`bins`,
`energy_fraction`, the mm `range` and `at`, the energy-weighted position along
the other axis), counted as the channel on show draws them: `mask` is `density`
(⟨ρ⟩ at or above 10⁻³ ρ_ref), `channel` (an energy-weighted CAM channel's own
|value| at or above 10⁻³ of its own peak; its window extent still takes the
union with the density mask) or `hits` (a mean CAM channel in Native Grid, which
draws every bin with hits). Those
bins get an amber out-of-bounds caret at the window edge
(`panels/canonical_overlays.js: windowOverflow`, `addWindowOverflow`), kept
when the Marks toggle hides the marks and drawn in the export, a count in the
Details drawer and a sentence in the frame notice (`WindowFit.cap_note`). The
hazard *drawn bins beyond the window* is raised only when an applied cap left
bins out: production's percentile rule has always cut a sliver, which is now
marked and counted without a hazard.

**What does not change.** The 0.1–99.9 percentile rule, the floors, the 20 mm
snapping, the y′ and depth windows, the per-shower frames, the energy-outside
disclosure and the 1st–99th default everywhere else.

**The 100 KB budget covers the whole response.**

- **The panel guard.** It lowers R in 25% steps in continuous mode, or merges
  transverse bins pairwise in native mode: 2 × 2 on X′Y′, 2 × 1 on the depth
  panels, because depth layers are never merged. It allows twelve attempts.
  It degrades only when another attempt follows, so every notice describes a
  step the returned panels actually took. If the last attempt is still over,
  it says so.
- **Why the guard is not enough.** The envelope around the panels (frame block,
  meta, centroids, notices) adds 13–16 KB. Panels that passed their own guard
  still gave a 108,775-byte response for the five-event slice D 257–258 mm.
- **The whole-response check.** `api/frame_canonical.py` measures the assembled
  response exactly as FastAPI serialises it (`density.wire_size`: compact,
  UTF-8, no ASCII escapes). If it reaches 100,000 bytes, the panels are
  re-rendered from the cached bundle one guard step at a time, continuing the
  guard's sequence from the state it served, and each candidate is measured
  the same way until one fits. That slice then ships at R = 112. Every step is
  disclosed as a notice.
- **Why each candidate is measured.** An earlier version derived a panel limit
  from the compact wire size and compared it with the guard's deliberately
  over-counted panel measure. On D 20–40 mm that stepped any request above
  R = 150 past 150 to R = 112, although R = 150 serves 98,377 bytes, so asking
  for more detail served less. Measuring what is actually served keeps a
  higher request at or above the R the default request gets.

**What is drawn.** Exactly two dashed ensemble axes on the depth panels, from
(∓⟨D_entry⟩/2, 0, 0) along the mean per-event projected slope s = u′_t / u′_z.
Each carries two separate marks, because they answer different questions and
differ by √N: a shaded wedge for the **sample SD** of the per-event slopes
(dispersion — where individual showers go) and a thin envelope for the
**Student-t 95% interval of the mean** (uncertainty — how well the axis is
known), from the same t table the energy panel uses. R̄′, the Rayleigh
p = exp(−N R̄′²) and N are printed beside each axis; an axis with p > 0.05 is
drawn **faded, never hidden**, because there are always exactly two. The
coherence that licenses the mark is measured, not assumed. On the all-models
file R̄′_A / R̄′_B is 0.779 / 0.819 for D 2700–3000 mm (N = 500; ⟨û′_A⟩ → −x′ and
⟨û′_B⟩ → +x′: the two showers diverge with depth), 0.123 / 0.125 for D 20–40 mm
(N = 950, every event below the 80 mm ill-conditioning threshold, still
Rayleigh p ≈ 5 × 10⁻⁷), and 0.156 / 0.237 over the full selection, against 0.012
in the absolute (detector) frame. (Production v37: 0.779 / 0.819, 0.339 / 0.340 and
0.024 / 0.371.)

**The marks near the cores are deliberately light.** By construction the anchors
sit on the two brightest places in the picture. The earlier marks were 15 px
filled markers, a 6 px spread bar and a floating ⟨D_entry⟩ badge, and they
covered exactly the bins the panel exists to show. They are drawn by
`static/js/panels/canonical_overlays.js`:

- **Anchors** (diamond A, circle B) are 13 px open outlines, with a transparent
  fill and the shower's colour at 0.75 opacity. They are not ECharts'
  `emptyDiamond` / `emptyCircle`, which are filled white and forced to a 2 px
  stroke. On Y′Z′, where both anchors project onto the origin, one merged open
  circle stands for the two. The tooltip gives the t-based 95% interval of the
  mean anchor.
- **The spread bar** stays, because CLAUDE.md requires dispersion to be
  encoded. It is uncapped, 2.5 px wide at 0.3 opacity, and its tooltip names it
  as the sample SD of D_entry/2 across events: dispersion, not the uncertainty
  of the mean.
- **The separation rule** between the anchors is a 1 px dashed line,
  translucent white on screen and `#6b7280` in print. Its tooltip carries
  ⟨D_entry⟩ with its Student-t 95% interval and N, and ⟨D⟩ beside it. The badge
  is gone. The same ⟨D_entry⟩ ± interval is printed in the X′Y′ panel tag, in a
  `.sym` span so the tag's uppercase transform leaves the symbols alone.
- **The measured centroid sets** are all small (7 px) and told apart by shape,
  with the shower carried by colour:
  - a filled dot for the ground-truth `truth_voxel`;
  - an open ring for the prediction `pred_voxel`;
  - a plus for `canonical_mean`, the dataset centroids averaged *after*
    co-registration.

  The drawer's *What is drawn* and *Marks and legend* sections name each set
  by the payload's own label (`centroidLegend`), so the tooltips and the
  drawer never disagree. `truth_dataset`, an
  absolute-frame mean of positions, is omitted here, because averaging positions
  across events that sit in different places is exactly what this frame exists
  to avoid.
- **Plot chrome.** The co-registered plots are framed by a thin border drawn above
  the raster. The axis lines no longer sit on zero: a symmetric window would
  otherwise put a crosshair through the middle of both showers.

Thin rules mark the front and back faces at z′ = 0 and 1209.5 mm. **Not drawn**:
individual trajectories (the ensemble axes replace them), and the transverse
detector outline, which rotates with each event and has no ensemble image. The
Details drawer says so.

**Low N.** Numbers are reported from N ≥ 2 and marks are gated separately, as
in plot 4. With no framed event the panels are empty and say so. A single event
gets its own two incident lines labelled *single event, not an ensemble*, no
band, and R̄′, p and σ stated as undefined. From N = 2 the axes, band and
envelope are drawn, with R̄′ / p labelled `weak (N = …)` below 20 and σ labelled
`1 d.o.f.` at N = 2. Because ρ_ref defaults to the selection peak, a low-N slice
never rescales any other view.

**Cost.** k = 1 would have answered the full 22.5 M-row v37 selection in
0.54 s and was rejected on the comb measurement above. At k = 2 the full
24.2 M-row all-models selection (~97 M sub-deposit rows) costs **1.7 s cold**
and its 10% drag preview 0.27 s. The scan runs as two queries, the entrance
slab and the depth grouping sets, with every plane divided by k² once per hit
and outside sub-deposits keyed −1: the earlier single pass with `FILTER`
aggregates, which DuckDB evaluates in every grouping set, measured 5.9–6.3 s.
Bundles are cached per network under a key that includes the window, k and
footprint, and the full-range bundle is **pre-warmed in a background thread** at
server start-up and after each successful ingest, before the translated and
local ones, one scan at a time. Sampled drag previews cap k at 2.
Depth panels are drawn at a 1:1 metric aspect when the fitted spans allow it
(the letterboxed plot keeps at least 45% of the card width and the span ratio
lies within [0.45, 1.3]), otherwise with true extents and the Details drawer
saying so;
the decision is re-taken whenever the card resizes.
The zoom window survives slider ticks within one frame — the fitted extents
move on every tick, and resetting the view each time would make zooming during
a drag impossible — and is reset only on a change of frame or experiment.

**API.**

- **Parameters.** `GET /api/projections?frame=lab|canonical` defaults to `lab`.
  `frame=canonical` requires `coord_system=lab`: the D-frame is built
  from absolute (detector) coordinates, and its CAM channels read the absolute-frame
  networks (`model=`). It also takes
  `rho_norm=selection|dataset` and `display=native|continuous`, whose server
  default stays `native` in every frame. The interface always sends `display`
  explicitly. `lock_scale` and `scale_mode` are accepted but ignored in the
  D-frame.
- **The envelope.** The `frame=canonical` envelope keeps every `lab` key and adds:
  - a `frame` block: anchor definition, window, fit, footprint, k,
    `subsample_regime`, comb (with `measured_on`), ρ_ref (with `basis`,
    `displayed_peak`, `displayed_over_ref`, `kernel_attenuation`),
    `reconstruction`, D_entry / D moments, per-shower slopes with SD, R̄′ and p,
    and anchor offsets;
  - `overlays.ensemble_axes` and `overlays.anchors`;
  - an axis `symbol` (x′ / y′ / z′);
  - `scale.rho_ref / rho_unit / decades / norm / floor / floor_ratio`;
  - per panel: `below_code`, `min_code` 2, `below_floor_cells`,
    `below_floor_energy_fraction`, `kernel`, `total` (in-window GeV after
    reconstruction), `total_energy_all_gev`, `energy_outside_window_gev`,
    `energy_fraction_outside_window` and its `_raw` twin, `n_events`,
    `topk_unit`, `bin_area_mm2` and `rho_peak`; Grad-CAM panels also carry
    `attention_mask {rule, cells, hit_fraction, max_attention}`;
  - `meta.resolution.kernel`: `{type, sigma_mm, bin_spread_rms_mm, separable,
    conservative, non_negative}`.
- **`frame.reconstruction`** states what the display did to the raw grid:
  - `display`, `kernel`, `label`;
  - `sigma_mm`, null unless Gaussian, and `bin_spread_rms_mm`;
  - `blur_rms_mm {x, y}`, the RMS spread of one cell's energy on the display
    about the cell centre, √(w²(1 − 1/k²)/12 + p²/12 + spread²): the discrete
    k × k footprint term (the continuous w/√12 would overstate it by 15% at
    k = 2), the point binning of each sub-deposit into its p = 20 mm bin, and
    the kernel's spread per bin. A Monte Carlo of randomly rotated cells,
    binned as the scan bins them, reproduces it to 0.1 mm for the box, tent
    and Gaussian; without the binning term it ran 5–8% low;
  - `subsample_k`, `gaussian_below_n` 50, and `axes ["x′","y′"]`;
  - `depth`, which is always "native sampling layers, never smoothed or
    interpolated";
  - `conservative`, `floor_ratio`;
  - per-panel `energy_fraction_outside` and `below_floor`;
  - a one-sentence `note`.

  The per-panel figures are read back from the rendered payloads, so the block
  cannot disagree with them.
- **Other endpoints.** `GET /api/experiments` lists per experiment the
  `frames`, `coord_systems`, `models` and `channels` it serves, its `schema`
  and its `archive` (parts, rows, bytes), and the co-registered caches under
  `compute.canonical_cache`, `trans_cache` and `local_cache`.
  `CALOSRV_CANONICAL_CACHE_ENTRIES` (default 32) sizes each LRU.

### Reference frames

| Interface label | API `(coord_system, frame)` | Coordinates | Co-registers | Accumulation | Direction overlay | D |
|---|---|---|---|---|---|---|
| **Absolute** (default) | `(lab, lab)` | `x, y, z` | nothing | the detector lattice, one bin per cell | trajectories ≤ 50 events, else measured shower axes | `centroid_AB_distance` |
| **Separation-Aligned › Translated** (the D-frame) | `(lab, canonical)` | absolute, co-registered in SE(3) | each event on the midpoint of its entry points | 20 mm grid, k × k sub-deposits | two ensemble axes with band and envelope | the same; D_entry reported beside it, and the entry panel's horizontal axis written D |
| **Separation-Aligned › Local** | `(local, lab)` | `x_local, y_local, z_local` | each shower on P₀ and its own R(θ, φ) | 20 mm × 20.5 mm grid, rotated k × k × k_z sub-deposits | none: w is the direction by construction | the same |
| **Per-shower translated** (legacy, link-only: `#frame=trans` or a saved default) | `(trans, lab)` | `x_trans, y_trans`, own-shower layer | each shower on its own entry point P₀ | 20 mm grid, exact box overlap | trajectories from the origin ≤ 50 events, else R̄ stated | the same |

`state.js: apiFrame` is the only UI → API mapping, so the two parameters can
never disagree; `labels.js: FRAME_TREE` maps the flat key to the sidebar's two
tiers and back. The network behind the CAM channels, the metric cards and the
energy panel follows the coordinate system: absolute-frame networks for the
Absolute frame and the D-frame, the `trans` and `local` networks for the two
per-shower frames.

### Per-shower frames: Local, and the legacy translated frame

**What they are.** Two frames superimpose the showers at their own entry
points: *Local* — the sidebar's *Separation-Aligned (D-Frame) › Local*, API
`local` — and *Per-shower translated* — the legacy frame, API `trans`, with no
sidebar radio of its own; plain "Translated" in the sidebar now names the
D-frame. *Per-shower translated* moves every hit by its own shower's entry
point P₀ — the energy-weighted (x, y) centroid of that shower's first populated
layer, at that layer's z — without rotation. *Local* then rotates it by that
shower's own R(θ, φ), so its incident direction lies along +w. Both are the input file's
own `*_trans` / `*_local` coordinates, verified at ingest to be exactly that
transform. The two showers of every event are therefore **superimposed at the
origin**; the 422 `'A+B'` rows sit there too and are counted with shower B.

**Coordinates: the file's, or the motions'.** Both frames are rigid motions
of the laboratory lattice — `p − P₀`, and `R(θ, φ)(p − P₀)` with
`R = R_y(θ) R_z(φ)`, the notebook's — and `grid/frame.py` holds that SE(3)
element (`Se3`, `rotation_matrix`, `per_shower_translated`, `per_shower_local`,
`per_event_canonical` for the D-frame's `R(0, ψ)`). Every per-shower scan
joins one shared frame CTE (`query/frame_sql.py`) that applies the motion to
the lattice ordinals beside the file's own `*_trans` / `*_local` columns, and
each response reports the largest difference between the two over the
selection (`frame.coordinates`: source, residual, the 0.01 mm tolerance, and
whether it is met; the drawer prints it). `coordinates=file` (the default)
bins the file's columns; `coordinates=computed` bins the motion's, for a file
that carries no such columns or one whose columns are in doubt. On production
the residual is 0.05 µm over 40,650 showers; at ingest the same check is
`local_rotation`, and `p0_definition` now verifies that P₀ *is* the
first-layer energy-weighted centroid (an 'A+B' cell counts for both showers),
failing above 0.01 mm on a file the sanitiser left whole and warning, since
it cannot be confirmed, on one it did not.

**Accumulation, by footprint rather than point.** A hit is a 48.27 × 48.6 mm
cell, and point-binning a co-registered centre combs (CLAUDE.md section 2):

- *Per-shower translated* does not rotate, so a footprint stays an axis-aligned box and its
  area-weighted overlap with the 20 mm grid is computed **exactly**. The overlap
  of a box with the bins it touches is affine in the position of its left edge
  within its first bin, so the SQL aggregates four moments per hit keyed by
  (first bin, side) and NumPy expands them with two coefficient matrices per
  axis (`query/shower_frames.py: box_overlap_operator`). It matches a
  brute-force overlap to 10⁻¹² of the total.
- *Local* splits each cell's footprint box — including the 20.5 mm layer
  pitch — into k × k × k_z sub-deposits (k ≥ 2 from the row budget, k_z = 2)
  and rotates their offsets with the shower before binning. Depth w is binned at
  the layer pitch, so near-normal incidence maps each layer onto one bin.

Depth is each shower's own sampling layers counted from its first in
*Per-shower translated*, and uniform w bins in *Local*; neither is ever smoothed. The grid
is planned per dataset from the ingest-time energy-weighted 10⁻⁴ and 0.9999
quantiles plus half a footprint (`grid/bounds.py`), so every selection shares
its bin boundaries; 0.027% (*Per-shower translated*) and 0.035% (*Local*) of
the production energy falls outside it, counted. A hit whose footprint is not
wholly inside the per-shower translated grid is counted outside in every panel
alike.

**Everything else is the D-frame's rules, except its x′ cap:** symmetric display
windows at the energy-weighted 0.1st–99.9th percentile with the same floors and
20 mm snapping, never capped at the drawn field (their showers are superimposed
at their own entry points, so no separated minority stretches an axis); the Continuous Field kernel on the transverse axes only, Gaussian
below N = 50 and tent above; ⟨ρ⟩ = ΣE / (N·ΔA), which here sums both showers of
an event; and the comb measured on every response on the raw uncropped raster —
along both transverse axes, and along w in *Local*.

**No separation, an offset.** The voxel-weighted centroid pair measures the A–B
offset of two ensembles each relative to its own entry point: `offset_mm`, never
a separation, which stays the absolute-frame D. `centroids.frame_mean` is the mean
per-event centroid (`centroid_*_trans` / `_local`) with its sample SD, drawn as a
faint uncapped cross, and its Student-t 95% interval of the mean, drawn as capped
whiskers — two quantities, two marks. At N = 1 the marker is labelled as that
single event's own centroid and no cross or whisker is drawn. A mark end that
would leave the window is clamped to its edge, with a caret in place of the
cap and the full range in the tooltip, and the Details drawer counts such ends.
Energy that falls outside the accumulation grid altogether
(`frame.window.energy_fraction_outside`, `hits_outside`) is stated beside each
panel's window share.

**Directions.** *Per-shower translated* keeps every shower's absolute-frame
azimuth, which is
near-uniform (R̄ = 0.012), so it draws the individual incident directions from
the origin for ≤ 50 events and otherwise states R̄. In *Local* every direction
is +w by construction, so an axis or a Rayleigh statistic could carry no
information, and the Details drawer says so.

**Measured on production** (seven selections, N = 3 … 20,268):

| | 1st–99th window | 0.1st–99.9th window (used) |
|---|---|---|
| Entrance-panel boundary bins above the 10⁻³ floor | 22–95% (up to 21 × the floor) | 0–6.4% |
| Energy outside the window | 2.3–3.3% | 0.15–0.31% |

| Comb (worst lag-1 per axis; a comb is < −0.10) | Transverse | Depth |
|---|---|---|
| Per-shower translated, box overlap | +0.14 … +0.59 | — |
| Local, k × k × 2 | +0.05 … +0.67 | +0.11 … +0.92 |
| Local, k × k × 1 | −0.018 … +0.63 | +0.0003 … +0.49 |

No comb is measured at any N, but at k_z = 1 the depth lag-1 falls to +0.0003
(N = 5), so k_z = 2 is kept; it costs 1.1 s on the full selection.

**Cost** on the full selection (DuckDB 10 GB, 10 threads): *Per-shower
translated* 0.9–1.0 s
cold and 0.23 s for the drag preview; *Local* 2.5–2.7 s cold and 0.40 s for the
preview; a cached re-render (channel, display mode, R) 23–34 ms. Both are
pre-warmed after the D-frame at start-up. Bundles are 2.7 MB
(*Per-shower translated*, 162 × 132 × 60) and 2.9 MB (*Local*, 150 × 128 × 85).

### The Physics page's two subpages

The Physics page (`/`) used to hold the ensemble filters and the event picker in
one sidebar, and a pinned event silently replaced the 2 × 2 grid, so a reader
could not tell whether a panel showed the whole selection or one event, nor
which filter governed which. It now has two subpages on one tab bar
(`#physics-subnav`, `role="tablist"`, `static/js/physics_subpages.js`), sticky at
the top of `.main` as the Models page's bar is.

| Subpage | `psub` | Main area | Sidebar | Requests |
|---|---|---|---|---|
| **Entire selection** (default) | `selection` | the 2 × 2 diagnostic, the compare-frames view and the physics cards, for every selected event | Filtering Parameters (E₁, E₂, D), Reference Frame, display resolution, Longitudinal Channels, display channel, colour map, Reconstruction Model with its metric cards | the projections, plot 4, performance, the physics cards, compare; never `/api/event*` |
| **Event viewer** | `event` | the Event Inspector's nine panels for one shower of one event, or the reason none is drawn (`#event-empty`) | Event Picker, Particle Filter, Longitudinal Channels, colour map | `/api/event*` only (the candidates through the Particle Filter block, the pick, the event); no ensemble request |

- **A status chip names the subpage** (`#stat-mode`, "Entire selection" or "Event
  viewer"; a plain label, since the tab itself announces the switch). The status bar
  then shows that subpage's own items: the selection's events, hits, deposited
  energy, mean D, undefined D, ρ_ref and Clipped; or the viewer's event number,
  shower (hidden on single-shower data), p, θ, cells, deposited energy and Place in
  the pool ("12 of 107", or "not a candidate"). The Query latency and cache items
  show the last response of the subpage on show. The Entire selection tab's title
  is written for the experiment's kind: E₁, E₂ and D on two showers, the p window
  on one, the physics cards alone on the event-level aggregate.
- **Two filters, two scopes.** E₁, E₂ and D govern Entire selection and every card;
  they never narrow the viewer. The particle filter (p, θ) governs the event
  pickers alone, on both pages. An E₁/E₂/D commit refreshes Entire selection only
  and no longer touches the pinned event or the particle count. Neither filter's
  controls are visible on the other's subpage, so what is on screen is what
  governs the panels.
- **The hash key `psub`** (`selection` | `event`) is view state, never an Admin
  default. `selection` is the default and is never written, so a link to Entire
  selection carries no `psub`. **Legacy rule:** a link that names a valid `event`
  and no valid `psub` opens the Event viewer, so every `#event=N` link made before
  the subpages keeps its meaning; an explicit `psub` always wins, and `psub=bogus`
  names nothing, so the rule applies. A Methodology badge to a Physics card sets
  no `psub` and opens Entire selection. Setting `event` never changes `psub`:
  switching subpage is the page's job.
- **Parking.** Leaving the viewer for Entire selection parks the event (its
  number, shower, origin, rule sentence and any replacement) in memory and sets
  `event` to null, so the link carries neither `event` nor `psub`. Coming back
  restores the parked event from the response in hand, with no request, when
  nothing was owed at the park and the particle filter has not moved since.
  Otherwise (a load, a pick or a follow was still in flight when the reader left,
  or the experiment was re-activated meanwhile) the event is asked for again and
  the follow policy applies, so the caption, the place line and the status bar
  always describe the filter in force. An experiment switch drops the parked event.
  An explicit `#psub=selection&event=N` link parks N at boot instead of drawing it.
- **The first draw.** Entering the viewer with no event (none parked, none in the
  link) waits for the Particle Filter block's count; with N > 0 the inspector draws
  the first *Pick for me* at the current draw (draw 0, seed 42, after an experiment
  switch) and the caption carries the server's sentence, which names the seed and
  the draw. With N = 0 `#event-empty` shows the block's empty line and no pick is
  sent; the first draw stays armed and fires when a particle commit widens the
  pool. A failed pick says "The first event could not be drawn: …" there. A cleared
  event-number box shows "No event drawn: type an event number, or press Pick for me
  or Most tilted.", and a cleared viewer never draws by itself, even after a park.
  Whatever the empty state says is also written to an always-present, visually
  hidden live region (`#event-live`), so a screen reader hears it.
- **A subpage loads when first shown, and again when stale** (after an experiment
  switch, or, for Entire selection, after a change that needed a request while the
  viewer was on show, such as Longitudinal Channels' Pooled). A switch to a fresh
  subpage sends nothing. A response that arrives after a switch or a park is dropped.
- **Deep links.** `?panel=event-…` opens the viewer first; any other Physics card
  opens Entire selection first (parking any event) before it scrolls.
- **A Details drawer belongs to its subpage.** A switch closes a drawer that
  describes the other subpage's card, and returning reopens it if its card still
  has notes; an experiment switch forgets both.
- **The tab is the way back.** The Event Inspector no longer replaces the
  ensemble grid, so it has no close button of its own; the compare grid's close
  button stays.
- **Standalone gating.** On single-shower hit data the viewer is offered with the
  one shower, and the radios the experiment cannot serve are greyed with the
  server's reason as their title: every attention channel and model the
  experiment lacks. `#channel-shut` states it in words ("Grad-CAM and Shap-CAM,
  raw and energy-weighted, are not available for this experiment: … The panels
  show the summed energy density."). The Models page's 3-D cards carry the same
  standing line for the network channels they cannot draw (Grad-CAM, Shap-CAM, the
  segmentation error), `Unavailable for this experiment: {labels}. {reason}`, in
  visible text beside their channel select, never a tooltip alone. A shut *Particle
  species* option, which no two-shower file can serve, keeps its reason as its title
  only (Martin's decision, 2026-11-16).
- **The aggregate shuts the tab.** Events-only data holds no hits, so the Event
  viewer tab is disabled (`aria-disabled`, a dashed border, the server's reason as
  its title) and activates nothing: the arrow, Home and End keys still reach it, so
  it is announced, but Enter, Space and clicks switch nothing. A sentence under the
  tab bar (`#psub-shut`, the tab's `aria-describedby`) says "The Event viewer is
  not available for this experiment: {reason}" in visible text. A link that asked
  for the viewer opens Entire selection, written to the hash, and the kind banner
  says "The Event viewer is not available for this experiment: {reason} Showing
  Entire selection."
- **Unchanged:** the 2 × 2's projections, the windowed axis, plot 4, the cards,
  the compare grid, `/api/selection-cells`, `/api/voxels` and the exports. The
  3-D view stays on the Models page (Views); the viewer's *Open in 3-D →* opens it
  on the same event.

### The particle filter

A reader who wants "a 5–6 GeV particle at 10–15°" and an event of it drawn in 2-D
and 3-D has no such filter in E₁, E₂ and D, which are per shower (E₁ for A, E₂
for B) and say nothing of angle. The **Particle Filter** block of the sidebar
(`#group-particle`, `static/js/controls/particle_filter.js`, the same markup on
both pages) holds up to four inclusive bounds: the incident momentum p in GeV
(step 0.05, two decimals) and the incident polar angle θ in **degrees** (step
0.1°, one decimal). Each unset bound is unbounded, and the filter is *active*
when any is set. There is no A/B choice.

- **A shower matches** when it deposited energy and each set bound holds for its
  own `incoming_momentum` and `incoming_theta` (θ compared in radians; the server
  converts once, and the filter's θ bounds are printed in degrees with the
  radians beside them, "θ in 10.0–15.0° (0.175–0.262 rad)"). An event is a
  **candidate** when it belongs to the experiment, the frame gate holds (a
  defined D on two-shower data; an incident direction and an entry point on
  single-shower data) and, only while a bound is set, at least one shower
  matches. **E₁, E₂ and D do not narrow the pool**, on either page: the pickers
  draw from every event of the experiment that can be placed (Martin's decision,
  2026-11-16; before it the pool was narrowed by the selection). The request says
  so with `basis=experiment` (see the API table), and no E₁/E₂/D key is ever sent
  with it. With no bound set the pool is the whole experiment that passes the
  frame gate.
- **What it narrows, and what it does not.** It narrows only the event pickers:
  *Pick for me*, *Most tilted*, the 3-D view's *Densest*, previous / next and the
  in-pool flag. The ensemble panels, every card
  and every existing number follow E₁, E₂ and D and do not move; the Models
  page's selection-scope and cloud drawers (and their paired projections) say so
  while the filter is active ("The particle filter
  (…) narrows the event pickers only; this view draws the whole selection of E₁,
  E₂ and D."), and the block carries the same hint.
- **The count is always on screen.** `GET /api/event/candidates` returns N, the
  matching showers per shower, the events matching with both, and the events
  that fail the frame gate; the block prints them ("N = … events hold a matching
  particle (… matching showers: … A, … B[; … match with both]), of the … events of
  the experiment"; with the filter off, "Particle filter off: the pickers draw from
  all … events of the experiment.").
  A second line counts the experiment's events the frame gate refuses and never offers
  (two-shower: "… have no defined separation (shower A deposited no energy) and are
  never offered; to draw one, type its number and choose shower B."; single-shower:
  "… have no incident direction or entry point, so the per-shower frames cannot
  place them and they are never offered.").
  The slider domains are the dataset's own p and θ ranges over the events the
  frame gate admits (`bounds`), so a bound at a domain edge is stored as null. A
  bound a newly chosen experiment's domain cannot hold is dropped, and the block
  says so once.
- **N = 0 is not an error.** Every picker is disabled with the sentence "N = 0:
  no event of the experiment with a defined separation holds a shower with … that
  deposited energy. Widen the particle filter." (single-shower
  data: "no event of the experiment with an incident direction and an entry point
  has its shower at …"; with the filter off, "the experiment holds no event the
  pickers can place") as its title, no error banner is shown, and
  a pinned event stays, flagged.
- **Where it shows.** Page 1 on the Event viewer subpage only, where the
  experiment serves it (the aggregate shuts the tab, and the block with it); it
  sends no count while hidden, and counts once when shown if its count is stale.
  Page 2 on Views where the 3-D event pair is offered (hidden by CSS on
  Distillations and Performance). On single-shower data the block holds p as well
  as θ: the shower's own `incoming_momentum`, labelled "Incident momentum of the
  shower (incoming_momentum), in GeV." On two-shower data p matches either
  shower's momentum.
- **View state, not an Admin default.** `particle_p_min`, `particle_p_max`,
  `particle_theta_min` and `particle_theta_max` are in the hash, read and written
  by both pages, and are not among the six Admin defaults. `filterParams()`
  does not carry them; `particleParams()` returns only the bounds that are set,
  so a request without a particle filter is the request it always was.
- **An E₁/E₂/D commit is free.** The pool ignores it, so it neither recounts the
  block nor reloads, replaces or flags a pinned event; only the Selection scope and
  the cloud of the Models page reload.
- **A particle commit is cheap.** It requests `/api/event/candidates` and the
  pinned event (on Page 2, the event pair's own requests) and nothing else: no
  `/api/projections`, no card.
- **Measured** (production `hits_all_models`, 20,325 events, 20,268 with a
  defined D; 2026-11-15, read-only): p 5–6 GeV matches 1,070 events (441 through
  A, 647 through B, 18 through both), and with θ 10–15° too, 107 (43, 65, 1).
  θ spans 3.0°–36.0° on the stored two-shower and aggregate experiments. These
  are measurements of one file on one day, not constants.

The pure sentences (counts, place, match, empty, ensemble) live in
`static/js/event_picker.js`, which every page module and drawer draws from, so
the interface says one thing everywhere.

### The Event Inspector and the compare-frames view

Two views lay nine panels out as the reference notebook's figures do — three
rows of frames by three projections (X–Y, X–Z, Y–Z) — in place of the 2 × 2
ensemble grid (`js/panels/frame_grid.js`; the cards are ordinary cards with
their own Details and Export buttons, ids `event-<frame>-<panel>` and
`compare-<frame>-<panel>`).

**The Event Inspector** (`#event=<n>&shower=a|b`, `GET /api/event`,
`query/event_inspector.py`) is the notebook's per-event comparison figure:
one shower of one event in the original detector coordinates, translated only
(every cell moved by −P₀) and local (moved and rotated by R(θ, φ)). What it
draws:

- **Rasters, not scatters.** The laboratory row is the native lattice, one
  bin per populated cell; the translated row integrates each cell's
  48.27 × 48.6 mm footprint onto a 20 mm grid by exact box overlap; the local
  row splits each footprint (with the 20.5 mm layer pitch) into
  k × k × k_z = 4 × 4 × 2 sub-deposits rotated with the shower, on a 20 mm
  grid with depth at the layer pitch. Every panel projects the whole depth
  (no entrance slab), as the notebook's do, and conserves the shower's energy
  (a test asserts it in all nine). The grids coarsen by doubling, disclosed,
  until the response fits the 100 KB contract; on the demonstration file a
  response is 18–69 KB in about 5 ms.
- **One window.** One half-width for all nine panels: the widest
  energy-weighted 0.1st–99.9th percentile range of the event's cells over x, y,
  z, u, v and w (u and v about the shower's own axis), plus one cell footprint
  so the cells at either end are drawn whole, snapped outward to 20 mm and never
  below 150 mm. Every panel is 1:1, so the tilt reads at its true angle. This is
  the co-registered frames' window (see CLAUDE.md §2) applied to one event. The
  notebook's rule, 1.15 × half the largest extent of the cloud, let one stray
  cell set the window: a single-shower event spanned 3.7 times the detector's
  depth (`query/event_inspector.py`). The cells beyond the window are **counted and not drawn**:
  `frames.<f>.outside_window` gives each frame's cells and energy, `window.rule`
  names them, and each panel's drawer states the energy it leaves out; both
  recorded two-shower events lose none, in any frame. The raster covers only the
  populated part, so a stray cell costs the window, not the payload. Depth is
  cropped to the event, which the ensemble frames never do, and the drawer says
  so. **The Event Inspector keeps this one shared half-width** so its nine panels
  stay square and directly comparable; `GET /api/event?window=per_axis` is the
  Models page's alternative (see [The 3-D views](#the-3-d-views)).
- **One ramp.** Every panel is the projected energy *surface density* in
  GeV per mm² — a cell's energy over its own lattice area, a bin's over its
  grid area — on one logarithmic ramp from the 1st percentile of the shower's
  positive cell densities (the notebook's `vmin`) to its brightest bin; bins
  below the floor are counted and drawn at the lowest colour, which on screen is
  the first colour of the palette that clears 3:1 against the card (see
  [Display channels](#display-channels)); the exported figure keeps the full
  ramp. No per-event *density* claim is made beyond that.
- **Marks.** The incident direction forward (dashed) and extrapolated
  backward (dotted) from the origin; the first-layer plane as a dash-dot rule
  at z = z₀ (original) and Δz = 0 (translated), and on the local X′Z′ panel
  the tilted line w = tan θ · u it maps to; the origin ✕ in the shower's
  colour. They travel as 3-D lines and points in each frame's coordinates and
  the client projects them (`panels/marks.js: projectMarks`). The
  principal-axis tilt — the angle between the energy-weighted principal axis
  of the local cloud and +w, the notebook's check on the rotation — is printed
  in the row label with the event's θ, φ, cell count and P₀, never drawn, and
  is untestable below three cells. No ensemble statistic appears anywhere.
- **The picker.** An event number, Prev / Next within the candidates, a shower
  radio, and two draws from one pool (the whole experiment's placeable events,
  narrowed by the [particle filter](#the-particle-filter) alone; E₁, E₂ and D do not
  narrow it). *Pick for me* is a uniform draw
  (`GET /api/event/pick?rule=uniform`): the pool's event numbers sorted
  ascending, permuted by a seeded shuffle (`numpy.random.default_rng(seed)`,
  seed 42), and draw k shows entry (k mod N) + 1, so no event repeats until all N
  have been drawn; the seed is fixed at 42 and each click advances the draw. The
  counter is carried across filter and particle commits and restarts at 0 only on
  an experiment switch, so consecutive draws of one pool never repeat before N
  of them. *Most tilted* is the notebook's `_select_events` rule on the pool
  (`rule=tilted`: events with more hits than the pool's (the candidates') mean, the 20 with
  the largest incident angle, one drawn at random; seed 42 first, then the next
  seed per click; when no candidate has more hits than the mean (always at N = 1)
  the 20 with the most hits are taken instead, and the rule's sentence says so; while the particle filter is active the angle ranked is the
  largest θ among the event's matching showers). Both print their rule. The
  page remembers where its pinned event came from (a link, a typed number, a
  pick, a step), in memory only: after a particle commit an event
  still in the pool is kept, a picked or stepped-to event that left it is
  replaced by a uniform draw and the caption says so ("Event 123 left the
  candidates; event 456 replaces it."), and a typed or linked event outside the
  pool is drawn as asked and flagged (hazard "event outside the candidates").
  An event outside the candidates is drawn as asked and flagged; none is ever
  flagged as outside the selection, because the selection does not govern the viewer.
  - **Shower focus.** After a pick, a step or a replacement the drawn shower is a
    matching one: the current shower when it matches, else the first matching
    (the server's `matched`, or the neighbour's `prev_matched` / `next_matched`
    for a step). A shower chosen by hand is drawn as asked and the caption says
    it does not match.
  - **The caption** (`#event-caption`) gives the kinematics line ("Event 5,019:
    1,234 hits in all, E₁ = … GeV, E₂ = … GeV, D = … mm."; on single-shower data
    "Event 12: 345 hits in all, p = … GeV."), the event's
    place ("Candidate 37 of 107, in event-number order."), which shower matches
    and its p and θ, the pick's rule and any replacement.
  - **N = 0** disables every picker with its reason, shows no error, and keeps a
    pinned event, flagged.
  - **Open in 3-D →** (`#event-open-3d`, shown while an event is pinned) opens the
    Models page's 3-D event view on this event and shower, with every filter and
    particle key; the Physics page keeps its own `event` and `shower`, so the tab
    back returns to the same pinned event. The D-frame draws no single event, so
    from it the 3-D view opens in the Absolute frame.
  The
  coordinates note, the window rule, the ramp rule and any coarsening are the
  panel's Details drawer; the export is the plot alone, named
  `event-<frame>-<panel>_ev<n><A|B>_…`.

**Compare frames** (`#compare=true`, the sidebar checkbox) is the notebook's
ensemble figure: the selection in the Absolute, per-shower translated and
Local frames, one row each, three `/api/projections` requests. Every row is
exactly that frame's own response — its own display mode (native lattice for
Absolute, the Continuous Field for the two co-registered frames), window,
ramp, overlays and Details drawer — so nothing is re-derived for the layout. A
frame the experiment does not serve is named as missing. The comparison belongs
to Entire selection and a pinned event no longer hides it: the two live on
different subpages.

### Display channels

| Channel | Per-bin value | Scale | Palette | Floor and clipping | Conserved |
|---|---|---|---|---|---|
| Average Hit Density | ΣE (lab, GeV); ⟨ρ⟩ = ΣE/(N·ΔA) (co-registered) | log₁₀: six decades below the brightest cell (lab); three decades of ρ_ref (co-registered) | the chosen sequential ramp | lab: clipped to the ramp ends, counted; co-registered: below 10⁻³ transparent, counted | yes |
| Grad-CAM Model Attention | energy-weighted mean Grad-CAM, ΣE·G / ΣE (or count-weighted) | linear, fixed 0–1 | sequential | nothing clipped; co-registered Continuous Field masks bins below 10⁻³ ρ_ref, counted | ratio of conserved sums |
| Energy-weighted Grad-CAM | ΣE·G (lab, GeV; co-registered, per event and mm²) | log₁₀, three decades below this selection's raw-grid peak | sequential | below 10⁻³ transparent, counted | yes |
| Shap-CAM Attribution | energy-weighted mean Shap-CAM | linear, −1 … +1 | PuOr | nothing clipped; masking as Grad-CAM | ratio of conserved sums |
| Energy-weighted Shap-CAM | ΣE·S, positive and negative parts kept as separate planes | signed log₁₀, ±(10⁻³ … 1) of the peak \|value\| | PuOr | \|v\| below 10⁻³ transparent, counted | each sign separately |

The CAM column read is `{model}_{absolute|trans|local}_{gradcam|shapcam}`, the
network of the selected model in the selected frame, the D-frame taking
the absolute networks; `meta.cam` names it with its normalisation. Angle- and
energy-network maps are normalised per shower and segmentation maps per event,
so an ensemble map mixes independently normalised maps: it shows *where* a
network attends, not how strongly one event compares with another, and every
CAM caption says so.

**On screen, every sequential ramp starts at its first 3:1 colour.** Viridis'
own first colour, `#440154`, is 1.06:1 against the `#1c2128` card, so a bin at
the bottom of the ramp was drawn and could not be seen. Each sequential ramp is
therefore re-indexed onto the run of its palette that clears 3:1 against the
card (`static/js/scale.js` `legibleSpan` and `rampTable`, built on
`chart_panel.legibleRamp`):

| Palette | 3:1 run on screen (of the palette's range) | First colour of the run |
|---|---|---|
| Viridis | 0.376 – 1 | `#2c728e`, 3.01:1 |
| Cividis | 0.482 – 1 | `#686b6f`, 3.02:1 |
| Plasma | 0.431 – 1 | `#b93389`, 3.00:1 |
| Turbo | 0.102 – 0.859 | `#4464d5`, 3.11:1 (its dark-red top, `#cc2c07` at 3.03:1, is dropped on screen) |

- **Untapered ramps** run over that span alone: the Absolute frame's GeV ramp
  (its code 1 is `#2b738e`, 3.04:1), the Event Inspector's areal densities, the
  3-D cubes' volumetric densities and Grad-CAM's fixed [0, 1].
- **Tapered relative ramps** (the D-frame, the per-shower frames and the 3-D
  ensemble cloud) climb from the palette's first colour to its first 3:1 colour
  across the faded half decade, as described under [the display floor](#separation-aligned-d-frame-the-translated-view-api-canonical).
- **The folded PuOr ramps are unchanged**: they are legible by construction. The
  2-D raw Shap-CAM ramp keeps its border-grey zero, since the number is in the
  readout. The 3-D cubes print no number, so a raw Shap-CAM cube near zero takes
  its sign's first 3:1 colour instead (`#a7550b`, 3.04:1, orange negative;
  `#7560a3`, 3.05:1, purple positive).
- **The colour bar and the raster agree**: the legend's stops are sampled from the
  same table the raster is painted through (`rampTable`; `decode.js` `codeTable`),
  so a bin, a cube and the bar show one colour for one value. Every spatial raster
  of both pages (the 2 × 2, compare-frames, the Event Inspector and the Models
  page's paired projections) is drawn through it.
- **Print and the exporter keep the full ramp**, from the palette's first colour,
  on white: `renderRaster` passes `legible` only for the screen, and the exported
  figure is the plot canvas alone.
- **Disclosure.** The Details drawers say where the screen ramp starts
  (`panel_notes.js` `rampStartNote`, taken from the same `legibleSpan` that paints
  the raster, so the sentence cannot drift from the colours): that the lowest
  drawn colour is the bottom of the colour scale, a bin below the ramp floor
  included, and not the palette's darkest colour. A tapered ramp says it fades in
  across 0.5 decade and reaches its 3:1 colour where the fade turns opaque. It
  appears in the *Marks and legend* section of the 2 × 2 and compare-frames
  panels (the Absolute entry panel's legend section holds only this line) and of
  the Event Inspector. A signed PuOr ramp adds nothing.
- **Why it matters.** In the recorded payloads of the Models page's 3-D event
  (`tests/fixtures/payloads/event_voxels_*.json`), 3,495 of the D-frame event's
  6,000 cubes and every cube of the raw Shap-CAM event were opaque and under 3:1
  before the change; none is now (the smallest is 3.04:1).

**On the light theme each colour-map slot draws a ramp made for white.** No
ramp made for a dark ground or for paper survives a white card. Viridis' and
Plasma's yellow ends vanish there (1.26:1 and 1.15:1), and a first attempt that
turned the ramps round onto white faded every shower in through a yellow fringe,
muddied Cividis to khaki-grey and cut Turbo to its orange end. So on the light
screen each slot draws its own white-grounded ramp (`palette.js`;
`scale.js` `screenPalette`, `THEME.sequentialPalettes`; Martin's directive of
2026-10-30). These are ColorBrewer colours, evenly spaced and interpolated in
CIELAB, each running from a pale tint at the display floor to a deep tone at
the peak, so contrast with the card rises with the value:

| Slot | Light ramp, floor to peak | L* | First 3:1 entry (marks) |
|---|---|---|---|
| Viridis | aqua `#e8f6f3`, emerald-teal, azure, indigo `#081d58` (GnBu / YlGnBu) | 95.8 → 13.4 | t = 0.537 |
| Cividis | ice-azure `#ebf3fb` to navy `#041633`, one hue (Blues / PuBu) | 95.5 → 7.6 | t = 0.384 |
| Plasma | apricot `#fff0d9`, coral-red, plum `#3f0047` (OrRd / RdPu) | 95.4 → 12.7 | t = 0.420 |
| Turbo | ice `#ebf3fb`, pale sky `#d1e5f0`, cerulean, emerald, amber, vermilion, garnet `#67001f` | not monotone | t = 0.722 (longest run) |

- **A continuous raster spans its ramp in full** (`field: true`). That covers
  the 2 × 2, the compare frames, the Event Inspector and the paired
  projections. Its floor takes the palest tint, and its peak takes the deepest
  tone. A bin sits among its neighbours, and a faint halo should read faint, so
  the 3:1 rule does not cut the raster's ramp on the light screen.
- **On a log scale a light raster goes through a transfer made for white**
  (`scale.js` `LIGHT_FIELD_GAMMA`, `lightField`; Martin's directive of
  2026-10-30).
  - **Why.** Taken linearly in log density, a bin at 1% of the peak sat a
    third of the way to the deepest tone. The faint spray round a shower then
    flooded the card with mid-tones (bright orange on the Plasma and Turbo
    slots), and the core read as a bruise.
  - **The transfer.** A bin a fraction t up the scale is drawn t^1.85 of the
    way along the ramp. On the three-decade relative ramp the bottom decade
    takes the palest 13% (L* 96 to 88 on every slot) and the top decade the
    deepest 53%, where the shower's structure is.
  - **The fade.** The floor fades into the card over 0.8 decade, 10⁻³ to
    10⁻²·² of the reference (`LIGHT_FIELD_FADE_DECADES`), not half a decade.
  - **The colour bar** is drawn from the same table and alphas, so a colour
    still reads off it at its own place, linear in log density between the
    labelled ends.
  - **Untouched:** linear scales (Grad-CAM's [0, 1]), the signed PuOr ramps,
    the marks that stand alone, the dark card and print.
- **A mark that stands alone on the card keeps 3:1.** A series line or bar, a
  2-D histogram cell and a surrogate-tree leaf each take the slot ramp's run at
  3:1 or more (the last column).
- **A 3-D cube takes the rasters' colour map** (Martin's directive, 2026-10-31).
  Cut to their 3:1 runs the ramps lost their pale ends, and the cubes read in a
  few deep tones that matched no bin of the projections beside them. On the
  light screen the cube table and the 3-D colour bar are the raster's own: the
  slot's ramp in full, through the transfer and its fade on a log scale, and
  raw Shap-CAM's zero in the border grey. The dark card's cubes are unchanged. That includes the energy panel's
  slices, which on the dark card still sample the categorical sub-range raw,
  with a first slice of 2.1:1 (recorded in TODO.md, because dark must not move).
- **The three monotone ramps lose lightness at every table entry.** The
  directive's emerald `#2ca25f` was left out of the Viridis slot after
  measuring it. At L* 59.2 it sat at nearly the lightness of the next anchor,
  `#1d91c0` (56.4), so the ramp either rose in lightness there or, spaced by
  lightness, swung from green to blue within nine entries, which reads as a
  contour.
- **Turbo's light ramp**, like Turbo, is not monotone in lightness. It is
  offered for detail, never as the default and never as colour-vision-safe. Its
  peak is 13.2:1 on white. The ice `#ebf3fb` leads it in: from pale sky it
  reached cerulean (L* 58) within a sixth of the ramp, so under the transfer its
  bottom decade fell to L* 65.
- **Overlays on the raster** (Martin's directive of 2026-10-30).
  - **Nothing is laid under them.** A white casing under each, tried first,
    fused the anchors, bars and centroids of the narrow D–Y′ strip into one
    white blob and banded the dashed axes through the core. `THEME.markCasing`
    is retired: null in every theme, kept only because the dark golden holds
    every dark token.
  - **An ensemble or windowed axis** is one 1.25 px dashed line in its shower's
    colour.
  - **A strip draws small marks.** On a plot under 70 px tall, such as the D–Y′
    entrance strip of a widely separated pair, the anchor rings are 8 px, the
    centroids 6 px, bars and lines at most 1.2 px and no outline above 1 px
    (`canonical_overlays.js` `stripMarks`), so the two showers' marks never
    meet across the gap between them.
  - **The wedges.** An ensemble axis's two wedges are faint washes carried by
    their outlines, so neither lays smoke over the raster. The spread is 0.03,
    against the dark card's 0.108, with dashed long sides. The 95% envelope of
    the mean, which at N = 2 spans the panel, is 0.07 with thin solid ones.
- **The drawers and the colour-map options** say what each slot draws on the
  light theme, and the drawers state the transfer and its fade.
- **Print** keeps the standard ramps, taken linearly to its hard floor, and the
  marks at their usual sizes, whichever theme is on screen.

**Conservation, measured on production.** ΣE·Grad-CAM and the positive and
negative ΣE·Shap-CAM parts, inside plus outside each grid, equal direct DuckDB
sums over the selected hits to ≤ 3.3 × 10⁻¹³ in all four frames and all three
networks; the served totals are identical at R = 50, 150, 300, 400 and in both
display modes.

**Shap-CAM is signed, so it takes a diverging ramp.** 11–64% of the angle- and
energy-network attributions are negative. ColorBrewer PuOr is used — orange
negative, purple positive — and a signed payload is painted with it whatever
sequential ramp is chosen (the colour-map control is disabled and says why).

- **In print** it is the standard 11-class scheme, whose light centre marks
  zero on white paper.
- **On the dark screen it is folded.** The standard scheme's strongest colours
  vanish into the `#1c2128` card (`#2d004b` at 1.07:1 and `#7f3b08` at 1.95:1
  WCAG contrast), and its `#f7f7f7` centre makes a bright halo round every
  near-zero bin. Each arm therefore runs from the card outwards through PuOr's
  own colours, brightness rising with |value| and hue alone giving the sign.
  The first 3:1 colour of each arm (`#b35806` 3.3:1, `#8073ac` 3.8:1) sits at
  10^−2.5 of the peak, where the taper above the 10⁻³ band reaches full
  opacity, so nothing a reader is asked to see is drawn below 3:1. Raw Shap-CAM
  puts zero at border grey `#30363d`, so a populated bin with zero attribution
  stays distinct from an empty one. The other anchors of both arms are placed
  by CIE lightness, so equal |value| of either sign reads equally bright:
  mirrored codes agree to 15% in contrast on the signed log and 9% on the
  linear ramp. (Spaced evenly, the purple arm of the linear ramp had stayed
  below 3:1 until |v| = 0.43 while the orange one crossed it at 0.24.)
- **On the light screen it keeps its standard direction, re-anchored**
  (`puor_light`, `puor_light_linear`). On white the standard order already
  raises contrast with |value|, but its pastels sit below 3:1 over the lower two
  decades of the signed log.
  - **The arms.** Each runs from the card outwards through PuOr's own colours in
    their standard order.
  - **The first 3:1 colours.** `#d37610` (3.30:1) and `#9287b9` (3.29:1) are
    points on PuOr's path at one L*. They sit at 10^−2.5 of the peak, as on the
    dark card.
  - **The ends.** `#7f3b08` and `#603b91` (both L* 33.3). Running the purple arm
    on to `#2d004b` would make mirrored codes differ by 2.1×.
  - **The mirror.** Mirrored codes agree within 1.5% in contrast on the signed
    log and 1.8% on the linear ramp.
  - **Zero.** Raw Shap-CAM and the correlation matrix put it at the light border
    `#d0d7de` (1.45:1), so a populated zero stays distinct from an empty bin.
  - **Correlation labels.** A label takes the text ink, white or black,
    whichever contrasts most with its cell: 4.59:1 at worst.

The legends mark both signs and zero (`+10⁰ a.u.`, `±10⁻³`, `−10⁰ a.u.`; `+1.00`,
`0`, `−1.00`). Every rendered negative number in the interface and the exported
figures — ticks, legend ends, tooltips, captions, the Details drawer — is set
with the
minus sign U+2212, never a hyphen (`static/js/format.js`, `calosrv/text.py`).

### Model performance cards

`GET /api/model-performance?model=&coord_system=` evaluates one of the nine
networks over the selection and returns self-describing `cards[]`: value, unit,
standard error, a 95% interval named by its method, N and a note. Below N = 15 a
card shows its interval beside its SE, and its small-sample caveats (the c₄ bias
of σ, an untestable shape) under the label.

| Model | Cards (headline in bold) | Uncertainty |
|---|---|---|
| Segmentation | **voxel accuracy**, **energy-weighted MAE**, MAE, RMSE, F1 (shower A), split cells | ratios of sums over hits, with the events as clusters: linearised-ratio SE and Student-t interval, from five sums per metric in one pass over the event table |
| Energy | **σ of (pred − true)/true** per shower, relative bias, RMSE (GeV), correlation | σ: ddof = 1 with its χ² interval and the c₄ note below N = 15; bias: Student-t; RMSE: t-interval on the mean squared residual; correlation: Fisher z |
| Angle | **σ of θ_pred − θ_true** per shower (mrad), bias, RMSE | as for energy; θ does not wrap, so its mean is a meaningful bias |

Showers A and B are reported separately, each with its own N; an event without
shower-A hits has no A prediction and is dropped from A, never zero-filled.
"Split cells" is a property of the data, not of the network: every such cell is
two rows, so the unweighted per-hit counts see it twice. On the full production
selection (20,268 events):

| | Absolute (`absolute`) | Per-shower translated (`trans`) | Local (`local`) |
|---|---|---|---|
| Voxel accuracy | 76.92% | 69.69% | 67.40% |
| Energy-weighted MAE | 16.47% | 22.79% | 24.25% |
| Energy σ_rel A / B | 23.95% / 34.43% | 17.56% / 23.76% | 23.67% / 29.69% |
| θ σ A / B | 3.43 / 7.34 mrad | 73.1 / 81.1 mrad | 23.1 / 31.3 mrad |

Each value was checked against an independent recomputation from the Parquet
archive. The cards answer in 7–11 ms.

The energy panel (plot 4) stays the **segmentation** reconstruction in every
model view, built from the selected frame's segmentation network, and names
that network in `meta.network`. Its response is measured as served: at the
maximum of eight D slices the fitted curves alone reached 67 KB of a 120 KB
response, so while it is over 100 KB the curves are re-sampled at 150, 100, 75
or 50 points — each point still the exact fitted Gaussian — and the step is
stated in the energy panel's Details drawer. A synthetic file with 1, 2, 7, 8, 14, 15, 19, 20
and 200 events per slice (`tests/synthetic_all_models.py`) checks every
low-N rung against the budget.

### The physics section

Under the 2 × 2 sit nine cards, the reference notebooks' physics figures. Each
has the anatomy of every other card on the page (Details first in the toolbar,
the plot-only Export last, which the statistics table lacks), and each **loads
when it scrolls into view**: one
`IntersectionObserver` over the scrolling column (`rootMargin: '0px'`, so
nothing is requested before the reader could see it, at the cost of an empty
plot for the length of a cold query) asks for a card the first time it is
visible, and again only when its request changes. A filter change therefore
re-asks the visible cards and leaves the others to load when they scroll in
(`js/lazy_cards.js`, `js/physics_section.js`). A request the server refuses with
a 4xx, the 422 of a shut capability above all, counts as answered: the card
shows the server's reason, since asking again would only repeat it. A load whose
card's request changed while it ran (a 3-D pair hidden mid-load on the Models page
turns its key to null and draws nothing) counts as nothing, so the card is loaded
again, from the response in hand, when the request is its own again. The section
is hidden together with the 2 × 2 while the compare view replaces it, and
with the whole Entire selection subpage while the Event viewer is on show.

| Card id | Title | Request | What it draws |
|---|---|---|---|
| `profile-w`, `profile-r` | Longitudinal Profile along w; Radial Profile along ρ | `/api/profiles`, one request for both | each shower's fraction of its energy per cm, along depth w (bins of the 20.5 mm layer pitch) and along transverse radius ρ (10 mm bins): the per-shower mean, its SD band, its Student-t envelope and the pooled ratio of sums |
| `response-b1` | Sampling Fraction — Per-Event Distribution | `/api/response`, one request for the three | the distribution of f = E_dep / p per event, with its mean, SD and the calibration's 1/c |
| `response-b2` | Sampling Fraction vs. Incident Momentum | | the mean of f per 1 GeV momentum bin with its 95% interval and SD |
| `response-res` | Relative Resolution σ/μ vs. Incident Momentum | | σ/μ per 1 GeV bin, of c · E_dep and of E_dep / p |
| `response-b3` | Response vs. Incident Momentum p | `/api/energy-distribution?slice_by=momentum` | the reconstructed energy in momentum slices, one sub-plot and one energy axis per slice, with the energy panel's fits and low-N ladder |
| `distribution` | Distributions by Momentum Bin | `/api/distributions` | one step outline per 1 GeV bin of u, v, w, hit energy, θ, φ or p |
| `correlation` | Hit-level Pearson Correlation | `/api/correlations` | the lower triangle of the correlation matrix of seven variables, with intervals |
| `statistics` | Selection Statistics — describe() | `/api/statistics` | a table, not a chart: pandas `describe()` of the hit coordinates and energy, and the negative-depth block |

What the marks mean, per card:

- **Profiles.** The primary line is the per-shower mean (every shower weighs the
  same); the uncapped shaded band is the SD of the per-shower fractions
  (ddof = 1), where individual showers lie; the thin capped envelope is the 95%
  Student-t interval of the mean, cluster-robust with the event as the cluster
  where two showers of an event are pooled; and a dashed line is the pooled
  ratio of sums, the notebook's estimator, with its own capped interval. They
  are four quantities and four marks, and each tooltip names its own. Depth is
  along each shower's incident direction (`w`, the Local frame) or each
  shower's own native layers (`native`, per-shower translated); the **Notebook
  convention** toggle drops hits behind the entry plane (`w < −10⁻⁶ mm`) from
  every bin *and* from each shower's normaliser, and is refused with native
  layers because it is defined along w. The y axis is set from the two lines
  alone and starts at zero; a band or interval that leaves it is clipped with a
  caret and counted in the drawer.
- **Response cards.** B1 draws the mean of the per-event fractions with its
  Student-t interval and the calibration's `1/c = Σ E_dep / Σ p` with its own
  interval, as two different quantities (see
  [Energy calibration](#energy-calibration)). B2 draws, per 1 GeV bin, the mean
  with its 95% Student-t whisker (at every N and in every bin, so a whisker never
  changes meaning along the axis) and the SD as an uncapped box. The resolution
  σ/μ takes the **χ² interval of σ divided by μ** as its whisker: it is never
  negative and carries the skew of σ's sampling distribution, which dominates at
  small N. μ's own uncertainty is neglected, which the payload says, and the
  delta-method standard error travels beside it for the tooltip. It has two
  series because the resolution of the calibrated energy in a 1 GeV bin includes
  the momentum spread inside the bin (a uniform 0–1 GeV momentum alone gives
  σ/μ = 0.58 in bin 0): E_dep / p divides it out.
- **B3, the response grid.** It lives on the energy panel's route, so it has the
  same machinery and the same payload guard. `p_slices=notebook` is the
  CALIBRATION notebook's windows 1, 2, 5, 10, 15 and 19 GeV ± 0.5 GeV (set
  `p_half_width`, up to 10 GeV); `p_slices=bins` is the producer's 1 GeV bins; a
  comma list gives window centres. Each slice gets its own energy axis, because
  a 1 GeV and a 19 GeV slice share no useful range, and the grid never shares
  one x axis. Two showers per event are placed each by its own momentum, and
  the `series` choice (`truth`, `model`, `all`) selects the deposit split by the
  true segmentation fraction, the network's split, or both. The card grows to
  hold every slice. Each slice's core Gaussian is on its histogram's
  normalisation (see [Low statistics in plot 4](#low-statistics-in-plot-4)), and
  its drawer carries the same *Reading the density axis* section as plot 4's.
- **Distributions.** u, v and w are the Local-frame hit coordinates as
  footprint-splatted counts (each hit's footprint is split into k = 2
  sub-deposits per axis and depth, gap-free, so a count can be a multiple of 1/8;
  40 mm bins for u and v, the 20.5 mm layer pitch for w), with the comb measured
  on the pooled raw profile and named; hit energy is on
  log-spaced bins over the 1st–99th percentile; θ, φ and p are the showers'
  incident kinematics, each shower once (`weighting=shower`) or weighted by its
  hit count (`weighting=hit`, the notebook's hit sample computed exactly). φ is
  drawn over its full period (−π, π], never cropped and never averaged: each
  series' R̄ and Rayleigh p are in its tooltip. A series below 15 showers is
  dashed. Counts outside the display range are counted per series, never
  dropped.
- **Correlations.** r is on PuOr, symmetric about zero and linear on [−1, +1]
  (the folded variant on the dark card), with the value printed in each cell.
  Hits of one shower are not independent pairs, so the interval is a Fisher-z
  with an **event-grouped jackknife** (64 groups of `event_number` mod 64, or
  one per event below 64), whose method, group count and effective N the tooltip
  names beside the naive hit count. An azimuth has no linear correlation: its
  cells are hatched, off the colour scale, and carry Mardia's circular–linear R
  where the server quotes one.
- **Statistics.** Count, mean, SD (ddof = 1), min, quartiles and max are
  unweighted, one observation per hit, as pandas does; the energy-weighted mean
  and quartiles sit under their own header. No standard error of a hit-level mean is
  quoted, because the hits of a shower are correlated and a hit count would claim
  a precision the events lack. The absolute frame adds the notebook's
  `z − 3649 mm` row (see [The z convention](#the-z-convention)). The
  **negative-depth block** (C9) is the share of energy, of hits and of events
  (or showers) with a hit at `w < −10⁻⁶ mm`, by momentum split (p < 1, 1–10 and
  > 10 GeV), each with the interval the server names: a cluster ratio interval
  for the fractions, Wilson for the share of events. On the electron file 95.10%
  of events hold such a hit, and they carry 3.98% of the energy. The Local
  frame's `/api/projections` response carries the same block as
  `frame.negative_w`, and the status bar's **w < 0** readout reads it.

Every card keeps to CLAUDE.md §2: a display range follows the robust series
(N ≥ 20) and starts at zero, a mark that leaves it is clipped with a caret and
counted in the Details drawer, and a density that cannot be estimated leaves its
axis unlabelled. Which mark each sample size supports is in
[Low statistics](#low-statistics-in-plot-4).

### Page 1 for each kind of experiment

The Physics page is planned from the experiment's capability block
(`js/capabilities.js`, `page1Plan`), never from a guess about its kind, and the
block is the server's (`query/capabilities.py`):

- **Two-shower hits**: everything described above, with an **A / B / Both**
  toggle on the cards that have two showers to show.
- **Single-shower hits** have one shower per event.
  - *Filters.* The sidebar has one slider, **p — incident momentum [GeV]**, the
    shower's own `incoming_momentum`, sent as `e1_min` and `e1_max`; E₂, D and
    the undefined-D option are hidden and never sent, and the status bar has no
    separation readouts. The Event Inspector's shower radio offers only the one
    shower of the event.
  - *Event viewer and gating.* The viewer is offered, with its one shower. The
    channel and model radios the experiment cannot serve are greyed with the
    server's reason as their title, and `#channel-shut` says in words that the
    panels show the summed energy density; the Models page's 3-D cards carry a
    standing "Unavailable for this experiment: …" line.
  - *Frames and channels.* Absolute, and under *Shower-Aligned* the per-shower
    *Translated* (API `trans`, which here is a radio of its own) and *Local*. The
    D-frame radio is disabled with the server's reason (it needs two showers).
    The channel is density; there is no network, so the model selector has
    nothing to drive.
  - *Plot 4* is the **response grid** (B3) on the notebook's six windows, titled
    "Response vs. Incident Momentum p", with the fitted μ and σ table below it.
    Those six windows fit the 2 × 2 cell. The full-width
    **Response vs. Incident Momentum p** card below opens on the producer's
    1 GeV bins and grows to fit every slice, and a link under plot 4 leads to it.
  - *The missing-predictions banner.* CLAUDE.md §3 asks for a prominent warning
    when predictions are absent and ground-truth baselines are shown instead. A
    kind with no networks gets one, leading with the server's reason: no model
    predictions in this experiment, the panels show ground-truth baselines only
    (deposited energy, incident momenta and their distributions), the attention
    channels, model cards and network energy reconstruction are unavailable, and
    no prediction is substituted. It stays until the experiment changes.
- **Events only** (the aggregate) has no hits.
  - *Notice.* The 2 × 2 is replaced by **No hits to project**, with the server's
    reason and a sentence saying that the cards below are computed from the
    per-event table.
  - *Controls.* The spatial control groups are hidden rather than left
    disabled: the reference-frame tier with its **Compare frames** checkbox and
    the Event Picker and Particle Filter, the display resolution, the display channel and
    the colour map. The notice says why. The **Event viewer tab is shut** with the
    server's reason (see [The Physics page's two subpages](#the-physics-pages-two-subpages)).
  - *Cards.* The four hit-level cards (both profiles, correlations, statistics)
    are not built; B1, B2, the resolution, B3 and the distributions of θ, φ and
    p are. Each carries the aggregate's censored-sample notice into its drawer
    (see [Expected schema](#expected-schema)).
- **A frame the new experiment lacks falls back to Absolute**, with a one-line
  notice in the kind banner, when the experiment is switched to one of another
  kind: the D-frame has no radio on a single shower, and a single shower's
  *Translated* is the legacy per-shower frame on two. *Local* carries over both
  ways. Opening a `#frame=trans` link or a saved default is not a switch, so
  those still open the legacy frame; nor is a switch between experiments of one
  kind, or to the events-only kind, whose frame tier is hidden.
- **A stale experiment** (derived tables from an earlier release, see
  [Storage](#storage-duckdb-tables-and-the-parquet-archive)) keeps working
  where it always did. Each card that needs the newer tables is shut with the
  server's reason on it and a **Rebuild derived tables…** button that opens
  Admin Settings, whose Derived tables section lists every experiment's version
  and runs the [rebuild](#rebuilding-derived-tables). The kind banner carries
  the same notice. The cards come back when the rebuild commits.

### Low statistics in plot 4

**Reported numbers and drawn marks are gated separately.** A table cell makes no
claim about the shape of a distribution; a smooth curve does. So μ, σ and σ/μ are
reported from **N = 2** — with their standard errors and, on hover, their
asymmetric 95% intervals — while each mark on the canvas waits for the sample
size that supports it:

| Floor | What it gates |
|---|---|
| N ≥ 2 | μ, σ, σ/μ as reported numbers (at N = 2, flagged `moments (1 d.o.f.)`) |
| N ≥ 8 | the continuous parametric density curve |
| N ≥ 15 | the density histogram, and the iterated ±2.5σ core refit |
| N ≥ 20 | the robust width and the Gaussian-shape verdict |
| N ≥ 300 | the resolution card's tail share of a window (events beyond 3 robust σ): a Gaussian sample of fewer events exceeds 0.27 % by chance |

The histogram has the highest floor for a reason specific to the estimator: a
`density=True` histogram normalises by `N × bin_width`, so once the bins are
finer than the spacing between events each occupied bin holds exactly one and
reports a height set by the binning rather than by the distribution — the tall
narrow spikes the panel used to show at small N. That argument is about the
histogram and does not extend to the mean and width of the same events.

Below the histogram floor the panel draws the individual events as baseline
ticks, the sample dispersion as an uncapped shaded band, and the mean with its
**95% confidence interval** (Student-t, not a normal approximation) as a capped
whisker. The band and the whisker are deliberately different marks: they differ
by a factor of √N and answer opposite questions — how spread out the events are,
against how precisely the mean is known — and each tooltip says which it is.
These marks sit in a tinted, captioned band at the foot of the plot whose
vertical positions are drawing offsets rather than densities, which the caption
and every tooltip in it state.

Above the histogram floor the bin count follows the sample size (Rice rule,
clamped to 8–120) driven by the smallest slice whose histogram is drawn, so all
slices share one binning and none is finer than its own statistics support.

**The y-axis is scaled from the statistically robust slices only.** A fitted
curve peaks at `1/(σ√2π)`, so a thin slice with a poorly determined σ would
flatten every well-measured slice beside it — measured on a test set, two
10-event slices peaked at 2.52 and 2.09 GeV⁻¹ against a robust maximum of 0.38.
Thin curves are therefore drawn de-weighted, adapt to the established range, and
where one overflows it is clipped with a caret at the axis top and named, with
its true peak, in the energy card's notice (`#energy-sparse`) and the Details
drawer. If no slice reaches N = 15 the axis is labelled
*provisional*; if nothing estimable is drawn at all the density axis is left
unlabelled rather than showing a 0–1 grid nothing is measured against.

Widths are the unbiased sample estimator (`ddof = 1`) in both architectures; the
population form understates σ by 18% at N = 3 and below 0.3% above a few hundred
events. `calosrv` also reports a `ddof = 0` width so the reference notebook stays
directly comparable.

The x-axis range is rounded outward to clean tick boundaries *before* anything
is binned, so bars, curve and labels share one range and a raw percentile bound
such as `9.197060758` can never reach a tick. The y-axis is labelled
**Probability Density [GeV⁻¹]** with an ⓘ explaining that a density integrates
to 1.0 and legitimately exceeds 1.0 when the distribution is narrow. (The
explainer says "*A* density integrates to 1.0", not "the curve": see the next
paragraphs.)

**A curve drawn over a histogram shares its normalisation.** A
`density=True` histogram divides by the events it holds, so a Gaussian beside it
must carry the same unit per event or the two disagree about how much of the
sample it describes. The core Gaussian's area is therefore the number of events
it describes divided by the count the histogram normalises by
(`calosrv/query/energy.py` `build_series`, `stats/gaussian.py` `curve_area`):

- **When the ±2.5σ core refit cut events,** the Gaussian describes
  n_core / 0.98078 events. The window sits at 2.5 × the *truncated* width, while
  the curve is drawn with the de-biased σ (`sigma_core`, the window over
  k = 0.93656), so in units of the drawn σ the window is ±2.341, and its coverage
  is 2Φ(2.341) − 1 = 0.98078, not 2Φ(2.5) − 1 = 0.98758. Measured on 10⁶ Gaussian
  events with a 5% uniform tail, 0.98078 recovers the Gaussian count to
  6 × 10⁻⁵ and 0.98758 leaves the area 0.7% short (a test pins it). The area is
  then below 1 by the tail the curve does not describe. On the XGBoost momentum
  residuals in `tests/fixtures/payloads/pred_density_xgb_energy.json`, 47 core events divided by 0.981
  give 47.9 described events over the 61 the histogram holds, an area of 0.786,
  and the curve's peak falls from 12.11 to 9.51.
- **When the window cut nothing** the area is 1, or n / n_in_range, slightly
  above 1, when events beyond the energy axis are not in the histogram (shower B
  of slice 4 in the `energy_synthetic_trans` golden: 268 events, 260 inside the
  axis, area 1.031).
- **Without a histogram** (the `curve+strip` regime below N = 15, where no core
  refit runs) there are no bars to share a normalisation with and the curve keeps
  unit area.

`curve_peak` is the drawn curve's peak, so every scale and clipping reader sees
the curve as drawn; the axis rule is unchanged, and only series with N ≥ 15 set
the range. The same ladder serves Page 1's separation slices, the momentum view,
B3 and the Models page's residual cards. Disclosure: the drawers of the energy
panel and of B3 carry the sentence under *Reading the density axis*
(`panel_notes.js` `CURVE_AREA_NOTE`), and the tooltip of a residual card's curve
names its area ("area = share of showers in the Gaussian core, 79%: it describes
47.9 of the 61 showers the histogram holds"), read back client-side as
`curve_peak · σ_core · √(2π)` so that no payload field was added. The
tooltips of Page 1's energy panel and B3 do not print the area.

Separation slice is carried by colour, shower identity by line style (A solid,
B dashed), and the isolated references by dotted vertical markers at μ with a
shaded μ ± σ band — drawn as position-and-width rather than as density curves,
because their stated 5% resolution is an order of magnitude narrower than the
reconstructed distributions and a curve that narrow takes the y-axis with it.
An **A / B / Both** toggle filters by shower without a round trip.

**The physics cards use the same floors, and add these gates.** The
reported number and the drawn mark are gated separately there too, and the
density histogram and curve of B3 and of the distribution cards follow the table
above. What the cards add:

| Floor | What it gates |
|---|---|
| N = 1 | a single shower or event is drawn as itself, with no SD band and no envelope: the profile card says "single shower, not an ensemble" |
| N ≥ 1 | a **Wilson** score interval of a proportion (the share of events with a hit at negative depth); events are the unit, and showers only where each event holds one |
| N ≥ 2 | the **SD band**, an uncapped shaded range, ddof = 1, and the **Student-t envelope** of a mean, a capped whisker on N − 1 degrees of freedom (the event as the cluster where two showers share it); at N = 2 both are labelled "1 d.o.f." |
| N < 20 | such a summary is labelled *weak* (`weak (N = n)`) and its display range *provisional* on the axis |
| N ≥ 4 | a **Fisher-z** interval of a Pearson r (N events; r itself from N = 3, the event-grouped jackknife from 4 groups); Mardia's circular–linear R of a correlation with an azimuth from 8 distinct azimuths |
| N ≥ 6 | the distribution-free **order-statistic interval** of a median; below 6 even [x₍₁₎, x₍ₙ₎] covers less than 95%, so none is quoted |
| N ≥ 8 | a Gaussian **KDE** (Silverman bandwidth), the same floor as the parametric curve |
| N ≥ 20 | the seeded **bootstrap** interval of a median (2,000 replicates), beside the order-statistic one as a cross-check |

The SD band and the envelope answer different questions and differ by √N: the
envelope is wider than the band for N ≤ 6, because t(0.975, N − 1)/√N exceeds 1
up to that N, and narrower from 7. Each tooltip names which one it is.

### Spatial resolution: two modes

**Native Detector Lattice** gives one bin per real calorimeter cell —
212 × 104 transverse, 60 depth layers on the production file. Because a bin index
is an *ordinal* over the cell coordinates that actually occur, every
one-dimensional bin corresponds to a cell that exists, so the depth axes carry no
empty-bin comb.

> **The XY panel is the exception, and the interface says so.** That panel is a
> product of two ordinal axes, and the populated `(x, y)` pairs are *not* the
> full product: this detector's transverse cells are staggered, so adjacent x
> columns intersect different subsets of the y cells. Measured on the production
> file, adjacent native columns alternate between 46.2% and 42.3% occupancy, and
> the lag-1 autocorrelation of the detrended column profile is −0.25. The result
> is a fine vertical comb which is **detector segmentation, not shower
> structure**. The server measures this per request; the XY panel's Details
> button is flagged and its drawer names it, as does the ⓘ beside Spatial
> Resolution. Switching to Continuous Field merges the staggered pairs: the same
> selection at R = 150 measures +0.05 with 90% occupancy, and at R = 104 it is
> +0.85 with 94%. This is the same effect `calodash/constants.py` documented for
> the batch pipeline, where a 50.5 mm transverse bin was chosen for exactly this
> reason.

**Continuous Field** builds a uniform grid at resolution R: `R_x = R`,
`R_y = round(R · n_y / n_x)`, and `R_z` **locked** to the native sampling layers,
because there is no measurement between two scintillator layers 20.5 mm apart.
Energy is distributed by *geometric overlap*, not point-binned, so the image
refines as R rises without picket-fencing. Resampling runs in NumPy against a
cached native-resolution bundle, so changing R costs no database access.

> The transverse x lattice is **not** uniformly spaced — cells sit in tight pairs
> 4.4 mm apart with a group pitch alternating 43.87 / 48.27 mm. Panels are
> therefore positioned from physical millimetre extents, never from matrix shape.

### Display modes in the Separation-Aligned frames

In the D-frame the two modes act on the uniform 20 mm accumulation grid,
not on the lattice. They mean different things there, so the radios are
relabelled and each frame keeps its own mode.

**Native Grid** *(raw 20 mm bins, audit)* sends the cropped accumulation bins
as they are. `r_x` and `r_y` are the cropped shape, and the kernel is `none`.
The payload guard may box-merge bins pairwise. It is the audit view:

- it shows a cell-footprint comb exactly as measured;
- its Grad-CAM leaves only hitless bins transparent;
- `kernel_attenuation` is 1.0 on every panel.

A handful of rotated events shows each 48 mm cell as a tilted block, so this is
not the view the frame opens in. On screen a Native Grid raster is first
enlarged by an integer nearest-neighbour factor, up to about 2048 px and at most
×32, before the browser scales it. The raw bins then read as crisp blocks rather
than a bilinear blur of a 33 × 20 bitmap that the payload does not contain.
A Continuous Field Y′Z′ or X′Z′ raster gets the same enlargement along its 60
depth columns only (60 → 1920 px, rows untouched), so the browser's smooth
upscale acts along the transverse rows, which the kernel reconstructed, and
never blends two sampling layers.

**Continuous Field** *(kernel reconstruction)* is where the D-frame
opens. It reconstructs **x′ and y′ only** with a conservative kernel
(`grid/kernel.py`, applied by `query/reconstruct.py`). R sets the display bins
across the entry-panel (D–Y′) window. The kernel, not R, sets the resolution: no detail exists
below the 20 mm grid or the 48 mm cell.

| Selection | Kernel | Spread per 20 mm bin (RMS) | Total x′ blur, with the k × k footprint splat and the 20 mm binning |
|---|---|---|---|
| N < 50 | Gaussian, σ = 10 mm, over each uniform bin | 11.5 mm | 17.7 mm at k = 2, 18.9 mm at k = 6 |
| N ≥ 50 | bilinear tent: exact linear interpolation between bin centres | 8.2 mm | 15.7 mm at k = 2, 17.0 mm at k = 6 |

- **Why two kernels.** A handful of events leaves rotated cell blocks that the
  tent alone would still show. From 50 events the ensemble of rotation angles
  fills the footprint.
- **The switch at N = 50.** The tent is 29% narrower. Re-rendering the
  production N = 49 and N = 50 bundles with both kernels shows that the switch
  raises the displayed X′Y′ peak by 6–7% and the depth peaks by 4–5%. The
  kernel sentence (`frame.reconstruction.note`, in the notices and the panel's
  Details drawer) discloses it.
- **Which source bins.** Each axis is reconstructed from the full accumulation
  axis sliced to the window plus the kernel's reach: one bin for the tent,
  ⌈9σ/p⌉ + 1 for the Gaussian, whose tail is exactly zero past 9σ. Energy just
  outside the window therefore blurs in, and energy leaving it is counted. On
  X′Y′ the in-window total agrees with the row and column inside-weights applied
  to the raw grid to 3.5 × 10⁻¹⁶ relative.
- **Grad-CAM** uses the same operator on the numerator and the denominator (a
  normalised convolution), so a constant attention field stays exactly
  constant.
- **Depth** keeps its 60 native sampling layers in both modes and is never
  smoothed or interpolated. There is no measurement between two layers 20.5 mm
  apart.

Bicubic interpolation was rejected: its negative lobes give negative density and
overshoot the peak. Point interpolation was rejected because it does not
conserve energy. The display caption names the kernel, σ, its RMS spread, the
total blur, the display pitch and the N gate.

The Local and the legacy per-shower translated frames use the same two modes on
their own 20 mm grids, with the same labels.

**One mode per frame.** The state holds `display_lab` (default `native`, the
hardware lattice), and `display_trans`, `display_local` and `display_canonical`
(default `continuous`).
`state.get('display')` and `set({display})` address the active frame's key.
Switching frame and back returns each frame to the mode it was left in, and
re-syncs the radios, their per-frame labels, the R control and its hint. The
hash writes each key only when it differs from its default. A pre-split
`#display=native` link still works: it is applied to the active frame, unless
the link also carries that frame's own key. Canonical links written before the
split never carried `display`, because Native was the default, so they would
open in Continuous Field — and, since the Absolute frame became the default,
they open in the Absolute frame unless they name `frame=canonical`.

**Switching costs no scan.** A co-registered cache key names the frame kind,
the selection, the sampling, the accumulation grid, k (and k_z), the footprint
and the network. It says nothing about the channel, the display mode, R or the
kernel, all of which are applied afterwards to the cached raw grid. A channel,
mode or R change is therefore a re-render: 23–47 ms for the whole request on the
production file. A model change scans once per selection; a density request is
served from any network's bundle, since density reads no CAM plane.

### Longitudinal Channels and the Z depth label

**The Absolute depth axis reads Z = z − 3649 mm.** The depth panels and the 3-D
views of the Absolute frame title their axis `Z = z − 3649 — depth [mm]`, with
round Z ticks from Z = 0. The ensemble panels start the axis at Z = 0. The
offset is the producer's `core.SHIFT_Z` (`ddl.CORE_SHIFT_Z_MM`) and is a label
only: every file, table, payload and computed number keeps raw z, and the bin
readout prints both (`Z = 74.9 mm (z = 3723.9 mm)`). The first layer's centre
sits at Z = 13.4 mm and its upstream cell edge at Z = 3.15 mm. The D-frame
keeps its own z′, zero at the first layer's centre (z′ = Z − 13.4 mm on this
lattice).

**Longitudinal Channels** group the lattice's depth layers into 13 contiguous
channels. The sidebar block of that name, on both pages, offers three modes:
- **Off**, the cold-boot view;
- **Boundaries**, which draws the channels over the panels;
- **Pooled (13 Ch)**, which re-bins the Physics page's ensemble depth panels
  into them.

Beside the modes, a 13-segment bar shows the partition, and **Edit Channels…**
opens the editor. It holds:
- a ribbon of the layers, with twelve handles that snap to layer seams under
  the pointer and move one layer per arrow key;
- the selection's per-layer energy, drawn faintly behind the ribbon;
- a coupled table of the thirteen channels, in which editing a channel's end
  moves the next channel's start, so gaps and overlaps cannot happen;
- three presets, each generic in the layer count and given here for 60 layers:
  Uniform (8 × 5 + 5 × 4), EM-Fine / Hadron-Coarse
  (2, 2, 3, 3, 3, 4, 4, 5, 5, 6, 7, 8, 8) and Logarithmic Depth
  (1, 1, 2, 2, 2, 3, 4, 4, 5, 6, 8, 10, 12);
- a shorthand field that takes ranges (`1-3, 4-5, …`) or counts (`3, 2, …`).

While the editor is open, every edit is previewed on the panels without a
request. Apply writes the partition.

**What each frame draws.** In the code, the API and the link the feature is
"layer groups", because "channel" already names the display channels.

| Frame | Numbering | Seams | Pooled |
|---|---|---|---|
| Absolute | detector layers, "Ch m" | the lattice's stored cell edges (Z = 3.15 + 20.5 b on production) | yes |
| D-frame | detector layers, "Ch m": its depth is one shift for every event | z′ = (b − ½) · 20.5 mm | yes |
| Translated (per shower) | relative layers from each shower's first, "Rel Ch m", with reach | Δz = (b − ½) · 20.5 mm | yes |
| Local, ensemble | none: every shower's layer planes tilt by its own (θ, φ) | none, a badge says why | refused |
| Local, one shower | relative | tilted planes w = (b − ½) · 20.5 / cos θ + u tan θ on u–w only; on v–w a plane is a band, so none is drawn | boundaries only |

- **The strip.** It sits in a band reserved above the plot, never over the
  raster. Its tooltips give each channel's layers, depth span and share of the
  selection's energy (and attention, with Shap-CAM's parts apart), plus the
  reach in the relative frames.
- **Seams and spotlight.** The seams are 1 px dashed lines. Hovering a channel
  spotlights its two faces on both depth panels, as lines and never as a wash.
  The Marks toggle hides the seams and the spotlight; the strip stays.
- **The readout.** The bin readout appends `layer k · Ch m [a–b]`.
- **Where boundaries are drawn.** The Event Inspector, the compare grid, C7's
  native-layer profile and the Models page's paired projections draw them too.
  The inspector, C7 and the Models page never pool.

**Pooling is a server operator** (`/api/projections?depth_groups=`). Each
layer cell lies wholly inside one channel, so a pooled bin is a width-weighted
mean of whole layers:
- in the Absolute frame, GeV per 20.5 mm layer;
- in the co-registered frames, the mean density of the channel's layers.

It never exceeds the raw per-layer peak and it conserves the energy. The scale
and the clipping counts are recomputed on the pooled raster, while the comb is
still measured on the raw accumulation raster. Entering Pooled asks one request
for the 2 × 2, plus one per open compare row (Absolute, per-shower translated). A
Boundaries change, an edit or a theme switch asks none.

**The link carries the view.** `lgmode=off|bounds|pool` and `lgroups=<13
counts joined by '.'>` are view state. Off is the default and is not written;
Uniform set on the control is stored as null, so it leaves the hash. A link's
own partition is kept as written, even when it spells Uniform. A partition that does not fit an experiment's layer count falls
back to Uniform with a notice. A custom partition is remembered in the browser
(`localStorage['calosrv.layerGroups.custom']`, one per layer count) and offered
as "Last custom", never applied silently.

### Energy calibration

A sampling calorimeter records only a fraction of a particle's energy. Summed
deposits are of order 0.05 GeV per event while incident momenta are 0.4–20 GeV,
so the two are not comparable without calibration. Per-shower constants are
fitted from ground truth over the active selection:

```
c_A = Σ(incoming_momentum_A) / Σ(energy · segmentation_{f}_true)
E_reco_A = Σ(energy · segmentation_{f}_pred) · c_A
```

where `{f}` is the selected frame's segmentation network (`absolute` for the
Absolute frame and the D-frame, `trans`, `local`).

Summing before dividing, rather than averaging per-event ratios, is deliberate: a
per-event normalisation would force each event onto its own truth exactly and
erase the containment scatter the resolution measurement exists to quantify.
Pass `calibrated=false` to see the raw deposited sums, in which case the
benchmark curves are hidden because they would not be comparable.

**Two estimators of one number, kept apart.** The sampling fraction has two
honest estimates, and B1 draws both, each with its own interval and named as what
it is. The *mean of the per-event ratios*, f = E_dep / p averaged over events, is
the notebook's estimator, with a Student-t interval. The *sum before dividing*,
100 Σ E_dep / Σ p = 100 / c, is the fraction the calibration above implies, with
the linearised cluster-ratio interval, events as the clusters. A ratio of sums
weights an event by its momentum and a mean of ratios weights every event alike,
and the fraction depends on the momentum, so the two differ: on the electron
file 3.041% (mean of ratios) against 3.113% (sum before dividing). Neither is
*the* sampling fraction. c is fitted once over the whole selection and never per
momentum bin, which would force every bin onto its own truth and erase the
response curve B2 and the resolution exist to show.

**The calibration runs over the showers present.** A shower that deposited
nothing has no response to calibrate: on the production file 57 of 20,325 events
have no shower-A hit. Such a shower is left out of both sums, so
c = Σ p / Σ E_dep is taken over the showers present, and it is one constant
everywhere: the energy panel in separation mode and in momentum mode, and
`/api/response`. The default two-shower view is unchanged, because it excludes
the events with an undefined D. With **Include events with undefined D** the
constant moves (by about 0.3% for shower A on production), and
a notice names how many selected events have no hits for that shower and that it
is left out of the calibration; its zero deposit is still counted in its slice.

**The resolution σ/μ** is a ratio of two estimates. Its whisker on the resolution
card is the χ² interval of σ divided by μ, [σ_lo/μ, σ_hi/μ]: it is never negative
and carries σ's skewed sampling distribution, which dominates at small N. μ's own
uncertainty is smaller by a factor of about σ/μ and is neglected, which the
payload says; the delta-method standard error, which includes it, travels beside
it for the tooltip.

### Light and dark themes

Each page's header carries a theme toggle (`#theme-toggle`, a sun in the dark
theme and a moon in the light one: the icon of the theme a click switches to).
The dark theme is the one the dashboard was designed in. The light theme is an
option for bright rooms, projectors and screenshots on white slides.

- **Which theme opens.** `static/js/theme_boot.js` is a classic script that
  runs first in `<head>`, before the stylesheets. It sets `data-theme` on
  `<html>` to the stored choice if there is one, otherwise the OS's
  `prefers-color-scheme`, otherwise dark. The page never paints in the wrong
  theme.
- **The toggle** (`static/js/theme.js`).
  - **A click** switches the theme and stores the choice in
    `localStorage['calosrv.theme']`.
  - **A click onto the OS's own theme** removes the stored choice instead, so the
    page follows the OS again (Martin's decision).
  - **While nothing is stored**, the page follows a change of the OS setting live.
  - **Open tabs** follow each other.
  - **The button's title** says which applies and what a click will do.
- **What the theme is not.** It is a per-browser convenience, like the
  collapsed sidebar. It never enters the view state, the URL hash or the Admin
  defaults, so a bookmark opens the same view in either theme.
- **A switch redraws; it does not reload.**
  - **The order.** The CSS tokens follow `data-theme`, and the chart tokens
    (`scale.js` `THEME`) follow `setScreenTheme`. Each page then redraws every
    panel from the payloads it holds, as a colour-map change does, with **no
    request**:
    - the 2×2, the Event Inspector, the compare grid, plot 4, the physics and
      Models cards, and the energy panel;
    - every Details drawer already built.
  - **The 3-D views** keep the reader's rotation, pan and zoom.
  - **Not yet loaded:** a card loaded later draws in the theme in force.
- **The light tokens.** They are the `css/tokens.css` light block and
  `scale.js` `SCREEN_LIGHT`, which a test keeps equal.
  - **The surfaces:** a `#ffffff` card on a `#f6f8fa` page, `#d0d7de` borders,
    and `#111827` / `#59636e` text. The showers take the print inks, `#a3186b`
    and `#0b5fbe`.
  - **Text contrast:** every text token clears 4.5:1 on the card and on the
    page.
  - **Print:** the block sits inside `@media screen`, so the Methodology's print
    stylesheet still wins on paper.
  - **The ramps:** each colour-map slot draws a ramp made for white, as
    described above. A raster spans it in full, through the transfer on a log
    scale, and so does a 3-D cube; any other mark standing alone takes its 3:1
    run. The overlay marks have
    nothing laid under them, and a strip draws them small.
- **Dark mode does not move.** `tests/test_js_dark_golden.py` records every
  dark output as it was before the light theme existed, and fails naming any
  case that changes:
  - tokens, ramp and code tables, and legends;
  - every chart option on the 64 recorded payloads;
  - drawer sentences;
  - the Methodology figures.

  `CALOSRV_WRITE_DARK_GOLDEN=1` re-records it. `CALOSRV_DARK_GOLDEN_DUMP=<dir>`
  writes every case as canonical JSON, to diff against a dump taken before a
  change.
- **Exports do not move.** An exported figure is drawn under the print tokens,
  which override every screen token. It is the same file from either theme:
  `tests/test_browser_theme.py` compares the bytes of a dark boot's and a light
  boot's SVGs.
- **Tests.** `tests/test_browser_theme.py` holds the rest end to end (opt-in,
  `CALOSRV_BROWSER_TESTS=1`): the OS preference before the first paint, the
  stored choice, the toggle, zero requests on a switch, the repaint, the 3-D
  camera, legibility in place, and the header. Every other browser test runs in
  the dark theme by name (`color_scheme="dark"`), because Playwright emulates a
  light OS by default.

### Exporting figures for publication

Every panel header carries an **Export ▾** control offering lossless SVG or
300 DPI PNG, at 85 mm (single column) or 175 mm (double column). The figure is
whatever is on screen at that moment: the active zoom window, the A / B / Both
selection, the filters, the display mode and the colour map.

Figures are authored in millimetres converted at 96 DPI, so 85 mm is 321 logical
pixels and rasterising at ×3.125 lands on 300 DPI by construction — a
double-column PNG measures 2065 px. The same convention makes a point
meaningful, since 1 pt is then 4/3 logical px.

> **Print type is larger than screen type, not smaller.** Legibility is the
> font's share of the figure width, and the interface's 9–10 px labels in a
> ~600 px panel become 6.8 pt when reproduced literally in an 85 mm figure.
> Nine points is 12 logical px here, so every print size is quoted in points and
> converted. Each colour drawn as text or axis chrome clears 4.5:1 against white,
> asserted by `tests/test_export_assets.py` rather than judged by eye.

**The figure is the plot canvas only.** By directive, an exported figure holds
the axes, the data raster, the vector overlays and the colour-scale legend, on
`#FFFFFF` in `#111827` ink, and nothing else: no caption band is laid out under
the plot, no height is reserved for one, nothing is spliced into the SVG after
serialisation (there is no `<g id="figure-disclosure">` any more; the only
post-processing is the `image-rendering: pixelated` hint on the embedded
raster), and the energy figure carries no μ/σ table rows. This overrides the
earlier rule that the figure carries its own disclosures. The methodology and
the statistical disclosures a reader needs — the percentile-clipping counts,
the staggered-comb warning, the display window and the energy it leaves out,
ρ_ref with its reference, the display floor, the reconstruction note, the
footprint and k, the ill-conditioned count, R̄′ / Rayleigh p / N for each
ensemble axis, the *provisional* flag, the true peak of any clipped low-N
curve, and whether the values came from the drag-preview sample (and its share) — are the panel's
**Details drawer** (`js/panel_notes.js`), which is what an author carries into
the manuscript caption. The drawer's *Disclosures* section is read
**structurally from the payload** (`static/js/export/disclosure.js`), not
scraped from the prose: prose is assembled for a card and may be shortened or
rounded, whereas a caption must state what was *computed*. The one sentence
the figure keeps is the ramp's print title, which names the display floor.

`export/caption.js` now holds only the provenance sentences
(`describeSelection`, `describeView`) and the display descriptor (`displayOf`,
`kernelPhrase`); nothing in it is drawn into a figure.

**The drawer's provenance line and the file name read the display from the
payload, not from the controls.** Both use R, the merge and the kernel
(`caption.displayOf`, from `meta.resolution` and `frame.reconstruction`). The
payload guard can lower R below the slider, and a figure labelled R150 that
holds R112 bins is mislabelled. The provenance line names the grid, for example
"Separation-Aligned (D-Frame), Translated, Gaussian kernel, σ = 10 mm on 7.5 mm
display bins (R = 112)" or "Separation-Aligned (D-Frame), Translated, raw 20 mm
bins (Native Grid, no reconstruction)".

Two things change for white paper beyond the obvious inversion:

- **The categorical sub-range flips.** `categoricalStops` samples the *upper*
  ramp on screen because Viridis begins at `#440154`, invisible as a one-pixel
  line on `#0d1117`. On white the failure is the mirror image — the `#fde725` end
  vanishes — so print samples [0, 0.75]. The ramp's identity and its lightness
  ordering are untouched; this is a sub-range change, not a palette inversion.
- **The colour bar moves below the x axis.** A vertical bar costs about seven
  label widths, which on a 321 px figure is a quarter of the canvas.

The co-registered overlays change for print as well:

- **The display floor is a hard contour.** `floorFadeDecades` is 0 in print, so
  the alpha is a pure step and never a division by zero. A gradient could band
  or drop out on a printer. The figure carries no caption to say so, which is
  why the drawer's floor sentence — the edge of the colour is the display
  floor, not the edge of the shower — belongs in the manuscript caption; the
  ramp title appends "· below 10⁻³ not drawn", shortened to "· <10⁻³ not drawn"
  where a single column has no room.
- **The separation rule** is `#6b7280` instead of translucent white, which
  vanishes on paper and carries an alpha that PDF renderers composite
  unpredictably.
- **Anchors** print at full opacity.

None of these three tokens is text, so none is held to the 4.5:1 ink floor.

> **The spatial panels' density field stays a raster.** The SVG embeds it as
> an `<image>`. The axes, overlays, legend and every label are true vector
> `<text>` and `<path>`, which is what LaTeX compilation turns on. The bitmap
> is upscaled by an **integer** factor with smoothing off. Each pixel block is
> one **payload bin**:
>
> - a detector cell in the Absolute frame;
> - a raw 20 mm accumulation bin in a co-registered Native Grid;
> - a reconstructed display bin in the Continuous Field.
>
> Every one of them is a value the server computed, and interpolating between
> them would invent values the payload does not contain. On the detector lattice that
> would be resampling by point interpolation, which CLAUDE.md forbids. The
> smoothing a Continuous Field figure shows was done on the server by the kernel
> the drawer names, not by the image scaler. Print takes the raster at one
> pixel per payload bin, without either on-screen enlargement, and applies one
> integer factor to both axes. The factor fills the printed width at 300 dpi
> but keeps the long side at or below 4096 px, so a 60-layer depth raster a few
> hundred rows tall is no longer enlarged by its width alone.
> The energy panel is line and path geometry throughout and vectorises
> completely.

Exports never touch the live charts: the panel is re-rendered into a detached
off-screen instance under a swapped theme, so the screen does not flash and no
zoom, filter or toggle is reset. The render is synchronous and blocks the main
thread for a fraction of a second at double-column PNG — ECharts needs a real
DOM node and cannot be moved to a worker — so the button disables and relabels
first rather than appearing to ignore the click.

Names are deterministic: `[panel-id]_[slice]_[YYYYMMDD_HHMMSS].[svg|png]`, where
the slice names only the axes actually narrowed, for the same reason the URL
hash omits untouched bounds. The slice then names the display (`native` or
`R112`, the payload's own), a non-Absolute frame (`trans`, `local`,
`canonical`), and for a CAM channel the channel and its network (`gradcam`,
`gradcamE`, `shapcam`, `shapcamE`; `seg`, `energy`, `angle`) — a density figure
belongs to no network. A co-registered Continuous Field export appends the
kernel last, as `gauss10` or `tent`, so the 90-character cap drops the kernel
first. The energy panel names a non-absolute segmentation frame. For example:
`xy_D-257-258_R112_local_shapcamE_seg_gauss10_20260924_101500.svg`.

---

## The Models page

*Models* at `/models` is the second page of the interface. Page 1 asks how a
reconstruction behaves in the detector; this page asks how well a model
predicted, which per-event features separate the momentum classes, and what one
event or the whole selection looks like in three dimensions. It shares the
experiment, the filters, the reference frame and the reconstruction model with
Page 1 through the URL hash, so a tab switch carries the view across (see [The
interface](#the-interface)). Its own state keys are `feature`, `fclass`,
`fshower`, `voxel_event`, `voxel_shower`, `voxel_channel`, `ens_channel`,
`xgb_task`, `xgb_label`, `msub` and `bench_species`; like every key they are written only when they
differ from the built-in value, and none reuses a Page 1 key (`event` and
`shower` pin Page 1's Event viewer, `psub` is Page 1's subpage, and none is read here).

Every card on the page follows the anatomy of a Page 1 card: Details first in
the toolbar (the same [drawer](#the-interface), with the same four sections plus
a card's own headings), a plot-only Export where the card is a chart, tooltips
mounted on `#tooltip-layer` that never cover the hovered plot, and every
negative number set with U+2212. A card loads when it scrolls into view and
again only when its request changes. A request the server refused (a 422 from a
shut gate) stays refused for that request; a transient failure shows its error
with a Retry. Switching experiment aborts the requests in flight, drops every
cached response and blanks every card before anything is drawn, and each card
checks its request key after its response lands, so a late response never draws
the previous experiment's data under the new one's name.

The page is split into three subpages (see [The three subpages](#the-three-subpages)).
Its sections, by subpage and in page order:

| Subpage | Sections |
|---|---|
| **Views** | the **3-D views** (a pair of a 3-D card and three 2-D projections for the selected frame: the event pair or the ensemble pair, in Local either, as the card's Selection \| One event chooses), **Event features** (four cards) and **Primaries** (one card) |
| **Distillations** | **Distilled formulas and surrogates** (three catalogue cards) and **XGBoost surrogate and importance** (E4 and E5) |
| **Performance** | **Model performance** (three cards), **Energy resolution** (one card), **XGBoost model** (E1 and E3) and the **Benchmark catalogue** (four cards) |

### The three subpages

A second-tier tab bar, `#models-subnav`, sits first in the page. Its tabs are
**Views**, **Distillations** and **Performance**; the choice is the hash key
`msub` (`views | distill | perf`). Views is the default and is written to no
link, so every older link opens where it always did.

- **Accessibility.** The bar is a `role="tablist"` with a roving `tabindex`; the
  arrow keys move between tabs (wrapping), Home and End jump to the ends, and a
  tab activates as it takes focus. Each subpage is a `role="tabpanel"` labelled
  by its tab. The bar is sticky at the top of the page's scroll area, together
  with the species bar on Distillations and Performance (Martin, 2026-11-05); a
  card keeps a scroll margin equal to that block's measured height, so a card
  scrolled into view or deep-linked is never under it.
- **A switch creates and disposes nothing.** It sets `hidden` on three wrappers
  (`#msub-views`, `#msub-distill`, `#msub-perf`). The two 3-D views therefore keep
  their WebGL contexts, cameras and slice state while another subpage is on show,
  and a chart on a hidden subpage returns early at zero size. A card on a hidden
  subpage never scrolls into view, so it never loads; a switch requests only the
  stale cards that come into view, and a catalogue card requests nothing. Each
  subpage's scroll position is kept in memory and is not view state.
- **A deep link switches first.** `/models?panel=<card>` (the Methodology badges
  use it) opens the card's own subpage, writes its `msub`, scrolls to the card and
  opens its drawer.
- **The sidebar follows the subpage.** The filters, the reconstruction model and
  the reference frame show everywhere. Longitudinal Channels show on Views only.
  The Colour Map shows wherever a card on show reads the palette: on Views
  always, on Distillations when E4 is on show, on Performance when prediction
  against truth is.
- **The bench bar** (`#bench-bar`, Distillations and Performance) holds the
  catalogue's species (Proton, Muon, Electron, Pion, Compare all) and task
  (Segmentation, Angle, Energy). The task writes the shared `model` key, so the
  sidebar's radio and E2's own control stay in step. A species left unchosen
  follows the experiment: the species of its paired XGBoost run, and **Compare all**
  where the experiment names none (a two-shower experiment never does; the bar
  says why, and nothing is guessed). Neither key can be an Admin default.

### The benchmark catalogue

**Where the numbers come from.** `models_performance.md`, the training report of
the 36 models (four species by three tasks by three frames: the proton baseline
of 2026-09-24, then muon, electron and pion), is committed at the repository root
as the source of record. It is written in Hungarian with decimal commas. The
catalogue is its English, frozen transcription,
`calosrv/static/js/catalog/benchmarks.js`: pure data with no imports, each value
in the report's own unit with a `unit` field and, where the report qualifies it
("< 0", "≈ 0", "~1 050", "no meaningful formula"), a qualifier that is never
coerced into a number. There is no server call: the module is loaded once by a
literal dynamic `import()`, and a species or task switch answers from it.

**How it is pinned.** `tests/test_benchmark_catalog.py` parses every results table
of the report, dumps the module with Node, and asserts that every number equals the
report's and that every numeric token of every table is accounted for. It also
checks the integrity facts the cards rely on:

- the proton's overlap bins sum to 4,054 events, not the 4,065 the report states,
  so 11 events lie in no bin (recorded as `unbinned: 11`);
- the report prints per-bin counts for the proton only, so the other species show
  "N not reported" and borrow none;
- the distillation table's angle MAEs are in radians and, in mrad, agree with the
  summary table to the triad's rounding (±0.05 mrad at its coarsest);
- a distillation's segmentation MAE is a voxel-sample MAE and differs from the
  validation E-MAE;
- the 5/10/15 GeV momentum windows use the whole exported output, training split
  included, so their n can exceed the particles (electron and pion);
- the muon's |bias| equals its MAE at 5 and 15 GeV to the report's rounding, so
  errors of the other sign average under 0.0005 GeV per particle and (almost)
  every error in those windows has one sign; this is not an exact implication;
- the report's definition of the Local frame (z′ along the incidence direction,
  which needs the true angle) applies to every model, so every task's card
  carries it.

Every report number is shown with the report's printed decimals, so a reader sees
how far it was rounded; a derived number (a sum, a ratio, rad converted to mrad)
keeps the precision it can claim. `tests/test_js_catalog_logic.py` holds the
tier, formula and payload logic, and one test file per panel family
(`tests/test_js_catalog_distill.py`, `tests/test_js_catalog_perf.py`) holds the
marks.

**The seven cards.** Each is a `.card[data-panel]` of the usual anatomy, reads a
static payload from `catalog/select.js` (the selection and the experiment do not
apply, and the card says so), and is exportable as a plot-only figure except the
DOM matrix.

| Card | Subpage | What it draws |
|---|---|---|
| `distill-pysr` | Distillations | The 3 × 3 matrix (tasks by frames) of PySR formulas as MathML with a copyable LaTeX source, R² with its qualifier, a tier chip and the tree's top features; a click on a feature highlights every cell that uses it. A DOM card, with no export |
| `distill-triangle` | Distillations | R² fidelity bars from 0 (tree to network, formula to network, tree to truth for the proton) and an MAE dumbbell from 0, in the task's unit (angle in mrad) |
| `distill-curves` | Distillations | The energy formulas in physical units, p̂ against E_sum, one facet per frame; sliders set the secondary variables, repaint only, and are printed under the plot |
| `perf-catalog` | Performance | Segmentation E-MAE, angle MAE, energy MAE and energy R², one zero-based facet each and never a dual axis; the angle axis is linear or log10 (dots, never bars, on log) |
| `perf-overlap` | Performance | Error against the five overlap bins, dots and thin lines per frame, "All" as a dotted rule, and the N strip |
| `perf-momentum-bias` | Performance | MAE bars from 0 and signed bias dots on a zero-centred axis, in the 4–6, 9–11 and 14–16 GeV windows, for muon, electron and pion |
| `perf-diagnostics` | Performance | The proton's segmentation indecision as dumbbells, and its H200 throughput, architecture and dataset tables |

**The tiers of a formula** (`catalog/gating.js` `tier()`; the thresholds are module
constants the Methodology article quotes):

| Tier | Rule | Mark |
|---|---|---|
| Law candidate | R²_PySR ≥ 0.75 and R²_net ≥ 0.70, in physical units, with no leak flag | Solid border, "Law candidate" chip |
| High fidelity, truth R² not reported | R²_PySR ≥ 0.75, R²_net not reported | Solid border and its own chip |
| Partial surrogate | 0.25 ≤ R²_PySR < 0.75, or a formula at 0.75 or above capped by a leak flag or by standardised features | Dashed border |
| Not a law | R²_PySR < 0.25, "< 0", "≈ 0", no formula, or R²_net < 0.70 | Finely dashed border, muted ink, the reason printed |

**The decisions** (Martin, 2026-11-05):

1. **Point estimates, as reported.** The report gives no dispersion, so no interval
   is fabricated or derived. Every mark names its N or says it is not reported, and
   every catalogue card's Details button carries the hazard "no interval reported".
   This is a recorded exception in `CLAUDE.md`.
2. **An unnamed species opens on Compare all**, with a sentence saying why.
3. **Colour Map shows wherever a card on show reads the palette**; Longitudinal
   Channels stay on Views.
4. **E1 and E3 go to Performance, E4 and E5 to Distillations**, so the XGBoost
   section splits in two and each half carries the run's title.

**Vocabulary and scope.** The report's frame `trans` is the dashboard's
**Per-shower translated**, never "Translated" alone, which names the D-frame. A
frame has E2's hue on every card; species are told apart by facets, grouping, end
marks and direct labels, never by a second colour family; on the energy curves
the dash is the tier (law candidate solid, partial dashed, not a law finely
dashed). The top tier is called a *law candidate* because the report says the
tree and the formula explain the network's behaviour and "are not an independent
physical law"; where the report gives the formula's own MAE to the truth (angle),
it is printed beside the network's. Test-time augmentation, the H200
throughput, the indecision measures and the per-bin counts exist for the proton
only: the other species show "not reported", and the report forbids copying the
proton's throughput onto them. The proton's overlap angle and energy rows are
titled hit-level by the report and the new species' per particle, so every series carries a unit badge.
A *leakage signal* mark belongs to segmentation rows only, where a tree fitted to
the truth beats the network (for the proton, which has no tree MAE, a drawing
choice: the tree's R² to the truth exceeds its R² to the network by more than
0.1, with the report's finding that the network is undecided as an alternative
reading): in the per-shower frames it matches the report's own
caveat (those frames are defined per particle), and in the Absolute frame the
report gives no reason, so it is a warning and not a finding. On angle and energy
rows the two printed MAEs stay and nothing else: no badge, no hazard; the tooltip
and the drawer say the tree's printed MAE to truth is lower by X and that the
report gives no uncertainty to say whether the difference is real.

### What each kind of experiment shows

The page is planned from the experiment's capability block
(`static/js/capabilities.js`, `page2Plan`, the Models twin of Page 1's
`page1Plan`), never from a guess about its kind, and the block is the server's
(`query/capabilities.py`, [The capability block](#the-capability-block)). A card
the experiment cannot serve is shut with the server's sentence, or its section
is left out; nothing is substituted for what is missing.

| Section | `two_shower_hits` | `single_shower_hits` | `single_shower_events` (aggregate) |
|---|---|---|---|
| Model performance | The energy and angle networks' per-shower predictions, in every input frame at once (segmentation has no per-shower prediction) | Absent: no networks | The **XGBoost** hold-out series, once an analysis is done; otherwise absent |
| Energy resolution | The calibrated deposit (hidden by the card's Deposit toggle until switched on) and the energy network of the selected frame, showers A and B kept apart | The calibrated deposit, named after the selection's species (drawn whatever the Deposit toggle says: it is the only series) | The calibrated deposit and, once an analysis is done, the XGBoost momentum hold-out (the deposit then hidden by the Deposit toggle until switched on; drawn whatever it says before) |
| XGBoost model | Absent | Absent | Shown when a model run pairs with the experiment; its cards open when the analysis is done and current |
| Event features | Both showers, each in its own right, in the Absolute, per-shower translated and Local frames, rebuilt from the per-event Group-1 sums | Shower A, same frames | The producer's own feature columns, as stored |
| Primaries | Absent: the species columns are not in the two-shower export | The share of events with no primary-tagged hit | Absent: no hits |
| 3-D views | One event (Absolute, per-shower translated, Local) and the ensemble cloud (Local, D-frame); attention channels from the networks | One event (Absolute, per-shower translated, Local) with the species channel; the ensemble cloud in the Local frame | Absent: no hits |

The reasons are the capability block's: a hit-level gate that needs the derived
tables is shut on a [stale experiment](#rebuilding-derived-tables) with the
rebuild sentence, and the features section stays on show for it so the sentence
has somewhere to be read. Two banners and a caption say what the experiment lacks.

- **No network predictions** (CLAUDE.md §3). An experiment without
  reconstruction-network outputs says so in a prominent banner: the network
  performance cards and the attention channels of the 3-D views are unavailable,
  and no prediction is substituted. Where an XGBoost regressor pairs with the
  experiment, the banner says instead that the performance cards draw that
  regressor on its 20% validation split.
- **No model run is loaded.** An experiment with no paired model run, of any
  kind, carries an info banner naming the four XGBoost views and saying why none
  pairs with it: its kind, or the [pairing](#the-xgboost-analysis)'s reason. It
  disappears as soon as a model run pairs.
- **Caption: another frame was drawn.** A view that has no data in the selected frame
  draws in a fallback and says so under its title, and the fallback is never
  written back to the link. The feature cards serve the Absolute, per-shower
  translated and Local frames; the D-frame has no per-event feature sums, so the
  cards fall back to Absolute. The 3-D views never fall back: a pair the
  selected frame cannot draw is not shown, and a line says where it is drawn
  (see [The 3-D views](#the-3-d-views)). A network reads the frame it was trained on, and the
  D-frame uses the absolute-frame networks; that is the definition of the
  D-frame's networks, not a fallback. An aggregate has no sidebar frame, but its
  columns hold the Absolute, per-shower translated and Local features (the
  capability block's `group1_frames`), so each feature card carries its own
  **Frame** choice, first in its toolbar and shown only for an experiment
  without hits (see [The feature explorer](#the-feature-explorer)). A link that
  names the D-frame falls back to Absolute there, and the caption says so.

### Network performance by momentum bin (E2)

`GET /api/model-performance?slice_by=momentum_bin` asks the question Page 1's
separation slices do not: how a network behaves across the momentum range. An
event holds two showers of two momenta, so it has no single momentum bin; each
shower is placed by its own producer bin (`e1_bin` for A, `e2_bin` for B, never
`floor(p)` recomputed) and the two are separate series with their own N. The bin
axis comes from the whole event table, so it does not move with the selection.
A shower without a prediction is counted per bin and dropped, never
zero-filled. The segmentation network is refused here: its quality belongs to the
whole event.

**What is drawn.** One statistic at a time (RMSE, MAE, median relative error,
bias; the angle task adds the median absolute error), as grouped bars that start
at zero (a signed bias runs down from zero) at fixed offsets inside their
1 GeV bin, so the x axis stays the momentum in GeV and an empty bin is a gap.
Colour is the input frame (ColorBrewer Set2 on the dark screen, its Dark2
partner in print: Absolute, per-shower translated, Local, then XGBoost, the order
the importance card uses for frames); a solid bar is shower A and a light wash
with a solid outline shower B, and shower B's legend swatch is that wash and
outline, a `rect` like A's, so the legend matches the bars. The legend wraps
over the plot's width (`chart_panel.js` `wrappedLegend`) instead of paging.

**Whiskers are intervals of the plotted statistic**, never the spread of the
showers in the bin:

| Statistic | Whisker | From |
|---|---|---|
| RMSE | a 95% **χ² interval** of the RMS under normal residuals centred on zero, n degrees of freedom: [RMSE·√(n/χ²₀.₉₇₅,ₙ), RMSE·√(n/χ²₀.₀₂₅,ₙ)] (`stats/rmse.py`) | N = 2 – 19 |
| RMSE | a seeded percentile **bootstrap** of the RMSE (B = 2,000; the seed rule of the median's, below) | N ≥ 20 |
| MAE, bias | Student-t interval of the mean absolute / signed residual (MAE clipped at zero) | N ≥ 2 |
| Median relative error | distribution-free order-statistic interval | N ≥ 6 |
| Median relative error | seeded percentile bootstrap (B = 2,000; each group seeds its own, `SeedSequence([42, frame, shower, bin, quantity])`, so an interval never depends on which other series a request asked for), the order-statistic interval kept beside it as a cross-check | N ≥ 20 |

The RMSE intervals are the momentum-bin cards' own and replace the square root
of the Student-t interval of the mean squared residual, whose lower end collapses
to 0 at N ≤ 8. The χ² interval is exact for normal residuals and approximate
otherwise (the RMS is taken about zero, not the sample mean, hence n and not
n − 1 degrees of freedom); its label states that assumption, which the drawer
prints under *Marks and legend* and *Estimators*, and each point's tooltip names
which of the two intervals it carries (`rmse_method`: `chi2_rmse` or
`bootstrap_percentile`; the XGBoost angle series' φ carries `phi_rmse_method`).
Page 1's metric cards and the residual card below keep the older estimator.

A value is reported from N = 1 without an interval, because a value claims
something about a sample and an interval something about its population.

- **One shower is a dot.** A bin of a single shower (or, for the XGBoost series,
  a single event) is an observation, not an aggregate: it is drawn as a dot of
  3.5 px radius at its value (shower A a solid fill with a card-coloured rim,
  shower B the wash with an outline) and never as a bar. It has no whisker, a
  dot beyond the axis gets the same caret as a bar, and its tooltip says "one
  shower: drawn as a dot, an observation, not as a bar".
- **A point without an interval is faded.** A point is *weak* exactly when the
  server gave it no interval, whatever its N, so no aggregate is ever a naked
  solid bar: the bar is drawn at reduced opacity with a dashed outline, and its
  tooltip names the floor of its own quantity: N = 6 for the median statistics
  (their order-statistic interval), N = 2 for the others. The drawer counts the
  faded bars against that floor.
- **The whisker is light ink on a card-coloured casing** (`marks.js`
  `customWhiskers` `casing`, opt-in; square caps, so the caps are cased too), so
  it clears 3:1 over any bar fill and over the card.

**The y range follows robust evidence.** A bin drives the scale only from
N = 15 (the core-refit floor); `y_max` is the largest interval end among the
driving bins, rounded outward to m × 10ᵏ with m in 1, 1.2, 1.5, 2, 2.5, 3, 4, 5,
6, 8 (`performance_bins.nice_top`), each a whole number of round ticks, so the
axis top lands on a tick (the chart's own step, `dividingInterval`, takes the
finest 1-2-2.5-5 step for a top off that grid: 0.22 gives 0.05 and 0.11 gives
0.02). The two-shower RMSE top went from 16 to 20 and the XGBoost one from 0.22
to 0.3 in the recorded payloads. An under-powered bar or whisker
above it is clipped at the axis with a caret, its true values in the tooltip and
its count in the drawer. When no bin reaches N = 15 the range comes from the weak
bins' values alone, never their whiskers, and is labelled provisional on the
axis.

**The angle network predicts θ only.** Residuals are in milliradians and a
relative error |Δθ|/θ grows like 1/θ at small θ, so each angle point also
carries the median |Δθ| in mrad, the smallest true θ and how many showers lie
below 0.1 rad; the drawer states them.

**The XGBoost series (aggregate experiments).** With `model=energy|angle` the
route answers the shipped regressor's hold-out as one series of the same shape
(code `xgb`, no cards, no separation slices). Only the 20% validation rows are
drawn, because the other 80% trained the model and would flatter it; the
selection applies to them, and the training rows it selects are counted in
`split.n_training_excluded` and not drawn. The momentum model answers
`model=energy` and carries no frame, because it reads the features of all three
frames at once. It predicts a **momentum**, not an energy, and the card says so:
the y axis reads "RMSE of the momentum [GeV]", the task toggle "Momentum", the
series counts "events" rather than "showers", and the drawer and the split
warning say "momentum prediction" (the networks keep "energy"; the x axis stays
the incident momentum p, true of both). The angle task adds **φ as a quantity
group of its own**: RMSE, MAE and median |Δφ| of the residual wrapped to
(−π, π], in mrad, with no
relative error (meaningless for an azimuth) and no bias (the mean of a wrapped
residual averages a circular quantity). The statistic control disables what a
series does not report.

The payload is measured as served and a body over 100 KB sheds the
order-statistic arrays, then two significant figures, and says so; the whiskers
keep their meaning at every step.

**Cost of the bootstrap.** The RMSE bootstrap is O(B·n) where the median's is
O(B), so the (frame, shower, bin) groups of one request run on a thread pool
(`performance_bins.map_groups`): one `ThreadPoolExecutor` per request, never per
group, bounded by the service's own thread allocation (`settings.threads`, the
figure `/api/health` reports; `os.cpu_count()` is never read), none at all for
one worker, and results kept in task order. Every group keeps its own
`SeedSequence([42, frame, shower, bin, quantity])` and no generator is shared
between threads, so the output equals the serial path exactly; a test builds a
production-sized case (20,325 events, 19 bins, 3 frames × 2 showers, 114 groups)
with 1 and with 8 workers and asserts the two bodies equal. Timed on that
synthetic case on a 24-core machine (not on real data, and without the DuckDB
read), warm: 0.07 s before the bootstrap, 0.84 s serial, 0.21 s on 12 workers
(the allocation a 64 GB host resolves) for energy, and 0.11, 0.90 and 0.26 s for
the angle task. Two simultaneous requests each build their own pool.

### Prediction against truth, and residuals

`GET /api/prediction-density` feeds two cards from one request: **predicted
against true** (a density of pairs) and the **residual histogram** beneath it.
The energy and angle networks predict one number per shower, so an event
contributes two pairs, A and B, kept apart; the segmentation network is refused
by name, its reconstruction being Page 1's energy panel.

- **Axes that do not move.** Truth and prediction share one range, taken from
  the whole event table whatever the selection (outward 1-2-5 rounding; the
  energy axis floored at zero), and the panel is square at 1:1, so the identity
  line is the diagonal and the picture does not shift as a filter changes.
  Pairs beyond the axes are counted per side in `outside`, so
  `n_in_range + outside.total == n`.
- **Density from N = 15.** A shower with fewer than 15 pairs gets its individual
  pairs drawn instead of a density: one or two showers per cell would be a
  statement about the binning. Counts are on a log₁₀ ramp that starts at the
  first position clearing 3:1 against the card, because Viridis' own first
  colour is 1.06:1 against `#1c2128` and a cell of a single shower would vanish
  while being "drawn"; the payload states that colour. Bins per axis are 64 by
  default (16 to 128) and step down, with a notice, if the body would pass
  100 KB.
- **The residual** is the quantity of Page 1's cards: (pred − true)/true for
  energy and Δθ in mrad for angle. It goes through the energy panel's ladder:
  the range is the 1st to 99th percentile of the showers with statistical weight
  (N ≥ 15; every shower, labelled provisional, when none has), rounded outward
  and disclosed; a density
  histogram from N = 15, the core-refit Gaussian from N = 8, the individual
  events below that; every mean carries its Student-t whisker apart from the
  sample's σ band; bias, σ and RMSE carry their own intervals
  (`metrics.residual_summary`, whose RMSE is still the square root of the t
  interval of the mean squared residual: the χ² and bootstrap intervals of E2
  are for its momentum bins only).
- **The residual's bins are Freedman–Diaconis, the one exception to the Rice
  rule.** The width is 2 · IQR · N^(−1/3) of each drawn shower and the widest is
  taken, so all showers share one binning, as Rice's "smallest drawn slice" does;
  the count is ⌈(hi − lo)/w⌉ over the display axis, clamped to 8–120, and Rice
  on the smallest sample again where no shower has an interquartile range
  (`stats/histogram.py` `freedman_diaconis_bins`). A residual's heavy tail
  stretches the 1st–99th display range, and Rice's count then put the whole
  Gaussian core into one bin: on the recorded XGBoost momentum residuals
  (`pred_density_xgb_energy`) 8 bins of 0.25 against σ_core = 0.033, now 87 bins
  of 0.023, so the core spans about three. The two-shower energy residual went
  from 14 bins to 16 and the φ residual stays at 8. The payload names the rule
  (`residual.axis.bin_rule`) and the width drawn (`bin_width`), and the drawer
  states the exception ("Here N bins of w").
- **The core Gaussian is on the histogram's normalisation.** Its area is the core's
  share, so it stands below the bars by the tail it does not describe (peak 12.11
  to 9.51 on `pred_density_xgb_energy`, area 0.786); see [Low statistics in plot
  4](#low-statistics-in-plot-4). The curve's tooltip names the area, as "area =
  share of showers in the Gaussian core"; the Models page's residual drawer
  does not yet.
- **φ residuals are circular.** The XGBoost angle regressor predicts φ as well,
  chosen with `label=phi` (θ by default; the networks predict θ only, so
  `label=phi` is a 422 on two-shower data). The wrapped residual keeps its
  histogram and its RMSE, but its arithmetic mean, the mean's whisker and the σ
  band, the bias, σ/μ and the moment σ are withheld: null with a note, never
  numbers, because the arithmetic mean of a wrapped quantity is not its centre.
  Its centre and spread are the circular **mean direction** (with Fisher's
  large-sample 95% interval from N = 25, `fisher_large_sample`), the mean
  resultant length R̄, the circular SD √(−2 ln R̄) and the Rayleigh p, all in
  mrad. A Gaussian curve is drawn only as a *fit of the core* (the iterated
  ±2.5σ window, N ≥ 15, only where the window does not wrap) and is named so. The
  card draws no mean marker, whisker or σ band for φ.
- **XGBoost on an aggregate** draws one series: the hold-out rows within the
  selection, labelled as the validation split (`source` `xgb`, `network.frame`
  `xgb`), with the split check's warning on the card when it failed. The
  momentum regressor's axes and residual are labelled for what it predicts:
  "Predicted momentum" and "Relative momentum residual (pred − true) / true"
  (the networks keep "Predicted energy").
- **φ spans its whole period.** The prediction-against-truth axes of φ are fixed
  at ±π (±3,141.59 mrad, `PHI_AXIS_MRAD`) whatever the data, with ticks at −π,
  −π/2, 0, π/2 and π (`hist2d.js` `radianScale`, which accepts a circular axis in
  rad or mrad). They were a rounding of the data before. The residual's one unit
  is mrad: "Azimuth residual φ_pred − φ_true, wrapped to (−3142, 3142]".
- **Shower colour is the Physics page's.** A pink and B blue and dashed on
  two-shower data, a single shower in the accent blue (`chart_panel.showerColour`),
  and the residual drawer says so.

### The energy-resolution card

`GET /api/resolution-scaling` feeds one card. It opens on the **E (GeV) + ratio**
view, **Median Relative Error vs. E**, with the calibrated deposit hidden, both
showers and E max at the lower end of its slider (res-emax, Martin's decisions,
2026-11-17); the other view is **vs. 1/√E**. The title follows the
Estimator control, and under Robust σ (IQR) and Sample σ/μ it reads **Energy
Resolution vs. 1/√E** (**vs. E**). It is in
a section of its own: its detector series needs no model, so it shows on every
kind of experiment, where the performance section does not
(`query/resolution_scaling.py`, `stats/resolution_fit.py`,
`static/js/panels/resolution_scaling.js`).

- **What is plotted.** Per series and per 1 GeV momentum window (the producer's
  integer bin of the shower's own momentum), the error scale of the active
  estimator, in percent, with R = E_est/p per event: c·E_dep for the detector,
  the energy network's prediction over its truth, or the XGBoost momentum
  regressor's prediction over the true momentum. The estimator is the card's
  Estimator control (below): the median relative error median|R − 1| by default,
  the robust σ/E = IQR(R)/(1.349·median R), or the sample σ/E = s(R)/R̄.
  Dividing by p event by event removes the window's own momentum spread (5.2 %
  at 5 GeV and 1.5 % at 19 GeV for a uniform 1 GeV window) and each estimator's
  own bias. Under Robust σ and Sample σ/μ c cancels: the detector series does
  not depend on the calibration, and under Sample σ/μ it is Page 1's
  response-ratio series. The median relative error does depend on c, and the
  deposit takes its own median calibration there (below). A window sits at
  x = ⟨1/√p⟩ over its events.
- **The Estimator control** (Martin's decisions, 2026-11-12; CLAUDE.md §5).
  One estimator per response: `estimator=median|robust|sample`, never two in a
  body, which would break the 100 KB rule. The choice is a card control, never
  in the hash or an Admin default. R = E_est/p as above; every window carries
  the other two estimators as cross-references (`alt`), its median response
  R̃ − 1 and, from N = 300 (`TAIL_MIN_N`), its share of events beyond 3 robust σ
  (0.27 % for a large Gaussian sample; none below N = 300 or where the IQR is 0).
  - **Median |rel. err.|, the default.** ε = median|E_est − p|/p per window:
    the *Median rel.* of Model Error vs. Incident Momentum, same events, seed
    `[42, frame, shower, bin, 2]` and interval, equal to that card bit for bit
    (a test asserts it). Interval: the percentile bootstrap from N = 20, the
    order-statistic interval for 6 ≤ N < 20. Gates: reported from N = 2, whisker
    from N = 8, fits and range from N = 20. It is not a σ: for unbiased Gaussian
    errors median|R − 1| = 0.6745·σ/E, so it is quoted beside σ/E and never
    converted into it. Its fit weights are the pooled scale's (below).
  - **Robust σ (IQR).** ε = IQR(R)/(1.349·median R), type-7 percentiles. Interval:
    an exact bootstrap of the three quantiles' order statistics (B = 2,000, seed
    `[42, frame, shower, bin, 8]`). Value, whisker, fits and range all from
    N = 20, the robust floor, so a window below it is listed unreported and no
    provisional fallback exists. Fit weights by the pooled scale (below). This
    estimator fits no line through fewer than two fittable windows, in either
    mode: a ν = 0 line through the origin and one window would be drawn as a
    confident fit, and it has no weaker window to fall back on. The window is
    drawn in the all-windows mode, and the notes say it is not fitted. When more
    than 2.5 % of the bootstrap replicates have a median R ≤ 0 (a replicate's
    width goes to +∞ as its median goes to 0, so dropping them truncates the
    upper tail), the interval, the SE and the fit weight are withheld: the value
    is drawn with no whisker, is not fitted, and its note says why
    (`MAX_DROPPED_SHARE`; the lead's decision of 2026-11-12, after the
    statistical review). This is the σ-scaled comparison with the literature
    curves.
  - **Sample σ/μ.** Today's s(R)/R̄ with its χ² whisker [s_lo/R̄, s_hi/R̄],
    delta-method weights and gates 2 / 8 / 20, every number unchanged.
  - **The fit weights of median and robust: one pooled scale per series**
    (the lead's decision of 2026-11-12, after the statistical review, in place
    of the approved plan's per-window κ; confirmed by Martin, 2026-11-15). Neither
    width has a closed-form SE that holds on these windows: the bootstrap SE
    over the Gaussian large-N law has a median ratio of 1.37× for the robust
    width and 1.06× for the median rel. on the pion file's windows of N ≥ 20,
    1.23× and 0.97× over every stored experiment (measured 2026-11-12). Each
    window carries its bootstrap SE and κ = SE/value as information (`se`,
    `se_rel`), but the fits weight window k by se = c·ŷₖ/√Nₖ, c the series'
    pooled scale: the median of √N·κ over its fittable windows (N ≥ 20, from
    4 GeV, κ at least `KAPPA_FLOOR`; with none, the median's N ≥ 8 fallback
    windows; with none, no pooled scale and no fit). The first fit takes
    c·εₖ/√Nₖ and every refit c·ŷₖ/√Nₖ. One c per series cancels in the fitted
    parameters and sets only χ², S and their errors (`weight_scale`: `c`,
    `n_windows`, `rule`). The E view's noise fit weights its windows of 1–4 GeV
    by the same c, which they do not enter (next bullet). A per-window κ would put each window's own value back
    into its weight, so one that fluctuated high is up-weighted: a Monte Carlo
    of the served code paths (2026-11-12; 16 windows, true σ/E = 30 %/√E) put
    the origin-pinned term +0.70 (median) and +0.77 (robust) of its SD high at
    40 events a window, +0.35 and +0.33 at 200, +0.15 and +0.17 at 1,000, and
    0.00 under the pooled scale.
  - **One pooled scale for every window** (Martin's directive, 2026-11-15,
    retiring the second scale `c_low` of 2026-11-13). The noise fit weights
    every one of its windows, those of 1–4 GeV included, by se = c·ŷ/√N, c the
    series' pooled scale above, still the median of √N·κ over its fittable
    windows from 4 GeV: a window of 1–4 GeV takes c without entering it. One c
    cancels in the fitted parameters, so each window's weight depends on its N
    and the fitted value alone, never on its own bootstrap error. For the same
    reason a window of 1–4 GeV counts in S and in the misfit verdict at c·ŷ/√N,
    not at its own bootstrap error: on `pion_hits_with_model_outputs`, robust,
    network A, three anchors, S is 4.24 at c and 3.23 at the windows' own errors
    (the review, 2026-11-15). Under `sample` the delta method applies. The other
    fits never use a window below 4 GeV and are unchanged. **The cost,
    measured** (the review, 2026-11-13, `pion_hits_with_model_outputs`, robust,
    network A, c = 1.39): √N·κ is 5.16 at 1–2 GeV and 3.94 at 2–3 GeV (3.7 ×
    and 2.8 × c), and 1.80 at 3–4 GeV, against 1.10–2.16 from 4 GeV, so the
    1–2 GeV window carries about 14 × the weight its own bootstrap error
    supports. Its three-anchor curve reads 88.9 % at 1 GeV, against 108.6 % under
    `c_low` (the lead's re-run, 2026-11-13); S is 4.24 against 3.04, and the
    all-windows mode reads 77.6 % against 77.4 % (the lead, 2026-11-15). Of the 120 stored fits (8 experiments,
    Absolute frame, both window modes, three estimators) 80 move against
    `c_low` and the 40 sample-width fits do not; 17 are misfits with one scale
    and 18 were under two. That is the rule as decided.
  - **The tied-window floor** (`stats/robust_width.py` `KAPPA_FLOOR` = 10⁻⁶; the
    lead's decision of 2026-11-12). A
    window whose bootstrap SE is below 10⁻⁶ of its value is the rounding of tied
    replicates, not a sampling error: it carries no κ, no fit weight and no
    place in the pooled scale, and is drawn in the all-windows mode only. A
    window of N ≥ 20 without a fit weight is never blamed on N: the notes, the
    anchors' substitutions and the range sentences name its cause (tied; no
    robust σ/E, the median response being ≤ 0; no median rel., there being no
    c̃; interval withheld).
  - **The tail-share floor** (`TAIL_MIN_N` = 300; the lead's decision of
    2026-11-12, after the statistical review). A Gaussian window's mean
    share beyond 3 robust σ is 1.50 %, 1.17 %, 0.72 %, 0.49 %, 0.34 % and
    0.29 % at N = 20, 30, 50, 100, 300 and 1,000 (measured 2026-11-12), so
    below N = 300 it exceeds the 0.27 % of a large Gaussian sample by chance. The
    share is reported from there, and none where the IQR is 0.
  - **The deposit's calibration.** Under `robust` and `sample`, c = c_sum =
    Σp/ΣE_dep, which cancels in a width. Under `median` the constant is the
    median calibration c̃ = 1/median(E_dep/p) over the shower's events with
    E_dep > 0, so the deposit's median response over those events is 1 (the
    zero-deposit events stay in the windows, and a window's own median response
    is not exactly 1); c_sum and c̃ are both reported
    (`estimator.calibration`), with the deposit's measured median response
    under c_sum, c_sum/c̃ − 1, in a note.
  - **Why the default moved.** On `pion_hits_with_model_outputs`, shower A,
    absolute-frame network, 10–11 GeV (N = 1,022; measured 2026-11-12): median
    rel. 8.52 %, robust σ/E 12.03 %, sample σ/μ 17.15 %, against the π± curve's
    8.45 % at E = 10.50 GeV. The 17.15 is 8.52 × 1.4826 (definition) × 0.953
    (bias and centring) × 1.43 (non-Gaussian tails: 4.3 % of events beyond 3
    robust σ, against 0.27 %).
  - **Edge windows** (disclosure only; anchors and fit rules unchanged). A
    bounded-range regressor (trained on 0–20 GeV) pulls its predictions toward
    mid-range, which narrows a σ near its training range's ends and adds a bias
    to the median rel. there. Each model series' median-response range is in the
    drawer and the notes.
- **The card's new controls** (res-emax, Martin's decisions, 2026-11-17).
  - **Deposit.** A toggle, off by default, on both views. While it is off, the
    calibrated deposit's windows, its fitted curve and its fit-table rows are not
    drawn, and the error-scale range follows the model series alone: the same
    response carries `axis.y_model` (1/√E view) and `axis.energy.y_model` (E
    view), each the windows-alone range over the model series with its own
    `series` and `note`, and `null` with no model series. Where the deposit is
    the response's only series the toggle is shut and the deposit is drawn.
  - **E max.** A slider on the E view only (hidden on the 1/√E view, whose right
    border stays the origin), from the data's highest window edge rounded up to
    5 GeV to the server's axis end, in 5 GeV steps, opening on its lower end
    (`static/js/res_axis.js`). It only crops: nothing beyond it is drawn and no
    fit is refitted. Ticks are every 5 GeV up to 40 GeV and every 10 GeV above.
    A curve fitted up to E max is solid to the end, and the note about dashed
    extrapolation is shown only while a dashed run is drawn. Measured on
    2026-11-17 (read-only, `data/calorimeter.duckdb`, median estimator; a
    measurement, not a constant): all 11 ready experiments have an axis end of
    80 GeV and a highest window edge of 20 GeV (18 GeV on `experiment_baseline`
    and `hits_all_models_dummy`), so three quarters of the former axis was
    dashed extrapolation. On `hits_all_models` the E view's top was 40%, set by
    shower A's deposit (36.9%), against 22.9% (A) and 19.2% (B) for the energy
    networks; on `muon_hits_with_model_outputs` 350%, the deposit at 321–331%
    and the networks at 308–310%.
  - **No reference.** With the deposit hidden and no literature curve on, the
    ratio panel draws no ratio mark and no 1.0 rule, leaves its axis unlabelled
    and says in one sentence that no reference is on show. It raises no hazard.
  - **Export file name.** `emax-<n>` (the integer GeV, after `energy`),
    `deposit-off` and `ratio-none` join the existing tokens, and a series
    switched off on the legend is left out of the figure with its entry.
- **The series.** The detector series (hidden by default; see the Deposit
  toggle above) is labelled "Calibrated deposit c·E_dep —
  linear-sum benchmark": a plain sum, which a model reading the shower's shape
  can beat, so it is a benchmark and not a limit. Two-shower data adds the energy
  network of the selected frame (the D-frame reads the absolute-frame networks),
  showers A and B kept apart; a paired aggregate adds the XGBoost momentum
  regressor on its 20 % validation split once its analysis is done; single-shower
  hit data has the detector series only, named after the selection's species
  where one covers 95 % of it, counting the events without a primary particle
  against the name. E on both axes is the incident momentum p.
- **The axes.** y is the plotted error scale from zero. The bottom axis is linear in x = 1/√E and
  reversed, from 0.5 GeV⁻¹ᐟ² (4 GeV) at the left to 0 at the right border, so the
  bottom-right corner is the origin, E → ∞, where a purely stochastic resolution
  vanishes. The top axis relabels the same positions in GeV (5, 10, 15, 20, 30,
  50, 100 and ∞), E = 1/x²: an exact unit conversion, the one kind of second axis
  CLAUDE.md allows, with no data plotted against it. The y range follows the
  windows with N ≥ 20 alone, whiskers included: a fit summarises its windows
  and is not more evidence (Martin's decision, 2026-11-11). A weaker window
  beyond it, or a fitted line or band that leaves the top, is clipped with a
  caret carrying its true values and counted in the drawer, and with no window
  at N ≥ 20 the range is labelled provisional.
- **The marks.** Under Median |rel. err.| and Sample σ/μ a window's value is
  reported from N = 2, drawn with its capped 95 % whisker from N = 8 (a faded
  ring below) and faded below N = 20; the whisker is the median's interval or
  the sample width's χ² interval. Under Robust σ (IQR) a window is reported,
  drawn and fitted from N = 20 alone, with its exact bootstrap whisker, and
  none below. Under every estimator a window is off the axis below 4 GeV, where
  it is counted and listed in the drawer. The detector series is drawn in ink
  and a model in its E2 hue; shower A filled, B hollow.
- **The fits.** Weighted least squares in closed form, through three anchor
  windows by default - the lowest bin from 5 GeV, the highest, and the one
  between them nearest in log E to their geometric mean, chosen on the whole
  table so they do not move with the selection ({5, 10, 19} on the 0–20 GeV
  files) - or, with **All ≥ 4 GeV**, through every fittable window (N ≥ 20 and,
  under median and robust, a fit weight), the 4–5 GeV window included, which
  the drawer then names. An anchor that is not fittable is replaced by its
  nearest fittable window from 5 GeV, by name and with its cause, never one
  below the floor the low anchor keeps; with fewer than two the fit runs through
  windows of N ≥ 8 and is provisional (not under Robust σ, which has none and
  fits no line through fewer than two fittable windows). The affine fit a/√E + b (solid for A,
  dashed for B) and the origin-pinned a₀/√E (dotted, into the corner) each draw
  their 95 % confidence band, ±1.96 √(gᵀΣg) while the windows' own errors stand
  and ±t₀.₉₇₅,ν √(gᵀΣg) once S scales Σ, since S is then estimated from the
  fit's own ν (12.71 at ν = 1). A band that spans half the axis or more over
  its fitted windows is drawn as two thin solid edges, never as a wash. The
  weights are 1/se². Under Sample σ/μ the se is the delta-method one,
  recomputed at the fitted value; under median and robust it is c·ŷ/√N with c
  the series' pooled scale (above), likewise recomputed. Either is iterated,
  half-stepped once the refits oscillate, for at most 200 refits; a fit that does not settle says so in its tooltip, the table and the
  drawer. χ²/ν, its p-value and the PDG scale factor
  S, applied when χ²/ν > 1, are quoted. A fit with ν ≥ 1 and S > 5, whose
  residuals average more than five of the windows' own standard errors, has a
  form that does not describe them: it is drawn faded and never sets a range,
  and its tooltip, the table and the drawer say so. The size of the misfit
  decides, not the p-value, which rejects nearly every fit at hundreds of
  events a window (`stats/resolution_fit.py` `MISFIT_SCALE`). The quadrature
  form √(a²/E + b²) is fitted as a line in (σ/E)² against 1/E and, on this
  view, tabled, never drawn (on the E view too): its constant term is not the
  linear sum's b. The three-term noise fit a/√E ⊕ b ⊕ c/E (E view, below) is tabled here too,
  because its windows reach below this view's 4 GeV edge.
- **The fit table** under the plot (screen only; the export is the plot) has a
  row group per series and a row per fit (affine, origin-pinned, quadrature and
  noise a/√E ⊕ b ⊕ c/E): its a, b and c with their SEs (a term the constraint
  holds at 0 reads "0 (held)"), χ²/ν with p, S and its status (drawn, or table
  only), with the windows used spanning the group. On the E view the Fit cells
  name the one curve drawn and the other three as table only. Its text columns wrap, so it keeps to the card. The
  windows and the showers repaint without a request.
- **The E view** (Martin's decisions, 2026-11-10; CLAUDE.md §5 "Its second
  view").
  - **The switch.** The card's **View** control, *1/√E linear* or *E (GeV) +
    ratio*, repaints the response in hand without a request. The same response
    carries `axis.energy` and each mode's `span_gev`.
  - **The axes.**
    - A window sits at E = 1/⟨1/√p⟩², the 1/√E view's own abscissa mapped
      back, so a window on its line there sits on its curve here.
    - The x axis runs from 0 to E max (the card's slider, above; the
      server's axis ends at 80 GeV, or at the dataset's top edge rounded up
      when higher); σ/E runs from zero.
    - **All windows** also draws the windows below 4 GeV, as points: those
      from 1 GeV with a fit weight are the noise fit's, the rest no fit's.
  - **The vertical range.** It follows the windows of N ≥ 20 from 2 GeV alone;
    no fit sets it. A window below 2 GeV never sets it, and one that overflows
    gets a caret, a drawer count and a line in the note band above the plot.
  - **The fits** (Martin's decisions, 2026-11-13; CLAUDE.md §5 "Its second
    view").
    - **One fitted curve per series** (Martin's directive, 2026-11-15,
      replacing the two drawn fits of 2026-11-13), on both panels: the noise
      fit below where the series has one; otherwise its origin-pinned a₀/√E
      from 4 GeV, a thinner line, with the server's `noise_reason` in its
      tooltip and the drawer; with neither, no curve, and the drawer says why.
      A second fitted line from 4 GeV is never drawn beside a noise curve. The
      pinned, quadrature and affine fits stay in the fit table, whose four rows
      per series are unchanged.
    - **The noise fit a/√E ⊕ b ⊕ c/E** is drawn from 0 GeV, fitted from 1 GeV
      (`NOISE_MIN_GEV`). It is (σ/E)² = A/E + B + C/E² by weighted least
      squares with A = a², B = b², C = c² held non-negative, so every term is
      real (`stats/resolution_fit.py` `wls_noise`, `fit_noise`): the seven
      faces of {A, B, C} are solved and the feasible one of least weighted SSR
      wins, ν counts the free terms, and a held term is named on the card ("b = 0,
      held there by the constraint b² ≥ 0"). Measured by the lead on
      2026-11-13 on the eight stored experiments, unconstrained fits give all
      three terms real on only 0 to 1 of the 8 network series per estimator.
    - **No band is drawn round a fitted curve on the E view** (Martin's
      directive, 2026-11-15; CLAUDE.md §2 "Recorded exception: the E view's
      fitted curves carry no band"): no wash, no outline edges, no band caret,
      and on the ratio panel no band about 1. Every window keeps its 95 %
      whisker; the curve's tooltip gives each term with its
      SE (scaled by S), χ²/ν, S and ρ, and the fit table gives the terms, their
      SEs, χ²/ν and S, with no ρ column; a provisional or misfit curve is
      faded; the drawer says once that no band is drawn and where the errors
      are. It raises no hazard. The 1/√E view draws its fits with their bands,
      as before. The envelope band of 2026-11-13 is retired with the all-free
      face (`params.free`, `NoiseFreeFace`; `rfit.band` refuses the noise
      form). Kept as a record, measured on 2026-11-13 on synthetic replicas of
      the real `pion_hits_with_model_outputs` median windows from 1 GeV
      (Gaussian relative noise of 1.3/√N, 800–2,000 replicas a case): over
      every replica the envelope covered the true σ/E at 0.954–0.979 at every
      energy and the conditional band (zero rows at the held terms) as low as
      0.81; over the replicas that hold a term, at the worst energy, 0.68–0.74
      and 0.000–0.005. A band drawn for this form again must be that envelope,
      never the conditional band alone, and must never be said to cover 95 %
      whatever is held.
    - **Its windows.** Every fittable window from 1 GeV in the all-windows
      mode; in the 3-anchor mode the anchors plus the lowest fittable window
      from 1 GeV, the low anchor (ν = 1 to 3 of the 60 three-anchor fits, measured
      2026-11-13), since anchors from 5 GeV cannot fix a 1/E term; where there
      is none the anchors alone are fitted and `low_anchor` is null. The noise
      fit weights every window, under the median and robust widths, by the
      series' one pooled scale c (above), and under `sample` by the delta method.
      The 0–1 GeV window never enters: on `pion_hits_with_model_outputs`,
      shower A (2026-11-13) it spans 0.006–0.997 GeV and its mean of 1/p² is
      15.8 times what its abscissa implies, against 1.06, 1.02 and 1.01 in
      the next three windows. Fewer than three windows, or no pooled scale,
      means no fit, with its reason in `fits[mode].noise_reason`.
    - **Solid and dashed.** The curve is solid over the windows it was fitted
      to and dashed beyond: the noise fit from 0 GeV (`span_gev` is the noise
      fit's own), the pinned fallback from 4 GeV to the axis end. The noise
      curve rises without bound as E → 0, so it enters the plot from the top:
      the part above the range is clipped, with a caret at the entry whose
      tooltip gives the entry energy and the term that rises there (and, for an
      entry within 0.1 % of the axis of E = 0, says the curve runs up along the
      axis line). No band is drawn on either part.
    - **Correlated terms.** Over the fitted windows 1/√E, 1 and 1/E change
      together: the median ρ(a², c²) is −0.83 to −0.93 and ρ(a², b²) −0.88 to
      −0.96 where both terms are free (the stored experiments, 2026-11-13),
      and ρ(b², c²) is positive where all three are free, +0.70 to +0.82 on
      `pion_hits_with_model_outputs`. A free term's SE already carries the
      trade (the marginal variance over the free terms) and is conditional only
      on the held terms. The curve is better determined than its split into
      terms, and a held term means the windows need no term of that form, not
      that the detector has none. c/E is a fitted coefficient, never a measured noise level.
    - The quadrature a/√E ⊕ b, the affine fit and, where a noise curve is
      drawn, the pinned fit are in the fit table only.
  - **The ratio panel.**
    - It sits under the plot on the same E axis, with a crosshair linked
      across both panels.
    - It divides every mark by a reference (each series' one curve too; the
      reference's own curve, 1 by construction, is not drawn, and no band is
      drawn about 1): each shower's deposit noise fit
      a/√E ⊕ b ⊕ c/E (its a₀/√E fit where the deposit has no noise fit), or one of the two
      literature curves transcribed from the legend of Martin's ECCE G4 figure
      (π± 27.2%/√E ⊕ 1.0%, e± 14.0%/√E ⊕ 0.4%; `resolution_references.md`;
      "no interval reported").
    - The **π± | e±** toggles draw either curve, both (the default) or
      neither, and choose the reference with it: the curve drawn; with both,
      the one the windows lie farther from (the larger median |ln(σ/E ÷
      curve)| over the robust windows, the one that needs the most scaling);
      with neither, the deposit fit. The other curve is drawn on the ratio
      panel too, divided by the reference.
    - **Under every estimator** the literature curves stay drawn and the ratio
      panel divides by them, since the reference figure plots MAE/E against
      them (Martin's override at approval, 2026-11-12). Under *Median |rel.
      err.|* every curve and every ratio against one carries, verbatim: "Note: comparing Median |rel. err.| against a σ/E literature curve (for unbiased Gaussian errors, median|R − 1| = 0.6745·σ/E; use Robust σ (IQR) for a σ-scaled comparison)."
      It is one line in the note band, in each curve's and each such ratio
      mark's tooltip and in the drawer, and the Details button carries the
      hazard "median rel. against σ/E curve" beside "no interval reported".
      Never under robust or sample.
    - Each curve is dotted at 1.6 px, in a colour of its own in every theme:
      π± a brown and e± a purple, measured against the card and the series
      hues under three visions (`palette.js` `LITERATURE_COLOURS`).
    - Against the deposit's noise fit every window from 1 GeV has a ratio
      mark; a window below 1 GeV has none and is counted. Under the a₀/√E
      fallback the floor stays 4 GeV.
    - Its axis is logarithmic and symmetric about 1, over [1/k, k]. k follows
      the windows alone, and a ratio against a misfit reference never sets it.
  - **Shower and form.** Shower B is told by hollow markers and lines at 70 %
    strength, because the dash means extrapolation here. The noise fit is the
    thicker line, the pinned fallback the thinner.
    - With both showers on show, a column beside the plot labels each curve
      end A or B, and each literature curve π± or e±.
    - A label is ink text led by a key stroke in its curve's colour and dash,
      since a curve colour may sit near 3:1 and text must clear 4.5:1.
  - **MAE/E** is described in the drawer and the Methodology, never converted:
    √(2/π)·σ/E holds only for unbiased Gaussian errors. The median relative
    error is likewise quoted beside σ/E, never converted: median|R − 1| =
    0.6745·σ/E holds for unbiased Gaussian errors only.

### The feature explorer

`GET /api/features` serves four cards from one cached per-event bundle: a
`catalog` of the features and class sizes, then `describe`, `corr`, `hist` and
`hist2d`. One request reads the event table once, with no hit scan, and
everything a view varies (classes, feature, scale, the floor exclusion) is a
NumPy step over the cached arrays; each view is its card's gate, so a
two-shower experiment built before the Group-1 columns is refused with the
rebuild sentence rather than failing in SQL. Every response is measured on the
wire against 100 KB and sheds resolution in stated steps (curve points, then
bins; the describe intervals).

**The features.** The nineteen the notebooks give XGBoost (`core.calc_all_features_v3`:
width, height, depth, depth range, volume, hit count, deposited energy, the
three centroid coordinates, mean, SD, maximum and energy-weighted radius, mean
θ, mean φ, angular spread and the two densities), plus two hit-kind companions,
`avg_phi_circ` and `angular_spread_circ`, which only per-hit sums can give. A hit
kind rebuilds them from the Group-1 sums through the one copy of core.py's
formulas; the aggregate reads the producer's values under the file's names. Each
feature carries what a reader must know before trusting a number:

- **Circular.** `avg_phi` is core.py's *arithmetic* mean of the hits' φ, kept
  because the producer's file and the XGBoost inputs use it; it is not a
  direction and is never drawn as one. `angular_spread` contains a *linear* SD of
  φ, which the ±π cut inflates (70.6% of the electron file's tail above 0.5 rad
  sits at a centroid azimuth beyond ±2.5 rad); the `_circ` companions use the
  circular mean and SD.
- **Floored.** core.py floors width, height, depth and depth range at 10⁻⁶ mm, so
  a floored factor makes the volume tiny and both densities enormous (up to
  2 × 10⁹ hits/mm³ against a median of 2 × 10⁻⁷ on the electron file).
- **Quantised.** Depth and depth range in the Absolute and per-shower translated
  frames are whole numbers of the 20.5 mm layer, and the hit count is an integer:
  their histogram bins align to that quantum, and no log axis is offered. Width
  and height take values on the irregular x and y lattice differences, where no
  quantum exists, so their histograms measure a comb.
- **Display offset.** The Absolute-frame depth is quoted below the front face,
  `z − 3649 mm`; volumes, densities and `centroid_z` stay raw.

**The frame of an aggregate.** An experiment without hits has no sidebar frame,
but the producer's file holds the features of the Absolute, per-shower translated
and Local frames, which `GET /api/features` serves (`coord_system=lab|trans|local`,
through the capability block's `group1_frames`). Each feature card therefore
carries a **Frame** choice, first in its toolbar, visible only for an experiment
without hits: *Absolute*, *Per-shower translated* or *Local*, never the D-frame.
It is the shared `frame` key, so a link restores it, and the feature requests now
carry `coord_system` on an aggregate (they carried none before, and so always
served Absolute). A link naming the D-frame falls back to Absolute, and the card's
caption says so. Every feature drawer names its frame ("frame: Per-shower
translated"), hit experiments included.

**Showers, frames, classes.** Showers with fewer than two hits are left out on
every kind, as the producer's aggregate leaves them out (their SDs do not
exist), and are counted. Features are per shower and the two showers are never
pooled: on two-shower data a **Shower A / B toggle** (`fshower`, default `a`,
never written to the hash) is on all four cards and a `shower` parameter goes on
every feature request; a single-shower experiment sends none and has only A (B is
refused). The momentum **classes** are the features notebook's windows
(1, 2, 5, 10 and 19.5 GeV, each ± 0.5 GeV), or the binary label p < 2 GeV against
p ≥ 2 GeV (an aggregate's stored label, with a notice if it disagrees with p);
the API also takes the producer's 1 GeV bins (`classes=bins`, which needs a
`class_index` for the correlation view). Events outside every class are counted,
never drawn.

**describe (D2, a table).** pandas' `describe()` per class, with the cell
statistic chosen between median [IQR], mean ± SD and min … max. Each cell's
tooltip carries N, the mean's Student-t interval, the SD's χ² interval and its
standard error, c₄(N) and the low-N notes taken at the N that feature actually
used. A cell from fewer than 20 showers is flagged; "mean ± SD" quotes the
spread of the showers, not an interval, and N = 2 is marked as one degree of
freedom. A circular feature gets the mean direction and R̄ in place of a linear
mean, SD or quartile. It is a DOM table, so it has no export.

**corr (D3).** Pearson r per class (or pooled) with its Fisher-z 95% interval,
from N = 4 (SE = 1/√(N − 3)), each event one independent observation, on PuOr
symmetric about zero, linear on [−1, +1] (folded on the dark screen, standard in
print, as on Page 1), lower triangle only. Floored volume factors are left out
only of the pairs whose values they corrupt (the volume and the two densities;
on by default for this view, off elsewhere, where the floored events are counted
instead). An azimuth has no linear r: its cells are hatched, never on the colour
scale, and carry Mardia's circular-linear R, or the circular-circular r_c of two
azimuths, with event-grouped jackknife uncertainties; the notebook's linear r of
`avg_phi` is in its tooltip for parity only. **A cell whose 95% interval contains 0,
or that has no interval, is faded** (opacity 0.35, `correlation.js`
`containsZero`), the r label colour chosen against the faded fill and the tooltip
saying why; the drawer counts the faded cells under *Disclosures* and explains
them under *Marks and legend*. The fading is opt-in: only this card asks for it
(`fadeNull`), and Page 1's C8 matrix, which never passes the option, is drawn as
before.

**hist (D4).** Integer counts on edges every class shares: the Rice count of the
smallest drawn class, aligned to the lattice quantum where values are quantised.
The CLAUDE.md ladder applies per class: the events themselves below N = 15 (at
most 14, in the tinted, captioned band whose heights are drawing offsets), a
density histogram from N = 15, a Gaussian KDE (Silverman bandwidth) from N = 8,
and a KDE is never drawn on an azimuth, which is shown on its full period
(−π, π]. The scale is automatic (logarithmic for a positive feature spanning a
decade or more) or chosen. The range and the density axis follow the measured
values of the series with weight, so events at core.py's floor are a counted
underflow, not the end of the axis; an under-powered curve above the range is
clipped with a caret carrying its true peak; a range from weak evidence is
labelled provisional. The lag-1 comb statistic of the pooled counts is measured
against counting noise (−10/72, derived for independent counts and not the
occupancy threshold of the staggered lattice) and reported.

**hist2d (D5).** Each class as a small multiple of the feature against the
deposited energy, on edges and one log colour scale shared by every multiple (48
bins per axis, 32 beyond six classes, fewer if the budget demands), an empty bin
transparent, and the events themselves below N = 15. The y axis is named
"E [GeV]" when the payload names none, never "y", and a log axis labels an end
only where it is a whole decade (`hist2d.js` `withDecadeEnds`).

### The primary-tag rate

`GET /api/primaries` (single-shower hit experiments, whose files tag each hit
row with the particle attributed to its cell and flag the primary with
`is_secondary = 0`) draws, per 1 GeV bin, the fraction of selected events that
hold no primary-tagged hit row. An event is the unit, so the fraction is a
binomial proportion of independent events and its capped, asymmetric whisker is
the 95% Wilson score interval, never the Wald interval, which collapses to a
point at zero events and leaves [0, 1] at small N. It is quoted from N = 1,
honestly wide, and a bin below N = 20 is called out. The y axis is the whole
0–100% a proportion can take. The selection's overall fraction is a dotted rule;
its interval is in its tooltip, not drawn, so the rule does not read as a band of
dispersion. How many tagged rows an event holds (0 to 10, the last bucket "10 or
more") is exact counts with no whisker, in the drawer. The payload quotes a
reference measurement of the electron file (most events hold no primary-tagged
row, reversing the roadmap's expectation), labelled as a measurement of that file
and not of the selection on screen. The card reads the event table only; no hit
is scanned.

### The 3-D views

**A recorded exception.** CLAUDE.md forbids 3-D projections as chartjunk; the
reference notebooks' 3-D event and species displays are kept under a stated
exception, and every 3-D drawer quotes it. The view is **orthographic** (no
perspective, so no length is foreshortened), draws **one millimetre the same
length on all three axes** (1:1:1 from the physical spans, never from a matrix
shape), draws every cube at the **measured size** of what it stands for, uses
**flat, unlit colour** (`shading: 'color'`; lighting would modulate the
brightness that encodes the value), and stands **always beside three paired 2-D
projections** that carry the same selection quantitatively. A rotated 3-D
picture is not a publication figure, so a 3-D card has **no export**; the
projections beside it are the exportable figures, and the drawer says so. A cube
hides whatever lies behind it from the current viewpoint, and the drawer says
that too. Cubes are placed through the payload's coordinates, never by
`index × pitch` (the x lattice is irregular).

**One coordinate system at a time** (Martin's directives, 2026-11-06). Views
draws one 3-D pair at a time, in the frame selected under Reference Frame
(`voxel_views.js` `PAIR_FRAMES`, `pairDrawable`, `pairOnShow`, `syncPairs`). The
3-D card's **Selection | One event** buttons say which:

| Selected frame | Selection | One event |
|---|---|---|
| Absolute | the event pair, summed on the detector cells | the event pair |
| Per-shower translated | not drawn (shut, with its reason) | the event pair |
| Local | the ensemble cloud | the event pair |
| D-frame | the ensemble cloud | not drawn (shut, with its reason) |

Local is the one frame that draws both pairs, and the buttons choose between
them; it opens on the selection, the cloud, as the Absolute frame opens on its
selection. The choice is the view key `voxel_scope`, so a link keeps it.

- **No fallback.** The event view is drawn in the Absolute, per-shower translated
  and Local frames and the cloud in Local and the D-frame; neither is drawn in
  another frame in place of the selected one. Before, the cloud was drawn in
  Local beside an Absolute event, and the event in the Absolute frame beside a
  D-frame cloud: two coordinate systems on one screen.
- **Hiding keeps everything.** The other pair only gets `hidden`: its charts,
  camera, slices and WebGL context are kept, and a hidden pair never loads; a
  switch back in Local draws from the response in hand. A pair the server shut
  for the experiment stays on show in its own frames, with its reason.
- **Disclosure.** A line above the 3-D views says which pair the selected frame
  cannot draw and which frames to choose to see it, listing only frames with a
  radio (the legacy per-shower frame has none on two showers); Local has none,
  since its card's buttons are the choice. A shut scope button's title says why
  and which frames draw it (`scopeOffer`). Where the scope in hand would show the
  other view in a listed frame (Local opens on the cloud, the Absolute frame on
  its selection), the line, the title and a deep link's banner add "then One
  event (or Selection) on its 3-D card".
- **Keyboard.** A switch that takes the pressed button's card off the screen
  moves focus to the same button on the card now shown, and the warnings above
  the views are the pair on show's.
- **Deep links.** A link to a card the frame cannot draw (`?panel=vox-ensemble`
  in the Absolute frame) says so on the banner; one to a card Local's scope hides
  switches the scope first (`revealPair`), as a subpage tab does. The
  Methodology's badges to a 3-D card set its frame, and the cloud's its scope.

**Rendering.** The 3-D views draw with the vendored `echarts-gl`, loaded by this
page only. At most **two WebGL contexts** exist, one for the event chart and one
for the ensemble chart, created the first time their pair draws and never
disposed (a change of experiment clears them). Availability is probed once with
a transient context; without WebGL, or without the renderer, a 3-D card says so
in a notice and asks the server for nothing, and its projections still load. A
lost context shows a notice of the same kind and the chart is rebuilt from the
payload in hand when it is restored. echarts-gl's bar3D draws columns from zero,
so a floating cube is an invisible spacer bar of the cube's base height with the
cube stacked on it; cubes the colour taper makes translucent are a series of
their own, because echarts-gl turns a series' depth writes off once any item is
translucent. The camera opens at the angles `alpha` 25° and `beta` 40°.

**The opening view is fitted to the box it draws.**
- **The fit.** `voxels.js` `openingView` projects everything the card draws through echarts-gl's own orbit camera
  and grid3D layout: the drawn cubes, the axis lines and their end ticks, every tick label and the three axis
  titles. It then picks the smallest orthographic size that keeps them all 8 px inside the area left of the colour
  legend.
- **Centring.** The marks are centred through the camera's viewport (grid3D `left`/`top`/`width`/`height`), so
  titles hanging below and to one side waste no room. The rotation pivot stays at the box centre.
- **The legend strip** is measured from the legend itself: 82 px beside an event's ramp, 119 px beside the cloud's.
  - Before this, a fixed `right: 60` never applied, because grid3D's default `width: '100%'` overrides it, so the
    marks ran under the legend.
- **Why it is computed.** The old constant fit was measured on a cube. It opened a flat per-axis box, such as the
  synthetic single-shower event 3 at 4,040 × 1,480 × 300 mm, at under half the card.
- **Measured in Chromium:**
  - the camera's own matrices project the box to within 0.1 px of the model;
  - at windows 1440, 1600 and 1920 px wide, both cards of both kinds fill 91–97% of their limiting dimension, with
    at least 7 px to spare on every edge.
- **On resize**, one call refits the plot's height, the zoom and the viewport, and keeps the reader's rotation and
  pan. A blank or lost chart is never refitted.

**The plot's height follows the box, and the ticks are round.**
- **The height** is what the marks need once they fill the width, plus the pads, kept within 360–560 px
  (`voxels.js` `glPlotHeight`). It depends on the box and the width only, so it never moves while a reader rotates.
- **When it is set.** `voxel_views.js` sets it before the chart is drawn and on every resize, never through CSS, so
  the layout snaps with no transition.
- **Where bands remain.** An empty band above and below the box is left only where the plot sits at its 360 px
  floor: a flat box needs less height than that at a narrow card.
- **The axes** take
ECharts' own step, `nice(span / splitNumber)` (`niceStep`), with each axis's
origin rounded to floor(lo / step) · step so the cubes, spacers and halos sit at
mm − origin and the ticks fall on round millimetres. Three facts about
echarts-gl, measured in Chromium, shape this: an explicit axis `interval` starts
its ticks at the axis *minimum* (680, 880, …), so `axis3D` sets `splitNumber`
alone and lets ECharts put its ticks on multiples of the step; `showMinLabel`
and `showMaxLabel` are ignored, so the formatter blanks any value off the step
grid, which stops an off-grid end printing over a tick ("1840" over "1800");
and an axis title's `nameGap` is in *world units*, not pixels, so
`AXIS_NAME_GAP` is 30 (at the default 20 "y [mm]" touched its middle tick). A
side whose ticks are closer than 10 box units (`MIN_LABEL_UNITS`) labels only
the multiples of a whole-number multiple of the step (`axisTicks().labelStep`);
every tick is still drawn. The labels are GL sprites, so no browser assertion can
measure their boxes: the gap is pinned in a Node test and the three widths were
checked by eye.

**One event (C5, C6).** `GET /api/event?format=voxels` draws one event as cubes in
one frame. The cubes need hits and the lattice; a raster request is never refused
over a cube-only parameter (`frame`, `channel`, `model`, `cap`), and the cubes
refuse a `cap` outside 100 to 15,000 (default 6,000).

- *Two regimes.* In the Absolute and per-shower translated frames one cube is one
  detector cell at its measured lattice coordinates, sized by the measured cell
  footprint (48.27 × 48.60 mm) and the 20.5 mm layer pitch. The rows of one cell
  are merged (energies summed, network values energy-weighted) and a 2-bit code
  records whose rows the cell holds (A, B, an `'A+B'` row, or a split cell). In
  the Local frame and the D-frame a cell is tilted or turned, which a bar3D cube
  cannot be, so each footprint is split into k × k (× k_z) equal sub-deposits that
  move with the frame and are binned onto axis-aligned voxels of a 20 mm grid,
  the Event Inspector's own energy-conserving splat. k is chosen by convergence
  (k = 12, k_z = 4 in Local, k_z = 1 in the D-frame, measured against a k = 32
  reference), not by the 2-D gap-free rule written for panels that sum an axis;
  the pitch coarsens only while a transverse axis would pass 256 voxels, and
  then as the size budget demands.
- *Channels.* Volumetric energy density E/V (GeV/mm³) on a log ramp from a floor
  to the brightest drawn cube: the floor is the 1st percentile of the positive
  densities *of what is drawn*, not of the detector's cells (a voxel holds only
  the part of a tilted footprint that overlaps it, so voxel densities run below
  cell densities); a cube below the floor is drawn at the lowest colour and
  counted, and a frame whose cubes all share one density says its ramp is
  degenerate. On the dark screen the lowest colour is the ramp's first colour
  with 3:1 contrast against the card, not the palette's darkest, so no opaque
  cube is drawn below 3:1 (see [Display channels](#display-channels)); on the
  light screen a cube takes the 2-D panels' colour map exactly, its floor the
  slot's palest tint; the drawer says which. Grad-CAM and the segmentation error |f_A,pred − f_A,true| are linear
  on [0, 1]; Shap-CAM is signed, linear on [−1, +1] on the folded PuOr, and on
  the dark screen a raw Shap-CAM cube near zero takes its sign's first 3:1 colour
  where the 2-D panels draw zero in border grey, since a cube prints no number
  (on the light screen it is the 2-D panels' grey); these
  three need the networks' columns. The **species** channel (single-shower hit
  files) takes stable global codes (e⁻, e⁺, γ, n, p, π⁺, π⁻, then "other" in
  grey) on a qualitative palette whose every pair stays apart under simulated
  deuteranopia and protanopia, never the notebook's per-event assignment; a
  species legend hides a species or isolates one; primary-tagged cubes get a halo
  (at most the 12 most energetic, the rest named in their tooltips).
- *Cap and window.* Cubes are ranked by energy and the `cap` most energetic are
  drawn, in ascending energy (the notebook's draw order, bright cubes last); the
  energy beyond the cap is counted beside the energy outside the window. **The
  window takes one half-width per axis** (`window=per_axis`, the cubes' default
  and what the Models page asks for on both of its requests), on the drawn
  frame's own coordinates:
  - each axis takes its own energy-weighted 0.1st–99.9th percentile range of the
    cells, padded by one cell footprint across the beam and one layer pitch along
    depth (in Local, whose rotation tilts a cell into depth, each axis takes the
    larger of the two), snapped outward to 20 mm and never below 150 mm;
  - u, v (Local) and x′, y′ (D-frame) stay symmetric about the origin;
  - the box stays 1:1:1, its sides as long as the spans (`boxSizes`). Under one
    shared half-width a shower with a few far stray cells was drawn in a box
    metres deeper than the detector: the synthetic single-shower event 3 in the
    Absolute frame, with a detector 1,230 mm deep, was a box of 4,040 × 4,040 ×
    4,040 mm (z 1700–5740 mm) and is now 4,040 × 1,480 × 300 mm (z 3570–3870 mm);
  - the cells outside are counted, not drawn: `cap.cells_outside_window`, with
    the energy and its share in the cap note, and `window.rule` names every
    half-width ("detector x 2,020 mm, y 740 mm, z 150 mm; …"). Each axis cuts its
    own 0.1% tails, so more cells fall outside than under a shared half-width: in
    the two-shower baseline's Absolute frame 10 of 921 cells and 0.162% of the
    energy (9 and 0.069% under the shared rule);
  - the Event Inspector keeps one shared half-width for its nine panels.
- *Which event.* The link's `voxel_event`, or, with none, the densest event of
  the selection (`GET /api/event/pick?rule=densest`, the High-energy notebook's
  rule: most cells, ties to the lowest number), never written to the link. The
  card has an event box, previous and next, and three draws from the
  [particle filter](#the-particle-filter)'s pool (the whole experiment's placeable
  events; E₁, E₂ and D do not narrow it): **Pick for me**, the uniform seeded draw of Page 1;
  **Most tilted**, seeded from the most tilted of the dense events (the
  local-coords notebook's rule; each click takes the next seed); and
  **Densest**, the event of the experiment with the most cells, ties to the lowest event number.
  Each states its rule in the drawer, and the shower drawn becomes a matching one.
  The One event scope's requests (raster, voxels, pick, Densest, steps,
  replacement) carry `basis=experiment` and the particle keys and never an
  E₁/E₂/D key, so an E₁/E₂/D commit neither reloads nor recounts it; the
  Selection scope and the cloud keep the selection, reload on such a commit, and
  never carry the particle keys, and say so in their drawers while the filter is
  active. With a particle bound set, an empty pool shows the "N = 0" sentence in place of
  the pair and sends no pick or event request (the card waits for the count);
  with no bound the densest pick is requested at once and its 404 is read as the
  empty state. In the Absolute frame with "Both" and exactly one
  shower matching, the paired projections draw that shower and say so. **2-D ↗**
  (`a[data-voxel-open-2d]`, on the One event scope with an event drawn) opens
  Page 1's Event viewer on the same event and shower, keeping every filter (the
  link carries `psub=event`);
  the view-state keys stay separate (`voxel_event` and `voxel_shower` on this
  page, `event` and `shower` on Page 1).
  Showers: A, B or both, **both only in the Absolute frame** (each per-shower
  frame holds one shower at its own entry point). The API also serves the
  D-frame's cubes (two showers per event), but the page draws no event pair in
  the D-frame (see *One coordinate system at a time* above).
- *The pair.* The three projections are the Event Inspector's rasters
  (`GET /api/event`, Page 1) of the same event in the same frame and shower, so
  the pair shows one picture twice. Both requests carry `window=per_axis`, so the
  box and its projections span the same millimetres in the Absolute, per-shower
  translated and Local frames (a test holds them equal on event 3 and on
  two-shower event 0). Each projection is sized from its two millimetre spans and
  letterboxed, so unequal windows give honest, unequal panels: event 3's x–z
  projection is a tall narrow strip, 4,040 × 300 mm. The drawer then says "Axes
  1:1 (isometric), per-axis half-widths u 700 mm, v 660 mm, w 560 mm on all three
  projections" (Page 1's sentence is unchanged for its shared window). One edge
  case: the per-shower translated depth raster is the shower's own native layers,
  and its pad is one layer pitch, so a first layer whose centre sits exactly on
  the window edge is drawn whole, half a layer past the axis; a channel change asks for new cubes only,
  because the raster is energy density in every channel. The D-frame has no
  per-event raster, one more reason the pair is not drawn there. When the cubes
  show both showers, the projections show shower A and
  say so. *Both* is drawn in the Absolute frame only, the one frame of this pair
  that holds both showers in one coordinate system: in a per-shower frame each
  shower sits at its own entry point, so the button is shut there with that
  reason as its title, and a link that still carries `voxel_shower=both` draws
  shower A and says why on the card.
- *Budget.* The whole body is measured as served against 100 KB
  (`api/budget.serve_measured`): while it is over, the splat pitch is lowered and
  then the cube cap, with a stated sentence. The cubes are integers and a
  quantised colour code packed as base64, never a hit row; the 64 brightest carry
  exact values and every other value is read back from its 8-bit code and labelled
  so.

**The selection (the ensemble cloud).** `GET /api/voxels` draws the whole
selection's energy as a cloud of axis-aligned **40 mm voxels** in the Local frame
(every shower on its own entry point and incident direction) or the D-frame
(two showers per event). The per-shower translated frame is refused (its exact
box-overlap splat has no 3-D accumulation) and so is the D-frame on one shower
per event.

- *One scan, two levels.* The keyed sub-deposits of the 2-D panels' frames are
  aggregated to the raw 20 mm 3-D grid and, in the same query, to 40 mm voxels
  that keep each voxel's raw fine-bin *peaks*, so the reference density is the raw
  grid's maximum. The fine bins of each transverse axis are paired across the
  origin, so the origin (each shower's entry point, or the midpoint of the two)
  runs through the middle of a voxel column rather than along an edge, where it
  would split the shower core over four columns.
- *Density, floor, cap.* ρ_v = E_v/(N·dV_v) in GeV/mm³ per event, relative to the
  raw 20 mm grid's 3-D peak ρ_ref (a voxel is the mean of its four fine bins, so
  ρ_v ≤ ρ_ref always). The legend's top reads "1 = ρ_ref" (or "1 = cam_ref" for
  an attention channel) where the ramp tops out at the reference, and "N × ρ_ref"
  where the selection is brighter (`voxels.js` `referenceTopLabel`), not an
  exponent such as "10⁰·⁰ a.u."; the drawer quotes it. A voxel is drawn iff ρ_v ≥ 10⁻³ ρ_ref (the energy-weighted
  CAM channels: |value| ≥ 10⁻³ of the channel's own raw peak, diverging on PuOr
  for the signed one). Of those voxels the brightest `cap` by energy are shipped
  (default 15,000, 1,000 to 15,000), one stated rule for every channel. Every
  joule lands in exactly one of *drawn*, *below the floor*, *beyond the cap*,
  *half-width edge voxel* or *outside the grid*, and the five fractions sum to one.
- *Packing.* Layer runs: one u16 count per depth layer, then an (x, y) ordinal pair
  and one colour code per voxel, three bytes a voxel, about 60 KB of base64 at the
  full cap. Depth is the grid's own layer centres, never assumed uniform (the
  D-frame's are the native layers). The whole body is guarded against 100 KB like
  every route's: a step is priced from what a voxel costs, then measured, and the
  cap moves to the largest that fits, with the sentence.
- *Comb.* The comb is never re-measured here, since a merged grid would hide it.
  The route quotes the matching 2-D bundle's raw-grid measurement, with its source,
  when that bundle is cached, and otherwise says the 2-D panels measure it.
- *D-frame disclosures travel with the cloud*: events entering closer than 80 mm
  apart have a rotation fixed by anchor noise and enter averaged over azimuth;
  the Local frame carries the selection's negative-depth summary. **No ensemble
  direction is drawn** on the cloud in either frame; the D-frame's 2-D projections
  carry its measured axes with their band and envelope.
- *The box is cropped to the projections' window.* The cloud is paired with the
  Physics page's Native Grid projections of the same frame and channel, so the 2-D
  bins are the cloud's raw accumulation bins. The 3-D box is cropped to the union
  of the three projections' axis ranges (`pairedWindow`: each transverse axis
  symmetric about the origin at the energy-weighted 0.1st to 99.9th percentile, the
  recorded window of the co-registered frames, with the D-frame's x′ capped at
  the drawn field as the projections' own windows are), so the cloud and its projections
  show one region. A voxel is placed by its centre; those outside are counted with
  their share of the shipped cloud's value (read back from the colour codes, and
  the drawer says so) and are not drawn, the box extent in the drawer being the
  full accumulation grid. If the projections did not load, the box is the whole
  grid and says so.
- *Controls.* The channel (density, energy-weighted Grad-CAM, energy-weighted
  Shap-CAM) and a camera reset; the frame is the page's, and the cloud is not
  shown in the Absolute and per-shower translated frames (see *One coordinate
  system at a time* above).

**The selection in the Absolute frame** (Martin's directive, 2026-10-31). In the
Absolute frame the 3-D event card opens on the whole selection: every selected
event's hits of both showers summed per detector cell (`GET /api/selection-cells`),
titled *The Selection in 3-D — Detector Cells*, beside the Physics page's Absolute
projections of the same channel. **Selection / One event** buttons lead the card's
toolbar; the event picker (number, ‹ ›, Densest, Pick) belongs to one event and the
A / B / Both buttons are shut while the selection is drawn. Its colour is the
one-event view's channels averaged over the selection (Martin's decision): energy
as the mean GeV/mm³ per selected event, Grad-CAM and Shap-CAM as the
energy-weighted mean over the selection's hits in the cell. Segmentation error and
species belong to one event and have no selection projection, so the view draws
energy and says so. In Local and the D-frame the selection is the co-registered
cloud, the ensemble pair: Local draws it or one event, as the buttons say, and the
D-frame draws the cloud only. The per-shower translated frame draws one event
only: every shower sits at its own entry point, so their cells share no lattice
to sum on, and no cloud is accumulated there. `voxel_scope`
(`selection` | `event`) is view state, and a link
that names a `voxel_event` opens that event whatever the scope, so an older
bookmark keeps its meaning.

**Longitudinal slices.** Each 3-D card carries a row under its title - **Slices
K**, **← Previous slice**, a scrubber, **Next slice →** and a readout - that
draws one slice of the volume at a time, in place of the reference notebook's
`save_detector_saliency_interactive`.

- *Whole bins of the drawn volume.* A slice is a run of whole bins of the
  payload's own depth axis (the detector's layers in the Absolute frame and the
  D-frame, the shower's own layers in the per-shower translated frame, bins of
  the layer pitch along w in Local), from the first to the last bin holding a
  drawn cube. K runs from 1, the whole volume, to that count L, one bin per
  slice (at most 60 on the detector's layers; a tilted shower can fill more w
  bins in Local), and the edges are ⌊kL/K⌋. The notebook cut ±3σ of standardised
  depth into six parts. Measured on its stored figures, the first layer sat at
  −1.50σ, so its first slice (raw z 3236–3520 mm) lay wholly upstream of the
  front face and was empty in every figure, and the six held 0, 7, 14, 14, 14 and
  11 layers. Here no slice can open upstream of the first drawn cube, none splits
  a layer, and a stray deposit below the display floor cannot open the domain.
- *What stays.* The box, the axes, the camera (rotation, pan and zoom), the
  colour scale and the floor are the whole volume's, so slices compare and
  nothing is renormalised. A step only swaps the drawn cubes: no request, and the
  zoom held. A theme or palette switch keeps the slice, an experiment switch
  returns to K = 1, and Reset view resets the camera alone. From K = 1 slicing
  opens at the entrance; between two values of K the slice holding the old one's
  centre is kept. K and k are the card's own, never in the link.
- *The readout* names the slice, its layers where they are contiguous, its depth
  in the frame's own symbol (with z − 3649 in the Absolute frame), and its share
  of the event's or the selection's energy, exact from the server's per-layer
  `depth_profile`; on an attention channel, the share of Σ E·Grad-CAM, or the
  positive and negative Σ E·Shap-CAM shares apart.
- *The bracket.* The paired depth projections mark the slice with a bracket:
  its two faces as lines across the plot, each with a short tick into the slice
  at either end. It is never a wash, which would re-tint every bin inside it
  against the colour bar. The XY projection still sums every layer. The drawers
  state the rule, the range, the shares and the energy outside the sliced range.

### The XGBoost cards

Four cards read `GET /api/xgboost?view=cv|binary|surrogate|importance` (E1 and
E3 on the Performance subpage, E4 and E5 on Distillations; with
`task=momentum|angle`; `binary` is the momentum task only and a 422 for angle).
Each reproduces what the `XGBoost-Reg-*` notebooks compute, on the experiment's
own event table, from the stored [analysis](#the-xgboost-analysis). **They are
dataset-wide, as the notebook computes them**: the selection does not apply, the
payload says so (`filtered: false` and one sentence), and the card sends only
the experiment and the task. The Selection section of each drawer therefore
leads with that sentence and the run (species, seed, model file and its
sha256, XGBoost version, analysis version, the rows and the split), and every
card carries the [split check](#the-training-split-check) as a disclosure and,
when it fails, a hazard flag. Task and, for the surrogate, the output (φ or θ)
are page state in the link.

**E1, five-fold cross-validation.** `KFold(5, shuffle=True, random_state=42)` over
all rows; each fold refits the notebook's regressor (`reg:squarederror`, 100
trees, learning rate 0.1, `random_state=42`) on four fifths and scores the fifth,
with MAE, MSE, RMSE and R². One small multiple per metric, each on its own scale.

- *Two marks, two quantities.* A fold value is one observation, so it is an open
  ring. The aggregate is the mean of the five, a filled diamond with a capped
  whisker that is the uncertainty of the mean: **Nadeau and Bengio's corrected
  resampled t interval** with 4 degrees of freedom (t = 2.776). Any two folds
  share three quarters of their training rows, so their values are not
  independent and s²/k would understate the variance of their mean; the
  correction uses SE² = (1/k + n_test/n_train)·s² = 0.45 s² instead of s²/5. The
  plain sample SD of the folds is a different quantity (their spread), is in the
  mean's tooltip beside the SE, and has no mark since the folds are drawn.
- *Scales.* The error metrics are magnitudes and start at zero. R² is read near 1,
  where folds differ in the third decimal, so its axis runs from a round value
  below the lowest fold or interval end up to 1, with a break mark on the axis and
  the start in the panel title (the offset label CLAUDE.md asks of a truncated
  scale); an R² at or below zero, or a spread over half the unit range, gets the
  plain axis from zero. Intervals are clipped to the range a metric can take
  (errors ≥ 0, R² ≤ 1) and the card says which were.
- *The angle task* has two rows. The top is the notebook's parity numbers
  (sklearn's uniform average over φ and θ, φ unwrapped, in rad), labelled so and
  never on one axis with the per-label values, since an unwrapped azimuth error of
  2π − ε would set the scale and flatten θ. The bottom is per label, in mrad: θ's
  MAE, RMSE and R², and φ's MAE and RMSE of the residual wrapped to (−π, π], with
  no R², which is undefined for an azimuth. This notebook cell fits the angle
  task on `[incoming_theta, incoming_phi]`, whereas the shipped model predicts
  `[incoming_phi, incoming_theta]`; the drawer says so.
- *The refits are what the notebook computed*: refitting on the reproduced 80%
  recreates the shipped electron momentum model exactly (max |Δpred| = 0), and
  XGBoost's result does not depend on the thread count.
- *The legend uses short names.* The diamond's entry reads "95% NB-corrected t
  CI of the mean" (the payload's `corrected_resampled_t`; "95% t CI of the mean"
  for any other method) and wraps between the card's side insets
  (`xgb_cv.js` `intervalShortName`, `wrappedLegend`). The tooltips and the
  drawer keep the payload's full label, and the drawer says "(legend: …)".

**E3, Binary Thresholding at 2 GeV, on a 99 : 1 sample.** From the validation split,
class 0 is p < 2 GeV and class 1 p > 10 GeV (p > 2 GeV when fewer than 50
validation rows lie above 10, and the card says so); pandas' seeded sampler draws
1,980 and 20 rows (fewer where a pool is short), shuffled, and the shipped
momentum regressor is thresholded at 2 GeV. The **confusion matrix is counts**,
which carry no interval and no colour ramp (at 99 : 1 a ramp would say only that
class 0 is large); each cell prints its count and its share of the true class.
Beside it, accuracy and the per-class recall and precision are proportions k/n of
independent rows, each a point with a capped, asymmetric **95% Wilson score
interval**, which never leaves [0, 1] and does not collapse at 0 or 1 (a perfect
recall of 20 of 20 has a lower limit of 0.839). The **balanced accuracy**, the
mean of the two recalls with the class sizes fixed by the sample design, carries
**Newcombe's MOVER interval** built from the two recalls' Wilson limits and
clipped to [0, 1], named in its own legend entry so the methods never mix: a
class classified perfectly still contributes its Wilson half-width, which a
bootstrap of the rows or a Wald interval loses. A rate whose denominator is empty
is undefined and drawn as no point. The notebook's support-weighted precision,
recall and F1 are in the drawer for parity, labelled as dominated by the majority
class and given without intervals. The minority class has at most 20 rows and
the card states its size and that its intervals are correspondingly wide.

- *The ratio actually drawn is stated.* "99 : 1" is the design, and a short pool
  or a small validation split can fall short of it. A third line of the matrix's
  key gives "class 0 : class 1 = n0 : n1 (designed 99 : 1)" from the payload's
  `counts` (shortened to "class 0 : 1 = …" or "n0 : n1 (designed 99 : 1)" where
  the card is narrow), and the drawer's Selection section says, for example,
  "Realised: class 0 : class 1 = 27 : 20 (designed 99 : 1)" and repeats it under
  *Drawn* and *Legend*.
- *Which rates depend on the class ratio.* Accuracy and the two precisions are
  functions of the mix of classes the design fixed and do not transfer to another
  mix; the recalls and the balanced accuracy do not depend on it
  (`views.PREVALENCE_DEPENDENT`, each rate's `prevalence_dependent`). Each rate's
  tooltip says which, each Rates line of the drawer ends "depends / does not
  depend on the class ratio", and `notes.prevalence` explains it. Accuracy's
  Wilson interval treats the rows as one binomial sample although the class
  sizes are fixed; the stratified variance Σ (n_c/N)² r_c(1 − r_c)/n_c is never
  larger, so the interval is conservative, and its label says so ("95% Wilson
  score interval (binomial; conservative under the fixed class sizes)").
- *The legend* names the balanced accuracy's interval "95% MOVER CI (from Wilson
  limits)" (or "95% Newcombe CI (from Wilson limits)") and wraps like E1's.

**E4, the depth-3 surrogate tree.** `DecisionTreeRegressor(max_depth=3,
random_state=42)` is fitted, as in the notebook, to the shipped booster's own
predictions on all rows, in-sample. It is **a description of the booster, not an
estimate**: each of its at most 15 nodes prints its rule (feature, the feature's
frame, threshold), the rows that reach it, and the mean of the booster's
predictions over them ± the within-node SD, an uncapped spread with no whisker.

- *Fidelity is judged per output, and φ on a circular R².* The tree is fitted to
  every output at once and sklearn's score averages them, which can hide an output
  the tree does not describe at all. Each output's own fidelity is printed, a "low
  surrogate fidelity" warning is raised for each output whose **judged** number is
  below **0.5**, and the average is never judged nor printed alone (an R² that
  rounds to 1 while its MAE is above 0 prints as "> 0.999999"). The judged number
  is the R² for θ and the momentum, and for φ the **circular R²**,
  1 − Σ(1 − cos Δ) / Σ(1 − cos(φ − φ̄)), with Δ the booster-to-tree residual
  wrapped to (−π, π] and φ̄ the booster's circular mean, beside the **wrapped
  MAE**, the mean of |Δ| (`analysis.circular_fidelity`). A linear R² of φ counts a
  disagreement across the ±π seam as about 2π, so it is kept, with the linear
  MAE, as notebook parity and says so ("φ circular R² 0.966, linear R² 0.978 for
  parity; θ R² 0.00391 (sklearn's average over the outputs 0.491, which no single
  output has)"). Each output carries `judged_on` (`r2_circular` or `r2`) and `low`,
  the payload `fidelity.threshold` 0.5, and the `fidelity` note defines both
  measures.
- *The tree's criterion explains θ.* The splits minimise the summed squared error
  of the outputs, φ (unwrapped, in rad) and θ together; φ spans about 2π rad and
  θ a few tenths of a radian, so φ's variance dominates every split and θ is
  barely described. Every angle drawer says so (`notes.criterion`).
- *φ is never coloured and never averaged linearly.* A sequential ramp would put
  −2.7 and +2.7 rad, 0.8 rad apart on the circle, at its two ends, and CLAUDE.md
  sanctions no cyclic ramp. A φ box prints the **circular mean** of the booster's
  predicted azimuths over its rows ± the circular SD √(−2 ln R̄), with R̄; where the
  Rayleigh p = exp(−n R̄²) exceeds 0.05 the rows share no direction and the box
  says "no common direction" instead of a mean (**boxes behind a Rayleigh gate**).
  sklearn's linear mean, which the notebook printed, is only in the tooltip and the
  drawer, named as parity.
- *Within-node SDs are ddof 1, and a node under 20 rows is weak.* A node's ±SD is
  the unbiased sample SD of the booster's predictions over its rows, null where
  the node holds one row ("undefined for one row"); the impurity stays sklearn's
  own (ddof 0), as the tree's. Every tooltip names the estimator ("within-node SD,
  ddof = 1") and adds "; n < 20: weak" under 20 rows (the payload's
  `weak_below_n` 20, CLAUDE.md's robust floor), each node line in the drawer says
  "(weak: under 20 rows)", and the drawer lists the weak nodes.
- *The colour domain comes from nodes of 20 rows or more.* A tree's extremes are
  its leaves, often its smallest, so a domain over every node was set by the
  least-supported values. `colour_domain` takes the nodes with n ≥ 20, and a node
  beyond the domain takes its end colour, is marked ▲ (above) or ▼ (below) after
  its value, and is counted and named in the drawer; its tooltip says "▲ above the
  colour domain … drawn in its top colour". When fewer than two distinct values
  come from such nodes (a tiny experiment) every node sets the domain and the ramp
  title says "(provisional)". The payload's `color_domain_basis` gives `min_n`,
  `n_nodes`, `provisional`, `n_above` and `n_below`. On the recorded momentum tree
  the domain is 1.21–11.27 GeV from 9 nodes (it was 1.21–18.07), and the leaves of
  5, 3 and 2 rows are marked ▲.
- *Units.* A φ box, which is not coloured, prints its unit: "circ. 1.45 ± 1.3 rad
  · R̄ 0.43", and the drawer's legend says "Values are in rad."
- *Colour and layout.* θ and the momentum are coloured by the node value on the
  user's sequential ramp narrowed to the run that clears 3:1 against the card in
  force (Viridis from 0.376 on `#1c2128`; on the light screen the slot's
  white-grounded ramp, the Viridis slot from 0.537 on white), leaves filled and
  splits outlined in their value's colour. The tree is drawn top-down (≤ left,
  > right) when every box's text fits its share of the width, otherwise as an
  indented outline in depth-first order, which a single-column export always is.

**E5, gain importance.** The bar, from zero, is the shipped booster's
`feature_importances_`, the notebooks' own measure: its **average split gain**,
normalised to sum to 1, labelled so on the axis ("Share of the summed average
split gain [%] (XGBoost feature_importances_)"): one model, never the folds' mean.
That is a different ranking from the **total gain** (average gain × number of
splits, which `get_score('total_gain')` returns and a test checks equals gain ×
weight for every feature): a feature split on rarely but strongly leads one and
not the other. Each feature's share of the total gain and its rank by it are
therefore in its tooltip ("share of the total gain (average gain × splits): …%
(rank n by total gain) — not drawn") and in its drawer line, and where the top
feature differs between the two the drawer sets the rankings side by side: on the
recorded momentum importance, "energy_density_trans 40.2%, num_hits 33.3%,
energy_density 26.5%, against the bar's num_hits 44.4%". The payload carries
`features[].total_gain_share`, `total_gain_rank`, `measure.total_gain` and
`notes.average`.

On a line of its own under the bar, the five refits' normalised gains are open dots
(five observations) and their mean is a short tick inside a thin capped bracket,
its corrected resampled t interval (as E1, with the short legend name "Fold mean ·
95% NB-corrected t CI" where the card is narrow), clipped to [0, 1], the range of a
share, with a per-feature flag. The bar and the bracket never share a line.
Colour is the feature's frame (Absolute, per-shower translated, Local, or none for
a count) in ColorBrewer qualitative hues, in the order the performance card uses.
The plot is a fixed 330 px that holds about fifteen readable rows, so the card
draws the **top 15** of the features that carry any gain, in the shipped order,
and **counts the rest on the plot**: the used features beyond fifteen, and the
features no model ever split on. The Details drawer **lists every one of the 52
features** with its numbers (the average-gain share and the total-gain share with
its rank, the fold gains, mean, SD, interval, and the raw `get_score` gain, weight
and cover). A gain importance says how much a
feature's splits reduced the training loss, not how much the prediction depends
on it, and correlated features share or swap their gain between refits.

### The XGBoost analysis

#### Where the models come from

The repository ships the regressors the notebooks trained, one momentum and one angle model per species and seed, each reading the
52 event-level features of the v3 aggregate. The service finds them by scanning
a folder, `CALOSRV_MODEL_DIR` (see [Configuration](#configuration)), and computes
every card itself from the model and the experiment's data, once, in the
background. It does not ship precomputed figures. The folder looks like this:

```
xgboost_models/
  xgboost_electron/
    standalone_momentum_s1_model.json     # one target: the incident momentum
    standalone_angle_s1_model.json        # two targets: [incoming_phi, incoming_theta]
  xgboost_muon/ …    xgboost_pion/ …    xgboost_proton/ …
```

The libraries are `xgboost-cpu==3.2.0` and `scikit-learn`; the CPU wheel avoids the NCCL payload of
the plain `xgboost` wheel. Everything is keyed by (species, seed), and the
pairing takes whatever seed the source file's name declares. Only seed-1 models
and aggregates ship today.

#### What is refused, and why

The scan never raises: an unusable file is listed with its reason and left out, so one bad file cannot stop the server.

| Refused | Because |
|---|---|
| a file or directory that does not follow `xgboost_<species>/standalone_<task>_s<seed>_model.json` | the name is the only declaration of species, task and seed |
| a task other than `momentum` or `angle` | those are what the notebooks trained |
| a symbolic link (file or species directory), a non-regular file, a file over 256 MB (checked before reading) | the folder is mounted from the host; a link out of it, to `/dev/zero` say, would hang the boot scan or publish a file nobody meant to |
| invalid JSON, JSON nested too deeply to parse, or a header that is not an XGBoost gbtree model | one bad file must not stop the scan of the others |
| no feature names, or a feature named twice | the columns could not be matched to the event table |
| an objective other than `reg:squarederror` | the notebooks and the refits use it |
| a momentum model with other than one target, an angle model with other than two | the task names the output count |

An experiment pairs only when all of these hold; otherwise the pairing is refused
with a sentence naming what is missing, which travels to the capability block and
Admin Settings.

- it is the event-level aggregate kind (the models read its 52 v3 features);
- it was built from **one** source file, whose name parses as
  `<species>_standalone_…_aggr_s<seed>_v<n>` and ends there (a cut such as
  `…_aggr_s1_v3_head` is a different set of rows, on which the notebook's split
  means nothing);
- both tasks' models exist for that species and seed;
- every feature of both models maps, through the `ddl` vocabulary, to a column of
  the event table (an angle model that needs a feature the table lacks refuses
  the pairing, naming it).

A run itself fails, with its reason, when the experiment holds fewer than ten
events (the 80/20 split and five folds need that), when a label is missing or not
finite (dropping rows would move the notebook's split), or when the [output order
check](#the-training-split-check) finds the angle model's φ and θ outputs swapped.

#### The background analysis

One analysis runs at a time, on a worker of its own with a single slot, never on the ingest worker (which would hold every upload
behind it) and never under the write lock (which would stall every write in the
process). It reads the event table through a read cursor, computes with half the
cores (`nthread = max(1, cores // 2)`) so the server keeps answering, and takes the
write lock only for the one transaction that stores the result. It is queued

- after an aggregate experiment becomes ready (an ingest, the drop folder or a
  rebuild);
- at every start, for each ready paired experiment whose stored analysis is
  missing or stale (never at import time);
- by **Rescan models** and **Re-analyse** in Admin Settings.

Queueing is a test-and-set under one lock: an analysis already queued or running
is never queued twice nor reset to "queued", whichever of the boot check, a scan,
the ingest hook and Re-analyse gets there first. There are eighteen steps (the
read, the split check and hold-out predictions of each task, five fold refits per
task, the 99 : 1 sample, a surrogate per task, the gain importances, the write);
the capability block's reason reads "Analysing: *n* of 18 steps" while it runs, so
the cards say why they are shut. Each experiment's status is held in memory:
`unpaired`, `not_ready`, `queued`, `running`, `done`, `failed` and `stale`, tied
to the registry row's creation time, so an experiment replaced by a new ingest is
a new experiment and a deleted one is forgotten. A server shutdown cancels what
is queued and lets the run in progress stop at its next step boundary, so it never
queries a database the application is closing.

#### What it stores

Six tables per experiment, written together, under the write lock, in one transaction (drop, create, insert, commit), so a reader sees the
previous analysis or the new one and a failed write leaves the previous one in
place. `DELETE /api/experiments/{name}` drops them with the experiment.

| Table | Holds |
|---|---|
| `xgbrun_<name>` | one row per task: species, seed, model file and sha256, labels, features, library versions, analysis version, row counts, the split check, surrogate fidelity, timings |
| `xgbpred_<name>` | the shipped models' predictions on the 20% validation rows (E2, prediction against truth) |
| `xgbfold_<name>` | E1: every fold's metrics, overall and per label |
| `xgbimp_<name>` | E5: the shipped booster's gain, weight and cover, and each fold's normalised gain |
| `xgbbin_<name>` | E3: the 2,000-row sample (class, prediction, thresholded class) |
| `xgbtree_<name>` | E4: the tree's nodes with their per-output means and variances |

#### Staleness and re-analysis

A stored analysis is current while every input it was computed from is unchanged, and its stamp records them all: the analysis
version (`ANALYSIS_VERSION`, bumped whenever a change would change a stored
number; it is 3, which stored the surrogate's within-node variance at ddof 1 and
φ's circular fidelity in `details.surrogate_outputs.phi`, so an analysis of
version 2 reads stale and the boot queues it again), each model file's sha256, the versions of XGBoost, scikit-learn, numpy
and pandas, the event count with a sha256 of the `event_number` column in order,
and a sha256 of every value the analysis reads (the momentum bins, the labels and
each model's features, with their names, dtypes and shapes). Any difference makes
it stale and `stale_reasons` says which. The value hash needs the whole feature
table read, so it is compared only where an analysis may be queued: the worker
before it recomputes, the boot check and **Rescan models**. A rebuild that
re-derives the event table byte for byte leaves the analysis current and costs one
read.

- `GET /api/admin/model-runs` is **read-only**: it rescans the folder (headers are
  cached by size and modification time), re-pairs every aggregate experiment,
  compares the cheap part of the stamp and may report an analysis `stale`, but
  queues nothing.
- `POST /api/admin/model-runs/scan` (**Rescan models**) compares the whole stamp
  and queues every missing or stale analysis, unless its last attempt failed on
  exactly these inputs; it answers with the list the `GET` reads.
- `POST /api/admin/model-runs/{table_name}/analyse` (**Re-analyse**) recomputes
  even a current analysis. A failed analysis is not retried by a scan while its
  inputs are unchanged, only by Re-analyse, a restart or a changed input, so a
  broken model does not fail in a loop. It is a 404 for an unregistered
  experiment, a 422 with the pairing's reason for one that does not pair or is not
  ready, and a 409 while an analysis of it is queued or running.
- A stored table this release cannot read (written by a release whose columns
  differ) reads as missing and is re-run; an event table that cannot be read for
  the check is recorded as a failed analysis with the reason, never a 500.

#### The training-split check

The hold-out cards are only honest if the 20% validation rows are rows the shipped model never saw. The notebook's split is
`train_test_split(test_size=0.2, random_state=42)` over the rows in file order, and
the analysis checks that it reproduced it: a model predicts the rows it was
trained on better than the rest, so its **validation/training MSE at
`random_state` 42 must exceed that same ratio at every other seed**. The per-row
errors are computed once, from one prediction of every row, and each seed only
re-indexes them; the others are the **99 seeds 0 to 99 without 42**. The check
passes only when `ratio_42 > margin × max(ratio at the 99 others)`, with a
**margin of 1.05 for momentum and 1.6 for angle**. The angle margin is larger
because its per-row errors are dominated by a few rows whose unwrapped φ residual
is near 2π, so its ratio varies far more from seed to seed (the errors are the
training loss's own, unwrapped; wrapping φ was measured to separate worse). On
errors permuted across rows, which is what a split not reproduced looks like,
the check fails 99.995% of trials for momentum and 99.975% for angle (20,000 per
task; the largest permuted ratio was 1.067 and 2.311); the earlier rule, above
seeds 0 and 7 only, passed about one in three.

When it fails the run is flagged *split not reproduced*, with the three numbers in
the sentence, on every card that draws the model's predictions (the XGBoost cards,
E2, prediction against truth, and the Admin Settings row, per task). It is never
hidden by a "done" status. The payload carries `ratio_42`, the maximum of the
others and the seed that gave it, `n_others`, the median, the `margin` and the
`headroom` (`ratio_42` over that maximum), with every one of the 99 other ratios
and their seeds (`ratio_others`, `seeds_others`). The archive's event order is also
recorded: if `event_number` was not strictly increasing in the archive, the cards
say that the event order may not be the file order the notebook split.

**The output order check.** The angle model's outputs are stored as φ then θ. Each
output's mean squared error against both labels is computed (φ's wrapped) before
anything is stored, and the diagonal must be the smaller of its row; a swap fails
the run, rather than storing and serving the two under the wrong labels.

#### Measured on real data

The four seed-1 aggregates in `ingest/` (electron 99,751 events, muon 99,417,
pion 99,687, proton 99,089) were ingested through the drop folder (see [Drop
folder](#drop-folder-automatic-ingest)), analysed through the application's own
queue at analysis version 3 (the stored version-2 analyses were queued again,
"analysis version 2 against 3"), and every XGBoost-related route was then called
once per task and aggregate: 48 requests, all answered 200
(`data/dev/r8/r5_xgboost_v3.json`, `facts` and `runs`). These replace the figures
of an earlier measurement (`data/dev/single/r5_xgboost.json`), which was taken on
an older electron experiment.

| | Electron | Muon | Pion | Proton |
|---|---|---|---|---|
| Analysis time (18 steps, one worker) | 15.9 s | 9.0 s | 9.8 s | 9.5 s |

All four queued together finished in 44.5 s. The largest response of the 48 was
25,907 B (the prediction density of the proton's φ output); the XGBoost views
were 5,525 to 21,456 B (the angle importance the largest), E2 11,565 to 18,223 B
and the prediction densities 23,804 to 25,907 B, each answered in at most
122.8 ms (E2's angle series), all well under the 100 KB contract.

**The split check** (validation/training MSE at `random_state` 42, against the
largest of the 99 other seeds and the seed that gave it; headroom is their ratio,
to be read against the margin):

| Species | Momentum (margin 1.05) | Headroom | Angle (margin 1.6) | Headroom |
|---|---|---|---|---|
| electron | 1.497 vs 1.068 (seed 71) | 1.402 | 17.87 vs 5.158 (seed 27) | 3.465 |
| muon | 1.106 vs 1.018 (seed 27) | 1.087 | 33.39 vs 2.781 (seed 9) | 12.01 |
| pion | 1.277 vs 1.056 (seed 62) | 1.210 | 6.450 vs 1.709 (seed 75) | 3.775 |
| proton | 1.262 vs 1.078 (seed 87) | 1.170 | 3.303 vs 1.526 (seed 51) | 2.165 |

Every shipped model passes; the least margin is the muon momentum model, 1.087
against 1.05.

**E3, the 99 : 1 sample** (class 1 is 20 rows for every species and was recalled
in full; class 0 is 1,980 rows, 1,932 for the pion and 1,841 for the proton, whose
pools were shorter):

| | Accuracy | Recall, class 0 | Precision, class 1 | Balanced accuracy |
|---|---|---|---|---|
| electron | 0.8815 | 0.8803 | 0.0778 | 0.9402 |
| muon | 0.4265 | 0.4207 | 0.0171 | 0.7104 |
| pion | 0.7065 | 0.7034 | 0.0337 | 0.8517 |
| proton | 0.7829 | 0.7806 | 0.0472 | 0.8903 |

For the electron (20 of 20 and 1,743 of 1,980 correct) the balanced accuracy is
0.9402 with a MOVER interval of [0.8592, 0.9469]; the bootstrap interval it
replaced was [0.933, 0.947], which discarded the uncertainty of the 20-row class
that was classified perfectly. Precision of class 1 is low for every species (0.017 to 0.078) although its recall is 1: at 99 : 1 even the electron's 237 false positives (of 1,980 class-0 rows) swamp its 20 true ones, which is why the card draws the per-class rates and keeps the weighted metrics for parity only.

**E4, fidelity per output** (R² of the surrogate against the booster; MAE in the
output's unit; φ is judged on its **circular** R², beside which the linear R² is
kept for parity). The electron angle surrogate is why the warning is judged per
output:

| | Momentum R² (MAE, GeV) | φ circular R² (wrapped MAE, rad) | φ linear R² (parity) | θ R² | sklearn's average |
|---|---|---|---|---|---|
| electron | 0.859 (1.595) | 0.966 (0.210) | 0.978 | 0.0039 | 0.491 |
| muon | 0.462 (1.323) | 0.973 (0.197) | 0.981 | 0.0002 | 0.491 |
| pion | 0.664 (2.427) | 0.956 (0.236) | 0.965 | 0.0505 | 0.508 |
| proton | 0.784 (1.924) | 0.954 (0.231) | 0.963 | 0.0171 | 0.490 |

Every angle surrogate describes φ (circular R² 0.954 to 0.973, linear 0.963 to
0.981) and says almost nothing about θ (0.0002 to 0.05), yet sklearn's average
sits at 0.490 to 0.508, straddling the 0.5 threshold: judged on the average the
pion surrogate would pass and the other three fail, by chance, and none would be
told which output is the problem. Judged per output, on φ's circular R² and θ's
R², θ is flagged for all four and φ for none. The muon momentum surrogate (R²
0.462) is flagged too, the only momentum surrogate under 0.5. For the electron
angle model the root node's linear φ mean is −0.002 but its R̄ is 0.003, so it has
no direction; the leaves have R̄ 0.94 to 0.98.

**φ residuals are circular, and the numbers show it.** The electron φ residual has
an arithmetic mean of −0.020 mrad with a moment SD of 67.1 mrad, whereas its
circular mean is +0.079 mrad, R̄ 0.99853 and circular SD 54.3 mrad.

**What the other cards read** (E1 means over the five folds, R² for the momentum
task / for the angle parity average): electron 0.955 / 0.998, muon 0.254 / 0.998,
pion 0.856 / 0.990, proton 0.875 / 0.989. E5's largest gain: the electron
momentum booster puts 58.0% of its average split gain on `num_hits` (then `mean_r`
6.95% and `weighted_r_mean` 5.28%) and the muon's puts 22.0% on `max_r`; the angle models'
largest are `avg_phi` for the electron (61.0%) and muon (80.6%) and `centroid_y`
for the pion (70.2%) and proton (65.9%).

---

## The Methodology page

*Methodology* at `/methodology` is the third page: one journal-style article on
how every panel of the other two is computed and drawn. It covers the reference
frames and their SE(3) motions, the splats and display kernels, the attribution
channels and why they are conserved, the estimators and their low-N gates, and
an audit of every visual encoding on both pages. It closes with the engineering
trade-offs. It is written by Martin Tibor Sándor and Róbert Lakatos (University
of Debrecen). Its provenance line names the running service's version and static
build.

**The article follows the code.** Its numbers are never typed: each comes from
`static/js/methodology/constants.js`, whose every entry names its source in the
code, and `tests/test_methodology_constants.py` fails when an article number and
the code disagree. Appendix B lists them all, with their sources. A measured
figure — an R̄ on the production file, a comb lag-1 on a slice — is cited with
its dataset, never presented as a constant. The Results section audits
encodings; it reports no dataset's findings.

**Equations** are native MathML, compiled in the browser by `static/js/math.js`
from a closed LaTeX subset: no vendored library, font or CDN. Each display
equation is numbered. Its number is a link to it, and clicking the equation (or
its TeX button) shows its LaTeX source with a Copy button. The figures of the
colour section are computed from `palette.js` and `scale.js`, the same code that
paints the panels.

**The view travels with the reader.** The page reads the hash and never writes a
view key. Its own place in the article is one key, `at`
(`#table_name=…&frame=canonical&at=eq-dframe-rotation`), which the tabs and
every link to the other pages drop.

**Badges link back to the dashboard.** An *Open in Physics →* or *Open in
Models →* badge opens the panel that demonstrates a section, with the reader's
experiment and filters, and with the frame or channel the section is about when
it names one. On arrival (`?panel=<card>&from=<anchor>&from_sec=<section>`, read
once and removed from the address bar) the page scrolls to the card and opens
its Details drawer. The drawer then starts with *↩ Continue reading §n in the
Methodology*, which returns to the badge's place in the article with whatever
view is on screen by then. A card the experiment does not serve says so on the
banner instead, and so does one the view on screen hides. When a link carries
no view state, the badges open the view a cold boot of the target page would,
saved defaults included. A Physics badge clears `psub`, `event` and `compare`, so it opens Entire selection
with its panels showing, unless the section is about them.

The outline sits in the sidebar's track and collapses with the header's toggle,
under a key of its own, so folding it does not fold the configuration sidebar of
the other pages; on a phone-width screen it starts folded and opens above the
article. The page prints as an article: white paper, dark ink, no chrome, every
table and equation inside the A4 text block.

**Every drawer links to the article.** On the Physics and Models pages,
every Details drawer opens with one line, *How it is drawn: Methodology §n …*,
linking to the section that explains its panel: the Results subsection that
audits it, at its badge row. The link carries the reader's view, as a badge
does. A panel opened from a badge also shows the return link; when both lead
to the same place, only the return link is shown. The dashboard pages do not
load the article, so the map is data (`static/js/article_sections.js`), and
`tests/test_article_sections.py` derives it from the article and fails when
the two drift, printing the entries to paste.

**Export.** The header's *Export* button downloads
`calosrv-methodology-<date>.zip`, built in the browser from the same content
modules; nothing goes to the service:

| File | What it is |
|---|---|
| `methodology.tex` | the article as one pdfLaTeX document: the page's sections, numbering, equations (the same TeX), tables, figures, cross-references and citations; ASCII only, every character the content uses mapped to LaTeX |
| `references.bib` | the cited references, in order of first citation, written from the structured `bib` fields of `content/references.js` (held to the printed text by `tests/test_methodology_references.py`) |
| `figures/<id>.svg`, `figures/<id>.png` | every figure drawn for paper (`exhibits.js` medium `'paper'`), as SVG and as a 300 dpi PNG with its density recorded |

Build it with `latexmk -pdf methodology` (or pdflatex, bibtex, then pdflatex
until the log stops asking to rerun: three times for the current article, whose
page references settle on the third); it needs only standard TeX Live packages. The paper figures are not
the page's: they are drawn for the 160 mm LaTeX text width and included there
at 100%, so no type is below 9 pt, in the print ink of `export/tokens.js`, and
nothing has a dark ground. Figures 1 and 2 show contrast against the screen
card `#1c2128`, so on paper the card is a white framed panel and the labels
say the numbers are measured against it, with a key swatch of its colour.
`tests/test_js_latex.py` compiles the article with pdflatex and bibtex, and
the browser test compiles the zip the button downloads.

**Editing the article.** The content is plain data in
`static/js/methodology/content/`, one module per part; the content model and the
rules (ids, the TeX subset, notation, vocabulary) are documented in the modules
and checked by `tests/test_js_methodology.py`.

## API

All endpoints return pre-aggregated payloads; none returns a raw hit array.

Every data route takes `table_name` and the kinematic selection
(`e1_min`, `e1_max`, `e2_min`, `e2_max`, `d_min`, `d_max`,
`include_undefined_d`), chained with AND. A single-shower experiment has one
axis, `e1`, the shower's own momentum: a bound on `e2` or `d`, or
`include_undefined_d`, is a 422 naming the field, never ignored. The data routes
are gated by what the experiment can serve: a view its kind, its lattice or its
derived tables cannot serve is refused with a **422**
`/problems/unsupported-capability`, whose body carries `field`, `capability` (the
gate, which is the card id), `kind`, `reason` (the sentence the interface shows
on the card) and `table_name` (`tests/contracts/capability_problem.json`).
Parameters and payload fields below are the ones the checked-in contracts in
`tests/contracts/` pin.

| Endpoint | Purpose |
|---|---|
| `GET /`, `GET /models` | The two pages, Physics and Models. Both stamp their asset URLs and are served `no-cache` (see [Static assets and caching](#static-assets-and-caching)). |
| `GET /api/experiments` | Registered tables, row/event counts, kinematic bounds, the frames/coordinate systems/models/channels each serves (always present, possibly empty), `schema`, archive, the `capabilities` block ([below](#the-capability-block)), compute allocation, and the cold-boot `defaults`. Each distinct detector lattice is sent once, in a top-level `lattices` map keyed by the id each experiment's `lattice.id` names; the catalogue measured 26,582 B on the three-experiment development database. A failed experiment carries its `error`. |
| `DELETE /api/experiments/{table_name}` | Drop an experiment, its tables and its archive. |
| `GET /api/admin/config` | The default view: every value with its source, the saved and environment layers, the options each experiment offers, the drop folder's last scan. |
| `POST /api/admin/config` | Save any subset of the six defaults; `null` clears one. A 422 names the field for an unknown value, experiment or capability. |
| `POST /api/admin/auto-ingest/scan` | Scan the drop folder now. A 409 when it is off. |
| `POST /api/upload` | Streamed multipart ingest of a CSV or Parquet file of any of the three schemas. `force_reingest=true` replaces an existing experiment, which is a 409 without it. A file of no accepted schema is a synchronous **400** carrying `expected` and `found` ([Through the browser](#through-the-browser)). Returns a job id. |
| `POST /api/ingest-local` | Ingest a CSV or Parquet file, or a dataset folder, already under the mounted root, by path, with the same fields and the same 400 (a folder's every listed part is checked against its footer before a job is queued, and takes `event_offset` 0 only). A source inside the drop folder is read in place. A **507** carries the free-space sentence. |
| `GET /api/local-files` | The CSV and Parquet files under that root, and its dataset folders: a folder is one entry (`format` `dataset`, `relative` ending in `/`, `parts`, and `size_bytes`, its listed parts' size). |
| `GET /api/upload/{job_id}`, `GET /api/upload` | Ingest progress and result of one job, and the recent jobs. A job carries its live stage: `stage`, `stage_detail` (for a dataset folder "part k of n"), `stage_elapsed_s` and `elapsed_s`. |
| `GET /api/upload-info` | Upload limits and the disk headroom per format, and the accepted schemas: `schemas` (each with `name`, `version`, `kind`, `label`, `summary`, `n_columns`, `columns`, `note`; both `hits_all_models` v1, 99 columns, and v2, 69, are listed) and `accepted`, the one-sentence list. `schema` still describes `hits_all_models` v1 alone. The per-format disk factors (`headroom_factors`, `local_headroom_factors`) are the worst case of the [free-space check](#free-space-check-before-an-ingest). |
| `GET /api/admin/experiments` | **Read-only.** Source files: `roots` (`drop_folder`, `local`, `settle_s`), `experiments[]` in the order of `GET /api/experiments` (each with `status`, `error`, `source` (its `state`, `origin`, `basis`, `detail`, recorded and current size and time, `settling`), `actions` (`reingest`, `retry` and `rebuild`, each `{available, reason}`), `reference` (`{parts, state, detail}` for parts read in place, else null), `source.dataset` (a folder's `parts`, `bytes`, `present`, `incomplete`) and `job`, its newest ingest job or null), `states` and `origins`. Queues nothing. |
| `POST /api/admin/experiments/{table_name}/reingest` | Re-ingest a changed source file atomically, or retry a failed experiment, on the ingest worker. Optional body `{"force": false}`; `true` lifts only the "unchanged" reason. **202** `{action: "reingest"\|"retry", job, poll}`; **404** unknown experiment; **409** a job is active, or the experiment is still ingesting; **422** the action is unavailable (`reason`); **400** the file is not an accepted schema, or not the experiment's; **507** too little disk for both copies (it points to Upload → Replace). Every check runs before a job is queued. |
| `GET /api/admin/ingest-logs`, `GET /api/admin/ingest-logs/{job_id}` | **Read-only.** The ingest logs on disk, newest first (`table_name=` narrows to one experiment; the list is read from `data/ingest-logs/`, so it holds a table whose first ingest failed), each with its `job_id`, `table_name`, `mode`, `status`, times, `url` and `json_url`; and one job's `.log` as an attachment (`?format=json` its summary: stages with wall times, peak RSS and spill, free disk, DuckDB file and WAL bytes, counts, warnings, traceback). A job id is only the 16 hex digits the job store makes; anything that names no log is a 404 ([Ingest logs](#ingest-logs-and-telemetry)). |
| `POST /api/admin/experiments/{table_name}/rebuild` | Rebuild an experiment's derived tables from its archive, atomically, on the ingest worker ([Rebuilding derived tables](#rebuilding-derived-tables)). 202 with `{job, poll}`; 404, 409 (also for a broken reference) or 400 as described there. |
| `GET /api/projections` | The three spatial panels as quantised rasters, every response budgeted whole under 100 KB. `coord_system=lab\|trans\|local`, `frame=lab\|canonical` (canonical needs `coord_system=lab`), `model=segmentation\|energy\|angle`, `channel=density\|gradcam\|gradcam_energy\|shapcam\|shapcam_energy` (`mode` is a deprecated alias), `display=native\|continuous`, `rho_norm=selection\|dataset` in the co-registered frames, `anchor=backprojected\|p0` with `frame=canonical` (the D-frame's entry anchor), `coordinates=file\|computed` with `coord_system=trans\|local` (the file's own per-shower columns, or the SE(3) motions applied to the lattice inside the scan; the residual between the two is reported either way). The `local` frame's response carries `frame.negative_w`, the negative-depth block of the statistics card (`available`, `splits`, `affected`, `summary`); the lab payload is unchanged and has no `frame` key. The D-frame (`frame=canonical`) is a 422 on a single-shower experiment, and the whole route on the events-only kind. Its `frame` block carries `ill_conditioned_share` and `ill_conditioned_majority` (share above 0.5), and every `frame.fit.<panel>.<row\|col>` carries `cap`: null except on the entry panel's x′ columns and the X′Z′ panel's x′ rows, where it states the x′ window cap at the drawn field and the drawn bins left beyond it ([The x′ cap](#separation-aligned-d-frame-the-translated-view-api-canonical)). Unknown values return 422 naming the field. `depth_groups=<13 positive counts joined by '.'>`, summing to the lattice's layer count, pools the YZ and XZ depth axes into the Longitudinal Channels in the Absolute frame, the D-frame and `coord_system=trans` (a 422 naming `depth_groups` otherwise, and always with `coord_system=local`; [Longitudinal Channels](#longitudinal-channels-and-the-z-depth-label)). Every response carries `depth_layers`: the depth axis's numbering (`detector`, `relative` or `none`), its layer count and stored edges, `display_offset_mm` (3649, the Absolute frame only), the selection's per-layer energy and attention, summed over every selected hit (`profile`; marked inexact under the drag-preview sample), the `reach` of relative layers, and, when pooled, the partition's echo (`groups`). The per-layer arrays (`profile.energy_gev`, `profile.attention.*`) travel at 4 significant figures and the edges at 0.001 mm; the scalar totals keep full precision. When the body would pass the 100 KB contract the block is trimmed first: it keeps every scalar, `edges_mm` and `groups`, and becomes `profile: null, reach: null, trimmed: true` with a `trim_note` the drawers quote. **Payload compaction** (so the 900-view matrix stays under the guard, see [Performance](#performance)): `topk[].value` travels at 7 significant figures, rounded toward zero (the float32 source's precision, so a shipped value never exceeds the cell's own and the brightest value never passes the panel's peak); `meta.stagger` is sent **in the Absolute frame only**, the co-registered frames' comb being `frame.comb` (`measured_on` unchanged); and the per-shower frames' `frame.coordinates.note` is no longer copied into `meta.notices`, the client putting it back in the same position (`frame_views.js` `frameNotices`). Together they save 1.6–3.05 KB a response. |
| `GET /api/event` | The Event viewer's Event Inspector: one shower (`shower=a\|b`) of one event (`event_number`) as nine quantised rasters — original, translated-only and local frames by X–Y, X–Z, Y–Z — with the marks (incident direction, first-layer plane, origin) as 3-D lines and points, the principal-axis tilt, one shared ramp, one window, under the same filters and the 100 KB contract. Each raster frame carries `layer_planes`: the detector layer planes' unit normal in that frame's axes (tilted by the shower's R(θ, φ) in Local), their seams, the shower's energy per layer, the panels where a plane has a line image (u–w only in Local), the tilt, the start layer and the reach. The per-layer energies (`layer_planes.energy_gev`) travel at 4 significant figures and the edges at 0.001 mm; when the body would pass the 100 KB contract a frame's block is trimmed first, to `energy_gev: null, trimmed: true` with a `trim_note` the drawers quote. `coordinates=file\|computed` as above. A 404 names an event the experiment does not hold or a shower with no cell. `format=voxels` is the Models page's 3-D event view instead: the event as cubes in one frame, gate `vox-event`, a body under the same 100 KB contract measured as served. `frame=lab\|trans\|local\|canonical` (default `local`; `canonical` needs two showers), `channel=energy\|gradcam\|shapcam\|segerr\|species` (`gradcam`, `shapcam` and `segerr` need the networks' columns, `species` the single-shower species columns), `model`, `cap` (an integer 100–15,000, default 6,000, read only for the cubes), and `shower=a\|b\|both` (`both` only in the Absolute frame and the D-frame; a single-shower experiment has only `a`). A raster request is never refused over any of these ([The 3-D views](#the-3-d-views)). The voxel body carries `voxels.depth_profile`: per bin of its own depth axis, the energy of every cell or voxel in the window before the cap, the channel's energy-weighted attention (Shap-CAM split by sign), the energy off the axis and the total, the exact sums the slice mode quotes. `window=shared\|per_axis` is the window rule, read by both formats and a 422 naming `window` for any other value: `shared` (the raster's default, and the only rule of the Event Inspector) is one half-width for every axis of every panel, so the body is byte for byte what it was; `per_axis` (the cubes' default, and what the Models page asks for on both its requests) is one half-width per axis of each frame and adds `window.mode`, `window.half_mm_axes` (`lab\|trans\|local`, each `{x, y, z}`) and `frames.<f>.half_mm_axes`, `window.half_mm` then being the largest. Either way the body carries `window.percentiles` (0.1 and 99.9, energy-weighted), `window.rule` naming every half-width and the cells left outside, and each frame's `outside_window` (cells and energy not drawn). The voxel response echoes the rule in `meta.notes.window`. Both formats carry `event.candidates` (the [particle filter](#the-particle-filter)'s pool as seen from this event): `particle` (the echo), `in_pool`, `index` (0-based in event-number order, null outside the pool), `n_events`, `matched` (the keys of its matching showers) and `prev_matched` / `next_matched`. `event.prev` and `event.next` walk the pool, skipping events the frame gate refuses, while `event.in_selection` keeps its meaning (the selection alone). **`basis=selection\|experiment`** (default `selection`, byte for byte today's body; the same parameter on the pick and the candidates route) chooses what the pool is drawn from: the selection ∧ frame gate ∧ particle filter, or, under `experiment`, every event of the experiment ∧ frame gate ∧ particle filter, which is what both pages request. Under `experiment` `event.candidates` carries `"basis": "experiment"`, `event.in_selection` is true for every event, `prev` / `next` walk the pool, and the geometry (frames, voxels, window, scale, layer planes) equals the `selection` basis's. Any other value is a 422 naming `basis`, and with `experiment` any of `e1_min`, `e1_max`, `e2_min`, `e2_max`, `d_min`, `d_max` or `include_undefined_d=true` is a 422 naming that field ("… does not apply with basis=experiment: the event pickers draw from the whole experiment, narrowed by the particle filter alone."), since a silently ignored cut is a selection the reader believes was made. Both formats take `particle_p_min`, `particle_p_max` (GeV) and `particle_theta_min`, `particle_theta_max` (degrees), all optional; the event block is part of the body the 100 KB budget measures. |
| `GET /api/event/pick` | The reference notebook's event selection rule on the current filters (or, under `basis=experiment`, on the whole experiment): events with more hits than the pool's (the candidates') mean, the `pool_size` (20) with the largest incident angle, one drawn with `seed` (42). Returns the event, the pool and the rule in words. `rule=tilted` (the default, and the only one a request naming none gets, byte for byte as before) or `densest`: the event with the most cells, ties to the lowest event number, which the 3-D event view opens on; or `rule=uniform`, "Pick for me": the pool's event numbers sorted ascending, a `numpy.random.default_rng(seed)` permutation, and draw `draw` (default 0, ≥ 0, read by `uniform` only) shows entry `draw mod N` + 1, returning `event_number`, `n_events`, `seed`, `draw`, `entry`, `rule` and `matched`. Under `basis=experiment` the body also carries `"basis": "experiment"` and always `rule_id`, `seed_used`, `matched` and `particle`, and the empty-pool 404 speaks of the experiment ("The experiment holds no event with a defined separation to pick from."). The pool is the selection (or, under `basis=experiment`, the whole experiment) narrowed by the optional `particle_p_min`, `particle_p_max` (GeV) and `particle_theta_min`, `particle_theta_max` (degrees); every rule draws from it and returns `matched` and the `particle` echo. A bound with no rule is answered as `tilted`, and with no rule and no bound the body is the one it always was. An empty pool is a 404 whose detail names the interval. Bounds are validated (non-negative p, θ from 0° to 180°, a minimum above its maximum is a 422 naming `particle_p` or `particle_theta`). |
| `GET /api/event/candidates` | The particle filter's counts and slider domains, never reading a hit: `candidates` (`particle`, `n_selection`, `n_unplaceable`, `n_events`, `n_showers`, `by_shower`, `n_both` (null on single-shower data), `showers`), `bounds` (the dataset's p in GeV and θ in degrees over the events the frame gate admits, for the slider domains) and, with `event_number`, `event`: its `in_selection`, `in_pool`, `index`, `n_events`, `prev`, `next` and the three `matched` lists (else null). Same filters, `basis` (under `experiment`, `candidates.basis` is `"experiment"`, `n_selection` is the experiment's event count and `n_unplaceable` its events the frame gate refuses) and `particle_*` parameters as the pick, with the same 422s; gate `event-inspector`. It answers 200 with N = 0; an `event_number` the experiment lacks is a 404. |
| `GET /api/window-axis` | The windowed ensemble axis of an absolute-frame depth panel: `panel=yz\|xz`, `t_min`, `t_max` (the displayed transverse window, mm) under the same filters. Per shower the mean trajectory of the events whose entry point lies in the window, the exact dispersion band and the 95 % t-envelope at nine depth stations, the lean / fan gate, the azimuth resultant and its Rayleigh p, and the notes the drawer prints. |
| `GET /api/energy-distribution` | Per-slice Gaussian fits, histograms and benchmarks. `slice_by=d` (the default on two-shower data) slices by the A–B separation, with `d_edges`, from the `coord_system`'s segmentation network (`meta.network`). `slice_by=momentum` (the only slicing of a single-shower experiment, and the B3 card's) places each shower by its own incident momentum: `p_slices=notebook` (default: windows 1, 2, 5, 10, 15 and 19 GeV), `bins` (the producer's 1 GeV bins) or comma-separated window centres in GeV; `p_half_width` (0.5 GeV, up to 10, refused with `bins`); `series=truth\|model\|all` on two-shower data (the deposit split by the true segmentation fraction, the network's, or both). Each slice carries its own axis (`slice_axes`). A parameter of the other slicing is a 422 naming it. **Two-shower `p_slices=bins` with `series=all` is refused (422 on `series`)**: 80 fitted series measured 148,703 B on the synthetic two-shower fixture and about 167 KB on a constructed production-sized sample, over the 100 KB contract at the coarsest rendering the guard reaches; truth or model alone fits, and the notebook windows with `series=all` still serve. More than 40 fitted series (slices × series) on two-shower data is a 422 on `p_slices`. The default `slice_by=d` payload is byte-identical to the one before momentum slicing (pinned by `tests/golden/energy_default.json`). |
| `GET /api/profiles` | C7, the longitudinal and radial profile cards. `shower=a\|b\|both`, `depth=w\|native`, `notebook=false\|true` (the notebook convention is defined along w: a 422 with `depth=native`). Per-bin sums come from `profiles_` and `layers_`, so the response is about 15 KB on every selection. `depth_layers` gives the reach of relative layers for `depth=native` and says that w has no layer grid. A stale experiment is refused with the rebuild it needs. |
| `GET /api/response` | The sampling-fraction cards B1 and B2 and the resolution σ/μ. `parts=b1,b2,resolution` (default all three; a part not asked for is `null`), `shower=a\|b\|both`, `clip_low` and `clip_high` (the percentiles of B1's displayed axis, which is zero-based, so they are reported, not applied), `bins` (8–500, B1's histogram, default adapted to the smallest drawn series). Also `calibration` and `n_events`. Every kind answers, the aggregate from its event table. The body is measured as served: while it is over 100 KB the numbers are written at fewer significant figures and B1's histogram coarsened, and the step is disclosed; no statistic changes. |
| `GET /api/resolution-scaling` | The Models page's energy-resolution card ([The energy-resolution card](#the-energy-resolution-card)). `estimator=median\|robust\|sample` (default `median`, a 422 naming `estimator` otherwise; one estimator per response, so the body stays under 100 KB: the largest stored body is 82,002 B under median, on the muon two-shower file, Local frame, measured 2026-11-15 at fa85fe8 after the noise fit's band fields and the second scale left the wire; it was 84,202 B at a55f1ea and 96,519 B before the unread text left the wire on 2026-11-13). Per series - the detector's calibrated deposit, the energy network of `coord_system` on two-shower data, or the XGBoost momentum hold-out on a paired aggregate - and per 1 GeV momentum window: the active estimator's value of the per-event ratio E_est/p in percent (median \|rel. err.\|, robust σ/E or sample σ/E), its interval, its bootstrap SE and κ (`se`, `se_rel`, information; under `sample` the delta-method SE), the series' pooled fit-weight scale `weight_scale` (`c`, `n_windows`, `rule`; null under `sample`; the noise fit weights its windows of 1–4 GeV by the same `c`), the two other estimators as `alt` (the tail share from N = 300), the median response and ⟨1/√p⟩. The weighted fits a/√E + b and a₀/√E, with the quadrature form tabled (no band on the wire), through the three nominal anchors and through every window from 4 GeV, each with χ², its p-value, the PDG scale factor and, for these two, its 95 % band at 21 points; and the constrained noise fit a/√E ⊕ b ⊕ c/E (`fits[mode].noise`, compact: `params` with its squares, SEs and correlations, no `params.free`, no `band_quantile`, no curve and no band points; `noise_reason` when absent; `noise_min_gev` = 1 in `gates` and `axis.energy`) through every window from 1 GeV or the anchors plus the low anchor (`low_anchor` null when there is none); the E view draws no band round it. No fit carries a prose note on the wire; the axes (the reversed 1/√E, the exact energy relabelling, the zero-based y); the off-axis windows below 4 GeV. For the card's E view, in the same body: `axis.y_model` and `axis.energy.y_model` (the error-scale range over the model series alone, with `series` and `note`, used while the card's Deposit toggle hides the deposit; `null` with no model series), and `axis.energy` (E from 0 to 80 GeV, the server's axis end, which the card's E max slider crops; its own zero-based error-scale range from the windows of N ≥ 20 from 2 GeV alone, no fit setting it, and its sentences), and each mode's `span_gev`. `coord_system=lab\|trans\|local` (default `lab`, a 422 naming it otherwise; it applies to two-shower networks only, and `meta.notes` says so). Gate `res-scaling`, open on every kind. It reads the event table and the XGBoost predictions, never a hit. The body is measured under 100 KB, stepping down significant figures and then band points, with a sentence. |
| `GET /api/distributions` | C4. `quantity=u\|v\|w\|energy\|theta\|phi\|p` (default `theta`), `weighting=shower\|hit` (theta, phi and p only: the hit quantities are counted per hit, and `weighting=shower` with them is a 422), `shower`, `clip_low`, `clip_high`, `preview`. One series per 1 GeV momentum bin (up to 20) on shared display bins, exact counts. u, v, w and energy need hits (a 422 on the events-only kind). The display bins coarsen 2× then 4× if a response would reach 100 KB, and say so. |
| `GET /api/correlations` | C8. `coord_system=local\|trans\|lab` (default `local`), `shower`, `energy_scale=linear\|log10`, `preview`. The Pearson matrix of seven variables with event-grouped jackknife intervals, `mardia`, `groups`, `dof` and the method named in the payload. |
| `GET /api/statistics` | C1 and C9. `coord_system=local\|trans\|lab` (default `local`; the absolute frame adds the `z − 3649 mm` row), `shower`, `preview`. `describe` (unweighted and energy-weighted), `n_events` and `negative_w` (a stale experiment gets `available: false` with the reason). |
| `GET /api/model-performance` | `cards[]` of the network `model` (`segmentation` default, `energy`, `angle`) in `coord_system`, each with SE and a named 95% interval, and the per-slice breakdown. `slice_by=d` (default; `d_edges`) gives the separation slices; `slice_by=momentum_bin` adds `by_momentum_bin`, the Models page's E2: per shower, in its own producer momentum bin, for every network frame the experiment offers (RMSE, MAE, median relative error, bias; the angle task adds the median absolute error), and is a 422 on `slice_by` for `segmentation`. An experiment without networks is refused, **except** an aggregate whose XGBoost analysis is done: `slice_by=momentum_bin` with `model=energy\|angle` answers the shipped regressor's 20% validation split as one series (code `xgb`, `cards: []`, `run`, `split`), the angle task adding φ as its own quantity group; any other request on an aggregate is a 422 naming the field ([E2](#network-performance-by-momentum-bin-e2)). |
| `GET /api/prediction-density` | The Models page's prediction-against-truth and residual cards. `model=energy\|angle` (default `energy`; `segmentation` is a 422), `coord_system=lab\|trans\|local` (the network's input frame; unused by an aggregate), `bins` (16–128, default 64; stepped down with a notice when the body would reach 100 KB), `label=theta\|phi` (the XGBoost angle regressor's output, θ by default; the networks predict θ only, so `phi` is a 422 on two-shower data). Per shower (A and B kept apart), a count density on dataset-wide axes, the identity line, and the residual block on the energy panel's ladder; `residual.statistics` is `linear` or `circular` (φ). On an aggregate with its analysis done: the hold-out rows within the selection, one shower, `source` `xgb` ([Prediction](#prediction-against-truth-and-residuals)). |
| `GET /api/features` | The feature explorer, one cached per-event bundle. `view=catalog\|describe\|corr\|hist\|hist2d` (default `catalog`: the features, flags, class sizes and which views the experiment serves), `coord_system=lab\|trans\|local` (default `lab`), `shower=a\|b` (default `a`; `b` is refused where there is one shower), `classes=windows\|bins\|label`, `class_index` (`corr`: a class index or `pooled`, the default; required with `classes=bins`), `feature` (`hist` and `hist2d`, an id from the catalog), `scale=auto\|linear\|log`, `y_scale=auto\|linear\|log` (`hist2d`), `exclude_eps` (leave out events whose value involves core.py's 10⁻⁶ mm floor; default true for `corr`, false elsewhere). Each view is its card's capability gate (`feat-table`, `feat-corr`, `feat-hist`, `feat-hist2d`); a body that could reach 100 KB sheds resolution in stated steps and says which, and `meta.budget` gives its measured size ([The feature explorer](#the-feature-explorer)). |
| `GET /api/primaries` | C11, single-shower hit experiments only (a 422 on any other kind): per 1 GeV bin, the events with no primary-tagged hit row, with their 95% Wilson interval, the whole selection's fraction, and the exact count of primary-tagged rows per event. Filters only. |
| `GET /api/selection-cells` | The Models page's 3-D event card in the Absolute frame, by default: the selection's detector cells, every hit of both showers summed per cell in one exact scan of the projection table, in the body of `/api/event?format=voxels&frame=lab&shower=both` with a `selection` block (`n_events`, `n_hits`, `n_cells`, `quantity`, `aggregation`) where `event` would be, so the one decoder reads both. `channel=energy\|gradcam\|shapcam`: energy as the mean GeV/mm³ per selected event in each cell (`scale.unit` `GeV/mm^3/event`; every energy in the body is a mean per selected event), Grad-CAM and Shap-CAM as the energy-weighted mean over the selection's hits in the cell (Page 1's aggregation); `segerr` and `species` are per-event quantities, a 422 naming `channel`. `model` (the CAM channels), `cap` (100–15,000, default 15,000; lowered with a sentence when the body would pass 100 KB), `window=per_axis\|shared` as `/api/event`. Gate `vox-event` (and `vox-attention` for the CAM channels); an empty selection is a 404. The per-cell sums are cached per experiment, filters, channel and model (the `selection_cells` cache), so a window or cap change does not scan; the body carries `depth_profile` for the slice mode. Measured: 22.7 KB on the demonstration file, 15.3 KB on the single-shower hits ([The 3-D views](#the-3-d-views)). |
| `GET /api/voxels` | The ensemble 3-D cloud of a co-registered frame: 40 mm voxels, floored at 10⁻³ of the raw peak, capped by energy, layer-run packed under the 100 KB contract. `frame=local\|canonical` (default `local`; `trans` is refused; `canonical` needs two showers), `channel=density\|gradcam_energy\|shapcam_energy` (the attention channels need the networks), `model` (the network whose CAM an attention channel reads), `anchor` (`frame=canonical`) and `coordinates` (`frame=local`) as `/api/projections`, `cap` (1,000–15,000, default 15,000; lowered, with a sentence, when the body would pass 100 KB), `preview`. Needs the frame extents (`vox-ensemble`). The body carries `depth_profile`, the per-layer sums of every inside voxel, for the slice mode ([The 3-D views](#the-3-d-views)). |
| `GET /api/xgboost` | The XGBoost views, read from the stored analysis; dataset-wide (`filtered: false`), the selection's parameters being accepted and not applied. `view` (required) `cv\|binary\|surrogate\|importance` (E1, E3, E4, E5), `task=momentum\|angle` (default `momentum`; `view=binary` with `angle` is a 422). Every payload carries a `run` block (species, seed, model file, sha256, the split check) and warns when the split was not reproduced. Refused (422, capability `xgboost`) with the analysis's own sentence while the analysis is queued, running, failed or stale, and for an experiment that pairs with no models ([The XGBoost cards](#the-xgboost-cards)). |
| `GET /api/admin/model-runs` | **Read-only.** The models folder's scan (`models`: its files and the rejected ones with reasons), and, in `runs[]`, one flat entry per aggregate experiment: its pairing (`paired`, `species`, `seed`, `models`, `reason`), `status`, `step`, `steps`, `step_label`, `progress`, `duration_s`, `timings` and the stored runs, one per task (`analysis_version`, `split`: `reproduced`, `ratio_42`, `max_others`, `seed_of_max`, `n_others`, `margin`). It re-pairs and compares the cheap part of the stamp, may report an analysis `stale`, and queues nothing. |
| `POST /api/admin/model-runs/scan` | Rescan models: re-pair, compare the whole stamp (the values included) and queue every missing or stale analysis; answers with the list the `GET` reads. Idempotent. |
| `POST /api/admin/model-runs/{table_name}/analyse` | Re-analyse: queue one experiment's analysis even when current. 202 with `{run, poll}`; 404 for an unregistered experiment, 422 (with the pairing's reason) for one that does not pair or is not ready, 409 while an analysis of it is queued or running. |
| `GET /api/health`, `GET /api/health/db` | Liveness with the resolved memory and thread allocation; database readiness. |

The routes of the Models page are the `slice_by=momentum_bin` mode of
`/api/model-performance`, `/api/prediction-density`, `/api/features`,
`/api/primaries`, `/api/resolution-scaling`, `/api/voxels`, `/api/event?format=voxels` with the `densest`
rule of `/api/event/pick` (and its `uniform` and `tilted` rules, and `/api/event/candidates`), `/api/xgboost` and the model-run admin routes; each
row above links to the card it serves, and [The Models page](#the-models-page)
documents what they draw and the rule behind every mark.

Interactive documentation at <http://localhost:8000/docs> (the port is `HOST_PORT`).

#### The capability block

`GET /api/experiments` publishes, in `experiments[].capabilities`, everything the
interface needs to decide what to show, built by `query/capabilities.py` and
always present (`tests/contracts/experiments.json`):

- `kind`, `kind_label`, `n_showers`, `showers`, `has_hits`, `has_lattice`,
  `has_frame_bounds`;
- `networks` (the models the experiment has, empty for the single-shower kinds),
  `species` (whether the particle columns exist) and `filters` (`e1`, `e2`,
  `d`);
- `group1_frames`, the frames the Group-1 features exist in;
- `pages`: `physics`, `spatial` and `models`, whether each page has a card to show;
- `panels`: one boolean per gate, the card ids `xy`, `yz`, `xz`, `energy`,
  `profile-w`, `profile-r`, `response-b1`, `response-b2`, `response-res`,
  `response-b3`, `distribution`, `correlation` and `statistics`, plus the frame
  gates (`frame-lab`, `frame-trans`, `frame-local`, `frame-canonical`) and the
  views built on them (`window-axis`, `event-inspector`, `compare`,
  `negative-depth`), and the Models page's: its cards (`perf-bins`, `pred-truth`,
  `pred-residuals`, `feat-table`, `feat-corr`, `feat-hist`, `feat-hist2d`,
  `prim-rate`, `vox-event`, `vox-ensemble`), the 3-D channels (`vox-attention`,
  `vox-species`) and `xgboost`, one gate for the four XGBoost cards, open while
  the experiment's analysis is done and current; on an aggregate it also opens the
  performance and prediction cards, which draw the XGBoost series there;
- `reasons`: for each shut gate, the sentence the card shows;
- `derived`: `{version, current, status, notice}` of the derived tables;
- `measured`: what ingest measured (cell footprint, profile splat and its comb,
  the momentum-bin range and rule, the species facts, the label rule);
- `model_runs`: the XGBoost models paired with an aggregate experiment, one entry
  per task (`task`, `species`, `seed`, `model_file`, `labels`, `status`, and
  `n_holdout` and `split_reproduced`, null until the analysis is done); empty
  when nothing pairs. It is read from the worker's state in memory, so the block
  stays free of SQL. See [The XGBoost analysis](#the-xgboost-analysis).

The lists `frames`, `coord_systems`, `models` and `channels` beside it are always
present too, possibly empty, so the browser's two-shower fallbacks never fire.
A gate opens only in the change that lands its route, so the catalogue never
advertises a view that would answer 404.

Projection payloads ship as `log10 → uint8 → base64` rasters with the scale
constants attached. The brightest 64 cells also carry their value, at seven
significant figures rounded toward zero (`encode/topk.py` `SIGNIFICANT`, the
float32 source's precision; `/api/event` ships whole values, because its 3-D
ramp quotes the brightest cube's value as its top), so tooltips stay quotable.
The payloads use the 8-bit codes differently:

| Payload | Code 0 | Code 1 | Ramp | Step |
|---|---|---|---|---|
| Lab density | empty | bottom of the ramp | 254 levels from code 1 over six decades | 5.6% |
| Co-registered density, and every energy-weighted Grad-CAM | empty | populated but below the 10⁻³ display floor (`below_code`), drawn transparent | 253 levels from `min_code` 2 over three decades | 2.8% |
| Grad-CAM, Shap-CAM (linear) | empty | lab: bottom of the ramp; co-registered: masked below the floor | linear over 0…1 or −1…+1 | — |
| Energy-weighted Shap-CAM (`signed_log10`) | empty | \|v\| below 10⁻³ of the peak | codes 2–128 negative (2 = −10⁰, 128 = −10⁻³), 129–255 positive (129 = +10⁻³, 255 = +10⁰); `split_code` 129 | 2.4% per sign |

The steps are finer than the eye resolves. The lab quantiser is byte-identical
to its old formula. The client indexes a co-registered payload's colour table at
`round((code − min_code)/(max_code − min_code) · 255)`, so a drawn colour sits
where the legend and `dequantize` put it.

---

## Performance

Measured on the 24.2 M-row production file (`DUCKDB_MEMORY_GB=10`, 10 threads,
full kinematic range; `data/dev/design/measurements.md` has every figure):

| Request class | p50 |
|---|---|
| Event-level endpoints: metric cards, energy panel | 7–13 ms |
| Cache hit — channel, display mode, R, palette change (whole response) | 23–47 ms |
| Absolute frame, cold scan | 0.26–0.28 s |
| Per-shower translated frame (legacy, `trans`), cold / drag preview | 0.9–1.0 s / 0.23 s |
| D-frame (Separation-Aligned › Translated, `canonical`), cold (k = 2) / drag preview | 1.7 s / 0.27 s |
| Separation-Aligned › Local (`local`), cold (k = 2, k_z = 2) / drag preview | 2.5–2.7 s / 0.40 s |

The full-range bundles of the three co-registered frames are pre-warmed at
start-up and after each ingest, one at a time. Every scan is plain sums in two
queries — the entrance slab, then the depth panels by `GROUPING SETS` — because
`FILTER` aggregates are evaluated in every grouping set: the single-pass forms
measured 0.57 s (lab), 5.9–6.3 s (canonical) and 15.9 s (local).

**The 100 KB guard, over the full view matrix.** 4 frames × 3 models × 5
channels × Native and Continuous R 50, 150, 300, 400, at three selection sizes
(the full range, about 200 events and 5) make 900 responses, each measured as
served (`data/dev/tools/measure_matrix_r6.py`). The matrix was run twice on the
production experiment, once on a database holding it alone
(`data/dev/full/r6_matrix_v2.json`) and once on the one that also holds the
single-shower experiments (`data/dev/single/r6_matrix_v2.json`), after the
payload was compacted (`topk` at seven significant figures, no `meta.stagger`
outside the Absolute frame, no copy of the coordinates notice; see
[API](#api)), and set against the September matrix
(`data/dev/matrix-measurements.json`):

- **All 900 views of each run answered 200.** The largest body is 99,722 B on
  the first database and 99,910 B on the second, against 99,967 B in September.
- **Resolution served.** The run before the compaction (`r6_matrix.json`, largest
  body 99,962 B and 99,977 B) served 34 views at a lower resolution than
  September's on each database. After it, none is served below September's on the
  first database and 11 are served higher. On the second, 6 are higher and **7
  are still lower**, one step: R 150 where September served R 168, all for the
  Local frame at about 200 events (energy-weighted Grad-CAM at R 300 and 400 on
  each of the three models' maps, and energy-weighted Shap-CAM on the energy model
  at R 300). Those are the negative-depth block of a derived-v2 experiment
  (`frame.negative_w`), a disclosure that must stay, not payload to trim.
- **Energy conservation held.** For every frame and model, the served Grad-CAM
  and signed Shap-CAM totals, inside plus outside the grid, equal direct DuckDB
  sums over the selected hits, and are identical at every R and display mode: the
  worst relative difference is 3.2 × 10⁻¹³ on both databases.
- **The layer blocks yield before the raster.** Since the Longitudinal Channels
  (2026-11-04) every response carries a per-layer block (`depth_layers`, or
  `layer_planes` per event frame). Each guard loop trims those blocks first,
  before any resolution step or grid coarsening, and re-measures the same plan;
  only a body still over the limit lowers R as before. The residual risk is
  plain: a view within about a kilobyte of the limit can still step down,
  because the trimmed block keeps its scalars, edges and partition echo (0.6–1.1 KB
  measured on the test experiments). The
  production matrix above has not been re-run since the blocks were added.

**The drop folder at scale** (all six experiments of `ingest/`, 52 requests, the
production file's Local 3-D cloud the slowest at 3.2 s cold) is measured under
[Drop folder](#drop-folder-automatic-ingest).

**The physics routes** (Page 1's cards) were swept on the three real experiments
(the electron hit file, the electron aggregate and the production file) in a
14 GB cgroup, alone, at the backend commit `c4f7b20`: 1,855 requests, each at
the full selection, one 1 GeV bin and selections of about 200, 20 and 5 events
(`data/dev/single/r5_physics.json`). Every one answered 200 and none reached
100,000 B; the largest, 95,925 B, is the two-shower response grid (B3) at the full
selection. The slowest cold request was `/api/statistics` at 4.95 s on the
production file, then the projections at 2.7 s and every other route under
1.2 s. The hit-level scans share one cache with single flight and run one at a
time. The experiment catalogue measured 26,582 B.

This comes from a 150 ms debounce that fires on release rather than drag, an LRU
of native-resolution matrix bundles, a fixed-size hash sample served during drags
(10% of the hits up to 100 M hits, about `CALOSRV_PREVIEW_CAP_ROWS` rows above;
identical across ingests; marked `exact: false` in the payload and flagged in the
header), and ingest in file order so the D slider prunes row groups via zone
maps.

**At 10× nothing here has been measured.** The 10× hit tables (1.66 × 10⁹ to
2.21 × 10⁹ hits) have not been ingested on the server yet. The sizing in
`calosrv_changes_10x.md` §2.3 extrapolates from a 5× measurement: an ingest's
spill of about 92 to 123 GB and its time of about 2.6 to 3.5 h at
`DUCKDB_MEMORY_GB=6` (5× measured 5.9 GB of spill and 467 s under load); the
heaviest request's hot set, the canonical `gradcam_energy` scan, of 83 to 111 GB;
and about 3 to 4 minutes for an uncached whole-selection request, against the
12.1 s measured at 5×, since those requests scale with the hits. What stays fast
is what does not scan the selection: selective filters and one-event reads (zone
maps), and the drag preview, whose size the cap holds constant. The measurement
that settles them is the [ingest telemetry](#ingest-logs-and-telemetry) of one
real 10× table, kept before the server's RAM, disk and spill cap are fixed.

---

## Development

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -e ".[dev]"

CALOSRV_DATA_DIR=./data DUCKDB_MEMORY_GB=4 .venv/bin/python -m calosrv
.venv/bin/python -m pytest
```

#### Test data

- **The seed.** The suite ingests the 1000-row `hits_all_models_dummy.parquet`
  at the repository root (the image's seed, kept in git so a fresh clone builds
  and tests before the data are downloaded; its coordinate, momentum and network
  columns are float32). `tests/seed.py` reads it back as text rows for the generators
  that copy template rows verbatim, and writes the CSV copy the tests of the CSV
  reader use under `data/dev/test-seed/` on first use.
- **Dataset-folder fixtures**, `tests/fixtures/dataset_v2_dummy/` and
  `tests/fixtures/dataset_v1_dummy/`: the demonstration file's two events packed
  by the real `tools/pack_hits.py` (v1.3) as two-part folders, the first in the
  default 69-column v2 layout and the second with `--all-columns` (v1, 99
  columns). `tests/make_dataset_fixtures.py` builds them; the packer needs pyarrow,
  which the project's environment does not carry, so run it as

  ```bash
  uv run --no-project --with duckdb==1.5.5 --with pyarrow==23.0.1 --with numpy==2.4.6 \
      python tests/make_dataset_fixtures.py
  ```

  One departure from a production run, which each manifest records
  (`row_group_rows`): row groups of 128 rows instead of 1,048,576. The packer
  closes a part only at a bucket boundary after the part has grown past its shard
  size, and a part grows by whole row groups, so at the full row-group size the
  two events would share one part; with one bucket per event and 128-row groups each
  event becomes its own part. They are real two-part datasets written by the
  packer's own code and encodings, which the dataset-folder, v2, reference and
  re-ingest tests read.
- **Synthetic files**, written into pytest's temporary directories from the
  seed, so the tests that must always run need no real data.
  `tests/synthetic_all_models.py` makes two-shower files with chosen event counts
  per D slice, and `tests/synthetic_single_shower.py` single-shower hit files and
  their 59-column aggregate: both give bins of 1, 2, 7, 8, 14, 15, 19, 20 and
  200 events, one per rung of the low-N ladder. The aggregate is written by
  `tests/core_port.py`, a verbatim port of `calc_all_features_v3`, because
  `reference_ipynb_notebooks/core.py` imports TensorFlow and cannot be imported
  by a test. Nothing in them is a measurement: they test shapes, gates and
  parity, never physics.
- **XGBoost fixtures.** `xgb_sources` (session scope, read-only) writes five
  aggregates from `synthetic_single_shower` with the same bins as above, and
  trains tiny regressors (20 trees of depth 4, the notebook's objective and 80%
  split, the momentum and the `[phi, theta]` angle task) into a models folder laid
  out as `xgboost_<species>/…`, so the whole [XGBoost
  analysis](#the-xgboost-analysis) runs on files built in the test. The aggregates
  exercise each outcome of the pairing and the job: electron seed 1 pairs and is
  analysed; muon seed 1 pairs with an angle model that needs a feature the event
  table lacks, so the pairing is refused naming it; proton seed 2 has no models;
  pion seed 1 pairs but holds too few events, so its analysis fails; a plainly
  named file pairs with nothing. The models folder also holds a stray text
  file, which the scanner ignores, and a file naming a task it rejects. `tests/test_xgboost_{discovery,analysis,api,
  staleness}.py` run on it, and compare the stored predictions and fold values row
  for row with `analysis.run` on the source file.
- **Real-data cuts** are git-ignored and small, and the tests that read them skip
  without them. `tests/make_all_models_fixture.py fixture` cuts
  `hits_all_models_fixture.csv` (split cells, `'A+B'` rows, an overlap-100
  event, events without shower A, an all-zero Shap-CAM map; CSV on purpose, for
  the CSV-against-Parquet comparison) from `ingest/hits_all_models.parquet`, and
  `subset` a production subset for `CALOSRV_TEST_SUBSET_CSV`.
  `tests/make_single_shower_fixture.py` cuts `electron_hits_fixture.parquet`,
  `electron_events_fixture.parquet` and the two 20-row heads of the electron
  files (`electron_standalone_…_s1_v3_head.parquet` and `…_aggr_s1_v3_head.parquet`,
  which `tests/test_schemas.py` reads to pin the producer's column names) from
  ingest's electron aggregate and the dev archive of the electron hits under
  `data/dev/single/archive/` (the original hit file is gone). Run them alone, in
  the capped scope below.
- **Payload recordings**, `tests/fixtures/payloads/`: each route's real response
  on a booted fixture, validated against its contract and compared on every run
  (up to timing fields and the byte counts a guard quotes). They are the Node
  tests' source of truth, so the frontend is tested against the backend's own
  payloads. When a payload changes on purpose, regenerate them with
  `CALOSRV_WRITE_PAYLOAD_FIXTURES=1 .venv/bin/python -m pytest -q tests/test_payload_fixtures.py`
  and read the diff first, narrowed with `-k` to the recordings that should move
  (`-k event_voxels`, `-k "perf_ or pred_density_"`, and so on), so an unrelated
  recording is never rewritten. The recordings the Page 2 review changed, and
  why: `perf_*` and `pred_density_*` (the χ² and bootstrap RMSE intervals, the
  axis-top rounding, Freedman–Diaconis bins, φ's period axes, the momentum
  labels and the core curve's area); `event_voxels_*` (the per-axis windows and
  the cells outside them, the 3-D ramp's drawer text); `projections_*` (the
  compaction); and the XGBoost recordings (`analysis_version` 3 in all of them,
  and in the E1, E3, E4 and E5 ones the fields listed under [The XGBoost
  cards](#the-xgboost-cards)). Blocks that describe the serving process rather
  than the data are masked on comparison: the volatile timing keys, and the
  `compute` block of the `experiments` and `experiments_xgb` recordings, whose
  cache counters race the request (`VOLATILE_BY_NAME` in
  `tests/test_payload_fixtures.py`).
- **Contracts**, `tests/contracts/*.json`: one checked-in JSON schema per route,
  the frozen shape of its response (`tests/contract_check.py` validates against
  them with the subset of JSON Schema they use; the project has no `jsonschema`
  dependency). The contract is the source of truth: where a design note and a
  contract disagree, the contract wins. Two things to know when editing one:
  the checker's `anyOf` returns on its own result and checks nothing else in the
  same schema object, so `prediction_density.json` is two complete branches
  (`response_network`: both showers, a string `network.frame` that is not `xgb`;
  `response_xgb`: `network.frame` `xgb`, `source` required, one shower) and a
  body that drops shower B from a network response fails; and
  `event_voxels.json` requires `window.mode`, `window.half_mm_axes`,
  `window.percentiles`, `cap.cells_outside_window` and `meta.window`.
- **Goldens**, `tests/golden/`: the Absolute-frame and default-D payloads, pinned
  byte for byte (below). A golden moves only on purpose, and
  `tests/make_golden_two_shower.py` records each deliberate change in its
  `DELIBERATE` list. The Page 2 review's changes to them were: the Event
  Inspector's window and its `outside_window` counts (`two_shower_api.json`, the
  `/api/event` entries only); the `/api/projections` compaction (`topk` at seven
  significant figures: 384 values in `lab_demo.json`; 36 `topk` hashes, ten
  `meta.stagger` and ten coordinates notices fewer in the 14
  `/api/projections` entries of `two_shower_api.json`); and the core curve's area
  (one series of `energy_synthetic_trans.json`, its 268-event slice against 260
  inside the axis). Everything else in them is unchanged.

#### Opt-in and write modes

| Variable | Effect |
|---|---|
| `CALOSRV_BROWSER_TESTS=1` | runs the browser modules (`tests/test_browser_*.py`: admin, anchor, event, layer groups, layout, methodology, models, physics, physics subpages, theme, tooltip, upload, window axis, zoom) against a live server, in Playwright's Chromium; run them in parallel as below. `test_browser_physics.py` drives the Physics page on a seeded single-shower server, and `test_browser_models.py` the Models page on the `models_live_server` fixture (see below); the 3-D cards draw there in Chromium's SwiftShader WebGL (`--use-angle=swiftshader`) |
| `CALOSRV_TEST_SUBSET_CSV=<path>` | runs `tests/test_canonical_subset.py` on a production subset |
| `CALOSRV_XGB_REAL=1` | runs `tests/test_xgboost_real.py`, which reads the four 100,000-event aggregates in `ingest/` |
| `CALOSRV_WRITE_PAYLOAD_FIXTURES=1` | rewrites `tests/fixtures/payloads/` instead of comparing |
| `CALOSRV_WRITE_GOLDEN=1` | rewrites the energy panel's golden (`tests/test_energy_momentum_api.py::test_default_d_payload_is_byte_identical`) |

**The browser tests need Playwright, its Chromium and pytest-xdist.**
- The `dev` extra holds `playwright` and `pytest-xdist`, with xdist's `execnet`. The live-server fixtures
  `importorskip` Playwright, so without it the browser modules skip.
- Fetch the browser once:

```bash
.venv/bin/python -m playwright install chromium
```

**The fast run: the whole browser suite in parallel.** It takes about 6 minutes on the 24-core, 31 GB
workstation, against about 41 minutes serially before this round:

```bash
CALOSRV_BROWSER_TESTS=1 .venv/bin/python -m pytest -q -p no:cacheprovider \
  -n 5 --dist loadgroup --no-loadscope-reorder --basetemp data/dev/pytest/browser tests/test_browser_*.py
```

**The serial fallback** runs one file at a time; any single file, or `-k`, runs the same way:

```bash
for f in tests/test_browser_*.py; do
  CALOSRV_BROWSER_TESTS=1 .venv/bin/python -m pytest -q -p no:cacheprovider --basetemp data/dev/pytest/browser "$f"
done
```

- **How many workers: `-n` is set by memory, not by cores.**
  - Each worker holds its own live server and up to two Chromiums; the heaviest peaked at about 1.6 GB on
    2026-11-19.
  - Choose N so that N × 1.6 GB stays under 60% of `MemAvailable` with the desktop running: N =
    ⌊0.6 × `MemAvailable` / 1.6 GB⌋. Here that allows 5 from 13.4 GB and 6 from 16 GB; the command uses 5,
    because six ran no faster (below). With less memory free, lower N.
  - Never `-n auto`: 24 workers would exhaust the RAM.
  - A run is sound when swap-in stays under 64 MB and `MemAvailable` stays at or above 2 GB throughout.
    zram's swap-out of cold pages (swappiness 133) is benign.
- **CPU.** Without sleeps the hover sweeps are CPU-bound, so more workers than that buy little. On
  2026-11-19, before the longest-first order, six workers took 410 s and five 378 s.
  - Inside a worker, `conftest.py` caps the OpenMP pools at the worker's share of the cores
    (`OMP_NUM_THREADS` and `MKL_NUM_THREADS`, unless already set). OpenBLAS runs on one thread everywhere
    (below).
  - With every worker's pools taking all 24 cores, four Models servers booting at once took 184 s each
    instead of 3.6 s.
- **Groups (`--dist loadgroup`).** Every browser module marks itself `xdist_group("<module>")`, so one worker
  runs it and boots its server once.
  - A test that takes about 30 s or more on its own has a group of its own: a decorator, or
    `pytest.param(…, marks=pytest.mark.xdist_group(…))` per parameter.
  - pytest-xdist (3.8, the pinned minimum) joins every group name on a test, sorted, with `_`, so such a test
    runs apart from its module.
  - Under `--dist loadgroup` xdist appends `@<group>` to each node id in its report.
  - A new test joins its module's group. Give it its own when `--durations` shows it is slow, and add a slow
    group to `XDIST_GROUP_SECONDS`.
- **Order (`--no-loadscope-reorder`).** Under `--dist loadgroup`, `conftest.py` sorts the collection by
  `XDIST_GROUP_SECONDS`, longest first.
  - With `--no-loadscope-reorder`, xdist hands the groups out in that order.
  - Without it, xdist hands out the groups with the most tests first. The one-test E-view sweeps then start
    last and run alone at the end.
  - A serial run's order is unchanged.
- **One Chromium per module, a fresh context per page.**
  - The live servers hand the tests `tests/browser_pool.py`'s pool in place of the `playwright.sync_api`
    module.
  - `sync_playwright()` and `chromium.launch(args=…)` keep their spelling, but a launch returns a handle on a
    shared Chromium, one per set of launch arguments.
  - Its `new_page()` and `new_context()` each open a fresh context: storage, permissions, colour scheme,
    viewport, init scripts, routes, downloads and cache are as fresh as on a new browser. The clipboard and the
    GPU process are shared within a module.
  - A session closes every context it opened, pass or fail, and a context still open at its end fails that
    test.
  - A failed test relaunches the browsers.
  - The pool lives for one module, because a running sync Playwright marks the main thread's asyncio loop as
    running.
- **Waits.** A pointer move in the hover sweeps settles with `tests/browser_settle.py`'s `move_pointer`, which
  waits until the page has dispatched the move, not on a fixed sleep. A fixed wait stays only where it gives a
  wrong request, repaint or change time to happen before a test asserts it did not.
- **Ports.** Each live server binds its socket before uvicorn starts on it, so parallel workers never race for a
  port.

**The default suite in parallel.** Without `CALOSRV_BROWSER_TESTS` it takes about 1.5 minutes, against about
5.5 serially:

```bash
.venv/bin/python -m pytest -q -p no:cacheprovider -n 5 --dist loadgroup --no-loadscope-reorder \
  --basetemp data/dev/pytest/default
```

- **Groups.** Under `--dist loadgroup`, `conftest.py` gives every test without an `xdist_group` mark its module as
  its group, with a module's booted tests apart (`<module>:booted`).
  - Booted tests come first in the collection, and `--no-loadscope-reorder` hands the groups out in that order.
  - So each worker runs its booted tests before its first `ingested` one, as a serial run does (the DuckDB rule
    below).
- **Workers.** A default-suite worker peaked at 1.4–1.9 GB on 2026-11-19, so the rule above with P = 1.9 GB gives
  5 from 15.9 GB.

**OpenBLAS runs on one thread in every test process,** serial or parallel. `conftest.py` sets
`OPENBLAS_NUM_THREADS=1` before anything imports numpy, whatever the shell exports.
- **Why:** OpenBLAS sums in an order set by its thread count, and the goldens compare bit for bit.
  - At exactly 8 threads one value of `tests/test_golden_two_shower.py` moved by one unit in the last place
    (2026-11-19). OpenBLAS defaults to the cores it sees, so the goldens depended on the machine.
  - One thread is the one count every machine runs.
- **Cost:** none. The serial default suite took 311 s pinned, against 324 s at the default 24 threads.
- **Guard:** a run fails at collection, naming the library, if an OpenBLAS was loaded before the pin (a plugin
  that imported numpy first).

The Node tests need `node` on the `PATH` and skip silently without it, so check
`command -v node` first. The booted fixtures share one process-wide DuckDB, and
each boot resets it: group a module's tests by fixture, and never interleave two.
`conftest.py` orders the collected tests by fixture for exactly this reason. Each
pytest-xdist worker is a process of its own, with its own DuckDB.

| Fixture | What it boots |
|---|---|
| `client` | the app booted against an empty database, so seeding the two-shower demonstration is exercised; through `TestClient` |
| `synthetic_client` | a server seeded from the synthetic low-N two-shower file of `synthetic_all_models` |
| `single_client` | all three kinds: the baseline, a single-shower hit experiment and an aggregate |
| `xgb_client` | the baseline and the five XGBoost aggregates of `xgb_sources`, which arrive through the drop folder so the whole lifecycle runs (the ingest worker builds each, the queue hook hands the paired ones to the model-run worker); it waits until every analysis has settled. The models folder is `CALOSRV_MODEL_DIR` |
| `xgb_boot` | no server: it only cleans the environment, for a test that boots, stops and boots again itself through the `booted_app` context manager |
| `live_server`, `physics_live_server`, `models_live_server` | the real app on a real port in a thread of this process, for Playwright. `live_server` holds the seeded baseline and `physics_live_server` every kind the Physics page draws. `models_live_server` holds the two-shower demonstration, the synthetic single-shower hits and the electron aggregate paired with its models, whose analysis has finished before the first page opens; `start_models_server` and `stop_models_server` are plain functions so a scratch script can boot the same server. Each binds its socket before uvicorn starts on it, and hands the tests the module's browser pool (`browser_pool`) under `"playwright"` |

`wait_for_model_runs` polls the read-only admin list until the named analyses
have settled, and `train_xgb_models` trains the tiny models.

**Real-data runs are serial and capped.** A full-dataset job runs alone, never
beside another, in a memory-capped scope with an explicit `DUCKDB_MEMORY_GB`, a
data directory of its own and DuckDB's spill on disk (the storage guard refuses
a RAM-backed temp directory; on the development machine `/tmp` is tmpfs):

```bash
systemd-run --user --scope -q -p MemoryMax=14G -p MemorySwapMax=0 \
    env CALOSRV_DATA_DIR=$PWD/data/dev/single DUCKDB_MEMORY_GB=10 <command>
```

Never point one at `data/calorimeter.duckdb`. The drivers that measured this
README's figures live in the git-ignored `data/dev/tools/`.

The JavaScript tests run the pure modules under Node.
`tests/test_layout_assets.py` pins the markup and CSS of the page shell from the
source alone: the on-card footnotes gone, the sidebar
toggle, the Details drawer, the two-tier frame control and the upload form
inside Admin Settings. The browser tests include the tooltip, admin
panel and upload checks, and `tests/test_browser_layout.py`, which drives the
sidebar toggle, the Details drawer, the frame selector (a `#frame=trans` link
included), the entry panel's D axis and a plot-only export download.

The Page 2 review's tests, by what they pin (the modules named exist beside the
others in `tests/`):

- **E2's estimators and cost.** `test_performance_bins_rmse.py`: the χ² interval
  against scipy at N = 2, 3, 8 and 19, the bootstrap against numpy with the
  documented seed and the same draws whatever the chunking, N = 0 and 1, that
  the old lower end collapsed to 0 where the new one is positive, and that Page 1
  keeps its estimator; the threaded groups equal the serial path exactly on a
  production-sized synthetic case (`workers=1` against `8`, energy and angle),
  `map_groups` keeps task order and its bound, and the route's workers equal
  `/api/health`'s `threads`.
- **The core curve.** `test_encode_and_safety.py`: the core share (400 Gaussian
  and 50 tail events: the bars integrate to 1 and the curve to
  `n_core / 0.98078 / n_in_range` to 10⁻⁶, `curve_peak` agreeing), the coverage
  constant on 10⁶ events, the untruncated cases, and `topk`'s rounding toward
  zero and its opt-in default.
- **The event window.** `test_event_inspector.py` recomputes every frame's
  per-axis half-width from the database (pads, centring, energy conserved, rasters
  inside their windows) and checks that the shared body gains no key and that
  `window=widest` is a 422 naming `window` in both formats; `test_event_voxels.py`
  holds the box and its projections to the same millimetres in three frames, and
  event 3's box to the detector's depth.
- **The particle filter.** `test_event_candidates.py` checks the pool against a
  brute-force pass over the event table on the synthetic, single-shower and
  baseline fixtures (p only, θ only, both, one-sided bounds, an empty pool, no
  bound, undefined D on and off), the uniform cycle (N draws visit every
  candidate once, the same seed and draw give the same event, a draw of N or more
  wraps), tilted and densest inside the pool and unchanged with no bound,
  `prev` / `next` / `index` / `matched`, geometry identical with and without a
  filter for one event and shower, every 422 with its field (the `basis` ones
  included), the empty-pool 404 and the budget with the event block measured, all
  again under `basis=experiment` (the pool against a brute-force pass over the whole
  event table, `in_selection` always true, geometry equal across bases). `test_js_event_picker.py` runs
  `event_picker.js` under Node: request parameters, the follow policy, the shower
  focus and every sentence, including the grouped numbers and the U+2212 minus.
- **The Node tests.** `test_js_voxels.py`: no opaque cube or raster colour is
  drawn under 3:1 on the card (nine payloads, and the lab, D-frame, attention,
  Cividis, Plasma and Turbo tables), Viridis' run starts at 0.376 and print keeps
  the full ramp, round ticks and `labelStep`, `AXIS_NAME_GAP`, and the per-axis
  drawer sentence. `test_js_xgb_panels.py`: no " - " remains in any rendered
  string or drawer line of the four cards, in either theme, plus the realised
  ratio, prevalence, ▲/▼ marks, ddof and weak nodes, φ's unit, per-output
  fidelity, E5 on both recordings and the wrapped legends. `test_js_admin_model_runs.py`
  reads the model-runs list against the recording.
- **The sync and the re-ingest.**
  - `test_hf_sync.py` runs `deploy/hf_sync.py` against a fake Hub, with no
    network: the skip, a first sync, the unchanged fast path (no download call),
    an upstream update, a local edit kept, the overwrite opt-in, an offline start
    with a complete and with an incomplete last sync, a 404, a failed download
    that leaves the old bytes, `ingest/README.md` untouched, the privilege
    decision and the default patterns equal to the Quick start's.
  - `test_source_state.py` holds every origin's record, the five states, the
    legacy rule, settling and the action reasons; `test_reingest.py` the route's
    status codes, that a reader still sees the old data until `COMMIT`, that a
    failed verification or an exception leaves the registry, tables, manifest,
    archive and `config.json` as they were, both crash windows recovering at
    boot, part names, the refused schema change and appended experiment, retry,
    cache invalidation and that neither a boot nor **Scan now** re-ingests.
  - `test_js_admin_sources.py` runs the Source files rows, chips, job lines and
    buttons under Node; `test_browser_admin.py` re-ingests a changed file and
    retries a failed experiment from the panel, in both themes, and measures the
    chips against the modal's ground; `test_deployment.py` pins compose (the
    three mounts and the two of `hf-sync`, `depends_on`, the `HOST_PORT` line),
    the Dockerfile's stages and the Quick start's commands and their order.
- **No source pinned.** The test that `main.js` takes `depthIsometric` and
  `ensembleCellOptions` from `event_cells.js` reads the module structurally,
  comments stripped, rather than matching its text.
- **The browser tests** hold both pages to the 20% readout cap. In `test_browser_models.py` they check the Models page's
  3-D cards on canvas pixels: at 1440, 1600 and 1920 px every card keeps at least 4 px to spare and fills at least 80%
  of its limiting dimension (`test_the_3d_cards_open_fitted_to_their_box`). They also check φ's axis text
  "wrapped to (−3142, 3142]".

`tests/test_canonical_subset.py` runs only when `CALOSRV_TEST_SUBSET_CSV` points
at a 99-column subset of the production file (`tests/make_all_models_fixture.py
subset`): the k = 1 comb measurement, the row
budget on a realistic window, the dataset-reference ρ_ref, R̄′ rising on a
wide-D slice, the kernel a sampled Continuous preview picks from the exact N and
the whole-response budget at R = 150 cannot be exercised on the two-event
demonstration file, so without the variable those tests are skipped, not
passed. `tests/test_kernel.py` needs no database at all: it pins every operator
property the display relies on (columns telescope, W ≥ 0, energy conserved,
σ → 0 is the box, the tent is `np.interp`, no displayed bin above the raw peak
over 100 random matrices, flat fields stay flat, float32 input gives the
float64 result) and the symmetric window on hand-computed cases. The D-frame's
x′ cap and the zoom rule have their own files. `tests/test_window_cap.py` builds
the accumulation planes by hand: components and the bridged gap, islands, the
kernel reach, the floor, "only tightens", the per-side `outside` counts, and the
API payload on the synthetic fixtures. `tests/test_js_dframe_notes.py` runs the
entry tag's chip, the hazards and the drawers' ill-conditioned and cap sentences
under Node on the recorded canonical fixture with the `ill_conditioned_*` and
`cap` fields injected. `tests/test_js_window_overflow.py` pins the edge carets
(only when `outside.sides` is non-empty, on the clipped edge, hidden when a zoom
leaves the edge out, kept by the Marks toggle, drawn in the export, 3:1 ink).
`tests/test_js_zoom_shape.py` pins `shapeToCard` and the letterbox from the
displayed window (1:1 at every zoom, a strip growing into the card, a pan
keeping the rectangle), and `tests/test_browser_zoom.py` (opt-in) checks the same
in Chromium. `tests/test_golden_lab.py`
asserts that the Absolute-frame (`frame=lab`) output on the demonstration dataset is
**byte-identical** to `tests/golden/lab_demo.json`, so the shared code the
D-frame touches (`NativeBundle.axis`, `centroids`, `panels.shower_axes`)
cannot move the lab picture unnoticed. It was regenerated once, deliberately,
when the schema changed: on a 29-column derivation of the all-models dummy, before
any code changed, so the new pipeline had to reproduce it unregenerated. It pins
density, centroids and axes; the `gradcam` channel now reads the raw `*_gradcam`
column where the old one read `gradcam_energy`. Regenerate it with
`.venv/bin/python tests/make_golden.py` only when the lab output is *meant* to
change.

### Static assets and caching

Asset URLs are stamped with a hash of the static tree (`/static/js/main.js?v=…`)
and served `immutable`; the page itself is `no-cache`, and any unstamped asset —
which includes the relative ES module imports inside `main.js` — revalidates
against its ETag. All three pages, `/` (`index.html`), `/models` (`models.html`)
and `/methodology` (`methodology.html`), go through the one stamping helper.

**Vendored third-party scripts.** Nothing is loaded from a CDN, so the interface
works offline and air-gapped:

| File | Version | Licence | sha256 | Loaded by |
|---|---|---|---|---|
| `static/js/vendor/echarts.min.js` | Apache ECharts 5.5.1 | Apache-2.0 (header of the file) | `e84270bd0cd5bdf60fefc26d00c2a391cb2e81f4d26a7a9ee16185a54773a3cf` | both pages |
| `static/js/vendor/echarts-gl.min.js` | echarts-gl 2.0.9 | BSD-3-Clause (Baidu Inc., 2017), as read from `echarts-gl.LICENSE.txt` | `bfba1b87b8c3c06e5c7ed7741002586c747b00e4efdaa92077d15c2dc721bda0` | `models.html` only, after `echarts.min.js` |

`echarts-gl` is the package's own `dist/echarts-gl.min.js`, byte-identical
(640,694 bytes), its integrity checked against the registry's `dist.integrity`
when it was vendored. `static/js/vendor/echarts-gl.LICENSE.txt` reproduces the
package's `LICENSE` and the Apache-2.0 notice of the `tslib` code the bundle
carries; the npm registry's metadata for the same version says MIT, and the
`LICENSE` file shipped in the package, which is the one reproduced, says
BSD-3-Clause. The bundle contains claygl and zrender. The Physics page does not
load it, so that page's weight does not change.

This is not housekeeping. The page and its scripts are separate downloads with
independent cache lifetimes, so a browser can hold a **stale script against
fresh markup**. When that happened here, the cached script still expected the
readout spans that the numeric inputs replaced and threw

```
TypeError: Cannot set properties of null (setting 'textContent')
```

during module initialisation — before ECharts was configured or any data
fetched, so the interface was dead with nothing on screen to explain why. The
same stale stylesheet lacked the rules for the new inputs and buttons, which
rendered them as browser-default white boxes. Stamping the URLs makes that
pairing impossible; `dom.js` and the startup id audit make it survivable and
self-explaining if it ever recurs.

### Module layout

```
calosrv/
  config.py logging_setup.py errors.py app.py text.py fsutil.py
  admin/   schema store
  db/      connection settings storage_guard ddl naming schemas group1 registry bootstrap
           archive catalog
  ingest/  stream formats csv_spec parquet_spec source_check load local pipeline recipes
           lattice_fit derive_proj derive_events derive_events_single derive_features
           derive_layers derive_profiles verify verify_single verify_events frame_checks
           feature_parity result jobs autoingest cli
  grid/    lattice splat resolution slab frame bounds kernel footprint
  query/   filters showers capabilities planes projections panels centroids summary energy
           performance sampling cache experiments stagger canonical shower_frames window
           reconstruct density ensemble canonical_cache warming frame_sql hit_sql physics_cache
           event_inspector window_axis
           profiles response shower_distributions hit_distributions correlations statistics
           negative_depth
           performance_bins prediction_density primaries features features_catalog
           feature_axes feature_corr feature_describe feature_hist voxels voxel_event
  modelruns/ discovery pairing analysis store jobs views
  stats/   gaussian histogram slices metrics clip shape
           describe median kde momentum profile circular jackknife rmse
  encode/  scale quantize matrix topk numbers voxels
  api/     deps budget routes_* frame_canonical frame_shower
  static/  index.html models.html methodology.html css/ js/
             js/      main api state labels scale palette decode dom textfit format frame_views
                      axis_symbols panel_notes shell event_inspector event_picker
                      capabilities lazy_cards physics_section page_common
                      models_main models_cards models_notes xgb_notes
                      voxels voxel_views voxel_notes event_cells
                      methodology_main math zip article_sections
             js/methodology/  render links exhibits constants latex export content/
             js/panels/   projection canonical_overlays marks tooltip energy metrics frame_grid
                          chart_panel profile response response_grid distribution correlation
                          statistics perf_bins hist2d feature_table rates
                          xgb_cv xgb_binary xgb_tree xgb_importance
             js/controls/ range_slider upload admin modal filter_block particle_filter
             js/export/   tokens figure caption disclosure filename download menu
             js/vendor/   echarts.min.js echarts-gl.min.js echarts-gl.LICENSE.txt
```

The Models page (`/models`, [documented above](#the-models-page)) has its own
modules, listed here ahead of the D-frame's:

**Server (Page 2):**

| File | Responsibility |
|---|---|
| `modelruns/discovery.py` | the scan of the models folder: header parse with the standard library, sha256, the rejected files with their reasons; never raises, reads only regular files under 256 MB, caches headers by path, size and modification time |
| `modelruns/pairing.py` | an aggregate experiment against the catalogue: species and seed from the source file name, both tasks present, every model feature mapped through the `ddl` vocabulary to an event-table column; pure |
| `modelruns/analysis.py` | the notebooks' E1–E5 on arrays (numpy, pandas, XGBoost, scikit-learn; no HTTP, no database): the split and its check, the output-order check, the fold refits, the 99 : 1 sample, the surrogate trees (within-node variance at ddof 1, φ's circular fidelity), the importances; `ANALYSIS_VERSION` (3) |
| `modelruns/store.py` | the six `xgb*_` tables, the read the analysis starts from, the one transactional write, and the stamp (`stale_reasons`) |
| `modelruns/jobs.py` | the single-slot worker, the per-experiment statuses, the boot, ingest and Rescan hooks, the test-and-set queue |
| `modelruns/views.py` | the payloads of `GET /api/xgboost`: the run and split blocks, E1's corrected resampled t, E3's Wilson and MOVER intervals and its prevalence flags, the surrogate's per-output fidelity (judged on the circular R² for φ), colour domain from nodes of 20 rows or more and circular nodes, E5's folds with each feature's total-gain share and rank |
| `query/performance_bins.py` | E2: per shower and momentum bin, the statistics with their intervals (the RMSE's from `stats/rmse.py`), the robust y range with its rounding (`nice_top`), the XGBoost series with φ, and `map_groups`, the per-request thread pool the groups run on |
| `stats/rmse.py` | the RMSE and its 95% interval by sample size: one residual an observation, a χ² interval under normal residuals from N = 2, a seeded percentile bootstrap from N = 20, the draws independent of their chunking |
| `query/prediction_density.py` | the pairs' density on dataset-wide axes, the residual on the energy panel's ladder with Freedman–Diaconis bins (`stats/histogram.py`), the circular φ block and φ's period axes, the XGBoost hold-out and its momentum labels |
| `query/features.py`, `features_catalog.py`, `feature_axes.py`, `feature_describe.py`, `feature_corr.py`, `feature_hist.py` | the feature explorer: the cached bundle and its classes; the catalogue and each feature's flags; the axis plans and the comb verdict; D2; D3; D4 and D5 |
| `query/primaries.py` | C11, from the event table's `n_primary_rows` |
| `query/voxels.py`, `query/voxel_event.py`, `encode/voxels.py` | the ensemble cloud (two-level scan, floor, cap, layer-run packing) and one event's cubes (cell and splat regimes, channels, window); the byte packing |
| `api/routes_features.py`, `routes_prediction.py`, `routes_primaries.py`, `routes_voxels.py`, `routes_xgboost.py` | the Models page's routes; `routes_performance.py`, `routes_event.py` and `routes_admin.py` carry its other modes |

**Client (Page 2):**

| File | Responsibility |
|---|---|
| `static/models.html`, `static/css/models.css` | the page, which loads `echarts-gl` as well as ECharts, and its card and 3-D layout |
| `static/js/models_main.js` | the bootstrap: the experiment switch that clears every picture, the banners, the sidebar controls, the drawer |
| `static/js/models_cards.js` | the 2-D cards: their requests, shared where two cards read one, their controls, lazy loading, refusals and retries |
| `static/js/models_notes.js`, `xgb_notes.js` | the Details drawer's text for the network, feature and primaries cards, and for the four XGBoost cards, with their structural hazards |
| `static/js/panels/perf_bins.js`, `hist2d.js`, `feature_table.js`, `rates.js` | E2's grouped bars; the density of pairs and the feature small multiples; the describe table; the Wilson rate; the residual and feature histograms reuse `distribution.js` and the matrix `correlation.js` |
| `static/js/panels/xgb_cv.js`, `xgb_binary.js`, `xgb_tree.js`, `xgb_importance.js` | E1, E3, E4, E5 |
| `static/js/voxels.js` | the 3-D payload decoders and the echarts-gl option, pure: placement through the payload's coordinates, floating cubes by stacking, the opening zoom, the crop to the projections' window |
| `static/js/voxel_views.js`, `voxel_notes.js`, `event_cells.js` | the two 3-D pairs and their controls and WebGL handling; their drawers; the 2-D cells' helpers shared with the Event Inspector |

**Client (Page 3):**

| File | Responsibility |
|---|---|
| `static/methodology.html`, `static/css/methodology.css` | the page — the shared shell with the outline in the sidebar track — and its article typography, screen and print |
| `static/js/methodology_main.js` | the bootstrap: the article, the outline and its scroll-spy, the `at` position, the view chip, the compute badge and provenance, and the Export button |
| `static/js/math.js` | a closed LaTeX subset compiled to a MathML Core node tree, mounted with `createElementNS`; an unknown command throws |
| `static/js/methodology/render.js` | the article as a node tree: numbering, cross-references, citations, inline syntax, equations, tables, figures, badges; then the DOM, text nodes only |
| `static/js/methodology/links.js` | the badges' and anchors' hrefs, and the one hash write the page makes (`at`) |
| `static/js/methodology/exhibits.js` | the three computed figures: the sequential ramps, standard and folded PuOr, the D-frame schematic; each on screen, and for paper (white, 160 mm, no type below 9 pt) for the Export |
| `static/js/methodology/constants.js` | every number the article quotes, with its source; `tests/test_methodology_constants.py` checks each against the code |
| `static/js/methodology/latex.js` | the article as pdfLaTeX and its cited references as BibTeX, pure: the page's structure and numbering, every character mapped; `tests/test_js_latex.py` compiles it |
| `static/js/methodology/export.js` | the Export button's work: the figures drawn for paper as SVG and 300 dpi PNG, the zip, the download; loaded on the first press |
| `static/js/zip.js` | a zip archive of stored files and its CRC-32, pure |
| `static/js/methodology/content/` | the article itself, one module of plain data per part (`index.js` composes them) |

The D-frame is its own column of that layout, one responsibility per
file. The two tables below are Page 1's.

**Server:**

| File | Responsibility |
|---|---|
| `grid/frame.py` | the pure-NumPy SE(3) mathematics, the footprint measurement, the window planner and the sub-sampling rule; the display constants (`SMOOTH_SIGMA_MM`, `GAUSSIAN_KERNEL_BELOW_N`, the window percentiles and floors), each citing its measurement |
| `grid/kernel.py` | the conservative reconstruction operators, maths only: the Numerical Recipes `erfcc` (numpy has no erf and scipy is not a dependency); the box ⊗ Gaussian operator computed inside its 9σ band; the tent, which refuses a non-uniform source; all float64 throughout |
| `query/canonical.py` | the per-event frame statistics and the DuckDB accumulation scan |
| `query/window.py` | the symmetric crop and its floors |
| `query/reconstruct.py` | the policy: which kernel a display mode and N get, each panel axis as an `AxisMap` (native crop, kernel from the full axis plus reach, or depth passthrough), and the `frame.reconstruction` report |
| `query/density.py` | the crop → reconstruct → ⟨ρ⟩ → encode step, the energy bookkeeping and the panel budget guard |
| `query/ensemble.py` | the two axes with their band and envelope |
| `query/canonical_cache.py` | the cached bundle and its start-up warmer |
| `api/frame_canonical.py` | the envelope assembly and the whole-response budget (`serve_within_budget`, shared by every co-registered frame) |
| `query/planes.py` | the nine measurement planes every bundle carries and how each channel reads them |
| `query/shower_frames.py` | the per-shower (`trans`, `local`) frames: statistics, the exact box-overlap and rotated sub-deposit scans, their caches and warmer |
| `api/frame_shower.py` | the per-shower (`trans`, `local`) envelope: comb on both axes, superimposed centroids, `frame_mean`, directions |
| `grid/bounds.py` | the dataset-wide frame extents measured at ingest, from which their grids are planned |
| `grid/frame.py: Se3` | the one SE(3) element every co-registered view is an instance of: `rotation_matrix` (the notebook's R_y(θ) R_z(φ)), `per_shower_translated`, `per_shower_local`, `per_event_canonical` |
| `query/frame_sql.py` | the shared frame CTE: the same motions as SQL, applied to the lattice ordinals inside every per-shower and D-frame scan; the anchor and coordinate-source vocabulary |
| `ingest/frame_checks.py` | the `p0_definition` check and the anchor residual δ between the two D-frame anchors |
| `grid/footprint.py` | exact box overlap of a cell footprint with a grid, and rotated sub-deposits binned on one |
| `stats/shape.py` | the energy-weighted principal axis of one cloud and its tilt from +w |
| `query/event_inspector.py` | the Event Inspector: one shower of one event as nine rasters, its window (shared by default, per axis through `frame_window`, which the 3-D cubes call too), one ramp, the marks, the seeded pick |
| `api/routes_event.py` | `GET /api/event`, `GET /api/event/pick` and `GET /api/event/candidates` |
| `query/particle.py` | the particle filter: `ParticleSpec` (the four bounds, θ in degrees converted to radians once), the shower-matches SQL built from `ShowerColumns`, the pool, its counts, the dataset bounds and an event's membership (index, previous / next, matched showers) |
| `query/window_axis.py`, `api/routes_window_axis.py` | the windowed ensemble axis of the absolute frame's depth panels: the events entering a window, their mean trajectory, the exact dispersion band, the t-envelope and the lean / fan gate; `summary.pointing` measures where the directions point |
| `db/archive.py`, `db/storage_guard.py` | the Parquet archive and its manifest; the refusal of RAM-backed storage |
| `stats/metrics.py` | the card estimators: clustered ratios, residual summaries, Fisher-z correlation |
| `admin/schema.py`, `admin/store.py` | the six defaults of the Admin Settings panel, validated against the API's own tuples; the layered store (saved, environment, built-in) that reports each value's source |
| `db/catalog.py` | what already exists under a name, or from a source file: the one answer the 409 and the drop folder share |
| `ingest/formats.py`, `ingest/parquet_spec.py` | the format read from the file's content, and every branch on it; the Parquet schema, type and range checks and the SELECT that reads it |
| `ingest/autoingest.py` | the drop-folder scan: decides and queues, never forces |
| `fsutil.py` | crash-safe file replacement (the saved defaults, the archive manifests) |
| `db/schemas.py` | the three accepted schemas and their kinds (`InputSchema`, `KindTraits`), detection from a CSV header (exact) or a Parquet column set, the one-sentence refusal with its `expected` and `found`, `DERIVED_VERSION`, and the tables each kind must have |
| `db/group1.py` | Group-1: the per-shower sums of the event table and the SQL that rebuilds every `calc_all_features_v3` feature from them |
| `db/naming.py` | the only place a name becomes SQL, with the prefixes of `layers_` and `profiles_`, and `derive_experiment_name`, which shortens a long file name around a fingerprint |
| `ingest/recipes.py` | the derive recipe of each kind: which tables, in which order, with which stage weights, checked how |
| `ingest/derive_events_single.py`, `derive_features.py`, `derive_layers.py`, `derive_profiles.py` | a single-shower hit experiment's event table; an aggregate's event table (duplicate ids refused, non-finite values NULL); `layers_`; `profiles_` from the Local footprint splat |
| `ingest/verify_single.py`, `verify_events.py`, `feature_parity.py` | the per-kind post-ingest assertions; the features rebuilt from hits against the producer's aggregate (`--compare-features`) |
| `query/capabilities.py` | the one owner of every per-experiment gate and of the capability block; `require` refuses with the `CapabilityError` 422 |
| `query/showers.py` | the per-shower column vocabulary of each kind, so one query reads one shower or two |
| `query/hit_sql.py`, `query/physics_cache.py` | the SQL fragments the hit-level scans share; their cache, single flight and one-heavy-scan-at-a-time gate |
| `query/profiles.py` | C7: the longitudinal and radial profiles |
| `query/response.py` | B1, B2 and the resolution, from the event table of any kind |
| `query/shower_distributions.py`, `query/hit_distributions.py` | C4: the showers' θ, φ and p, and the hits' u, v, w and energy |
| `query/correlations.py` | C8: the correlation matrix from moment sums, with the event-grouped jackknife |
| `query/statistics.py`, `query/negative_depth.py` | C1: exact `describe()` beside energy-weighted quantiles; C9: the negative-depth block, from the event table alone (it is also what the Local frame embeds) |
| `stats/profile.py`, `jackknife.py`, `circular.py` | the SD band and cluster-robust t envelope of a profile; correlations from moment sums with the grouped jackknife and Mardia's R; wrap, resultant sums and circular SD |
| `stats/describe.py`, `median.py`, `kde.py`, `momentum.py` | descriptive statistics (ddof 1 and 0) and weighted quantiles; the median with its seeded bootstrap and order-statistic interval; a binned Gaussian KDE with Silverman's bandwidth; the momentum windows, 1 GeV bins and the label |
| `encode/numbers.py` | numbers as payloads ship them: six significant figures, plain Python types, non-finite as null |
| `api/budget.py` | one measured whole-body size guard (`serve_measured`), used by the voxel routes; each Page 1 route measures its own response the same way |

**Client:**

| File | Responsibility |
|---|---|
| `static/js/panels/canonical_overlays.js` | the light anchors, spread bars, separation rule and shape-coded centroids, with the legend sentence the drawer's *What is drawn* and *Marks and legend* sections share |
| `static/js/panels/marks.js` | the clipped, hit-testable custom-series lines every frame draws its named overlays with, and the capped whisker of an interval of the mean |
| `static/js/export/disclosure.js` | the structured disclosures of the Details drawer, per frame kind and quantity, read from the payload's fields rather than from the prose |
| `static/js/export/caption.js` | the provenance sentences (`describeSelection`, `describeView`) and the display descriptor (`displayOf`, `kernelPhrase`), read from the payload; nothing in it is drawn into a figure |
| `static/js/export/figure.js` | the off-screen print render and its serialisation: the plot canvas only, under the swapped theme, in one synchronous block |
| `static/js/frame_views.js` | every frame's titles, captions, display captions and the per-panel prose the drawer shows (`footnotes()`, `exportLegend()`), as pure strings; the entry-anchor explainer, whose formulas carry their TeX for `math.js` |
| `static/js/article_sections.js` | where the Methodology explains each card of both pages, as data: the drawer's link to the article; `tests/test_article_sections.py` derives it from the article |
| `static/js/axis_symbols.js` | the symbol each spatial axis is written with, and the one client-side rule that writes the D-frame entry panel's horizontal axis as D; a leaf module every consumer that names an axis reads |
| `static/js/panel_notes.js` | the Details drawer's text: one panel's methodology and disclosures as sections (*Selection*, *What is drawn*, *Disclosures*, *Marks and legend*, *Reading the density axis*), built from the functions above; `hazards()` flags the trigger |
| `static/js/shell.js` | the collapsible sidebar (`localStorage`, never the hash; one key per page's sidebar) and the Details drawer: grid tracks snap, every chart re-lays itself out synchronously, text nodes only; every drawer opens with a link to the article section that explains its panel, and one opened from a Methodology badge also links back to the badge's place |
| `static/js/format.js` | the typographic minus |
| `static/js/controls/admin.js`, `static/js/controls/modal.js` | the Admin Settings panel — the default view, the upload form (`controls/upload.js`) and the automatic-ingest report; the dialog shell (focus, Escape, ARIA) |
| `static/js/controls/upload.js` | the upload form inside Admin Settings: naming checks before a byte is sent, the streaming upload or server-side ingest, and the job poll, which carries on after the panel is closed |
| `static/js/labels.js` | every choice's label and `FRAME_TREE`, the one definition of the two-tier frame control; the admin panel builds from it and a test holds it equal to the sidebar's markup |
| `static/js/panels/tooltip.js` | the one tooltip option (mounted on the fixed `#tooltip-layer`) and `placeTooltip`: the bin readout at the pointer where it covers at most 20% of the plot (`READOUT_SHARE`), every other tip off the hovered chart |
| `static/js/scale.js` | the colour scale of a payload (`visualMap`) and the legible ramp: `legibleSpan` and `rampTable` re-index a palette onto its 3:1 run, and the legend stops and `decode.js`'s `codeTable` read the same table; print keeps the full ramp |
| `static/js/panels/frame_grid.js` | the 3 × 3 grid of cards and projection panels the Event Inspector and the compare-frames view share; charts created on first show |
| `static/js/event_inspector.js` | the Event Inspector's controller: the picker, the pinned event in the link, parking and the first draw, the nine cells' options and the export meta |
| `static/js/physics_subpages.js` | the Physics page's tab bar (Entire selection, Event viewer): `mountPhysicsSubnav` (WAI-ARIA tabs, the `psub` key, a disabled tab, per-subpage scroll, the sticky head's height), `psubOfCard` and `eventStatus`, the viewer's status items; the helpers are DOM-free and tested under Node |
| `static/js/capabilities.js` | the Physics page's plan from the capability block: which cards show and which are shut with the server's reason, the frames offered, the missing-predictions banner, the stale notice and the frame carried across a change of kind; pure, tested under Node against the recorded catalogue of all three kinds |
| `static/js/lazy_cards.js` | when a card loads: visible, and its request key differs from the one it holds; pure |
| `static/js/physics_section.js` | the nine physics cards: their anatomy and controls, the requests they share, and the shut state with its Rebuild offer |
| `static/js/page_common.js` | what the pages share: the banner, error wording, the experiment picker, runtime relabelling, the page tabs that carry the hash (`wirePageTabs`, `wireLiveLinks`, `hashWith`), and the landing of a Methodology badge (`readDeepLink`, `revealPanel`, `returnLink`) |
| `static/js/event_picker.js` | the pure, DOM-free picker vocabulary: request parameters for the pick and the candidates, the follow policy, the shower focus, every sentence (counts, N = 0, place, match, replacement, ensemble line, the whole-experiment pool line) and the 3-D ↔ 2-D link hrefs |
| `static/js/controls/particle_filter.js` | the Particle Filter sidebar block on both pages: the two sliders, the one owner of the `/api/event/candidates` request, Clear, and the drop of a bound a new experiment's domain cannot hold |
| `static/js/controls/filter_block.js` | the sidebar's filter block adopted per kind: E₁, E₂ and D, or the single-shower p alone |
| `static/js/panels/chart_panel.js` | the base of every 2-D physics panel and the helpers they share; each panel is a pure option builder plus a thin subclass |
| `static/js/panels/profile.js`, `response.js`, `response_grid.js`, `distribution.js`, `correlation.js`, `statistics.js` | C7; B1, B2 and σ/μ; B3's small multiples; C4; C8 on PuOr; the C1 and C9 table |

Three structural rules the layout exists to enforce:

- **`db/naming.py` is the only place a table name becomes SQL identifier text.**
  DuckDB cannot parameterise identifiers, so interpolation is unavoidable;
  confining it to one validated function keeps the injection surface auditable in
  one file.
- **No SQL string lives outside `query/` and `db/ddl.py`.** Route modules build a
  `FilterSpec` and call a query module.
- **A panel builds its chart option from `metrics`, never from its own element,
  and styles it from `THEME` tokens, never from literals.** Both exist so one set
  of option builders can serve the screen and a publication figure. `THEME` is a
  mutable singleton the exporter swaps for the duration of *one synchronous
  block* — swap, render, serialise, restore, with no `await` between — which is
  what keeps a global style change invisible to the live charts. A hardcoded
  `fontSize: 10` or a read of `this.element.clientHeight` inside an option
  builder silently reintroduces the screen's geometry into the exported figure.
- **The Absolute-frame (`lab`) path is never edited to add a frame.** The D-frame
  response is assembled beside the route in `api/frame_canonical.py`, the
  per-shower (`trans`, `local`) ones in `api/frame_shower.py`, through the frame-generic
  co-registered path and never through the lab route, and the only shared code
  they reach (`NativeBundle.axis`, `centroids`, `panels.shower_axes`) is pinned
  byte-identical by the golden snapshot test. The lab path changed twice,
  deliberately — for the single schema, and to split its scan in two — and the
  golden passed unregenerated both times. A change that moves the lab picture
  must move `tests/golden/lab_demo.json` on purpose.

### The legacy batch compiler

`build_dashboard.py` and `calodash/` are untouched and still work. The two
packages deliberately share no imports: the estimators `calosrv` needs are
re-implemented so neither path can break the other.
`calosrv/stats/gaussian.py` documents where it must stay numerically identical to
`calodash/stats.py`.
