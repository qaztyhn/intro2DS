# Thí nghiệm model của TV3 (M3: reference matching)

Tài liệu này mô tả cách chạy phần model (huấn luyện, dự đoán top-5, đánh giá MRR@5) và cách đọc kết quả.
Code nằm ở `m3/src/model.py`, `evaluate.py`, `experiments.py`, `run_tv3.py`.

> **Về số liệu trong tài liệu này.** Mọi con số kèm theo (ví dụ ở mục 6) lấy từ **dữ liệu tổng hợp** do test tạo ra
> (`m3/tests/test_experiments.py::make_design`, 24 bài, 2 thành viên). Chúng chỉ minh họa cách đọc file, **không phải kết quả
> của dự án**. Chưa có số liệu nào chạy trên dữ liệu thật.

## 1. Chạy trên Colab

Chạy trên CPU. Sau khi cài thư viện, bước ghép cặp, gán nhãn và huấn luyện dùng dữ liệu cục bộ.
Từ thư mục gốc của repo, cài các thư viện M3 bằng:

```bash
python -m pip install -r m3/src/requirements.txt
```

Trên macOS, LightGBM cần thư viện hệ thống `libomp` (`brew install libomp` nếu chưa có).

Luật hiện tại là `auto_rule_v7`: giữ ngày reference hợp lệ, chỉ dự phòng bằng năm arXiv khi ngày thiếu hoặc không đọc được. Chạy lại `m3.src.pairing` rồi `m3.src.labeling run` để cập nhật pairs và nhãn auto trước khi dựng đầu vào model. Manifest khai báo luật cũ không đủ điều kiện labeling/export chính thức. Xem [đối chiếu đề và Q&A](REQUIREMENTS.md).

Từ lượt labeling đã có splits, dựng đầu vào theo đúng tập paper. Để chạy thí nghiệm che ID trên cùng tập khóa, thêm các tùy chọn như ví dụ sau:

```bash
python -m m3.src.tools.prepare_model_input --labeling-dir /data/label-run --pairs-path /data/pairing/pairs.parquet --queries-path /data/catalog/queries.parquet --output-dir /data/model-input --mask-fractions 0 0.25 0.5 1 --bibtex-path /data/m2/bibtex.parquet --catalog-dir /data/catalog
```

Cả công cụ chuẩn bị đầu vào và `run_tv3 --masked-pairs-dir` đều thực hiện kiểm tra này. Khi tạo mask bằng seed riêng, truyền cùng giá trị qua `--mask-seed` cho model (mặc định 2026). Ở mỗi mức mask, chương trình đối chiếu từng cặp theo `(arxiv_id, citation_key, ref_arxiv_id)`. Chỉ `arxiv_id_match` của entry được chọn che mới chuyển thành null. Các feature còn lại, kể cả các cột chẩn đoán `auto_*`, phải khớp với pairs gốc của lượt labeling. Khi phát hiện sai khác, công cụ báo mức mask, khóa và tên cột rồi hủy thư mục đầu ra.

Trước và sau khi tạo mask, `prepare_model_input` còn đối chiếu checksum BibTeX, papers, references, queries và crawl_status với snapshot gốc của lượt labeling. Thay đổi một field không dùng tính feature vẫn làm lệnh dừng. Các checksum nguồn mask được lưu trong `mask_source_sha256` của manifest chuẩn bị đầu vào.

Trước khi huấn luyện, model kiểm tra mỗi entry có đủ tập ứng viên của paper theo `candidate_count` do pairing ghi. Với pairs cũ thiếu cột này, hoặc paper trong split có query nhưng không có cặp nào, đặt thêm bảng `references.parquet` của catalog cùng snapshot trong thư mục đầu vào để xác minh tích Descartes.

Chạy model trên đầu vào vừa tạo:

```bash
python -m m3.src.run_tv3 \
  --input  /data/model-input \
  --output /content/drive/MyDrive/m3/runs/tv3_r1 \
  --seed 2026 \
  --scope all_entries
```

Thêm `--masked-pairs-dir /data/model-input/masked_pairs_dir` nếu đã chuẩn bị các bảng đặc trưng có che tín hiệu.

Từ Python:

```python
from m3.src.run_tv3 import run
info = run(input_dir="...", output_dir="...", seed=2026, masked_pairs_dir=None, scope="all_entries")
```

Thư mục vào:

