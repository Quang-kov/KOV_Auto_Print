# Tạo tool capture_remote_access trên ElevenLabs — v0.1.16

Hiện trạng đã xác nhận: UltraViewer ID/password chỉ ở transcript hoặc phân tích cuối cuộc chat, chưa có handler trích dữ liệu realtime. Bản này bổ sung **tool capture riêng** và endpoint backend. Bản cấu hình này chưa được lưu trong tài khoản ElevenLabs; trang tài khoản đang yêu cầu đăng nhập và chưa có public HTTPS origin của backend.

Mục tiêu bước đầu: agent ghi nhận thông tin truy cập ngay trong cuộc chat, backend trả mã phiên. **Capture không kết nối UltraViewer, không cài và không in.** Sáu tool điều phối cũ vẫn kiểm remote worker/profile/consent trước khi tạo job.

## Cấu hình tool đầu tiên

Trong agent lab của ElevenLabs, chọn **Add Tool → Webhook**. Điền:

| Trường | Giá trị |
|---|---|
| Name | `capture_remote_access` |
| Description | Record one temporary UltraViewer access session from the exact credentials supplied by this customer, only after explicit permission to connect. Do not connect, install or print. Never report capture as successful remote connection. |
| Method | `POST` |
| URL | `https://YOUR_REAL_BACKEND_ORIGIN/v1/remote-access/capture` |
| Response timeout | 20 giây |
| Authorization header | Loại Secret, chứa toàn bộ `Bearer <CAPTURE_TOKEN>` |
| Content-Type | `application/json` |

`YOUR_REAL_BACKEND_ORIGIN` phải là origin HTTPS có endpoint hoạt động, không phải URL ElevenLabs hoặc URL máy khách UltraViewer. ElevenLabs không gọi được `127.0.0.1` trên máy Windows của cậu. Nếu chưa có gateway HTTPS, đây là thông tin cần chuẩn bị trước khi lưu/test một tool hoạt động.

Body parameters:

| Name | Type | Value source | Description |
|---|---|---|---|
| `conversation_id` | String | **Dynamic variable: `system__conversation_id`** | ID ElevenLabs bất biến, không để LLM đoán hoặc khách truyền vào |
| `ultraviewer_id` | String | LLM Prompt | Exact customer-supplied UltraViewer ID in this conversation; 6–15 ASCII digits; preserve leading zeroes; remove only visual spaces between digit groups. Never guess or reuse another customer ID. |
| `ultraviewer_password` | String | LLM Prompt | Exact customer-supplied password for this session; preserve case/characters; never guess, generate or echo it. |
| `customer_consent` | Boolean | LLM Prompt | True only when the customer explicitly requests or permits accessing their computer through the provided UltraViewer session. False if absent or declined. Access consent does not authorize installation/test print. |

Cả bốn trường đều required. Không thêm ID/password làm dynamic variable lâu dài, không đưa chúng vào `update_state`, customer_issue hay contact_phone.

Response assignments:

| Dynamic variable | Response path | Type/default |
|---|---|---|
| `rpa_session_ref` | `remote_session_ref` | String, default empty |
| `support_conversation_id` | `conversation_id` | String, default empty |
| `rpa_access_captured` | `rpa_access_captured` | Boolean, default false |

Đối chiếu schema và kiểu Boolean thật trên dashboard. Payload ứng viên `capture_remote_access.candidate.json` chưa được API/dashboard ElevenLabs xác nhận. Không dùng chuỗi `"true"` thay Boolean.

## Endpoint đã được bổ sung

Backend v0.1.16 có `POST /v1/remote-access/capture`, chỉ nhận **capture token**. Token này không gọi được create job, worker claim, reset worker, prepare hoặc intake đầy đủ. Không dùng intake/agent/worker token thay capture token.

Backend kiểm kiểu/consent/định dạng, mã hóa credentials bằng Fernet với TTL. Replay đúng cùng conversation + ID/password trả cùng session/ref/expiry, không tạo phiên trùng. Password đổi, phiên hết hạn/đã dùng hoặc trộn với phiên middleware cũ bị chặn; không tự ghi đè credentials đang thuộc một case. Capture không gia hạn TTL khi replay.

Response minh họa chỉ dùng dữ liệu giả:

```json
{
  "remote_session_ref": "rs_SYNTHETIC_REFERENCE",
  "conversation_id": "conv_SYNTHETIC",
  "expires_at": 1800000000,
  "execution_mode": "simulation",
  "result_type": "remote_access_captured",
  "status": "CAPTURED",
  "rpa_access_captured": true
}
```

Một response CAPTURED trong simulation chỉ chứng minh hợp đồng tiếp nhận; không có phiên điều khiển thật. Agent chỉ nói đã ghi nhận thông tin, chưa nói đã vào máy/cài/in.

## Chuẩn bị backend để IT cấp HTTPS origin

Gói không chứa token thật, không tự triển khai gateway. Nếu đã có backend/gateway, triển khai code v0.1.16 vào môi trường lab và cấu hình role capture. Nếu cần chạy backend riêng trên Windows:

1. Giải nén vào thư mục dự án v0.1.16 có `requirements.txt` và `scripts`. Chuẩn bị Python 3.12/venv cùng `requirements.txt` cho backend. Dùng cửa sổ PowerShell đang đứng tại thư mục này.
2. Tạo cấu hình riêng, không thay cấu hình local printer lab đang chạy:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.init_config `
  --path "runtime\capture-lab\config.json"
.\.venv\Scripts\python.exe -X utf8 -m scripts.enable_capture_lab `
  --config "runtime\capture-lab\config.json"
