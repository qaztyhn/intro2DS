---
title: 6. Thí nghiệm và đánh giá
short_title: 06. Thí nghiệm
label: m3-06-evaluation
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

# 6. Thí nghiệm và đánh giá

## 6.1. Phạm vi, ground truth và MRR@5

Kết quả thuộc một lần chạy model chung của nhóm, với split theo publication
được mô tả ở [chương 5](05_modeling.md). Mẫu số đánh giá là entry có GT của
partition được chấm. Entry GT trống không được biến thành một lỗi xếp hạng hoặc
một nhãn âm đã xác minh. Phạm vi `all_entries` của predictions rộng hơn tập Q
đánh giá này.

Điểm của mỗi query là nghịch đảo vị trí GT trong top-5; GT ngoài top-5 nhận 0:

$$
\mathrm{MRR@5}=\frac{1}{|Q|}\sum_{q\in Q}
\begin{cases}1/\mathrm{rank}_q,&\mathrm{rank}_q\leq5,\\0,&\text{otherwise}.\end{cases}
$$

Các điểm holdout dưới đây là micro-average theo entry. Khoảng tin cậy chính
lấy bootstrap **theo publication**, 1.000 lần với seed 2026: lấy lại các paper
có hoàn lại, giữ mọi entry của paper được lấy rồi tính lại tổng RR chia tổng Q.
Đây là trung bình có trọng số theo entry trong mỗi mẫu, khác tiêu chí CV
manual-paper macro. Khoảng tin cậy phản ánh tập paper được lấy mẫu, chưa bao
phủ sai số gán nhãn hoặc mọi thay đổi của candidate pool.

```{code-cell} python
:tags: [remove-input]
import sys
from pathlib import Path
from IPython.display import display
import html
import os
import pandas as pd
import plotly.graph_objects as go
from IPython.display import HTML
for base in [Path.cwd(), *Path.cwd().parents]:
    if (base / "model_results.py").is_file():
        sys.path.insert(0, str(base)); break
import model_results as mr
data = mr.load()
metrics, experiments, summary = data["metrics"], data["experiments"], data["summary"]
h = lambda x: html.escape(str(x))
vn = lambda x, digits=4: f"{x:.{digits}f}".replace(".", ",").replace("-", "−")
code = lambda x: f"<code>{h(x)}</code>"
# Internal page links in HTML output are not resolved by MyST: use the page slug plus the build's BASE_URL.
page_url = lambda slug: f"{os.environ.get('BASE_URL', '').rstrip('/')}/{slug}"
def show_html(*paragraphs):
    """Display paragraphs as HTML; the output is not Markdown, so none may be left in the text."""
    out = "".join(f"<p>{p}</p>" for p in paragraphs)
    assert not any(token in out for token in ("**", "](", "`")), "raw Markdown left in an HTML output"
    display(HTML(f'<div class="book-prose">{out}</div>'))
display(mr.table([{"Model chọn qua CV": mr.MODELS[summary["selected_model"]],
    "Paper test": summary["test_papers"], "Entry test có GT": summary["test_entries"],
    "MRR@5 test": summary["mrr_at_5"], "CI95 thấp": summary["test_ci95"]["low"],
    "CI95 cao": summary["test_ci95"]["high"], "Dòng predictions toàn split": summary["predictions"]}],
    decimals=["MRR@5 test", "CI95 thấp", "CI95 cao"]))
```

Replay rule trên manual đo precision/recall của luật gán nhãn. Các bảng model dưới đây đo MRR@5 trên tập entry có GT của split huấn luyện/đánh giá; hai phép đo có phạm vi và mục đích riêng.

## 6.2. Baseline và so sánh model

Title baseline xếp hạng trực tiếp bằng `title_similarity`, dùng cùng cách phá
hòa và top-5 của pipeline. Baseline ngẫu nhiên là kỳ vọng giải tích
$H_{\min(5,n)}/n$ trên từng entry có nhãn với $n$ candidate; không phải một lần
shuffle được chọn vì điểm tốt. Các model học dùng kết quả CV train của từng
lưới như chương 5, rồi báo cáo cùng valid/test split.

```{code-cell} python
:tags: [remove-input]
comparison = []
for name, label in mr.MODELS.items():
    item = experiments[name]
    comparison.append({"Phương án": label,
        "CV train manual macro": (item.get("selection") or {}).get("cv_mrr_at_5"),
        "Valid MRR@5": item["valid"]["mrr_at_5"], "Test MRR@5": item["test"]["mrr_at_5"],
        "Test manual": item["test"]["manual"]["mrr_at_5"], "Test auto": item["test"]["auto"]["mrr_at_5"],
        "Model xuất predictions": name == summary["selected_model"]})
display(mr.table(comparison, decimals=["CV train manual macro", "Valid MRR@5", "Test MRR@5", "Test manual", "Test auto"]))
fig = go.Figure()
for part, color in [("valid", "#7D9EB5"), ("test", "#168678")]:
    fig.add_bar(x=list(mr.MODELS.values()), y=[experiments[name][part]["mrr_at_5"] for name in mr.MODELS],
                name=part, marker_color=color, hovertemplate="%{x}<br>MRR@5 %{y:.6f}<extra>%{fullData.name}</extra>")
buttons = []
for pool, label in [(None, "Tất cả GT"), ("manual", "Manual"), ("auto", "Auto")]:
    values = [[(experiments[name][part] if pool is None else experiments[name][part][pool])["mrr_at_5"]
               for name in mr.MODELS] for part in ["valid", "test"]]
    buttons.append(dict(label=label, method="update", args=[{"y": values}, {"title": f"MRR@5 holdout — {label}"}]))
fig.update_layout(barmode="group", template="plotly_white", yaxis_title="MRR@5", yaxis_range=[0,1.03],
                  title="MRR@5 holdout — Tất cả GT", updatemenus=[dict(buttons=buttons, x=0, y=1.18)])
fig.show()
```

Trong snapshot này, Logistic Regression có test MRR nhỉnh hơn LightGBM, trong
khi LightGBM được chọn bởi CV train. Title baseline cũng đạt điểm cao trên
holdout. Các chênh lệch nhỏ trên ít paper chưa chứng minh một họ model luôn
tốt hơn, hoặc feature phức tạp hơn luôn mang lại cải thiện. Không chọn lại
model chỉ từ thứ tự điểm test trong bảng.

## 6.3. Manual/auto, từng range và độ khó

```{code-cell} python
:tags: [remove-input]
pool_rows = []
for part in ["valid", "test"]:
    for pool in ["manual", "auto"]:
        item = metrics[part][pool]; ci = item["ci95"]
        pool_rows.append({"Partition": part, "Pool": pool, "Paper": item["papers_total"], "Q": item["entries"],
            "MRR@5": item["mrr_at_5"], "CI95 thấp": ci["low"], "CI95 cao": ci["high"]})
