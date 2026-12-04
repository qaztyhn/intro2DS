"""Shared Colab benchmark tables and interactive charts for M1 and M2."""
import json
import math
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

MEMBERS = ("24120027", "24120046", "24120058", "24120085")
DATA = Path(__file__).parent / "data"
FILES = {"m1": DATA / "m1_colab_time_ram.json", "m2": DATA / "benchmarks" / "m2_results.json"}


def load_runs(milestone):
    data = json.loads(FILES[milestone].read_text(encoding="utf-8"))
    if data["schema_version"] != 2 or data["milestone"] != milestone:
        raise ValueError("Sai schema benchmark Colab")
    if data["environment"] != "Google Colab CPU":
        raise ValueError("Bảng benchmark chỉ nhận phép đo Google Colab CPU")
    indexed = {}
    for run in data["runs"]:
        member = str(run["member"])
        if member not in MEMBERS or member in indexed:
            raise ValueError(f"Range không hợp lệ hoặc trùng: {member}")
        if run["input_count"] != 5000:
            raise ValueError("Benchmark toàn range cần đúng 5.000 ID")
        for key in ("wall_seconds", "rss_peak_bytes", "output_bytes", "paper_wall_seconds",
                    "discovery_wall_seconds", "rss_mean_bytes", "disk_peak_bytes"):
            value = run.get(key)
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0):
                raise ValueError(f"{member}: {key} phải là số dương hoặc null")
        mean, peak = run.get("rss_mean_bytes"), run.get("rss_peak_bytes")
        if mean is not None and peak is not None and mean > peak:
            raise ValueError(f"{member}: RAM trung bình không được vượt RAM cực đại")
        if run.get("paper_wall_seconds") is not None and not run.get("paper_arxiv_id"):
            raise ValueError(f"{member}: cần ID của bài được đo thời gian riêng")
        indexed[member] = run
    if set(indexed) != set(MEMBERS):
        raise ValueError("Cần giữ đủ bốn range trong mẫu benchmark")
    return [indexed[member] for member in MEMBERS]


def metric(run, key):
    if key == "mean_seconds_per_publication":
        wall = run["wall_seconds"]
        return wall / run["input_count"] if wall is not None else None
    return run.get(key)


def converted(run, key, divisor=1):
    value = metric(run, key)
    return value / divisor if value is not None else None


def table(runs, milestone, section="all"):
    if section not in ("all", "time", "resources"):
        raise ValueError("Bảng benchmark cần section all, time hoặc resources")
    rows = []
    for run in runs:
        row = {"Range": run["member"], "Cỡ tập ID": run["input_count"]}
        if section in ("all", "time"):
            row.update({"Wall time (giây)": run["wall_seconds"],
                        "Wall time (giờ)": converted(run, "wall_seconds", 3600),
                        "Trung bình (giây/bài)": metric(run, "mean_seconds_per_publication")})
            if milestone == "m1":
                row.update({"Discovery (giây)": run.get("discovery_wall_seconds"),
                            "Bài đo riêng": run.get("paper_arxiv_id"),
                            "Thời gian bài đo riêng (giây)": run.get("paper_wall_seconds")})
        if section in ("all", "resources"):
            row["RAM RSS cực đại (MiB)"] = converted(run, "rss_peak_bytes", 2**20)
            if milestone == "m1":
                row.update({"RAM RSS trung bình (MiB)": converted(run, "rss_mean_bytes", 2**20),
                            "Đĩa cực đại (GiB)": converted(run, "disk_peak_bytes", 2**30),
                            "Đầu ra (GiB)": converted(run, "output_bytes", 2**30)})
            else:
                row["Đầu ra (MiB)"] = converted(run, "output_bytes", 2**20)
        rows.append(row)
    frame = pd.DataFrame(rows)
    formats = {name: "{:,.2f}" for name in frame.columns
               if name not in ("Range", "Cỡ tập ID", "Bài đo riêng")}
    formats["Cỡ tập ID"] = "{:,.0f}"
    for name in ("Trung bình (giây/bài)", "Thời gian bài đo riêng (giây)"):
        if name in frame.columns:
            formats[name] = "{:,.3f}"
    styled = frame.style.hide(axis="index").format(formats, na_rep="Chưa có số đo")
    for field, column in (("discovery_wall_seconds", "Discovery (giây)"),
                          ("rss_mean_bytes", "RAM RSS trung bình (MiB)"),
                          ("disk_peak_bytes", "Đĩa cực đại (GiB)")):
        indexes = [i for i, run in enumerate(runs) if field in run.get("estimated_fields", [])]
        if column in frame.columns and indexes:
            styled = styled.format(lambda value: f"≈ {value:,.2f}",
                                   subset=pd.IndexSlice[indexes, column], na_rep="Chưa có số đo")
    return styled


