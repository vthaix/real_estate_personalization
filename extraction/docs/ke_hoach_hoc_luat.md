# Kế hoạch học luật từ candidates cho đề tài nghiên cứu

**Ngày lập:** 20/10/2026  
**Phạm vi:** pipeline trong thư mục `extraction/`; ngân sách học luật chính thức khoảng **1.000.000 VND**.  
**Trạng thái:** tài liệu thiết kế ban đầu; các mục về lọc candidate ở phần 1.1 là lịch sử. Mã hiện đã có chia tập và chuẩn bị request Sol Batch offline; chưa gửi API hoặc kiểm định chất lượng luật trên bộ nhãn chuẩn.

**Cập nhật 20/10/2026:** phần 1.1 dưới đây mô tả phương án lọc thử nghiệm `pilot-3`, đã bị thay thế. Detector hiện tại `residual-v1` không dùng từ khóa, kiểu field hay metadata để loại candidate. Nó chỉ chia văn bản cho vừa kích thước xử lý, che span đã được luật nhận và giữ mọi phần dư còn chữ hoặc số. Việc nhận diện `noise`/`metadata` thuộc bước đánh giá sau khi tạo candidate; gom nhóm chỉ giúp chọn ví dụ để review, không xóa ứng viên gốc. Hàng đợi hiện tại có 109.288 candidate từ 4.604 tin; 23.773 candidate của `pilot-3` nằm trong archive.

**Cập nhật luồng học:** lệnh `main.py learn --input <raw.json>` hiện học trực tiếp từ từng bản ghi raw, ghi module ngay sau khi đề xuất qua kiểm tra cục bộ. Kế hoạch gom candidate, chấm `conf` và Batch bên dưới chỉ còn là phương án nghiên cứu lịch sử, không phải luồng `learn` hiện hành.

## 0. Mục tiêu và số liệu gốc

Mục tiêu là tạo các module luật JSON có thể tái sử dụng trên tin mới, đồng thời đo được chất lượng bóc tách. Số candidates nhỏ đi là tín hiệu phụ; một bộ lọc bỏ sót thông tin cũng có thể làm con số này giảm.

Số liệu đọc trực tiếp từ [`data_01.json`](../data/batches/data_01.json), [`data_01.structured.json`](../data/output/data_01.structured.json) và [`candidates.jsonl`](../data/candidates/candidates.jsonl) tại thời điểm lập kế hoạch:

| Chỉ số | Hiện tại | Cách hiểu |
|---|---:|---|
| Tin gốc | 4.604 | 3.992 tin từ `bds.com.vn`, 612 tin từ `radanhadat.vn` |
| Candidates đang `pending` | 44.137 | Trung bình 9,59 candidate/tin; trung vị 8 |
| Đoạn `text` khác nhau hoàn toàn | 32.894 | 11.243 dòng lặp lại về mặt `text`; ngữ cảnh có thể khác |
| Bản ghi `partial` / `unresolved` | 4.590 / 14 | Không có bản ghi `extracted` hoàn toàn theo trạng thái hiện tại |
| Tin có `area` / `price` | 4.311 / 4.246 | Có ít nhất một giá trị của field; chưa chứng minh đúng |

Trong [`pipeline/candidate.py`](../pipeline/candidate.py), dấu phẩy luôn được dùng để cắt mệnh đề. Vì vậy `2,99 tỷ` có thể bị cắt thành `giá chỉ 2` và `99 tỷ`. Candidate cũng có thể chứa lại một giá trị đã được luật bóc tách vì phần chữ/số còn dư làm cả mệnh đề được đưa vào hàng đợi. [`pipeline/run.py`](../pipeline/run.py) hiện trộn hàng đợi cũ với kết quả bóc tách mới theo `candidate_id`, nên sửa bộ tạo candidate sẽ cần một bước tái tạo/di trú hàng đợi thay vì chỉ chạy lại lệnh cũ.

## 1. Sửa cách tạo candidates

### 1.1. Định nghĩa một candidate hữu ích

