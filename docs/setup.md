# Cài môi trường từ máy mới

Chọn phần tương ứng với hệ điều hành. Cài Python, Git và Tesseract một lần;
`run.py` tự tạo `.venv` và cài các thư viện Python của project. Máy cần Internet
để tải thư viện và truy cập website. Lệnh cài công cụ hệ thống có thể yêu cầu quyền
quản trị. Không chạy các lệnh dành cho hệ điều hành khác.

## Windows — PowerShell

Cần WinGet (App Installer của Microsoft). Nếu chưa có, cài App Installer qua
Microsoft Store trước khi chạy:

```powershell
winget install --exact --id Python.Python.3.13
winget install --exact --id Git.Git
winget install --exact --id UB-Mannheim.TesseractOCR
```

Đóng rồi mở lại PowerShell để nhận PATH mới. Nếu Tesseract chưa nằm trong PATH,
thêm thư mục cài mặc định cho phiên terminal hiện tại:

```powershell
$env:Path += ";C:\Program Files\Tesseract-OCR"
$env:PYTHONUTF8 = "1"
py -3.13 --version
git --version
tesseract --version
tesseract --list-langs
```

Danh sách ngôn ngữ phải có `eng`. Nếu cài ở vị trí khác, thay đường dẫn trên bằng
thư mục chứa `tesseract.exe`. Muốn áp dụng lâu dài, thêm thư mục này vào biến PATH
trong Environment Variables của Windows. Nếu WinGet không có gói Tesseract, dùng
[bộ cài UB Mannheim](https://github.com/UB-Mannheim/tesseract/wiki) được tài liệu
Tesseract giới thiệu; chọn dữ liệu ngôn ngữ English khi cài.

Tải source rồi chạy:

```powershell
git clone https://github.com/MinhTienNguyen05/gdt-dnrrvp.git
cd gdt-dnrrvp
py -3.13 run.py
```

Không cần activate môi trường hoặc đổi execution policy cho lệnh này.

## macOS — Terminal

Cần [Homebrew](https://brew.sh/). Nếu chưa có, cài theo hướng dẫn tại trang chủ
và thực hiện bước thêm Homebrew vào PATH mà trình cài hiển thị. Sau đó:

```bash
brew install python@3.13 git tesseract
python3.13 --version
git --version
tesseract --version
tesseract --list-langs
git clone https://github.com/MinhTienNguyen05/gdt-dnrrvp.git
cd gdt-dnrrvp
python3.13 run.py
```

Danh sách ngôn ngữ phải có `eng`. Nếu shell chưa tìm được Python 3.13, dùng
đường dẫn `$(brew --prefix python@3.13)/bin/python3.13` thay cho `python3.13`.

## Ubuntu / Debian — Terminal

Cài Git, Tesseract và dữ liệu English bằng apt. Dùng uv để cài Python 3.13 mà
không thay Python hệ thống (một số bản phân phối chưa có gói Python 3.13 mặc định):

```bash
sudo apt update
sudo apt install -y git curl ca-certificates tesseract-ocr tesseract-ocr-eng
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
uv python install 3.13
uv python find 3.13
git --version
tesseract --version
tesseract --list-langs
git clone https://github.com/MinhTienNguyen05/gdt-dnrrvp.git
cd gdt-dnrrvp
uv run --python 3.13 --no-project run.py
```

Nếu đã có Python 3.13 và module `venv`, có thể dùng `python3.13 run.py` trực tiếp
và bỏ qua uv. Nếu thiếu module `venv`, cài gói `python3.13-venv` từ kho cung cấp
Python 3.13 của hệ thống; `python3-venv` dành cho Python mặc định của bản phân phối.

## Cài thư viện thủ công hoặc phát triển code

Không cần phần này khi chỉ dùng `run.py`. Với macOS/Linux có Python 3.13:

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pip check
.venv/bin/python -m scrapy list
.venv/bin/python -m pytest -q -p no:cacheprovider
```

Windows:

```powershell
py -3.13 -m venv .venv
$env:PYTHONUTF8 = "1"
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pip check
.venv\Scripts\python.exe -m scrapy list
.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

`requirements.txt` chứa thư viện để chạy; `requirements-dev.txt` thêm công cụ
kiểm thử và kiểm tra code. Tesseract là chương trình riêng, không được pip cài.

## Chạy và xử lý CAPTCHA

Chạy lại lệnh launcher trên cùng thư mục để tiếp tục checkpoint; không xóa `data/`
hay `reports/` giữa các lượt. Khi hoàn tất, output Excel ở `data/dnrrvp.xlsx`.
OCR cần lệnh `tesseract` và ngôn ngữ `eng`; không cần bộ ngôn ngữ tiếng Việt vì
CAPTCHA là ký tự Latin/chữ số. Nhận dạng tự động vẫn có thể sai hoặc phải dừng chờ.

Để nhập tay, thêm `--captcha-mode manual` vào lệnh chạy, ví dụ:

```powershell
py -3.13 run.py --captcha-mode manual
```

Xem `reports/captcha-pending.json`, mở ảnh ở trường `image` và ghi mã vào file
`answer_file` được chỉ định. Không lấy CAPTCHA mới trong lúc nhập mã cho phiên cũ.
Hướng dẫn giải thích trạng thái và thử lại nằm ở [operations.md](operations.md).

## Tài liệu cài công cụ

- [Tesseract: Linux, macOS, Windows và PATH](https://github.com/tesseract-ocr/tessdoc/blob/main/Installation.md).
- [uv: cài đặt](https://docs.astral.sh/uv/getting-started/installation/) và [cài Python](https://docs.astral.sh/uv/guides/install-python/).
- [Python cho Windows](https://www.python.org/downloads/windows/) nếu không dùng WinGet.
