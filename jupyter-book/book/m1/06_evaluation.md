---
title: 6. Kiểm nghiệm và lựa chọn cấu hình crawler
short_title: 06. Kiểm nghiệm cấu hình
label: m1-06-evaluation
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 6. Kiểm nghiệm và lựa chọn cấu hình crawler

Việc lựa chọn được thực hiện theo hai bước: **chọn công cụ discovery/download**, sau đó **chọn cách tổ chức xử lý đồng thời** trên bộ công cụ đã chọn. Các tiêu chí là kết quả crawl, wall time toàn pipeline và RAM. Mục tiêu là hoàn thành cùng lượng công việc với thời gian thấp, bộ nhớ được kiểm soát và không đánh đổi tính hợp lệ của dữ liệu.

Việc tinh chỉnh tham số giữ cùng tập ID và điều kiện đo trong từng phép đối chiếu. Các bảng, tỷ lệ, độ lệch chuẩn và biểu đồ được tính khi build từ số liệu từng run trong `data/evaluation_benchmarks.json`.

```{code-cell} python
:tags: [remove-input]
import json
from pathlib import Path
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from plotly.subplots import make_subplots
pio.renderers.default = 'plotly_mimetype'
from IPython.display import display

for candidate in [Path.cwd(), *Path.cwd().parents]:
    data_file = candidate / "data" / "evaluation_benchmarks.json"
    if data_file.is_file():
        break
else:
    raise FileNotFoundError("Cần có book/data/evaluation_benchmarks.json")

benchmark = json.loads(data_file.read_text(encoding="utf-8"))
assert benchmark["schema_version"] == 1
phase_data = {p["key"]: p for p in benchmark["phases"]}
names = {"batch": "Batch lanes", "bounded": "Bounded pipeline", "parallel": "Parallel papers"}
colors = {"batch": "#CB8C2C", "bounded": "#168678", "parallel": "#6C79A8"}
order = ["batch", "bounded", "parallel"]
def summarize_phase(key):
    phase = phase_data[key]
    rows = []
    for variant in order:
        runs = [r for r in phase["runs"] if r["variant"] == variant]
        if not runs:
            continue
        assert len(runs) == phase["repeats_per_setting"]
        assert sorted(r["repeat"] for r in runs) == list(range(1, len(runs) + 1))
        wall = pd.Series([r["wall_seconds"] for r in runs], dtype=float)
        peak = pd.Series([r["rss_peak_bytes"] / 2**20 for r in runs], dtype=float)
        mean_rss = pd.Series([r["rss_mean_bytes"] / 2**20 for r in runs], dtype=float)
        denominator = sum(r["n_ids"] for r in runs)
        ok = sum(r["validated_ok"] for r in runs)
        rows.append(dict(variant=variant, n=len(runs), ids_per_run=phase["n_ids"],
                         wall_mean=wall.mean(), wall_sd=wall.std(ddof=1),
                         wall_per_id=wall.mean()/phase["n_ids"],
                         peak_mean=peak.mean(), peak_sd=peak.std(ddof=1),
                         rss_mean=mean_rss.mean(), ok=ok, denominator=denominator,
                         success_rate=ok/denominator,
                         http429=sum(r["observed_http_429_attempts"] for r in runs)))
    return pd.DataFrame(rows).set_index("variant")

def show_summary(stats):
    table = pd.DataFrame({
        "Cấu hình": [names[v] for v in stats.index],
        "Số lượt": stats["n"].to_numpy(),
        "Wall time (s), TB ± SD": [f"{r.wall_mean:.3f} ± {r.wall_sd:.3f}" for r in stats.itertuples()],
        "Wall / ID (s)": [f"{x:.3f}" for x in stats["wall_per_id"]],
        "RAM đỉnh (MiB), TB ± SD": [f"{r.peak_mean:.3f} ± {r.peak_sd:.3f}" for r in stats.itertuples()],
        "RAM TB/run (MiB)": [f"{x:.3f}" for x in stats["rss_mean"]],
        "Thành công": [f"{r.ok}/{r.denominator} ({r.success_rate:.2%})" for r in stats.itertuples()],
    })
    display(table.style.hide(axis="index"))

def plot_phase(stats, title):
    axes = [("wall_mean", "wall_sd", "Wall time (giây)"),
            ("peak_mean", "peak_sd", "RAM RSS đỉnh (MiB)")]
    fig = make_subplots(rows=1, cols=2, subplot_titles=[axis[2] for axis in axes])
    for column, (mean, sd, label) in enumerate(axes, 1):
        fig.add_bar(x=[names[v] for v in stats.index], y=stats[mean].to_list(),
                    error_y=dict(type="data", array=stats[sd].to_list()),
                    marker_color=[colors[v] for v in stats.index],
                    hovertemplate="%{x}<br>Trung bình %{y:.3f}<extra></extra>",
                    row=1, col=column)
        fig.update_yaxes(title_text=label, rangemode="tozero", row=1, col=column)
    fig.update_layout(template="plotly_white", title=title + " — trung bình và độ lệch chuẩn mẫu",
                      showlegend=False, height=440)
    fig.show()

def show_stages(key):
    phase = phase_data[key]
    stage_rows = []
    for variant in order:
        runs = [r for r in phase["runs"] if r["variant"] == variant]
        if not runs:
            continue
        values = {"Discovery": [r["discovery_seconds"] for r in runs]}
        values.update({stage.title(): [r["stages"][stage] for r in runs]
                       for stage in ("download", "extract", "references", "storage")})
        row = {"Cấu hình": names[variant]}
        for stage, measurements in values.items():
            row[stage + " (s)"] = f"{np.mean(measurements):.3f} ± {np.std(measurements, ddof=1):.3f}"
        stage_rows.append(row)
    display(pd.DataFrame(stage_rows).style.hide(axis="index"))
```