Một candidate nên đại diện cho **một thông tin có thể đưa vào schema nhưng chưa được luật hiện tại nhận đúng**. Ví dụ: `mặt tiền 4,5m` khi `frontage_width` chưa được lấy. Những đoạn tiêu đề quảng cáo, mã tin, ngày đăng, số điện thoại hoặc đoạn đã được giải thích đầy đủ cần được ghi là `noise`, `metadata` hoặc `covered`, không đưa vào danh sách cần gọi LLM. Đây là phân loại cho bước phát hiện candidate, không phải tự đặt luật bóc tách trong `RuleEngine`.

Nên lưu lý do phát hiện (`reason_code`) để biết vì sao mỗi candidate tồn tại:

- `unmatched_target`: có tín hiệu của một field trong [`schemas/fields.json`](../schemas/fields.json) nhưng chưa có evidence.
- `ambiguous_target`: có nhiều cách hiểu, nhiều giá trị hoặc xung đột giữa các luật.
- `validation_error`: luật đã khớp nhưng kết quả không qua kiểm tra.
- `non_target` / `metadata`: lưu cho kiểm toán hoặc mẫu âm, không gửi học luật.

Danh sách từ khóa, dấu phân cách và ngưỡng lọc nên nằm trong cấu hình JSON riêng có schema kiểm tra. Hiện tại `CLAUSES` và `INTERESTING` đang nằm trực tiếp trong `pipeline/candidate.py`; `RuleEngine` vẫn chỉ đọc các module luật JSON.

### 1.2. Tách mệnh đề và trừ evidence đúng vị trí

1. Chuẩn hóa Unicode, khoảng trắng, xuống dòng cho việc **so khớp**, nhưng giữ nguyên `raw_text` và vị trí ký tự gốc để truy vết.
2. Tách ở dấu phẩy phân cách mệnh đề; **không tách** dấu phẩy nằm giữa chữ số của số thập phân (`2,99`). Giữ đơn vị đi cùng số (`tỷ`, `m²`, `m`, `PN`...).
3. Với mỗi mệnh đề, lấy các span từ `evidence` và trừ chúng khỏi vùng cần học. Chỉ tạo candidate cho phần dư có khả năng mang **field chưa biết**, không tạo lại cả mệnh đề đã được nhận.
4. Câu chứa nhiều field thì tách thành các đơn vị thông tin nếu có thể; nếu không, cho phép **nhiều nhãn field** trong một nhóm để không ép LLM chọn một field duy nhất.
5. Giữ `source_id`, `url`, `site`, `start`, `end`, `raw_clause`, `residual_text`, `context`, `matched_field_ids`, `reason_code` và `detector_version`.
6. Lấy vài trăm mẫu bằng tay trước/sau khi sửa để đo **precision của bộ tạo candidate**: phần trăm candidate thật sự chứa thông tin mục tiêu chưa được bóc tách. Đồng thời đo recall trên mẫu lỗi đã biết để tránh lọc quá mạnh.

Ví dụ mong muốn:

| Câu gốc | Kết quả candidate mong muốn |
|---|---|
| `giá chỉ 2,99 tỷ` khi luật giá đã lấy đúng `2,99 tỷ` | Không tạo candidate giá trùng |
| `giá chỉ 2,99 tỷ` khi chưa có luật giá | Một candidate giữ nguyên `2,99 tỷ` |
| `DT 60 m2 x4Tầng,4PN` khi chỉ lấy được diện tích | Chỉ đưa `x4Tầng`, `4PN` vào phần cần học |
| `Ngày đăng 11/08/2026, Mã tin 528722` | `metadata`; không học thành giá/diện tích |

### 1.3. Làm mới hàng đợi mà vẫn giữ dấu vết nghiên cứu

Không xóa thẳng [`candidates.jsonl`](../data/candidates/candidates.jsonl). Lưu bản snapshot với `dataset_version`, `detector_version`, thời gian và thống kê trạng thái; tạo hàng đợi mới từ cùng bộ raw bằng detector mới. Ánh xạ candidate cũ sang mới theo `source_id + span` hoặc nội dung chuẩn hóa để chuyển các quyết định còn hợp lệ. Những trường hợp không ánh xạ chắc chắn đưa vào `needs_review`. Giữ nguyên tập kiểm thử và luật đã được xác nhận.

