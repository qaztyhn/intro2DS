---
title: 4. Xây dựng cây cấu trúc
short_title: 04. Cây cấu trúc
label: m2-03-hierarchy
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 4. Xây dựng cây cấu trúc

## 4.1. Bài toán và phương pháp tiếp cận

Sau bước [Multi-file Gathering](02_gathering.md), mã nguồn LaTeX của mỗi phiên bản bài báo đã được tập hợp theo đường dẫn biên dịch. Tuy nhiên, nội dung vẫn tồn tại dưới dạng chuỗi ký tự, trong đó văn bản, tiêu đề, công thức toán học, bảng biểu và các lệnh LaTeX được biểu diễn đan xen. Nếu chỉ trích xuất văn bản thuần, thông tin về vị trí và ngữ cảnh của từng thành phần sẽ bị mất.

Mục tiêu của bước **Hierarchy Construction** là chuyển chuỗi LaTeX thành một cây có thứ tự, phản ánh cấu trúc logic của từng phiên bản bài báo. Các nút trung gian biểu diễn những thành phần tổ chức nội dung, trong khi câu văn, công thức dạng khối và hình ảnh hoặc bảng là các đơn vị nội dung chi tiết.

Nhóm lựa chọn phương pháp phân tích dựa trên luật (*rule-based parsing*), kết hợp biểu thức chính quy, duyệt chuỗi, stack và đệ quy. Biểu thức chính quy được sử dụng để nhận diện lệnh và môi trường LaTeX; stack xác định quan hệ cha–con giữa các cấp tiêu đề và hỗ trợ nhận diện môi trường lồng nhau. Đệ quy cho phép phân tích những khối nội dung có cấu trúc bên trong, chẳng hạn danh sách hoặc phụ lục.

Cách tiếp cận này phù hợp với đặc điểm LaTeX: nhiều thành phần có cú pháp nhận diện rõ ràng, nhưng cấu trúc tài liệu không đồng nhất giữa các bài báo. Parser không cần biên dịch tài liệu thành PDF, đồng thời có thể giải thích được các quyết định phân tích cấu trúc.

## 4.2. Đầu vào và biểu diễn cây

Hàm `parse_hierarchy(document, citation_mapping)` trong `hierarchy.py` tiếp nhận hai đầu vào:

- `GatheredDocument`: chứa mã arXiv, số phiên bản, chuỗi LaTeX đã tập hợp, trạng thái và các cảnh báo từ bước Gathering. Parser đọc `latex_for_parsing` để sử dụng nội dung đã được chuẩn bị cho việc phân tích.
- `citation_mapping`: ánh xạ từ citation key của phiên bản hiện tại sang khóa đại diện do bước hợp nhất bibliography cung cấp.

Đầu ra là `ParsedDocument`, bao gồm nút gốc, mã arXiv, số phiên bản, trạng thái và các cảnh báo. Mỗi nút được biểu diễn bằng dataclass `ParsedNode`:

```python
@dataclass
class ParsedNode:
    local_id: str
    kind: str
    content: str
    children: list[ParsedNode] = field(default_factory=list)
```

Trong đó, `local_id` là định danh cục bộ được cấp theo thứ tự tạo nút (`n000000`, `n000001`, ...), `kind` biểu diễn loại thành phần, `content` chứa nội dung đã chuẩn hóa và `children` lưu danh sách nút con theo thứ tự xuất hiện. Nút gốc có loại `document`, chứa tiêu đề bài báo nếu trích xuất được từ `\title`; nếu không, sử dụng giá trị `Document`.

Các ID ở bước này chỉ có ý nghĩa bên trong một phiên bản, không phải `element_id` cuối cùng. Việc hợp nhất các phần tử giữa nhiều phiên bản được thực hiện ở bước [Element Deduplication & Schema](06_element_dedup.md).

```{mermaid}
flowchart TD
    A[GatheredDocument] --> C[Trích xuất phần thân và tiêu đề]
    B[Citation mapping theo phiên bản] --> D[Builder]
    C --> D
    D --> E[Nhận diện tiêu đề bằng stack]
    D --> F[Nhận diện môi trường và công thức]
    D --> G[Tách đoạn và câu]
    E --> H[Cây ParsedNode có thứ tự]
    F --> H
    G --> H
    H --> I[ParsedDocument và cảnh báo]
```

*Sơ đồ 3.1. Luồng xử lý của module Hierarchy Construction.*

## 4.3. Xác định cấp tiêu đề bằng stack

LaTeX cho phép nhiều cấp tiêu đề như `\chapter`, `\section` và `\subsection`. Tuy nhiên, không phải bài báo nào cũng sử dụng đầy đủ các cấp này. Ví dụ, một tài liệu có thể bắt đầu trực tiếp bằng `\section` mà không có `\chapter`, hoặc chuyển từ `\section` sang `\subsubsection`.

