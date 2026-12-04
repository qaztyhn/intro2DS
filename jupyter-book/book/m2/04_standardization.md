---
title: 5. Chuẩn hóa dữ liệu
short_title: 05. Chuẩn hóa
label: m2-04-standardization
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 5. Chuẩn hóa dữ liệu

## 5.1. Mục tiêu và nguyên tắc chuẩn hóa

Trong mã nguồn LaTeX, cùng một nội dung có thể được biểu diễn bằng nhiều cú pháp khác nhau. Chẳng hạn, một cụm từ có thể được đặt trong lệnh in đậm hoặc in nghiêng, một công thức có thể sử dụng nhiều loại dấu phân cách, và cùng một tài liệu tham khảo có thể được trích dẫn bằng các khóa khác nhau giữa các phiên bản.

Nếu so sánh trực tiếp các chuỗi LaTeX thô, những khác biệt về cách trình bày có thể khiến hai nội dung giống nhau được nhận diện là hai phần tử khác nhau. Do đó, **Data Standardization** được triển khai nhằm giảm các khác biệt không mang ý nghĩa nội dung, đồng thời bảo toàn những thông tin cần thiết để diễn giải văn bản khoa học, sử dụng phương pháp chuẩn hóa dựa trên luật, không phụ thuộc vào mô hình học máy. Nguyên tắc của nhóm là chỉ thay đổi những cấu trúc có quy tắc xử lý rõ ràng; không xóa tùy ý các macro chưa được nhận diện và không thực hiện biến đổi đại số hoặc diễn giải ngữ nghĩa công thức.

## 5.2. Vị trí chuẩn hóa trong pipeline

Quá trình chuẩn hóa được tích hợp vào bước [Hierarchy Construction](03_hierarchy.md), thay vì thực hiện trên toàn bộ chuỗi LaTeX trước khi phân tích cấu trúc. Cụ thể, khi tạo một nút tiêu đề, đoạn văn, công thức hoặc hình/bảng, parser gọi `normalize_content()` trên nội dung tương ứng. Đoạn văn được chuẩn hóa trước khi tách thành câu; những câu được tạo từ đoạn đã chuẩn hóa không tiếp tục được chuẩn hóa lần thứ hai.

Lựa chọn này xuất phát từ việc các ký tự xuống dòng và cấu trúc môi trường có thể là thông tin quan trọng đối với parser. Nếu xóa hoặc thu gọn chúng quá sớm, hệ thống có thể mất ranh giới đoạn, hoặc làm sai lệch cấu trúc tài liệu.

```{mermaid}
flowchart TD
    A[Nội dung nút LaTeX] --> B[Bảo vệ verbatim]
    B --> C[Xóa comment và cập nhật citation key]
    C --> D[Bảo vệ công thức toán học]
    D --> E[Loại lệnh định dạng và trình bày]
    E --> F[Khôi phục vùng toán học]
    F --> G[Chuẩn hóa inline math và block math]
    G --> H[Bảo vệ vùng toán học đã chuẩn hóa]
    H --> I[Thu gọn khoảng trắng văn bản]
    I --> J[Khôi phục các vùng được bảo vệ]
    J --> K[Nội dung chuẩn hóa]
```

*Sơ đồ 4.1. Trình tự xử lý của `normalize_content()`.*

Mỗi thao tác được tách thành một hàm riêng. Điều này cho phép kiểm thử từng quy tắc độc lập và giới hạn ảnh hưởng của một thay đổi trong quá trình xử lý.

## 5.3. Làm sạch LaTeX

### Loại bỏ comment

Trong LaTeX, ký tự `%` không được escape thường bắt đầu một comment kéo dài đến cuối dòng. Vì comment không xuất hiện trong tài liệu được biên dịch, hàm `strip_latex_comments()` loại bỏ phần comment nhưng vẫn giữ ký tự xuống dòng.

Với `\%` biểu diễn ký hiệu phần trăm trong nội dung thực tế, nên không được xem là comment. Parser kiểm tra số dấu gạch chéo ngược đứng trước ký tự để phân biệt ký tự đã escape với ký tự điều khiển.

Ví dụ:

```latex
Accuracy is 95\%. % internal note
The model is stable.
```

Sau khi loại comment và chuẩn hóa khoảng trắng:

```latex
Accuracy is 95\%. The model is stable.
```

Quy tắc này tránh làm mất dữ liệu số liệu thực nghiệm chỉ vì ký hiệu `%` xuất hiện trong câu văn.

### Loại bỏ lệnh định dạng

