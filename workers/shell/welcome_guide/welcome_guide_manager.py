"""WelcomeGuideManager — 介绍与引导页管理器

职责：
  1. 版本比对：判断是首次运行还是版本更新
  2. 构建引导面板（WelcomeGuideStepPanel）并注入 centre_stack
  3. 持久化 last_viewed_intro_version 到 config.json
  4. 帮助菜单「快速上手」按钮 -> 重新显示引导页

监视钩子类别：功能与插件加载与卸载、全局变量值改变、数据在不同模块间的传递
"""

import os
import re
import json
from PyQt5.QtCore import QObject, pyqtSignal
from PyQt5.QtWidgets import QWidget

from components.resources.res_path import get_resource_root
from workers.platform.changelog import load_changelog


class WelcomeGuideManager(QObject):
    """引导页管理器 — 生命周期管理 + 版本比对 + 触发显示。"""

    # 监视钩子：引导完成/关闭事件
    guide_closed = pyqtSignal()
    guide_completed = pyqtSignal(str)  # 参数：触发模式 "first_run" / "update" / "manual"

    GUIDE_SVG_DIR = os.path.join(get_resource_root(), "icon", "welcome_guide")

    def __init__(self, mw, app_cfg):
        super().__init__(mw)
        self._mw = mw
        self._app_cfg = app_cfg
        self._panel = None
        self._centre_stack = None
        self._mode = None  # 本次显示触发模式，供 completed 信号回传

        # 日志客户端引用（监视钩子：功能监控）
        self._log = getattr(mw, '_log_client', None)
        if self._log:
            self._log.info("[WELCOME] WelcomeGuideManager 初始化")

        # 更新日志数据自检（监视钩子：功能加载）——发布漏打包时能第一时间从日志看到
        self._check_changelog_data()

        # 当前版本
        self._current_version = self._app_cfg.get_app_version()
        # 上次查看引导的版本
        self._last_viewed_version = self._load_last_viewed_version()

        if self._log:
            self._log.info(f"[WELCOME] 当前版本: {self._current_version}, "
                           f"上次查看引导版本: '{self._last_viewed_version}'")

    # ── 公开 API ────────────────────────────────────────────────

    def inject_into_centre_stack(self, centre_stack):
        """注册 centre_stack，引导面板惰性构建（首次真正显示时才创建）。

        启动优化：构建引导面板需渲染 12+ SVG 图标 + 加载更新日志，约 575ms。
        大部分启动场景版本已是最新（_detect_mode 返回 None），无需构建。
        """
        self._centre_stack = centre_stack
        self._panel = None
        self._panel_index = None

    def _ensure_panel(self):
        """确保引导面板已构建并插入 centre_stack（惰性）。"""
        if self._panel is not None or self._centre_stack is None:
            return
        self._panel = self._build_panel()
        self._panel_index = self._centre_stack.addWidget(self._panel)
        if self._log:
            self._log.info(f"[WELCOME] 引导面板惰性构建完成 (索引 {self._panel_index})")

    def check_and_show(self):
        """启动时检查：首次运行或版本更新时自动显示引导页。
        
        监视钩子：全局变量值改变（last_viewed_version → current_version 比对结果）。
        """
        mode = self._detect_mode()
        if self._log:
            self._log.info(f"[WELCOME] 启动检测结果: mode={mode}, "
                           f"last={self._last_viewed_version}, current={self._current_version}")
        if mode is None:
            return False
        from PyQt5.QtCore import QTimer
        QTimer.singleShot(200, lambda: self._show_guide(mode))
        return True

    def show_manual(self) -> bool:
        """用户从帮助菜单「快速上手」主动打开引导页。

        返回是否成功显示（调用方据此给状态栏反馈）。
        监视钩子：手动触发事件追踪。
        """
        if self._log:
            self._log.info("[WELCOME] 手动触发：用户从帮助菜单打开引导页")
            self._log.info(f"[WELCOME] 状态: panel={self._panel is not None}, "
                           f"centre_stack={self._centre_stack is not None}")
        return self._show_guide("manual")

    def show_changelog(self) -> bool:
        """用户从帮助菜单「更新日志」单独打开更新日志面板。

        面板惰性构建（首次调用时才创建），返回是否成功显示。
        监视钩子：功能与插件加载与卸载（面板存在性检测）。
        """
        if self._centre_stack is None:
            if self._log:
                self._log.warn("[WELCOME] centre_stack 未就绪，无法显示更新日志")
            return False
        self._ensure_panel()
        if self._panel is None:
            if self._log:
                self._log.warn("[WELCOME] 引导面板构建失败，无法显示更新日志")
            return False
        if self._log:
            self._log.info("[WELCOME] 打开更新日志（纯日志模式）")
        self._panel.show_changelog_only()
        self._centre_stack.setCurrentWidget(self._panel)
        return True

    def is_auto_show_disabled(self) -> bool:
        """读取「不再显示此引导」持久化开关。"""
        try:
            cfg = self._app_cfg.load_full_config()
            return bool(cfg.get("welcome_guide_disabled", False))
        except Exception as e:
            if self._log:
                self._log.warn(f"[WELCOME] 读取自动显示开关失败: {type(e).__name__}: {e}")
            return False

    def set_auto_show_disabled(self, disabled: bool):
        """写入「不再显示此引导」开关（监视钩子：全局变量值改变）。"""
        try:
            self._app_cfg.save_config(welcome_guide_disabled=bool(disabled))
            if self._log:
                self._log.info(f"[WELCOME] 自动显示开关已更新: disabled={bool(disabled)}")
        except Exception as e:
            if self._log:
                self._log.warn(f"[WELCOME] 写入自动显示开关失败: {type(e).__name__}: {e}")

    def refresh_theme(self):
        """主题切换后刷新面板配色（由 config_manager.switch_theme 调用）。

        监视钩子：全局变量值改变（主题）→ 跨模块通知。
        """
        if self._panel is None:
            return
        try:
            self._panel.refresh_theme()
        except Exception as e:
            if self._log:
                self._log.warn(f"[WELCOME] 主题刷新失败: {type(e).__name__}: {e}")

    # ── 内部方法（监视钩子：每 def 函数执行追踪）───────────────

    def _check_changelog_data(self):
        """启动自检：确认 config/changelog.json 可读（漏打包时日志可见）。"""
        try:
            data = load_changelog(self._log)
        except Exception as e:  # 兜底，自检本身绝不能影响启动
            if self._log:
                self._log.warn(f"[WELCOME] 更新日志自检异常: {type(e).__name__}: {e}")
            return
        if self._log:
            self._log.info(f"[WELCOME] 更新日志自检: {len(data)} 个版本, "
                           f"error={data.error or 'none'}")

    def _detect_mode(self):
        """检测引导触发模式（仅用于启动时自动弹出）。"""
        if self.is_auto_show_disabled():
            if self._log:
                self._log.info("[WELCOME] 已设置「不再显示此引导」，跳过自动弹出")
            return None
        if not self._last_viewed_version:
            return "first_run"
        try:
            if self._compare_versions(self._last_viewed_version, self._current_version) < 0:
                return "update"
        except ValueError:
            return "first_run"
        return None

    def _show_guide(self, mode: str) -> bool:
        """显示引导面板并切换到它（惰性构建），返回是否成功。"""
        if self._centre_stack is None:
            if self._log:
                self._log.warn("[WELCOME] centre_stack 为 None，无法显示")
            return False
        self._ensure_panel()
        if self._panel is None:
            if self._log:
                self._log.warn("[WELCOME] 引导面板构建失败，无法显示")
            return False
        if self._log:
            self._log.info(f"[WELCOME] 显示引导页, mode={mode}")
        self._mode = mode
        self._panel.set_mode(mode)
        self._centre_stack.setCurrentWidget(self._panel)
        return True

    def _on_guide_finished(self):
        """引导完成或跳过后调用。"""
        if self._log:
            self._log.info(f"[WELCOME] 引导结束，持久化版本 {self._current_version}")
        self._save_last_viewed_version(self._current_version)
        if self._centre_stack:
            self._centre_stack.setCurrentIndex(0)
        self.guide_closed.emit()

    def _on_guide_skipped(self):
        if self._log:
            self._log.info("[WELCOME] 用户跳过引导")
        self._on_guide_finished()

    def _on_guide_completed(self):
        if self._log:
            self._log.info("[WELCOME] 用户完成全部引导步骤")
        self._on_guide_finished()
        self.guide_completed.emit(self._mode or "manual")

    def _build_panel(self):
        from .welcome_guide_step_panel import WelcomeGuideStepPanel
        panel = WelcomeGuideStepPanel(self._mw, self)
        panel.finished.connect(self._on_guide_finished)
        panel.skipped.connect(self._on_guide_skipped)
        panel.completed.connect(self._on_guide_completed)
        return panel

    # ── 版本工具 ────────────────────────────────────────────────

    @staticmethod
    def _parse_version(version: str):
        """把版本号拆成 (核心数字段, 预发布标识段)。

        支持 "6.7.0-beta.4" / "v6.7.0" / "6.7" 等写法。预发布标识按
        semver 粗略规则比较：数字段按数值、字母段按字典序，数字段小于字母段。
        """
        raw = (version or "").strip().lower()
        if raw.startswith("v"):
            raw = raw[1:]
        core, _sep, pre = raw.partition("-")
        nums = []
        for part in core.split("."):
            m = re.match(r"(\d+)", part)
            nums.append(int(m.group(1)) if m else 0)
        while len(nums) < 3:
            nums.append(0)
        pres = []
        if pre:
            for token in re.split(r"[.\-_+]", pre):
                if not token:
                    continue
                pres.append((0, int(token)) if token.isdigit() else (1, token))
        return nums[:3], pres

    def _compare_versions(self, v1: str, v2: str) -> int:
        """语义化比较版本号；返回 -1/0/1。

        修复点：旧实现对 "6.7.0-beta.4" 直接 int() 抛 ValueError，
        导致启动时一律判为 first_run，beta 版本每次启动都弹引导。
        """
        core1, pre1 = self._parse_version(v1)
        core2, pre2 = self._parse_version(v2)
        for a, b in zip(core1, core2):
            if a < b:
                return -1
            if a > b:
                return 1
        # 正式版 > 预发布版
        if not pre1 and pre2:
            return 1
        if pre1 and not pre2:
            return -1
        for a, b in zip(pre1, pre2):
            if a == b:
                continue
            if a[0] != b[0]:
                return -1 if a[0] < b[0] else 1
            return -1 if a[1] < b[1] else 1
        if len(pre1) != len(pre2):
            return -1 if len(pre1) < len(pre2) else 1
        return 0

    def _load_last_viewed_version(self) -> str:
        try:
            config = self._app_cfg.load_full_config()
            return config.get("last_viewed_intro_version", "") or ""
        except Exception:
            return ""

    def _save_last_viewed_version(self, version: str):
        self._app_cfg.save_config(last_viewed_intro_version=version)
