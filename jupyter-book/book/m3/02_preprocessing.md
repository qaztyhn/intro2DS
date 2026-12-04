---
title: 2. Chuẩn bị dữ liệu và sinh ứng viên
short_title: 02. Chuẩn bị dữ liệu
label: m3-02-preprocessing
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 2. Chuẩn bị dữ liệu và sinh ứng viên

## 2.1. Mục tiêu và nguồn dữ liệu

Nhóm tổ chức bước chuẩn bị dữ liệu thành ba phần: tạo một catalog thống nhất từ M1 và M2, chuẩn hóa metadata phục vụ so sánh, và sinh đầy đủ các cặp ứng viên trong phạm vi từng publication. 

```{mermaid}
flowchart TD
    A[M1: metadata và references] --> C[Catalog]
    B[M2: BibTeX đã hợp nhất] --> C
    C --> D[Kiểm tra schema, ID và snapshot]
    B --> E[Chuẩn hóa metadata]
    D --> E
    E --> F[Sinh toàn bộ cặp trong từng publication]
    F --> G[Tính đặc trưng]
    G --> H[pairs.parquet]
    F --> I[pairing_report.csv]
    H --> J[Gán nhãn và xếp hạng]
```

Hai khóa cần phân biệt trong toàn bộ quy trình là `arxiv_id` (ID của bài báo đang trích dẫn) và `ref_arxiv_id` (ID của công trình được trích dẫn). Khóa `citation_key` chỉ nhận diện một mục BibTeX bên trong publication; cùng một khóa có thể xuất hiện trong nhiều publication khác nhau.

## 2.2. Xây dựng catalog thống nhất

### Lựa chọn dữ liệu Milestone 1

Do quá trình crawling có thể được chạy lại để khôi phục các trường hợp lỗi, một publication có khả năng xuất hiện trong nhiều thư mục run. Hàm `load_m1_tables()` nhận danh sách run theo thứ tự cũ đến mới và duyệt ngược để ưu tiên bản gần nhất có `validation.json` với trạng thái `ok`. Nếu không có bản đã xác minh, bản gần nhất tồn tại được giữ để chẩn đoán, nhưng không được coi là dữ liệu crawl đủ điều kiện gán nhãn. Khi có consolidation plan, hệ thống đối chiếu run được chọn với plan và báo lỗi nếu không khớp.

Quy trình đọc `metadata.json`, `references.json` và thông tin validation kiểm tra ID của publication, kiểu dữ liệu của từng field và trạng thái nguồn. Nhóm giữ một dòng `papers` cho mỗi ID được giao ngay cả khi metadata chưa đầy đủ. Điều này giúp tránh việc các publication thất bại biến mất khỏi thống kê coverage.

### Chuẩn hóa định danh arXiv

Các ID có thể xuất hiện dưới dạng base ID, URL hoặc ID kèm hậu tố phiên bản. Hàm `normalize_arxiv_id()` loại bỏ những phần bao ngoài được hỗ trợ và giữ base ID. Ví dụ:

- `arXiv:2301.00001v2` → `2301.00001`.
- `https://arxiv.org/pdf/2301.00001v3.pdf` → `2301.00001`.
- `hep-th/9901001` → `hep-th/9901001` (định dạng legacy).

ID không nhận diện được trả về `None`; hệ thống không suy đoán từ một chuỗi số bất kỳ. Việc hợp nhất các phiên bản về base ID phù hợp với mục tiêu đối sánh ở cấp công trình thay vì từng phiên bản riêng lẻ.

### Lọc và hợp nhất reference

Pipeline hiện tại sử dụng tập ứng viên **arXiv-only**: chỉ các reference có `ref_arxiv_id` hợp lệ mới được đưa vào bảng ứng viên. 

Một reference có thể xuất hiện nhiều lần dưới cùng khóa `(arxiv_id, ref_arxiv_id)`. Nhóm hợp nhất metadata theo từng field bằng `merge_reference_rows()`:

1. Gom các dòng có cùng khóa sau chuẩn hóa ID.
2. Giữ giá trị không rỗng nếu chỉ có một giá trị hoặc các bản ghi bổ sung cho nhau.
3. Khi có xung đột, ưu tiên giá trị từ bản ghi nguồn ban đầu có nhiều field không rỗng hơn; phá hòa bằng thứ tự JSON chuẩn hóa.
4. Ghi warning chứa field xung đột, các giá trị và giá trị được chọn để rà soát.

