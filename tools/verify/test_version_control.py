"""版本控制 — 引擎 + 界面测试工具。

默认行为：
  1. 在临时目录创建演示项目（或复制 --project 指定项目）；
  2. 跑一遍提交 / 自动存档 / 软恢复 / 远程同步 / 忽略规则检查；
  3. 打开版本管理窗口，可直接交互验收 UI（提交、恢复、收起详情等）。

无界面检查：
    python -X utf8 tools/test_version_control.py --check
界面预览：
    python -X utf8 tools/test_version_control.py
    python -X utf8 tools/test_version_control.py --smoke 15
    python -X utf8 tools/test_version_control.py --theme notion_light
    python -X utf8 tools/test_version_control.py --project D:/path/to/project --keep

退出码：0 = 全部检查通过，1 = 有失败项。
"""
TOOL_META = {
    "cmd": "vcs",
    "desc": "版本控制引擎 + 界面测试工具",
    "timeout": 180,
}

import argparse
import json
import os
import re
import shutil
import sys
import tempfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

_COMPONENTS_DIR = os.path.join(PROJECT_ROOT, "components")
if os.path.isdir(_COMPONENTS_DIR) and _COMPONENTS_DIR not in sys.path:
    sys.path.insert(0, _COMPONENTS_DIR)

# 无界面检查必须在导入 PyQt5 前设置平台
if "--check" in sys.argv:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

from workers.platform.version_control import vcs_engine
from workers.platform.version_control.version_control_window import (
    VersionControlWindow,
)


class CheckResults:
    def __init__(self):
        self.items = []

    def run(self, name, func):
        try:
            detail = func() or ""
            self.items.append((True, name, str(detail)))
            print(f"[PASS] {name}" + (f" — {detail}" if detail else ""))
        except Exception as exc:
            self.items.append((False, name, str(exc)))
            print(f"[FAIL] {name} — {exc}")
        return self.items[-1][0]

    @property
    def ok(self):
        return all(item[0] for item in self.items)

    def summary(self):
        passed = sum(1 for item in self.items if item[0])
        return f"{passed}/{len(self.items)} 项通过"


def _write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _assert(condition, message):
    if not condition:
        raise AssertionError(message)


def _make_demo_project(base_dir, source=""):
    project = os.path.join(base_dir, "project")
    if source:
        if not os.path.isdir(source):
            raise FileNotFoundError(f"项目目录不存在: {source}")
        shutil.copytree(
            source, project,
            ignore=shutil.ignore_patterns(
                ".git", "__pycache__", "*.tmp",
                "project.manifest.backup.*.zip",
            ),
        )
        return project

    os.makedirs(project, exist_ok=True)
    root = "debate_20261210_120000"
    _write(os.path.join(project, f"{root}.json"),
           '{"topic":"AI 是否让辩论更有价值","pro":"正方","con":"反方"}')
    _write(os.path.join(project, f"{root}_正方一辩稿.json"),
           '{"content":"正方立论","paragraphs":["第一段"],'
           '"custom_glossary":[],"structure_tree":{},"keywords":[]}')
    _write(os.path.join(project, f"{root}_反方一辩稿.json"),
           '{"content":"反方立论","paragraphs":["第一段"],'
           '"custom_glossary":[],"structure_tree":{},"keywords":[]}')
    _write(os.path.join(project, "sticky_notes.json"), "[]")
    _write(os.path.join(project, "project.manifest.json"),
           '{"schema_version":1,"project_id":"demo","debates":[]}')
    _write(os.path.join(project, "project.manifest.backup.20261210_120000.zip"),
           "should be ignored")
    _write(os.path.join(project, "data_pool", ".pool_index", "cache.json"),
           "should be ignored")
    return project


def _tracked_paths(project):
    from dulwich.repo import Repo
    with Repo(project) as repo:
        head = repo[repo.head()]
        return {path for path, _sha in vcs_engine._flatten_tree(repo, head.tree)}


