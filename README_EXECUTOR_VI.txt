KV804 MCP EXECUTOR v0.2.0 — 09/11/2026

KẾT QUẢ CỦA BẢN NÀY
MCP đã nối tới broker và worker cài/in KV804. Khác bản MCP v0.1.0 chỉ capture + prepare, bản này có thể tạo job thực thi thật ở chế độ windows_local. Dùng một kết nối MCP với 3 tool được tự khám phá:
- start_printer_installation
- get_printer_installation_status
- update_printer_installation
Không cần tạo từng webhook hoặc khai báo lại schema body/assignment.

PHẠM VI CỤ THỂ
Đây là gói lab dành cho máy Windows 11 x64 đang cắm KV804 qua USB, queue KV804 / driver KV804 / USB001 và fingerprint USB đã có trong profile lab cũ. Tác vụ thực thi trên máy chạy launcher, không tự đi qua UltraViewer. Chưa tích hợp ghép phiên Freshchat/KMS hoặc app Support Hub.
Thử nghiệm này chứng minh đường ElevenLabs MCP -> job -> Windows worker -> kết quả; chưa phải bản triển khai nhiều khách thật.

BỘ CÀI ĐÃ ĐƯỢC CHUẨN BỊ
Gói chứa payload driver English từ file KV804 8.205 người dùng đã tải lên trước đó. Hash của exe POS Printer Driver V8.204.exe và toàn bộ file x64 khớp profile lab cũ.
Không phải tải thêm bộ cài. Không dùng bộ cài tiếng Trung vì hash khác.
Nếu máy đã có đúng driver/queue và USB, worker xác minh rồi in thử. Nếu cả driver và queue chưa có, worker chạy trình cài native đã được nghiên cứu rồi xác minh lại.
Nếu cài đặt dang dở, sai USB, sai cổng hoặc thiếu quyền thì dừng/báo cần xử lý; không tự gỡ driver hoặc thay máy in mặc định ngoài quy trình.
Bản này dùng native driver helper đã nghiên cứu, không cần điều khiển giao diện KiotViet Hardware Manager cho mỗi tác vụ KV804.

CHẠY TRÊN MÁY LAB — MỘT LỆNH
1. Giải nén vào C:\KiotVietPrinterPoC. Thư mục cần chứa Start-Executor-MCP.ps1 là:
   C:\KiotVietPrinterPoC\kiotviet-printer-executor-mcp-v0.2.0
2. Cắm KV804 vào đúng máy lab, bật nguồn, có giấy. Mở PowerShell Run as Administrator.
3. Chạy:
cd 'C:\KiotVietPrinterPoC\kiotviet-printer-executor-mcp-v0.2.0'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File '.\Start-Executor-MCP.ps1' -StartTunnel

Máy cần có sẵn Python 3.12 x64 và C:\Cloudflared\cloudflared.exe. Launcher tự tạo môi trường Python, cài thư viện, chuẩn bị runtime riêng, mở trang cấp quyền, chạy broker + worker + MCP và mở tunnel ở cửa sổ mới. Backend/MCP cũ không cần chạy cạnh bản này. Nếu port 8790/8789 đang dùng thì đóng launcher cũ hoặc chọn -McpPort/-ApiPort khác.
Lúc khởi động KHÔNG cài hoặc in. Có giấy chỉ sau khi cấp quyền và agent gọi START.
Secret Token MCP đã được copy vào clipboard. Không gửi token hoặc config.json vào chat.
Thứ tự tiếp theo: nối ElevenLabs và dán token trước, sau đó mới cấp quyền/copy mã phiên tại console. Copy mã phiên sẽ thay nội dung clipboard.
Nếu đã copy đè token, mở PowerShell thứ hai và copy lại token (không in token ra màn hình):
$cfg = Get-Content -LiteralPath "$env:LOCALAPPDATA\KiotVietPrinterPoC\mcp-executor-020\windows_local\config.json" -Raw | ConvertFrom-Json
Set-Clipboard -Value ('Bearer ' + $cfg.mcp_token)

TRANG CẤP QUYỀN TẠI MÁY LAB
Trang mở ở http://127.0.0.1:8789/lab (nếu dùng port mặc định).
- Bấm Kiểm tra máy lab. ready=true mới cấp quyền được.
- Đọc phạm vi, tick đồng ý kiểm tra/cài/in thử, bấm Cấp quyền và lấy mã phiên.
- Copy mã ps_... để đưa vào cuộc chat agent LAB. Mã có thời hạn 30 phút; backend giữ ID hội thoại lab và key idempotency, LLM không tự tạo chúng.
- Nếu cần dừng, dùng Thu hồi quyền/yêu cầu dừng. Nếu tác vụ đang chạy bước quan trọng thì đợi trạng thái cuối; không hiểu cancel_requested là đã dừng.
- Có thể xác nhận kết quả giấy tại console hoặc qua lời khách trong agent lab.
Trang cấp quyền chỉ được mở trực tiếp tại localhost. Không expose port API/console 8789 qua tunnel.

NỐI ELEVENLABS
- Chỉ dùng agent LAB độc lập, chưa import workflow production.
- MCP integrations -> Add Custom MCP Server.
- Name: KiotViet KV804 Executor Lab
- URL: URL trycloudflare MỚI do launcher vừa mở + /mcp.
- Transport: Streamable HTTP.
- Secret Token / Authorization value: toàn bộ Bearer ... từ clipboard.
- Add Integration: phải thấy đúng 3 tool ở trên, rồi gắn server vào agent lab.
- Dùng PROMPT_EXECUTOR_LAB.txt. Không gắn các tool capture/prepare cũ vào lab này.
- Nếu UI có approval policy, chọn theo cấu hình lab đã duyệt; quyền MCP không thay cho đồng ý tại máy và đồng ý cài/in.

