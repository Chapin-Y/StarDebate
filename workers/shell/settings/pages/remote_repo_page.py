"""远程仓库设置页（Fluent）— 版本管理的云端同步配置

配置项（存 config.json，令牌 DPAPI 加密）：
  - vcs_remote_url        远程仓库地址（任意 HTTPS git 远程）
  - vcs_remote_user       用户名
  - vcs_remote_token_enc  访问令牌（DPAPI 加密存储，不落明文）
  - vcs_auto_commit       自动存档开关（默认开）
  - vcs_auto_push         自动推送开关（默认关）

交互：所有字段即时保存，不设底部「保存」按钮。
"""

import logging

from PyQt5.QtCore import QTimer
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QWidget
from qfluentwidgets import BodyLabel

from components.theme.theme_colors import tc
from components.widgets.loading_button import LoadingPushButton
from workers.platform.version_control.vcs_worker import VCSSyncWorker
from workers.shell.settings.fluent import (
    SettingsPageBase,
    button_row,
    hint_label,
    info_row,
    line_edit_row,
    switch_row,
)

_logger = logging.getLogger("StarDebate.settings.remote_repo")

PAGE_INFO = {
    "id": "remote_repo_page",
    "name": "远程仓库",
    "icon": "github.svg",
    "order": 65,
    "author": "StarDebate",
    "version": "2.0.0",
    "ui_kit": "fluent",
}

PAGE_CONFIG = {
    "save_path": "",
    "auto_save": False,
}


def get_default_config() -> dict:
    """本页没有独立的页配置文件（save_path 为空）。

    必须返回空 dict：框架的 _load_saved_config() 在无 save_path 时会把这里
    当作“已保存的配置”交给 build_page，若返回带默认值的 dict，页面的
    cfg() 就会拿到空串而不回退到 config.json —— 表现为填好保存后重新
    打开设置页全是空的。本页数据的唯一权威来源是 config.json。
    """
    return {}


def _encrypt_token(token: str) -> str:
    """令牌 DPAPI 加密（失败时返回空串，绝不落明文）。"""
    if not token:
        return ""
    try:
        from workers.authoring.stardebate_format.dpapi_crypto import (
            encrypt_password,
        )
        return encrypt_password(token) or ""
    except Exception:
        _logger.warning("令牌加密失败", exc_info=True)
        return ""


def _decrypt_token(enc: str) -> str:
    if not enc:
        return ""
    try:
        from workers.authoring.stardebate_format.dpapi_crypto import (
            decrypt_password,
        )
        return decrypt_password(enc) or ""
    except Exception:
        _logger.warning("令牌解密失败", exc_info=True)
        return ""


def _strip_credentials(url: str) -> tuple[str, bool]:
    """去除地址里的 user:token@ 部分（返回 新地址, 是否改过）。

    令牌只能存加密字段，不能随地址进 config.json、日志或错误信息。
    """
    if "@" not in url:
        return url, False
    from urllib.parse import urlsplit, urlunsplit
    try:
        parts = urlsplit(url)
    except ValueError:
        return url, False
    if "@" not in parts.netloc:
        return url, False
    host = parts.netloc.rsplit("@", 1)[1]
    return urlunsplit(
        (parts.scheme, host, parts.path, parts.query, parts.fragment)), True


# 测试连接按钮的状态机：idle（默认外观）→ running（转圈）→ success / error
_TEST_IDLE = "idle"
_TEST_RUNNING = "running"
_TEST_SUCCESS = "success"
_TEST_ERROR = "error"
_TEST_WATCHDOG_MS = 40_000   # 线程无响应兜底；引擎自身 30 秒超时
_TEST_SUCCESS_RESET_MS = 3_000


