---
title: 3. Gán nhãn dữ liệu và chia tập
short_title: 03. Gán nhãn và chia tập
label: m3-03-labelling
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

# 3. Gán nhãn dữ liệu và chia tập

## 3.1. Đơn vị nhãn và phạm vi ứng viên

Mỗi query là một entry BibTeX của M2, khóa `(arxiv_id, citation_key)`. Ứng viên là references có arXiv ID trong catalog M1 của chính publication đó; không tìm nhãn từ references của publication khác. Nhãn dương nối query với một `groundtruth_arxiv_id` duy nhất. Với query đã có nhãn dương, các candidate còn lại là âm trong ma trận học; query chưa xác nhận không tự tạo một hàng toàn âm.

Tập `labels` lưu các cặp matching đã xác nhận. Entry chưa có match không thuộc Q đánh giá; khi xuất predictions cho mọi entry của publication thuộc split, ground truth của entry chưa có nhãn là `null`.

## 3.2. Luồng manual và kiểm tra snapshot

```{mermaid}
flowchart LR
    A["M2 BibTeX + M1 candidate catalog"] --> B["Packet: entries và candidates theo publication"]
    B --> C["Rà title, authors, year, ID/DOI và nguồn bằng chứng"]
    C --> D["Cặp matching xác nhận + fingerprint"]
    A --> E["Pairing đầy đủ trong từng publication"]
    E --> F["Rule xác định, gán duy nhất hoặc abstain"]
    D --> G["Labels + registries + splits"]
    F --> G
    D -.-> H["Replay rule trên manual để kiểm tra"]
    F -.-> H
```

Packet chứa entry và candidate metadata để người rà đối chiếu title, danh sách tác giả, năm, ID và DOI/URL khi có. CSV lưu `member_id`, ID publication, citation key và ID reference của match; có thể giữ difficulty, reason và evidence URL để giải thích ca khó. Fingerprint title và checksum snapshot giúp phát hiện trường hợp key vẫn giữ nguyên nhưng nội dung đã thay đổi. `load_manual_labels` kiểm tra owner, registry, query, candidate và fingerprint với BibTeX; nhãn trùng mâu thuẫn bị từ chối.

Manual registry được giữ độc lập với các dòng nhãn. Một paper được đăng ký manual nhưng chưa có match không được chuyển sang auto chỉ vì vắng dòng trong `labels`. Auto audit trên paper manual là phép kiểm tra rule; các paper đó không được đưa vào auto registry production.

| Ràng buộc | Cách nhóm áp dụng |
|---|---|
| Manual mỗi thành viên | Ít nhất 5 publication, mỗi paper ít nhất 20 cặp match và tổng ít nhất 100 cặp |
| Auto ngoài manual | Tối thiểu `ceil(0,10 × (assigned − manual))` publication theo thành viên; cả nhóm ít nhất 8 paper auto để phục vụ chia tập |
| Với 5.000 assigned và 5 manual/người | Quota tính được là 500 paper auto/người; đây là yêu cầu số lượng, không phải kết quả replay |
| Catalog thiếu hoặc crawl lỗi | Không coi như tập candidate rỗng hợp lệ; xác minh crawl status riêng |
| Pairing cho paper được chọn | Đối chiếu đủ queries và toàn bộ candidate matrix với catalog độc lập |

Tập manual có 5 paper mỗi range, tổng match mỗi range đều trên 100. Kiểm tra từ từng paper cho thấy số match nhỏ nhất là 28, vượt mức tối thiểu 20; bảng giữ số GT ít nhất/paper theo range để không suy quota từ trung bình.

## 3.3. Rule auto: ưu tiên bằng chứng nhất quán

Rule chạy offline từ metadata/đặc trưng pairing, trước bước train. Một entry được gán khi đúng một candidate thỏa điều kiện; không có hoặc nhiều candidate thỏa thì abstain. Các điều kiện triển khai trong [`_rule_matches`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/labels.py) theo thứ tự sau.

