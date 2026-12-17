"""Shared Qt styles for the desktop workspace and its dialogs."""

DESKTOP_STYLE = """
QWidget { color: #17243b; }
QWidget#workspace, QDialog { background: #eff4fa; }
QFrame#hero { background: #13263f; border-radius: 14px; }
QLabel#heroTitle { color: #ffffff; font-size: 27px; font-weight: 700; }
QLabel#heroSubtitle { color: #b9cce4; font-size: 12px; }
QLabel#stat { color: #dceaff; background: #223a56; border-radius: 8px; padding: 5px 10px; }
QFrame#panel { background: #ffffff; border: 1px solid #dae4ef; border-radius: 12px; }
QLabel#panelTitle { font-size: 17px; font-weight: 700; }
QLabel#muted { color: #526982; font-size: 12px; }
QLabel#selection { color: #20466c; background: #eef5ff; border-radius: 8px; padding: 10px; }
QLabel#emptyState { color: #526982; padding: 18px; }
QPushButton { background: #f6f9fd; color: #243b55; border: 1px solid #cfddeb;
              border-radius: 7px; padding: 6px 12px; min-height: 20px; }
QPushButton:hover { background: #e9f2ff; border-color: #98b8df; }
QPushButton:pressed { background: #ddeafe; }
QPushButton:disabled { color: #72849a; background: #edf2f7; border-color: #dce5ee; }
QPushButton[accent="true"] { background: #1858bf; color: white; border-color: #1858bf; font-weight: 700; }
QPushButton[accent="true"]:hover { background: #144b9f; border-color: #144b9f; }
QPushButton[accent="true"]:disabled { background: #dfe9f7; color: #647894; border-color: #d5e1ef; }
QPushButton#stopButton:enabled { color: #a53143; border-color: #e5bac1; }
QLineEdit, QComboBox, QTextEdit, QPlainTextEdit, QListWidget { background: #ffffff;
    border: 1px solid #d9e4ef; border-radius: 8px; padding: 5px; selection-background-color: #2463bf;
    selection-color: #ffffff; }
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QListWidget:focus { border-color: #5687ce; }
QLineEdit:disabled { background: #f1f4f8; color: #65788c; }
QListWidget { outline: none; }
QListWidget::item { padding: 8px 9px; margin: 2px; border-radius: 6px; }
QListWidget::item:hover:!selected { background: #f0f5fc; }
QListWidget::item:selected { background: #dceaff; color: #153f80; }
QTabWidget::pane { border: none; }
QTabBar::tab { background: #edf3fa; color: #48617d; border-radius: 6px;
    padding: 7px 12px; margin-right: 5px; margin-bottom: 7px; }
QTabBar::tab:hover { background: #e4effe; }
QTabBar::tab:selected { background: #dceaff; color: #16458f; font-weight: 700; }
QTextEdit#activityLog { background: #142338; color: #deebfa; border: none;
    border-radius: 8px; padding: 8px; }
QProgressBar { background: #e7eef7; border: none; border-radius: 7px; text-align: center; min-height: 17px; }
QProgressBar::chunk { background: #78aaf2; border-radius: 7px; }
QCheckBox { spacing: 7px; }
"""