class _TestLoadingButton(LoadingPushButton):
    """测试连接按钮。

    转圈自身的超时兜底关掉（timeout_ms=0）：它只会把文案静默恢复成
    「连接中…」，不给结果；改由页面的看门狗接管并直接落 error 态。
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("timeout_ms", 0)
        super().__init__(*args, **kwargs)


class RemoteRepoPage(SettingsPageBase):
    """Fluent 远程仓库设置页。"""

    def __init__(self, parent_dialog, current_config: dict):
        super().__init__(
            parent_dialog,
            "远程仓库",
            "将当前辩论项目同步到任意 HTTPS git 远程仓库。",
        )
        self._parent_dialog = parent_dialog
        self._mw = parent_dialog.parent() if parent_dialog is not None else None
        self._test_worker = None
        self._saved_reset_timer = None
        self._test_state = _TEST_IDLE
        self._test_reset_timer = None
        self._test_watchdog = None
        # 已保存的密文（令牌框为空时保留原值，避免误清空）
        self._stored_token_enc = ""

        full_cfg = {}
        try:
            if self._mw is not None:
                full_cfg = self._mw._app_cfg.load_full_config()
        except Exception:
            _logger.debug("读取完整配置失败", exc_info=True)

        def cfg(key, default=None):
            """取值优先级：页内配置 > config.json > 默认值。

            current_config 来自 _load_saved_config()，本页 save_path 为空，
            所以它通常是空 dict；真实值只能从 config.json 读。
            """
            value = current_config.get(key)
            if value is None:
                value = full_cfg.get(key, default)
            return value

        self._build_connect_group(
            cfg("vcs_remote_url", "") or "",
            cfg("vcs_remote_user", "") or "",
            _decrypt_token(cfg("vcs_remote_token_enc", "") or ""),
        )
        self._stored_token_enc = cfg("vcs_remote_token_enc", "") or ""
        token_lost = bool(self._stored_token_enc) and not self._token_row.text().strip()
        self._build_sync_group(
            bool(cfg("vcs_auto_commit", True)),
            bool(cfg("vcs_auto_push", False)),
        )
        self._build_guide_group()

        self._test_status = BodyLabel("填写后点击「测试连接」验证仓库可达。", self)
        self._test_status.setWordWrap(True)
        self._test_status.setStyleSheet(
            f"color: {tc('muted')}; background: transparent;")
        self.add_widget(self._test_status)

        self._saved_label = hint_label("修改后自动保存", self)
        self._saved_label.setStyleSheet(
            f"color: {tc('muted')}; background: transparent;")
        self.add_widget(self._saved_label)

        if token_lost:
            self._test_status.setText(
                "已保存的访问令牌无法在本机解密（可能来自其他电脑或用户），"
                "请重新填写后再测试连接。")
            self._test_status.setStyleSheet(
                f"color: {tc('accent_red')}; background: transparent;")

        self._apply_auto_push_state(self._url_row.text())

    # ── UI ───────────────────────────────────────────────────────
    def _build_connect_group(self, url: str, user: str, token: str):
        group = self.add_group("仓库连接")

        self._url_row = line_edit_row(
            "link.svg", "仓库地址",
            "支持 GitHub / Gitee / 自建 Git 等任意 HTTPS 远程；推荐使用私有仓库",
            url, "https://github.com/用户名/仓库.git",
        )
        self._url_row.lineEdit.editingFinished.connect(self._on_url_edited)
        group.addSettingCard(self._url_row)

        self._user_row = line_edit_row(
            "github.svg", "用户名",
            "GitHub / Gitee 用户名或组织名",
            user, "用户名",
        )
        self._user_row.lineEdit.editingFinished.connect(self._on_user_edited)
        group.addSettingCard(self._user_row)

        self._token_row = line_edit_row(
            "key.svg", "访问令牌",
            "令牌仅以加密形式保存在本机，不会明文落盘",
            token, "ghp_... 或 Gitee 私人令牌",
            password=True,
        )
        self._token_row.lineEdit.editingFinished.connect(self._on_token_edited)
        group.addSettingCard(self._token_row)

        self._test_row = button_row(
            "check.svg", "连接测试",
            "使用当前仓库地址与凭据执行一次 ls-remote",
            "测试连接",
            button_type=_TestLoadingButton,
        )
        self._test_row.clicked.connect(self._on_test_clicked)
        group.addSettingCard(self._test_row)
        return group

    def _build_sync_group(self, auto_commit: bool, auto_push: bool):
        group = self.add_group("同步行为")

        self._auto_commit_switch = switch_row(
            "refresh.svg", "自动存档",
            "每 5 分钟保存一次快照，最多保留 50 条",
            auto_commit,
            lambda checked: self._save(vcs_auto_commit=bool(checked)),
        )
        group.addSettingCard(self._auto_commit_switch)

        self._auto_push_switch = switch_row(
            "download.svg", "自动推送",
            "提交成功后静默推送；失败不弹窗打扰",
            auto_push,
            lambda checked: self._save(vcs_auto_push=bool(checked)),
        )
        group.addSettingCard(self._auto_push_switch)
        return group

    def _build_guide_group(self):
        group = self.add_group("如何获取访问令牌")
        group.addSettingCard(info_row(
            "github.svg", "GitHub",
            "Settings → Developer settings → Personal access tokens；勾选 repo 权限",
        ))
        group.addSettingCard(info_row(
            "link.svg", "Gitee",
            "设置 → 安全设置 → 私人令牌；勾选 projects 权限",
        ))
        group.addSettingCard(info_row(
            "info.svg", "提示",
            "令牌只用于本机推送 / 拉取；请使用私有仓库保存项目历史",
        ))
        return group

    # ── 即时保存 ────────────────────────────────────────────────
    def _save(self, **kwargs) -> None:
        if not kwargs:
            return
        try:
            if self._mw is not None:
                self._mw._app_cfg.save_config(**kwargs)
                mgr = getattr(self._mw, "_vcs_mgr", None)
                if mgr is not None:
                    mgr.refresh_after_settings()
        except Exception:
            _logger.warning("保存远程仓库配置失败", exc_info=True)
        self._flash_saved()

    def _flash_saved(self):
        if self._saved_label is None:
            return
        self._saved_label.setText("已自动保存")
        self._saved_label.setStyleSheet(
            f"color: {tc('accent_green')}; background: transparent;")
        if self._saved_reset_timer is not None:
            self._saved_reset_timer.stop()
        self._saved_reset_timer = QTimer(self)
        self._saved_reset_timer.setSingleShot(True)
        self._saved_reset_timer.timeout.connect(self._reset_saved_label)
        self._saved_reset_timer.start(2200)

    def _reset_saved_label(self):
        try:
            self._saved_label.setText("修改后自动保存")
            self._saved_label.setStyleSheet(
                f"color: {tc('muted')}; background: transparent;")
        except RuntimeError:
            pass

    def _flash_error(self, message: str):
        """红字提示（不自动消失，直到下一次成功保存或用户修改）。"""
        if self._saved_label is None:
            return
        if self._saved_reset_timer is not None:
            self._saved_reset_timer.stop()
        self._saved_label.setText(message)
        self._saved_label.setStyleSheet(
            f"color: {tc('accent_red')}; background: transparent;")

    def _on_url_edited(self):
        url, stripped = _strip_credentials(self._url_row.text().strip())
        if stripped:
            self._url_row.lineEdit.setText(url)
            self._flash_error(
                "已从地址中移除账号/令牌，请分别填到「用户名」与「访问令牌」")
        self._save(vcs_remote_url=url)
        self._apply_auto_push_state(url)

    def _on_user_edited(self):
        self._save(vcs_remote_user=self._user_row.text().strip())

    def _on_token_edited(self):
        token = self._token_row.text().strip()
        enc = _encrypt_token(token) if token else ""
        if token and not enc:
            # DPAPI 不可用时绝不假装已保存（否则推送会拿空令牌匿名请求）
            self._flash_error("令牌保存失败：本机加密不可用，凭据未写入配置")
            return
        self._save(vcs_remote_token_enc=enc)

    def _apply_auto_push_state(self, url: str):
        enabled = bool((url or "").strip())
        self._auto_push_switch.setEnabled(enabled)
        if not enabled and self._auto_push_switch.isChecked():
            self._auto_push_switch.setChecked(False)
            self._save(vcs_auto_push=False)
        self._auto_push_switch.setToolTip(
            "" if enabled else "请先填写仓库地址，再开启自动推送")

    # ── 连接测试 ────────────────────────────────────────────────
    def _on_test_clicked(self):
        url = self._url_row.text().strip()
        if not url:
            from components.dialogs.popup_dialog import CustomDialog
            CustomDialog.warning(self, "提示", "请先填写仓库地址")
            return
        if self._test_worker is not None and self._test_worker.isRunning():
            return

        token = self._token_row.text().strip()
        if self._test_reset_timer is not None:
            self._test_reset_timer.stop()
        self._apply_test_state(_TEST_IDLE)
        self._test_row.button.setText("连接中…")
        self._test_row.set_loading(True)
        self._test_state = _TEST_RUNNING
        self._test_status.setText("正在连接…")
        self._test_status.setStyleSheet(
            f"color: {tc('subtext')}; background: transparent;")

        worker = VCSSyncWorker(
            task="test", project_dir="", remote_url=url,
            username=self._user_row.text().strip(), password=token,
        )
        worker.done.connect(self._on_test_done)
        # 引用必须持有到线程结束：done 在 run() 内发出，提前置 None
        # 会在 run 未退出时析构 QThread（Destroyed while running）
        worker.finished.connect(self._on_test_worker_finished)
        self._test_worker = worker
        worker.start()
        self._start_test_watchdog()

    # ── 按钮状态与配色 ──────────────────────────────────────────
    def _style_test_button(self, background: str, hover: str,
                           pressed: str = "") -> None:
        """三态内联配色（正常 / 悬停 / 按下），颜色一律走 tc()。"""
        pressed = pressed or hover
        self._test_row.button.setStyleSheet(
            "QPushButton {\n"
            f"    background-color: {background};\n"
            f"    color: {tc('white')};\n"
            "    border: none;\n"
            "    border-radius: 6px;\n"
            "}\n"
            f"QPushButton:hover {{ background-color: {hover}; }}\n"
            f"QPushButton:pressed {{ background-color: {pressed}; }}\n"
        )

    def _apply_test_state(self, state: str, message: str = "") -> None:
        """把测试按钮切到指定状态（文案 + 配色 + tooltip）。"""
        self._test_state = state
        button = self._test_row.button
        if state == _TEST_SUCCESS:
            button.setText("已连接")
            button.setToolTip("远程仓库可访问")
            self._style_test_button(tc("accent_green"), tc("accent_green_hover"))
        elif state == _TEST_ERROR:
            red = tc("accent_red")
            button.setText("重试")
            button.setToolTip(message or "上次测试失败")
            self._style_test_button(
                red, QColor(red).darker(115).name(),
                QColor(red).darker(125).name())
        else:
            button.setText("测试连接")
            button.setToolTip("使用当前地址与凭据执行一次连接测试")
            button.setStyleSheet("")

    def _start_test_success_reset(self) -> None:
        """成功 3 秒后回到默认态：按钮是动作入口，不能只当状态标签。"""
        if self._test_reset_timer is None:
            self._test_reset_timer = QTimer(self)
            self._test_reset_timer.setSingleShot(True)
            self._test_reset_timer.timeout.connect(self._on_test_success_reset)
        self._test_reset_timer.start(_TEST_SUCCESS_RESET_MS)

    def _on_test_success_reset(self) -> None:
        if self._test_state == _TEST_SUCCESS:
            self._apply_test_state(_TEST_IDLE)

    def _start_test_watchdog(self) -> None:
        """线程迟迟不回来时兜底落 error 态，不让按钮永久转圈。"""
        if self._test_watchdog is None:
            self._test_watchdog = QTimer(self)
            self._test_watchdog.setSingleShot(True)
            self._test_watchdog.timeout.connect(self._on_test_watchdog)
        self._test_watchdog.start(_TEST_WATCHDOG_MS)

    def _on_test_watchdog(self) -> None:
        if self._test_state != _TEST_RUNNING:
            return
        message = "测试无响应（超过 40 秒），请检查网络后重试"
        _logger.warning("连接测试看门狗触发")
        self._test_row.set_loading(False)
        self._test_status.setText(f"连接失败：{message}")
        self._test_status.setStyleSheet(
            f"color: {tc('accent_red')}; background: transparent;")
        self._apply_test_state(_TEST_ERROR, message)

    def _on_test_worker_finished(self):
        if self._test_watchdog is not None:
            self._test_watchdog.stop()
        worker, self._test_worker = self._test_worker, None
        if worker is not None:
            worker.deleteLater()

    def _on_test_done(self, result: dict):
        """测试线程回调（bound method，避免 lambda 在模态框期访问冲突）。"""
        try:
            if self._test_watchdog is not None:
                self._test_watchdog.stop()
            self._test_row.set_loading(False)
            if result.get("success"):
                self._test_status.setText("连接成功")
                self._test_status.setStyleSheet(
                    f"color: {tc('accent_green')}; background: transparent;")
                self._apply_test_state(_TEST_SUCCESS)
                self._start_test_success_reset()
            else:
                message = result.get("error", "未知错误")
                self._test_status.setText(f"连接失败：{message}")
                self._test_status.setStyleSheet(
                    f"color: {tc('accent_red')}; background: transparent;")
                self._apply_test_state(_TEST_ERROR, message)
        except RuntimeError:
            _logger.debug("测试回调到达时设置页已销毁")
        except Exception:
            _logger.exception("处理连接测试结果失败")

    def on_page_activated(self) -> None:
        self._apply_auto_push_state(self._url_row.text())
        # 主题可能已切换：内联配色是快照，切回本页时按当前状态重取色
        if self._test_state in (_TEST_SUCCESS, _TEST_ERROR):
            self._apply_test_state(
                self._test_state, self._test_row.button.toolTip())

    def collect_values(self) -> dict:
        token = self._token_row.text().strip()
        # 令牌框为空时保留已存密文：解密失败仍属同一用户，不应因开关页而清空
        enc = _encrypt_token(token) if token else self._stored_token_enc
        return {
            "vcs_remote_url": self._url_row.text().strip(),
            "vcs_remote_user": self._user_row.text().strip(),
            "vcs_remote_token_enc": enc,
            "vcs_auto_commit": bool(self._auto_commit_switch.isChecked()),
            "vcs_auto_push": bool(self._auto_push_switch.isChecked()),
        }


def build_page(parent_dialog, current_config: dict) -> QWidget:
    try:
        return RemoteRepoPage(parent_dialog, current_config or {})
    except BaseException:
        _logger.exception("远程仓库设置页构建失败")
        fallback = SettingsPageBase(
            parent_dialog, "远程仓库", "页面加载失败，请查看日志后重试。")
        fallback._remote_repo_fallback = True
        return fallback


def collect_config(page_widget: QWidget) -> dict:
    if getattr(page_widget, "_remote_repo_fallback", False):
        return get_default_config()
    collect = getattr(page_widget, "collect_values", None)
    if callable(collect):
        return collect()
    return get_default_config()