## 6.1. Chọn công cụ: thay discovery/download, giữ các stage chung

Trước khi tối ưu xử lý đồng thời, nhóm so sánh ba cách lấy metadata và tải source. Khối chức năng chung từ **extract → references → storage/validation** được giữ làm cơ sở đối chiếu. Ba phương án đều hướng tới cùng schema đầu ra; khác nhau ở nguồn discovery và cách đưa dữ liệu vào pipeline.

```{mermaid}
flowchart LR
    IDs["Cùng tập arXiv ID"] --> B["B: arXiv API"]
    IDs --> K["K: Kaggle snapshot"]
    IDs --> D["D1: OAI-PMH"]
    B --> HTTP["HTTP /src/: source các version"]
    K --> HTTP
    D --> HTTP
    HTTP --> Common["Extract → References → Storage / Validation"]
```

Đầu vào gồm cùng 40 ID theo cùng thứ tự; các run là cold, không resume. Delay arXiv là 3 giây, timeout 30 giây và tối đa 3 retry.

```{code-cell} python
:tags: [remove-input]
tools = pd.DataFrame(benchmark["tool_runs"])
tools["success_rate"] = tools["paper_ok"] / tools["n_ids"]
tools["wall_per_id"] = tools["wall_seconds"] / tools["n_ids"]
tools["rss_peak_mib"] = tools["rss_peak_bytes"].map(
    lambda value: value / 2**20 if pd.notna(value) else np.nan)
tool_table = tools[["variant", "discovery", "n_ids", "paper_ok", "paper_failed",
                    "success_rate", "wall_seconds", "wall_per_id"]].copy()
tool_table.columns = ["Công cụ", "Discovery", "ID đầu vào", "Thành công", "Thất bại",
                      "Tỷ lệ đạt", "Wall time (s)", "Wall / ID (s)"]
display(tool_table.style.hide(axis="index").format(
    {"Tỷ lệ đạt": "{:.1%}", "Wall time (s)": "{:.3f}",
     "Wall / ID (s)": "{:.3f}"}, na_rep="Chưa cung cấp"))

fig = make_subplots(rows=1, cols=2, subplot_titles=["Wall time (giây)", "Paper thành công (%)"])
for column, (key, factor, label) in enumerate([
    ("wall_seconds", 1, "Wall time (giây)"), ("success_rate", 100, "Paper thành công (%)")], 1):
    fig.add_bar(x=tools["variant"].to_list(), y=(tools[key] * factor).to_list(),
                marker_color=["#168678", "#CB8C2C", "#6C79A8"],
                hovertemplate="%{x}<br>%{y:.3f}<extra></extra>", row=1, col=column)
    fig.update_yaxes(title_text=label, rangemode="tozero", row=1, col=column)
fig.update_layout(template="plotly_white", title="Chọn công cụ — cùng 40 ID, số lượt chạy còn ít",
                  showlegend=False, height=430)
fig.show()

base_wall = tools.set_index("variant").loc["B", "wall_seconds"]
for variant in ("K", "D1"):
    wall = tools.set_index("variant").loc[variant, "wall_seconds"]
    print(f"{variant} lâu hơn B: {wall-base_wall:.3f} s, tương ứng {(wall/base_wall-1)*100:.2f}%.")
```

**Lựa chọn công cụ: arXiv API kết hợp HTTP Download.**

