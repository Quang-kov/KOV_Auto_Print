"""Dispatch one guarded KV804 driver-install action in a local Windows lab.

The script requires fresh, successful v0.1.5 scan evidence and then re-checks
the live Hardware Manager DOM before clicking exactly one ``Cài đặt`` button.
It only observes the UI after the click. It never interacts with UAC, retries
the install, or sends a test print.
"""
import argparse
import datetime
import hashlib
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


RUNNER_VERSION = "0.1.6"
LAB_CONFIRMATION = "INSTALL-KV804-DRIVER-LAB"
EXPECTED_SCAN_RUNNER_VERSION = "0.1.5"
EXPECTED_SCAN_RESULT = "SCAN_COMPLETED_EXPECTED_MODEL_DETECTED"
EXPECTED_DEVICE_TYPE = "RECEIPT"
EXPECTED_MODEL = "KV804"
EXPECTED_CONNECTION = "USB"
EXPECTED_DEVICE_TEXT = "Máy in hóa đơn KV804"
EXPECTED_DRIVER_PACKAGE_TEXT = "Cần cài kv804-8.205 v8.205"
EXPECTED_DRIVER_PACKAGE = "kv804-8.205 v8.205"
DEVICE_COUNT_TEXT = "1 thiết bị"
DRIVER_REQUIRED_TEXT = "CẦN CÀI DRIVER (1)"
INSTALL_BUTTON_TEXT = "Cài đặt"
MAX_EVIDENCE_BYTES = 5_000_000

SUCCESS_PATTERNS = (
    "cài đặt thành công",
    "cài đặt driver thành công",
    "cài driver thành công",
    "driver đã được cài đặt",
    "đã cài driver",
)
FAILURE_PATTERNS = (
    "cài đặt driver thất bại",
    "cài driver thất bại",
    "không thể cài driver",
    "lỗi cài driver",
    "cài đặt không thành công",
)


INSTALL_CLICK_EXPRESSION = r"""
(() => {
  const clean = (raw) => String(raw || "").replace(/\s+/g, " ").trim();
  const visible = (element) => {
    const style = window.getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    return style.display !== "none" && style.visibility !== "hidden" &&
      Number(style.opacity || 1) !== 0 && rect.width > 0 && rect.height > 0;
  };
  const hasVisibleExactText = (expected) => Array.from(document.querySelectorAll("body *"))
    .some((element) => visible(element) && clean(element.innerText || element.textContent) === expected);

  if (document.title !== "Hardware Manager" || document.readyState !== "complete") {
    return {clicked: false, reason: "document_not_ready"};
  }

  const requiredTexts = [
    "1 thiết bị",
    "CẦN CÀI DRIVER (1)",
    "Máy in hóa đơn KV804",
    "Cần cài kv804-8.205 v8.205"
  ];
  const missingTexts = requiredTexts.filter((text) => !hasVisibleExactText(text));
  if (missingTexts.length !== 0) {
    return {clicked: false, reason: "required_text_missing", missing_texts: missingTexts};
  }

  const matches = Array.from(document.querySelectorAll("button"))
    .filter((element) => clean(element.innerText || element.textContent) === "Cài đặt");
  if (matches.length !== 1) {
    return {clicked: false, reason: "install_button_match_count", match_count: matches.length};
  }

  const element = matches[0];
  const isVisible = visible(element);
  const disabled = Boolean(element.disabled || element.getAttribute("aria-disabled") === "true");
  if (!isVisible || disabled) {
    return {
      clicked: false,
      reason: isVisible ? "install_button_disabled" : "install_button_hidden",
      match_count: 1,
      visible: isVisible,
      disabled
    };
  }

  let context = element.parentElement;
  let sharedContextFound = false;
  while (context && context !== document.body) {
    const contextText = clean(context.innerText || context.textContent);
    if (contextText.includes("Máy in hóa đơn KV804") &&
        contextText.includes("Cần cài kv804-8.205 v8.205")) {
      sharedContextFound = true;
      break;
    }
    context = context.parentElement;
  }
  if (!sharedContextFound) {
    return {clicked: false, reason: "device_card_context_not_found", match_count: 1};
  }

  element.click();
  return {
    clicked: true,
    reason: "single_kv804_driver_install_click_dispatched",
    match_count: 1
  };
})()
""".strip()


def normalized_text(value):
    decomposed = unicodedata.normalize("NFKD", str(value)).casefold()
    return re.sub(r"\s+", " ", decomposed).strip()


def inventory_texts(inventory):
    values = []
    for collection_name in ("actionable_elements", "visible_text"):
        for item in inventory.get(collection_name, []):
            value = str(item.get("text", "")).strip()
            if value and value not in values:
                values.append(value)
    return values


