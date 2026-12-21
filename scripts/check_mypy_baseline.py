"""Fail when mypy reports a diagnostic that is not in the checked-in baseline."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, Tuple

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "mypy-baseline.json"
COMMAND = ["python", "-m", "mypy", "mnemo", "api_memoria.py", "chat.py", "--ignore-missing-imports"]
DIAGNOSTIC = re.compile(r"^(.*?):\d+: error: (.*?)(?: \[([^\]]+)\])?$")


def diagnostics(output: str) -> Counter[Tuple[str, str, str]]:
    found: Counter[Tuple[str, str, str]] = Counter()
    for line in output.splitlines():
        match = DIAGNOSTIC.match(line)
        if match:
            path, message, code = match.groups()
            found[(path.replace("\\", "/"), message, code or "")] += 1
    return found


def main() -> int:
    version = subprocess.run(
        [sys.executable, "-m", "mypy", "--version"], capture_output=True, text=True, check=True
    ).stdout.strip()
    result = subprocess.run(
        [sys.executable, *COMMAND[1:]], cwd=ROOT, capture_output=True, text=True
    )
    current = diagnostics(result.stdout + result.stderr)
    if result.returncode not in (0, 1):
        print(result.stdout + result.stderr)
        print(f"mypy terminou inesperadamente com código {result.returncode}")
        return result.returncode

    if "--update-baseline" in sys.argv:
        if BASELINE.exists():
            previous = json.loads(BASELINE.read_text(encoding="utf-8"))
            if previous["mypy_version"] != version:
                print(f"Versão mypy diferente: baseline={previous['mypy_version']}, atual={version}")
                return 2
            previous_errors = Counter({
                (item["file"], item["message"], item["code"]): item["count"]
                for item in previous["diagnostics"]
            })
            new_errors = current - previous_errors
            if new_errors:
                print("Não atualizei a baseline: existem erros novos.")
                for (file, message, code), count in sorted(new_errors.items()):
                    print(f"  {file}: {message} [{code}] (novos: {count})")
                return 1
        payload = {
            "mypy_version": version,
            "command": COMMAND,
            "diagnostics": [
                {"file": file, "message": message, "code": code, "count": count}
                for (file, message, code), count in sorted(current.items())
            ],
        }
        BASELINE.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Baseline atualizada: {sum(current.values())} erros em {len({x[0] for x in current})} ficheiros ({version})")
        return 0

    if not BASELINE.exists():
        print(f"Baseline não encontrada: {BASELINE}")
        return 2
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    if baseline["mypy_version"] != version:
        print(f"Versão mypy diferente: baseline={baseline['mypy_version']}, atual={version}")
        return 2
    expected = Counter({
        (item["file"], item["message"], item["code"]): item["count"]
        for item in baseline["diagnostics"]
    })
    added = current - expected
    removed = expected - current
    print(f"mypy: {sum(current.values())} erros atuais; baseline {sum(expected.values())}; removidos {sum(removed.values())}")
    if added:
        print("Erros novos:")
        for (file, message, code), count in sorted(added.items()):
            suffix = f" [{code}]" if code else ""
            print(f"  {file}: {message}{suffix} (novos: {count})")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
