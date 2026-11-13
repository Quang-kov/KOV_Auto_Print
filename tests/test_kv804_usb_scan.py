import unittest

from scripts.scan_cdp_lab import SCAN_CLICK_EXPRESSION
from scripts.scan_kv804_usb_lab import (
    LAB_CONFIRMATION,
    device_summary,
    matched_connection_texts,
    matched_model_texts,
    normalized_key,
    precondition,
    receipt_category_present,
)


def inventory(buttons=None, texts=None, title="Hardware Manager", ready="complete"):
    return {
        "document_title": title,
        "ready_state": ready,
        "actionable_elements": buttons or [],
        "visible_text": [{"text": value} for value in (texts or [])],
    }


def scan_button(**overrides):
    value = {"tag": "button", "text": "Quét lại", "visible": True, "disabled": False}
    value.update(overrides)
    return value


def receipt_button():
    return {"tag": "button", "text": "Máy in hóa đơn 13", "visible": True, "disabled": False}


class Kv804UsbScanTests(unittest.TestCase):
    def test_profile_confirmation_is_pinned(self):
        self.assertEqual(LAB_CONFIRMATION, "SCAN-KV804-USB-LAB")

    def test_model_normalization_accepts_common_display_variants(self):
        self.assertEqual(normalized_key("KV-804"), "kv804")
        self.assertTrue(matched_model_texts(inventory(texts=["Máy in KV-804"])))
        self.assertTrue(matched_model_texts(inventory(texts=["KV 804 USB Printer"])))

    def test_connection_detection_is_observational(self):
        self.assertEqual(matched_connection_texts(inventory(texts=["Port USB001"])), ["Port USB001"])
        self.assertFalse(device_summary(inventory())["expected_connection_text_detected"])

    def test_receipt_category_and_guard_are_required(self):
        valid = inventory(buttons=[scan_button(), receipt_button()])
        self.assertTrue(receipt_category_present(valid))
        self.assertTrue(precondition(valid)[0])
        missing_category = inventory(buttons=[scan_button()])
        self.assertFalse(precondition(missing_category)[0])

    def test_guard_rejects_hidden_or_duplicate_scan_button(self):
        hidden = inventory(buttons=[scan_button(visible=False), receipt_button()])
        self.assertFalse(precondition(hidden)[0])
        duplicate = inventory(buttons=[scan_button(), scan_button(), receipt_button()])
        self.assertFalse(precondition(duplicate)[0])

    def test_shared_scan_expression_has_exactly_one_click(self):
        self.assertEqual(SCAN_CLICK_EXPRESSION.count(".click()"), 1)
        self.assertIn('=== "Quét lại"', SCAN_CLICK_EXPRESSION)


if __name__ == "__main__":
    unittest.main()
