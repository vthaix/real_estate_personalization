# Bóc tách tin bất động sản bằng luật JSON

## Luồng 1: cào → bóc bằng luật

```text
cào → data/batches/<ngày><tháng>_<lần>.json (hoặc MongoDB)
    → nạp rules/modules/*.json → bóc tách → structured.json + candidates.jsonl
```

```bash
cd crawler
scrapy crawl realestate                   # mặc định: lưu file vào extraction/data/batches/
scrapy crawl realestate -a store=mongo    # lưu vào MongoDB (RealEasteDB.text2; đổi địa chỉ bằng biến môi trường MONGO_URI)

cd ../extraction
python3 main.py step export               # chỉ khi cào vào Mongo: xuất tin mới thành batch
python3 main.py extract --input data/batches/1412_1.json
python3 main.py extract --input /duong/dan/raw.jsonl --output /duong/dan/structured.json
```

- **Tên file:** `1412_2.json` nghĩa là lần cào thứ 2 trong ngày 14/12. Trong lúc đang cào, hoặc khi bị dừng giữa chừng (Ctrl+C), file có tên `1412_2.part.json`. File `.part` vẫn là JSON hợp lệ nhưng pipeline bỏ qua; đổi tên nếu muốn dùng.
- **Tin trùng:** tin có cùng `url` và `text` với một batch đã có thì không được ghi lại.

## Luồng 2: học luật bằng LLM (`learn`)

```text
xử lý từng tin, tin sau dùng module đã cập nhật:
  --bootstrap N tin đầu : LLM bóc mọi field → tắt luật cho giá trị khác LLM
                          → học regex mới → output lấy giá trị LLM
  các tin tiếp theo     : module bóc và gán nhãn [[field = value] …]
                          → LLM bóc field còn thiếu → học regex mới
  sau --llm-limit tin   : chỉ module, không gọi LLM
  Regex mới chỉ được ghi vào module khi qua kiểm thử hồi quy.
```

```bash
cd extraction
export OPENAI_API_KEY='your-api-key'
python3 main.py learn --input data/batches/1412_1.json --bootstrap 200 --llm-limit 5000
python3 main.py learn --input data/batches/1412_1.json --max-records 100            # chạy từng đợt 100 tin
python3 main.py learn --provider copilot --input data/batches/1412_1.json
python3 main.py learn --input data/batches/1412_1.json --sync-output-only          # dựng lại output từ log, không gọi LLM
```

## Luồng 3: bóc lại bằng bộ luật mới nhất

Output của luồng 2 phản ánh bộ luật tại thời điểm xử lý từng tin. Muốn toàn bộ batch được bóc thống nhất bằng bộ luật cuối cùng thì chạy lại luồng 1:

```bash
cd extraction
python3 main.py extract --input data/batches/1412_1.json
python3 -m unittest discover -s tests -v   # kiểm thử
```

## Pipeline

Tám bước chạy độc lập, `python3 main.py step <bước> --run-id <id>`: `crawl`, `export`, `test`, `streets`, `extract`, `check`, `publish`, `sample`. Mỗi bước tương ứng một task Airflow. Bước `crawl` cào vào Mongo (`-a store=mongo` trong `pipeline_config.json`). Pipeline nhận các batch `data_*.json`, `crawl_*.json` và `<ngày><tháng>_<lần>.json`. Xem [docs/pipeline.md](docs/pipeline.md).

## Chi tiết luồng 2

`learn` là luồng học luật chính (OpenAI `gpt-6-sol` mặc định, cần `OPENAI_API_KEY`; đổi bằng `--model`, hoặc `--provider copilot`). Không dùng candidate và `conf`.

| Tham số | Ý nghĩa | Mặc định |
|---|---|---|
| `--bootstrap N` | N tin đầu gửi LLM được LLM bóc toàn bộ (không xem kết quả module). Luật nào cho giá trị khác nhãn LLM sẽ bị tắt (`enabled: false`, có `disabled_reason`). Output của các tin này lấy giá trị LLM (`llm_fields`, evidence `rule_id: llm`). | 0 |
| `--llm-limit N` | Số tin tối đa gửi LLM, tính cả bootstrap, cộng dồn qua các lượt chạy. Sau đó chỉ bóc bằng module. Tin không thiếu field nào thì không gọi LLM và không bị tính. | không giới hạn |
| `--max-records N` | Số tin gửi LLM trong một lượt; lượt sau chạy tiếp từ chỗ dừng. | không giới hạn |

