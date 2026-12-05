"""Independent Seedom online installer and launch entry."""
from __future__ import annotations

import ctypes
import json
import logging
import os
from pathlib import Path, PureWindowsPath
import sys
import threading

from PySide6.QtCore import QEasingCurve, QPoint, QParallelAnimationGroup, QPropertyAnimation, Qt, QTimer, QThread, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QFrame, QGraphicsOpacityEffect,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizeGrip, QSizePolicy,
    QStackedWidget, QVBoxLayout, QWidget, QProgressBar, QMessageBox,
)
from installer import (Installer, Cancelled, RECEIPT, launch_application,
                       schedule_uninstall, validate_target, verify_installation)


ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "assets"
BLUE = "#2463eb"
LOCAL = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
STATE = LOCAL / 'SeedomLauncher'

STYLE = """
QWidget { font-family: 'DengXian', 'Microsoft YaHei UI'; font-size: 16px; color: #17243b; }
QFrame#root { background: white; border: 1px solid #dce4ef; }
QWidget#header { background: white; border-bottom: 1px solid #edf1f7; }
QLabel { background: transparent; border: none; }
QLabel#muted { color: #8190a5; font-size: 15px; }
QLabel#title { font-size: 28px; font-weight: 400; }
QLabel#previewBadge { color: #5f7baa; font-size: 14px; background: #f0f5ff; border-radius: 4px; padding: 5px 9px; }
QPushButton { background: white; border: 1px solid #dbe3ee; border-radius: 7px; padding: 12px 20px; color: #42516a; }
QPushButton:hover { background: #f1f6ff; border-color: #b7cbef; }
QPushButton:pressed { background: #e8f0ff; }
QPushButton:focus { border-color: #2463eb; }
QPushButton#primary { color: white; background: #2463eb; border: 1px solid #2463eb; font-weight: 600; padding: 14px 28px; }
QPushButton#primary:hover { background: #1b55d3; }
QPushButton#primary:pressed { background: #1649bd; }
QPushButton#primary:disabled { background: #9bb8f3; border-color: #9bb8f3; }
QPushButton#windowButton { border: none; border-radius: 4px; padding: 7px 12px; background: transparent; }
QPushButton#windowButton:hover { background: #edf3fd; }
QPushButton#closeButton { border: none; border-radius: 4px; padding: 7px 12px; background: transparent; }
QPushButton#closeButton:hover { background: #ffeded; color: #b73b3b; }
QFrame#card { background: #f8fafd; border: 1px solid #e7edf5; border-radius: 10px; }
QLabel#version { font-family: 'Segoe UI'; font-size: 15px; color: #356bd0; background: #e8f0ff; border-radius: 5px; padding: 5px 10px; }
QLineEdit { border: 1px solid #d6e0ef; border-radius: 7px; background: white; color: #4c607d; padding: 12px; }
QLineEdit:focus { border-color: #2463eb; }
QCheckBox { spacing: 10px; color: #52647e; }
QCheckBox::indicator { width: 18px; height: 18px; }
QCheckBox::indicator:unchecked { border: 1px solid #cbd5e1; border-radius: 4px; background: white; }
QCheckBox::indicator:checked { border: 1px solid #2463eb; border-radius: 4px; background: #2463eb; image: url(__CHECKMARK__); }
QLabel#notice { color: #5979ac; font-size: 14px; background: #f0f5ff; border-radius: 6px; padding: 10px 12px; }
QLabel#error { color: #ad5344; font-size: 14px; background: #fff4f1; border-radius: 6px; padding: 10px; }
QWidget#footer { background: #fafbfd; border-top: 1px solid #eaf0f7; }
QProgressBar { border: none; border-radius: 4px; background: #e9eff8; height: 8px; }
QProgressBar::chunk { border-radius: 4px; background: #2463eb; }
"""


def detect_installation(executable=None):
    root = Path(executable or sys.executable).resolve().parent
    try:
        receipt = json.loads((root / RECEIPT).read_text(encoding='utf-8'))
        if (isinstance(receipt, dict) and receipt.get('application') == 'Seedom'
                and receipt.get('version') == '1.1.1'
                and Path(receipt.get('target', '')).resolve() == root
                and (root / 'app/launch.py').is_file()):
            return root
    except (OSError, ValueError, TypeError):
        pass
    return None


