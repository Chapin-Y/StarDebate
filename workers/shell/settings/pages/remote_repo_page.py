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
from PyQt5.QtWidgets import QWidget
from qfluentwidgets import BodyLabel

from components.theme.theme_colors import tc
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
    return {
        "vcs_remote_url": "",
        "vcs_remote_user": "",
        "vcs_remote_token_enc": "",
        "vcs_auto_commit": True,
        "vcs_auto_push": False,
    }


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

        full_cfg = {}
        try:
            if self._mw is not None:
                full_cfg = self._mw._app_cfg.load_full_config()
        except Exception:
            _logger.debug("读取完整配置失败", exc_info=True)

        def cfg(key, default=None):
            value = current_config.get(key)
            if value is None:
                value = full_cfg.get(key, default)
            return value

        self._build_connect_group(
            cfg("vcs_remote_url", "") or "",
            cfg("vcs_remote_user", "") or "",
            _decrypt_token(cfg("vcs_remote_token_enc", "") or ""),
        )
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

    def _on_url_edited(self):
        url = self._url_row.text().strip()
        self._save(vcs_remote_url=url)
        self._apply_auto_push_state(url)

    def _on_user_edited(self):
        self._save(vcs_remote_user=self._user_row.text().strip())

    def _on_token_edited(self):
        token = self._token_row.text().strip()
        self._save(vcs_remote_token_enc=_encrypt_token(token))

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
        self._test_row.button.setEnabled(False)
        self._test_row.button.setText("测试中…")
        self._test_status.setText("正在连接…")
        self._test_status.setStyleSheet(
            f"color: {tc('subtext')}; background: transparent;")

        worker = VCSSyncWorker(
            task="test", project_dir="", remote_url=url,
            username=self._user_row.text().strip(), password=token,
        )
        worker.done.connect(self._on_test_done)
        self._test_worker = worker
        worker.start()

    def _on_test_done(self, result: dict):
        """测试线程回调（bound method，避免 lambda 在模态框期访问冲突）。"""
        try:
            self._test_row.button.setEnabled(True)
            self._test_row.button.setText("测试连接")
            if result.get("success"):
                self._test_status.setText("连接成功")
                self._test_status.setStyleSheet(
                    f"color: {tc('accent_green')}; background: transparent;")
            else:
                self._test_status.setText(
                    f"连接失败：{result.get('error', '未知错误')}")
                self._test_status.setStyleSheet(
                    f"color: {tc('accent_red')}; background: transparent;")
        except RuntimeError:
            _logger.debug("测试回调到达时设置页已销毁")
        except Exception:
            _logger.exception("处理连接测试结果失败")
        finally:
            self._test_worker = None

    def on_page_activated(self) -> None:
        self._apply_auto_push_state(self._url_row.text())

    def collect_values(self) -> dict:
        return {
            "vcs_remote_url": self._url_row.text().strip(),
            "vcs_remote_user": self._user_row.text().strip(),
            "vcs_remote_token_enc": _encrypt_token(
                self._token_row.text().strip()),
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