```
input_dir/
  pairs.parquet      # 3 cột khóa + cột đặc trưng (số hoặc bool, null được phép)
  labels.parquet
  splits.parquet
  queries.parquet
  manual_publications.parquet  # registry gốc của lượt labeling
  auto_publications.parquet    # registry đã chọn của lượt labeling
  label_meta.csv               # nếu labeling ghi nhận; sao chép và xác minh checksum
  manifest.json                # prepare_model_input; bắt buộc cho export chính thức
masked_pairs_dir/    # tùy chọn
  mask_0/pairs.parquet   mask_0.25/pairs.parquet   mask_0.5/pairs.parquet   mask_1/pairs.parquet
```

Thư mục ra (**phải chưa tồn tại; nếu đã tồn tại thì báo `FileExistsError`, không ghi đè**):

```
output_dir/
  predictions.parquet   # schema predictions của contract, đã qua validate_table
  metrics.json          # model được chọn, siêu tham số, MRR valid/test + CI
  experiments.json      # toàn bộ thí nghiệm
  handoff_G4.md         # đường dẫn, số dòng, sha256, lệnh tái tạo, danh sách T3-x
  manifest.json        # liên kết labeling/prepare input, SHA-256 đầu vào/đầu ra
```

Ghi vào một thư mục tạm cạnh `output_dir` rồi đổi tên, nên lỗi giữa chừng không để lại output dở dang. Thiếu file đầu vào thì
`FileNotFoundError`; bảng không hợp lệ thì `ValueError` kèm tên bảng. Mã thoát CLI: 0 thành công, 1 lỗi đầu vào/đầu ra.

`masked_pairs_dir` cần TV1 tính lại đặc trưng với `MaskConfig` (che url/DOI/arXiv ID ở cả train và đánh giá). TV3 không tự che
(xem `CONTRACT_PROPOSALS_TV3.md`, mục 1). Không truyền thì mục `mask` trong `experiments.json` là `skipped` kèm lý do.

Model tự nạp `label_meta.csv` trong đầu vào đã chuẩn bị. Nếu dùng `--label-meta` để chỉ đường dẫn khác, nội dung phải có đúng checksum được manifest chuẩn bị đầu vào ghi nhận. CSV chỉ được chứa khóa entry manual có nhãn của lượt này, không trùng khóa, đúng owner nếu có cột `member_id`, và difficulty thuộc `easy`, `hard` hoặc để trống. Một input cũ thiếu checksum metadata phải được chuẩn bị lại trước khi gắn CSV vào báo cáo chính thức.

### Nối kết quả giữa các bước

1. Dùng `m3.src.inputs.prepare_catalog` với các M1 run đã hợp nhất, toàn bộ ID được giao và đầu vào BibTeX để lấy `papers`, `references`, `crawl_status`, `queries`.
2. Chạy `python -m m3.src.pairing` cho các ID được chọn vào matching. Đưa `pairs.parquet` vào thư mục đầu vào của bước gán nhãn, cùng bảng catalog và các bảng đăng ký. Xem [hướng dẫn gán nhãn](LABELS.md) để chuẩn bị CSV đã rà và chạy `m3.src.labeling run`.
3. Chạy `m3.src.tools.prepare_model_input` từ lượt labeling hoàn tất. Công cụ sao chép `labels.parquet`, `splits.parquet`, `manual_publications.parquet`, `auto_publications.parquet` và `label_meta.csv` nếu được ghi nhận, với checksum đã xác minh, rồi lọc pairs/queries theo split. Truyền thư mục tạo được vào `--input` của `m3.src.run_tv3`. Cả hai registry đều bắt buộc; không dựng lại registry từ các dòng labels. Dùng scope mặc định `all_entries` để xuất bản nộp.
4. Cấu hình `paths.m2_dir` chứa ba bảng M2, `paths.work_dir` chứa `assignments`, `papers`, `references`, và `paths.output_dir` trỏ đến nơi ghi kết quả của nhóm. Xuất từng thành viên từ cùng một lượt modeling:

```bash
python -m m3.src.pipeline --stage export \
  --config m3/configs/members.yaml --run-id final-r1 --member 24120058 \
  --labeling-dir /data/m3/labeling-r1 --model-dir /data/m3/model-r1
```

Bản cuối đối chiếu SHA-256 của `bibtex`, `elements`, `hierarchy`, papers và references với snapshot pairing ghi trong manifest labeling, cùng checksum của labels, splits và hai registry trong chuỗi đầu vào model. Pairing chính thức phải dùng `--m2-dir` và `--expected-m2-checksums` để xác minh ba bảng M2 với file checksum bàn giao của TV2 **trước** khi tạo pairs; manifest lưu checksum file bàn giao và kiểm tra dữ liệu không thay đổi trong lúc chạy. Với bảng dạng shard, giữ nguyên tên tương đối và nội dung từng shard.

