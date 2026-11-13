"""Dispatch exactly one guarded Hardware Manager scan click in a local lab.

This utility is intentionally restricted to the known no-device baseline. It
does not install drivers, select device categories or operate through UltraViewer.
"""
import argparse
import datetime
import json
import time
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


LAB_CONFIRMATION = "SCAN-KIOTVIET-LAB"
SCAN_BUTTON_TEXT = "Quét lại"
NO_DEVICE_TEXTS = {"0 thiết bị", "Không tìm thấy thiết bị"}

SCAN_CLICK_EXPRESSION = r"""
(() => {
  const normalize = (raw) => String(raw || "").replace(/\s+/g, " ").trim();
  const matches = Array.from(document.querySelectorAll("button"))
    .filter((element) => normalize(element.innerText || element.textContent) === "Quét lại");
  if (matches.length !== 1) {
    return {clicked: false, reason: "scan_button_match_count", match_count: matches.length};
  }
  const element = matches[0];
  const style = window.getComputedStyle(element);
  const rect = element.getBoundingClientRect();
  const visible = style.display !== "none" && style.visibility !== "hidden" &&
    Number(style.opacity || 1) !== 0 && rect.width > 0 && rect.height > 0;
  const disabled = Boolean(element.disabled || element.getAttribute("aria-disabled") === "true");
  if (!visible || disabled) {
    return {clicked: false, reason: visible ? "scan_button_disabled" : "scan_button_hidden",
      match_count: 1, visible, disabled};
  }
  element.click();
  return {clicked: true, reason: "single_scan_click_dispatched", match_count: 1};
})()
""".strip()


def visible_texts(inventory):
    return {
        item.get("text", "").strip()
        for item in inventory.get("visible_text", [])
        if item.get("text", "").strip()
    }


def scan_button(inventory):
    matches = [
        item for item in inventory.get("actionable_elements", [])
        if item.get("tag") == "button" and item.get("text", "").strip() == SCAN_BUTTON_TEXT
    ]
    return matches[0] if len(matches) == 1 else None, len(matches)


def no_device_state(inventory):
    return NO_DEVICE_TEXTS.issubset(visible_texts(inventory))


def inventory_summary(inventory, elapsed_seconds=None):
    button, match_count = scan_button(inventory)
    summary = {
        "document_title": inventory.get("document_title", ""),
        "ready_state": inventory.get("ready_state", ""),
        "scan_button_match_count": match_count,
        "scan_button_visible": bool(button and button.get("visible")),
        "scan_button_disabled": None if button is None else bool(button.get("disabled")),
        "no_device_state": no_device_state(inventory),
        "status_text": sorted(visible_texts(inventory) & NO_DEVICE_TEXTS),
    }
    if elapsed_seconds is not None:
        summary["elapsed_seconds"] = round(elapsed_seconds, 3)
    return summary


def precondition(inventory):
    summary = inventory_summary(inventory)
    passed = all([
        summary["document_title"] == "Hardware Manager",
        summary["ready_state"] == "complete",
        summary["scan_button_match_count"] == 1,
        summary["scan_button_visible"],
        summary["scan_button_disabled"] is False,
        summary["no_device_state"],
    ])
    return passed, summary


def write_report(path, report):
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


def main():
    parser = argparse.ArgumentParser(description="One guarded local Hardware Manager scan in a no-device lab")
    parser.add_argument("--endpoint", default="http://127.0.0.1:9222/json/list")
    parser.add_argument("--title", default="Hardware Manager")
    parser.add_argument("--output", default="runtime/installer-lab/hardware-manager-scan-result.json")
    parser.add_argument("--confirm-lab", required=True)
    parser.add_argument("--expect-no-device", action="store_true", required=True)
    parser.add_argument("--minimum-wait-seconds", type=float, default=2.0)
    parser.add_argument("--scan-timeout-seconds", type=float, default=10.0)
    args = parser.parse_args()

    if args.confirm_lab != LAB_CONFIRMATION:
        raise SystemExit(f"Refusing action: --confirm-lab must equal {LAB_CONFIRMATION}")
    if not 1 <= args.minimum_wait_seconds <= 10:
        raise SystemExit("--minimum-wait-seconds must be between 1 and 10")
    if not args.minimum_wait_seconds <= args.scan_timeout_seconds <= 30:
        raise SystemExit("--scan-timeout-seconds must be between minimum wait and 30")

    try:
        target = select_target(fetch_targets(args.endpoint, 10), args.title)
    except Exception as exc:
        raise SystemExit(f"No-device scan setup failed: {exc}") from exc
    report = {
        "runner_version": "0.1.4",
        "collected_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "mode": "guarded_single_action",
        "scope": "local_machine_no_device_lab_only",
        "target": sanitized_target(target),
        "action": "scan_once",
        "lab_confirmation_accepted": True,
        "expected_no_device": True,
        "click_count_limit": 1,
        "physical_scan_verified": False,
    }

    socket = open_cdp_socket(target, 10)
    exit_message = None
    try:
        client = CDPClient(socket)
        client.command("Runtime.enable")
        before_inventory = evaluate_expression(client, DOM_INVENTORY_EXPRESSION)
        passed, before_summary = precondition(before_inventory)
        report["before"] = before_summary
        report["precondition_passed"] = passed
        if not passed:
            report["result"] = "PRECONDITION_FAILED_NO_CLICK"
            report["click_dispatched"] = False
            exit_message = "Precondition failed; no click was dispatched"
        else:
            action_result = evaluate_expression(client, SCAN_CLICK_EXPRESSION)
            report["action_result"] = action_result
            report["click_dispatched"] = action_result.get("clicked") is True
            if not report["click_dispatched"]:
                report["result"] = "ACTION_REJECTED_NO_CLICK"
                exit_message = "In-page guard rejected the action; no click was dispatched"
            else:
                started = time.monotonic()
                observations = []
                stable_streak = 0
                after_inventory = None
                while True:
                    after_inventory = evaluate_expression(client, DOM_INVENTORY_EXPRESSION)
                    elapsed = time.monotonic() - started
                    summary = inventory_summary(after_inventory, elapsed)
                    observations.append(summary)
                    stable = (
                        elapsed >= args.minimum_wait_seconds and
                        summary["scan_button_match_count"] == 1 and
                        summary["scan_button_visible"] and
                        summary["scan_button_disabled"] is False and
                        summary["no_device_state"]
                    )
                    stable_streak = stable_streak + 1 if stable else 0
                    if stable_streak >= 2 or elapsed >= args.scan_timeout_seconds:
                        break
                    time.sleep(0.5)
                report["observations"] = observations
                report["after"] = inventory_summary(after_inventory)
                report["postcondition_passed"] = stable_streak >= 2
                if report["postcondition_passed"]:
                    report["result"] = "CLICK_DISPATCHED_UI_STABLE_NO_DEVICE"
                else:
                    report["result"] = "CLICK_DISPATCHED_POSTCONDITION_UNCONFIRMED"
                    exit_message = "Click was dispatched but the guarded postcondition was not confirmed"
    finally:
        socket.close()

    output = write_report(args.output, report)
    print(f"Guarded scan evidence written: {output}")
    print(f"Result: {report['result']}")
    if exit_message:
        raise SystemExit(exit_message)


if __name__ == "__main__":
    main()
