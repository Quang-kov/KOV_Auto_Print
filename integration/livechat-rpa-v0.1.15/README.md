# Cài mới máy in USB từ livechat — workflow RPA v0.1.15

Bản này dựng nhánh pilot trên chính workflow đã gửi: **35 → 44 node; 97 → 124 edge**. Case đủ điều kiện vào RPA intake thay vì bị chuyển người chỉ vì khách muốn thao tác qua UltraViewer. Đây là cấu hình ứng viên để thử trên agent lab; chưa được import/chạy trong tài khoản ElevenLabs và chưa nghiệm thu điều khiển hai máy qua UltraViewer.

Phạm vi pilot: khách bán lẻ, cài mới máy in hóa đơn **KV804 / USB / Windows 11 x64**, môi trường remote được kiểm chứng. Máy in tem, model khác, sửa lỗi/reinstall và yêu cầu gặp nhân viên giữ nhánh chuyên viên. Profile remote trong gói vẫn bị vô hiệu hóa; các marker và selector thật chưa có.

## Vì sao log hiện tại chuyển người

RETAIL ghi mô tả chung về hỗ trợ từ xa rồi đặt `human_required=true`. Prompt và extractor của `human_required` đều có quy tắc remote thao tác trực tiếp phải chuyển người. Chỉ sửa edge sẽ không đủ: cần sửa cả quy tắc này và chỗ trích biến.

Payload `update_state` trong log không có UltraViewer ID, password hoặc session ref. Nếu hệ thống ngoài workflow đã trích ID/password, dùng đầu ra đó cho secure intake bên dưới; không cần bắt khách gửi lại. `update_state` chỉ đổi trạng thái hội thoại, không lưu phiên ở backend hoặc gọi bộ cài.

Khách đã xác nhận USB nhưng chưa nói model. “Máy tính” và câu Windows do agent tự nói chưa phải xác nhận Windows từ khách. Câu kế tiếp phù hợp: **“Dạ anh, máy in hóa đơn mình cần cài là model nào ạ?”**

`SAY_TRANSFER_DEFERRED_UNKNOWN` được chọn vì tín hiệu KMS `human_support_status` không xác định; không đủ dữ liệu để suy ra giờ trực. Log chỉ ghi `transfer_to_human Failed`, chưa có nội dung lỗi để kết luận nguyên nhân dispatch.

## Luồng mới

```mermaid
flowchart TD
    R["RETAIL: cài mới hóa đơn USB qua UltraViewer"] --> I["RPA intake: model, Windows, app, đồng ý"]
    I --> P["Backend: kiểm tra phiên và worker remote"]
    P -->|"READY"| J["Một job cài đặt và in thử"]
    P -->|"Không đủ điều kiện"| H["Nhánh chuyên viên hiện có"]
    J --> W["Theo dõi; chờ thao tác vật lý nếu cần"]
    W -->|"Giấy đúng; khách xác nhận"| S["Hỏi còn cần hỗ trợ không"]
    W -->|"Lỗi cuối hoặc khách yêu cầu người"| H
```

Worker kiểm tra app thực tế. Có app thì kiểm tra máy in; chưa có thì dùng bộ cài đã kiểm hash, chuyển sang máy khách và cài theo profile đã nghiệm thu. `app_installed_hint` chỉ là câu trả lời của khách. Tự động có thể làm cửa sổ xuất hiện; không cam kết bộ cài chạy hoàn toàn ẩn. Bật nguồn/cắm USB và UAC có thể vẫn cần khách thao tác.

## Biến và nguồn sự thật

