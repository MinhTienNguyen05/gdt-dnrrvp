# GDT DNRRVP — Scrapy crawler

Thu thập doanh nghiệp rủi ro, vi phạm tại
<https://tracuuhoadon.gdt.gov.vn/dnrrvp.html> và các mục menu liên quan.
Crawler hộ khoán nằm riêng trong [`../hct/`](../hct/README.md).

Dữ liệu lưu trong SQLite cùng checkpoint, sau đó xuất CSV/JSONL. Cookie và token
được giữ trong phiên; POST tìm kiếm dùng token một lần chạy tuần tự. Các trang
chi tiết độc lập được tải theo lô tối đa bốn request, dùng chung hạn mức truy cập.

## Cấu trúc source

| Module | Trách nhiệm |
| --- | --- |
| `spiders/` | Đọc trang, giữ phiên và điều phối request |
| `items.py`, `pipelines.py` | Lưu lô dữ liệu trước khi chuyển checkpoint/token |
| `middlewares.py`, `extensions.py` | Hạn mức, cooldown và khóa tiến trình |
| `portal/constants.py` | Endpoint, kích thước trang và mức song song của menu |
| `portal/parsing.py` | Kiểm tra phản hồi, bộ lọc và liên kết chi tiết |
| `portal/planning.py` | Lập hàng đợi từ MST và danh mục cơ quan thuế |
| `portal/schema.py`, `portal/storage.py` | Schema, tương thích checkpoint và giao dịch SQLite |
| `portal/exporting.py`, `portal/audit.py` | Xuất snapshot và đối chiếu phản hồi gốc |
| `portal/recovery.py` | Thử lại có giới hạn, giữ bằng chứng lỗi |
| `portal/documents.py`, `spiders/documents.py` | Tra cứu chứng từ đơn lẻ/theo Excel, giữ nguồn gốc đầu vào |
| `portal/coverage.py` | Báo cáo nhóm dữ liệu và trường khai báo/đã quan sát |
| `storage.py`, `operations.py`, `recovery.py` | Lưu trữ, audit, export và phục hồi DNRRVP |
| `runner.py`, `portal_runner.py` | Điều phối và chạy nền |
| `tests/` | Kiểm thử parser, phiên, pipeline, checkpoint và phục hồi |

Các module trên nằm trong package `dnrrvp/`; `scrapy.cfg` ở gốc dự án.
`data/` và `reports/` là runtime, không commit.

## Cài đặt

Dùng Python 3.13; chạy lệnh từ thư mục dự án này:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m scrapy list
```

Trong workspace hiện có, có thể dùng `../hct/.venv/bin/python` thay cho
`.venv/bin/python`. OCR tùy chọn cần Tesseract; xem hướng dẫn vận hành bên dưới.

## Chạy và tiếp tục từ checkpoint

```sh
# DNRRVP theo chuẩn Scrapy
.venv/bin/python -m scrapy crawl dnrrvp -a rows=50 -a captcha_mode=auto -a captcha_wait=0

# Điều phối DNRRVP
.venv/bin/python -m dnrrvp run-all --rows 50 --captcha-mode auto

# Menu dùng MST đã có; ngày kết thúc xác định phạm vi truy vấn
.venv/bin/python -m dnrrvp portal-run-all --date-to 25/11/2026 --requests-per-hour 1800 --detach

# Kiểm chứng và xuất DNRRVP
.venv/bin/python -m dnrrvp audit
.venv/bin/python -m dnrrvp export
```

Menu dùng phiên riêng và trang cố định 20 dòng để tiếp tục an toàn. Hạn mức 1.800
request/giờ là cấu hình nội bộ; thời gian nghỉ do máy chủ yêu cầu được giữ nguyên.
Lỗi mạng được thử lại có backoff và giới hạn. CAPTCHA cần người xử lý, lỗi audit
hoặc bị từ chối truy cập sẽ dừng để kiểm tra.

AutoThrottle của menu dùng mục tiêu bốn request đọc đồng thời và trần delay tự
động 15 giây; server cooldown vẫn được giữ riêng. Khi chuyển biểu mẫu, crawler
dùng token từ GET mới, chỉ xin lại nếu token đó đã được dùng. Mỗi worker xử lý
tối đa 1.200 request, giữ checkpoint xuyên các lượt và tái sử dụng kế hoạch khi
checksum nguồn/phạm vi không thay đổi. Các kiểm chứng kết quả rỗng không bị bỏ qua.

## Output và trạng thái

| Đường dẫn | Nội dung |
| --- | --- |
| `data/records_all.jsonl`, `data/records_all.csv` | DNRRVP: API và dòng bổ sung từ Excel, kèm mức độ đầy đủ |
| `data/portal_menu/lookup_records.jsonl` | Kết quả tra cứu menu theo biểu mẫu |
| `data/portal_menu/lookup_details.json` | Trang chi tiết, URL và trạng thái lưu |
| `data/portal_menu/lookup_detail_rows.jsonl` | Các dòng từ API bảng chi tiết |
| `data/portal_menu/document_lookups.jsonl` | Kết quả tra cứu chứng từ và trạng thái xác minh |
| `data/portal_menu/document_inputs.json`, `document_raw/` | Đầu vào, nguồn dải số và bằng chứng phản hồi |
| `reports/submission-*.html`, `reports/submission-*.json` | Ma trận độ phủ nhóm dữ liệu và trường |
| `reports/field_dictionary.csv` | Từ điển trường và số lần quan sát/khác null |
| `data/portal_menu/lookup_runner.json` | Trạng thái và PID bộ điều phối menu |
| `data/portal_menu/lookup_coverage.json`, `lookup_audit.json` | Phạm vi và kiểm chứng menu |
| `reports/coverage.json`, `reports/audit.json` | Phạm vi và kiểm chứng DNRRVP |

File xuất là snapshot; SQLite có thể mới hơn. Nếu tiến trình bị kết thúc, trạng
thái trên đĩa có thể cũ: kiểm tra thêm khóa tiến trình và request mới nhất.
Không khử trùng chỉ theo MST: một doanh nghiệp có thể có nhiều thông báo/quyết định.
`null` và trạng thái chưa xác minh độ phủ được giữ nguyên; audit đạt không đồng
nghĩa đã thu thập đầy đủ website.

Xem [định dạng và quan hệ dữ liệu](docs/data-format.md) và
[vận hành, thử lại, phục hồi](docs/operations.md).

## Kiểm tra source

```sh
.venv/bin/python -B -m pytest -q -p no:cacheprovider
.venv/bin/python -m ruff check --no-cache dnrrvp tests
.venv/bin/python -m ruff format --no-cache --check dnrrvp tests
```

Kiểm thử dùng dữ liệu và máy chủ giả lập, không tính vào kết quả crawl thực tế.