display(mr.table(pool_rows, decimals=["MRR@5", "CI95 thấp", "CI95 cao"]))
member_rows = [{"Range": member, "Q test (manual + auto)": item["entries"], "MRR@5": item["mrr_at_5"],
                "CI95 thấp": item["ci95"]["low"], "CI95 cao": item["ci95"]["high"]}
               for member, item in metrics["test"]["by_member"].items()]
display(mr.table(member_rows, decimals=["MRR@5", "CI95 thấp", "CI95 cao"]))
difficulty = [{"Nhóm": name, "Q test": item["entries"], "MRR@5": item["mrr_at_5"]}
              for name, item in metrics["test"]["by_difficulty"].items()]
display(mr.table(difficulty, decimals=["MRR@5"]))
```

Điểm auto bằng 1 trong tập test này là mức đồng thuận với pseudo-label trên
bốn paper được chọn, không phải precision toàn auto pool. Nhóm `hard` nhỏ và
có điểm thấp hơn; `unspecified` là manual chưa gán mức độ khó, không được coi
là easy. Khoảng tin cậy chạm 1 không bảo đảm mọi publication ngoài split đều
được đối sánh đúng.

(m3-06-ablation)=
## 6.4. Ablation theo nhóm feature

Thí nghiệm ablation đo ảnh hưởng của từng nhóm đặc trưng trên **LightGBM Ranker**, mô hình được nhóm chọn. Ablation tự động của pipeline chạy bằng Logistic Regression; ablation LightGBM được chạy cùng quy trình, và Logistic Regression được giữ làm đối chiếu. Mỗi lần bỏ một nhóm, mô hình được huấn luyện lại trên cùng train split; seed, nhãn, candidate pool và cấu hình còn lại giữ cố định. LightGBM dùng `n_estimators=100`, `num_leaves=8`, `min_child_samples=5`, seed 2026; LR giữ `C` chọn từ CV. Mỗi cấu hình được đánh giá bằng CV năm fold theo paper train, sau đó fit train và chấm valid/test.

Các nhóm gồm title base, title fuzzy, title relative, author, year, ID và other. Đây
là phép thử theo nhóm trong cùng pipeline, không phải điểm đóng góp độc lập của
từng feature. Δ là MRR@5 khi bỏ nhóm trừ MRR@5 đủ feature của cùng mô hình, nên Δ
âm nghĩa là nhóm có ích. ΔCV dùng macro-MRR@5 trên paper manual train như ở
[](#m3-05-modeling); Δtest là MRR@5 micro trên entry test. Điểm valid bằng 1,0000 ở
mọi cấu hình của cả hai mô hình, nên không đưa vào bảng.

```{code-cell} python
:tags: [remove-input]
import hashlib
import json
folder = mr.DATA.parent / "ablation_lgbm"
provenance = json.loads((folder / "provenance.json").read_text(encoding="utf-8"))
for name, digest in provenance["files_sha256"].items():
    assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest, name
lgbm = json.loads((folder / "ablation_lgbm.json").read_text(encoding="utf-8"))["ablation_lgbm"]
groups = ["title_base", "title_fuzzy", "title_relative", "author", "year", "id", "other"]
lr_full, lgbm_full = experiments["logistic_regression"], lgbm["reference"]
assert abs(lgbm_full["test_mrr_at_5"] - experiments["lightgbm_ranker"]["test"]["mrr_at_5"]) < 1e-12
assert abs(lgbm_full["cv_mrr_at_5"] - experiments["lightgbm_ranker"]["selection"]["cv_mrr_at_5"]) < 1e-12
delta = {"LightGBM Ranker": {"cv": [], "test": []}, "Logistic Regression": {"cv": [], "test": []}}
for group in groups:
    run = lgbm["runs"][f"drop_{group}"]
    delta["LightGBM Ranker"]["cv"].append(run["selection"]["cv_mrr_at_5"] - lgbm_full["cv_mrr_at_5"])
    delta["LightGBM Ranker"]["test"].append(run["test"]["mrr_at_5"] - lgbm_full["test_mrr_at_5"])
    run = experiments["ablation"]["runs"][f"drop_{group}"]
    delta["Logistic Regression"]["cv"].append(run["selection"]["cv_mrr_at_5"] - lr_full["selection"]["cv_mrr_at_5"])
    delta["Logistic Regression"]["test"].append(run["test"]["mrr_at_5"] - lr_full["test"]["mrr_at_5"])
def signed(x):
    return "0.0000" if abs(x) < 5e-5 else f"{x:+.4f}".replace("-", "−")
display(mr.table([{"Model": "LightGBM Ranker", "CV manual macro": lgbm_full["cv_mrr_at_5"],
        "Valid MRR@5": lgbm_full["valid_mrr_at_5"], "Test MRR@5": lgbm_full["test_mrr_at_5"]},
    {"Model": "Logistic Regression", "CV manual macro": lr_full["selection"]["cv_mrr_at_5"],
        "Valid MRR@5": lr_full["valid"]["mrr_at_5"], "Test MRR@5": lr_full["test"]["mrr_at_5"]}],
    decimals=["CV manual macro", "Valid MRR@5", "Test MRR@5"]))
display(mr.table([{"Nhóm bị bỏ": group,
    "LGBM ΔCV": signed(delta["LightGBM Ranker"]["cv"][i]), "LGBM Δtest": signed(delta["LightGBM Ranker"]["test"][i]),
    "LR ΔCV": signed(delta["Logistic Regression"]["cv"][i]), "LR Δtest": signed(delta["Logistic Regression"]["test"][i])}
    for i, group in enumerate(groups)]))
one_entry = 0.5 / metrics["test"]["entries"]  # one test entry moving from rank 1 to rank 2
def reference_lines(show):
    if not show:
        return [], []
    shapes = [dict(type="line", x0=s*one_entry, x1=s*one_entry, y0=0, y1=1, yref="paper",
                   line=dict(color="#B04A4A", dash="dot")) for s in (-1, 1)]
    notes = [dict(x=s*one_entry, y=1.02, yref="paper", text=f"{s*one_entry:+.4f}: 1 entry hạng 1→2".replace("-", "−"),
                  showarrow=False, font=dict(size=11, color="#B04A4A")) for s in (-1, 1)]
    return shapes, notes
