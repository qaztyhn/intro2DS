---
title: 3. Các bước trong pipeline
short_title: 03. Các bước xử lý
label: m1-03-pipeline-stages
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 3. Các bước trong pipeline

Quy trình thu thập dữ liệu (crawling pipeline) gồm 5 công đoạn: Discovery, Download, Extract, References và Storage. Mỗi công đoạn có đầu vào, trạng thái và bản ghi riêng để theo dõi kết quả xử lý; kiểm định corpus đối chiếu hợp đồng giữa các công đoạn.

---

## 3.1. Discovery (Khám phá siêu dữ liệu)

Giai đoạn Discovery có nhiệm vụ thu thập thông tin mô tả của các bài báo khoa học từ arXiv, tạo cơ sở cho các công đoạn xử lý tiếp theo. Đầu vào của giai đoạn này là danh sách mã định danh arXiv (arxiv_id) không chứa hậu tố phiên bản, được đọc từ tệp cấu hình ids_file. Thông qua arXiv API, hệ thống xác định các thông tin như tiêu đề, tác giả, ngày nộp, thông tin xuất bản và đặc biệt là số lượng phiên bản của từng bài báo.
Hệ thống gửi yêu cầu tới arXiv API theo từng batch. Danh sách ID đầu vào được chia thành các nhóm có kích thước xác định bởi discovery_batch_size. Quy trình thực hiện gồm các bước:
1. Đọc danh sách arXiv ID và chia thành các batch.
2. Kiểm tra dữ liệu đã tồn tại để bỏ qua những bài báo có metadata hoàn chỉnh.
3. Gửi truy vấn arXiv API cho các ID cần thu thập trong batch.
4. Ánh xạ kết quả trả về với đúng arXiv ID, không phụ thuộc vào thứ tự phản hồi.
5. Xác định phiên bản mới nhất và xây dựng danh sách các phiên bản của từng bài.
6. Thu thập ngày sửa đổi của các phiên bản và lưu metadata vào tệp JSON.


Đối với mỗi bài báo, arXiv API cung cấp thông tin của phiên bản mới nhất. Từ hậu tố phiên bản vN, hệ thống xác định được tổng số phiên bản và xây dựng danh sách từ v1 đến vN. Bên cạnh đó, Discovery thu thập thời điểm nộp phiên bản đầu tiên và thời điểm sửa đổi của các phiên bản tiếp theo.

Đối với các arXiv ID dạng mới, hệ thống có thể gom những phiên bản trung gian vào các truy vấn theo batch để lấy ngày cập nhật. Ngày cập nhật của phiên bản mới nhất được lấy trực tiếp từ kết quả Discovery ban đầu.

Trong trường hợp truy vấn lịch sử phiên bản không thành công hoặc không trả về đầy đủ dữ liệu, hệ thống sử dụng cơ chế dự phòng (fallback), bao gồm truy vấn riêng từng bài báo. Nếu không thể thu thập đầy đủ ngày sửa đổi nhưng vẫn xác định được danh sách phiên bản, bài báo vẫn có thể được tiếp tục xử lý. Khi đó, revised_dates được để là null và thông tin cảnh báo được ghi vào nhật ký.


## 3.2. Download (Tải mã nguồn và tầng HTTP)

Sau khi Discovery xác định danh sách phiên bản, khâu Download tải gói mã nguồn nguyên bản của **từng phiên bản** `v1 … vN` về máy cục bộ. Mỗi phiên bản là một request riêng, các request chạy tuần tự và dùng chung một bộ điều tốc.

### Điểm cuối phục vụ mã nguồn

arXiv phục vụ mã nguồn qua máy chủ mirror `export.arxiv.org`. Thay vì tải tệp PDF đã biên dịch, pipeline gọi trực tiếp endpoint có hậu tố phiên bản:

```text
https://export.arxiv.org/src/{arxiv_id}v{version}
```

| Lựa chọn | Lý do |
|:--|:--|
| `export.arxiv.org`, không phải `arxiv.org` | Luồng tải tự động sử dụng mirror phục vụ truy cập bằng chương trình. Cào dày đặc trang chính `arxiv.org` sẽ bị nhận diện là robot và bị chặn HTTP 403 |
| Hậu tố `vN` trong URL | Đây là cách duy nhất lấy từng bản sửa đổi riêng lẻ, đúng yêu cầu thu thập mọi phiên bản |
| Tải từng bài, không tải kho S3 | Kho nguồn đầy đủ cỡ nhiều TB và tính phí theo người yêu cầu (requester-pays); nhóm chỉ cần 5.000 bài trong dải được giao |
| `requests` cùng tầng HTTP tự viết | Giãn cách, retry, ghi nguyên tử và đo lường nằm ở một chỗ (`utils/http.py`) và dùng chung cho các module gọi HTTP |

### Quy trình cho mỗi bài (`m1/src/downloader/http.py`)

1. Đọc `metadata.json`. Nếu Discovery chưa `ok` hoặc không có danh sách phiên bản thì bỏ qua bài (ghi event `skipped`).
2. Với mỗi phiên bản trong `versions`: nếu `manifest.json` đã có `download_status = ok` thì bỏ qua (resume).
3. Tải về `tmp/<paper_key>/v<N>/source.archive`. Phản hồi rỗng (0 byte) bị coi là lỗi `INVALID_RESPONSE` và tệp rỗng bị xóa.
4. Nhận diện định dạng, rồi ghi `manifest.json` với `download_status = ok`.
5. Nếu lỗi, `manifest.json` được ghi với `download_status = failed` kèm `error_code`; ngoại lệ ngoài dự kiến cũng để lại manifest (mã `INVALID_RESPONSE`). Một phiên bản lỗi **không** làm dừng các phiên bản còn lại của bài. Hàm trả về số phiên bản `ok / failed / skipped`.

