---
title: 7. Kết luận và phạm vi sử dụng corpus
short_title: 07. Kết luận
label: m1-07-conclusion
execute:
  cache: false
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 7. Kết luận và phạm vi sử dụng corpus

## 7.1. Vai trò của pipeline M1

M1 tạo nguồn đầu vào cho parsing và matching: metadata xác định publication và các version, archive chứa nguồn từng revision, còn Semantic Scholar cung cấp candidate references. Các module discovery, download, extract, references và storage dùng chung hợp đồng dữ liệu; Bounded Pipeline thay cách điều phối để chồng lấp các công việc có giới hạn mà không thay nghĩa của dữ liệu đầu ra.

Nguồn được tổ chức thành ba nhóm có vai trò khác nhau: `m1_source/` là corpus M1, `original_assets/` giữ tài nguyên gốc được chọn, `source/` là đầu vào dẫn xuất cho M2. Inventory, checksum và conversion diagnostics cho phép truy ngược file dẫn xuất về tài nguyên gốc. Giữ riêng các nhóm này giúp đọc đúng số đo dung lượng và đối chiếu những ca không có `.tex` nguyên bản nhưng vẫn tạo được đầu vào parser.

Các số liệu thu thập và thực nghiệm được trình bày ở [kết quả](05_results.md) và [đánh giá cấu hình](06_evaluation.md). Mô tả chức năng ở chương này không thay thế bằng chứng chạy thật: không suy chất lượng corpus hoặc hiệu quả của một cấu hình chỉ từ việc code có hỗ trợ chức năng đó.

```{code-cell} python
:tags: [remove-input]
import sys
from pathlib import Path
from IPython.display import display
for base in [Path.cwd(), *Path.cwd().parents]:
    if (base / "corpus_results.py").is_file():
        sys.path.insert(0, str(base)); break
import corpus_results as cr
ranges, _ = cr.load_ranges()
summary = cr.group_summary(ranges)
display(cr.table([{"Range có số liệu": summary["ranges"], "ID được giao": summary["assigned"],
    "Có bản ghi corpus": summary["m1_observed"], "Hoàn tất nguồn": summary["m1_complete"],
    "Tỷ lệ hoàn tất": summary["m1_complete_rate"], "Version ghi nhận": summary["m1_versions"]}],
    percent=["Tỷ lệ hoàn tất"]))
```

Tổng hợp sử dụng cùng tập dữ liệu với trang kết quả; các bài thu thập thất bại vẫn nằm trong mẫu số toàn nhóm.

## 7.2. Các giới hạn tác động đến dữ liệu

| Tình huống | Cách xử lý | Giới hạn cần giữ khi sử dụng |
|:---|:---|:---|
| HTTP rate limit, timeout, mạng gián đoạn | Pacing và retry có ngân sách; trạng thái lưu theo version/stage | Lỗi attempt không đồng nghĩa paper thất bại; retry không bảo đảm dịch vụ cuối cùng trả đủ dữ liệu |
| Archive hỏng, đường dẫn không an toàn | Kiểm tra archive/path; giữ lỗi và inventory, đánh dấu partial khi phải loại core path | Nguồn còn đọc được chưa có nghĩa đã giữ đủ nội dung của version |
| Nguồn không có TeX | Record `empty` và `NO_TEX_SOURCE` khi extraction xác nhận | Không tự chuyển PDF thành TeX, không bỏ publication khỏi coverage |
| Tài nguyên văn bản không theo đuôi chuẩn | Chọn theo dependency/nội dung có giới hạn và chuyển đổi được hỗ trợ | Heuristic prefix có thể bỏ sót; cần giữ archive và inventory để kiểm tra |
| BBL không chuyển đầy đủ | Giữ BBL gốc, phần chuyển đổi dùng được và diagnostics | Có BibTeX dẫn xuất không chứng minh khôi phục đủ mọi reference |
| Metadata S2 thiếu hoặc mâu thuẫn | Giữ dữ liệu nhận được và trạng thái thu thập, kiểm tra field/ID | Validation schema không chứng minh candidate đúng về mặt học thuật |
| Runtime bị dừng đột ngột | Resume từ record bền vững, kiểm tra cache trước khi dùng lại | Ghi nguyên tử từng tệp không phải giao dịch của cả corpus |

Giữ archive, `original_assets/`, `m1_source/` và `source/` làm tăng chi phí lưu trữ. Tỷ lệ giảm byte corpus không phải tỷ lệ giảm toàn bộ dung lượng đĩa; chi phí chuyển đổi và kiểm định cần số đo cùng phạm vi run.

Các chỉ số parsing, chất lượng nhãn và MRR không được suy từ trạng thái M1 `ok`. `run_status=completed` chỉ mô tả điều phối đã kết thúc. Nguồn extraction `partial` vẫn được giữ kèm diagnostics, nhưng không được tính là hoàn tất nguồn; validator publication hiện tại ghi error `CORE_ASSETS_SKIPPED` và trả `failed`, dù bước kiểm tra manifest có thể chỉ ghi warning.

Các bài kết thúc với lỗi được tính vào nhóm chưa hoàn tất. Nguyên nhân download, extraction và thu thập khác được gộp trong [kết quả thu thập](05_results.md).

## 7.3. Hợp đồng bàn giao sang M2

M2 cần metadata/version, manifest, source dẫn xuất và audit liên quan, không chỉ một thư mục `.tex` tách rời. Adapter hợp version khai báo với version quan sát được để phát hiện thiếu; gathering chọn root, theo đường include đang hoạt động và giữ ca mơ hồ để review. M1 không cần dựng hierarchy nhưng phải giữ provenance đủ để M2 phân biệt nguồn rỗng, nguồn thiếu và nguồn chuyển đổi.

Recovery theo một số version được lưu như subset và không được dùng thay danh sách revision đầy đủ của publication. Khi ghép overlay, dữ liệu gốc, version thay thế và checksum phải đối chiếu được. Đầu vào parser và báo cáo corpus-size cần cùng phạm vi snapshot để tránh trộn byte nguyên bản với byte dẫn xuất.

## 7.4. Hợp đồng bàn giao sang M3

Matching dùng references có arXiv ID trong chính publication và BibTeX chuẩn hóa của M2. Reference không có arXiv ID vẫn có thể được giữ trong corpus nội bộ M1, nhưng không trở thành candidate arXiv-only trong bảng xuất chính. Ngày do S2 cung cấp không mặc định là ngày nộp arXiv.

Metadata candidate có thể thiếu hoặc trộn thông tin của các công trình. Vì vậy bước labeling phải đối chiếu nhiều tín hiệu và snapshot; entry chưa tìm được candidate không tự trở thành nhãn âm. Đây là ranh giới giữa thu thập có cấu trúc ở M1 và xác nhận matching ở M3, được trình bày trong [gán nhãn](../m3/03_labelling.md).

Nguồn: [hợp đồng M1](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/schema.py), [chính sách nguồn và recovery](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/docs/SOURCE_RECOVERY.md), [tích hợp M2](../m2/index.md).