.\.venv\Scripts\python.exe -X utf8 -m printer_support.server `
  --config "runtime\capture-lab\config.json" --port 8788
```

Nếu cấu hình đã tồn tại, bỏ qua init_config; exclusive-create bảo vệ encryption key/DB. `enable_capture_lab` giữ keys và DB, chỉ cấp token còn thiếu và bật capture; không bật `rpa_remote_enabled`. Nó từ chối thay config `windows_local`. Secret nằm ở `capture_token` trong file riêng của operator; không gửi token vào chat hoặc đóng gói.

3. IT cấp một gateway HTTPS đã xác thực trỏ endpoint capture tới broker. Chỉ publish tuyến cần thiết; không mở `/lab`, worker/reset/intake đầy đủ. Reverse proxy không log request body hoặc Authorization. Server PoC vẫn bind loopback.
4. Tạo Secret ElevenLabs chứa `Bearer <CAPTURE_TOKEN>`, lấy secret ID. Mật khẩu UltraViewer của khách không phải token xác thực API và không đặt vào Authorization.

## Render file để tạo tool

Lệnh này chỉ cần Python chuẩn, không ghi tài khoản ElevenLabs:

```powershell
py -3.12 -X utf8 -m scripts.build_capture_tool `
  --origin "https://YOUR_REAL_BACKEND_ORIGIN" `
  --secret-id "YOUR_CAPTURE_SECRET_ID" `
  --output "runtime\capture_remote_access.json"
```

Điền đúng URL/Secret rồi tạo tool theo bảng hoặc đối chiếu file được render. Có thể chuẩn bị Name/Description/Body trước, nhưng chưa có origin thì chưa thể test endpoint thật. Không dùng URL giả làm endpoint hoạt động.

## Test capture trước, nối cả RPA sau

Dùng một agent lab chỉ có tool capture và nội dung `PROMPT_CAPTURE_ONLY_LAB.txt`, chạy dữ liệu giả. Kết quả cần có:

- Tool trả CAPTURED và mã phiên, không echo ID/password.
- Gọi lại cùng dữ liệu trả cùng ref/expiry; backend vẫn có một session và **0 job**.
- Không đồng ý, thiếu password/ID hoặc Boolean dạng chuỗi phải bị chặn.
- Capture token không gọi được endpoint cài/in/worker.
- Agent không tuyên bố đã kết nối/cài/in và không chuyển người chỉ vì đang test capture.

Sau đó mới áp dụng vào **bản sao** workflow: `workflow.rpa-v0.1.16.candidate.json`, default biến và `BASE_PROMPT_RPA_EXCEPTION_V016.txt`. Tool capture chỉ được thêm vào RPA_PRINTER_INTAKE. Edge prepare yêu cầu captured=true + ref không trống, ngoài toàn bộ model/Windows/app/install-and-print consent đã có. Capture lỗi → nhánh fallback; không tự retry/ghi đè.

Full variant có **7 tool**, 44 node/125 edge. Giữ toàn bộ 97 edge nguồn. Bản v0.1.15 trong gói là lịch sử phương án dùng middleware; pilot direct-capture hiện tại dùng v0.1.16. Chưa sửa base prompt thật ngoài graph và chưa tạo tool IDs thật.

Bind bảy tool IDs sau khi đăng ký, dùng hai secret ID riêng:

```powershell
py -3.12 -X utf8 -m scripts.build_livechat_rpa_v016 `
  --origin "https://YOUR_REAL_BACKEND_ORIGIN" `
  --capture-secret-id "YOUR_CAPTURE_SECRET_ID" `
  --agent-secret-id "YOUR_AGENT_SECRET_ID" `
  --bindings "runtime\rpa-tool-bindings.json" `
  --output-dir "runtime\rpa-v016-bound"
```

`tool-bindings.example.json` có bảy tên để điền ID thật. Flag capture/server và pilot/remote mặc định false. Worker remote/profile/assets/UI hai máy vẫn cần nghiệm thu trước khi bật cài/in từ xa. Local lab thành công không thay bằng chứng remote.

## Dữ liệu trong log

Trong phương án direct webhook, ID/password là tham số tool do LLM trích từ hội thoại; chúng **có thể hiện trong transcript/tool logs của ElevenLabs**. Backend mã hóa và không echo chúng chỉ bảo vệ phía backend, không xóa log của nền tảng. Không cam kết secret__ tự che body do LLM tạo. Thử ban đầu bằng dữ liệu giả; quản lý quyền/retention của log theo môi trường pilot. Nếu cần giữ credentials ngoài LLM/tool arguments, chuyển sang intake middleware trước khi chuyển tin cho agent như phương án v0.1.15.

## Tài liệu chính thức đã đối chiếu 13/10/2026

- [Webhook tools](https://elevenlabs.io/docs/eleven-agents/customization/tools/webhook-tools)
- [System conversation ID và response assignments](https://elevenlabs.io/docs/eleven-agents/customization/personalization/dynamic-variables)
- [Post-call webhooks: sau phân tích](https://elevenlabs.io/docs/eleven-agents/workflows/post-call-webhooks)

Các kiểm thử trong gói là backend/HTTP/graph với dữ liệu giả. Chưa phải runtime ElevenLabs hoặc cài/in qua UltraViewer thật.