Trước khi chọn dải ID của thành viên, export xác minh toàn bộ `assignments.parquet` theo checksum đầu vào labeling; không dùng assignment đã đổi owner hoặc membership. Khi model dùng metadata độ khó, export đối chiếu tiếp chuỗi checksum labeling → bản chuẩn bị → model.

Bộ kiểm tra dataset xác minh cả nullability của schema, prefix khóa element (kể cả arXiv ID cũ), version dương và cấu trúc hierarchy: không self-loop/cycle, một root document mỗi version có cạnh, và đúng một parent phân biệt cho mỗi node không phải root trong cùng `(arxiv_id, version)`. Cùng `element_id` có thể được dùng lại dưới parent khác **ở phiên bản khác**, theo ví dụ kho elements chung qua các phiên bản trong [đề M2](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/parsing/). Hàm `_check_graphs` của [validator M2](../../m2/src/parsing/validation.py) và final checker M3 đều coi `multi_parent` trong cùng phiên bản là lỗi; M2 cũng chặn cạnh trùng `duplicate_edge`. Phiên bản không có TeX vẫn được phép không có dòng M2, không bị buộc tạo node giả. Paper được giao nhưng không thuộc splits matching cũng có thể không có dữ liệu M2; paper trong splits phải có BibTeX ở cấp publication.

`--pairing-manifest` chỉ được dùng để đọc lại manifest gốc đã liên kết checksum với labeling. Nếu manifest gốc thiếu checksum elements/hierarchy hoặc bằng chứng xác minh toàn snapshot, bản xuất chính thức bị chặn. Xác minh lại nguồn với TV2 rồi chạy pairing và các bước phụ thuộc trong thư mục mới; không tính checksum ở bước export rồi bổ sung ngược vào lượt chạy cũ. Chỉ xác minh BibTeX bằng các cờ cũ tạo lượt provisional, không đủ điều kiện nộp.

Bản cuối của **pipeline này** yêu cầu mỗi entry BibTeX của bài thuộc train, valid hoặc test có đúng một dòng dự đoán, với partition và ground truth khớp đầu vào. Theo Q&A M3 STT 8.1, `labeled_only` cũng được chấp nhận, nhưng đó không phải scope final đã triển khai ở đây. STT 8.2 không đặt số nhãn auto tối thiểu cho từng paper; ngưỡng 10 trong pipeline là lựa chọn chất lượng của nhóm. Theo STT 11, một thí nghiệm ứng viên S2 mở rộng có thể là thí nghiệm chính ngang với arXiv-only và ID không phải arXiv có thể xuất trong predictions nếu Dataset Card giải thích rõ; bảng references cuối vẫn chỉ giữ arXiv IDs. Bộ checker và model hiện tại chỉ hỗ trợ thí nghiệm arXiv-only; không gọi một bản xuất S2 mở rộng là đã được kiểm tra bởi checker này. `--preview` cho phép tạo bản kiểm tra schema trước khi có dự đoán và ghi trạng thái preview trong manifest.

Labeling phải được chạy với `--bibtex`; manifest ghi riêng `bibtex_snapshot_verified` và `manual_fingerprints_verified`. Final export yêu cầu cả hai bằng true. Lượt cũ thiếu bằng chứng này cần chạy lại labeling từ snapshot đã xác minh, rồi chuẩn bị lại model input và các artifact model liên quan. Override cho lượt chẩn đoán không được tự xác nhận việc kiểm tra đã thiếu.

### Kiểm tra độc lập dataset đã xuất

`check_dataset` nhận bảng `splits` từ nguồn độc lập với predictions. Pipeline truyền bảng splits đã kiểm tra checksum của lượt labeling. Khi kiểm tra một dataset sau export, cung cấp lại splits gốc đã xác minh, cùng danh sách ID của thành viên:

```python
from pathlib import Path
import pyarrow.parquet as pq
from m3.src.export import check_dataset

report = check_dataset(
    "/data/final-r1/export_24120058/dataset",
    publication_ids=Path("/data/member_ids.txt").read_text().split(),
    splits=pq.read_table("/data/label-run/splits.parquet"),
)
if not report["ok"]:
    raise ValueError(report["errors"])
```