| Nhánh | Điều kiện nhận candidate | Lý do và ca từ chối |
|---|---|---|
| ID arXiv tường minh | Chỉ một ID hit; title normalized trùng, hoặc title similarity ≥ 0,95, hoặc ≥ 0,80 kèm ít nhất hai cặp tác giả tương thích; không có cờ mâu thuẫn metadata/tác giả đầy đủ | ID có thể bị ghi nhầm hoặc gắn sai metadata, nên không nhận chỉ dựa vào chuỗi ID |
| Title normalized trùng | Năm chênh không quá 2 và tín hiệu tác giả thuộc nhóm first/coauthors/etal/organization | Title chung hoặc trùng không đủ để nhận khi tác giả/năm mâu thuẫn |
| Title trùng nhưng entry thiếu năm | Tín hiệu first hoặc coauthors và ít nhất hai cặp tác giả tương thích | Thiếu năm cần bằng chứng tác giả mạnh hơn, không coi năm thiếu là khớp |
| Title gần giống, không có ID tường minh | Similarity ≥ 0,95, năm chênh không quá 2, và ít nhất hai cặp tác giả tương thích hoặc tác giả đầu tương thích | Hạn chế nhận chỉ vì title gần nhau; không dùng nhánh yếu này để bỏ qua một ID tường minh |

Entry chứa nhiều ID khác nhau hoặc có nhiều exact-ID hit được giữ mơ hồ. Candidate ID bị bác do thiếu bằng chứng/title hoặc mâu thuẫn không được xét lại qua nhánh metadata yếu hơn. Khi entry có ID nhưng cần fallback, rule chỉ xét candidate khác với title normalized trùng. Nếu tồn tại candidate title trùng nhưng không qua gate tác giả/năm, code không chuyển tiếp sang nhánh title gần giống để ép tạo match.

Tín hiệu tác giả phân biệt tác giả đầu, nhiều coauthor, dạng `et al.` và tên tổ chức; kiểm tra tên không chỉ dựa một từ trùng. Năm reference ưu tiên ngày được cung cấp hợp lệ; chỉ dùng năm từ arXiv ID khi ngày thiếu/không đọc được. Đây là năm đối chiếu, không khẳng định `ref_submission_date` S2 là ngày nộp arXiv. Ngưỡng ±2 cho phép khác biệt năm preprint/xuất bản, nhưng vẫn loại ca chênh lớn. Chuẩn hóa và công thức similarity nằm ở [chương 4](04_features.md).

Các gate thiên về gán ít nhưng có bằng chứng tương đối rõ; abstention được giữ để review. Việc này giảm áp lực gán sai trên dữ liệu thiếu, nhưng làm bỏ qua một số match thật. Metadata candidate tự nó không phải nguồn chân lý: nếu nhiều trường của cùng record bị trộn, rule vẫn có thể nhận sai như ca ở mục 3.7.

## 3.4. Tập manual trên bốn range

Đơn vị thống kê là một entry M2 trên paper manual, tính một lần. Tập GT dùng chung cho kiểm chứng rule và lần huấn luyện gồm 1.262 match. Các entry ngoài tập nhãn này giữ GT trống. **GT trống không đồng nghĩa đã xác nhận không có reference khớp.** Tập manual bao phủ 20 paper trên bốn tập ID.

```{code-cell} python
:tags: [remove-input]
import json
from pathlib import Path
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
pio.renderers.default = "plotly_mimetype"
from IPython.display import display
for base in [Path.cwd(), *Path.cwd().parents]:
    audit_dir = base / "data" / "label_audit"
    if (audit_dir / "summary_manual_normalized.csv").is_file():
        break
else:
    raise FileNotFoundError("Thiếu book/data/label_audit")
manual = pd.read_csv(audit_dir / "summary_manual_normalized.csv", dtype={"member_id": str})
auto = pd.read_csv(audit_dir / "summary_auto_normalized.csv", dtype={"member_id": str})
causes = pd.read_csv(audit_dir / "summary_causes_normalized.csv", dtype={"member_id": str})
manual_papers = pd.read_csv(audit_dir / "summary_manual_papers.csv", dtype={"member_id": str, "arxiv_id": str})
member_order = ["24120027", "24120046", "24120058", "24120085"]
manual_table = manual.rename(columns={
    "member_id": "MSSV", "manual_entries_evaluated": "Entry M2 xét",
    "manual_matches": "Có GT", "manual_ground_truth_blank": "GT trống"})
paper_counts = manual_papers.groupby("member_id").size().to_dict()
paper_counts["TOTAL"] = len(manual_papers)
manual_table.insert(1, "Paper manual", manual["member_id"].map(paper_counts))
min_matches = manual_papers.groupby("member_id")["manual_matches"].min().to_dict()
min_matches["TOTAL"] = int(manual_papers["manual_matches"].min())
manual_table["GT ít nhất/paper"] = manual["member_id"].map(min_matches)
manual_table["MSSV"] = manual_table["MSSV"].replace({"TOTAL": "Tổng"})
display(manual_table.style.hide(axis="index").format({
    c: "{:,.0f}" for c in manual_table.columns if c != "MSSV"}))
```

