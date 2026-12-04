---
title: 7. Khử trùng phần tử và lược đồ dữ liệu
short_title: 07. Khử trùng phần tử
label: m2-06-element-dedup
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 7. Khử trùng phần tử và lược đồ dữ liệu

Chương này mô tả bước cuối của parser: hợp nhất các node của mọi version trong
một publication thành bảng `elements`, ghi quan hệ cha–con theo từng version
vào `hierarchy`, rồi xuất Parquet. Số liệu định lượng của chương
này chỉ là pilot 60 publication; số liệu theo từng range nằm ở
[](#m2-08-results-qa).

## 7.1. Bài toán

Một publication có thể có nhiều version, và phần lớn nội dung giữ nguyên giữa
các version liên tiếp. Nếu mỗi version lưu riêng mọi node thì cùng một câu hay
một công thức được ghi lại nhiều lần. Đặc tả M2 yêu cầu nội dung giống hệt sau
chuẩn hóa chỉ được lưu một lần trong `elements`; các version dùng chung
`element_id`, còn `hierarchy` ghi parent của element trong từng version để khôi
phục cấu trúc riêng của version đó.

Đầu vào của bước này là danh sách `ParsedDocument` của **một** publication (mọi
version), do [](#m2-03-hierarchy) tạo ra sau chuẩn hóa ở [](#m2-04-standardization)
và sau khi citation key đã được ánh xạ theo bibliography hợp nhất ở
[](#m2-05-bibliography). Dedup không chuẩn hóa lại văn bản, không so khớp mờ và
không bao giờ gộp element giữa hai publication: trạng thái dedup được tạo mới
cho mỗi publication.

```{mermaid}
flowchart LR
    A[ParsedDocument của từng version] --> B[Khóa kind và content, pool theo occurrence]
    B --> C[elements: element_id dùng chung]
    B --> D[hierarchy: cạnh theo version]
    E[Bibliography hợp nhất] --> F[bibtex]
    C --> G[Export Parquet tất định]
    D --> G
    F --> G
    G --> H[Validator và QA]
```

*Sơ đồ 7.1. Luồng từ cây của từng version đến các bảng Parquet.*

## 7.2. Khóa dedup và `element_id`

**Khóa.** Mọi node không phải root được khớp theo cặp `(kind, content)` chính xác
trong phạm vi một publication. `content` là chuỗi do hierarchy parser chuẩn hóa.
Cha, vị trí, version, `local_id` và tên tệp nguồn không nằm trong khóa, nên một
đoạn hay một danh sách không đổi có thể chuyển sang cha khác ở version sau và
vẫn giữ `element_id`; cạnh `hierarchy` được ghi riêng cho từng version.

`kind` bắt buộc nằm trong khóa. Một `paragraph` chỉ có một câu có `content`
trùng với `sentence` con của nó; nếu bỏ `kind`, hai node thành một element và
sinh cạnh `(s1, s1)` tự trỏ vào chính nó.

**Pool đại diện.** Chỉ dùng một ID cho mỗi khóa là chưa đủ, vì `hierarchy` chỉ
có bốn cột và không có ID cho từng lần xuất hiện. Hai subsection cùng tên
`Results` dưới hai section khác nhau sẽ thành một element nhận con của cả hai;
các `list`/`list_item` rỗng lồng nhau còn tạo chu trình. Vì vậy mỗi khóa có một
danh sách ID đại diện (pool), và trong một version mỗi đại diện chỉ được dùng
tối đa một lần:

- lần xuất hiện thứ *k* (đếm từ 0) của khóa trong version dùng đại diện thứ *k*
  nếu pool đã có;
- nếu pool chưa đủ thì tạo element mới. Khi pool đã có đại diện của khóa đó
  (nội dung lặp trong cùng version), code ghi cảnh báo
  `DEDUP_STRUCTURAL_OCCURRENCE`;
- version sau dùng lại đại diện theo thứ tự gặp lần đầu, bất kể cha hay vị trí cũ.

Đoạn rút gọn từ `_Publication._identify`:

```python
def _identify(self, node, positions, version):
    key = (node.kind, node.content)
    candidates = self.table.setdefault(key, [])    # pool của khóa
    position = positions.get(key, 0)               # lần thứ mấy trong version này
    positions[key] = position + 1
    if position < len(candidates):
        return candidates[position]                # dùng lại đại diện
    element_id = self._new_element(node, version)  # <paper_key>#<tiền tố><n>
    if candidates:
        self.warnings.append(f"v{version}: DEDUP_STRUCTURAL_OCCURRENCE: ...")
    candidates.append(element_id)
    return element_id
```

Mã đầy đủ: [`deduplication.py`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/deduplication.py#L116-L131);
chính sách và các ca kiểm thử nằm ở
[`DEDUP_POLICY.md`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/docs/DEDUP_POLICY.md).

Hệ quả của việc khớp theo thứ tự xuất hiện: nếu version sau chèn thêm một node
có cùng `(kind, content)` ở đầu danh sách, các đại diện dịch chỗ. Cấu trúc từng
version vẫn đúng, nhưng không có bảo đảm rằng cùng `element_id` luôn là cùng
một node theo nghĩa ngữ nghĩa khi nội dung lặp lại mà không có nhãn phân biệt.

**`element_id`.** Định dạng là `<paper_key>#<tiền tố><n>`. `paper_key` là hàm
`paper_key` của M1: đổi `.` thành `-` và `/` thành `__` (`2310.12345` thành
`2310-12345`, `hep-th/9901001` thành `hep-th__9901001`). Tiền tố phụ thuộc `kind`:

| `kind` | Tiền tố |
|:--|:--|
| `part`, `chapter`, `section`, `subsection`, `subsubsection`, `paragraph_heading`, `subparagraph_heading` | `h` |
| `abstract`, `appendix`, `acknowledgements` | `b` |
| `paragraph` | `p` |
| `sentence` | `s` |
| `equation` | `eq` |
| `figure` | `fig` |
| `list` | `l` |
| `list_item` | `i` |
| `kind` khác | `x`, kèm cảnh báo `DEDUP_UNKNOWN_KIND` |

*Bảng 7.1. Tiền tố `element_id` theo `kind` (hằng số `KIND_PREFIX`).*

`n` là bộ đếm riêng cho từng tiền tố trong một publication, tăng mỗi khi tạo
element mới. Version được xử lý theo số tăng dần, và trong mỗi version cây được
duyệt theo thứ tự pre-order. Do đó ID tất định với cùng đầu vào, và thêm một
version ở cuối không đổi ID đã cấp. Ngược lại, thay đổi một version trước có
thể làm ID của các element tạo sau đó dịch số, nên publication phải được xử lý
trọn vẹn trong một lần.

**Root.** Mỗi version có root (`status` là `ok` hoặc `partial`) tạo đúng một
element `kind = document` với ID `<paper_key>#root<N>`, trong đó `N` là số
version thật, không dùng bộ đếm. Root không đi qua khóa dedup, nên hai version
giống hệt vẫn có hai root khác nhau. Root nằm trong `elements` nhưng chỉ xuất
hiện ở cột `parent_id` của `hierarchy`: mọi cạnh cấp một của version `N` có
`parent_id` là `#rootN`. Nếu node gốc có `kind` khác `document`, code ghi cảnh
báo và vẫn xuất `kind = document`.

**Cha và lặp lại trong cùng version.** Nhờ pool, mỗi node không phải root trong
một version có ID riêng và đúng một parent; không có dòng `hierarchy` lặp. Hai
node `sentence "Yes."` trong cùng đoạn nhận hai ID khác nhau thay vì hai dòng
giống hệt. Ngược lại, cùng một element có parent khác nhau ở hai version là hợp
lệ. Trước khi trả kết quả, mỗi version còn được kiểm tra không có tự trỏ hoặc chu
trình; nếu có, hàm ném `DedupError` kèm `arxiv_id`, `version`, `element_id` và
không trả bảng cho publication đó.

## 7.3. Thống kê dedup và mẫu số

Tỷ lệ giảm do dedup được tính bằng

$$
\text{dedup rate} = 1 - \frac{\text{unique non-root elements}}{\text{non-root occurrences}}
$$

- **Mẫu số** (non-root occurrences): số lần xuất hiện của node không phải root,
  tức số dòng của `hierarchy`, qua mọi version có hierarchy (`ok` hoặc `partial`).
- **Tử số của phân số** (unique non-root elements): số element không phải root,
  tức số `element_id` phân biệt trong `hierarchy`. Tỷ lệ dedup là phần occurrence
  bị loại, `1 −` phân số này.
- Root bị loại khỏi cả hai vế vì không bao giờ được dedup. Tổng dòng của
  `elements` vì vậy lớn hơn số element không phải root đúng bằng số root.
- Version `no_tex`, `failed` và `skipped` không có dòng hierarchy nên không nằm
  trong mẫu số.

Ví dụ nhỏ: hai version của publication `2310.12345` giống nhau, trừ một câu.
Các hàng dưới đây là kết quả chạy đúng hàm `deduplicate_with_stats` trên hai cây nhỏ đó, được ghi lại trong trang để bảng tính lại được
khi build.

```{code-cell} python
:tags: [remove-input]
import json
import sys
from pathlib import Path
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from IPython.display import display
pio.renderers.default = "plotly_mimetype"
for base in [Path.cwd(), *Path.cwd().parents]:
    if (base / "corpus_results.py").is_file():
        sys.path.insert(0, str(base)); break
import corpus_results as cr

K = "2310-12345#"
example_elements = pd.DataFrame([
    ("root1", "document", "Matching paper", "1"), ("h1", "section", "Introduction", "1, 2"),
    ("p1", "paragraph", "We study matching. Results are good.", "1"),
    ("s1", "sentence", "We study matching.", "1, 2"), ("s2", "sentence", "Results are good.", "1"),
    ("root2", "document", "Matching paper", "2"),
    ("p2", "paragraph", "We study matching. Results are strong.", "2"),
    ("s3", "sentence", "Results are strong.", "2")],
    columns=["element_id", "kind", "content", "Dùng ở version"])
example_hierarchy = pd.DataFrame([
    (1, "h1", "root1", 1), (1, "p1", "h1", 2), (1, "s1", "p1", 3), (1, "s2", "p1", 4),
    (2, "h1", "root2", 1), (2, "p2", "h1", 2), (2, "s1", "p2", 3), (2, "s3", "p2", 4)],
    columns=["version", "element_id", "parent_id", "position"])
display(example_elements.assign(element_id=K + example_elements["element_id"])
        .style.hide(axis="index").format(escape="html"))
display(example_hierarchy.assign(element_id=K + example_hierarchy["element_id"],
        parent_id=K + example_hierarchy["parent_id"]).style.hide(axis="index").format(escape="html"))
occurrences = len(example_hierarchy)
unique = example_hierarchy["element_id"].nunique()
display(cr.table([{"Occurrence không phải root": occurrences, "Element không phải root": unique,
    "Dòng elements (gồm 2 root)": len(example_elements),
    "Dedup rate": 1 - unique / occurrences}], percent=["Dedup rate"]))
```

*Bảng 7.2. Ví dụ hai version: `elements`, `hierarchy` (có `position`) và tỷ lệ 1 − 6/8 = 25%.*

Section `h1` và câu `s1` được dùng chung ở hai version; `p2` và `s3` chỉ xuất hiện ở
version 2 vì nội dung khác; hai root không gộp. Có 8 occurrence không phải root
và 6 element không phải root, nên tỷ lệ là 25%.

Mỗi tỷ lệ trong `qa_report.json` do `qa_report.py` sinh ra có dạng
`{numerator, denominator, denominator_definition, value}`; số BibTeX trước dedup
là tổng số entry mà bước bibliography trích được qua các version, còn số sau là
số dòng của `bibtex`. Cách hợp nhất entry được mô tả ở [](#m2-05-bibliography).

Bảng sau đọc `data/m2_qa_report.json`: pilot offline gồm 60 publication và 94
version nguồn (93 có TeX; 72 `ok`, 21 `partial`, 1 `no_tex`), validator không có
lỗi hay cảnh báo.

```{code-cell} python
:tags: [remove-input]
data_dir = next(base / "data" for base in [Path.cwd(), *Path.cwd().parents]
                if (base / "data/m2_qa_report.json").is_file())
pilot = json.loads((data_dir / "m2_qa_report.json").read_text(encoding="utf-8"))
dedup = pilot["tables"]["element_dedup"]
bib = pilot["tables"]["bibtex"]
rows = [{"Đối tượng": "Element không phải root", "Trước dedup": dedup["non_root_occurrences"],
         "Sau dedup": dedup["unique_non_root_elements"]},
        {"Đối tượng": "Entry BibTeX", "Trước dedup": bib["entries_before_dedup"],
         "Sau dedup": bib["entries_after_dedup"]}]
for row in rows:
    row["Bị loại"] = row["Trước dedup"] - row["Sau dedup"]
    row["Tỷ lệ giảm"] = row["Bị loại"] / row["Trước dedup"]
display(cr.table(rows, percent=["Tỷ lệ giảm"]))
fig = go.Figure()
for phase, color in [("Trước dedup", "#7D9EB5"), ("Sau dedup", "#168678")]:
    fig.add_bar(x=[r["Đối tượng"] for r in rows], y=[r[phase] for r in rows], name=phase,
                marker_color=color, hovertemplate="%{x}<br>%{y:,}<extra>%{fullData.name}</extra>")
fig.update_layout(barmode="group", template="plotly_white", yaxis_title="Số occurrence/entry",
                  title="Pilot 60 publication: trước và sau dedup")
fig.show()
```

*Bảng 7.3 và hình 7.1. Pilot 60 publication / 94 version. Mẫu số của dòng element
là occurrence không phải root; mẫu số của dòng BibTeX là tổng entry trước hợp nhất
qua các version trong từng publication.*

Trong pilot, 13.021 trên 43.475 occurrence không phải root bị loại, tức khoảng
29,95%; với BibTeX là 2.051 trên 6.633 entry, khoảng 30,92%. Hai tỷ lệ có mẫu số
khác nhau và đo hai cơ chế hợp nhất khác nhau, nên không so sánh chúng như một
chỉ số duy nhất. Mẫu 60 bài cũng chưa đủ để suy ra tỷ lệ của một range; số theo
range (với cùng định nghĩa element) nằm ở mục 8.4 của [](#m2-08-results-qa).

## 7.4. Schema đầu ra

Exporter ghi bốn file Parquet. Ba bảng đầu là bảng công bố; `hierarchy_internal`
chỉ phục vụ nội bộ.

```{code-cell} python
:tags: [remove-input]
schema_rows = [
    ("elements", "element_id", "string", "Không"), ("elements", "arxiv_id", "string", "Không"),
    ("elements", "kind", "dictionary<int32, string>", "Có (không ghi null)"),
    ("elements", "content", "string", "Có (không ghi null)"),
    ("hierarchy", "arxiv_id", "string", "Không"),
    ("hierarchy", "version", "int32", "Có (không ghi null)"),
    ("hierarchy", "element_id", "string", "Không"), ("hierarchy", "parent_id", "string", "Không"),
    ("hierarchy_internal", "arxiv_id … parent_id", "như hierarchy", "như hierarchy"),
    ("hierarchy_internal", "position", "int32", "Không"),
    ("bibtex", "arxiv_id", "string", "Không"), ("bibtex", "citation_key", "string", "Không"),
    ("bibtex", "entry_type", "dictionary<int32, string>", "Có"),
    ("bibtex", "title, doi, journal, url", "string", "Có"),
    ("bibtex", "authors", "list<string>", "Có"), ("bibtex", "year", "int32", "Có")]
display(pd.DataFrame(schema_rows, columns=["Bảng", "Cột", "Kiểu Arrow", "Nullable"])
        .style.hide(axis="index").format(escape="html"))
order_rows = [("elements", "element_id"), ("hierarchy", "arxiv_id, version, position"),
              ("hierarchy_internal", "arxiv_id, version, position"),
              ("bibtex", "arxiv_id, citation_key")]
display(pd.DataFrame(order_rows, columns=["Bảng", "Khóa sắp xếp dòng"]).style.hide(axis="index").format(escape="html"))
```

*Bảng 7.4 và 7.5. Schema và thứ tự dòng, theo `ELEMENTS_SCHEMA`, `HIERARCHY_SCHEMA`,
`HIERARCHY_INTERNAL_SCHEMA`, `BIBTEX_SCHEMA` và `SORT_KEYS` trong
[`export.py`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/export.py#L41-L84).*

Một số điểm cần đọc cùng bảng:

- **`kind`, `content`, `version`** được khai báo nullable vì đặc tả không buộc
  non-null, nhưng exporter từ chối dòng đầu vào có null ở các cột này và
  validator coi null ở đó là lỗi. Chuỗi rỗng ở `element_id`, `arxiv_id`,
  `parent_id`, `citation_key` cũng là lỗi. Một `content` rỗng thì hợp lệ.
- **`position`** là số thứ tự pre-order của node trong version, bắt đầu từ 1 và
  không tính root. Cột này chỉ nằm trong `hierarchy_internal`, vì bảng công bố
  không được thêm cột. Dòng của `hierarchy.parquet` được ghi theo
  `(arxiv_id, version, position)` nên thứ tự dòng chính là thứ tự cấu trúc, nhưng
  Parquet không bảo đảm thứ tự dòng với công cụ đọc phía sau; nguồn thứ tự đáng
  tin là `hierarchy_internal`.
- **Sắp xếp `elements`** theo `element_id` là so sánh chuỗi, nên `h10` đứng trước `h2`.
- **Version `no_tex`** không có node nên không tạo element nào, kể cả root;
  coverage của version này nằm trong báo cáo QA với `reason` là `NO_TEX_SOURCE`
  hoặc `SOURCE_404`. Số version có root trong bảng vì vậy nhỏ hơn số version
  quan sát. Version `failed` và `skipped` cũng không có dòng bảng.
- **`bibtex`** nhận `BibEntry` của bước bibliography: `citation_key` là khóa chuẩn
  hóa, thiếu `authors` thành `[]`, các trường khác thiếu thành null.
- **Kiểu đầu vào** được kiểm tra chặt hơn pyarrow: số nguyên phải là `int` đúng
  nghĩa (không nhận `bool` hay `float`) và nằm trong khoảng `int32`; `authors`
  phải là `list` hoặc `tuple` các `str`. Lý do là pyarrow có thể âm thầm tách chuỗi
  `"Ada"` thành `['A', 'd', 'a']` hoặc cắt `2020.5` thành `2020`. Cột ngoài schema
  bị từ chối.

## 7.5. Xuất Parquet tất định và an toàn

**Định dạng cố định.** Parquet phiên bản 2.6, data page 1.0, nén `snappy`, có
dictionary và thống kê cột, row group tối đa 1.048.576 dòng, không ghi timestamp.
Dòng được sắp theo khóa ở bảng 7.5 trước khi ghi, nên kết quả không phụ thuộc thứ
tự đầu vào. Cùng dòng thì cho cùng file **chỉ khi cùng phiên bản `pyarrow`**, vì
phiên bản này được ghi trong trường `created_by` của file. Khi đối chiếu byte,
cần giữ cùng phiên bản thư viện xuất Parquet.

**Ghi an toàn.** `export_tables` dựng và kiểm tra cả bốn bảng trước, ghi vào một
thư mục tạm riêng nằm trong `output_dir`, rồi mới đổi tên (`os.replace`) từng file
vào chỗ cũ. Nếu lỗi xảy ra trước bước đổi tên thì output cũ giữ nguyên và thư mục
tạm bị xóa. Mỗi lần đổi tên là nguyên tử, nhưng **bốn lần đổi tên liên tiếp không
nguyên tử như một khối**: lỗi hệ thống đúng lúc đó có thể để lại hỗn hợp file cũ
và mới trong `output_dir`.

**Ghi theo publication.** Với corpus lớn, `write_part` ghi một publication thành
`parts/<bảng>/<paper_key>.parquet`, và `merge_parts` gộp các part vào bảng cuối
mà chỉ giữ một part trong RAM tại một thời điểm. Khi thay một part đã có, các lỗi
`OSError` được xử lý bằng cách khôi phục part cũ; nếu chính việc khôi phục lỗi thì
code ném `PartRollbackError` và giữ lại file khôi phục. Mỗi part phải chứa đúng
một publication và tên file phải khớp `paper_key`; `merge_parts` kiểm tra schema
và điều này trước khi gộp. Kết quả gộp có **cùng các dòng và cùng thứ tự** với
xuất trực tiếp, nhưng **byte khác** vì mỗi part là một row group riêng. Byte của
kết quả gộp ổn định khi các part giống hệt nhau.

## 7.6. Kiểm định và giới hạn

**Validator.** `validate_tables` đọc lại các file Parquet và kiểm tra độc lập với
exporter: schema được khai báo riêng trong `validation.py`, không import từ
`export.py`, nên một lỗi của exporter không tự xác nhận chính nó. Các kiểm tra:

```{code-cell} python
:tags: [remove-input]
checks = [
    ("Tệp và schema", "missing_file, unreadable_file, schema", "Lỗi"),
    ("Giá trị", "null_value, empty_value, invalid_version", "Lỗi"),
    ("Khóa duy nhất và tiền tố", "duplicate_element_id, duplicate_citation_key, publication_prefix", "Lỗi"),
    ("Tham chiếu", "unknown_reference (element_id, parent_id phải có trong elements)", "Lỗi"),
    ("Root theo version", "root_count, root_not_document, document_as_child", "Lỗi"),
    ("Đồ thị theo version", "self_loop, cycle, multi_parent, duplicate_edge", "Lỗi"),
    ("hierarchy và hierarchy_internal", "internal_mismatch", "Lỗi"),
    ("Quy ước root", "root_id_convention", "Cảnh báo"),
    ("Citation", "cite_key_missing", "Cảnh báo"),
    ("Mục References còn sót", "reference_heading", "Cảnh báo")]
display(pd.DataFrame(checks, columns=["Nhóm", "Mã kiểm tra", "Mức"]).style.hide(axis="index").format(escape="html"))
```

*Bảng 7.6. Các nhóm kiểm tra của `validate_tables` ở commit `222d1a4`
([`validation.py`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/validation.py#L89-L100)).*

Các đồ thị được kiểm tra theo từng cặp `(arxiv_id, version)`; mỗi version có
hierarchy phải có đúng một root. Cạnh ngược chiều ở hai version khác nhau không bị
coi là chu trình vì các version không tạo thành một đồ thị chung. Phép đếm
`citation_coverage` và các bảng QA được trình bày ở mục 8.5 của
[](#m2-08-results-qa); validator hợp lệ không chứng minh rằng mọi câu, công thức
hay bibliography đã được khôi phục đúng.

**Các lựa chọn triển khai.**

- tên file, thứ tự dòng, và việc có thêm `hierarchy_internal.parquet` với cột
  `position`;
- cách đặt `element_id`, bảng tiền tố, và giữ nguyên các `kind` mà hierarchy
  parser phát ra (tách `section`, `subsection`, `subsubsection` thay vì một
  `heading` chung);
- `content` của `equation` và `figure` là nguồn của khối; `figure` dùng cho cả
  hình lẫn bảng; `paragraph` giữ toàn văn đoạn nên văn bản của câu có mặt cả ở
  `sentence` lẫn trong `content` của `paragraph` cha;
- khớp chính xác, không fuzzy, và không dedup giữa publication;
- kiểu Arrow, nullable, nén `snappy`, kích thước row group và việc không ghi
  timestamp.

**Giới hạn.**

- Khớp chính xác nên khác biệt nhỏ về văn bản (một dấu câu, một macro được chuẩn
  hóa khác nhau) tạo element mới; dedup không đo mức độ giống nhau.
- Khớp theo thứ tự xuất hiện như ở mục 7.2 chỉ bảo đảm cấu trúc từng version,
  không bảo đảm cùng ID là cùng node ngữ nghĩa khi nội dung lặp lại.
- Các ca kiểm thử của dedup và export dùng dữ liệu tổng hợp; chúng không thay thế
  số liệu trên dữ liệu thật ở chương 8.
- Hiệu quả dung lượng của việc lặp văn bản giữa `sentence` và `paragraph` chưa
  được đo riêng trong chương này.
