import datetime
import unittest

from scripts.install_kv804_driver_lab import (
    EXPECTED_DEVICE_TEXT,
    EXPECTED_DRIVER_PACKAGE_TEXT,
    INSTALL_CLICK_EXPRESSION,
    LAB_CONFIRMATION,
    classify_install_state,
    install_state_summary,
    live_precondition,
    validate_scan_evidence,
)


NOW = datetime.datetime(2026, 10, 5, 5, 20, tzinfo=datetime.timezone.utc)


def inventory(buttons=None, texts=None, title="Hardware Manager", ready="complete"):
    return {
        "document_title": title,
        "ready_state": ready,
        "actionable_elements": buttons or [],
        "visible_text": [{"text": value} for value in (texts or [])],
    }


def install_button(**overrides):
    value = {"tag": "button", "text": "Cài đặt", "visible": True, "disabled": False}
    value.update(overrides)
    return value


def install_ready_inventory(buttons=None):
    return inventory(
        buttons=buttons if buttons is not None else [install_button()],
        texts=[
            "1 thiết bị",
            "CẦN CÀI DRIVER (1)",
            EXPECTED_DEVICE_TEXT,
            EXPECTED_DRIVER_PACKAGE_TEXT,
        ],
    )


def valid_scan_evidence():
    return {
        "runner_version": "0.1.5",
        "collected_at_utc": "2026-10-05T05:15:14+00:00",
        "result": "SCAN_COMPLETED_EXPECTED_MODEL_DETECTED",
        "profile": {
            "device_type": "RECEIPT",
            "expected_model": "KV804",
            "expected_connection": "USB",
        },
        "precondition_passed": True,
        "click_dispatched": True,
        "scan_cycle_completed": True,
        "hardware_manager_model_detected": True,
        "driver_action_dispatched": False,
        "install_action_dispatched": False,
        "print_action_dispatched": False,
        "after_inventory": install_ready_inventory(),
    }


class Kv804DriverInstallTests(unittest.TestCase):
    def test_confirmation_phrase_is_fixed(self):
        self.assertEqual(LAB_CONFIRMATION, "INSTALL-KV804-DRIVER-LAB")

    def test_live_precondition_accepts_exact_known_state(self):
        passed, summary = live_precondition(install_ready_inventory())
        self.assertTrue(passed)
        self.assertEqual(summary["install_button_match_count"], 1)

    def test_live_precondition_rejects_duplicate_hidden_or_wrong_device(self):
        self.assertFalse(live_precondition(
            install_ready_inventory([install_button(), install_button()])
        )[0])
        self.assertFalse(live_precondition(
            install_ready_inventory([install_button(visible=False)])
        )[0])
        wrong = install_ready_inventory()
        wrong["visible_text"][2]["text"] = "Máy in hóa đơn KV806"
        self.assertFalse(live_precondition(wrong)[0])

        stale_toast = install_ready_inventory()
        stale_toast["visible_text"].append({"text": "Cài đặt driver thành công"})
        self.assertFalse(live_precondition(stale_toast)[0])

    def test_fresh_scan_evidence_is_accepted(self):
        errors, age = validate_scan_evidence(valid_scan_evidence(), 30, NOW)
        self.assertEqual(errors, [])
        self.assertAlmostEqual(age, 286.0)

    def test_scan_evidence_rejects_expiry_and_prior_mutation(self):
        evidence = valid_scan_evidence()
        evidence["collected_at_utc"] = "2026-10-05T04:00:00+00:00"
        evidence["install_action_dispatched"] = True
        errors, _ = validate_scan_evidence(evidence, 30, NOW)
        self.assertIn("scan_evidence_expired", errors)
        self.assertIn("prior_install_action_detected", errors)

    def test_scan_evidence_requires_install_ready_after_inventory(self):
        evidence = valid_scan_evidence()
        evidence["after_inventory"] = inventory(texts=[EXPECTED_DEVICE_TEXT])
        errors, _ = validate_scan_evidence(evidence, 30, NOW)
        self.assertIn("scan_after_inventory_not_install_ready", errors)

    def test_state_classification_is_conservative(self):
        required = install_state_summary(install_ready_inventory())
        self.assertEqual(classify_install_state(required), "DRIVER_STILL_REQUIRED")

        changed = install_state_summary(inventory(texts=["1 thiết bị", EXPECTED_DEVICE_TEXT]))
        self.assertEqual(classify_install_state(changed), "UI_STATE_CHANGED")

        success = install_state_summary(inventory(
            texts=["1 thiết bị", EXPECTED_DEVICE_TEXT, "Cài đặt driver thành công"]
        ))
        self.assertEqual(classify_install_state(success), "REPORTED_SUCCESS")

        failure = install_state_summary(inventory(
            texts=["1 thiết bị", EXPECTED_DEVICE_TEXT, "Cài driver thất bại"]
        ))
        self.assertEqual(classify_install_state(failure), "REPORTED_FAILURE")

    def test_click_expression_has_one_click_and_all_guards(self):
        self.assertEqual(INSTALL_CLICK_EXPRESSION.count(".click()"), 1)
        for expected in (
            "1 thiết bị",
            "CẦN CÀI DRIVER (1)",
            EXPECTED_DEVICE_TEXT,
            EXPECTED_DRIVER_PACKAGE_TEXT,
            '=== "Cài đặt"',
        ):
            self.assertIn(expected, INSTALL_CLICK_EXPRESSION)
        self.assertNotIn("dispatchEvent", INSTALL_CLICK_EXPRESSION)
        self.assertNotIn("Quét lại", INSTALL_CLICK_EXPRESSION)


if __name__ == "__main__":
    unittest.main()