20 paper có 1.938 entry xét, trong đó 1.262 entry có GT và 676 GT trống. Đây là quy mô tập chẩn đoán được chọn manual; không phải mẫu ngẫu nhiên đại diện toàn corpus.

## 3.5. Kết quả replay rule trên manual

Rule xét lại tất cả entry M2 của các paper manual, sau đó đối chiếu dự đoán với GT và bằng chứng kiểm chứng độc lập. Replay không biến các paper này thành dữ liệu auto production.

```{code-cell} python
:tags: [remove-input]
columns = {
    "member_id": "MSSV", "auto_matches_total": "Auto gán",
    "auto_correct_on_manual_gt": "Đúng GT",
    "auto_wrong_target_on_manual_gt": "Sai trên GT",
    "auto_abstained_on_manual_gt": "Bỏ qua GT",
    "auto_assigned_on_blank_gt": "Gán trên GT trống",
    "incomparable_manual_matches": "Chưa so được",
}
result = auto[list(columns)].rename(columns=columns).replace({"MSSV": {"TOTAL": "Tổng"}})
display(result.style.hide(axis="index").format({c: "{:,.0f}" for c in result.columns if c != "MSSV"}))
```

Trong 1.262 match manual, rule khôi phục đúng 1.224 và bỏ qua 38; không có chọn sai target trên các entry có GT. Rule gán tổng cộng 1.227 entry: 1.224 đúng GT và 3 gán trên GT trống. Các đẳng thức `1.262 = 1.224 + 38` và `1.227 = 1.224 + 3` đối chiếu các số đếm trong bảng.

Ba gán trên GT trống gồm **1 ca false positive đã xác minh** và **2 ca ngoài phạm vi chấm theo tập GT chốt**. Ca FP được tính vào mẫu số precision; hai ca còn lại không được tính vào mẫu số này. GT trống không tự được xem là nhãn âm.

```{code-cell} python
:tags: [remove-input]
verified = auto["auto_matches_total"] - auto["auto_on_blank_gt_not_scored"]
precision = auto["auto_correct_on_manual_gt"] / verified
recall = auto["auto_correct_on_manual_gt"] / auto["manual_matches"]
metric_table = pd.DataFrame({
    "MSSV": auto["member_id"].replace({"TOTAL": "Toàn nhóm"}),
    "Precision trên gán được đối chiếu": [f"{p:.2%} ({n:,}/{d:,})" for p,n,d in zip(precision,auto["auto_correct_on_manual_gt"],verified)],
    "Recall trên GT manual": [f"{r:.2%} ({n:,}/{d:,})" for r,n,d in zip(recall,auto["auto_correct_on_manual_gt"],auto["manual_matches"])],
})
display(metric_table.style.hide(axis="index"))
```

Precision trên các gán được đối chiếu là **99,92% (1.224/1.225)**, tính cả FP đã xác minh và loại hai gán trên GT trống ngoài phạm vi chấm. Recall là **96,99% (1.224/1.262)**. Các chỉ số chỉ áp dụng cho phạm vi đối chiếu này, không phải precision toàn auto pool hoặc MRR@5 của model. GT trống không tự tạo nhãn âm; không tính specificity/true-negative rate khi chưa xác nhận đầy đủ nhóm âm.

Biểu đồ tách phần GT khôi phục/bỏ qua và tỷ lệ precision/recall, để mức precision cao không che mất các match bị abstain.

