---
title: 5. Thiết kế và huấn luyện mô hình
short_title: 05. Huấn luyện mô hình
label: m3-05-modeling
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

# 5. Thiết kế và huấn luyện mô hình

## 5.1. Đơn vị học và dữ liệu của lần chạy

Mỗi dòng học là một cặp `(publication, citation_key, ref_arxiv_id)`. Với entry
có ground truth, candidate trùng GT nhận nhãn 1 và các candidate còn lại của
chính entry nhận nhãn 0. Mô hình học điểm cho cặp rồi xếp hạng trong tập ứng
viên của publication. Entry chưa có GT không cung cấp mẫu âm chỉ vì chưa được
gán nhãn; các dòng này vẫn có thể nhận top-5 ở bước dự đoán.

Nguồn là gói kết quả model của toàn nhóm, gắn với commit trong bảng dưới.
`all_entries` mô tả phạm vi xuất dự đoán, còn train và MRR chỉ dùng các entry
có GT trong partition tương ứng. Mọi bảng được tính từ JSON/CSV trong `data/`.

```{code-cell} python
:tags: [remove-input]
import sys
from pathlib import Path
from IPython.display import display
for base in [Path.cwd(), *Path.cwd().parents]:
    if (base / "model_results.py").is_file():
        sys.path.insert(0, str(base)); break
import model_results as mr
data = mr.load()
metrics, experiments = data["metrics"], data["experiments"]
display(mr.table([{"Commit": metrics["commit"], "Seed": metrics["seed"],
    "Paper manual": metrics["inputs"]["manual_publications"]["rows"],
    "Entry manual có GT": data["summary"]["manual_gt"],
    "Paper auto đăng ký": metrics["inputs"]["auto_publications"]["rows"],
    "Cặp candidate": metrics["inputs"]["pairs"]["rows"],
    "Entry có GT": metrics["inputs"]["labels"]["rows"],
    "Entry xuất dự đoán": metrics["predictions"]["rows"]}]))
```

## 5.2. Publication split và tập train có nhãn

Mỗi publication chỉ thuộc một partition; mọi entry/candidate của bài đi cùng
partition đó. Valid và test đều gồm một paper manual và một paper auto của
mỗi thành viên. Các paper còn lại trong registry thuộc train. Số paper đăng ký,
số paper có GT và số entry có GT được giữ riêng trong bảng.

```{code-cell} python
:tags: [remove-input]
import plotly.graph_objects as go
split = data["split_summary"]
display(mr.table(split.rename(columns={"partition":"Partition", "pool":"Pool",
    "publications":"Paper đăng ký", "publications_with_gt":"Paper có GT",
    "publications_without_gt":"Paper chưa có GT", "entries":"Entry dự đoán",
    "labeled_entries":"Entry có GT"})))
fig = go.Figure()
for pool, color in [("manual", "#168678"), ("auto", "#4C72B0")]:
    rows = split[split["pool"].eq(pool)].set_index("partition").loc[["train", "valid", "test"]]
    fig.add_bar(x=rows.index, y=rows["labeled_entries"], customdata=rows["labeled_entries"], name=pool, marker_color=color,
                hovertemplate="%{x}<br>%{customdata:,} entry có GT<extra>%{fullData.name}</extra>")
fig.update_layout(barmode="stack", barnorm="percent", template="plotly_white",
                  title="Thành phần manual/auto của các entry có GT", yaxis_title="% entry có GT")
fig.show()
```

Trong train có paper auto đăng ký nhưng không có match được xác nhận; chúng
không đóng góp hàng học. Số lượng nhãn auto chiếm phần lớn tập train, còn
manual được dùng làm tiêu chí ưu tiên khi chọn cấu hình bằng CV. Hai vai trò
này khác nhau; điểm cao trên auto pool chủ yếu phản ánh độ khớp với pseudo-label.

## 5.3. Hai mô hình và xử lý giá trị thiếu

| Mô hình | Cách học | Xử lý feature và giá trị thiếu |
|---|---|---|
| Logistic Regression | Phân loại cặp, lấy decision score để xếp hạng | Median imputation và StandardScaler chỉ fit trên phần train của lần fit; `class_weight=balanced`, `max_iter=1000` |
| LightGBM Ranker | LambdaRank, nhóm candidate theo từng entry | Dùng cùng feature số/bool, giữ NaN cho estimator; `n_jobs=1`, `deterministic=True`, `force_row_wise=True` |

Các cột toàn null trên train được loại trước fit. Khóa, ground truth và cột
chẩn đoán `auto_*` không thuộc feature model. Tập feature của model chính có
23 cột như [chương 4](04_features.md); thí nghiệm che ID có thể làm một cột
toàn null và bị loại trong lần fit tương ứng.

## 5.4. Cross-validation và lựa chọn cấu hình

CV chỉ nhận paper train có GT. Code xáo paper theo seed, đưa paper có cả mẫu
dương và âm lên trước rồi chia round-robin thành tối đa năm fold; mỗi fold giữ
nguyên toàn bộ publication. Cột imputation/scaling và estimator được fit lại
trên phần train của fold. Artifact của lần chạy sử dụng năm fold; danh sách
held-out paper được đối chiếu là các paper thuộc train, tách rời valid/test.

