import hashlib
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import MagicMock

import httpx
import pytest

from xeroxy_agent.build_config import load_build_config
from xeroxy_agent.cli import main as cli_main
from xeroxy_agent.client import (
    AgentApiClient,
    AgentAuthError,
    AgentPermanentApiError,
    AgentTransientError,
)
from xeroxy_agent.config import (
    AgentConfig,
    ConfigError,
    resolve_sumatra_candidates,
    resolve_sumatra_executable,
)
from xeroxy_agent.errors import format_user_error
from xeroxy_agent.printer_runner import print_pdf
from xeroxy_agent.service import (
    get_effective_server_url,
    pair_device,
    unpair_device,
    update_default_printer,
)
from xeroxy_agent.single_instance import (
    ERROR_ALREADY_EXISTS,
    SW_RESTORE,
    acquire_single_instance,
)
from xeroxy_agent.state import AgentStateStore
from xeroxy_agent.updater import (
    UpdateBlockedByPrintJobError,
    UpdateVerificationError,
    can_apply_update,
    check_for_update,
    compare_versions,
    download_installer,
    is_update_available,
    launch_installer,
    parse_version,
)
from xeroxy_agent.worker import AgentRunner


class FakeKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        self.store.pop((service, username), None)


def test_version_compare_and_update_availability() -> None:
    assert parse_version("0.1.0") == (0, 1, 0)
    assert parse_version("v1.2.10") == (1, 2, 10)

    assert compare_versions("0.2.0", "0.1.9") == 1
    assert compare_versions("0.1.9", "0.2.0") == -1
    assert compare_versions("1.2", "1.2.0") == 0
    assert compare_versions("v0.2.1", "0.2.0") == 1

    valid_url = "https://example.supabase.co/storage/v1/object/public/agent-releases/Xeroxy-Agent-Setup.exe"
    valid_sha = "a" * 64
    assert is_update_available("0.1.0", "0.2.0", valid_url, valid_sha) is True
    assert is_update_available("0.2.0", "0.2.0", valid_url, valid_sha) is False
    assert is_update_available("0.3.0", "0.2.0", valid_url, valid_sha) is False
    assert is_update_available("0.1.0", "0.2.0", None, valid_sha) is False
    assert is_update_available("0.1.0", "0.2.0", valid_url, None) is False
    assert is_update_available("0.1.0", "0.2.0", "http://insecure.example.com/setup.exe", valid_sha) is False


def test_check_for_update_verifies_sha256_and_blocks_while_printing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    installer_bytes = b"MZ-verified-setup-exe"
    expected_sha256 = hashlib.sha256(installer_bytes).hexdigest()
    download_url = "https://cdn.xeroxy.test/agent-releases/Xeroxy-Agent-Setup.exe"

    def api_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/agent/version"
        return httpx.Response(
            200,
            json={
                "latest_version": "0.2.0",
                "download_url": download_url,
                "download_sha256": expected_sha256.upper(),
            },
        )

    info = check_for_update(
        "https://api.xeroxy.test",
        "0.1.0",
        transport=httpx.MockTransport(api_handler),
    )
    assert info.update_available is True
    assert info.latest_version == "0.2.0"
    assert info.download_url == download_url
    assert info.download_sha256 == expected_sha256

    seen_auth_headers: list[str | None] = []

    def cdn_handler(request: httpx.Request) -> httpx.Response:
        seen_auth_headers.append(request.headers.get("Authorization"))
        return httpx.Response(
            200,
            content=installer_bytes,
            headers={"content-length": str(len(installer_bytes))},
        )

    # Matching checksum succeeds
    setup_path = download_installer(
        download_url,
        expected_sha256=expected_sha256,
        dest_dir=tmp_path / "good",
        transport=httpx.MockTransport(cdn_handler),
    )
    assert setup_path.name == "Xeroxy-Agent-Setup.exe"
    assert setup_path.read_bytes() == installer_bytes
    assert seen_auth_headers == [None]

    # Checksum mismatch deletes file and refuses to return/run installer
    bad_dir = tmp_path / "bad"
    with pytest.raises(UpdateVerificationError, match="checksum"):
        download_installer(
            download_url,
            expected_sha256="f" * 64,
            dest_dir=bad_dir,
            transport=httpx.MockTransport(cdn_handler),
        )
    assert not (bad_dir / "Xeroxy-Agent-Setup.exe").exists()

    # Do not launch update while a print job is actively printing
    sumatra = tmp_path / "SumatraPDF.exe"
    sumatra.write_text("stub", encoding="utf-8")
    cfg = AgentConfig(
        server_url="https://api.xeroxy.test",
        default_printer="Counter Printer",
        sumatra_pdf_path=str(sumatra),
        data_dir=tmp_path / "data",
    )
    runner = AgentRunner(
        config=cfg,
        api_client=AgentApiClient(cfg.server_url),
        state_store=AgentStateStore(cfg.state_path),
    )
    assert can_apply_update(runner) is True
    runner.is_printing.set()
    assert can_apply_update(runner) is False

    popen_calls: list[list[str]] = []
    monkeypatch.setattr("xeroxy_agent.updater.subprocess.Popen", lambda cmd, **kw: popen_calls.append(cmd))
    with pytest.raises(UpdateBlockedByPrintJobError):
        launch_installer(setup_path, runner=runner)
    assert popen_calls == []

    runner.is_printing.clear()
    launch_installer(setup_path, runner=runner)
    assert popen_calls == [[str(setup_path)]]


