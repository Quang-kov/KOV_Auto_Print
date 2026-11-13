# SỔ TAY XỬ LÝ SỰ CỐ TẦNG ỨNG DỤNG KIOTVIET & THIẾT BỊ NGOẠI VI
**Dành cho:** AI Voice/Chat Agent (ElevenLabs & Freshchat) & Chuyên viên Kỹ thuật KiotViet  
**Phạm vi:** 10 nhóm thiết bị phần cứng chính thức của KiotViet  
**Đặc tính:** Áp dụng khi phần cứng & Driver đã cài đặt thành công, nhưng phát sinh lỗi trong quá trình sử dụng thực tế trên giao diện KiotViet.

---

## 1. MÁY IN HÓA ĐƠN BILL (RECEIPT PRINTERS - K80 / K58)

| STT | Triệu chứng thực tế | Nguyên nhân gốc rễ | Hướng dẫn xử lý của Agent |
| :---: | :--- | :--- | :--- |
| **1.1** | Bấm "In hóa đơn" trên KiotViet nhưng máy in im lặng, mở ra file PDF | Trình duyệt Chrome lưu máy in đích là `Save as PDF` hoặc máy in văn phòng cũ | Hướng dẫn khách: Trong cửa sổ in Chrome ➔ Tại ô **Destination (Máy in đích)**, bấm đổi sang đúng tên máy in bill (ví dụ: `KV804`, `KPOS ZY307`, `POS-58`). |
| **1.2** | Hóa đơn in ra chữ tí hon lọt thỏm ở góc, hoặc đẩy ra giấy trắng dài | Chrome đang để khổ giấy mặc định là A4 | Hướng dẫn khách: Trong cửa sổ in Chrome ➔ Bấm **More settings (Cài đặt khác)** ➔ Mục **Paper size** chọn `80 x 297 mm` (với máy K80) hoặc `58 x 297 mm` (với máy K58). |
| **1.3** | Bản in bị lệch lề, thụt vào trong hoặc mất chữ bên phải | Tùy chọn lề (Margins) của trình duyệt đang để chế độ Default | Trong cửa sổ in Chrome ➔ Bấm **More settings** ➔ Tại mục **Margins (Lề)** chọn **None (Không)** để bản in tràn đều khổ giấy bill. |
| **1.4** | Đầu trang và đuôi hóa đơn bị in thừa dòng URL website `https://...kiotviet.vn/` | Tính năng Headers & Footers của trình duyệt đang bật | Trong cửa sổ in Chrome ➔ Bấm **More settings** ➔ Bỏ tích chọn ô **Headers and footers (Tiêu đề đầu và chân trang)**. |
| **1.5** | Mỗi lần thanh toán đều bị bật popup xem trước, thu ngân muốn bấm là in ngay | Chưa bật tính năng In trực tiếp (Silent Print) của KiotViet | Hướng dẫn khách cài đặt tiện ích mở rộng (Extension) KiotViet In hóa đơn trực tiếp trên Chrome, hoặc thêm cờ `--kiosk-printing` vào shortcut Google Chrome. |

---

## 2. MÁY IN BẾP / BAR QUA MẠNG LAN (KITCHEN / BAR LAN PRINTER)

| STT | Triệu chứng thực tế | Nguyên nhân gốc rễ | Hướng dẫn xử lý của Agent |
| :---: | :--- | :--- | :--- |
| **2.1** | Thu ngân in hóa đơn bình thường nhưng order món không tự đẩy xuống Bếp | KiotViet chưa gán nhóm mặt hàng vào máy in Bếp/Bar | Hướng dẫn khách: Vào KiotViet ➔ *Thiết lập nhà hàng ➔ Thiết lập máy in* ➔ Tích chọn máy in Bếp và gán các nhóm đồ ăn (Bếp) và đồ uống (Bar). |
| **2.2** | Hôm qua in bếp tốt, hôm nay nhân viên bồi bàn gửi order bếp không nhận | IP máy in Bếp bị Router cấp lại thành IP khác (trôi IP do DHCP) | Hướng dẫn khách: 1. Tắt bật lại máy in bếp và giữ nút FEED để in phiếu Self-test xem IP hiện tại.<br>2. Cập nhật lại IP mới trong KiotViet hoặc đặt IP tĩnh (Static IP) cho máy in bếp. |
| **2.3** | Máy in bếp in liên tục không ngừng hoặc phát tiếng bíp dài | Máy in bếp bị hết giấy hoặc kẹt lệnh in trong bộ nhớ đệm | Tắt nguồn máy in bếp 10 giây, kiểm tra cuộn giấy, đóng chặt nắp buồng in và bật lại nguồn. |

---

## 3. MÁY IN TEM NHÃN MÃ VẠCH (LABEL BARCODE PRINTER - 365B, G500)