Bảng splits có thể chứa toàn nhóm; checker chỉ áp dụng yêu cầu coverage trong phạm vi `publication_ids` hiện kiểm tra. Mỗi paper thuộc splits trong phạm vi này phải còn ít nhất một entry BibTeX. Vì vậy, xóa đồng thời toàn bộ BibTeX và predictions của một paper cũng bị phát hiện. Paper được giao nhưng không thuộc splits không bị buộc có BibTeX hay predictions. Mọi prediction phải thuộc split tương ứng và đúng partition; các entry BibTeX của paper trong split phải có đủ predictions.

Checker dùng chung [`valid_arxiv_id`](../../m1/src/schema.py) của M1 để kiểm tra cú pháp base ID: dạng hiện đại `YYMM.NNNN` hoặc `YYMM.NNNNN`, và dạng legacy `archive/YYMMNNN`, với chữ số ASCII và tháng `01`–`12`. Phạm vi gồm `publication_ids`, toàn bộ `splits.arxiv_id` trước khi chọn phạm vi thành viên, cột `arxiv_id` của cả sáu bảng xuất, `references.ref_arxiv_id`, cùng mọi `predictions.groundtruth_arxiv_id` và `cand_1`–`cand_5` khác null. Quy tắc cú pháp cũng áp dụng khi `preview=True`; null trong các cột prediction vẫn tuân theo schema và quy tắc số ứng viên.

Ví dụ `2401.12345`, `0704.0001` và `hep-th/9901001` hợp lệ về cú pháp; `2413.12345`, `arXiv:2401.12345`, URL, ID kèm `v2` hoặc khoảng trắng bị từ chối trong bảng cuối. Checker báo lỗi, không sửa dữ liệu hay gọi API. Chuẩn hóa alias ở bước đầu vào trước khi ghi snapshot. Đây là kiểm tra cú pháp theo contract M1, không xác minh publication tồn tại, archive legacy có thật hoặc lịch cấp ID. Reference có thể nằm ngoài `publication_ids` và bảng `papers`; mọi ID dự đoán khác null vẫn phải thuộc references của chính publication trích dẫn.

Không dựng lại splits từ chính predictions để gọi checker. Không truyền splits cho lượt kiểm tra chính thức sẽ nhận `ok=false`; `preview=True` vẫn dùng được để kiểm tra sơ bộ khi chưa có splits và không áp dụng yêu cầu coverage chính thức này. Dataset Hugging Face vẫn có sáu bảng; splits được giữ ở artifact labeling bên ngoài dataset.

Sau khi đổi chuẩn hóa tiêu đề, chạy lại `m3.src.pairing` cho bảng gốc và từng mức che vì các file
`pairs.parquet` cũ không còn hợp lệ. Sau đó chạy lại `m3.src.labeling run` với bảng gốc để cập nhật
nhãn tự động. Nhãn gán tay được giữ nguyên.

## 2. Quy tắc chung

- **Q (mẫu đánh giá)** = entry **có nhãn** của bài thuộc partition đánh giá. Entry chưa gán nhãn không nằm trong mẫu số.
- Theo M3 Q&A STT 4.1–2, nhãn ở đây là các cặp match dương. Ground truth của một nhãn không được rỗng; giá trị null ở prediction chưa có nhãn vẫn hợp lệ. Mọi publication có nhãn phải có split, nếu thiếu thì evaluator báo lỗi để tránh âm thầm giảm Q. Khi chủ ý đánh giá một tập con, lọc labels theo cùng tập trước khi gọi evaluator.
- **MRR@5** của một entry = 1/rank nếu `groundtruth_arxiv_id` nằm trong `cand_1..cand_5`, ngược lại 0; MRR = trung bình trên Q.
  Ứng viên chỉ lấy trong references của chính bài đó (D8).
- GroupKFold chia các paper train có nhãn thành tối đa 5 fold (cần ít nhất 2 paper).
  Sắp ID, xáo bằng seed rồi chia vòng tròn. Mỗi cấu hình dự đoán các paper giữ lại đúng một lần.
  Tính MRR riêng cho từng paper rồi chọn cấu hình có macro-MRR cao nhất trên các paper manual của train. Nếu không có paper manual để tính điểm, dùng macro-MRR trên mọi paper train có nhãn. Khi so điểm, hòa lấy cấu hình đứng trước, hòa giữa hai model lấy LR.
  Fit lại trên toàn train. Valid thật chỉ để báo cáo. Test chấm cấu hình đã chọn.
