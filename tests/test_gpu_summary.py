"""Tests for the free-GPU summary: GPU model detection, cluster-level totals,
the overview's gpu_summary block and its table rendering."""

from __future__ import annotations

import types

import pytest
from rich.console import Console

from cluster_job_monitor import collector
from cluster_job_monitor.collector import (
    Host, Job, Partition, Snapshot, build_overview, collect, gpu_model_from_features,
    parse_sinfo_output,
)
from cluster_job_monitor.tui.render import render_summary, render_summary_header
from cluster_job_monitor.tui.sample import make_demo_snapshot


def _job(state: str) -> Job:
    return Job(jobid="1", name="j", state=state, partition="batch", elapsed="0:00",
               time_limit="1:00:00", nodes=1, cpus=1, gpus=1, reason="",
               submit_time="")


def _text(renderable) -> str:
    console = Console(width=140, record=True, color_system=None)
    console.print(renderable)
    return console.export_text()


# --------------------------------------------------------------------------- #
# GPU model from node features
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("features,expected", [
    ("location=local,H100,GPU", "h100"),
    ("location=local,GPU,h100", "h100"),
    ("batch,gpu,nvidia_a100", "a100"),
    ("leaf05-02,pod05,pod05_1,rack-b,h100,liquid", "h100"),
    ("gpu_type=l40s,ib", "l40s"),
    ("a100-80gb", "a100"),
    ("rtx_a6000,avx512", "rtx_a6000"),
    ("gpu_gb200", "gb200"),
    # Site labels that merely look model-ish must not be read as a GPU.
    ("location=us-east-1", ""),
    ("pod04,pod04_2,liquid,cpu", ""),
    ("rack=a100", ""),               # key=value only counts for gpu* keys
    ("(null)", ""),
    ("", ""),
])
def test_gpu_model_from_features(features, expected):
    assert gpu_model_from_features(features) == expected


# --------------------------------------------------------------------------- #
# sinfo: labelling untyped GPUs, cluster-level totals
# --------------------------------------------------------------------------- #
_UNTYPED = (
    "node01 batch allocated 248/0/0/248 gpu:8 gpu:(null):8(IDX:0-7) location=local,H100,GPU\n"
    "node02 batch mixed 62/186/0/248 gpu:8 gpu:(null):3(IDX:0-2) location=local,H100,GPU\n"
    "node03 batch idle 0/248/0/248 gpu:8 gpu:(null):0(IDX:N/A) location=local,H100,GPU\n"
    "node03 backfill idle 0/248/0/248 gpu:8 gpu:(null):0(IDX:N/A) location=local,H100,GPU\n"
    "node04 batch drained 0/0/248/248 gpu:8 gpu:(null):0(IDX:N/A) location=local,H100,GPU\n"
)


def test_untyped_gres_is_labelled_from_node_features():
    parts, totals = parse_sinfo_output(_UNTYPED)
    batch = next(p for p in parts if p.name == "batch")
    assert batch.gpus_by_type == {"h100": {"free": 13, "alloc": 11, "total": 32}}
    # Counts are unchanged by the relabelling.
    assert (batch.gpus_total, batch.gpus_alloc, batch.gpus_free) == (32, 11, 13)
    # Cluster level: node03 sits in two partitions but counts once.
    assert totals["gpus_by_type"] == {"h100": {"free": 13, "total": 32}}
    assert totals["gpu_nodes_idle"] == 1          # drained node04 is not "free"
    assert totals["gpus_max_free_node"] == 8


def test_config_gpu_type_labels_untyped_gres_and_beats_features():
    parts, totals = parse_sinfo_output(_UNTYPED, gpu_type="A100")
    assert set(parts[0].gpus_by_type) == {"a100"}
    assert set(totals["gpus_by_type"]) == {"a100"}


def test_typed_gres_is_never_relabelled():
    text = "node01 gpu mixed 8/120/0/128 gpu:a100:4 gpu:a100:1 H100,GPU\n"
    parts, totals = parse_sinfo_output(text, gpu_type="l40s")
    assert parts[0].gpus_by_type == {"a100": {"free": 3, "alloc": 1, "total": 4}}
    assert totals["gpus_by_type"] == {"a100": {"free": 3, "total": 4}}


def test_gpus_per_node_fallback_is_labelled_from_features():
    text = ("node01 batch allocated 224/0/0/224 (null) (null) pod05,rack-b,h100\n"
            "node02 batch idle 0/224/0/224 (null) (null) pod05,rack-b,h100\n")
    parts, totals = parse_sinfo_output(text, gpus_per_node=8)
    assert parts[0].gpus_by_type == {"h100": {"free": 8, "alloc": 8, "total": 16}}
    assert totals["gpu_nodes_idle"] == 1


def test_sinfo_without_features_column_still_parses():
    # Six columns, as produced before the Features column existed.
    parts, totals = parse_sinfo_output("node01 gpu idle 0/64/0/64 gpu:4 gpu:0\n")
    assert parts[0].gpus_by_type == {"gpu": {"free": 4, "alloc": 0, "total": 4}}
    assert totals["gpu_nodes_idle"] == 1


def test_cpu_only_idle_nodes_are_not_whole_gpu_nodes():
    _, totals = parse_sinfo_output("node01 cpu idle 0/64/0/64 (null) (null) cpu\n")
    assert totals["gpu_nodes_idle"] == 0 and totals["gpus_by_type"] == {}


