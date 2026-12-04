# Introduction to Data Science Project

## Overview

This project implements a data processing pipeline for scientific papers from arXiv.

The project consists of three milestones:

1. **Data Crawling:** Collect paper metadata, LaTeX source files, and reference metadata.
2. **Parsing:** Parse LaTeX documents, extract BibTeX entries, and remove duplicates.
3. **Matching:** Match BibTeX entries with reference metadata using machine learning.

## Jupyter Book report source

The report source submitted together with the pipeline is in [`jupyter-book/`](jupyter-book/SOURCE_SNAPSHOT.md): MyST Markdown chapters with executable code cells, build configuration, Python helpers and report export/validation scripts for M1–M3. The published book remains at <https://rabbitvn66.github.io/intro2DS-book/>; the separate [build repository](https://github.com/rabbitvn66/intro2DS-book/tree/a003f8494fcd293d850ba6365cef98a408fb1b9c) retains the report data inputs.

## Milestone 1 — Data Crawling

The crawler supports:

- Discovering papers and their versions
- Downloading LaTeX sources
- Keeping the M1 `.tex`/`.bib` corpus in `m1_source/` with the Q&A allowance for
  BBL recovery, retaining original text assets in `original_assets/`, and deriving
  M2 parser inputs in `source/`. [Source layout and rationale](m1/docs/SOURCE_RECOVERY.md#source-layout-and-retention-decision)
- Collecting references from Semantic Scholar
- Recording errors and performance metrics

## Project Structure

- `m1/src/main.py`: Pipeline orchestration (`python -m m1.src.main` from the repository root)
- `m1/src/config.py`: Load and validate the run config
- `m1/src/schema.py`: Manifest fields and path/ID validation
- `m1/src/metrics.py`: Performance monitoring (`metrics_events.jsonl`, `ResourceMonitor`)
- `m1/src/alternative_methods/`: Paper metadata and version discovery
  - `arxiv_api.py`: Baseline discovery through the arXiv API
  - `oai_pmh.py`: D1 discovery through arXiv OAI-PMH
  - `kaggle.py`: Discovery from the Kaggle arXiv metadata snapshot
- `m1/src/downloader/`: Source downloading
  - `http.py`: Download LaTeX sources, one request per version
- `m1/src/stages/`: Pipeline stages after download
  - `extract.py`: Source extraction
  - `references.py`: Reference metadata collection
  - `storage.py`: Data storage
  - `validation.py`: Data validation (used by storage)
- `m1/src/utils/`: Shared helpers
  - `common.py`: Status constants, paper IDs, JSON I/O, run event log, stopwatch
  - `http.py`: HTTP helpers (throttling, retries)
  - `errors.py`: Error codes
- `m1/src/tools/`: Standalone scripts for benchmark, recovery and source audits
- `m1/configs/`: Run configs (`*.yaml`) and ID lists (`*.txt`)
- `m1/tests/`, `m2/tests/`: Offline unit tests
- `m1/docs/`, `m2/docs/`: Design and execution notes

## Repository layout

Code is split by milestone: `m1/src` (crawler) and `m2/src` (parser), each with its own `tests/`
and `docs/`. A single `requirements.txt` at the repository root covers both. All commands are run
from the repository root, e.g. `python -m m1.src.main` and `python -B -m m2.src.parsing.cli`.

## Installation

Tested with Python 3.12; source preservation uses Python 3.11+ APIs.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Configuration

All settings of a run are read from `m1/configs/baseline.yaml` by default.
Config-internal relative paths resolve against `m1/`.

- `user_agent`: put a real contact email in it (arXiv asks for a descriptive User-Agent).
- `ids_file`: text file with one base arXiv id per line (no `vN` suffix; blank lines and `#` lines are ignored).
  - `m1/configs/ids.txt`: small test set (first 20 ids of the assigned range).
  - `m1/configs/team/ids_<member_id>.txt`: the full assigned range for that member.
- `run_id`: `B_{timestamp}` starts a new run each time. Set a fixed value such as `B_run01` to resume an interrupted run: versions already `ok` are skipped and failed ones are retried.
- `arxiv_delay_seconds`: pause between arXiv requests (keep at 3 or more).
- `s2_max_retries`, `s2_backoff_base_seconds` (optional): retry budget for Semantic Scholar only. If unset, the shared `max_retries` and `backoff_base_seconds` apply.
- `S2_API_KEY` (environment variable, not in the config): gives a steady 1 request/second instead of the shared pool. Never commit it.
- `preserve_source_assets`: true by default; retain original text assets, derive parser inputs and audit filtering. Completed legacy caches require a new run or explicit recovery to receive this policy.
- `m1/configs/baseline_pilot.yaml`: baseline B on the stratified 40-ID pilot.

## Usage

```bash
python -m m1.src.main
python -m m1.src.main m1/configs/team/preserve_24120027.yaml
```

## Pipeline and module contract

`m1.src.main` baseline processes one paper at a time: discovery -> download (every version) -> extract/preserve/convert -> references -> storage.
Each paper ends with one `paper` event (status, total seconds). One failing paper never stops the run.

| Module | Function | Called as |
|---|---|---|
| `m1/src/stages/extract.py` | `extract_paper` | called from `make_extract_hook` in `m1/src/main.py`; one measured `extract` operation per version |
| `m1/src/stages/references.py` | `crawl_references` | called from `make_references_hook`; writes `<run_dir>/papers/<paper_key>/references.json` |
| `m1/src/stages/storage.py` | `store_paper` | called from `make_storage_hook`; validates the paper and writes `validation.json` |
| `m1/src/metrics.py` | `ResourceMonitor` | used by the driver to sample RAM and disk; its logs go to `metrics_events.jsonl` |

Rules for hooks: idempotent (skip work already done on resume), log with `logger.log(stage, status, arxiv_id=..., ...)`,
raise on unexpected errors (the driver logs them and continues), read inputs from `<run_dir>/papers/<paper_key>/`.
All three stages (`extract`, `references`, `storage`) are wired in `m1/src/main.py` and timed with `metrics.measure_stage`; their timings go to `metrics_events.jsonl`.

`run.json` records `started_at`, `finished_at`, `run_status` (`running`, `completed`, `interrupted`, `crashed`),
`cache_mode` (`cold` for a new run, `warm` when resuming), `input_ids` and the environment.

## Milestone 2 — Integrated parser

M2 modules live in `m2/src/parsing`; run commands from the repository root.
See [M2 integration and execution](m2/docs/INTEGRATION.md) for setup, CLI arguments,
output schemas, QA, tests and current limitations. No crawling or S2 requests occur in M2.

```powershell
python -B -m pytest m2/tests -q -p no:cacheprovider
python -B -m m2.src.parsing.cli --help
```

Fresh M1 crawls preserve original text assets and derive `.bib`/`.tex` inputs
for M2, with a per-version filtering/conversion audit. See
[source preservation and retry](m1/docs/SOURCE_RECOVERY.md) for fresh member
configs and selective offline recovery. Existing corpora are not overwritten.

## Milestone 3 — Matching

M3 xếp hạng references của mỗi paper cho từng entry BibTeX, đánh giá MRR@5 và xuất dataset theo thành viên. Dùng Python >= 3.11 (do `hashlib.file_digest`), khuyến nghị Python 3.12. Cài môi trường bằng `python -m pip install -r m3/src/requirements.txt`. Cài thêm `python -m pip install -r m3/src/requirements-extra.txt` để kiểm thử streaming Hugging Face, tải dataset lên Hub hoặc làm poster. Mã xử lý và CLI trong `m3/src/`, công cụ phân tích trong `m3/src/tools/`, cấu hình đường dẫn và thành viên trong `m3/configs/`, kiểm thử trong `m3/tests/`. Xem [đặc trưng](m3/docs/FEATURES.md), [gán nhãn](m3/docs/LABELS.md) và [thí nghiệm](m3/docs/EXPERIMENTS.md).

### Thứ tự chạy

M3 không có một CLI điều phối cả 7 stage: catalog dùng `inputs.prepare_catalog`, pairing dùng `m3.src.pairing`, packet/labels/splits dùng `m3.src.labeling`, train/predict/evaluate dùng `m3.src.run_tv3`, export dùng `m3.src.pipeline --stage export` (stage duy nhất của module này). Feature analysis nằm trong `m3.src.tools.feature_analysis`.

1. Tạo catalog cho toàn bộ ID được giao từ M1 và BibTeX M2. Ví dụ gọi API Python:

   ```python
   from pathlib import Path
   from m3.src.inputs import prepare_catalog

   prepare_catalog(m1_runs=["/data/m1/run"], consolidation_plan=None,
                   bibtex_path="/data/m2/bibtex.parquet",
                   publication_ids=Path("/data/assigned.txt").read_text().split(),
                   output_dir="/data/catalog")
   ```

2. Dựng pairs cho các ID matching từ snapshot M2 đã chốt. Bản chạy chính thức cần checksum do TV2 bàn giao cho cả `bibtex`, `elements` và `hierarchy`. File `m2-checksums.json` chứa mapping tên bảng → tên file/shard tương đối → SHA-256; cũng có thể truyền báo cáo benchmark M2 có `output.files`. Giữ nguyên file checksum gốc để truy vết nguồn xác minh.

   ```bash
   python -m m3.src.pairing --catalog-dir /data/catalog --bibtex-path /data/m2/bibtex.parquet --m2-dir /data/m2 --expected-m2-checksums /data/tv2/m2-checksums.json --ids-file /data/matching.txt --output-dir /data/pairing
   ```

   Pairing đối chiếu ba bảng với checksum bàn giao trước khi tính features và kiểm tra lại khi kết thúc. Manifest lưu cả checksum các bảng và checksum file bàn giao. Các tùy chọn cũ chỉ xác minh BibTeX vẫn dùng được cho bản provisional, nhưng không đủ điều kiện `snapshot_verified_against_tv2=true` để xuất chính thức. Không lấy checksum của dữ liệu đang có ở bước export để bổ sung ngược vào manifest cũ.

   Luôn mở `pairing_report.csv` và lọc cột `reason` bắt đầu bằng `error:` trước khi sang bước labeling. CLI trả mã 1 nếu có bất kỳ paper nào bị lỗi xử lý, in tổng số paper lỗi và tối đa 5 thông báo đầu tiên; các file đầu ra được giữ để chẩn đoán, không dùng làm đầu vào labeling cho đến khi xử lý lỗi.

3. Lập packet, rà các entry, rồi nhập CSV đã rà. Dùng cùng snapshot BibTeX qua các bước. Thư mục đầu vào labeling tập hợp queries, crawl_status, pairs, assignments và hai sổ đăng ký manual/auto. Phải giữ manifest nguyên gốc của pairing không mask (`mask_fraction=0`) và cột `auto_id_match`; checksum phải khớp file pairs. Chỉ dùng `--allow-no-manifest` khi chấp nhận nguồn chưa xác minh; không bỏ qua manifest sai hoặc cột thiếu. Mặc định `--min-auto-eval-labels 10` yêu cầu auto valid/test có ít nhất 10 nhãn match mỗi paper (ngưỡng chất lượng do nhóm chọn, không phải quota mới của đề); nếu thiếu paper đạt ngưỡng, `match_rate` báo lỗi ngay khi chọn, còn với random/sổ đăng ký, lỗi ở bước chia tập cho ra `complete=false` và không xuất splits.

   ```bash
   python -m m3.src.labeling packet --bibtex /data/m2/bibtex.parquet --references /data/catalog/references.parquet --ids-file /data/manual.txt --output-dir /data/packet
   python -m m3.src.labeling run --input-dir /data/label-input --pairing-manifest /data/pairing/manifest.json --bibtex /data/m2/bibtex.parquet --manual-csv /data/reviewed.csv --output-dir /data/label-run
   ```

   `--bibtex` là bắt buộc cho `labeling run`, kể cả lượt chẩn đoán dùng override manifest. Lệnh kiểm tra fingerprint của các dòng manual đã điền nhãn và checksum của snapshot thực sự được truyền vào. Manifest ghi `bibtex_snapshot_verified` và `manual_fingerprints_verified`; export chính thức yêu cầu cả hai bằng true. Hàm import mức thấp có chế độ legacy tường minh cho CSV không có fingerprint, được mô tả trong [LABELS.md](m3/docs/LABELS.md), nhưng chế độ đó không tạo lượt labeling đã xác minh.

   Luật hiện tại là `auto_rule_v8`: chỉ dùng năm arXiv dự phòng khi ngày reference thiếu/không đọc được, giữ ngày S2 hợp lệ theo Q&A M1. Manifest pairing/labeling khai báo luật cũ bị từ chối. Chạy lại `m3.src.pairing` rồi `m3.src.labeling run` trước khi dựng đầu vào model. Labeling kiểm tra đủ ứng viên và query của paper được chọn theo catalog độc lập, tránh nhận match giả do thiếu dòng pairs.

4. Dựng thư mục đầu vào model mới từ lượt labeling hoàn tất. Công cụ yêu cầu manifest labeling có `complete=true`, kiểm tra SHA-256 của pairs, queries, labels, splits và hai registry manual/auto, rồi lọc pairs và queries theo paper trong splits. `label_meta.csv` được sao chép/xác minh khi có trong manifest và model tự nạp; không cần chỉ CSV bên ngoài. Huấn luyện và xuất với cấu hình đường dẫn của nhóm.

   ```bash
   python -m m3.src.tools.prepare_model_input --labeling-dir /data/label-run --pairs-path /data/pairing/pairs.parquet --queries-path /data/catalog/queries.parquet --output-dir /data/model-input
   python -m m3.src.run_tv3 --input /data/model-input --output /data/model-run --seed 2026
   python -m m3.src.pipeline --stage export --member 24120058 --run-id final-r1 --config m3/configs/members.yaml --labeling-dir /data/label-run --model-dir /data/model-run
   ```

   Nếu trong splits có paper có query nhưng không có dòng pairs nào (0 ứng viên), `run_tv3` cần thêm bản `references.parquet` nguyên gốc của catalog (cùng snapshot) trong thư mục đầu vào để kiểm tra ma trận ứng viên. Lượt chạy hoàn chỉnh thường không gặp, vì quota đã loại paper manual không đủ cặp và paper auto phải có ứng viên.

### Đối chiếu đề và Q&A đã xác minh

Đã đối chiếu đề M3 và bản CSV `[IntroDS] QA Replies - 2627-1 - Milestone 3.csv` có **STT 1–11** (checksum và phiên bản file tại [bảng đối chiếu](m3/docs/REQUIREMENTS.md)). Phải phân biệt phản hồi của thầy với các lựa chọn triển khai riêng của nhóm.

- **M3 Q&A STT 1 và 4.1.** Ít nhất 5 publication manual cho mỗi thành viên; quota 20 nhãn mỗi paper trong đề được tính trên các cặp entry–reference match được.
- **M3 Q&A STT 4.1–2.** Thầy xác nhận entry không có reference tương ứng không phải sample hợp lệ trong Q. Pipeline giữ nhãn positive-only; đây là làm theo phản hồi đã đọc, dù bản đề mô tả cả all-negative rows. Paper đã dùng cho manual không được chuyển sang auto.
- **M3 Q&A STT 4.3–4.** Chia tập chung toàn nhóm; tỷ lệ auto tính theo publication ngoài pool manual. Nhóm giữ cách chia mỗi thành viên góp một paper mỗi pool vào valid và test, và dùng ngưỡng auto valid/test 10 match như một kiểm soát chất lượng riêng.
- **Đề và M3 Q&A STT 8.1.** Cả `all_entries` và `labeled_only` đều được chấp nhận. **Nhóm chọn** final export `all_entries`: mỗi entry của paper thuộc splits có một dòng, entry chưa có nhãn có ground truth null và không thuộc Q; `labeled_only` hiện chỉ hỗ trợ cho preview.
- **M3 Q&A STT 2, 5, 6.** Dùng pipeline chung, trích dữ liệu theo ID range để mỗi thành viên host và nộp link riêng; được cập nhật nội dung tới hạn poster. Xác minh hạn cụ thể trên Moodle, không suy ra ngày nộp từ ngày chạy code.
- **M3 Q&A STT 7.** Thí nghiệm che ID là kết quả phụ; kết quả chính vẫn từ pairs không mask.
- **M3 Q&A STT 8.2.** Thầy không đặt số cặp match tối thiểu cho mỗi paper auto; `min_auto_eval_labels=10` là ngưỡng chất lượng do nhóm tự chọn cho valid/test.
- **M3 Q&A STT 9.** Chia split trên pool chung, rồi xuất predictions theo đúng dải ID của mỗi thành viên với partition đã thống nhất.
- **M3 Q&A STT 3, 4.7 và 10.** Nhóm được tự chọn phương pháp và định dạng nhãn trung gian; M3 không cần report/Jupyter Book riêng, nhưng cần giải thích feature, phân tích và kết quả trong README, chọn điểm nổi bật cho poster.
- **M3 Q&A STT 11.** Cho phép thí nghiệm ứng viên mở rộng ngoài arXiv là thí nghiệm chính ngang với arXiv-only; ID Semantic Scholar có thể xuất trong predictions nếu giải thích trong Dataset Card, còn bảng references cuối vẫn chỉ giữ arXiv ID. **Code hiện tại chỉ triển khai arXiv-only** và checker không chấp nhận ID S2 trong predictions; muốn dùng lựa chọn mở rộng phải phát triển/thẩm định riêng.

### Nguồn gốc nhãn và trạng thái kết quả

Repo chỉ lưu source, không kèm corpus M1/M2, CSV manual đã rà hoặc artifact của một lượt thực nghiệm thật đã xác minh. Vì vậy tài liệu này chưa công bố danh tính người rà, tỷ lệ easy/hard hay MRR trên corpus chính thức. Kiểm thử dùng dữ liệu tổng hợp chỉ xác nhận hành vi của code.

Thông tin cần đối chiếu khi chốt báo cáo:

| Nội dung | Bằng chứng của đúng lượt chạy |
|---|---|
| Publication thuộc manual/auto và chủ dải ID | `manual_publications.parquet`, `auto_publications.parquet` của lượt labeling; đối chiếu `assignments.parquet` |
| Nhãn được xác nhận | CSV manual đã rà, `labels.parquet`, `label_meta.csv` và checksum trong manifest labeling |
| Công cụ/agent hỗ trợ và phạm vi hỗ trợ | `assisted_by` và `reason` trong CSV manual/`label_meta.csv`; trường trống có nghĩa là chưa ghi nhận |
| Người kiểm duyệt cuối | Biên bản rà hoặc xác nhận của người rà; `member_id` chỉ là chủ nhãn, không tự chứng minh ai đã kiểm duyệt |
| Tiêu chí và phân bố easy/hard | Quy ước của đợt rà, `difficulty` cùng `reason`; code chỉ chấp nhận `easy`, `hard` hoặc để trống, không tự suy ra độ khó |
| Bằng chứng đối chiếu arXiv | `evidence_url` cùng `reason`, ghi rõ tiêu đề, tác giả, năm hoặc ID đã đối chiếu |
| Quota, coverage, số paper và số entry | `quota_report.json`, `coverage_by_paper.csv` của labeling và `data_summary` trong `experiments.json` |
| Model, MRR@5 và độ bất định | `metrics.json`, `experiments.json`, `predictions.parquet` và manifest model; metadata độ khó được sao chép/xác minh từ labeling và tự nạp khi chạy model |

Hoàn thiện README, [FEATURES.md](m3/docs/FEATURES.md) và poster bằng các artifact trên sau khi chạy lại trên corpus đã chốt. Ghi kèm commit, run ID, seed, checksum manifest và phạm vi train/valid/test của từng số liệu. Không chuyển số liệu minh họa trong test thành kết quả thực nghiệm của nhóm.

### Hạn chế

Luật `auto_rule_v8` dùng tín hiệu giống model nên MRR trên nhãn auto có tính vòng tròn. Chọn theo match_rate và yêu cầu tối thiểu 10 nhãn ở valid/test còn gây thiên lệch về paper dễ; không coi MRR auto là độ chính xác độc lập. Ưu tiên báo `test.manual`. Các entry trong cùng paper có thể tương quan; đọc CI bootstrap theo paper cùng `papers_total`, `papers_with_labels` và `evaluated_entries` của từng pool. Chưa có số lượng thực tế được xác minh cho corpus chính thức trong repo này.

Khi dùng `match_rate`, dựng pairs cho toàn bộ dải ID được giao với `--mask-fraction 0`. Đặt `pairing_report.csv` cạnh manifest gốc. Labeling kiểm tra checksum của báo cáo, chọn paper dựa trên `rule_matched_entries` rồi chỉ nạp pairs của các paper đã chọn. Thứ tự ưu tiên là đạt ngưỡng valid/test, cận dưới Wilson của tỷ lệ match, số match giảm dần, rồi ID tăng dần.

**Provenance khi export chính thức:** Labeling lưu hai registry manual/auto cùng checksum đầu ra. `prepare_model_input` sao chép registry, labels và splits đã xác minh, lọc pairs/queries theo split, rồi ghi manifest liên kết với labeling. `run_tv3` kiểm tra checksum của cả sáu bảng đầu vào, băm lại trước khi publish và ghi checksum predictions, metrics, experiments và handoff. Phân loại publication trong coverage, `per_paper`, MRR manual/auto và CV lấy từ registry; publication manual không có nhãn vẫn là manual với 0 entry đánh giá. Publication thiếu registry hoặc thuộc cả hai pool làm chương trình dừng.

Export cuối yêu cầu `snapshot_verified_against_tv2=true`, checksum của cả ba bảng M2 và nguồn checksum bàn giao, papers/references đúng snapshot pairing, cùng chuỗi manifest labeling → chuẩn bị đầu vào → model. `elements` và `hierarchy` được đọc qua cùng bước kiểm tra checksum như `bibtex`. Bước này bảo vệ tính nhất quán của dataset công bố, không khẳng định mọi thay đổi hierarchy đều làm thay đổi dự đoán. Manifest chuẩn bị đầu vào được kiểm tra theo chính nội dung UTF-8 đã ghi; model manifest đời cũ chỉ được đọc khi SHA-256 khớp serialization LF/CRLF của writer gốc và đủ bằng chứng cần thiết.

Assignment dùng trích dữ liệu theo thành viên phải khớp checksum toàn bảng từ labeling. Metadata easy/hard, nếu model dùng, phải có chuỗi checksum từ labeling qua model input; manual chưa ghi độ khó được báo `unspecified`. Khi sinh mask, dữ liệu BibTeX/catalog gốc cũng phải khớp snapshot trước và sau xử lý, kể cả thay đổi không làm đổi feature.

Final checker kiểm tra schema/nullability và hierarchy theo từng `(arxiv_id, version)`. Mỗi node không phải root phải có đúng một `parent_id` phân biệt trong phiên bản đó; nhiều parent trong cùng phiên bản là lỗi. Deduplication cho phép cùng `element_id` được dùng lại ở các phiên bản khác nhau và gắn với parent khác nhau giữa các phiên bản. Quy tắc này theo cấu trúc cây và ví dụ lưu hierarchy qua các phiên bản trong [đề M2](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/parsing/). Cả [validator M2](m2/src/parsing/validation.py) và final checker M3 đều chặn `multi_parent` trong cùng phiên bản; M2 cũng chặn cạnh trùng `duplicate_edge`. Xem [đối chiếu yêu cầu](m3/docs/REQUIREMENTS.md).

Các ID arXiv trong dataset phải là base ID theo bộ kiểm tra cú pháp chung của M1, gồm cả dạng hiện đại và legacy, dùng chữ số ASCII và tháng `01`–`12`. Checker từ chối URL, tiền tố `arXiv:`, hậu tố version và khoảng trắng; việc chuẩn hóa diễn ra ở đầu vào. Kiểm tra này chạy offline, không chứng minh publication tồn tại. `ref_arxiv_id` có thể trỏ ra ngoài tập `papers` được xuất; prediction vẫn phải thuộc references của chính bài trích dẫn. Xem [phạm vi kiểm tra ID](m3/docs/EXPERIMENTS.md#kiểm-tra-độc-lập-dataset-đã-xuất).

Khi kiểm tra độc lập dataset đã xuất, gọi `check_dataset(..., splits=...)` với bảng splits gốc đã xác minh. Checker lấy các entry cần dự đoán từ BibTeX và splits trong phạm vi `publication_ids`. Mỗi paper thuộc splits trong phạm vi này phải có ít nhất một entry BibTeX, nên mất toàn bộ predictions hoặc mất đồng thời toàn bộ BibTeX và predictions của paper đều bị phát hiện. Paper được giao nhưng không thuộc splits không bị áp điều kiện này. Kiểm tra chính thức thiếu splits trả `ok=false`; preview có thể không truyền splits. Xem [ví dụ kiểm tra độc lập](m3/docs/EXPERIMENTS.md#kiểm-tra-độc-lập-dataset-đã-xuất).

`--preview` là đường xuất kiểm tra không xác nhận provenance. Nếu snapshot cũ thiếu checksum M2, phải xác minh lại nguồn với TV2, tạo lượt pairing mới rồi chạy lại labeling, chuẩn bị đầu vào và model. `--pairing-manifest` chỉ khôi phục thông tin từ manifest gốc có checksum đã liên kết với lượt labeling; không thể biến một manifest cũ thiếu bằng chứng thành snapshot đã xác minh.

### Tạo lại artifact sau khi sửa deduplication

Catalog và feature engineering dùng chung cách hợp nhất reference theo từng field cho cùng `(arxiv_id, ref_arxiv_id)`. Field chỉ xuất hiện ở một bản ghi được giữ lại. Khi các giá trị khác nhau, ưu tiên bản ghi nguồn ban đầu có nhiều field có giá trị hơn, rồi dùng thứ tự JSON chuẩn hóa để phá hòa; thứ tự đọc không quyết định kết quả. Schema hiện không ghi nguồn có thẩm quyền khác nhau, nên đây là quy tắc tất định để vận hành, không phải xác nhận giá trị được chọn là đúng. Warning ghi field, toàn bộ giá trị khác nhau, giá trị được chọn và quy tắc ưu tiên để người rà kiểm tra. Danh sách tác giả được giữ nguyên từng danh sách, không nối các danh sách xung đột.

Sau thay đổi này, tạo catalog mới từ nguồn M1 đã xác minh, rồi tạo lại pairs gốc và các mức mask. Đối chiếu lại CSV manual với snapshot BibTeX/reference mới, chạy lại labeling để tái tạo nhãn auto và splits, tiếp theo là chuẩn bị đầu vào, training/evaluation và export. Không ghép feature mới với artifact model hoặc kết quả đánh giá cũ.
