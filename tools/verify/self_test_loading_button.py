"""Loading 按钮回归自检（offscreen，无需真实显示）。

覆盖三类硬约束：
1. QSS `* { font-size: 11pt; }` 生效下，加圈后宽度仍容纳"圈+文字"，不截断；
2. 更新检查的每个终态都能停圈（UpdateManager.is_checking 复位）——防"永久禁用"；
3. paintEvent 在 loading / 非 loading / 禁用态下都不抛异常（抛异常会静默退进程）。
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PyQt5.QtCore import QObject, pyqtSignal
from PyQt5.QtWidgets import QApplication

_app = QApplication.instance() or QApplication([])


class TestLoadingButtonWidth(unittest.TestCase):
    def test_spinner_keeps_text_visible(self):
        from components.widgets.loading_button import (
            SPINNER_DIAMETER, SPINNER_GAP, TEXT_PADDING, LoadingPrimaryPushButton)
        btn = LoadingPrimaryPushButton("检查更新")
        btn.setStyleSheet("* { font-size: 11pt; }")
        btn.ensurePolished()
        btn.set_loading(True)
        need = btn.fontMetrics().horizontalAdvance("检查更新")
        # 最小宽度必须已容纳转圈占位（圈 + 间距 + 文字 + 内边距）
        self.assertGreaterEqual(
            btn.minimumWidth(), need + SPINNER_DIAMETER + SPINNER_GAP + TEXT_PADDING - 1,
            f"loading 宽度不足：minimumWidth={btn.minimumWidth()} 需≥{need + 56}")
        self.assertTrue(btn.is_loading())

    def test_width_only_grows(self):
        from components.widgets.loading_button import LoadingPushButton
        btn = LoadingPushButton("开始检查")
        btn.set_loading(True)
        w_loading = btn.minimumWidth()
        btn.set_loading(False)
        # 停圈后允许缩回文字基准宽，但不得低于文字本身所需
        self.assertLessEqual(btn.minimumWidth(), w_loading)
        self.assertGreaterEqual(
            btn.minimumWidth(), btn.fontMetrics().horizontalAdvance("开始检查"))


    def test_spinner_does_not_overlap_text(self):
        """回归：圈与自绘文字必须作为一组居中，圈在文字左侧不重叠。"""
        from components.widgets.loading_button import LoadingPrimaryPushButton
        btn = LoadingPrimaryPushButton("检查更新")
        btn.setStyleSheet("* { font-size: 11pt; }")
        btn.ensurePolished()
        btn.set_loading(True)
        btn.resize(max(btn.sizeHint().width(), btn.minimumWidth()), 36)
        # loading 时 QSS 文本被置空，真实文案在 _base_text
        self.assertEqual(btn.text(), "")
        self.assertEqual(btn._base_text, "检查更新")
        gx, tx, text_w, d = btn._loading_group()
        self.assertLessEqual(gx + d, tx,
            f"圈与文字重叠：arc right={gx + d} 需≤ text left={tx}")
        # 整组大致居中（左右留白近似相等）
        left_pad = gx
        right_pad = btn.width() - (tx + text_w)
        self.assertLess(abs(left_pad - right_pad), 3,
            f"整组未居中：左留白 {left_pad} vs 右留白 {right_pad}")


class TestPaintNoThrow(unittest.TestCase):
    def test_paint_all_states(self):
        from components.widgets.loading_button import LoadingPushButton
        btn = LoadingPushButton("检查")
        btn.resize(160, 40)
        for loading in (False, True):
            btn.set_loading(loading)
            for enabled in (True, False):
                btn.setEnabled(enabled)
                # grab() 触发完整 paintEvent 链，任何异常会在这里抛出
                btn.grab()
        btn.setEnabled(True)
        btn.set_loading(False)


class TestUpdateCheckStops(unittest.TestCase):
    """每个 GitHub 终态都必须让 is_checking 落回 False（否则按钮永久转圈）。"""

    def _make_manager(self):
        from workers.platform.updater.update_manager import UpdateManager
        mgr = UpdateManager(None)
        mgr._integrity_busy = lambda: False
        mgr._show_github_status = lambda *_a, **_k: None

        class _FakeChecker(QObject):
            update_chain_available = pyqtSignal(object)
            manifest_update_available = pyqtSignal(object)
            up_to_date = pyqtSignal()
            check_failed = pyqtSignal(str)

            def check_for_updates(self):
                pass
        checker = _FakeChecker()
        # 镜像 _init_github_checker 中的生产接线（终态 → 复位）
        checker.update_chain_available.connect(lambda _c: mgr._settle_github_check(True, "chain"))
        checker.manifest_update_available.connect(lambda _d: mgr._settle_github_check(True, "manifest"))
        checker.up_to_date.connect(lambda: mgr._settle_github_check(True, "up_to_date"))
        checker.check_failed.connect(lambda _m: mgr._settle_github_check(False, "failed"))
        mgr._github_checker = checker
        return mgr

    def test_init_wires_all_terminals(self):
        """生产侧 _init_github_checker 必须把四个终态都接到 _settle_github_check。"""
        import inspect
        from workers.platform.updater import update_manager as um
        src = inspect.getsource(um.UpdateManager._init_github_checker)
        for sig in ("update_chain_available", "manifest_update_available",
                    "up_to_date", "check_failed"):
            self.assertIn(f"_github_checker.{sig}.connect", src,
                          f"{sig} 未接入终态复位，可能导致按钮永久转圈")
        self.assertEqual(src.count("_settle_github_check"), 4)

    def test_each_terminal_settles(self):
        mgr = self._make_manager()
        self.assertFalse(mgr.is_checking)
        self.assertTrue(mgr.check_github())
        self.assertTrue(mgr.is_checking)
        # 第二次点击被 checking 拦住，不重复起跳
        self.assertFalse(mgr.check_github())

        signals = {
            "chain": lambda: mgr._github_checker.update_chain_available.emit([{}]),
            "manifest": lambda: mgr._github_checker.manifest_update_available.emit({}),
            "up_to_date": lambda: mgr._github_checker.up_to_date.emit(),
            "failed": lambda: mgr._github_checker.check_failed.emit("net"),
        }
        for name, fire in signals.items():
            # 重新进入 checking 后再触发该终态
            mgr._github_checking = True
            fired = []
            mgr.github_check_finished.connect(lambda ok, r: fired.append((ok, r)))
            fire()
            self.assertFalse(mgr.is_checking, f"{name} 终态未停圈")
            self.assertTrue(fired, f"{name} 未发出 github_check_finished")
            mgr.github_check_finished.disconnect()

    def test_check_github_blocked_when_integrity_busy(self):
        mgr = self._make_manager()
        mgr._integrity_busy = lambda: True
        self.assertFalse(mgr.check_github())
        self.assertFalse(mgr.is_checking)


class TestIntegritySignals(unittest.TestCase):
    def test_task_finished_on_all_exits(self):
        from unittest.mock import MagicMock
        from workers.platform.integrity import manager as mgr_mod
        mgr = mgr_mod.IntegrityManager(None)
        hits = []
        mgr.task_finished.connect(lambda: hits.append(1))
        # 屏蔽会弹窗/落盘/重启的副作用，只验证信号发出
        fake_dialog = MagicMock()
        fake_result_cls = MagicMock()
        with patch.object(mgr_mod, "CustomDialog", fake_dialog), \
                patch.object(mgr_mod, "save_result", lambda *_a, **_k: None), \
                patch.object(mgr_mod, "export_report", lambda *_a, **_k: ""), \
                patch.object(mgr, "_close_progress", lambda: None), \
                patch("workers.platform.integrity.integrity_dialog.IntegrityResultDialog", fake_result_cls):
            result = {"issues": [], "manifest": {}, "source": "local",
                      "applied": [], "replaced": False, "runtime_ok": True}
            mgr._on_check_finished(result)
            mgr._on_check_failed("x")
            mgr._on_repair_finished({"applied": [], "replaced": False})
            mgr._on_repair_failed("y")
        self.assertEqual(len(hits), 4, f"应有 4 处 task_finished，实得 {len(hits)}")

    def test_updater_checking_counts_as_busy(self):
        from workers.platform.integrity.manager import IntegrityManager

        class _U:
            is_checking = True
            _github_updating = False
        mgr = IntegrityManager(None)

        class _MW:
            _updater_mgr = _U()
        mgr.main_window = _MW()
        with patch("workers.platform.integrity.manager.update_in_progress", lambda: False):
            self.assertTrue(mgr._updater_busy(), "更新检查阶段应计入完整性互斥")


if __name__ == "__main__":
    unittest.main(verbosity=2)
