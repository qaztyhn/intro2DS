# Đặc trưng ghép entry với reference

Mỗi dòng ứng với một entry BibTeX và một reference của cùng paper. Hai tiêu đề được chuẩn hóa chung trước khi so sánh. Ký hiệu **T** ở cột null nghĩa là ít nhất một tiêu đề rỗng sau chuẩn hóa, kể cả placeholder. Các ví dụ dưới đây minh họa công thức.

| Nhóm | Đặc trưng | Công thức và mục đích | Ví dụ | Khi null |
|---|---|---|---|---|
| Title | `title_similarity` | RapidFuzz ratio / 100, độ giống toàn chuỗi | ab/ac → 0,5 | T |
| Title | `title_token_set_similarity` | token_set_ratio / 100, chịu được đảo thứ tự hoặc lặp từ | red star/star red → 1 | T |
| Title | `title_partial_similarity` | partial_ratio / 100, tìm phần khớp của tiêu đề ngắn | star/red star → 1 | T |
| Title | `title_compact_similarity` | ratio / 100 sau khi bỏ mọi khoảng trắng, xử lý lỗi tách từ | h 0/h0 → 1 | T |
| Title | `title_exact_match` | Hai chuỗi chuẩn hóa bằng nhau, bằng chứng khớp toàn bộ | Planck!/planck → true | T |
| Title | `title_token_jaccard` | Số từ chung chia số từ trong hợp hai tập, đo độ phủ từ | red star/red sun → 1/3 | T |
| Title | `title_char_ngram_similarity` | Jaccard tập trigram ký tự, chuỗi dưới 3 ký tự dùng nguyên chuỗi, đo khớp cục bộ | abcd/abce → 1/3 | T |
| Title | `title_length_ratio` | Độ dài ngắn chia độ dài dài, nhận diện tiêu đề bị cắt | ab/abcd → 0,5 | T |
| Title | `title_missing` | Ít nhất một tiêu đề rỗng, báo thiếu tín hiệu | placeholder/bài thật → true | Không |
| Author | `first_author_match` | So họ đầu tiên, gợi ý tác giả chính | J Smith/Smith, John → true | Thiếu họ đầu một phía |
| Author | `last_author_match` | So họ cuối danh sách, bổ sung so sánh tác giả đầu | [Smith, Li]/[Wu, Li] → true | Thiếu họ cuối một phía |
| Author | `author_overlap` | Jaccard hai tập họ để nhận diện đồng tác giả | {Li, Wu}/{Li} → 0,5 | Một tập rỗng |
| Author | `author_count_diff` | Trị tuyệt đối hiệu số tác giả, đo khác biệt quy mô nhóm | 3/1 → 2 | Thiếu danh sách hoặc có tên không xác định được họ |
| Author | `author_missing` | Một phía không có họ dùng được | []/[Li] → true | Không |
| Year | `year_diff` | Trị tuyệt đối hiệu năm entry và năm từ `ref_submission_date`, đo độ gần thời gian; ngày reference có thể là ngày xuất bản S2 theo M1 Q&A STT 19 | 2024/2023 → 1 | Thiếu năm hợp lệ |
| Year | `year_missing` | Một phía không có năm hợp lệ | null/2023 → true | Không |
| ID | `arxiv_id_match` | ID ứng viên thuộc tập ID trích được từ URL, DOI arXiv hoặc journal của entry sau che | URL đúng ID → true | Tập ID trích được rỗng |
| Relative | `title_similarity_rank` | 1 + số điểm cao hơn trong entry, đo thứ hạng | [1; 0,5; 0,5] → [1; 2; 2] | Điểm dòng null |
| Relative | `title_similarity_gap_best` | Max điểm − điểm dòng, đo khoảng cách tới ứng viên đầu | 1 − 0,5 → 0,5 | Điểm dòng null |
| Relative | `title_similarity_margin` | Chỉ ứng viên đứng đầu: điểm đầu − điểm thứ hai; các ứng viên còn lại bằng 0, tránh lặp gap_best | hai dòng cùng đầu → 0 | Dòng hoặc mọi đối thủ thiếu điểm, kể cả không có đối thủ |
| Relative | `title_similarity_z` | (Điểm − trung bình) / độ lệch chuẩn tổng thể của điểm hợp lệ trong entry | [0; 1] → [−1; 1] | Thiếu điểm dòng, dưới hai điểm hoặc độ lệch chuẩn bằng 0 |
| Relative | `title_compact_gap_best` | Max compact − compact dòng, đo khoảng cách sau khi bỏ khoảng trắng | 0,9 − 0,8 → 0,1 | Compact dòng null |
| Other | `candidate_count` | Số reference ứng viên của paper sau khử trùng ID, thể hiện kích thước tập xếp hạng | 3 reference → 3 trên mỗi dòng | Không trên dòng đã sinh |

