# Đối chiếu yêu cầu M3 và Q&A

Rà soát ngày 2026-12-02 trên đề và các bản Q&A do nhóm cung cấp. Tài liệu này ghi cách áp dụng yêu cầu vào code và nơi kiểm thử; không công bố kết quả thực nghiệm trên corpus của nhóm.

## Nguồn đã đọc

Đề gồm `crawling.md`, `parsing.md`, `matching.md`; Q&A gồm ba CSV `[IntroDS] QA Replies - 2627-1 - Milestone N.csv` với N = 1, 2, 3. Các checksum dưới đây nhận diện đúng bản đã rà, không chứng minh một bản Q&A tải sau đó có cùng nội dung. Repo không sao chép toàn bộ CSV vào source.

| Bản nguồn | SHA-256 |
|---|---|
| `crawling.md` | `ec3b549cc76193cb4f06ca5bb2047c0b84d6eefaa744fff9b6ca21eb5a8d326a` |
| `parsing.md` | `90af16066ba02af45a81676efe778db715062122a7ee359afd98040428073edf` |
| `matching (1).md` (bản đề M3 được gửi để rà soát lần này) | `a90ea143e290e824fd6fe7fb17e7fae32d5532017a0fd1f2f6b2c548430cec92` |
| Q&A Milestone 1 | `a312bb13acf8ffae554f18d109632f85f8fc46a1a1de8a6260c782784eedbe8c` |
| Q&A Milestone 2 | `f71f03806db6566fd49b717ac1e66efdd2b45f8083de7860399ac315040797ed` |
| Q&A Milestone 3 (STT 1–11) | `25d33492dc21f86e59ed5fbf78060d7b0b74c1c816ed49b790314f0652da1981` |

Checksum `matching.md` từng được ghi trong bản rà cũ là `36c44fd514b43908b9dbcf90f8fa9a0931ffb7ceb0fa68951c5abc2c86ab819e`, **khác** file `matching (1).md` được gửi lần này. Bảng trên chỉ nhận diện chính xác file mới đã đọc; không khẳng định hai bản đề là giống hệt nhau. Checksum Q&A M1 và M2 giữ nguyên từ lần rà trước, không xác minh lại byte của hai CSV đó trong lần cập nhật này.

Đề công khai: [M1](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/crawling/), [M2](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/parsing/), [M3](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching/). CSV M3 được kiểm tra trực tiếp có **STT 1–11**. STT 4 gồm bảy ý (4.1–4.7), STT 8 gồm hai ý (8.1–8.2), STT 11 gồm ba ý (11.1–11.3). Những số này là số thứ tự câu hỏi của CSV, không phải điều khoản mới của đề.

## Quyết định theo đề và phản hồi của thầy