### Tầng HTTP chung (`m1/src/utils/http.py`)

- **Điều tốc tập trung (`Throttle`).** Giãn cách tối thiểu $\ge 3.0$ giây (tham số `arxiv_delay_seconds`) giữa hai request, đo bằng đồng hồ đơn điệu `time.monotonic()`. `Throttle.wait()` được gọi trước **mọi** lần thử, kể cả lần thử lại, nên retry không làm vượt giới hạn của arXiv.
- **Streaming và ghi nguyên tử.** Request dùng `stream=True` và đọc theo khối 64 KB (`chunk_size=65536`). Dữ liệu được ghi vào tệp tạm `.part` trong cùng thư mục (`NamedTemporaryFile`); chỉ khi tải xong mới `os.replace()` sang tên chính thức. Lần thử lỗi sẽ xóa tệp tạm và không đụng tới tệp đích cũ.
- **Thử lại và lùi cấp số nhân.** Các tình huống được thử lại: mã 408, 429, 500, 502, 503, 504, timeout (30 giây mỗi request), mất kết nối và luồng dữ liệu bị cắt. Với `max_retries = 3`, mỗi lần tải có tối đa 4 request, và mỗi lần thử lại tải lại từ đầu. `Retry-After` hợp lệ được chặn trên 300 giây cho HTTP 429/503 và 30 giây cho trạng thái khác. Nếu header không hợp lệ hoặc không có, dùng exponential backoff với giới hạn 30 giây:

$$\text{delay} = \min\left(\text{base\_delay} \times 2^{\text{attempt}},\ 30\right), \quad \text{base\_delay} = 2\ \text{s}$$

Giá trị base delay mặc định là 2 giây; cách xử lý header và pacing được trình bày ở mục 4.2.