Trong phạm vi thực nghiệm trên cùng tập 40 ID, phương án B đạt 40/40 publication thành công và có Wall Time thấp nhất trong ba phương án được khảo sát.

Hai phương án Kaggle Snapshot và OAI-PMH đều đạt 35/40 publication thành công. Nhật ký xử lý cho thấy một số publication thất bại do giới hạn truy cập Semantic Scholar.

Vì số lượt chạy của mỗi phương án còn ít, kết quả chưa đủ để khẳng định khác biệt quan sát được hoàn toàn xuất phát từ phương pháp Discovery.

Tuy nhiên, xét trên mức độ hoàn thành, thời gian thực hiện và khả năng tích hợp với pipeline, nhóm lựa chọn arXiv API kết hợp HTTP Download làm bộ công cụ chính.


## 6.2. Ba cách tổ chức xử lý đồng thời

Trên bộ công cụ arXiv API + HTTP, nhóm đối chiếu ba cách điều phối công việc. Các hàm extraction, references và storage giữ mục tiêu xử lý chung; thứ tự và khả năng chồng lấp giữa các paper/stage phụ thuộc phương án. Tiêu chí chính là **wall time từ bắt đầu đến khi mọi ID kết thúc**.

| Phương án | Cách xử lý đã kiểm tra từ source | Setting dùng trong các pilot |
|---|---|---|
| **Batch lanes** | Discovery theo batch. Với từng paper, references chạy song song nhánh download → extract; chờ hai nhánh xong mới storage. Vòng paper không dùng pool nhiều paper. | discovery batch size = 20. |
| **Bounded pipeline** | Một producer thực hiện discovery/download; hai Extract worker và một References worker chồng lấp công việc giữa các paper. Chỉ storage khi hai nhánh hoàn tất; semaphore giới hạn paper đang xử lý. | Max inflight = **5**; extract queue = 2, references queue = 4, prefetch remaining = 5; discovery batch size = 20. Số Extract worker = **2**. |
| **Parallel papers** | Pool xử lý nhiều paper. Trong mỗi paper, extract → references → storage tuần tự sau download; khóa dùng chung giới hạn truy cập arXiv và references. | `max_workers` = **2**; discovery batch size mặc định = 1 trong snapshot thực nghiệm. |

Các lượt thực nghiệm sử dụng **hai Extract worker**, max inflight = 5. Đây là cấu hình chạy của nhóm; số worker Extract độc lập với số worker xử lý paper của phương án Parallel papers.

**Quy tắc đo:** cùng tập ID và thứ tự trong từng đợt; cold application cache, output/run ID riêng; cùng pacing/retry và chế độ references không API key. Các run chạy tuần tự, xáo thứ tự cấu hình theo vòng; không loại run chậm hoặc paper lỗi. RAM là RSS của cây tiến trình do ResourceMonitor đo; mỗi thanh RAM là trung bình đỉnh của các run, không phải một đỉnh toàn bộ các lần chạy.

Các bảng dùng trung bình và **độ lệch chuẩn mẫu (SD)** qua các run, không phải sai số chuẩn. Thành công trong pilot là validation đạt; khác tiêu chí hoàn tất metadata/source ở mục 5.1. Với n ID/run và k lần lặp, mẫu số tỷ lệ là n × k lượt paper, không phải số paper duy nhất.

## 6.3. Đối chiếu trên tập 40 ID

Mỗi cấu hình chạy **5 lần**, tổng 15 run. Đây là tập 40 ID của đợt pilot xử lý đồng thời, khác tập đối chiếu B/K/D1 trước đó; nhóm không dùng hai tập để suy ra trực tiếp mức tăng tốc từ baseline sang đa luồng.

```{code-cell} python
:tags: [remove-input]
s40 = summarize_phase("pilot40")
show_summary(s40)
plot_phase(s40, "Pilot 40 ID — 5 run/cấu hình")
gap40 = s40.loc["batch", "wall_mean"] - s40.loc["bounded", "wall_mean"]
print(f"Bounded thấp hơn Batch trung bình {gap40:.3f} s ({100*gap40/s40.loc['batch','wall_mean']:.2f}%).")
```

Cả ba phương án đều đạt 38/40 paper trong từng run. Hai ID `2507.15396` và `2507.16398` thất bại tại references với `NOT_FOUND`, nên tỷ lệ của mỗi cấu hình là 190/200 lượt paper. Bounded có wall time trung bình thấp nhất, nhưng chênh lệch với Batch chỉ khoảng một giây và nhỏ so với độ biến thiên quan sát được. RAM của hai phương án cũng gần nhau; Batch có SD wall nhỏ hơn trong đợt này.

