from io import BytesIO
import logging
from pathlib import Path
from unittest.mock import MagicMock

from PIL import Image
import pytest

from xeroxy_agent.cli import main as cli_main
from xeroxy_agent.config import AgentConfig, ConfigError, TokenStore, validate_server_url
from xeroxy_agent.converter import convert_to_pdf
from xeroxy_agent.logging_utils import TokenRedactingFilter, setup_logging
from xeroxy_agent.printer_runner import build_sumatra_print_command
from xeroxy_agent.state import AgentStateStore
from xeroxy_agent.worker import AgentRunner


class FakeKeyringBackend:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))


def test_pairing_saves_token_in_keyring_never_plaintext_and_never_logged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("XEROXY_AGENT_DATA_DIR", str(tmp_path))
    fake_kr = FakeKeyringBackend()
    monkeypatch.setattr("xeroxy_agent.config.keyring", fake_kr)

    secret_token = "xry_dev_super_secret_token_value_12345"

    def fake_pair(self, pairing_code: str) -> dict:
        assert pairing_code == "PAIR-CODE-99"
        return {
            "device_id": "dev-uuid-1",
            "device_code": "DEV-AABBCCDD",
            "name": "Shop PC",
            "shop_id": "shop-uuid-1",
            "device_token": secret_token,
        }

    monkeypatch.setattr("xeroxy_agent.client.AgentApiClient.pair", fake_pair)

    logger = setup_logging(tmp_path / "logs")
    logger.info("Test log line containing Bearer %s", secret_token)

    exit_code = cli_main(["pair", "--server-url", "https://api.xeroxy.test", "--pairing-code", "PAIR-CODE-99"])
    assert exit_code == 0

    # Token is in keyring, never in config.json, stdout, or log file
    assert fake_kr.get_password("xeroxy-agent", "device_token") == secret_token
    config_text = (tmp_path / "config.json").read_text(encoding="utf-8")
    assert secret_token not in config_text
    assert secret_token not in capsys.readouterr().out
    log_text = (tmp_path / "logs" / "agent.log").read_text(encoding="utf-8")
    assert secret_token not in log_text

    # Non-localhost HTTP rejected
    with pytest.raises(ConfigError):
        validate_server_url("http://shop.example.com")
    assert validate_server_url("http://localhost:8000") == "http://localhost:8000"


def test_convert_docx_via_libreoffice_and_image_via_pillow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lo_exe = tmp_path / "soffice.exe"
    lo_exe.write_text("stub", encoding="utf-8")

    in_dir = tmp_path / "in"
    out_dir = tmp_path / "out"
    in_dir.mkdir()
    out_dir.mkdir()

    # 1. DOCX conversion invokes LibreOffice headless with arg list (never shell=True)
    docx_file = in_dir / "random123.docx"
    docx_file.write_bytes(b"PK\x03\x04fake-docx")
    calls: list[tuple[list[str], bool]] = []

    def fake_run(cmd, *, check=False, shell=False, **kwargs):
        calls.append((list(cmd), shell))
        (out_dir / "random123.pdf").write_bytes(b"%PDF-1.4\n%%EOF")
        return MagicMock(returncode=0)

    monkeypatch.setattr("xeroxy_agent.converter.subprocess.run", fake_run)

    converted_pdf = convert_to_pdf(docx_file, out_dir, libreoffice_path=str(lo_exe))
    assert converted_pdf.exists()
    assert len(calls) == 1
    cmd, shell_flag = calls[0]
    assert shell_flag is False
    assert cmd[0] == str(lo_exe)
    assert "--headless" in cmd
    assert "--convert-to" in cmd and "pdf" in cmd

    # 2. Image (PNG) converts via Pillow into a real PDF file
    img_file = in_dir / "photo.png"
    Image.new("RGB", (100, 100), color="blue").save(img_file, format="PNG")
    img_pdf = convert_to_pdf(img_file, out_dir, libreoffice_path=str(lo_exe))
    assert img_pdf.exists()
    assert img_pdf.suffix == ".pdf"
    assert img_pdf.read_bytes().startswith(b"%PDF-")


