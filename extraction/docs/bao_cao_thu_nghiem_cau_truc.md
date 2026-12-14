# Báo cáo bản thử cấu trúc học luật

**Ngày chạy:** 20/10/2026  
**Input:** [`data/batches/data_01.json`](../data/batches/data_01.json)  
**Phạm vi:** thử nghiệm offline; không gọi LLM, không tiêu API, không sửa luật hoặc hàng đợi sản xuất.

## 1. Đã làm gì

| Thành phần | File | Vai trò |
|---|---|---|
| Cấu hình phát hiện candidate | [`schemas/candidate_policy.json`](../schemas/candidate_policy.json) | Hiện dùng phiên bản `residual-v1`: chỉ điều khiển cách chia đoạn, không chứa từ khóa field. Số liệu dưới đây thuộc bản thử cũ `pilot-3`. |
| Bộ tạo candidate | [`pipeline/candidate_detector.py`](../pipeline/candidate_detector.py) | Giữ offset gốc và trừ span đã có evidence; đưa mọi phần chữ còn lại vào hàng đợi. |
| Chia dữ liệu | [`research/splits.py`](../research/splits.py) | Chia ở mức tin đăng bằng hash nội dung; giữ website thứ hai để thử chuyển miền |
| Gom nhóm | [`research/grouping.py`](../research/grouping.py) | Thay số bằng `<number>`, nhóm theo hình thức phần dư, chọn ví dụ từ các tin độc lập; không dùng field để lọc |
| Lệnh chạy bản thử | [`research/pilot.py`](../research/pilot.py) | Đọc raw, chạy luật JSON hiện tại, tạo manifest/candidates/groups/summary |
| Chuẩn bị Sol Batch | [`research/sol_batch.py`](../research/sol_batch.py) | Tạo JSONL request đúng hình dạng Batch API; có lệnh nạp kết quả về khu vực `staged`, không tự thêm luật |
| Kiểm thử | [`tests/test_research_pilot.py`](../tests/test_research_pilot.py) | Kiểm tra số thập phân, evidence đã phủ, rò rỉ train/test, gom nguồn độc lập và nạp kết quả giả lập |

Luồng chạy bản thử:

```mermaid
flowchart LR
    A[Raw JSON] --> B[Chia train / validation / test theo tin]
    A --> C[RuleEngine đọc modules JSON]
    C --> D[Evidence và span]
    A --> E[Candidate detector]
    D --> E
    E --> F[Candidates mới]
    B --> G[Chỉ lấy train]
    F --> G
    G --> H[Nhóm và chọn ví dụ độc lập]
    H --> I[JSONL request Sol Batch]
    I -. Chưa gửi API .-> J[Kết quả Batch]
    J --> K[Staged proposals]
    K -. Cần kiểm định và duyệt .-> L[Rule modules JSON]
```

## 2. Kết quả chạy trên `data_01.json`

| Chỉ số | Pipeline cũ | Bản thử offline |
|---|---:|---:|
| Tin gốc | 4.604 | 4.604 |
| Candidates | 44.137 | **23.773** |
| Candidates/tin | 9,59 | **5,16** |
| Giảm số candidates | — | **20.364 dòng, 46,1%** |
| Nhóm candidate trên train | Chưa có | **8.737** |
| Nhóm xuất hiện ở ít nhất 2 tin train | Chưa có | **509** |
| Nhóm chỉ xuất hiện ở 1 tin train | Chưa có | **8.228** |
| Request Sol Batch đã chuẩn bị | Chưa có | **100**, chưa gửi |
| Lời gọi LLM / chi phí API | 0 | **0 / $0** |

Manifest cố định cho lần thử này:

| Split | Số tin | Candidates mới | Cách dùng |
|---|---:|---:|---|
| Train (`bds.com.vn`) | 2.827 | 11.101 | Chỉ tập này được dùng gom nhóm và chuẩn bị Batch |
| Validation (`bds.com.vn`) | 590 | 2.206 | Để chọn và kiểm tra luật sau này |
| Test cùng nguồn (`bds.com.vn`) | 575 | 2.204 | Để báo cáo cuối, không dùng chọn luật |
| Test khác nguồn (`radanhadat.vn`) | 612 | 8.262 | Để đo khả năng chuyển website |

Website `radanhadat.vn` có khoảng **13,5 candidates/tin**, trong khi `bds.com.vn` khoảng **3,9 candidates/tin** sau lọc. Đây là khác biệt lớn về kiểu văn bản hoặc khả năng phủ luật; chưa thể quy cho chất lượng website hay model khi chưa gán nhãn.

Ví dụ một số nhóm được ưu tiên theo số tin độc lập: `Số phòng ngủ : <number>` (526 tin train), `Số toilet : <number>` (368), `quận <number>` (65), `sổ đỏ chính chủ` (64). **Nhóm nhiều nguồn chưa chắc là một luật đúng**; vẫn có nhóm văn bản chung chung cần model hoặc người đánh dấu `NO_RULE`.

## 3. File kết quả và cách chạy lại

