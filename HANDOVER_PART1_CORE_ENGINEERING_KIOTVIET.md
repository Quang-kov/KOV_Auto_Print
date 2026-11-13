# TÀI LIỆU BÀN GIAO KỸ THUẬT: HỆ THỐNG HỖ TRỢ THIẾT BỊ TỰ ĐỘNG KIOTVIET (PART 1)
**Dự án:** KiotViet Agentic Remote Hardware Support & MCP Integration  
**Phiên bản hoàn thành:** `kiotviet-printer-executor-mcp v0.2.0-full`  
**Ngày bàn giao:** 12/11/2026  
**Đơn vị thực hiện:** Antigravity (Engineering Core) ➔ **Đơn vị tiếp nhận:** Codex (ElevenLabs Workflow Integration)

---

## 1. TỔNG QUAN KIẾN TRÚC & ĐỘT PHÁ CÔNG NGHỆ

```
                                      [ KHÁCH HÀNG KIOTVIET ]
                                                 |
                       +-------------------------+-------------------------+
                       | Gọi điện hotline (3CX)                            | Nhắn tin Livechat (Freshchat)
                       v                                                   v
        +---------------------------------------------------------------------------------+
        |                    ELEVENLABS AGENT WORKFLOW (Part 2 - Codex)                   |
        |             Agent ID: agent_6801kw97q01hft6vpqa1t72vwk76                        |
        +---------------------------------------------------------------------------------+
                                                 |
                     Yêu cầu đọc mã PIN 6 số      | Gọi Tool MCP (Streamable HTTP Port 8790)
                                                 v
        +---------------------------------------------------------------------------------+
        |           KIOTVIET HARDWARE EXECUTOR MCP & ENGINE (Part 1 - Antigravity)        |
        |                  (Chạy Headless trên máy tính Windows khách hàng)               |
        +---------------------------------------------------------------------------------+
               |                   |                    |                    |
        +------+------+     +------+------+      +------+------+      +------+------+
        |   Máy in    |     | Két thu ngân|      |  Máy quét   |      | Chấm công   |
        | Bill, Nhãn, |     | (Xung RJ11  |      |   mã vạch   |      |  & Loa KV66 |
        | A4/A5, LAN  |     |  ESC/POS)   |      | (HID / IME) |      | (LAN / Wi-Fi|
        +-------------+     +-------------+      +-------------+      +-------------+
```

### Tại sao thay thế UltraViewer / Vercel `agent-desktop` bằng Headless Agentic MCP?
* **Hạn chế của `agent-desktop` trên Remote Desktop:** Công nghệ Screen Control (như `vercel-labs/agent-desktop`) chỉ đọc được Accessibility Tree (UIA/AX) trên máy thật. Khi điều khiển từ xa qua UltraViewer, màn hình máy khách chỉ là một luồng video/bitmap canvas đối với máy kỹ thuật viên; AI không thể click chính xác vào các dialog Win32/CIM ẩn.
* **Giải pháp đột phá Headless MCP:** Khách hàng chỉ cần tải công cụ 1-click nhẹ (~15MB), cấp mã **PIN 6 chữ số** (ví dụ `501975`). Executor chạy ngầm, giao tiếp trực tiếp qua PowerShell/CIM/Win32 Spooler API, tự động sửa lỗi và trả về kết quả cho Voice/Chat Agent trong vòng vài giây mà không cần UltraViewer chiếm quyền màn hình.

---

## 2. HỆ SINH THÁI THIẾT BỊ ĐÃ TÍCH HỢP (10 NHÓM THIẾT BỊ)

Toàn bộ các thiết bị chính thức của KiotViet đã được mô đun hóa và cấu hình chuẩn:

