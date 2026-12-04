---
title: 5. Kết quả thu thập dữ liệu
short_title: 05. Kết quả
label: m1-05-results
execute:
  cache: false
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 5. Kết quả thu thập dữ liệu

Thống kê được tính khi build từ JSON/CSV của từng range trong `data/corpus_results/`.
Kết quả bao phủ bốn tập 5.000 ID; các tổng được tính từ cùng phạm vi dữ liệu của từng tập.

```{code-cell} python
:tags: [remove-input]
import sys
import json
from pathlib import Path
for base in [Path.cwd(), *Path.cwd().parents]:
    if (base / "corpus_results.py").is_file():
        sys.path.insert(0, str(base)); break
import corpus_results as cr
import pandas as pd
import plotly.graph_objects as go
from IPython.display import display
ranges, pending = cr.load_ranges()
print("Range có số liệu: " + ", ".join(r["member"] for r in ranges))
if pending:
    print("Range chưa có nguồn thống kê, không đưa vào tổng: " + ", ".join(pending))
```

## 5.1. Số bài và tỷ lệ hoàn tất thu thập nguồn

Một bài hoàn tất nguồn khi metadata `ok`, danh sách version khai báo và quan sát
khớp nhau, không hở version, và mọi version đều tải `ok`, extraction `ok` hoặc
`empty`. `partial`, `pending`, `failed` và nguồn thiếu không được tính hoàn tất
đầy đủ. `empty` vẫn là bản ghi hợp lệ khi không có TeX. References được đo riêng.
Mẫu số là toàn bộ ID được giao của range, bao gồm ID chưa có dữ liệu.

```{code-cell} python
:tags: [remove-input]
rows = [{"Range": r["member"], "ID được giao": r["m1"]["assigned"],
         "Có bản ghi corpus": r["m1"]["observed"], "Hoàn tất nguồn": r["m1"]["complete"],
         "Tỷ lệ hoàn tất": r["m1"]["complete"] / r["m1"]["assigned"]} for r in ranges]
total = {k: sum(x[k] for x in rows) for k in ("ID được giao", "Có bản ghi corpus", "Hoàn tất nguồn")}
rows.append({"Range": "Tổng có dữ liệu", **total,
             "Tỷ lệ hoàn tất": total["Hoàn tất nguồn"] / total["ID được giao"]})
display(cr.table(rows, percent=["Tỷ lệ hoàn tất"]))
cr.stacked(ranges, "m1", "Trạng thái extraction M1 theo version").show()
```

### Nguyên nhân chưa hoàn tất

Toàn bộ 20.000 ID được giao đều nằm trong mẫu số thống kê. Các bài thu thập
thất bại đã được xác nhận được tính vào nhóm chưa hoàn tất, cùng các bài lỗi
download hoặc extraction. Mỗi bài chỉ thuộc một nhóm nguyên nhân chính;
các version và dung lượng chỉ được đếm khi có dữ liệu thực tế.

```{code-cell} python
:tags: [remove-input]
incomplete_rows = []
for r in ranges:
    m = r["m1"]; reasons = m["incomplete_by_reason"]
    shown = ["download_failed", "extract_failed", "extract_partial", "collection_failed"]
    incomplete_rows.append({"Range": r["member"], "ID đã xét": m["assigned"],
        "Chưa hoàn tất đã xác nhận": m["assigned"] - m["complete"],
        "Download lỗi": reasons.get("download_failed", 0),
        "Extraction lỗi": reasons.get("extract_failed", 0),
        "Extraction partial": reasons.get("extract_partial", 0),
        "Thu thập lỗi khác": reasons.get("collection_failed", 0),
        "Metadata/coverage/trạng thái khác": sum(v for k,v in reasons.items() if k not in shown)})
incomplete_rows.append({"Range": "Tổng", **{
    key: sum(row[key] for row in incomplete_rows) for key in incomplete_rows[0] if key != "Range"}})
display(cr.table(incomplete_rows))
failure_rows = [{"Range": r["member"], "Công đoạn": f["stage"], "Mã lỗi": f["error_code"],
                 "Version lỗi": f["versions"], "Bài bị ảnh hưởng": f["publications"]}
                for r in ranges for f in r["m1"]["failure_counts"] + r["m1"].get("collection_failure_counts", [])]
display(cr.table(failure_rows))
```