**Điều kiện hoàn tất phần 1:** ví dụ số thập phân không bị cắt; candidate trùng với evidence giảm rõ; lỗi mục tiêu trong mẫu gán nhãn vẫn được phát hiện. Báo cáo số lượng theo `reason_code`, không chỉ một tổng số.

## 2. Dùng Sol Batch cho nhóm đại diện

### 2.1. Tạo nhóm trước khi gọi model

Không coi 50.000 dòng là 50.000 luật. Tạo `group_id` bằng mẫu hình chuẩn hóa nhưng giữ quan hệ với mọi `candidate_id` và `source_id`:

- Chuẩn hóa chữ hoa/thường, khoảng trắng, dấu câu tương đương; giữ dấu tiếng Việt.
- Thay **giá trị** bằng placeholder có kiểu: `giá chỉ 2,99 tỷ` → `giá chỉ <NUMBER> tỷ`; `diện tích 60 m2` → `diện tích <NUMBER> m2`.
- Không gộp các đơn vị/ngữ cảnh khác nghĩa, ví dụ `mặt tiền 5m` với `đường rộng 5m`, hoặc `5 tỷ` với `cọc 5 tỷ`.
- Nhóm theo tín hiệu field, cấu trúc câu, đơn vị và ngữ cảnh. Gắn nhãn `mixed` nếu một đoạn có nhiều field.
- Trong mỗi nhóm, chọn 3–5 ví dụ có **giá trị và nguồn tin khác nhau**, cộng 1–2 ví dụ dễ nhầm làm mẫu âm. Không chọn nhiều dòng từ cùng một tin để tạo cảm giác có nhiều bằng chứng độc lập.

Ưu tiên nhóm bằng công thức có thể tái lập, ví dụ: `số nguồn độc lập × tỷ lệ tin bị ảnh hưởng × độ thiếu của field`, rồi giảm điểm cho nhóm quá dài, mơ hồ hoặc chỉ chứa metadata. Lưu phiên bản công thức; không dùng `confidence` chưa hiệu chỉnh làm xác suất đúng.

### 2.2. Kết quả model và vòng đời một luật

Một request Sol Batch nhận một nhóm, định nghĩa field liên quan và các ví dụ có `source_id`. Chỉ yêu cầu JSON ngắn:

```json
{
  "group_id": "...",
  "decision": "PROPOSE | NO_RULE | NEEDS_REVIEW",
  "field": "frontage_width",
  "keyword": "mặt tiền",
  "examples": [{"candidate_id": "...", "value": "4,5m"}],
  "counterexamples": ["đường rộng 4,5m"],
  "model_confidence": 0.93,
  "reason": "..."
}
```

`model_confidence` chỉ dùng để **xếp hàng kiểm tra**. Mẫu regex/normalizer sau đó được dựng từ cấu hình JSON của field và kiểm tra bằng code. Vòng đời đề xuất:

```text
candidate group → LLM proposal → validate cấu trúc + span + chuẩn hóa
                → luật nháp (chưa enabled) → chạy trên train/validation
                → xét false positive + xung đột + nguồn độc lập
                → duyệt → ghi vào rules/modules/<field>.json
                → chạy lại toàn bộ batch bằng snapshot luật mới
```

Hiện [`agents/candidate_gatekeeper.py`](../agents/candidate_gatekeeper.py) chỉ gọi Ollama từng candidate; [`agents/rule_learning_agent.py`](../agents/rule_learning_agent.py) có thể thêm luật sau **2 nguồn** và điểm trung bình qua ngưỡng. Để triển khai thiết kế trên cần thêm adapter OpenAI Batch, định dạng request/result, bộ gom nhóm, nơi lưu luật nháp, kiểm định độc lập và bước promote. Chỉ đổi `--model` thành `gpt-6.1-sol` trong mã hiện tại **không gọi được OpenAI API**.

