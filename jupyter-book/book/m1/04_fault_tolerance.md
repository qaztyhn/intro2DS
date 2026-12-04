---
title: 4. Xử lý lỗi và tính nhất quán dữ liệu
short_title: 04. Xử lý lỗi
label: m1-04-fault-tolerance
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 4. Xử lý lỗi và tính nhất quán dữ liệu

Việc thu thập hàng chục nghìn bài báo phụ thuộc vào các dịch vụ bên ngoài (arXiv, Semantic Scholar) và kéo dài nhiều giờ, nên lỗi mạng, phản hồi bất thường, giới hạn tần suất hoặc việc tiến trình bị ngắt giữa chừng là điều chắc chắn xảy ra. Hệ thống được thiết kế để: (1) phân loại lỗi bằng mã ổn định, (2) thử lại đúng loại lỗi có thể phục hồi, (3) hạn chế công bố tệp ghi dở tại đường dẫn chính thức, (4) cô lập lỗi theo từng version, stage và bài báo, (5) chạy lại được mà không lặp công việc đã xong, và (6) kiểm định corpus sau khi ghi.

## 4.1. Phân loại lỗi và mã lỗi ổn định

Mọi lỗi nghiệp vụ kế thừa lớp `CrawlError(message, error_code, status_code)` trong `m1/src/utils/errors.py`. Mã lỗi là chuỗi cố định, được ghi vào `events.jsonl`, `manifest.json` và `references.json`, nhờ đó có thể thống kê nguyên nhân thất bại ở [](05_results.md).

| Mã lỗi | Nơi phát sinh | Điều kiện | Thử lại |
|:---|:---|:---|:---:|
| `TIMEOUT` | `utils/http.py` | Quá thời gian chờ, hoặc HTTP 408 | Có |
| `NETWORK_ERROR` | `utils/http.py` | Mất kết nối, luồng dữ liệu bị cắt; lỗi TLS (`SSLError`) | Có (riêng TLS: không) |
| `HTTP_429` | `utils/http.py` | Vượt giới hạn tần suất | Có |
| `HTTP_5XX` | `utils/http.py` | Máy chủ trả lỗi 5xx | Có với 500, 502, 503, 504 |
| `NOT_FOUND` | `utils/http.py`, discovery, extract | HTTP 404, OAI-PMH `idDoesNotExist` hoặc bản ghi đã xóa, hoặc thiếu tệp nén khi giải nén | Không |
| `HTTP_4XX` | `utils/http.py` | Lỗi client khác 404 | Không |
| `REQUEST_ERROR` | `utils/http.py` | Lỗi `requests` không thuộc các nhóm trên | Không |
| `INVALID_RESPONSE` | `utils/http.py`, discovery, downloader, extract | Phản hồi sai cấu trúc hoặc không giải mã được JSON, thiếu trường, thân phản hồi rỗng; thư mục `source/` cũ khác với kết quả giải nén lại | Không |
| `INVALID_ID` | discovery | ID có hậu tố `vN` hoặc sai cú pháp | Không |
| `CORRUPT_SOURCE` | `downloader/http.py`, `extract.py` | gzip/tar hỏng, đường dẫn nguy hiểm, vượt giới hạn giải nén | Không |
| `UNSUPPORTED_FORMAT` | `extract.py` | Định dạng nguồn không nhận diện được | Không |
| `SCHEMA_ERROR` | `stages/storage.py` | Corpus của bài không vượt qua kiểm định | Không |
| `CORE_FILE_TOO_LARGE` | Extract | Tệp nguồn thiết yếu vượt quá giới hạn kích thước | Không |
| `SOURCE_ARCHIVE_TOO_LARGE` | Download | Archive vượt quá giới hạn tải xuống | Không |
| `CORE_ASSETS_SKIPPED` | Extract, Validation | Một số tài nguyên nguồn thiết yếu bị loại do không đáp ứng điều kiện an toàn | Không tự động |
| `archive_hash_mismatch` | Source Recovery | Giá trị SHA-256 của archive không khớp thông tin xác minh | Không tự động |