| Biến / dữ liệu | Ai ghi | Ý nghĩa |
|---|---|---|
| `support_conversation_id` | Middleware lúc mở phiên | ID ca hỗ trợ bất biến, cùng ID dùng khi secure intake |
| `rpa_pilot_enabled` | Cấu hình triển khai đáng tin cậy | Boolean, mặc định false; khách không bật được |
| `rpa_candidate` | update_state tại WELCOME/TECHNICAL/RETAIL | Phân loại intent đủ điều kiện vào intake, chưa cho phép cài |
| `human_required` | State owner | False cho intake đủ điều kiện; yêu cầu gặp người thực sự vẫn được ưu tiên |
| `customer_issue`, `latest_active_issue` | State owner | Giữ mục tiêu cài mới hóa đơn/USB, không rút thành “hỗ trợ từ xa” |
| `rpa_printer_model`, `rpa_connection_type`, `rpa_platform` | RPA intake | KV804 / USB / WINDOWS đã được xác nhận; không đoán |
| `rpa_windows_version` | RPA intake | WINDOWS_11_X64 cho pilot; OTHER/UNKNOWN chưa được chạy |
| `rpa_app_installed_hint`, `rpa_app_answered` | RPA intake | YES/NO/UNKNOWN; chấp nhận “không biết” một lần |
| `rpa_customer_consent` | RPA intake | Đồng ý tự động kiểm tra/cài và một bản in thử |
| ID/password UltraViewer | Secure intake backend | Mã hóa, TTL, không đưa vào tool/prompt/state mới |
| `rpa_remote_ready`, `rpa_readiness` | Response prepare | Quyết định khả năng chạy remote của backend |
| `rpa_session_ref`, `rpa_request_key` | Response prepare | Phiên đúng cuộc chat và khóa chống tạo job trùng |
| `rpa_job_id`, `rpa_job_status` | Response job tools | Job duy nhất được theo dõi |
| `rpa_execution_mode`, `rpa_execution_scope` | Backend | Bắt buộc windows_remote / ultraviewer_remote |
| `rpa_physical_print_verified` | Backend sau confirm-print | Không suy ra từ HTTP 200, queue hay thông báo bộ cài |

## Bridge bắt buộc: đầu ra ID/password → secure session

Middleware của livechat dùng ID ca đã được tạo lúc mở phiên. Khi nhận đầu ra trích thông tin truy cập hiện có và yêu cầu cho phép kết nối từ khách:

1. Xác thực sự kiện từ kênh chat, gắn đúng cuộc chat, chống xử lý lại cùng message/event. Không log raw credentials.
2. Gọi `/v1/sessions` bằng **intake token**, sau xác nhận cho phép truy cập từ xa. Truyền `conversation_id`, `ultraviewer_id`, `ultraviewer_password`, `customer_consent=true`. Đây là quyền truy cập; bước RPA intake còn hỏi riêng đồng ý tự động cài/in thử.
3. Chờ secure intake thành công rồi chuyển thông điệp cho agent. Có thể thay credential substring bằng “đã cung cấp thông tin UltraViewer qua kênh bảo mật”, giữ ý định cài và USB. Không dùng webhook sau cuộc chat để khởi chạy case đang diễn ra.
4. `prepare_printer_rpa` tìm **một** phiên còn hiệu lực theo `support_conversation_id` và trả ref qua tool assignment. Không phải cập nhật dynamic variable từ client giữa cuộc chat. Không có phiên → `SESSION_NOT_AVAILABLE`; nhiều phiên → `SESSION_AMBIGUOUS`. Không chọn đại phiên mới nhất.

Backend đã có endpoint secure intake và lookup. Connector/middleware cho kênh chat thực tế chưa có trong gói vì workflow upload không chứa mã tích hợp đó. Không được giả định agent tự ghi nhận credentials chỉ nhờ `update_state`.

Ví dụ body minh họa, chỉ dùng dữ liệu giả:

```json
{
  "conversation_id": "synthetic-support-case",
  "ultraviewer_id": "987654321",
  "ultraviewer_password": "SYNTHETIC_ONLY",
  "customer_consent": true
}
```

## Sáu webhook tool

| Tên | Endpoint | Vai trò |
|---|---|---|
| `prepare_printer_rpa` | POST /v1/rpa/prepare | Kiểm điều kiện; chưa kết nối/cài/in |
| `start_printer_support` | POST /v1/jobs | Tạo job với đúng ref/key từ prepare |
| `get_printer_support_status` | GET /v1/jobs/{job_id} | Theo dõi cùng job |
| `resume_printer_support` | POST /v1/jobs/{job_id}/resume | Chỉ sau khách xác nhận đúng thao tác đang chờ |
| `cancel_printer_support` | POST /v1/jobs/{job_id}/cancel | Yêu cầu dừng; đợi trạng thái cuối |
| `confirm_printer_test` | POST /v1/jobs/{job_id}/confirm-print | Ghi nhận có giấy đúng/readable từ khách |

