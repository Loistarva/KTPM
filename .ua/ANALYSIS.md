# Knowledge Graph KTPM — Pha 2

KG mô tả hệ thống đấu giá Pha 2 từ source hiện tại: React/REST/SSE, Nginx cân bằng tải hai API, worker batch có lease và outbox relay, cùng PostgreSQL. API và worker dùng chung code/JAR; đồ thị không khẳng định hệ thống đã chuyển thành microservices hoặc các tiến trình đang chạy.

- Commit tham chiếu: `fc481294dc4d8047504bdfad0ff54f64662c6cf6`.
- Thời điểm tạo: 2026-12-04T05:14:40.141Z.
- Ngôn ngữ nội dung: tiếng Việt.
- Bao phủ inventory: **154/154 tệp**; **532 nút**, **1593 quan hệ**, **10 tầng**, **14 bước hướng dẫn**.
- Bản Pha 1 giữ nguyên tại [snapshots/phase-1/knowledge-graph.json](snapshots/phase-1/knowledge-graph.json), commit `ce88e58`.
- Bản Pha 2 tại [knowledge-graph.json](knowledge-graph.json) và [snapshots/phase-2/knowledge-graph.json](snapshots/phase-2/knowledge-graph.json).

## Phạm vi và phương pháp đọc

Danh mục bên dưới liệt kê toàn bộ tệp được đưa vào phân tích và số dòng do bundled scanner ghi nhận. Structural extraction dùng script của skill understand; phân tích ngữ nghĩa dựa trên cấu trúc, nội dung nguồn và các phần cần đọc bổ sung. Đây là bản đồ code, không phải cam kết đã audit thủ công từng dòng của mọi tệp. Tệp CSS, notebook và báo cáo JSON lớn được đọc theo cấu trúc/phần liên quan; tài nguyên WebP được ghi nhận vai trò tài nguyên.

Loại khỏi phạm vi: thư viện cài sẵn, build/target/dist, dữ liệu .local, .idea, .ua và thư mục KG cũ, log, cùng DE_XUAT_CAI_TIEN_HE_THONG.md vì chứa đề xuất chưa triển khai. Các thay đổi đang staged của người dùng được giữ nguyên.

Parser không tạo cấu trúc cho 18 tệp sau; chúng vẫn có node ngữ nghĩa trong KG, không bị mất khỏi inventory:

- `.dockerignore`
- `frontend/.dockerignore`
- `frontend/index.html`
- `scripts/demo.ps1`
- `scripts/export-kaggle.ps1`
- `scripts/export-source.ps1`
- `scripts/start-portable.ps1`
- `scripts/test.ps1`
- `.gitattributes`
- `backend/.mvn/wrapper/maven-wrapper.properties`
- `backend/mvnw`
- `backend/mvnw.cmd`
- `backend/pom.xml`
- `frontend/.prettierignore`
- `frontend/nginx.conf.template`
- `frontend/public/images/auction-editorial.webp`
- `frontend/src/styles.css`
- `notebooks/KTPM_CPU_Benchmark.ipynb`

Đọc báo cáo kiểm chứng trong source không đồng nghĩa chạy lại các test. Số liệu Kaggle Pha 1 là dữ liệu lịch sử; lần tạo KG này không chạy benchmark, test nghiệp vụ hay Docker và không khẳng định mức tăng hiệu năng Pha 2.

## Phân loại tệp

| Loại | Số tệp |
|---|---:|
| infra | 5 |
| config | 14 |
| code | 112 |
| docs | 13 |
| script | 6 |
| data | 2 |
| markup | 2 |

## Các tầng kiến trúc