Ví dụ, một dòng có tiêu đề nhưng thiếu tác giả và một dòng khác có tác giả nhưng thiếu tiêu đề sẽ đóng góp thông tin cho cùng một reference. Tuy nhiên, nếu hai danh sách tác giả xung đột, nhóm chọn một danh sách theo quy tắc trên chứ không nối chúng thành một danh sách mới. Quy tắc tất định giúp tái lập kết quả, nhưng không chứng minh metadata được chọn là đúng về mặt học thuật.

### Các bảng trung gian

Hàm `prepare_catalog()` đọc M1 và khóa truy vấn từ bảng `bibtex` của M2, kiểm tra schema bằng PyArrow và ghi bốn bảng Parquet. Bảng `queries` chỉ giữ ID publication và citation key, còn metadata đầy đủ của entry được đọc từ BibTeX khi tạo cặp.

```{code-cell} python
:tags: [remove-input]
import pandas as pd
from IPython.display import display

catalog_rows = [
    ('papers', 'arxiv_id', 'Một dòng cho mỗi publication được giao'),
    ('references', '(arxiv_id, ref_arxiv_id)', 'Metadata ứng viên arXiv sau lọc và hợp nhất'),
    ('queries', '(arxiv_id, citation_key)', 'Danh sách mục BibTeX cần đối sánh'),
    ('crawl_status', 'arxiv_id', 'Trạng thái crawl, số reference nguồn và số ứng viên'),
]
display(pd.DataFrame(catalog_rows, columns=['Bảng', 'Khóa', 'Vai trò'])
        .style.hide(axis='index').set_properties(**{'text-align':'left'}))
```

*Bảng 2.1. Các bảng catalog trung gian.*



## 2.3. Tiền xử lý metadata


### Chuẩn hóa tiêu đề

Cả tiêu đề BibTeX và tiêu đề Semantic Scholar được xử lý bằng cùng hàm `normalize_title()`. Các bước chính gồm:

- Giải mã HTML entities và bỏ các thẻ markup được hỗ trợ (HTML, MathML và một số thẻ nhà xuất bản).
- Xử lý một số lệnh LaTeX định dạng, ký tự escape, dấu nối và dấu nháy đặc thù.
- Chuyển ký hiệu Hy Lạp Unicode và các lệnh LaTeX tương ứng về tên chuẩn như `alpha`, `beta`, `theta`.
- Chuẩn hóa Unicode NFKD, casefold và loại dấu kết hợp (combining marks).
- Chuyển ký tự không phải chữ hoặc số thành khoảng trắng, gộp khoảng trắng và bỏ khoảng trắng đầu/cuối.
- Xem các placeholder tiêu đề đã xác minh (hiện có `OUP accepted manuscript`) là thiếu dữ liệu thay vì tiêu đề thực.

Các đoạn toán nằm trong dấu dollar được xử lý thêm nhằm giảm khác biệt về cách viết chỉ số, ngoặc nhóm và khoảng trắng. Đây là phép chuẩn hóa chuỗi cho matching, không phải phép biến đổi đại số. Nhóm giữ các từ phổ biến, không áp dụng stemming hoặc stop-word removal tổng quát, vì những từ ngắn và ký hiệu khoa học vẫn có thể mang thông tin phân biệt công trình.

```{code-cell} python
:tags: [remove-input]
import pandas as pd
from IPython.display import display

examples = [
    ('Planck!  RESULTS', 'planck results', 'Casefold, dấu câu và khoảng trắng'),
    ('Café Models', 'cafe models', 'Unicode NFKD và bỏ dấu kết hợp'),
    ('α decay', 'alpha decay', 'Chuẩn hóa ký hiệu Hy Lạp'),
    ('Deep-Learning', 'deep learning', 'Tách dấu nối thành khoảng trắng'),
    ('OUP accepted manuscript', '(chuỗi rỗng)', 'Placeholder được xem là thiếu title'),
]
display(pd.DataFrame(examples, columns=['Đầu vào', 'Chuỗi chuẩn kỳ vọng', 'Quy tắc'])
        .style.hide(axis='index').set_properties(**{'text-align':'left'}))
```

*Bảng 2.2. Ví dụ minh họa các quy tắc chuẩn hóa tiêu đề, không phải thống kê corpus.*

