---
title: 8. Kết quả phân tích và chất lượng dữ liệu
short_title: 08. Kết quả và chất lượng
label: m2-08-results-qa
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

# 8. Kết quả phân tích và chất lượng dữ liệu

Kết quả được tổng hợp theo snapshot của từng range từ `data/corpus_results/`.
Trạng thái được báo ở cả cấp publication và version; không dùng số paper có
output để thay cho số paper hoàn tất đầy đủ. Các bảng và biểu đồ Plotly được
tạo khi build, hỗ trợ hover và bật/tắt nhóm dữ liệu.

```{code-cell} python
:tags: [remove-input]
import sys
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

## 8.1. Ý nghĩa trạng thái và hai tỷ lệ thành công

| Trạng thái | Cách diễn giải |
|---|---|
| `ok` | Kết quả xử lý không có vấn đề ảnh hưởng được ghi nhận theo policy của run; chưa chứng minh mọi nội dung đúng về ngữ nghĩa |
| `partial` | Có đầu ra nhưng còn diagnostics ảnh hưởng: có thể thiếu dependency, điều kiện chưa giải, bibliography chưa đầy đủ hoặc một số version không xử lý được. Mức sử dụng phụ thuộc QA và tác vụ; đầu ra có thể chỉ có document root |
| `no_tex` | Version không có nguồn TeX để parsing, được giữ trong coverage thay vì tạo element giả |
| `failed` / `skipped` / `upstream_failed` | Không có đầu ra được tính vào usage; `upstream_failed` là lỗi thu thập M1 khiến parser không có đầu vào |
| `missing` | ID thuộc range nhưng không có kết quả trong snapshot report; không tự đổi thành `no_tex` |

**Usage success rate = `(ok + partial) / mẫu số`** đo tỷ lệ có đầu ra theo
trạng thái parser, không phải tỷ lệ nội dung đã được xác nhận dùng được cho mọi tác vụ.
Cần giữ diagnostics khi dùng output `partial` cho matching, nhất là bibliography
và citation key. Extraction `partial` của M1 là trạng thái khác; không suy
parsing `partial` chỉ từ trạng thái M1.

Ở cấp publication, `ok` yêu cầu có version `ok` và mọi version còn lại là
`ok/no_tex`; `partial` có ít nhất một version `ok/partial` nhưng còn version
`partial/failed/skipped`. Với report có publication status tường minh, giữ status
của report. Publication toàn `no_tex` được ghi riêng, không cộng vào usage.

## 8.2. Kết quả theo publication

Mẫu số của cả hai tỷ lệ là **toàn bộ ID được giao**. Nhóm lỗi gồm lỗi parser, bước bị chặn và lỗi thu thập upstream đã xác nhận. Publication không có TeX được thống kê riêng. Mỗi ID được tính một lần.

```{code-cell} python
:tags: [remove-input]
paper_rows = []
for r in ranges:
    m = r["m2"]; c = m["publication_status"]; n = r["expected_publications"]
    ok = cr.strict_count(m, "publication")
    paper_rows.append({"Range": r["member"], "Được giao": n,
        "ok": ok, "partial": cr.strict_count(m, "publication", "partial"),
        "ok/partial chưa tách": c.get("ok_or_partial", 0),
        "no_tex": cr.strict_count(m, "publication", "no_tex"),
        "Lỗi/bị chặn/upstream": sum(v for k,v in c.items() if k not in ("ok", "partial", "no_tex", "ok_or_partial")),
        "Thiếu kết quả": m["publications_missing"],
        "Ok rate": ok/n if ok is not None else None,
        "Usage success rate": cr.usage_count(m, "publication")/n})
count_cols = ["Được giao", "ok", "partial", "ok/partial chưa tách", "no_tex", "Lỗi/bị chặn/upstream", "Thiếu kết quả"]
total = {k: cr.total_known(x[k] for x in paper_rows) for k in count_cols}
paper_rows.append({"Range": "Tổng có dữ liệu", **total,
    "Ok rate": total["ok"]/total["Được giao"] if total["ok"] is not None else None,
    "Usage success rate": sum(cr.usage_count(r["m2"], "publication") for r in ranges)/total["Được giao"]})
paper_table = paper_rows if any(row["ok/partial chưa tách"] for row in paper_rows) else [
    {key:value for key,value in row.items() if key != "ok/partial chưa tách"} for row in paper_rows]
display(cr.table(paper_table, percent=["Ok rate", "Usage success rate"]))
fig = go.Figure()
for column,color in [("Ok rate", "#168678"), ("Usage success rate", "#4C72B0")]:
    fig.add_bar(x=[r["Range"] for r in paper_rows[:-1]],
                y=[100*r[column] if r[column] is not None else None for r in paper_rows[:-1]], name=column, marker_color=color,
                hovertemplate="Range %{x}<br>%{y:.2f}%<extra>%{fullData.name}</extra>")
