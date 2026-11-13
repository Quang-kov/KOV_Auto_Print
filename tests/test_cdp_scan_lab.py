import unittest

from scripts.scan_cdp_lab import (
    LAB_CONFIRMATION,
    SCAN_CLICK_EXPRESSION,
    inventory_summary,
    no_device_state,
    precondition,
    scan_button,
)


def inventory(buttons=None, texts=None, title="Hardware Manager", ready="complete"):
    return {
        "document_title": title,
        "ready_state": ready,
        "actionable_elements": buttons or [],
        "visible_text": [{"text": value} for value in (texts or [])],
    }


def valid_scan_button(**overrides):
    value = {"tag": "button", "text": "Quét lại", "visible": True, "disabled": False}
    value.update(overrides)
    return value


class CdpScanLabTests(unittest.TestCase):
    def test_confirmation_phrase_is_fixed(self):
        self.assertEqual(LAB_CONFIRMATION, "SCAN-KIOTVIET-LAB")

    def test_no_device_state_requires_both_markers(self):
        self.assertTrue(no_device_state(inventory(texts=["0 thiết bị", "Không tìm thấy thiết bị"])))
        self.assertFalse(no_device_state(inventory(texts=["0 thiết bị"])))

    def test_scan_button_requires_exact_text_and_unique_match(self):
        one = inventory(buttons=[valid_scan_button()])
        self.assertEqual(scan_button(one)[1], 1)
        duplicate = inventory(buttons=[valid_scan_button(), valid_scan_button()])
        self.assertIsNone(scan_button(duplicate)[0])
        partial = inventory(buttons=[valid_scan_button(text="Quét")])
        self.assertEqual(scan_button(partial)[1], 0)

    def test_precondition_accepts_only_ready_visible_enabled_no_device_screen(self):
        valid = inventory(
            buttons=[valid_scan_button()],
            texts=["0 thiết bị", "Không tìm thấy thiết bị"],
        )
        self.assertTrue(precondition(valid)[0])
        hidden = inventory(
            buttons=[valid_scan_button(visible=False)],
            texts=["0 thiết bị", "Không tìm thấy thiết bị"],
        )
        self.assertFalse(precondition(hidden)[0])
        device_present = inventory(buttons=[valid_scan_button()], texts=["1 thiết bị"])
        self.assertFalse(precondition(device_present)[0])

    def test_click_expression_has_one_exact_click_and_no_other_actions(self):
        self.assertEqual(SCAN_CLICK_EXPRESSION.count(".click()"), 1)
        self.assertIn('document.querySelectorAll("button")', SCAN_CLICK_EXPRESSION)
        self.assertIn('=== "Quét lại"', SCAN_CLICK_EXPRESSION)
        self.assertNotIn("dispatchEvent", SCAN_CLICK_EXPRESSION)
        self.assertNotIn("querySelectorAll(\"a\")", SCAN_CLICK_EXPRESSION)

    def test_summary_does_not_include_full_dom(self):
        result = inventory_summary(inventory(
            buttons=[valid_scan_button()],
            texts=["0 thiết bị", "Không tìm thấy thiết bị", "unrelated"],
        ))
        self.assertTrue(result["no_device_state"])
        self.assertNotIn("unrelated", str(result))


if __name__ == "__main__":
    unittest.main()
