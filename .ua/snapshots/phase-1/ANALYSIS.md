# Bản đồ kiến trúc KTPM

Đã phân tích toàn project bằng tiếng Việt: **130/130 tệp**, **448 nút**, **1169 quan hệ**, **10 tầng**, **13 bước hướng dẫn**.

Commit tham chiếu: `ce88e588b2b374e7ecd1bf3a179a6ed9bfa10eb8`. Thời điểm phân tích: 2026-10-16T04:20:46.925Z. Phân tích dựa trên mã nguồn trong working tree.

## Hệ thống làm gì?

KTPM là hệ thống đấu giá Pha 1: đăng ký/đăng nhập, tạo phiên, đặt giá thủ công, xem lịch sử và quản trị. Backend chạy một ứng dụng Spring Boot với các module auth, user, auction, bidding, admin và common. Frontend là SPA React/TypeScript; PostgreSQL lưu ba bảng users, auctions và bids. Bộ benchmark REST được dùng chung để đánh giá Pha 1/Pha 2.

```mermaid
flowchart LR
    UI[React / Router / Context] --> Query[TanStack Query / API client]
    Query -->|REST / JWT| API[Controller]
    API --> App[Application service]
    App --> Domain[Domain / Rules / Store / UnitOfWork]
    Infra[JPA adapter / Spring transaction] -. triển khai interface .-> Domain
    Infra --> DB[(PostgreSQL)]
    Scheduler[Scheduler] --> App
```

Domain/application phụ thuộc các interface Store và UnitOfWork. ApplicationConfiguration liên kết chúng với adapter JPA và SpringUnitOfWork lúc chạy; domain không import JPA. Scheduler thuộc module auction, còn JWT/security thuộc auth.

## Luồng quan trọng

1. **Đặt giá:** controller lấy người dùng hiện tại → BiddingService mở transaction ghi → lấy maintenance lock dùng chung và khóa hàng phiên → AuctionRules kiểm tra trạng thái, thời gian, chủ phiên và giá tối thiểu → đổi bid cũ thành OUTBID, lưu bid mới và cập nhật phiên. Unique index giới hạn một bid WINNING trên mỗi phiên.
2. **Vòng đời:** AuctionScheduler tìm các phiên đến hạn; AuctionLifecycleService xử lý mỗi phiên trong transaction. Phiên đi từ SCHEDULED sang ACTIVE rồi ENDED nếu có bid hoặc FAILED nếu không có bid. Bid vẫn kiểm tra deadline trực tiếp dù scheduler chưa cập nhật trạng thái.
3. **Xác thực:** BCrypt xác minh mật khẩu; JWT/filter kiểm tra token và tài khoản. tokenVersion hỗ trợ vô hiệu token cũ sau logout.
4. **Frontend:** App định nghĩa route; context quản lý phiên đăng nhập/thông báo; query hooks gọi API client và invalidate cache sau thao tác. Dữ liệu cập nhật khi tải trang, đổi query hoặc làm mới/thao tác. lossless-json và decimal.js giữ độ chính xác ID/số tiền.
5. **Admin:** thao tác xóa và tính lại kết quả phối hợp transaction, maintenance lock độc quyền và ràng buộc FK.
6. **Benchmark:** tạo fixture qua REST, warmup, phát tải closed-loop, đo CPU/RSS và audit dữ liệu sau tải. Báo cáo Kaggle hiện có là baseline P1; chưa chứng minh mức cải tiến P2.

## Các tầng

