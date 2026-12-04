---
title: 6. Trích xuất và hợp nhất tài liệu tham khảo
short_title: 06. Tài liệu tham khảo
label: m2-05-bibliography
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 6. Trích xuất và hợp nhất tài liệu tham khảo

## 6.1. Bài toán và thiết kế

Bibliography là cầu nối giữa văn bản LaTeX ở M2 và bài toán đối sánh ở M3. Một tài liệu có thể khai báo tài liệu tham khảo trong cơ sở dữ liệu .bib, trong tệp .bbl đã biên dịch, hoặc trực tiếp bằng lệnh `\bibitem`. Cùng một công trình có thể xuất hiện với nhiều citation key qua các phiên bản, trong khi một key giống nhau chưa chắc đại diện cho cùng một công trình.

Nhóm tách hai nhiệm vụ: trích xuất và hòa giải các nguồn trong từng phiên bản, sau đó hợp nhất các entry của toàn bộ phiên bản thuộc cùng publication. Không khử trùng lặp giữa các publication độc lập vì mỗi bài có không gian citation key riêng.

## 6.2. Trích xuất và chuẩn hóa

Hàm [extract_bibliography_detailed](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/bibliography.py) nhận tài liệu đã được gathering, thay vì tự duyệt mọi tệp trong archive. Thứ tự xử lý là cơ sở dữ liệu BibTeX gốc trước, dữ liệu BBL sau, cuối cùng là bibliography trong phần LaTeX đã gather. Với nguồn bổ sung, chỉ giữ entry liên quan đến các key đang hoạt động (key được trích dẫn hoặc đã có trong nguồn chính).

- `parse_bib`: đọc các entry từ .bib; các nguồn chuyển đổi .bbl.bib được ưu tiên thấp hơn .bib gốc.
- `parse_bibitems`: chuyển các mục bibliography in sẵn và các lệnh bibitem thành entry có cấu trúc.
- `parse_biblatex_bbl` và `parse_amsrefs_bbl`: xử lý các dạng BBL có cấu trúc riêng, không ép toàn bộ BBL về cùng một cú pháp.
- `normalize_entry`: chuẩn hóa trường metadata trước khi đối sánh và xuất bảng.

Việc giữ BBL có ý nghĩa đặc biệt khi tác giả không cung cấp .bib. M1 có thể giữ nguyên tài sản văn bản gốc và tạo đầu vào chuyển đổi cho parser; M2 lựa chọn nguồn BBL có liên hệ với compilation root. Khi hai BBL cạnh tranh không thể phân giải an toàn, hệ thống ghi chẩn đoán thay vì đoán. BBL bị cắt cụt hoặc cú pháp không được hỗ trợ cũng được ghi nhận để kiểm tra.

Khi .bib và .bbl cùng chứa một key, các giá trị gốc đã có được giữ, metadata bổ sung tương thích có thể điền vào trường còn thiếu. Hai bản ghi bổ sung cho nhau không phải lỗi; metadata thực sự xung đột được lưu dấu vết phục vụ QA.

### 6.2.1. Vì sao không chỉ đọc tất cả tệp .bib?

Một archive có thể chứa bản nháp, thư mục ví dụ, bibliography của bài khác hoặc cơ sở dữ liệu dùng chung chứa nhiều key không liên quan. Nếu đọc toàn bộ tài sản mà không xét compilation path, số entry sẽ bị thổi phồng, làm tăng kích thước candidate matrix M3 và có thể tạo các query không thuộc bài đang xử lý. Ngược lại, nếu chỉ tìm .bib theo tên mặc định, nhóm sẽ bỏ sót các bài dùng bibliography đã biên dịch. Vì vậy gathering và bibliography là hai bước có trách nhiệm riêng: gathering xác định nguồn liên quan, bibliography diễn giải và hợp nhất nội dung nguồn đó.

| Nguồn | Dấu hiệu nhận diện | Chiến lược | Rủi ro |
| --- | --- | --- | --- |
| .bib gốc | entry dạng `@article`, `@inproceedings`... | Phân tích kiểu entry, key và các field | Macro, dấu ngoặc lồng nhau, trường không đầy đủ |
| BBL cổ điển | bibitem, newblock | Chuyển văn bản đã định dạng thành BibEntry | Không có ranh giới field rõ ràng |
| Biber/BibLaTeX BBL | entry, field, name, list, verb | Đọc cấu trúc field và tên tác giả trực tiếp | Record bị cắt, macro đặc thù |
| AMSRefs | Cấu trúc bibliography theo AMSRefs | Parser chuyên biệt | Khác biệt quy ước journal, author |
| Bibliography inline | thebibliography và bibitem trong LaTeX | Đọc từ văn bản đã gather | Không đồng nhất citation style |