Nhập thử sau khi đã cấp quyền trên máy:
Tôi đồng ý kiểm tra, cài KV804 USB và in một bản thử trên máy lab. Mã phiên vừa cấp là ps_<dán đúng mã từ trang lab>.

Kỳ vọng:
START -> QUEUED -> worker kiểm tra/cài nếu thiếu -> PRINTING -> WAITING_PRINT_CONFIRMATION.
Agent hỏi giấy có ra đúng từ KV804 và đọc được không. Chỉ khi chủ máy xác nhận rõ, agent mới gửi PRINT_OK.
windows_local + COMPLETED + physical_print_verified=true là kết quả LAB có báo cáo giấy từ chủ máy; không phải bằng chứng phiên UltraViewer hay triển khai khách thật.
Không ra giấy/bản in sai -> PRINT_FAILED -> NEED_HUMAN. Không tự tạo mã/job mới để in lại.
Sau START agent đọc status một lần. Nếu job chưa xong, chờ vài giây rồi nhắn "kiểm tra tiến độ" để agent đọc lại. Bản này chưa tự đẩy tin nhắn chủ động vào Freshchat.

KIỂM TRA KẾT NỐI KHÔNG CÀI/IN
Mở PowerShell thứ hai ở cùng thư mục:
.\.venv-executor\Scripts\python.exe -X utf8 -m scripts.check_executor_connection
Kết quả cần có MCP_EXECUTOR_CONNECTED, danh sách đúng 3 tool, actions_dispatched=false.
Có thể kiểm tra URL public bằng --url 'https://URL-MOI.trycloudflare.com/mcp'. Token đọc từ file runtime trên máy, không đưa lên dòng lệnh.

CHỈ KIỂM TRA ĐIỀU KIỆN WINDOWS
powershell.exe -NoProfile -ExecutionPolicy Bypass -File '.\Start-Executor-MCP.ps1' -CheckOnly
Lệnh này không khởi động server, không cài/in. Trả JSON ready/reason_code.

LỖI CẦN ĐỌC ĐÚNG
PRINTER_NOT_BOUND: USB không khớp fingerprint/máy/cổng đã nghiên cứu. Không sửa hash để ép chạy; gửi JSON kiểm tra để đối chiếu đúng thiết bị.
PARTIAL_INSTALLATION: chỉ có driver hoặc queue, trạng thái cũ chưa rõ. Không tự gỡ hoặc cài đè.
DRIVER_PAYLOAD_MISSING: file driver không đủ hoặc hash khác profile; kiểm tra đã giải nén cả assets.
ADMIN_APPROVAL / WINDOWS_REQUIRED: cần Windows 11 x64 và quyền quản trị theo lab.
ACTIVE_SUPPORT_SESSION_EXISTS: đã có phiên được duyệt hoặc tác vụ chưa kết thúc; dùng mã cũ để đọc trạng thái/thu hồi.
SUPPORT_PERMISSION_REVOKED / SUPPORT_SESSION_EXPIRED: không còn quyền tạo/cập nhật tác vụ từ mã này.
WORKER_UNAVAILABLE: worker ngừng hoặc bị cách ly sau lỗi; không tự khởi động tác vụ khác.
401 MCP: dùng nhầm token MCP, thiếu Bearer hoặc tunnel trỏ tới server cũ.
421 MCP: tunnel thiếu --http-host-header 127.0.0.1:8790; dùng script đi kèm.

MÔ PHỎNG NẾU CHƯA CÓ MÁY IN
powershell.exe -NoProfile -ExecutionPolicy Bypass -File '.\Start-Executor-MCP.ps1' -Simulation -StartTunnel
Runtime và token của simulation khác windows_local. Dùng đúng token/mode khi kết nối. Simulation chạy đủ luồng nhưng physical_print_verified luôn false, kể cả khi xác nhận hoàn tất. Không dùng kết quả đó làm bằng chứng in thật.

KIỂM CHỨNG ĐÃ LÀM
- Hồi quy toàn bộ: 341 tests PASS, gồm 22 test mới của MCP execution.
- Test HTTP/MCP thật: local console grant -> START -> Runner.once -> WAITING_PRINT_CONFIRMATION -> CONFIRM -> COMPLETED simulation; không có tác vụ Windows vật lý trong môi trường kiểm thử.
- Chống gọi lặp đồng thời, hồi phục pointer sau crash, hết hạn/thu hồi, mã phiên khác, sai quyền/MCP token, Host/Origin, body limit, lỗi validation không echo dữ liệu đầu vào.
- Xác minh hash bộ cài và các file driver x64 đã đóng gói.
- Kiểm tra process khởi chạy simulation và khám phá MCP, startup không tạo job.
Chưa chạy launcher PowerShell trên Windows hiện tại của người dùng. Chưa xác nhận kết quả cài/in thật của v0.2.0. Chưa xác minh ElevenLabs MCP runtime, Freshchat/KMS conversation binding, Support Hub API hoặc remote nhiều khách.

SAU KHI LAB THỰC THI ĐẠT
Thu log START/status/cuối và evidence ở %LOCALAPPDATA%\KiotVietPrinterPoC\jobs\<job_id> để xác nhận chính worker đã chạy đúng. Sau đó mới nối session do Freshchat/KMS cấp và worker trên máy khách; không dùng mã phiên do LLM tự tạo.
Code các tool đã tách khỏi cơ chế grant để có thể thay grant từ localhost bằng kết quả ghép phiên của app khách trong giai đoạn sau.
