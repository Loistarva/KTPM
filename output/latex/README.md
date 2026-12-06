# Báo cáo KTPM bằng LaTeX

Tệp chính: `BAO_CAO_KTPM.tex`, mã hóa UTF-8. Bản PDF nằm tại
`../pdf/BAO_CAO_KTPM.pdf`.

Báo cáo có 5 chương: Ý tưởng; Pha 1; Pha 2; Đo đạc và so sánh hiệu năng;
Kết luận. Mục lục, trích dẫn, số bảng và số hình được LaTeX tạo tự động.
Sơ đồ/biểu đồ dùng TikZ và màu đen, trắng, xám. Bìa có khung kép và logo UET
`assets/uet-logo.png` do người dùng cung cấp; ảnh được giữ nguyên. Khi chuyển hoặc
tải lên Overleaf, giữ thư mục `assets` cạnh tệp `.tex`.

Ba thành viên đã điền: Nguyễn Duy Trường (24021650), Lê Tuấn Thành (24021660),
Vũ Nam Hải (24021420). Giảng viên và lớp chưa được cung cấp nên để trống trên bìa;
có thể sửa hai macro `GiangVien` và `LopHoc` ở đầu mã LaTeX.

## Biên dịch

Khuyến nghị dùng XeLaTeX. Trên Overleaf, tải bộ mã nguồn có cả `.tex` và thư mục
`assets`, chọn tệp `.tex` làm Main document và đặt Compiler là **XeLaTeX**,
rồi Recompile. Không chọn pdfLaTeX.

Nếu có XeLaTeX trong máy, chạy từ thư mục này 2–3 lần để cập nhật đủ mục lục và trích dẫn:

```powershell
xelatex -interaction=nonstopmode -halt-on-error -output-directory=../pdf BAO_CAO_KTPM.tex
```

Nếu có Tectonic, một lệnh sẽ tự chạy đủ các lượt cần thiết:

```powershell
tectonic --untrusted --outdir ../pdf BAO_CAO_KTPM.tex
```

Times New Roman được dùng khi máy có font; nếu thiếu, mã tự dùng TeX Gyre Termes.
Font mã nguồn dùng Consolas hoặc tệp Latin Modern Mono. Tectonic có thể cần mạng
ở lần chạy đầu để tải tài nguyên TeX. Nội dung báo cáo được biên dịch tại máy.

## Phạm vi nội dung

Số liệu lấy từ các hồ sơ đã dẫn trong tài liệu, bao gồm Google Docs nhóm ngày
27/11/2026 (đọc đủ mục 1–7 và 7 bảng của tab `t.0`). Không chạy lại benchmark trong
lần biên soạn này. Phần ý tưởng được tổng hợp từ chức năng và source hiện có.
Các kết quả khác ngày/khác môi trường và các đề xuất chưa triển khai được phân biệt
trong báo cáo.

Phần đối chiếu mã nguồn dùng baseline `ce88e58` và Pha 2 `fc48129`.
Repository đã có commit `d597d5d` bổ sung sửa SSE và hồ sơ đo; báo cáo này vẫn giữ
mốc đối chiếu đã ghi, không tự chuyển sang phân tích commit mới sau khi pull.
