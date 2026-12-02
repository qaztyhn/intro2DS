# Introduction to Data Science Project

## Overview

This project implements a data processing pipeline for scientific papers from arXiv.

The project consists of three milestones:

1. **Data Crawling:** Collect paper metadata, LaTeX source files, and reference metadata.
2. **Parsing:** Parse LaTeX documents, extract BibTeX entries, and remove duplicates.
3. **Matching:** Match BibTeX entries with reference metadata using machine learning.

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

2. Dựng pairs cho các ID matching. Biến `BIBTEX_SHA256` trong ví dụ là checksum đã xác minh của snapshot một file. Với thư mục shard, dùng `--expected-bibtex-checksums` cùng bảng checksum tương ứng.

   ```bash
   python -m m3.src.pairing --catalog-dir /data/catalog --bibtex-path /data/m2/bibtex.parquet --ids-file /data/matching.txt --expected-bibtex-sha256 "$BIBTEX_SHA256" --output-dir /data/pairing
   ```

   Luôn mở `pairing_report.csv` và lọc cột `reason` bắt đầu bằng `error:` trước khi sang bước labeling. CLI trả mã 1 nếu có bất kỳ paper nào bị lỗi xử lý, in tổng số paper lỗi và tối đa 5 thông báo đầu tiên; các file đầu ra được giữ để chẩn đoán, không dùng làm đầu vào labeling cho đến khi xử lý lỗi.

3. Lập packet, rà các entry, rồi nhập CSV đã rà. Dùng cùng snapshot BibTeX qua các bước. Thư mục đầu vào labeling tập hợp queries, crawl_status, pairs, assignments và hai sổ đăng ký manual/auto. Phải giữ manifest nguyên gốc của pairing không mask (`mask_fraction=0`) và cột `auto_id_match`; checksum phải khớp file pairs. Chỉ dùng `--allow-no-manifest` khi chấp nhận nguồn chưa xác minh; không bỏ qua manifest sai hoặc cột thiếu. Mặc định `--min-auto-eval-labels 10` yêu cầu auto valid/test có ít nhất 10 nhãn match mỗi paper (ngưỡng chất lượng do nhóm chọn, không phải quota mới của đề); nếu thiếu paper đạt ngưỡng, `match_rate` báo lỗi ngay khi chọn, còn với random/sổ đăng ký, lỗi ở bước chia tập cho ra `complete=false` và không xuất splits.

   ```bash
   python -m m3.src.labeling packet --bibtex /data/m2/bibtex.parquet --references /data/catalog/references.parquet --ids-file /data/manual.txt --output-dir /data/packet
   python -m m3.src.labeling run --input-dir /data/label-input --pairing-manifest /data/pairing/manifest.json --bibtex /data/m2/bibtex.parquet --manual-csv /data/reviewed.csv --output-dir /data/label-run
   ```

   Sau cập nhật cách đọc năm và ID arXiv (HTML, ar5iv, CoRR), chạy lại `m3.src.pairing` rồi `m3.src.labeling run` để cập nhật pairs và nhãn auto trước khi dựng đầu vào model.

4. Dựng thư mục đầu vào model mới từ lượt labeling hoàn tất. Công cụ yêu cầu manifest labeling có `complete=true`, kiểm tra SHA-256 của bốn bảng rồi lọc pairs và queries theo paper trong splits. Huấn luyện và xuất với cấu hình đường dẫn của nhóm.

   ```bash
   python -m m3.src.tools.prepare_model_input --labeling-dir /data/label-run --pairs-path /data/pairing/pairs.parquet --queries-path /data/catalog/queries.parquet --output-dir /data/model-input
   python -m m3.src.run_tv3 --input /data/model-input --output /data/model-run --label-meta /data/label-run/label_meta.csv --seed 2026
   python -m m3.src.pipeline --stage export --member 24120058 --run-id final-r1 --config m3/configs/members.yaml --labeling-dir /data/label-run --model-dir /data/model-run
   ```

   Nếu trong splits có paper có query nhưng không có dòng pairs nào (0 ứng viên), `run_tv3` cần thêm bản `references.parquet` nguyên gốc của catalog (cùng snapshot) trong thư mục đầu vào để kiểm tra ma trận ứng viên. Lượt chạy hoàn chỉnh thường không gặp, vì quota đã loại paper manual không đủ cặp và paper auto phải có ứng viên.

### Những điểm đề chưa rõ và cách nhóm diễn giải (tham khảo Q&A của thầy)

Q&A là giải đáp cho câu hỏi của các nhóm, dùng để tham khảo chứ không phải yêu cầu bắt buộc bổ sung. Nhóm tham khảo khi đề chưa rõ và ghi rõ những lựa chọn riêng; các căn cứ STT dưới đây là cách nhóm ghi nhận nội dung Q&A, không phải trích dẫn nguyên văn.