Nhóm gán cho mỗi loại tiêu đề một cấp độ logic. Giá trị này dùng để so sánh mức độ lồng nhau, không phải độ sâu tuyệt đối của nút trong cây.

```{code-cell} python
:tags: [remove-input]

import pandas as pd
from IPython.display import display

levels = [
    (0, "Document", "document"),
    (1, r"\part", "part"),
    (2, r"\chapter", "chapter"),
    (3, r"\section", "section"),
    (4, r"\subsection", "subsection"),
    (5, r"\subsubsection", "subsubsection"),
    (6, r"\paragraph", "paragraph_heading"),
    (7, r"\subparagraph", "subparagraph_heading"),
]

df = pd.DataFrame(
    levels,
    columns=["Cấp logic", "Lệnh LaTeX", "Loại nút"]
)

display(df.style.hide(axis="index"))
```

*Bảng 4.1. Ánh xạ cấp độ tiêu đề theo `_HEADINGS` trong mã nguồn.*

Stack lưu các tiêu đề đang mở cùng cấp độ tương ứng, khởi tạo bằng nút gốc ở cấp 0. Khi phát hiện một tiêu đề mới, parser loại khỏi stack các tiêu đề có cấp độ lớn hơn hoặc bằng cấp độ mới. Nút còn lại trên đỉnh stack trở thành nút cha. Sau đó, tiêu đề mới được đưa vào stack để tiếp tục xử lý các thành phần phía sau.

Đoạn mã rút gọn theo `_Builder.region()`:

```python
while levels[-1][0] >= lvl:
    levels.pop()

active = self.node(
    kind, normalized, levels[-1][1], normalized=True
)
levels.append((lvl, active))
```

Ví dụ, xét chuỗi tiêu đề `Section: Introduction`, `Subsection: Background`, `Subsection: Related Work`, `Section: Methodology`. Khi gặp `Related Work`, parser loại `Background` vì hai nút cùng cấp. Khi gặp `Methodology`, parser loại cả `Related Work` và `Introduction` để quay về nút gốc. Do đó, hai section là hai nút anh em, còn hai subsection thuộc `Introduction`.

```{mermaid}
flowchart TD
    R[Document] --> A[Section: Introduction]
    R --> B[Section: Methodology]
    A --> C[Subsection: Background]
    A --> D[Subsection: Related Work]
```

*Sơ đồ 3.2. Cây tiêu đề thu được từ ví dụ minh họa.*

Cơ chế này cũng xử lý các trường hợp bỏ qua cấp trung gian mà không cần tạo các nút giả. Với $H$ tiêu đề, mỗi tiêu đề được đưa vào và lấy khỏi stack tối đa một lần; vì vậy, riêng thao tác duy trì stack tiêu đề có độ phức tạp thời gian $O(H)$. Đây không phải độ phức tạp của toàn bộ parser, vì còn chi phí duyệt môi trường, đọc đối số và chuẩn hóa nội dung.

## 4.4. Duyệt nội dung và phân tách đoạn, câu

Hàm `_Builder.region()` duyệt chuỗi từ trái sang phải. Văn bản thông thường được tích lũy trong bộ đệm `pending`. Khi gặp một ranh giới cấu trúc như tiêu đề, công thức dạng khối hoặc danh sách, hệ thống xử lý nội dung đang chờ dưới nút cha hiện hành trước khi tạo thành phần mới. Cơ chế này bảo toàn thứ tự tương đối của văn bản và các khối nội dung.

### Phân tách đoạn văn

Hàm `_Builder.paragraphs()` nhận diện đoạn văn dựa trên dòng trống hoặc lệnh `\par`. Mỗi đoạn được chuẩn hóa thông qua `normalize_content()` (xem [Data Standardization](04_standardization.md)); đoạn rỗng sau chuẩn hóa được bỏ qua. Một nút `paragraph` được tạo cho mỗi đoạn có nội dung, sau đó các câu được tạo thành những nút con `sentence`.

Việc nhận diện ranh giới đoạn trước khi thu gọn khoảng trắng là cần thiết: nếu chuẩn hóa toàn bộ tài liệu thành một chuỗi duy nhất ngay từ đầu, những dòng trống biểu thị ranh giới đoạn có thể bị mất.

### Phân tách câu

Không thể sử dụng `text.split(".")` trực tiếp vì dấu chấm trong văn bản khoa học có thể xuất hiện trong số thập phân, từ viết tắt, khóa trích dẫn, URL hoặc công thức toán học.