Điểm dùng để chọn là **macro-MRR@5 trên các paper manual train**: tính MRR
trong từng paper rồi lấy trung bình các paper, thay vì để paper nhiều entry
chi phối lựa chọn. Code dự phòng macro trên mọi paper train khi không có
paper manual. Điểm CV này khác MRR micro trên mọi entry của holdout ở chương 6.

Logistic Regression thử `C` trong `{0.01, 0.1, 1, 10}`. LightGBM thử tích của
`n_estimators` trong `{50, 100}` và `num_leaves` trong `{4, 8}`, với
`min_child_samples=5` và learning rate mặc định 0,1. Trong từng lưới, hòa điểm
giữ cấu hình đứng trước; giữa hai họ model, hòa điểm chọn Logistic Regression.

```{code-cell} python
:tags: [remove-input]
grid_rows = []
for name in ["logistic_regression", "lightgbm_ranker"]:
    selection = experiments[name]["selection"]
    for i, row in enumerate(selection["grid"]):
        grid_rows.append({"Model": mr.MODELS[name], "Tham số": str(row["params"]),
            "CV manual macro": row["cv_mrr_at_5"],
            "CV micro": row["cv_micro_mrr_at_5"], "Được chọn trong lưới": i == selection["chosen_index"]})
display(mr.table(grid_rows, decimals=["CV manual macro", "CV micro"]))
display(mr.table([{"Model được chọn": mr.MODELS[metrics["selected_model"]["name"]],
    "Tham số refit": str(metrics["hyperparameters"]),
    "Entry train có GT": metrics["train_counts"]["entries"],
    "Cặp dương": metrics["train_counts"]["positive"], "Cặp âm": metrics["train_counts"]["negative"]}]))
```

Model được chọn theo CV rồi fit lại trên tập train. Valid/test dùng để báo cáo
holdout và các so sánh đã định nghĩa; điểm test không tham gia quy tắc chọn
model của code. Kết quả test của một model có thể cao hơn model được chọn bởi
CV, như thể hiện trong [chương đánh giá](06_evaluation.md).

```{code-cell} python
:tags: [remove-input]
import html
from IPython.display import HTML
lr, lg = experiments["logistic_regression"], experiments["lightgbm_ranker"]
assert metrics["selected_model"]["name"] == "lightgbm_ranker"
assert lr["test"]["mrr_at_5"] > lg["test"]["mrr_at_5"], "LR no longer beats LightGBM on test: rewrite the example"
assert lg["selection"]["cv_mrr_at_5"] > lr["selection"]["cv_mrr_at_5"], "LightGBM no longer wins CV: rewrite the example"
vn = lambda x, digits=4: f"{x:.{digits}f}".replace(".", ",").replace("-", "−")
display(HTML(
    '<div class="book-prose"><p>CV dùng để chọn <strong>họ mô hình</strong> (Logistic Regression hay LightGBM) và '
    "<strong>siêu tham số</strong> (<code>C</code>; <code>n_estimators</code>, <code>num_leaves</code>). "
    "Test không tham gia việc chọn, vì nếu chọn theo test thì điểm test không còn là ước lượng khách quan; "
    "valid cũng chỉ dùng để báo cáo. Ví dụ từ dữ liệu: Logistic Regression có test MRR@5 "
    f"{html.escape(vn(lr['test']['mrr_at_5']))}, nhỉnh hơn LightGBM ({html.escape(vn(lg['test']['mrr_at_5']))}), "
    "nhưng LightGBM vẫn được chọn vì CV manual macro cao hơn "
    f"({html.escape(vn(lg['selection']['cv_mrr_at_5']))} so với {html.escape(vn(lr['selection']['cv_mrr_at_5']))}).</p></div>"))
```

Ablation theo nhóm đặc trưng được chạy với **cả LightGBM ranker (mô hình được chọn) và
Logistic Regression**, kết quả ở [mục 6.4](#m3-06-ablation). Độ bền khi thiếu đặc trưng
được đánh giá bằng hai kiểu che ở [mục 6.5](#m3-06-masking): che ID rồi huấn luyện lại, và
che sáu nhóm đặc trưng sau huấn luyện.

## 5.5. Top-5

Điểm được sắp giảm dần; đồng điểm phá hòa bằng `ref_arxiv_id` tăng dần. Candidate
trùng bị loại, NaN xếp cuối, thiếu năm candidate thì các ô còn lại giữ null.
Với `all_entries`, mọi query thuộc split nhận một dòng predictions; GT chưa
biết vẫn giữ null. Đây là xếp hạng trong candidate pool được cung cấp.

Phạm vi dữ liệu nhãn giữa model và replay
rule được trình bày ở chương 6; manifest model không thay thế kiểm định dataset
sáu bảng cuối.

Nguồn triển khai: [model.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/model.py), [experiments.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/experiments.py), [run_tv3.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/run_tv3.py).