| Tầng | Vai trò | Nút |
| --- | --- | --- |
| Giao diện React và dữ liệu phía trình duyệt | SPA React gồm route, màn hình đấu giá/quản trị, guard, context tài khoản/thông báo, HTTP client JWT, TanStack Query và xử lý tiền chính xác. | 16 |
| Tầng REST API | Controller của auth, admin, auction và bidding tiếp nhận JSON qua DTO có validation, chuyển cho dịch vụ ứng dụng và chuẩn hóa phản hồi/lỗi cùng hợp đồng OpenAPI. | 9 |
| Dịch vụ ứng dụng | Điều phối đăng nhập, tài khoản, phiên đấu giá, đặt giá, vòng đời và xóa quản trị qua các cổng Store, token, mật khẩu và UnitOfWork, độc lập với Spring/JPA. | 12 |
| Miền nghiệp vụ và hợp đồng lõi | Mô hình User/Auction/Bid, luật giá và thời gian, interface lưu trữ/khóa cùng hợp đồng lỗi, phân trang và giao dịch tạo lõi nghiệp vụ không phụ thuộc framework. | 12 |
| Dữ liệu PostgreSQL và adapter JPA | Entity, repository, Store adapter, chuyển đổi model, phân trang và transaction Spring cùng migration users/auctions/bids bảo đảm lưu trữ, khóa và toàn vẹn dữ liệu. | 18 |
| Khởi động, bảo mật và tác vụ nền | Spring Boot ghép các dịch vụ bằng constructor, triển khai JWT/BCrypt và chuỗi Security, chạy scheduler vòng đời cùng seed/launcher dành cho phát triển. | 11 |
| Kiểm thử hành vi và kiến trúc | JUnit với PostgreSQL thật, kiểm thử đồng thời/ranh giới nghiệp vụ, Vitest, Playwright và kiểm thử harness xác minh hành vi hệ thống cùng tính đúng của phép đo. | 15 |
| Đo tải và so sánh Pha 1/Pha 2 | Harness Python, ma trận workload, notebook Kaggle và dữ liệu kết quả điều phối phát tải, lấy mẫu CPU/RAM/latency, audit và so sánh các trial có cùng protocol. | 8 |
| Hạ tầng triển khai và cấu hình | Docker Compose tổ chức PostgreSQL/backend/frontend với stage build Maven/Node và runtime JRE/Nginx; cấu hình môi trường, Maven/Vite/TypeScript và script đóng gói hỗ trợ chạy dự án. | 29 |
| Tài liệu kiến trúc, nghiệp vụ và vận hành | README, tài liệu backend/frontend/API/database, hướng dẫn chạy, đặc tả nghiệp vụ và báo cáo baseline Kaggle giải thích hệ thống cùng giới hạn kết quả đánh giá. | 10 |

## Lộ trình đọc code

1. **Bức tranh toàn hệ thống:** Bắt đầu từ README để hiểu hệ thống đấu giá Pha 1: tài khoản USER/ADMIN, tạo phiên, đặt giá thủ công và quản trị dữ liệu. Sơ đồ kiến trúc nối trình duyệt React với REST API Spring Boot và PostgreSQL, đồng thời phân biệt vai trò của API, application, domain và infrastructure. Đây là bản đồ để theo dõi một thao tác đặt giá xuyên suốt các bước sau.

2. **Khởi động và triển khai:** Từ bản đồ tổng thể, xem Compose ghép PostgreSQL, backend và frontend Nginx với healthcheck và volume dữ liệu bền vững. KtpmApplication khởi động Spring Boot, còn main.tsx dựng React cùng router và các provider. Nginx phục vụ tài nguyên SPA và chuyển đường dẫn /api/ sang backend, tạo đường đi thực tế cho thao tác trong trình duyệt.

3. **Ngôn ngữ miền đấu giá:** Sau khi biết các tiến trình chạy ở đâu, đọc các model User, Auction và Bid để nắm tài khoản, phiên và lượt đặt giá. AuctionRules tập trung luật giá, thời gian và quyền tham gia, giúp các bước điều phối phía sau dùng chung một nguồn quy tắc. Các model miền tách khỏi entity ORM để nghiệp vụ không bị ràng buộc vào cách lưu trữ.

4. **Schema và dữ liệu bền vững:** Ba model vừa học được lưu vào các bảng users, auctions và bids do migration Flyway tạo ra. Khóa ngoại, ràng buộc trạng thái/số tiền và chỉ mục đưa một phần tính toàn vẹn xuống PostgreSQL; các entity JPA ánh xạ dữ liệu này vào tầng hạ tầng. Cấu hình dùng Flyway quản lý schema và Hibernate kiểm tra sự khớp nhau khi ứng dụng khởi động.