| Yêu cầu/điểm cần phân biệt | Nguồn | Cách áp dụng và vị trí kiểm tra |
|---|---|---|
| Mỗi thành viên chọn ít nhất 5 publication manual; mỗi paper ít nhất 20 cặp match, tổng ít nhất 100 | Đề M3; Q&A M3 STT 1, 4.1 | `contracts.check_manual_quota`, `labeling.run_labeling`; quota tính theo owner, không gộp đủ 5 paper cho cả nhóm |
| Entry không tìm được reference tương ứng không thuộc Q; paper manual không được dùng cho auto | Q&A M3 STT 4.1–2 | `labels` chỉ chứa các cặp match dương. Registry manual/auto độc lập với số nhãn; `contracts`, `labels`, `experiments` kiểm tra giao nhau và owner |
| Auto ít nhất 10% số publication ngoài manual; chia tập chung toàn nhóm, không có mức match tự động tối thiểu do thầy đặt | Đề M3; Q&A M3 STT 4.3–4.4, 8.2 | `contracts.auto_quota` dùng `ceil(0.10 × (assigned − manual))` theo thành viên. `split_publications` chia ở publication level; `min_auto_eval_labels=10` là ngưỡng đánh giá **do nhóm chọn**, không phải yêu cầu từ thầy |
| Gán nhãn auto bằng quy tắc xác định trước khi train | Q&A M3 STT 4.4 | `auto_rule_v7` trong `labels` dùng metadata từ pairing; không lấy predictions của model làm nhãn. Model loại các cột `auto_*` khỏi features |
| Ứng viên chỉ từ references của chính publication; dưới 5 ứng viên thì điền null | Đề M3; Q&A M3 STT 4.5 | `features.validate_pairs`, kiểm tra ma trận trong `labels`/`model`, `predict_top5`, final checker |
| Phân biệt external knowledge với mô hình fit trên corpus của nhóm | Đề M3, phần đánh giá; Q&A M3 STT 4.6 | Gọi API ngoài hoặc tải corpus/pretrained model ngoài được xem là external knowledge và các phương pháp này được chấm riêng. Nhóm chọn pairing, labeling và model trên CPU với dữ liệu M1/M2 cục bộ, không gọi API ngoài trong matching |
| Hai cách xuất predictions (`all_entries` hoặc `labeled_only`) đều được chấp nhận | Đề M3, phần predictions; Q&A M3 STT 8.1 | Nhóm **chọn** `scope=all_entries` cho bản chính thức: entry chưa có nhãn có ground truth null và không thuộc Q. `labeled_only` là phương án cũng được thầy chấp nhận, nhưng pipeline hiện chỉ hỗ trợ nó khi preview |
| Dùng pipeline/split chung; mỗi thành viên chỉ host predictions thuộc dải ID của mình và tự nộp link | Q&A M3 STT 2, 5, 9 | `pipeline --member` trích theo assignments đã xác minh từ labeling; `partition` dùng lại từ splits đã pool toàn nhóm; không tự thay chủ ID khi export |
| Hạn Dataset/Poster được dời thêm một tuần; link dataset có thể được cập nhật dữ liệu cho tới hạn poster | Q&A M3 STT 6 | Không hardcode hoặc suy ra ngày hạn mới từ email cũ; xác nhận mốc cụ thể trên Moodle khi nộp |
| Thí nghiệm che ID là kết quả phụ, kết quả chính không mask | Q&A M3 STT 7 | `experiments.mask` báo riêng; `run_tv3` chọn model/dự đoán chính thức từ pairs gốc |
| Nhóm được tự chọn định dạng gán nhãn trung gian, định dạng nộp vẫn là Parquet | Q&A M3 STT 4.7 | CSV manual và Parquet labels của pipeline là lựa chọn của nhóm; không bắt buộc JSONL |
| Có thể dùng nhiều phương pháp khác nhau, chọn đóng góp nổi bật để trình bày poster | Q&A M3 STT 3; đề M3 phần poster | Mô tả feature engineering, baseline, model, phân tích; không trình bày tất cả kỹ thuật như yêu cầu cứng |
| M3 không có report hoặc Jupyter Book riêng; phải trình bày trong README và poster | Q&A M3 STT 10 | README ghi quy trình và phân tích; poster chọn các kết quả quan trọng; không nhầm với báo cáo M1/M2 |
| Mở rộng candidate bằng các ref không có arXiv ID được phép làm thí nghiệm chính ngang với arXiv-only; có thể dùng S2 ID trong predictions nếu Dataset Card nói rõ; bảng references cuối vẫn chỉ gồm arXiv ID | Q&A M3 STT 11.1–11.3 | Đây là **phương án được phép**, không bắt buộc. Code chính hiện vẫn arXiv-only và checker yêu cầu candidate là base arXiv ID thuộc references của paper; muốn nộp kết quả ứng viên mở rộng cần thiết kế, ghi chú card và kiểm tra riêng, không thể dùng nguyên checker hiện tại |
| `ref_submission_date` được phép dùng ngày xuất bản S2 | Q&A M1 STT 19 | `features` giữ năm hợp lệ đã cung cấp. Luật v7 chỉ dự phòng bằng năm arXiv khi ngày thiếu/không đọc được; không ghi đè chỉ vì khác năm arXiv |
| Hợp nhất field bổ sung khi dedup references; export đúng schema M1/M2/M3 | Đề M2 và M3 | `reference_dedup.merge_reference_rows`, checksum snapshot trong pairing/labeling/export; `check_dataset` kiểm tra schema, khóa, FK và hierarchy |
| Hierarchy là cây theo từng publication/version; mỗi node không phải root có đúng một parent phân biệt | Đề M2, mục Hierarchy Construction và ví dụ lưu hierarchy qua các phiên bản | `check_dataset` chặn nhiều parent trong cùng `(arxiv_id, version, element_id)`; cùng element được dùng lại với parent khác ở phiên bản khác vẫn hợp lệ |