- **Gán nhãn:** output và prompt có `annotated_text`, ví dụ `Nhà [[road_width = 12] mặt tiền đường 12m], [[frontage_width = 5] ngang 5m]`.
- **LLM trả về:** `labels` (giá trị đúng như trong tin, hoặc `null` nếu tin không nêu) và đề xuất `keyword`/`value`. Code dựng regex theo `learning` template và kiểm tra regex khớp đúng giá trị trong tin.
- **Kiểm thử hồi quy:** nhãn của mọi tin đã qua LLM được lưu trong learning log. Regex mới chỉ được ghi vào module nếu, trên mọi tin đã gán nhãn, nó không làm giá trị đúng thành sai hoặc mất, và không gán giá trị sai cho field đang trống.
- **Chạy lại:** tin đã xử lý không bị xử lý lại; nhãn được đọc lại từ log.

Có thể chọn GitHub Copilot CLI thay cho OpenAI API. Sau khi đăng nhập bằng `copilot` và `/login`, chạy:

```bash
python3 main.py learn --provider copilot --input data/batches/raw_5_sequential.jsonl --max-records 5
```

Provider này gửi prompt qua stdin tới Copilot CLI ở chế độ không tương tác đúng một lần cho mỗi bản ghi, không cấp quyền tool hoặc đọc file dự án; nội dung raw và modules được truyền trong prompt. Nó dùng model mặc định của Copilot CLI; `--model` chỉ nên dùng với model có trong tài khoản Copilot. Log riêng nằm tại `data/learning/<tên input>.copilot.raw_rules.jsonl`. Copilot tính AI credits theo model và token, nên thử 5 dòng trước khi chạy dữ liệu lớn. Phản hồi Copilot là văn bản được yêu cầu ở dạng JSON rồi vẫn qua bước kiểm tra cục bộ như provider OpenAI.

Tiến độ và `usage` token của API được ghi từng bản ghi vào `data/learning/<tên input>.raw_rules.jsonl`; API key không được ghi vào log. Ngay sau khi ghi module và log của một bản ghi, `learn` nạp lại modules, bóc tách chính bản ghi đó và thêm một dòng vào `data/output/<tên log>.structured.jsonl`. Mỗi dòng JSONL có cùng cấu trúc bản ghi với `structured.json`; luồng học này không tạo candidates nên `candidate_ids` rỗng. Chạy lại cùng input sẽ bỏ qua các bản ghi đã ghi log. Nếu output thiếu dòng vì lần chạy cũ hoặc bị ngắt sau khi ghi log, lệnh tự khôi phục dòng còn thiếu từ modules hiện tại mà không gọi LLM. Có thể chỉ đồng bộ output bằng `--sync-output-only`; dùng `--output` để chọn đường dẫn khác. Dòng khôi phục từ log cũ dùng **bộ luật hiện tại**, vì log cũ không lưu snapshot luật của từng bước. Nếu nội dung raw hoặc model thay đổi, lệnh tự tạo log và output mới có hash trong tên và giữ nguyên dữ liệu cũ; với `--log` được chỉ định rõ, cần chọn một đường dẫn mới. Khi API lỗi, bản ghi đang lỗi chưa được ghi log và có thể chạy lại. `--max-records` chỉ giới hạn số bản ghi mới xử lý trong lượt này. File JSONL sau một lần `learn` phản ánh bộ luật tại thời điểm từng dòng được xử lý; chạy `extract` lại nếu cần toàn bộ batch được bóc tách thống nhất bằng bộ luật mới nhất. Luật được thêm trực tiếp từ một bản ghi có thể khớp sai tin khác; cần kiểm tra chất lượng trên tập dữ liệu riêng trước khi dùng kết quả nghiên cứu.

Khi OpenAI trả HTTP 429, lệnh `learn` hiện in `error.code`, `error.type` và request ID. Nó chỉ thử lại tối đa hai lần với lỗi tốc độ tạm thời, tôn trọng `Retry-After` và tổng thời gian đợi tối đa 30 giây. Lỗi hết credit hoặc chạm giới hạn chi tiêu dừng ngay; bản ghi đó vẫn có thể chạy lại sau khi tài khoản API được xử lý.