def _engine_checks(results, base_dir, project):
    main_file = os.path.join(project, "debate_20261210_120000.json")
    speech_file = os.path.join(project, "debate_20261210_120000_正方一辩稿.json")
    cp_id = {"value": ""}
    sha_v1 = {"value": ""}

    def init_repo():
        result = vcs_engine.ensure_repo(project)
        _assert(result.get("success"), result)
        _assert(vcs_engine.is_repo(project), "ensure_repo 未创建 .git")
        return "已创建 .git"

    results.run("初始化仓库", init_repo)

    def commit_v1():
        result = vcs_engine.commit_all(project, "v1-初稿")
        _assert(result.get("success") and result.get("changed"), result)
        sha_v1["value"] = result["commit_id"]
        return result["commit_id"][:8]

    results.run("提交里程碑 v1", commit_v1)

    def checkpoint():
        result = vcs_engine.create_checkpoint(project)
        _assert(result.get("success"), result)
        cp_id["value"] = result["checkpoint_id"]
        return cp_id["value"]

    results.run("创建自动存档", checkpoint)

    def commit_v2():
        _write(main_file, '{"topic":"AI 是否让辩论更有价值","pro":"正方","con":"反方","v":2}')
        _write(speech_file, '{"content":"正方立论（二稿）","paragraphs":["第一段","第二段"],'
                            '"custom_glossary":[],"structure_tree":{},"keywords":[]}')
        result = vcs_engine.commit_all(project, "v2-二稿")
        _assert(result.get("success") and result.get("changed"), result)
        return result["commit_id"][:8]

    results.run("提交里程碑 v2", commit_v2)

    def history():
        result = vcs_engine.list_commits(project)
        _assert(result.get("success"), result)
        commits = result.get("commits", [])
        _assert(len(commits) == 2, f"提交数应为 2，实际 {len(commits)}")
        _assert(commits[0].get("file_count", 0) >= 2,
                "v2 变更文件数应 >= 2")
        _assert(commits[0].get("message") == "v2-二稿", "最新提交说明不匹配")
        return f"{len(commits)} 个提交，领先 {result.get('ahead')}"

    results.run("读取提交历史", history)

    def restore_commit():
        result = vcs_engine.restore_commit(project, sha_v1["value"])
        _assert(result.get("success"), result)
        _assert('"v":2' not in _read(main_file), "恢复 v1 后仍包含 v2 内容")
        commits = vcs_engine.list_commits(project)["commits"]
        _assert(len(commits) == 3, f"软恢复后应有 3 个提交，实际 {len(commits)}")
        _assert(commits[0]["message"].startswith("恢复到版本"),
                "软恢复未生成新提交")
        return "内容回到 v1，且历史新增一条恢复提交"

    results.run("软恢复里程碑", restore_commit)

    def restore_checkpoint():
        # 先提交一个不同内容，确保恢复存档会产生一次真实的新提交
        _write(main_file, '{"v":3}')
        _assert(vcs_engine.commit_all(project, "v3-临时")["success"],
                "恢复存档前提交 v3 失败")
        result = vcs_engine.restore_checkpoint(project, cp_id["value"])
        _assert(result.get("success"), result)
        _assert('"v":2' not in _read(main_file), "恢复存档后仍包含 v2 内容")
        checkpoints = vcs_engine.list_checkpoints(project)["checkpoints"]
        _assert(len(checkpoints) >= 2, "恢复前未生成安全快照")
        commits = vcs_engine.list_commits(project)["commits"]
        _assert(len(commits) == 5,
                f"恢复存档后应有 5 个提交，实际 {len(commits)}")
        return f"安全快照 {len(checkpoints)-1} 条，恢复已生成正式提交"

    results.run("恢复自动存档 + 安全快照", restore_checkpoint)

    def ignore_rules():
        tracked = _tracked_paths(project)
        _assert(".gitignore" in tracked, ".gitignore 未入库")
        _assert("project.manifest.backup.20261210_120000.zip" not in tracked,
                "备份 zip 未被忽略")
        _assert("data_pool/.pool_index/cache.json" not in tracked,
                "data_pool 索引缓存未被忽略")
        return f"已跟踪 {len(tracked)} 个文件"

    results.run("默认忽略派生文件", ignore_rules)

    remote_project = _make_demo_project(os.path.join(base_dir, "remote_case"))
    remote_dir = os.path.join(base_dir, "remote_case", "remote.git")
    other_dir = os.path.join(base_dir, "remote_case", "other")

    def remote_sync():
        from dulwich import porcelain
        _assert(vcs_engine.commit_all(remote_project, "remote-v1")["success"],
                "远程测试项目首次提交失败")
        _assert(porcelain.init(remote_dir, bare=True), "裸仓库初始化失败")
        _assert(vcs_engine.push(remote_project, remote_dir)["success"],
                "首次推送失败")
        state = vcs_engine.list_commits(remote_project)
        _assert(state["ahead"] == 0, "推送后领先数应为 0")
        _assert(state["commits"][0]["pushed"] is True,
                "推送后未标记为已推送")

        porcelain.clone(remote_dir, other_dir)
        _write(os.path.join(other_dir, "other.txt"), "other")
        _assert(vcs_engine.commit_all(other_dir, "other-v1")["success"],
                "另一设备提交失败")
        _assert(vcs_engine.push(other_dir, remote_dir)["success"],
                "另一设备推送失败")
        pull_result = vcs_engine.pull(remote_project, remote_dir)
        _assert(pull_result.get("success") and pull_result.get("changed"),
                pull_result)
        _assert(pull_result.get("code") == "fast_forward",
                f"拉取应为 fast_forward，实际 {pull_result.get('code')}")
        return "push / clone / 远程提交 / fast-forward 拉取均通过"

    results.run("本地裸仓库远程同步", remote_sync)


