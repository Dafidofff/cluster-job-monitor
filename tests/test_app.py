"""Tests for the Textual app: filters and the collapsible-cluster feature."""

from __future__ import annotations

from cluster_job_monitor.tui.app import JobMonitorApp, _cycle
from cluster_job_monitor.tui.sample import make_demo_snapshot


def test_cycle_helper():
    assert _cycle(["a", "b"], None) == "a"
    assert _cycle(["a", "b"], "a") == "b"
    assert _cycle(["a", "b"], "b") is None      # wraps back to "show all"


def test_minimized_seeded_from_config():
    cfg = {"hosts": [
        {"name": "Keep", "ssh": "k"},
        {"name": "Hide", "ssh": "h", "minimized": True},
    ]}
    app = JobMonitorApp(cfg)
    assert app.minimized == {"Hide"}


def _demo_app():
    return JobMonitorApp({"refresh_seconds": 5, "hosts": []},
                         collect_fn=make_demo_snapshot)


async def test_filters_cycle_and_search():
    app = _demo_app()
    async with app.run_test(size=(135, 45)) as pilot:
        await app.refresh_data()
        await pilot.pause()
        assert app.snapshot is not None and len(app.snapshot.hosts) == 5

        await pilot.press("f")            # state filter -> running
        assert app.filters.state == "running"
        await pilot.press("c")            # cluster filter -> first host
        assert app.filters.host == app.snapshot.hosts[0].name
        await pilot.press("p")            # partition filter -> some partition
        assert app.filters.partition is not None

        await pilot.press("slash")        # open search
        from textual.widgets import Input
        box = app.query_one("#search", Input)
        box.value = "diffusion"
        await box.action_submit()
        await pilot.pause()
        assert app.filters.search == "diffusion"

        await pilot.press("escape")       # clear all filters
        assert app.filters.label() == "none"


async def test_minimise_toggles():
    app = _demo_app()
    async with app.run_test(size=(135, 45)) as pilot:
        await app.refresh_data()
        await pilot.pause()
        names = [h.name for h in app.snapshot.hosts]

        await pilot.press("2")            # collapse host #2
        assert app.minimized == {names[1]}
        await pilot.press("2")            # expand host #2
        assert app.minimized == set()

        await pilot.press("m")            # collapse all
        assert app.minimized == set(names)
        await pilot.press("m")            # expand all
        assert app.minimized == set()


async def test_minimise_out_of_range_is_noop():
    app = _demo_app()
    async with app.run_test(size=(135, 45)) as pilot:
        await app.refresh_data()
        await pilot.pause()
        await pilot.press("9")            # only 5 hosts -> ignored
        assert app.minimized == set()


async def test_manual_refresh_action():
    app = _demo_app()
    async with app.run_test(size=(135, 45)) as pilot:
        await pilot.press("r")
        await pilot.pause()
        assert app.snapshot is not None


# --------------------------------------------------------------------------- #
# Free-GPU summary view (button top right, or `g`)
# --------------------------------------------------------------------------- #
def _body_text(app) -> str:
    """What is on screen, as plain text (from Textual's SVG screenshot)."""
    import html
    import re
    svg = app.export_screenshot()
    return html.unescape(re.sub(r"<[^>]+>", "", svg)).replace("\xa0", " ")


async def test_button_click_opens_free_gpu_view_and_back():
    from textual.widgets import Button
    app = _demo_app()
    async with app.run_test(size=(135, 45)) as pilot:
        await app.refresh_data()
        await pilot.pause()
        button = app.query_one("#view-toggle", Button)
        assert app.view == "jobs" and "Free GPUs" in str(button.label)

        await pilot.click("#view-toggle")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.view == "gpus" and "Jobs" in str(button.label)
        assert app.overview is not None          # collected on first open
        assert app.focused is None               # shortcuts keep working
        text = _body_text(app)
        assert "GPU TYPE" in text and "RTX4090" in text

        # A Button ignores clicks during its 0.2s press animation.
        await pilot.pause(button.active_effect_duration + 0.1)
        await pilot.click("#view-toggle")
        await pilot.pause()
        assert app.view == "jobs"
        assert "diffusion-pretrain" in _body_text(app)


async def test_g_key_toggles_and_escape_leaves_without_clearing_filters():
    app = _demo_app()
    async with app.run_test(size=(135, 45)) as pilot:
        await app.refresh_data()
        await pilot.press("f")                   # a filter set in the job view
        await pilot.press("g")
        await app.workers.wait_for_complete()
        assert app.view == "gpus"
        await pilot.press("escape")
        assert app.view == "jobs"
        assert app.filters.state == "running"    # Esc only left the summary
        await pilot.press("escape")
        assert app.filters.label() == "none"


async def test_free_gpu_view_collects_lazily_and_refreshes_on_r():
    calls = []

    def overview_fn(cfg):
        calls.append(cfg)
        from cluster_job_monitor.collector import build_overview
        return build_overview(make_demo_snapshot())

    app = JobMonitorApp({"refresh_seconds": 30, "hosts": []},
                        collect_fn=make_demo_snapshot, overview_fn=overview_fn)
    async with app.run_test(size=(135, 45)) as pilot:
        await app.refresh_data()
        assert calls == []                       # job view never pays for sinfo
        await pilot.press("g")
        await app.workers.wait_for_complete()
        assert len(calls) == 1
        await pilot.press("g")                   # back to jobs
        await pilot.press("g")                   # reopen: data still fresh
        await app.workers.wait_for_complete()
        assert len(calls) == 1
        await pilot.press("r")                   # explicit refresh in the view
        await app.workers.wait_for_complete()
        assert len(calls) == 2


async def test_free_gpu_view_survives_a_failing_collection():
    def boom(cfg):
        raise RuntimeError("ssh exploded")

    app = JobMonitorApp({"refresh_seconds": 30, "hosts": []},
                        collect_fn=make_demo_snapshot, overview_fn=boom)
    async with app.run_test(size=(135, 45)) as pilot:
        await pilot.press("g")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.view == "gpus" and app.overview is None
        assert "Collecting" in _body_text(app) or "no data" in _body_text(app)