def test_sumatra_print_command_list_copies_color_and_page_range(tmp_path: Path) -> None:
    sumatra = tmp_path / "SumatraPDF.exe"
    sumatra.write_text("stub", encoding="utf-8")
    pdf_path = tmp_path / "safe_uuid_name.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n%%EOF")

    cmd_color = build_sumatra_print_command(
        sumatra_path=str(sumatra),
        printer_name="HP LaserJet Pro",
        pdf_path=pdf_path,
        copies=3,
        color_mode="COLOR",
        duplex_mode="DOUBLE",
        page_range="1-4,6",
    )
    assert isinstance(cmd_color, list)
    assert cmd_color[0] == str(sumatra)
    assert "-print-to" in cmd_color and "HP LaserJet Pro" in cmd_color
    assert "-silent" in cmd_color
    assert "-print-settings" in cmd_color
    settings_val = cmd_color[cmd_color.index("-print-settings") + 1]
    assert "3x" in settings_val
    assert "color" in settings_val
    assert "1-4,6" in settings_val
    assert cmd_color[-1] == str(pdf_path)

    cmd_bw = build_sumatra_print_command(
        sumatra_path=str(sumatra),
        printer_name="HP LaserJet Pro",
        pdf_path=pdf_path,
        copies=1,
        color_mode="BW",
        duplex_mode="SINGLE",
        page_range="ALL",
    )
    bw_settings = cmd_bw[cmd_bw.index("-print-settings") + 1]
    assert "1x" in bw_settings
    assert "monochrome" in bw_settings
    assert "ALL" not in bw_settings


