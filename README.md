# GDT DNRRVP Scrapy crawler

Luồng chính của project là thu thập danh sách doanh nghiệp rủi ro, vi phạm
(DNRRVP) trên [Cổng tra cứu hóa đơn của Tổng cục Thuế](https://tracuuhoadon.gdt.gov.vn/).
Các crawler menu và chứng từ là luồng tùy chọn, phục vụ những nhóm tra cứu khác.
Project dùng Scrapy, lưu checkpoint trong SQLite và có thể tiếp tục sau khi bị gián đoạn.

## Chạy nhanh bằng một lệnh

Máy chưa có Python/Git/Tesseract: làm theo [hướng dẫn cài môi trường đầy đủ](docs/setup.md)
với lệnh riêng cho Windows, macOS và Ubuntu/Debian trước.

Cài Python 3.13, tải repository và mở terminal tại thư mục gốc, rồi chạy:

```bash
python run.py
```

Trên macOS/Linux có thể dùng `python3 run.py`; trên Windows dùng `py -3.13 run.py`.
Lệnh tự tạo `.venv`, cài thư viện ở lần đầu hoặc khi `requirements.txt` đổi, chạy
toàn bộ danh mục DNRRVP, phục hồi các truy vấn thiếu khi có thể, audit và xuất
`data/dnrrvp.xlsx`. Chạy lại cùng lệnh để tiếp tục checkpoint. Luồng menu/chứng từ
tùy chọn không được khởi chạy bởi lệnh này.

Nếu có Tesseract trong PATH thì dùng OCR; nếu không thì chọn chế độ nhập CAPTCHA
thủ công. Khi cần nhập tay, xem `reports/captcha-pending.json`: mở ảnh ở `image`
và ghi mã vào đường dẫn `answer_file`. Có thể ép chế độ này bằng
`python run.py --captcha-mode manual`. Website lỗi hoặc CAPTCHA không được giải
quyết có thể khiến tiến trình dừng trước khi hoàn tất; xem trạng thái trong `reports/`.

## Cài đặt thủ công

Cài Python 3.13. Tại thư mục gốc repository, trên macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m scrapy list
```

Trên Windows, dùng PowerShell:

```powershell
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
$env:PYTHONUTF8 = "1"
python -m pip install -r requirements-dev.txt
python -m scrapy list
```

Nếu PowerShell không cho kích hoạt, dùng `.venv\Scripts\python.exe` thay cho
`python` trong các lệnh; không cần thay đổi execution policy. Các lệnh chạy crawler
bên dưới dùng chung sau khi kích hoạt môi trường. Trong hướng dẫn vận hành, thay
`.venv/bin/python` bằng `.venv\Scripts\python.exe` trên Windows.

OCR CAPTCHA là tùy chọn và cần cài Tesseract riêng. Có thể dùng chế độ nhập CAPTCHA
thủ công nếu OCR không được cài hoặc không nhận dạng đủ tin cậy.

## Luồng chính: crawl DNRRVP

Chạy toàn bộ danh mục đơn vị thuế, tiếp tục theo checkpoint và dùng 50 dòng mỗi trang:

```bash
python -m dnrrvp run-all --rows 50 --captcha-mode auto
```

Giới hạn theo cơ quan thuế cấp tỉnh bằng mã `--parent`:

```bash
python -m scrapy crawl dnrrvp -a parent=10100 -a rows=50 -a captcha_mode=manual
```

`rows` nhận giá trị từ 15 đến 50. Dùng `--captcha-mode manual` nếu muốn nhập CAPTCHA
thủ công. `run-all` tự tiếp tục qua thời gian giới hạn truy cập; dừng khi cần người
xử lý CAPTCHA hoặc website trả lỗi cần xem xét.

Luồng này lấy danh mục cơ quan thuế từ website, truy vấn từng đơn vị và xuất danh sách
doanh nghiệp cùng thông tin quyết định/thông báo. Đây là luồng mặc định cần chạy để
thu thập dữ liệu DNRRVP.

## Luồng tùy chọn

### Tra cứu các mục menu

Luồng menu bổ sung kết quả của 11 biểu mẫu tra cứu khác. Nó dùng MST đã có và khoảng
ngày để tạo truy vấn; không thay thế crawler DNRRVP và không tự lấy toàn bộ doanh nghiệp
trên website. Chạy khi cần thêm các nhóm thông báo/danh mục này:

```bash
python -m dnrrvp portal-run-all \
  --date-from 01/01/1990 \
  --date-to 03/12/2026 \
  --requests-per-hour 1800 \
  --detach
```

### Tra cứu chứng từ cụ thể

Luồng này thử tra cứu hóa đơn hoặc biên lai đơn lẻ và theo file Excel. Cần MST, mẫu số,
ký hiệu, số chứng từ hoặc file đầu vào tương ứng. Đây là tra cứu theo chứng từ đã biết,
không phải luồng lấy danh sách DNRRVP hay danh sách toàn bộ hóa đơn. Chỉ chạy khi cần:

```bash
python -m scrapy crawl gdt_document_lookup \
  -a per_kind=3 -a excel_format=xls -a captcha_mode=manual
```

Đầu vào thử nghiệm được lấy từ dải phát hành đã lưu. Kết quả rỗng chưa xác minh không
được tính là đã thu thập thành công.

## Kiểm tra và xuất dữ liệu

```bash
python -m dnrrvp audit
python -m dnrrvp export
```

`export` tạo lại `data/dnrrvp.xlsx` (sheet `rename`, 16 cột theo mẫu), CSV/JSONL
và manifest SHA-256 từ cùng snapshot SQLite. Excel có tiêu đề tiếng Việt kèm tiếng
Anh; mã và ngày giữ dạng văn bản, giá trị null để ô trống. Số dòng phụ thuộc dữ liệu
đã crawl. Xem [ánh xạ cột](docs/data-format.md).

Sau khi chạy các luồng menu tùy chọn, tạo báo cáo độ phủ bằng
`python -m dnrrvp coverage`.

## Output chính

| Đường dẫn | Nội dung |
| --- | --- |
| `data/dnrrvp.sqlite3` | Dữ liệu, danh mục, trạng thái tác vụ và checkpoint DNRRVP |
| `data/dnrrvp.xlsx` | Workbook DNRRVP; sheet `rename`, tiêu đề tiếng Việt kèm tiếng Anh, 16 cột nghiệp vụ |
| `data/records_all.csv`, `data/records_all.jsonl` | Bản xuất DNRRVP, gồm dòng API và dòng bổ sung từ Excel có nhãn độ đầy đủ |
| `data/portal_menu/lookups.sqlite3` | Checkpoint và dữ liệu các luồng menu tùy chọn |
| `data/portal_menu/lookup_records.jsonl` | Kết quả truy vấn menu tùy chọn |
| `data/portal_menu/lookup_details.json`, `lookup_detail_rows.jsonl` | Trang và dòng chi tiết từ menu |
| `data/portal_menu/document_lookups.jsonl` | Kết quả luồng tra cứu chứng từ tùy chọn |
| `reports/` | Báo cáo audit, trạng thái và độ phủ |

Thư mục `data/` và `reports/` bị loại khỏi Git vì chứa dữ liệu runtime, checkpoint
và bằng chứng nguồn. Không commit cookie, CAPTCHA, token hoặc file dữ liệu crawl.

## Kiểm thử và định dạng code

```bash
python -m pytest -q -p no:cacheprovider
python -m ruff check dnrrvp tests
python -m ruff format --check dnrrvp tests
```

Chi tiết phục hồi và ý nghĩa các output nằm trong [docs/operations.md](docs/operations.md)
và [docs/data-format.md](docs/data-format.md).

Workflow `.github/workflows/checks.yml` cài mới dependencies, kiểm tra CLI, lint
và chạy bộ kiểm thử trên Windows, Linux, macOS với Python 3.13. Kết quả của mỗi
hệ điều hành được hiển thị riêng trong tab Actions của GitHub. Kiểm thử dùng máy
chủ giả lập; việc truy cập website thực còn phụ thuộc kết nối và CAPTCHA.
