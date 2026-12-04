# Dữ liệu benchmark Colab

Hai file đầu vào dùng chung schema phiên bản 2:

- M1: `book/data/m1_colab_time_ram.json`.
- M2: `book/data/benchmarks/m2_results.json`.

Giữ đủ bốn phần tử trong `runs`, ứng với `24120027`, `24120046`, `24120058`,
`24120085`. Mỗi phần tử có `input_count: 5000`. Chỉ dùng phép đo trên
**Google Colab CPU**; trường `environment` giữ giá trị `Google Colab CPU`.

Điền số thực đo vào dòng của range tương ứng. Mẫu M1:

```json
{
  "member": "24120046",
  "input_count": 5000,
  "wall_seconds": null,
  "rss_peak_bytes": null,
  "paper_arxiv_id": null,
  "paper_wall_seconds": null,
  "discovery_wall_seconds": null,
  "rss_mean_bytes": null,
  "disk_peak_bytes": null,
  "output_bytes": null
}
```

- `wall_seconds`: thời gian đầu–cuối, đơn vị giây; phạm vi công đoạn ghi tại trang benchmark của từng milestone.
- `rss_peak_bytes`: RSS cực đại của cây tiến trình trong cùng khoảng đo, đơn vị byte.
- `paper_arxiv_id`, `paper_wall_seconds`: ID và thời gian thực đo đầu–cuối của một publication; chỉ M1. Không lấy trung bình toàn range để điền thời gian đo riêng này.
- `discovery_wall_seconds`: thời gian discovery được đo riêng; chỉ M1. Ghi rõ cách đo trong metadata nếu discovery chạy đồng thời với các stage khác.
- `rss_mean_bytes`: RSS trung bình trong cùng cửa sổ với RSS cực đại; chỉ M1. Lấy từ mẫu đo, không suy từ peak. Khi ghép nhiều phiên, cân theo thời gian lấy mẫu.
- `disk_peak_bytes`: dung lượng cực đại của workspace dữ liệu pipeline trong lúc chạy, gồm cả file tạm; chỉ M1. Không suy ra từ kích thước ZIP hoặc đầu ra cuối.
- `output_bytes`: M1 là tổng byte corpus cuối; M2 là tổng byte các file Parquet công khai `elements`, `hierarchy`, `bibtex`, cộng mọi shard của ba bảng này. Không cộng `hierarchy_internal`, ZIP hoặc file tạm vào đầu ra M2.
- Giá trị chưa đo là `null`, không điền `0`, không suy số đo từ máy khác hoặc pilot nhỏ.
- Nếu giữ mốc tham khảo theo tỷ lệ đã được xác nhận, liệt kê tên trường trong `estimated_fields` và ghi căn cứ trong `reported_values`. Bảng và biểu đồ đánh dấu `≈`; việc xác nhận mốc tham khảo không tạo thêm log đo độc lập.

M2 sử dụng `member`, `input_count`, `wall_seconds`, `rss_peak_bytes` và
`output_bytes`. Trung bình giây/bài của cả hai milestone được tính tự động bằng
`wall_seconds / input_count`; không cần lưu thêm một giá trị trung bình dễ lệch
với tổng thời gian. Chỉ số này không thay cho thời gian một bài đo riêng khi
pipeline chạy song song.

Sau khi điền JSON, build lại Book. `colab_benchmarks.py` tự tạo hai bảng (thời
gian và tài nguyên) cho bốn range cùng hai biểu đồ tương tác có các khung đơn vị
riêng. Những chỉ số cùng đơn vị được ghép cột cạnh nhau, không chồng cột;
giá trị thiếu không trở thành cột bằng 0. Không cần sửa code trang khi có số mới.
Không đổi tên trường hoặc chia trước đơn vị giờ/MiB trong JSON: helper thực
hiện phép đổi đơn vị khi hiển thị.