fig = go.Figure()
for model, color in [("LightGBM Ranker", "#168678"), ("Logistic Regression", "#4C72B0")]:
    fig.add_bar(y=groups, x=delta[model]["test"], orientation="h", name=model, marker_color=color,
                hovertemplate="Bỏ %{y}<br>Δ %{x:+.6f}<extra>%{fullData.name}</extra>")
buttons = []
for key, label, title, show in [("test", "Δtest", "Ablation: thay đổi test MRR@5 khi bỏ nhóm", True),
                                ("cv", "ΔCV", "Ablation: thay đổi CV macro-MRR@5 khi bỏ nhóm", False)]:
    shapes, notes = reference_lines(show)
    buttons.append(dict(label=label, method="update", args=[
        {"x": [delta[m][key] for m in delta]},
        {"title": title, "shapes": shapes, "annotations": notes}]))
shapes, notes = reference_lines(True)
fig.update_layout(barmode="group", template="plotly_white", shapes=shapes, annotations=notes,
                  title="Ablation: thay đổi test MRR@5 khi bỏ nhóm", xaxis_title="MRR sau khi bỏ nhóm − MRR đủ feature",
                  yaxis=dict(autorange="reversed", title="Nhóm feature"),
                  updatemenus=[dict(buttons=buttons, x=0, y=1.25, xanchor="left")])
fig.add_vline(x=0, line_color="#555555")
fig.show()
max_delta = {m: max(abs(v) for v in d["test"]) for m, d in delta.items()}
print(f"Δtest lớn nhất theo giá trị tuyệt đối: LightGBM {max_delta['LightGBM Ranker']:.4f}, "
      f"LR {max_delta['Logistic Regression']:.4f}; một entry hạng 1→2 = 0,5/{metrics['test']['entries']} = {one_entry:.4f}.")
```

```{code-cell} python
:tags: [remove-input]
n_test = metrics["test"]["entries"]
ci_low, ci_high = summary["test_ci95"]["low"], summary["test_ci95"]["high"]
assert max(max_delta.values()) < ci_high - ci_low
assert abs(max_delta["Logistic Regression"] - one_entry) < 1e-9, "the LR maximum is no longer exactly one entry: rewrite the sentence"
assert all(run["valid"]["mrr_at_5"] == 1.0 for run in lgbm["runs"].values())
assert all(run["valid"]["mrr_at_5"] == 1.0 for run in experiments["ablation"]["runs"].values())
show_html(f"Bỏ riêng từng nhóm làm MRR@5 test thay đổi tối đa {h(vn(max_delta['LightGBM Ranker']))} với LightGBM và "
     f"{h(vn(max_delta['Logistic Regression']))} với LR. Với {n_test} entry test, {h(vn(max_delta['Logistic Regression']))} tương ứng "
     f"0,5/{n_test}, tức chỉ một entry tụt từ hạng 1 xuống hạng 2. Mức này nhỏ hơn nhiều so với độ rộng CI95 của điểm "
     f"test ({h(vn(ci_low))}–{h(vn(ci_high))}), và điểm valid đã bão hòa ở 1,0. Các thay đổi nhỏ trên split này chưa đủ "
     "để xếp hạng độ quan trọng hoặc kết luận một nhóm là không cần thiết. Thông tin giữa các nhóm có thể trùng lặp, "
     "đặc biệt giữa các nhóm title; điểm holdout cao cũng giới hạn khả năng phân biệt cấu hình bằng MRR.")
```

Ablation bỏ từng nhóm vì thế không đủ để xếp hạng tầm quan trọng của các nhóm; dấu
của Δ trong bảng, kể cả dấu dương ở LR, không nên đọc như thứ tự đóng góp. Hai hướng
mở rộng chưa chạy là bỏ đồng thời cả ba nhóm title, hoặc chỉ giữ lại một nhóm. Thí
nghiệm che kết hợp ở [mục 6.5.2](#m3-06-robustness-post-train) cho thấy author và ID
là tín hiệu dự phòng cho title, điều phù hợp với việc bỏ riêng từng nhóm gần như không
đổi MRR; đó là phép che sau huấn luyện chứ không phải ablation huấn luyện lại, nên chỉ
là một cách đọc, chưa được kiểm chứng trực tiếp.

(m3-06-masking)=
## 6.5. Che tín hiệu đầu vào

Mục này có hai thí nghiệm che, trả lời hai câu hỏi khác nhau. Mục 6.5.1 che
`arxiv_id_match` rồi huấn luyện lại toàn bộ quy trình; mục 6.5.2 giữ model đã huấn
luyện trên dữ liệu đủ và che nhiều nhóm đặc trưng lúc đánh giá.

### 6.5.1. Che `arxiv_id_match` có huấn luyện lại

Ở mỗi mức che, model được **train và chọn siêu tham số lại bằng CV** trên dữ liệu
đã che; nguồn là `experiments.json` của gói model. Thí nghiệm che `arxiv_id_match`
theo entry ở các mức 0%, 25%, 50% và 100%, dùng cùng seed 2026; split, GT và tập
candidate giữ theo contract đầu vào. Như vậy số đo bao gồm cả thay đổi feature lẫn
lựa chọn cấu hình ở mức che tương ứng. Các cột `auto_*` vẫn bị loại khỏi model.

```{code-cell} python
:tags: [remove-input]
mask_rows = []
for level, item in sorted(experiments["mask"]["levels"].items(), key=lambda kv:float(kv[0])):
    for name in experiments["mask"]["models"]:
        model = item[name]
        mask_rows.append({"Mức che": float(level), "Model": mr.MODELS[name],
            "CV manual macro": model["selection"]["cv_mrr_at_5"],
            "Test MRR@5": model["test"]["mrr_at_5"], "Test manual": model["test"]["manual"]["mrr_at_5"],
            "Pair test còn ID khác null": item["id_feature_nonnull_rate"]["test"]["rate"],
            "Feature bị bỏ do toàn null": ", ".join(model["features_dropped_all_null"])})
display(mr.table(mask_rows, decimals=["Mức che", "CV manual macro", "Test MRR@5", "Test manual", "Pair test còn ID khác null"]))
fig = go.Figure()
for label in [mr.MODELS[name] for name in experiments["mask"]["models"]]:
    rows = [r for r in mask_rows if r["Model"] == label]
    fig.add_scatter(x=[100*r["Mức che"] for r in rows], y=[r["Test MRR@5"] for r in rows],
                    mode="lines+markers", name=label, hovertemplate="Che %{x:.0f}%<br>MRR@5 %{y:.6f}<extra>%{fullData.name}</extra>")
fig.update_layout(template="plotly_white", title="MRR@5 test theo mức che feature ID",
                  xaxis_title="% entry được chọn che theo hash", yaxis_title="MRR@5", yaxis_range=[0.98,1.001])
