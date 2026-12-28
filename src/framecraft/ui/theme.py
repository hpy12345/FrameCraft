"""Refined pro-darkroom Qt stylesheet with crisp vector checkmarks and clean hierarchy."""

from __future__ import annotations

from framecraft.paths import get_bundle_root, get_exe_dir


def _resolve_check_svg_url() -> str:
    for base in (get_exe_dir(), get_bundle_root()):
        p = base / "assets" / "icons" / "check.svg"
        if p.is_file():
            return p.resolve().as_posix()
    return ""


def build_darkroom_qss() -> str:
    check_url = _resolve_check_svg_url()
    check_img_rule = f'image: url("{check_url}");' if check_url else ""

    return f"""
QMainWindow, QDialog {{
    background-color: #131317;
    color: #EAEAEF;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", "Helvetica Neue", sans-serif;
    font-size: 12px;
}}

QWidget {{
    color: #EAEAEF;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", "Helvetica Neue", sans-serif;
    font-size: 12px;
}}

QToolBar {{
    background-color: #18181D;
    border-bottom: 1px solid #26262F;
    padding: 7px 12px;
    spacing: 8px;
}}

QToolBar::separator {{
    background-color: #2B2B35;
    width: 1px;
    margin: 4px 6px;
}}

QToolBar QToolButton, QPushButton {{
    background-color: #24242C;
    color: #E6E6EB;
    border: 1px solid #33333E;
    border-radius: 6px;
    padding: 5px 12px;
    font-size: 12px;
}}

QToolBar QToolButton:hover, QPushButton:hover {{
    background-color: #2E2E38;
    border-color: #484858;
}}

QToolBar QToolButton:pressed, QPushButton:pressed {{
    background-color: #1D1D24;
}}

QPushButton:disabled {{
    color: #60606C;
    background-color: #1B1B20;
    border-color: #26262F;
}}

QPushButton#primaryButton {{
    background-color: #D4A359;
    color: #141416;
    border: 1px solid #E3B874;
    border-radius: 7px;
    font-weight: 600;
    padding: 6px 18px;
}}

QPushButton#primaryButton:hover {{
    background-color: #E0B26B;
}}

QPushButton#primaryButton:pressed {{
    background-color: #BE8E44;
}}

QPushButton#subtleButton {{
    background-color: transparent;
    border: 1px solid #30303B;
    color: #B2B2BC;
    padding: 4px 10px;
}}

QPushButton#subtleButton:hover {{
    background-color: #23232B;
    border-color: #464656;
    color: #EAEAEF;
}}

QPushButton#compactButton {{
    background-color: #24242C;
    border: 1px solid #33333E;
    border-radius: 5px;
    color: #DDDDE4;
    padding: 4px 8px;
    font-size: 11px;
}}

QPushButton#compactButton:hover {{
    background-color: #2F2F3A;
    border-color: #D4A359;
    color: #F4DFB8;
}}

QPushButton#presetChip {{
    background-color: #22222A;
    border: 1px solid #33333E;
    border-radius: 6px;
    padding: 5px 4px;
    font-size: 11px;
}}

QPushButton#presetChip:hover {{
    border-color: #D4A359;
    background-color: #292933;
}}

QPushButton#presetChip[active="true"] {{
    border: 1px solid #D4A359;
    background-color: #30281C;
    color: #F4D8A8;
    font-weight: 600;
}}

QStatusBar {{
    background-color: #16161B;
    border-top: 1px solid #24242D;
    color: #9A9AA6;
    font-size: 11px;
    padding: 2px 6px;
}}

QScrollArea {{
    background-color: #16161B;
    border: none;
}}

QScrollArea > QWidget > QWidget {{
    background-color: #16161B;
}}

QScrollArea#inspectorTabScroll,
QWidget#inspectorTabScrollContent {{
    background-color: #18181E;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 7px;
    margin: 4px 1px;
}}

QScrollBar::handle:vertical {{
    background: #353542;
    min-height: 32px;
    border-radius: 3px;
}}

QScrollBar::handle:vertical:hover {{
    background: #4E4E60;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 7px;
    margin: 1px 4px;
}}

QScrollBar::handle:horizontal {{
    background: #353542;
    min-width: 32px;
    border-radius: 3px;
}}

QGroupBox {{
    background-color: #1D1D23;
    border: 1px solid #2A2A34;
    border-radius: 10px;
    margin-top: 12px;
    padding: 16px 12px 12px 12px;
    font-weight: 600;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    top: 0px;
    padding: 1px 7px;
    border-radius: 4px;
    color: #E2C088;
    font-size: 12px;
    font-weight: 600;
    background-color: #1D1D23;
}}

QGroupBox::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 4px;
    border: 1px solid #5A5A6C;
    background: #141418;
}}

QGroupBox::indicator:checked {{
    background-color: #D4A359;
    border-color: #D4A359;
    {check_img_rule}
}}

QLabel#mutedLabel {{
    color: #9393A0;
    font-size: 11px;
}}

QLabel#infoPill {{
    background-color: #24242D;
    border: 1px solid #32323E;
    border-radius: 6px;
    color: #DEC89F;
    padding: 5px 8px;
    font-size: 11px;
}}

QLabel#sectionHeader {{
    color: #D2D2DC;
    font-weight: 600;
    font-size: 12px;
}}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: #141418;
    border: 1px solid #2E2E39;
    border-radius: 6px;
    padding: 6px 9px;
    color: #EAEAEF;
    selection-background-color: #D4A359;
    selection-color: #141416;
}}

QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: #424252;
}}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: #D4A359;
    background-color: #17171D;
}}

QComboBox::drop-down {{
    border: none;
    width: 18px;
}}

QComboBox QAbstractItemView {{
    background-color: #202028;
    border: 1px solid #3A3A48;
    border-radius: 6px;
    padding: 2px;
    selection-background-color: #D4A359;
    selection-color: #141416;
    color: #EAEAEF;
    outline: none;
}}

QCheckBox, QRadioButton {{
    spacing: 7px;
    color: #D9D9E2;
    padding: 2px 0px;
}}

QCheckBox::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 4px;
    border: 1px solid #5D5D6F;
    background-color: #141418;
}}

QCheckBox::indicator:hover {{
    border-color: #D4A359;
}}

QCheckBox::indicator:checked {{
    background-color: #D4A359;
    border: 1px solid #D4A359;
    {check_img_rule}
}}

QRadioButton::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 7px;
    border: 1px solid #5D5D6F;
    background-color: #141418;
}}

QRadioButton::indicator:hover {{
    border-color: #D4A359;
}}

QRadioButton::indicator:checked {{
    width: 14px;
    height: 14px;
    border-radius: 7px;
    border: 1px solid #D4A359;
    background-color: qradialgradient(cx:0.5, cy:0.5, radius:0.45, fx:0.5, fy:0.5,
        stop:0 #D4A359, stop:0.56 #D4A359, stop:0.64 #141418, stop:1 #141418);
}}

QSlider::groove:horizontal {{
    height: 3px;
    background: #2E2E3A;
    border-radius: 1.5px;
}}

QSlider::sub-page:horizontal {{
    background: #D4A359;
    border-radius: 1.5px;
}}

QSlider::handle:horizontal {{
    background: #F4F0E8;
    border: 2px solid #D4A359;
    width: 11px;
    height: 11px;
    margin: -5px 0;
    border-radius: 6px;
}}

QSlider::handle:horizontal:hover {{
    background: #FFFFFF;
    border-color: #E7BC78;
}}

QTabWidget {{
    background-color: #16161B;
}}

QTabWidget#watermarkSubTabs {{
    background-color: #1D1D23;
}}

QTabWidget::pane {{
    border: 1px solid #2A2A34;
    border-radius: 8px;
    background-color: #18181E;
    top: -1px;
}}

QTabBar {{
    background-color: #16161B;
    qproperty-drawBase: 0;
}}

QTabWidget#watermarkSubTabs > QTabBar {{
    background-color: #1D1D23;
}}

QTabBar::tab {{
    background-color: #202028;
    border: 1px solid #2A2A34;
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    padding: 8px 14px;
    margin-right: 4px;
    color: #9393A0;
    font-size: 12px;
}}

QTabWidget#mainInspectorTabs > QTabBar::tab {{
    padding: 9px 6px;
    font-size: 13px;
    margin-right: 4px;
}}

QTabWidget#mainInspectorTabs > QTabBar::tab:last {{
    margin-right: 0px;
}}

QTabWidget#watermarkSubTabs > QTabBar::tab {{
    padding: 7px 6px;
    font-size: 12px;
    margin-right: 4px;
}}

QTabWidget#watermarkSubTabs > QTabBar::tab:last {{
    margin-right: 0px;
}}

QTabBar::tab:selected {{
    background-color: #18181E;
    color: #E5C48D;
    font-weight: 600;
    border-bottom: 1px solid #18181E;
}}

QTabBar::tab:hover:!selected {{
    color: #EAEAEF;
    background-color: #262630;
}}

QListWidget {{
    background-color: #16161B;
    border: none;
    outline: none;
}}

QListWidget::item {{
    border-radius: 7px;
    margin: 3px 8px;
    padding: 3px;
    border: 1px solid transparent;
    border-left: 3px solid transparent;
}}

QListWidget::item:hover {{
    background-color: #202028;
}}

QListWidget::item:selected {{
    background-color: #26221B;
    border: 1px solid #4A3E2B;
    border-left: 3px solid #D4A359;
}}

QSplitter::handle {{
    background-color: #23232C;
}}

QSplitter::handle:horizontal {{
    width: 1px;
}}

QProgressBar {{
    background-color: #141418;
    border: 1px solid #2E2E39;
    border-radius: 6px;
    text-align: center;
    color: #EAEAEF;
    height: 20px;
}}

QProgressBar::chunk {{
    background-color: #D4A359;
    border-radius: 5px;
}}
"""


DARKROOM_QSS = build_darkroom_qss()