Dùng webhook vì backend đã có HTTP API. Chưa cần thêm MCP server cho pilot này. Không gắn `/v1/sessions` hoặc endpoint worker làm LLM tool.

## Áp dụng vào agent thử nghiệm

Không ghi đè agent production ngay. Tạo bản sao agent/workflow hiện tại để thử.

1. Chuẩn bị HTTPS gateway có xác thực, trỏ agent endpoint vào broker `windows_remote`. Giữ `/lab`, worker và intake trên tuyến riêng. API PoC mặc định chỉ listen loopback.
2. Tạo secret trên ElevenLabs có giá trị đầy đủ `Bearer <AGENT_TOKEN>`. Lấy **secret ID**, không đưa token thật vào file tool. Render sáu tool:

```powershell
py -3.12 -X utf8 -m scripts.bind_rpa_workflow `
  --origin "https://YOUR_HTTPS_GATEWAY" `
  --secret-id "YOUR_ELEVENLABS_SECRET_ID"
```

3. Tạo sáu webhook tool trên agent lab, đối chiếu schema/assignments trên dashboard. Điền ID thật vào bản sao `tool-bindings.example.json`, lưu `runtime\rpa-tool-bindings.json`, rồi bind workflow:

```powershell
py -3.12 -X utf8 -m scripts.bind_rpa_workflow `
  --origin "https://YOUR_HTTPS_GATEWAY" `
  --secret-id "YOUR_ELEVENLABS_SECRET_ID" `
  --bindings "runtime\rpa-tool-bindings.json"
```

Kết quả: `runtime\elevenlabs-rpa-bound\workflow.rpa-bound.json` và `elevenlabs-rpa-tools.json`. Lệnh chỉ tạo file; không gọi tài khoản hoặc tạo tool thật. Candidate chưa có ID thật sẽ không dispatch được.

Chạy lệnh render từ thư mục chứa README v0.1.15 và thư mục `scripts` sau giải nén. Hai lệnh render chỉ cần Python 3.12, không cần tạo thêm venv hay cài thư viện Windows.

4. Thêm nội dung `BASE_PROMPT_RPA_EXCEPTION_V015.txt` vào **base prompt**. File upload chỉ chứa graph, không có base prompt; bỏ bước này có thể làm blanket remote=Human ở base tiếp tục thắng. Nạp các default trong `dynamic-variable-defaults.json` bằng đúng kiểu; truyền `support_conversation_id` từ middleware khi mở phiên. Kiểm và áp dụng graph ứng viên trên dashboard; không cam kết import qua API tự động, đặc biệt với update_state.
5. Kiểm schema chấp nhận được trong ElevenLabs, rồi chạy test hội thoại ở `acceptance-cases.json`. Có 3 `edge_order` tham chiếu sai source sẵn trong export gốc; xem manifest. Bản này giữ chúng và toàn bộ 97 edge gốc để tránh sửa nhánh ngoài phạm vi. Đối chiếu graph editor/export của bản sao trước nghiệm thu.

## Khi nào được bật pilot

Broker yêu cầu: mode `windows_remote`, `rpa_remote_enabled=true`, `remote_profile` trỏ file profile thực đã nghiệm thu. Profile và asset phải có, mô tả đúng **KV804 / USB001 / Windows 11 x64**; worker báo cùng hash profile, môi trường Windows có UltraViewer/dependencies, heartbeat còn mới, không bị quarantine và chưa giữ job khác. Broker kiểm lại trước enqueue/claim, pin hash profile theo job.

Các flag `validated`, `remote_input_delivery_verified`, `installer_transfer_verified` là khai báo của người nghiệm thu, không phải bằng chứng tự sinh. Không đổi true chỉ để qua gate. Selector/marker phải được hiệu chỉnh và thử trên đúng hai máy, cùng bản UltraViewer, scale màn hình và hành vi UAC. Khách Windows 10 hoặc USB002 cần profile và điều kiện phạm vi mới; không dùng profile pilot hiện tại.

Nghiệm thu `check_printer` phải xác nhận driver/queue/port thật của Windows trên **máy khách**, rồi mới cho in. Trạng thái “Sẵn sàng” hoặc file `driver-state` của Hardware Manager có thể còn cache sau khi gỡ driver; chúng không đủ làm marker `device_bound`. Bản local đã dùng xác minh Windows, nhưng không thể gọi CIM/localhost trên máy worker để chứng minh máy khách có driver. Asset/profile remote phải giữ cố định trong suốt pilot.

Worker remote chạy riêng, dùng cùng profile với API:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m printer_support.server --config runtime\config.json
.\.venv\Scripts\python.exe -X utf8 -m printer_support.worker `
  --config runtime\worker.json --profile "C:\RPA\profiles\kv804-ultraviewer-validated.json"
