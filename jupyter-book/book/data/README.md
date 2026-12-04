Thư mục này chứa dữ liệu tóm tắt để Book tính bảng và biểu đồ khi build.
Code cell không gọi crawler, API hoặc đọc corpus ngoài repo.

| Nguồn | Phạm vi sử dụng |
|---|---|
| `corpus_results/` | JSON/CSV theo snapshot từng range cho kết quả M1 và M2; contract ở `corpus_results/README.md` |
| `corpus_results/evidence/` | State/retry đã đối chiếu ID, nguyên nhân và checksum; không thay thế corpus hoặc output parser |
| `m1_colab_time_ram.json` | Benchmark M1 Colab CPU, schema 2; bốn tập 5.000 ID, wall time theo giây và RSS theo byte |
| `evaluation_benchmarks.json` | Số đo từng run pilot M1, với commit nguồn và điều kiện thực nghiệm riêng |
| `label_audit/` | Replay rule trên manual, không phải kết quả model hoặc đánh giá toàn auto pool |
| `m3/model_results/` | Report model toàn nhóm, split, test-entry ranks và checksum nguồn; MRR/CI đã tính lại từ predictions, tách khỏi replay nhãn và kiểm định dataset cuối |
| `m2_profiling.json` | Profiling byte nguồn trên bốn snapshot local, giữ mẫu số và nguồn riêng với QA corpus |
| `m3/ablation_lgbm/` | Phân nhóm 23 đặc trưng và ablation LightGBM trên tập matching toàn nhóm, dùng tại chương đặc trưng và thí nghiệm M3 |
| `m3/robustness_eval/` | Che title, author, ID và các tổ hợp trên title baseline, LR, LightGBM; cùng split và candidate pool |
| `benchmarks/` | Benchmark M2 Colab CPU, schema 2; mẫu bốn tập ID và hướng dẫn điền số liệu trong `benchmarks/README.md` |
| `m1_preserve_summary.json`, `m2_qa_report.json` | Pilot offline 60 publication/94 version, không cộng vào kết quả toàn range |

Mỗi phép đo giữ phạm vi, mẫu số và định nghĩa chỉ số tương ứng. Lỗi thu thập M1
đã xác nhận được phân loại `upstream_failed` trong bảng kết quả đầu–cuối M2;
trạng thái này không tạo một attempt parser hoặc version không có nguồn.
Hai bộ benchmark Colab dùng ô `null` cho giá trị chưa đo, không suy từ máy khác.

Raw archive, corpus và log được giữ ngoài `data/`; chỉ công bố bảng tóm tắt,
coverage và checksum cần cho tái lập. Range chưa có nguồn giữ trạng thái pending,
không mã hóa số liệu chưa biết bằng 0. Các artifact nguồn/profiling/feature hoặc
model chỉ được dùng trong phạm vi đã xác minh, không suy kết quả từ việc code
có hỗ trợ chức năng đó.