```{code-cell} python
:tags: [remove-input]
per_member = auto.set_index("member_id").loc[member_order]
hits = per_member["auto_correct_on_manual_gt"]
miss = per_member["auto_abstained_on_manual_gt"]
fig = go.Figure()
for values, label, color in [(hits, "Đúng GT", "#168678"),
                              (miss, "Bỏ qua GT", "#CB8C2C")]:
    fig.add_bar(x=member_order, y=values, name=label, marker_color=color,
                text=values, textposition="auto",
                hovertemplate="MSSV %{x}<br>%{fullData.name}: %{y:,} entry<extra></extra>")
fig.update_layout(barmode="stack", title="Khôi phục match manual theo range",
                  xaxis_title="MSSV", yaxis_title="Số entry có GT", template="plotly_white",
                  legend_title_text="Kết quả", height=420)
fig.show()
precision_member = hits / (per_member["auto_matches_total"] - per_member["auto_on_blank_gt_not_scored"]) * 100
recall_member = hits / per_member["manual_matches"] * 100
fig_metrics = go.Figure()
for values, label, color in [(precision_member, "Precision trên gán được đối chiếu", "#168678"),
                              (recall_member, "Recall trên GT manual", "#4C72B0")]:
    fig_metrics.add_bar(x=member_order, y=values, name=label, marker_color=color,
                        text=[f"{v:.2f}%" for v in values], textposition="outside",
                        hovertemplate="MSSV %{x}<br>%{fullData.name}: %{y:.2f}%<extra></extra>")
fig_metrics.update_layout(barmode="group", title="Precision và recall trên replay manual",
                          xaxis_title="MSSV", yaxis_title="Tỷ lệ (%)", yaxis_range=[0, 112],
                          template="plotly_white", legend_title_text="Chỉ số", height=440)
fig_metrics.show()
```

## 3.6. Các gate làm bỏ qua match thật

Mỗi ca được xếp theo gate chính quan sát được; không cộng nhiều nguyên nhân cho cùng một entry. Bảng giữ cả bốn range để thể hiện các ca bỏ qua không phân bố đều.

```{code-cell} python
:tags: [remove-input]
groups = {
    "near_title_similarity_below_0_95": "Title similarity < 0,95 hoặc không tính được",
    "exact_title_author_signal_insufficient": "Title trùng, tác giả chưa đủ bằng chứng",
    "exact_title_year_gap_over_2": "Title trùng, lệch năm > 2",
    "id_hit_full_author_conflict": "ID khớp, tác giả đầy đủ mâu thuẫn",
    "id_hit_title_unsupported": "ID khớp, title thiếu bằng chứng",
}
skipped = causes[causes["outcome"].eq("abstained_on_manual_gt")]
cause_table = skipped.pivot_table(index="group", columns="member_id", values="count", aggfunc="sum", fill_value=0)
cause_table = cause_table.reindex(index=list(groups), columns=member_order, fill_value=0).astype(int)
cause_table["Tổng"] = cause_table.sum(axis=1)
cause_table.index = cause_table.index.map(groups)
cause_table.loc["Tổng bỏ qua GT"] = cause_table.sum()
display(cause_table.rename_axis("Gate chính").style.format("{:,.0f}"))
```

18/38 ca bỏ qua nằm ở title similarity dưới ngưỡng hoặc không tính được; 13/38 nằm ở bằng chứng tác giả chưa đủ dù title trùng. Bốn ca lệch năm và ba ca ID/title/tác giả còn lại cho thấy ID hoặc title riêng lẻ chưa đủ để nhận match. Các gate tác giả/năm tạo đánh đổi giữa coverage và rủi ro gán sai; bảng này mô tả lỗi bỏ sót quan sát được, không chứng minh nới ngưỡng sẽ cải thiện chất lượng toàn pool.

## 3.7. False positive do candidate trộn metadata