- `fit_ranker` chỉ nhìn bài `train` (nhãn valid/test không ảnh hưởng hệ số; có test T3-4). Không dùng `groundtruth_arxiv_id`,
  `label_source`, `member_id`, `partition` làm đặc trưng.
- Cột bool ép sang float; null giữ là NaN (SimpleImputer median với LR, LightGBM xử lý NaN sẵn). Cột **toàn null trên tập
  train** bị bỏ và ghi vào `features_dropped_all_null`.
- **Khoảng tin cậy 95%**: `ci95` bootstrap **theo paper**, lấy trung bình theo entry sau khi lấy mẫu. Dưới hai paper thì trả null kèm lý do. `ci95_entry` lấy mẫu theo entry (1000 lần, `numpy.random.default_rng(seed)`, percentile 2.5/97.5).
- Pool và chủ publication lấy từ `manual_publications`/`auto_publications`, bao gồm các paper chưa có nhãn. Labels chỉ xác định entry trong Q; `label_source` và `member_id` phải khớp registry. Hai registry không được giao nhau; publication trong splits phải có registry. Paper manual chưa có nhãn vẫn thuộc manual trong coverage và `per_paper`, có 0 entry đánh giá và MRR bằng null. CV dùng cùng registry, không đổi pool theo các nhãn còn lại trong fold. Quy tắc này không thay đổi cách biểu diễn nhãn positive-only hiện tại của nhóm.

## 3. Các thí nghiệm trong `experiments.json`

| Khóa | Nội dung |
|---|---|
| `title_baseline` | (a) Xếp thẳng theo `title_similarity` giảm dần (NaN xếp cuối), **không huấn luyện**. |
| `logistic_regression` | (b) `Pipeline(SimpleImputer median, StandardScaler, LogisticRegression(class_weight="balanced", max_iter=1000))`; `C ∈ {0.01, 0.1, 1, 10}` chọn bằng CV trên train. |
| `lightgbm_ranker` | (c) `LGBMRanker(objective="lambdarank")`, group theo entry, `n_jobs=1`, `deterministic=True`; lưới 2×2: `n_estimators ∈ {50, 100}` × `num_leaves ∈ {4, 8}`, `min_child_samples=5`; chọn bằng CV trên train. |
| `ablation` | (d) Bỏ lần lượt từng nhóm đặc trưng khỏi LR (giữ `C` đã chọn ở `logistic_regression`, không tune lại). |
| `mask` | (e) Che url/DOI/arXiv ID ở 0/25/50/100% — xem mục 4. |
| `random_baseline` | MRR kỳ vọng của xếp hạng ngẫu nhiên (mốc sàn). |
| `candidate_distribution` | (g) Số ứng viên của các bài test, cộng hai tỉ lệ tín hiệu arXiv ID theo entry (mục 3). |
| MRR theo pool và thành viên + CI | (f) Nằm trong khối `test` của **mỗi** thí nghiệm. |

- `title_compact_similarity` là tỷ lệ tương đồng RapidFuzz trên hai tiêu đề đã chuẩn hóa và bỏ hết
  khoảng trắng. Cột này giúp model so khớp từ bị tách bởi xuống dòng quanh MathML và nhận giá trị null
  khi một phía thiếu tiêu đề. Baseline tiêu đề vẫn dùng `title_similarity`.
- **Nhóm đặc trưng (ablation, kiểm tra che).** Suy từ tên cột, ánh xạ cột → nhóm ghi trong `ablation.feature_groups`:
  các cột tiêu đề cơ bản → `title_base`, các cột tương đối theo ứng viên → `title_relative`, các cột title còn lại → `title_fuzzy`; `author` → `author`; `year` → `year`; `arxiv_id`/`doi`/`url` → `id`; còn lại → `other`. Cột mới do TV1
  thêm tự rơi vào một nhóm. Chỉ nhóm có cột được dùng mới được ablate; nếu bỏ nhóm mà không còn đặc trưng nào thì ghi `skipped`
  kèm lý do.
- **Mốc ngẫu nhiên.** Mỗi entry: `(1/n)·Σ_{k=1..min(5,n)} 1/k`, với n = số ứng viên của entry (entry 0 ứng viên = 0), rồi lấy
  **trung bình trên Q** (không phải trên bài). Có cho valid và test, tách manual/auto. Tính trên bảng `pairs` gốc (không che).
