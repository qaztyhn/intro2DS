# Đề xuất thay đổi contract (TV3)

Ghi chú của TV3 về chỗ contract bản 6 thiếu hoặc chưa quy định, kèm trạng thái tích hợp hiện tại.
Các kiểm tra đầu vào đã được đồng bộ trong `m3/src/contracts.py`; schema bảng không đổi.

## 1. Thí nghiệm che url/DOI/arXiv ID cần pairs tính lại (quan trọng)

**Vấn đề.** `run_experiments(*, pairs, labels, splits, seed, output_dir)` chỉ nhận `pairs` đã tính sẵn. Che url/DOI/arXiv ID
(`MaskConfig`) phải tính lại đặc trưng từ bibtex và references (`build_pair_batch(..., mask=MaskConfig)` của TV1), nên TV3
không thể tự che từ bảng `pairs` đã có.

**Cách TV3 đã làm (không đổi schema contract).** Thêm tham số tùy chọn cho mask. Chữ ký hiện tại còn yêu cầu hai registry chính thức để phân loại publication độc lập với số nhãn:

```python
run_experiments(*, pairs, labels, splits, manual_publications, auto_publications, seed, output_dir,
                masked_pairs: dict[float, pa.Table] | None = None) -> Path
```

- Khóa là tỉ lệ che (kỳ vọng 0.0, 0.25, 0.5, 1.0); giá trị là bảng `pairs` đã tính lại với `MaskConfig(fraction=...)`.
- Mỗi bảng phải qua `validate_table("pairs", ...)`, cùng tập entry/ứng viên với `pairs` gốc. Việc che áp dụng cho cả train
  lẫn đánh giá vì model được fit và dự đoán trên cùng bảng đã che.
- Không truyền `masked_pairs` thì `experiments.json` ghi `"mask": {"status": "skipped", "reason": "..."}`.

**Đã tích hợp.** `m3.src.tools.prepare_model_input` sinh `masked_pairs` bằng `MaskConfig(fraction=f, seed=...)` cho
f ∈ {0, 0.25, 0.5, 1}; `run_tv3 --masked-pairs-dir` đọc và truyền vào `run_experiments`. Nếu muốn ghi vào contract: thêm chữ ký trên vào mô tả
`run_experiments` ở tài liệu phân công. Mặc định cột `title_similarity` không bị che, nên baseline chỉ tiêu đề không đổi theo
mức che.

## 2. Bài có trong `queries` nhưng không có trong `splits`

`contracts.fixture()` có bài `2507.00002` (query `q4`) không nằm trong `splits`, và `validate_splits` không đòi mọi bài
phải có split. Contract không nói `predict_top5` phải làm gì.

**Cách TV3 đã làm.** Bỏ bài đó khỏi `predictions` và gọi `warnings.warn` kèm danh sách bài bị bỏ. Không ném lỗi, vì
ném lỗi sẽ làm hỏng chuỗi fixture chính thức.

**Đề xuất.** Ghi vào contract: "bài không có trong `splits` bị bỏ khỏi `predictions`".

## 3. Phụ thuộc cần thêm vào `m3/src/requirements.txt`

Các phụ thuộc đã được thêm và pin phiên bản trong `m3/src/requirements.txt`:

```
numpy
pandas
scikit-learn
lightgbm
```

Cài bằng `python -m pip install -r m3/src/requirements.txt`, kể cả trên Colab, để dùng đúng các phiên bản của pipeline.

## 4. Quy ước cột đặc trưng trong `pairs`

Contract cho phép thêm cột đặc trưng sau 3 cột khóa nhưng không nêu kiểu hay tên cấm. `model.py` đang quy ước:

- Đặc trưng là cột số hoặc bool (null được phép, bool ép sang float, null thành NaN). Cột kiểu khác bị bỏ khi
  `features=None` (và báo lỗi nếu được chỉ định rõ).
- Cột toàn null trên tập train bị bỏ khỏi model và ghi lại trong `features_dropped_`.
- Tên cột `groundtruth_arxiv_id`, `label_source`, `member_id`, `partition` bị cấm làm đặc trưng; có trong `pairs` thì
  `fit_ranker(features=None)` ném `ValueError`.

**Đề xuất.** Ghi các quy ước này vào mô tả bảng `pairs` của contract để TV1 biết khi thêm cột mới. Nhóm đặc trưng cho
ablation suy từ tên cột (title / author / year / arxiv_id, doi, url / other), nên TV1 nên đặt tên cột có các tiền tố này.

## 5. Hai bản cài đặt `evaluate_mrr_at_5`

`contracts.evaluate_mrr_at_5` và `m3/src/evaluate.py` cùng tồn tại. Hai bản được đối chiếu tuyệt đối (so bằng `==`)
trên fixture và 300 bộ dữ liệu ngẫu nhiên có seed (có và không có `manual`), gồm cả thông báo lỗi. Cả hai bản validate
`predictions` (khóa trùng, partition ngoài `train/valid/test`) và `manual`, đồng thời báo lỗi khi publication có nhãn
thiếu split. Với dữ liệu hợp lệ, kết quả giống hệt.

**Đề xuất.** Giữ bản trong contract làm tham chiếu và để `evaluate.py` là bản dùng trong pipeline; giữ test đối chiếu.

## 6. `validate_table("predictions")` không kiểm tra nhất quán với `splits`

Cột `partition` của `predictions` chỉ được kiểm tra thuộc `{train, valid, test}`, không đối chiếu với `splits`. TV3 luôn
sinh `partition` từ `splits`, và `evaluate_mrr_at_5` lọc theo `splits` chứ không theo cột `partition` của `predictions`.

**Quy ước hiện tại.** `splits` là nguồn chân lý khi chấm; báo cáo valid chủ ý ánh xạ valid thành test để dùng chung evaluator.
Final export kiểm tra partition của predictions khớp splits gốc trước khi xuất dataset.

## 7. Fixture chung không đủ cho chuỗi fit → predict → evaluate

`contracts.fixture()` chỉ có bài test, cột đặc trưng đều null và không có bài train, nên `fit_ranker` trên fixture nguyên
bản báo `ValueError` (không có mẫu nào). Test tích hợp của TV3 thêm 2 bài train dựng bằng `pa.table` trong file test.

**Đề xuất.** Nếu nhóm muốn một fixture tích hợp dùng chung, thêm vào contract một hàm kiểu `fixture_with_train()`.

## 8. `scope="labeled_only"` và entry có nhãn nhưng không có trong `queries`

`predict_top5` đi từ `queries`. Entry có trong `labels` nhưng không có trong `queries` sẽ không có dòng dự đoán;
nếu bài thuộc test thì `evaluate_mrr_at_5` báo `ValueError` kèm khóa. Contract không quy định `predict_top5` phải báo sớm.
Nếu muốn lỗi xuất hiện sớm hơn thì đây là chỗ cần quyết định.