def exact_text_present(inventory, expected):
    return expected in inventory_texts(inventory)


def matching_status_texts(inventory, patterns):
    matches = []
    for value in inventory_texts(inventory):
        normalized = normalized_text(value)
        if any(normalized_text(pattern) in normalized for pattern in patterns):
            matches.append(value)
    return matches


def install_button(inventory):
    matches = [
        item for item in inventory.get("actionable_elements", [])
        if item.get("tag") == "button" and str(item.get("text", "")).strip() == INSTALL_BUTTON_TEXT
    ]
    return (matches[0] if len(matches) == 1 else None), len(matches)


def install_state_summary(inventory, elapsed_seconds=None):
    button, match_count = install_button(inventory)
    summary = {
        "document_title": inventory.get("document_title", ""),
        "ready_state": inventory.get("ready_state", ""),
        "device_count_marker_present": exact_text_present(inventory, DEVICE_COUNT_TEXT),
        "driver_required_status_present": exact_text_present(inventory, DRIVER_REQUIRED_TEXT),
        "expected_device_present": exact_text_present(inventory, EXPECTED_DEVICE_TEXT),
        "expected_driver_package_present": exact_text_present(inventory, EXPECTED_DRIVER_PACKAGE_TEXT),
        "install_button_match_count": match_count,
        "install_button_visible": bool(button and button.get("visible")),
        "install_button_disabled": None if button is None else bool(button.get("disabled")),
        "reported_success_texts": matching_status_texts(inventory, SUCCESS_PATTERNS),
        "reported_failure_texts": matching_status_texts(inventory, FAILURE_PATTERNS),
    }
    if elapsed_seconds is not None:
        summary["elapsed_seconds"] = round(elapsed_seconds, 3)
    return summary


def live_precondition(inventory):
    summary = install_state_summary(inventory)
    passed = all([
        summary["document_title"] == "Hardware Manager",
        summary["ready_state"] == "complete",
        summary["device_count_marker_present"],
        summary["driver_required_status_present"],
        summary["expected_device_present"],
        summary["expected_driver_package_present"],
        summary["install_button_match_count"] == 1,
        summary["install_button_visible"],
        summary["install_button_disabled"] is False,
        not summary["reported_success_texts"],
        not summary["reported_failure_texts"],
    ])
    return passed, summary


def classify_install_state(summary):
    if summary["reported_failure_texts"]:
        return "REPORTED_FAILURE"
    if summary["reported_success_texts"] and summary["expected_device_present"]:
        return "REPORTED_SUCCESS"
    if all([
        summary["expected_device_present"],
        not summary["driver_required_status_present"],
        not summary["expected_driver_package_present"],
        summary["install_button_match_count"] == 0,
    ]):
        return "UI_STATE_CHANGED"
    if all([
        summary["driver_required_status_present"],
        summary["expected_driver_package_present"],
        summary["install_button_match_count"] == 1,
    ]):
        return "DRIVER_STILL_REQUIRED"
    return "INDETERMINATE"


def parse_utc_timestamp(value):
    parsed = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(datetime.timezone.utc)


def validate_scan_evidence(evidence, max_age_minutes, now_utc=None):
    errors = []
    expected_profile = {
        "device_type": EXPECTED_DEVICE_TYPE,
        "expected_model": EXPECTED_MODEL,
        "expected_connection": EXPECTED_CONNECTION,
    }
    checks = [
        (evidence.get("runner_version") == EXPECTED_SCAN_RUNNER_VERSION, "unexpected_scan_runner_version"),
        (evidence.get("result") == EXPECTED_SCAN_RESULT, "unexpected_scan_result"),
        (evidence.get("profile") == expected_profile, "unexpected_scan_profile"),
        (evidence.get("precondition_passed") is True, "scan_precondition_not_passed"),
        (evidence.get("click_dispatched") is True, "scan_click_not_dispatched"),
        (evidence.get("scan_cycle_completed") is True, "scan_cycle_not_completed"),
        (evidence.get("hardware_manager_model_detected") is True, "expected_model_not_detected"),
        (evidence.get("driver_action_dispatched") is False, "prior_driver_action_detected"),
        (evidence.get("install_action_dispatched") is False, "prior_install_action_detected"),
        (evidence.get("print_action_dispatched") is False, "prior_print_action_detected"),
    ]
    errors.extend(label for passed, label in checks if not passed)

    after_inventory = evidence.get("after_inventory")
    if not isinstance(after_inventory, dict):
        errors.append("scan_after_inventory_missing")
    else:
        passed, _ = live_precondition(after_inventory)
        if not passed:
            errors.append("scan_after_inventory_not_install_ready")

    age_seconds = None
    try:
        collected = parse_utc_timestamp(evidence.get("collected_at_utc", ""))
        now = (now_utc or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)
        age_seconds = (now - collected).total_seconds()
        if age_seconds < -300:
            errors.append("scan_evidence_from_future")
        elif age_seconds > max_age_minutes * 60:
            errors.append("scan_evidence_expired")
    except (TypeError, ValueError):
        errors.append("scan_timestamp_invalid")
    return errors, age_seconds


