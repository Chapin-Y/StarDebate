"""更新状态栏进度 — 人工测试台。

用途：直观确认「比对本地文件」阶段不再显示伪造的 0 B/100 B，并逐个过一遍
四种进度语义（步骤 / 字节 / 忙碌 / 复位）。

设计原则：
  - **只复用线上代码**：状态栏由 UIAssemblyMixin._build_status_progress_widgets 装配，
    刷新走 _show_status_steps / _show_status_progress / _show_status_busy，
    不使用任何测试专用替身；扫描节流直接调用 ManifestScanWorker._emit_progress。
  - 每一步都写日志：文字 / 进度条 range+value / 字节标签 text+可见性，
    便于和下方「判定要点」对照。

用法：
    python -X utf8 tools/test_update_progress_manual.py

判定要点（窗口底部也印了）：
  扫描阶段  → 进度条缓慢推进，右侧不得出现任何字节数字
  下载阶段  → 进度条推进，右侧显示 "X MB/Y MB"
  整包降级  → 进度条变为滚动忙碌态，右侧仍无字节数字
  复位      → 进度条与右侧文字同时消失

自动回归：python -X utf8 tools/test_status_progress.py --check
"""

import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
_COMPONENTS_DIR = os.path.join(PROJECT_ROOT, "components")
if os.path.isdir(_COMPONENTS_DIR) and _COMPONENTS_DIR not in sys.path:
    sys.path.insert(0, _COMPONENTS_DIR)

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QApplication, QGridLayout, QGroupBox, QLabel, QPlainTextEdit,
    QPushButton, QVBoxLayout, QWidget,
)

from tools.verify.test_status_progress import build_host, detect_theme, load_theme_qss
from workers.platform.updater.diff_downloader import ManifestScanWorker

# 仿真参数：扫描 600 个文件、每 8ms 一个；下载总量对齐真实场景 79.3 MB
SCAN_TOTAL = 600
SCAN_INTERVAL_MS = 8
DOWNLOAD_TOTAL_BYTES = 83_154_000
DOWNLOAD_STEP_BYTES = 2_600_000
DOWNLOAD_INTERVAL_MS = 80

TIPS = (
    "判定要点：\n"
    "  ① 扫描（比对本地文件）→ 进度条缓慢推进，右侧<b>不得出现任何字节数字</b>\n"
    "  ② 下载           → 进度条推进，右侧显示形如 “18.9 KB/79.3 MB”\n"
    "  ③ 整包降级       → 进度条为滚动忙碌态（不是停在 0%），右侧仍无字节数字\n"
    "  ④ 复位           → 进度条与右侧文字同时消失\n"
    "  ⑤ 旧行为对照     → 复现修复前的 “0 B/100 B”（仅用于对比，不应再出现）"
)


