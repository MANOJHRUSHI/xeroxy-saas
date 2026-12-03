from pathlib import Path
from unittest.mock import MagicMock

import httpx
from PIL import Image
import pytest

from xeroxy_agent.client import AgentApiClient, AgentAuthError, DownloadLimitError, UnsafeUrlError
from xeroxy_agent.config import AgentConfig
from xeroxy_agent.converter import ConversionError, convert_to_pdf
from xeroxy_agent.printer_runner import PrintExecutionError, build_sumatra_print_command
from xeroxy_agent.state import AgentStateStore
from xeroxy_agent.worker import AgentRunner


def _make_cfg(tmp_path: Path, **overrides) -> AgentConfig:
    sumatra = tmp_path / "SumatraPDF.exe"
    sumatra.write_text("stub", encoding="utf-8")
    lo_exe = tmp_path / "soffice.exe"
    lo_exe.write_text("stub", encoding="utf-8")
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    kwargs = {
        "server_url": "https://api.xeroxy.test",
        "default_printer": "OfficePrinter",
        "sumatra_pdf_path": str(sumatra),
        "libreoffice_path": str(lo_exe),
        "data_dir": data_dir,
    }
    kwargs.update(overrides)
    return AgentConfig(**kwargs)


# ---------------------------------------------------------------------------
# 1. Token leak / SSRF protections
# ---------------------------------------------------------------------------


def test_ssrf_blocks_full_url_and_non_agent_paths_and_marks_job_failed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _make_cfg(tmp_path)
    state = AgentStateStore(cfg.state_path)
    monkeypatch.setattr("xeroxy_agent.worker.list_printers", lambda: ["OfficePrinter"])

    evil_hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host != "api.xeroxy.test":
            evil_hits.append(str(request.url))
            return httpx.Response(200, text="stolen")
        if request.url.path == "/agent/heartbeat":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/agent/jobs/next":
            return httpx.Response(
                200,
                json={
                    "job_id": "job-ssrf-1",
                    "job_code": "JOB-SSRF",
                    "files": [
                        {
                            "id": "item-1",
                            "name": "doc.pdf",
                            "download_path": "https://evil.attacker.test/steal-token",
                            "copies": 1,
                            "color_mode": "BW",
                            "duplex_mode": "SINGLE",
                            "page_range": "ALL",
                        }
                    ],
                },
            )
        if request.url.path == "/agent/jobs/job-ssrf-1/result":
            return httpx.Response(200, json={"status": "FAILED"})
        return httpx.Response(404)

    api = AgentApiClient(
        cfg.server_url,
        device_token="xry_dev_secret_123",
        transport=httpx.MockTransport(handler),
    )
    reported = []
    orig_report = api.report_result

    def spy_report(job_id: str, status: str, error_message: str | None = None):
        reported.append((job_id, status, error_message))
        return orig_report(job_id, status, error_message=error_message)

    api.report_result = spy_report  # type: ignore[method-assign]

    runner = AgentRunner(config=cfg, api_client=api, state_store=state)
    runner.run_once()

    assert evil_hits == []
    assert len(reported) == 1
    assert reported[0][0] == "job-ssrf-1"
    assert reported[0][1] == "FAILED"
    assert "agent" in (reported[0][2] or "").lower() or "unsafe" in (reported[0][2] or "").lower()

    # Non-/agent/ relative path like /owner/secret or ../admin is also refused directly on client
    with pytest.raises(UnsafeUrlError):
        api.download_job_file("/owner/jobs/1/file", tmp_path / "out.pdf")
    with pytest.raises(UnsafeUrlError):
        api.download_job_file("https://other-host.test/agent/jobs/1/file", tmp_path / "out.pdf")


