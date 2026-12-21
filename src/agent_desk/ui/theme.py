"""Ink-slate visual system: copper for active runs, cool green for verified results."""

from __future__ import annotations

from PySide6.QtGui import QFont, QFontDatabase

PALETTE = {
    "ink": "#0d1219",
    "ink_2": "#111823",
    "panel": "#151d29",
    "panel_2": "#1a2432",
    "raised": "#202c3d",
    "raised_2": "#28364a",
    "border": "#2a384c",
    "border_soft": "#1f2b3b",
    "text": "#e8edf4",
    "text_2": "#b9c5d6",
    "muted": "#8494aa",
    "faint": "#5d6d82",
    "copper": "#c9784a",
    "copper_bright": "#ea9a68",
    "copper_soft": "#3a2a22",
    "green": "#5fc2a2",
    "green_bright": "#7bd9b9",
    "green_soft": "#17362f",
    "amber": "#d9a85a",
    "amber_soft": "#3a3020",
    "red": "#e2797f",
    "red_soft": "#3a2227",
    "blue": "#77aee0",
    "blue_soft": "#1c2f44",
    "violet": "#a693d8",
    "violet_soft": "#2b2540",
}

STATE_COLORS = {
    "live": ("green", "green_soft"),
    "verified": ("green", "green_soft"),
    "ok": ("green", "green_soft"),
    "completed": ("green", "green_soft"),
    "applied": ("green", "green_soft"),
    "approved": ("green", "green_soft"),
    "finished": ("green", "green_soft"),
    "running": ("copper_bright", "copper_soft"),
    "started": ("copper_bright", "copper_soft"),
    "active": ("copper_bright", "copper_soft"),
    "pending": ("amber", "amber_soft"),
    "waiting_approval": ("amber", "amber_soft"),
    "approval_pending": ("amber", "amber_soft"),
    "proposed": ("amber", "amber_soft"),
    "installed": ("blue", "blue_soft"),
    "draft": ("muted", "raised"),
    "skipped_dependency": ("muted", "raised"),
    "skipped_pending_project": ("muted", "raised"),
    "not checked": ("muted", "raised"),
    "unavailable": ("muted", "raised"),
    "failed": ("red", "red_soft"),
    "denied": ("red", "red_soft"),
    "rejected": ("red", "red_soft"),
    "cancelled": ("red", "red_soft"),
    "interrupted": ("red", "red_soft"),
    "unknown": ("amber", "amber_soft"),
    "incompatible_schema": ("red", "red_soft"),
    "undone": ("muted", "raised"),
    "reverted": ("muted", "raised"),
    "forgotten": ("faint", "raised"),
    "reconnecting": ("blue", "blue_soft"),
    "stop_requested": ("amber", "amber_soft"),
    "acceptance_unknown": ("amber", "amber_soft"),
    "outcome_unknown": ("amber", "amber_soft"),
    "stale": ("red", "red_soft"),
    "out_of_date": ("amber", "amber_soft"),
    "fixture": ("violet", "violet_soft"),
    "delivery_failed": ("red", "red_soft"),
    "delivery_unverified": ("amber", "amber_soft"),
    "blocked_local_only": ("red", "red_soft"),
    "sandbox_unavailable": ("red", "red_soft"),
    "unverified": ("amber", "amber_soft"),
    "local_verified": ("green", "green_soft"),
    "remote_cloud": ("violet", "violet_soft"),
    "waiting_for_approval": ("amber", "amber_soft"),
}

UI_FONTS = ["Inter", "Cantarell", "Noto Sans", "DejaVu Sans", "Liberation Sans"]
MONO_FONTS = ["JetBrains Mono", "Cascadia Code", "Fira Code", "DejaVu Sans Mono", "Liberation Mono"]


def _pick_family(candidates: list[str]) -> str:
    available = set(QFontDatabase.families())
    for name in candidates:
        if name in available:
            return name
    return candidates[-1]