Nhóm phân biệt lệnh định dạng có chứa văn bản với lệnh chỉ phục vụ bố cục. Đối với những lệnh như `\textbf`, `\textit`, `\emph`, `\underline` và `\textrm`, hàm `remove_formatting()` loại bỏ phần lệnh và giữ đối số bên trong. Những lệnh chỉ dùng để trình bày như `\centering`, `\raggedright`, `\noindent`, `\toprule`, `\midrule` và `\bottomrule` được loại bỏ khỏi nội dung ở ngoài vùng công thức được bảo vệ.

Một vấn đề khi xử lý lệnh LaTeX là đối số có thể chứa các cặp ngoặc lồng nhau. Ví dụ, `\textbf{Deep \emph{Learning}}` không thể được xử lý an toàn bằng một biểu thức chính quy chỉ tìm cặp ngoặc đầu tiên. Hàm `_matching_group_end()` duyệt ký tự và theo dõi độ sâu ngoặc để tìm điểm kết thúc tương ứng; quá trình bóc lớp định dạng được lặp lại cho đến khi không còn lệnh thuộc tập hỗ trợ.

Đối với hình và bảng, bước hierarchy đã loại tùy chọn vị trí như `[htbp]` ở đầu các môi trường `figure` và `table` cùng các biến thể có dấu sao. Các lệnh có khả năng mang thông tin như `\caption`, `\label`, `\ref`, `\includegraphics` vẫn được giữ lại. Nhờ vậy, hệ thống giảm thông tin trình bày dư thừa mà không loại bỏ chú thích hoặc liên kết giữa các thành phần tài liệu.

```{code-cell} python
:tags: [remove-input]

import pandas as pd
from IPython.display import display

cleanup_examples = [
    (r"\textbf{Deep \emph{Learning}}", "Deep Learning"),
    (r"\textit{Proposed method}", "Proposed method"),
    (
        r"\centering \toprule \caption{A table} \label{tab:a}",
        r"\caption{A table} \label{tab:a}"
    ),
    (r"\ref{fig:result}", r"\ref{fig:result}"),
    (r"\textbf{missing", r"\textbf{missing"),
]

df = pd.DataFrame(
    cleanup_examples,
    columns=["LaTeX ban đầu", "Nội dung kỳ vọng sau chuẩn hóa"]
)

display(
    df.style
    .format(lambda value: f"<code>{value}</code>", escape="html")
    .hide(axis="index")
    .set_properties(**{
        "text-align": "left",
        "white-space": "pre-wrap"
    })
    .set_table_styles([
        {"selector": "th", "props": [("text-align", "left")]}
    ])
)
```
*Bảng 5.1. Ví dụ minh họa quy tắc cleanup, dựa trên hành vi của mã nguồn và các fixture kiểm thử; không phải thống kê corpus.*

### Chuẩn hóa khoảng trắng

Mã nguồn LaTeX có thể chứa nhiều khoảng trắng liên tiếp, ký tự tab hoặc xuống dòng do cách tổ chức mã của tác giả. Hàm `normalize_whitespace()` thay thế các chuỗi khoảng trắng bằng một khoảng trắng duy nhất và loại khoảng trắng ở đầu, cuối nội dung.

Nhóm không chuyển toàn bộ văn bản thành chữ thường, không loại stop words và không xóa dấu câu một cách tổng quát ở bước này. Các thao tác phục vụ đối sánh chuỗi thuộc giai đoạn tiền xử lý của Milestone 3.

## 5.4. Chuẩn hóa công thức

### Chuẩn hóa công thức nội tuyến

LaTeX hỗ trợ các biểu diễn công thức nội tuyến như `$...$`, `\(...\)` và môi trường `math`. Hàm `normalize_inline_math()` chuyển các biểu diễn được hỗ trợ về dạng thống nhất `$...$`, đồng thời chuẩn hóa khoảng trắng trong biểu thức một cách thận trọng.

```latex
% Trước chuẩn hóa
Let \( x = 2 \).

% Sau chuẩn hóa
Let $x = 2$.
```

Parser phân biệt dấu `$` biểu diễn công thức và dấu `\$` biểu diễn ký hiệu tiền tệ, đồng thời tránh nhận nhầm `$$...$$` là công thức nội tuyến. Những dấu phân cách không có điểm đóng hợp lệ được giữ lại thay vì tự ý xóa phần công thức.

Việc chuẩn hóa này tập trung vào cú pháp biểu diễn. Hệ thống không sắp xếp lại các toán hạng và không xem `x+y` và `y+x` là cùng một biểu thức chỉ vì chúng tương đương về đại số. Đối với inline math, việc thu gọn khoảng trắng cũng không đồng nghĩa với việc chuẩn hóa mọi cách đặt khoảng trắng quanh toán tử.

### Chuẩn hóa công thức dạng khối

