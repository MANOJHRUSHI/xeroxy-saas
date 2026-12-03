from pathlib import Path
import subprocess

from xeroxy_agent.config import ConfigError


class PrintExecutionError(RuntimeError):
    """Raised when SumatraPDF printing fails or printer is missing."""


def build_sumatra_print_command(
    *,
    sumatra_path: str,
    printer_name: str,
    pdf_path: Path,
    copies: int = 1,
    color_mode: str = "BW",
    duplex_mode: str = "SINGLE",
    page_range: str = "ALL",
) -> list[str]:
    """Build SumatraPDF CLI argument list safely without shell string interpolation."""
    settings_parts = [
        f"{max(1, int(copies))}x",
        "color" if str(color_mode).upper() == "COLOR" else "monochrome",
    ]
    if str(duplex_mode).upper() == "DOUBLE":
        settings_parts.append("duplex")
    cleaned_range = (page_range or "ALL").strip()
    if cleaned_range and cleaned_range.upper() != "ALL":
        settings_parts.append(cleaned_range)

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