Phản hồi ở STT 4.3 có chỗ lặp tên pool trong phần mô tả; cách triển khai được đối chiếu với đề và STT 4.4, không suy ra rằng manual được phép xuất hiện trong auto. Đề gốc có mô tả all-negative rows nhưng STT 4.1–2 trả lời trực tiếp về sample hợp lệ trong Q; pipeline áp dụng lời làm rõ này và không coi heuristic abstention là nhãn âm đã xác minh.

### Hierarchy và deduplication qua các phiên bản

[Đề M2](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/parsing/) yêu cầu dựng cây cho từng phiên bản của publication, đồng thời dùng một kho `elements` chung để khử trùng nội dung qua các phiên bản. Vì vậy root document không có parent; mỗi node còn lại phải có đúng một `parent_id` phân biệt khi cố định cả `arxiv_id` và `version`.

Cùng `element_id` có thể nối với các parent khác nhau **giữa các phiên bản**. Ví dụ trong đề, câu `2310-12345#s1` được dùng ở phiên bản 1 dưới `2310-12345#h1` và ở phiên bản 2 dưới `2310-12345#h2`. Hai cạnh này hợp lệ vì thuộc hai phiên bản. Nếu cả hai cạnh thuộc cùng một phiên bản thì node có hai parent và final checker phải báo lỗi.

Trong [validator M2](../../m2/src/parsing/validation.py), `_check_graphs` nhóm cạnh theo publication rồi theo version và phát hiện `multi_parent` khi một child có hơn một parent phân biệt. M2 và final checker M3 đều coi trường hợp này là **lỗi**; M2 cũng coi cạnh trùng trong cùng version (`duplicate_edge`) là lỗi. Self-loop và cycle được kiểm tra riêng. Phiên bản không có TeX được phép không có dòng M2, không bị buộc tạo node giả. Publication được giao nhưng không tham gia matching cũng có thể không có dữ liệu M2; publication thuộc splits matching phải có ít nhất một entry BibTeX.

## Lựa chọn của nhóm

- Mỗi thành viên góp một paper mỗi pool vào valid và một paper mỗi pool vào test; paper còn lại vào train. Đây là cách cụ thể hóa split chung.
- `--min-auto-eval-labels=10` là ngưỡng chất lượng do nhóm chọn cho auto valid/test. Q&A M3 STT 8.2 **không yêu cầu tối thiểu số entry match trên mỗi paper auto**; ngưỡng này có thể làm nhóm không chọn được một số paper hợp lệ. Manifest ghi ngưỡng đã dùng.
- `--auto-strategy match_rate`, cận dưới Wilson và thứ tự phá hòa là chiến lược chọn paper của nhóm. Phải báo thiên lệch chọn paper dễ; MRR trên nhãn auto không phải đánh giá độc lập của luật tạo nhãn.
- Group CV trên train chọn siêu tham số/model; valid và test dùng để báo cáo. Bootstrap theo paper là cách nhóm ước lượng độ bất định. Không điều chỉnh features bằng kết quả test.
- Core matching hiện dùng RapidFuzz, scikit-learn và LightGBM trên CPU với corpus của nhóm. Không sử dụng external knowledge là lựa chọn của nhóm; đề không cấm các phương pháp đó mà quy định chấm riêng.
- `difficulty` là metadata do người rà cung cấp. Không có quy tắc từ thầy trong bản Q&A này để tự suy ra easy/hard; thiếu giá trị được báo là `unspecified`.
- `all_entries` cho final predictions và candidate arXiv-only là **lựa chọn hiện tại**, không phải hai giới hạn duy nhất mà Q&A cho phép (STT 8.1, 11). Mô hình mở rộng có ID S2 cần thí nghiệm và contract xuất dữ liệu riêng trước khi áp dụng.

## Các lỗi xác nhận được và regression tests

