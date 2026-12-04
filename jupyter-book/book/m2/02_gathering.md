---
title: 3. Thu gom nguồn nhiều tệp
short_title: 03. Thu gom nguồn
label: m2-02-gathering
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 3. Thu gom nguồn nhiều tệp

## 3.1. Vì sao cần thu gom theo đường biên dịch

Một archive có thể chứa bản nháp, template và nhiều tệp TeX không tham gia tài liệu chính. Nối tất cả `.tex` sẽ đưa cả nội dung không dùng vào hierarchy, đồng thời có thể nhân đôi bibliography. Nhóm bắt đầu từ root có khai báo `\documentclass`, theo các dependency đang hoạt động rồi mới chuyển văn bản sang parser. Đây là thu gom tĩnh có giới hạn, không chạy TeX engine và không khẳng định tái tạo chính xác PDF cho mọi package.

## 3.2. Từ M1 đến từng version

[`load_versions`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/m1_adapter.py) nhận thư mục corpus canonical có `papers/`. Nó hợp version trong metadata với các thư mục `versions/vN` hợp lệ trên đĩa, sắp theo số version; manifest thiếu/hỏng được biểu diễn bằng trạng thái lỗi thay vì bỏ version khỏi danh sách. Không chỉ đọc phiên bản mới nhất và không tự đặt `v1` khi không biết version.

Adapter đọc metadata và manifest hẹp của M1, không yêu cầu `references.json` phải đọc được. Nhờ đó, lỗi S2 không làm loại một nguồn TeX vẫn sử dụng được. Ngược lại, source chưa tải/chưa trích xuất hợp lệ không được coi như nội dung rỗng thành công. Danh tính ID/version, đường dẫn trong manifest và symlink được kiểm tra trước khi đọc.

| Nguồn M1 | Cách gathering hiện tại xử lý |
|---|---|
| Tải thành công, `empty` với `NO_TEX_SOURCE` | `no_tex`, không sinh text/hierarchy giả |
| `/src/` trả 404 xác nhận (`NOT_FOUND`/`SOURCE_404`) | `no_tex`, giữ cảnh báo `SOURCE_404` để phân biệt với PDF-only tải được |
| Tải lỗi khác hoặc extraction chưa sẵn sàng | `failed`, ghi nguyên nhân |
| Trích xuất một phần nhưng còn core TeX | Thử xử lý phần dùng được, giữ chẩn đoán mất core asset |
| M1 ghi skipped | Giữ `skipped` với nguyên nhân |

## 3.3. Chọn root có bằng chứng

Logic thực thi nằm trong [`gathering.py`](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/gathering.py), gồm các bước:

1. Chỉ xét asset được khai báo trong nguồn M1; không tìm tùy ý ngoài source root. Dùng thông tin asset/document và compilation hint nếu có để thu hẹp tệp cần xét.
2. Quét khai báo root đang hoạt động. Khai báo trong comment, verbatim, định nghĩa macro hoặc nhánh điều kiện đã biết là false không tạo root.
3. Nếu compilation hint chỉ ra đúng một toplevel và đó là root hợp lệ, dùng root này. Khi có nhiều root nhưng không có nhiều toplevel được khai báo tường minh, đồ thị dependency có thể loại root chỉ là tệp được include bởi root khác.
4. Nếu vẫn không có một root duy nhất, trả `NO_ROOT` hoặc `AMBIGUOUS_ROOT` và lưu evidence cho review. Không chọn theo tên `main.tex` hay chọn tùy ý root đầu tiên.
5. Người rà có thể cung cấp `root_file` và `reason` qua root choices. Root được chọn vẫn phải là root đang hoạt động trong manifest; lựa chọn không khớp snapshot bị từ chối. Cảnh báo lựa chọn được giữ trong provenance.

Chọn root bằng graph hoặc cấu hình không đồng nghĩa parser đã chạy trọn vẹn. Sau gathering, pipeline phân loại tác động của diagnostics; cảnh báo chỉ mang thông tin và cảnh báo làm thiếu nội dung không nhất thiết có cùng mức ảnh hưởng.

## 3.4. Mở rộng include và chọn bibliography

Các directive literal được hỗ trợ gồm `\input`, `\include` và các biến thể `\import`, `\subimport`, `\inputfrom`, `\includefrom`. Bộ phân giải thử đường dẫn khai báo chính xác theo thư mục tệp gọi, thư mục root và source root; khi chưa có match mới thử bổ sung phần mở rộng thích hợp. Chỉ chấp nhận một đường dẫn phân biệt. Dùng `..` chỉ hợp lệ khi sau chuẩn hóa vẫn ở trong source root.