def figures(runs, milestone="m1", section=None):
    """Compare like units in adjacent panels; missing values never become zero bars."""
    if milestone == "m1":
        panels = {
            "time": [
                ("Toàn range và discovery", "Giờ", [
                    ("wall_seconds", 3600, "Wall time", "#4C72B0"),
                    ("discovery_wall_seconds", 3600, "Discovery", "#CB8C2C")]),
                ("Thời gian theo bài", "Giây", [
                    ("paper_wall_seconds", 1, "Bài đo riêng", "#8C77AB"),
                    ("mean_seconds_per_publication", 1, "Trung bình/bài", "#168678")]),
            ],
            "resources": [
                ("Bộ nhớ", "MiB", [
                    ("rss_peak_bytes", 2**20, "RAM cực đại", "#4C72B0"),
                    ("rss_mean_bytes", 2**20, "RAM trung bình", "#168678")]),
                ("Lưu trữ", "GiB", [
                    ("disk_peak_bytes", 2**30, "Đĩa cực đại", "#8C77AB"),
                    ("output_bytes", 2**30, "Đầu ra cuối", "#CB8C2C")]),
            ],
        }
    elif milestone == "m2":
        panels = {
            "time": [
                ("Toàn range", "Giờ", [("wall_seconds", 3600, "Wall time", "#4C72B0")]),
                ("Trung bình theo bài", "Giây", [
                    ("mean_seconds_per_publication", 1, "Trung bình/bài", "#168678")]),
            ],
            "resources": [
                ("Bộ nhớ", "MiB", [("rss_peak_bytes", 2**20, "RAM cực đại", "#4C72B0")]),
                ("Lưu trữ", "MiB", [("output_bytes", 2**20, "Đầu ra cuối", "#CB8C2C")]),
            ],
        }
    else:
        raise ValueError("Milestone benchmark phải là m1 hoặc m2")
    for kind in ([section] if section is not None else ["time", "resources"]):
        selected = panels[kind]
        fig = make_subplots(rows=1, cols=2, horizontal_spacing=.14,
                            subplot_titles=[p[0] for p in selected])
        for col, (_, unit, series) in enumerate(selected, 1):
            observed = []
            for key, divisor, label, color in series:
                values = [converted(run, key, divisor) for run in runs]
                observed.append(values)
                name = label if any(v is not None for v in values) else f"{label} (chưa có số đo)"
                estimated = [key in run.get("estimated_fields", []) for run in runs]
                hover = [None if value is None else
                         f"Range {run['member']}<br>{label}: {'≈ ' if estimate else ''}{value:,.3f} {unit}" +
                         ("<br>Ước lượng theo tỷ lệ, đã xác nhận" if estimate else "")
                         for run, value, estimate in zip(runs, values, estimated)]
                fig.add_trace(go.Bar(x=[r["member"] for r in runs], y=values,
                                    name=name, marker_color=color,
                                    text=[f"≈ {v:,.2f}" if e and v is not None else None
                                          for v, e in zip(values, estimated)],
                                    textposition="outside", hovertext=hover,
                                    hovertemplate="%{hovertext}<extra></extra>"),
                              row=1, col=col)
            any_values = any(v is not None for values in observed for v in values)
            if not any_values:
                fig.update_yaxes(range=[0, 1], showticklabels=False, row=1, col=col)
            for i, run in enumerate(runs):
                if all(values[i] is None for values in observed):
                    fig.add_annotation(x=run["member"], y=.08, yref="y domain",
                                       text="Chưa có<br>số đo", showarrow=False,
                                       font=dict(size=10, color="#666666"), row=1, col=col)
            fig.update_xaxes(title_text="Range", type="category", categoryorder="array",
                             categoryarray=list(MEMBERS), tickvals=list(MEMBERS),
                             range=[-.5, len(MEMBERS)-.5], tickangle=-30, row=1, col=col)
            fig.update_yaxes(title_text=unit, row=1, col=col)
        title = "Thời gian" if kind == "time" else "Bộ nhớ và lưu trữ"
        fig.update_layout(template="plotly_white", barmode="group", height=470,
                          title=f"{title} {milestone.upper()} trên Colab CPU",
                          legend=dict(orientation="h", y=-.3, x=0),
                          margin=dict(t=85, b=120, l=60, r=20))
        yield fig