### A. Hệ thống máy in (Printers)
1. **Máy in Bill K80:**
   - Model: **KV804**, **KPOS ZY307**, **Xprinter XP-Q200**, **Epson TM-T82**.
   - Cấu hình: [`config/kv804-local-job-profile.json`](file:///S:/config/kv804-local-job-profile.json), [`config/kpos-zy307-local-job-profile.json`](file:///S:/config/kpos-zy307-local-job-profile.json), [`config/xprinter-q200-local-job-profile.json`](file:///S:/config/xprinter-q200-local-job-profile.json), [`config/epson-tmt82-receipt-profile.json`](file:///S:/config/epson-tmt82-receipt-profile.json).
   - Khả năng: Tự động map cổng USB linh hoạt (`USB001` - `USB009`), giải phóng Spooler kẹt lệnh (`CLEAR_SPOOLER`).
2. **Máy in Bill K58 (Khổ 58mm):**
   - Model: **POS-58 Series** ([`config/pos58-receipt-profile.json`](file:///S:/config/pos58-receipt-profile.json)). Khổ giấy 58mm cho quầy thanh toán nhỏ gọn.
3. **Máy in Bếp / Bar qua mạng LAN:**
   - Model: **KPOS ZY606 LAN** ([`config/kpos-zy606-lan-profile.json`](file:///S:/config/kpos-zy606-lan-profile.json)). Kết nối qua cổng Raw TCP 9100.
4. **Máy in Tem nhãn & Mã vạch (Label Barcode):**
   - Model: **Xprinter XP-365B**, **KPOS 365B**, **Godex G500**, **Bixolon SLP-TX400**.
   - Cấu hình: [`config/xprinter-365b-label-profile.json`](file:///S:/config/xprinter-365b-label-profile.json), [`config/godex-g500-label-profile.json`](file:///S:/config/godex-g500-label-profile.json), [`config/bixolon-tx400-label-profile.json`](file:///S:/config/bixolon-tx400-label-profile.json).
   - Khả năng: Hỗ trợ tập lệnh TSPL/EZPL, chẩn đoán lệch khổ giấy (tem 2 tem, 3 tem 35x22mm), hướng dẫn hiệu chuẩn cảm biến Gap Sensor.
5. **Máy in Văn phòng / Hóa đơn A4/A5:**
   - Model: **Canon LBP2900** (CAPT), **HP LaserJet** (PCL), **Brother HL-L2321D**.
   - Cấu hình: [`config/canon-lbp2900-a4-profile.json`](file:///S:/config/canon-lbp2900-a4-profile.json), [`config/hp-laserjet-a4-profile.json`](file:///S:/config/hp-laserjet-a4-profile.json), [`config/brother-hll2321d-a4-profile.json`](file:///S:/config/brother-hll2321d-a4-profile.json).

### B. Thiết bị ngoại vi bán hàng (POS Peripherals)
6. **Két thu ngân (Cash Drawer / Ngăn kéo đựng tiền):**
   - Module: [`printer_support/cash_drawer.py`](file:///S:/printer_support/cash_drawer.py).
   - Xung điện: ESC/POS `\x1b\x70\x00\x19\xfa` (Pin 2) và `\x1b\x70\x01\x19\xfa` (Pin 5) qua cổng RJ11 máy in bill.
   - MCP Action: `'DRAWER_KICK'` (test mở két), `'DRAWER_OK'`, `'DRAWER_FAILED'`.
   - Chẩn đoán: Khóa cơ 12 giờ vs khóa ngang, lỏng cáp RJ11, kẹt lò xo/tiền polymer.
7. **Máy quét mã vạch (Barcode Scanner):**
   - Module: [`printer_support/barcode_scanner.py`](file:///S:/printer_support/barcode_scanner.py).
   - Catalog: Honeywell Orbit 7120, Voyager 1450g/1470g, Youjie YJ5900, Zebra LS2208/DS2208, Datalogic QW2100, KPOS XL-6800.
   - Chẩn đoán: Xung đột bộ gõ tiếng Việt (Unikey/EVKey làm sai số `dd` -> `đ`), hướng dẫn quét mã cấu hình hậu tố Enter (CR Suffix), giải thích giới hạn máy 1D khi quét mã QR/màn hình điện thoại.
8. **Màn hình phụ hiển thị giá & QR (Customer Display):**
   - Module: [`printer_support/customer_display.py`](file:///S:/printer_support/customer_display.py).
   - VFD Pole Display 2 dòng: Cổng COM ảo (PL2303, CH340), Baud rate 9600, tự động bỏ dấu tiếng Việt tránh lỗi font.
   - LCD Extended Display: Kiểm tra chế độ đa màn hình Windows Extend (`Win + P`), cấu hình VietQR động.
9. **Máy chấm công vân tay (Time Attendance):**
   - Module: [`printer_support/time_attendance.py`](file:///S:/printer_support/time_attendance.py).
   - Dòng máy: Ronald Jack X628Plus, DG600, ZKTeco K40, KPOS.
   - Chẩn đoán: Kiểm tra tiến trình `KiotViet_Ketnoi.exe`, lệch Subnet IP mạng LAN giữa PC và máy chấm công, probe cổng TCP `4370`, kiểm tra Comm Key.
10. **Loa thông báo thanh toán QR động (Soundbox KV66):**
    - Module: [`printer_support/soundbox_kv66.py`](file:///S:/printer_support/soundbox_kv66.py).
    - Đặc tính: Màn hình LCD 3.5", loa 3W, kết nối Wi-Fi, phím `Repeat` mặt sau.
    - Chẩn đoán: Trình duyệt Google Chrome, cấp quyền Local Network Access, lệch mạng Wi-Fi, kiểm tra tài khoản ngân hàng liên kết webhook.

---

## 3. GIAO DIỆN MCP TOOLING DÀNH CHO CODEX / ELEVENLABS

Giao thức MCP Server hoạt động tại endpoint loopback:  
**URL:** `http://127.0.0.1:8790/mcp`  
**Authorization:** `Bearer mmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmmm` (MCP Secret Token)  
**Công cụ đăng ký:** Giữ nguyên cấu trúc tinh gọn 3 tools, mở rộng tham số an toàn:

### Tool 1: `start_printer_installation`
* **Mô tả:** Bắt đầu tiến trình kiểm tra/cài đặt thiết bị dựa trên mã phiên hỗ trợ (PIN 6 số hoặc session code).
* **Tham số:**
  ```json
  {
    "support_session_code": "501975",  // hoặc mã ps_...
    "customer_consent": true
  }
  ```
* **Phản hồi:** Trả về trạng thái `QUEUED` và thông tin job khởi tạo.

### Tool 2: `get_printer_installation_status`
* **Mô tả:** Đọc trạng thái tác vụ hiện tại của phiên hỗ trợ.
* **Tham số:**
  ```json
  {
    "support_session_code": "501975"
  }
  ```
* **Phản hồi:** Trả về trạng thái thực tế: `INSTALLING_DRIVER`, `WAITING_PRINT_CONFIRMATION`, `WAITING_CUSTOMER_ACTION`, `COMPLETED`, `NEED_HUMAN`, `FAILED`.

### Tool 3: `update_printer_installation`
* **Mô tả:** Cập nhật kết quả in mẫu, xác nhận hành động phần cứng hoặc kích mở két thu ngân.
* **Tham số:**
  ```json
  {
    "support_session_code": "501975",
    "action": "PRINT_OK", // ['PRINT_OK', 'PRINT_FAILED', 'USB_RECONNECTED', 'ADMIN_APPROVED', 'CANCEL', 'DRAWER_KICK', 'DRAWER_OK', 'DRAWER_FAILED']
    "customer_confirmed": true
  }
  ```
* **Các action đặc biệt:**
  - `'DRAWER_KICK'`: Kích mở két thu ngân thử nghiệm mà không tốn giấy in bill.
  - `'DRAWER_OK'`: Xác nhận két đã bung nảy tốt.
  - `'DRAWER_FAILED'`: Két không mở, kích hoạt hướng dẫn kiểm tra khóa cơ và cáp RJ11.

---

## 4. CHUẨN HÓA DỮ LIỆU KMS & THÔNG BÁO LIVECHAT TIẾNG VIỆT

Đã hoàn thiện module [`printer_support/kms_integration.py`](file:///S:/printer_support/kms_integration.py) tương thích hợp đồng đề xuất `contracts/KMS_RESULT_PROPOSAL.json`:

```json
{
  "schema_version": "PROPOSED_1",
  "job_id": "job_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
  "device_model": "KPOS ZY307",
  "rpa_outcome": "RESOLVED_PRINT_VERIFIED",
  "paper_confirmation": {
    "source": "CUSTOMER_VERBAL_AFFIRMATION",
    "confirmed": true
  },
  "livechat_message_vi": "Máy in hóa đơn KPOS ZY307 đã được thiết lập thành công. Giấy in mẫu đã xuất ra rõ nét.",
  "security_audit": {
    "zero_leakage_enforced": true,
    "no_remote_control_used": true
  }
}
```

---

## 5. HƯỚNG DẪN DÀNH CHO CODEX (INTEGRATION CHECKLIST)

### A. Luồng nghiệp vụ sau khi in test thành công: In thử hóa đơn thực tế trên KiotViet Web POS
Sau khi Executor hoàn thành in test phần cứng (Windows Test Page / ESC/POS Raw Job), khách hàng thường yêu cầu in thử đơn hàng thật trên KiotViet. Codex cấu hình ElevenLabs Agent xử lý theo luồng:
1. **Dẫn dắt khách hàng tự bấm in:** Hướng dẫn khách mở tab Bán hàng trên KiotViet, chọn 1 món hàng hoặc bấm vào hóa đơn gần nhất ➔ Bấm **Thanh toán (F9)** để in hóa đơn thật.
2. **Xử lý 3 tình huống lỗi in KiotViet kinh điển:**
   - **Lỗi 1 (Sai máy in đích):** Trình duyệt Chrome lưu máy in cũ (`Save as PDF` hoặc máy in văn phòng). Hướng dẫn khách: Trong hộp thoại in Chrome, tại mục **Destination (Máy in đích)**, chọn đúng tên máy in hóa đơn (ví dụ: `KV804` hoặc `KPOS ZY307`).
   - **Lỗi 2 (Bản in bị thu nhỏ / lệch lề):** Chrome chọn nhầm khổ A4. Hướng dẫn khách: Bấm **More settings (Cài đặt khác)** ➔ Mục **Paper size** chọn `80 x 297 mm` (hoặc `72mm`) và mục **Margins (Lề)** chọn `None`.
   - **Lỗi 3 (In ra giấy nhưng két không nảy):** Chưa bật mở két trong KiotViet. Hướng dẫn khách: Vào *Thiết lập cửa hàng -> Thiết lập máy in* ➔ Tích chọn mục **"Tự động mở két tiền khi in hóa đơn"**.

### B. Checklist triển khai kỹ thuật cho Codex
Khi Codex bắt tay vào cấu hình nhánh ElevenLabs Workflow (`agtbrch_7901kw97q01neqhr09k1xmc89bgd`):

1. **Khởi động dịch vụ trên máy Worker:**
   - Chạy PowerShell script 1-click:  
     `Set-Location S:\; .\Run-KiotViet-Support.ps1`
   - Hoặc khởi động độc lập:  
     `Set-Location S:\; .\Start-Executor-MCP.ps1`
2. **Khách hàng lấy mã PIN 6 số:**
   - Giao diện `http://127.0.0.1:8789/lab` hiển thị mã PIN 6 số màu xanh lớn (ví dụ: `501975`).
   - Khách đọc mã này cho tổng đài viên hoặc dán vào ô chat Freshchat.
3. **Cấu hình Prompt trong ElevenLabs Workflow:**
   - Giữ nguyên quy tắc kiểm tra xác nhận giấy vật lý (`paper physically emerged and readable`).
   - Nhắc khách kiểm tra khóa cơ két thu ngân (thẳng đứng 12h) nếu phát lệnh `'DRAWER_KICK'`.
   - Nếu khách quét mã vạch bị sai số/chữ: Nhắc khách chuyển Unikey sang chữ E.
   - Nếu khách dùng loa KV66: Nhắc khách mở trên Google Chrome và nhấn nút `Repeat` nếu muốn nghe lại giao dịch.

---

## 6. KẾT QUẢ KIỂM THỬ HỒI QUY (TEST SUITE REPORT)

* **Lệnh thực thi:**
  ```powershell
  Set-Location S:\
  & S:\.venv-executor\Scripts\python.exe -X utf8 -m unittest discover -s tests -q
  ```
* **Kết quả:**
  ```
  ----------------------------------------------------------------------
  Ran 356 tests in 13.999s

  OK
  ```
* **Độ bao phủ:** 356/356 test cases vượt qua 100%, bảo đảm không có bất kỳ hồi quy (zero regression) nào trên nền tảng mã nguồn gốc.

---
*Tài liệu được lập bởi Antigravity Engine - Sẵn sàng cho giai đoạn bàn giao tiếp theo.*