fig.show()
```

Ở mức 100%, feature ID toàn null được loại khi fit. Trong holdout này, test
MRR không giảm khi che ID; điều đó chưa chứng minh ID không hữu ích ở mọi
tập dữ liệu. Tỷ lệ pair còn ID khác null dùng mẫu số là toàn bộ pair của các
paper test, khác tỷ lệ entry được chọn che và khác Q có GT.

**Huấn luyện trên dữ liệu thiếu ID so với dữ liệu đủ.** Câu hỏi của mục này là: nếu dữ
liệu luôn thiếu ID, huấn luyện được mô hình tốt cỡ nào so với khi có ID? Mức 0% là dữ
liệu đủ; mức 100% là thiếu ID hoàn toàn, feature bị loại và model được train lại không
có ID. Bảng dưới lấy hai mức này từ `experiments["mask"]`, kèm tham số được CV chọn ở
mỗi mức.

```{code-cell} python
:tags: [remove-input]
levels = experiments["mask"]["levels"]
full_key, free_key = min(levels, key=float), max(levels, key=float)
assert float(full_key) == 0.0 and float(free_key) == 1.0
def chosen_params(model):
    selection = model["selection"]
    return selection["grid"][selection["chosen_index"]]["params"]
cmp_rows = []
for name in experiments["mask"]["models"]:
    base = levels[full_key][name]
    for key, label in ((full_key, "Đủ (0%)"), (free_key, "Thiếu ID (100%)")):
        model = levels[key][name]
        ci = model["test"]["ci95"]
        cmp_rows.append({"Model": mr.MODELS[name], "Dữ liệu train": label,
            "CV manual macro": model["selection"]["cv_mrr_at_5"], "Valid MRR@5": model["valid"]["mrr_at_5"],
            "Test MRR@5": model["test"]["mrr_at_5"], "CI95 test": f"[{ci['low']:.4f}; {ci['high']:.4f}]",
            "Δtest so với 0%": signed(model["test"]["mrr_at_5"] - base["test"]["mrr_at_5"]),
            "Tham số CV chọn": ", ".join(f"{k}={v}" for k, v in chosen_params(model).items())})
display(mr.table(cmp_rows, decimals=["CV manual macro", "Valid MRR@5", "Test MRR@5"]))

id_rate = experiments["candidate_distribution"]["entries_with_extracted_arxiv_id_rate"]
n_test_q = metrics["test"]["entries"]
assert id_rate["denominator"] == n_test_q
one_entry_shift = 0.5 / n_test_q
models = experiments["mask"]["models"]
test_of = lambda key, name: levels[key][name]["test"]["mrr_at_5"]
cv_of = lambda key, name: levels[key][name]["selection"]["cv_mrr_at_5"]
delta_test = {name: test_of(free_key, name) - test_of(full_key, name) for name in models}
assert all(d >= -1e-12 for d in delta_test.values()), "training without ID now lowers test MRR: rewrite the paragraph"
assert all(max(levels[k][name]["test"]["ci95"]["low"] for k in (full_key, free_key))
           <= min(levels[k][name]["test"]["ci95"]["high"] for k in (full_key, free_key)) for name in models), "CI95 no longer overlap"
assert all(cv_of(free_key, name) < cv_of(full_key, name) for name in models), "CV no longer drops without ID"
assert max(abs(d) for d in delta_test.values()) < one_entry_shift
param_changes = {name: [(k, v, chosen_params(levels[free_key][name])[k]) for k, v in chosen_params(levels[full_key][name]).items()
                        if chosen_params(levels[free_key][name])[k] != v] for name in models}
assert all(param_changes.values()), "CV picks the same configuration at both levels: rewrite the paragraph"
change_text = "; ".join(f"{h(mr.MODELS[name])} chọn " + ", ".join(f"{code(f'{k}={new}')} thay vì {code(f'{k}={old}')}"
                                                                    for k, old, new in param_changes[name])
                        for name in models)
show_html(f"Chỉ {id_rate['numerator']}/{id_rate['denominator']} entry test ({h(vn(100*id_rate['rate'], 1))}%) có ID trích được "
     f"({code('candidate_distribution.entries_with_extracted_arxiv_id_rate')}). Che ID chỉ tác động tới các entry này, "
     "nên tác động tối đa vốn đã nhỏ.",
     "Huấn luyện không có ID cho test MRR@5 ngang hoặc nhỉnh hơn mức có ID: "
     + ", ".join(f"{h(mr.MODELS[name])} {h(vn(test_of(full_key, name)))} → {h(vn(test_of(free_key, name)))} "
                 f"(Δ {h(signed(delta_test[name]).replace('.', ','))})" for name in models)
     + f". CI95 của hai mức chồng nhau ở cả hai model, và |Δtest| lớn nhất ({h(vn(max(abs(d) for d in delta_test.values())))}) "
     f"nhỏ hơn mức một entry tụt từ hạng 1 xuống hạng 2 ({h(vn(one_entry_shift))}). CV giảm nhẹ: "
     + ", ".join(f"{h(mr.MODELS[name])} {h(vn(cv_of(full_key, name)))} → {h(vn(cv_of(free_key, name)))}" for name in models)
     + ". Vì vậy, trên dữ liệu này, model không cần ID để đạt điểm cao.",
     f"CV chọn cấu hình khác khi thiếu ID: {change_text}. Do đó chênh lệch giữa hai mức gồm cả thay đổi feature lẫn "
     "thay đổi cấu hình, và không tách riêng được hai phần này từ các số trên.",
     f"<strong>Giới hạn.</strong> Test chỉ có {summary['test_papers']} paper ({n_test_q} entry), nên các CI rộng và "
     "một chênh lệch nhỏ giữa hai mức chưa đủ để kết luận ID có ích hay không ở dữ liệu khác.")
