# Mở dashboard KG

Bấm đúp một trong hai file ở thư mục gốc project:

- **Mo-KG-Pha-1.cmd**: mở KG Pha 1 tại cổng **5181**, dùng mã nguồn baseline riêng.
- **Mo-KG-Pha-2.cmd**: mở KG Pha 2 tại cổng **5180**.

Dashboard chạy nền trên máy và tự mở trong trình duyệt mặc định. Bấm lại sẽ dùng tiến trình đang chạy, không tạo thêm bản sao. Sau khi khởi động lại máy, bấm lại file để chạy dashboard.

Cần có Node.js trong PATH và giữ nguyên thư mục `.ua`, gồm viewer, dữ liệu KG và nguồn Pha 1 đã chuẩn bị. Launcher không chạy backend đấu giá hoặc tạo lại KG. Khi lỗi, cửa sổ sẽ giữ thông báo để kiểm tra.

KG là các snapshot đã phân tích: Pha 1 tại `ce88e58` (448 nút), Pha 2 tại
`fc48129` (532 nút). Commit `d597d5d` bổ sung sửa SSE và hồ sơ đo ngày 27/11
chưa được quét lại vào KG Pha 2. Pull hoặc push source không tự cập nhật đồ thị.

URL kèm token của từng dashboard được lưu tại `.ua/dashboard-phase1.url` và `.ua/dashboard-phase2.url`. Log và PID của tiến trình do launcher khởi động nằm trong `.ua/launchers`.

Có thể chạy từ PowerShell khi cần:

```powershell
.\scripts\start-kg-dashboard.ps1 -Phase 1
.\scripts\start-kg-dashboard.ps1 -Phase 2
```