`NOT_FOUND` ở download ghi nhận nguồn không tìm thấy. `UNSUPPORTED_FORMAT`
ở extraction biểu thị nội dung không được hỗ trợ. Các ca trong bảng định dạng
dưới đây có lớp nén gzip nhưng payload là **HTML**, không cung cấp source TeX.

```{code-cell} python
:tags: [remove-input]
formats = pd.read_csv(cr.DATA / "unsupported_formats.csv", dtype={"member": str, "arxiv_id": str})
display(formats[["member", "arxiv_id", "versions", "outer_format", "inner_format"]]
    .rename(columns={"member": "Range", "arxiv_id": "Publication", "versions": "Version",
                     "outer_format": "Lớp nén", "inner_format": "Nội dung sau giải nén"})
    .style.hide(axis="index"))
```

Extraction `pending` sau download `failed` là bước trích xuất bị chặn bởi tải
lỗi. Một bài có thể có nhiều version lỗi, nên số version và số bài bị ảnh hưởng
được thống kê riêng. Validation publication với extraction `partial` ghi lỗi
nguồn chưa hoàn chỉnh; số bài hoàn tất không được suy từ riêng trạng thái validator.

## 5.2. Phân bố số phiên bản

Mỗi publication được tính một lần theo danh sách version trong metadata.
Nhóm 0 biểu diễn chưa có danh sách version, không phải bài không có revision.
Biểu đồ cho phép bật/tắt từng range và xem số lượng qua hover.

```{code-cell} python
:tags: [remove-input]
fig = go.Figure()
for r in ranges:
    histogram = r["m1"]["version_histogram"]
    keys = sorted(histogram, key=int)
    fig.add_bar(x=[int(k) for k in keys], y=[histogram[k] for k in keys], name=r["member"],
                hovertemplate="%{x} version: %{y:,} bài<extra>%{fullData.name}</extra>")
fig.update_layout(barmode="group", template="plotly_white", xaxis_title="Số version khai báo",
                  yaxis_title="Số publication", title="Phân bố version theo range")
fig.show()
```

## 5.3. Kích thước trung bình trước và sau lọc

So sánh theo **cùng tập publication đủ số đo ở mọi version**: trước lọc là byte
nguồn giải nén gốc được audit quét đủ; sau lọc là corpus `m1_source/`.
Không dùng `source/` dẫn xuất của M2 hoặc `original_assets/` thay cho corpus M1.
Chênh lệch gồm ảnh và các tài nguyên khác, không được diễn giải toàn bộ là byte ảnh.
Bài thiếu số đo bị loại khỏi cả hai vế và được đếm riêng.

```{code-cell} python
:tags: [remove-input]
size_rows = []
for r in ranges:
    s = r["m1"]["sizes"]; n = s["papers_measured"]
    size_rows.append({"Range": r["member"], "Bài đủ số đo": n,
        "Bài thiếu số đo": s["papers_unmeasured"],
        "Trước lọc (byte/bài)": s["before_bytes"] / n if n else None,
        "Corpus M1 (byte/bài)": s["after_m1_bytes"] / n if n else None,
        "Giảm byte": 1 - s["after_m1_bytes"] / s["before_bytes"] if s["before_bytes"] else None})
pooled = {key: sum(r["m1"]["sizes"][key] for r in ranges)
          for key in ("papers_measured", "papers_unmeasured", "before_bytes", "after_m1_bytes")}
n = pooled["papers_measured"]
size_rows.append({"Range": "Tổng có dữ liệu", "Bài đủ số đo": n,
    "Bài thiếu số đo": pooled["papers_unmeasured"],
    "Trước lọc (byte/bài)": pooled["before_bytes"] / n if n else None,
    "Corpus M1 (byte/bài)": pooled["after_m1_bytes"] / n if n else None,
    "Giảm byte": 1 - pooled["after_m1_bytes"] / pooled["before_bytes"] if pooled["before_bytes"] else None})
display(cr.table(size_rows, percent=["Giảm byte"], decimals=["Trước lọc (byte/bài)", "Corpus M1 (byte/bài)"]))
fig = go.Figure()
for c in ["Trước lọc (byte/bài)", "Corpus M1 (byte/bài)"]:
    fig.add_bar(x=[x["Range"] for x in size_rows[:-1]], y=[x[c] for x in size_rows[:-1]], name=c,
                hovertemplate="Range %{x}<br>%{y:,.2f} byte/bài<extra>%{fullData.name}</extra>")
fig.update_layout(barmode="group", template="plotly_white", xaxis_type="category",
                  yaxis_title="Byte/bài đủ số đo", title="Kích thước trung bình trên tập đo ghép cặp")
fig.show()
```