5. **Đảo chiều phụ thuộc:** Để nối nghiệp vụ với database vừa xem, application gọi các interface Store và UnitOfWork thay vì gọi trực tiếp Spring Data. JpaAuctionStore triển khai cổng lưu trữ, SpringUnitOfWork hiện thực giao dịch bằng TransactionTemplate, còn ApplicationConfiguration ghép các thành phần qua constructor. Cách tổ chức này giữ lõi nghiệp vụ độc lập framework và làm rõ nơi bắt đầu/kết thúc giao dịch.

6. **Danh tính và quyền truy cập:** Với các cổng và transaction đã rõ, lần theo đăng ký, đăng nhập và đăng xuất qua AuthService. JwtService phát hành token ký HMAC, còn filter kiểm tra token, tài khoản và tokenVersion trước khi đưa principal vào SecurityContext. Đăng xuất thay tokenVersion để thu hồi token đã cấp; SecurityConfig phân biệt API công khai, yêu cầu đăng nhập và quyền ADMIN.

7. **Biên REST và validation:** Sau lớp bảo mật, controller nhận thao tác tạo/xem phiên và đặt giá rồi chuyển cho dịch vụ ứng dụng. DTO kiểm tra dữ liệu HTTP, trong khi ApiExceptionHandler chuẩn hóa lỗi nghiệp vụ, validation và lỗi đồng thời thành JSON. Tài liệu API giúp đối chiếu endpoint, quyền và dạng phản hồi trước khi đi sâu vào một request đặt giá.

8. **Đặt giá trong giao dịch:** Theo request từ controller xuống BiddingService để thấy việc kiểm tra luật, lưu bid và cập nhật người dẫn đầu được điều phối cùng nhau. Repository dùng khóa bi quan trên hàng phiên để các lượt đặt giá cạnh tranh xử lý nhất quán; UnitOfWork giữ các thay đổi liên quan trong cùng ranh giới giao dịch. JpaBidStore phụ trách lưu/truy vấn lịch sử, còn MaintenanceGate phối hợp ghi thông thường với các thao tác dọn dữ liệu.

9. **Vòng đời và quản trị:** Sau luồng đặt giá, xem scheduler tìm phiên đến hạn rồi giao AuctionLifecycleService mở hoặc kết thúc phiên. Có bid thì chốt kết quả; phiên hết hạn không có bid chuyển sang FAILED. AdminService xóa tài khoản/phiên và tính lại người dẫn đầu hoặc kết quả bị ảnh hưởng; advisory transaction lock PostgreSQL phối hợp các thao tác này với luồng ghi thông thường.

10. **Trải nghiệm React và cache:** Quay lại trình duyệt để xem App ánh xạ route tới các màn hình vừa học ở backend. Context giữ tài khoản/thông báo, Guard bảo vệ điều hướng, còn AuctionPage kết hợp dữ liệu phiên, lịch sử và biểu mẫu bid. Hook query/mutation làm mới cache sau thao tác; dữ liệu được cập nhật qua thao tác, invalidation và nút làm mới, không có kênh realtime.

11. **Giữ chính xác tiền và ID:** Từ biểu mẫu đặt giá, đọc hợp đồng Money/ID và HTTP client để hiểu vì sao JSON có thể giữ số lớn dưới dạng chuỗi. lossless-json tránh làm tròn trước khi Decimal tính toán mức bid tối thiểu và định dạng tiền; kiểm thử bao phủ phạm vi NUMERIC(19,2), ID lớn và múi giờ Việt Nam. Đây là phần nối tính chính xác của PostgreSQL với dữ liệu hiển thị trong trình duyệt.

