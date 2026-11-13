"""Package source, configs and docs. Never package runtime credentials or assets."""
import argparse
import json
import zipfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output",default="../kiotviet-printer-poc-v0.1.16.zip")
    args = parser.parse_args()
    root = Path(__file__).parents[1]
    report = json.loads((root/"tests/validation-result.json").read_text(encoding='utf-8-sig'))
    if report["successful"] is not True:
        raise SystemExit("Run python -m scripts.verify successfully before packaging")
    output = Path(args.output).resolve()
    files = [root/name for name in ["README.md","Start-KV804-Agent.ps1","requirements.txt","requirements-windows.txt","requirements-inner-lab.txt","requirements-agent-lab.txt",".gitignore"]]
    for folder in ["printer_support","scripts","tests","config","docs","integration"]:
        files.extend(p for p in sorted((root/folder).rglob("*")) if p.is_file() and "__pycache__" not in p.parts and p.suffix in {".py",".ps1",".md",".json",".txt",".html"})
    with zipfile.ZipFile(output,"w",compression=zipfile.ZIP_DEFLATED) as archive:
        for file in files:
            archive.write(file,str(file.relative_to(root)))
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None or any("runtime/" in n or n.endswith((".db",".sqlite3",".exe",".pyc")) for n in archive.namelist()):
            raise SystemExit("Package verification failed")
    print(f"Packaged {len(files)} files: {output}")


if __name__ == "__main__":
    main()