| STT | Triệu chứng thực tế | Nguyên nhân gốc rễ | Hướng dẫn xử lý của Agent |
| :---: | :--- | :--- | :--- |
| **3.1** | Bấm in tem nhưng máy chạy vọt qua 2 - 3 tem trắng mới in 1 tem | Chưa định chuẩn (Calibrate) cảm biến nhận diện khe tem (Gap Sensor) | Hướng dẫn khách: Tắt nguồn máy in nhãn ➔ Giữ chặt nút **FEED** và bật công tắc nguồn ➔ Chờ máy phát 2 tiếng "Bíp" thì thả tay để máy tự đo khoảng cách tem. |
| **3.2** | Mã vạch in ra bị lệch, đè lên mép tem hoặc mất chữ giá tiền | Chọn sai mẫu tem nhãn trong phần mềm KiotViet | Vào KiotViet ➔ *Hàng hóa ➔ In mã vạch* ➔ Kiểm tra mẫu tem đang chọn (ví dụ: Cuộn 2 tem 72x22mm, 3 tem 105x22mm hay 1 tem 50x30mm) phải khớp với cuộn tem thực tế đang lắp. |
| **3.3** | Mã vạch in ra bị mờ sọc trắng, máy quét mã vạch không đọc được | Đầu in nhiệt bị bụi bẩn hoặc nhiệt độ in (Darkness/Density) quá thấp | 1. Dùng tăm bông tẩm cồn y tế lau nhẹ thanh nhiệt đầu in.<br>2. Vào Driver máy in nhãn ➔ *Printing Preferences ➔ Options ➔ Tăng Darkness lên 10 - 12*. |

---

## 4. MÁY IN VĂN PHÒNG HÓA ĐƠN A4/A5 (CANON 2900, HP, BROTHER)

| STT | Triệu chứng thực tế | Nguyên nhân gốc rễ | Hướng dẫn xử lý của Agent |
| :---: | :--- | :--- | :--- |
| **4.1** | In hóa đơn bán buôn A4 bị tràn sang trang thứ 2 trắng tinh | Khổ giấy trong KiotViet hoặc lề trang quá dài | Trong cửa sổ in Chrome ➔ Mục **Scale (Tỷ lệ)** chọn **Fit to printable area (Vừa với vùng có thể in)** hoặc đặt Custom `95%`. |
| **4.2** | Bấm in từ KiotViet nhưng máy in nhấp nháy đèn đỏ / Paper Jam | Khay giấy bị hết giấy hoặc kẹt giấy cơ học | Kiểm tra khay nạp giấy, mở nắp rút hộp mực Cartridge kiểm tra giấy kẹt và đóng chặt nắp. |

---

## 5. KÉT THU NGÂN (CASH DRAWER)

| STT | Triệu chứng thực tế | Nguyên nhân gốc rễ | Hướng dẫn xử lý của Agent |
| :---: | :--- | :--- | :--- |
| **5.1** | In test xung điện mở tốt nhưng thanh toán KiotViet két không tự mở | Chưa bật tính năng mở két trong mẫu in KiotViet | Hướng dẫn khách: Vào KiotViet ➔ *Thiết lập cửa hàng ➔ Thiết lập máy in* ➔ Tích chọn mục **"Tự động mở két tiền khi in hóa đơn"**. |
| **5.2** | Thu ngân bấm phím F12 trên KiotViet nhưng két không nảy ra | Chưa cài extension KiotViet hoặc máy in bill kết nối két chưa set Default | Đặt máy in bill làm Default Printer trong Windows, hoặc kiểm tra quyền gửi lệnh Raw của trình duyệt. |
| **5.3** | Két phát tiếng "cạch" của cuộn hút nhưng không bật ngăn kéo | Chìa khóa két đang ở vị trí khóa cơ (nằm ngang) | Xoay chìa khóa két về vị trí **thẳng đứng (12 giờ)** để mở chế độ khóa điện tử. |

---

## 6. MÁY QUÉT MÃ VẠCH (BARCODE SCANNER)

| STT | Triệu chứng thực tế | Nguyên nhân gốc rễ | Hướng dẫn xử lý của Agent |
| :---: | :--- | :--- | :--- |
| **6.1** | Quét mã vạch vào KiotViet báo "Không tìm thấy hàng", mã bị ra chữ lạ | Bộ gõ Unikey / EVKey đang bật tiếng Việt (chữ "V") làm biến dạng số | Hướng dẫn khách: Nhấp vào biểu tượng Unikey ở góc phải thanh Taskbar chuyển sang chữ **"E" (tiếng Anh)** hoặc tích chọn *"Bật kiểm tra chính tả"*. |
| **6.2** | Quét mã vạch hiện lên ô tìm kiếm nhưng không tự nhảy vào giỏ hàng | Máy quét bị mất ký tự kết thúc Enter (CR Suffix) | Hướng dẫn khách mở tờ giấy hướng dẫn của máy quét (Honeywell, Zebra, KPOS) ➔ Quét mã vạch cấu hình **"Add CR Suffix"**. |
| **6.3** | Quét mã QR thanh toán hoặc mã trên màn hình điện thoại không kêu | Khách dùng máy quét 1D Laser (như Orbit 7120, LS2208) | Giải thích giới hạn công nghệ: Máy 1D chỉ đọc mã vạch sọc ngang trên giấy, cần nâng cấp máy quét 2D Imager (Zebra DS2208, Honeywell 1450g) để quét mã QR và màn hình. |

