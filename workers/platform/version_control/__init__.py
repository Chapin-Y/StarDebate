"""版本管理模块 — 基于 git 逻辑的项目版本控制与远程仓库同步

公开：VersionControlManager（挂到主窗口 self._vcs_mgr）
"""
from .version_control_manager import VersionControlManager

__all__ = ["VersionControlManager"]