12. **Chứng minh hành vi và ranh giới:** Sau khi nối được giao diện với transaction, dùng bộ kiểm thử để đối chiếu hành vi mong đợi ở nhiều mức. DomainRulesTest kiểm tra luật thuần Java, integration test kiểm tra HTTP/rollback và các tình huống đặt giá hoặc xóa đồng thời trên PostgreSQL. ArchitectureBoundaryTest giữ application/domain độc lập framework, còn Playwright kiểm tra hành trình người dùng xuyên suốt trình duyệt và API.

13. **Đo tải có kiểm chứng:** Khi đã hiểu tính đúng của hệ thống, đọc harness benchmark để thấy quy trình tạo fixture, warmup, phát tải, lấy mẫu tài nguyên và audit kết quả. Notebook Kaggle dùng database mới mỗi trial và cùng runner/config để P1/P2 có thể so sánh; workload và số lần lặp được cố định trong cấu hình. Comparator chỉ tính mức cải thiện khi ma trận, môi trường, protocol và dữ liệu audit đáp ứng điều kiện, giúp tránh kết luận hiệu năng từ một phép đo không tương đương.

## Phạm vi và thống kê

Giữ mã nguồn, tài liệu, cấu hình, kiểm thử và báo cáo. Bỏ thư mục sinh tự động như target, node_modules, .idea và dữ liệu .ua. Quy tắc nằm trong [.understandignore](.understandignore).

| Nhóm tệp | Số lượng |
| --- | --- |
| infra | 5 |
| config | 11 |
| code | 95 |
| docs | 10 |
| script | 6 |
| data | 1 |
| markup | 2 |

| Loại nút | Số lượng |
| --- | --- |
| file | 103 |
| function | 226 |
| class | 82 |
| service | 12 |
| table | 4 |
| document | 10 |
| config | 11 |

| Loại quan hệ | Số lượng |
| --- | --- |
| contains | 334 |
| exports | 249 |
| imports | 132 |
| calls | 192 |
| depends_on | 87 |
| tested_by | 42 |
| implements | 7 |
| inherits | 9 |
| configures | 40 |
| reads_from | 6 |
| deploys | 2 |
| migrates | 3 |
| related | 4 |
| defines_schema | 3 |
| documents | 55 |
| validates | 1 |
| triggers | 2 |
| routes | 1 |

## Kiểm tra và giới hạn

- Graph hợp lệ theo schema của plugin; đủ 130/130 đường dẫn và 132/132 import nội bộ. Mọi tham chiếu cạnh, tầng và tour đều tồn tại; không có nút trùng hoặc khoảng dòng vượt nguồn.
- Có 0 lỗi kiểm tra cấu trúc và 0 cảnh báo trong bước kiểm tra cuối. Các liên kết kiểm thử đã chuẩn hóa về chiều mã sản xuất → kiểm thử.
- Một số định dạng như PowerShell, HTML/CSS, Nginx, notebook và file công cụ không được parser cấu trúc hỗ trợ đầy đủ. Đã đọc trực tiếp để bổ sung; không bỏ tệp nào khỏi đồ thị. Quan hệ gọi hàm/semantic được suy ra từ phân tích tĩnh, không phải trace chạy thực tế.
- **Khác biệt tài liệu/code:** README nói người đang dẫn đầu không được đặt giá tiếp; backend hiện chưa có phép kiểm tra này trong AuctionRules.canBid/BiddingService.bid. Graph mô tả theo code hiện có.
- Đây là phân tích kiến trúc và xác thực artifact; không chạy lại bộ test ứng dụng hoặc benchmark và không chỉnh sửa mã nguồn ứng dụng.

Dữ liệu chính: [knowledge-graph.json](knowledge-graph.json). Fingerprint cho cập nhật sau: [fingerprints.json](fingerprints.json).

## Dashboard

Đã khởi chạy viewer cục bộ từ bản frontend đã build của plugin. Công cụ kiểm tra hiển thị tự động bị chính sách trình duyệt chặn; chưa xác minh giao diện render. Có thể khởi động lại bằng .ua/start-dashboard.ps1.