---

## 7. MÀN HÌNH PHỤ HIỂN THỊ KHÁCH HÀNG (CUSTOMER DISPLAY)

| STT | Triệu chứng thực tế | Nguyên nhân gốc rễ | Hướng dẫn xử lý của Agent |
| :---: | :--- | :--- | :--- |
| **7.1** | Màn hình VFD 2 dòng chỉ sáng chữ "Welcome", bán hàng không nhảy giá | Chọn sai cổng COM trong phần mềm KiotViet Sync | Mở Device Manager kiểm tra cổng COM thật (ví dụ `COM3`), cập nhật lại đúng cổng trong phần Cài đặt thiết bị KiotViet. |
| **7.2** | Màn hình VFD hiển thị ký tự rác (`?`, `#`, `~`) khi bán hàng | KiotViet gửi chữ tiếng Việt có dấu Unicode | Bật tùy chọn chuyển đổi tiếng Việt không dấu trong cấu hình hiển thị VFD. |
| **7.3** | Màn hình phụ LCD hiển thị y hệt màn hình quản trị của thu ngân | Chế độ đa màn hình Windows đang để Duplicate (Nhân bản) | Nhấn tổ hợp phím **Windows + P** ➔ Chọn chế độ **Extend (Mở rộng)** để màn hình phụ chạy độc lập giao diện khách. |

---

## 8. MÁY CHẤM CÔNG VÂN TAY (TIME ATTENDANCE)

| STT | Triệu chứng thực tế | Nguyên nhân gốc rễ | Hướng dẫn xử lý của Agent |
| :---: | :--- | :--- | :--- |
| **8.1** | Nhân viên quẹt vân tay có chuông nhưng trên web KiotViet không có công | Ứng dụng trung gian `KiotViet_Ketnoi.exe` bị tắt | Nhắc khách mở ứng dụng **KiotViet Chấm công** trên màn hình Desktop và đăng nhập tài khoản quản trị. |
| **8.2** | Ứng dụng KiotViet Kết Nối báo "Mất kết nối với máy chấm công" | Máy tính và máy chấm công bị lệch lớp mạng LAN | Đổi địa chỉ IP máy chấm công về cùng dải mạng với Router và máy tính (ví dụ `192.168.1.201`). |
| **8.3** | Máy chấm công báo kết nối thành công nhưng thiếu giờ của 1 nhân viên | Chưa gán mã chấm công vật lý với hồ sơ nhân viên KiotViet | Vào KiotViet Quản lý ➔ *Nhân viên ➔ Tài khoản chấm công* ➔ Ghép nối mã ID vân tay (ví dụ ID: 5) với nhân viên tương ứng. |

---

## 9. LOA THÔNG BÁO THANH TOÁN QR ĐỘNG (SOUNDBOX KV66)

| STT | Triệu chứng thực tế | Nguyên nhân gốc rễ | Hướng dẫn xử lý của Agent |
| :---: | :--- | :--- | :--- |
| **9.1** | Bấm thanh toán chuyển khoản nhưng màn hình loa KV66 không hiện mã QR | Chrome chặn quyền truy cập mạng cục bộ (Private Network Access) | Bấm vào icon ổ khóa bên trái thanh URL Chrome ➔ *Cài đặt trang web* ➔ Cấp quyền **Cho phép truy cập thiết bị mạng nội bộ**. |
| **9.2** | Loa báo không tìm thấy thiết bị dù đã nhập đúng IP | Máy tính và Loa KV66 đang bắt 2 Wi-Fi khác nhau | Nhấn giữ nút **Repeat** mặt sau loa để cấu hình lại Wi-Fi, bảo đảm cùng tên Wi-Fi với máy tính thu ngân. |
| **9.3** | Tiền đã vào tài khoản ngân hàng nhưng loa không đọc âm thanh "Ting Ting" | Khách chuyển khoản sai cú pháp hoặc chưa liên kết KiotViet QR | Khách hàng phải quét đúng mã VietQR động trên màn hình KV66 để hệ thống ngân hàng nhận diện tự động kích loa. |

---
*Tài liệu tổng hợp chuẩn hóa phục vụ huấn luyện ElevenLabs Prompt Engineering & Hỗ trợ kỹ thuật KiotViet.*
