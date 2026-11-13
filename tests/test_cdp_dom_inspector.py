import unittest

from scripts.inspect_cdp_dom import (
    CDPClient,
    DOM_INVENTORY_EXPRESSION,
    sanitized_target,
    select_target,
    validate_endpoint,
)


class FakeSocket:
    def __init__(self, messages):
        self.messages = iter(messages)
        self.sent = []

    def send(self, payload):
        self.sent.append(payload)

    def recv(self):
        return next(self.messages)


class CdpDomInspectorTests(unittest.TestCase):
    def test_endpoint_is_loopback_only(self):
        validate_endpoint("http://127.0.0.1:9222/json/list")
        validate_endpoint("http://localhost:9222/json/list")
        with self.assertRaises(ValueError):
            validate_endpoint("http://192.168.1.2:9222/json/list")
        with self.assertRaises(ValueError):
            validate_endpoint("https://127.0.0.1:9222/json/list")
        with self.assertRaises(ValueError):
            validate_endpoint("http://127.0.0.1:9222/json/version")

    def test_selects_one_exact_page_and_requires_local_websocket(self):
        target = {
            "type": "page", "title": "Hardware Manager",
            "url": "file:///C:/Users/Lab/AppData/Local/app/index.html",
            "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/abc",
        }
        self.assertEqual(select_target([target], "Hardware Manager"), target)
        with self.assertRaises(RuntimeError):
            select_target([target, dict(target)], "Hardware Manager")
        remote = dict(target, webSocketDebuggerUrl="ws://10.0.0.2:9222/devtools/page/abc")
        with self.assertRaises(RuntimeError):
            select_target([remote], "Hardware Manager")

    def test_target_metadata_does_not_export_windows_username(self):
        result = sanitized_target({
            "title": "Hardware Manager", "type": "page",
            "url": "file:///C:/Users/SECRET/AppData/Local/Programs/kv-hardware-driver/resources/app.asar/dist/renderer/index.html",
        })
        self.assertNotIn("SECRET", str(result))
        self.assertEqual(result["url_path_suffix"], "app.asar/dist/renderer/index.html")

    def test_inventory_expression_is_read_only_and_omits_inputs(self):
        self.assertNotIn(".click(", DOM_INVENTORY_EXPRESSION)
        self.assertNotIn("dispatchEvent", DOM_INVENTORY_EXPRESSION)
        self.assertNotIn("outerHTML", DOM_INVENTORY_EXPRESSION)
        self.assertIn('"INPUT", "TEXTAREA"', DOM_INVENTORY_EXPRESSION)
        self.assertIn("actionable_elements", DOM_INVENTORY_EXPRESSION)

    def test_cdp_client_ignores_events_and_matches_command_id(self):
        socket = FakeSocket([
            '{"method":"Runtime.consoleAPICalled","params":{}}',
            '{"id":1,"result":{"ok":true}}',
        ])
        result = CDPClient(socket).command("Runtime.enable")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(socket.sent), 1)


if __name__ == "__main__":
    unittest.main()