- **Giao diện React và dữ liệu phía trình duyệt**: SPA React gồm route, màn hình đấu giá/quản trị, dữ liệu tài khoản, HTTP client và tiền thập phân chính xác, bổ sung EventSource để làm mới cache REST và polling dự phòng khi mất realtime.
- **Tầng REST API và đầu vào SSE**: Controller auth, admin, auction và bidding nhận JSON qua DTO có validation và chuyển cho dịch vụ ứng dụng, cùng định dạng lỗi/OpenAPI và GET /api/events công khai mở luồng SSE.
- **Dịch vụ ứng dụng**: Điều phối đăng nhập, tài khoản, tạo phiên, đặt giá CAS, mở/chốt phiên và tính lại kết quả khi quản trị xóa dữ liệu qua các cổng Store, token, mật khẩu và UnitOfWork độc lập với Spring/JPA.
- **Miền nghiệp vụ và hợp đồng lõi**: Mô hình User/Auction/Bid, luật giá và hạn chót, các cổng lưu trữ/bảo trì, quan sát cạnh tranh cùng hợp đồng lỗi, phân trang và giao dịch tạo lõi nghiệp vụ không phụ thuộc framework.
- **Dữ liệu PostgreSQL và adapter JPA/JDBC**: Entity, repository, Store adapter và giao dịch Spring cùng migrations V1/V2 bảo vệ dữ liệu users/auctions/bids, reservation có điều kiện, metadata lease và outbox trong PostgreSQL dùng chung.
- **Khởi động, bảo mật, worker và realtime**: Spring ghép dịch vụ, JWT/BCrypt và metrics trong cùng codebase, còn profile api chạy admission/LISTEN/SSE và profile worker chạy hàng công việc vòng đời cùng relay outbox bằng các tiến trình độc lập dùng chung PostgreSQL.
- **Kiểm thử hành vi và kiến trúc**: JUnit với PostgreSQL thật kiểm tra luật, cạnh tranh, rollback, lease/fencing và outbox, kết hợp Vitest/Playwright kiểm tra giao diện/realtime cùng kiểm thử harness và cấu hình chạy kiểm thử.
- **Đo tải và so sánh Pha 1/Pha 2**: Harness Python, ma trận workload, notebook Kaggle và dữ liệu baseline điều phối phát tải, đo/audit CPU/RAM/latency và so sánh các lượt chạy cùng protocol mà giữ rõ nguồn kết quả Pha 1.
- **Hạ tầng triển khai và cấu hình**: Docker Compose tổ chức PostgreSQL, hai API, worker và frontend/Nginx từ cùng image backend theo profile, cùng cấu hình pool/timeout/giới hạn tải, cân bằng hai API và công cụ Maven/Vite/TypeScript để build và chạy dự án.
- **Tài liệu kiến trúc, nghiệp vụ và vận hành**: README và tài liệu API/backend/frontend/database, hướng dẫn chạy, thiết kế UX và báo cáo kiểm chứng/baseline mô tả Pha 2 cùng phạm vi đã đo và giới hạn so sánh hiệu năng.

## Thống kê nút

| Loại | Số nút |
|---|---:|
| file | 114 |
| class | 84 |
| function | 286 |
| config | 21 |
| service | 8 |
| table | 6 |
| document | 13 |

## Thống kê quan hệ

| Loại | Số quan hệ |
|---|---:|
| contains | 655 |
| exports | 344 |
| imports | 155 |
| calls | 121 |
| depends_on | 75 |
| implements | 8 |
| configures | 52 |
| inherits | 10 |
| tested_by | 54 |
| deploys | 7 |
| migrates | 6 |
| defines_schema | 3 |
| related | 8 |
| documents | 92 |
| triggers | 1 |
| routes | 2 |

## Kiểm chứng đồ thị và giới hạn

- Orphan node: file:scripts/export-source.ps1
- Orphan node: config:frontend/.prettierignore
- Kiểm tra tất cả endpoint của cạnh, độ bao phủ inventory, gán tầng và tham chiếu trong tour.
- Kiểm tra các thành phần mới AuctionJobQueue, AuctionEventHub, OutboxRelay, PostgresEventListener, RequestAdmissionFilter, migration V2 và frontend realtime đều có trong KG.
- Parser Java có thể gom overload cùng tên thành một nút; xem lineRange và source khi cần phân biệt chữ ký. Nested DTO/record có thể được mô tả trong nút lớp chứa.
- Cạnh imports phản ánh resolver đóng gói; một số phụ thuộc wildcard Java được bổ sung bằng cạnh semantic bám source.

## Danh mục nguồn đã đưa vào phân tích

