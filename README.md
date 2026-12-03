# GDT DNRRVP — Thu thập dữ liệu bằng Scrapy

Project thu thập danh sách **doanh nghiệp rủi ro, vi phạm (DNRRVP)** từ
[Cổng tra cứu hóa đơn](https://tracuuhoadon.gdt.gov.vn/dnrrvp.html).
Luồng chính duyệt danh mục cơ quan thuế, lưu dữ liệu và checkpoint trong SQLite,
phục hồi truy vấn thiếu khi có thể, kiểm chứng rồi xuất Excel.

**Output để sử dụng:** `data/dnrrvp.xlsx`, một sheet `rename`, đúng 16 cột
với tiêu đề tiếng Việt kèm tiếng Anh. Số dòng phụ thuộc dữ liệu thu được từ nguồn.
Các luồng tra cứu menu và chứng từ là tùy chọn, được trình bày cuối README.

## 1. Cài công cụ hệ thống

Cần Python 3.13 và Internet. Git dùng để tải/cập nhật source; Tesseract dùng cho
OCR CAPTCHA. Nếu không cài Tesseract, chương trình chuyển sang nhập CAPTCHA thủ công.

`run.py` tự tạo môi trường `.venv` và cài thư viện Python. **Lệnh này không tự cài
Python, Git hoặc Tesseract trên hệ điều hành.** Chọn đúng hướng dẫn bên dưới.

### Windows — PowerShell

Cài bằng WinGet; nếu chưa có WinGet, cài **App Installer** từ Microsoft Store.
Trình cài có thể yêu cầu quyền quản trị:

```powershell
winget install --exact --id Python.Python.3.13
winget install --exact --id Git.Git
winget install --exact --id UB-Mannheim.TesseractOCR
```

Đóng rồi mở lại PowerShell để nhận PATH mới. Nếu Tesseract chưa có trong PATH,
thêm đường dẫn mặc định cho phiên terminal hiện tại rồi kiểm tra:

```powershell
$env:Path += ";C:\Program Files\Tesseract-OCR"
$env:PYTHONUTF8 = "1"
py -3.13 --version
git --version
tesseract --version
tesseract --list-langs
```

Danh sách ngôn ngữ phải có `eng`. Nếu cài Tesseract ở vị trí khác, thay đường dẫn
bằng thư mục chứa `tesseract.exe`. Muốn áp dụng lâu dài, thêm thư mục này vào PATH
trong Environment Variables. Nếu WinGet không tìm thấy gói, dùng
[bộ cài UB Mannheim](https://github.com/UB-Mannheim/tesseract/wiki), chọn English.

### macOS — Terminal

Cài [Homebrew](https://brew.sh/) nếu chưa có và làm bước thêm Homebrew vào PATH
mà trình cài hướng dẫn. Sau đó chạy:

```bash
brew install python@3.13 git tesseract
python3.13 --version
git --version
tesseract --version
tesseract --list-langs
```

Danh sách ngôn ngữ cần có `eng`. Nếu không tìm thấy `python3.13`, dùng đường dẫn
`$(brew --prefix python@3.13)/bin/python3.13` thay cho lệnh đó.

### Ubuntu / Debian — Terminal

Cài Git, Tesseract và bộ ngôn ngữ English:

```bash
sudo apt update
sudo apt install -y git curl ca-certificates tesseract-ocr tesseract-ocr-eng
git --version
tesseract --version
tesseract --list-langs
```

Nếu chưa có Python 3.13, dùng [uv](https://docs.astral.sh/uv/getting-started/installation/)
để cài riêng, không thay Python của hệ thống:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
uv python install 3.13
uv python find 3.13
```

Nếu đã có Python 3.13 và module `venv`, có thể bỏ qua uv.

## 2. Tải source

Chạy trong thư mục bạn muốn lưu project:

```bash
git clone https://github.com/MinhTienNguyen05/gdt-dnrrvp.git
cd gdt-dnrrvp
```

Hoặc chọn **Code → Download ZIP** trên GitHub, giải nén và mở terminal trong thư
mục chứa `run.py`. Từ đây các lệnh đều chạy tại thư mục gốc repository.

## 3. Chạy luồng chính bằng một lệnh

| Môi trường | Lệnh |
| --- | --- |
| Windows / PowerShell | `py -3.13 run.py` |
| macOS hoặc Linux có Python 3.13 | `python3.13 run.py` |
| Ubuntu / Debian đã cài Python qua uv | `uv run --python 3.13 --no-project run.py` |
| Lệnh `python` trên máy đang trỏ Python 3.13 | `python run.py` |

Lệnh launcher thực hiện:

1. Tạo `.venv` nếu chưa có; cài thư viện runtime khi chạy lần đầu hoặc khi
   `requirements.txt` thay đổi.
2. Chọn OCR nếu tìm thấy `tesseract` trong PATH, hoặc chọn nhập tay.
3. Gọi `run-all --reports-first --repair-incomplete`, duyệt các đơn vị cơ quan thuế
   và tiếp tục checkpoint; mặc định 50 dòng mỗi trang.
4. Thử phục hồi bằng báo cáo Excel của nguồn và API khi cần, giữ nguyên bằng chứng lỗi.
5. Khi hoàn tất hoặc hoàn tất với các ngoại lệ đã ghi nhận, audit dữ liệu rồi xuất
   `data/dnrrvp.xlsx` và các file CSV/JSONL.

Launcher **chỉ chạy DNRRVP**. Các luồng menu/chứng từ tùy chọn không chạy tự động.
Website lỗi, audit không đạt hoặc CAPTCHA chưa xử lý có thể khiến chương trình
chờ/dừng; lệnh không bảo đảm lấy hết dữ liệu trong một lần chạy.

Các tùy chọn của launcher:

```bash
python run.py --help
python run.py --captcha-mode manual
python run.py --captcha-mode auto --rows 30
```

Thay `python` bằng lệnh Python tương ứng trong bảng nếu cần. `rows` từ 15 đến 50;
truy vấn dở tiếp tục theo checkpoint đã lưu. OCR không bảo đảm đọc đúng mọi CAPTCHA.

## 4. Nhập CAPTCHA khi được yêu cầu

Khi chương trình chờ mã, mở `reports/captcha-pending.json`:

1. Xem ảnh tại đường dẫn trong trường `image`.
2. Ghi **chỉ mã CAPTCHA** vào file mà trường `answer_file` chỉ định, rồi lưu file.
3. Để chương trình đọc mã và tiếp tục. Mặc định chờ tối đa 900 giây; nếu đã dừng,
   chạy lại launcher để tiếp tục.

Không lấy CAPTCHA mới khi đang nhập mã cho ảnh cũ vì mã gắn với cookie của phiên.
Có thể mở JSON/ảnh/file trả lời bằng trình soạn thảo và trình xem ảnh trên máy.
Không nhập mã trực tiếp vào terminal đang chạy nếu chương trình đang chờ file.

## 5. Dừng, tiếp tục và xem tiến độ

- Dừng bằng **Ctrl+C**, chờ tiến trình kết thúc và nhả khóa trước khi chạy lại.
- Chạy lại **cùng lệnh launcher** để tiếp tục từ checkpoint, không phải crawl lại từ đầu.
- Giữ `data/` và `reports/`; không xóa SQLite, cookie, raw response hoặc file checkpoint.
- Không mở nhiều crawler dùng chung phiên/database. Nếu báo đang bị khóa, kiểm tra
  tiến trình cũ; không xóa file khóa để cố chạy song song.
- Chương trình giữ hạn mức truy cập và thời gian nghỉ của máy chủ; khi chưa đến hạn
  có thể không phát sinh request mới.

| File/thư mục | Dùng để xem |
| --- | --- |
| `reports/supervisor.json` | Trạng thái bộ điều phối luồng chính, lý do dừng, tiến độ |
| `reports/coverage.json` | Đơn vị hoàn tất, còn thiếu và ngoại lệ nguồn |
| `reports/audit.json` | Kết quả kiểm chứng dữ liệu đã lưu |
| `reports/captcha-pending.json` | Ảnh CAPTCHA và file cần ghi mã |
| `data/logs/` | Log truy vấn và crawler |

File trạng thái có thể cũ nếu tiến trình bị kết thúc đột ngột; đối chiếu thêm log
mới nhất. `complete_with_exceptions` có nghĩa còn ngoại lệ nguồn được ghi nhận,
không được diễn giải là đã lấy đủ mọi dữ liệu website.

## 6. Lấy output

**File Excel dùng để bàn giao/phân tích:** `data/dnrrvp.xlsx`.

Workbook có sheet `rename`, 16 cột theo đúng thứ tự mẫu. Mã số thuế và mã nguồn
được giữ dạng văn bản để không mất số 0 đầu; ngày giữ dạng chuỗi nguồn; giá trị
`null` để ô trống. Không gộp dòng chỉ theo MST vì một doanh nghiệp có thể có nhiều
quyết định/thông báo. Chi tiết cột: [docs/data-format.md](docs/data-format.md).

| Output | Nội dung |
| --- | --- |
| `data/dnrrvp.xlsx` | Bản Excel 16 cột đã chọn, không có metadata crawl |
| `data/records_all.csv` | Bản đầy đủ để mở bằng công cụ bảng tính, có metadata |
| `data/records_all.jsonl` | Mỗi dòng một bản ghi, trường nguồn trong `payload` |
| `data/dnrrvp.sqlite3` | Dữ liệu/checkpoint chính để tiếp tục và tái xuất |
| `data/export-manifest.json` | Số dòng, đường dẫn và SHA-256 của lượt xuất |
| `data/exports/` | Các thế hệ export; bản trong `data/` là output hiện hành |

Export là snapshot, có thể chưa cập nhật nếu lượt crawl chưa hoàn tất. Dòng chỉ
lấy được từ Excel nguồn có `record_completeness=report_only` trong CSV/JSONL;
workbook 16 cột không chứa metadata này. Giữ bản JSONL khi cần kiểm tra mức độ đầy đủ.

## 7. Lệnh nâng cao: chạy trực tiếp, audit và tái xuất

Sau khi launcher đã tạo `.venv`, không cần activate. Các lệnh sau dành cho
macOS/Linux; Windows thay `.venv/bin/python` bằng `.venv\Scripts\python.exe`.

```bash
# Xem tiến độ đã lưu
.venv/bin/python -m dnrrvp report

# Kiểm chứng dữ liệu và tạo lại Excel/CSV/JSONL từ SQLite
.venv/bin/python -m dnrrvp audit
.venv/bin/python -m dnrrvp export

# Chạy có giới hạn theo mã cơ quan thuế cấp tỉnh (ví dụ 10100)
.venv/bin/python -m dnrrvp crawl --parent 10100 --rows 50 --captcha-mode manual
```

`export` không truy cập website và không cần workbook cũ làm template; nó tạo lại
Excel với cùng sheet/cột từ snapshot SQLite. Nếu dữ liệu không đổi, giá trị output
không đổi. Đóng Excel trước khi export để tránh lỗi file đang bị khóa trên Windows.

Để cập nhật source khi đang không chạy crawler:

```bash
git pull --ff-only origin main
```

Chạy lại launcher sau khi cập nhật. Nếu tải bằng ZIP, chép dữ liệu/checkpoint riêng
trước khi chuyển sang thư mục source mới; không ghi đè bằng dữ liệu từ người khác.

## 8. Luồng tùy chọn

Các luồng này bổ sung dữ liệu ngoài danh sách DNRRVP. Chỉ chạy khi cần và sau khi
crawler đang dùng khóa/phiên chung đã dừng. Output lưu riêng tại `data/portal_menu/`.

### Kiểm kê giao diện menu

Đọc liên kết menu, trường biểu mẫu, cột kết quả khai báo và HTML ban đầu.
Luồng này kiểm kê giao diện, chưa gửi tìm kiếm để lấy toàn bộ kết quả:

```bash
.venv/bin/python -m scrapy crawl gdt_portal_menu
```

### Lấy kết quả tra cứu menu

Dùng MST từ dữ liệu đã crawl, danh mục cơ quan thuế và khoảng ngày để lập truy vấn
cho 11 biểu mẫu: danh mục nhà in/cung ứng phần mềm, thông báo phát hành hóa đơn/
biên lai, thay đổi thông tin biên lai, hết giá trị sử dụng, kết quả hủy biên lai và
đăng ký phát hành hóa đơn có mã xác thực. Không phải danh sách mọi doanh nghiệp.

```bash
.venv/bin/python -m dnrrvp portal-run-all --date-from 01/01/1990 --date-to 03/12/2026 --requests-per-hour 1800 --detach
```

Thay ngày theo phạm vi cần lấy. `--detach` chạy nền; bỏ cờ này để chạy ở terminal.
1.800 request/giờ là hạn mức nội bộ, không phải mức được website cam kết.
Output: `lookup_records.jsonl` (kết quả), `lookup_details.json` (trang chi tiết),
`lookup_detail_rows.jsonl` (các dòng trong bảng chi tiết). Một dòng dải số không
đồng nghĩa một hóa đơn đã sử dụng hay một giao dịch.

### Tra cứu hóa đơn/biên lai cụ thể

Spider chọn đầu vào từ các dải phát hành đã lưu bởi luồng menu, dùng MST đơn vị
phát hành, mẫu số, ký hiệu và số chứng từ. Nó thử biểu mẫu đơn lẻ và theo file Excel;
`per_kind=3` là số đầu vào cho mỗi loại để khảo sát nhóm/trường dữ liệu:

```bash
.venv/bin/python -m scrapy crawl gdt_document_lookup -a per_kind=3 -a excel_format=xls -a captcha_mode=manual -a captcha_wait=900
```

Đây là các đầu vào lấy từ số đầu dải, không chứng minh chứng từ đã có giao dịch.
Kết quả nằm ở `document_lookups.jsonl`; `unconfirmed_empty` nghĩa là chưa xác minh
được kết quả rỗng sau tải Excel, không được coi là đã lấy đủ nhóm đó.

Sau khi có dữ liệu và kiểm kê menu, tạo báo cáo độ phủ tùy chọn:

```bash
.venv/bin/python -m dnrrvp coverage
```

Output là `reports/submission-*.html/json` và `reports/field_dictionary.csv`.
Lệnh này cần các file kiểm kê và database menu; không cần cho quy trình DNRRVP chính.

## 9. Phát triển và kiểm thử

Người chỉ chạy crawler không cần cài công cụ phát triển. Để chạy kiểm thử, sau khi
có `.venv`:

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pip check
.venv/bin/python -m pytest -q -p no:cacheprovider
.venv/bin/python -m ruff check run.py dnrrvp tests
.venv/bin/python -m ruff format --check run.py dnrrvp tests
```

CI cài dependencies từ đầu, kiểm tra CLI, lint và chạy kiểm thử trên Windows,
Linux, macOS với Python 3.13. Xem kết quả từng commit trong tab **Actions**.
Kiểm thử dùng dữ liệu/máy chủ giả lập; kết nối website thật, CAPTCHA và dữ liệu
nguồn có thể thay đổi nên không có cam kết số dòng cố định hay thời gian hoàn tất.

Source chính: `run.py` (launcher), `dnrrvp/spiders/` (crawler), `storage.py`/
`operations.py` (checkpoint/audit/export), `excel.py` (16 cột Excel), `portal/`
(luồng tùy chọn). Không commit `data/`, `reports/`, `.venv/`, cookie hoặc token;
những đường dẫn runtime này đã được `.gitignore` loại khỏi Git.

Tài liệu chuyên sâu: [cài môi trường](docs/setup.md),
[vận hành và phục hồi](docs/operations.md), [định dạng dữ liệu](docs/data-format.md).
Tham khảo cài OCR: [Tesseract](https://github.com/tesseract-ocr/tessdoc/blob/main/Installation.md).