Trong pilot 40 ID này, Parallel papers có wall time cao hơn dù cùng số paper đạt validation. Phép đối chiếu Batch và Bounded trên 100 ID được báo riêng theo tập ID và số lượt lặp, không suy ra kết quả của nó từ pilot 40 ID.

## 6.4. Pilot 100 ID với ba lượt lặp

Batch và Bounded mỗi cấu hình chạy **3 lần** trên cùng 100 ID. Tập 100 ID khác tập pilot 40 ID; mọi so sánh hiệu năng được thực hiện giữa các cấu hình trong cùng đợt.

```{code-cell} python
:tags: [remove-input]
s100a = summarize_phase("pilot100_first")
show_summary(s100a)
plot_phase(s100a, "Pilot 100 ID, đợt 1 — 3 run/cấu hình")
first_runs = pd.DataFrame([{
    "Vòng": r["repeat"], "Cấu hình": names[r["variant"]],
    "Wall time (s)": r["wall_seconds"], "Validation đạt": f"{r['validated_ok']}/{r['n_ids']}",
    "Attempt HTTP 429 được ghi nhận": r["observed_http_429_attempts"],
    "Attempt NETWORK_ERROR được ghi nhận": sum(e["count"] for e in r["observed_request_errors"] if e["error_code"] == "NETWORK_ERROR"),
} for r in phase_data["pilot100_first"]["runs"]])
display(first_runs.style.hide(axis="index").format({"Wall time (s)":"{:.3f}"}))
```

Ở đợt này, Batch có trung bình wall time thấp hơn. Tuy nhiên, Bounded vòng 1 kéo dài 1.786,047 giây, chỉ đạt 89/100 và ghi nhận 37 attempt HTTP 429 cùng 70 attempt NETWORK_ERROR ở download. Hai run Bounded sau đạt 100/100, với wall time quanh 512–525 giây. Batch vòng 1 cũng có lỗi tải và đạt 97/100; hai vòng sau đạt 100/100.

Các quan sát này phù hợp với giả thuyết thời gian chờ/retry dịch vụ bên ngoài góp phần làm tăng biến thiên. Chúng **không tách được chính xác phần ảnh hưởng của mạng khỏi cách điều phối**. Bounded vòng 1 được giữ trong trung bình và SD, không bị loại để cải thiện kết quả. Ba lượt có độ biến thiên lớn chưa đủ để kết luận một phương án nhanh hơn ổn định.

Tổng thời gian thao tác từng stage dưới đây được tính lại từ từng run. Discovery gồm cả batch và thao tác từng paper; các stage chồng lấp, nên không cộng chúng để suy ra wall time.

```{code-cell} python
:tags: [remove-input]
show_stages("pilot100_first")
```

## 6.5. Pilot 100 ID với năm lượt lặp

Giữ nguyên setting và cùng tập 100 ID của đợt 1, nhóm chạy **5 lần mới cho mỗi cấu hình**, tổng 10 run. Đợt này được báo cáo độc lập, không gộp thành tám run với đợt trước; mọi lượt lỗi/chậm vẫn được tính.

```{code-cell} python
:tags: [remove-input]
s100b = summarize_phase("pilot100_repeat")
show_summary(s100b)
plot_phase(s100b, "Pilot 100 ID, đợt 2 — 5 run/cấu hình")

paired = pd.DataFrame(phase_data["pilot100_repeat"]["runs"]).pivot(
    index="repeat", columns="variant", values="wall_seconds").sort_index()
paired["Bounded giảm wall (%)"] = (1 - paired["bounded"] / paired["batch"]) * 100
display(paired.rename(columns={"batch":"Batch (s)","bounded":"Bounded (s)"})
        .rename_axis("Vòng").style.format("{:.3f}"))
gain = 100*(1-s100b.loc["bounded","wall_mean"]/s100b.loc["batch","wall_mean"])
seconds_saved = s100b.loc["batch","wall_mean"]-s100b.loc["bounded","wall_mean"]
win_count = int((paired["bounded"] < paired["batch"]).sum())
ram_gap = s100b.loc["batch","peak_mean"]-s100b.loc["bounded","peak_mean"]
print(f"Bounded giảm wall time trung bình: {seconds_saved:.3f} s, tương ứng {gain:.2f}%.")
print(f"Bounded có wall thấp hơn trong {win_count}/{len(paired)} vòng quan sát.")
print(f"Chênh lệch RAM đỉnh trung bình (Batch - Bounded): {ram_gap:.3f} MiB.")
```