Hàm `normalize_block_math()` đưa những dạng công thức tương đương về cùng môi trường chuẩn khi điều đó không làm thay đổi cách biểu diễn có ý nghĩa của công thức.

Các dạng không đánh số `$$...$$`, `\[...\]` và `displaymath` được chuyển về `equation*`. Công thức `equation` có đánh số vẫn được giữ là `equation`. Ngoài ra, `align` và `gather` chỉ chứa một dòng, không có dấu căn chỉnh hay cấu trúc bố cục nhiều dòng, có thể được chuyển về `equation` hoặc `equation*` tương ứng với chính sách đánh số ban đầu.

```{code-cell} python
:tags: [remove-input]

import pandas as pd
from IPython.display import display

math_examples = [
    (
        r"$$ x+y $$",
        r"\begin{equation*}x + y\end{equation*}"
    ),
    (
        r"\[ x + y \]",
        r"\begin{equation*}x + y\end{equation*}"
    ),
    (
        r"\begin{displaymath} x+y \end{displaymath}",
        r"\begin{equation*}x + y\end{equation*}"
    ),
    (
        r"\begin{align*} x+y \end{align*}",
        r"\begin{equation*}x + y\end{equation*}"
    ),
    (
        r"\begin{equation} x+y \end{equation}",
        r"\begin{equation}x + y\end{equation}"
    ),
    (
        r"\begin{align} x &= y \end{align}",
        r"\begin{align}x &= y\end{align}"
    ),
]

df = pd.DataFrame(
    math_examples,
    columns=["LaTeX ban đầu", "Biểu diễn chuẩn kỳ vọng"]
)

display(
    df.style
    .format(lambda value: f"<code>{value}</code>", escape="html")
    .hide(axis="index")
    .set_properties(**{
        "text-align": "left",
        "white-space": "pre-wrap"
    })
    .set_table_styles([
        {"selector": "th", "props": [("text-align", "left")]}
    ])
)
```

*Bảng 5.2. Ví dụ về chuẩn hóa công thức dạng khối.*


Hàm `normalize_formula()` còn chuẩn hóa khoảng trắng xung quanh một số toán tử đơn giản (`=`, `+`, `-`, `<`, `>`) ở ngoài nhóm ngoặc và các đối số được bảo vệ. Ví dụ, các công thức dạng khối `x+y` và `x + y` có thể trở thành cùng một chuỗi chuẩn. Hàm không thực hiện rút gọn hay giải công thức.

### Bảo toàn cấu trúc công thức phức tạp

Không phải mọi môi trường toán học đều có thể chuyển sang `equation` mà không làm mất thông tin. Xét ví dụ:

```latex
\begin{align}
a &= b + c \\ 
d &= e + f \notag
\end{align}
```

Trong đó, `&` biểu thị vị trí căn chỉnh, `\\` phân tách các dòng và `\notag` điều chỉnh việc đánh số. Nếu chuyển toàn bộ khối thành một công thức đơn, quan hệ giữa các dòng hoặc cách đánh số có thể bị thay đổi.

Vì vậy, nhóm giữ môi trường gốc đối với các khối toán học có cấu trúc phức tạp, đồng thời chuẩn hóa khoảng trắng và những phần được hỗ trợ. Các lệnh `\label`, `\tag`, `\notag`, cấu trúc môi trường lồng nhau và nội dung văn bản trong `\text{...}` được bảo toàn theo các quy tắc của normalizer.


## 5.5. Bảo vệ nội dung trong quá trình chuẩn hóa

Một lệnh có thể mang ý nghĩa khác nhau tùy thuộc vào ngữ cảnh. Chẳng hạn, `\texttt` trong đoạn văn thông thường có thể được xem là định dạng, nhưng trong công thức toán học nó có thể biểu diễn văn bản hoặc một thành phần cần bảo toàn.

Nhóm sử dụng cơ chế bảo vệ và khôi phục nội dung (*protect–restore*). Trước khi thực hiện một thao tác làm sạch, hệ thống thay tạm những vùng không nên bị thay đổi bằng các placeholder duy nhất và lưu nội dung gốc trong một ánh xạ. Sau khi hoàn tất thao tác, placeholder được thay lại bằng giá trị tương ứng.

Cơ chế được áp dụng ở ba vị trí chính:

- `_protect_verbatim()`: bảo vệ các môi trường như `verbatim`, `lstlisting`, `minted` và lệnh `\verb`, vì các ký tự `%`, `$` hay `\cite` trong ví dụ mã nguồn không nhất thiết là lệnh của tài liệu.
- `_protect_math_spans()`: bảo vệ các vùng toán học khi loại lệnh định dạng và khi chuẩn hóa khoảng trắng văn bản.
- `_math_text_protect()`: bảo vệ đối số của các lệnh chứa văn bản hoặc định danh trong công thức, chẳng hạn `\text`, `\label`, `\tag` và `\operatorname`.