Nguồn: [gathering.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/gathering.py), [bibtex.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/bibtex.py), [biblatex_bbl.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/biblatex_bbl.py), [amsrefs_bbl.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/amsrefs_bbl.py).

### 6.2.2. Tách trường từ bibitem

Bibitem không có schema tường minh như .bib. Bộ [bibitem.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/bibitem.py) trước hết nhận dạng đầu mục và đọc nhãn tùy chọn/key bằng bộ đọc nhóm dấu ngoặc. Sau đó nó tách thân entry, bảo vệ URL khi loại comment và tìm các tín hiệu cấu trúc như bibinfo, tiêu đề được trích dẫn hoặc in nghiêng, newblock, nhãn author–year, năm, journal, DOI và arXiv ID. Ví dụ minh họa:

```latex
\bibitem[Nguyen(2024)]{nguyen2024}
A. Nguyen.
\newblock A study of scientific references.
\newblock Journal of Example Studies, 2024.
```

Kỳ vọng ở cấp ý nghĩa là citation key nguyen2024, tác giả A. Nguyen, tiêu đề A study of scientific references và năm 2024. Đây là ví dụ giải thích định dạng, không phải kết quả chạy parser trên fixture. Các style khác nhau có thể buộc parser dùng nhánh nhận dạng khác hoặc để field thiếu. Năm trong URL, DOI, arXiv ID hoặc số trang không tự động được hiểu là năm xuất bản. Những mục không trích được metadata đầy đủ vẫn có thể giữ raw nội bộ và phát sinh chẩn đoán, thay vì bịa dữ liệu.

### 6.2.3. Chuẩn hóa theo từng field

`normalize_entry` tạo BibEntry mới, giữ các field gốc trong cấu trúc nội bộ và bổ sung các field canonical. Việc chuẩn hóa phục vụ cả export lẫn nhận diện identity; không nhất thiết xóa mọi ký tự giống nhau trong mọi ngữ cảnh.

| Field | Xử lý | Mục đích |
| --- | --- | --- |
| title | clean_text; với bibitem bỏ dấu chấm kết thúc | Giảm khác biệt do trình bày |
| authors | Tách danh sách theo cú pháp BibTeX hoặc bibitem, chuẩn hóa tên; nhận diện et al. và đánh dấu truncated | Không coi danh sách tác giả bị rút gọn là danh sách đầy đủ |
| year | Trích năm hợp lệ; giữ year_raw nội bộ nếu có dữ liệu nhưng không diễn giải được | Không thay năm thiếu bằng giá trị giả |
| doi | Đọc DOI, dự phòng nguồn note với provenance | Phân biệt bằng chứng trực tiếp và bổ sung |
| journal | journal hoặc journaltitle, mở rộng macro journal đã biết | Giảm dị biệt do viết tắt |
| url | Trích URL từ metadata | Hỗ trợ nhận diện tài liệu có identifier hoặc URL đặc thù |
| entry_type | Chuẩn hóa chữ thường, alias conference → inproceedings | Thống nhất kiểu entry |

Một số lệnh định dạng tên hoặc dấu tiếng LaTeX được xử lý trong `bibliography_fields.py`; nội dung toán học và macro chưa biết không nên được suy diễn như văn bản thường. Hai bản ghi bổ sung trường cho nhau khác với hai bản ghi có giá trị mâu thuẫn. Chẳng hạn native BibTeX đã có title nhưng BBL chứa thêm DOI: chỉ bổ sung nếu bằng chứng identity và các trường tương thích. Nếu DOI chỉ xuất hiện trong note, không được ưu tiên hơn DOI trực tiếp của cùng công trình.

## 6.3. Nhận diện cùng công trình qua các phiên bản

Hàm `unify_bibliography` chuẩn hóa entry, xây dựng chữ ký và lập chỉ mục candidate cluster. Quy tắc không dựa duy nhất vào citation key:

