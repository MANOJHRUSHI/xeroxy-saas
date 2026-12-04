import logging
from pathlib import Path
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Optional

from xeroxy_agent import __version__
from xeroxy_agent.client import AgentApiClient
from xeroxy_agent.config import AgentConfig, ConfigError, TokenStore
from xeroxy_agent.errors import format_user_error
from xeroxy_agent.logging_utils import setup_logging
from xeroxy_agent.printers import list_printers
from xeroxy_agent.service import (
    get_effective_server_url,
    pair_device,
    unpair_device,
    update_default_printer,
)
from xeroxy_agent.single_instance import acquire_single_instance
from xeroxy_agent.state import AgentStateStore
from xeroxy_agent.tray import AgentTrayController, create_tray_icon_image
from xeroxy_agent.updater import (
    AUTO_UPDATE_INTERVAL_SECONDS,
    UpdateInfo,
    can_apply_update,
    check_for_update,
    download_installer,
    launch_installer,
)
from xeroxy_agent.worker import AgentRunner

APP_TITLE = "Xeroxy Print Agent"
MUTEX_NAME = "XeroxyPrintAgentMutex"

# Ink Blue visual tokens matching the Xeroxy web app
COLOR_BG = "#F8FAFC"
COLOR_CARD = "#FFFFFF"
COLOR_BORDER = "#CBD5E1"
COLOR_INK = "#0F172A"
COLOR_MUTED = "#475569"
COLOR_PRIMARY = "#1D4ED8"
COLOR_PRIMARY_DARK = "#1E40AF"
COLOR_HEADER_BG = "#0B1F3A"
COLOR_SUCCESS_BG = "#ECFDF5"
COLOR_SUCCESS_FG = "#065F46"
COLOR_WARN_BG = "#FFFBEB"
COLOR_WARN_FG = "#92400E"
COLOR_ERROR_BG = "#FEF2F2"
COLOR_ERROR_FG = "#991B1B"

logger = logging.getLogger("xeroxy_agent.gui")