### Chuẩn hóa tên tác giả

Hàm `normalize_author()` dùng cùng cơ chế xử lý Unicode, chữ hoa/thường, dấu câu và khoảng trắng. Để giảm ảnh hưởng của việc viết tắt tên, các feature của model chủ yếu dùng họ của tác giả.

Hàm `_surname()` nhận diện cách viết BibTeX có dấu phẩy (họ đứng trước) và cách viết thông thường (họ được lấy từ token cuối). Một số hậu tố như `Jr` và `III` được bỏ qua trong cách viết thông thường. Các token đại diện cho phần tác giả chưa liệt kê như `others`, `etal` hoặc `al` không được xem là họ hợp lệ.

Ví dụ, `Smith, John`, `John Smith` và `J. Smith` đều tạo họ `smith`. Điều này giảm khác biệt về tên viết tắt, nhưng có thể nhầm những người cùng họ hoặc tên đa thành phần. Các tín hiệu họ được kết hợp với tiêu đề, năm và ID thay vì dùng độc lập để xác nhận ground truth.

### Chuẩn hóa năm và tín hiệu định danh

Năm của BibTeX phải là số nguyên hợp lệ trong khoảng 1000–9999. Năm của reference được trích từ `ref_submission_date` ở dạng năm, năm-tháng hoặc ngày ISO hợp lệ.

`extract_entry_arxiv_ids()` tìm ID của công trình được trích dẫn trong `url`, `doi` và `journal`, sử dụng ngữ cảnh rõ ràng như URL arXiv, tiền tố arXiv, DOI dạng `10.48550/arXiv...` hoặc `CoRR abs/...`. Hàm hỗ trợ trường hợp URL lưu trực tiếp ID. Không lấy `entry['arxiv_id']` để làm đáp án, vì đây là ID của publication đang trích dẫn.

