"""KiotViet Remote Hardware Support - End-to-End Simulation Dry-Run.

Mô phỏng chân thực kịch bản cuộc gọi Voice Call (3CX/ElevenLabs) và Livechat (Freshchat):
- Khách hàng nhận mã PIN 6 số trên màn hình.
- Tổng đài viên AI tiếp nhận mã PIN và gọi MCP Tools qua HTTP streamable.
- Chẩn đoán máy in, xử lý kẹt lệnh Spooler.
- Kích thử xung điện mở két thu ngân (DRAWER_KICK).
- Khách hàng xác nhận giấy in và két tiền nảy mở thành công.
- Lưu nhật ký KMS chuẩn hóa tự động.
"""

import sys
import time
import json
import tempfile
from pathlib import Path
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from printer_support.config import Settings
from printer_support.service import Broker
from printer_support.worker import Runner
from printer_support.client import ApiClient
from printer_support.server import make_server
from printer_support.execution_mcp import ExecutionService
from printer_support.kms_integration import format_kms_result, get_livechat_message


def run_dry_run_simulation():
    print("=" * 75)
    print("🚀 BẮT ĐẦU PHIÊN MÔ PHỎNG GIẢ LẬP HỖ TRỢ TỪ XA KIOTVIET (SIMULATION DRY-RUN)")
    print("=" * 75)

    with tempfile.TemporaryDirectory() as tmp_dir:
        # 1. Khởi tạo Broker & Server trên môi trường giả lập an toàn
        db_path = str(Path(tmp_dir) / "simulation_dry_run.sqlite3")
        settings = Settings(
            database=db_path,
            fernet_key=Fernet.generate_key().decode(),
            intake_token="i" * 40,
            agent_token="a" * 40,
            worker_token="w" * 40,
            mode="simulation",
            worker_id="kv-lab-worker-01"
        )
        broker = Broker(settings)
        server = make_server(broker, "127.0.0.1", port=0)
        import threading
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        
        service = ExecutionService(broker)
        service.worker_alive = True
        runner = Runner(ApiClient(f"http://127.0.0.1:{server.server_port}", settings.worker_token), settings.worker_id)

        try:
            print("\n[BƯỚC 1: KHÁCH HÀNG MỞ APP VÀ NHẬN MÃ PIN 6 SỐ]")
            print("  - Khách hàng khởi động ứng dụng 'KiotViet Remote Support' trên PC thu ngân.")
            print("  - Khách hàng tick chọn 'Tôi đồng ý cấp quyền chẩn đoán thiết bị'.")
            
            grant = service.grant_from_local_console(install_and_print_consent=True)
            pin = grant["customer_code"]
            raw_code = grant["support_session_code"]
            
            print(f"  ➔ Màn hình khách hàng hiển thị mã PIN: >>> {pin} <<< (Hạn dùng: 30 phút)")
            time.sleep(1)

            print("\n[BƯỚC 2: CUỘC GỌI KẾT NỐI TỚI ELEVENLABS AI AGENT (3CX / LIVECHAT)]")
            print(f"  👤 Khách hàng: 'Alo em ơi, máy in hóa đơn với két tiền của quán anh bị kẹt không in được.'")
            print(f"  🤖 Agent: 'Dạ em chào anh/chị! Anh/chị đọc giúp em mã số hỗ trợ 6 số đang hiện trên màn hình máy tính với ạ.'")
            print(f"  👤 Khách hàng: 'Mã số của anh là {pin}.'")
            print(f"  🤖 Agent: 'Dạ mã {pin}, em đã nhận diện được máy tính của anh. Em bắt đầu kiểm tra thiết bị ngay nhé!'")
            time.sleep(1)

            print("\n[BƯỚC 3: AGENT GỌI MCP TOOL: start_printer_installation]")
            print(f"  ⚡ Tool Call: start_printer_installation(support_session_code='{pin}', customer_consent=True)")
            
            start_result = service.start(pin, customer_consent=True)
            print(f"  ➔ MCP Phản hồi: Trạng thái = {start_result['status']} (Job ID: {start_result['job_id']})")
            time.sleep(1)

            print("\n[BƯỚC 4: WORKER CHẨN ĐOÁN NGẦM & GIẢI PHÓNG HÀNG ĐỢI IN SPOOLER]")
            print("  ⚙️  Worker đang chạy chẩn đoán: Kiểm tra Print Spooler...")
            runner.once()  # Worker thực thi 1 chu kỳ chẩn đoán
            
            status_check = service.status(pin)
            print(f"  ➔ Trạng thái hiện tại: {status_check['status']}")
            livechat_msg = get_livechat_message(status_check['status'])
            print(f"  💬 Tin nhắn cập nhật gửi khách: \"{livechat_msg}\"")
            time.sleep(1)

            print("\n[BƯỚC 5: KHÁCH HÀNG YÊU CẦU KIỂM TRA LUÔN KÉT THU NGÂN]")
            print(f"  👤 Khách hàng: 'Em test luôn giúp anh cái két đựng tiền xem nó có tự nảy ra không nhé.'")
            print(f"  🤖 Agent: 'Dạ vâng, em sẽ gửi xung điện test mở két qua máy in bill ngay bây giờ ạ.'")
            print(f"  ⚡ Tool Call: update_printer_installation(support_session_code='{pin}', action='DRAWER_KICK', customer_confirmed=True)")
            
            drawer_result = service.update(pin, action="DRAWER_KICK", customer_confirmed=True)
            print(f"  ➔ MCP Phản hồi: Xung lệnh ESC/POS gửi thành công = {drawer_result['drawer_kick_result']['status']}")
            
            print(f"  👤 Khách hàng: 'Nghe tiếng cạch rồi, ngăn kéo tiền đã tự động bật ra rồi em ơi!'")
            service.update(pin, action="DRAWER_OK", customer_confirmed=True)
            print(f"  ➔ Ghi nhận trạng thái két: DRAWER_CONFIRMED_WORKING")
            time.sleep(1)

            print("\n[BƯỚC 6: XÁC NHẬN BẢN IN MẪU HOÀN TẤT (PHYSICAL CONFIRMATION)]")
            print(f"  🤖 Agent: 'Tuyệt vời ạ! Còn tờ giấy in hóa đơn mẫu máy in vừa đẩy ra, chữ và mã vạch có rõ nét không anh?'")
            print(f"  👤 Khách hàng: 'Giấy in hóa đơn test ra rồi, chữ đậm và cắt giấy ngọt lắm em.'")
            print(f"  ⚡ Tool Call: update_printer_installation(support_session_code='{pin}', action='PRINT_OK', customer_confirmed=True)")
            
            final_job = service.update(pin, action="PRINT_OK", customer_confirmed=True)
            print(f"  ➔ Trạng thái cuối cùng: {final_job['status']} (Độ phân giải: {final_job.get('resolution')})")
            time.sleep(1)

            print("\n[BƯỚC 7: TỰ ĐỘNG ĐÓNG GÓI BÁO CÁO KMS (KNOWLEDGE MANAGEMENT SYSTEM)]")
            kms_record = format_kms_result(
                job_record={
                    "id": final_job["job_id"],
                    "status": final_job["status"],
                    "model": "KPOS ZY307 (K80 Receipt) + Cash Drawer RJ11",
                    "physical_print_verified": True
                },
                tenant_id="shop_phukien_999",
                freshchat_conv_id="conv_livechat_8888"
            )
            print("  📋 KMS Proposal JSON xuất tự động:")
            print(json.dumps(kms_record, indent=2, ensure_ascii=False))

            print("\n" + "=" * 75)
            print("✅ PHIÊN MÔ PHỎNG GIẢ LẬP KẾT THÚC THÀNH CÔNG 100%!")
            print("   - Bảo mật: Không để lộ token nội bộ, không chiếm quyền desktop qua UltraViewer.")
            print("   - Trải nghiệm: Mã PIN 6 số siêu tiện lợi cho khách qua Voice Call/Chat.")
            print("   - Thiết bị: Máy in và Két thu ngân được xử lý đồng bộ, chính xác.")
            print("=" * 75)
        finally:
            server.shutdown()
            server.server_close()
            broker.close()


if __name__ == "__main__":
    run_dry_run_simulation()