Bên cạnh các mã lỗi nghiệp vụ, hệ thống sử dụng các mã chẩn đoán để theo dõi chính sách xử lý nguồn:

| Mã chẩn đoán | Ý nghĩa |
|:---|:---|
| `SOURCE_POLICY_NOT_APPLIED` | Kết quả được tái sử dụng không có thông tin của chính sách preserve/convert |
| `SOURCE_AUDIT_MISSING` | Không tìm thấy báo cáo audit cần thiết |
| `unsafe_entry_skipped` | Thành phần archive không đáp ứng điều kiện an toàn |
| `unsafe_directory_skipped` | Đường dẫn thư mục không hợp lệ |
| `oversize_optional_asset` | Tài nguyên tùy chọn vượt quá giới hạn |
| `non_text_optional_asset` | Tài nguyên tùy chọn không đáp ứng điều kiện nhận diện văn bản |

Các mã chẩn đoán có thể xuất hiện trong nhật ký xử lý hoặc inventory của archive. Chúng không mặc nhiên biểu thị toàn bộ version thất bại.

Hệ thống phân biệt ba trường hợp cần được xử lý riêng:

- `empty`: Nguồn đã được xử lý nhưng không chứa TeX.
- `partial`: Nguồn được công bố nhưng chưa đầy đủ do có tài nguyên thiết yếu bị bỏ qua.
- `failed`: Quá trình thu thập hoặc trích xuất không thể hoàn tất.

Việc phân biệt các trạng thái giúp tránh đánh đồng dữ liệu rỗng hợp lệ với dữ liệu bị mất hoặc chưa được thu thập đầy đủ.