```

(m3-06-robustness-post-train)=
### 6.5.2. Robustness sau huấn luyện, 6 nhánh

Khác với mục 6.5.1, thí nghiệm này **không huấn luyện lại**. Logistic Regression và
LightGBM được fit **một lần** trên dữ liệu đủ đặc trưng, với cấu hình đã chọn ở
[chương 5](05_modeling.md); chỉ entry của valid/test bị che lúc đánh giá, không chọn
lại siêu tham số. Vì vậy đây là phép đo độ bền khi đầu vào thiếu trường lúc suy
luận. Nó **không** đo được model học được gì nếu được train trên dữ liệu thiếu: che
sau train tạo ra tình huống ngoài phân phối so với tập train, vì model được fit
trên dữ liệu chưa bị che. Title baseline xếp ứng viên theo `title_similarity` và
không có gì để fit.

Sáu nhánh che các nhóm đặc trưng sau. Mỗi nhánh đặt các cột ở bảng thành null trên
mọi pair của entry bị chọn, kèm cờ `*_missing` = True nếu nhóm có cờ. Nhánh kết hợp
che các nhóm thành phần trên **cùng entry**. Entry bị che được chọn bằng
[`masking.is_masked`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/masking.py#L37-L45).
Hàm này băm `(arxiv_id, citation_key, seed)` rồi so với ngưỡng suy ra từ `fraction`;
kết quả không phụ thuộc nhánh. Vì vậy, với seed 2026, mọi nhánh che cùng một tập entry
ở cùng mức, và tập ở mức thấp nằm trọn trong tập ở mức cao hơn (ngưỡng tăng theo
`fraction`). JSON chỉ lưu số entry bị che, không lưu danh sách; kết luận về tập entry
đến từ lập luận trên code, không phải từ một phép so sánh danh sách. Đặt cột null trên
bảng pairs tương đương với xóa trường ở entry BibTeX rồi gọi `build_pair_batch`:
test đi kèm script (`test_robustness_eval.py`) kiểm chứng điều này. GT, split, query, ứng viên và nhãn không
đổi, và entry bị che vẫn nằm trong mẫu số MRR.

```{code-cell} python
:tags: [remove-input]
import hashlib
import json
rb_folder = mr.DATA.parent / "robustness_eval"
rb_provenance = json.loads((rb_folder / "provenance.json").read_text(encoding="utf-8"))
for name, digest in rb_provenance["files_sha256"].items():
    assert hashlib.sha256((rb_folder / name).read_bytes()).hexdigest() == digest, name
rb = json.loads((rb_folder / "robustness_eval.json").read_text(encoding="utf-8"))
rb_results, rb_design = rb["results"], rb["design"]["branches"]
RB_BRANCHES = ["title", "author", "id", "title+id", "title+author", "title+author+id"]
assert set(rb_results) == set(RB_BRANCHES)
RB_LEVELS = sorted(float(k) for k in rb_results["title"])
RB_MODELS = ["title_baseline", "logistic_regression", "lightgbm_ranker"]
assert RB_LEVELS[0] == 0.0 and all(set(rb_results[b]) == set(rb_results["title"]) for b in RB_BRANCHES)
assert rb["metadata"]["commit"] == data["metrics"]["commit"], "robustness run and model package use different commits"

def present_null(branch):
    present = set(rb_design[branch]["columns_present_and_masked"])
    parts = []
    for component in branch.split("+"):
        columns = [c for c in rb_design[component]["set_null"] if c in present]
        parts.append(f"{len(columns)} cột title_*" if component == "title" else ", ".join(columns))
    return "; ".join(parts)

display(mr.table([{"Nhánh": branch, "Cột bị đặt null": present_null(branch),
    "Cờ missing = True": ", ".join(rb_design[branch]["set_true"]) or "không có",
    "Số đặc trưng bị đổi": len(rb_design[branch]["columns_present_and_masked"])}
    for branch in RB_BRANCHES]))
rb_models = rb["models"]
display(mr.table([{"Model": mr.MODELS["title_baseline"], "Tham số": "không có (xếp theo title_similarity)",
                   "Số đặc trưng": 1, "Fit lại (s)": "không fit"}]
    + [{"Model": mr.MODELS[name], "Tham số": ", ".join(f"{k}={v}" for k, v in rb_models[name]["params"].items()),
        "Số đặc trưng": len(rb_models[name]["features"]), "Fit lại (s)": f"{rb_models[name]['fit_seconds']:.1f}"}
       for name in RB_MODELS[1:]]))
```

Nhánh ID đáng đo vì ID gần như là lối tắt tra cứu, nhãn auto được sinh bởi luật có
dùng ID ([chương 3](03_labelling.md)) và nhiều entry thực tế không có ID. Kết quả không che là phép đo chính; các nhánh che khảo sát độ bền đầu vào.
Tỷ lệ entry test có tín hiệu ID nằm ở
[mục 6.6](#m3-06-candidate-pool) nên không lặp lại ở đây.

Bảng dưới là MRR@5 trên test, mọi entry có GT (mẫu số là các entry của Q test; mỗi
ô ghi điểm và Δ so với không che, cùng model). JSON cũng có điểm valid, manual và
auto; trang này hiển thị test, và bảng phụ ở mức che 100% tách manual/auto.

```{code-cell} python
:tags: [remove-input]
def delta_text(x):
    return "0.000" if abs(x) < 5e-4 else f"{x:+.3f}".replace("-", "−")

def rb_cell(branch, level, model, part="test", pool="all", with_delta=True):
    item = rb_results[branch][str(level)]["models"][model][part][pool]
    return f"{item['mrr_at_5']:.4f} ({delta_text(item['delta_vs_unmasked'])})" if with_delta else f"{item['mrr_at_5']:.4f}"

def masked_text(branch, level):
    item = rb_results[branch][str(level)]
    return f"{100*level:.0f}% ({item['test_entries_masked']}/{item['test_entries_in_Q']} entry)"

for model in RB_MODELS:  # the unmasked level must be the same in every branch
    assert len({rb_results[b]["0.0"]["models"][model]["test"]["all"]["mrr_at_5"] for b in RB_BRANCHES}) == 1
rows = [{"Nhánh": "— (không che)", "Mức che": "0%",
         **{mr.MODELS[m]: rb_cell("title", 0.0, m, with_delta=False) for m in RB_MODELS}}]
for branch in RB_BRANCHES:
    for level in RB_LEVELS[1:]:
        rows.append({"Nhánh": branch, "Mức che": masked_text(branch, level),
                     **{mr.MODELS[m]: rb_cell(branch, level, m) for m in RB_MODELS}})
display(mr.table(rows))

def ci_text(branch, level, model):
    ci = rb_results[branch][str(level)]["models"][model]["test"]["all"]["ci95"]
    return f"[{ci['low']:.4f}; {ci['high']:.4f}]"

def ci_overlap(branch, level):
    a, b = (rb_results[branch][str(level)]["models"][m]["test"]["all"]["ci95"] for m in RB_MODELS[1:])
    return a["low"] <= b["high"] and b["low"] <= a["high"]

ci_rows = [{"Nhánh": "— (không che)" if level == 0.0 else branch, "Mức che": masked_text(branch, level),
            **{f"CI95 {mr.MODELS[m]}": ci_text(branch, level, m) for m in RB_MODELS},
            "CI của LR và LightGBM chồng nhau": "có" if ci_overlap(branch, level) else "không"}
           for branch in RB_BRANCHES for level in RB_LEVELS if level > 0 or branch == "title"]