fig.update_layout(barmode="group", template="plotly_white", xaxis_type="category",
                  yaxis_range=[0,105], yaxis_title="% ID được giao", title="Tỷ lệ ok và có đầu ra theo status publication")
fig.show()
```

Khi đã tách được `ok/partial`, chênh lệch giữa hai tỷ lệ là phần publication có output `partial`, không phải
số bài được xác nhận sai. Tỷ lệ usage cao hơn giúp phản ánh phần dữ liệu vẫn có
thể khai thác, nhưng không loại bỏ nhu cầu QA của các output này.

## 8.3. Version coverage

Mẫu số ở cấp version là **version có trong report M2**, gồm cả `no_tex` và lỗi.
Số version M1 được đặt cạnh để thấy khác biệt phạm vi. Version của ID thiếu
report không được tự gán một trạng thái M2. Vì vậy tỷ lệ trên version ghi nhận
không thay thế tỷ lệ theo toàn bộ publication được giao ở mục 8.2.

```{code-cell} python
:tags: [remove-input]
version_rows = []
for r in ranges:
    m = r["m2"]; c = m["version_status"]; n = m["versions"]
    ok = cr.strict_count(m, "version")
    version_rows.append({"Range": r["member"], "Version M1 ghi nhận": r["m1"]["versions"],
        "Version M2 ghi nhận": n, "ok": ok, "partial": cr.strict_count(m, "version", "partial"),
        "ok/partial chưa tách": c.get("ok_or_partial", 0),
        "no_tex": c.get("no_tex", 0),
        "failed/skipped": c.get("failed", 0)+c.get("skipped", 0),
        "Ok rate": ok/n if n and ok is not None else None,
        "Usage success rate": cr.usage_count(m, "version")/n if n else None})
version_columns = ["Version M1 ghi nhận", "Version M2 ghi nhận", "ok", "partial", "ok/partial chưa tách", "no_tex", "failed/skipped"]
total = {key: cr.total_known(row[key] for row in version_rows) for key in version_columns}
version_rows.append({"Range": "Tổng có dữ liệu", **total,
    "Ok rate": total["ok"] / total["Version M2 ghi nhận"] if total["ok"] is not None else None,
    "Usage success rate": sum(cr.usage_count(r["m2"], "version") for r in ranges) / total["Version M2 ghi nhận"]})
version_table = version_rows if any(row["ok/partial chưa tách"] for row in version_rows) else [
    {key:value for key,value in row.items() if key != "ok/partial chưa tách"} for row in version_rows]
display(cr.table(version_table, percent=["Ok rate", "Usage success rate"]))
cr.stacked(ranges, "m2", "Trạng thái parsing M2 theo version").show()
```

CSV coverage từng range lưu ID, số version M1 khai báo/quan sát, trạng thái M2
publication và số version M2 có output/hierarchy khi có bằng chứng chi tiết. Giá trị
không có số đo được để trống, không thay bằng 0. Bảng sau minh họa lỗi xử lý M2 và các dạng thiếu coverage của output `partial` trên bốn
range. Mỗi dạng có một ví dụ trong từng range có ghi nhận; `no_tex` được thống kê
riêng trong bảng trạng thái. Các ví dụ không được dùng để suy ra tỷ lệ toàn corpus.

```{code-cell} python
:tags: [remove-input]
coverage = cr.coverage_frames(ranges)
case_examples = cr.coverage_examples(ranges, coverage)
display(cr.table(case_examples))
```

Biểu đồ coverage dưới đây dùng số version thực sự có cạnh hierarchy theo từng
publication, so với số version M1 khai báo. Hover hiển thị ID và trạng thái M2;
điểm trùng nhau vẫn được giữ như các quan sát riêng. Mẫu số 0 hoặc số đo chưa
có không được thay bằng 0%.

```{code-cell} python
:tags: [remove-input]
fig = go.Figure()
for r in ranges:
    subset = coverage[coverage["member"].eq(r["member"]) & coverage["expected_versions"].gt(0)
                      & coverage["m2_hierarchy_versions"].notna()]
    fig.add_scatter(x=subset["expected_versions"], y=subset["m2_hierarchy_versions"] / subset["expected_versions"] * 100,
                    mode="markers", name=r["member"], opacity=.45,
                    customdata=subset[["arxiv_id", "m2_status"]].to_numpy(),
                    hovertemplate="%{customdata[0]}<br>M2: %{customdata[1]}<br>%{x} version M1<br>%{y:.2f}% có hierarchy<extra>%{fullData.name}</extra>")
