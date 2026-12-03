# Cluster Jobs — terminal dashboard

[![CI](https://github.com/Dafidofff/cluster-job-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/Dafidofff/cluster-job-monitor/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/Dafidofff/cluster-job-monitor/branch/main/graph/badge.svg)](https://codecov.io/gh/Dafidofff/cluster-job-monitor)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)

📖 **[Documentation](https://dafidofff.github.io/cluster-job-monitor/)** — the
extended reference (configuration, agent overview, MCP, development).

A read-only terminal dashboard that shows your SLURM jobs across several
clusters **and** your desktop in one view. It SSHes into each host, runs
`squeue --me`, and renders a live, colour-coded overview.

**Where is there room right now?** Click **Free GPUs** in the dashboard (or
press `g`) for one row per cluster: GPU type, free GPUs, whole free nodes and
queue depth, most free first. See [Free GPUs view](#free-gpus-view).

**For coding agents:** one `--overview` call (CLI **or** [MCP](#agent-overview))
returns, per cluster *and* partition, how many CPUs/GPUs are free — broken down
by GPU type, with the largest free block on a single node — plus your
queued/running jobs and an approximate queueing time. See
[Agent overview](#agent-overview).

**Read-only by design:** the only commands ever run are `squeue` and `sinfo`
(SLURM hosts) and `nvidia-smi` + `ps` (non-SLURM GPU hosts). There is no code
path that can cancel or submit jobs. It uses *your* existing SSH config and
keys — nothing new is exposed, no server, no stored secrets.

![cluster-jobs live dashboard — colour-coded SLURM jobs across clusters](docs/img/dashboard.svg)

*Live TUI with synthetic demo data (`--demo`).*

## Contents

- [Install](#install) — `pip install cluster-job-monitor`
- [Quick look (no clusters needed)](#quick-look-no-clusters-needed) — try it with synthetic data
- [Real setup](#real-setup) — point it at your clusters
- [Agent overview](#agent-overview) — free CPUs/GPUs, GPU types, queue times (CLI + MCP)
- [Keys](#keys) — TUI keybindings
- [Free GPUs view](#free-gpus-view) — which cluster has room, at a glance
- [Layout](#layout) · [Development](#development) · [License](#license)

## Install

```bash
pip install cluster-job-monitor            # the dashboard + CLI
pip install "cluster-job-monitor[mcp]"     # also the MCP server (see below)
```

This installs the `cluster-jobs` command. Prefer a virtualenv:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install cluster-job-monitor
```

> If `pip install` fails with an SSL / "ssl module is not available" error,
> your default `python3` was built without OpenSSL. Use Homebrew's instead:
> `/opt/homebrew/bin/python3 -m venv .venv`.

Working from a checkout instead? `pip install -e ".[mcp,dev]"` and use
`cluster-jobs`. The legacy entrypoints `python run.py …` and
`python mcp_server.py` still work as thin shims.

## Quick look (no clusters needed)

```bash
cluster-jobs --demo          # live TUI with synthetic data
cluster-jobs --once --demo   # print one synthetic snapshot and exit
```

## Real setup

1. **Make sure each cluster is an SSH alias you can reach non-interactively.**
   In `~/.ssh/config`, e.g.:

   ```sshconfig
   Host mycluster
       HostName login.mycluster.example.edu
       User myuser
       # Reuse one connection so polling every 30s is fast and doesn't re-auth:
       ControlMaster auto
       ControlPath ~/.ssh/cm-%r@%h:%p
       ControlPersist 10m
   ```

   Test it: `ssh mycluster "squeue --me --noheader | head"` should return
   instantly with no password prompt.

2. **Create your config** from the template:

   ```bash
   cp clusters.example.json clusters.json
   ```

   Edit `clusters.json` — one entry per host. `ssh` is the `~/.ssh/config`
   alias; set `"local": true` for the machine you run the tool on (no SSH).
   Add `"minimized": true` to start a cluster collapsed (see below), and
   `"gpu_type": "A100"` if the scheduler doesn't say which GPU a cluster has
   (see [Free GPUs view](#free-gpus-view)).
   `clusters.json` is git-ignored.

   **Non-SLURM GPU box?** Add `"scheduler": "gpu"` to that host. Instead of
   `squeue` it runs `nvidia-smi` + `ps` and shows one row per GPU process —
   the run name (from a `--name`/`--run-name`/`--experiment` arg, else the
   script name), GPU memory used, elapsed time, and the owner — plus a GPU
   utilisation/memory line. Works through any login shell (fish, csh, …).

3. **Run it:**

   ```bash
   cluster-jobs                 # uses ./clusters.json
   cluster-jobs --config ~/my-clusters.json
   ```

   (`python run.py …` still works from a checkout.)

## Agent overview

For coding agents (or scripts) that need to decide *where* to launch a job,
there's a one-shot overview that answers, in a single call:

- how many jobs you have **queued / running**, per cluster and per partition,
- how many **CPUs and GPUs are still free** — broken down **by GPU type**
  (a100/h100/…) and with the largest free block on a **single node**,
- an **approximate queueing time**: SLURM's estimated start for your pending
  jobs, plus a per-partition pre-submission wait estimate, and
- your **compute budget** (granted / used / remaining) for clusters configured
  with an `"accounting"` source — so an agent can tell whether a submission
  would fit *before* it queues, not just whether GPUs are free.

```bash
cluster-jobs --overview          # human-readable capacity table
cluster-jobs --overview --json   # machine-readable JSON (for agents)
cluster-jobs --overview --demo --json   # try it with synthetic data
```

This is the only place the tool runs `sinfo` and a cluster-wide `squeue` (still
read-only). All of it is folded into the **same SSH round-trip** as
`squeue --me`, so an overview is one connection per host. The JSON shape:

```json
{
  "generated_at": 1718900000.0,
  "clusters": [
    {
      "name": "Snellius", "ok": true, "error": null, "kind": "slurm",
      "my_jobs": { "running": 2, "pending": 1 },
      "my_pending_jobs": [
        { "jobid": "8123460", "name": "sweep-7", "partition": "gpu_a100",
          "est_start": "2026-06-30T03:00:00" }
      ],
      "free":     { "cpus": 224, "gpus": 14 },
      "capacity": { "cpus": 768, "gpus": 48 },
      "gpu_summary": {
        "by_type": { "a100": { "free": 4, "total": 32 },
                     "h100": { "free": 10, "total": 16 } },
        "idle_nodes": 2, "max_free_per_node": 4, "queue_pending": 11
      },
      "partitions": [
        {
          "name": "gpu_a100", "my_running": 1, "my_pending": 2,
          "cpus":  { "free": 0, "alloc": 512, "total": 512 },
          "gpus":  {
            "free": 0, "alloc": 32, "total": 32,
            "by_type": { "a100": { "free": 0, "alloc": 32, "total": 32 } },
            "max_free_per_node": 0
          },
          "is_default": false,
          "nodes": { "idle": 0, "mixed": 0, "alloc": 8, "other": 0, "total": 8 },
          "queue": {
            "pending": 11, "running": 8,
            "soonest_free_sec": 9300,
            "wait_estimate": ">=2h35m (11 queued)"
          }
        }
      ],
      "budget": [
        { "account": "prjs0123", "source": "sacctmgr", "unit": "core-hours",
          "granted": 1000000.0, "used": 620000.0, "remaining": 380000.0,
          "pct_used": 0.62, "note": "" }
      ]
    }
  ]
}
```

Notes:
- `cpus.free` is sinfo's *idle* CPU count (down/drained nodes already excluded);
  `gpus.free` (and `by_type`/`max_free_per_node`) is counted only on usable
  nodes (idle/mixed/allocated). `max_free_per_node` tells you whether a
  multi-GPU job fits on one node.
- A node shared between partitions counts toward each partition's tally but is
  counted **once** in the cluster-level `free`/`capacity` totals. `is_default`
  flags the partition that untargeted (`sbatch` without `-p`) jobs land on.
- `gpu_summary` is the cluster-level GPU picture with shared nodes counted
  once: free/total per GPU model, GPU nodes with nothing running on them
  (`idle_nodes`), the most free GPUs on one node, and pending jobs of all
  users summed over the partitions. An untyped `gpu:N` GRES is named from the
  host's `"gpu_type"` config value, else from the node features, else `gpu`.
- `my_running`/`my_pending` and `my_pending_jobs[].est_start` come from
  `squeue --me` (`est_start` is SLURM's backfill estimate, `null` until it's
  computed). The per-partition `queue` block comes from a cluster-wide `squeue`
  (all users).
- `queue.wait_estimate` is a **hint, not a promise**: `immediate` when GPUs are
  free now, else `~<t>`/`>=<t>` derived from the soonest-finishing running job
  (`soonest_free_sec`) and the pending depth. It's optimistic — it doesn't model
  scheduler priority — so treat it as "ballpark".
- `budget` is **empty unless the host config sets `"accounting"`** (see below).
  Each entry carries a `source`: `"sacctmgr"` uses native SLURM accounting
  (`GrpTRESMins` + `sreport`, `unit: "core-hours"`) and is well-tested — but
  `granted`/`remaining` are `null` on sites that don't cap via `GrpTRESMins`
  (many bill externally); that's an absence of a cap, not a parse error.
  `"budget-overview"` wraps a SURF-specific script whose exact output format
  we could **not** verify, so its numbers are **best-effort** (flagged in
  `note`) — validate them against your cluster's real output before trusting
  them. Units differ between sources, so compare within a source, not across.

To enable it, add `"accounting"` to a host in `clusters.json`:

```json
{ "name": "Snellius", "ssh": "snellius", "accounting": "budget-overview" }
{ "name": "DAS6",     "ssh": "das6",     "accounting": "sacctmgr" }
```

Use `"sacctmgr"` (recommended) on any standard SLURM cluster; use
`"budget-overview"` for SURF clusters (e.g. Snellius) that track allocations
outside SLURM's own limits. Optional companions: `"accounting_account"` filters
to one account/project; `"accounting_args"` appends raw flags to
`budget-overview` (e.g. `"-p gpu"`).

### As an MCP tool

The same overview is exposed over MCP so an agent can call it natively, via a
thin wrapper that adds no new cluster access:

```bash
pip install "cluster-job-monitor[mcp]"     # installs the MCP SDK

# Register with Claude Code (point CLUSTER_MONITOR_CONFIG at your config):
claude mcp add cluster-monitor \
  -e CLUSTER_MONITOR_CONFIG=/abs/path/to/clusters.json \
  -- cluster-jobs-mcp
```

(`cluster-jobs-mcp` is installed with the `[mcp]` extra. Equivalents:
`python -m cluster_job_monitor.mcp_server`, or `python /abs/path/to/mcp_server.py`
from a source checkout.)

It serves two tools:

| tool               | returns                                                              |
|--------------------|----------------------------------------------------------------------|
| `cluster_overview` | the JSON above — free CPUs/GPUs + your jobs + budget, per cluster/part |
| `my_jobs`          | just your jobs per cluster (skips `sinfo`, lighter)                  |

## Keys

| key     | action                                          |
|---------|-------------------------------------------------|
| `r`     | refresh now                                     |
| `f`     | cycle state filter (all → running → …)          |
| `c`     | cycle cluster filter                            |
| `p`     | cycle partition filter                          |
| `/`     | search by job name (Enter applies)              |
| `1`–`9` | collapse / expand the cluster with that number  |
| `m`     | collapse / expand **all** clusters              |
| `g`     | open / close the **Free GPUs** summary          |
| `esc`   | clear all filters (or leave the Free GPUs view) |
| `q`     | quit                                            |

Each cluster shows a number (`1 ▾ Snellius`); press it to collapse that
cluster to a one-line summary (`▸`) and again to expand it. Start a cluster
collapsed by adding `"minimized": true` to its entry in `clusters.json`.

Auto-refresh interval is `refresh_seconds` in the config (default 30).

### Free GPUs view

Click **Free GPUs** in the top-right corner (or press `g`) for a one-row-per-
cluster answer to "where is there room right now?": GPU type, free / total
GPUs, whole free nodes, the most free GPUs on a single node, the queue depth
(pending jobs of all users) and your own jobs, sorted with the most free GPUs
first. Click the button again (now **Jobs**), or press `g` / `esc`, to go back.

![Free GPUs view — one row per cluster with GPU type, free GPUs and queue depth](docs/img/free-gpus.svg)

*Free GPUs view with synthetic demo data — try it with `cluster-jobs --demo`.*

| column        | meaning                                                         |
|---------------|-----------------------------------------------------------------|
| `GPU TYPE`    | the card model; on mixed clusters, free GPUs per model          |
| `FREE GPUS`   | free / total, with each node counted once                       |
| `WHOLE NODES` | GPU nodes with nothing running on them                          |
| `BEST NODE`   | most free GPUs on a single node (does a multi-GPU job fit?)     |
| `QUEUED`      | pending jobs of all users, summed over the partitions           |
| `MY JOBS`     | your own running / pending jobs there                           |

Free GPUs are a snapshot, not a promise: a long queue can claim them before
your job starts, so read `FREE GPUS` together with `QUEUED`.

This view needs `sinfo`, which the job list skips to stay light, so it is
collected when you open it and when you press `r` there — not on every tick.
The GPU type comes from the GRES type, or else from the node features
(`H100`, `nvidia_a100`, …). If a cluster advertises neither, it shows
`unknown`; name the card yourself with `"gpu_type": "A100"` on that host in
`clusters.json`.

## Layout

```
cluster-job-monitor/
  cluster_job_monitor/        # the import package (pip-installable)
    __init__.py               # public API: Job, Host, Partition, Snapshot, collect, …
    cli.py                    # entry point (--once, --overview, --json, --demo, --config)
    collector.py              # UI-agnostic: SSH + squeue/sinfo -> Snapshot dataclasses
    mcp_server.py             # MCP wrapper exposing the capacity overview to agents
    tui/app.py                # Textual app (live loop, filters, keybindings)
    tui/render.py             # Rich renderables (shared by TUI, --once, --overview)
    tui/sample.py             # synthetic snapshot for --demo
  run.py                      # back-compat shim -> cluster_job_monitor.cli:main
  mcp_server.py               # back-compat shim -> cluster_job_monitor.mcp_server:main
  clusters.example.json       # config template (copy to clusters.json)
  pyproject.toml              # packaging (hatchling) + pytest/coverage config
```

`cluster_job_monitor/collector.py` has **no third-party dependencies** and
returns a `Snapshot` whose `.to_dict()` is JSON-ready — that's the seam for a
future web/phone dashboard (push the dict to an authenticated endpoint and
render it in a browser), without changing the collector. Import it directly:
`from cluster_job_monitor import collect, build_overview, load_config`.

## Development

```bash
pip install -e ".[dev,mcp]"  # editable install with test + MCP deps
pytest                       # run the suite
pytest --cov --cov-report=term-missing   # with coverage (~94%)
```

Tests live in `tests/` and mock SSH/`subprocess`, so they run anywhere — no
cluster access needed. CI ([GitHub Actions](.github/workflows/ci.yml)) runs
them on Python 3.10–3.12 and reports coverage to Codecov.

## License

[MIT](LICENSE) © David R Wessels. You're free to use, modify, and redistribute
it; just keep the copyright notice and license text in any copies.