class XeroxyAgentApp:
    """Tkinter desktop GUI + background worker + system tray controller for Xeroxy Print Agent."""

    def __init__(self, root: tk.Tk, *, start_minimized: bool = False) -> None:
        self.root = root
        self.start_minimized = start_minimized
        self.config = AgentConfig.load()
        setup_logging(self.config.logs_dir)

        self._shutting_down = False
        self._pairing_in_progress = False
        self._updating_in_progress = False
        self._worker_thread: Optional[threading.Thread] = None
        self._worker_client: Optional[AgentApiClient] = None
        self._runner: Optional[AgentRunner] = None
        self._update_stop_event = threading.Event()
        self._update_thread: Optional[threading.Thread] = None
        self._update_info: Optional[UpdateInfo] = None

        self._configure_window()
        self._build_layout()

        self.tray = AgentTrayController(
            on_open=lambda: self.root.after(0, self.show_window),
            on_quit=lambda: self.root.after(0, self.quit_app),
            on_toggle_pause=lambda: self.root.after(0, self.toggle_pause),
            on_install_update=lambda: self.root.after(0, self.start_install_update),
            get_status_label=self.get_tray_status_label,
            get_status_key=self.get_tray_status_key,
            is_paused=self.is_worker_paused,
            is_paired=self.is_paired,
            get_update_version=lambda: (
                self._update_info.latest_version
                if self._update_info and self._update_info.update_available
                else None
            ),
        )
        self.tray.start()

        if self.is_paired():
            if (self.config.default_printer or "").strip():
                self.start_worker()
                self.show_screen("status")
                if self.start_minimized and self.tray.is_running:
                    self.root.withdraw()
            else:
                self.show_screen("settings")
                self._show_settings_message(
                    "Please choose a Windows printer and click Save Printer to start printing.",
                    is_error=True,
                )
        else:
            self.show_screen("pair")

        self.start_update_scheduler()
        self.root.after(1000, self._periodic_ui_refresh)

    def _configure_window(self) -> None:
        self.root.title(APP_TITLE)
        self.root.geometry("480x580")
        self.root.minsize(440, 520)
        self.root.configure(bg=COLOR_BG)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_window)

        try:
            from PIL import ImageTk

            self._window_icon = ImageTk.PhotoImage(create_tray_icon_image("online", size=64))
            self.root.iconphoto(True, self._window_icon)
        except Exception:
            self._window_icon = None

        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TCombobox", padding=6)

    def _build_layout(self) -> None:
        # Top Ink Blue header
        header = tk.Frame(self.root, bg=COLOR_HEADER_BG, padx=20, pady=14)
        header.pack(fill="x")

        title_lbl = tk.Label(
            header,
            text="Xeroxy Print Agent",
            font=("Segoe UI", 14, "bold"),
            fg="#FFFFFF",
            bg=COLOR_HEADER_BG,
        )
        title_lbl.pack(side="left")

        ver_lbl = tk.Label(
            header,
            text=f"v{__version__}",
            font=("Segoe UI", 9, "bold"),
            fg="#BFDBFE",
            bg=COLOR_HEADER_BG,
        )
        ver_lbl.pack(side="right", pady=(4, 0))

        self.content = tk.Frame(self.root, bg=COLOR_BG, padx=20, pady=16)
        self.content.pack(fill="both", expand=True)

        self.screens: dict[str, tk.Frame] = {
            "pair": self._build_pair_screen(self.content),
            "status": self._build_status_screen(self.content),
            "settings": self._build_settings_screen(self.content),
        }

    def _make_card(self, parent: tk.Widget) -> tk.Frame:
        return tk.Frame(
            parent,
            bg=COLOR_CARD,
            highlightbackground=COLOR_BORDER,
            highlightthickness=1,
            padx=18,
            pady=18,
        )

    def _build_pair_screen(self, parent: tk.Widget) -> tk.Frame:
        frame = tk.Frame(parent, bg=COLOR_BG)
        card = self._make_card(frame)
        card.pack(fill="both", expand=True)

        tk.Label(
            card,
            text="Connect this Windows PC",
            font=("Segoe UI", 13, "bold"),
            fg=COLOR_INK,
            bg=COLOR_CARD,
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            card,
            text="Paste the one-time pairing code from your Xeroxy Shop Dashboard (Owner > Devices).",
            font=("Segoe UI", 9),
            fg=COLOR_MUTED,
            bg=COLOR_CARD,
            wraplength=390,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(4, 14))

        # Server URL (pre-filled from build-time config)
        tk.Label(
            card,
            text="Server URL",
            font=("Segoe UI", 9, "bold"),
            fg=COLOR_INK,
            bg=COLOR_CARD,
            anchor="w",
        ).pack(fill="x")
        self.pair_server_var = tk.StringVar(value=get_effective_server_url(self.config))
        self.pair_server_entry = tk.Entry(
            card,
            textvariable=self.pair_server_var,
            font=("Segoe UI", 10),
            relief="solid",
            bd=1,
        )
        self.pair_server_entry.pack(fill="x", ipady=5, pady=(3, 10))

        # Pairing code
        tk.Label(
            card,
            text="Pairing Code",
            font=("Segoe UI", 9, "bold"),
            fg=COLOR_INK,
            bg=COLOR_CARD,
            anchor="w",
        ).pack(fill="x")
        self.pair_code_var = tk.StringVar()
        self.pair_code_entry = tk.Entry(
            card,
            textvariable=self.pair_code_var,
            font=("Consolas", 11, "bold"),
            relief="solid",
            bd=1,
        )
        self.pair_code_entry.pack(fill="x", ipady=5, pady=(3, 10))

        # Printer dropdown
        printer_hdr = tk.Frame(card, bg=COLOR_CARD)
        printer_hdr.pack(fill="x")
        tk.Label(
            printer_hdr,
            text="Default Windows Printer",
            font=("Segoe UI", 9, "bold"),
            fg=COLOR_INK,
            bg=COLOR_CARD,
        ).pack(side="left")
        tk.Button(
            printer_hdr,
            text="Refresh",
            command=self._refresh_printer_lists,
            font=("Segoe UI", 8),
            fg=COLOR_PRIMARY,
            bg=COLOR_CARD,
            bd=0,
            cursor="hand2",
        ).pack(side="right")

        self.pair_printer_var = tk.StringVar()
        self.pair_printer_combo = ttk.Combobox(
            card,
            textvariable=self.pair_printer_var,
            state="readonly",
            font=("Segoe UI", 10),
        )
        self.pair_printer_combo.pack(fill="x", pady=(3, 12))

        self.pair_error_lbl = tk.Label(
            card,
            text="",
            font=("Segoe UI", 9),
            fg=COLOR_ERROR_FG,
            bg=COLOR_ERROR_BG,
            wraplength=380,
            justify="left",
            padx=10,
            pady=8,
        )

        self.pair_submit_btn = tk.Button(
            card,
            text="Connect & Start Printing",
            command=self._on_pair_clicked,
            font=("Segoe UI", 10, "bold"),
            fg="#FFFFFF",
            bg=COLOR_PRIMARY,
            activebackground=COLOR_PRIMARY_DARK,
            activeforeground="#FFFFFF",
            bd=0,
            pady=10,
            cursor="hand2",
        )
        self.pair_submit_btn.pack(fill="x", pady=(8, 0))

        return frame

    def _build_status_screen(self, parent: tk.Widget) -> tk.Frame:
        frame = tk.Frame(parent, bg=COLOR_BG)
        card = self._make_card(frame)
        card.pack(fill="both", expand=True)

        top_row = tk.Frame(card, bg=COLOR_CARD)
        top_row.pack(fill="x")

        tk.Label(
            top_row,
            text="Agent Status",
            font=("Segoe UI", 13, "bold"),
            fg=COLOR_INK,
            bg=COLOR_CARD,
        ).pack(side="left")

        self.status_badge = tk.Label(
            top_row,
            text="Connecting...",
            font=("Segoe UI", 9, "bold"),
            fg=COLOR_WARN_FG,
            bg=COLOR_WARN_BG,
            padx=10,
            pady=4,
        )
        self.status_badge.pack(side="right")

        # Update available banner (hidden until update found)
        self.update_banner = tk.Frame(
            card,
            bg="#EFF6FF",
            highlightbackground="#93C5FD",
            highlightthickness=1,
            padx=10,
            pady=8,
        )
        self.update_banner_lbl = tk.Label(
            self.update_banner,
            text="",
            font=("Segoe UI", 9, "bold"),
            fg=COLOR_PRIMARY_DARK,
            bg="#EFF6FF",
            anchor="w",
        )
        self.update_banner_lbl.pack(side="left", fill="x", expand=True)
        self.update_btn = tk.Button(
            self.update_banner,
            text="Update now",
            command=self.start_install_update,
            font=("Segoe UI", 8, "bold"),
            fg="#FFFFFF",
            bg=COLOR_PRIMARY,
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.update_btn.pack(side="right")

        # Detail rows
        info_frame = tk.Frame(card, bg=COLOR_BG, padx=12, pady=12)
        info_frame.pack(fill="x", pady=(14, 12))

        self.status_version_var = tk.StringVar(value=f"v{__version__}")
        self.status_printer_var = tk.StringVar(value="—")
        self.status_device_var = tk.StringVar(value="—")
        self.status_last_job_var = tk.StringVar(value="No jobs printed yet")

        for label_text, var in (
            ("Version:", self.status_version_var),
            ("Device Code:", self.status_device_var),
            ("Printer:", self.status_printer_var),
            ("Last Job:", self.status_last_job_var),
        ):
            row = tk.Frame(info_frame, bg=COLOR_BG)
            row.pack(fill="x", pady=4)
            tk.Label(
                row,
                text=label_text,
                font=("Segoe UI", 9, "bold"),
                fg=COLOR_MUTED,
                bg=COLOR_BG,
                width=12,
                anchor="w",
            ).pack(side="left")
            tk.Label(
                row,
                textvariable=var,
                font=("Segoe UI", 9),
                fg=COLOR_INK,
                bg=COLOR_BG,
                anchor="w",
                wraplength=260,
                justify="left",
            ).pack(side="left", fill="x", expand=True)

        self.status_error_lbl = tk.Label(
            card,
            text="",
            font=("Segoe UI", 9),
            fg=COLOR_ERROR_FG,
            bg=COLOR_ERROR_BG,
            wraplength=380,
            justify="left",
            padx=10,
            pady=8,
        )

        btn_row = tk.Frame(card, bg=COLOR_CARD)
        btn_row.pack(fill="x", pady=(12, 0))

        self.pause_btn = tk.Button(
            btn_row,
            text="Pause Printing",
            command=self.toggle_pause,
            font=("Segoe UI", 10, "bold"),
            fg="#FFFFFF",
            bg=COLOR_PRIMARY,
            activebackground=COLOR_PRIMARY_DARK,
            activeforeground="#FFFFFF",
            bd=0,
            pady=9,
            cursor="hand2",
        )
        self.pause_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))

        tk.Button(
            btn_row,
            text="Settings",
            command=lambda: self.show_screen("settings"),
            font=("Segoe UI", 10, "bold"),
            fg=COLOR_INK,
            bg="#E2E8F0",
            bd=0,
            pady=9,
            padx=16,
            cursor="hand2",
        ).pack(side="right")

        tk.Label(
            card,
            text="Closing this window keeps Xeroxy Print Agent running in the system tray.",
            font=("Segoe UI", 8),
            fg=COLOR_MUTED,
            bg=COLOR_CARD,
            wraplength=390,
            justify="left",
        ).pack(fill="x", pady=(14, 0))

        return frame

    def _build_settings_screen(self, parent: tk.Widget) -> tk.Frame:
        frame = tk.Frame(parent, bg=COLOR_BG)
        card = self._make_card(frame)
        card.pack(fill="both", expand=True)

        tk.Label(
            card,
            text="Agent Settings",
            font=("Segoe UI", 13, "bold"),
            fg=COLOR_INK,
            bg=COLOR_CARD,
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            card,
            text="Change the default printer or disconnect this PC from your shop.",
            font=("Segoe UI", 9),
            fg=COLOR_MUTED,
            bg=COLOR_CARD,
            wraplength=390,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(4, 14))

        printer_hdr = tk.Frame(card, bg=COLOR_CARD)
        printer_hdr.pack(fill="x")
        tk.Label(
            printer_hdr,
            text="Default Windows Printer",
            font=("Segoe UI", 9, "bold"),
            fg=COLOR_INK,
            bg=COLOR_CARD,
        ).pack(side="left")
        tk.Button(
            printer_hdr,
            text="Refresh",
            command=self._refresh_printer_lists,
            font=("Segoe UI", 8),
            fg=COLOR_PRIMARY,
            bg=COLOR_CARD,
            bd=0,
            cursor="hand2",
        ).pack(side="right")

        self.settings_printer_var = tk.StringVar()
        self.settings_printer_combo = ttk.Combobox(
            card,
            textvariable=self.settings_printer_var,
            state="readonly",
            font=("Segoe UI", 10),
        )
        self.settings_printer_combo.pack(fill="x", pady=(4, 10))

        self.settings_msg_lbl = tk.Label(
            card,
            text="",
            font=("Segoe UI", 9),
            fg=COLOR_SUCCESS_FG,
            bg=COLOR_SUCCESS_BG,
            wraplength=380,
            justify="left",
            padx=10,
            pady=8,
        )

        tk.Button(
            card,
            text="Save Printer",
            command=self._on_save_printer,
            font=("Segoe UI", 10, "bold"),
            fg="#FFFFFF",
            bg=COLOR_PRIMARY,
            activebackground=COLOR_PRIMARY_DARK,
            activeforeground="#FFFFFF",
            bd=0,
            pady=9,
            cursor="hand2",
        ).pack(fill="x", pady=(6, 14))

        tk.Frame(card, bg=COLOR_BORDER, height=1).pack(fill="x", pady=8)

        tk.Label(
            card,
            text="Disconnect Device",
            font=("Segoe UI", 9, "bold"),
            fg=COLOR_INK,
            bg=COLOR_CARD,
            anchor="w",
        ).pack(fill="x", pady=(4, 4))

        tk.Button(
            card,
            text="Unpair this PC",
            command=self._on_unpair_clicked,
            font=("Segoe UI", 10, "bold"),
            fg="#FFFFFF",
            bg="#DC2626",
            activebackground="#B91C1C",
            activeforeground="#FFFFFF",
            bd=0,
            pady=9,
            cursor="hand2",
        ).pack(fill="x", pady=(2, 14))

        tk.Button(
            card,
            text="Back to Status",
            command=lambda: self.show_screen("status"),
            font=("Segoe UI", 9, "bold"),
            fg=COLOR_INK,
            bg="#E2E8F0",
            bd=0,
            pady=8,
            cursor="hand2",
        ).pack(fill="x")

        return frame

    def show_screen(self, name: str) -> None:
        for key, frame in self.screens.items():
            if key == name:
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()
        if name in ("pair", "settings"):
            self._refresh_printer_lists()
        if name == "settings":
            self.settings_msg_lbl.pack_forget()
        if name == "status":
            self.refresh_status_view()

    def _refresh_printer_lists(self) -> None:
        printers = list_printers()
        values = printers if printers else []

        self.pair_printer_combo["values"] = values
        current_pair = self.pair_printer_var.get().strip()
        if current_pair and current_pair in values:
            self.pair_printer_var.set(current_pair)
        elif self.config.default_printer and self.config.default_printer in values:
            self.pair_printer_var.set(self.config.default_printer)
        else:
            self.pair_printer_var.set("")

        self.settings_printer_combo["values"] = values
        current_setting = (self.config.default_printer or "").strip()
        if current_setting and current_setting in values:
            self.settings_printer_var.set(current_setting)
        else:
            self.settings_printer_var.set("")

    def is_paired(self) -> bool:
        return bool((self.config.server_url or "").strip() and TokenStore.load_token())

    def is_worker_paused(self) -> bool:
        return bool(self._runner and self._runner.is_paused)

    def get_tray_status_key(self) -> str:
        if not self.is_paired():
            return "unpaired"
        if self._runner and self._runner.is_paused:
            return "paused"
        if self._runner and self._runner.is_online:
            return "online"
        return "offline"

    def get_tray_status_label(self) -> str:
        key = self.get_tray_status_key()
        labels = {
            "online": f"{APP_TITLE} — Online",
            "paused": f"{APP_TITLE} — Paused",
            "offline": f"{APP_TITLE} — Offline",
            "unpaired": f"{APP_TITLE} — Not paired",
        }
        return labels.get(key, APP_TITLE)

    def _show_pair_error(self, msg: str) -> None:
        self.pair_error_lbl.configure(text=msg)
        self.pair_error_lbl.pack(fill="x", pady=(0, 8))

    def _on_pair_clicked(self) -> None:
        if self._pairing_in_progress:
            return
        server_url = self.pair_server_var.get().strip()
        code = self.pair_code_var.get().strip()
        printer = self.pair_printer_var.get().strip()

        if not code:
            self._show_pair_error("Please enter the pairing code from your Xeroxy dashboard.")
            return
        if not printer:
            self._show_pair_error("Please choose a Windows printer before connecting.")
            return

        self.pair_error_lbl.pack_forget()
        self._pairing_in_progress = True
        self.pair_submit_btn.configure(state="disabled", text="Connecting...")

        def _do_pair() -> None:
            try:
                paired = pair_device(
                    server_url=server_url,
                    pairing_code=code,
                    printer=printer or None,
                )
                self.root.after(0, lambda: self._on_pair_success(paired.config))
            except Exception as exc:
                msg = format_user_error(exc)
                self.root.after(0, lambda: self._on_pair_failure(msg))

        threading.Thread(target=_do_pair, name="xeroxy-pair", daemon=True).start()

    def _on_pair_success(self, new_config: AgentConfig) -> None:
        self._pairing_in_progress = False
        self.pair_submit_btn.configure(state="normal", text="Connect & Start Printing")
        self.pair_code_var.set("")
        self.config = new_config
        self.start_worker()
        self.show_screen("status")
        self.tray.refresh()
        self._trigger_update_check_once()

    def _on_pair_failure(self, message: str) -> None:
        self._pairing_in_progress = False
        self.pair_submit_btn.configure(state="normal", text="Connect & Start Printing")
        self._show_pair_error(message)

    def _show_settings_message(self, text: str, *, is_error: bool = False) -> None:
        self.settings_msg_lbl.configure(
            text=text,
            fg=COLOR_ERROR_FG if is_error else COLOR_SUCCESS_FG,
            bg=COLOR_ERROR_BG if is_error else COLOR_SUCCESS_BG,
        )
        self.settings_msg_lbl.pack(fill="x", pady=(0, 8))

    def _on_save_printer(self) -> None:
        chosen = self.settings_printer_var.get().strip()
        if not chosen:
            self._show_settings_message(
                "No Windows printer selected. Connect a printer, click Refresh, and pick one from the list.",
                is_error=True,
            )
            return
        try:
            self.config = update_default_printer(chosen)
            if self._runner is not None:
                self._runner.config.default_printer = self.config.default_printer
            elif self.is_paired():
                self.start_worker()
            self._show_settings_message(f"Default printer saved: {chosen}", is_error=False)
            self.refresh_status_view()
            self.tray.refresh()
        except Exception as exc:
            self._show_settings_message(format_user_error(exc), is_error=True)

    def _on_unpair_clicked(self) -> None:
        confirmed = messagebox.askyesno(
            "Unpair this PC?",
            "This stops printing on this PC and clears saved pairing credentials. Continue?",
            parent=self.root,
        )
        if not confirmed:
            return
        self.stop_worker()
        self.config = unpair_device()
        self.pair_server_var.set(get_effective_server_url(self.config))
        self.show_screen("pair")
        self.tray.refresh()

    def start_worker(self) -> None:
        self.stop_worker()
        token = TokenStore.load_token()
        if not token or not self.config.server_url:
            return
        if not (self.config.default_printer or "").strip():
            return

        client = AgentApiClient(
            self.config.server_url,
            device_token=token,
            max_download_bytes=self.config.max_download_mb * 1024 * 1024,
        )
        state = AgentStateStore(self.config.state_path)
        runner = AgentRunner(
            config=self.config,
            api_client=client,
            state_store=state,
            on_status_change=lambda: self.root.after(0, self.refresh_status_view),
        )
        self._worker_client = client
        self._runner = runner

        def _run_loop() -> None:
            try:
                runner.run_forever()
            finally:
                client.close()

        thread = threading.Thread(target=_run_loop, name="xeroxy-worker", daemon=True)
        self._worker_thread = thread
        thread.start()

    def stop_worker(self) -> None:
        if self._runner is not None:
            self._runner.stop_event.set()
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)
        if self._worker_client is not None:
            try:
                self._worker_client.close()
            except Exception:
                pass
        self._runner = None
        self._worker_thread = None
        self._worker_client = None

    def toggle_pause(self) -> None:
        if self._runner is None:
            return
        if self._runner.is_paused:
            self._runner.resume()
        else:
            self._runner.pause()
        self.refresh_status_view()
        self.tray.refresh()

    def refresh_status_view(self) -> None:
        if self._shutting_down:
            return

        self.status_version_var.set(f"v{__version__}")
        self.status_device_var.set(self.config.device_code or "Paired")
        self.status_printer_var.set(self.config.default_printer or "No printer selected")

        if self._runner and self._runner.last_job_code:
            job_text = f"{self._runner.last_job_code} — {self._runner.last_job_status}"
            if self._runner.last_job_at:
                job_text = f"{job_text} ({self._runner.last_job_at})"
            self.status_last_job_var.set(job_text)
        else:
            self.status_last_job_var.set("No jobs printed yet")

        if self._runner and self._runner.is_paused:
            self.status_badge.configure(text="Paused", fg=COLOR_WARN_FG, bg=COLOR_WARN_BG)
            self.pause_btn.configure(text="Resume Printing")
        elif self._runner and self._runner.is_online:
            self.status_badge.configure(text="Online", fg=COLOR_SUCCESS_FG, bg=COLOR_SUCCESS_BG)
            self.pause_btn.configure(text="Pause Printing")
        else:
            self.status_badge.configure(text="Offline", fg=COLOR_ERROR_FG, bg=COLOR_ERROR_BG)
            self.pause_btn.configure(text="Pause Printing")

        if self._runner and self._runner.last_error:
            self.status_error_lbl.configure(text=self._runner.last_error)
            self.status_error_lbl.pack(fill="x", pady=(0, 8))
        elif not self.config.default_printer:
            self.status_error_lbl.configure(
                text="No printer selected. Open Settings to choose a Windows printer."
            )
            self.status_error_lbl.pack(fill="x", pady=(0, 8))
        else:
            try:
                self.config.require_sumatra_path()
                self.status_error_lbl.pack_forget()
            except ConfigError as exc:
                self.status_error_lbl.configure(text=format_user_error(exc))
                self.status_error_lbl.pack(fill="x", pady=(0, 8))

        if self._update_info and self._update_info.update_available:
            self.update_banner_lbl.configure(
                text=f"Update available: v{self._update_info.latest_version}"
            )
            self.update_banner.pack(fill="x", pady=(12, 0))
        else:
            self.update_banner.pack_forget()

    def _periodic_ui_refresh(self) -> None:
        if self._shutting_down:
            return
        self.refresh_status_view()
        self.tray.refresh()
        self.root.after(2000, self._periodic_ui_refresh)

    def _trigger_update_check_once(self) -> None:
        server_url = get_effective_server_url(self.config)
        if not server_url:
            return

        def _check() -> None:
            try:
                info = check_for_update(server_url, __version__)
                self._update_info = info
                if info.update_available:
                    self.root.after(0, self.refresh_status_view)
                    self.root.after(0, self.tray.refresh)
            except Exception as exc:
                logger.debug("Auto-update check skipped: %s", exc)

        threading.Thread(target=_check, name="xeroxy-update-check-once", daemon=True).start()

    def start_update_scheduler(self) -> None:
        def _loop() -> None:
            while not self._update_stop_event.is_set():
                server_url = get_effective_server_url(self.config)
                if server_url:
                    try:
                        info = check_for_update(server_url, __version__)
                        self._update_info = info
                        if info.update_available:
                            self.root.after(0, self.refresh_status_view)
                            self.root.after(0, self.tray.refresh)
                    except Exception as exc:
                        logger.debug("Scheduled auto-update check failed: %s", exc)
                self._update_stop_event.wait(timeout=AUTO_UPDATE_INTERVAL_SECONDS)

        self._update_thread = threading.Thread(target=_loop, name="xeroxy-updater", daemon=True)
        self._update_thread.start()

    def start_install_update(self) -> None:
        if self._updating_in_progress:
            return
        if not self._update_info or not self._update_info.download_url:
            return
        if not can_apply_update(self._runner):
            messagebox.showwarning(
                "Print Job in Progress",
                "A print job is currently printing. Wait for it to finish before updating.",
                parent=self.root,
            )
            return

        url = self._update_info.download_url
        expected_sha256 = self._update_info.download_sha256 or ""
        was_paused = self._runner.is_paused if self._runner is not None else True
        if self._runner is not None and not was_paused:
            self._runner.pause()

        if not can_apply_update(self._runner):
            if self._runner is not None and not was_paused:
                self._runner.resume()
            messagebox.showwarning(
                "Print Job in Progress",
                "A print job is currently printing. Wait for it to finish before updating.",
                parent=self.root,
            )
            return

        self._updating_in_progress = True
        self.update_btn.configure(state="disabled", text="Downloading...")

        def _download() -> None:
            try:
                installer_path = download_installer(url, expected_sha256=expected_sha256)
                launch_installer(installer_path, runner=self._runner)
                self.root.after(0, self.quit_app)
            except Exception as exc:
                msg = format_user_error(exc)
                self.root.after(0, lambda: self._on_update_failed(msg, restore_resume=not was_paused))

        threading.Thread(target=_download, name="xeroxy-update-download", daemon=True).start()

    def _on_update_failed(self, msg: str, *, restore_resume: bool = False) -> None:
        self._updating_in_progress = False
        if restore_resume and self._runner is not None and self._runner.is_paused:
            self._runner.resume()
        self.update_btn.configure(state="normal", text="Update now")
        messagebox.showerror("Update Failed", msg, parent=self.root)

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _on_close_window(self) -> None:
        if self.is_paired() and self.tray.is_running:
            self.root.withdraw()
        else:
            self.quit_app()

    def quit_app(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self._update_stop_event.set()
        self.stop_worker()
        self.tray.stop()
        try:
            self.root.destroy()
        except Exception:
            pass


def run_gui_app(*, start_minimized: bool = False) -> int:
    """Launch the Xeroxy Print Agent desktop GUI and system tray icon."""
    guard = acquire_single_instance(MUTEX_NAME, APP_TITLE)
    if guard.already_running:
        return 0
    try:
        root = tk.Tk()
        XeroxyAgentApp(root, start_minimized=start_minimized)
        root.mainloop()
        return 0
    finally:
        guard.release()