display(mr.table(ci_rows))
ci_meta = rb_results["title"]["0.5"]["models"]["logistic_regression"]["test"]["all"]["ci95"]
n_boot = f"{ci_meta['n_boot']:,}".replace(",", ".")
print(f"CI95: bootstrap theo paper, {n_boot} lần (theo báo cáo của lần chạy); "
      "đây là CI của từng model, không phải CI của hiệu giữa hai model.")

manual_rows = []
for label, branch, level in [("— (không che)", "title", 0.0)] + [(b, b, 1.0) for b in RB_BRANCHES]:
    row = {"Nhánh": label}
    for m in RB_MODELS:
        for pool, name in (("manual", "manual"), ("auto", "auto")):
            entries = rb_results[branch][str(level)]["models"][m]["test"][pool]["entries"]
            row[f"{mr.MODELS[m]}, {name} ({entries} entry)"] = rb_cell(branch, level, m, pool=pool, with_delta=False)
    manual_rows.append(row)
display(mr.table(manual_rows))
```

*Bảng phụ: MRR@5 test ở mức che 100%, tách entry manual và auto (hàng đầu là không che).*

```{code-cell} python
:tags: [remove-input]
POOLS = [("all", "Tất cả"), ("manual", "Manual"), ("auto", "Auto")]
STYLE = {"title_baseline": "#C58B2A", "logistic_regression": "#4C72B0", "lightgbm_ranker": "#168678"}
random_test = experiments["random_baseline"]["test"]
random_value = {"all": random_test["mrr_at_5"], "manual": random_test["manual"]["mrr_at_5"],
                "auto": random_test["auto"]["mrr_at_5"]}
x_values = [100 * level for level in RB_LEVELS]

def series(pool):
    ys = []
    for branch in RB_BRANCHES:
        for model in RB_MODELS:
            ys.append([rb_results[branch][str(l)]["models"][model]["test"][pool]["mrr_at_5"] for l in RB_LEVELS])
        ys.append([random_value[pool]] * len(RB_LEVELS))
    return ys

from plotly.subplots import make_subplots
fig = make_subplots(rows=2, cols=3, shared_yaxes=True, subplot_titles=RB_BRANCHES,
                    horizontal_spacing=0.04, vertical_spacing=0.14)
initial = series("all")
for index, branch in enumerate(RB_BRANCHES):
    row, col = index // 3 + 1, index % 3 + 1
    for number, model in enumerate(RB_MODELS):
        fig.add_scatter(x=x_values, y=initial[index * 4 + number], mode="lines+markers", row=row, col=col,
                        name=mr.MODELS[model], legendgroup=model, showlegend=index == 0,
                        line=dict(color=STYLE[model]), marker=dict(size=6),
                        hovertemplate=f"{branch}, che %{{x:.0f}}%<br>MRR@5 %{{y:.4f}}<extra>{mr.MODELS[model]}</extra>")
    fig.add_scatter(x=x_values, y=initial[index * 4 + 3], mode="lines", row=row, col=col,
                    name="Ngẫu nhiên (kỳ vọng giải tích, không phải model)", legendgroup="random", showlegend=index == 0,
                    line=dict(color="#555555", dash="dash"),
                    hovertemplate="Kỳ vọng ngẫu nhiên %{y:.4f}<extra></extra>")
buttons = [dict(label=label, method="update",
                args=[{"y": series(pool)}, {"title.text": f"MRR@5 test sau khi che lúc đánh giá — {label.lower()}"}])
           for pool, label in POOLS]
fig.update_layout(template="plotly_white", height=640,
                  title="MRR@5 test sau khi che lúc đánh giá — tất cả",
                  updatemenus=[dict(buttons=buttons, x=0, y=1.2, xanchor="left", yanchor="top")],
                  legend=dict(orientation="h", y=-0.1), margin=dict(t=120))
fig.update_xaxes(tickvals=x_values, ticktext=[f"{v:.0f}%" for v in x_values])
fig.update_yaxes(range=[0, 1.02])
fig.update_xaxes(title_text="% entry test bị che", row=2)
fig.update_yaxes(title_text="MRR@5", col=1)
fig.show()
```

```{code-cell} python
:tags: [remove-input]
T = lambda branch, level, model: rb_results[branch][str(level)]["models"][model]["test"]["all"]["mrr_at_5"]
LR, LG, TB = "logistic_regression", "lightgbm_ranker", "title_baseline"
entries_q = rb_results["title"]["0.0"]["test_entries_in_Q"]
one_entry = 0.5 / entries_q
random_all = random_value["all"]
masked_levels = RB_LEVELS[1:]
top = RB_LEVELS[-1]

# author / ID alone
alone = [(abs(rb_results[b][str(l)]["models"][m]["test"]["all"]["delta_vs_unmasked"]), b, l, m)
         for b in ("author", "id") for l in masked_levels for m in (LR, LG)]
biggest = max(alone)
assert all(rb_design[b]["model_features_affected"][TB] == [] for b in ("author", "id"))
assert all(T(b, l, TB) == T(b, 0.0, TB) for b in ("author", "id") for l in masked_levels)

# features left when title, author and ID are all masked
left = set(rb_models["logistic_regression"]["features"]) - set(rb_design["title+author+id"]["columns_present_and_masked"])
assert left == {"year_diff", "year_missing", "candidate_count"}, left

# ranking of the two models
assert all(T(b, l, LG) > T(b, l, LR) for b in ("title", "title+id") for l in masked_levels)
assert all(T(b, l, LR) > T(b, l, LG) for b in ("title+author", "title+author+id") for l in masked_levels)
overlaps = [ci_overlap(b, l) for b in RB_BRANCHES for l in RB_LEVELS if l > 0 or b == "title"]  # same rows as the CI table
assert all(overlaps), "model CIs no longer overlap in every row: rewrite the paragraph on the LR/LightGBM reversal"

# author is the larger fallback for title, ID the smaller one (both models, top level)
assert all(T("title", top, m) - T("title+author", top, m) > T("title", top, m) - T("title+id", top, m) > 0 for m in (LR, LG))

# unmasked level and CV
lr_cv = experiments["logistic_regression"]["selection"]["cv_mrr_at_5"]
lg_cv = experiments["lightgbm_ranker"]["selection"]["cv_mrr_at_5"]
assert T("id", 0.0, LR) > T("id", 0.0, LG) and lg_cv > lr_cv
gap0 = T("id", 0.0, LR) - T("id", 0.0, LG)
assert gap0 < one_entry

