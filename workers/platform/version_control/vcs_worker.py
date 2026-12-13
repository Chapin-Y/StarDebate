"""VCS 同步后台线程 — push / pull 网络操作不阻塞 UI

用法（manager 侧）：
    self._worker = VCSSyncWorker(task="push", project_dir=..., remote_url=..., ...)
    self._worker.done.connect(self._on_sync_done)
    self._worker.start()

每次操作新建一个 worker 实例；同一时刻只允许一个同步任务（manager 防重入）。
"""
from PyQt5.QtCore import QThread, pyqtSignal

from . import vcs_engine


class VCSSyncWorker(QThread):
    """后台执行 push / pull / test_remote。

    Args:
        task: "push" | "pull" | "test"
        project_dir: 项目文件夹
        remote_url: 远程仓库地址
        username / password: 凭据（GitHub PAT / Gitee 令牌）
        force: push → 强推；pull → 以远程为准（硬重置）
        resolve_commit: pull 时若需硬重置的目标 sha（force 模式下由 engine 自行计算）
    """

    done = pyqtSignal(dict)

    def __init__(self, task: str, project_dir: str, remote_url: str,
                 username: str = "", password: str = "",
                 force: bool = False, parent=None):
        super().__init__(parent)
        self._task = task
        self._project_dir = project_dir
        self._remote_url = remote_url
        self._username = username
        self._password = password
        self._force = force

    def run(self):
        try:
            if self._task == "push":
                result = vcs_engine.push(
                    self._project_dir, self._remote_url,
                    self._username, self._password, force=self._force)
            elif self._task == "pull":
                result = vcs_engine.pull(
                    self._project_dir, self._remote_url,
                    self._username, self._password, force=self._force)
            elif self._task == "test":
                result = vcs_engine.test_remote(
                    self._remote_url, self._username, self._password)
            else:
                result = {"success": False, "error": f"未知同步任务: {self._task}"}
        except Exception as e:  # 双保险：线程内绝不向外抛
            result = {"success": False, "error": f"同步任务异常: {e}"}
        self.done.emit(result)
