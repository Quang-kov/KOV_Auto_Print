"""Collect a read-only DOM inventory from a local Hardware Manager CDP target.

This lab utility never clicks or types. The CDP endpoint and WebSocket must both
be loopback-only; it cannot reach through UltraViewer to another computer.
"""
import argparse
import datetime
import json
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
MAX_TARGET_RESPONSE_BYTES = 1_000_000

DOM_INVENTORY_EXPRESSION = r"""
(() => {
  const cleanText = (raw, limit = 240) => String(raw || "")
    .replace(/\s+/g, " ").trim().slice(0, limit);
  const blockedTags = new Set([
    "SCRIPT", "STYLE", "NOSCRIPT", "INPUT", "TEXTAREA", "OPTION"
  ]);
  const isSensitive = (element) => Boolean(
    element.closest("input, textarea, [contenteditable='true']")
  );
  const isVisible = (element) => {
    const style = window.getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    return style.display !== "none" && style.visibility !== "hidden" &&
      Number(style.opacity || 1) !== 0 && rect.width > 0 && rect.height > 0;
  };
  const rectOf = (element) => {
    const rect = element.getBoundingClientRect();
    return {
      x: Math.round(rect.x), y: Math.round(rect.y),
      width: Math.round(rect.width), height: Math.round(rect.height)
    };
  };
  const classNames = (element) => {
    const raw = typeof element.className === "string" ? element.className : "";
    return cleanText(raw, 300);
  };

  const candidateSelector = [
    "button", "a", "select", "[role='button']", "[role='link']",
    "[role='tab']", "[role='menuitem']", "[role='checkbox']",
    "[role='radio']", "[tabindex]"
  ].join(",");

  const actionableElements = Array.from(document.querySelectorAll(candidateSelector))
    .filter((element) => !isSensitive(element))
    .slice(0, 500)
    .map((element, index) => ({
      index,
      tag: element.tagName.toLowerCase(),
      role: cleanText(element.getAttribute("role"), 80),
      text: cleanText(element.innerText || element.textContent),
      aria_label: cleanText(element.getAttribute("aria-label")),
      title: cleanText(element.getAttribute("title")),
      id: cleanText(element.id, 160),
      class_names: classNames(element),
      data_testid: cleanText(element.getAttribute("data-testid"), 160),
      disabled: Boolean(element.disabled || element.getAttribute("aria-disabled") === "true"),
      visible: isVisible(element),
      rect: rectOf(element)
    }));

  const seenText = new Set();
  const visibleText = [];
  for (const element of document.querySelectorAll("body *")) {
    if (visibleText.length >= 500 || element.childElementCount !== 0 ||
        blockedTags.has(element.tagName) || isSensitive(element) || !isVisible(element)) {
      continue;
    }
    const text = cleanText(element.innerText || element.textContent);
    if (!text || seenText.has(text)) continue;
    seenText.add(text);
    visibleText.push({
      tag: element.tagName.toLowerCase(),
      text,
      role: cleanText(element.getAttribute("role"), 80),
      id: cleanText(element.id, 160),
      class_names: classNames(element),
      rect: rectOf(element)
    });
  }

  return {
    document_title: cleanText(document.title, 240),
    ready_state: document.readyState,
    actionable_elements: actionableElements,
    visible_text: visibleText
  };
})()
""".strip()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def validate_endpoint(endpoint):
    parsed = urlparse(endpoint)
    if parsed.scheme != "http" or parsed.hostname not in LOOPBACK_HOSTS:
        raise ValueError("CDP endpoint must use HTTP on a loopback host")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("CDP endpoint must not contain credentials, query or fragment")
    if parsed.path != "/json/list":
        raise ValueError("CDP endpoint path must be /json/list")
    if parsed.port is None:
        raise ValueError("CDP endpoint must include an explicit port")
    return parsed


def fetch_targets(endpoint, timeout_seconds):
    validate_endpoint(endpoint)
    opener = build_opener(_NoRedirect)
    request = Request(endpoint, headers={"Accept": "application/json"})
    with opener.open(request, timeout=timeout_seconds) as response:
        payload = response.read(MAX_TARGET_RESPONSE_BYTES + 1)
    if len(payload) > MAX_TARGET_RESPONSE_BYTES:
        raise RuntimeError("CDP target response exceeded the safety limit")
    targets = json.loads(payload.decode("utf-8"))
    if not isinstance(targets, list):
        targets = [targets]
    return targets