```

Hai lệnh chạy ở hai cửa sổ. Không dùng `Start-KV804-Agent.ps1` để bật remote: launcher đó chạy lab local. Nếu API trên máy khác, dùng `--url` HTTPS của tuyến worker riêng và cung cấp cùng profile/assets cho broker.

Các lệnh server/worker dành cho môi trường remote đã chuẩn bị `.venv` cùng `requirements-windows.txt`, cấu hình ba role token và profile/assets thực; chúng không phải bước cần chạy ngay để review workflow.

Sau nghiệm thu remote và kiểm thử agent lab mới bật `rpa_pilot_enabled=true` cho nhóm pilot từ middleware. Hiện cả rollout flag hội thoại và server đều mặc định false.

## Theo dõi và xử lý lỗi

HTTP tool trả nhanh; job cài đặt chạy nền. Monitor đọc status một lần khi vào và tối đa một lần mỗi lượt khách mới, không spin. Middleware cần poll job, giữ ca chat mở và gửi tiến độ qua kênh nếu muốn thông báo chủ động lúc khách im lặng. `contextual_update` thêm ngữ cảnh nền, không phải phép ghi dynamic variables hay bảo đảm đánh thức agent.

Pilot giới hạn một job remote cho mỗi `support_conversation_id`. Replay giữ nguyên ref/key trả cùng job; một phiên mới trong cùng ca không được tự tạo job thứ hai. Ca hỗ trợ mới phải có ID ca mới do middleware cấp.

Đang cài mà khách xin nhân viên: yêu cầu cancel cùng job, đợi trạng thái cuối rồi chuyển. Nếu status HTTP lỗi khi job có thể còn chạy, monitor giữ ca và chờ kiểm lại ở lượt mới; middleware cảnh báo vận hành để đối soát. Không cấp cùng desktop cho người khác khi worker/job chưa được xác minh dừng. Lease hết hạn hoặc disconnect không xác nhận được thì giữ quarantine, operator kiểm desktop trước reset.

Thành công chỉ khi backend báo COMPLETED, đúng remote scope và khách xác nhận giấy. Nhánh mới quay về `SAY_POST_SUPPORT_CHECK`; luồng hoàn tất hiện tại vẫn sở hữu `support_completed` và `RESOLVED_BY_AI`.

## Những phần cần cung cấp cho bước tích hợp tiếp

**Ưu tiên một:** mã/cấu hình chỗ hiện đang nhận tin chat và trả ID/password, để nối trực tiếp secure intake bằng cùng conversation ID. Chỉ cần cấu trúc payload và handler đã bỏ credentials thật.

**Ưu tiên hai:** hai máy Windows để thử UV remote (worker + máy đóng vai khách có KV804 USB), phiên bản UltraViewer/môi trường và calibration UI đã che dữ liệu. Không cần gỡ/cài lại driver trên máy lab hiện tại chỉ để sửa workflow.

**Ưu tiên ba:** HTTPS origin và sáu tool ID của agent lab sau khi đăng ký tool. Không gửi API key, password hoặc role token thật vào cuộc chat.

## Đối chiếu tài liệu chính thức 10/10/2026

- [Workflows và tool nodes](https://elevenlabs.io/docs/eleven-agents/customization/agent-workflows)
- [Update state: chỉ đổi internal state; cấu hình dashboard](https://elevenlabs.io/docs/eleven-agents/customization/tools/system-tools/update-state)
- [Dynamic variables và response assignments](https://elevenlabs.io/docs/eleven-agents/customization/personalization/dynamic-variables)
- [Client-to-server contextual updates](https://elevenlabs.io/docs/eleven-agents/customization/events/client-to-server-events)

Các unit/HTTP/graph test trong gói chứng minh hợp đồng và gate bằng fixture. Chúng không chứng minh LLM phân loại đúng mọi câu nói, ElevenLabs chấp nhận schema ứng viên hoặc UltraViewer cài/in thành công thật.
