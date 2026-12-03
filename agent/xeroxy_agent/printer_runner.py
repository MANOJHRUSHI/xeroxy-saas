from pathlib import Path
import re
import subprocess

from xeroxy_agent.config import ConfigError

DEFAULT_MAX_COPIES = 100
PAGE_RANGE_PATTERN = re.compile(r"^\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*$")
MAX_PAGE_RANGE_LENGTH = 100


class PrintExecutionError(RuntimeError):
    """Raised when SumatraPDF printing fails, printer is missing, or print params are unsafe."""


def validate_page_range(page_range: str) -> str:
    """Validate page range strictly (digits, commas, dashes only, <= 100 chars)."""
    cleaned = (page_range or "").strip()
    if not cleaned or cleaned.upper() == "ALL":
        return ""
    if len(cleaned) > MAX_PAGE_RANGE_LENGTH:
        raise PrintExecutionError(
            f"Page range exceeds maximum length of {MAX_PAGE_RANGE_LENGTH} characters."
        )
    if not PAGE_RANGE_PATTERN.fullmatch(cleaned):
        raise PrintExecutionError(
            f"Invalid page range '{page_range}': only digits, commas, and dashes are allowed."
        )
    for part in cleaned.split(","):
        if "-" in part:
            start_s, end_s = part.split("-", 1)
            start, end = int(start_s), int(end_s)
            if start < 1 or end < start:
                raise PrintExecutionError(f"Invalid page range segment '{part}'.")
        else:
            if int(part) < 1:
                raise PrintExecutionError(f"Invalid page number '{part}'.")
    return cleaned


def build_sumatra_print_command(
    *,
    sumatra_path: str,
    printer_name: str,
    pdf_path: Path,
    copies: int = 1,
    max_copies: int = DEFAULT_MAX_COPIES,
    color_mode: str = "BW",
    duplex_mode: str = "SINGLE",
    page_range: str = "ALL",
) -> list[str]:
    """Build SumatraPDF CLI argument list safely with strict page range and copies cap."""
    safe_copies = min(max(1, int(copies)), max(1, int(max_copies)))
    safe_range = validate_page_range(page_range)

    settings_parts = [
        f"{safe_copies}x",
        "color" if str(color_mode).upper() == "COLOR" else "monochrome",
    ]
    if str(duplex_mode).upper() == "DOUBLE":
        settings_parts.append("duplex")
    if safe_range:
        settings_parts.append(safe_range)

    return [
        sumatra_path,
        "-print-to",
        printer_name,
        "-silent",
        "-print-settings",
        ",".join(settings_parts),
        str(pdf_path),
    ]


def print_pdf(
    *,
    sumatra_path: str,
    printer_name: str,
    pdf_path: Path,
    copies: int = 1,
    max_copies: int = DEFAULT_MAX_COPIES,
    color_mode: str = "BW",
    duplex_mode: str = "SINGLE",
    page_range: str = "ALL",
) -> None:
    exe = Path(sumatra_path)
    if not sumatra_path or not exe.is_file():
        raise ConfigError(
            f"SumatraPDF executable not found at '{sumatra_path}'. Install SumatraPDF or configure path."
        )
    if not printer_name or not printer_name.strip():
        raise PrintExecutionError("No target printer configured.")
    if not pdf_path.is_file():
        raise PrintExecutionError(f"PDF file to print not found: {pdf_path}")

    cmd = build_sumatra_print_command(
        sumatra_path=str(exe),
        printer_name=printer_name.strip(),
        pdf_path=pdf_path,
        copies=copies,
        max_copies=max_copies,
        color_mode=color_mode,
        duplex_mode=duplex_mode,
        page_range=page_range,
    )
    subprocess.run(
        cmd,
        check=True,
        shell=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