class ManualTestWindow(QWidget):
    """更新状态栏进度人工测试台。"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("更新状态栏进度 — 人工测试台")
        self.resize(920, 560)

        self._theme = detect_theme()
        self._qss = load_theme_qss(self._theme)
        if self._qss:
            self.setStyleSheet(self._qss)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._mode = ""
        self._done = 0
        self._total = 0

        # 观察用的「扫描 worker」：只用它的节流逻辑，不触网
        self._scan_worker = ManifestScanWorker({}, "http://invalid", None)
        self._scan_worker.scan_progress.connect(self._on_scan_progress)

        self._build_ui()

    # ── UI ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        root.addWidget(QLabel(f"主题：{self._theme}（跟随 config/config.json，不在此切换）"))

        # 线上真实状态栏
        self._host, self._status_bar = build_host()
        status_box = QGroupBox("主窗口状态栏（线上装配）")
        status_lay = QVBoxLayout(status_box)
        status_lay.setContentsMargins(8, 16, 8, 8)
        status_lay.addWidget(self._status_bar)
        root.addWidget(status_box)

        # 操作按钮
        btn_box = QGroupBox("操作")
        grid = QGridLayout(btn_box)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        buttons = [
            ("① 扫描：比对本地文件", self._start_scan),
            ("② 下载：字节进度", self._start_download),
            ("③ 整包降级：忙碌滚动", self._show_busy),
            ("④ 复位：隐藏进度", self._reset),
            ("⑤ 总流程连播", self._start_sequence),
            ("⑥ 旧行为对照（0 B/100 B）", self._show_legacy_bug),
            ("⑦ 边界：0 / 0 字节", self._show_zero_bytes),
            ("⑧ 边界：大文件计数", self._show_big_counts),
            ("⑨ 急停：中途复位", self._abort),
        ]
        for i, (text, slot) in enumerate(buttons):
            btn = QPushButton(text)
            btn.setMinimumHeight(32)
            btn.clicked.connect(slot)
            grid.addWidget(btn, i // 3, i % 3)
        root.addWidget(btn_box)

        # 日志
        log_box = QGroupBox("事件日志（文字 / 进度条 range+value / 字节标签 text+可见性）")
        log_lay = QVBoxLayout(log_box)
        log_lay.setContentsMargins(8, 16, 8, 8)
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMinimumHeight(150)
        log_lay.addWidget(self._log)
        root.addWidget(log_box, 1)

        tip = QLabel(TIPS.replace("\n", "<br>"))
        tip.setTextFormat(Qt.RichText)
        tip.setWordWrap(True)
        root.addWidget(tip)

    # ── 记录 ──────────────────────────────────────────────────────────
    def _snapshot(self, action: str) -> None:
        bar = self._host._dl_progress_bar
        label = self._host._dl_size_label
        rng = f"({bar.minimum()},{bar.maximum()})"
        label_text = label.text() if not label.isHidden() else "<隐藏>"
        self._log.appendPlainText(
            f"[{time.strftime('%H:%M:%S')}] {action}\n"
            f"    文字={self._host.status_label.text()}\n"
            f"    进度条 range={rng} value={bar.value()} 可见={bar.isVisible()}\n"
            f"    字节标签={label_text} 可见={not label.isHidden()}"
        )

    # ── 计时驱动 ──────────────────────────────────────────────────────
    def _on_tick(self) -> None:
        if self._mode == "scan":
            self._advance_scan()
        elif self._mode == "download":
            self._advance_download()

    def _stop(self) -> None:
        self._timer.stop()
        self._mode = ""

    # ── ① 扫描 ────────────────────────────────────────────────────────
    def _start_scan(self) -> None:
        self._stop()
        self._log.appendPlainText("─" * 60)
        self._mode = "scan"
        self._done = 0
        self._total = SCAN_TOTAL
        # 与 ManifestScanWorker.run() 内的 on_hash_progress 完全一致的调用方式
        self._scan_worker._emit_progress(0, self._total, force=True)
        self._timer.start(SCAN_INTERVAL_MS)

    def _advance_scan(self) -> None:
        self._done += 1
        force = self._done in (0, self._total)
        self._scan_worker._emit_progress(self._done, self._total, force=force)
        if self._done >= self._total:
            self._stop()

    def _on_scan_progress(self, done: int, total: int) -> None:
        # 与 UpdateManager._on_manifest_scan_progress 完全一致的文案与调用
        if total <= 0:
            self._host._show_status_steps("正在检查更新（比对本地文件）...", 1, 1)
        else:
            self._host._show_status_steps(
                f"正在检查更新（比对本地文件）... {done}/{total}", done, total,
            )
        self._snapshot(f"扫描 {done}/{total}")

    # ── ② 下载 ────────────────────────────────────────────────────────
    def _start_download(self) -> None:
        self._stop()
        self._log.appendPlainText("─" * 60)
        self._mode = "download"
        self._done = 0
        self._total = DOWNLOAD_TOTAL_BYTES
        # 与 UpdateManager._start_manifest_download 一致：总量已知 → 字节模式
        self._host._show_status_progress("正在下载更新... 0%", 0, self._total)
        self._snapshot("下载启动（0 B 是真值）")
        self._timer.start(DOWNLOAD_INTERVAL_MS)

    def _advance_download(self) -> None:
        self._done = min(self._done + DOWNLOAD_STEP_BYTES, self._total)
        pct = int(self._done / max(self._total, 1) * 100)
        self._host._show_status_progress(
            f"正在下载更新... {pct}%", self._done, self._total,
        )
        self._snapshot(f"下载 {pct}%")
        if self._done >= self._total:
            self._stop()

    # ── ③④⑤ 其他阶段 ─────────────────────────────────────────────────
    def _show_busy(self) -> None:
        self._stop()
        self._log.appendPlainText("─" * 60)
        self._host._show_status_busy("差分下载失败，正在使用完整包更新...")
        self._snapshot("整包降级（忙碌滚动）")

    def _reset(self) -> None:
        self._stop()
        self._log.appendPlainText("─" * 60)
        self._host._hide_status_progress()
        self._host.status_label.setText("就绪")
        self._snapshot("复位")

    def _abort(self) -> None:
        """急停：任何阶段中途复位也必须干净。"""
        self._stop()
        self._host._hide_status_progress()
        self._host.status_label.setText("已中途复位")
        self._snapshot("急停复位")

    def _start_sequence(self) -> None:
        """扫描 → 下载 → 整包降级 → 复位，按真实顺序走一遍。"""
        self._log.appendPlainText("═" * 60)
        self._log.appendPlainText("▶ 总流程连播：扫描 → 下载 → 整包降级 → 复位")
        self._start_scan()
        scan_ms = SCAN_INTERVAL_MS * SCAN_TOTAL + 200
        # 下载跑到一半切忙碌（模拟成员级失败降级），随后由复位收尾
        QTimer.singleShot(scan_ms, self._start_download)
        QTimer.singleShot(scan_ms + DOWNLOAD_INTERVAL_MS * 12, self._show_busy)
        QTimer.singleShot(scan_ms + DOWNLOAD_INTERVAL_MS * 12 + 2500, self._reset)

    # ── ⑥⑦⑧ 对照与边界 ───────────────────────────────────────────────
    def _show_legacy_bug(self) -> None:
        """复现修复前的写法：无字节阶段硬塞 (0, 100)。"""
        self._stop()
        self._log.appendPlainText("─" * 60)
        self._host._show_status_progress("正在检查更新（比对本地文件）...", 0, 100)
        self._snapshot("❌ 旧行为对照 → 右侧出现 0 B/100 B")
        self._log.appendPlainText(
            "    说明：这正是截图里的 bug。修复后扫描阶段改走 _show_status_steps，"
            "不会再走到这里。"
        )

    def _show_zero_bytes(self) -> None:
        self._stop()
        self._log.appendPlainText("─" * 60)
        self._host._show_status_progress("正在下载更新... 0%", 0, 0)
        self._snapshot("边界 0/0 字节（应显示 0 B/0 B，属真值）")

    def _show_big_counts(self) -> None:
        self._stop()
        self._log.appendPlainText("─" * 60)
        self._host._show_status_steps(
            "正在检查更新（比对本地文件）... 5678/5678", 5678, 5678,
        )
        self._snapshot("边界 大文件计数（文字不得被裁切，标签必须隐藏）")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass

    app = QApplication(sys.argv)
    win = ManualTestWindow()
    win.show()

    if "--smoke" in sys.argv:
        # 自检模式：把所有瞬时动作跑一遍，扫描跑 1s，然后自动退出
        for slot in (win._show_legacy_bug, win._show_zero_bytes,
                     win._show_big_counts, win._show_busy, win._reset):
            slot()
            app.processEvents()
        win._start_scan()
        QTimer.singleShot(1000, win._reset)
        QTimer.singleShot(1500, app.quit)
        app.exec_()
        print("smoke ok：每个动作均未抛异常")
        print(win._log.toPlainText())
        return 0

    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