Trong ablation, các đặc trưng tương đối của tiêu đề thuộc nhóm `title_relative`. Các cột `auto_*` dành cho chẩn đoán luật gán nhãn. Một số được tính từ ID trước khi che nên có thể tiết lộ đáp án. Ranker loại toàn bộ tiền tố này.

Riêng luật `auto_rule_v7`, `auto_year_diff` chỉ dùng năm trong arXiv ID khi ngày reference thiếu hoặc không đọc được, và ghi `auto_ref_year_from_id=true`. Ngày hợp lệ được giữ ngay cả khi khác năm arXiv nhiều năm; không tự coi ngày xuất bản S2 là metadata sai. Quy tắc dự phòng này không thay đổi định nghĩa `year_diff` của model. Xem [đối chiếu nguồn](REQUIREMENTS.md).

## Thống kê cho poster

```bash
mkdir -p /data/reports
python -m m3.src.tools.feature_analysis --pairs /data/model-input/pairs.parquet --labels /data/model-input/labels.parquet --splits /data/model-input/splits.parquet > /data/reports/feature_analysis.json
```

Công cụ kiểm tra mỗi paper chỉ thuộc một partition, rồi chỉ xét entry có nhãn của paper train. Nhãn trùng khóa hoặc ground truth thiếu trong tập ứng viên làm lệnh dừng trước khi tính AUC. Cặp dương trùng ground truth, mọi ứng viên khác của cùng entry là cặp âm. JSON ghi mean/median từng lớp, tỷ lệ thiếu trên toàn bộ cặp được xét và AUC lấy giá trị lớn hơn làm điểm dương (do đó hiệu năm hoặc gap nhỏ có thể cho AUC dưới 0,5). Bỏ giá trị thiếu khi tính mean, median và AUC. AUC null khi thiếu một lớp.

**Trạng thái số liệu:** repo chưa kèm artifact phân tích trên corpus chính thức đã chốt. Các ví dụ trong bảng trên minh họa công thức; chúng không phải số liệu đo trên corpus. Chỉ đưa kết quả vào poster sau khi tạo lại catalog/pairs và chạy labeling/model trên snapshot đã xác minh.

| Số liệu cần trình bày | Nguồn kết quả và phạm vi |
|---|---|
| Mean/median của từng feature cho cặp dương và âm | `feature_analysis.json`, chỉ các entry có nhãn trong train |
| Tỷ lệ thiếu và AUC của từng feature | `null_rate`, `auc` trong cùng JSON; giữ `null` khi không thể tính |
| Số publication, số entry có nhãn theo partition/pool | `experiments.json` → `data_summary`, membership từ registry manual/auto |
| Phân bố số ứng viên | `experiments.json` → `candidate_distribution`; ghi rõ phạm vi partition trong báo cáo |
| So sánh model và ablation | Các khối model/`ablation` trong `experiments.json`, kèm Q và CI |
| MRR riêng cho easy/hard | `by_difficulty` của model tự nạp `label_meta.csv` đã xác minh từ model input; manual thiếu độ khó nằm trong `unspecified` |

Lưu file phân tích cùng commit, run ID và checksum manifest của model input đã dùng. `feature_analysis` in thống kê ra stdout, không tự xác minh chuỗi manifest; dùng đúng ba bảng đã được `prepare_model_input` và `run_tv3` kiểm tra. Không trình bày thống kê train như thống kê toàn corpus hoặc dùng test để lựa chọn feature.

## Metadata reference sau deduplication

Catalog và pairing hợp nhất các field bổ sung của reference có cùng publication và arXiv ID. Nhờ đó tác giả ở một dòng và ngày nộp ở dòng khác cùng đóng góp vào feature author/year. Danh sách tác giả xung đột không được nối; các giá trị xung đột được chọn bằng quy tắc tất định và ghi đầy đủ trong warning để rà lại. Xem [quy tắc và thứ tự tạo lại artifact](../../README.md#tạo-lại-artifact-sau-khi-sửa-deduplication). Khi metadata reference thay đổi, tạo lại cả pairs không mask và có mask trước khi đánh giá ảnh hưởng lên feature.
