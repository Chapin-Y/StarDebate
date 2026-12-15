"""结构化导出面板（锚定下拉）— ExportPanel

参考设计稿 17：
    标题「结构化导出」
    导出格式 JSON | CSV（内联切换）
    包含字段 时间/级别/来源/消息（复选）
    导出范围 当前筛选 · N 条
    蓝色大按钮「导出 debug_xxx.log」
"""

from __future__ import annotations

import csv
import json
import os
from datetime import datetime

from PyQt5.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QCheckBox, QWidget,
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont

from components.theme.theme_colors import tc
from ..debug_ui_kit import (
    AnchorPanel, muted_label, hline, panel_header, panel_footer,
)


class ExportPanel(AnchorPanel):
    """结构化导出面板。"""

    exported = pyqtSignal(str)

    def __init__(self, log_mgr=None, parent=None):
        super().__init__(parent, width=360)
        self._log_mgr = log_mgr
        self._fmt = "JSON"
        self._setup()

    def _setup(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(panel_header("结构化导出", "JSON / CSV"))

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(14, 12, 14, 12)
        body_lay.setSpacing(10)

        # 格式
        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(8)
        fmt_row.addWidget(muted_label("导出格式"))
        fmt_row.addStretch()
        self._btn_json = QPushButton("JSON")
        self._btn_csv = QPushButton("CSV")
        for b in (self._btn_json, self._btn_csv):
            b.setObjectName("debugSegBtn")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(30)
            fmt_row.addWidget(b)
        self._btn_json.setChecked(True)
        self._btn_json.clicked.connect(lambda: self._set_fmt("JSON"))
        self._btn_csv.clicked.connect(lambda: self._set_fmt("CSV"))
        body_lay.addLayout(fmt_row)

        # 字段
        body_lay.addWidget(muted_label("包含字段"))
        chk_row = QHBoxLayout()
        chk_row.setSpacing(10)
        self._chks = {}
        for name in ("时间", "级别", "来源", "消息"):
            c = QCheckBox(name)
            c.setObjectName("debugCheckBox")
            c.setChecked(True)
            c.setCursor(Qt.PointingHandCursor)
            chk_row.addWidget(c)
            self._chks[name] = c
        chk_row.addStretch()
        body_lay.addLayout(chk_row)
        body_lay.addWidget(hline())

        # 范围
        self._range = muted_label("导出范围 · 当前筛选 · 0 条", mono=True)
        body_lay.addWidget(self._range)
        lay.addWidget(body)

        # 导出按钮
        self._btn_export = QPushButton("导出 debug_YYYYMMDD.log")
        self._btn_export.setObjectName("debugPrimaryBtn")
        self._btn_export.setCursor(Qt.PointingHandCursor)
        self._btn_export.setFixedHeight(34)
        self._btn_export.clicked.connect(self._on_export)
        lay.addWidget(panel_footer(right=self._btn_export))

    def _set_fmt(self, fmt: str):
        self._fmt = fmt
        self._btn_json.setChecked(fmt == "JSON")
        self._btn_csv.setChecked(fmt == "CSV")

    def update_range(self, count: int):
        self._range.setText(f"导出范围 · 当前筛选 · {count} 条")
        ts = datetime.now().strftime("%Y%m%d")
        self._btn_export.setText(f"导出 debug_{ts}.{self._fmt.lower()}")

    def _on_export(self):
        entries = self._log_mgr.structured_entries if self._log_mgr else []
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_dir = self._log_mgr.log_dir if self._log_mgr else "."
        path = os.path.join(log_dir, f"export_{ts}.{self._fmt.lower()}")
        try:
            if self._fmt == "JSON":
                with open(path, "w", encoding="utf-8") as f:
                    json.dump([e.to_dict() for e in entries], f,
                              ensure_ascii=False, indent=2)
            else:
                with open(path, "w", encoding="utf-8", newline="") as f:
                    w = csv.writer(f)
                    w.writerow(["time", "level", "source", "target", "raw"])
                    for e in entries:
                        w.writerow([e.time, e.level, e.source, e.target, e.raw])
        except OSError:
            self._range.setText("导出失败，请检查磁盘权限")
            return
        self.hide()
        self.exported.emit(path)
