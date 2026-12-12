# projectflow-workspace-manager · Bộ nhớ dự án

## Nguyên tắc chung cho ChatGPT, Claude và Codex

Một phiên mới có quyền truy cập phải có thể tiếp tục công việc mà không cần đọc chat cũ hay nhờ người dùng kể lại. Mọi phiên dùng chung một bản tổng quan dự án và mỗi task có một điểm tiếp tục riêng.

- **Đọc trước khi làm.** Đọc hướng dẫn repo và bản mới nhất của PROJECT_MEMORY.md trên remote. Xác định mục tiêu, mốc hiện tại, phần đã xong, việc song song, phụ thuộc và phạm vi từng owner. Đối chiếu Git, PR và registry trước khi ghi.
- **Kế thừa thiết kế.** Mỗi task dẫn tới bản thiết kế hoặc SPEC bằng đường dẫn, phiên bản và commit. Ghi rõ nháp, đã duyệt hoặc đã thay thế, lý do quyết định và câu hỏi còn mở. Lưu cả bản nháp đang làm dở. Tiếp tục đúng bản và phạm vi đã duyệt. Khi đổi hướng, liên kết hai phiên bản và giữ lý do.
- **Bàn giao ngay tại từng mốc.** Cập nhật tổng quan và checkpoint theo ID task khi có kết luận, thay đổi hoặc chuyển phiên. Ghi mục tiêu, tiêu chí hoàn tất, owner, nhánh/worktree, SHA, nơi lưu WIP mà phiên sau truy cập được, kết quả đã kiểm chứng, phần chưa thử và hành động kế tiếp cụ thể. Nếu WIP chỉ còn trên máy cũ, đánh dấu chưa bàn giao đủ. Không sao chép dữ liệu nhạy cảm lên repo công khai.
- **Kiểm tra khả năng tiếp tục.** Từ hồ sơ chung, phiên mới phải chỉ ra được dự án đang ở đâu, ai đang làm phần nào, thiết kế nào còn hiệu lực, bằng chứng gần nhất là gì và bước nào có thể làm ngay mà không trùng việc. Đọc được checkpoint không tự chuyển quyền sở hữu task.

## Điểm tiếp tục · 2026-12-12

