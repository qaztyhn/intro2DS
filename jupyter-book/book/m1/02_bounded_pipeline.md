---
title: 2. Điều phối pipeline có giới hạn
short_title: 02. Điều phối pipeline
label: m1-02-bounded-pipeline
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  name: python3
  display_name: Python 3
---

# 2. Điều phối pipeline có giới hạn
## 2.1. Tổng quan
Trong quá trình thu thập dữ liệu từ arXiv, hệ thống phải đi qua nhiều công đoạn liên tiếp bao gồm: khám phá metadata (discovery), tải mã nguồn bài báo (download), giải nén và trích xuất các tệp cần thiết (extract), thu thập thông tin tài liệu tham khảo (reference), và lưu trữ kết quả (storage). Nếu thực hiện tuần tự, công đoạn hiện tại phải hoàn thành trước khi di chuyển sang công đoạn tiếp theo. Để tiết kiệm thời gian xử lý và tận dụng tài nguyên, pipeline được thiết kế cho phép các công đoạn khác nhau hoạt động chồng lấp.

## 2.2. Kiến trúc
Pipeline gồm các công đoạn sau:
- Discovery: Tiếp nhận danh sách arXiv ID, truy xuất metadata và xác định các phiên bản của từng bài báo.

- Download: Tải gói mã nguồn tương ứng với các phiên bản cần thu thập.

- Extract: Giải nén có kiểm soát, nhận diện và bảo toàn tài nguyên văn bản cần thiết, xây dựng corpus M1 và chuyển đổi các tài nguyên phù hợp thành đầu vào cho Milestone 2.

- References: Truy vấn Semantic Scholar API để thu thập danh sách tài liệu được bài báo tham chiếu.

- Storage: Tổng hợp trạng thái xử lý và lưu kết quả xuống hệ thống tệp.

Mô tả kiến trúc xử lý như sau:

```{mermaid}
sequenceDiagram
    autonumber
    participant M as Main Thread (arXiv Lane)
    participant E as 2 Extract Workers
    participant R as References Worker

    Note over M,R: Discovery metadata theo batch

    M->>M: Acquire slot cho bài n
    M-->>R: Đưa References(n) vào queue

    par Xử lý References(n)
        R->>R: Truy vấn Semantic Scholar cho bài n
    and Download bài n
        M->>M: Download source các version của bài n
    end

    M-->>E: Đưa Extract(n) vào queue

    Note over M,E: Không cần chờ Extract(n) hoàn tất

    M->>M: Acquire slot cho bài n+1
    M-->>R: Đưa References(n+1) vào queue

    par Main Thread - bài n+1
        M->>M: Download source bài n+1
    and Extract Worker - bài n
        E->>E: Extract(n) - chọn nguồn và chuyển đổi cho M2
        E->>E: Đánh dấu extract_done(n)
        Note over E,R: Nếu refs_done(n) đã hoàn tất
        E->>E: Storage / Validation(n)
        E->>E: Release slot(n)
    and References Worker - bài n+1
        R->>R: Thu thập References(n+1)
    end

    M-->>E: Đưa Extract(n+1) vào queue

    Note over E,R: Storage(n) do worker hoàn thành cuối cùng thực hiện
    Note over M,R: Semaphore và bounded queues giới hạn số bài đồng thời
```

Sơ đồ biểu diễn lane Extract gồm **hai worker** cùng nhận tác vụ từ một hàng đợi (`pipeline_extract_workers: 2`). Mỗi worker xử lý một publication; số luồng gửi yêu cầu tới arXiv và Semantic Scholar được điều tiết riêng.

Ba lane trong kiến trúc đại diện cho ba nhóm chức năng:

- **arXiv Lane:** Một luồng chính thực hiện Discovery và Download.
- **Extract Lane:** Hai worker xử lý mã nguồn cục bộ.
- **References Lane:** Một worker thu thập tài liệu tham khảo.

Nhờ đó, hệ thống có thể tăng khả năng xử lý các công việc giải nén và chuyển đổi tài nguyên mà vẫn duy trì cơ chế điều tiết truy cập đối với các dịch vụ bên ngoài.

Sau khi Discovery cung cấp metadata của bài báo thứ n, hệ thống thực hiện các bước sau:

1. Luồng chính tạo một PaperJob để theo dõi trạng thái xử lý bài báo n.

2. Tác vụ References được đưa vào references_queue. References Worker có thể bắt đầu truy vấn Semantic Scholar.