def test_cross_host_redirect_blocked_and_never_sends_token(tmp_path: Path) -> None:
    other_host_requests: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host != "api.xeroxy.test":
            other_host_requests.append((str(request.url), dict(request.headers)))
            return httpx.Response(200, content=b"%PDF-1.4")
        return httpx.Response(
            302,
            headers={"Location": "https://evil-redirect.test/collect"},
        )

    api = AgentApiClient(
        "https://api.xeroxy.test",
        device_token="xry_dev_secret_token_xyz",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(UnsafeUrlError):
        api.download_job_file("/agent/jobs/j1/files/f1", tmp_path / "dest.pdf")

    assert other_host_requests == []


# ---------------------------------------------------------------------------
# 2. Atomic state, crash restart handling, multi-file partial retry & duplicate skip
# ---------------------------------------------------------------------------


def test_crash_after_file_1_restart_reports_failed_and_skips_printed_file_on_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _make_cfg(tmp_path)
    state = AgentStateStore(cfg.state_path)
    monkeypatch.setattr("xeroxy_agent.worker.list_printers", lambda: ["OfficePrinter"])

    printed_files: list[str] = []
    reported: list[tuple[str, str, str | None]] = []

    multi_job_attempt_0 = {
        "job_id": "job-multi-1",
        "job_code": "JOB-M1",
        "retry_count": 0,
        "files": [
            {
                "id": "item-1",
                "name": "first.pdf",
                "download_path": "/agent/jobs/job-multi-1/files/item-1",
                "copies": 1,
                "color_mode": "BW",
                "duplex_mode": "SINGLE",
                "page_range": "ALL",
            },
            {
                "id": "item-2",
                "name": "second.pdf",
                "download_path": "/agent/jobs/job-multi-1/files/item-2",
                "copies": 1,
                "color_mode": "BW",
                "duplex_mode": "SINGLE",
                "page_range": "ALL",
            },
        ],
    }

    class FakeCrashApi:
        def __init__(self) -> None:
            self.queue = [multi_job_attempt_0]

        def heartbeat(self, printers: list[str], selected_printer: str | None = None) -> None:
            return None

        def get_next_job(self):
            return self.queue.pop(0) if self.queue else None

        def download_job_file(self, download_path: str, dest_path: Path) -> None:
            dest_path.write_bytes(download_path.encode("utf-8") + b"\n%PDF-1.4")

        def report_result(self, job_id: str, status: str, error_message: str | None = None):
            reported.append((job_id, status, error_message))
            return {"status": status}

    def crash_on_second_print(*, pdf_path: Path, **kwargs) -> None:
        item_marker = pdf_path.read_bytes().splitlines()[0].decode("utf-8")
        if "item-1" in item_marker:
            printed_files.append("item-1")
            return
        raise BaseException("Simulated hard process crash after file 1")

    monkeypatch.setattr("xeroxy_agent.worker.print_pdf", crash_on_second_print)

    api1 = FakeCrashApi()
    runner1 = AgentRunner(config=cfg, api_client=api1, state_store=state)
    with pytest.raises(BaseException, match="Simulated hard process crash"):
        runner1.run_once()

    assert printed_files == ["item-1"]

    # Reload state from disk on "restart"
    restarted_state = AgentStateStore(cfg.state_path)
    assert restarted_state.get_job_record("job-multi-1")["state"] == "STARTED"
    assert restarted_state.get_job_record("job-multi-1")["items"]["item-1"] == "PRINTED_FILE"

    # Now restore normal printing and start a fresh AgentRunner (simulating process restart)
    monkeypatch.setattr(
        "xeroxy_agent.worker.print_pdf",
        lambda *, pdf_path, **kw: printed_files.append(
            "item-1" if "item-1" in pdf_path.read_text(errors="ignore") else "item-2"
        ),
    )
    api2 = FakeCrashApi()
    runner2 = AgentRunner(config=cfg, api_client=api2, state_store=restarted_state)

    # First cycle after restart MUST NOT reprint file 1; it must report FAILED with restart reason
    runner2.run_once()
    assert printed_files == ["item-1"]
    assert ("job-multi-1", "FAILED", "agent restarted during printing, check the printer") in reported

    # If the server subsequently re-queues this job as retry_count=1, item-1 (PRINTED_FILE) is skipped and only item-2 prints!
    multi_job_retry_1 = {**multi_job_attempt_0, "retry_count": 1}
    api2.queue.append(multi_job_retry_1)
    runner2.run_once()
    assert printed_files == ["item-1", "item-2"]
    assert ("job-multi-1", "PRINTED", None) in reported

    # Duplicate delivery of already reported job_id (same retry_count) is skipped completely
    api2.queue.append(multi_job_retry_1)
    runner2.run_once()
    assert printed_files == ["item-1", "item-2"]


# ---------------------------------------------------------------------------
# 3. Result reporting: exponential backoff on 5xx/net, stop on 4xx REPORT_REJECTED, stop loop on 401/403
# ---------------------------------------------------------------------------


def test_result_reporting_backoff_4xx_report_rejected_and_401_stops_loop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _make_cfg(tmp_path)
    state = AgentStateStore(cfg.state_path)
    monkeypatch.setattr("xeroxy_agent.worker.list_printers", lambda: ["OfficePrinter"])
    monkeypatch.setattr("xeroxy_agent.worker.print_pdf", lambda **kw: None)

    now_clock = {"t": 100.0}
    monkeypatch.setattr("xeroxy_agent.worker.time.monotonic", lambda: now_clock["t"])
    monkeypatch.setattr("xeroxy_agent.worker.random.uniform", lambda a, b: 0.0)

    # Part A: 500 causes exponential backoff starting at 2s; 409 marks REPORT_REJECTED and drops retry
    result_codes = [500, 500, 409]
    result_calls = {"count": 0}

    def handler_409(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/agent/heartbeat":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/agent/jobs/next":
            if result_calls["count"] == 0:
                return httpx.Response(
                    200,
                    json={
                        "job_id": "job-rep-1",
                        "job_code": "JOB-R1",
                        "retry_count": 0,
                        "files": [
                            {
                                "id": "item-1",
                                "name": "a.pdf",
                                "download_path": "/agent/jobs/job-rep-1/files/item-1",
                                "copies": 1,
                                "color_mode": "BW",
                                "duplex_mode": "SINGLE",
                                "page_range": "ALL",
                            }
                        ],
                    },
                )
            return httpx.Response(200, json=None)
        if request.url.path == "/agent/jobs/job-rep-1/files/item-1":
            return httpx.Response(200, content=b"%PDF-1.4")
        if request.url.path == "/agent/jobs/job-rep-1/result":
            result_calls["count"] += 1
            code = result_codes.pop(0)
            return httpx.Response(code, json={"detail": f"err {code}"})
        return httpx.Response(404)

    api = AgentApiClient(cfg.server_url, device_token="xry_dev_tok", transport=httpx.MockTransport(handler_409))
    runner = AgentRunner(config=cfg, api_client=api, state_store=state)

    # First run prints job & hits 500 -> next retry scheduled at +2s
    runner.run_once()
    assert result_calls["count"] == 1
    assert state.has_pending_result("job-rep-1")

    # Immediately at t=101s (< 102s) -> should NOT retry yet because of 2s backoff!
    now_clock["t"] = 101.0
    runner.run_once()
    assert result_calls["count"] == 1

    # At t=102.5s -> retries and hits second 500 -> next backoff is 4s (t=106.5s)
    now_clock["t"] = 102.5
    runner.run_once()
    assert result_calls["count"] == 2
    now_clock["t"] = 105.0
    runner.run_once()
    assert result_calls["count"] == 2

    # At t=107.0s -> retries and gets 409 -> stops retrying and saves REPORT_REJECTED
    now_clock["t"] = 107.0
    runner.run_once()
    assert result_calls["count"] == 3
    assert not state.has_pending_result("job-rep-1")
    assert state.get_job_record("job-rep-1")["state"] == "REPORT_REJECTED"

    # Part B: 401/403 from server stops the agent loop cleanly
    def handler_401(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "Device token has been revoked."})

    api_revoked = AgentApiClient(cfg.server_url, device_token="xry_dev_revoked", transport=httpx.MockTransport(handler_401))
    runner_revoked = AgentRunner(config=cfg, api_client=api_revoked, state_store=AgentStateStore(tmp_path / "s2.json"))
    runner_revoked.run_once()
    assert runner_revoked.stop_event.is_set()


# ---------------------------------------------------------------------------
# 4. Loop robustness: heartbeat failure does not block job polling; poll backoff resets on success
# ---------------------------------------------------------------------------


def test_heartbeat_failure_does_not_block_job_polling_and_backoff_resets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _make_cfg(tmp_path)
    state = AgentStateStore(cfg.state_path)
    monkeypatch.setattr("xeroxy_agent.worker.list_printers", lambda: ["OfficePrinter"])
    monkeypatch.setattr("xeroxy_agent.worker.print_pdf", lambda **kw: None)
    monkeypatch.setattr("xeroxy_agent.worker.random.uniform", lambda a, b: 0.0)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/agent/heartbeat":
            return httpx.Response(503, text="Heartbeat temporarily down")
        if request.url.path == "/agent/jobs/next":
            return httpx.Response(
                200,
                json={
                    "job_id": "job-hb-1",
                    "job_code": "JOB-HB",
                    "retry_count": 0,
                    "files": [
                        {
                            "id": "item-1",
                            "name": "ok.pdf",
                            "download_path": "/agent/jobs/job-hb-1/files/item-1",
                            "copies": 1,
                            "color_mode": "BW",
                            "duplex_mode": "SINGLE",
                            "page_range": "ALL",
                        }
                    ],
                },
            )
        if request.url.path == "/agent/jobs/job-hb-1/files/item-1":
            return httpx.Response(200, content=b"%PDF-1.4")
        if request.url.path == "/agent/jobs/job-hb-1/result":
            return httpx.Response(200, json={"status": "READY"})
        return httpx.Response(404)

    api = AgentApiClient(cfg.server_url, device_token="xry_dev_tok", transport=httpx.MockTransport(handler))
    runner = AgentRunner(config=cfg, api_client=api, state_store=state)

    # Even though heartbeat returns 503, job polling still runs and completes job-hb-1!
    did_work = runner.run_once()
    assert did_work is True
    assert state.get_job_record("job-hb-1")["state"] == "REPORTED"

    # Polling error exponential backoff & reset on success
    poll_mode = {"fail": True}

    class PollFailApi:
        def heartbeat(self, printers, selected_printer=None):
            return None

        def get_next_job(self):
            if poll_mode["fail"]:
                raise RuntimeError("Network down")
            return None

    r2 = AgentRunner(
        config=cfg,
        api_client=PollFailApi(),
        state_store=AgentStateStore(tmp_path / "s3.json"),
        active_poll_interval=5.0,
        idle_poll_interval=30.0,
    )
    w1 = r2.compute_next_wait_on_error()
    w2 = r2.compute_next_wait_on_error()
    assert w2 > w1
    poll_mode["fail"] = False
    r2.run_once()
    assert r2._poll_error_streak == 0


# ---------------------------------------------------------------------------
# 5. Safety limits: page range validation, MAX_COPIES cap, download size limit,
#    Pillow MAX_IMAGE_PIXELS, and isolated LibreOffice profile cleanup
# ---------------------------------------------------------------------------


def test_safety_limits_page_range_copies_download_pixels_and_lo_profile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sumatra = tmp_path / "SumatraPDF.exe"
    sumatra.write_text("stub", encoding="utf-8")
    pdf_path = tmp_path / "safe.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")

    # Invalid / injection-like page ranges rejected before Sumatra
    for bad_range in ("1-5;whoami", "-silent", "1, 2", "5-2", "1-" + "9" * 105):
        with pytest.raises(PrintExecutionError):
            build_sumatra_print_command(
                sumatra_path=str(sumatra),
                printer_name="HP",
                pdf_path=pdf_path,
                copies=1,
                color_mode="BW",
                page_range=bad_range,
            )

    # Copies capped at MAX_COPIES (default 100)
    cmd = build_sumatra_print_command(
        sumatra_path=str(sumatra),
        printer_name="HP",
        pdf_path=pdf_path,
        copies=500,
        max_copies=100,
        color_mode="BW",
        page_range="1-3,5",
    )
    assert "100x" in cmd[cmd.index("-print-settings") + 1]

    # Download size limit stops streaming & deletes partial file
    big_chunk = b"A" * (1024 * 1024 + 512)  # > 1 MB

    def big_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=big_chunk)

    api = AgentApiClient(
        "https://api.xeroxy.test",
        device_token="xry_dev_tok",
        transport=httpx.MockTransport(big_handler),
        max_download_bytes=1024 * 1024,
    )
    dest_file = tmp_path / "partial.pdf"
    with pytest.raises(DownloadLimitError):
        api.download_job_file("/agent/jobs/j1/files/i1", dest_file)
    assert not dest_file.exists()

    # Oversize pixel image rejected safely
    img_path = tmp_path / "huge.png"
    Image.new("RGB", (200, 200), "white").save(img_path)
    monkeypatch.setattr("xeroxy_agent.converter.MAX_IMAGE_PIXELS", 10_000)
    with pytest.raises(ConversionError):
        convert_to_pdf(img_path, tmp_path / "out", libreoffice_path="")

    # Separate temporary LibreOffice profile dir (-env:UserInstallation) created and deleted after conversion
    lo_exe = tmp_path / "soffice.exe"
    lo_exe.write_text("stub", encoding="utf-8")
    docx_path = tmp_path / "doc.docx"
    docx_path.write_bytes(b"PK\x03\x04fake")
    out_dir = tmp_path / "lo_out"
    out_dir.mkdir()
    profile_uris: list[str] = []

    def fake_lo_run(cmd, **kwargs):
        user_inst = [arg for arg in cmd if arg.startswith("-env:UserInstallation=")]
        assert len(user_inst) == 1
        uri = user_inst[0].split("=", 1)[1]
        p = Path(httpx.URL(uri).path.lstrip("/"))
        assert p.exists()
        profile_uris.append(p)
        (out_dir / "doc.pdf").write_bytes(b"%PDF-1.4")
        return MagicMock(returncode=0)

    monkeypatch.setattr("xeroxy_agent.converter.subprocess.run", fake_lo_run)
    convert_to_pdf(docx_path, out_dir, libreoffice_path=str(lo_exe))
    assert len(profile_uris) == 1
    assert not profile_uris[0].exists()