Nhánh main khi khởi tạo hồ sơ ở [1a1a03da415019dbab7ca2d4b93830cd3d34cb99](https://github.com/hungtranbkit/projectflow-workspace-manager/commit/1a1a03da415019dbab7ca2d4b93830cd3d34cb99).

Commit gần nhất được ghi nhận

> Merge pull request #149 from hungtranbkit/docs/home-unicode-audit-20261206

### PR mở được tìm thấy (danh sách có thể thiếu)

- [#153](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/153) Agentic Factory DEV: New Project Task — real project dispatch, P0–P2 local slice (DEV-only)
- [#152](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/152) docs(context): record Home Repo merges (#146, #149), bundle 1.1.0
- [#151](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/151) Agentic Factory DEV: daily use — tailnet sign-in, persistent units, real Claude/Codex lane (DEV-only)
- [#150](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/150) PF→TMCP wiring re-stack on #148 + #144, with the /pf/mcp client (flags OFF)
- [#148](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/148) feat(supervisor): stable per-process lease holder + heartbeat renewal (owner FIX_REQUIRED #138, OFF, stacked on #143)
- [#147](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/147) feat(supervisor): opt-in Active Supervisor — evidence-backed, deduped task alerts (flag OFF)
- [#145](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/145) fix(d1): owner guards for pf-fence-v2 timed fences (stacked on #143, OFF)
- [#144](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/144) feat(bridge): pf-fence-v2 client: timed fence, renew, typed expiry (#172 F3/F4, OFF, stacked on #141)
- [#143](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/143) feat(d1): not_after high-water + takeover grace for pf-fence-v2 (#172 F3, opt-in, stacked on #140)
- [#141](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/141) fix(bridge): adopt in-flight dispatches on lease takeover, same key/request, no resend (stacked on #138)
- [#140](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/140) feat(leases): D1 monotonic orchestration_leases.fence_generation (flag OFF, unwired; #137 §5.1)
- [#138](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/138) feat(bridge): PF→Terminal MCP dispatch ledger slice 1 (flag OFF, unwired, fail-closed without #154)
- [#137](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/137) docs(audit): ProjectFlow + Terminal MCP orchestration upgrade audit, 12 criteria (dt_130b)
- [#136](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/136) docs(pr-backlog): live open-PR inventory tracker + audit batch 01
- [#135](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/135) feat(memory): flag-gated Memory Dashboard (dev)
- [#132](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/132) feat(local-ci): opt-in offline Wokwi virtual QA gate for mesflow-esp32-kiosk
- [#130](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/130) feat(shell): Native Shell session mode beside Codex/Claude + fail-closed privileged-op gate (both off by default)
- [#123](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/123) feat: add guarded ProjectFlow QM Agent link
- [#120](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/120) B18: enforce proposal schema length bounds
- [#119](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/119) Draft fleet task provenance spec and receipt views
- [#116](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/116) docs: add ProjectFlow master delivery tracker
- [#113](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/113) [B09] Add isolated nested cgroup qualification before full suite
- [#108](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/108) CI candidate: AUTONOMY_FIRST docs + runtime adapter (#105/#106)
- [#107](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/107) test: scope teardown to owned Docker test resources
- [#102](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/102) fix(architecture): reject unsuccessful Archify finalize exits
- [#101](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/101) fix(release): bind hosted approval attribution to the authenticated actor
- [#99](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/99) Command Center B07: integrate private Architecture Center and semantic zoom
- [#98](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/98) P0: effective disk capacity gate and local allocation protection (#86)
- [#88](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/88) Task 83: code delivery from hp-linux
- [#87](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/87) Task 83: code delivery from dell-linux
- [#85](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/85) Task 83: code delivery from hp-linux
- [#84](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/84) feat(fleet): wire trusted dispatch, scoped admin bootstrap and HP Git delivery
- [#82](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/82) docs: fast-anything performance pilot and installation evidence
- [#74](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/74) P0 #73: opt-in visual QA with truthful NovaRetail React evidence
- [#71](https://github.com/hungtranbkit/projectflow-workspace-manager/pull/71) feat(view): display sanitized Dell AI Usage quotas in CrommaCode

Kiểm tra [PR hiện tại](https://github.com/hungtranbkit/projectflow-workspace-manager/pulls) và [issues](https://github.com/hungtranbkit/projectflow-workspace-manager/issues), đối chiếu HEAD, owner, task registry, checkpoint và thay đổi chưa commit trước khi nhận việc. PR mở chưa chứng minh task đang chạy. Chưa kiểm kê lịch sử task đã xóa.

## Quy ước bàn giao

Đọc AGENTS.md, hồ sơ này và tài liệu liên quan khi bắt đầu. Cập nhật điểm tiếp tục sau mỗi phân tích hoặc thay đổi và trước khi bàn giao. Ghi mục tiêu, ID task, người phụ trách, trạng thái, bằng chứng, điều còn vướng và hành động kế tiếp. Phân biệt đã kiểm thử, đã merge và đã triển khai.

Nối thêm vào lịch sử theo ngày. Tóm tắt phát hiện, căn cứ, quyết định, lý do, SHA/PR và kết quả kiểm tra. Với task hủy, xóa hoặc thay thế, giữ ID, lý do và liên kết kế nhiệm nếu có. Sửa sai bằng bản ghi mới. Không ghi bí mật, dữ liệu cá nhân hoặc thông tin nội bộ vào tài liệu công khai. Khi thiếu quyền ghi, báo rõ phần chưa đồng bộ.

## Lịch sử

- 2026-12-12 · Kiểm tra đường dẫn bàn giao. AGENTS.md trên nhánh mặc định của mesflow trỏ tới ../AGENTS.md. Cả mesflow, mesflow-workspace và projectflow-workspace-manager đều thiếu tham chiếu PROJECT_MEMORY.md trong AGENTS.md và thiếu CLAUDE.md cùng hồ sơ ở gốc nhánh mặc định. Bước tiếp theo là nối hướng dẫn mặc định với hồ sơ remote và thử một phiên mới đối chiếu task, owner, worktree và checkpoint.

- 2026-12-12 · Chốt yêu cầu chuyển phiên giữa các agent, kế thừa thiết kế dở dang và dùng chung tổng quan dự án. Cần kiểm chứng bằng phiên mới không có lịch sử chat.

- 2026-12-12 · Khởi tạo hồ sơ Git để tiếp tục công việc qua nhiều cuộc trò chuyện. Nguồn ban đầu gồm commit và mẫu PR mở trên GitHub. Cần đối chiếu tiến độ ngoài Git trước khi giao lại việc.

- 2026-12-12 · Quy trình lưu bàn giao đề xuất. Ghi trực tiếp qua GitHub khi đã có đủ bằng chứng. Dùng Terminal MCP khi cần xác minh trạng thái local. Đọc lại bản mới nhất trước khi ghi, kiểm tra SHA và xác minh sau commit. Lưu sau mỗi mốc quan trọng để giảm mất dữ liệu khi phiên bị ngắt. Chưa thiết lập đồng bộ nền.

- 2026-12-12 · Yêu cầu phối hợp nhiều phiên và worktree. Mỗi phiên cần thấy việc đang làm và phần có thể tiếp tục an toàn. Thiết kế dưới đây chưa được triển khai.

## Phối hợp nhiều phiên và worktree

Mọi phiên đọc cùng hồ sơ trên nhánh docs/project-memory-v1 từ remote. Bản trong worktree có thể cũ. Git lưu lịch sử và bảng tổng hợp. Đối chiếu quyền nhận việc ở registry của dự án, không suy ra quyền ghi từ bảng này.

| Task | Owner / phiên | Worktree / nhánh / SHA | Phạm vi ghi | Trạng thái / cập nhật | Bước tiếp / bằng chứng |
| --- | --- | --- | --- | --- | --- |
| Điều phối đa phiên | Chưa xác minh | Chưa đối chiếu | Đề xuất tài liệu | Thiết kế 2026-12-12 | Kiểm tra registry và cơ chế nhận việc hiện có |

1. Đọc trạng thái remote, kiểm tra task, owner, worktree, PR và phạm vi thay đổi kể cả module, migration hoặc API dùng chung. Chưa kiểm kê không có nghĩa là đang trống.
2. Dùng cơ chế nhận việc nguyên tử của hệ thống nếu có. Kiểm tra cả task khác ID nhưng trùng phạm vi. Nếu chưa xác minh quyền ghi, tiếp tục phần độc lập hoặc chỉ đọc. Không tự lấy lại việc chỉ vì phiên im lặng.
3. Khi thay đổi cập nhật đúng dòng task và nối sự kiện có ID vào lịch sử. Nếu SHA cũ, đọc lại, giữ cập nhật của phiên khác, đối chiếu trạng thái rồi thử lại. Xác minh sau ghi.
4. Khi bàn giao ghi checkpoint, thay đổi chưa commit, kiểm thử, bước tiếp và xác nhận chuyển hoặc giải phóng quyền theo registry. Giữ dấu vết việc hủy, xóa hoặc thay thế. Với repo công khai chỉ dùng định danh và bằng chứng an toàn để công bố.