3. Luồng chính tải tuần tự mã nguồn các phiên bản của bài báo n từ arXiv và ghi xuống ổ đĩa.

4. Khi Download kết thúc, tác vụ Extract của bài báo n được đưa vào extract_queue.

5. Extract Worker tiếp nhận tác vụ và bắt đầu giải nén, trích xuất mã nguồn.

6. Ngay sau khi bàn giao công việc Extract, luồng chính có thể chuyển sang Download bài báo n + 1, không cần chờ Extract của bài n hoàn thành.

7. Khi cả Extract và References của bài báo n đã kết thúc, worker hoàn thành sau cùng thực hiện Storage/Validation và giải phóng vị trí xử lý của bài báo đó.

Mặc dù các công đoạn được thực hiện gối đầu, pipeline vẫn phải đảm bảo dữ liệu của mỗi bài báo được kiểm tra đầy đủ trước khi đánh dấu hoàn tất.

Mỗi PaperJob có hai trạng thái quan trọng:

- extract_done: Cho biết nhánh Extract đã kết thúc.

- refs_done: Cho biết nhánh References đã kết thúc.

Sau khi một worker hoàn thành công việc, hệ thống cập nhật trạng thái tương ứng. Chỉ khi cả hai trạng thái đều được đánh dấu hoàn tất, Storage/Validation mới được kích hoạt.


Việc cho phép các giai đoạn xử lý chồng lấn lên nhau có thể khiến số lượng tác vụ tăng nhanh nếu không có cơ chế kiểm soát. Do đó hệ thống đặt giới hạn số bài xử lý tại một thời điểm bằng threading.BoundedSemaphore thông qua tham số pipeline_max_inflight và đặt hàng đợi có giới hạn cho 2 tác vụ extract và references.

Bên cạnh việc gối đầu các giai đoạn, pipeline còn hỗ trợ cơ chế prefetch giữa các batch discovery. Khi số lượng ID còn lại trong batch giảm đến ngưỡng pipeline_prefetch_remaining, luồng chính có thể bắt đầu truy vấn trước metadata của batch tiếp theo để tránh gián đoạn các stage sau. Cơ chế này không sử dụng một luồng Discovery riêng. Discovery và Download vẫn chia sẻ cùng một arXiv Lane, do đó các request đến arXiv tiếp tục được thực hiện tuần tự và tuân theo cơ chế điều tiết tốc độ.




## 2.3. Kiểm soát tài nguyên bằng Backpressure

Khi các công đoạn có tốc độ xử lý khác nhau, những công việc chưa hoàn thành có thể tích lũy trong hệ thống. Nếu Download liên tục tạo công việc trong khi Extract hoặc References chưa xử lý kịp, số lượng publication đang chờ sẽ tăng lên và gây áp lực lên bộ nhớ cũng như dung lượng lưu trữ.

Để kiểm soát vấn đề này, hệ thống kết hợp hai cơ chế:

| Cơ chế | Vai trò |
|:---|:---|
| `BoundedSemaphore` | Giới hạn tổng số publication đang được xử lý nhưng chưa hoàn tất |
| `extract_queue` | Giới hạn số công việc đang chờ Extract |
| `references_queue` | Giới hạn số công việc đang chờ References |

Trước khi bắt đầu xử lý một publication, luồng chính phải lấy được một slot từ semaphore. Slot chỉ được giải phóng sau khi publication đã kết thúc quá trình xử lý, bao gồm Storage/Validation.

Nếu semaphore hết slot hoặc hàng đợi đạt kích thước tối đa, luồng chính phải chờ cho đến khi có tài nguyên khả dụng. Cơ chế này tạo ra **Backpressure**, giúp tốc độ sinh công việc thích ứng với khả năng xử lý của các công đoạn phía sau.

```{mermaid}
flowchart TD
    A[Producer: publication tiếp theo] --> B[Chờ và acquire slot]
    B --> C[Enqueue References]
    C --> D[Download các version]
    D --> E[Enqueue Extract]
    E --> A
    C -.-> R[References worker]
    E -.-> X[Extract worker]
    R --> J{Cả hai nhánh kết thúc?}
    X --> J
    J -->|Có, claim finalizing dưới lock| V[Storage and Validation]
    V --> F[Release slot trong finally]
    F -.-> B
```

Các hàng đợi chỉ lưu đối tượng `PaperJob`, chứa mã định danh, trạng thái và thông tin điều phối. Nội dung archive và mã nguồn được xử lý trên hệ thống tệp thay vì lưu toàn bộ trong hàng đợi.