def test_worker_loop_picks_job_cleans_temp_on_failure_and_avoids_duplicate_print(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sumatra = tmp_path / "SumatraPDF.exe"
    sumatra.write_text("stub", encoding="utf-8")
    lo_exe = tmp_path / "soffice.exe"
    lo_exe.write_text("stub", encoding="utf-8")

    cfg = AgentConfig(
        server_url="https://api.xeroxy.test",
        default_printer="OfficePrinter",
        sumatra_pdf_path=str(sumatra),
        libreoffice_path=str(lo_exe),
        data_dir=tmp_path / "data",
    )
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    state = AgentStateStore(cfg.data_dir / "state.json")

    monkeypatch.setattr("xeroxy_agent.worker.list_printers", lambda: ["OfficePrinter"])

    temp_dirs_seen: list[Path] = []
    printed_cmds: list[list[str]] = []
    reported_results: list[tuple[str, str, str | None]] = []

    class FakeApiClient:
        def __init__(self) -> None:
            self.jobs = [
                {
                    "job_id": "job-1",
                    "job_code": "JOB-1",
                    "files": [
                        {
                            "id": "item-1",
                            "name": "secret ../../customer_filename.pdf",
                            "download_path": "/agent/jobs/job-1/files/item-1",
                            "copies": 2,
                            "color_mode": "COLOR",
                            "duplex_mode": "SINGLE",
                            "paper_size": "A4",
                            "page_range": "1-2",
                        }
                    ],
                },
                # Duplicate job-1 returned before result was accepted must NOT print again
                {
                    "job_id": "job-1",
                    "job_code": "JOB-1",
                    "files": [
                        {
                            "id": "item-1",
                            "name": "secret ../../customer_filename.pdf",
                            "download_path": "/agent/jobs/job-1/files/item-1",
                            "copies": 2,
                            "color_mode": "COLOR",
                            "duplex_mode": "SINGLE",
                            "paper_size": "A4",
                            "page_range": "1-2",
                        }
                    ],
                },
            ]
            self.fail_first_report = True

        def heartbeat(self, printers: list[str], selected_printer: str | None = None) -> None:
            return None

        def get_next_job(self) -> dict | None:
            return self.jobs.pop(0) if self.jobs else None

        def download_job_file(self, download_path: str, dest_path: Path) -> None:
            temp_dirs_seen.append(dest_path.parent)
            # Customer filename must never be used in dest_path
            assert "customer_filename" not in dest_path.name
            dest_path.write_bytes(b"%PDF-1.4\n%%EOF")

        def report_result(self, job_id: str, status: str, error_message: str | None = None) -> None:
            if self.fail_first_report:
                self.fail_first_report = False
                raise RuntimeError("Temporary network error")
            reported_results.append((job_id, status, error_message))

    def fake_print_pdf(*, sumatra_path: str, printer_name: str, pdf_path: Path, **kwargs) -> None:
        printed_cmds.append([sumatra_path, printer_name, str(pdf_path)])

    monkeypatch.setattr("xeroxy_agent.worker.print_pdf", fake_print_pdf)
    clock = {"t": 100.0}
    monkeypatch.setattr("xeroxy_agent.worker.time.monotonic", lambda: clock["t"])
    monkeypatch.setattr("xeroxy_agent.worker.random.uniform", lambda a, b: 0.0)

    api = FakeApiClient()
    runner = AgentRunner(config=cfg, api_client=api, state_store=state)

    # First iteration: claims job-1, prints ONCE, download temp folder deleted, report fails (stored locally)
    runner.run_once()
    assert len(printed_cmds) == 1
    assert len(temp_dirs_seen) == 1
    assert not temp_dirs_seen[0].exists()
    assert state.has_pending_result("job-1")

    # Advance past 2s backoff: flushes pending report AND if job-1 arrives again it is NOT re-printed
    clock["t"] = 105.0
    runner.run_once()
    assert len(printed_cmds) == 1
    assert ("job-1", "PRINTED", None) in reported_results
    assert not state.has_pending_result("job-1")

    # Test temp cleanup & FAILED report when printing raises or printer is missing
    class FailingPrintApi(FakeApiClient):
        def __init__(self) -> None:
            self.jobs = [
                {
                    "job_id": "job-2",
                    "job_code": "JOB-2",
                    "files": [
                        {
                            "id": "item-2",
                            "name": "doc.pdf",
                            "download_path": "/agent/jobs/job-2/files/item-2",
                            "copies": 1,
                            "color_mode": "BW",
                            "duplex_mode": "SINGLE",
                            "paper_size": "A4",
                            "page_range": "ALL",
                        }
                    ],
                }
            ]
            self.fail_first_report = False

    fail_temp_dirs: list[Path] = []

    class CapturingFailApi(FailingPrintApi):
        def download_job_file(self, download_path: str, dest_path: Path) -> None:
            fail_temp_dirs.append(dest_path.parent)
            super().download_job_file(download_path, dest_path)

    def boom_print(**kwargs):
        raise RuntimeError("Spooler crashed")

    monkeypatch.setattr("xeroxy_agent.worker.print_pdf", boom_print)
    fail_runner = AgentRunner(config=cfg, api_client=CapturingFailApi(), state_store=state)
    fail_runner.run_once()
    assert len(fail_temp_dirs) == 1
    assert not fail_temp_dirs[0].exists()
    assert any(r[0] == "job-2" and r[1] == "FAILED" and "Spooler crashed" in (r[2] or "") for r in reported_results)


def test_worker_reports_failed_when_configured_printer_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sumatra = tmp_path / "SumatraPDF.exe"
    sumatra.write_text("stub", encoding="utf-8")
    lo_exe = tmp_path / "soffice.exe"
    lo_exe.write_text("stub", encoding="utf-8")

    cfg = AgentConfig(
        server_url="https://api.xeroxy.test",
        default_printer="MissingPrinter99",
        sumatra_pdf_path=str(sumatra),
        libreoffice_path=str(lo_exe),
        data_dir=tmp_path / "data",
    )
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    state = AgentStateStore(cfg.data_dir / "state.json")

    monkeypatch.setattr("xeroxy_agent.worker.list_printers", lambda: ["OtherPrinter"])

    reported: list[tuple[str, str, str | None]] = []

    class MissingPrinterApi:
        def __init__(self) -> None:
            self.served = False

        def heartbeat(self, printers: list[str], selected_printer: str | None = None) -> None:
            return None

        def get_next_job(self) -> dict | None:
            if self.served:
                return None
            self.served = True
            return {
                "job_id": "job-missing-printer",
                "job_code": "JOB-MP",
                "files": [
                    {
                        "id": "item-mp",
                        "name": "test.pdf",
                        "download_path": "/agent/jobs/job-missing-printer/files/item-mp",
                        "copies": 1,
                        "color_mode": "BW",
                        "duplex_mode": "SINGLE",
                        "paper_size": "A4",
                        "page_range": "ALL",
                    }
                ],
            }

        def report_result(self, job_id: str, status: str, error_message: str | None = None) -> None:
            reported.append((job_id, status, error_message))

    runner = AgentRunner(config=cfg, api_client=MissingPrinterApi(), state_store=state)
    runner.run_once()
    assert len(reported) == 1
    assert reported[0][0] == "job-missing-printer"
    assert reported[0][1] == "FAILED"
    assert "missing" in (reported[0][2] or "").lower()