class InstallWorker(QThread):
    progress = Signal(int, str, str)

    def __init__(self, target, shortcut, parent=None):
        super().__init__(parent)
        self.cancel = threading.Event()
        self.target = target
        self.shortcut = shortcut
        self.error = None
        self.warnings = []
        self.cancelled = False

    def run(self):
        try:
            self.warnings = Installer(self.target, ASSETS / 'patch-1.1.1.zip',
                                      sys.executable, self.shortcut, self.cancel,
                                      self.progress.emit).run()
        except Cancelled as error:
            self.error = str(error)
            self.cancelled = True
        except Exception as error:
            logging.exception('Installation failed')
            self.error = str(error)


class IntegrityWorker(QThread):
    progress = Signal(int, str)

    def __init__(self, root, parent=None):
        super().__init__(parent)
        self.root = root
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = verify_installation(self.root, self.progress.emit)
        except Exception as error:
            logging.exception('Integrity check failed')
            self.error = str(error)


def text(value: str, name: str = "", size: int | None = None) -> QLabel:
    label = QLabel(value)
    if name:
        label.setObjectName(name)
    if size:
        label.setStyleSheet(f"font-size: {size}px;")
    return label


def logo(width: int, height: int) -> QSvgWidget:
    widget = QSvgWidget(str(ASSETS / "Seedom-wordmark.svg"))
    widget.setFixedSize(width, height)
    return widget


class TitleBar(QWidget):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            window = self.window()
            window.showNormal() if window.isMaximized() else window.showMaximized()
            event.accept()