Với Batch API, mỗi request có `custom_id` riêng để nối kết quả với `group_id`; công việc là bất đồng bộ và thường hoàn tất trong cửa sổ tối đa 24 giờ theo tài liệu. Lưu trạng thái job, input file hash, model ID, prompt version, `usage.input_tokens`, `usage.output_tokens`, chi phí thực và lỗi để có thể tiếp tục mà không trả tiền hai lần. Không lưu API key trong repository. Xem [OpenAI Batch API](https://developers.openai.com/api/docs/guides/batch).

### 2.3. Giới hạn ngân sách 1 triệu đồng

Quy đổi để lập kế hoạch: **26.000 VND/USD**, tức khoảng **$38,5**; đặt trần nội bộ **$35** để chừa chênh lệch tỷ giá/phí. Đây là trần chi tiêu đề xuất, không phải giá đã phát sinh.

| Hạng mục | Trần dự kiến |
|---|---:|
| Pilot 200–500 nhóm, đo token và lỗi JSON | $4 |
| Sol Batch cho các nhóm ưu tiên | $20 |
| Model mạnh hơn hoặc người rà soát nhóm mơ hồ | $8 |
| Dự phòng chạy lại | $3 |

Theo bảng giá API tại thời điểm lập tài liệu, GPT-6.1 Sol Standard là **$2/triệu input + $10/triệu output token**; Batch giảm 50%. Nếu một nhóm dùng 500 input và 100 output token được tính phí, Sol Batch lý thuyết khoảng **$0,001/nhóm**. Nếu output thành 300 token thì khoảng **$0,002/nhóm**. Đây chỉ là phép tính minh họa: token suy luận cũng tính vào output, prompt tiếng Việt và nhóm nhiều ví dụ có thể dài hơn. **Không gửi toàn bộ 50.000 candidates trước khi đo pilot.** Dùng API đếm input token và `usage` thực tế của pilot để cập nhật dự toán, rồi dừng khi đạt trần. Xem [giá API](https://developers.openai.com/api/docs/pricing), [đếm token](https://developers.openai.com/api/docs/guides/token-counting) và [token suy luận](https://developers.openai.com/api/docs/guides/reasoning).

**Điều kiện hoàn tất phần 2:** có bảng `group_id → candidate_ids → proposal → validation → rule_id`, chi phí đo được theo model/prompt và khả năng khôi phục job; không có luật nào được bật chỉ dựa vào điểm LLM.

## 3. Giữ tập thử riêng theo nguồn tin

### 3.1. Đơn vị chia và khóa chống rò rỉ

Chia theo **tin đăng (`source_id`/URL)**, tuyệt đối không chia theo dòng candidate: các candidate cùng tin có nhiều đoạn giống nhau. Chuẩn hóa nội dung để tìm tin trùng/đăng lại; nếu cùng một tin xuất hiện dưới nhiều URL, tất cả bản sao phải ở cùng một split hoặc loại khỏi phép thử độc lập. Tạo manifest bất biến gồm `source_id`, `url`, `site`, `content_hash`, `split`, `split_seed`, `dataset_version`.

Đề xuất với dữ liệu hiện tại:

| Tập | Nguồn | Số tin dự kiến | Dùng để làm gì |
|---|---|---:|---|
| Train | 70% của `bds.com.vn` | khoảng 2.794 | Khám phá nhóm, gọi LLM, đề xuất luật |
| Validation | 15% của `bds.com.vn` | khoảng 599 | Chọn/tắt luật, sửa mẫu regex |
| Test cùng nguồn | 15% còn lại của `bds.com.vn` | khoảng 599 | Báo cáo kết quả cuối cùng trong cùng website |
| Test khác nguồn | Toàn bộ `radanhadat.vn` | 612 | Kiểm tra khả năng chuyển sang website khác |

Số liệu trên là mục tiêu chia gần đúng; phải tính lại sau khi loại tin trùng và cố định manifest. Việc dùng hết website thứ hai làm test là một **thí nghiệm chuyển miền**. Nếu cần học luật từ website thứ hai, phải tạo phiên thí nghiệm mới với split mới và một nguồn ngoài chưa nhìn thấy để test; không dùng kết quả test cũ để chỉnh luật rồi vẫn gọi đó là test độc lập.

### 3.2. Bộ nhãn chuẩn và chỉ số nghiên cứu

Gán nhãn thủ công theo field và span trên một mẫu phân tầng theo website, độ dài tin, loại nhà và tình trạng có/không có field. Bắt đầu 300–500 tin để thiết kế bộ nhãn, tăng mẫu cho field hiếm; mỗi nhãn gồm `present`, `raw_span`, `normalized_value`, `unit`, `annotator`, `adjudication`. Có cả trường hợp **field vắng mặt**, vì precision không đo được nếu chỉ chọn tin có giá trị. Tách người gán nhãn khỏi quyết định của LLM/luật khi có thể.

Báo cáo theo từng field và từng website:

- **Precision** = `TP / (TP + FP)` và **recall** = `TP / (TP + FN)` trên giá trị chuẩn hóa; nêu rõ cách xử lý nhiều giá trị/đơn vị.
- Số tin có ít nhất một field đúng, số tin đủ **các field mục tiêu có mặt trong gold**, và tỷ lệ `unresolved`.
- Số `unmatched_target` thật sự trên mỗi tin; tách khỏi `noise`/`metadata` để chỉ số candidate có ý nghĩa.
- Số luật mới, số tin độc lập hỗ trợ từng luật, số false positive trên validation/test, tác động của từng luật lên precision/recall.
- Chi phí API cho mỗi **luật được chấp nhận** và cho mỗi **điểm phần trăm recall tăng thêm**.

Điểm LLM 0,95 và hai nguồn độc lập hiện chỉ là điều kiện lọc kỹ thuật, **không phải chứng cứ luật đạt precision 95%**. Đặt tiêu chuẩn promote thực nghiệm trên validation (mức precision mục tiêu, số ví dụ dương/âm và kiểm tra hồi quy); báo cáo khoảng tin cậy theo field trên test. Với field hiếm, ghi rõ cỡ mẫu và độ bất định thay vì khẳng định vượt ngưỡng 95% khi chưa đủ quan sát.

### 3.3. Đường học và tiêu chí dừng

Sau các mốc 0, 500, 1.000, 2.000 và 5.000 **nhóm đại diện** đã xét, đóng băng snapshot luật rồi đo trên cùng validation set. Chỉ chạy test độc lập khi chọn xong phiên bản cuối. Vẽ: số nhóm đã xét → recall/precision từng field; số nhóm → candidates hữu ích/tin; số tiền → số luật được giữ. Dừng mở rộng khi đợt mới hầu như không cải thiện trên validation hoặc chi phí trên mỗi luật đúng vượt mức ngân sách; không đặt mục tiêu `pending = 0` vì tin quảng cáo luôn có nội dung ngoài schema.

## Thứ tự triển khai đề xuất

1. Tạo manifest split và tập gold tối thiểu **trước khi học luật mới**; snapshot dữ liệu, luật, candidates hiện tại.
2. Sửa detector; kiểm thử lỗi `2,99 tỷ`, đoạn đã có evidence, metadata và offset. Chạy lại trên train; đo số candidate hữu ích.
3. Gom nhóm và xếp ưu tiên trên **train**; kiểm tra thủ công vài chục nhóm đầu để sửa cách gom.
4. Pilot Sol Batch 200–500 nhóm, lấy token/chi phí thật; rà soát một phần kết quả và chỉnh prompt/định dạng.
5. Chạy các nhóm ưu tiên trong trần ngân sách; dựng luật nháp và đánh giá trên validation trước khi bật trong JSON modules.
6. Đóng băng luật, chạy một lần trên hai tập test; công bố cả trường hợp thất bại và chi phí.

**Ranh giới của tài liệu:** đây là kế hoạch nghiên cứu và thiết kế triển khai. Chưa có lời gọi OpenAI API, khoản phí nào, hay thay đổi luật/dữ liệu đầu vào từ việc tạo tài liệu này.