def test_build_config_utf8_bom_and_build_script_server_url_no_bom(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Reading UTF-8 with BOM succeeds via utf-8-sig
    bom_cfg = tmp_path / "bom_build_config.json"
    bom_payload = json.dumps({"default_server_url": "https://bom.xeroxy.example/"}).encode("utf-8")
    bom_cfg.write_bytes(b"\xef\xbb\xbf" + bom_payload)
    loaded_bom = load_build_config(bom_cfg)
    assert loaded_bom.default_server_url == "https://bom.xeroxy.example"

    # 2. build_installer.ps1 writes UTF-8 WITHOUT BOM and honors -ServerUrl from any folder
    if sys.platform == "win32":
        agent_dir = Path(__file__).resolve().parents[1]
        script_path = agent_dir / "build_installer.ps1"
        out_cfg = tmp_path / "out_build_config.json"
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
                "-ServerUrl",
                "https://prod-api.xeroxy.example/",
                "-ConfigOnlyOut",
                str(out_cfg),
            ],
            cwd=str(tmp_path),
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        raw_bytes = out_cfg.read_bytes()
        assert not raw_bytes.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM must not be written"
        assert load_build_config(out_cfg).default_server_url == "https://prod-api.xeroxy.example"

    monkeypatch.setenv("XEROXY_AGENT_DEFAULT_SERVER_URL", "https://override.xeroxy.example/")
    overridden = load_build_config(bom_cfg)
    assert overridden.default_server_url == "https://override.xeroxy.example"
    monkeypatch.delenv("XEROXY_AGENT_DEFAULT_SERVER_URL")


def test_config_loading_and_bundled_sumatra_priority_and_no_silent_printer_autopick(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "agent_data"
    fresh = AgentConfig.load(data_dir=data_dir)
    assert fresh.server_url == ""

    loaded = load_build_config()
    assert loaded.default_server_url.startswith("https://")
    assert get_effective_server_url(fresh) == loaded.default_server_url

    # Bundled SumatraPDF in app folder takes priority over configured/system SumatraPDF
    bundle_dir = tmp_path / "app_bundle"
    bundle_dir.mkdir()
    bundled_sumatra = bundle_dir / "SumatraPDF.exe"
    bundled_sumatra.write_text("bundled", encoding="utf-8")

    system_sumatra = tmp_path / "system" / "SumatraPDF.exe"
    system_sumatra.parent.mkdir()
    system_sumatra.write_text("system", encoding="utf-8")

    monkeypatch.setattr("xeroxy_agent.config.get_bundle_roots", lambda: [bundle_dir])
    candidates = resolve_sumatra_candidates(str(system_sumatra))
    assert candidates[0] == bundled_sumatra
    assert resolve_sumatra_executable(str(system_sumatra)) == bundled_sumatra

    pdf_file = tmp_path / "sample.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%%EOF")
    executed_cmds: list[list[str]] = []
    monkeypatch.setattr(
        "xeroxy_agent.printer_runner.subprocess.run",
        lambda cmd, **kwargs: executed_cmds.append(list(cmd)) or MagicMock(returncode=0),
    )
    print_pdf(
        sumatra_path=str(system_sumatra),
        printer_name="Counter Printer",
        pdf_path=pdf_file,
    )
    assert executed_cmds[0][0] == str(bundled_sumatra)

    # Removing bundled copy falls back cleanly to configured/system SumatraPDF
    bundled_sumatra.unlink()
    assert resolve_sumatra_executable(str(system_sumatra)) == system_sumatra

    # Missing default_printer does NOT silently auto-pick first installed printer
    fake_kr = FakeKeyring()
    fake_kr.set_password("xeroxy-agent", "device_token", "xry_dev_tok")
    monkeypatch.setattr("xeroxy_agent.config.keyring", fake_kr)
    monkeypatch.setenv("XEROXY_AGENT_DATA_DIR", str(data_dir))
    monkeypatch.setattr("xeroxy_agent.cli.list_printers", lambda: ["ShouldNotAutoPick"])

    cfg_no_printer = AgentConfig(
        server_url="https://api.xeroxy.test",
        default_printer=None,
        sumatra_pdf_path=str(system_sumatra),
        data_dir=data_dir,
    )
    cfg_no_printer.save()
    exit_code = cli_main(["run"])
    assert exit_code == 2
    assert AgentConfig.load(data_dir=data_dir).default_printer is None


