"""Textual terminal dashboard for cross-cluster SLURM jobs (read-only)."""

from __future__ import annotations

import asyncio
import time
from typing import Callable, Optional

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Input, Static

from cluster_job_monitor.collector import (
    Snapshot, build_overview, collect, collect_overview,
)
from .render import (
    Filters, all_hosts, all_partitions, render_body, render_header,
    render_summary, render_summary_header,
)

# Order used when cycling the state filter with `f`.
_STATE_CYCLE = [None, "running", "pending", "other"]
# Label of the top-right button: it names the view a click switches to.
_TOGGLE_LABEL = {"jobs": "▦ Free GPUs", "gpus": "◂ Jobs"}


class JobMonitorApp(App):
    CSS = """
    Screen { background: $background; }
    #topbar { height: 1; }
    #header { height: 1; width: 1fr; padding: 0 1; }
    #view-toggle {
        height: 1; width: auto; min-width: 0; border: none; padding: 0 1;
        margin: 0 1 0 0; background: $accent; color: $text; text-style: bold;
    }
    #view-toggle:hover { background: $accent-lighten-1; }
    #body { padding: 0 1; }
    #search { dock: bottom; display: none; border: tall $accent; }
    #search.visible { display: block; }
    """

    BINDINGS = [
        Binding("r", "refresh", "Refresh"),
        Binding("f", "cycle_state", "State"),
        Binding("c", "cycle_host", "Cluster"),
        Binding("p", "cycle_partition", "Partition"),
        Binding("slash", "search", "Search"),
        Binding("m", "toggle_all_min", "Min all"),
        Binding("g", "toggle_view", "Free GPUs"),
        Binding("escape", "clear", "Clear filters"),
        Binding("q", "quit", "Quit"),
        *[Binding(str(n), f"toggle_min('{n}')", f"Min {n}", show=False)
          for n in range(1, 10)],
    ]

    def __init__(self, config: dict, collect_fn=collect,
                 overview_fn: Optional[Callable[[dict], dict]] = None) -> None:
        super().__init__()
        self.config = config
        self.collect_fn = collect_fn
        # The free-GPU view needs sinfo (capacity), which the live job poll
        # skips to stay light, so it has its own collector and is only run
        # when that view is opened or refreshed.
        if overview_fn is None:
            overview_fn = (collect_overview if collect_fn is collect
                           else lambda cfg: build_overview(collect_fn(cfg)))
        self.overview_fn = overview_fn
        self.view = "jobs"               # "jobs" | "gpus"
        self.overview: Optional[dict] = None
        self._overview_refreshing = False
        self.snapshot: Optional[Snapshot] = None
        self.filters = Filters()
        self._refreshing = False
        # Clusters collapsed to a one-line summary. Seeded from config
        # ("minimized": true), then toggled live with number keys / `m`.
        self.minimized: set[str] = {
            h["name"] for h in config.get("hosts", [])
            if h.get("minimized") and h.get("name")
        }

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static(id="header")
            yield Button(_TOGGLE_LABEL["jobs"], id="view-toggle")
        with VerticalScroll():
            yield Static(id="body")
        yield Input(placeholder="filter job name… (Enter to apply, Esc to close)",
                    id="search")

    def on_mount(self) -> None:
        self._render()
        interval = float(self.config.get("refresh_seconds", 30))
        self.set_interval(interval, self.refresh_data)
        self.set_interval(1.0, self._tick_header)  # keep "updated Xs ago" live
        self.call_after_refresh(self.refresh_data)

    # ---- data ---------------------------------------------------------- #
    async def refresh_data(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True
        self._render_header()
        try:
            self.snapshot = await asyncio.to_thread(self.collect_fn, self.config)
        except Exception as exc:  # never let a refresh crash the UI
            self.notify(f"collection failed: {exc}", severity="error")
        finally:
            self._refreshing = False
        self._render()

    async def refresh_overview(self) -> None:
        if self._overview_refreshing:
            return
        self._overview_refreshing = True
        self._render_header()
        try:
            self.overview = await asyncio.to_thread(self.overview_fn, self.config)
        except Exception as exc:  # never let a refresh crash the UI
            self.notify(f"capacity collection failed: {exc}", severity="error")
        finally:
            self._overview_refreshing = False
        self._render()

    # ---- rendering ----------------------------------------------------- #
    def _render(self) -> None:
        self._render_header()
        if self.view == "gpus":
            body = render_summary(self.overview)
        else:
            body = render_body(self.snapshot, self.filters, self.minimized)
        self.query_one("#body", Static).update(body)

    def _render_header(self) -> None:
        if self.view == "gpus":
            header = render_summary_header(self.overview, self._overview_refreshing)
        else:
            header = render_header(self.snapshot, self.filters, self._refreshing)
        self.query_one("#header", Static).update(header)

    def _tick_header(self) -> None:
        busy = self._overview_refreshing if self.view == "gpus" else self._refreshing
        if not busy:
            self._render_header()

    # ---- actions ------------------------------------------------------- #
    def action_refresh(self) -> None:
        if self.view == "gpus":
            self.run_worker(self.refresh_overview(), exclusive=False)
        else:
            self.run_worker(self.refresh_data(), exclusive=False)

    def action_toggle_view(self) -> None:
        """Switch between the job list and the free-GPU summary."""
        self.view = "jobs" if self.view == "gpus" else "gpus"
        self.query_one("#view-toggle", Button).label = _TOGGLE_LABEL[self.view]
        self.query_one(VerticalScroll).scroll_home(animate=False)
        self._render()
        if self.view == "gpus" and self._overview_is_stale():
            self.run_worker(self.refresh_overview(), exclusive=False)

    def _overview_is_stale(self) -> bool:
        if self.overview is None:
            return True
        age = time.time() - self.overview.get("generated_at", 0)
        return age > float(self.config.get("refresh_seconds", 30))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "view-toggle":
            self.set_focus(None)   # keep the single-key shortcuts working
            self.action_toggle_view()

    def action_cycle_state(self) -> None:
        i = _STATE_CYCLE.index(self.filters.state) if self.filters.state in _STATE_CYCLE else 0
        self.filters.state = _STATE_CYCLE[(i + 1) % len(_STATE_CYCLE)]
        self._render()

    def action_cycle_host(self) -> None:
        self.filters.host = _cycle(all_hosts(self.snapshot), self.filters.host)
        self._render()

    def action_cycle_partition(self) -> None:
        self.filters.partition = _cycle(
            all_partitions(self.snapshot), self.filters.partition
        )
        self._render()

    def action_toggle_min(self, num: str) -> None:
        hosts = self.snapshot.hosts if self.snapshot else []
        idx = int(num) - 1
        if 0 <= idx < len(hosts):
            name = hosts[idx].name
            self.minimized.symmetric_difference_update({name})
            self._render()

    def action_toggle_all_min(self) -> None:
        if not self.snapshot:
            return
        names = {h.name for h in self.snapshot.hosts}
        # If anything is currently expanded, collapse everything; else expand all.
        if names - self.minimized:
            self.minimized |= names
        else:
            self.minimized.clear()
        self._render()

    def action_search(self) -> None:
        box = self.query_one("#search", Input)
        box.add_class("visible")
        box.value = self.filters.search
        box.focus()

    def action_clear(self) -> None:
        if self.view == "gpus":      # Esc leaves the summary, filters untouched
            self.action_toggle_view()
            return
        self.filters = Filters()
        box = self.query_one("#search", Input)
        box.remove_class("visible")
        self._render()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.filters.search = event.value.strip()
        box = self.query_one("#search", Input)
        box.remove_class("visible")
        self.set_focus(None)
        self._render()


def _cycle(values: list[str], current: Optional[str]) -> Optional[str]:
    """Cycle None -> values[0] -> ... -> values[-1] -> None."""
    options: list[Optional[str]] = [None, *values]
    try:
        i = options.index(current)
    except ValueError:
        i = 0
    return options[(i + 1) % len(options)]
