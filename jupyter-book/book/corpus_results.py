"""Offline presentation helpers for per-range corpus summaries in data/."""
import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio

DATA = Path(__file__).parent / "data" / "corpus_results"
pio.renderers.default = "plotly_mimetype"
COLORS = {"ok": "#168678", "partial": "#D69A2D", "empty": "#7D9EB5",
          "no_tex": "#7D9EB5", "failed": "#C44E52", "pending": "#8C77AB",
          "skipped": "#999999", "missing": "#555555", "ok_or_partial": "#4C72B0"}


def strict_count(summary, level, status="ok"):
    """A combined output count does not identify individual parser statuses."""
    counts = summary[f"{level}_status"]
    if "ok_or_partial" in counts and status in ("ok", "partial"):
        return None
    return counts.get(status, 0)


def usage_count(summary, level):
    counts = summary[f"{level}_status"]
    return sum(counts.get(key, 0) for key in ("ok", "partial", "ok_or_partial"))


def total_known(values):
    values = list(values)
    return None if any(v is None for v in values) else sum(values)


def group_summary(ranges):
    """Pool counts over the same ranges; unavailable classifications stay null."""
    assigned = sum(r["expected_publications"] for r in ranges)
    complete = sum(r["m1"]["complete"] for r in ranges)
    usable = sum(usage_count(r["m2"], "publication") for r in ranges)
    return {"ranges": len(ranges), "assigned": assigned,
            "m1_observed": sum(r["m1"]["observed"] for r in ranges),
            "m1_complete": complete, "m1_complete_rate": complete / assigned,
            "m1_versions": sum(r["m1"]["versions"] for r in ranges),
            "m2_usable": usable, "m2_usage_rate": usable / assigned,
            "m2_ok": total_known(strict_count(r["m2"], "publication") for r in ranges),
            "m2_partial": total_known(strict_count(r["m2"], "publication", "partial") for r in ranges),
            "m2_no_tex": sum(r["m2"]["publication_status"].get("no_tex", 0) for r in ranges),
            "m2_failed": sum(sum(v for k, v in r["m2"]["publication_status"].items()
                                 if k not in ("ok", "partial", "ok_or_partial", "no_tex")) for r in ranges),
            "m2_missing": sum(r["m2"]["publications_missing"] for r in ranges)}


def load_ranges():
    ranges, pending = [], []
    for path in sorted(DATA.glob("*.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        if row.get("status") != "available":
            pending.append(str(row["member"]))
            continue
        assert row["schema_version"] == 1
        assert row["m1"]["assigned"] == row["expected_publications"]
        assert sum(row["m2"]["version_status"].values()) == row["m2"]["versions"]
        assert (sum(row["m2"]["publication_status"].values()) + row["m2"]["publications_missing"]
                == row["expected_publications"])
        ranges.append(row)
    if not ranges:
        raise ValueError("Không có snapshot corpus đã xác minh trong data/corpus_results")
    return ranges, pending


def table(rows, percent=(), decimals=()):
    frame = pd.DataFrame(rows)
    formats = {c: "{:,.0f}" for c in frame.select_dtypes(include="number").columns}
    # Avoid binary-float ties such as 18351/20000 rendering as 91.75%.
    def format_percent(value):
        rounded = (Decimal(str(value)) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return f"{rounded}%"
    formats.update({c: format_percent for c in percent})
    formats.update({c: "{:,.2f}" for c in decimals})
    return frame.style.hide(axis="index").format(formats, na_rep="Không có số đo")


def stacked(ranges, milestone, title):
    field = "extract_status" if milestone == "m1" else "version_status"
    states = sorted({state for r in ranges for state in r[milestone][field]})
    fig = go.Figure()
    for state in states:
        fig.add_bar(x=[r["member"] for r in ranges], y=[r[milestone][field].get(state, 0) for r in ranges],
                    name=state, marker_color=COLORS.get(state),
                    hovertemplate="Range %{x}<br>"+state+": %{y:,} version<extra></extra>")
    fig.update_layout(barmode="stack", title=title, xaxis_title="Range", xaxis_type="category",
                      yaxis_title="Số version ghi nhận", template="plotly_white", height=420)
    return fig


def coverage_frames(ranges):
    frames = []
    for row in ranges:
        frame = pd.read_csv(DATA / row["coverage_file"], dtype={"arxiv_id": str})
        frame.insert(0, "member", row["member"])
        frames.append(frame)
    return pd.concat(frames, ignore_index=True)


def coverage_examples(ranges, coverage):
    """Select distinct coverage patterns per range from recorded results."""
    samples = []
    failed = coverage[coverage["m2_status"].isin(["failed", "skipped"])].copy()
    failed["case"] = failed["expected_versions"].gt(1).map({
        False: "M2 lỗi, publication một version",
        True: "M2 lỗi, publication nhiều version"})
    samples.append(failed)

    partial = coverage[coverage["m2_status"].eq("partial")]
    gap = partial[partial["m2_hierarchy_versions"].gt(0)
                  & partial["m2_hierarchy_versions"].lt(partial["expected_versions"])].copy()
    gap["case"] = "Partial: chỉ một phần version có hierarchy"
    samples.append(gap)
    root_only = partial[partial["m2_usable_versions"].gt(0)
                        & partial["m2_hierarchy_versions"].eq(0)].copy()
    root_only["case"] = "Partial: có document root nhưng không có cạnh hierarchy"
    samples.append(root_only)

    upstream = coverage[coverage["m2_status"].eq("upstream_failed")].copy()
    upstream["case"] = "Lỗi thu thập M1"
    failure_groups = {"download_only": "download", "references_only": "references",
                      "download_and_references": "download + references"}
    for row in ranges:
        audit_file = row["m1"].get("collection_audit_file")
        if not audit_file:
            continue
        audit_path = DATA / audit_file
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        details = pd.read_csv(audit_path.parent / audit["coverage_file"], dtype={"arxiv_id": str})
        labels = details["failure_group"].map(failure_groups).fillna(details["failure_group"])
        codes = details["retry_error_code"].fillna("").str.rsplit(":", n=1).str[-1]
        descriptions = dict(zip(details["arxiv_id"], "M1 " + labels + ": " + codes))
        selected = upstream["member"].eq(row["member"])
        upstream.loc[selected, "case"] = upstream.loc[selected, "arxiv_id"].map(descriptions).fillna("Lỗi thu thập M1")
    samples.append(upstream)

    missing = coverage[coverage["m2_status"].eq("missing")].copy()
    missing["case"] = "Chưa ghi nhận kết quả M2"
    samples.append(missing)

    candidates = pd.concat(samples, ignore_index=True)
    candidates["coverage_gap"] = candidates["expected_versions"] - candidates["m2_hierarchy_versions"]
    examples = (candidates.sort_values(
        ["member", "case", "coverage_gap", "expected_versions", "arxiv_id"],
        ascending=[True, True, False, False, True], na_position="last")
        .drop_duplicates(["member", "case"]))
    examples = examples[["member", "arxiv_id", "case", "m2_status", "expected_versions",
                         "m2_usable_versions", "m2_hierarchy_versions"]].copy()
    examples["expected_versions"] = examples["expected_versions"].where(examples["expected_versions"].gt(0))
    return examples.rename(columns={"member": "Range", "arxiv_id": "Publication",
        "case": "Ca minh họa", "m2_status": "Trạng thái M2",
        "expected_versions": "Version M1 khai báo", "m2_usable_versions": "Version có output M2",
        "m2_hierarchy_versions": "Version có hierarchy"}).reset_index(drop=True)
