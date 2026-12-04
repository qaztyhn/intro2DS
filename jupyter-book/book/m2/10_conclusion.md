---
title: 10. Kết luận và giới hạn
short_title: 10. Kết luận
label: m2-10-conclusion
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

# 10. Kết luận và giới hạn

## 10.1. Kết quả của luồng xử lý

Pipeline M2 xử lý theo publication, từ adapter M1 đến ba bảng `elements`, `hierarchy`, `bibtex`. Thu gom dựa trên root và dependency giới hạn nội dung theo đường nguồn được xác định. Hợp nhất bibliography trước hierarchy cung cấp mapping citation key cho bước chuẩn hóa. Element dedup đối chiếu exact `(kind, content)` nhưng giữ các occurrence trong một version riêng để không tạo nhiều parent cho một node; các ID phù hợp được dùng lại qua version, còn root riêng theo version.

Các ca không có source, không xác định được root, dependency thiếu và điều kiện chưa giải được có trạng thái/diagnostics riêng. Thiết kế này giúp tách nội dung đã xử lý được khỏi phần còn bất định, thay vì coi mọi output có dòng dữ liệu là hoàn tất. Chi tiết triển khai được nối trong [pipeline.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/pipeline.py).

## 10.2. Diễn giải đầu ra theo phạm vi kiểm tra

`ok` và `partial` mô tả chất lượng xử lý theo policy của parser. `partial` có thể còn phần khai thác được, nhưng phải xem diagnostics theo tác vụ; có document root chưa đủ để xác nhận đã có thân bài hoặc bibliography. `no_tex` và version lỗi vẫn nằm trong coverage, không được loại khỏi phạm vi chỉ vì không có dòng bảng.

Validator xác nhận những điều kiện được kiểm tra về schema, ID, khóa tham chiếu và cây. Một cây hợp lệ vẫn có thể thiếu nội dung do nguồn hoặc macro không được hỗ trợ. `multi_parent` và `duplicate_edge` trong cùng publication/version là vấn đề cấu trúc; không giải thích chúng như kết quả bình thường của dedup. Cùng element có parent khác giữa hai version vẫn có thể hợp lệ.

Các bảng định lượng theo snapshot nằm tại [chương 8](08_results_qa.md).
Tổng hợp publication sử dụng cùng nguồn dữ liệu với chương đó:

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
    "Có output ok/partial": summary["m2_usable"], "Usage success rate": summary["m2_usage_rate"],
    "no_tex": summary["m2_no_tex"], "Lỗi/bị chặn/upstream": summary["m2_failed"],
    "Thiếu kết quả": summary["m2_missing"], "Strict ok": summary["m2_ok"],
    "partial": summary["m2_partial"],
    "Strict ok rate": summary["m2_ok"] / summary["assigned"] if summary["m2_ok"] is not None else None}],
    percent=["Usage success rate", "Strict ok rate"]))
```

Tỷ lệ toàn nhóm lấy tổng tử số chia tổng ID được giao, không lấy trung bình
các tỷ lệ đã làm tròn. `ok` và `partial` được đối chiếu đến từng version của
snapshot đang xét. Phần output có cảnh báo vẫn cần được đánh
giá theo tác vụ; không dùng usage làm tỷ lệ nội dung hoàn chỉnh. Source
profiling và benchmark giữ artifact, mẫu số và điều kiện đo riêng.

## 10.3. Các giới hạn ảnh hưởng dữ liệu

| Ca xử lý | Cách hệ thống biểu diễn | Hệ quả cần đọc đúng |
|---|---|---|
| PDF-only hoặc nguồn `/src/` 404 xác nhận | Version rỗng, provenance phân biệt nguyên nhân | Không có element không có nghĩa parser bỏ quên version |
| Nhiều root hợp lệ | Evidence review; root choice phải có lý do và khớp asset | Không thể suy root đúng chỉ từ tên file |
| Macro/conditionals ngoài tập hỗ trợ | Giữ chẩn đoán; tách phần active và phần chưa giải | Thu gom tĩnh không bảo đảm tương đương TeX engine |
| Dependency/bibliography thiếu | Giữ nội dung dùng được và diagnostics | Số entry thấp có thể do nguồn thiếu, không chỉ do dedup |
| Metadata/key bibliography mâu thuẫn | Hợp nhất theo policy, lưu trường hợp cần review | Không suy mọi trường hợp gần giống đều là cùng công trình |
| Nội dung trùng nhưng vị trí khác | Giữ ID theo occurrence trong version; đối chiếu để dùng lại ID qua version | Không gộp mọi occurrence vào một node nếu làm mất cấu trúc cây |

## 10.4. Điều kiện dùng đầu ra cho matching

M3 cần snapshot BibTeX nhất quán với nhãn manual và candidate catalog M1. Vì vậy mỗi bản bàn giao cần giữ checksum, phạm vi ID, trạng thái version và kết quả QA. Khi citation key/title thay đổi, phải đối chiếu nhãn theo nội dung thay vì ghép lại chỉ bằng key. BibTeX entry chưa tìm được candidate không tự trở thành nhãn âm.

Thống kê corpus ở chương 8 bao phủ các range được giao. Gói model ở [M3 chương 5](../m3/05_modeling.md) dùng các publication trong registry manual/auto; số entry của model không phải tổng số BibTeX entry của corpus. Tập GT manual được dùng thống nhất cho model và đối chiếu rule tại [M3 chương 3](../m3/03_labelling.md). Precision/recall của rule và MRR của model đo hai nhiệm vụ khác nhau, với mẫu số được trình bày tại [M3 chương 6](../m3/06_evaluation.md).

Lỗi thu thập upstream, lỗi parser và nguồn không có TeX đều nằm trong mẫu số thống kê toàn nhóm ở [chương 8](08_results_qa.md). Phần Time/RAM của parser được đo thống nhất trên Colab CPU tại [chương 9](09_performance.md).
