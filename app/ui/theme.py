"""Visual theme: colour palette and the global Qt style sheet."""

from __future__ import annotations

COLORS: dict[str, str] = {
    "bg": "#F4F6FB",
    "surface": "#FFFFFF",
    "border": "#E2E8F0",
    "border_strong": "#CBD5E1",
    "text": "#0F172A",
    "text_muted": "#64748B",
    "text_soft": "#94A3B8",
    "primary": "#0E9F8E",
    "primary_hover": "#0B8477",
    "primary_pressed": "#096B62",
    "primary_soft": "#CCFBF1",
    "sidebar": "#0B1220",
    "sidebar_text": "#CBD5E1",
    "sidebar_muted": "#94A3B8",
    "sidebar_active": "#5EEAD4",
    "danger": "#DC2626",
    "success": "#059669",
    "warning": "#D97706",
    "info": "#2563EB",
    "purple": "#7C3AED",
    "slate": "#64748B",
    "teal": "#0E9F8E",
    "rose": "#E11D48",
    "amber": "#D97706",
    "sky": "#0284C7",
}

FONT_FAMILY = '"Segoe UI", "Tahoma", "Arial", sans-serif'

APP_STYLESHEET = f"""
* {{ font-family: {FONT_FAMILY}; }}
QWidget {{ color: {COLORS["text"]}; font-size: 13px; }}
QMainWindow, QWidget#appRoot {{ background-color: {COLORS["bg"]}; }}
QToolTip {{ background-color: {COLORS["text"]}; color: #FFFFFF; border: none; padding: 6px 10px; }}

/* Sidebar */
QWidget#sidebar {{ background-color: {COLORS["sidebar"]}; }}
QLabel#brandTitle {{ color: #FFFFFF; font-size: 17px; font-weight: 700; background: transparent; }}
QLabel#brandSubtitle {{ color: {COLORS["sidebar_muted"]}; font-size: 11px; background: transparent; }}
QLabel#sidebarSection {{ color: #64748B; font-size: 11px; font-weight: 700; background: transparent; }}
QLabel#sidebarFooter {{ color: {COLORS["sidebar_muted"]}; font-size: 11px; background: transparent; }}
QLabel#brandLogo {{
    color: #FFFFFF; font-size: 16px; font-weight: 800; border-radius: 12px;
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #2DD4BF, stop:1 #0E9F8E);
}}
QLabel#localPill {{
    color: {COLORS["sidebar_active"]}; background-color: rgba(45, 212, 191, 0.10);
    border: 1px solid rgba(45, 212, 191, 0.25); border-radius: 10px; padding: 6px 10px;
    font-size: 11px; font-weight: 600;
}}
QFrame#sidebarDivider {{ background-color: rgba(148, 163, 184, 0.18); max-height: 1px; border: none; }}
QPushButton#navButton {{ background-color: transparent; border: none; border-radius: 10px; }}
QPushButton#navButton:hover {{ background-color: rgba(148, 163, 184, 0.12); }}
QPushButton#navButton:checked {{ background-color: rgba(45, 212, 191, 0.14); }}

/* Header */
QLabel#pageTitle {{ font-size: 22px; font-weight: 700; color: {COLORS["text"]}; }}
QLabel#pageSubtitle {{ font-size: 13px; color: {COLORS["text_muted"]}; }}
QPushButton#langButton {{
    background-color: #FFFFFF; color: {COLORS["text"]}; border: 1px solid {COLORS["border"]};
    border-radius: 18px; padding: 7px 18px; font-weight: 600; min-height: 20px;
}}
QPushButton#langButton:hover {{ background-color: #F1F5F9; border-color: {COLORS["border_strong"]}; }}
QPushButton#langButton:pressed {{ background-color: #E2E8F0; }}
QPushButton#refreshButton {{
    background-color: #FFFFFF; color: {COLORS["text"]}; border: 1px solid {COLORS["border"]};
    border-radius: 18px; padding: 7px 16px; font-weight: 600; min-height: 20px;
}}
QPushButton#refreshButton:hover {{ background-color: #F1F5F9; border-color: {COLORS["border_strong"]}; }}

/* Cards & typography */
QFrame#card {{ background-color: {COLORS["surface"]}; border: 1px solid {COLORS["border"]}; border-radius: 14px; }}
QLabel#cardTitle {{ font-size: 15px; font-weight: 700; color: {COLORS["text"]}; }}
QLabel#cardSubtitle {{ font-size: 12px; color: {COLORS["text_muted"]}; }}
QLabel#statTitle {{ font-size: 12px; font-weight: 600; color: #475569; }}
QLabel#statValue {{ font-size: 28px; font-weight: 700; color: {COLORS["text"]}; }}
QLabel#statHint {{ font-size: 11px; color: {COLORS["text_soft"]}; }}
QLabel#muted {{ color: {COLORS["text_muted"]}; font-size: 12px; }}
QLabel#valueText {{ color: {COLORS["text"]}; font-size: 14px; font-weight: 600; }}
QLabel#fieldLabel {{ color: {COLORS["text_muted"]}; font-size: 12px; font-weight: 600; }}
QLabel#emptyTitle {{ color: #334155; font-size: 15px; font-weight: 700; }}
QLabel#emptyText {{ color: {COLORS["text_muted"]}; font-size: 13px; }}
QLabel#feedbackError {{ color: {COLORS["danger"]}; font-size: 12px; font-weight: 600; }}
QLabel#feedbackSuccess {{ color: {COLORS["success"]}; font-size: 12px; font-weight: 600; }}
QLabel#pathValue {{
    color: #334155; font-size: 12px; background-color: #F8FAFC; border: 1px solid {COLORS["border"]};
    border-radius: 8px; padding: 8px 10px;
}}
QLabel#keywordSummary {{ color: #134E4A; font-size: 13px; background-color: #F0FDFA; border: 1px solid #CCFBF1; border-radius: 10px; padding: 10px 12px; }}

/* Buttons */
QPushButton#primaryButton {{
    background-color: {COLORS["primary"]}; color: #FFFFFF; border: none; border-radius: 10px;
    padding: 9px 18px; font-weight: 600; min-height: 20px;
}}
QPushButton#primaryButton:hover {{ background-color: {COLORS["primary_hover"]}; }}
QPushButton#primaryButton:pressed {{ background-color: {COLORS["primary_pressed"]}; }}
QPushButton#primaryButton:disabled {{ background-color: {COLORS["border_strong"]}; color: #F8FAFC; }}
QPushButton#secondaryButton {{
    background-color: #FFFFFF; color: {COLORS["text"]}; border: 1px solid {COLORS["border_strong"]};
    border-radius: 10px; padding: 8px 16px; font-weight: 600; min-height: 20px;
}}
QPushButton#secondaryButton:hover {{ background-color: #F1F5F9; }}
QPushButton#secondaryButton:pressed {{ background-color: #E2E8F0; }}
QPushButton#secondaryButton:disabled {{ background-color: #F8FAFC; color: {COLORS["text_soft"]}; border-color: {COLORS["border"]}; }}
QPushButton#primaryButton:disabled {{ background-color: {COLORS["border_strong"]}; color: #F8FAFC; }}
QPushButton#dangerButton {{
    background-color: {COLORS["danger"]}; color: #FFFFFF; border: none; border-radius: 10px;
    padding: 9px 18px; font-weight: 600; min-height: 20px;
}}
QPushButton#dangerButton:hover {{ background-color: #B91C1C; }}
QPushButton#dangerButton:pressed {{ background-color: #991B1B; }}
QPushButton#dangerGhostButton {{
    background-color: #FFFFFF; color: {COLORS["danger"]}; border: 1px solid #FECACA;
    border-radius: 8px; padding: 4px 14px; font-weight: 600; font-size: 12px;
}}
QPushButton#dangerGhostButton:hover {{ background-color: #FEF2F2; border-color: #FCA5A5; }}
/* Compact per-row action buttons in tables */
QPushButton#tableActionButton {{
    background-color: #FFFFFF; color: #334155; border: 1px solid {COLORS["border_strong"]};
    border-radius: 7px; padding: 4px 7px; font-size: 11px; font-weight: 600; min-height: 18px;
}}
QPushButton#tableActionButton:hover {{ background-color: #F1F5F9; }}
QPushButton#tableActionButton:disabled {{ color: #CBD5E1; border-color: {COLORS["border"]}; background-color: #F8FAFC; }}
QPushButton#tableDangerAction {{
    background-color: #FFFFFF; color: {COLORS["danger"]}; border: 1px solid #FECACA;
    border-radius: 7px; padding: 4px 7px; font-size: 11px; font-weight: 600; min-height: 18px;
}}
QPushButton#tableDangerAction:hover {{ background-color: #FEF2F2; }}
QPushButton#tableWarningAction {{
    background-color: #FFFFFF; color: #B45309; border: 1px solid #FDE68A;
    border-radius: 7px; padding: 4px 7px; font-size: 11px; font-weight: 600; min-height: 18px;
}}
QPushButton#tableWarningAction:hover {{ background-color: #FFFBEB; }}
QPushButton#tableFollowAction {{
    background-color: #F0FDFA; color: #0F766E; border: 1px solid #99F6E4;
    border-radius: 7px; padding: 4px 8px; font-size: 11px; font-weight: 700; min-height: 18px;
}}
QPushButton#tableFollowAction:hover {{ background-color: #CCFBF1; }}
QPushButton#tableUnfollowAction {{
    background-color: #FFF1F2; color: #BE123C; border: 1px solid #FECDD3;
    border-radius: 7px; padding: 4px 8px; font-size: 11px; font-weight: 700; min-height: 18px;
}}
QPushButton#tableUnfollowAction:hover {{ background-color: #FFE4E6; }}
QPushButton#bulkButton {{
    background-color: #FFFFFF; color: {COLORS["text"]}; border: 1px solid {COLORS["border_strong"]};
    border-radius: 8px; padding: 5px 12px; font-weight: 600; font-size: 12px; min-height: 18px;
}}
QPushButton#bulkButton:hover {{ background-color: #F1F5F9; }}
QPushButton#bulkButton:disabled {{ color: #CBD5E1; border-color: {COLORS["border"]}; background-color: #F8FAFC; }}
QPushButton#pauseButton {{
    background-color: #FFFFFF; color: {COLORS["text"]}; border: 1px solid {COLORS["border_strong"]};
    border-radius: 9px; padding: 6px 14px; font-weight: 600; font-size: 12px; min-height: 18px;
}}
QPushButton#pauseButton:hover {{ background-color: #F1F5F9; }}
QDialog {{ background-color: {COLORS["bg"]}; }}
QLabel#dialogTitle {{ font-size: 16px; font-weight: 700; color: {COLORS["text"]}; }}

/* Inputs */
QLineEdit, QComboBox {{
    background-color: #FFFFFF; color: {COLORS["text"]}; border: 1px solid {COLORS["border_strong"]};
    border-radius: 10px; padding: 7px 12px; min-height: 22px;
    selection-background-color: #99F6E4; selection-color: {COLORS["text"]};
}}
QLineEdit:focus, QComboBox:focus {{ border: 1px solid {COLORS["primary"]}; }}
QLineEdit:disabled {{ background-color: #F1F5F9; color: {COLORS["text_soft"]}; border-color: {COLORS["border"]}; }}
QComboBox:disabled {{ background-color: #F1F5F9; color: {COLORS["text_soft"]}; border-color: {COLORS["border"]}; }}
QLineEdit[invalid="true"] {{ border: 1px solid {COLORS["danger"]}; background-color: #FEF2F2; }}
QProgressBar {{
    background-color: #E2E8F0; border: none; border-radius: 4px; min-height: 8px; max-height: 8px;
    text-align: center; color: transparent;
}}
QProgressBar::chunk {{ background-color: {COLORS["primary"]}; border-radius: 4px; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox QAbstractItemView {{
    background-color: #FFFFFF; color: {COLORS["text"]}; border: 1px solid {COLORS["border"]};
    selection-background-color: {COLORS["primary_soft"]}; selection-color: {COLORS["text"]}; outline: 0;
}}
QCheckBox {{ color: #334155; spacing: 8px; background: transparent; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid #94A3B8; background-color: #FFFFFF; }}
QCheckBox::indicator:hover {{ border-color: {COLORS["primary"]}; }}
QCheckBox::indicator:checked {{ background-color: {COLORS["primary"]}; border-color: {COLORS["primary"]}; }}

/* Tables */
QTableWidget {{
    background-color: #FFFFFF; alternate-background-color: #F8FAFC; border: none; gridline-color: transparent;
    selection-background-color: #D1FAE5; selection-color: {COLORS["text"]}; outline: 0;
}}
QTableWidget::item {{ padding: 6px 10px; border-bottom: 1px solid #F1F5F9; }}
QHeaderView::section {{
    background-color: #F8FAFC; color: #475569; padding: 9px 10px; border: none;
    border-bottom: 1px solid {COLORS["border"]}; font-weight: 600; font-size: 12px;
}}
QTableCornerButton::section {{ background-color: #F8FAFC; border: none; }}

/* Scroll areas & scrollbars */
QScrollArea#pageScroll {{ background-color: {COLORS["bg"]}; border: none; }}
QWidget#scrollContent {{ background-color: {COLORS["bg"]}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {COLORS["border_strong"]}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {COLORS["text_soft"]}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; background: none; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {COLORS["border_strong"]}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; background: none; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
"""
