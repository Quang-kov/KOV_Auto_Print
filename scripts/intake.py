import argparse
from getpass import getpass
from printer_support.config import load_settings
from printer_support.client import ApiClient


def main():
    parser = argparse.ArgumentParser(description="Operator intake; keep credentials outside the LLM transcript.")
    parser.add_argument("--config", default="runtime/config.json")
    parser.add_argument("--url", default="http://127.0.0.1:8787")
    parser.add_argument("--conversation", required=True)
    args = parser.parse_args()
    settings = load_settings(args.config)
    partner_id = input("UltraViewer ID (without spaces): ").strip()
    password = getpass("UltraViewer password (not displayed): ")
    consent = input("Customer agreed to connection/install/test printing? Type YES: ").strip() == "YES"
    result = ApiClient(args.url, settings.intake_token).request("POST", "/v1/sessions", {
        "conversation_id":args.conversation, "ultraviewer_id":partner_id,
        "ultraviewer_password":password, "customer_consent":consent})
    print("remote_session_ref:", result["remote_session_ref"])
    print("execution_mode:", result["execution_mode"])


if __name__ == "__main__":
    main()
