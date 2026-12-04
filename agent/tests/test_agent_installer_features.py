import json
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

from xeroxy_agent.build_config import load_build_config
from xeroxy_agent.client import AgentApiClient, AgentAuthError, AgentPermanentApiError, AgentTransientError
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
from xeroxy_agent.updater import (
    check_for_update,
    compare_versions,
    download_installer,
    is_update_available,
    parse_version,
)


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
    assert is_update_available("0.1.0", "0.2.0", valid_url) is True
    assert is_update_available("0.2.0", "0.2.0", valid_url) is False
    assert is_update_available("0.3.0", "0.2.0", valid_url) is False
    assert is_update_available("0.1.0", "0.2.0", None) is False
    assert is_update_available("0.1.0", "0.2.0", "http://insecure.example.com/setup.exe") is False


def test_check_for_update_and_download_installer(tmp_path: Path) -> None:
    installer_bytes = b"MZ-fake-setup-exe"
    download_url = "https://cdn.xeroxy.test/agent-releases/Xeroxy-Agent-Setup.exe"

    def api_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/agent/version"
        return httpx.Response(
            200,
            json={"latest_version": "0.2.0", "download_url": download_url},
        )

    info = check_for_update(
        "https://api.xeroxy.test",
        "0.1.0",
        transport=httpx.MockTransport(api_handler),
    )
    assert info.update_available is True
    assert info.latest_version == "0.2.0"
    assert info.download_url == download_url

    seen_auth_headers: list[str | None] = []

    def cdn_handler(request: httpx.Request) -> httpx.Response:
        seen_auth_headers.append(request.headers.get("Authorization"))
        return httpx.Response(
            200,
            content=installer_bytes,
            headers={"content-length": str(len(installer_bytes))},
        )

    setup_path = download_installer(
        download_url,
        dest_dir=tmp_path,
        transport=httpx.MockTransport(cdn_handler),
    )
    assert setup_path.name == "Xeroxy-Agent-Setup.exe"
    assert setup_path.read_bytes() == installer_bytes
    assert seen_auth_headers == [None]


def test_build_config_and_config_loading_and_bundled_sumatra_priority(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_json = tmp_path / "build_config.json"
    cfg_json.write_text(
        json.dumps({"default_server_url": "https://prod.xeroxy.example/"}),
        encoding="utf-8",
    )
    loaded = load_build_config(cfg_json)
    assert loaded.default_server_url == "https://prod.xeroxy.example"

    monkeypatch.setenv("XEROXY_AGENT_DEFAULT_SERVER_URL", "https://override.xeroxy.example/")
    overridden = load_build_config(cfg_json)
    assert overridden.default_server_url == "https://override.xeroxy.example"
    monkeypatch.delenv("XEROXY_AGENT_DEFAULT_SERVER_URL")

    # Config persistence & effective server URL fallback
    data_dir = tmp_path / "agent_data"
    fresh = AgentConfig.load(data_dir=data_dir)
    assert fresh.server_url == ""
    monkeypatch.setattr(
        "xeroxy_agent.service.load_build_config",
        lambda: loaded,
    )
    assert get_effective_server_url(fresh) == "https://prod.xeroxy.example"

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

    # printer_runner.print_pdf also executes bundled SumatraPDF first
    pdf_file = tmp_path / "sample.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%%EOF")
    executed_cmds: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        executed_cmds.append(list(cmd))
        return MagicMock(returncode=0)

    monkeypatch.setattr("xeroxy_agent.printer_runner.subprocess.run", fake_run)
    print_pdf(
        sumatra_path=str(system_sumatra),
        printer_name="Counter Printer",
        pdf_path=pdf_file,
    )
    assert executed_cmds[0][0] == str(bundled_sumatra)

    # Removing bundled copy falls back cleanly to configured/system SumatraPDF
    bundled_sumatra.unlink()
    assert resolve_sumatra_executable(str(system_sumatra)) == system_sumatra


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

    # Reject blank pairing code
    with pytest.raises(ConfigError, match="pairing code"):
        pair_device(
            server_url="https://api.xeroxy.example",
            pairing_code="   ",
            data_dir=data_dir,
        )

    # Settings printer update
    updated = update_default_printer("Canon LBP2900", data_dir=data_dir)
    assert updated.default_printer == "Canon LBP2900"

    # Unpair removes keyring credential & resets device metadata
    unpaired = unpair_device(data_dir=data_dir)
    assert unpaired.device_id is None
    assert unpaired.device_code is None
    assert fake_kr.get_password("xeroxy-agent", "device_token") is None

    # Plain-language error formatting (never stack traces)
    assert "expired" in format_user_error(AgentPermanentApiError(400, "Pairing code expired.")).lower()
    assert "internet" in format_user_error(AgentTransientError("ConnectError: timed out")).lower()
    assert "disconnected" in format_user_error(AgentAuthError(401, "Revoked")).lower()
    assert "sumatrapdf" in format_user_error(ConfigError("SumatraPDF missing")).lower()
    generic = format_user_error(RuntimeError("Traceback (most recent call last): internal bug"))
    assert "Traceback" not in generic