- **STT 1.** Đề ghi “at least 5 publications” nhưng không nói rõ tính theo nhóm hay theo thành viên → Nhóm gán tay 5 paper cho mỗi thành viên (code cho phép nhiều hơn) → Tham khảo STT 1.
- **STT 4, câu 1–2.** Đề vừa ghi “Unlabeled entries simply carry no rows”, vừa ghi “an entirely no-valued row” cho entry không có reference đúng → Nhóm chọn không tạo hàng nhãn cho entry không có reference đúng và không đưa entry đó vào |Q| → Tham khảo STT 4, câu 1–2; đây là cách diễn giải của nhóm, không phải cách biểu diễn all-negative row trong đề.
- **STT 4, câu 3.** Đề ghi mỗi tập test/valid gồm “1 publication from the manually labeled set and 1 from the automatically matched set” → Nhóm chọn mỗi thành viên góp một paper mỗi pool vào mỗi tập, rồi gộp thành split chung → Tham khảo STT 4, câu 3.
- **STT 8.** Đề ghi “one row per BibTeX entry” → Nhóm mặc định xuất mọi entry thuộc split (`all_entries`), dù có thể chạy với `labeled_only` để chỉ giữ entry có nhãn → Tham khảo STT 8 về hai phạm vi predictions.
- **STT 2, 5, 9, 6.** Đề yêu cầu công bố dataset trên Hugging Face và nộp link → Nhóm chọn mỗi thành viên một dataset riêng, cột partition lấy từ split chung; nộp link đúng hạn và cập nhật nội dung đến hạn poster → Tham khảo STT 2, 5, 9 về dataset thành viên và STT 6 về hạn cập nhật.
- **STT 7.** Đề yêu cầu phân tích kết quả nhưng không quy định cách che tín hiệu ID → Nhóm tự thiết kế thí nghiệm che ID như kết quả phụ → Tham khảo STT 7.

### Nguồn gốc nhãn

- Ai gán nhãn cho từng dải ID? **&lt;điền sau khi chạy&gt;**
- Có công cụ hoặc agent đề xuất cặp không? Nếu có, công cụ nào và hỗ trợ bước nào? **&lt;điền sau khi chạy&gt;**
- Ai rà từng dòng trước khi chốt? **&lt;điền sau khi chạy&gt;**
- Tiêu chí nào phân biệt easy và hard? **&lt;điền sau khi chạy&gt;**
- Đã dùng trang arXiv nào và đối chiếu những trường nào? **&lt;điền sau khi chạy&gt;**

### Hạn chế

Luật `auto_rule_v5` dùng tín hiệu giống model nên MRR trên nhãn auto có tính vòng tròn. Chọn theo match_rate và yêu cầu tối thiểu 10 nhãn ở valid/test còn gây thiên lệch về paper dễ; không coi MRR auto là độ chính xác độc lập. Ưu tiên báo `test.manual`. Với test chỉ vài chục entry, các entry trong cùng paper có thể tương quan. Ưu tiên CI bootstrap theo paper và ghi số paper, số entry thực tế **&lt;điền sau khi chạy&gt;**.

Khi dùng `match_rate`, dựng pairs cho toàn bộ dải ID được giao với `--mask-fraction 0`. Đặt `pairing_report.csv` cạnh manifest gốc. Labeling kiểm tra checksum của báo cáo, chọn paper dựa trên `rule_matched_entries` rồi chỉ nạp pairs của các paper đã chọn. Thứ tự ưu tiên là đạt ngưỡng valid/test, cận dưới Wilson của tỷ lệ match, số match giảm dần, rồi ID tăng dần.

**Provenance khi export chính thức:** `prepare_model_input` sinh manifest liên kết với manifest labeling và SHA-256 của bốn bảng trước/sau lọc. `run_tv3` xác minh đầu vào đã chuẩn bị, băm lại trước khi publish và sinh `manifest.json` ghi từng input/shard, predictions, metrics và experiments. Export cuối yêu cầu `snapshot_verified_against_tv2=true`, đối chiếu đúng lượt labeling/model và checksum; không dùng lượt provisional. `--preview` là đường xuất kiểm tra không xác nhận provenance. Với run cũ chưa có model manifest, chạy lại prepare_model_input và run_tv3 từ labeling đã xác minh (không tạo manifest bằng tay).

Export also checks `papers.parquet` against the original pairing snapshot and validates the prepared input manifest's own SHA-256. New model runs preserve the exact UTF-8 manifest text. Older model manifests without that text can pass only if the recorded hash matches the original writer's LF or CRLF serialization. For older labeling snapshots missing `papers_sha256`, pass the original checksum-linked `--pairing-manifest`; without that evidence, use preview or rerun pairing and downstream stages. Do not edit old manifests to fabricate provenance.