Với `\subfile`/`\subfileinclude`, code hỗ trợ dạng literal có một `\documentclass{subfiles}` và một cặp `\begin{document}`/`\end{document}` hợp lệ: chỉ mở rộng phần thân, đồng thời đọc khai báo bibliography liên quan trong preamble. Cấu trúc không thuộc dạng này nhận `UNSUPPORTED_SUBFILE`, không được coi là đã mô phỏng đầy đủ package subfiles.

Include được thay tại vị trí gọi và theo thứ tự gặp. Một tệp xuất hiện hai lần có thể được mở rộng hai lần; danh sách `included_files` chỉ ghi lần thăm đầu. Đây chưa phải dedup nội dung. Stack của đường gọi phát hiện cycle; dependency thiếu hoặc mơ hồ giữ lệnh chưa giải được cùng cảnh báo, thay vì tự tạo văn bản thay thế.

`\includeonly` literal giới hạn các `\include` được mở rộng. Comment `%` thường được bỏ cùng ký tự xuống dòng; `\%` và vùng literal được bảo vệ. `\iftrue`, `\iffalse` và cờ `\newif` có giá trị biết trước được theo dõi theo thứ tự, kể cả qua tệp include; scope cục bộ được khôi phục. Điều kiện phụ thuộc macro/package không biết được giữ để chẩn đoán, không nối cả hai nhánh thành thân bài. Phần `active_latex` tách vùng chưa giải để công đoạn sau không mặc nhiên coi đó là nội dung đang hoạt động.

Tài nguyên `.bib` chỉ được chọn khi được gọi từ đường TeX đang hoạt động bằng `\bibliography`/`\addbibresource`. Code còn hỗ trợ BBL gắn với nguồn được khai báo và bibliography bổ sung có provenance; không gom mọi `.bib`/`.bbl` trong archive. `thebibliography`/`\bibitem` được chuyển cho bộ trích bibliography; loại references khỏi hierarchy là trách nhiệm của công đoạn hierarchy. Chi tiết ở [chương 6](05_bibliography.md).

## 3.5. Ví dụ nhỏ: tệp nào thực sự được dùng?

```text
main.tex       documentclass + input{sections/intro} + bibliography{refs}
sections/intro.tex     văn bản đang dùng
unused_draft.tex      bản nháp không được include
refs.bib              bibliography được gọi
unused_refs.bib       bibliography không được gọi
```

Trong ví dụ này, text gathered đến từ `main.tex` và `sections/intro.tex`; bibliography là `refs.bib`. Hai tệp unused không được đưa vào chỉ vì cùng thư mục. Bảng sau được dựng từ ví dụ khai báo lúc build, không phải thống kê corpus.

```{code-cell} python
:tags: [remove-input]
import pandas as pd
from IPython.display import display
example = [
    ("main.tex", "Root", "Text"),
    ("sections/intro.tex", "Được input từ root", "Text"),
    ("refs.bib", "Được bibliography gọi", "Bibliography"),
    ("unused_draft.tex", "Không reachable", "Không dùng"),
    ("unused_refs.bib", "Không được gọi", "Không dùng"),
]
display(pd.DataFrame(example, columns=["Tệp", "Bằng chứng", "Đầu ra"]).style.hide(axis="index"))
```

## 3.6. Trạng thái, giới hạn và kiểm chứng

`ok` ở gathering nghĩa là phần được hỗ trợ hoàn tất không có cảnh báo; không chứng minh tài liệu compile được. `partial` giữ text dùng được và diagnostics, `failed` không cung cấp text gathered hợp lệ, `no_tex` giữ bằng chứng không có nguồn. Kết quả cuối mỗi version còn phụ thuộc hierarchy, bibliography và phân loại diagnostics của pipeline tích hợp.

Giới hạn mặc định là 64 MiB/tệp, 512 MiB byte đọc/version, 128 Mi ký tự đầu ra và độ sâu 128. Khi vượt giới hạn, code báo lỗi thay vì cắt ngầm. UTF-8/BOM được ưu tiên; fallback encoding tạo cảnh báo. Macro expansion tổng quát, catcode và hành vi đầy đủ của package/engine nằm ngoài khả năng của bộ thu gom tĩnh. Missing dependency không được tải thêm qua mạng trong bước này.

Các fixture trong [test_gathering.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/tests/parsing/test_gathering.py) và [test_gathering_recovery.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/tests/parsing/test_gathering_recovery.py) bao phủ include lồng nhau, comment/literal, root, conditionals và recovery. Đây là bằng chứng cho từng hành vi được kiểm tra, không phải tỷ lệ chính xác trên toàn bộ corpus. Phạm vi QA thực tế được trình bày ở [chương 8](08_results_qa.md).
