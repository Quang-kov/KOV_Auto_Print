"""Scan once for the KV804 USB receipt-printer lab profile.

The only mutation is one guarded click on the exact Hardware Manager button
"Quét lại". This script never clicks a driver/install/update/test-print action.
"""
import argparse
import datetime
import json
import re
import time
import unicodedata
from pathlib import Path

from scripts.inspect_cdp_dom import (
    CDPClient,
    DOM_INVENTORY_EXPRESSION,
    evaluate_expression,
    fetch_targets,
    open_cdp_socket,
    sanitized_target,
    select_target,
)
from scripts.scan_cdp_lab import SCAN_CLICK_EXPRESSION, inventory_summary, scan_button


LAB_CONFIRMATION = "SCAN-KV804-USB-LAB"
EXPECTED_MODEL = "KV804"
EXPECTED_CONNECTION = "USB"
EXPECTED_DEVICE_TYPE = "RECEIPT"
RECEIPT_CATEGORY_TEXT = "Máy in hóa đơn"


def normalized_key(value):
    decomposed = unicodedata.normalize("NFKD", str(value)).casefold()
    return re.sub(r"[^a-z0-9]", "", decomposed)


def inventory_texts(inventory):
    values = []
    for collection_name in ("actionable_elements", "visible_text"):
        for item in inventory.get(collection_name, []):
            text = str(item.get("text", "")).strip()
            if text and text not in values:
                values.append(text)
    return values


def matched_model_texts(inventory, expected_model=EXPECTED_MODEL):
    model_key = normalized_key(expected_model)
    return [text for text in inventory_texts(inventory) if model_key in normalized_key(text)]


def matched_connection_texts(inventory, expected_connection=EXPECTED_CONNECTION):
    connection_key = normalized_key(expected_connection)
    return [text for text in inventory_texts(inventory) if connection_key in normalized_key(text)]


def receipt_category_present(inventory):
    return any(
        item.get("tag") == "button" and
        str(item.get("text", "")).strip().startswith(RECEIPT_CATEGORY_TEXT)
        for item in inventory.get("actionable_elements", [])
    )


def device_summary(inventory, elapsed_seconds=None):
    summary = inventory_summary(inventory, elapsed_seconds)
    summary.update({
        "receipt_category_present": receipt_category_present(inventory),
        "expected_model_detected": bool(matched_model_texts(inventory)),
        "expected_connection_text_detected": bool(matched_connection_texts(inventory)),
    })
    return summary


def precondition(inventory):
    button, count = scan_button(inventory)
    summary = device_summary(inventory)
    passed = all([
        inventory.get("document_title") == "Hardware Manager",
        inventory.get("ready_state") == "complete",
        count == 1,
        button is not None and button.get("visible") is True,
        button is not None and button.get("disabled") is False,
        receipt_category_present(inventory),
    ])
    return passed, summary