- **Phân bố ứng viên.** Phạm vi: bài partition `test`; số ứng viên của một bài = số `ref_arxiv_id` khác nhau trong `pairs`
  của bài. Gồm `min`, `median`, `max`, `histogram` (các khoảng 0, 1-5, 6-10, 11-20, 21-50, 51-100, 101-200, 201-500, 501+),
  và `per_paper`.
- **Tín hiệu arXiv ID theo entry** (cùng khối `candidate_distribution`; tính trên bảng `pairs` gốc, không che; mẫu số là
  số entry **có nhãn** của bài test, kể cả entry không có dòng pairs nào). Mỗi tỉ lệ ghi `numerator`, `denominator`, `rate` và
  định nghĩa ở `arxiv_id_signal_definition`:
  - `entries_with_extracted_arxiv_id_rate`: entry có ít nhất một cặp `arxiv_id_match` khác null (trích được arXiv ID);
  - `entries_with_arxiv_id_hit_rate`: entry có ít nhất một cặp `arxiv_id_match == True` (arXiv ID trùng một ứng viên).
  Tỉ lệ cao nghĩa là phần lớn entry có sẵn đáp án qua ID, nên baseline tiêu đề và model đều dễ gần 1.0; che sẽ lấy đi đúng tín hiệu
  này, nên MRR giảm theo mức che. Nếu `pairs` không có cột `arxiv_id_match` thì ghi `status: skipped`.
- `data_summary` đếm bài và entry có nhãn theo partition và pool, để biết mẫu đánh giá lớn cỡ nào.
- Khi có metadata, `by_difficulty` tách `easy`, `hard`, `unspecified` của manual và `auto`. Entry manual thiếu độ khó vẫn nằm trong `unspecified`; tổng số entry của ba nhóm manual bằng Q manual, không tự gán nhãn dễ/khó.

## 4. Thí nghiệm che và kiểm tra che có tác dụng

M3 Q&A STT 7 xác định đây là thí nghiệm bổ sung. Model và dự đoán chính thức vẫn được chọn từ bảng pairs không mask; không thay kết quả chính bằng kết quả che ID.

Với mỗi mức che có trong `masked_pairs`, **cả LR và LightGBM** được chọn bằng CV trên train (cùng lưới như trên) và chấm test một lần;
kết quả nằm ở `mask.levels["<mức>"].logistic_regression` và `.lightgbm_ranker`. Việc che áp dụng cho cả train lẫn đánh giá
vì model fit và dự đoán trên cùng bảng đã che. Mỗi bảng che phải chứa cùng tập khóa entry–reference với bảng gốc.

Ranker mặc định loại mọi cột `auto_*` và báo lỗi nếu người gọi chọn tường minh một cột có tiền tố này.
Đây là các cột chẩn đoán luật gán nhãn. Ví dụ, `auto_id_conflict` so sánh ứng viên với ID trích từ entry
trước khi che, nên có thể tiết lộ ứng viên đúng ngay cả khi `arxiv_id_match` đã toàn null.
Ở từng mức che, `mask.levels["<mức>"].features_used` liệt kê các đặc trưng từng model đã dùng.
Thí nghiệm báo lỗi nếu bất kỳ danh sách nào chứa cột `auto_*`.

Để chắc là che thật sự làm đặc trưng biến mất, mỗi mức ghi:

- `id_columns`: các cột nhóm id có trong bảng pairs đã che; `id_columns_used_by_logistic_regression`: cột nhóm id mà LR còn dùng
  (cột toàn null bị bỏ nên mức 100% sẽ rỗng).
- `id_feature_nonnull_rate` cho cả `train`, `valid` và `test`: `rows_with_nonnull_id` (tử số: số dòng pairs có ít nhất một cột nhóm id
  khác null; NaN coi là null), `rows` (mẫu số: tổng số dòng pairs của các bài thuộc partition đó) và `rate` = tử số / mẫu số.
- **Ở mức 1.0, nếu tỉ lệ khác 0 thì `run_experiments` ném `ValueError` kèm tên cột** (che 100% mà vẫn còn giá trị nghĩa là che
  không có tác dụng).
- `mask.warnings`: chỉ có cảnh báo khi `pairs` không có cột nhóm id nào (khi đó che không tác động lên đặc trưng nào).

**Giới hạn:** `arxiv_id_match` (TV1) trích arXiv ID từ url, DOI dạng 10.48550 và journal. Với `MaskConfig` mặc định, entry bị che
mất toàn bộ tín hiệu arXiv ID (`arxiv_id_match = null`, không phân biệt được với entry vốn không có ID). Vì vậy thí nghiệm đo MRR
khi model chỉ còn tiêu đề, tác giả, năm. DOI của tạp chí không dùng được vì references không có DOI.