1. Tạo cluster từ entry có DOI hoặc arXiv ID trước để tránh một entry thiếu định danh vô tình nối hai công trình khác nhau.
2. Xét các entry còn lại bằng những khóa chỉ mục từ chữ ký; kiểm tra tính tương thích với cluster và ít nhất một thành viên.
3. DOI hoặc arXiv ID trùng là bằng chứng mạnh; với metadata không có định danh, so sánh title chuẩn hóa, tác giả, năm và các điều kiện bảo vệ như type hoặc URL cùng tài liệu. Title ngắn hay thiếu tác giả cần thêm bằng chứng.
4. Nếu nhiều cluster đều phù hợp, ưu tiên chữ ký khớp chính xác; trong trường hợp đủ điều kiện có thể xét lineage của key qua phiên bản. Trường hợp còn mơ hồ được giữ thận trọng thay vì gộp tùy ý.

Thiết kế này ưu tiên tránh false merge: gộp nhầm hai công trình sẽ làm sai cả nội dung BibTeX và nhãn matching về sau.

### 6.3.1. Chữ ký và chỉ mục tìm ứng viên

Cho mỗi entry chuẩn hóa e, hàm _signature xây dựng bộ thông tin gồm DOI, arXiv/eprint, title signature, biến thể isotope của title, năm, chữ ký raw, tuple tác giả và số từ title. Chỉ mục _index_keys ánh xạ từng DOI, eprint, title hoặc raw có dữ liệu sang danh sách cluster có thể phù hợp. Một entry thiếu DOI không tự động phải so sánh với mọi cluster: nó có thể được tìm qua title hoặc raw.

Gọi N là số entry trong một publication. Một thuật toán so sánh mọi cặp cần tới N(N−1)/2 phép so sánh. Chỉ mục giúp giảm số cluster cần xét khi các chữ ký có tính phân biệt cao. Đây là phân tích thiết kế, không phải khẳng định thời gian chạy tuyến tính: title quá phổ biến, nhiều cluster trùng chữ ký hoặc nhiều thành viên trong một cluster vẫn làm tăng chi phí kiểm tra.

```{mermaid}
flowchart TD
  A[Entries theo version] --> B[Normalize và signature]
  B --> C[Entries có DOI hoặc arXiv ID trước]
  B --> D[Entries thiếu identifier sau]
  C --> E[Tra chỉ mục cluster]
  D --> E
  E --> F{Tương thích toàn cluster?}
  F -->|Không| G[Tạo cluster riêng]
  F -->|Có| H{Có match đủ bằng chứng?}
  H -->|Một cluster| I[Gộp vào cluster]
  H -->|Không hoặc mơ hồ| G
  I --> J[Field union và canonical key]
  G --> J
  J --> K[Mapping theo version]
```

### 6.3.2. Điều kiện chấp nhận và phản ví dụ

| Tình huống minh họa | Xử lý | Lý do |
| --- | --- | --- |
| Cùng DOI, key khác nhau, title có thay đổi nhẹ | Có thể gộp nếu toàn cluster tương thích | DOI là bằng chứng identity mạnh |
| Cùng title nhưng DOI khác nhau | Không gộp | Xung đột identifier là điều kiện loại |
| Không DOI, title giống, authors tương thích và năm phù hợp | Có thể gộp theo điều kiện _match | Sử dụng metadata bổ sung |
| Title ngắn giống nhau nhưng metadata yếu | Không đủ bằng chứng chỉ từ title | Giảm gộp nhầm các bài tên phổ biến |
| Thiếu author và title đủ chi tiết | Cần cùng URL tài liệu theo quy tắc nhánh tương ứng | Không dựa hoàn toàn vào title |
| Entry không ID phù hợp với nhiều cluster | Thử chữ ký chính xác, lineage thỏa điều kiện; nếu vẫn mơ hồ giữ riêng | Không đoán identity |

**Chống bắc cầu (false transitive merge).** Xét A và C có cùng title nhưng DOI khác nhau, B thiếu DOI và có title, authors tương thích với cả hai. Nếu gộp theo liên thông đơn giản, A–B và B–C có thể dẫn đến A–C. Code tạo cluster có identifier trước, rồi dùng _compatible_with_cluster kiểm tra tất cả DOI/eprint đã biết của cluster. Nếu B vẫn phù hợp nhiều cluster và không có bằng chứng phân biệt, nó được giữ riêng kèm BIB_UNIFY_AMBIGUOUS_MATCH. Đây là một điểm quan trọng vì false merge có thể phá hỏng cả key mapping và ground truth M3.

Các quy tắc trên giải quyết identity trong phạm vi một publication. Đây không phải thuật toán fuzzy entity matching toàn bộ arXiv ở M2; nhiệm vụ liên kết sang reference arXiv được thực hiện ở M3.

