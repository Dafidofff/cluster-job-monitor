"""Rich renderables shared by the Textual app and the ``--once`` text mode.

Keeping the rendering here (pure: snapshot + filters -> Rich renderable) means
the live TUI and the one-shot print produce identical-looking output.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

from rich.box import ROUNDED
from rich.console import Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from cluster_job_monitor.collector import Host, Job, Snapshot

# Bucket -> (label colour, chip style)
_STATE_STYLE = {
    "running": "bold green",
    "pending": "bold yellow",
    "other": "bold cyan",
}
_DOT = "●"  # ●


@dataclass
class Filters:
    """Active view filters. None / empty means 'show all'."""

    state: Optional[str] = None      # 'running' | 'pending' | 'other'
    host: Optional[str] = None       # host name
    partition: Optional[str] = None  # partition name
    search: str = ""                 # case-insensitive substring of job name

    def label(self) -> str:
        bits = []
        if self.state:
            bits.append(f"state={self.state}")
        if self.host:
            bits.append(f"cluster={self.host}")
        if self.partition:
            bits.append(f"part={self.partition}")
        if self.search:
            bits.append(f"search='{self.search}'")
        return "  ".join(bits) if bits else "none"

    def match(self, job: Job) -> bool:
        if self.state and job.bucket != self.state:
            return False
        if self.partition and job.partition != self.partition:
            return False
        if self.search and self.search.lower() not in job.name.lower():
            return False
        return True


def _progress_bar(frac: Optional[float], width: int = 12) -> Text:
    if frac is None:
        return Text("  no limit", style="dim")
    filled = int(round(frac * width))
    filled = max(0, min(width, filled))
    style = "green" if frac < 0.75 else "yellow" if frac < 0.95 else "red"
    bar = Text()
    bar.append("█" * filled, style=style)
    bar.append("░" * (width - filled), style="grey37")
    bar.append(f" {int(frac * 100):>3d}%", style=style)
    return bar


def _fmt_mem(mb: Optional[int]) -> str:
    if not mb:
        return ""
    return f"{mb / 1024:.1f}G" if mb >= 1024 else f"{mb}M"


def _resources(job: Job) -> Text:
    t = Text()
    # GPU-process view (non-SLURM hosts): show GPU count + memory used.
    if job.gpu_mem_mb is not None:
        t.append(f"{job.gpus}", style="bold magenta")
        t.append("gpu ", style="magenta")
        t.append(_fmt_mem(job.gpu_mem_mb), style="grey70")
        return t
    t.append(f"{job.nodes}n ", style="grey70")
    t.append(f"{job.cpus}c", style="grey70")
    if job.gpus:
        t.append(f" {job.gpus}", style="bold magenta")
        t.append("gpu", style="magenta")
    return t


def _jobs_table(jobs: list[Job]) -> Table:
    table = Table(
        box=None, expand=True, pad_edge=False, show_edge=False,
        header_style="dim", padding=(0, 1),
    )
    table.add_column("", width=2)                       # state dot
    table.add_column("JOB ID", style="grey50", no_wrap=True)
    table.add_column("NAME", ratio=2, no_wrap=True, overflow="ellipsis")
    table.add_column("PART", style="grey70", no_wrap=True)
    table.add_column("RES", no_wrap=True)
    table.add_column("ELAPSED / LIMIT", no_wrap=True)
    table.add_column("INFO", ratio=1, no_wrap=True, overflow="ellipsis")

    for job in jobs:
        style = _STATE_STYLE.get(job.bucket, "white")
        dot = Text(_DOT, style=style)
        if job.bucket == "running":
            if job.progress is not None:
                time_cell: RenderableType = _progress_bar(job.progress)
            elif job.elapsed:
                time_cell = Text(job.elapsed, style="dim")
            else:
                time_cell = Text("running", style="dim")
            info = Text(job.user or job.state.title(), style=style)
        elif job.bucket == "pending":
            time_cell = Text(f"limit {job.time_limit}", style="dim")
            info = Text(job.reason or "Pending", style="yellow")
        else:
            time_cell = Text(job.elapsed or "-", style="dim")
            info = Text(job.state.title(), style=style)
        table.add_row(
            dot, job.jobid, job.name, job.partition,
            _resources(job), time_cell, info,
        )
    return table


def _summary_text(host: Host) -> Text:
    """Compact per-host counts, shared by the expanded subtitle and the
    collapsed one-liner so the two views never drift."""
    t = Text()
    t.append(f"{host.running} run", style="green")
    if host.kind != "gpu":
        t.append("  ")
        t.append(f"{host.pending} pend", style="yellow")
    if host.other:
        t.append("  ")
        t.append(f"{host.other} other", style="cyan")
    if host.cpus_in_use:
        t.append("   ")
        t.append(f"{host.cpus_in_use} cpu", style="grey70")
    if host.gpus_in_use and host.kind != "gpu":
        t.append("  ")
        t.append(f"{host.gpus_in_use} gpu", style="magenta")
    if host.note:
        t.append("   ")
        t.append(host.note, style="grey62")
    return t


def _host_collapsed(host: Host, index: int) -> Text:
    """A minimised cluster: one line, no job table."""
    t = Text()
    t.append(f"{index} ▸ ", style="grey50")
    t.append(f"{_DOT} ", style="green" if host.ok else "red")
    t.append(host.name, style="bold")
    if not host.ok:
        t.append(f"   unreachable — {host.error}", style="red")
    else:
        t.append("   ")
        t.append_text(_summary_text(host))
    return t


def _host_panel(host: Host, jobs: list[Job], index: int) -> Panel:
    title = Text()
    title.append(f"{index} ▾ ", style="grey50")
    title.append(f"{_DOT} ", style="green" if host.ok else "red")
    title.append(host.name, style="bold")

    subtitle = _summary_text(host)

    if not host.ok:
        body: RenderableType = Text(f"unreachable — {host.error}", style="red")
    elif not jobs:
        if host.kind == "gpu":
            body = Text("no jobs match" if host.jobs else "GPU idle — no compute processes",
                        style="dim italic")
        else:
            body = Text("no jobs match" if host.jobs else "no jobs queued",
                        style="dim italic")
    else:
        body = _jobs_table(jobs)

    border = "green" if host.ok else "red"
    return Panel(
        body, title=title, subtitle=subtitle, subtitle_align="left",
        title_align="left", box=ROUNDED, border_style=border, padding=(0, 1),
    )


def render_header(snapshot: Optional[Snapshot], filters: Filters,
                  refreshing: bool) -> Text:
    t = Text()
    t.append("  CLUSTER JOBS  ", style="bold reverse")
    t.append("   ")
    if snapshot is None:
        t.append("loading…", style="dim")
        return t

    t.append(f"{snapshot.total_running} running", style="bold green")
    t.append("   ")
    t.append(f"{snapshot.total_pending} pending", style="bold yellow")
    t.append("      ")

    age = time.time() - snapshot.generated_at
    age_style = "green" if age < 60 else "yellow" if age < 180 else "red"
    when = "just now" if age < 2 else f"{int(age)}s ago"
    t.append("updated ", style="dim")
    t.append(when, style=age_style)
    if refreshing:
        t.append("  ↻ refreshing", style="cyan")

    t.append("      filter: ", style="dim")
    t.append(filters.label(), style="grey70")
    return t


def render_body(snapshot: Optional[Snapshot], filters: Filters,
                minimized: Optional[set[str]] = None) -> RenderableType:
    if snapshot is None:
        return Text("\n  Connecting to clusters…", style="dim")
    if not snapshot.hosts:
        return Text("\n  No hosts configured.", style="dim")

    minimized = minimized or set()
    items: list[RenderableType] = []
    # Enumerate before filtering so the index next to each cluster is stable.
    for index, host in enumerate(snapshot.hosts, 1):
        if filters.host and host.name != filters.host:
            continue
        if host.name in minimized:
            items.append(_host_collapsed(host, index))
        else:
            jobs = [j for j in host.jobs if filters.match(j)]
            items.append(_host_panel(host, jobs, index))
    if not items:
        return Text("\n  No clusters match the current filter.", style="dim")
    return Group(*items)


def all_partitions(snapshot: Optional[Snapshot]) -> list[str]:
    if snapshot is None:
        return []
    parts = {j.partition for h in snapshot.hosts for j in h.jobs if j.partition}
    return sorted(parts)


def all_hosts(snapshot: Optional[Snapshot]) -> list[str]:
    if snapshot is None:
        return []
    return [h.name for h in snapshot.hosts]


# --------------------------------------------------------------------------- #
# Capacity overview (human view of build_overview())
# --------------------------------------------------------------------------- #
def _free_cell(free: int, total: int) -> Text:
    """Colour a free/total figure green→yellow→red as it fills up."""
    t = Text()
    if total <= 0:
        t.append("—", style="dim")
        return t
    frac_free = free / total
    style = "bold green" if frac_free >= 0.34 else "bold yellow" if frac_free > 0 else "bold red"
    t.append(str(free), style=style)
    t.append(f"/{total}", style="grey50")
    return t


def _gpu_types_cell(gpus: dict) -> Text:
    """Per-type free GPUs, e.g. 'a100:4 h100:6'. Names the GPU even when there's
    just one type (knowing it's a100 vs h100 matters)."""
    by_type = gpus.get("by_type") or {}
    typed = [(k, v) for k, v in by_type.items() if v.get("total", 0) > 0]
    if not typed:
        return Text("—", style="dim")
    t = Text()
    for i, (typ, v) in enumerate(sorted(typed)):
        if i:
            t.append(" ")
        free = v.get("free", 0)
        t.append(f"{typ}:", style="grey62")
        t.append(str(free), style="green" if free else "red")
    return t


def _wait_cell(queue: dict) -> Text:
    """Colour the wait estimate: immediate=green, an estimate=yellow, else dim."""
    est = (queue or {}).get("wait_estimate", "unknown")
    if est == "immediate":
        return Text("immediate", style="bold green")
    if est == "unknown":
        return Text("—", style="dim")
    return Text(est, style="yellow")


def _partitions_table(partitions: list[dict]) -> Table:
    table = Table(
        box=None, expand=True, pad_edge=False, show_edge=False,
        header_style="dim", padding=(0, 1),
    )
    table.add_column("PARTITION", style="grey70", no_wrap=True)
    table.add_column("GPUS FREE", no_wrap=True)
    table.add_column("BY TYPE", no_wrap=True)
    table.add_column("1-NODE", no_wrap=True, justify="right")
    table.add_column("CPUS FREE", no_wrap=True)
    table.add_column("WAIT", no_wrap=True)
    table.add_column("MY JOBS", no_wrap=True)
    for p in partitions:
        cpus, gpus = p["cpus"], p["gpus"]
        mine = Text()
        if p["my_running"]:
            mine.append(f"{p['my_running']} run", style="green")
        if p["my_pending"]:
            if mine:
                mine.append(" ")
            mine.append(f"{p['my_pending']} pend", style="yellow")
        if not mine:
            mine.append("—", style="dim")
        pocket = gpus.get("max_free_per_node", 0)
        table.add_row(
            p["name"],
            _free_cell(gpus["free"], gpus["total"]),
            _gpu_types_cell(gpus),
            (Text(str(pocket), style="cyan") if pocket else Text("—", style="dim")),
            _free_cell(cpus["free"], cpus["total"]),
            _wait_cell(p.get("queue")),
            mine,
        )
    return table


def _pending_eta_text(my_pending: list[dict]) -> Optional[Text]:
    """One line listing your pending jobs and SLURM's estimated start, if any."""
    with_eta = [j for j in (my_pending or []) if j.get("est_start")]
    if not with_eta:
        return None
    t = Text()
    t.append("pending ETA: ", style="dim")
    for i, j in enumerate(with_eta[:4]):
        if i:
            t.append("  ")
        t.append(f"{j['name']}", style="yellow")
        t.append(f" → {j['est_start']}", style="grey62")
    if len(with_eta) > 4:
        t.append(f"  (+{len(with_eta) - 4} more)", style="dim")
    return t


_NO_SINFO_HINT = ("no capacity data — sinfo unavailable or too slow "
                  "(set \"partitions\" for this host to narrow it)")


def render_overview(overview: dict) -> RenderableType:
    """Render build_overview() output as one panel per cluster."""
    clusters = overview.get("clusters", [])
    if not clusters:
        return Text("\n  No clusters configured.", style="dim")
    items: list[RenderableType] = []
    for c in clusters:
        title = Text()
        title.append(f"{_DOT} ", style="green" if c["ok"] else "red")
        title.append(c["name"], style="bold")

        subtitle = Text()
        free, cap = c["free"], c["capacity"]
        subtitle.append("free ", style="dim")
        subtitle.append_text(_free_cell(free["cpus"], cap["cpus"]))
        subtitle.append(" cpu  ", style="grey50")
        subtitle.append_text(_free_cell(free["gpus"], cap["gpus"]))
        subtitle.append(" gpu", style="grey50")
        jobs = c["my_jobs"]
        subtitle.append(f"   {jobs['running']} run", style="green")
        subtitle.append(f"  {jobs['pending']} pend", style="yellow")

        if not c["ok"]:
            body: RenderableType = Text(f"unreachable — {c['error']}", style="red")
        elif c["partitions"]:
            extras = [_pending_eta_text(c.get("my_pending_jobs"))]
            if c["kind"] != "gpu" and not cap["cpus"]:
                # Rows exist only because the user's jobs name them: sinfo
                # itself returned nothing (missing, or cut off by its cap).
                extras.append(Text(_NO_SINFO_HINT, style="dim italic"))
            body = Group(_partitions_table(c["partitions"]),
                         *[e for e in extras if e])
        elif c["kind"] == "gpu":
            body = Text("GPU host — see free/total above", style="dim italic")
        else:
            body = Text(_NO_SINFO_HINT, style="dim italic")

        items.append(Panel(
            body, title=title, subtitle=subtitle, subtitle_align="left",
            title_align="left", box=ROUNDED,
            border_style="green" if c["ok"] else "red", padding=(0, 1),
        ))
    return Group(*items)


# --------------------------------------------------------------------------- #
# Free-GPU summary (one row per cluster; the TUI's "Free GPUs" view)
# --------------------------------------------------------------------------- #
# Footer legend, one "term  explanation" line each.
_SUMMARY_LEGEND = [
    ("ORDER", "most free GPUs first"),
    ("WHOLE NODES", "GPU nodes with nothing running"),
    ("BEST NODE", "most free GPUs on one node"),
    ("QUEUED", "pending jobs of all users"),
]


_UNKNOWN_TYPE_HINT = ("unknown", 'the scheduler does not name the GPU; set '
                      '"gpu_type" for that host in clusters.json to label it')


def _summary_legend(rows: list) -> Table:
    """The footer as an aligned two-column list instead of one long line."""
    legend = Table.grid(padding=(0, 3))
    legend.add_column(style="grey62", no_wrap=True)
    legend.add_column(style="dim italic")
    for term, meaning in rows:
        legend.add_row(term, meaning)
    return legend


def _summary_type_cell(by_type: dict) -> Text:
    """GPU model(s) of a cluster. With several models, show free per model."""
    typed = sorted((k, v) for k, v in (by_type or {}).items()
                   if v.get("total", 0) > 0)
    if not typed:
        return Text("—", style="dim")
    if len(typed) == 1:
        name = typed[0][0]
        # 'gpu' is the placeholder for a card the scheduler doesn't name.
        return (Text("unknown", style="dim") if name == "gpu"
                else Text(name.upper(), style="bold magenta"))
    t = Text()
    for i, (name, v) in enumerate(typed):
        if i:
            t.append("  ")
        free = v.get("free", 0)
        t.append(name.upper(), style="bold magenta")
        t.append(f" {free}", style="green" if free else "red")
    return t


def _count_cell(n: int, good: str = "bold green") -> Text:
    return Text(str(n), style=good) if n else Text("0", style="dim")


def render_summary_header(overview: Optional[dict], refreshing: bool) -> Text:
    t = Text()
    t.append("  FREE GPUS  ", style="bold reverse")
    t.append("   ")
    if overview is None:
        t.append("collecting…" if refreshing else "no data yet", style="dim")
        return t
    clusters = [c for c in overview.get("clusters", []) if c["ok"]]
    free = sum(c["free"]["gpus"] for c in clusters)
    total = sum(c["capacity"]["gpus"] for c in clusters)
    t.append(f"{free} free", style="bold green" if free else "bold red")
    t.append(f" of {total}", style="grey70")
    t.append("      ")
    age = time.time() - overview.get("generated_at", time.time())
    age_style = "green" if age < 120 else "yellow" if age < 600 else "red"
    when = "just now" if age < 2 else f"{int(age)}s ago" if age < 120 \
        else f"{int(age // 60)}m ago"
    t.append("updated ", style="dim")
    t.append(when, style=age_style)
    if refreshing:
        t.append("  ↻ refreshing", style="cyan")
    t.append("      r refresh · g / esc back", style="dim")
    return t


def render_summary(overview: Optional[dict]) -> RenderableType:
    """One row per cluster: GPU model, free GPUs, whole nodes, queue depth."""
    if overview is None:
        return Text("\n  Collecting free capacity from every cluster…", style="dim")
    clusters = overview.get("clusters", [])
    if not clusters:
        return Text("\n  No clusters configured.", style="dim")

    table = Table(
        box=None, expand=True, pad_edge=False, show_edge=False,
        header_style="dim", padding=(0, 1),
    )
    # Only the two name columns may wrap: Rich shrinks wrappable columns first,
    # so on a narrow terminal a long cluster name folds onto a second line
    # instead of the figures (and the status dot) being cut off.
    table.add_column("", width=1)
    table.add_column("CLUSTER", style="bold")
    table.add_column("GPU TYPE")
    table.add_column("FREE GPUS", no_wrap=True)
    table.add_column("WHOLE NODES", no_wrap=True, justify="right")
    table.add_column("BEST NODE", no_wrap=True, justify="right")
    table.add_column("QUEUED", no_wrap=True, justify="right")
    table.add_column("MY JOBS", no_wrap=True)

    # Reachable clusters with the most free GPUs first; unreachable ones last.
    ordered = sorted(clusters, key=lambda c: (not c["ok"], -c["free"]["gpus"],
                                              -c["capacity"]["gpus"]))
    errors: list[RenderableType] = []
    for c in ordered:
        dot = Text(_DOT, style="green" if c["ok"] else "red")
        if not c["ok"]:
            # The error text goes below the table: in a cell it would stretch
            # its column and squeeze the others out on a narrow terminal.
            table.add_row(dot, c["name"], Text("unreachable", style="red"))
            errors.append(Text(f"{c['name']}: {c['error']}", style="red"))
            continue
        gs = c.get("gpu_summary") or {}
        total = c["capacity"]["gpus"]
        mine = Text()
        jobs = c["my_jobs"]
        if jobs["running"]:
            mine.append(f"{jobs['running']} run", style="green")
        if jobs["pending"]:
            if mine:
                mine.append(" ")
            mine.append(f"{jobs['pending']} pend", style="yellow")
        if not mine:
            mine.append("—", style="dim")
        if total <= 0:
            table.add_row(dot, c["name"], Text("no GPU nodes", style="dim"),
                          Text("—", style="dim"), "", "", "", mine)
            continue
        queued = (Text("—", style="dim") if c["kind"] == "gpu"
                  else _count_cell(gs.get("queue_pending", 0), good="yellow"))
        table.add_row(
            dot, c["name"],
            _summary_type_cell(gs.get("by_type")),
            _free_cell(c["free"]["gpus"], total),
            _count_cell(gs.get("idle_nodes", 0)),
            _count_cell(gs.get("max_free_per_node", 0), good="cyan"),
            queued,
            mine,
        )
    legend = list(_SUMMARY_LEGEND)
    if any(c["ok"] and set((c.get("gpu_summary") or {}).get("by_type") or {}) == {"gpu"}
           for c in clusters):
        legend.append(_UNKNOWN_TYPE_HINT)
    return Group(Text(""), table, Text(""), *errors, *([Text("")] if errors else []),
                 _summary_legend(legend))