Cơ chế này giới hạn số lượng công việc đồng thời, nhưng không bảo đảm một ngưỡng RAM tuyệt đối vì kích thước và độ phức tạp của từng publication có thể khác nhau. Các giới hạn kích thước archive và tài nguyên giải nén được kiểm soát riêng tại công đoạn Extract.

## 2.4. Đồng bộ trạng thái giữa các worker

Do Extract và References được thực hiện độc lập, thứ tự hoàn thành của hai công đoạn không thể xác định trước. Hệ thống cần bảo đảm Storage/Validation chỉ được thực hiện một lần sau khi cả hai nhánh đã kết thúc.

Mỗi `PaperJob` chứa ba biến trạng thái điều phối:

| Biến | Ý nghĩa |
|:---|:---|
| `extract_done` | Nhánh Extract đã kết thúc |
| `refs_done` | Nhánh References đã kết thúc |
| `finalizing` | Publication đã được một worker tiếp nhận để hoàn tất |

Các biến trạng thái được bảo vệ bởi `state_lock`. Khi một worker kết thúc công việc, nó cập nhật trạng thái và kiểm tra điều kiện hoàn tất trong cùng một vùng khóa.

```python
with state_lock:
    if error:
        job.errors.append(error)

    setattr(job, done_name, True)

    ready = (
        job.extract_done
        and job.refs_done
        and not job.finalizing
    )

    if ready:
        job.finalizing = True

if ready:
    complete(job)
```

Điều kiện `finalizing` ngăn hai worker cùng thực hiện Storage/Validation khi chúng kết thúc gần như đồng thời.

Worker đầu tiên thỏa mãn điều kiện hoàn tất sẽ đánh dấu `finalizing = True` trước khi giải phóng khóa. Do đó, các worker khác không thể tiếp nhận cùng publication để hoàn tất lần thứ hai.

Hàm `complete()` thực hiện kiểm định, tổng hợp kết quả, ghi sự kiện kết thúc publication và giải phóng slot trong khối `finally`.

Cơ chế này giúp tránh Race Condition trong quá trình điều phối, đồng thời bảo đảm slot không bị giữ lại khi phát sinh lỗi trong bước hoàn tất.

## 2.5. Chuẩn bị metadata trước bằng Prefetch

Discovery được tổ chức theo batch nhằm giảm số lần truy vấn metadata và cung cấp dữ liệu đầu vào cho các công đoạn phía sau.

Hệ thống hỗ trợ chuẩn bị metadata của batch tiếp theo trước khi batch hiện tại được xử lý hết.

Prefetch được thực hiện khi đồng thời thỏa mãn các điều kiện:

- Vẫn còn batch tiếp theo.
- Batch tiếp theo chưa được truy vấn trước.
- Số ID còn lại trong batch hiện tại không vượt quá `pipeline_prefetch_remaining`.
- Số publication đang xử lý chưa đạt giới hạn `pipeline_max_inflight`.

Hệ thống chỉ chuẩn bị trước tối đa một batch. Discovery và Download vẫn được thực hiện bởi cùng một arXiv Lane, không tạo thêm luồng gửi yêu cầu tới arXiv.

Trong thời gian luồng chính thực hiện Prefetch, các Extract Worker và References Worker vẫn có thể tiếp tục xử lý những publication đã được bàn giao.

Việc kiểm tra trạng thái bão hòa trước khi Prefetch giúp tránh tích lũy metadata không cần thiết khi các công đoạn phía sau đang chịu áp lực xử lý.

## 2.6. Các tham số điều phối

| Tham số | Cấu hình sử dụng | Ý nghĩa |
|:---|---:|:---|
| `discovery_batch_size` | 20 | Số ID trong một batch |
| `pipeline_max_inflight` | 5 | Số publication chưa hoàn tất tối đa |
| `pipeline_extract_queue` | 2 | Kích thước hàng đợi Extract |
| `pipeline_references_queue` | 4 | Kích thước hàng đợi References |
| `pipeline_extract_workers` | 2 | Số worker thực hiện Extract |
| `pipeline_prefetch_remaining` | 5 | Ngưỡng kích hoạt Prefetch |

Cấu hình sử dụng hai Extract worker. Số worker xử lý tài nguyên cục bộ và số luồng truy cập dịch vụ ngoài được điều tiết độc lập.



Nguồn triển khai: [pipeline.py](https://github.com/qaztyhn/intro2DS/blob/222d1a4bc07043feae1df593b61f409445d55fcc/m1/src/pipeline.py).