## 5.4. Metadata references

References trung bình là tổng reference lưu cục bộ chia số ID được giao, gồm cả
bài thu thập lỗi hoặc không có reference. Tỷ lệ hoàn tất truy vấn là
`(ok + empty) / ID được giao`; không diễn giải là độ chính xác hoặc độ đầy đủ
của metadata. Số reference có arXiv ID là phần đủ điều kiện định danh cho bảng
references cuối, khác tổng reference lưu nội bộ.

```{code-cell} python
:tags: [remove-input]
ref_rows = []
for r in ranges:
    m = r["m1"]; status = m["references_status"]
    ref_rows.append({"Range": r["member"], "Tổng references": m["references_total"],
        "References/bài": m["references_total"] / m["assigned"],
        "Có arXiv ID": m["references_with_arxiv"],
        "Truy vấn ok": status.get("ok", 0), "Truy vấn empty": status.get("empty", 0),
        "Tỷ lệ hoàn tất truy vấn": (status.get("ok", 0) + status.get("empty", 0)) / m["assigned"]})
ref_total = sum(r["m1"]["references_total"] for r in ranges)
assigned_total = sum(r["m1"]["assigned"] for r in ranges)
ref_rows.append({"Range": "Tổng có dữ liệu", "Tổng references": ref_total,
    "References/bài": ref_total / assigned_total,
    "Có arXiv ID": sum(x["Có arXiv ID"] for x in ref_rows),
    "Truy vấn ok": sum(x["Truy vấn ok"] for x in ref_rows),
    "Truy vấn empty": sum(x["Truy vấn empty"] for x in ref_rows),
    "Tỷ lệ hoàn tất truy vấn": sum(x["Truy vấn ok"]+x["Truy vấn empty"] for x in ref_rows) / assigned_total})
display(cr.table(ref_rows, percent=["Tỷ lệ hoàn tất truy vấn"], decimals=["References/bài"]))
```

## 5.5. Hiệu năng thu thập trên Colab

Benchmark dùng Google Colab CPU trên bốn tập 5.000 ID. Wall time tính từ lúc
bắt đầu discovery đến khi các ID kết thúc download, extraction, references,
storage và validation. Các range được đối chiếu với cùng phạm vi công đoạn và
chính sách cache. Ô chưa có phép đo được giữ trống trong bảng và biểu đồ.
Dấu **≈** nhận diện giá trị ước lượng theo tỷ lệ, được phân biệt với số đo độc lập.

### 5.5.1. Thời gian toàn range, discovery và theo bài

Trung bình giây/bài bằng wall time chia 5.000 ID được giao, gồm cả các ID kết
thúc với lỗi hoặc không có TeX. Đây là chi phí bình quân của toàn lượt chạy,
không phải độ trễ của một bài đang xử lý khi pipeline chạy song song. Thời
gian bài đo riêng đi kèm arXiv ID; discovery được ghi bằng phép đo riêng trong
cùng lượt chạy. Các khoảng này được so sánh cạnh nhau, không cộng thành wall time.

```{code-cell} python
:tags: [remove-input]
import colab_benchmarks as cb
import plotly.io as pio
pio.renderers.default = "plotly_mimetype"
runs = cb.load_runs("m1")
display(cb.table(runs, "m1", section="time"))
for figure in cb.figures(runs, "m1", section="time"):
    figure.show()
```

### 5.5.2. Bộ nhớ và dung lượng lưu trữ

RAM là RSS của toàn cây tiến trình: báo cả cực đại và trung bình trong cùng
cửa sổ đo. Trung bình được tính từ các mẫu RSS; khi tổng hợp nhiều phiên cần
cân theo thời gian lấy mẫu. Đĩa cực đại phản ánh workspace dữ liệu của pipeline
trong lúc chạy, gồm cả file tạm. Đầu ra là tổng kích thước corpus M1 cuối cùng.
RAM và dung lượng đĩa được vẽ trong hai khung riêng, với các cột ghép cạnh nhau.

```{code-cell} python
:tags: [remove-input]
display(cb.table(runs, "m1", section="resources"))
for figure in cb.figures(runs, "m1", section="resources"):
    figure.show()
```