Ví dụ:

```latex
Text \verb|\cite{old}   100%| and \cite{old}.
```

Với ánh xạ `old → new`, kết quả chuẩn hóa là:

```latex
Text \verb|\cite{old}   100%| and \cite{new}.
```

Lệnh trích dẫn trong ví dụ mã nguồn không bị đổi, trong khi lệnh trích dẫn thực sự của câu văn được cập nhật. Phương pháp này hạn chế việc áp dụng quy tắc làm sạch sai ngữ cảnh.

## 5.6. Chuẩn hóa khóa trích dẫn

Sau khi bibliography của các phiên bản được hợp nhất, một tài liệu tham khảo có thể được gán một citation key đại diện khác với khóa được sử dụng trong mã nguồn ban đầu. Thuật toán nhận diện và hợp nhất các bản ghi được mô tả ở [Bibliography Extraction & Deduplication](05_bibliography.md). Trong phạm vi Standardization, nhiệm vụ là cập nhật các khóa trích dẫn trong nội dung để chúng thống nhất với bảng bibliography đã hợp nhất.

Hàm `build_key_resolver()` xây dựng bộ tra cứu riêng cho mỗi phiên bản. Khi gặp một citation key, hệ thống ưu tiên khớp chính xác; nếu không tìm thấy, chỉ sử dụng đối chiếu không phân biệt chữ hoa và chữ thường khi xác định được duy nhất một khóa đại diện. Nếu không có kết quả hoặc có nhiều khả năng, khóa ban đầu được giữ lại để kiểm tra ở bước QA.

Hàm `normalize_citations()` được thiết kế để nhận diện
các lệnh trích dẫn thuộc hai nhóm:

- **Single-citation commands:** `\cite`, `\citep`,
  `\citet`, `\parencite`, `\textcite`, `\autocite`,
  `\footcite`, `\supercite`, `\citeauthor`, `\citeyear`,
  `\citeyearpar`, `\citealp`, `\citealt`, `\nocite`,
  `\smartcite`, `\citefield`, `\citename` và `\citelist`.

- **Multi-citation commands:** `\cites`, `\parencites`,
  `\textcites`, `\autocites`, `\footcites`,
  `\footcitetexts`, `\supercites` và `\smartcites`.

Đối với các lệnh multicite, hệ thống có khả năng duyệt
nhiều nhóm citation key liên tiếp trong cùng một lệnh,
đồng thời bảo toàn các đối số ghi chú tùy chọn.

Quá trình chuẩn hóa chỉ cập nhật citation key, không
thay đổi kiểu trích dẫn mà tác giả đã lựa chọn.
Các lệnh không thuộc tập hỗ trợ được giữ nguyên
thay vì tự động biến đổi. Nếu nhiều khóa cùng trỏ về một khóa đại diện trong một nhóm trích dẫn, khóa đại diện chỉ xuất hiện một lần.

Ví dụ, giả sử bibliography cung cấp ánh xạ:

```python
citation_mapping = {
    "oldA": "canonical",
    "oldB": "canonical",
}
```

Nội dung trước chuẩn hóa:

```latex
Use \citep[see][p.~3]{oldA, oldB, unknown}.
```

Nội dung sau chuẩn hóa:

```latex
Use \citep[see][p.~3]{canonical,unknown}.
```

Hai khóa `oldA` và `oldB` được thay bằng `canonical`; phần ghi chú `[see][p.~3]` được giữ nguyên; khóa `unknown` không bị tự ý loại bỏ. Các trường hợp khóa chưa được giải quyết được đối chiếu với bibliography trong quy trình kiểm tra dữ liệu.

Việc cập nhật citation key trước khi so khớp nội dung giữa các phiên bản là cần thiết: hai câu có cùng văn bản nhưng sử dụng hai khóa trích dẫn cũ khác nhau có thể trở thành cùng một biểu diễn sau chuẩn hóa. Cơ chế so khớp và cấp lại ID được trình bày riêng trong [Element Deduplication & Schema](06_element_dedup.md).

## 5.7. Ví dụ tổng hợp và kiểm thử

Xét nội dung minh họa sau:

```latex
\textbf{See \cite{old,alt}} and \( x = 2 \).
```

Với ánh xạ `old → new` và `alt → new`, quá trình xử lý gồm cập nhật citation key, bỏ lệnh định dạng, chuẩn hóa công thức nội tuyến và khoảng trắng. Kết quả kỳ vọng:

```latex
See \cite{new} and $x = 2$.
```