Nếu một phía thiếu metadata, hệ thống giữ trạng thái thiếu thay vì biến thành điểm không tương đồng. Cách biểu diễn giá trị thiếu trong feature được trình bày ở [chương 4](#m3-04-features).


## 2.4. Sinh ứng viên theo publication

Với publication $p$, gọi $E_p$ là tập entry BibTeX và $R_p$ là tập reference arXiv đã chuẩn hóa và khử trùng. Mỗi entry $e$ là một truy vấn; các ứng viên của nó là toàn bộ $R_p$. Nhóm xây dựng tích Descartes:

$$
C_p = E_p \times R_p, \qquad |C_p| = |E_p|\,|R_p|.
$$

Nếu một publication có $m$ entry và $n$ reference, chương trình sinh đủ $m\times n$ cặp. Không ghép entry của publication này với reference thuộc publication khác, không lọc theo độ giống tiêu đề trước khi sinh cặp và không dùng nhãn để loại ứng viên ở bước này.

```{code-cell} python
:tags: [remove-input]

import pandas as pd
from IPython.display import display

matrix = pd.DataFrame(
    [[f"(e{i}, r{j})" for j in range(1, 5)]
     for i in range(1, 4)],
    index=["e1", "e2", "e3"],
    columns=["r1", "r2", "r3", "r4"]
)

matrix.index.name = "BibTeX / Reference"

display(
    matrix.style
    .set_properties(**{
        "text-align": "center",
        "padding": "14px",
        "background-color": "#dbeafe",
        "color": "#1e3a8a",
        "border": "2px solid #94a3b8"
    })
    .set_table_styles([
        {
            "selector": "th",
            "props": [
                ("text-align", "center"),
                ("padding", "10px")
            ]
        }
    ])
)
```

*Hình 2.1. Không gian ứng viên minh họa với 3 entry và 4 reference (12 cặp, chưa gán nhãn).*

Mỗi cặp có khóa duy nhất `(arxiv_id, citation_key, ref_arxiv_id)`. Các đặc trưng được tính trên từng cặp, sau đó bổ sung các đặc trưng tương đối giữa các ứng viên của cùng entry. Với $P$ publication, tổng số dòng là $\sum_{p=1}^{P}|E_p||R_p|$ cho các publication được xử lý thành công. Việc giới hạn theo publication tránh tạo tích Descartes trên toàn corpus, đồng thời không loại nhầm đáp án chỉ vì metadata không hoàn chỉnh. Hạn chế của cách tiếp cận này là đáp án ngoài tập reference M1 không thể được model khôi phục.

Metadata reference được chuẩn bị một lần cho mỗi reference; mỗi entry được chuẩn bị một lần trước vòng lặp ứng viên. Tính feature và ghi Parquet được tổ chức theo từng publication, không tích lũy toàn bộ ma trận cặp của mọi paper trong một bảng Python. Tuy vậy, catalog và BibTeX vẫn cần được đọc và tổ chức trong bộ nhớ, và một publication rất lớn vẫn có thể tạo batch lớn. Độ phức tạp số cặp là $O(mn)$; chi phí so sánh chuỗi và sắp xếp các điểm tương đối còn phụ thuộc kích thước metadata và số ứng viên.

## 2.5. Kiểm tra chất lượng và tái lập dữ liệu

### Kiểm tra tính đầy đủ của cặp

Sau khi sinh tập ứng viên, hệ thống cần bảo đảm rằng mỗi entry BibTeX được ghép với đầy đủ các reference hợp lệ thuộc cùng một publication. Việc thiếu hoặc trùng lặp cặp ứng viên có thể làm sai lệch kết quả gán nhãn, tính toán đặc trưng tương đối và xếp hạng của mô hình.

Đối với một publication $p$ có $m_p$ entry BibTeX và $n_p$ reference sau khi chuẩn hóa và loại bỏ trùng lặp, số lượng cặp ứng viên kỳ vọng là:

$$
N_{\text{expected}}(p) = m_p \times n_p
$$

Số lượng cặp thực tế phải thỏa mãn:

$$
N_{\text{actual}}(p) = N_{\text{expected}}(p)
$$

Tuy nhiên, việc kiểm tra số lượng cặp là điều kiện cần nhưng chưa đủ. Chẳng hạn, một publication có 3 entry và 4 reference phải tạo ra 12 cặp. Nếu một cặp bị thiếu nhưng một cặp khác xuất hiện hai lần, tổng số cặp vẫn bằng 12 mặc dù dữ liệu không còn chính xác.

Do đó, nhóm kết hợp hàm `validate_pairs()` với các bước kiểm tra trong pipeline để bảo đảm những điều kiện sau:

- **Uniqueness:** Mỗi cặp được xác định duy nhất bởi bộ khóa `(arxiv_id, citation_key, ref_arxiv_id)`, không tồn tại các cặp trùng lặp.
- **Publication consistency:** Entry và reference trong mỗi cặp phải thuộc không gian ứng viên của cùng một publication.
- **Candidate completeness:** Mỗi entry phải được ghép với toàn bộ tập reference hợp lệ của publication tương ứng.
- **Query consistency:** Tập citation key được sử dụng để sinh cặp phải trùng khớp với tập `queries` đã xây dựng trong catalog.
- **Count consistency:** Tổng số cặp thực tế phải bằng tích số lượng entry và số lượng reference.

Nếu một trong các điều kiện trên không được đáp ứng, hệ thống ghi nhận lỗi thay vì tự động loại bỏ các bản ghi không phù hợp. Điều này giúp tránh việc vô tình làm thay đổi không gian ứng viên và ảnh hưởng đến tính công bằng của quá trình đánh giá mô hình.

### Xác định publication đủ điều kiện

Một publication chỉ được đánh dấu đủ điều kiện tại bước pairing khi có trạng thái crawl sử dụng được, có ít nhất một entry BibTeX, có ít nhất một reference ứng viên và vượt qua các bước kiểm tra tính toàn vẹn.

Các trường hợp không đáp ứng điều kiện được ghi nhận với nguyên nhân cụ thể:

| Trạng thái | Nguyên nhân |
|:---|:---|
| `unusable_crawl` | Dữ liệu reference có trạng thái crawl không phù hợp để sử dụng. |
| `no_bibtex` | Publication không có entry BibTeX để đối sánh. |
| `no_candidates` | Publication không có reference ứng viên mang arXiv ID hợp lệ. |
| `error:...` | Phát sinh lỗi trong quá trình xử lý hoặc kiểm tra tính toàn vẹn. |

Kết quả kiểm tra của từng publication được lưu trong file csv, bao gồm số lượng entry, số lượng reference, số cặp đã tạo, số entry được luật tự động xác định là match, trạng thái đủ điều kiện và nguyên nhân loại trừ. Việc lưu lại cả những publication không đủ điều kiện giúp nhóm theo dõi chất lượng dữ liệu đầu vào, xác định nguyên nhân làm giảm phạm vi đối sánh và tránh loại bỏ dữ liệu một cách âm thầm.

### Bảo đảm snapshot nhất quán

Dữ liệu đầu vào của Milestone 3 được kế thừa từ Milestone 1 và Milestone 2. Trong quá trình phát triển, các milestone trước có thể được chạy lại để khắc phục lỗi, bổ sung dữ liệu hoặc cải thiện thuật toán chuẩn hóa và loại bỏ trùng lặp. Những thay đổi này có thể ảnh hưởng đến nội dung BibTeX, citation key và tập reference được sử dụng trong quá trình đối sánh.

Chẳng hạn, một tài liệu tham khảo có citation key là `smith2020` tại thời điểm sinh cặp ứng viên, nhưng sau khi chạy lại quá trình deduplication, khóa này có thể được hợp nhất thành `smith2020a`. Nếu bước gán nhãn hoặc huấn luyện sử dụng dữ liệu mới trong khi các cặp ứng viên vẫn được tạo từ dữ liệu cũ, mối liên kết giữa entry, reference và nhãn ground truth có thể không còn chính xác.

Để giải quyết vấn đề này, nhóm sử dụng cơ chế xác minh snapshot thông qua **SHA-256 checksum**. Quá trình xác minh được thực hiện qua ba bước:

1. **Xác minh trước khi xử lý:** Tính checksum của ba bảng `bibtex`, `elements` và `hierarchy`, sau đó đối chiếu với checksum được bàn giao từ Milestone 2. Nếu phát hiện sai khác, chương trình dừng trước khi sinh cặp ứng viên.
2. **Kiểm tra sau khi xử lý:** Tính lại checksum của dữ liệu đầu vào và đối chiếu với giá trị được ghi nhận ban đầu nhằm phát hiện những thay đổi xảy ra trong quá trình thực thi.
3. **Lưu thông tin truy xuất nguồn gốc:** Ghi lại checksum của các bảng đầu vào, kết quả đầu ra, danh sách publication, cấu hình thực thi, random seed và Git commit trong `manifest.json`.

```{mermaid}
flowchart TD
    A[Snapshot dữ liệu M2] --> B[Tính SHA-256]
    C[Checksum bàn giao] --> D{Checksum trùng khớp?}
    B --> D
    D -->|Không| E[Dừng xử lý]
    D -->|Có| F[Candidate Generation]
    F --> G[Kiểm tra lại checksum]
    G --> H{Dữ liệu không thay đổi?}
    H -->|Không| I[Đánh dấu kết quả không hợp lệ]
    H -->|Có| J[Lưu kết quả và manifest]
    J --> K[Data Labelling và Modeling]
```

Cơ chế này không chỉ được áp dụng đối với bảng `bibtex`, vốn là đầu vào trực tiếp của quá trình tính đặc trưng, mà còn đối với `elements` và `hierarchy`. Mặc dù hai bảng này không tham gia trực tiếp vào việc tính toán 23 đặc trưng hiện tại, việc xác minh chúng giúp bảo đảm các bảng trong tập dữ liệu cuối cùng được tạo từ cùng một snapshot của Milestone 2.

Các lượt chạy chưa xác minh đầy đủ checksum bàn giao chỉ được sử dụng cho mục đích thử nghiệm và chẩn đoán, không đủ điều kiện để xuất tập dữ liệu chính thức.

Việc sử dụng checksum mang lại hai lợi ích chính:

- **Data Integrity:** Phát hiện sự thay đổi của dữ liệu giữa các giai đoạn và ngăn việc sử dụng kết quả trung gian không còn tương thích với dữ liệu nguồn.
- **Reproducibility:** Cho phép xác định chính xác tập dữ liệu, cấu hình và phiên bản mã nguồn đã được sử dụng trong một lượt thực nghiệm, hỗ trợ tái lập kết quả và truy xuất nguyên nhân khi xảy ra sai khác.

Tuy nhiên, checksum chỉ xác minh tính toàn vẹn và nhất quán của dữ liệu ở cấp độ nội dung tệp, không chứng minh dữ liệu đã được phân tích hoặc gán nhãn chính xác về mặt ngữ nghĩa.