## 6.4. Hợp nhất trường và đổi citation key

Sau khi xác định cluster, hệ thống hợp nhất các trường không rỗng, thay vì chỉ chọn nguyên một entry. Với trường tương đương, lựa chọn giá trị phù hợp hơn; xung đột thực sự tuân theo chính sách ưu tiên giá trị sớm trong cùng phiên bản và giá trị mới hơn giữa các phiên bản, có ngoại lệ bảo vệ metadata phong phú như danh sách tác giả đầy đủ. Các biến thể được giữ trong provenance nội bộ, không thêm cột vào schema công bố.

Ví dụ minh họa (không phải dữ liệu thực nghiệm): v1 có key `smith2020` với title, authors, year; v2 đổi key thành `smith_paper` và thêm DOI. Nếu đủ bằng chứng cùng công trình, kết quả giữ một key canonical, hợp nhất title, authors, year, DOI và ánh xạ key cũ theo từng phiên bản. Các lệnh cite trong nội dung được đổi theo ánh xạ trước khi khử trùng lặp elements. Việc lưu ánh xạ theo phiên bản tránh nhầm khi cùng key được dùng cho công trình khác ở phiên bản khác.

Bảng `bibtex` cuối có khóa (arxiv_id, citation_key), cùng entry_type, title, authors, year, doi, journal và url. Các chẩn đoán không được nhồi vào cột JSON trong Parquet.

### 6.4.1. Ví dụ xuyên ba phiên bản

Ví dụ giả định các bản ghi sau đều cùng một tài liệu X và có đủ bằng chứng identity; ngoài ra v3 dùng lại key refA cho tài liệu Y có DOI khác.

| Version | Key nguồn | Title | Year | DOI |
| --- | --- | --- | --- | --- |
| v1 | refA | Scientific reference analysis | 2024 | — |
| v2 | refB | Scientific reference analysis | — | DOI-X |
| v3 | refB | Scientific reference analysis | 2024 | DOI-X |
| v3 | refA | A different research paper | 2025 | DOI-Y |

Sau khi restore thứ tự đầu vào, canonical key ưu tiên key nguồn đầu tiên chưa được sử dụng (không phân biệt hoa thường); khi tất cả key đều xung đột, hệ thống tạo hậu tố _2, _3... Do đó X có thể dùng refA và Y dùng refA_2. Mapping minh họa:

| Version | Key trước rewrite | Key sau rewrite |
| --- | --- | --- |
| v1 | refA | refA |
| v2 | refB | refA |
| v3 | refB | refA |
| v3 | refA | refA_2 |

Văn bản v2 chứa cite{refB} sẽ trỏ về refA, còn v3 cite{refA} phải trỏ về refA_2. Không thể thay key bằng một từ điển toàn cục chỉ có old_key → new_key vì refA có nghĩa khác nhau tùy version. Nếu một key thật sự được định nghĩa hai lần cho hai nội dung khác nhau trong cùng version, mapping giữ lựa chọn trước và báo BIB_UNIFY_KEY_MAPPING_CONFLICT để kiểm tra.

### 6.4.2. Đặt đúng thứ tự trong pipeline

`process_publication_detailed` thực hiện gathering và trích bibliography của các version, tạo bibliography hợp nhất cùng key mapping, sau đó dùng mapping khi parse/chuẩn hóa nội dung, rồi mới deduplicate elements và xuất bảng. Nếu dedup nội dung trước rewrite, hai câu chỉ khác key cũ sẽ bị coi là khác dù trích cùng công trình. Nếu rewrite sai, hai câu trích hai công trình khác nhau có thể bị coi là giống. Vì vậy đây là dependency dữ liệu, không đơn thuần là thứ tự trình bày.

QA cần phân biệt ba tầng: parser đọc đúng field, thuật toán gộp đúng identity và các key trong nội dung nối được với bảng BibTeX. Quy trình thực hiện và kết quả kiểm thử, citation coverage, số entry trước/sau dedup được tập trung tại [8. Kết quả phân tích và chất lượng dữ liệu](08_results_qa.md); chi phí xử lý được trình bày tại [9. Đánh giá hiệu năng](09_performance.md).

Nguồn triển khai: [bibliography.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/bibliography.py), [bibitem.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/bibitem.py), [bibliography_fields.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/src/parsing/bibliography_fields.py), [BBL support](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m2/docs/bbl_support.md).
