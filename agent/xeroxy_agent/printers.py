import subprocess
import sys


def list_printers() -> list[str]:
    """Return installed printer names (up to 20, max 100 chars each) using safe subprocess args."""
    if sys.platform != "win32":
        return []

    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-Printer | Select-Object -ExpandProperty Name",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
            shell=False,
        )
        if completed.returncode != 0:
            return []
        printers: list[str] = []
        seen: set[str] = set()
        for line in completed.stdout.splitlines():
            name = line.strip()[:100]
            if name and name not in seen:
                seen.add(name)
                printers.append(name)
            if len(printers) >= 20:
                break
        return printers
    except Exception:
        return []