Hai tỉ lệ ở `candidate_distribution` cho biết tín hiệu này có mặt nhiều đến đâu, nên nên đọc cùng kết quả che (mục 3).


## 5. Đọc `experiments.json` và `metrics.json`

Một thí nghiệm có dạng:

```
model, features, features_dropped_all_null, train_counts,
hyperparameters,                     # siêu tham số đã chọn
selection: {rule, grid: [{params, cv_mrr_at_5, entries}], cv, cv_mrr_at_5, chosen_index},
valid: {mrr_at_5, evaluated_entries, per_paper, ci95, ci95_entry, ...},
test:  {mrr_at_5, entries, ci95: {low, high, n_boot, level},
        manual: {mrr_at_5, entries, ci95}, auto: {...},
        by_member: {<member_id>: {mrr_at_5, entries, ci95}}}
```

- `metadata`: seed, `commit` (`git rev-parse HEAD`; `null` nếu không có git, ví dụ khi giải nén zip lên Colab), phiên bản
  thư viện, `n_bootstrap`, `run_at` (thời điểm chạy, phần duy nhất không tất định).
- Một khối MRR/CI có `entries` nhỏ (ví dụ 1–2 entry cho một thành viên) thì CI suy biến hoặc rất rộng; đọc `entries` trước khi
  đọc MRR. `mrr_at_5 = null` nghĩa là không có entry nào trong nhóm đó.
- `metrics.json` (do `run_tv3`) là bản tóm tắt cho **model được dùng để sinh `predictions.parquet`**: `selected_model`
  (tên, lý do, CV-MRR của cả hai model), `hyperparameters`, `features_used` / `features_dropped_all_null`, `valid`, `test`
  (chung/manual/auto kèm CI), số dòng predictions, các bài có trong `queries` nhưng không có trong `splits` (bị bỏ), commit,
  phiên bản thư viện. Không có timestamp, nên cùng đầu vào cho cùng nội dung.
- **Chọn model để sinh predictions**: LR hay LightGBM theo CV-MRR; chỉ khi LightGBM **cao hơn hẳn** mới chọn nó, hòa thì chọn LR
  vì đơn giản hơn. `run_tv3` fit lại model đã chọn, rồi kiểm tra MRR test tính lại từ `predictions.parquet` đúng bằng số trong
  `experiments.json` (lệch thì dừng với `RuntimeError`).
- Cùng đầu vào, cùng seed, cùng phiên bản thư viện thì `predictions.parquet` giống hệt từng byte (có test).

## 6. Ví dụ đầu ra (dữ liệu tổng hợp, chỉ minh họa)

Chạy CLI trên dữ liệu tổng hợp của test (24 bài; 13 entry test có nhãn), kèm 4 mức che giả lập:

```
Model: lightgbm_ranker (CV-MRR: lightgbm_ranker 0.8958 > logistic_regression 0.8750)
MRR@5 test = 0.8269 trên 13 entry (CI95 0.6923–0.9615)
```

Các con số này do dữ liệu giả lập do chính test sinh ra, **không có ý nghĩa khoa học**; không dùng chúng trong báo cáo.

## 7. Lưu ý khi phân tích kết quả thật

1. **Baseline tiêu đề có thể ≈ 1.0.** Entry BibTeX thường có sẵn tiêu đề (và url/ID/DOI) khớp reference, nên xếp theo
   `title_similarity` đã gần đúng hết (hai tỉ lệ tín hiệu arXiv ID ở mục 3 cho biết mức độ). Khi đó model không thể hiện lợi thế rõ trên MRR chung, và hai phân tích quan trọng hơn là
   **thí nghiệm che** (model còn đúng khi mất tín hiệu arXiv ID?) và **ablation** (đặc trưng nào thực sự cần?). Luôn so với `random_baseline`.
2. **Kích thước test cần lấy từ lượt chạy thật.** Với ít paper hoặc ít entry, phương sai có thể lớn và CI rộng. Ưu tiên CI theo paper vì
   các entry trong cùng một bài tương quan nhau. Chênh lệch giữa các model
   nhỏ hơn bề rộng CI thì không nên diễn giải là khác biệt thật.