Hàm `_sentence_parts()` sử dụng cơ chế duyệt chuỗi có trạng thái:

1. Bảo vệ các vùng verbatim để nội dung mã nguồn không bị chia cắt.
2. Theo dõi dấu phân cách công thức nội tuyến và độ sâu ngoặc nhọn để tránh tách bên trong công thức hoặc đối số được bảo vệ.
3. Nhận diện lệnh LaTeX và bỏ qua phần tên lệnh khi tìm dấu kết thúc câu.
4. Xem xét các dấu `.`, `!`, `?` nằm ngoài các vùng trên. Dấu câu chỉ được xem là ranh giới nếu theo sau là khoảng trắng hoặc kết thúc chuỗi, đồng thời không thuộc danh sách viết tắt phổ biến như `Fig.`, `Eq.`, `e.g.`, `i.e.` và `et al.`.
5. Giữ lại phần văn bản cuối cùng ngay cả khi không có dấu kết thúc câu.

Ví dụ, đoạn văn:

```latex
Fig. 1 shows the results. Value $x = 3.14$ holds.
See \cite{smith.2020} too.
```

được phân tích thành ba câu:

```text
Sentence 1: Fig. 1 shows the results.
Sentence 2: Value $x = 3.14$ holds.
Sentence 3: See \cite{smith.2020} too.
```

Các dấu chấm trong `Fig.`, `3.14` và `smith.2020` không được xem là ranh giới câu. Các dấu chấm bên trong URL thông thường không có khoảng trắng tiếp theo cũng không tạo ra ranh giới. Tuy nhiên, đây là heuristic, không phải một bộ phân tích URL hay ngôn ngữ tự nhiên hoàn chỉnh; các viết tắt chưa được hỗ trợ và dấu câu đặc biệt vẫn có thể dẫn đến lỗi phân đoạn.

## 4.5. Nhận diện môi trường LaTeX và các đơn vị nội dung

### Môi trường lồng nhau

Các môi trường LaTeX có dạng `\begin{...}` và `\end{...}` có thể chứa những môi trường khác. Ví dụ, một `table` có thể chứa `tabular`, hoặc một `itemize` có thể chứa `enumerate`.

Hàm `_end_of_environment()` sử dụng stack tên môi trường để tìm điểm kết thúc tương ứng. Mỗi `\begin` đưa tên môi trường vào stack; mỗi `\end` hợp lệ loại tên trên đỉnh stack. Khi stack rỗng, toàn bộ môi trường đã được nhận diện. Nếu tên môi trường không khớp hoặc thiếu điểm kết thúc, parser ghi nhận cảnh báo thay vì giả định một cấu trúc hợp lệ.

### Công thức toán học

Công thức nội tuyến (`$...$`, `\(...\)` hoặc môi trường `math`) thuộc nội dung câu văn. Công thức dạng khối (`$$...$$`, `\[...\]`, `equation`, `align`, `gather`, ...) được tạo thành nút lá `equation` riêng biệt. Khi phát hiện một công thức dạng khối, parser xử lý văn bản trước đó, tạo nút công thức, rồi tiếp tục đọc phần văn bản phía sau.

Ví dụ:

```latex
The relationship is given by $y = f(x)$.
\[ y = x^2 \]
This function is continuous.
```

Cấu trúc thu được gồm một đoạn văn chứa câu đầu, một nút `equation` và một đoạn văn chứa câu cuối. Việc chuẩn hóa biểu diễn của công thức được trình bày ở mục [Data Standardization](04_standardization.md).

### Hình ảnh và bảng

Hình ảnh và bảng được biểu diễn bằng cùng loại nút lá `figure`. Parser nhận diện các môi trường như `figure`, `figure*`, `table`, `table*`, `tabular` và `longtable`.

Một bảng nằm trong môi trường `table` được giữ như một đơn vị hoàn chỉnh, thay vì tạo thêm một nút độc lập cho `tabular` bên trong. Nội dung nút lưu phần LaTeX mô tả hình hoặc bảng, bao gồm chú thích, nhãn, dữ liệu bảng và các lệnh tham chiếu ảnh nếu có; không cần dữ liệu ảnh nhị phân.

### Danh sách

Các môi trường `itemize`, `enumerate` và `description` tạo nút `list`. Mỗi lệnh `\item` tạo một nút `list_item` trực thuộc danh sách; phần nội dung văn bản được phân tích tiếp thành đoạn và câu. Nếu một mục chứa danh sách khác, parser gọi đệ quy để tạo cấp con tương ứng. Nhãn tùy chọn của `\item` cũng được giữ khi có mặt.