| Tệp | Loại | Số dòng inventory |
|---|---|---:|
| `.dockerignore` | infra | 16 |
| `.env.example` | config | 15 |
| `.gitattributes` | code | 5 |
| `Dockerfile` | infra | 13 |
| `README.md` | docs | 239 |
| `backend/.mvn/wrapper/maven-wrapper.properties` | config | 3 |
| `backend/mvnw` | code | 295 |
| `backend/mvnw.cmd` | script | 189 |
| `backend/pom.xml` | config | 140 |
| `backend/src/main/java/com/ktpm/KtpmApplication.java` | code | 13 |
| `backend/src/main/java/com/ktpm/admin/api/AdminController.java` | code | 48 |
| `backend/src/main/java/com/ktpm/admin/application/AdminService.java` | code | 71 |
| `backend/src/main/java/com/ktpm/auction/api/AuctionController.java` | code | 51 |
| `backend/src/main/java/com/ktpm/auction/api/AuctionDtos.java` | code | 36 |
| `backend/src/main/java/com/ktpm/auction/application/AuctionLifecycleService.java` | code | 47 |
| `backend/src/main/java/com/ktpm/auction/application/AuctionModels.java` | code | 57 |
| `backend/src/main/java/com/ktpm/auction/application/AuctionService.java` | code | 80 |
| `backend/src/main/java/com/ktpm/auction/domain/Auction.java` | code | 38 |
| `backend/src/main/java/com/ktpm/auction/domain/AuctionRules.java` | code | 37 |
| `backend/src/main/java/com/ktpm/auction/domain/AuctionStore.java` | code | 31 |
| `backend/src/main/java/com/ktpm/auction/domain/MaintenanceGate.java` | code | 7 |
| `backend/src/main/java/com/ktpm/auction/infrastructure/AuctionEntity.java` | code | 52 |
| `backend/src/main/java/com/ktpm/auction/infrastructure/AuctionJobQueue.java` | code | 55 |
| `backend/src/main/java/com/ktpm/auction/infrastructure/AuctionRepository.java` | code | 16 |
| `backend/src/main/java/com/ktpm/auction/infrastructure/AuctionScheduler.java` | code | 105 |
| `backend/src/main/java/com/ktpm/auction/infrastructure/JpaAuctionStore.java` | code | 122 |
| `backend/src/main/java/com/ktpm/auction/infrastructure/MaintenanceLock.java` | code | 24 |
| `backend/src/main/java/com/ktpm/auth/api/AuthController.java` | code | 42 |
| `backend/src/main/java/com/ktpm/auth/api/AuthDtos.java` | code | 24 |
| `backend/src/main/java/com/ktpm/auth/application/AuthModels.java` | code | 11 |
| `backend/src/main/java/com/ktpm/auth/application/AuthService.java` | code | 56 |
| `backend/src/main/java/com/ktpm/auth/application/AuthTokens.java` | code | 9 |
| `backend/src/main/java/com/ktpm/auth/application/Passwords.java` | code | 7 |
| `backend/src/main/java/com/ktpm/auth/infrastructure/BcryptPasswords.java` | code | 20 |
| `backend/src/main/java/com/ktpm/auth/infrastructure/CurrentUser.java` | code | 14 |
| `backend/src/main/java/com/ktpm/auth/infrastructure/CustomUserDetailsService.java` | code | 27 |
| `backend/src/main/java/com/ktpm/auth/infrastructure/JwtAuthenticationFilter.java` | code | 59 |
| `backend/src/main/java/com/ktpm/auth/infrastructure/JwtService.java` | code | 54 |
| `backend/src/main/java/com/ktpm/auth/infrastructure/SecurityConfig.java` | code | 107 |
| `backend/src/main/java/com/ktpm/bidding/api/BiddingController.java` | code | 37 |
| `backend/src/main/java/com/ktpm/bidding/api/BiddingDtos.java` | code | 12 |
| `backend/src/main/java/com/ktpm/bidding/application/BiddingModels.java` | code | 22 |
| `backend/src/main/java/com/ktpm/bidding/application/BiddingService.java` | code | 85 |
| `backend/src/main/java/com/ktpm/bidding/domain/Bid.java` | code | 19 |
| `backend/src/main/java/com/ktpm/bidding/domain/BidStore.java` | code | 28 |
| `backend/src/main/java/com/ktpm/bidding/infrastructure/BidEntity.java` | code | 25 |
| `backend/src/main/java/com/ktpm/bidding/infrastructure/BidRepository.java` | code | 30 |
| `backend/src/main/java/com/ktpm/bidding/infrastructure/JpaBidStore.java` | code | 62 |
| `backend/src/main/java/com/ktpm/common/ApiExceptionHandler.java` | code | 105 |
| `backend/src/main/java/com/ktpm/common/BaseModel.java` | code | 13 |
| `backend/src/main/java/com/ktpm/common/BusinessException.java` | code | 47 |
| `backend/src/main/java/com/ktpm/common/ContentionObserver.java` | code | 6 |
| `backend/src/main/java/com/ktpm/common/DevelopmentSeed.java` | code | 39 |
| `backend/src/main/java/com/ktpm/common/OpenApiConfig.java` | code | 80 |
| `backend/src/main/java/com/ktpm/common/Pages.java` | code | 25 |
| `backend/src/main/java/com/ktpm/common/UnitOfWork.java` | code | 19 |
| `backend/src/main/java/com/ktpm/common/infrastructure/ApplicationConfiguration.java` | code | 54 |
| `backend/src/main/java/com/ktpm/common/infrastructure/BaseEntity.java` | code | 32 |
| `backend/src/main/java/com/ktpm/common/infrastructure/BidContentionMetrics.java` | code | 16 |
| `backend/src/main/java/com/ktpm/common/infrastructure/JpaMapping.java` | code | 25 |
| `backend/src/main/java/com/ktpm/common/infrastructure/JpaPages.java` | code | 23 |
| `backend/src/main/java/com/ktpm/common/infrastructure/PostgresMetrics.java` | code | 56 |
| `backend/src/main/java/com/ktpm/common/infrastructure/RequestAdmissionFilter.java` | code | 64 |
| `backend/src/main/java/com/ktpm/common/infrastructure/SpringUnitOfWork.java` | code | 37 |
| `backend/src/main/java/com/ktpm/realtime/api/RealtimeController.java` | code | 22 |
| `backend/src/main/java/com/ktpm/realtime/infrastructure/AuctionEventHub.java` | code | 109 |
| `backend/src/main/java/com/ktpm/realtime/infrastructure/OutboxRelay.java` | code | 85 |
| `backend/src/main/java/com/ktpm/realtime/infrastructure/PostgresEventListener.java` | code | 78 |
| `backend/src/main/java/com/ktpm/user/application/UserDtos.java` | code | 14 |
| `backend/src/main/java/com/ktpm/user/application/UserService.java` | code | 27 |
| `backend/src/main/java/com/ktpm/user/domain/User.java` | code | 20 |
| `backend/src/main/java/com/ktpm/user/domain/UserStore.java` | code | 24 |
| `backend/src/main/java/com/ktpm/user/infrastructure/JpaUserStore.java` | code | 58 |
| `backend/src/main/java/com/ktpm/user/infrastructure/UserEntity.java` | code | 28 |
| `backend/src/main/java/com/ktpm/user/infrastructure/UserRepository.java` | code | 21 |
| `backend/src/main/resources/application-api.yml` | config | 6 |
| `backend/src/main/resources/application-dev.yml` | config | 5 |
| `backend/src/main/resources/application-worker.yml` | config | 10 |
| `backend/src/main/resources/application.yml` | config | 80 |
| `backend/src/main/resources/db/migration/V1__create_schema.sql` | data | 33 |
| `backend/src/main/resources/db/migration/V2__phase_two.sql` | data | 44 |
| `backend/src/test/java/com/ktpm/ApiIntegrationTest.java` | code | 295 |
| `backend/src/test/java/com/ktpm/ArchitectureBoundaryTest.java` | code | 50 |
| `backend/src/test/java/com/ktpm/ConcurrencyIntegrationTest.java` | code | 179 |
| `backend/src/test/java/com/ktpm/DatabaseTest.java` | code | 56 |
| `backend/src/test/java/com/ktpm/DomainRulesTest.java` | code | 84 |
| `backend/src/test/java/com/ktpm/LocalDemo.java` | code | 47 |
| `backend/src/test/java/com/ktpm/PhaseTwoIntegrationTest.java` | code | 246 |
| `backend/src/test/java/com/ktpm/RealtimeDeliveryTest.java` | code | 30 |
| `backend/src/test/java/com/ktpm/RequestAdmissionTest.java` | code | 62 |
| `backend/src/test/java/com/ktpm/TestSupport.java` | code | 77 |
| `docker-compose.yml` | infra | 87 |
| `docs/API.md` | docs | 94 |
| `docs/CAI_DAT_VA_CHAY.md` | docs | 65 |
| `docs/DATABASE.md` | docs | 130 |
| `docs/KAGGLE_CPU.md` | docs | 140 |
| `docs/KIEN_TRUC.md` | docs | 34 |
| `docs/KIEN_TRUC_BACKEND.md` | docs | 71 |
| `docs/KIEN_TRUC_FRONTEND.md` | docs | 86 |
| `docs/NGHIEP_VU.md` | docs | 65 |
| `docs/PHA_2.md` | docs | 101 |
| `docs/UI_DESIGN.md` | docs | 49 |
| `frontend/.dockerignore` | infra | 7 |
| `frontend/.env.example` | config | 3 |
| `frontend/.prettierignore` | code | 5 |
| `frontend/.prettierrc.json` | config | 3 |
| `frontend/Dockerfile` | infra | 16 |
| `frontend/e2e/full.spec.ts` | code | 438 |
| `frontend/e2e/ux.spec.ts` | code | 68 |
| `frontend/index.html` | markup | 2 |
| `frontend/nginx.conf.template` | code | 57 |
| `frontend/package.json` | config | 40 |
| `frontend/playwright.config.ts` | code | 27 |
| `frontend/public/images/auction-editorial.webp` | code | 601 |
| `frontend/src/App.tsx` | code | 70 |
| `frontend/src/components.tsx` | code | 631 |
| `frontend/src/context.tsx` | code | 138 |
| `frontend/src/lib/api.ts` | code | 88 |
| `frontend/src/lib/money.ts` | code | 43 |
| `frontend/src/lib/queries.ts` | code | 37 |
| `frontend/src/lib/realtime.tsx` | code | 98 |
| `frontend/src/main.tsx` | code | 35 |
| `frontend/src/pages/ActivityPage.tsx` | code | 74 |
| `frontend/src/pages/AdminPages.tsx` | code | 219 |
| `frontend/src/pages/AuctionPage.tsx` | code | 408 |
| `frontend/src/pages/AuthPages.tsx` | code | 195 |
| `frontend/src/pages/ExplorePage.tsx` | code | 368 |
| `frontend/src/pages/SellingPages.tsx` | code | 259 |
| `frontend/src/styles.css` | markup | 3729 |
| `frontend/src/types.ts` | code | 47 |
| `frontend/tests/api.test.ts` | code | 112 |
| `frontend/tests/auth.test.tsx` | code | 164 |
| `frontend/tests/money.test.ts` | code | 59 |
| `frontend/tests/realtime.test.tsx` | code | 97 |
| `frontend/tests/ux.test.tsx` | code | 290 |
| `frontend/tsconfig.json` | config | 17 |
| `frontend/vite.config.ts` | code | 14 |
| `frontend/vitest.config.ts` | code | 10 |
| `notebooks/KTPM_CPU_Benchmark.ipynb` | code | 343 |
| `reports/kaggle-p1-60e076a7/BAO_CAO_PHA1.md` | docs | 153 |
| `reports/kaggle-p1-60e076a7/summary.json` | config | 5074 |
| `reports/kaggle-p1-60e076a7/validation.json` | config | 22 |
| `reports/phase-two/VALIDATION.md` | docs | 33 |
| `scripts/benchmark.py` | code | 94 |
| `scripts/benchmark_config.json` | config | 25 |
| `scripts/benchmark_suite.py` | code | 535 |
| `scripts/compare_benchmarks.py` | code | 133 |
| `scripts/demo.ps1` | script | 39 |
| `scripts/export-kaggle.ps1` | script | 21 |
| `scripts/export-source.ps1` | script | 34 |
| `scripts/start-portable.ps1` | script | 8 |
| `scripts/test.ps1` | script | 8 |
| `scripts/test_benchmark.py` | code | 41 |
| `scripts/test_benchmark_suite.py` | code | 188 |

## Kiểm tra dashboard

Đã mở dashboard và xác nhận 10 tầng, 14 bước hướng dẫn, tìm AuctionJobQueue và chuyển tới bước worker. Tab Tệp hiển thị 154 tệp. Ảnh xem trước: dashboard-phase2.png.

Viewer hiển thị cảnh báo 22 tệp working tree chưa commit (IDE, đầu ra build và đề xuất bị loại); checksum toàn bộ 154 tệp trong phạm vi vẫn khớp inventory. Viewer cũng yêu cầu domain-graph.json chưa được tạo và nhận 404; đây là KG miền nghiệp vụ riêng, không chặn KG mã nguồn Pha 2.

