# Pipeline theo từng bước

Mỗi bước là một lệnh riêng, chạy được trong tiến trình riêng, chạy lại được, và chỉ trao đổi với bước khác qua file trong `data/runs/<run-id>/`. Không có lịch chạy nào được cài sẵn.

```text
crawl → export → test → streets → extract → check → publish → sample
```

```bash
cd extraction
python3 main.py step export  --run-id dot1
python3 main.py step test    --run-id dot1
python3 main.py step streets --run-id dot1
python3 main.py step extract --run-id dot1
python3 main.py step check   --run-id dot1
python3 main.py step publish --run-id dot1
python3 main.py status-run   --run-id dot1
```

Bỏ `--run-id` thì dùng `manual`.

| Bước | Việc | Ghi vào | Bỏ qua được? |
|---|---|---|---|
| `crawl` | Chạy Scrapy | MongoDB, `runs/<id>/crawl.log` | Có |
| `export` | Lấy tin mới hoặc đã đổi từ MongoDB | `data/batches/crawl_*.json` | Có, nếu không có tin mới |
| `test` | Unit test | dấu hoàn thành | Chỉ khi mã và luật không đổi |
| `streets` | Dựng danh mục đường từ mọi đợt | `runs/<id>/streets.json` | Không |
| `extract` | Bóc tách các đợt cần bóc | `runs/<id>/output/` | Không |
| `check` | Cổng chất lượng và báo cáo | `runs/<id>/report.md` | Không |
| `publish` | Thay bản đang dùng | `data/output/`, `data/admin/streets.json`, `data/candidates/`, `data/reports/` | – |
| `sample` | Tạo mẫu gán nhãn cho đợt cào mới | `data/labeled/` | Có |

Tùy chọn: `extract --force` bóc cả đợt không đổi; `extract --skip-tests` cho phép mã chưa qua test; `check --accept` chấp nhận dù cổng chặn. `--config` chọn file cấu hình khác (ví dụ khi chạy trong container).

## Mã thoát và Airflow

| Mã | Nghĩa |
|---|---|
| 0 | Xong |
| 1 | Lỗi; dữ liệu đang dùng không đổi |
| 2 | Cổng chất lượng chặn |
| 99 | Không có gì để làm (mã skip mặc định của `BashOperator`) |

Dòng cuối trên stdout là JSON kết quả, `BashOperator` tự đẩy vào XCom; log nằm ở stderr. Ký tự lạ trong `run_id` của Airflow được đổi thành `-`. DAG mẫu: [airflow_dag_example.py](airflow_dag_example.py).

Các chốt an toàn khi bước chạy rời nhau:

- Chạy lại một bước thì kết quả của bước đó và mọi bước sau trong cùng `run-id` mất hiệu lực; `publish` đòi `check` mới.
- `check` và `publish` từ chối nếu mã, luật hoặc đợt dữ liệu đã đổi từ lúc `extract`, hoặc một lần chạy khác đã xuất bản xen giữa.
- Một khóa chặn hai bước chạy cùng lúc; khóa của tiến trình đã chết tự gỡ. Đặt `max_active_runs=1`.
- `publish` bị ngắt giữa chừng thì chạy lại được. Trong lúc nó chạy, các file được thay lần lượt chứ không cùng một thời điểm.

Khi chạy Airflow trong container: thư mục dự án phải mount **ghi được**, có `mongoexport`, và `pipeline_config.json` trỏ đúng Scrapy và MongoDB. Phần cào đọc địa chỉ MongoDB từ biến môi trường `MONGO_URI` (mặc định `mongodb://127.0.0.1:27017`, xem `crawler/crawler/settings.py`), cần đặt cùng lúc.

## Nhãn

```bash
python3 main.py evaluate                     # chấm bản đã xuất bản
python3 main.py sample --batch data_01 --size 200
python3 main.py label --provider ollama      # LLM chạy trên máy
python3 main.py label --provider copilot     # gửi nội dung tin tới GitHub Copilot, tốn AI credits
```

## Cổng chất lượng

Chặn xuất bản khi: thiếu bản ghi; có lỗi validation; độ phủ tỉnh/huyện/xã dưới 95/90/80%; độ phủ trường bất kỳ giảm quá 2 điểm so với bản đang dùng; precision trên **cùng bộ nhãn** giảm quá 3 điểm. Khi mã hoặc luật đổi, toàn bộ unit test phải qua trước.

Chỉ cảnh báo khi: hơn 20% tin của một trang mất dòng địa chỉ (trang có thể đã đổi giao diện). Tên đơn vị chưa khớp được liệt kê để bổ sung vào `data/admin/aliases.json`.

## Gán nhãn

Cột `true_*`: giá trị đúng; `-` là tin không có; `?` là không chắc (không tính điểm); `A|B` là cả hai đều đúng. Cột `labeler` ghi nguồn: `ai-claude`, `llm:<provider>:<model>` hoặc tên người. Sửa nhãn tự động bằng tay thì đổi `labeler` thành tên mình. Nhãn người được ưu tiên khi một tin nằm ở nhiều file. LLM gán nhãn không nhìn thấy kết quả máy.

Mẫu được phân tầng (cảnh báo, hẻm, số nhà, từng trang) nên có `weight`; `evaluate` tính trọng số và khoảng tin cậy bootstrap theo tầng.

## Trạng thái kiểm chứng

- Đã chạy thật từng bước riêng, từ `export` tới `sample`, với MongoDB thật (1.494 tin, 812 tin mới); lần sau `extract` trả 99.
- Đã kiểm bằng test với dữ liệu giả: chạy lại từng bước, thiếu bước trước, dữ liệu hoặc mã đổi giữa chừng, lần chạy khác xen vào, `publish` bị ngắt, cào/xuất lỗi, cổng chặn, precision giảm, khóa.
- **Chưa chạy thật:** `crawl` (mới kiểm tra Scrapy nạp được spider), `label`, và DAG mẫu (máy chưa cài Airflow; mới kiểm tra cú pháp).