def test_single_instance_mutex_checks_already_exists_and_focuses_window() -> None:
    closed_handles: list[int] = []
    window_calls: list[tuple[str, object]] = []

    fake_kernel32 = MagicMock()
    fake_kernel32.CreateMutexW.return_value = 9001
    fake_kernel32.CloseHandle.side_effect = lambda h: closed_handles.append(h)

    fake_user32 = MagicMock()
    fake_user32.FindWindowW.return_value = 4242
    fake_user32.ShowWindow.side_effect = lambda hwnd, cmd: window_calls.append(("ShowWindow", (hwnd, cmd)))
    fake_user32.SetForegroundWindow.side_effect = lambda hwnd: window_calls.append(("SetForeground", hwnd))

    # First launch acquires handle cleanly
    first = acquire_single_instance(
        "XeroxyPrintAgentMutex",
        "Xeroxy Print Agent",
        kernel32=fake_kernel32,
        user32=fake_user32,
        get_last_error=lambda: 0,
    )
    assert first.already_running is False
    assert first.handle == 9001
    first.release()
    assert closed_handles == [9001]

    # Second launch sees ERROR_ALREADY_EXISTS (183), closes dup handle, focuses existing window
    closed_handles.clear()
    second = acquire_single_instance(
        "XeroxyPrintAgentMutex",
        "Xeroxy Print Agent",
        kernel32=fake_kernel32,
        user32=fake_user32,
        get_last_error=lambda: ERROR_ALREADY_EXISTS,
    )
    assert second.already_running is True
    assert second.handle is None
    assert closed_handles == [9001]
    assert ("ShowWindow", (4242, SW_RESTORE)) in window_calls
    assert ("SetForeground", 4242) in window_calls


def test_gui_independent_pairing_settings_unpair_and_plain_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "agent_data"
    fake_kr = FakeKeyring()
    monkeypatch.setattr("xeroxy_agent.config.keyring", fake_kr)

    secret_token = "xry_dev_pair_secret_987654"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/agent/pair":
            return httpx.Response(
                200,
                json={
                    "device_id": "dev-11",
                    "device_code": "DEV-XYZ9",
                    "name": "Reception PC",
                    "shop_id": "shop-22",
                    "device_token": secret_token,
                },
            )
        return httpx.Response(404)

    result = pair_device(
        server_url="https://api.xeroxy.example",
        pairing_code="PAIR-8899",
        printer="HP LaserJet Pro",
        data_dir=data_dir,
        client_factory=lambda url: AgentApiClient(url, transport=httpx.MockTransport(handler)),
    )
    assert result.device_code == "DEV-XYZ9"
    assert result.config.default_printer == "HP LaserJet Pro"
    assert fake_kr.get_password("xeroxy-agent", "device_token") == secret_token
    assert secret_token not in (data_dir / "config.json").read_text(encoding="utf-8")

    with pytest.raises(ConfigError, match="pairing code"):
        pair_device(
            server_url="https://api.xeroxy.example",
            pairing_code="   ",
            data_dir=data_dir,
        )

    updated = update_default_printer("Canon LBP2900", data_dir=data_dir)
    assert updated.default_printer == "Canon LBP2900"

    unpaired = unpair_device(data_dir=data_dir)
    assert unpaired.device_id is None
    assert unpaired.device_code is None
    assert fake_kr.get_password("xeroxy-agent", "device_token") is None

    assert "expired" in format_user_error(AgentPermanentApiError(400, "Pairing code expired.")).lower()
    assert "internet" in format_user_error(AgentTransientError("ConnectError: timed out")).lower()
    assert "disconnected" in format_user_error(AgentAuthError(401, "Revoked")).lower()
    assert "sumatrapdf" in format_user_error(ConfigError("SumatraPDF missing")).lower()
    assert "security verification" in format_user_error(UpdateVerificationError("bad hash")).lower()
    assert "currently printing" in format_user_error(UpdateBlockedByPrintJobError("busy")).lower()
    generic = format_user_error(RuntimeError("Traceback (most recent call last): internal bug"))
    assert "Traceback" not in generic