# retrained ID masking (6.5.1)
retrained = experiments["mask"]["levels"]
base_key = min(retrained, key=float)
retrain_drop = min(retrained[k][m]["test"]["mrr_at_5"] - retrained[base_key][m]["test"]["mrr_at_5"]
                   for k in retrained for m in experiments["mask"]["models"])
assert retrain_drop >= -1e-12, "retrained ID masking now lowers test MRR: rewrite the comparison with 6.5.1"
assert rb["design"]["title_baseline_note"].count("ref_arxiv_id") == 1

IMPUTER_URL = "https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/model.py#L153"
IMPUTER_CODE = code('SimpleImputer(strategy="median")')
POOL_LINK = '<a href="#m3-06-candidate-pool">mục 6.6</a>'
LABEL_LINK = f'<a href="{h(page_url("labelling"))}">chương 3</a>'
show_html(
    f"<strong>Đọc kết quả.</strong> Che sau huấn luyện: model fit một lần trên dữ liệu đủ, chỉ che entry valid/test, "
    f"cùng tập entry cho mọi nhánh, seed {h(rb['metadata']['mask_seed'])}. Che riêng tác giả hoặc arXiv ID "
    f"gần như không đổi MRR@5 của hai model: |Δ| lớn nhất là {h(vn(biggest[0]))} "
    f"({h(mr.MODELS[biggest[3]])}, che {h(biggest[1])} ở mức {100*biggest[2]:.0f}%), tương đương khoảng "
    f"{h(vn(biggest[0]/one_entry, 1))} entry tụt từ hạng 1 xuống hạng 2 (mỗi entry là 0,5/{entries_q} = "
    f"{h(vn(one_entry))}). Title baseline không dùng hai nhóm này nên điểm không đổi.",

    f"Che title thì hai model bền hơn title baseline nhiều. Ở mức {top*100:.0f}%, title baseline giảm từ "
    f"{h(vn(T('title', 0.0, TB)))} xuống {h(vn(T('title', top, TB)))}, trong khi LR và LightGBM còn "
    f"{h(vn(T('title', top, LR)))} và {h(vn(T('title', top, LG)))}, vì hai model còn các nhóm author, ID và year.",

    f"Che kết hợp cho thấy các nhóm đặc trưng bù cho nhau. Ở mức {top*100:.0f}%, thiếu cả title và ID thì MRR@5 còn "
    f"{h(vn(T('title+id', top, LR)))} (LR) và {h(vn(T('title+id', top, LG)))} (LightGBM), giảm thêm "
    f"{h(vn(T('title', top, LR) - T('title+id', top, LR)))} và {h(vn(T('title', top, LG) - T('title+id', top, LG)))} so với "
    f"chỉ che title. Thiếu cả title và author thì còn {h(vn(T('title+author', top, LR)))} và "
    f"{h(vn(T('title+author', top, LG)))}. Thiếu cả ba nhóm, chỉ còn {code('year_diff')}, {code('year_missing')}, "
    f"{code('candidate_count')}, MRR@5 còn {h(vn(T('title+author+id', top, LR)))} và {h(vn(T('title+author+id', top, LG)))}. "
    f"Trong dữ liệu này author là tín hiệu dự phòng lớn của title; ID là tín hiệu dự phòng nhỏ hơn và chỉ có ở một phần entry "
    f"({POOL_LINK}).",

    f"Thứ hạng của hai model đảo chiều theo loại thông tin bị mất. Khi chỉ mất title (nhánh title và title+id), "
    f"LightGBM cao hơn LR ở cả {len(masked_levels)} mức che; khi mất cả title và author (nhánh title+author và "
    f"title+author+id), LR cao hơn LightGBM ở cả {len(masked_levels)} mức. Tuy nhiên CI95 của hai model chồng nhau ở "
    f"{sum(overlaps)}/{len(overlaps)} dòng của bảng và báo cáo không có CI cho hiệu cặp giữa hai model, nên chênh lệch "
    f"này chưa có ý nghĩa thống kê (chưa kiểm định); hướng đảo chiều chỉ là quan sát. Giả thuyết, chưa kiểm chứng: "
    f"LightGBM học các tương tác dựa vào title và author, nên khi cả hai là NaN cây đi theo nhánh mặc định mà model "
    f"hầu như chưa gặp lúc train; LR thay giá trị thiếu bằng median "
    f'(<a href="{h(IMPUTER_URL)}">{IMPUTER_CODE}</a>), '
    f"nên trọng số tuyến tính của year và ID ổn định hơn.",

    f"Ở mức 0, LR đạt {h(vn(T('id', 0.0, LR)))}, nhỉnh hơn LightGBM {h(vn(T('id', 0.0, LG)))}, dù LightGBM có CV cao hơn "
    f"({h(vn(lg_cv))} so với {h(vn(lr_cv))}). Chênh lệch {h(vn(gap0))} nhỏ hơn mức một entry tụt từ hạng 1 xuống hạng 2 "
    f"({h(vn(one_entry))}), nằm trong nhiễu; model được chọn theo CV vẫn giữ nguyên.",

    f"Title baseline ở mức che {top*100:.0f}% đạt {h(vn(T('title', top, TB)))}. Đây không phải tín hiệu học được: khi "
    f"{code('title_similarity')} là null, mọi ứng viên của entry đồng điểm và thứ hạng do quy tắc phá hòa theo "
    f"{code('ref_arxiv_id')} tăng dần quyết định. Điểm này gần kỳ vọng ngẫu nhiên giải tích {h(vn(random_all))} "
    f"(đường nét đứt ở biểu đồ), chênh {h(vn(T('title', top, TB) - random_all))}; chênh lệch này chưa được kiểm định.",

    f"So với mục 6.5.1, che ID có huấn luyện lại cũng không làm giảm test MRR của hai model (Δ nhỏ nhất so với không "
    f"che là {h(vn(retrain_drop))}). Hai kiểu che cùng chỉ ra rằng ID không phải nguồn chính của điểm cao, nhưng trả lời "
    f"hai câu hỏi khác nhau: mục 6.5.1 hỏi model tốt đến đâu nếu cả quy trình train được làm trên dữ liệu thiếu ID, "
    f"còn mục 6.5.2 hỏi một model đã train với ID chịu được bao nhiêu khi suy luận thiếu ID.",

    f"<strong>Giới hạn.</strong> Test chỉ có {summary['test_papers']} paper và {entries_q} entry, nên các CI ở trên rộng khi che "
    f"nhiều. Nhãn auto được sinh bằng luật dùng chính title, author, ID và năm ({LABEL_LINK}), nên điểm "
    f"của entry auto vừa phản ánh độ bền của model vừa phản ánh mức khớp với luật. Mỗi ô là một lần chạy với một seed "
    f"che. Chưa làm thí nghiệm train lại khi che title hoặc author; nhóm không chạy thí nghiệm này vì thời gian.",
)
```

(m3-06-candidate-pool)=
## 6.6. Candidate pool và các entry chưa đứng đầu

```{code-cell} python
:tags: [remove-input]
candidate = experiments["candidate_distribution"]
display(mr.table([{"Paper test": candidate["papers"], "Candidate/paper nhỏ nhất": candidate["min"],
    "Trung vị": candidate["median"], "Lớn nhất": candidate["max"],
    "Entry test có tín hiệu ID": candidate["entries_with_extracted_arxiv_id_rate"]["numerator"],
    "Q test": candidate["entries_with_extracted_arxiv_id_rate"]["denominator"]}], decimals=["Trung vị"]))
