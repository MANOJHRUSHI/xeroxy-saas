from pathlib import Path
from typing import Callable, Optional
import threading

from PIL import Image, ImageDraw

try:
    import pystray
except Exception:  # pragma: no cover - optional headless guard
    pystray = None  # type: ignore[assignment]


STATUS_COLORS = {
    "online": "#1D4ED8",   # Ink Blue primary
    "paused": "#D97706",   # Amber
    "offline": "#DC2626",  # Red
    "unpaired": "#475569", # Slate
}


def create_tray_icon_image(status: str = "online", size: int = 64) -> Image.Image:
    """Create a crisp Xeroxy tray icon image using Ink Blue / status colors."""
    bg_hex = STATUS_COLORS.get(status, STATUS_COLORS["unpaired"])
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(2, size // 16)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=max(6, size // 5),
        fill=bg_hex,
    )

    # Stylized white 'X' / printer sheet glyph inside badge
    inset = size // 4
    stroke = max(2, size // 10)
    draw.line([(inset, inset), (size - inset, size - inset)], fill="#FFFFFF", width=stroke)
    draw.line([(size - inset, inset), (inset, size - inset)], fill="#FFFFFF", width=stroke)
    return img


def save_app_ico(dest_path: Path) -> Path:
    """Generate a multi-size Windows .ico file for XeroxyAgent.exe."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    base_img = create_tray_icon_image("online", size=256)
    base_img.save(
        dest_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return dest_path


class AgentTrayController:
    """System tray icon controller backed by pystray."""

    def __init__(
        self,
        *,
        on_open: Callable[[], None],
        on_quit: Callable[[], None],
        on_toggle_pause: Callable[[], None],
        on_install_update: Callable[[], None],
        get_status_label: Callable[[], str],
        get_status_key: Callable[[], str],
        is_paused: Callable[[], bool],
        is_paired: Callable[[], bool],
        get_update_version: Callable[[], Optional[str]],
    ) -> None:
        self._on_open = on_open
        self._on_quit = on_quit
        self._on_toggle_pause = on_toggle_pause
        self._on_install_update = on_install_update
        self._get_status_label = get_status_label
        self._get_status_key = get_status_key
        self._is_paused = is_paused
        self._is_paired = is_paired
        self._get_update_version = get_update_version
        self._icon: Optional["pystray.Icon"] = None
        self._thread: Optional[threading.Thread] = None
        self._started = False

    @property
    def is_running(self) -> bool:
        return self._started and self._icon is not None

    def _build_menu(self) -> "pystray.Menu":
        assert pystray is not None
        items = [
            pystray.MenuItem(lambda _item: self._get_status_label(), None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open Xeroxy Print Agent", lambda _icon, _item: self._on_open(), default=True),
        ]
        if self._get_update_version() is not None:
            items.append(
                pystray.MenuItem(
                    lambda _item: f"Update available (v{self._get_update_version()})",
                    lambda _icon, _item: self._on_install_update(),
                )
            )
        if self._is_paired():
            pause_label = "Resume Printing" if self._is_paused() else "Pause Printing"
            items.append(
                pystray.MenuItem(pause_label, lambda _icon, _item: self._on_toggle_pause())
            )
        items.append(pystray.Menu.SEPARATOR)
        items.append(pystray.MenuItem("Quit", lambda _icon, _item: self._on_quit()))
        return pystray.Menu(*items)

    def start(self) -> bool:
        if pystray is None:
            return False
        if self._started:
            return True
        status_key = self._get_status_key()
        icon = pystray.Icon(
            "xeroxy-print-agent",
            icon=create_tray_icon_image(status_key),
            title=self._get_status_label(),
            menu=self._build_menu(),
        )
        self._icon = icon
        self._started = True

        def _run_tray() -> None:
            try:
                icon.run()
            except Exception:
                self._started = False

        self._thread = threading.Thread(target=_run_tray, name="xeroxy-tray", daemon=True)
        self._thread.start()
        return True

    def refresh(self) -> None:
        if not self._started or self._icon is None or pystray is None:
            return
        try:
            self._icon.icon = create_tray_icon_image(self._get_status_key())
            self._icon.title = self._get_status_label()
            self._icon.menu = self._build_menu()
            self._icon.update_menu()
        except Exception:
            pass

    def stop(self) -> None:
        self._started = False
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None