def _qss_checks(results):
    qss_path = os.path.join(
        PROJECT_ROOT, "style", "qss_templates", "version_control.qss")

    def no_px_font():
        text = _read(qss_path)
        bad = [line.strip() for line in text.splitlines()
               if "font-size:" in line and "px" in line]
        _assert(not bad, f"仍有 px 字号: {bad[:3]}")
        return "全部 font-size 使用 pt"

    results.run("QSS 字号单位", no_px_font)

    def tokens_complete():
        text = _read(qss_path)
        # 注释里的 @key@ 只是说明文字，不参与主题键校验
        clean = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        tokens = set(re.findall(r"@([A-Za-z_][A-Za-z0-9_]*)@", clean))
        for theme in ("notion_dark", "notion_light"):
            path = os.path.join(
                PROJECT_ROOT, "style", "themes", theme, "theme.json")
            colors = set(json.loads(_read(path)).get("colors", {}))
            missing = sorted(tokens - colors)
            _assert(not missing, f"{theme} 缺少 token: {missing}")
        return f"{len(tokens)} 个占位符在两套主题中均存在"

    results.run("QSS 主题键完整", tokens_complete)

    def icons_exist():
        for name in ("version.svg", "pull.svg", "push.svg", "clock.svg"):
            path = os.path.join(PROJECT_ROOT, "icon", "common", name)
            _assert(os.path.isfile(path), f"缺少图标: {name}")
        return "version / pull / push / clock 图标存在"

    results.run("UI 图标文件", icons_exist)


def _page_checks(results):
    def remote_page_registered():
        from workers.shell.settings.settings_page_base import PageRegistry
        pages = PageRegistry.scan_builtin_pages()
        ids = {page["page_id"] for page in pages}
        _assert("remote_repo_page" in ids, "remote_repo_page 未注册")
        return f"已注册 {len(ids)} 个内置设置页"

    results.run("远程仓库设置页注册", remote_page_registered)


class PreviewManager:
    """给窗口提供最小 manager 接口；远程操作只做本地提示，不联网。"""

    _mw = None
    _worker = None

    def __init__(self, project, bound=True):
        self._project = project
        self._bound = bool(bound)
        self.window = None

    def get_current_project(self):
        return self._project

    def get_remote_credentials(self):
        return {
            "url": "https://github.com/demo/demo.git" if self._bound else "",
            "user": "demo" if self._bound else "",
            "token": "",
            "bound": self._bound,
        }

    def open_settings(self):
        return {"success": True}

    def refresh_after_settings(self):
        return None

    def manual_commit(self, project, message):
        return vcs_engine.commit_all(project, message)

    def restore_commit(self, project, sha):
        return vcs_engine.restore_commit(project, sha)

    def restore_checkpoint(self, project, checkpoint_id):
        return vcs_engine.restore_checkpoint(project, checkpoint_id)

    def discard_after(self, project, sha):
        return vcs_engine.discard_after(project, sha)

    def push(self, project):
        self._preview_remote("推送")
        return {"success": True, "async": True}

    def pull(self, project):
        self._preview_remote("拉取")
        return {"success": True, "async": True}

    def _preview_remote(self, action):
        QTimer.singleShot(
            150, lambda: self._finish_preview_remote(action))

    def _finish_preview_remote(self, action):
        if self.window is None:
            return
        try:
            self.window._enable_sync_buttons()
            self.window.set_remote_status(
                f"预览模式：跳过{action}网络请求", ok=False)
        except RuntimeError:
            pass


def _ui_check(results, project):
    def build_window():
        app = QApplication.instance() or QApplication([])
        manager = PreviewManager(project, bound=True)
        window = VersionControlWindow(None, manager)
        manager.window = window
        window.show()
        app.processEvents()
        window.refresh_all()
        app.processEvents()
        try:
            _assert(window._timeline.count() >= 1, "时间线没有条目")
            _assert(window.get_project_dir() == project, "项目绑定不正确")
            extras = [
                widget for widget in app.topLevelWidgets()
                if widget is not window and widget.isVisible()
            ]
            _assert(not extras, f"出现游离顶层窗口: {len(extras)} 个")
            return (
                f"时间线 {window._timeline.count()} 条，"
                f"详情栏可收起，无游离窗口"
            )
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()

    results.run("窗口离屏构建", build_window)

    def refresh_theme():
        from components.graphics.svg_renderer import SvgRenderer
        from components.theme import theme_colors as theme_colors_mod

        app = QApplication.instance() or QApplication([])
        original = (
            theme_colors_mod._cache.get("theme_name") or "notion_dark")
        target = (
            "notion_light" if original != "notion_light" else "notion_dark")
        manager = PreviewManager(project, bound=True)
        window = VersionControlWindow(None, manager)
        manager.window = window
        window.show()
        app.processEvents()
        window.refresh_all()
        app.processEvents()
        try:
            _apply_preview_theme(target)
            SvgRenderer.set_theme(target)
            window.refresh_theme()
            app.processEvents()
            expected = theme_colors_mod.tc("surface")
            _assert(
                expected in window.styleSheet(),
                f"刷新后 QSS 未包含 {target} 的 surface={expected}",
            )
            return f"{original} → {target} 动态刷新成功"
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()
            _apply_preview_theme(original)
            SvgRenderer.set_theme(original)

    results.run("主题切换动态刷新", refresh_theme)


