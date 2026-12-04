# Đối chiếu rule với tập manual chốt

Tập GT manual dùng chung với lần huấn luyện có **1.262 match trên 20 paper**;
range `24120046` có **333 match**. Tổng số entry xét vẫn là 1.938, gồm 676 GT
trống. `case_details.csv` giữ khóa entry, GT chốt, dự đoán rule và kết quả
đối chiếu; không chứa nội dung bài báo.

Các bảng `summary_*` được tổng hợp từ file này. Dự đoán rule được giữ nguyên
từ source replay; thay phạm vi GT không làm thay đổi quyết định của rule.

| Chỉ số | Định nghĩa |
| --- | --- |
| Đúng GT | Auto gán trùng một GT trong tập chốt |
| Bỏ qua GT | Entry có GT nhưng rule không gán |
| Gán trên GT trống | Rule gán cho entry không có GT trong tập chốt |
| FP đã xác minh | Có bằng chứng độc lập rằng target được gán sai |
| GT trống ngoài phạm vi chấm | Gán không được chấm vào precision của tập chốt; không tự coi là false positive |

Rule có 1.227 gán: 1.224 đúng GT, 1 FP đã xác minh và 2 gán trên GT trống
ngoài phạm vi chấm. Precision trên các gán được đối chiếu là
`1224 / (1227 - 2) = 1224 / 1225`; recall là `1224 / 1262`.
Không diễn giải GT trống là negative đã xác minh.

Tạo lại bảng từ output rule và file manual đã dùng train:

```sh
python code-repo-tools/export_frozen_label_audit.py \
  --source-cases <rule-case-details.csv> \
  --frozen-manual <manual-labels-24120046-used-for-training.csv> \
  --out book/data/label_audit
python code-repo-tools/validate_label_audit.py
```

`provenance.json` ghi checksum của đầu vào, định nghĩa mẫu số và các bảng xuất.
Việc tổng hợp này không chạy lại training, không sửa predictions, MRR,
ablation hoặc robustness.