def load_scan_evidence(path):
    evidence_path = Path(path)
    size = evidence_path.stat().st_size
    if size > MAX_EVIDENCE_BYTES:
        raise ValueError("scan evidence exceeded the safety size limit")
    raw = evidence_path.read_bytes()
    evidence = json.loads(raw.decode("utf-8"))
    if not isinstance(evidence, dict):
        raise ValueError("scan evidence must be a JSON object")
    return evidence, hashlib.sha256(raw).hexdigest(), evidence_path.name


def write_report(path, report):
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


def finish(report, output_path, exit_code=0):
    output = write_report(output_path, report)
    print(f"KV804 driver-install evidence written: {output}")
    print(f"Result: {report['result']}")
    if exit_code:
        raise SystemExit(exit_code)


def main():
    parser = argparse.ArgumentParser(
        description="One guarded KV804 driver-install click with observation; no UAC automation or print"
    )
    parser.add_argument("--endpoint", default="http://127.0.0.1:9222/json/list")
    parser.add_argument("--title", default="Hardware Manager")
    parser.add_argument("--device-type", required=True, choices=[EXPECTED_DEVICE_TYPE])
    parser.add_argument("--expected-model", required=True, choices=[EXPECTED_MODEL])
    parser.add_argument("--expected-connection", required=True, choices=[EXPECTED_CONNECTION])
    parser.add_argument("--expected-driver", required=True, choices=[EXPECTED_DRIVER_PACKAGE])
    parser.add_argument("--scan-evidence", required=True)
    parser.add_argument("--confirm-lab", required=True)
    parser.add_argument("--output", default="runtime/installer-lab/kv804-driver-install-result.json")
    parser.add_argument("--max-evidence-age-minutes", type=float, default=30.0)
    parser.add_argument("--minimum-observation-seconds", type=float, default=3.0)
    parser.add_argument("--observation-timeout-seconds", type=float, default=120.0)
    args = parser.parse_args()

    if args.confirm_lab != LAB_CONFIRMATION:
        raise SystemExit(f"Refusing action: --confirm-lab must equal {LAB_CONFIRMATION}")
    if not 1 <= args.max_evidence_age_minutes <= 120:
        raise SystemExit("--max-evidence-age-minutes must be between 1 and 120")
    if not 2 <= args.minimum_observation_seconds <= 30:
        raise SystemExit("--minimum-observation-seconds must be between 2 and 30")
    if not args.minimum_observation_seconds <= args.observation_timeout_seconds <= 300:
        raise SystemExit("--observation-timeout-seconds must be between minimum observation and 300")

    report = {
        "runner_version": RUNNER_VERSION,
        "collected_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "mode": "guarded_driver_install_observation",
        "scope": "local_machine_kv804_usb_lab_only",
        "profile": {
            "device_type": EXPECTED_DEVICE_TYPE,
            "expected_model": EXPECTED_MODEL,
            "expected_connection": EXPECTED_CONNECTION,
            "expected_driver": EXPECTED_DRIVER_PACKAGE,
        },
        "action": "install_kv804_driver_once",
        "lab_confirmation_accepted": True,
        "click_count_limit": 1,
        "automatic_retry_allowed": False,
        "uac_interaction_attempted": False,
        "print_action_dispatched": False,
        "physical_print_verified": False,
        "customer_confirmation_required": True,
    }

    try:
        evidence, evidence_sha256, evidence_name = load_scan_evidence(args.scan_evidence)
        evidence_errors, age_seconds = validate_scan_evidence(
            evidence, args.max_evidence_age_minutes
        )
        report["scan_evidence"] = {
            "filename": evidence_name,
            "sha256": evidence_sha256,
            "age_seconds": None if age_seconds is None else round(age_seconds, 3),
            "accepted": not evidence_errors,
            "validation_errors": evidence_errors,
        }
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        report["scan_evidence"] = {
            "accepted": False,
            "validation_errors": ["scan_evidence_unreadable"],
        }
        report["error"] = str(exc)[:500]
        report["install_action_dispatched"] = False
        report["driver_action_dispatched"] = False
        report["result"] = "SCAN_EVIDENCE_REJECTED_NO_CLICK"
        finish(report, args.output, 2)
        return

    if evidence_errors:
        report["install_action_dispatched"] = False
        report["driver_action_dispatched"] = False
        report["result"] = "SCAN_EVIDENCE_REJECTED_NO_CLICK"
        finish(report, args.output, 2)
        return

    try:
        target = select_target(fetch_targets(args.endpoint, 10), args.title)
        socket = open_cdp_socket(target, 10)
        report["target"] = sanitized_target(target)
    except Exception as exc:
        report["install_action_dispatched"] = False
        report["driver_action_dispatched"] = False
        report["error"] = str(exc)[:500]
        report["result"] = "INSTALL_SETUP_FAILED_NO_CLICK"
        finish(report, args.output, 2)
        return

    exit_code = 0
    action_attempt_started = False
    try:
        client = CDPClient(socket)
        client.command("Runtime.enable")
        before_inventory = evaluate_expression(client, DOM_INVENTORY_EXPRESSION)
        passed, before_summary = live_precondition(before_inventory)
        report["before"] = before_summary
        report["precondition_passed"] = passed
        if not passed:
            report["install_action_dispatched"] = False
            report["driver_action_dispatched"] = False
            report["result"] = "LIVE_PRECONDITION_FAILED_NO_CLICK"
            exit_code = 2
        else:
            print("Guard accepted. One driver-install click will be sent.")
            print("If Windows UAC appears, review and approve it manually; this script cannot interact with UAC.")
            action_attempt_started = True
            action_result = evaluate_expression(client, INSTALL_CLICK_EXPRESSION)
            report["action_result"] = action_result
            clicked = action_result.get("clicked") is True
            report["install_action_dispatched"] = clicked
            report["driver_action_dispatched"] = clicked
            if not clicked:
                report["result"] = "IN_PAGE_GUARD_REJECTED_NO_CLICK"
                exit_code = 2
            else:
                started = time.monotonic()
                observations = []
                last_state = None
                stable_streak = 0
                after_inventory = None
                while True:
                    elapsed = time.monotonic() - started
                    try:
                        after_inventory = evaluate_expression(client, DOM_INVENTORY_EXPRESSION)
                    except Exception as exc:
                        report["observation_error"] = str(exc)[:500]
                        report["result"] = "INSTALL_CLICK_DISPATCHED_CDP_LOST_REVIEW_REQUIRED"
                        report["requires_manual_review"] = True
                        exit_code = 3
                        break
                    summary = install_state_summary(after_inventory, elapsed)
                    state = classify_install_state(summary)
                    summary["classified_state"] = state
                    observations.append(summary)
                    stable_streak = stable_streak + 1 if state == last_state else 1
                    last_state = state
                    terminal = state in {"REPORTED_SUCCESS", "REPORTED_FAILURE", "UI_STATE_CHANGED"}
                    if (
                        terminal and
                        elapsed >= args.minimum_observation_seconds and
                        stable_streak >= 3
                    ):
                        break
                    if elapsed >= args.observation_timeout_seconds:
                        break
                    time.sleep(0.5)

                report["observations"] = observations
                if after_inventory is not None:
                    report["after"] = install_state_summary(after_inventory)
                    report["after_inventory"] = after_inventory
                if "result" not in report:
                    if last_state == "REPORTED_SUCCESS" and stable_streak >= 3:
                        report["result"] = "DRIVER_INSTALL_REPORTED_SUCCESS"
                        report["requires_manual_review"] = False
                    elif last_state == "REPORTED_FAILURE" and stable_streak >= 3:
                        report["result"] = "DRIVER_INSTALL_REPORTED_FAILURE"
                        report["requires_manual_review"] = True
                        exit_code = 3
                    elif last_state == "UI_STATE_CHANGED" and stable_streak >= 3:
                        report["result"] = "DRIVER_INSTALL_UI_CHANGED_REVIEW_REQUIRED"
                        report["requires_manual_review"] = True
                        exit_code = 3
                    else:
                        report["result"] = "INSTALL_CLICK_DISPATCHED_OUTCOME_UNCONFIRMED"
                        report["requires_manual_review"] = True
                        exit_code = 3
    except Exception as exc:
        report["error"] = str(exc)[:500]
        if action_attempt_started:
            # Runtime.evaluate can fail after the in-page click has already run.
            # The action outcome is therefore unknown and must never be retried.
            report["install_action_dispatched"] = None
            report["driver_action_dispatched"] = None
            report["result"] = "INSTALL_ACTION_OUTCOME_UNKNOWN_REVIEW_REQUIRED"
            report["requires_manual_review"] = True
            exit_code = 3
        else:
            report["install_action_dispatched"] = False
            report["driver_action_dispatched"] = False
            report["result"] = "LIVE_INSPECTION_FAILED_NO_CLICK"
            exit_code = 2
    finally:
        socket.close()

    finish(report, args.output, exit_code)


if __name__ == "__main__":
    main()
