---
title: 1. Tổng quan phân tích và chuẩn hóa dữ liệu
short_title: 01. Tổng quan
label: m2-index
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 1. Tổng quan phân tích và chuẩn hóa dữ liệu

## 1.1. Bài toán và phạm vi

M1 cung cấp nguồn LaTeX của từng phiên bản cùng metadata và manifest. M2 chuyển nguồn này thành nội dung có cấu trúc: thu gom đúng đường biên dịch, dựng hierarchy, chuẩn hóa văn bản/công thức, trích bibliography và khử trùng qua các phiên bản của cùng publication. M3 dùng bảng `bibtex` đã hợp nhất để đối sánh với `references` của M1; vì vậy lỗi thu gom hoặc hợp nhất citation key có thể ảnh hưởng cả dữ liệu học phía sau.

Theo [đề M2](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/parsing/), cần theo dõi mọi publication và mọi phiên bản M1, kể cả bản không có TeX. Nhóm giữ bản rỗng trong thống kê QA; không tạo nội dung hay root giả để làm tăng độ bao phủ. Đơn vị xử lý là một publication, còn trạng thái chất lượng được lưu đến từng version.

## 1.2. Pipeline tích hợp của nhóm

```{mermaid}
flowchart LR
    A["M1 metadata + manifests + source assets"] --> B["Adapter: hợp danh sách version"]
    B --> C["Gathering từng version"]
    C --> D["Bibliography và hợp nhất citation key"]
    D --> E["Hierarchy + normalization"]
    E --> F["Element dedup qua version"]
    F --> G["elements / hierarchy / bibtex"]
    G --> H["Validation, QA và profiling"]
    C -.-> R["Root review / diagnostics"]
```

`process_publication_detailed` trong [pipeline.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/pipeline.py) nối các công đoạn thay vì yêu cầu chạy từng module rời. Bibliography được hợp nhất trước hierarchy để mapping citation key được áp dụng khi chuẩn hóa `\cite{...}`. Dữ liệu dùng lại giữa version nằm trong kho element chung; cạnh cha–con vẫn gắn version. Lỗi ở một version được ghi lại để tiếp tục các version còn lại; publication không biết version nào cũng phải được báo riêng.

| Công đoạn | Trách nhiệm và bằng chứng giữ lại |
|---|---|
| Adapter | Hợp version trong metadata với thư mục `vN` quan sát được; kiểm tra danh tính/manifest, không phụ thuộc chất lượng references S2 |
| Gathering | Chọn root có bằng chứng, theo include đang hoạt động, ghi tệp đã dùng và cảnh báo dependency |
| Bibliography | Đọc nguồn bibliography được hỗ trợ, hợp nhất field/key qua version; ghi xung đột cần review |
| Hierarchy và chuẩn hóa | Dựng cây từng version; giữ nội dung được hỗ trợ, chuẩn hóa toán và citation; không đưa references vào cây thân bài |
| Dedup và export | Đối chiếu exact `(kind, content)` và occurrence để dùng lại ID qua version; root riêng từng version, xuất cạnh theo version và BibTeX thống nhất |
| QA | Phân biệt kết quả đủ, một phần, nguồn rỗng và lỗi; kiểm tra schema/khóa/đồ thị, giữ provenance |

## 1.3. Đầu ra và ranh giới giữa các milestone

| Bảng | Đơn vị dòng | Vai trò |
|---|---|---|
| `elements` | Element phân biệt trong một publication, có thể dùng chung nhiều version | `element_id`, `arxiv_id`, `kind`, `content` |
| `hierarchy` | Quan hệ node–parent trong một version | `arxiv_id`, `version`, `element_id`, `parent_id` |
| `bibtex` | Entry sau hợp nhất trong một publication | Citation key, loại entry, title, authors, year, DOI, journal, URL |

Root không có parent. Một element có thể gắn với parent khác ở các version khác nhau; hai parent phân biệt cho cùng node trong cùng version là lỗi cấu trúc. Các bảng cuối không thay thế manifest và QA nội bộ: không có dòng element chưa đủ để kết luận version đã được xử lý hay bị bỏ sót. Cách dựng cây được mô tả trong [chương 4](03_hierarchy.md); schema và kiểm tra sáu bảng xuất cuối thuộc [M3](../m3/07_dataset.md).

## 1.4. Cách đọc số liệu và mức bằng chứng

Các kết quả theo range được đọc từ `data/corpus_results/` tại [chương 8](08_results_qa.md), với mẫu số thống nhất theo ID và version. Pilot kiểm tra chức năng không được gộp vào corpus toàn range hoặc dùng thay số đo trên corpus đó. [Profiling](07_profiling.md) khảo sát cấu trúc đầu vào từ artifact riêng; nó không thay thế trạng thái xử lý, validator hay benchmark parser.

Trạng thái publication được tổng hợp từ từng version trong processing report,
đối chiếu với root và hierarchy của các bảng xuất. Mẫu số toàn nhóm giữ cả
publication không có TeX, lỗi và thiếu kết quả; strict `ok` được tách khỏi
usage `ok + partial`.

Lỗi thu thập M1 khiến parser không có đầu vào được tính là lỗi upstream trong kết quả đầu–cuối. Các lỗi parser và trạng thái `no_tex` vẫn giữ phân loại riêng.

## 1.5. Bố cục báo cáo

- [2. Khảo sát dữ liệu đầu vào](07_profiling.md).
- [3. Thu gom nguồn nhiều tệp](02_gathering.md).
- [4. Xây dựng cây cấu trúc](03_hierarchy.md).
- [5. Chuẩn hóa dữ liệu](04_standardization.md).
- [6. Trích xuất và hợp nhất tài liệu tham khảo](05_bibliography.md).
- [7. Khử trùng phần tử và lược đồ dữ liệu](06_element_dedup.md).
- [8. Kết quả phân tích và chất lượng dữ liệu](08_results_qa.md).
- [9. Đánh giá hiệu năng](09_performance.md).
- [10. Kết luận và giới hạn](10_conclusion.md).