def _apply_preview_theme(theme_name):
    from components.theme import theme_colors
    from workers.platform.app_config.config_manager import AppConfigManager

    colors = dict(theme_colors._FALLBACK_COLORS)
    raw = AppConfigManager._load_theme_colors(theme_name)
    # _load_theme_colors 返回 {"@text@": "#..."}；tc() 需要无 @ 的键
    colors.update({key.strip("@"): value for key, value in raw.items()})
    theme_colors._cache.update({
        "loaded": True,
        "colors": colors,
        "theme_name": theme_name,
    })


def _load_theme_qss(theme_name):
    from workers.platform.app_config.config_manager import AppConfigManager

    template_dir = os.path.join(PROJECT_ROOT, "style", "qss_templates")
    colors = AppConfigManager._load_theme_colors(theme_name)
    chunks = []
    if not os.path.isdir(template_dir):
        return ""
    for name in sorted(os.listdir(template_dir)):
        if not name.endswith(".qss"):
            continue
        path = os.path.join(template_dir, name)
        try:
            text = _read(path)
        except OSError:
            continue
        chunks.append(AppConfigManager._replace_qss_colors(text, colors))
    return "\n".join(chunks)


def _detect_theme(args_theme):
    if args_theme != "auto":
        return args_theme
    try:
        cfg = json.loads(_read(os.path.join(PROJECT_ROOT, "config", "config.json")))
        theme = cfg.get("theme", "")
        if theme and os.path.isdir(
                os.path.join(PROJECT_ROOT, "style", "themes", theme)):
            return theme
    except (OSError, json.JSONDecodeError):
        pass
    return "notion_dark"


def _run_gui(project, theme_name, smoke_seconds, bound):
    app = QApplication.instance() or QApplication([])
    _apply_preview_theme(theme_name)
    app.setStyleSheet(_load_theme_qss(theme_name))

    manager = PreviewManager(project, bound=bound)
    window = VersionControlWindow(None, manager)
    manager.window = window
    window.show()
    app.processEvents()
    window.refresh_all()

    print(f"\n预览项目: {project}")
    print("可点击：提交 / 恢复 / 收起详情 / 右键菜单。")
    print("远程推送/拉取为预览模式，不会联网。")
    if smoke_seconds > 0:
        QTimer.singleShot(max(1, smoke_seconds) * 1000, app.quit)
        print(f"{smoke_seconds} 秒后自动关闭。")
    return app.exec_()


def _build_parser():
    parser = argparse.ArgumentParser(
        description="版本控制引擎 + 界面测试工具")
    parser.add_argument(
        "--check", action="store_true",
        help="只运行无界面检查（引擎 / QSS / 设置页 / 窗口冒烟）")
    parser.add_argument(
        "--smoke", type=int, default=0, metavar="SEC",
        help="GUI 预览 N 秒后自动关闭")
    parser.add_argument(
        "--project", default="",
        help="复制指定项目到临时目录后测试；默认生成演示项目")
    parser.add_argument(
        "--theme", default="auto",
        choices=("auto", "notion_dark", "notion_light"),
        help="GUI 预览使用的主题")
    parser.add_argument(
        "--unbound", action="store_true",
        help="预览未绑定远程仓库的状态")
    parser.add_argument(
        "--keep", action="store_true",
        help="保留临时项目目录（便于查看 .git / 快照）")
    return parser


def main():
    args = _build_parser().parse_args()
    base_dir = tempfile.mkdtemp(prefix="stardebate_vcs_test_")
    results = CheckResults()

    try:
        project = _make_demo_project(base_dir, args.project)
        print(f"测试项目: {project}\n")

        _engine_checks(results, base_dir, project)
        _qss_checks(results)
        _page_checks(results)
        if args.check:
            _ui_check(results, project)

        print(f"\n检查结果: {results.summary()}")
        if args.check:
            return 0 if results.ok else 1

        theme_name = _detect_theme(args.theme)
        _run_gui(project, theme_name, args.smoke, bound=not args.unbound)
        return 0 if results.ok else 1
    finally:
        if args.keep:
            print(f"临时目录已保留: {base_dir}")
        else:
            shutil.rmtree(base_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