# --------------------------------------------------------------------------- #
# collect() -> Host -> overview
# --------------------------------------------------------------------------- #
def test_collect_fills_cluster_gpu_summary(monkeypatch):
    out = ("@@SINFO\n" + _UNTYPED +
           "@@QUEUE\nbatch|PENDING|4:00:00\nbatch|PENDING|4:00:00\n"
           "backfill|PENDING|1:00:00\nbatch|RUNNING|30:00\n")
    monkeypatch.setattr(collector.subprocess, "run", lambda argv, **k:
                        types.SimpleNamespace(returncode=0, stdout=out, stderr=""))
    snap = collect({"hosts": [{"name": "C", "ssh": "c"}]}, with_partitions=True)
    cluster = build_overview(snap)["clusters"][0]
    assert cluster["gpu_summary"] == {
        "by_type": {"h100": {"free": 13, "total": 32}},
        "idle_nodes": 1,
        "max_free_per_node": 8,
        "queue_pending": 3,
    }


def test_collect_passes_gpu_type_from_host_config(monkeypatch):
    out = "@@SINFO\nnode01 batch idle 0/8/0/8 gpu:8 gpu:0 location=x\n"
    monkeypatch.setattr(collector.subprocess, "run", lambda argv, **k:
                        types.SimpleNamespace(returncode=0, stdout=out, stderr=""))
    snap = collect({"hosts": [{"name": "C", "ssh": "c", "gpu_type": "A100"}]},
                   with_partitions=True)
    assert snap.hosts[0].gpus_by_type == {"a100": {"free": 8, "total": 8}}


def test_gpu_host_reports_its_card_model(monkeypatch):
    out = ("@@GPUS\nGPU-aaa, 0, NVIDIA GeForce RTX 3090, 0, 0, 24576\n@@PROCS\n")
    monkeypatch.setattr(collector.subprocess, "run", lambda argv, **k:
                        types.SimpleNamespace(returncode=0, stdout=out, stderr=""))
    snap = collect({"hosts": [{"name": "Box", "ssh": "b", "scheduler": "gpu"}]})
    host = snap.hosts[0]
    assert host.gpus_by_type == {"rtx 3090": {"free": 1, "total": 1}}
    assert host.gpu_nodes_idle == 1 and host.gpus_max_free_node == 1


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def _overview():
    return build_overview(Snapshot(generated_at=1.0, hosts=[
        Host(name="Small", gpus_free=3, gpus_total=40,
             gpus_by_type={"h100": {"free": 3, "total": 40}},
             gpus_max_free_node=2,
             partitions=[Partition(name="batch", queue_pending=453)]),
        Host(name="Roomy", gpus_free=263, gpus_total=3928,
             gpus_by_type={"gpu": {"free": 263, "total": 3928}},
             gpu_nodes_idle=2, gpus_max_free_node=7,
             partitions=[Partition(name="batch", queue_pending=119),
                         Partition(name="backfill", queue_pending=160)]),
        Host(name="CpuOnly"),
        Host(name="Down", ok=False, error="timed out after 45s"),
    ]))


def test_render_summary_orders_by_free_gpus_and_shows_types():
    text = _text(render_summary(_overview()))
    assert "GPU TYPE" in text and "WHOLE NODES" in text and "QUEUED" in text
    rows = [ln for ln in text.splitlines() if ln.startswith("●")]
    assert [r.split()[1] for r in rows] == ["Roomy", "Small", "CpuOnly", "Down"]
    roomy, small, cpu_only, down = rows
    assert "263/3928" in roomy and "unknown" in roomy and "279" in roomy
    assert "H100" in small and "3/40" in small and "453" in small
    assert "no GPU nodes" in cpu_only
    assert '"gpu_type"' in text                  # hint for the unknown model
    assert "unreachable" in down
    assert "Down: timed out after 45s" in text   # full error, below the table


def test_render_summary_lists_free_per_model_on_mixed_clusters():
    text = _text(render_summary(build_overview(make_demo_snapshot())))
    assert "A100 4" in text and "H100 10" in text
    assert "RTX4090" in text
    assert '"gpu_type"' not in text              # every model is known


def test_render_summary_keeps_every_column_on_a_narrow_terminal():
    # A long ssh error used to sit in a table cell and squeeze the numeric
    # columns out entirely, even at 100 columns.
    ov = build_overview(Snapshot(generated_at=1.0, hosts=[
        Host(name="Roomy cluster with a long name", gpus_free=263, gpus_total=3928,
             gpus_by_type={"a100": {"free": 200, "total": 3000},
                           "h100": {"free": 63, "total": 928}},
             gpu_nodes_idle=2, gpus_max_free_node=7,
             jobs=[_job("RUNNING"), _job("PENDING")]),
        Host(name="Down", ok=False,
             error="ssh: connect to host lisa port 22: Operation timed out"),
    ]))
    console = Console(width=80, record=True, color_system=None)
    console.print(render_summary(ov))
    text = console.export_text()
    for header in ("GPU TYPE", "FREE GPUS", "WHOLE NODES", "BEST NODE",
                   "QUEUED", "MY JOBS"):
        assert header in text
    assert "263/3928" in text and "1 run 1 pend" in text
    assert "Operation timed out" in text
    assert all(len(line) <= 80 for line in text.splitlines())


def test_render_summary_before_first_collection():
    assert "Collecting" in _text(render_summary(None))
    assert "collecting" in _text(render_summary_header(None, refreshing=True))


def test_render_summary_header_totals_reachable_clusters():
    text = _text(render_summary_header(_overview(), refreshing=False))
    assert "266 free" in text and "of 3968" in text