Các file của lần chạy thử trước nằm trong `data/research/pilot_01`; chúng đã được xóa khi đặt lại dữ liệu theo yêu cầu và có thể tạo lại bằng lệnh bên dưới:

- `split_manifest.jsonl`: `source_id`, URL, website, hash nội dung và split của từng tin.
- `candidates.jsonl`: ứng viên sạch hơn, gồm `residual_text`, `hint_fields`, offset và phiên bản detector. Đây là file nghiên cứu riêng, **không ghi đè** `data/candidates/candidates.jsonl`.
- `groups.jsonl`: skeleton, số tin độc lập, thành viên và ví dụ đại diện.
- `summary.json`: số liệu tóm tắt ở bảng trên.
- `sol_batch_preview.jsonl`: bản xem nhanh 100 nhóm, không phải request API.
- `sol_batch_requests_100.jsonl`: 100 request theo cấu trúc `/v1/responses` của [OpenAI Batch API](https://developers.openai.com/api/docs/guides/batch); **chưa được tải lên hoặc gửi**.

Chạy lại từ thư mục `extraction`:

```bash
python3 -m research.pilot \
  --input data/batches/data_01.json \
  --output-dir data/research/pilot_01

python3 -m research.sol_batch prepare \
  --groups data/research/pilot_01/groups.jsonl \
  --output data/research/pilot_01/sol_batch_requests_100.jsonl \
  --limit 100 --min-sources 2

python3 -m unittest discover -s tests -v
```

Nếu sau này có file kết quả JSONL do Batch API trả về, có thể nạp **vào khu vực nháp** bằng:

```bash
python3 -m research.sol_batch stage \
  --groups data/research/pilot_01/groups.jsonl \
  --results /duong/dan/batch_result.jsonl \
  --output data/research/pilot_01/staged_proposals.jsonl
```

Lệnh `stage` kiểm tra `custom_id`, quyết định và field cơ bản, đồng thời giữ `usage` để tính chi phí. Nó **không bật luật**. Phần nối đề xuất với bộ kiểm định luật, test có nhãn và promote vẫn là công việc tiếp theo.

## 4. Đã kiểm tra và giới hạn

**Đã kiểm tra:** 20 bài kiểm thử qua; chuỗi `2,99 tỷ` không bị cắt ở dấu phẩy; candidate có offset khớp nguồn; mỗi ví dụ trong nhóm Batch thuộc train; không có hash nội dung nằm ở hai split; 100 `custom_id` request là duy nhất. Việc nạp kết quả Batch được thử bằng phản hồi giả lập, chưa bằng API thật.

**Chưa đo được:** precision/recall extraction, precision/recall bộ tạo candidate, tỷ lệ false positive của nhóm, lợi ích thật của luật mới và chi phí token thật. Số candidates giảm 46,1% có thể bao gồm cả false negative do lọc mạnh hơn. Hiện chưa có gold labels để kết luận chất lượng tăng.

**Pipeline chính:** sau báo cáo thử nghiệm này, [`main.py`](../main.py) đã được tách thành hai lệnh `extract` và `learn`; `extract` không gọi Ollama. Detector đã được dùng trong `extract`, còn grouping và chuẩn bị Sol Batch là các lệnh nghiên cứu riêng. Quy tắc `filled_fields` của bản thử bỏ qua một field khi đã có giá trị ở cùng tin; các trường hợp nhiều giá trị mâu thuẫn cần được gắn `ambiguous_target` trong phiên tiếp theo. Gom nhóm hiện đơn giản theo hình thức câu nên phần lớn nhóm chỉ có một tin; cần rà soát mẫu âm và cải thiện grouping trước khi chi ngân sách.

**Cập nhật sau báo cáo:** bản `residual-v1` đã bỏ lọc theo `field_hints` và metadata khỏi bước tạo candidate. Chạy lại `data_01.json` cho 109.288 candidate đang chờ từ 4.604 tin; 23.773 candidate `pilot-3` được lưu trong archive. Con số giảm 46,1% ở trên chỉ mô tả thử nghiệm `pilot-3`, không còn là số đo của pipeline hiện tại. Gom nhóm dùng để chọn mẫu review, không loại candidate khỏi hàng đợi.

## 5. Bước tiếp theo để dùng cho nghiên cứu chính thức

1. Gán nhãn một mẫu tin ở cả hai website, gồm cả field có/không có và span gốc; cố định tập test trước khi học luật.
2. Đo lỗi lọc candidate trên mẫu có nhãn; thêm nhánh cho giá trị mâu thuẫn và cấu trúc câu dài.
3. Rà soát thủ công 100 nhóm ưu tiên; chỉnh grouping để tăng số nhóm có bằng chứng độc lập mà không gộp nhầm field.
4. Khi prompt và giá token thực được đo trên pilot nhỏ, mới gửi Batch có trần chi phí. Phản hồi chỉ vào `staged_proposals`; luật phải qua validation, test hồi quy và duyệt trước khi ghi vào `rules/modules/*.json`.
5. Báo cáo precision, recall, tỷ lệ tin đủ field, candidates hữu ích/tin và chi phí trên mỗi luật được chấp nhận ở các mốc số nhóm khác nhau.
