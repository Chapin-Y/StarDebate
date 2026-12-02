"""原生 PyQt5 完整性进度与结果弹窗。"""

from __future__ import annotations

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar,
    QVBoxLayout,
)

from components.widgets.star_button import StarButton
from components.theme.theme_colors import tc
from workers.platform.storage.paths import human_size

_STATUS = {
    "ok": "正常", "missing": "缺失", "corrupted": "损坏",
    "size_mismatch": "大小异常", "unreadable": "无法读取",
    "repaired": "已修复", "failed": "修复失败",
}


class IntegrityProgressDialog(QDialog):
    cancelled = pyqtSignal()

    def __init__(self, parent=None, repairing: bool = False):
        super().__init__(parent)
        self.setObjectName("integrityProgressDialog")
        self.setWindowTitle("文件完整性")
        self.setWindowModality(Qt.ApplicationModal)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)
        title = QLabel("正在修复文件..." if repairing else "正在检查文件完整性...")
        title.setObjectName("integrityTitle")
        layout.addWidget(title)
        self.bar = QProgressBar()
        self.bar.setObjectName("integrityBar")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        layout.addWidget(self.bar)
        self.status = QLabel("准备中...")
        self.status.setObjectName("integrityStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch()
        self.cancel_button = StarButton("取消", layout_mode="text_only", auto_size=True)
        self.cancel_button.setFixedHeight(32)
        self.cancel_button.clicked.connect(self.cancelled.emit)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self._apply_theme()

    def _apply_theme(self) -> None:
        self.setStyleSheet(f"""
            #integrityProgressDialog {{ background: {tc('surface')}; border: 1px solid {tc('border')}; border-radius: 10px; }}
            #integrityTitle {{ color: {tc('text')}; font-size: 15pt; font-weight: 600; }}
            #integrityStatus {{ color: {tc('subtext')}; font-size: 10pt; }}
            #integrityBar {{ background: {tc('border')}; border: none; border-radius: 4px; }}
            #integrityBar::chunk {{ background: {tc('accent_blue')}; border-radius: 4px; }}
        """)

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def set_progress(self, received: int, total: int, path: str) -> None:
        value = int(received * 100 / total) if total else 0
        self.bar.setValue(max(0, min(100, value)))
        self.status.setText(f"{path}  {human_size(received)} / {human_size(total)}")


class IntegrityResultDialog(QDialog):
    def __init__(self, result: dict, manager, parent=None):
        super().__init__(parent)
        self.result = result
        self.manager = manager
        self.setObjectName("integrityResultDialog")
        self.setWindowTitle("文件完整性检查结果")
        self.resize(680, 480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        issues = result.get("issues", [])
        runtime_ok = result.get("runtime_ok", True)
        title = QLabel("发现文件异常" if issues or not runtime_ok else "文件完整性检查通过")
        title.setObjectName("integrityTitle")
        layout.addWidget(title)
        summary = QLabel(
            f"检查 {result.get('checked', 0)} 个应用文件，发现 {len(issues)} 个异常。\n"
            "只检查并修复应用文件，不处理用户项目、插件、扩展与个人配置。"
        )
        summary.setObjectName("integrityStatus")
        summary.setWordWrap(True)
        layout.addWidget(summary)
        self.details = QPlainTextEdit()
        self.details.setObjectName("integrityDetails")
        self.details.setReadOnly(True)
        lines = []
        for item in issues:
            lines.append(f"[{_STATUS.get(item.get('status'), '异常')}] {item.get('path')}")
        for item in result.get("runtime", []):
            if not item.get("exists"):
                lines.append(f"[运行库缺失] {item.get('path')}（无法通过 full.zip 修复，请重新安装）")
        if not lines:
            lines.append("所有受支持的应用文件均与发布清单一致。")
        self.details.setPlainText("\n".join(lines))
        layout.addWidget(self.details, 1)
        row = QHBoxLayout()
        self.repair_button = StarButton("修复异常文件", accent=tc("accent_blue"), auto_size=True)
        self.repair_button.setFixedHeight(36)
        self.repair_button.setEnabled(bool(issues) and manager.available)
        self.repair_button.clicked.connect(self._repair)
        row.addWidget(self.repair_button)
        row.addStretch()
        close = StarButton("关闭", layout_mode="text_only", auto_size=True)
        close.setFixedHeight(36)
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
        self._apply_theme()

    def _apply_theme(self) -> None:
        self.setStyleSheet(f"""
            #integrityResultDialog {{ background: {tc('surface')}; }}
            #integrityTitle {{ color: {tc('text')}; font-size: 17pt; font-weight: 600; }}
            #integrityStatus {{ color: {tc('subtext')}; font-size: 10pt; }}
            #integrityDetails {{ background: {tc('base')}; color: {tc('text')}; border: 1px solid {tc('border')}; border-radius: 6px; font-size: 10pt; }}
        """)

    def _repair(self) -> None:
        self.close()
        self.manager.start_repair(self.result, self.parentWidget())