def ui_font(size: float = 10.0, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    family = _pick_family(UI_FONTS)
    font = QFont(family, -1)
    font.setPointSizeF(size)
    font.setWeight(weight)
    return font


def mono_font(size: float = 9.5, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    family = _pick_family(MONO_FONTS)
    font = QFont(family, -1)
    font.setPointSizeF(size)
    font.setWeight(weight)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def state_colors(state: str) -> tuple[str, str]:
    key = (state or "").lower().replace(" ", "_")
    fg, bg = STATE_COLORS.get(key, ("muted", "raised"))
    return PALETTE[fg], PALETTE[bg]


def badge_style(state: str) -> str:
    fg, bg = state_colors(state)
    return (
        f"color: {fg}; background: {bg}; border: 1px solid {fg}55; border-radius: 8px;"
        "padding: 2px 8px; font-size: 9px; font-weight: 700; letter-spacing: 0.6px;"
    )


QSS = f"""
* {{
    outline: none;
}}
QWidget {{
    background: transparent;
    color: {PALETTE["text"]};
    font-size: 13px;
}}
QMainWindow, QDialog {{
    background: {PALETTE["ink"]};
}}
QToolTip {{
    background: {PALETTE["raised"]};
    color: {PALETTE["text"]};
    border: 1px solid {PALETTE["border"]};
    padding: 6px 8px;
    border-radius: 6px;
}}

/* ---------- panels ---------- */
QFrame#rail {{
    background: {PALETTE["ink_2"]};
    border-right: 1px solid {PALETTE["border_soft"]};
}}
QFrame#topBar {{
    background: {PALETTE["ink_2"]};
    border-bottom: 1px solid {PALETTE["border_soft"]};
}}
QFrame#inspector {{
    background: {PALETTE["ink_2"]};
    border-left: 1px solid {PALETTE["border_soft"]};
}}
QFrame#composerFrame {{
    background: {PALETTE["panel"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 14px;
}}
QFrame#composerFrame[focused="true"] {{
    border: 1px solid {PALETTE["copper"]};
}}
QFrame#card {{
    background: {PALETTE["panel"]};
    border: 1px solid {PALETTE["border_soft"]};
    border-radius: 12px;
}}
QFrame#cardRaised {{
    background: {PALETTE["panel_2"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 12px;
}}
QFrame#inspectorCard {{
    background: {PALETTE["panel"]};
    border: 1px solid {PALETTE["border_soft"]};
    border-radius: 10px;
}}
QFrame#emptyState {{
    background: {PALETTE["panel"]};
    border: 1px dashed {PALETTE["border"]};
    border-radius: 16px;
}}
QFrame#divider {{
    background: {PALETTE["border_soft"]};
    max-height: 1px;
    min-height: 1px;
}}
QFrame#bannerRunning {{
    background: {PALETTE["copper_soft"]};
    border: 1px solid {PALETTE["copper"]}88;
    border-radius: 10px;
}}
QFrame#bannerApproval {{
    background: {PALETTE["amber_soft"]};
    border: 1px solid {PALETTE["amber"]}88;
    border-radius: 10px;
}}
QFrame#bannerError {{
    background: {PALETTE["red_soft"]};
    border: 1px solid {PALETTE["red"]}88;
    border-radius: 10px;
}}

/* ---------- labels ---------- */
QLabel#brand {{
    color: {PALETTE["text"]};
    font-size: 15px;
    font-weight: 800;
    letter-spacing: 2.4px;
}}
QLabel#brandSub {{
    color: {PALETTE["faint"]};
    font-size: 9px;
    font-weight: 600;
    letter-spacing: 1.8px;
}}
QLabel#h1 {{
    color: {PALETTE["text"]};
    font-size: 20px;
    font-weight: 700;
}}
QLabel#h2 {{
    color: {PALETTE["text"]};
    font-size: 15px;
    font-weight: 700;
}}
QLabel#h3 {{
    color: {PALETTE["text"]};
    font-size: 12px;
    font-weight: 700;
}}
QLabel#sectionLabel {{
    color: {PALETTE["faint"]};
    font-size: 9px;
    font-weight: 800;
    letter-spacing: 1.6px;
}}
QLabel#muted {{
    color: {PALETTE["muted"]};
}}
QLabel#faint {{
    color: {PALETTE["faint"]};
    font-size: 11px;
}}
QLabel#copper {{
    color: {PALETTE["copper_bright"]};
    font-weight: 600;
}}
QLabel#green {{
    color: {PALETTE["green_bright"]};
    font-weight: 600;
}}
QLabel#error {{
    color: {PALETTE["red"]};
}}
QLabel#pill {{
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.5px;
}}
QLabel#scopeline {{
    color: {PALETTE["text_2"]};
    font-size: 12px;
}}
QLabel#messageUser {{
    color: {PALETTE["text"]};
    font-size: 13.5px;
}}
QLabel#messageAssistant {{
    color: {PALETTE["text"]};
    font-size: 13.5px;
}}
QLabel#messageRole {{
    color: {PALETTE["faint"]};
    font-size: 9px;
    font-weight: 800;
    letter-spacing: 1.5px;
}}
QLabel#messageRoleAssistant {{
    color: {PALETTE["copper_bright"]};
    font-size: 9px;
    font-weight: 800;
    letter-spacing: 1.5px;
}}
QLabel#emptyTitle {{
    color: {PALETTE["text"]};
    font-size: 22px;
    font-weight: 700;
}}
QLabel#emptyBody {{
    color: {PALETTE["muted"]};
    font-size: 13px;
}}
QLabel#dialogTitle {{
    color: {PALETTE["text"]};
    font-size: 18px;
    font-weight: 700;
}}
QLabel#approvalTitle {{
    color: {PALETTE["copper_bright"]};
    font-size: 15px;
    font-weight: 700;
}}
QLabel#approvalCommand {{
    color: {PALETTE["copper_bright"]};
    background: {PALETTE["ink"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 8px;
    padding: 8px;
}}
QLabel#inspectorValue {{
    color: {PALETTE["text_2"]};
    font-size: 12px;
}}
QLabel#inspectorLabel {{
    color: {PALETTE["faint"]};
    font-size: 10px;
    letter-spacing: 0.4px;
}}
QLabel#suggestion {{
    color: {PALETTE["text_2"]};
}}

/* ---------- buttons ---------- */
QPushButton {{
    background: {PALETTE["raised"]};
    color: {PALETTE["text"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 8px;
    padding: 7px 12px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton:hover {{
    background: {PALETTE["raised_2"]};
    border-color: {PALETTE["faint"]};
}}
QPushButton:pressed {{
    background: {PALETTE["panel"]};
}}
QPushButton:disabled {{
    color: {PALETTE["faint"]};
    background: {PALETTE["panel"]};
    border-color: {PALETTE["border_soft"]};
}}
QPushButton#primary {{
    background: {PALETTE["copper"]};
    color: #160f0b;
    border: 1px solid {PALETTE["copper_bright"]};
    font-weight: 800;
}}
QPushButton#primary:hover {{
    background: {PALETTE["copper_bright"]};
}}
QPushButton#primary:disabled {{
    background: {PALETTE["panel_2"]};
    color: {PALETTE["faint"]};
    border-color: {PALETTE["border_soft"]};
}}
QPushButton#danger {{
    background: {PALETTE["red_soft"]};
    color: {PALETTE["red"]};
    border: 1px solid {PALETTE["red"]}66;
}}
QPushButton#danger:hover {{
    background: #4a2a30;
    border-color: {PALETTE["red"]};
}}
QPushButton#approve {{
    background: {PALETTE["green"]};
    color: #081712;
    border: 1px solid {PALETTE["green_bright"]};
    font-weight: 800;
}}
QPushButton#approve:hover {{
    background: {PALETTE["green_bright"]};
}}
QPushButton#ghost {{
    background: transparent;
    border: 1px solid transparent;
    color: {PALETTE["text_2"]};
}}
QPushButton#ghost:hover {{
    background: {PALETTE["panel_2"]};
    color: {PALETTE["text"]};
}}
QPushButton#link {{
    background: transparent;
    border: none;
    color: {PALETTE["copper_bright"]};
    padding: 2px 4px;
    text-align: left;
    font-weight: 600;
}}
QPushButton#link:hover {{
    color: #ffb587;
}}
QPushButton#navItem {{
    background: transparent;
    border: none;
    border-radius: 8px;
    color: {PALETTE["text_2"]};
    text-align: left;
    padding: 8px 10px;
    font-weight: 600;
}}
QPushButton#navItem:hover {{
    background: {PALETTE["panel_2"]};
    color: {PALETTE["text"]};
}}
QPushButton#navItem:checked {{
    background: {PALETTE["panel_2"]};
    color: {PALETTE["text"]};
}}
QPushButton#workspaceCard {{
    background: {PALETTE["panel"]};
    border: 1px solid {PALETTE["border_soft"]};
    border-radius: 12px;
    text-align: left;
    padding: 10px 12px;
    font-weight: 700;
}}
QPushButton#workspaceCard:hover {{
    border-color: {PALETTE["border"]};
    background: {PALETTE["panel_2"]};
}}
QPushButton#workspaceCard:checked {{
    background: {PALETTE["copper_soft"]};
    border: 1px solid {PALETTE["copper"]}bb;
    color: {PALETTE["text"]};
}}
QPushButton#suggestionChip {{
    background: {PALETTE["panel_2"]};
    border: 1px solid {PALETTE["border_soft"]};
    border-radius: 16px;
    padding: 7px 14px;
    color: {PALETTE["text_2"]};
    font-weight: 500;
}}
QPushButton#suggestionChip:hover {{
    background: {PALETTE["raised"]};
    border-color: {PALETTE["copper"]}88;
    color: {PALETTE["text"]};
}}
QPushButton#segment {{
    background: transparent;
    border: none;
    border-radius: 7px;
    color: {PALETTE["muted"]};
    padding: 5px 14px;
    font-weight: 700;
    font-size: 11px;
    letter-spacing: 0.4px;
}}
QPushButton#segment:hover {{
    color: {PALETTE["text"]};
    background: {PALETTE["panel_2"]};
}}
QPushButton#segment:checked {{
    background: {PALETTE["copper"]};
    color: #160f0b;
}}
QPushButton#segment:disabled {{
    color: {PALETTE["faint"]};
}}
QFrame#segmentFrame {{
    background: {PALETTE["ink"]};
    border: 1px solid {PALETTE["border_soft"]};
    border-radius: 10px;
}}
QPushButton#iconButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 5px;
}}
QPushButton#iconButton:hover {{
    background: {PALETTE["panel_2"]};
}}
QPushButton#comboLike {{
    background: {PALETTE["panel"]};
    border: 1px solid {PALETTE["border_soft"]};
    border-radius: 8px;
    padding: 6px 10px;
    text-align: left;
    font-weight: 600;
    color: {PALETTE["text_2"]};
}}
QPushButton#comboLike:hover {{
    border-color: {PALETTE["border"]};
    background: {PALETTE["panel_2"]};
}}

/* ---------- inputs ---------- */
QLineEdit, QTextEdit, QPlainTextEdit {{
    background: {PALETTE["ink"]};
    color: {PALETTE["text"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 8px;
    padding: 7px 9px;
    selection-background-color: {PALETTE["copper"]};
    selection-color: #140d09;
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: 1px solid {PALETTE["copper"]};
}}
QTextEdit#composer {{
    background: transparent;
    border: none;
    padding: 4px 2px;
    color: {PALETTE["text"]};
    font-size: 13.5px;
}}
QPlainTextEdit#code {{
    background: {PALETTE["ink"]};
    border: 1px solid {PALETTE["border_soft"]};
    border-radius: 10px;
    color: {PALETTE["text_2"]};
    padding: 10px;
}}
QPlainTextEdit#codeMuted {{
    background: {PALETTE["ink"]};
    border: 1px solid {PALETTE["border_soft"]};
    border-radius: 10px;
    color: {PALETTE["text_2"]};
    padding: 10px;
    font-size: 11.5px;
}}
QComboBox {{
    background: {PALETTE["panel"]};
    color: {PALETTE["text"]};
    border: 1px solid {PALETTE["border_soft"]};
    border-radius: 8px;
    padding: 6px 26px 6px 10px;
    font-weight: 600;
    min-height: 18px;
}}
QComboBox:hover {{
    border-color: {PALETTE["border"]};
    background: {PALETTE["panel_2"]};
}}
QComboBox:focus {{
    border-color: {PALETTE["copper"]};
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox::down-arrow {{
    image: none;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid {PALETTE["muted"]};
    margin-right: 8px;
}}
QComboBox QAbstractItemView {{
    background: {PALETTE["panel_2"]};
    color: {PALETTE["text"]};
    border: 1px solid {PALETTE["border"]};
    selection-background-color: {PALETTE["raised_2"]};
    selection-color: {PALETTE["text"]};
    padding: 4px;
    outline: none;
}}
QCheckBox, QRadioButton {{
    color: {PALETTE["text_2"]};
    spacing: 7px;
    font-size: 12px;
}}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 15px;
    height: 15px;
    border: 1px solid {PALETTE["border"]};
    background: {PALETTE["ink"]};
}}
QCheckBox::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator:checked {{
    background: {PALETTE["copper"]};
    border: 3px solid {PALETTE["ink"]};
    outline: 1px solid {PALETTE["copper"]};
}}
QRadioButton::indicator:checked {{
    background: {PALETTE["copper"]};
    border: 3px solid {PALETTE["ink"]};
}}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
    background: {PALETTE["panel"]};
    border-color: {PALETTE["border_soft"]};
}}

/* ---------- lists / tabs / scroll ---------- */
QListWidget {{
    background: transparent;
    border: none;
    color: {PALETTE["text_2"]};
    outline: none;
}}
QListWidget::item {{
    border-radius: 8px;
    padding: 8px 10px;
    margin: 1px 0px;
    color: {PALETTE["text_2"]};
}}
QListWidget::item:hover {{
    background: {PALETTE["panel_2"]};
    color: {PALETTE["text"]};
}}
QListWidget::item:selected {{
    background: {PALETTE["panel_2"]};
    color: {PALETTE["text"]};
    border-left: 2px solid {PALETTE["copper"]};
}}
QListWidget#plainList::item {{
    padding: 6px 4px;
}}
QTabWidget::pane {{
    border: none;
    background: transparent;
}}
QTabBar {{
    background: transparent;
}}
QTabBar::tab {{
    background: transparent;
    color: {PALETTE["muted"]};
    padding: 9px 16px;
    margin-right: 4px;
    border: none;
    border-bottom: 2px solid transparent;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.3px;
}}
QTabBar::tab:hover {{
    color: {PALETTE["text"]};
}}
QTabBar::tab:selected {{
    color: {PALETTE["text"]};
    border-bottom: 2px solid {PALETTE["copper"]};
}}
QTreeWidget {{
    background: transparent;
    border: none;
    color: {PALETTE["text_2"]};
    alternate-background-color: {PALETTE["panel"]}66;
    outline: none;
}}
QTreeWidget::item {{
    padding: 6px 4px;
    border-bottom: 1px solid {PALETTE["border_soft"]};
}}
QTreeWidget::item:selected {{
    background: {PALETTE["panel_2"]};
    color: {PALETTE["text"]};
}}
QHeaderView::section {{
    background: {PALETTE["ink_2"]};
    color: {PALETTE["faint"]};
    border: none;
    border-bottom: 1px solid {PALETTE["border_soft"]};
    padding: 7px 6px;
    font-size: 9px;
    font-weight: 800;
    letter-spacing: 1.2px;
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {PALETTE["border"]};
    min-height: 30px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical:hover {{
    background: {PALETTE["faint"]};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {PALETTE["border"]};
    min-width: 30px;
    border-radius: 4px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
QSplitter::handle {{
    background: {PALETTE["border_soft"]};
    width: 1px;
}}
QProgressBar {{
    background: {PALETTE["ink"]};
    border: 1px solid {PALETTE["border_soft"]};
    border-radius: 5px;
    height: 6px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background: {PALETTE["copper"]};
    border-radius: 5px;
}}
QMenu {{
    background: {PALETTE["panel_2"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 8px;
    padding: 6px;
}}
QMenu::item {{
    padding: 6px 18px;
    border-radius: 5px;
}}
QMenu::item:selected {{
    background: {PALETTE["raised"]};
}}

/* ---------- keyboard focus visibility ---------- */
QPushButton:focus, QCheckBox:focus, QRadioButton:focus {{
    border: 1px solid {PALETTE["copper"]};
}}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border: 1px solid {PALETTE["copper"]};
}}
QListWidget:focus, QTreeWidget:focus {{
    border: 1px solid {PALETTE["copper"]};
    border-radius: 8px;
}}
QTabBar::tab:focus {{
    color: {PALETTE["text"]};
    border-bottom: 2px solid {PALETTE["copper"]};
}}
"""