def select_target(targets, title):
    matches = [item for item in targets if item.get("type") == "page" and item.get("title") == title]
    if len(matches) != 1:
        raise RuntimeError(f"Expected exactly one page target titled {title!r}; found {len(matches)}")
    target = matches[0]
    ws_url = target.get("webSocketDebuggerUrl", "")
    parsed_ws = urlparse(ws_url)
    if parsed_ws.scheme != "ws" or parsed_ws.hostname not in LOOPBACK_HOSTS or parsed_ws.port is None:
        raise RuntimeError("Target WebSocket must use ws:// on a loopback host with an explicit port")
    return target


def sanitized_target(target):
    parsed = urlparse(target.get("url", ""))
    parts = PurePosixPath(parsed.path.replace("\\", "/")).parts
    suffix = "/".join(parts[-4:]) if parts else ""
    return {
        "title": target.get("title", ""),
        "type": target.get("type", ""),
        "url_scheme": parsed.scheme,
        "url_path_suffix": suffix,
    }


class CDPClient:
    def __init__(self, socket):
        self.socket = socket
        self.next_id = 1

    def command(self, method, params=None):
        command_id = self.next_id
        self.next_id += 1
        self.socket.send(json.dumps({"id": command_id, "method": method, "params": params or {}}))
        while True:
            message = json.loads(self.socket.recv())
            if message.get("id") != command_id:
                continue
            if "error" in message:
                raise RuntimeError(f"CDP {method} failed: {message['error']}")
            return message.get("result", {})


def collect_inventory(target, timeout_seconds):
    socket = open_cdp_socket(target, timeout_seconds)
    try:
        client = CDPClient(socket)
        client.command("Runtime.enable")
        return evaluate_expression(client, DOM_INVENTORY_EXPRESSION)
    finally:
        socket.close()


def open_cdp_socket(target, timeout_seconds):
    try:
        import websocket
    except ImportError as exc:
        raise RuntimeError("Install requirements-windows.txt before running this collector") from exc
    try:
        socket = websocket.create_connection(
            target["webSocketDebuggerUrl"], timeout=timeout_seconds, suppress_origin=True
        )
    except Exception as exc:
        raise RuntimeError(f"Could not connect to the local CDP WebSocket: {exc}") from exc
    return socket


def evaluate_expression(client, expression):
    evaluated = client.command("Runtime.evaluate", {
        "expression": expression,
        "returnByValue": True,
        "awaitPromise": True,
    })
    if "exceptionDetails" in evaluated:
        raise RuntimeError("DOM inventory expression raised an exception")
    remote_result = evaluated.get("result", {})
    inventory = remote_result.get("value")
    if not isinstance(inventory, dict):
        raise RuntimeError("CDP did not return a DOM inventory object")
    return inventory


def main():
    parser = argparse.ArgumentParser(description="Read-only local Hardware Manager DOM inventory")
    parser.add_argument("--endpoint", default="http://127.0.0.1:9222/json/list")
    parser.add_argument("--title", default="Hardware Manager")
    parser.add_argument("--output", default="runtime/installer-lab/hardware-manager-dom.json")
    parser.add_argument("--timeout-seconds", type=float, default=10.0)
    args = parser.parse_args()
    if not 1 <= args.timeout_seconds <= 30:
        raise SystemExit("--timeout-seconds must be between 1 and 30")
    try:
        targets = fetch_targets(args.endpoint, args.timeout_seconds)
        target = select_target(targets, args.title)
        inventory = collect_inventory(target, args.timeout_seconds)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"DOM inventory failed: {exc}") from exc
    report = {
        "collector_version": "0.1.4",
        "collected_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "mode": "read_only",
        "scope": "local_machine_only",
        "target": sanitized_target(target),
        "inventory": inventory,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Read-only DOM inventory written: {output}")


if __name__ == "__main__":
    main()
