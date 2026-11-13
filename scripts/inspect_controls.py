"""Inspect LOCAL application controls. Does not read UIA through a remote viewer."""
import argparse
import json
import os


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--title-regex", required=True)
    parser.add_argument("--output", default="runtime/local-controls.json")
    args = parser.parse_args()
    if os.name != "nt":
        raise SystemExit("Run this command on the Windows machine where the app is open.")
    from pathlib import Path
    from pywinauto import Desktop
    window = Desktop(backend="uia").window(title_re=args.title_regex).wrapper_object()
    result = []
    for control in [window, *window.descendants()]:
        info = control.element_info
        if info.control_type in {"Edit", "Document"}:
            continue  # Do not export password or input text.
        result.append({"name":info.name, "automation_id":info.automation_id,
                       "control_type":info.control_type, "class_name":info.class_name})
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Local control inventory written:", path)


if __name__ == "__main__":
    main()
