from pathlib import Path
import subprocess
import uuid

from PIL import Image

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
OFFICE_EXTENSIONS = {".doc", ".docx"}


class ConversionError(RuntimeError):
    """Raised when converting a print job file to PDF fails."""


def convert_to_pdf(input_path: Path, output_dir: Path, *, libreoffice_path: str) -> Path:
    """Return a PDF Path ready for SumatraPDF printing, converting DOC/DOCX or images if needed."""
    ext = input_path.suffix.lower()
    if ext == ".pdf":
        return input_path

    if ext in IMAGE_EXTENSIONS:
        out_pdf = output_dir / f"{uuid.uuid4().hex}.pdf"
        with Image.open(input_path) as img:
            rgb = img.convert("RGB")
            rgb.save(out_pdf, "PDF", resolution=100.0)
        return out_pdf

    if ext in OFFICE_EXTENSIONS:
        lo_exe = Path(libreoffice_path)
        if not libreoffice_path or not lo_exe.is_file():
            raise ConversionError(
                f"LibreOffice executable not found at '{libreoffice_path}' for {ext} conversion."
            )
        cmd = [
            str(lo_exe),
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf",
            "--outdir",
            str(output_dir),
            str(input_path),
        ]
        subprocess.run(
            cmd,
            check=True,
            shell=False,
            capture_output=True,
            text=True,
            timeout=120,
        )
        expected_pdf = output_dir / f"{input_path.stem}.pdf"
        if not expected_pdf.is_file():
            raise ConversionError(f"LibreOffice did not produce PDF output for {input_path.name}.")
        return expected_pdf

    raise ConversionError(f"Unsupported file extension for printing: '{ext}'.")