- **Không thử lại.** Lỗi TLS (`SSLError`, báo `NETWORK_ERROR`), HTTP 404 (`NOT_FOUND`) và các mã 4xx khác (`HTTP_4XX`), vì thử lại không thay đổi kết quả. Danh sách mã lỗi đầy đủ ở [](#m1-04-fault-tolerance).
- **Nhận diện bằng header.** Mỗi request mang `User-Agent` mô tả rõ nhóm và email liên hệ, theo yêu cầu của arXiv.
- **Hook đo lường.** Mỗi lần thử gọi hook `on_attempt` ghi mã trạng thái và thời lượng thuần của request (không tính thời gian chờ) phục vụ thống kê ở [](#m1-05-results).

### Nhận diện định dạng và manifest (`m1/src/downloader/http.py`)

Hàm `detect_format` chỉ đọc *magic bytes* (512 byte đầu của tệp):

| Dấu hiệu | `source_format` |
|:--|:--|
| Bắt đầu bằng `\x1f\x8b`; sau khi giải nén gzip, byte 257–261 là `ustar` | `tar.gz` |
| Bắt đầu bằng `\x1f\x8b`, không có `ustar` bên trong | `gz` (một tệp đơn) |
| `ustar` tại offset 257 | `tar` |
| Bắt đầu bằng `%PDF` | `pdf` (bài chỉ có PDF, không có nguồn TeX) |
| Không khớp mẫu nào | `unknown` |

- Gzip không đọc được gây lỗi `CORRUPT_SOURCE` ngay tại bước này, và phiên bản được đánh dấu `failed`.
- Định dạng `pdf` và `unknown` **không** bị coi là lỗi tải: `download_status` vẫn là `ok`. Việc chúng có dùng được hay không (mã `NO_TEX_SOURCE`, `UNSUPPORTED_FORMAT`) do bước Extract quyết định ở mục 3.3.

Mỗi phiên bản có một `versions/vN/manifest.json`. Khâu Download điền các trường sau, còn các trường của Extract giữ trạng thái chờ:

| Nhóm trường | Trường | Giá trị sau Download |
|:--|:--|:--|
| Định danh | `arxiv_id`, `version`, `versioned_id` | Ví dụ `2507.01659`, `2`, `2507.01659v2` |
| Kết quả tải | `download_status`, `error_code`, `source_format`, `archive_path`, `archive_bytes` | `ok` hoặc `failed`; đường dẫn tương đối so với thư mục chạy |
| Dành cho Extract | `extract_status`, `parse_status`, `source_files`, `unpacked_total_bytes`, `kept_source_bytes` | `pending` hoặc rỗng, được điền ở bước sau |

---

## 3.3. Extract (Trích xuất và bảo toàn mã nguồn)

### Mục tiêu

Công đoạn Extract chuyển đổi gói mã nguồn tải từ arXiv thành tập tài nguyên văn bản có tổ chức, phục vụ lưu trữ corpus và phân tích cấu trúc bài báo.

Một archive có thể chứa nhiều loại tài nguyên, bao gồm mã LaTeX, BibTeX, bibliography đã biên dịch, tệp định nghĩa, tệp phụ thuộc và hình ảnh.

Do đó, hệ thống cần giải quyết đồng thời ba yêu cầu:

- Giữ nguyên nội dung gốc của các tệp LaTeX và BibTeX thuộc corpus.
- Loại bỏ các tài nguyên không cần thiết đối với bài toán phân tích văn bản.
- Bảo toàn và chuyển đổi những tài nguyên có thể đóng góp vào việc tái tạo cấu trúc hoặc bibliography của bài báo.

Hệ thống thực hiện chính sách `preserve-convert-v1`, kết hợp trích xuất có chọn lọc, nhận diện tài nguyên văn bản và chuyển đổi nguồn.

### Quy trình trích xuất

```{mermaid}
flowchart TD
    A[Raw source archive] --> B[Nhận diện định dạng]
    B --> C{Định dạng được hỗ trợ?}

    C -->|Không| D[Ghi trạng thái failed]
    C -->|Có| E[Kiểm tra an toàn và giới hạn tài nguyên]

    E --> F[Phân loại tài nguyên]
    F --> G[Giữ tài nguyên được chọn]
    F --> H[Ghi nhận tài nguyên bị loại]

    G --> I[original_assets]
    I --> J[Chuyển đổi tài nguyên]
    I --> K[Xây dựng corpus M1]
    J --> L[source]
    J --> K
    K --> M[m1_source]

    H --> N[Source assets audit]
    J --> N
    M --> O[Manifest]
    L --> O
    N --> O
```

Đầu vào của công đoạn là archive và manifest của từng version. Hệ thống chỉ thực hiện trích xuất khi Download đã thành công và thông tin định danh của manifest hợp lệ.

Mỗi version được xử lý độc lập. Lỗi tại một version không làm mất dữ liệu đã thu thập của các version khác.

### Nhận diện định dạng nguồn

Các định dạng nguồn được nhận diện dựa trên nội dung tệp thay vì chỉ dựa vào phần mở rộng.

| Định dạng | Phương thức xử lý |
|:---|:---|
| Tar | Duyệt và trích xuất từng thành phần |
| Tar.gz | Giải nén gzip và xử lý nội dung tar |
| TeX đơn | Lưu dưới tên `main.tex` |
| Gzip chứa TeX | Giải nén và tạo `main.tex` |
| PDF hoặc gzip chứa PDF | Ghi nhận nguồn không chứa TeX |
| DOCX được nhận diện hợp lệ | Ghi nhận nguồn không chứa TeX |
| Không nhận diện được | Ghi nhận `UNSUPPORTED_FORMAT` |

Đối với nguồn TeX đơn, hệ thống kiểm tra các mẫu lệnh LaTeX trong phần đầu nội dung. Đây là phương pháp nhận diện dựa trên cú pháp, không phải quá trình phân tích hay biên dịch hoàn chỉnh tài liệu.

### Phân loại tài nguyên

Các tài nguyên được phân thành hai nhóm chính:

**Core Assets:** Các tệp nguồn thiết yếu như `.tex`, `.bib`, `.bbl` và các tệp có tên đặc biệt được chính sách lựa chọn.

**Optional Assets:** Các tài nguyên hỗ trợ quá trình phân tích hoặc xác định quan hệ phụ thuộc, chẳng hạn `.sty`, `.cls`, `.inc`, `.ltx`, `.latex`, `.tikz`, `.pgf` và những tệp văn bản có nội dung phù hợp.

Hệ thống kết hợp phần mở rộng, kiểm tra nội dung văn bản và quan hệ phụ thuộc tĩnh để xác định các tài nguyên cần giữ.

Một số tệp không có phần mở rộng hoặc sử dụng phần mở rộng không phổ biến vẫn có thể được lựa chọn nếu chứa nội dung nguồn phù hợp hoặc được tham chiếu thông qua các lệnh nhúng tệp.

Tài nguyên nhị phân, hình ảnh và các tệp không thuộc phạm vi phân tích không được đưa vào corpus văn bản.

### Tổ chức các lớp dữ liệu nguồn

Sau quá trình lựa chọn, dữ liệu được tổ chức thành ba lớp:

| Thư mục | Nội dung | Mục đích |
|:---|:---|:---|
| `original_assets/` | Các tài nguyên văn bản được giữ với tên và nội dung gốc | Kiểm tra, truy xuất nguồn gốc và chuyển đổi lại |
| `m1_source/` | Corpus M1 gồm TeX, BibTeX và BBL được xử lý theo chính sách bibliography | Lưu trữ và thống kê corpus |
| `source/` | Các tệp `.tex` và `.bib` dẫn xuất | Đầu vào cho parser M2 |

Các tệp `.tex` và `.bib` thuộc `m1_source/` được bảo toàn nội dung gốc. Đối với BBL, hệ thống tạo BibTeX dẫn xuất khi có thể chuyển đổi và giữ BBL gốc khi quá trình chuyển đổi thất bại hoặc chưa đầy đủ.

Thư mục `source/` chứa đầu vào được chuẩn bị cho Milestone 2. Một số tệp có thể được đổi phần mở rộng hoặc viết lại đường dẫn phụ thuộc nhằm hỗ trợ quá trình phân tích.

Việc tách riêng ba lớp dữ liệu giúp tránh thay đổi trực tiếp nguồn gốc khi thực hiện chuyển đổi.

### Chuyển đổi tài nguyên

| Tài nguyên đầu vào | Kết quả xử lý |
|:---|:---|
| `.tex`, `.bib` | Giữ nguồn và chuẩn bị đầu vào tương ứng |
| Classic BBL chứa `\bibitem` | Tạo đầu vào `.bbl.tex` để giữ nội dung trích dẫn |
| BibLaTeX/Biber BBL | Chuyển đổi các trường được hỗ trợ thành BibTeX |
| AMSRefs BBL | Chuyển đổi thành BibTeX khi nhận diện được cấu trúc |
| `.ltx`, `.latex` | Tạo tệp `.tex` tương ứng |
| `.inc`, `.tikz`, `.pgf` | Có thể tạo nguồn `.tex` khi được sử dụng qua quan hệ phụ thuộc phù hợp |
| `.txt` chứa BibTeX hợp lệ | Tạo tệp `.bib` |
| `.txt` chứa tài liệu LaTeX phù hợp | Tạo tệp `.tex` |
| Tệp không có phần mở rộng | Nhận diện nội dung và tạo nguồn dẫn xuất khi đủ điều kiện |
| `00README.json` | Lưu thông tin hỗ trợ xác định compilation root |

Đối với các tài nguyên được đổi tên, hệ thống có thể viết lại những đường dẫn phụ thuộc tĩnh đã xác định được để duy trì liên kết giữa các tệp.

Quá trình chuyển đổi không thực thi LaTeX, không tự suy đoán metadata bibliography bị thiếu và không chuyển đổi PDF thành mã TeX.

Các trường hợp cú pháp không được hỗ trợ, đường dẫn mơ hồ hoặc xung đột dữ liệu được ghi nhận bằng cảnh báo.

### Giới hạn tài nguyên

Archive có thể chứa số lượng lớn tệp hoặc dữ liệu có kích thước giải nén cao hơn đáng kể so với kích thước nén.

Hệ thống sử dụng `ExtractionLimits` để kiểm soát tài nguyên trong quá trình xử lý.

| Tham số | Giá trị mặc định |
|:---|---:|
| `max_archive_bytes` | 1.024 MiB |
| `max_unpacked_bytes` | 2.048 MiB |
| `max_file_bytes` | 64 MiB |
| `max_members` | 10.000 |
| `max_staged_bytes` | 512 MiB |
| `max_optional_file_bytes` | 8 MiB |

Các giới hạn trên kiểm soát kích thước dữ liệu được tải, tổng dung lượng giải nén, kích thước từng tài nguyên và dung lượng staging.

Core Assets được ưu tiên trong ngân sách lưu trữ. Optional Assets có thể bị bỏ qua nếu vượt quá giới hạn kích thước hoặc không đáp ứng điều kiện lựa chọn.

Những giới hạn này không tương đương với giới hạn cứng về CPU, RAM hoặc thời gian xử lý.

### An toàn khi trích xuất

Hệ thống không sử dụng trực tiếp `extractall()` để giải nén toàn bộ archive.

Thay vào đó, mỗi thành phần được kiểm tra trước khi ghi vào hệ thống tệp. Các kiểm tra bao gồm:

- Đường dẫn tuyệt đối hoặc đường dẫn thoát khỏi thư mục đích.
- Đường dẫn không hợp lệ trên hệ thống tệp.
- Liên kết mềm, liên kết cứng và các tệp đặc biệt.
- Đường dẫn trùng lặp hoặc xung đột.
- Kích thước khai báo và tính đầy đủ của dữ liệu.
- Giới hạn số lượng thành phần và dung lượng giải nén.

Các mục không an toàn không được sử dụng làm đường dẫn ghi tệp.

Tùy theo loại tài nguyên và mức độ vi phạm, hệ thống có thể bỏ qua thành phần, công bố kết quả không đầy đủ hoặc dừng toàn bộ quá trình trích xuất của version.

### Trạng thái trích xuất

| Trạng thái | Điều kiện |
|:---|:---|
| `ok` | Có ít nhất một tệp TeX đầu ra và không có lỗi trích xuất |
| `empty` | Nguồn được xử lý hợp lệ nhưng không có TeX |
| `partial` | Kết quả được công bố nhưng có Core Assets bị bỏ qua theo chính sách an toàn |
| `failed` | Không thể hoàn tất quá trình trích xuất |

Trạng thái `partial` được ghi kèm `CORE_ASSETS_SKIPPED` và danh sách `skipped_core_assets`.

Trạng thái `empty` được ghi kèm `NO_TEX_SOURCE`. Một version không có TeX vẫn có thể chứa thông tin bibliography được giữ lại.

Trạng thái `ok` chỉ xác nhận quá trình trích xuất đã đạt điều kiện của công đoạn này, không chứng minh rằng mã LaTeX có thể được biên dịch hoặc phân tích hoàn chỉnh.

### Audit và truy xuất nguồn gốc

Mỗi version được xử lý theo chính sách preserve/convert có một tệp `source_assets_audit.json`.

Tệp này ghi nhận các thông tin như:

- Danh sách thành phần trong archive.
- Tên, phần mở rộng và kích thước tài nguyên.
- Quyết định giữ lại hoặc loại bỏ.
- Nguyên nhân tài nguyên không được sử dụng.
- Kết quả chuyển đổi và các cảnh báo.
- Trạng thái hoàn tất của quá trình quét archive.
- Thông tin SHA-256 phục vụ truy xuất nguồn gốc.

Thông tin về quá trình chuyển đổi được lưu bổ sung trong `recovery_provenance.json`.

Đối với dữ liệu dẫn xuất, `kept_source_bytes` biểu thị dung lượng đầu vào của M2. Dung lượng corpus M1 được ghi riêng trong `m1_source_bytes`.

Dung lượng giải nén gốc được lấy từ audit thay vì giả định rằng dữ liệu dẫn xuất có cùng kích thước với nguồn ban đầu.

---

## 3.4. References (Thu thập metadata tài liệu tham khảo)

Giai đoạn References sử dụng Semantic Scholar Academic Graph API để thu thập danh sách tài liệu khoa học được một publication trích dẫn.

Đầu vào là arXiv ID của publication nguồn. Đầu ra là danh sách reference cùng các metadata phục vụ quá trình phân tích và đối sánh tài liệu tham khảo.

### Truy vấn Semantic Scholar API

Hệ thống sử dụng endpoint:

```text
https://api.semanticscholar.org/graph/v1/paper/ARXIV:{arxiv_id}/references
```

Các trường dữ liệu được yêu cầu bao gồm:

```text
title, authors, externalIds, publicationDate
```

Nếu biến môi trường `S2_API_KEY` tồn tại, hệ thống gửi API key thông qua header `x-api-key`.

API key không được lưu trực tiếp trong mã nguồn hoặc tệp cấu hình của repository.

### Pagination

Semantic Scholar có thể chia danh sách tài liệu tham khảo thành nhiều trang.

Mỗi request yêu cầu tối đa 1.000 reference. Hệ thống bắt đầu tại `offset = 0` và sử dụng trường `next` trong phản hồi để xác định offset của trang tiếp theo.

```{mermaid}
flowchart TD
    A[arXiv ID] --> B[offset = 0]
    B --> C[Truy vấn Semantic Scholar]
    C --> D{Trang hợp lệ?}
    D -->|Không| E[Ghi failed]
    D -->|Có| F[Tích lũy reference]
    F --> G{Có next offset?}
    G -->|Có| H[Cập nhật offset]
    H --> C
    G -->|Không| I[Chuẩn hóa metadata]
    I --> J[Lưu references.json]
```

Mỗi trang được kiểm tra trước khi sử dụng:

- Phản hồi phải có cấu trúc JSON phù hợp.
- Offset trả về phải khớp với offset được yêu cầu.
- Trường `data` phải là một danh sách.
- Offset tiếp theo phải lớn hơn offset hiện tại.
- Không chấp nhận trang rỗng nhưng vẫn khai báo offset tiếp theo.

Nếu một trang không hợp lệ hoặc không thể thu thập thành công sau các lần thử lại, toàn bộ kết quả chưa hoàn chỉnh của thao tác sẽ bị loại bỏ.

Cơ chế này ngăn việc lưu một danh sách reference bị thiếu nhưng vẫn đánh dấu quá trình thu thập là thành công.

### Chuẩn hóa metadata

Dữ liệu thu được được ánh xạ về schema thống nhất:

| Trường | Ý nghĩa |
|:---|:---|
| `arxiv_id` | ID của publication đang trích dẫn |
| `ref_arxiv_id` | ID arXiv của tài liệu được trích dẫn |
| `ref_title` | Tiêu đề tài liệu được trích dẫn |
| `ref_authors` | Danh sách tên tác giả |
| `ref_submission_date` | Ngày lấy từ `publicationDate` của Semantic Scholar |
| `ref_s2_id` | Mã định danh Semantic Scholar của tài liệu được trích dẫn |

Trường `ref_arxiv_id` được lấy từ `externalIds.ArXiv`. Nếu thông tin này không tồn tại, hệ thống giữ bản ghi reference với giá trị `null`.

Các metadata tùy chọn chưa xác định được không được tự động suy đoán. Danh sách tác giả thiếu hoặc không hợp lệ được xử lý thành danh sách rỗng hoặc chỉ giữ các tên tác giả có thể đọc được.

Nếu một mục không chứa đối tượng `citedPaper`, mục đó không đủ thông tin để chuẩn hóa và được bỏ qua.

Cần lưu ý `ref_submission_date` sử dụng ngày xuất bản do Semantic Scholar cung cấp. Giá trị này không nhất thiết trùng với ngày tài liệu được nộp lần đầu trên arXiv.

### Trạng thái thu thập

| Trạng thái | Điều kiện |
|:---|:---|
| `ok` | Hoàn tất truy vấn và danh sách reference gốc do API trả về không rỗng |
| `empty` | API không trả về reference, kèm `NO_REFERENCES_RETURNED` |
| `failed` | Quá trình truy vấn hoặc kiểm tra phản hồi thất bại |

Trạng thái `ok` được xác định từ danh sách phản hồi gốc. Do đó, danh sách sau chuẩn hóa vẫn có thể rỗng nếu mọi mục đều thiếu đối tượng `citedPaper`.

Kết quả cuối cùng được lưu trong `references.json`, bao gồm arXiv ID, trạng thái, mã lỗi, nguồn dữ liệu, thời điểm thu thập và danh sách reference.

### Điều tiết tần suất truy cập

References sử dụng một bộ điều tốc độc lập với arXiv Lane.

| Điều kiện | Khoảng cách tối thiểu |
|:---|---:|
| Có `S2_API_KEY` | 1 giây |
| Không có `S2_API_KEY` | 3 giây |

Các lỗi tạm thời được xử lý thông qua cơ chế retry và backoff chung của tầng HTTP.

| Tham số | Giá trị cấu hình |
|:---|---:|
| `s2_max_retries` | 3 |
| `s2_backoff_base_seconds` | 5 |
| `pipeline_references_queue` | 4 |
| Số References Worker | 1 |



## 3.5. Storage (Tổ chức lưu trữ và mô hình dữ liệu)

### Vai trò và cấu trúc lưu trữ

Dữ liệu của từng bài báo được tổ chức độc lập theo ba cấp: lần chạy, bài báo và phiên bản. Các công đoạn ghi kết quả trực tiếp vào vị trí chuẩn; [hàm tích hợp `store_paper()`][storage-hook-code] ở cuối pipeline kiểm định dữ liệu đã có và ghi `validation.json`. Module không sao chép corpus sang một hệ lưu trữ thứ hai hoặc tạo cơ sở dữ liệu.

```text
experiments/<run_id>/
├── run.json                         # Cấu hình, danh sách ID, môi trường và trạng thái lần chạy
├── events.jsonl                     # Nhật ký nghiệp vụ của pipeline
├── metrics_events.jsonl             # Thời gian thao tác/attempt, mẫu RAM và dung lượng đĩa
├── papers/
│   └── <paper_key>/                 # Ví dụ: 2507-01659
│       ├── metadata.json           # Metadata và danh sách version của bài
│       ├── references.json         # References cấp bài, dùng chung các version
│       ├── validation.json         # Báo cáo kiểm định dữ liệu của bài
│       └── versions/
│           ├── v1/
│           │   ├── manifest.json   # Định danh, trạng thái và danh sách tệp của version
│           │   └── source/         # Các tệp .tex/.bib, giữ cấu trúc thư mục con
│           │       ├── main.tex
│           │       └── references.bib
│           └── v2/
│               ├── manifest.json
│               └── source/
└── tmp/<paper_key>/v<N>/
    └── source.archive              # Archive trung gian do Download ghi
```

`experiments` là `output_root` mặc định; tên tệp trong sơ đồ chỉ minh họa cách tổ chức, không yêu cầu mỗi version có `main.tex` hoặc `.bib`. Hàm [`paper_key()`][common-io-code] đổi `.` thành `-` và `/` thành `__`, chẳng hạn `hep-th/9901001` thành `hep-th__9901001`; ID gốc vẫn nằm trong JSON. `papers/` chứa corpus và bản ghi mô tả, `tmp/` chứa archive trung gian, còn JSONL phục vụ theo dõi thực thi. Mặc định Extract giữ archive sau xử lý; khi bật `delete_archive_after_extract`, archive chỉ bị xóa nếu extraction `ok` và nguồn đã công bố vượt qua kiểm tra cache.

### Thiết kế schema và hợp đồng dữ liệu

Pipeline nhiều module cần thống nhất tên trường, kiểu dữ liệu và ý nghĩa trạng thái để một công đoạn có thể đọc kết quả của công đoạn trước. Trong bản triển khai, hợp đồng dữ liệu (*Data Contract*) được thể hiện qua [`schema.py`][schema-code] và [các hàm validation][validation-records-code]: Discovery cung cấp ID và danh sách version; Download khởi tạo manifest; Extract bổ sung danh sách tệp và số đo vào manifest; References tạo các bản ghi cùng ID bài trích dẫn; Storage đối chiếu các thành phần đó. Không phải mọi điểm ghi đều gọi validator trước khi ghi, nên hợp đồng còn được kiểm tra ở bước cuối.

Về mặt kỹ thuật, ba cấp lưu trữ phân tách ba loại ngữ cảnh: `run` lưu cấu hình, đầu vào và môi trường; `paper` giữ metadata cùng references của một bài; `version` giữ archive, nguồn và trạng thái riêng của từng bản nộp. Base ID nhận diện bài xuyên suốt pipeline, còn `versioned_id = <arxiv_id>v<N>` xác định chính xác bản được tải. Cấu trúc này hỗ trợ đối chiếu nhiều phiên bản mà không trộn tệp nguồn của chúng.

| Biểu diễn | Ý nghĩa trong hợp đồng dữ liệu |
|:---|:---|
| `null` | Chưa biết giá trị hoặc chưa có số đo; không thay bằng 0 |
| `[]` | Danh sách không có phần tử; ý nghĩa phụ thuộc trường và trạng thái đi kèm |
| `empty` | Kết quả rỗng đã được công đoạn xác nhận, như nguồn không có TeX |
| `pending` | Công đoạn chưa hoàn tất; chưa thể kết luận kết quả rỗng |
| `failed` | Công đoạn thất bại; mã lỗi và báo cáo kiểm định hỗ trợ truy nguyên |

Các quy ước này cho phép validator phân biệt thiếu dữ liệu với kết quả rỗng, giúp các module quyết định tái sử dụng kết quả, đồng thời hỗ trợ gỡ lỗi qua ID/version. [Ngữ cảnh trong `run.json`][run-record-code] hỗ trợ truy vết điều kiện thực nghiệm; các điều kiện resume cụ thể thuộc [mục 4.5](04_fault_tolerance.md).

Bản triển khai hiện sử dụng JSON cho bản ghi và JSONL cho nhật ký. Xét về kỹ thuật, cách tổ chức này thuận tiện để kiểm tra từng bài và trao đổi dữ liệu mà chưa cần dịch vụ cơ sở dữ liệu; đổi lại, truy vấn tổng hợp cần quét nhiều tệp và chưa có giao dịch chung giữa các bản ghi.

### Schema nội bộ phục vụ Milestone 1

Metadata, manifest và references lưu kết quả thu thập; validation lưu kết quả kiểm tra. `run.json` cùng các nhật ký lưu ngữ cảnh vận hành. Chúng phục vụ pipeline M1, chưa phải bộ bảng bàn giao cuối. Các bảng dưới mô tả field nội bộ; một trường phải hiện diện không đồng nghĩa giá trị luôn khác `null`.

**Metadata bài báo — `metadata.json`.** Bản ghi có đủ các trường sau:

| Nhóm trường | Kiểu và ý nghĩa |
|:---|:---|
| `arxiv_id` | Chuỗi base ID, không có hậu tố version |
| `title`, `authors` | Tiêu đề và danh sách chuỗi tên tác giả; cho phép `null` khi chưa biết |
| `submission_date`, `revised_dates` | Ngày v1 và danh sách ngày v2…vN theo ISO-8601; dữ liệu thiếu được giữ là `null`, một version không có revision dùng `[]` |
| `venue` | Chuỗi tên nơi công bố hoặc `null` |
| `versions`, `latest_version` | Danh sách số nguyên dương và version lớn nhất; có thể `null` khi discovery chưa xác định được |
| `status`, `error_code` | Trạng thái thu thập và mã lỗi dạng chuỗi hoặc `null` |

Metadata `ok` cho publication đầy đủ phải có danh sách version không rỗng, không trùng hoặc bị hở, với `latest_version` khớp version lớn nhất. Metadata recovery có `version_scope=recovered_subset` được phép chỉ chứa các version được chọn, không chứng minh đã thu đủ revision của publication. Một số giá trị metadata thiếu được validator báo cảnh báo thay vì lỗi; Discovery có thể áp dụng điều kiện chặt hơn trước khi tạo bản ghi. Các trường bổ sung của từng nguồn discovery vẫn được giữ.

**Manifest phiên bản — `manifest.json`.** Manifest là bản ghi liên kết archive, source và trạng thái xử lý. Bộ trạng thái chung gồm `pending`, `running`, `ok`, `empty`, `failed` và `skipped`; extraction còn có `partial` khi core path bị loại:

| Nhóm trường | Kiểu và ý nghĩa |
|:---|:---|
| `arxiv_id`, `version`, `versioned_id` | ID bài, số nguyên dương của version và định danh có hậu tố tương ứng |
| `download_status`, `extract_status`, `parse_status` | Trạng thái của từng công đoạn; M1 chưa thực hiện Parsing |
| `source_format`, `source_files` | Định dạng nguồn hoặc `null`; danh sách đường dẫn `.tex`/`.bib`/`.bbl` được contract cho phép, tương đối với `source/`; đầu vào dẫn xuất preserve/convert dùng `.tex`/`.bib` |
| `archive_path` | Đường dẫn tương đối với thư mục run hoặc `null` |
| `archive_bytes`, `unpacked_total_bytes`, `kept_source_bytes` | Số nguyên không âm hoặc `null`; định nghĩa tại mục 3.3 |
| `error_code` | Mã lỗi hoặc `null` |


Đối với version được xử lý theo chính sách preserve/convert, manifest có thể chứa các trường bổ sung phục vụ theo dõi chất lượng nguồn và truy xuất nguồn gốc.

| Trường | Ý nghĩa |
|:---|:---|
| `source_asset_policy` | Chính sách lựa chọn và chuyển đổi tài nguyên |
| `source_asset_audit` | Đường dẫn đến báo cáo audit |
| `m1_source_files` | Danh sách tệp thuộc corpus M1 |
| `m1_source_bytes` | Tổng dung lượng corpus M1 |
| `skipped_core_assets` | Danh sách Core Assets bị bỏ qua |
| `archive_integrity_failed` | Dấu hiệu archive gặp vấn đề về tính toàn vẹn |
| `recovery_bibliography_warnings` | Các cảnh báo trong quá trình xử lý bibliography |

Trường `source_files` mô tả tập tệp đầu vào trong `source/`, trong khi `m1_source_files` mô tả corpus được lưu trong `m1_source/`.

Hai tập dữ liệu có mục đích khác nhau và không nhất thiết giống nhau về tên tệp, số lượng hoặc dung lượng.

Các giá trị dung lượng không xác định được được biểu diễn bằng `null`, không sử dụng giá trị 0 để thay thế cho phép đo bị thiếu.

Việc lưu metadata vận hành bên cạnh corpus giúp hệ thống kiểm định dữ liệu, tiếp tục xử lý và truy xuất các quyết định lựa chọn tài nguyên mà không làm thay đổi schema của các bảng bàn giao chính thức.

**References — `references.json`.** Bản ghi bao ngoài gồm `arxiv_id`, `status`, `error_code`, `source`, `fetched_at` và danh sách `references`. Các trường `source`, `fetched_at` và `error_code` nhận chuỗi hoặc `null`; thời điểm thu thập khi có giá trị phải theo ISO-8601. Mỗi phần tử trong danh sách có schema:

| Trường | Kiểu và ý nghĩa |
|:---|:---|
| `arxiv_id` | ID bài đang trích dẫn, khớp ID trong bản ghi bao ngoài |
| `ref_arxiv_id` | ID arXiv của bài được trích dẫn, được phép `null` |
| `ref_title` | Tiêu đề bài được trích dẫn hoặc `null` |
| `ref_authors` | Danh sách chuỗi tên tác giả; có thể là `[]` |
| `ref_submission_date` | Ngày từ `publicationDate` của S2 theo ISO-8601 hoặc `null`; không mặc định là ngày nộp arXiv |
| `ref_s2_id` | ID Semantic Scholar của bài được trích dẫn hoặc `null` |

References đã chuẩn hóa không bị loại chỉ vì thiếu arXiv ID. Trong [hàm chuẩn hóa hiện tại][references-normalize-code], `ref_submission_date` nhận `publicationDate` nếu S2 cung cấp, nếu không giữ `null`; ngày này không mặc định là ngày nộp arXiv; mục có `citedPaper = null` bị loại trước khi đến Storage. Storage kiểm tra những bản ghi đã nhận, không bổ sung lại các mục đó.

**Báo cáo kiểm định — `validation.json`.** Báo cáo gồm `arxiv_id`, `status` và `issues`; mỗi issue có `code`, `path`, `message`, `severity`. Đây là kết quả kiểm tra dữ liệu tại thời điểm thực hiện, không thay thế metadata hoặc manifest. `schema_version` được lưu ở [cấp cấu hình/run][run-record-code]; hiện chưa có cơ chế chuyển đổi giữa các phiên bản schema cho các bản ghi này.

### Luồng dữ liệu và kiểm định

Sơ đồ phân định module tạo dữ liệu và bước Storage đọc, kiểm định dữ liệu. [`download_version()`][download-manifest-code] tạo manifest/archive, Extract cập nhật manifest và source, còn [hàm tích hợp References][references-hook-code] ghi references:

```text
Discovery  ── ghi ──> metadata.json
Download   ── ghi ──> manifest.json + source.archive
                                  │
Extract    <── đọc ────────────────┘
           └── ghi ──> source/ + manifest.json cập nhật
References ── ghi ──> references.json

metadata.json + manifest.json + source/ + references.json
    │
    ▼
store_paper() ── gọi ──> validate_paper() [chỉ đọc]
    ▲                        │
    └──── issues + status ────┘
    │
    └── ghi validation.json + log → báo kết quả cho pipeline
```

[`validate_paper()`][validation-paper-code] chỉ đọc: kiểm tra định danh/schema, đối chiếu version, manifest, tệp nguồn, kích thước khi có số đo và references. Báo cáo ưu tiên `failed` khi có lỗi; nếu không, còn công đoạn đang chạy thì `running`, còn dữ liệu chưa thu thập thì `pending`, còn lại là `ok`. Cảnh báo và kết quả rỗng hợp lệ không tự làm báo cáo thất bại. Riêng extraction `partial`, dù manifest có thể hợp lệ kèm warning, kiểm tra trạng thái thu thập ở cấp publication còn tạo error `CORE_ASSETS_SKIPPED`, nên validation publication là `failed`. [`store_paper()`][storage-hook-code] ghi báo cáo và nhật ký, trả báo cáo khi `ok`, còn trạng thái khác ném `CrawlError` với mã `SCHEMA_ERROR`. Tiêu chí và mã issue chi tiết nằm ở [mục 4.6](04_fault_tolerance.md#m1-04-validation).

[API đọc Storage][storage-api-code] còn cung cấp `load_metadata()`, `load_references()`, `load_manifest()` và `load_paper()` để nạp dữ liệu; hàm cuối trả các manifest theo khóa version nguyên. Các API `save_*` có kiểm tra và bảo vệ riêng, nhưng những điểm ghi của pipeline chính gọi trực tiếp `write_json_atomic()`, chưa dùng chúng làm chính sách ghi chung.

[`write_json_atomic()`][common-io-code] ghi JSON UTF-8 qua tệp tạm rồi `os.replace()` theo từng tệp; đây chưa phải giao dịch nhiều tệp hoặc bảo đảm bền vững tuyệt đối khi mất điện. [Nhật ký nghiệp vụ][business-log-code] dùng `stage`/`status`, còn [nhật ký phép đo][metrics-log-code] dùng `stage`/`event`; cả hai ghi nối tiếp từng đối tượng JSON UTF-8 trên một dòng. Chi tiết ghi nguyên tử, chống ghi đè và phục hồi được dẫn sang [mục 4.3–4.5](04_fault_tolerance.md).

### Phân biệt với schema bàn giao toàn dự án

Theo [yêu cầu chung của đồ án][course-project], dữ liệu được bàn giao cuối ở Milestone 3. Bộ bảng được xác định theo từng milestone:

| Bảng đầu ra | Milestone quy định | Nguồn dữ liệu hoặc vai trò |
|:---|:---|:---|
| `papers` | M1 | Metadata bài báo thu thập được |
| `references` | M1 | Metadata trích dẫn đủ điều kiện xuất |
| `elements` | M2 | Các phần tử nội dung đã phân tích và loại trùng |
| `hierarchy` | M2 | Quan hệ nút–cha theo phiên bản |
| `bibtex` | M2 | Các mục BibTeX đã chuẩn hóa và hợp nhất |
| `predictions` | M3 | Kết quả đối sánh references |

[Yêu cầu M1][course-crawling] cho phép nhóm tự tổ chức corpus và yêu cầu giữ mọi reference đã thu thập cục bộ; bảng `references` bàn giao chỉ chứa bản ghi có `ref_arxiv_id` khác `null`. Vì vậy, nullable trong JSON nội bộ không mâu thuẫn với ràng buộc ID bắt buộc ở bảng cuối. Metadata/references M1 là nguồn để ánh xạ sang hai bảng tương ứng, không phải xuất nguyên bản ghi bao ngoài kèm trạng thái vận hành. Manifest và validation không phải hai bảng đầu ra cuối.

[Yêu cầu M2][course-parsing] quy định đầu ra phân tích cấu trúc; [M3][course-matching] quy định đối sánh và bàn giao dữ liệu dưới dạng Parquet phân mảnh. Pipeline M1 đang khảo sát chưa tạo `elements`, `hierarchy`, `bibtex`, `predictions` hoặc xuất sáu bảng Parquet. Manifest và báo cáo validation hỗ trợ chuẩn bị đầu vào cho các bước đó; `parse_status = pending` không làm M1 chưa hoàn tất, nhưng `ok` ở M1 cũng chưa chứng minh TeX/BibTeX phân tích được hoặc references đầy đủ. Giới hạn kiểm định được trình bày tại [mục 4.6](04_fault_tolerance.md#m1-04-validation).

[extract-pipeline-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/stages/extract.py
[extract-source-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/stages/extract.py
[extract-tar-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/stages/extract.py
[extract-cache-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/stages/extract.py
[schema-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/schema.py
[storage-hook-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/stages/storage.py
[storage-api-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/stages/storage.py
[validation-records-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/stages/validation.py
[validation-paper-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/stages/validation.py
[common-io-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/utils/common.py
[references-normalize-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/stages/references.py
[download-manifest-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/downloader/http.py
[references-hook-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/main.py
[business-log-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/utils/common.py
[metrics-log-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/metrics.py
[run-record-code]: https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/main.py
[course-project]: https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/
[course-crawling]: https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/crawling/
[course-parsing]: https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/parsing/
[course-matching]: https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching/