Các lệnh candidate cũ vẫn còn để đọc dữ liệu lịch sử, không thuộc luồng `learn` mới:

```bash
python3 main.py review --max-reviews 100
python3 main.py status --limit 10
python3 main.py migrate-candidates
python3 main.py promote --min-confidence 0.95 --min-sources 2
```

`extract` (hoặc cú pháp cũ `main.py --input ...`) **không gọi LLM**. Candidate detector không dùng regex field để quyết định đoạn nào có ích. Nó chỉ chia văn bản theo dấu câu/độ dài từ `schemas/candidate_policy.json`, che các span đã có evidence và đưa mọi đoạn còn chữ vào hàng đợi. Vì vậy số candidates có thể tăng; metadata cũng có thể vào hàng đợi để LLM từ chối ở bước sau. Khi đổi phiên bản detector, hàng đợi phiên bản cũ được lưu ở `data/candidates/archive/previous_detectors.jsonl` và hàng đợi mới được tạo riêng.

Mỗi dòng candidate của luồng cũ có điểm `conf` ở cấp cao nhất. `review` chỉ đọc `data/candidates/candidates.jsonl`, gọi Ollama tại `http://127.0.0.1:11434/api/chat` với model `qwen3:4b` (đổi bằng `--model`) và lưu quyết định. `promote` kiểm tra các đề xuất đã lưu và ghi luật đủ điều kiện vào modules JSON. Điểm `conf` và hai lệnh này không ảnh hưởng đến `learn --input`. Ollama chỉ còn cần thiết khi chủ động chạy `review`.

`conf` được tính lại cho cả nhóm đề xuất có cùng field, regex và normalizer. Công thức nằm trong `schemas/confidence_policy.json`: điểm cơ sở cho đề xuất hợp lệ, cộng bằng chứng từ số tin độc lập, giá trị khác nhau và nhiều website, tối đa 0,95. `score_evidence` lưu số lượng và mã nhóm để giải thích điểm. Đây là **điểm hỗ trợ theo quy tắc**, chưa phải xác suất đúng 95% đã hiệu chỉnh trên dữ liệu có nhãn. `migrate-candidates` tính lại điểm cho file cũ, bỏ confidence tự khai báo của LLM và chuyển đề xuất cũ không qua kiểm tra sang `needs_review`; không gọi LLM.

Lệnh `learn` gửi yêu cầu JSON với chế độ `think: false`; `--llm-timeout` là giới hạn thời gian chờ mỗi bản ghi.

Với hàng đợi lớn, chạy `review` từng đợt bằng `--max-reviews`. Chạy lại cùng lệnh sẽ bỏ qua candidate đã có đề xuất, bị từ chối hoặc không vượt kiểm tra cục bộ (`needs_review`); tiến độ được lưu sau mỗi 10 kết quả và khi đợt kết thúc. `--llm-timeout` điều chỉnh thời gian chờ từng câu trả lời. Điểm của các thành viên cùng nhóm sẽ thay đổi khi có thêm tin độc lập được review. Trước khi dùng ngưỡng 0,95 cho kết luận nghiên cứu, cần đo precision trên tập có nhãn giữ riêng.

Để chạy lại các dòng `needs_review` cũ bằng prompt mới, dùng `python3 main.py review --retry-needs-review --max-reviews 100`. Lệnh này chỉ đặt lại các dòng đó trước khi review; nó không tự chấm lại các dòng đã `REJECT` hoặc đã có đề xuất hợp lệ.

Input nhận một object, mảng object, object có `records`/`items`/`data`, hoặc JSONL. Nội dung lấy từ `text`, `content`, `description`, `body`; ID từ `id`, Mongo `_id.$oid`, hoặc vị trí trong file. Mỗi bản ghi phải có nội dung chữ.

Output mặc định nằm trong `data/output/<tên file>.structured.json`. `structured` chứa giá trị đã chuẩn hóa; `evidence` ghi luật, đoạn văn bản, vị trí và độ tin cậy; `candidate_ids` trỏ sang `data/candidates/candidates.jsonl`. Trạng thái bản ghi là `extracted`, `partial`, hoặc `unresolved`. Lỗi validation được ghi trong `validation.errors` và `data/memory/experiences.json`.

## Địa chỉ