fig.update_layout(template="plotly_white", xaxis_title="Version M1 khai báo của publication",
                  yaxis_title="% version có output hierarchy", title="Coverage từng publication so với version M1")
fig.show()
```

## 8.4. Element và BibTeX trước/sau dedup

Element được đo bằng **occurrence không phải root trong hierarchy** trước dedup
và element không phải root phân biệt sau dedup. Không trộn số này với tổng node
có root. BibTeX được đếm trước và sau hợp nhất trong từng publication qua version;
không suy số công trình duy nhất toàn nhóm từ tổng entry các publication.

Các chỉ số trước/sau dedup sử dụng cùng phạm vi publication. Ô không có phép đo được giữ trống.

```{code-cell} python
:tags: [remove-input]
dedup_rows = []
for r in ranges:
    m = r["m2"]
    dedup_rows.append({"Range": r["member"], "Element trước": m["elements_before"], "Element sau": m["elements_after"],
        "Giảm element": 1-m["elements_after"]/m["elements_before"] if m["elements_before"] else None,
        "BibTeX trước": m["bibtex_before"], "BibTeX sau": m["bibtex_after"],
        "Giảm BibTeX": 1-m["bibtex_after"]/m["bibtex_before"] if m["bibtex_before"] else None})
pooled = {key: cr.total_known(row[key] for row in dedup_rows)
          for key in ("Element trước", "Element sau", "BibTeX trước", "BibTeX sau")}
dedup_rows.append({"Range": "Tổng có dữ liệu", **pooled,
    "Giảm element": 1 - pooled["Element sau"] / pooled["Element trước"] if pooled["Element trước"] else None,
    "Giảm BibTeX": 1 - pooled["BibTeX sau"] / pooled["BibTeX trước"] if pooled["BibTeX trước"] else None})
display(cr.table(dedup_rows, percent=["Giảm element", "Giảm BibTeX"]))
for kind in ["Element", "BibTeX"]:
    fig = go.Figure()
    for phase,color in [("trước", "#7D9EB5"), ("sau", "#168678")]:
        column = f"{kind} {phase}"
        fig.add_bar(x=[x["Range"] for x in dedup_rows[:-1]], y=[x[column] for x in dedup_rows[:-1]], name=phase,
                    marker_color=color, hovertemplate="Range %{x}<br>%{y:,}<extra>%{fullData.name}</extra>")
    fig.update_layout(barmode="group", template="plotly_white", xaxis_type="category",
                      yaxis_title="Số occurrence/entry", title=f"{kind}: trước và sau dedup")
    fig.show()
```

## 8.5. Kiểm tra đầu ra và citation coverage

Citation coverage dưới đây là tỷ lệ khóa cite xuất hiện trong nội dung có entry
BibTeX tương ứng trong publication; không phải tỷ lệ matching đúng với S2.
Validator báo lỗi/cảnh báo về schema, cây và citation; schema hợp lệ không chứng
minh mọi câu, công thức hay bibliography được khôi phục đúng.

```{code-cell} python
:tags: [remove-input]
qa_rows = []
for r in ranges:
    m = r["m2"]
    qa_rows.append({"Range": r["member"], "Lỗi validator": m["validation_errors"],
        "Cảnh báo validator": m["validation_warnings"], "Khóa cite có entry": m["citation_found"],
        "Khóa cite xét": m["citation_total"],
        "Citation coverage": m["citation_found"]/m["citation_total"] if m["citation_total"] else None,
        "Version cần export nhưng thiếu": m["missing_table_versions"],
        "Version export ngoài trạng thái cho phép": m["unexpected_table_versions"]})
pooled = {key: cr.total_known(row[key] for row in qa_rows) for key in qa_rows[0]
          if key not in ("Range", "Citation coverage")}
qa_rows.append({"Range": "Tổng có dữ liệu", **pooled,
    "Citation coverage": pooled["Khóa cite có entry"] / pooled["Khóa cite xét"] if pooled["Khóa cite xét"] else None})
