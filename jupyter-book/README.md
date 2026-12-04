# arXiv Project — Nhóm 5

Nhập môn Khoa học Dữ liệu, Milestones 1–3. Đồ án xây dựng chuỗi xử lý cho bài báo arXiv: thu thập nguồn LaTeX và references (M1), parse thành dữ liệu có cấu trúc (M2), rồi ghép entry BibTeX với references bằng học xếp hạng (M3). Repo này chứa **Jupyter Book** báo cáo cả ba milestone; mã nguồn pipeline nằm ở repo riêng.

## Liên kết

| Mục | Link |
|---|---|
| Sách (GitHub Pages) | <https://rabbitvn66.github.io/intro2DS-book/> |
| Repo mã nguồn | <https://github.com/qaztyhn/intro2DS> |
| Báo cáo chính thức của M3 | [README của repo mã nguồn](https://github.com/qaztyhn/intro2DS#readme). Theo Q&A M3 STT 10, M3 không có report riêng nên README đó là báo cáo; sách chỉ bổ sung |
| Dataset Hugging Face, 24120085 | <https://huggingface.co/datasets/Maylyn/intro2ds-arxiv-24120085> |
| Dataset Hugging Face, 24120027 / 24120046 / 24120058 | TODO |

## Thành viên và phân công

| MSSV | Họ tên | Chương M1 & M2 | Chương M3 |
|---|---|---|---|
| 24120027 | Lý Ngọc Châu | 03, 04 | 02, 04 |
| 24120046 | Nguyễn Hà Minh Hiền | 01, 02, 10 | 03 |
| 24120058 | Nguyễn Lưu Hương | 05, 07 | 01, 07, 08 |
| 24120085 | Lê Nguyễn Thuỳ Linh | 06, 08, 09 | 05, 06 |

Số chương ở bảng là **tiền tố tên file** (ví dụ M2 `03` là `m2/03_hierarchy.md`; `01` là `m2/index.md`). Tiêu đề hiển thị của M2 trong sách đánh số khác tiền tố file, xem ghi chú dưới mục lục.

## Mục lục sách

Thứ tự theo [`book/myst.yml`](book/myst.yml). Trang giới thiệu: [`book/index.md`](book/index.md).

### M1 — Thu thập dữ liệu

| File | Chương | Nội dung |
|---|---|---|
| [`01_overview`](book/m1/01_overview.md) | 1. Tổng quan thu thập dữ liệu | Mục tiêu và các việc của pipeline thu thập từ arXiv |
| [`02_bounded_pipeline`](book/m1/02_bounded_pipeline.md) | 2. Điều phối pipeline có giới hạn | Cách điều phối các công đoạn tải và xử lý đồng thời |
| [`03_pipeline_stages`](book/m1/03_pipeline_stages.md) | 3. Các bước trong pipeline | Discovery, Download, Extract, References, Storage |
| [`04_fault_tolerance`](book/m1/04_fault_tolerance.md) | 4. Xử lý lỗi và tính nhất quán dữ liệu | Phân loại lỗi, retry, resume |
| [`05_results`](book/m1/05_results.md) | 5. Kết quả thu thập dữ liệu | Thống kê bốn tập 5.000 ID |
| [`06_evaluation`](book/m1/06_evaluation.md) | 6. Kiểm nghiệm và lựa chọn cấu hình crawler | So sánh công cụ và cách xử lý đồng thời |
| [`07_conclusion`](book/m1/07_conclusion.md) | 7. Kết luận và phạm vi sử dụng corpus | Corpus M1 làm đầu vào cho M2 và M3 |

### M2 — Phân tích và chuẩn hóa

| File | Chương (tiêu đề trong sách) | Nội dung |
|---|---|---|
| [`index`](book/m2/index.md) | 1. Tổng quan phân tích và chuẩn hóa dữ liệu | Từ nguồn LaTeX đến `elements`, `hierarchy`, `bibtex` |
| [`07_profiling`](book/m2/07_profiling.md) | 2. Khảo sát dữ liệu đầu vào | Profiling cấu trúc thực tế của corpus M1 |
| [`02_gathering`](book/m2/02_gathering.md) | 3. Thu gom nguồn nhiều tệp | Chọn root và dependency của một archive |
| [`03_hierarchy`](book/m2/03_hierarchy.md) | 4. Xây dựng cây cấu trúc | Dựng hierarchy từ LaTeX |
| [`04_standardization`](book/m2/04_standardization.md) | 5. Chuẩn hóa dữ liệu | Chuẩn hóa văn bản, công thức, citation key |
| [`05_bibliography`](book/m2/05_bibliography.md) | 6. Trích xuất và hợp nhất tài liệu tham khảo | Hợp nhất `.bib`, `.bbl`, `\bibitem` |
| [`06_element_dedup`](book/m2/06_element_dedup.md) | 7. Khử trùng phần tử và lược đồ dữ liệu | Hợp nhất node giữa các version, lược đồ Parquet |
| [`08_results_qa`](book/m2/08_results_qa.md) | 8. Kết quả phân tích và chất lượng dữ liệu | Trạng thái và QA theo range |
| [`09_performance`](book/m2/09_performance.md) | 9. Đánh giá hiệu năng | Benchmark parser trên Colab CPU |
| [`10_conclusion`](book/m2/10_conclusion.md) | 10. Kết luận và giới hạn | Tóm tắt pipeline M2 và giới hạn |

Ghi chú: trong M2, tiền tố file và số trong tiêu đề lệch nhau ở sáu chương (`02`→3, `03`→4, `04`→5, `05`→6, `06`→7, `07`→2). Mục lục trên giữ thứ tự đọc của `myst.yml`.

### M3 — Đối sánh tài liệu tham khảo

| File | Chương | Nội dung |
|---|---|---|
| [`index`](book/m3/index.md) | 1. Bài toán và tổng quan quy trình đối sánh | Bài toán ghép entry BibTeX với reference |
| [`02_preprocessing`](book/m3/02_preprocessing.md) | 2. Chuẩn bị dữ liệu và sinh ứng viên | Catalog, chuẩn hóa metadata, sinh cặp ứng viên |
| [`03_labelling`](book/m3/03_labelling.md) | 3. Gán nhãn dữ liệu và chia tập | Nhãn tay, luật gán tự động, split theo publication |
| [`04_features`](book/m3/04_features.md) | 4. Xây dựng và phân tích đặc trưng | Các nhóm đặc trưng cho mỗi cặp entry–reference |
| [`05_modeling`](book/m3/05_modeling.md) | 5. Thiết kế và huấn luyện mô hình | Logistic Regression, LightGBM, chọn bằng CV |
| [`06_evaluation`](book/m3/06_evaluation.md) | 6. Thí nghiệm và đánh giá | MRR@5, ablation, che ID, robustness |
| [`07_dataset`](book/m3/07_dataset.md) | 7. Bộ dữ liệu công bố và khả năng tái lập | Sáu bảng Parquet và các bất biến kiểm tra |
| [`08_conclusion`](book/m3/08_conclusion.md) | 8. Kết luận và kết quả chính | Tổng kết ba milestone |

## Cấu trúc repo

```text
book/                  nội dung sách: myst.yml, index.md, m1/ m2/ m3/, requirements.txt
book/data/             số liệu tóm tắt cho sách; mỗi gói có provenance.json hoặc checksum
code-repo-tools/       script export/validate dữ liệu từ repo mã nguồn và từ máy thành viên
.github/workflows/     deploy.yml: build sách và deploy GitHub Pages khi merge vào main
```

[`book/README.md`](book/README.md) là hướng dẫn nội bộ cho nhóm (viết sách, quy trình PR). `m2_report.md` và `m2_report_data/` ở thư mục gốc là một báo cáo M2 riêng, không nằm trong mục lục sách.

## Build local

```bash
python -m venv .venv
source .venv/bin/activate            # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r book/requirements.txt jupyter-book
cd book
jupyter book start --execute         # mở http://localhost:3000
```

Code cell chỉ đọc `book/data/`, không gọi mạng và không đọc corpus ngoài repo. Chi tiết và cách xử lý lỗi thường gặp: [`book/README.md`](book/README.md).

## Nguyên tắc dữ liệu

- Mọi hình và bảng được sinh khi build từ `book/data/`; số trong văn bản không gõ tay.
- Mỗi gói dữ liệu có `provenance.json` (hoặc phần `evidence` trong JSON của range) ghi SHA-256 của nguồn, phạm vi và mẫu số.
- Kiểm tra bằng `code-repo-tools/validate_*.py`: `validate_corpus_results.py`, `validate_label_audit.py`, `validate_model_results.py`. Chạy từ thư mục gốc repo.
- Corpus thô, archive, log và `_build/` không được commit.

## Đóng góp

Không push thẳng vào `main`: tạo nhánh từ `main` mới nhất, commit, mở pull request để người duyệt merge; workflow Pages chạy lại khi merge. Quy trình chi tiết và quy tắc chỉ `git add` file của mình: [`book/README.md`](book/README.md#4-quy-trình-làm-việc-mỗi-lần-viết).