class WelcomePage(QWidget):
    def __init__(self, manager=False):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 8)
        layout.setSpacing(0)
        layout.addStretch()
        layout.addWidget(logo(490, 100), alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(40)
        heading = text("欢迎使用拾点", size=30)
        layout.addWidget(heading, alignment=Qt.AlignmentFlag.AlignHCenter)
        if manager:
            layout.addSpacing(32)
            self.launch_button = QPushButton('启动拾点    →', objectName='primary')
            self.launch_button.setFixedSize(260, 48)
            layout.addWidget(self.launch_button, alignment=Qt.AlignmentFlag.AlignHCenter)
            layout.addSpacing(12)
            self.integrity_button = QPushButton('检查文件完整性')
            self.integrity_button.setFixedSize(260, 48)
            layout.addWidget(self.integrity_button, alignment=Qt.AlignmentFlag.AlignHCenter)
            layout.addSpacing(12)
            self.uninstall_button = QPushButton('卸载拾点')
            self.uninstall_button.setFixedSize(260, 48)
            self.uninstall_button.setStyleSheet('color: #8a5360;')
            layout.addWidget(self.uninstall_button, alignment=Qt.AlignmentFlag.AlignHCenter)
            layout.addSpacing(12)
            self.manager_status = text('', 'muted')
            self.manager_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.manager_status.setWordWrap(True)
            self.manager_status.hide()
            layout.addWidget(self.manager_status)
        layout.addStretch()

    def paintEvent(self, event):
        painter = QPainter(self)
        gradient = QLinearGradient(0, 0, 0, min(self.height(), 350))
        gradient.setColorAt(0, QColor("#f4f8ff"))
        gradient.setColorAt(1, QColor("#ffffff"))
        painter.fillRect(self.rect(), gradient)


class Launcher(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Seedom · 拾点 VFX 安装向导")
        self.setWindowIcon(QIcon(str(ASSETS / "Seedom.ico")))
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.resize(980, 720)
        self.setMinimumSize(900, 690)
        self.current_page = 0
        self.animation: QParallelAnimationGroup | None = None
        self.initial_appearance = True
        self.worker = None
        self.busy = False
        self.installed_root = detect_installation() if getattr(sys, 'frozen', False) else None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        root = QFrame(objectName="root")
        outer.addWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        layout.addWidget(self.make_header())

        self.content = QWidget()
        content_layout = QVBoxLayout(self.content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        self.steps = self.make_steps()
        content_layout.addWidget(self.steps)
        self.stack = QStackedWidget()
        content_layout.addWidget(self.stack, 1)
        self.stack.addWidget(WelcomePage())
        self.stack.addWidget(self.make_setup())
        self.stack.addWidget(self.make_review())
        self.stack.addWidget(self.make_progress())
        self.stack.addWidget(self.make_manager())
        self.effects = []
        for index in range(self.stack.count()):
            effect = QGraphicsOpacityEffect(self.stack.widget(index))
            effect.setOpacity(1)
            self.stack.widget(index).setGraphicsEffect(effect)
            self.effects.append(effect)
        layout.addWidget(self.content, 1)
        self.footer = self.make_footer()
        layout.addWidget(self.footer)
        self.grip = QSizeGrip(self)
        self.grip.resize(16, 16)
        self.apply_page(0)
        if self.installed_root:
            self.apply_page(4)
        self.center_on_screen()

    def make_header(self):
        header = TitleBar(objectName="header")
        header.setFixedHeight(65)
        row = QHBoxLayout(header)
        row.setContentsMargins(29, 0, 13, 0)
        row.setSpacing(0)
        row.addWidget(logo(102, 21))
        row.addSpacing(21)
        divider = QFrame()
        divider.setFixedSize(1, 17)
        divider.setStyleSheet("background: #dde4ef;")
        row.addWidget(divider)
        row.addSpacing(19)
        row.addWidget(text("安装向导", "muted"))
        self.header_mode = row.itemAt(row.count() - 1).widget()
        row.addStretch()
        minimize = QPushButton("—", objectName="windowButton")
        minimize.setAccessibleName("最小化")
        minimize.clicked.connect(self.showMinimized)
        close = QPushButton("✕", objectName="closeButton")
        close.setAccessibleName("关闭")
        close.clicked.connect(self.close)
        row.addWidget(minimize)
        row.addWidget(close)
        return header

    def make_steps(self):
        steps = QWidget()
        row = QHBoxLayout(steps)
        row.setContentsMargins(70, 24, 70, 25)
        row.setSpacing(0)
        self.step_one = text("1")
        self.step_two = text("2")
        self.step_label_one = text("安装设置")
        self.step_label_two = text("确认安装")
        for circle in (self.step_one, self.step_two):
            circle.setFixedSize(28, 28)
            circle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.step_one)
        row.addSpacing(9)
        row.addWidget(self.step_label_one)
        self.step_line = QFrame()
        self.step_line.setFixedSize(58, 1)
        row.addSpacing(18)
        row.addWidget(self.step_line)
        row.addSpacing(18)
        row.addWidget(self.step_two)
        row.addSpacing(9)
        row.addWidget(self.step_label_two)
        row.addStretch()
        return steps

    def body(self, heading):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(70, 0, 70, 18)
        layout.setSpacing(0)
        layout.addWidget(text(heading, "title"))
        layout.addSpacing(28)
        return page, layout

    def make_setup(self):
        page, layout = self.body("安装设置")
        card = QFrame(objectName="card")
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(22, 18, 22, 18)
        card_layout.addWidget(text("拾点 VFX", size=18))
        card_layout.addStretch()
        card_layout.addWidget(text("v1.1.1", "version"))
        layout.addWidget(card)
        layout.addSpacing(24)
        layout.addWidget(text("安装位置"))
        layout.addSpacing(10)
        path_row = QHBoxLayout()
        path_row.setSpacing(10)
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
        self.path_edit = QLineEdit(str(local / "Programs" / "SeedomVFX"))
        self.path_edit.setAccessibleName("安装位置")
        self.path_edit.setMinimumHeight(48)
        self.path_edit.textChanged.connect(lambda: self.error.hide())
        path_row.addWidget(self.path_edit, 1)
        browse = QPushButton("浏览…")
        browse.setMinimumHeight(48)
        browse.clicked.connect(self.browse)
        path_row.addWidget(browse)
        layout.addLayout(path_row)
        layout.addSpacing(9)
        size_hint = text("下载 3.61 GB", size=14)
        size_hint.setStyleSheet("font-size: 14px; color: #8f9bae;")
        layout.addWidget(size_hint)
        layout.addSpacing(23)
        self.shortcut = QCheckBox("创建桌面快捷方式")
        self.shortcut.setChecked(True)
        layout.addWidget(self.shortcut)
        self.error = text("", "error")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addSpacing(15)
        layout.addWidget(self.error)
        layout.addStretch()
        return page

    def make_review(self):
        page, layout = self.body("确认安装")
        card = QFrame(objectName="card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 17, 20, 17)
        card_layout.setSpacing(12)
        self.review_path = text("")
        self.review_path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.review_shortcut = text("")
        for name, value in (("安装版本", text("SeedomVFX 1.1.1 · Windows x64")), ("安装位置", self.review_path), ("桌面图标", self.review_shortcut)):
            row = QHBoxLayout()
            row.setSpacing(0)
            caption = text(name, "muted")
            caption.setFixedWidth(105)
            row.addWidget(caption)
            value.setStyleSheet("font-size: 15px; color: #4c607d;")
            row.addWidget(value, 1)
            card_layout.addLayout(row)
        layout.addWidget(card)
        layout.addSpacing(22)
        layout.addWidget(text("安装内容"))
        layout.addSpacing(13)
        for index, caption in enumerate(("下载 1.1.1", "安装程序", "完成配置"), 1):
            row = QHBoxLayout()
            row.setSpacing(0)
            number = text(f"{index:02}", size=15)
            number.setStyleSheet("color: #3977e7; font-size: 15px;")
            number.setFixedWidth(29)
            row.addWidget(number)
            row.addWidget(text(caption), 1)
            layout.addLayout(row)
            if index < 3:
                layout.addSpacing(14)
        layout.addSpacing(18)
        self.notice = text("", "notice")
        self.notice.hide()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        layout.addStretch()
        return page

    def make_progress(self):
        page, layout = self.body('安装拾点')
        layout.addSpacing(45)
        self.progress_title = text('准备安装', size=22)
        layout.addWidget(self.progress_title)
        layout.addSpacing(22)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(8)
        layout.addWidget(self.progress_bar)
        layout.addSpacing(16)
        self.progress_detail = text('', 'muted')
        self.progress_detail.setWordWrap(True)
        self.progress_detail.setMinimumHeight(65)
        layout.addWidget(self.progress_detail)
        self.log_button = QPushButton('查看日志')
        self.log_button.clicked.connect(lambda: os.startfile(str(STATE / 'installer.log')))
        self.log_button.hide()
        layout.addWidget(self.log_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        return page

    def make_manager(self):
        page = WelcomePage(manager=True)
        self.manager_page = page
        page.launch_button.clicked.connect(self.advance)
        page.integrity_button.clicked.connect(self.start_integrity_check)
        page.uninstall_button.clicked.connect(self.confirm_uninstall)
        return page

    def make_footer(self):
        footer = QWidget(objectName="footer")
        footer.setFixedHeight(91)
        row = QHBoxLayout(footer)
        row.setContentsMargins(31, 0, 31, 0)
        row.setSpacing(12)
        row.addWidget(text("v1.1.1 · Windows x64", "muted"))
        row.addStretch()
        self.back = QPushButton("上一步")
        self.back.clicked.connect(self.back_or_cancel)
        row.addWidget(self.back)
        self.next = QPushButton("继续    →", objectName="primary")
        self.next.setMinimumWidth(168)
        self.next.clicked.connect(self.advance)
        row.addWidget(self.next)
        return footer

    def browse(self):
        current = Path(self.path_edit.text())
        folder = QFileDialog.getExistingDirectory(self, "选择安装位置", str(current if current.is_dir() else Path.home()))
        if folder:
            self.path_edit.setText(str(Path(folder)))

    def advance(self):
        if self.installed_root:
            try:
                launch_application(self.installed_root)
                self.close()
            except Exception as error:
                QMessageBox.warning(self, '无法启动', str(error))
            return
        if self.current_page == 0:
            self.go_to(1)
        elif self.current_page == 1:
            value = self.path_edit.text().strip()
            win_path = PureWindowsPath(value)
            invalid = '<>"|?*'
            if not win_path.is_absolute() or value.startswith("\\\\") or any(c in value for c in invalid) or any(ord(c) < 32 for c in value) or ":" in value[2:]:
                self.show_error("请选择有效的本地安装路径。")
                return
            if len(win_path.parts) < 2 or any(part.endswith((" ", ".")) for part in win_path.parts[1:]) or any(part.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]} for part in win_path.parts[1:]):
                self.show_error("请选择有效的文件夹，不能直接使用磁盘根目录。")
                return
            if Path(value).is_file():
                self.show_error("安装位置必须是文件夹。")
                return
            value = os.path.abspath(value)
            try:
                validate_target(value)
            except (ValueError, OSError) as error:
                self.show_error(str(error))
                return
            self.path_edit.setText(value)
            self.review_path.setText(value)
            self.review_path.setToolTip(value)
            self.review_shortcut.setText("创建" if self.shortcut.isChecked() else "不创建")
            self.go_to(2)
        elif self.current_page in (2, 3):
            self.start_install()

    def start_install(self):
        if self.busy:
            return
        if not getattr(sys, 'frozen', False):
            QMessageBox.information(self, '请使用安装器 EXE', '请运行打包后的 SeedomLauncher.exe 进行安装。')
            return
        self.go_to(3)
        self.busy = True
        self.progress_bar.setValue(0)
        self.progress_title.setText('准备安装')
        self.progress_detail.setText('正在连接下载服务器')
        self.log_button.hide()
        self.next.setText('正在安装…')
        self.next.setEnabled(False)
        self.back.setText('取消')
        self.back.setEnabled(True)
        self.back.show()
        if self.worker:
            self.worker.deleteLater()
        self.worker = InstallWorker(self.path_edit.text(), self.shortcut.isChecked(), self)
        self.worker.progress.connect(self.update_progress)
        self.worker.finished.connect(self.install_finished)
        self.worker.start()

    def update_progress(self, percent, title, detail):
        self.progress_bar.setValue(percent)
        self.progress_title.setText(title)
        self.progress_detail.setText(detail)

    def install_finished(self):
        self.busy = False
        self.next.setEnabled(True)
        self.back.setText('上一步')
        self.back.setEnabled(True)
        if self.worker.error:
            self.progress_title.setText('已取消安装' if self.worker.cancelled else '安装未完成')
            self.progress_detail.setText(self.worker.error)
            self.next.setText('重试')
            self.log_button.show()
        else:
            self.installed_root = Path(self.path_edit.text())
            self.manager_page.manager_status.clear()
            self.manager_page.manager_status.hide()
            self.go_to(4)

    def back_or_cancel(self):
        if self.busy:
            self.worker.cancel.set()
            self.back.setText('正在取消…')
            self.back.setEnabled(False)
            return
        self.go_to(1 if self.current_page == 3 else self.current_page - 1)

    def show_error(self, message):
        self.error.setText(message)
        self.error.show()

    def apply_page(self, index):
        self.current_page = index
        managing = index == 4
        self.steps.setVisible(index in (1, 2))
        self.back.setVisible(index != 0 and not managing)
        self.footer.setVisible(not managing)
        self.next.setEnabled(True)
        self.next.setText("继续    →" if index < 2 else "开始安装    →")
        if self.installed_root and managing:
            self.next.setText('启动拾点    →')
            self.header_mode.setText('拾点启动器')
        elif self.installed_root:
            self.next.setText('启动拾点    →')
        else:
            self.header_mode.setText('安装向导')
        active_style = f"background: {BLUE}; color: white; border-radius: 14px; font-size: 15px;"
        self.step_one.setText("✓" if index == 2 else "1")
        self.step_one.setStyleSheet(active_style if index == 1 else "background: #e8f0ff; color: #2463eb; border-radius: 14px; font-size: 15px;")
        self.step_two.setStyleSheet(active_style if index == 2 else "background: #f0f3f8; color: #95a3b8; border-radius: 14px; font-size: 15px;")
        self.step_label_one.setStyleSheet(f"font-size: 15px; color: {'#2463eb' if index == 1 else '#7892bd'};")
        self.step_label_two.setStyleSheet(f"font-size: 15px; color: {'#2463eb' if index == 2 else '#95a3b8'};")
        self.step_line.setStyleSheet("background: #b7cff8;")
        self.stack.setCurrentIndex(index)

    def start_integrity_check(self):
        if self.busy or not self.installed_root:
            return
        self.busy = True
        self.manager_page.manager_status.setText('正在检查文件…')
        self.manager_page.manager_status.show()
        self.manager_page.integrity_button.setEnabled(False)
        self.manager_page.uninstall_button.setEnabled(False)
        self.manager_page.launch_button.setEnabled(False)
        self.worker = IntegrityWorker(self.installed_root, self)
        self.worker.progress.connect(self.update_integrity_progress)
        self.worker.finished.connect(self.integrity_finished)
        self.worker.start()

    def update_integrity_progress(self, percent, detail):
        self.manager_page.manager_status.setText(f'{detail}  {percent}%')

    def integrity_finished(self):
        self.busy = False
        self.manager_page.integrity_button.setEnabled(True)
        self.manager_page.uninstall_button.setEnabled(True)
        self.manager_page.launch_button.setEnabled(True)
        if self.worker.error:
            self.manager_page.manager_status.setText(f'检查失败：{self.worker.error}')
            return
        damaged = self.worker.result['damaged']
        if damaged:
            names = '、'.join(damaged[:3])
            suffix = f' 等 {len(damaged)} 个文件' if len(damaged) > 3 else ''
            self.manager_page.manager_status.setText(f'发现 {len(damaged)} 个文件缺失或已更改：{names}{suffix}')
        else:
            self.manager_page.manager_status.setText(f'完整性正常，已检查 {self.worker.result["checked"]} 个文件')

    def confirm_uninstall(self):
        answer = QMessageBox.question(
            self, '卸载拾点',
            f'将删除安装目录中的拾点 VFX、下载缓存和桌面快捷方式。\n\n{self.installed_root}\n\n此操作无法撤销，是否继续？',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            schedule_uninstall(self.installed_root)
        except Exception as error:
            QMessageBox.warning(self, '无法卸载', str(error))
            return
        self.close()

    def go_to(self, index, first=False):
        if not 0 <= index < self.stack.count():
            return
        if self.animation:
            self.animation.stop()
            self.animation.deleteLater()
            self.animation = None
        direction = 1 if index >= self.current_page else -1
        for page_index, effect in enumerate(self.effects):
            effect.setOpacity(1)
            self.stack.widget(page_index).move(0, 0)
        self.apply_page(index)
        self.content.layout().activate()
        self.stack.layout().activate()
        page = self.stack.currentWidget()
        end = QPoint(0, 0)
        start = QPoint(0, 32) if first else QPoint(72 * direction, 0)
        page.move(start)
        effect = self.effects[index]
        effect.setOpacity(0)
        group = QParallelAnimationGroup(self)
        slide = QPropertyAnimation(page, b"pos", group)
        slide.setStartValue(start)
        slide.setEndValue(end)
        slide.setDuration(580)
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        fade = QPropertyAnimation(effect, b"opacity", group)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setDuration(580)
        fade.setEasingCurve(QEasingCurve.Type.OutQuad)
        group.addAnimation(slide)
        group.addAnimation(fade)
        self.animation = group
        group.start()
        self.next.setFocus(Qt.FocusReason.OtherFocusReason)

    def showEvent(self, event):
        super().showEvent(event)
        if self.initial_appearance:
            self.initial_appearance = False
            initial_page = 4 if self.installed_root else 0
            QTimer.singleShot(0, lambda: self.go_to(initial_page, first=True))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "grip"):
            self.grip.move(self.width() - 17, self.height() - 17)

    def closeEvent(self, event):
        if self.busy:
            if isinstance(self.worker, IntegrityWorker):
                event.ignore()
                return
            answer = QMessageBox.question(self, '取消安装', '取消当前安装？已下载的内容会保留。', QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer == QMessageBox.StandardButton.Yes:
                self.back_or_cancel()
            event.ignore()
            return
        super().closeEvent(event)

    def center_on_screen(self):
        screen = QApplication.primaryScreen()
        if screen:
            self.move(screen.availableGeometry().center() - self.rect().center())


def main():
    STATE.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=STATE / 'installer.log', level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s', encoding='utf-8')
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Seedom.Launcher")
    app = QApplication(sys.argv)
    app.setApplicationName("SeedomLauncher")
    app.setOrganizationName("Seedom")
    app.setStyle("Fusion")
    app.setFont(QFont("DengXian", 12))
    app.setStyleSheet(STYLE.replace("__CHECKMARK__", (ASSETS / "check.svg").as_posix()))
    window = Launcher()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