`province`, `district`, `ward` và các mã đi kèm không lấy từ luật học được mà được khớp từ trên xuống (tỉnh → huyện → xã) với danh mục hành chính offline trong `data/admin/`. Mã nguồn ở `address/`; các trường địa chỉ, gồm cả `street`, `house_number` và `alley`, có `learnable: false` nên `learn` không đề xuất luật cho chúng. Luật chung còn lại trong `district.json`/`ward.json` chỉ được dùng khi danh mục không tìm được gì, và khi đó không có mã. Cảnh báo nằm trong `validation.warnings`. Mỗi tin có cả địa chỉ cũ (3 cấp) và mới (2 cấp): [docs/dia_chi_cu_va_moi.md](docs/dia_chi_cu_va_moi.md). Phương pháp, quy ước và kết quả: [docs/bao_cao_dia_chi.md](docs/bao_cao_dia_chi.md).

`street`, `house_number` và `alley` lấy từ dòng địa chỉ của trang, chuỗi địa chỉ và nhãn như "mặt tiền đường"; tên đường không nhãn được xác nhận bằng danh mục tự học `data/admin/streets.json` (không dùng OSM). Bước `streets` của pipeline dựng lại danh mục này từ mọi đợt dữ liệu.

Chi tiết và kết quả đo: [docs/bao_cao_duong_so_nha.md](docs/bao_cao_duong_so_nha.md).

## Cập nhật luật

Mỗi field có một module tại `rules/modules/<field>.json`. Thêm/sửa/tắt luật bằng cách chỉnh JSON; lần chạy tiếp theo sẽ nạp lại. Mỗi luật có một `regex` **chỉ một capture group** cho giá trị, `normalizer`, `enabled`; `confidence` là tùy chọn cho các luật cũ đã có điểm. Module còn khai báo `policy` cho ưu tiên, ngữ cảnh, cách chọn khi nhiều giá trị khớp và cách xử lý đoạn khớp chồng lấn. Ví dụ:

```json
{
  "field": "area",
  "version": 1,
  "policy": {
    "priority": 50,
    "ignore_case": true,
    "selection": "first",
    "on_overlap": "skip",
    "context": {
      "before_chars": 0,
      "delimiters": [],
      "require_any": [],
      "exclude_any": []
    }
  },
  "rules": [{
    "id": "area_m2",
    "field": "area",
    "regex": "(\\d+(?:[.,]\\d+)?)\\s*(?:m2|m²)\\b",
    "normalizer": "float",
    "confidence": 0.95,
    "enabled": true
  }]
}
```

Các normalizer hỗ trợ: `integer`, `float`, `unit_sum`, `text`. Với `unit_sum`, chính module JSON khai báo `normalizers.unit_sum.component_regex`, `value_regex` và `unit_multipliers`; ví dụ `price.json` khai báo cách nhận `tỷ`/`triệu` và hệ số quy đổi. `rules/modules/_defaults.json` chứa policy và mẫu regex chung dùng khi học field chưa có module. `RuleEngine` chỉ áp dụng cấu hình đã nạp, không chứa từ khóa hay regex riêng cho diện tích, giá hoặc field khác. Field và kiểu dữ liệu được định nghĩa trong `schemas/fields.json`. Muốn thêm field mới, thêm định nghĩa ở đó, cập nhật các schema, rồi thêm module JSON; bộ máy bóc tách không cần sửa.

Luồng `review`/`promote` cũ dựng regex từ candidate, tính `conf` theo nhóm và chỉ thêm luật khi đủ ngưỡng. Luồng `learn --input` hiện hành dựng regex từ đề xuất trên raw text, kiểm tra lại trên cùng bản ghi và ghi trực tiếp vào module; nó không sử dụng ngưỡng này.

## Schema

- `schemas/fields.json`: các field được phép, kiểu dữ liệu, đơn vị.
- `schemas/extraction_schema.json`: JSON Schema cho output và evidence.
- `schemas/candidate_schema.json`: JSON Schema cho từng dòng candidate JSONL, gồm `conf`.
- `schemas/confidence_policy.json`: công thức tính điểm hỗ trợ theo nhóm.
- `schemas/rule_schema.json`: JSON Schema cho rule module.
- `schemas/engine_defaults_schema.json`: JSON Schema cho policy và mẫu học luật mặc định.

`data/memory/rules.json` và `data/memory/patterns.json` là dữ liệu lịch sử của prototype cũ; luồng mới chỉ đọc `rules/modules/*.json` làm nguồn luật.