display(cr.table(qa_rows, percent=["Citation coverage"]))
```

Không cộng số warning với số version `partial`: một version có thể có nhiều
warning, và các diagnostics không nhất thiết cùng mức tác động. Khi dùng phần
`partial`, cần giữ nguyên evidence cho từng version và xác minh cấu trúc/
bibliography liên quan đến tác vụ phía sau. Đo thời gian và RAM parser thuộc
[chương hiệu năng](09_performance.md), không thay bằng số đo crawl M1.

### QA các publication `partial`

QA đọc các bảng Parquet xuất ra để kiểm tra schema, ID, khóa tham chiếu,
parent/cycle và sự nhất quán của hierarchy public/internal. Các bảng dưới chỉ
xét range có evidence QA; trạng thái parser được giữ nguyên. Có hierarchy
nghĩa là tồn tại cạnh ngoài document root, chưa chứng minh nội dung đầy đủ.

```{code-cell} python
:tags: [remove-input]
partial_rows = []
root_rows = []
diagnostic_rows = []
qa_pending = []
for r in ranges:
    q = r["m2"].get("partial_qa")
    if not q:
        qa_pending.append(r["member"])
        continue
    partial_rows.append({"Range": r["member"], "Paper partial": q["partial_publications"],
        "Có hierarchy": q["partial_with_hierarchy"], "Không có BibTeX entry": q["partial_without_bibtex"],
        "Có cảnh báo thiếu cite key": q["partial_missing_citation_keys"]})
    root_rows.append({"Range": r["member"], "Lỗi cấu trúc": q["structural_errors"],
        "Version có root": q["usable_roots"], "Version có hierarchy": q["versions_with_hierarchy"],
        "Version chỉ có root": len(q["root_only_versions"])})
    diagnostic_rows.append({"Range": r["member"], "Paper có bib_review": q["bib_review_partial_publications"],
        "Paper có diagnostics điều kiện": q["unresolved_conditional_partial_publications"],
        "Paper có vấn đề include": q["include_issue_partial_publications"]})
if partial_rows:
    display(cr.table(partial_rows))
    display(cr.table(diagnostic_rows))
    fig = go.Figure()
    for field in ["Paper partial", "Có hierarchy"]:
        fig.add_bar(x=[x["Range"] for x in partial_rows], y=[x[field] for x in partial_rows], name=field,
                    hovertemplate="Range %{x}<br>%{y:,} paper<extra>%{fullData.name}</extra>")
    fig.update_layout(barmode="group", template="plotly_white", xaxis_type="category",
                      title="Đầu ra partial và phần có hierarchy", yaxis_title="Số publication")
    fig.show()
for r in ranges:
    q = r["m2"].get("table_qa")
    if q and not r["m2"].get("partial_qa"):
        root_rows.append({"Range": r["member"], "Lỗi cấu trúc": q["structural_errors"],
            "Version có root": q["usable_roots"], "Version có hierarchy": q["versions_with_hierarchy"],
            "Version chỉ có root": q["root_only_versions"]})
if root_rows:
    root_rows.append({"Range": "Tổng range có QA", **{
        key: cr.total_known(row[key] for row in root_rows) for key in root_rows[0] if key != "Range"}})
    display(cr.table(root_rows))
if qa_pending:
    print("Range chưa có đủ trạng thái/QA để tách riêng nhóm partial: " + ", ".join(qa_pending))
```

Nhóm chưa có BibTeX entry và nhóm có cảnh báo citation có thể giao nhau, không
cộng để suy số paper lỗi. Không có entry chưa tự chứng minh parser làm mất
bibliography; cần đối chiếu nguồn. Citation key do bộ tách hiện tại phát hiện
cũng là cờ kiểm tra, chưa phải từng lỗi được xác minh thủ công. Ô không có số
đo diagnostics theo version được giữ trống, không diễn giải là không có rủi ro.

`BIB_SOURCE_CONFLICT` biểu thị cùng key nhưng metadata từ các nguồn bibliography
trong một version khác nhau; code ưu tiên nguồn và chỉ bổ sung trường thiếu khi
đủ điều kiện. `BIB_UNIFY_FIELD_CONFLICT` xuất hiện khi hợp nhất bibliography qua
version, cũng có thể phát hiện mâu thuẫn trong cùng version. Với khác biệt thực,
code thường giữ giá trị version mới hơn, nhưng giữ danh sách tác giả đầy đủ hơn
khi danh sách mới ngắn đi và lưu cảnh báo. Giá trị được chọn chưa mặc nhiên là
metadata đúng; không loại toàn bộ paper chỉ vì một entry cần review.

Ca `24120058 / 2507.06075` có hai version `partial` với
`DOCUMENT_END_MISSING` và `UNTERMINATED_CONDITIONAL`: mỗi version chỉ xuất một
document root chứa `\papertitle`, không có hierarchy hoặc BibTeX. Ca này chưa
đủ cho phân tích thân bài hay matching bibliography, dù bảng hợp lệ theo
validator. Vì vậy số version có root và số version có hierarchy được đo riêng;
usage success rate vẫn giữ công thức theo status, không được hiểu là tỷ lệ
đã xác nhận đầy đủ nội dung. Chi tiết từng paper nằm trong
`data/corpus_results/qa/*_partial_publications.csv`.
