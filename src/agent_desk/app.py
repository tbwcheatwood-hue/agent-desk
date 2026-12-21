"""Agent Desk application entry point."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .contracts import PERSONAL
from .paths import APP_NAME, APP_VERSION
from .service import Service


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-desk",
        description="Agent Desk — a Linux-first desktop workspace for Personal and Coding agents running on the real Hermes runtime.",
    )
    parser.add_argument("--home", help="Data folder for Agent Desk (default: $AGENT_DESK_HOME or ~/.local/share/agent-desk)")
    parser.add_argument("--workspace", choices=("personal", "coding"), default=PERSONAL, help="Workspace to open first")
    parser.add_argument("--no-autostart", action="store_true", help="Do not run startup live checks until you ask for them")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {APP_VERSION}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.home:
        os.environ["AGENT_DESK_HOME"] = str(Path(args.home).expanduser())
    os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError as exc:  # pragma: no cover - depends on environment
        print(
            "Agent Desk needs PySide6. Install it in the app venv:\n"
            "  python3 -m venv .venv && .venv/bin/pip install -e .\n"
            f"Original error: {exc}",
            file=sys.stderr,
        )
        return 2
    from PySide6.QtGui import QIcon

    from .ui.main_window import EXTRA_QSS, MainWindow
    from .ui.theme import QSS, ui_font
    from .ui.widgets import find_app_icon_path

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication([sys.argv[0], *(argv if argv is not None else sys.argv[1:])])
    app.setApplicationName("Agent Desk")
    app.setApplicationDisplayName("Agent Desk")
    app.setOrganizationName("AgentDesk")
    app.setDesktopFileName("agent-desk")
    icon_path = find_app_icon_path()
    app.setWindowIcon(QIcon(str(icon_path)) if icon_path is not None else QIcon.fromTheme("agent-desk"))
    app.setFont(ui_font(10.0))
    app.setStyleSheet(QSS + EXTRA_QSS)
    try:
        application = Service()
    except Exception as exc:  # noqa: BLE001 - show a readable start-up error
        QMessageBox.critical(None, "Agent Desk could not start", f"{type(exc).__name__}: {exc}")
        return 1
    window = MainWindow(application, auto_start=not args.no_autostart)
    if args.workspace == "coding":
        window.workspace = "coding"
        window._loaded_messages_for = None
        window._apply_state()
        window._refresh_conversations()
        window._render_conversation()
    window.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