3. **MRR trên bài gán tay đáng tin hơn bài tự động.** Luật gán nhãn tự động dùng đặc trưng tương tự đặc trưng của model, nên
   MRR trên nhãn tự động có thể cao do tính vòng tròn. Báo cáo ưu tiên `test.manual`; `test.auto` chỉ để tham khảo. Mỗi nhóm cũng có ít
   entry hơn tổng.
4. **Thí nghiệm che đo MRR khi model chỉ còn tiêu đề, tác giả, năm.** Entry bị che có `arxiv_id_match = null`, không phân biệt
   được với entry vốn không có ID; DOI của tạp chí không dùng được vì references không có DOI (mục 4). MRR giảm khi che càng nhiều
   là do mất tín hiệu arXiv ID (xem `entries_with_extracted_arxiv_id_rate`), không phải do mất url/DOI riêng lẻ.
5. **Hòa điểm.** Khi nhiều ứng viên cùng điểm, `ref_arxiv_id` nhỏ hơn đứng trước. Điều này có thể làm MRR hơi cao hoặc thấp một cách
   hệ thống nếu đặc trưng không phân biệt được các ứng viên; `candidate_distribution` và `random_baseline` giúp nhìn ra.
6. **Ablation giữ nguyên `C`** đã chọn cho mô hình đầy đủ và không tune lại; chênh lệch nhỏ có thể do chưa tune.
7. Chưa có kết quả nào trên dữ liệu thật tại thời điểm viết tài liệu này; mọi nhận định ở mục này là hướng dẫn đọc, không phải kết luận.

## 8. Kiểm thử

```bash
python -m pytest m3/tests -q
python -I m3/src/contracts.py
```

Test của TV3: `test_evaluate.py` (T3-1, T3-2, đối chiếu tuyệt đối với `contracts.evaluate_mrr_at_5`), `test_model.py`
(T3-3, T3-4, T3-5, T3-7), `test_offline.py` (T3-6), `test_experiments.py` (T3-8, che), `test_integration_tv3.py`
(fixture → 0.75), `test_run_tv3.py` (end-to-end, chặn socket).

### Kiểm tra khi chọn model và xuất dữ liệu

Thư mục kết quả phải mới. CV chỉ dùng paper train và phân các paper có cả cặp dương lẫn cặp âm vào các fold. Trước khi dò siêu tham số, chương trình kiểm tra mỗi tập huấn luyện có đủ hai lớp. Nếu có dưới hai paper train cung cấp cả hai lớp, chương trình dừng và báo số lượng. Xem số cặp mỗi lớp tại `selection.cv.fold_class_counts`. Trường `data_summary.publication_coverage_by_partition_and_pool` và các khối valid/test cho biết số paper có hoặc thiếu nhãn và số entry trong Q. Pool auto rỗng có MRR bằng null.

Bộ kiểm tra bản xuất đọc các cột cần thiết theo batch tối đa 8192 dòng và lập chỉ mục element bằng SQLite tạm. Các khóa BibTeX, reference và prediction vẫn nằm trong RAM. CLI điền thành viên và giới hạn dải ID vào dataset card từ assignments. Nhóm cần xác minh giấy phép trước khi công bố.

CV chọn theo macro-MRR trên các paper manual trong train theo mục 2, đồng thời ghi micro-MRR, macro-MRR của cả hai pool và chỉ số các cấu hình hòa điểm. Mỗi fold tái sử dụng các dòng train đã chuẩn bị trong cùng lượt dò siêu tham số. Các bảng mask được nạp từng mức một. Thí nghiệm bỏ đặc trưng tiêu đề chỉ xét các nhóm hiện diện trong `title_base`, `title_fuzzy` và `title_relative`.

Official export additionally requires `snapshot_verified_against_tv2=true`, the original M2 checksum-manifest digest and checksums for all three M2 tables, and a model `manifest.json` from `run_tv3` linked to the completed labeling via `prepare_model_input`. The model manifest records input table/shard hashes before/after running, including both publication registries, and output hashes (predictions, metrics, experiments and handoff). Old standalone model runs without prepared provenance or verified registries cannot be published as final; use preview or rerun from verified inputs. If the M2 snapshot provenance itself is missing, rerun pairing and all dependent stages. Preview does not establish provenance.

Export verifies `prepared_input_manifest_sha256` against the exact embedded UTF-8 manifest text and compares its parsed object with `prepared_input`. For model runs produced by the old official writer, the original sorted/indented JSON is reconstructed with LF or CRLF and must match the recorded hash. Missing/mismatched hashes fail closed. Export manifest records the verified prepared-input digest.
