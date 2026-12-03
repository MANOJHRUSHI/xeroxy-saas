from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid
import warnings

from PIL import Image

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
OFFICE_EXTENSIONS = {".doc", ".docx"}
MAX_IMAGE_PIXELS = 25_000_000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


class ConversionError(RuntimeError):
    """Raised when converting a print job file to PDF fails or exceeds safety limits."""


def convert_to_pdf(input_path: Path, output_dir: Path, *, libreoffice_path: str) -> Path:
    """Return a PDF Path ready for SumatraPDF printing, converting DOC/DOCX or images safely."""
    ext = input_path.suffix.lower()
    if ext == ".pdf":
        return input_path

    if ext in IMAGE_EXTENSIONS:
        out_pdf = output_dir / f"{uuid.uuid4().hex}.pdf"
        previous_max = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(input_path) as img:
                    if (img.width * img.height) > MAX_IMAGE_PIXELS:
                        raise ConversionError(
                            f"Image dimensions ({img.width}x{img.height}) exceed safe limit of {MAX_IMAGE_PIXELS} pixels."
                        )
                    rgb = img.convert("RGB")
                    rgb.save(out_pdf, "PDF", resolution=100.0)
        except ConversionError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning, Exception) as exc:
            raise ConversionError(f"Could not safely convert image to PDF: {exc}") from exc
        finally:
            Image.MAX_IMAGE_PIXELS = previous_max
        return out_pdf

    if ext in OFFICE_EXTENSIONS:
        lo_exe = Path(libreoffice_path)
        if not libreoffice_path or not lo_exe.is_file():
            raise ConversionError(
                f"LibreOffice executable not found at '{libreoffice_path}' for {ext} conversion."
            )
        profile_dir = Path(tempfile.mkdtemp(prefix="xeroxy_lo_profile_"))
        try:
            cmd = [
                str(lo_exe),
                f"-env:UserInstallation={profile_dir.resolve().as_uri()}",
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
                raise ConversionError(
                    f"LibreOffice did not produce PDF output for {input_path.name}."
                )
            return expected_pdf
        finally:
            shutil.rmtree(profile_dir, ignore_errors=True)

    raise ConversionError(f"Unsupported file extension for printing: '{ext}'.")
