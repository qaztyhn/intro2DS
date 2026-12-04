# Introduction to Data Science Project

## Overview

This project implements a data processing pipeline for scientific papers from arXiv.

The project consists of three milestones:

1. **Data Crawling:** Collect paper metadata, LaTeX source files, and reference metadata.
2. **Parsing:** Parse LaTeX documents, extract BibTeX entries, and remove duplicates.
3. **Matching:** Match BibTeX entries with reference metadata using machine learning.

Nhóm 5 — thành viên và dataset Hugging Face (mỗi thành viên host phần dải ID của mình, theo Q&A M3 STT 9):

| MSSV | Họ tên | Dataset Hugging Face |
|---|---|---|
| 24120027 | Lý Ngọc Châu | TODO |
| 24120046 | Nguyễn Hà Minh Hiền | TODO |
| 24120058 | Nguyễn Lưu Hương | TODO |
| 24120085 | Lê Nguyễn Thuỳ Linh | [Maylyn/intro2ds-arxiv-24120085](https://huggingface.co/datasets/Maylyn/intro2ds-arxiv-24120085) |

- **Jupyter Book** (M1–M3, có biểu đồ tương tác): <https://rabbitvn66.github.io/intro2DS-book/>. Sách nằm ở repo riêng [`rabbitvn66/intro2DS-book`](https://github.com/rabbitvn66/intro2DS-book) và được deploy bằng GitHub Pages.
- **Báo cáo của M3 là README này cùng poster**: theo Q&A M3 STT 10, M3 không có report hay Jupyter Book riêng ([đối chiếu](#đối-chiếu-đề-và-qa-đã-xác-minh)). Sách chỉ là tài liệu bổ sung; mục nào sách có biểu đồ hoặc chi tiết hơn thì README đặt link sang sách.

### Pipeline tổng

```mermaid
flowchart TD
  A["M1 papers và references"] --> C["Catalog và queries"]
  B["M2 bibtex"] --> C
  C --> D["Pairing và features"]
  D --> E["Manual và automatic labels"]
  E --> F["Publication-level splits"]
  D --> G["Prepare model input"]
  F --> G
  G --> H["Train và rank top-5"]
  H --> I["MRR@5 và phân tích"]
  H --> J["Export dataset"]
  A --> J
  B --> J
  K["M2 elements và hierarchy"] --> J
```

- **M1 — Thu thập** ([sách, chương M1](https://rabbitvn66.github.io/intro2DS-book/overview)): khám phá bài và các version, tải nguồn LaTeX, lấy references từ Semantic Scholar, ghi lỗi và chỉ số hiệu năng. Mỗi thành viên được giao 5.000 ID.
- **M2 — Parsing** ([sách, chương M2](https://rabbitvn66.github.io/intro2DS-book/index-1)): parse LaTeX thành `elements` và `hierarchy`, hợp nhất BibTeX, loại trùng giữa các version. Kết quả và chất lượng: [chương 8](https://rabbitvn66.github.io/intro2DS-book/results-qa).
- **M3 — Matching** ([sách, chương M3](https://rabbitvn66.github.io/intro2DS-book/index-2)): ghép entry BibTeX của M2 với references của M1 bằng học có giám sát, xếp hạng top-5, rồi xuất dataset sáu bảng Parquet.

Quy mô M1–M2 theo range (không trộn mẫu số: publication tính trên 5.000 ID được giao):

| Range | Publication giao | M1 hoàn chỉnh | Version M1 | M2 ok | M2 partial | M2 no_tex | M2 failed | Lỗi thu thập (không có đầu vào M2) | BibTeX sau dedup |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 24120027 | 5.000 | 4.960 | 7.915 | 2.249 | 2.331 | 413 | 7 | 0 | 1.920.049 |
| 24120046 | 5.000 | 4.961 | 7.859 | 2.238 | 2.382 | 340 | 40 | 0 | 1.525.114 |
| 24120058 | 5.000 | 4.956 | 8.056 | 2.145 | 2.389 | 374 | 48 | 44 | 1.557.130 |
| 24120085 | 5.000 | 4.972 | 8.814 | 2.161 | 2.456 | 295 | 88 | 0 | 4.338.872 |

Nguồn: `book/data/corpus_results/*.json` của repo sách (nhánh `linh/cleanup`; số BibTeX trước/sau dedup của 24120085 lấy từ lần tổng hợp trong cùng thư mục). Trạng thái M2 là trạng thái parser (`ok`, `partial`, `no_tex`, `failed`), không phải kiểm chứng nội dung đầy đủ.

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

Mục lục M3: [Bài toán và pipeline](#bài-toán-và-pipeline) · [Gán nhãn](#gán-nhãn) · [Thiết lập thí nghiệm](#thiết-lập-thí-nghiệm) · [Kết quả](#kết-quả) · [Dataset](#dataset) · [Tái lập](#tái-lập) · [Thứ tự chạy](#thứ-tự-chạy) · [Tạo lại artifact](#tạo-lại-artifact-sau-khi-sửa-deduplication) · [Đối chiếu đề và Q&A](#đối-chiếu-đề-và-qa-đã-xác-minh) · [Nguồn gốc nhãn](#nguồn-gốc-nhãn-và-trạng-thái-kết-quả) · [Hạn chế](#hạn-chế)

### Bài toán và pipeline

Mỗi **query** là một entry BibTeX của M2, khóa `(arxiv_id, citation_key)`. **Candidate** là reference có arXiv ID của chính publication đó (không tìm trong publication khác), nên một bài có m entry và n reference sinh m × n cặp. Mô hình học điểm cho từng cặp, rồi xếp hạng các candidate của mỗi entry và giữ tối đa **top-5**. Query đã có nhãn dương thì các candidate còn lại là âm; entry chưa có nhãn không tự thành mẫu âm. Bài toán chính chỉ dùng ứng viên có arXiv ID và dữ liệu cục bộ (không gọi API ngoài, không dùng pretrained model). Chi tiết: [chương 1](https://rabbitvn66.github.io/intro2DS-book/index-2).

Các bước: **catalog → pairing → labeling → chuẩn bị model input → train → export** (lệnh chạy ở mục [Thứ tự chạy](#thứ-tự-chạy)). Quy mô của lần huấn luyện chính:

| Đại lượng | Giá trị | Mẫu số / phạm vi |
|---|---:|---|
| Publication dùng cho model | 2.020 | 20 manual + 2.000 auto, bốn range gộp chung |
| Entry (query) có dòng predictions | 113.719 | mọi entry của publication thuộc train/valid/test (`all_entries`) |
| Cặp candidate | 3.254.681 | tổng Σ m·n của các publication trên |
| Entry có nhãn (GT) | 39.459 | 1.262 manual + 38.197 auto |
| Cặp train: dương / âm | 38.703 / 1.429.183 | 38.703 entry train có GT, mất cân bằng khoảng 1:37 |

Nguồn: gói kết quả model của repo sách (`book/data/m3/model_results/`), commit `222d1a4`, seed 2026.

### Gán nhãn

**Nhãn tay.** Đề yêu cầu mỗi thành viên có ít nhất 5 publication manual, mỗi paper ít nhất 20 cặp match và tổng ít nhất 100 cặp. Nhóm có 5 paper manual mỗi range:

| Range | Paper manual | Entry M2 xét | Entry có GT (≥ 100/range) | GT ít nhất/paper (≥ 20) |
|---|---:|---:|---:|---:|
| 24120027 | 5 | 492 | 261 | 42 |
| 24120046 | 5 | 462 | 333 | 51 |
| 24120058 | 5 | 732 | 483 | 88 |
| 24120085 | 5 | 252 | 185 | 28 |
| Tổng | 20 | 1.938 | 1.262 | 28 |

Nhãn được kiểm tra khi nạp: fingerprint của title cùng checksum snapshot BibTeX phát hiện trường hợp citation key giữ nguyên nhưng nội dung đã đổi, và `load_manual_labels` kiểm tra owner, registry, query, candidate; nhãn trùng mâu thuẫn bị từ chối. Entry GT trống **không** đồng nghĩa đã xác nhận không có reference khớp, nên không thành nhãn âm. Nguồn: `book/data/label_audit/` của repo sách; chi tiết ở [chương 3](https://rabbitvn66.github.io/intro2DS-book/labelling).

**Nhãn tự động (`auto_rule_v8`).** Luật chạy offline, trước khi train: một entry chỉ được gán khi đúng một candidate thỏa điều kiện, còn lại thì bỏ qua (abstain). Bốn nhánh theo thứ tự ([`labels.py`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/labels.py)):

| Nhánh | Điều kiện nhận candidate |
|---|---|
| ID arXiv tường minh | Chỉ một ID hit; title normalized trùng, hoặc similarity ≥ 0,95, hoặc ≥ 0,80 kèm ít nhất hai cặp tác giả tương thích; không có mâu thuẫn metadata/tác giả đầy đủ |
| Title normalized trùng | Năm chênh không quá 2 và tín hiệu tác giả thuộc nhóm first/coauthors/etal/organization |
| Title trùng, entry thiếu năm | Tín hiệu first hoặc coauthors và ít nhất hai cặp tác giả tương thích |
| Title gần giống, không có ID tường minh | Similarity ≥ 0,95, năm chênh không quá 2, và ít nhất hai cặp tác giả tương thích hoặc tác giả đầu tương thích |

Kiểm tra bằng cách chạy lại luật trên toàn bộ entry của 20 paper manual (replay): trong 1.262 match manual, luật khôi phục đúng 1.224 và bỏ qua 38, không chọn sai target trên entry có GT. Luật gán tổng cộng 1.227 entry, trong đó 3 entry rơi vào GT trống (1 false positive đã xác minh, 2 ngoài phạm vi chấm). **Precision 99,92%** (1.224/1.225 gán được đối chiếu) và **recall 96,99%** (1.224/1.262 match manual). Cảnh báo: luật được chỉnh khi đã có nhãn tay, nên đây **không phải độ chính xác độc lập**, và không áp dụng cho toàn auto pool. Nguồn: `book/data/label_audit/summary_auto_normalized.csv`.

**Quota auto.** Mỗi thành viên cần tối thiểu `ceil(0,10 × (assigned − manual))` publication auto ngoài pool manual. Với 5.000 ID và 5 manual: ceil(0,10 × 4.995) = 500 paper/người, tức 2.000 paper cho bốn người (khớp 2.000 publication auto trong gói model).

**Chia train/valid/test theo publication** (seed 2026): mọi entry và candidate của một publication nằm cùng partition. Mỗi thành viên góp một paper manual và một paper auto vào valid, và một paper manual và một paper auto vào test. Paper auto vào valid/test phải có ít nhất 10 match (ngưỡng chất lượng do nhóm chọn, không phải yêu cầu của đề).

| Partition | Pool | Paper | Paper có GT | Entry (dự đoán) | Entry có GT |
|---|---|---:|---:|---:|---:|
| train | manual | 12 | 12 | 1.127 | 707 |
| train | auto | 1992 | 1961 | 111.291 | 37.996 |
| valid | manual | 4 | 4 | 345 | 254 |
| valid | auto | 4 | 4 | 248 | 103 |
| test | manual | 4 | 4 | 466 | 301 |
| test | auto | 4 | 4 | 242 | 98 |

"Entry (dự đoán)" là số entry có dòng predictions, "Entry có GT" là mẫu số của MRR/train. Nguồn: gói kết quả model của repo sách (`book/data/m3/model_results/`), commit `222d1a4`, seed 2026 (`split_summary.csv`).

### Thiết lập thí nghiệm

**Feature (23 cột, 7 nhóm).** Mỗi cặp entry–reference thành một vector số/Boolean; dùng các phép đo chuỗi cổ điển, không embedding, không dùng hierarchy M2. Lý do chọn: tiêu đề khác định dạng hoặc bị rút gọn (nên có so khớp toàn chuỗi, tập từ và trigram ký tự), tên tác giả viết tắt, năm preprint khác năm xuất bản, nhiều entry không có định danh trực tiếp, và độ khó khác nhau giữa các tập candidate (nên có feature tương đối: rank, gap, margin, z-score trong tập ứng viên). Giá trị thiếu được giữ riêng với "không khớp" qua các cờ `*_missing`. Các cột chẩn đoán `auto_*` của luật gán nhãn **không** là feature. Chi tiết: [FEATURES.md](m3/docs/FEATURES.md), [chương 4](https://rabbitvn66.github.io/intro2DS-book/features).

| Nhóm | Số feature | Feature |
|---|---:|---|
| title_base | 4 | `title_similarity`, `title_exact_match`, `title_length_ratio`, `title_missing` |
| title_fuzzy | 5 | `title_token_set_similarity`, `title_partial_similarity`, `title_compact_similarity`, `title_token_jaccard`, `title_char_ngram_similarity` |
| title_relative | 5 | `title_similarity_rank`, `title_similarity_gap_best`, `title_similarity_margin`, `title_similarity_z`, `title_compact_gap_best` |
| author | 5 | `first_author_match`, `author_overlap`, `last_author_match`, `author_count_diff`, `author_missing` |
| year | 2 | `year_diff`, `year_missing` |
| id | 1 | `arxiv_id_match` |
| other | 1 | `candidate_count` |

Nguồn: `ablation_lgbm.json` (`feature_groups`) và `metrics.json` (`features_used`), commit `222d1a4`.

**Hai mô hình.**

| Mô hình | Cách học | Lý do dùng |
|---|---|---|
| Logistic Regression (`class_weight=balanced`) | Phân loại cặp, lấy decision score để xếp hạng; median imputation và StandardScaler | Baseline tuyến tính dễ diễn giải; trọng số lớp bù cho mất cân bằng 1:37 |
| LightGBM LambdaRank | Học thứ hạng theo nhóm candidate của từng entry; giữ NaN | Tối ưu trực tiếp thứ tự trong từng query (đầu ra của bài toán là danh sách xếp hạng) và bắt được tương tác giữa feature |

**Chọn bằng CV, không bằng test.** CV 5 fold theo publication, chỉ trên tập train, dùng để chọn **họ mô hình** và **siêu tham số**: Logistic Regression thử `C` ∈ {0,01; 0,1; 1; 10}; LightGBM thử `n_estimators` ∈ {50, 100} × `num_leaves` ∈ {4, 8} với `min_child_samples=5`. Điểm chọn là macro-MRR@5 trên các paper manual của train. Test không tham gia việc chọn, vì nếu tham gia thì điểm test không còn là ước lượng khách quan; valid cũng chỉ dùng để báo cáo. Ví dụ thật: Logistic Regression có test MRR@5 0,9958, nhỉnh hơn LightGBM (0,9954), nhưng LightGBM được chọn vì CV cao hơn (0,9996 so với 0,9987). Cấu hình được chọn: `n_estimators=100`, `num_leaves=8`. Chi tiết: [chương 5](https://rabbitvn66.github.io/intro2DS-book/modeling).

**Baseline.** *Title similarity*: xếp candidate theo `title_similarity`, cùng cách phá hòa và top-5 của pipeline. *Ngẫu nhiên*: kỳ vọng giải tích H<sub>min(5,n)</sub>/n trên từng entry có n candidate (không phải một lần shuffle).

**Metric.** Với mỗi query điểm là nghịch đảo vị trí của GT trong top-5, GT ngoài top-5 nhận 0:

$$
\mathrm{MRR@5}=\frac{1}{|Q|}\sum_{q\in Q}
\begin{cases}1/\mathrm{rank}_q,&\mathrm{rank}_q\leq5,\\0,&\text{otherwise}.\end{cases}
$$

Q là tập entry **có GT** của partition được chấm; entry GT trống không bị tính là lỗi. Điểm holdout là micro-average theo entry; khoảng tin cậy 95% là bootstrap theo publication (1000 lần).

**Thí nghiệm bổ sung** (chi tiết ở [chương 6](https://rabbitvn66.github.io/intro2DS-book/evaluation-1)):

- **Ablation theo nhóm feature**, chạy với cả LightGBM (mô hình được chọn) và Logistic Regression: bỏ lần lượt từng nhóm trong 7 nhóm, train lại trên cùng train split, đánh giá bằng CV 5 fold rồi valid/test. Δ là điểm khi bỏ nhóm trừ điểm đủ feature của cùng mô hình.
- **Che ID có train lại.** Câu hỏi: *nếu dữ liệu luôn thiếu ID thì train được mô hình tốt cỡ nào?* Che `arxiv_id_match` theo entry ở mức 0%, 25%, 50%, 100% (chọn entry bằng hash, seed 2026), rồi train và chọn siêu tham số lại bằng CV ở từng mức. Lý do che ID: ID gần như là lối tắt tra cứu, nhãn auto được sinh bởi luật có dùng ID, và nhiều entry thực tế không có ID. Đây là kết quả phụ (Q&A M3 STT 7); kết quả chính dùng pairs không che.
- **Robustness sau huấn luyện.** Câu hỏi: *model đã train với đủ feature chịu được bao nhiêu khi lúc suy luận bị thiếu trường?* Không train lại; che 6 nhánh (title, author, ID, title+ID, title+author, title+author+ID) trên entry của valid/test ở mức 25%, 50%, 100%, cho 3 phương án (title baseline, LR, LightGBM). Phép đo này khác che có train lại: nó không cho biết model học được gì nếu train trên dữ liệu thiếu.

### Kết quả

Mọi số trong mục này tính từ các file JSON/CSV của repo sách; mẫu số của MRR@5 là entry có GT của partition tương ứng. Biểu đồ và bảng đầy đủ: [chương 6](https://rabbitvn66.github.io/intro2DS-book/evaluation-1).

#### Kết quả chính

Model được chọn qua CV là **LightGBM Ranker**. Trên test: **MRR@5 = 0,9954**, CI95 theo publication **[0,9895; 1,0000]**, với **8 paper và 399 entry có GT** (301 manual + 98 auto). Thứ hạng của GT: 396 entry ở hạng 1, 1 ở hạng 2, 2 ở hạng 3, không entry nào ngoài top-5. Nguồn: gói kết quả model của repo sách (`book/data/m3/model_results/`), commit `222d1a4`, seed 2026.

#### Baseline, Logistic Regression và LightGBM

| Phương án | CV train (manual macro) | Valid MRR@5 | Test MRR@5 | Test manual | Test auto |
|---|---:|---:|---:|---:|---:|
| Ngẫu nhiên (kỳ vọng) | — | 0,0501 | 0,0408 | 0,0304 | 0,0730 |
| Title similarity | — | 1,0000 | 0,9938 | 0,9918 | 1,0000 |
| Logistic Regression | 0,9987 | 1,0000 | 0,9958 | 0,9945 | 1,0000 |
| LightGBM Ranker (được chọn) | 0,9996 | 1,0000 | 0,9954 | 0,9939 | 1,0000 |

Nguồn: gói kết quả model của repo sách (`book/data/m3/model_results/`), commit `222d1a4`, seed 2026 (`experiments.json`). Điểm valid bão hòa ở 1,0000 với mọi phương án trừ ngẫu nhiên nên không phân biệt được cấu hình; test manual/auto lần lượt có 301 và 98 entry. Title baseline đã đạt 0,9938, Logistic Regression nhỉnh hơn LightGBM trên test, còn LightGBM được chọn bằng CV. Các chênh lệch này nhỏ trên ít paper, nên chưa chứng minh một họ model luôn tốt hơn; không chọn lại model từ thứ tự điểm test. Điểm auto bằng 1,0 là mức đồng thuận với pseudo-label (4 paper), không phải precision của toàn auto pool.

#### Ablation theo nhóm feature

| Nhóm bị bỏ | LightGBM ΔCV | LightGBM Δtest | LR ΔCV | LR Δtest |
|---|---:|---:|---:|---:|
| title_base | 0,0000 | 0,0000 | −0,0005 | +0,0006 |
| title_fuzzy | 0,0000 | 0,0000 | −0,0005 | +0,0013 |
| title_relative | 0,0000 | 0,0000 | +0,0003 | +0,0013 |
| author | −0,0004 | −0,0002 | +0,0005 | −0,0006 |
| year | −0,0005 | 0,0000 | −0,0005 | +0,0013 |
| id | −0,0005 | 0,0000 | −0,0005 | +0,0010 |
| other | −0,0005 | 0,0000 | −0,0005 | +0,0013 |

Δ âm nghĩa là nhóm có ích. Nguồn: ablation LightGBM của repo sách (`book/data/m3/ablation_lgbm/`), commit `222d1a4`, seed 2026 và `experiments.json` (ablation Logistic Regression). Δtest lớn nhất theo giá trị tuyệt đối là 0,0002 với LightGBM và 0,0013 với LR; mẫu số 399 entry nên một entry tụt từ hạng 1 xuống hạng 2 tương ứng 0,5/399 = 0,0013. Vậy mọi Δtest không vượt quá khoảng **một entry**, nằm trong nhiễu so với độ rộng CI95 của điểm test. Các nhóm title (và author, ID) chứa thông tin trùng nhau, nên bỏ riêng một nhóm không đủ để xếp hạng độ quan trọng; dấu của Δ, kể cả dấu dương ở LR, không đọc như thứ tự đóng góp. Điểm valid bằng 1,0000 ở mọi cấu hình nên không đưa vào bảng. Xem [mục 6.4](https://rabbitvn66.github.io/intro2DS-book/evaluation-1).

#### Che ID có train lại: đủ (0%) so với thiếu ID (100%)

| Model | Dữ liệu train | CV (manual macro) | Test MRR@5 | CI95 test | Δtest so với 0% | Tham số CV chọn |
|---|---|---:|---:|---:|---:|---|
| Logistic Regression | Đủ (0%) | 0,9987 | 0,9958 | [0,9904; 1,0000] | 0,0000 | `C=1` |
| Logistic Regression | Thiếu ID (100%) | 0,9982 | 0,9967 | [0,9923; 1,0000] | +0,0008 | `C=0.01` |
| LightGBM Ranker | Đủ (0%) | 0,9996 | 0,9954 | [0,9895; 1,0000] | 0,0000 | `min_child_samples=5, n_estimators=100, num_leaves=8` |
| LightGBM Ranker | Thiếu ID (100%) | 0,9991 | 0,9954 | [0,9895; 1,0000] | 0,0000 | `min_child_samples=5, n_estimators=100, num_leaves=4` |

Nguồn: gói kết quả model của repo sách (`book/data/m3/model_results/`), commit `222d1a4`, seed 2026 (`experiments["mask"]`). Chỉ **89/399 (22,3%) entry test** có ID trích được, nên che ID chỉ tác động tới các entry này. Huấn luyện không có ID cho test MRR@5 ngang hoặc nhỉnh hơn mức có ID, CI95 chồng nhau và CV giảm nhẹ: trên dữ liệu này model không cần ID để đạt điểm cao. CV chọn cấu hình khác khi thiếu ID (LR chọn `C=0.01` thay vì `C=1`; LightGBM chọn `num_leaves=4` thay vì 8), nên chênh lệch gồm cả thay đổi feature lẫn thay đổi cấu hình. Chỉ có 8 paper test nên chưa kết luận được cho dữ liệu khác. Xem [mục 6.5.1](https://rabbitvn66.github.io/intro2DS-book/evaluation-1#m3-06-masking).

#### Robustness sau huấn luyện, mức che 100%

| Nhánh che | Entry test bị che | Title similarity | Logistic Regression | LightGBM Ranker |
|---|---:|---:|---:|---:|
| — (không che) | 0% | 0,9938 | 0,9958 | 0,9954 |
| title | 399/399 | 0,0443 (−0,9495) | 0,9419 (−0,0539) | 0,9698 (−0,0256) |
| author | 399/399 | 0,9938 (0,0000) | 0,9916 (−0,0042) | 0,9952 (−0,0002) |
| id | 399/399 | 0,9938 (0,0000) | 0,9958 (0,0000) | 0,9954 (0,0000) |
| title+id | 399/399 | 0,0443 (−0,9495) | 0,9218 (−0,0740) | 0,9606 (−0,0348) |
| title+author | 399/399 | 0,0443 (−0,9495) | 0,4679 (−0,5279) | 0,4247 (−0,5707) |
| title+author+id | 399/399 | 0,0443 (−0,9495) | 0,3018 (−0,6940) | 0,2586 (−0,7368) |

Nguồn: `book/data/m3/robustness_eval/robustness_eval.json`, commit `222d1a4`, seed che 2026; mỗi ô là MRR@5 test trên 399 entry và Δ so với không che của cùng model; mức 25% và 50% có trong sách. Che riêng author hoặc ID gần như không đổi điểm: |Δ| lớn nhất 0,0042 (Logistic Regression, che author), tương đương khoảng 3,4 entry tụt từ hạng 1 xuống hạng 2. Che title thì hai model còn 0,9419 và 0,9698, trong khi title baseline xuống 0,0443 (gần kỳ vọng ngẫu nhiên 0,0408, vì khi `title_similarity` null thứ hạng do quy tắc phá hòa theo `ref_arxiv_id` quyết định). **Author là tín hiệu dự phòng chính cho title**: thiếu cả title và author thì điểm còn 0,4679 (LR) và 0,4247 (LightGBM); ID là tín hiệu dự phòng nhỏ hơn. Thứ hạng LR/LightGBM đảo chiều theo loại thông tin bị mất, nhưng CI95 của hai model chồng nhau ở 19/19 dòng nên chênh lệch nằm trong CI. Mỗi ô là một lần chạy với một seed che. Xem [mục 6.5.2](https://rabbitvn66.github.io/intro2DS-book/evaluation-1#m3-06-robustness-post-train).

#### Chi phí chạy

Lần huấn luyện chính (CV theo lưới, ablation LR, che ID có train lại, refit, predict, evaluate): wall **2.372 s (khoảng 39,5 phút)**, trong đó thí nghiệm che chiếm 1.595 s; peak RSS (`getrusage`) 6,31 GiB. Môi trường: 13th Gen Intel Core i7-13620H, 16 CPU logic, RAM 9,7 GiB, Linux trên WSL2, Python 3.12.16. Ablation LightGBM (589,2 s) và robustness sau huấn luyện (46,9 s) là các thí nghiệm bổ sung chạy riêng, không cộng vào wall trên. Nguồn: `timing.json`. Chưa có đối chứng tốc độ giữa các model trong cùng điều kiện đo.

### Dataset

M3 xuất **sáu bảng Parquet phẳng** cho mỗi thành viên (một Dataset Card với sáu config, mỗi config đọc `data/<bảng>/*.parquet`):

| Bảng | Khóa logic | Nội dung |
|---|---|---|
| `papers` | `arxiv_id` | title, authors, submission_date, revised_dates, venue |
| `references` | `arxiv_id`, `ref_arxiv_id` | ref_title, ref_authors, ref_submission_date, ref_s2_id |
| `elements` | `element_id` | `arxiv_id`, kind, content đã chuẩn hóa và dedup |
| `hierarchy` | `arxiv_id`, `version`, `element_id` | `parent_id` theo từng phiên bản |
| `bibtex` | `arxiv_id`, `citation_key` | entry_type, title, authors, year, doi, journal, url |
| `predictions` | `arxiv_id`, `citation_key` | `partition`, `groundtruth_arxiv_id`, `cand_1` … `cand_5` |

**Phạm vi.** `papers`, `references`, `elements`, `hierarchy`, `bibtex` bao phủ cả range 5.000 bài của mỗi thành viên. `predictions` chỉ gồm các bài thuộc train/valid/test (partition dùng chung toàn nhóm); mỗi thành viên chỉ giữ dải ID của mình (Q&A M3 STT 9). Scope là `all_entries`: mỗi entry của bài thuộc split có một dòng, GT chưa biết là null và không thuộc Q; `cand_1`…`cand_5` là thứ tự xếp hạng, null nếu pool có dưới năm candidate. Một bài trích dẫn có thể trỏ tới reference nằm ngoài dải của thành viên. Schema, quan hệ giữa bảng và các bất biến của checker: [chương 7](https://rabbitvn66.github.io/intro2DS-book/dataset).

**Ghi chú coverage của 24120085.** Số dòng BibTeX tập trung ở một nhóm nhỏ bài:

| Range | Publication có dòng BibTeX | Publication không có dòng BibTeX | Dòng BibTeX (sau dedup) | Publication > 1.000 entry | Tỷ trọng dòng của nhóm đó |
|---|---:|---:|---:|---:|---:|
| 24120085 | 4.576 | 424 | 4.338.872 | 91 (2,0% số bài có dòng) | 90,6% |
| 24120027, 24120046, 24120058 | TODO | TODO | TODO | TODO | TODO |

Nguồn: `book/data/corpus_results/evidence/24120085_bibtex_volume.json` (nhánh `linh/cleanup` của repo sách; SHA-256 của `bibtex.parquet` nguồn ghi trong file). 91 bài có hơn 1.000 entry chiếm 90,6% số dòng, trung vị chỉ 62 entry mỗi bài; năm bài lớn nhất đều đi kèm file `.bib` khoảng 50 MB trong nguồn và không có dòng nào trùng khóa `(arxiv_id, citation_key)`. 424/5.000 publication không có dòng BibTeX nào. Ba range còn lại: `TODO` (chưa có số trong nguồn).

Link dataset Hugging Face: xem bảng thành viên ở đầu README. Gói kết quả model dùng ở đây chưa kèm manifest export hay kết quả checker của dataset cuối, nên README không công bố số dòng/shard của bản xuất (xem [Hạn chế](#hạn-chế)).

### Tái lập

- **Commit và seed:** [`222d1a4`](https://github.com/qaztyhn/intro2DS/tree/222d1a4bc07043feae1df593b61f409445d55fcc), seed 2026 (split, CV, mask, bootstrap). Mã chính: [`model.py`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/model.py), [`experiments.py`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/experiments.py), [`run_tv3.py`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/run_tv3.py), [`masking.py`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m3/src/masking.py).
- **Môi trường** (từ `metrics.json`): Python 3.12.16, scikit-learn 1.9.1, LightGBM 4.7.0, NumPy 2.5.4, pandas 3.1.1, PyArrow 26.0.1.
- **Lệnh chạy:** mục [Thứ tự chạy](#thứ-tự-chạy) ngay bên dưới (catalog → pairing → labeling → model input → `run_tv3` → export). `run_tv3` thực hiện CV, ablation Logistic Regression, che ID có train lại, refit, predict và evaluate.
- **Hai thí nghiệm bổ sung hiện không nằm trong repo này:** ablation LightGBM (`ablation_lgbm.py`) và robustness sau huấn luyện (`robustness_eval.py`, kèm `test_robustness_eval.py`) được chạy bằng script riêng. Kết quả, SHA-256 của file và của script nằm trong repo sách (`book/data/m3/ablation_lgbm/`, `book/data/m3/robustness_eval/`, file `provenance.json`); các exporter `code-repo-tools/export_*.py` ở repo sách kiểm các số tham chiếu của chúng với `experiments.json` trước khi công bố.
- **Mức xác minh của gói kết quả:** checksum đầu ra, khóa và top-5 của predictions, MRR, CI theo paper và việc fold CV chỉ chứa paper train đã được đối chiếu. File input gốc (pairs, labels, masked pairs) chỉ có checksum trong manifest, chưa có byte nguồn để kiểm lại hay huấn luyện lại toàn bộ.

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

### Tạo lại artifact sau khi sửa deduplication

Catalog và feature engineering dùng chung cách hợp nhất reference theo từng field cho cùng `(arxiv_id, ref_arxiv_id)`. Field chỉ xuất hiện ở một bản ghi được giữ lại. Khi các giá trị khác nhau, ưu tiên bản ghi nguồn ban đầu có nhiều field có giá trị hơn, rồi dùng thứ tự JSON chuẩn hóa để phá hòa; thứ tự đọc không quyết định kết quả. Schema hiện không ghi nguồn có thẩm quyền khác nhau, nên đây là quy tắc tất định để vận hành, không phải xác nhận giá trị được chọn là đúng. Warning ghi field, toàn bộ giá trị khác nhau, giá trị được chọn và quy tắc ưu tiên để người rà kiểm tra. Danh sách tác giả được giữ nguyên từng danh sách, không nối các danh sách xung đột.

Sau thay đổi này, tạo catalog mới từ nguồn M1 đã xác minh, rồi tạo lại pairs gốc và các mức mask. Đối chiếu lại CSV manual với snapshot BibTeX/reference mới, chạy lại labeling để tái tạo nhãn auto và splits, tiếp theo là chuẩn bị đầu vào, training/evaluation và export. Không ghép feature mới với artifact model hoặc kết quả đánh giá cũ.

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

Repo chỉ lưu source, không kèm corpus M1/M2, CSV manual đã rà hoặc artifact của một lượt thực nghiệm thật đã xác minh. Các số liệu thực nghiệm của nhóm ở mục [Kết quả](#kết-quả) lấy từ gói kết quả đã đóng gói trong repo sách (`book/data/m3/`, checksum trong `provenance.json`), không lưu ở đây. README này vẫn chưa công bố danh tính người rà. Kiểm thử dùng dữ liệu tổng hợp chỉ xác nhận hành vi của code.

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

Tóm tắt các hạn chế của kết quả thực nghiệm (số liệu ở mục [Kết quả](#kết-quả)):

- Test chỉ có 8 paper và 399 entry, nên CI95 rộng khi che nhiều và một chênh lệch nhỏ giữa hai mức chưa đủ để kết luận.
- Điểm gần bão hòa (valid bằng 1,0000, test trên 0,9938), nên MRR không phân biệt được cấu hình; ablation và so sánh model chỉ thấy khác biệt cỡ một entry.
- Nhãn auto được sinh từ luật dùng chính title, author, ID và năm, nên điểm trên entry auto vừa phản ánh model vừa phản ánh mức khớp với luật; ưu tiên đọc `test.manual`.
- Chưa làm thí nghiệm train lại khi che title hoặc author (chỉ che sau huấn luyện).
- Robustness sau huấn luyện chỉ chạy một seed che.
- Chưa có số liệu coverage BibTeX của ba range ngoài 24120085 (`TODO`), và chưa có manifest/checker của dataset cuối trong gói kết quả.

Chi tiết kỹ thuật bổ sung:

Luật `auto_rule_v8` dùng tín hiệu giống model nên MRR trên nhãn auto có tính vòng tròn. Chọn theo match_rate và yêu cầu tối thiểu 10 nhãn ở valid/test còn gây thiên lệch về paper dễ; không coi MRR auto là độ chính xác độc lập. Ưu tiên báo `test.manual`. Các entry trong cùng paper có thể tương quan; đọc CI bootstrap theo paper cùng `papers_total`, `papers_with_labels` và `evaluated_entries` của từng pool. Số liệu thực nghiệm của nhóm nằm ở mục [Kết quả](#kết-quả), lấy từ gói kết quả của repo sách chứ không lưu trong repo này.

Khi dùng `match_rate`, dựng pairs cho toàn bộ dải ID được giao với `--mask-fraction 0`. Đặt `pairing_report.csv` cạnh manifest gốc. Labeling kiểm tra checksum của báo cáo, chọn paper dựa trên `rule_matched_entries` rồi chỉ nạp pairs của các paper đã chọn. Thứ tự ưu tiên là đạt ngưỡng valid/test, cận dưới Wilson của tỷ lệ match, số match giảm dần, rồi ID tăng dần.

**Provenance khi export chính thức:** Labeling lưu hai registry manual/auto cùng checksum đầu ra. `prepare_model_input` sao chép registry, labels và splits đã xác minh, lọc pairs/queries theo split, rồi ghi manifest liên kết với labeling. `run_tv3` kiểm tra checksum của cả sáu bảng đầu vào, băm lại trước khi publish và ghi checksum predictions, metrics, experiments và handoff. Phân loại publication trong coverage, `per_paper`, MRR manual/auto và CV lấy từ registry; publication manual không có nhãn vẫn là manual với 0 entry đánh giá. Publication thiếu registry hoặc thuộc cả hai pool làm chương trình dừng.

Export cuối yêu cầu `snapshot_verified_against_tv2=true`, checksum của cả ba bảng M2 và nguồn checksum bàn giao, papers/references đúng snapshot pairing, cùng chuỗi manifest labeling → chuẩn bị đầu vào → model. `elements` và `hierarchy` được đọc qua cùng bước kiểm tra checksum như `bibtex`. Bước này bảo vệ tính nhất quán của dataset công bố, không khẳng định mọi thay đổi hierarchy đều làm thay đổi dự đoán. Manifest chuẩn bị đầu vào được kiểm tra theo chính nội dung UTF-8 đã ghi; model manifest đời cũ chỉ được đọc khi SHA-256 khớp serialization LF/CRLF của writer gốc và đủ bằng chứng cần thiết.

Assignment dùng trích dữ liệu theo thành viên phải khớp checksum toàn bảng từ labeling. Metadata easy/hard, nếu model dùng, phải có chuỗi checksum từ labeling qua model input; manual chưa ghi độ khó được báo `unspecified`. Khi sinh mask, dữ liệu BibTeX/catalog gốc cũng phải khớp snapshot trước và sau xử lý, kể cả thay đổi không làm đổi feature.

Final checker kiểm tra schema/nullability và hierarchy theo từng `(arxiv_id, version)`. Mỗi node không phải root phải có đúng một `parent_id` phân biệt trong phiên bản đó; nhiều parent trong cùng phiên bản là lỗi. Deduplication cho phép cùng `element_id` được dùng lại ở các phiên bản khác nhau và gắn với parent khác nhau giữa các phiên bản. Quy tắc này theo cấu trúc cây và ví dụ lưu hierarchy qua các phiên bản trong [đề M2](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/parsing/). Cả [validator M2](m2/src/parsing/validation.py) và final checker M3 đều chặn `multi_parent` trong cùng phiên bản; M2 cũng chặn cạnh trùng `duplicate_edge`. Xem [đối chiếu yêu cầu](m3/docs/REQUIREMENTS.md).

Các ID arXiv trong dataset phải là base ID theo bộ kiểm tra cú pháp chung của M1, gồm cả dạng hiện đại và legacy, dùng chữ số ASCII và tháng `01`–`12`. Checker từ chối URL, tiền tố `arXiv:`, hậu tố version và khoảng trắng; việc chuẩn hóa diễn ra ở đầu vào. Kiểm tra này chạy offline, không chứng minh publication tồn tại. `ref_arxiv_id` có thể trỏ ra ngoài tập `papers` được xuất; prediction vẫn phải thuộc references của chính bài trích dẫn. Xem [phạm vi kiểm tra ID](m3/docs/EXPERIMENTS.md#kiểm-tra-độc-lập-dataset-đã-xuất).

Khi kiểm tra độc lập dataset đã xuất, gọi `check_dataset(..., splits=...)` với bảng splits gốc đã xác minh. Checker lấy các entry cần dự đoán từ BibTeX và splits trong phạm vi `publication_ids`. Mỗi paper thuộc splits trong phạm vi này phải có ít nhất một entry BibTeX, nên mất toàn bộ predictions hoặc mất đồng thời toàn bộ BibTeX và predictions của paper đều bị phát hiện. Paper được giao nhưng không thuộc splits không bị áp điều kiện này. Kiểm tra chính thức thiếu splits trả `ok=false`; preview có thể không truyền splits. Xem [ví dụ kiểm tra độc lập](m3/docs/EXPERIMENTS.md#kiểm-tra-độc-lập-dataset-đã-xuất).

`--preview` là đường xuất kiểm tra không xác nhận provenance. Nếu snapshot cũ thiếu checksum M2, phải xác minh lại nguồn với TV2, tạo lượt pairing mới rồi chạy lại labeling, chuẩn bị đầu vào và model. `--pairing-manifest` chỉ khôi phục thông tin từ manifest gốc có checksum đã liên kết với lượt labeling; không thể biến một manifest cũ thiếu bằng chứng thành snapshot đã xác minh.