| Lỗi trước rà soát | Hành vi đã sửa | Kiểm thử |
|---|---|---|
| Bỏ bớt ứng viên/query có thể tạo false positive hoặc che thiếu dữ liệu khi labeling | Kiểm tra đầy đủ ma trận ứng viên của paper được chọn bằng query keys và số ứng viên catalog độc lập | `test_labeling_requirements.py` |
| Ngày S2 hợp lệ khác năm arXiv bị thay bằng năm arXiv | Giữ ngày được cung cấp, thu hẹp fallback; tăng phiên bản luật lên v7 và từ chối manifest cũ | `test_features.py`, `test_labels.py`, `test_labeling_requirements.py` |
| Publication có nhãn thiếu split bị loại âm thầm khỏi mẫu số MRR | Cả evaluator tham chiếu và evaluator production báo lỗi; nhãn ground truth rỗng cũng bị từ chối | `test_evaluate.py`, `test_contract_requirements.py` |
| CSV độ khó từ lượt khác có thể làm sai báo cáo easy/hard | Liên kết checksum từ labeling qua model/export; kiểm tra key/owner; giữ nhóm `unspecified` | `test_run_tv3.py`, `test_prepare_model_input.py`, `test_export.py` |
| Assignment thay sau labeling làm thay đổi dữ liệu xuất theo thành viên | Xác minh toàn bộ assignments trước khi chọn ID và ghi digest vào export manifest | `test_export.py` |
| Dữ liệu gốc dùng tạo mask đổi nhưng các feature vẫn bằng nhau | Xác minh raw snapshot trước/sau sinh mask, ngoài kiểm tra các feature | `test_prepare_model_input.py` |
| Final checker nhận hierarchy sai version, self-loop/cycle hoặc node có nhiều parent trong cùng phiên bản; bỏ sót nullability/prefix legacy | Kiểm tra schema đầy đủ, ID prefix và cấu trúc cây mỗi publication/version; cho phép cùng element có parent khác giữa các phiên bản, không buộc tạo node cho phiên bản thiếu TeX | `test_export.py` |
| Checker bỏ sót paper bị xóa hết predictions hoặc bị xóa đồng thời toàn bộ BibTeX và predictions | Bắt buộc splits độc lập khi kiểm tra chính thức; mỗi paper trong splits thuộc phạm vi kiểm tra phải còn BibTeX; đối chiếu membership, partition và predictions của mọi entry BibTeX | `test_export.py`, `test_snapshot_pipeline.py` |
| Checker chấp nhận cùng một ID sai định dạng trong references và predictions vì chỉ kiểm tra membership | Dùng bộ kiểm tra base ID của M1 cho ID nguồn, các bảng xuất và ID dự đoán khác null; giữ hỗ trợ legacy, null theo schema và reference ngoài dải được giao; kiểm tra cú pháp offline | `test_export.py` |
| Packet có fingerprint nhưng labeling cho phép bỏ BibTeX, gây lỗi import mơ hồ và thiếu bằng chứng xác minh | Runner/CLI bắt buộc BibTeX; legacy import phải chọn tường minh và không có fingerprint; manifest ghi việc kiểm tra snapshot/fingerprint, export yêu cầu đã xác minh | `test_labels.py`, `test_labeling_requirements.py`, `test_export.py` |

Các file test nằm trong [`m3/tests`](../tests). `test_snapshot_pipeline.py` kiểm tra luồng writer thực từ catalog đến export bằng dữ liệu tổng hợp; các test export còn kiểm tra streaming Hugging Face khi cài phụ thuộc tương ứng. Chạy `python -m pytest -q m3/tests` và `python -I m3/src/contracts.py` từ root repo.

## Tạo lại artifact và chốt kết quả thật

Thay đổi v7 ảnh hưởng nhãn auto, nên không tái sử dụng pairs/model/metrics từ v5 hoặc v6. Luật v7 giữ thay đổi fallback exact-title của v6 và bổ sung cách dùng ngày S2 đã xác minh trong Q&A. Từ snapshot đã xác minh, tạo lại pairing không mask, labeling, model input và các mức mask, training/evaluation rồi export vào các thư mục mới. Nếu catalog được tạo trước bản sửa deduplication, tạo lại catalog trước pairing. CSV manual chỉ được tái dùng sau khi kiểm tra fingerprint và đối chiếu các reference bị thay đổi.

Repo chưa kèm corpus chính thức và nhãn manual đã rà để đo lại coverage, MRR hay phân bố easy/hard. Test đạt xác nhận các hành vi được kiểm tra; không xác nhận chất lượng nhãn hay kết quả thực nghiệm của cả corpus. Dùng các artifact thật có checksum để hoàn thiện README, FEATURES và poster theo [hướng dẫn thí nghiệm](EXPERIMENTS.md).