Ca `24120058 / 2507.02583 / Bambi:2016sac` được gán `2003.09663`, trong khi báo cáo kiểm chứng độc lập xác định công trình đúng là [arXiv:1607.00596](https://arxiv.org/abs/1607.00596), *Testing the Kerr black hole hypothesis using X-ray reflection spectroscopy*. [arXiv:2003.09663](https://arxiv.org/abs/2003.09663) là công trình khác.

Candidate M1 mang ID của bài khác nhưng có title/ngày trộn với metadata công trình đúng. Rule thấy title trùng, năm chênh một và bốn coauthor tương thích nên nhận qua nhánh metadata. Đây là **một FP đã xác minh**, không phải một match đúng chỉ vì GT trống. ID đúng vắng trong catalog của paper nên GT matching vẫn để trống. Ca này cho thấy kiểm tra nhất quán metadata đầu nguồn quan trọng ngay cả khi nhiều feature cùng ủng hộ candidate; heuristic không thể bảo đảm khôi phục công trình vốn không có trong candidate catalog.

## 3.8. Auto registry và chia train/valid/test

[`choose_auto_publications`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/labels.py) loại manual registry khỏi phạm vi auto trước khi chọn. Các paper cần có query, candidate và crawl status sử dụng được; thiếu đủ quota là lỗi rõ ràng, không hạ mẫu số assigned. Code hỗ trợ chọn ngẫu nhiên có seed hoặc `match_rate`. Với `match_rate`, paper được xếp theo cận dưới Wilson 95% của tỷ lệ entry được rule nhận, số match và ID phá hòa; đây là chỉ số coverage để chọn paper, **không phải cận dưới precision**. Cách chọn có thể thiên về paper dễ, cần được đọc cùng kết quả manual.

[`split_publications`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/splits.py) chia ở cấp publication, theo từng thành viên và từng pool. Toàn bộ entry/candidate của một publication ở cùng partition, tránh để các entry cùng paper xuất hiện ở cả train và test. Seed mặc định là 2026.

| Partition | Manual, mỗi người | Auto, mỗi người | Quy mô bốn người theo thiết kế |
|---|---:|---:|---|
| Test | 1 paper | 1 paper | 4 manual + 4 auto |
| Valid | 1 paper | 1 paper | 4 manual + 4 auto |
| Train | Các paper manual còn lại | Các paper auto còn lại | Phần còn lại trong hai registry |

Auto paper vào valid/test phải có ít nhất 10 match theo ngưỡng chất lượng **nhóm chọn**, không phải yêu cầu tối thiểu của đề cho mọi paper auto. Registry vẫn giữ paper có ít nhãn; paper không đủ điều kiện valid/test thuộc train. Nếu thiếu đủ paper có nhãn để lấy quota, split dừng với thông báo thiếu thay vì đổi thiết kế âm thầm.

Bảng mô tả thiết kế chia tập. Replay 20 manual paper không bao phủ registry auto production, nên không dùng các số replay để xác nhận quota hoặc quy mô split production. Các số production được xác định từ registry và manifest đã xác minh; số row labels không thay thế số paper registry.

## 3.9. Đầu ra và phạm vi đánh giá

Labeling xuất nhãn manual/auto cùng assignments, registries, splits và manifest checksum. Trước khi dùng cho model, pipeline kiểm tra snapshot M2, pairing không mask, đầy đủ candidate matrix và owner nhất quán. Auto gate là bộ tạo pseudo-label cố định, không lấy dự đoán của model làm GT; các cột chẩn đoán `auto_*` không được dùng như feature model.

Kết quả replay ủng hộ việc dùng rule để tạo các match có độ đồng thuận cao với manual trong tập kiểm tra, đồng thời chỉ ra 38 match bị bỏ qua và rủi ro candidate trộn metadata. Chất lượng nhãn auto production cần đánh giá riêng trên phạm vi đó. MRR@5 đo model xếp hạng trên split và được báo cáo ở [chương 6](06_evaluation.md), không suy từ precision/recall của rule.

Tập GT manual dùng để đối chiếu rule trùng tập GT manual của gói model: 1.262
match trên 20 paper. Dự đoán của rule vẫn được giữ cho mọi entry đã xét; các gán
trên GT trống được đếm riêng và chỉ kết luận false positive khi có bằng chứng
target sai. Các kết quả model sử dụng cùng split đã chốt ở [chương 5](05_modeling.md).

Nguồn số liệu: các bảng CSV trong `data/label_audit/`; `provenance.json` lưu checksum và phạm vi nguồn báo cáo. Các bảng và biểu đồ của chương được tính khi biên dịch, không đọc corpus ngoài repo và không gọi API để dựng kết quả.