```{mermaid}
flowchart TD
    L[List] --> I1[List item 1]
    L --> I2[List item 2]
    I1 --> P1[Paragraph]
    P1 --> S1[Sentence]
    I2 --> P2[Paragraph]
    P2 --> S2[Sentence]
    I2 --> NL[Nested list]
    NL --> NI[Nested list item]
    NI --> NP[Paragraph]
    NP --> NS[Sentence]
```

*Sơ đồ 3.3. Cấu trúc của danh sách lồng nhau.*

## 4.6. Quy tắc giữ và loại bỏ thành phần

Parser lấy phần nội dung nằm giữa `\begin{document}` và `\end{document}`. Tiêu đề được lưu ở nút gốc; các lệnh tạo mục lục, danh sách bảng và danh sách hình không được xem là nội dung văn bản. `\keywords` và môi trường keywords cũng được loại khỏi các nút văn bản.

Đối với bibliography, hệ thống bỏ qua môi trường `thebibliography`, lệnh `\bibliography`, `\printbibliography` và phần tiêu đề được nhận diện là References hoặc Bibliography. Khi gặp tiêu đề tiếp theo có cấp độ bằng hoặc cao hơn phần References, parser tiếp tục phân tích bình thường. Nhờ đó, phụ lục nằm sau References vẫn có thể được giữ lại. Việc trích xuất tài liệu tham khảo thuộc [Bibliography Extraction & Deduplication](05_bibliography.md), không thuộc cây nội dung.

Abstract, Acknowledgements và Appendix được giữ vì chứa nội dung khoa học hoặc thông tin bổ sung có ý nghĩa. Các tiêu đề không đánh số như `\section*{Acknowledgements}` và `\section*{Appendix A}` được nhận diện theo nội dung tiêu đề. Lệnh `\appendix` tạo một vùng phụ lục riêng, trong đó các section tiếp theo được gắn vào cây phụ lục.

## 4.7. Ví dụ tổng hợp

Ví dụ sau là dữ liệu minh họa tổng hợp, không phải một bài báo trong corpus thực nghiệm:

```latex
\title{A Study on Scientific Documents}
\begin{document}
\section{Introduction}
We study scientific documents. The value is 3.14.
\subsection{Motivation}
Document structure is important.
\section{Method}
We use a rule-based parser.
\[ x + y = z \]
\begin{itemize}
  \item Extract text.
  \item Identify structure.
\end{itemize}
\section*{References}
Example reference.
\appendix
\section{Extra Results}
Additional experiments are provided.
\end{document}
```

Cây dự kiến được biểu diễn như sau, rút gọn nội dung của các nút trung gian:

```text
Document: A Study on Scientific Documents
├── Section: Introduction
│   ├── Paragraph
│   │   ├── Sentence: We study scientific documents.
│   │   └── Sentence: The value is 3.14.
│   └── Subsection: Motivation
│       └── Paragraph
│           └── Sentence: Document structure is important.
├── Section: Method
│   ├── Paragraph
│   │   └── Sentence: We use a rule-based parser.
│   ├── Equation: \begin{equation*}x + y = z\end{equation*}
│   └── List
│       ├── List item
│       │   └── Paragraph
│       │       └── Sentence: Extract text.
│       └── List item
│           └── Paragraph
│               └── Sentence: Identify structure.
└── Appendix
    └── Section: Extra Results
        └── Paragraph
            └── Sentence: Additional experiments are provided.
```

Ví dụ thể hiện ba đặc điểm: các cấp tiêu đề được gắn đúng quan hệ cha–con; công thức và danh sách giữ cấu trúc riêng; phần References được loại bỏ nhưng nội dung Appendix vẫn xuất hiện.

## 4.8. Kiểm soát lỗi và phạm vi hỗ trợ

Parser áp dụng chiến lược phân tích thận trọng (*conservative parsing*). Các macro chưa được nhận diện thường được giữ cùng đối số thay vì xóa hoặc suy đoán nội dung thay thế. Đối với môi trường chưa được hỗ trợ, parser cố gắng phân tích nội dung bên trong, nhưng không bảo đảm tái tạo chính xác hành vi của một trình biên dịch TeX.

Những bất thường như `UNCLOSED_ENV`, `UNCLOSED_DISPLAY_MATH`, `INVALID_HEADING`, `UNRESOLVED_INCLUDE`, `DOCUMENT_ENV_MISSING` và `DOCUMENT_END_MISSING` được đưa vào cảnh báo kèm mã arXiv và số phiên bản. Trạng thái `partial` cho phép giữ kết quả có thể sử dụng mà không đánh đồng với phiên bản được xử lý đầy đủ (`ok`). Phiên bản `no_tex` hoặc `failed` từ đầu vào không được tạo cây giả.