Hai mã dưới đây **không phải lỗi** mà là trạng thái rỗng hợp lệ, được kiểm định chặt ở mục [4.6](#m1-04-validation):

- `NO_TEX_SOURCE` (định nghĩa trong `m1/src/schema.py`): version không có tệp `.tex` (ví dụ chỉ nộp PDF); manifest có `extract_status = empty`.
- `NO_REFERENCES_RETURNED`: Semantic Scholar không trả về trích dẫn nào; `references.json` có `status = empty` và danh sách rỗng.

Ngoài ra, nếu người dùng nhấn Ctrl+C, sự kiện `pipeline` được ghi với mã `INTERRUPTED` và `run_status = interrupted`.

## 4.2. Cơ chế thử lại, Backoff và Rate Limiting

Quá trình thu thập dữ liệu phụ thuộc vào các dịch vụ bên ngoài, do đó có thể phát sinh timeout, mất kết nối, giới hạn tần suất hoặc lỗi máy chủ.

Để tăng khả năng phục hồi, hệ thống sử dụng chính sách thử lại có giới hạn, kết hợp phân loại lỗi và điều tiết tần suất truy cập.

### Phân loại điều kiện thử lại

Không phải mọi lỗi HTTP đều được xử lý bằng cách gửi lại request.

| Nhóm lỗi | Chính sách |
|:---|:---|
| Timeout và HTTP 408 | Thử lại |
| Mất kết nối hoặc luồng dữ liệu bị gián đoạn | Thử lại |
| HTTP 429 | Thử lại sau thời gian chờ |
| HTTP 500, 502, 503, 504 | Thử lại |
| HTTP 404 | Không thử lại tự động |
| Các lỗi HTTP 4xx còn lại | Không thử lại tự động |
| Lỗi TLS | Không thử lại tự động |
| Phản hồi không hợp lệ về cấu trúc | Ghi lỗi và kết thúc thao tác |

Tham số `max_retries` quy định số lần thử bổ sung sau request đầu tiên.

Với `max_retries = 3`, mỗi thao tác có tối đa 4 lần thực hiện.

### Exponential Backoff

Khi gặp lỗi có khả năng phục hồi, hệ thống tăng thời gian chờ giữa các lần thử lại theo cấp số nhân.

$$
d_k = \min(b \times 2^k, 30)
$$

Trong đó:

- $b$ là thời gian chờ cơ sở.
- $k$ là chỉ số lần thử lại, bắt đầu từ 0.
- $d_k$ là thời gian chờ trước lần thử tiếp theo.

Thời gian chờ cơ sở mặc định của tầng HTTP dành cho arXiv là 2 giây. Đối với Semantic Scholar, cấu hình sử dụng giá trị 5 giây.

```{code-cell} python
:tags: [remove-input]

import pandas as pd
from IPython.display import display

attempts = list(range(1, 4))

retry_table = pd.DataFrame({
    "Lần thử lại": attempts,
    "arXiv (giây)": [
        min(2 * 2**(k - 1), 30) for k in attempts
    ],
    "Semantic Scholar (giây)": [
        min(5 * 2**(k - 1), 30) for k in attempts
    ],
})

display(retry_table.style.hide(axis="index"))
```

*Bảng 4.1. Thời gian chờ theo Exponential Backoff với cấu hình mặc định, khi không có Retry-After hợp lệ.*

### Xử lý Retry-After

Nếu phản hồi HTTP chứa header `Retry-After` hợp lệ, hệ thống ưu tiên khoảng thời gian chờ được máy chủ chỉ định.

Header có thể được biểu diễn bằng số giây hoặc thời điểm HTTP có thông tin múi giờ.

Để tránh thời gian chờ không giới hạn, hệ thống áp dụng các ngưỡng sau:

| Trường hợp | Thời gian chờ tối đa |
|:---|---:|
| Exponential Backoff | 30 giây |
| Retry-After của HTTP 429 | 300 giây |
| Retry-After của HTTP 503 | 300 giây |
| Retry-After của các trạng thái khác | 30 giây |

Nếu Retry-After không hợp lệ, hệ thống sử dụng Exponential Backoff.

Nếu giá trị thời gian chỉ định đã qua, thời gian chờ từ Retry-After được tính bằng 0.

### Điều tiết tần suất truy cập

Hệ thống sử dụng `Throttle` để duy trì khoảng cách tối thiểu giữa các thao tác truy cập dịch vụ.

| Dịch vụ | Khoảng cách cấu hình |
|:---|---:|
| arXiv | 3 giây |
| Semantic Scholar có API key | 1 giây |
| Semantic Scholar không có API key | 3 giây |

Discovery và Download chia sẻ bộ điều tốc của arXiv. References sử dụng bộ điều tốc riêng vì làm việc với một dịch vụ khác.

Hàm `Throttle.wait()` được gọi trước các lần thực hiện request, bao gồm cả những lần thử lại thuộc tầng HTTP chung.

Trong quá trình tải dữ liệu, hệ thống đóng phản hồi thất bại và cập nhật mốc thời gian bằng `Throttle.mark()` trước khi thực hiện backoff. Điều này cho phép thời gian backoff đóng góp vào khoảng giãn cách giữa các request, thay vì luôn cộng thêm toàn bộ thời gian pacing sau khi chờ.

Đồng hồ `time.monotonic()` được sử dụng để đo khoảng thời gian, tránh ảnh hưởng từ việc điều chỉnh đồng hồ hệ thống.

### Luồng xử lý tổng quát

```{mermaid}
flowchart TD
    A[Throttle.wait] --> B[Gửi request]
    B --> C{Kết quả}

    C -->|Thành công| D[Trả kết quả]
    C -->|Lỗi không thử lại| E[Ghi lỗi]

    C -->|Lỗi tạm thời| F{Còn ngân sách retry?}
    F -->|Không| E
    F -->|Có| G{Retry-After hợp lệ?}

    G -->|Có| H[Áp dụng Retry-After]
    G -->|Không| I[Exponential Backoff]

    H --> A
    I --> A
```

Mỗi lần thực hiện request được ghi nhận thông qua hook `on_attempt`, cung cấp mã trạng thái HTTP, mã lỗi và thời lượng thực hiện.

Các thông tin này hỗ trợ việc phân tích hiệu năng và xác định ảnh hưởng của lỗi mạng, thay vì chỉ quan sát tổng thời gian chạy của pipeline.


## 4.3. Ghi tệp nguyên tử và công bố dữ liệu

Pipeline có thể bị gián đoạn trong khi đang ghi metadata, tải archive hoặc tạo các tệp nguồn. Nếu dữ liệu được ghi trực tiếp vào đường dẫn chính thức, một lần thực thi thất bại có thể để lại tệp không hoàn chỉnh.

Hệ thống sử dụng kỹ thuật Atomic Write để giảm nguy cơ này.

### Ghi dữ liệu JSON

Các bản ghi JSON quan trọng được ghi vào tệp tạm trong cùng thư mục với tệp đích. Khi quá trình ghi hoàn tất, hệ thống sử dụng `os.replace()` để công bố kết quả.

```python
def write_json_atomic(path, data):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    tmp = path.with_suffix(path.suffix + ".tmp")

    try:
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")

        os.replace(tmp, path)

    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
```

Cơ chế này giúp người đọc tránh tiếp nhận một tệp JSON đang được ghi dở tại đường dẫn chính thức.

### Tải archive

Archive được tải theo từng chunk vào một tệp tạm. Tệp đích chỉ được thay thế sau khi quá trình truyền dữ liệu hoàn tất.

Nếu một lần thử thất bại, tệp tạm của lần thử đó được loại bỏ và archive đã được công bố trước đó không bị thay thế bởi dữ liệu tải dở.

### Công bố tài nguyên trích xuất

Quá trình Extract và chuyển đổi tài nguyên sử dụng các thư mục staging.

Các tệp nguồn được chuẩn bị và kiểm tra trong staging trước khi được công bố tại các thư mục chính thức.

```{mermaid}
flowchart LR
    A[Archive] --> B[Staging directory]
    B --> C[Extract and Convert]
    C --> D{Kết quả hợp lệ?}
    D -->|Không| E[Ghi lỗi và dọn staging]
    D -->|Có| F[Công bố dữ liệu]
    F --> G[Ghi manifest]
```

Đối với thư mục đích đã tồn tại, hệ thống kiểm tra sự đồng nhất của nội dung thay vì tự động ghi đè dữ liệu khác biệt.

Cơ chế này được áp dụng khi tạo các lớp `original_assets/`, `m1_source/` và `source/`.

### Phạm vi bảo đảm

Atomic Write bảo vệ quá trình công bố từng tệp hoặc thư mục tương ứng. Tuy nhiên, toàn bộ publication không được ghi trong một transaction duy nhất.

Nếu quá trình thực thi bị gián đoạn giữa các bước công bố, một số thành phần có thể đã tồn tại trong khi manifest hoặc các thành phần khác chưa hoàn tất.

Do đó, Atomic Write được kết hợp với kiểm tra cache, manifest và Corpus Validation để xác định dữ liệu có đủ điều kiện tái sử dụng hay không.


(m1-04-root-cause)=
## 4.4. Cô lập lỗi và xác định nguyên nhân gốc

Corpus bao gồm nhiều publication và mỗi publication có thể chứa nhiều phiên bản. Vì vậy, một lỗi cục bộ không nên làm mất toàn bộ kết quả thu thập.

Hệ thống tổ chức cơ chế cô lập lỗi theo ba cấp.

### Version-level Isolation

Download và Extract xử lý từng version độc lập.

Nếu một version gặp lỗi, hệ thống ghi nhận trạng thái và mã lỗi trong manifest tương ứng. Những version còn lại vẫn được tiếp tục xử lý.

Cách tổ chức này giúp duy trì dữ liệu có thể sử dụng ngay cả khi một số phiên bản của publication không được thu thập thành công.

### Stage-level Isolation

Các stage được thực thi thông qua cơ chế bắt ngoại lệ.

Khi phát sinh lỗi, hệ thống ưu tiên sử dụng mã lỗi nghiệp vụ được cung cấp bởi ngoại lệ. Nếu ngoại lệ không chứa `error_code`, tên lớp ngoại lệ được sử dụng làm thông tin chẩn đoán.

```python
try:
    func(cfg, job.arxiv_id, logger)
except Exception as exc:
    code = getattr(
        exc,
        "error_code",
        type(exc).__name__,
    )
```

Thông tin lỗi được ghi vào nhật ký cùng publication, stage và thời lượng xử lý.

Trong Bounded Pipeline, việc một nhánh kết thúc với lỗi không ngăn nhánh còn lại hoàn thành công việc của publication. Kết quả được tổng hợp khi cả hai nhánh đã kết thúc.

### Publication-level Isolation

Sau khi các stage kết thúc, hệ thống thực hiện Storage/Validation và xác định trạng thái cuối cùng của publication.

Một publication thất bại không làm dừng quá trình xử lý các publication tiếp theo trong những trường hợp lỗi được pipeline cô lập.

Đối với Bounded Pipeline, slot của publication được giải phóng trong khối `finally` nhằm tránh giữ tài nguyên điều phối khi bước hoàn tất phát sinh lỗi.

### Xác định nguyên nhân gốc

Một lỗi tại công đoạn phía trước có thể gây ra nhiều lỗi ở các công đoạn phía sau.

Ví dụ, nếu Download gặp HTTP 429 và không tải được mã nguồn, Extract sẽ không có dữ liệu đầu vào, đồng thời Storage/Validation có thể ghi nhận corpus chưa đầy đủ.

Nếu chỉ sử dụng lỗi cuối cùng của Storage, nguyên nhân ban đầu sẽ bị che khuất.

Hệ thống sử dụng `root_error_code()` để xác định mã lỗi đại diện cho nguyên nhân gốc.

```{mermaid}
flowchart TD
    A[Publication thất bại] --> B{Discovery failed?}
    B -->|Có| C[Mã lỗi Discovery]
    B -->|Không| D{Download failed hoặc Extract failed/partial?}
    D -->|Có mã lỗi| E[Mã lỗi trong manifest]
    D -->|Không| F{References failed có mã lỗi?}
    F -->|Có| G[Mã lỗi References]
    F -->|Không| H[Mã lỗi stage hoặc null]
```

Thứ tự kiểm tra ưu tiên các lỗi ở nguồn dữ liệu và các công đoạn thu thập trước khi sử dụng mã lỗi của stage phía sau.

Cơ chế này hỗ trợ thống kê nguyên nhân thất bại, lựa chọn dữ liệu cần phục hồi và phân tích chất lượng corpus.

## 4.5. Idempotency và Warm Resume

Quá trình thu thập hàng nghìn publication có thể kéo dài nhiều giờ. Việc bắt đầu lại toàn bộ pipeline sau mỗi lần gián đoạn sẽ làm tăng thời gian xử lý, số lượng request và chi phí tài nguyên.

Hệ thống lưu trạng thái xử lý của từng công đoạn trên đĩa, cho phép tiếp tục một lần thực thi bằng cách sử dụng cùng `run_id`.

### Điều kiện tái sử dụng kết quả

| Stage | Điều kiện tái sử dụng |
|:---|:---|
| Discovery | Metadata đã hoàn tất và thông tin lịch sử phiên bản đáp ứng điều kiện của phương pháp Discovery |
| Download | Manifest có `download_status = ok` và cache có thể tái sử dụng |
| Extract | Trạng thái đã được công bố và dữ liệu lưu trữ phù hợp với manifest |
| References | Bản ghi có trạng thái `ok` hoặc `empty` |
| Storage/Validation | Thực hiện kiểm tra lại dữ liệu khi hoàn tất publication |

Không phải mọi trạng thái thành công đều đủ để quyết định bỏ qua công việc. Hệ thống còn kiểm tra sự tồn tại và tính nhất quán của các tài nguyên đã lưu.

### Kiểm tra cache Download

Hàm `_download_cache_usable()` xác định khả năng tái sử dụng dữ liệu đã tải.

Nếu quá trình Extract đã công bố kết quả, việc kiểm tra nguồn được chuyển cho công đoạn Extract.

Nếu chưa có kết quả Extract, hệ thống kiểm tra:

- Archive có tồn tại hay không.
- Kích thước archive có khớp với manifest hay không.
- Manifest có ghi nhận vấn đề toàn vẹn archive hay không.

Nếu cache không đáp ứng điều kiện, hệ thống thực hiện tải lại version tương ứng.

### Kiểm tra cache Extract

Các trạng thái `ok`, `empty` và `partial` có thể đại diện cho kết quả trích xuất đã được công bố.

Trước khi tái sử dụng, hệ thống kiểm tra danh sách tệp nguồn, đường dẫn, sự tồn tại của tệp, tổng dung lượng và sự nhất quán giữa trạng thái với mã lỗi.

Đối với chính sách preserve/convert, hệ thống kiểm tra thêm các thành phần liên quan đến audit, provenance và corpus M1.

```{mermaid}
flowchart TD
    A[Manifest của version] --> B{Kết quả Extract đã công bố?}
    B -->|Có| C[Kiểm tra dữ liệu nguồn]
    B -->|Không| D[Kiểm tra archive]

    C --> E{Nguồn phù hợp?}
    E -->|Có| F[Tái sử dụng kết quả]
    E -->|Không| G[Ghi lỗi và yêu cầu kiểm tra]

    D --> H{Archive phù hợp?}
    H -->|Có| I[Extract]
    H -->|Không| J[Download lại]
    J --> I
```

Việc tái sử dụng kết quả `partial` không đồng nghĩa với việc chuyển kết quả thành `ok`. Thông tin về tài nguyên bị thiếu vẫn được bảo toàn để phục vụ kiểm định.

Khi dữ liệu đã công bố không nhất quán, hệ thống báo lỗi thay vì tự động ghi đè nguồn hiện có.

### Quản lý archive

Archive được giữ lại theo cấu hình mặc định để hỗ trợ kiểm tra và tái xử lý nguồn.

Nếu `delete_archive_after_extract` được bật, archive chỉ được xóa khi trạng thái Extract là `ok` và kết quả lưu trữ vượt qua kiểm tra cache.

Chính sách giữ archive làm tăng nhu cầu lưu trữ nhưng giảm số lần phải truy cập lại arXiv khi cần kiểm tra hoặc phục hồi nguồn.

### Quản lý trạng thái lần thực thi

Mỗi run được mô tả bởi `run.json`.

| Trường | Ý nghĩa |
|:---|:---|
| `run_id` | Mã định danh lần thực thi |
| `cache_mode` | `cold` hoặc `warm` |
| `started_at` | Thời điểm bắt đầu lượt thực thi hiện tại |
| `first_started_at` | Thời điểm bắt đầu đầu tiên của run |
| `finished_at` | Thời điểm kết thúc lượt thực thi |
| `run_status` | Trạng thái điều phối toàn pipeline |
| `wall_seconds` | Thời gian thực hiện của lượt chạy được ghi nhận |
| `input_ids` | Danh sách ID đầu vào |

Trạng thái `completed` cho biết quy trình điều phối đã kết thúc, không bảo đảm mọi publication đều thành công.

Kết quả của từng publication cần được xác định từ nhật ký xử lý và báo cáo kiểm định tương ứng.


(m1-04-validation)=
## 4.6. Kiểm định tính nhất quán của corpus

Corpus Validation là bước kiểm tra dữ liệu sau khi các công đoạn thu thập và trích xuất kết thúc.

Mục tiêu của bước này là xác định dữ liệu có đáp ứng hợp đồng lưu trữ và các điều kiện hoàn tất hay không, trước khi được sử dụng trong các milestone tiếp theo.

Hệ thống thực hiện kiểm định theo từng publication thông qua `validate_paper()` và ghi kết quả vào `validation.json`.

### Các nhóm kiểm tra

| Đối tượng | Nội dung kiểm tra |
|:---|:---|
| Publication identity | Cú pháp arXiv ID và sự nhất quán giữa ID với bản ghi |
| Version identity | Số phiên bản hợp lệ, ID phiên bản và thư mục tương ứng |
| Version coverage | Sự nhất quán giữa danh sách phiên bản được phát hiện và các phiên bản được lưu |
| Metadata schema | Trường bắt buộc, kiểu dữ liệu và thông tin ngày |
| Manifest schema | Trạng thái, định dạng, đường dẫn, danh sách tệp và dung lượng |
| Source files | Tệp tồn tại, phần mở rộng phù hợp, đường dẫn an toàn và không có tệp ngoài khai báo |
| Source completeness | Sự phù hợp giữa trạng thái trích xuất và tài nguyên nguồn bị bỏ qua |
| References | Schema, định danh, metadata và sự nhất quán của trạng thái thu thập |

### Kiểm định trạng thái Extract

| Trạng thái | Điều kiện kiểm định |
|:---|:---|
| `ok` | Download thành công, có TeX và không có mã lỗi trích xuất |
| `empty` | Download thành công, không có TeX và có `NO_TEX_SOURCE` |
| `partial` | Có danh sách `skipped_core_assets` và mã `CORE_ASSETS_SKIPPED` |
| `failed` | Có mã lỗi mô tả nguyên nhân thất bại |

Hệ thống cho phép công bố kết quả trích xuất `partial` để bảo toàn phần dữ liệu còn sử dụng được. Tuy nhiên, trạng thái này được xem là nguồn chưa hoàn chỉnh tại bước kiểm định publication. `validate_manifest()` có thể ghi warning cho manifest `partial` nhất quán; `validate_paper()` còn kiểm tra trạng thái thu thập, tạo error `CORE_ASSETS_SKIPPED` và trả `failed`. `store_paper()` khi đó báo `SCHEMA_ERROR`; nguồn còn lại vẫn được giữ, không tự nâng extraction thành `ok`.

Nếu archive audit cho biết có Core Assets bị bỏ qua, thông tin này được sử dụng khi xác định mức độ đầy đủ của nguồn.

Cần phân biệt nguồn hợp lệ không chứa TeX với nguồn không thể tải xuống. Trường hợp HTTP 404 vẫn được ghi nhận là lỗi Download, không được chuyển thành `empty`.

### Kiểm định dung lượng và đường dẫn

Danh sách tệp khai báo trong manifest được đối chiếu với hệ thống tệp.

Hệ thống kiểm tra các trường hợp:

- Tệp được khai báo nhưng không tồn tại.
- Tệp tồn tại nhưng không được khai báo.
- Đường dẫn không an toàn hoặc sử dụng symlink.
- Đường dẫn bị trùng lặp.
- Tổng dung lượng tệp không khớp giá trị đã ghi nhận.

Đối với dữ liệu dẫn xuất, dung lượng nguồn phục vụ M2 và dung lượng giải nén gốc thuộc hai phạm vi đo khác nhau.

Các phép đo chưa xác định được được biểu diễn bằng `null`. Không sử dụng giá trị 0 hoặc giả định dung lượng dẫn xuất phải nhỏ hơn dung lượng giải nén gốc khi thiếu số liệu phù hợp.

### Phân loại vấn đề kiểm định

Mỗi vấn đề được ghi nhận với mã vấn đề, vị trí, thông điệp và mức độ nghiêm trọng.

| Mức độ | Ý nghĩa |
|:---|:---|
| `error` | Vi phạm điều kiện dữ liệu hoặc nguồn chưa hoàn chỉnh |
| `warning` | Vấn đề cần lưu ý nhưng không nhất thiết làm kiểm định thất bại |
| `pending` | Dữ liệu chưa được thu thập hoặc xử lý hoàn tất |
| `info` | Thông tin bổ sung, chẳng hạn kết quả rỗng hợp lệ |

Báo cáo kiểm định có thể mang trạng thái `ok`, `failed`, `pending` hoặc `running`.

Nếu tồn tại vấn đề ở mức `error`, publication được đánh dấu `failed`. Các công đoạn chưa hoàn thành được phân biệt với những trường hợp đã xác định có lỗi.

Bộ kiểm định hoạt động theo nguyên tắc chỉ đọc: kiểm tra và báo cáo vấn đề, không tự động xóa hoặc sửa nội dung nguồn.

Kết quả Validation xác nhận sự phù hợp với hợp đồng dữ liệu của M1, nhưng không chứng minh nội dung LaTeX có thể được phân tích hoàn chỉnh hoặc mọi tài liệu tham khảo đều đã được thu thập.


## 4.7. Phục hồi mã nguồn có chọn lọc (Selective Source Recovery)

Trong quá trình phân tích dữ liệu, một số publication có thể gặp vấn đề do thiếu bibliography, thiếu tài nguyên phụ thuộc, nguồn không đầy đủ hoặc không xác định được cấu trúc tài liệu.

Do mỗi publication có thể gồm nhiều phiên bản, việc thu thập lại toàn bộ corpus chỉ để xử lý một số version không mang lại hiệu quả về thời gian và tài nguyên.

Hệ thống cung cấp cơ chế Selective Source Recovery, cho phép phục hồi những version cần xử lý mà vẫn bảo toàn dữ liệu đã thu thập.

### Xây dựng kế hoạch phục hồi

Các báo cáo kiểm định và kết quả phân tích nguồn được sử dụng để xác định những version cần xem xét.

Mỗi mục trong kế hoạch phục hồi chứa arXiv ID, số phiên bản và các thông tin nguồn liên quan, chẳng hạn đường dẫn archive hiện có hoặc thư mục publication ban đầu.

Kế hoạch được kiểm tra để tránh trùng lặp version và xác định phạm vi dữ liệu cần phục hồi.

### Quy trình phục hồi

```{mermaid}
flowchart TD
    A[Corpus nguồn] --> B[Kiểm tra và chẩn đoán]
    B --> C[Recovery Plan]
    C --> D{Có archive phù hợp?}

    D -->|Có| E[Tái sử dụng archive]
    D -->|Không| F[Tải version cần phục hồi]

    E --> G[Preserve and Convert]
    F --> G

    G --> H[Kiểm định kết quả]
    H --> I{Có thể công bố?}
    I -->|Không| J[Lưu thông tin thất bại]
    I -->|Có| K[Recovery Output]

    K --> L[Publication Overlay]
    L --> M[Phân tích lại trong M2]
```

Nếu archive gốc còn khả dụng, hệ thống ưu tiên xử lý cục bộ nhằm hạn chế số lần truy cập mạng.

Nếu không có archive, quá trình phục hồi có thể tải lại mã nguồn của version tương ứng khi được cấu hình cho phép.

Các tài nguyên được xử lý bằng chính sách lựa chọn và chuyển đổi nguồn. Kết quả được lưu tại một thư mục riêng, không ghi đè corpus ban đầu.

### Bảo toàn phạm vi publication

Một recovery run có thể chỉ chứa một phần các version của publication.

Do Milestone 2 thực hiện loại bỏ trùng lặp và phân tích dữ liệu giữa nhiều phiên bản, kết quả phục hồi riêng lẻ không được sử dụng để thay thế toàn bộ publication.

Hệ thống sử dụng cơ chế Overlay Recovery để xây dựng một bản dữ liệu đầy đủ:

- Giữ metadata và references của publication ban đầu.
- Giữ các phiên bản không thuộc kế hoạch phục hồi.
- Sử dụng dữ liệu phục hồi cho các phiên bản được lựa chọn.
- Kiểm tra manifest và thông tin toàn vẹn trước khi công bố kết quả.

Overlay được lưu riêng, không chỉnh sửa trực tiếp corpus nguồn.

### Truy xuất nguồn gốc dữ liệu phục hồi

Thông tin về archive, chính sách chuyển đổi, tài nguyên đầu vào, kết quả dẫn xuất và các cảnh báo được ghi vào các tệp provenance.

Đối với archive có thông tin SHA-256 đã ghi nhận, hệ thống kiểm tra giá trị băm trong quá trình tạo overlay nhằm phát hiện dữ liệu nguồn không nhất quán.

Các trường hợp phục hồi thất bại hoặc chỉ hoàn thành một phần được lưu với trạng thái tương ứng, thay vì tự động xem là nguồn hoàn chỉnh.

Cơ chế Source Recovery giúp giảm phạm vi công việc cần thực hiện lại, hỗ trợ kiểm tra các nguồn không phổ biến và bảo toàn tính nhất quán giữa các phiên bản của publication.


Nguồn triển khai: [HTTP](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/utils/http.py), [Extract](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/stages/extract.py), [Validation](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/stages/validation.py), [chính sách nguồn và recovery](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/docs/SOURCE_RECOVERY.md).