Bounded có wall time trung bình thấp hơn và SD nhỏ hơn Batch trong đợt kiểm chứng này. Nó đạt 500/500 lượt paper; Batch đạt 499/500. Lỗi duy nhất làm Batch thất bại ở vòng 5 là lỗi truy cập file khi cập nhật manifest trong extraction của `2507.01720v4`; không có bằng chứng để quy lỗi đó cho thiết kế Batch.

RAM đỉnh trung bình của Bounded thấp hơn nhẹ, nhưng chênh lệch chỉ khoảng vài phần mười MiB và nằm trong vùng biến thiên của các run. RAM trung bình theo run lại cao hơn Batch rất nhẹ; vì vậy **không kết luận Bounded tiết kiệm RAM đáng kể**. Lợi thế quan sát rõ hơn ở wall time và mức hoàn thành trong đợt cuối.

```{code-cell} python
:tags: [remove-input]
show_stages("pilot100_repeat")
```

Discovery + download gần tương đương giữa hai phương án ở đợt cuối, trong khi wall time toàn pipeline của Bounded thấp hơn. Kết quả này cho thấy chỉ đánh giá discovery/download sẽ bỏ qua ảnh hưởng của chồng lấp extraction, references và storage. Tuy nhiên, số HTTP 429 cũng khác nhau; chưa đủ dữ liệu để quy toàn bộ mức giảm wall time cho cơ chế pipeline.

## 6.6. Quyết định cấu hình

| Bước lựa chọn | Phương án chọn | Căn cứ và giới hạn |
|---|---|---|
| Công cụ discovery/download | **arXiv API + HTTP** | Wall time thấp nhất và 40/40 paper thành công trong phép đối chiếu công cụ. Chưa có RAM B/K/D1; số lượt chạy công cụ còn ít. |
| Cách tổ chức xử lý | **Bounded pipeline** | Pilot 40 ID gần ngang Batch; đợt 100 ID đầu biến thiên lớn; đợt 100 ID lặp 5 lần cho wall time thấp hơn, RAM tương đương và 500/500 lượt paper đạt. |
| Phạm vi số đo Bounded | **Max inflight = 5, hai Extract worker** | Cấu hình chạy của các pilot; giới hạn số paper đồng thời và chồng lấp extraction với các công đoạn khác. |

Cấu hình `A_PIPELINE` sử dụng trong thực nghiệm:

```yaml
config_name: A_PIPELINE
discovery_batch_size: 20
pipeline_max_inflight: 5
pipeline_extract_workers: 2
pipeline_extract_queue: 2
pipeline_references_queue: 4
pipeline_prefetch_remaining: 5
```

Nhóm dùng Bounded Pipeline để cho phép chồng lấp công việc và giới hạn số publication đang xử lý. Trong các run được trình bày, lợi thế wall time phụ thuộc tập thử và điều kiện dịch vụ; đây là căn cứ lựa chọn trong phạm vi các run đó, không phải chứng minh cấu hình này tối ưu.

Discovery và Download chịu ảnh hưởng đáng kể từ độ trễ mạng và giới hạn truy cập arXiv. Trong khi đó, Extract chủ yếu thực hiện xử lý dữ liệu cục bộ và References truy cập một dịch vụ độc lập.

Các lane cho phép Extract và References chạy khi producer xử lý công việc khác, trong khi truy cập từng dịch vụ vẫn chịu pacing. Mức giảm wall time do riêng sự chồng lấp cần phép đối chứng giữ các điều kiện còn lại tương đương; các số đo hiện có chưa tách được ảnh hưởng đó khỏi mạng và retry.

Cơ chế semaphore và bounded queue giúp kiểm soát số lượng publication đang xử lý, hạn chế tích lũy công việc khi một công đoạn có tốc độ xử lý thấp hơn.

Tuy nhiên, kết quả không chứng minh rằng cấu hình này tối ưu đối với mọi workload. Hiệu năng còn phụ thuộc vào số phiên bản của từng publication, kích thước archive, tốc độ xử lý tài nguyên và trạng thái dịch vụ bên ngoài.

Các kết luận về hiệu năng được giới hạn trong phạm vi môi trường, dữ liệu, cấu hình và chính sách xử lý của những lượt thực nghiệm đã ghi nhận.

SD mô tả biến thiên quan sát được, không phải kiểm định khác biệt có ý nghĩa thống kê. Retry, rate limit và trạng thái dịch vụ bên ngoài vẫn ảnh hưởng kết quả; cấu hình điều phối và policy preserve/convert cần được xác nhận từ `run.json` của từng snapshot, không suy từ tên range.