test = data["test_entries"]
rank_counts = test["rank"].fillna(0).value_counts().sort_index()
fig = go.Figure(go.Bar(x=["Ngoài top-5" if int(v)==0 else f"Rank {int(v)}" for v in rank_counts.index],
                      y=rank_counts.values, hovertemplate="%{x}: %{y:,} entry<extra></extra>"))
fig.update_layout(template="plotly_white", title="Vị trí GT trong predictions test", yaxis_title="Số entry có GT")
fig.show()
failures = test[test["rank"].isna() | test["rank"].ne(1)]
display(mr.table(failures[["member_id","arxiv_id","citation_key","groundtruth_arxiv_id","cand_1","rank"]]
    .rename(columns={"member_id":"Range","arxiv_id":"Publication","citation_key":"Citation key",
                     "groundtruth_arxiv_id":"GT","cand_1":"Top-1","rank":"Rank GT"})))
```

Các entry không đứng đầu của model được chọn tập trung trong một paper manual
của `24120058`; GT vẫn nằm trong top-3. Phân tích này mô tả thứ hạng trên GT
của snapshot, chưa xác minh lại mọi metadata của các candidate về học thuật.

## 6.7. Chi phí chạy và khả năng đối chiếu

```{code-cell} python
:tags: [remove-input]
timing = data["timing"]
display(mr.table([{"Thư viện": name, "Phiên bản": version}
                  for name, version in metrics["versions"].items()]))
display(mr.table([{"Wall toàn gói (s)": timing["wall_seconds"],
    "Wall toàn gói (phút)": timing["wall_seconds"]/60,
    "Peak RSS getrusage (GiB)": timing["peak_rss_bytes_getrusage"]/2**30,
    "Mẫu RSS": timing["rss_sampled"]["n"]}],
    decimals=["Wall toàn gói (s)", "Wall toàn gói (phút)", "Peak RSS getrusage (GiB)"]))
groups = {name: seconds for name, seconds in timing["group_wall_seconds"].items()
          if name != "run_experiments (tổng các thí nghiệm)"}
stages = [{"Công đoạn": name, "Wall (s)": seconds} for name, seconds in groups.items()]
unassigned = timing["wall_seconds"] - sum(groups.values())
def timing_row(name, seconds):
    return {"Công đoạn": name, "Wall (s)": f"{seconds:,.1f}", "Wall (phút)": f"{seconds/60:,.2f}",
            "% wall toàn gói": f"{100*seconds/timing['wall_seconds']:.2f}%"}
display(mr.table([timing_row(r["Công đoạn"], r["Wall (s)"]) for r in stages]
                 + [timing_row("Phần wall chưa gán cho công đoạn nào ở trên", unassigned)]))
mask_seconds = groups["mask (thí nghiệm che)"]
fig = go.Figure(go.Bar(x=[r["Wall (s)"] for r in stages], y=[r["Công đoạn"] for r in stages],
                      orientation="h", hovertemplate="%{y}<br>%{x:.3f} s<extra></extra>"))
fig.update_layout(template="plotly_white", height=480, title="Thời gian theo công đoạn của gói thí nghiệm", xaxis_title="Giây")
fig.show()
```

```{code-cell} python
:tags: [remove-input]
rb_seconds = rb["metadata"]["total_seconds"]
rb_fit = {name: rb["models"][name]["fit_seconds"] for name in ("logistic_regression", "lightgbm_ranker")}
lgbm_times = json.loads((mr.DATA.parent / "ablation_lgbm" / "ablation_lgbm.json").read_text(encoding="utf-8"))["metadata"]["timings_seconds"]
rest_seconds = timing["wall_seconds"] - mask_seconds
assert mask_seconds > timing["wall_seconds"] / 2, "masking is no longer most of the wall time: rewrite the sentence"
show_html("Wall toàn gói là wall của lần huấn luyện chính, gồm CV theo lưới, ablation LR, che ID có train lại, refit, "
     f"predict và evaluate. {code('run_experiments')} là công đoạn cha đã chứa các thí nghiệm con nên không được "
     "cộng thêm vào tổng các con. Mẫu số của cột phần trăm là wall toàn gói; dòng cuối "
     "là phần wall không thuộc công đoạn nào được đo riêng ở trên (gồm cả phần chi phí "
     f"của {code('run_experiments')} ngoài các thí nghiệm con). Thí nghiệm che chiếm phần lớn "
     f"thời gian, nên nếu bỏ nó thì phần còn lại khoảng {rest_seconds/60:.0f} phút. Con số này chỉ là phép "
     "trừ từ báo cáo, không phải một lần chạy lại không có thí nghiệm che.",
     'Ablation LightGBM ở <a href="#m3-06-ablation">mục 6.4</a> là thí nghiệm bổ sung chạy riêng, ngoài lần huấn luyện '
     f"chính, mất {h(vn(lgbm_times['total_s']/60, 1))} phút ({h(vn(lgbm_times['total_s'], 1))} s, gồm "
     f"{h(vn(lgbm_times['reference_s'], 1))} s fit tham chiếu); thời gian này không cộng vào wall toàn gói.",
     'Robustness sau huấn luyện (<a href="#m3-06-robustness-post-train">mục 6.5.2</a>) cũng là thí nghiệm bổ sung chạy riêng, '
     f"ngoài lần huấn luyện chính, mất khoảng {h(vn(rb_seconds/60, 1))} phút ({h(vn(rb_seconds, 1))} s theo "
     f"{code('metadata.total_seconds')}, tính từ lúc bắt đầu fit lại, chưa gồm đọc input; trong đó fit lại LR "
     f"{h(vn(rb_fit['logistic_regression'], 1))} s và LightGBM {h(vn(rb_fit['lightgbm_ranker'], 1))} s). "
     "Thời gian này không cộng vào wall toàn gói.")
```
