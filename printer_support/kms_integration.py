"""Integration and formatters for KMS (Knowledge Management System) and Live Chat progress.

Conforms to contracts/KMS_RESULT_PROPOSAL.json and provides human-readable Vietnamese
progress updates for ElevenLabs voicebot and Freshchat live chat agents.
"""
import datetime
import uuid

VIETNAMESE_STATUS_DESCRIPTIONS = {
    "QUEUED": "Đang xếp hàng chờ xử lý tác vụ kiểm tra máy in...",
    "CHECKING_APP": "Đang kiểm tra môi trường KiotViet và ứng dụng phần cứng...",
    "CHECKING_PRINTER": "Đang quét cổng kết nối USB và kiểm tra trạng thái máy in...",
    "INSTALLING_DRIVER": "Đang tự động cài đặt và cấu hình Driver máy in...",
    "PRINTING": "Đang gửi lệnh in hóa đơn mẫu kiểm tra...",
    "WAITING_PRINT_CONFIRMATION": "Đã gửi lệnh in thành công! Vui lòng kiểm tra giấy in và xác nhận với em nhé.",
    "COMPLETED": "Hoàn tất xử lý! Máy in đã sẵn sàng phục vụ bán hàng.",
    "FAILED": "Tác vụ gặp sự cố kỹ thuật. Đang chuyển tiếp cho chuyên viên hỗ trợ.",
    "NEED_HUMAN": "Cần chuyên viên kỹ thuật hỗ trợ chuyên sâu.",
    "CANCELLED": "Đã hủy phiên kiểm tra an toàn theo yêu cầu."
}

VIETNAMESE_REASON_SUGGESTIONS = {
    "RECONNECT_USB": "Anh/chị vui lòng kiểm tra nguồn điện và cắm chặt lại cáp USB máy in giúp em nhé.",
    "ADMIN_APPROVAL": "Anh/chị vui lòng bấm 'Yes' trên cửa sổ Windows để cấp quyền cài đặt driver nhé.",
    "WAITING_PRINT": "Anh/chị kiểm tra giúp em tờ giấy in mẫu có đẩy ra rõ nét không ạ?",
    "PRINT_NOT_CORRECT": "Bản in chưa đạt chuẩn. Em đang chuyển ca này cho bạn kỹ thuật viên xử lý ngay ạ.",
    "SPOOLER_CLEARED": "Đã dọn dẹp hàng đợi in và khởi động lại dịch vụ in thành công."
}


def get_livechat_message(job_status, reason_code=None):
    """Generate friendly Vietnamese live chat message for Freshchat / ElevenLabs."""
    msg = VIETNAMESE_STATUS_DESCRIPTIONS.get(job_status, f"Trạng thái: {job_status}")
    if reason_code and reason_code in VIETNAMESE_REASON_SUGGESTIONS:
        msg = f"{msg} ({VIETNAMESE_REASON_SUGGESTIONS[reason_code]})"
    return msg


def format_kms_result(job_record, tenant_id=None, store_id=None, freshchat_conv_id=None,
                      elevenlabs_conv_id=None, support_session_ref=None):
    """Produce KMS datapoint record adhering strictly to contracts/KMS_RESULT_PROPOSAL.json."""
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    status = job_record.get("status", "UNKNOWN")
    reason = job_record.get("reason_code")
    paper_ok = bool(job_record.get("physical_print_verified", False))

    if status == "COMPLETED" and paper_ok:
        outcome = "RESOLVED_PRINT_VERIFIED"
    elif status == "WAITING_PRINT_CONFIRMATION":
        outcome = "PENDING_CUSTOMER_CONFIRMATION"
    elif status in ("FAILED", "NEED_HUMAN"):
        outcome = "ESCALATED_HUMAN_REQUIRED"
    elif status == "CANCELLED":
        outcome = "CANCELLED_BY_USER"
    else:
        outcome = f"IN_PROGRESS_{status}"

    return {
        "schema_version": "PROPOSED_1",
        "event_id": f"evt_{uuid.uuid4().hex}",
        "occurred_at": now_iso,
        "tenant_id": tenant_id or "default_tenant",
        "store_id": store_id or "default_store",
        "freshchat_conversation_id": freshchat_conv_id or "",
        "elevenlabs_conversation_id": elevenlabs_conv_id or "",
        "support_session_ref": support_session_ref or "",
        "worker_ref": job_record.get("assigned_worker_id", "local_worker"),
        "job_id": job_record.get("id", job_record.get("job_id", "")),
        "execution_mode": job_record.get("execution_mode", "windows_local"),
        "execution_scope": "worker_machine",
        "lab_only": True,
        "printer": {
            "model": job_record.get("model", "KV804"),
            "connection": "USB"
        },
        "job_status": status,
        "reason_code": reason or status,
        "livechat_message_vi": get_livechat_message(status, reason),
        "paper_confirmation": {
            "confirmed": paper_ok,
            "confirmed_at": now_iso if paper_ok else None
        },
        "rpa_outcome": outcome,
        "human_follow_up_required": status in ("FAILED", "NEED_HUMAN"),
        "evidence_ref": f"evidence://jobs/{job_record.get('id', job_record.get('job_id', 'unknown'))}"
    }