def write_report(path, report):
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description="One guarded KV804 USB discovery scan; no driver action")
    parser.add_argument("--endpoint", default="http://127.0.0.1:9222/json/list")
    parser.add_argument("--title", default="Hardware Manager")
    parser.add_argument("--device-type", required=True, choices=[EXPECTED_DEVICE_TYPE])
    parser.add_argument("--expected-model", required=True, choices=[EXPECTED_MODEL])
    parser.add_argument("--expected-connection", required=True, choices=[EXPECTED_CONNECTION])
    parser.add_argument("--confirm-lab", required=True)
    parser.add_argument("--output", default="runtime/installer-lab/kv804-usb-scan-result.json")
    parser.add_argument("--minimum-wait-seconds", type=float, default=2.0)
    parser.add_argument("--scan-timeout-seconds", type=float, default=15.0)
    args = parser.parse_args()

    if args.confirm_lab != LAB_CONFIRMATION:
        raise SystemExit(f"Refusing action: --confirm-lab must equal {LAB_CONFIRMATION}")
    if not 1 <= args.minimum_wait_seconds <= 10:
        raise SystemExit("--minimum-wait-seconds must be between 1 and 10")
    if not args.minimum_wait_seconds <= args.scan_timeout_seconds <= 30:
        raise SystemExit("--scan-timeout-seconds must be between minimum wait and 30")

    try:
        target = select_target(fetch_targets(args.endpoint, 10), args.title)
        socket = open_cdp_socket(target, 10)
    except Exception as exc:
        raise SystemExit(f"KV804 scan setup failed: {exc}") from exc

    report = {
        "runner_version": "0.1.5",
        "collected_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "mode": "guarded_single_action_observation",
        "scope": "local_machine_kv804_usb_lab_only",
        "target": sanitized_target(target),
        "profile": {
            "device_type": EXPECTED_DEVICE_TYPE,
            "expected_model": EXPECTED_MODEL,
            "expected_connection": EXPECTED_CONNECTION,
        },
        "action": "scan_once",
        "lab_confirmation_accepted": True,
        "click_count_limit": 1,
        "driver_action_dispatched": False,
        "install_action_dispatched": False,
        "print_action_dispatched": False,
        "physical_print_verified": False,
    }

    try:
        client = CDPClient(socket)
        client.command("Runtime.enable")
        before_inventory = evaluate_expression(client, DOM_INVENTORY_EXPRESSION)
        passed, before_summary = precondition(before_inventory)
        report["before"] = before_summary
        report["precondition_passed"] = passed
        if not passed:
            report["click_dispatched"] = False
            report["result"] = "PRECONDITION_FAILED_NO_CLICK"
        else:
            action_result = evaluate_expression(client, SCAN_CLICK_EXPRESSION)
            report["action_result"] = action_result
            report["click_dispatched"] = action_result.get("clicked") is True
            if not report["click_dispatched"]:
                report["result"] = "ACTION_REJECTED_NO_CLICK"
            else:
                started = time.monotonic()
                observations = []
                saw_disabled = False
                stable_streak = 0
                after_inventory = None
                while True:
                    after_inventory = evaluate_expression(client, DOM_INVENTORY_EXPRESSION)
                    elapsed = time.monotonic() - started
                    summary = device_summary(after_inventory, elapsed)
                    observations.append(summary)
                    if summary["scan_button_disabled"] is True:
                        saw_disabled = True
                    stable = (
                        elapsed >= args.minimum_wait_seconds and
                        summary["scan_button_match_count"] == 1 and
                        summary["scan_button_visible"] and
                        summary["scan_button_disabled"] is False
                    )
                    stable_streak = stable_streak + 1 if stable else 0
                    if stable_streak >= 2 or elapsed >= args.scan_timeout_seconds:
                        break
                    time.sleep(0.5)

                report["observations"] = observations
                report["scan_cycle"] = {
                    "button_disabled_observed": saw_disabled,
                    "button_reenabled_stably": stable_streak >= 2,
                }
                report["after"] = device_summary(after_inventory)
                report["matched_model_texts"] = matched_model_texts(after_inventory)
                report["matched_connection_texts"] = matched_connection_texts(after_inventory)
                report["after_inventory"] = after_inventory
                report["scan_cycle_completed"] = saw_disabled and stable_streak >= 2
                report["hardware_manager_model_detected"] = bool(report["matched_model_texts"])
                if not report["scan_cycle_completed"]:
                    report["result"] = "CLICK_DISPATCHED_SCAN_CYCLE_UNCONFIRMED"
                elif report["hardware_manager_model_detected"]:
                    report["result"] = "SCAN_COMPLETED_EXPECTED_MODEL_DETECTED"
                else:
                    report["result"] = "SCAN_COMPLETED_EXPECTED_MODEL_NOT_DETECTED"
    finally:
        socket.close()

    output = write_report(args.output, report)
    print(f"KV804 USB scan evidence written: {output}")
    print(f"Result: {report['result']}")


if __name__ == "__main__":
    main()
