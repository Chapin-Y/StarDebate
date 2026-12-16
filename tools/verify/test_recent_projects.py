"""「打开最近项目」功能回归（offscreen）。

覆盖：
  1. 配置门面 recent_projects：LRU 去重置顶、上限 8、清除；大小写/分隔符归一。
  2. 启动自动恢复：last_project 失效时状态栏提示且不写 recent；有效时恢复。
  3. 注册表解析：submenu / populate_callback 字段透传，save() 往返无损。
  4. TopNavManager 构建二级子菜单并挂 aboutToPopup → populate 回调。
  5. explorer.populate_recent_menu：空列表、失效置灰、当前项目打点、清除项。
  6. open_recent_project：同项目空操作；切换走 _record_recent 置顶。

用法:
    python -X utf8 tools/verify/test_recent_projects.py
退出码: 0 = 全部通过, 1 = 有失败
"""

import json
import os
import sys
import tempfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication, QMenu, QWidget

from workers.platform.app_config.config_manager import AppConfigManager
from workers.shell.top_nav.top_nav_registry import TopNavRegistry
from workers.shell.top_nav.top_nav_manager import TopNavManager

FAILS = []


def check(cond, msg):
    print(("[OK]  " if cond else "[FAIL]") + " " + msg)
    if not cond:
        FAILS.append(msg)


# ── 1. 配置门面 ──────────────────────────────────────────────
class _StubMW(QWidget):
    def __init__(self):
        super().__init__()
        self.status = []
        self._disabled_features = []
        self.recent = []
        self.last = ""
    def _update_status(self, m):
        self.status.append(m)


def _make_cfg(tmp):
    cfg_file = os.path.join(tmp, "config.json")
    mw = _StubMW()
    mgr = AppConfigManager(mw, cfg_file, os.path.join(tmp, "api.json"))
    return mgr, mw, cfg_file


def test_facade():
    with tempfile.TemporaryDirectory() as tmp:
        mgr, mw, cfg_file = _make_cfg(tmp)
        p = lambda n: os.path.join(tmp, n)
        mgr.add_recent_project(p("A"))
        mgr.add_recent_project(p("B"))
        mgr.add_recent_project(p("C"))
        check(mgr.get_recent_projects()[:3] == [p("C"), p("B"), p("A")], "LRU 最新在前")
        # 去重置顶
        mgr.add_recent_project(p("A"))
        r = mgr.get_recent_projects()
        check(r[0] == p("A") and len(r) == 3, "重复路径去重并置顶")
        check(len([x for x in r if os.path.normcase(x) == os.path.normcase(p("A"))]) == 1, "无重复项")
        # 上限 8
        for i in range(12):
            mgr.add_recent_project(p(f"X{i}"))
        check(len(mgr.get_recent_projects()) == AppConfigManager._RECENT_MAX, "上限 8 条")
        # 持久化往返
        mgr.clear_recent_projects()
        check(mgr.get_recent_projects() == [], "清除后为空")


# ── 2. 启动自动恢复 ──────────────────────────────────────────
def test_auto_load():
    with tempfile.TemporaryDirectory() as tmp:
        mgr, mw, cfg_file = _make_cfg(tmp)
        # 路径失效
        mgr.save_config(project_path=os.path.join(tmp, "gone"))
        built = []
        mw._build_tree_from_path = lambda path: built.append(path)
        class _Exp:
            def populate_tree(self): pass
        mw._project_explorer = _Exp()
        mgr.auto_load_last_project()
        check(built == [], "失效路径不重建树")
        check(any("不存在" in s for s in mw.status), "失效时状态栏提示")
        # 有效路径
        good = os.path.join(tmp, "good")
        os.makedirs(good)
        mgr.save_config(project_path=good)
        mgr.auto_load_last_project()
        check(built == [good], "有效路径恢复重建树")
        check(mgr.get_recent_projects() == [], "自动恢复不写 recent")


# ── 3. 注册表解析 + save 往返 ────────────────────────────────
def test_registry():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "menu.json")
        data = {
            "settings": {},
            "menu_area": [{
                "id": "file_menu", "type": "menu_button", "text": "文件",
                "position": 1, "enabled": True, "section": "menu_area",
                "items": [
                    {"id": "open_project", "type": "sub_menu", "text": "打开项目",
                     "position": 2, "callback": "_on_open_project"},
                    {"id": "recent_projects_menu", "type": "sub_menu", "text": "打开最近项目",
                     "position": 3, "submenu": True, "populate_callback": "_populate_recent_projects"},
                ],
            }],
            "right_area": [],
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        reg = TopNavRegistry(path)
        reg.load()
        item = reg.get_item("file_menu")
        recent = [si for si in item.menu_items if si.id == "recent_projects_menu"][0]
        check(recent.submenu is True, "解析 submenu=True")
        check(recent.populate_callback == "_populate_recent_projects", "解析 populate_callback")
        # save 往返保留字段
        reg.save()
        reg2 = TopNavRegistry(path)
        reg2.load()
        recent2 = [si for si in reg2.get_item("file_menu").menu_items if si.id == "recent_projects_menu"][0]
        check(recent2.submenu is True and recent2.populate_callback == "_populate_recent_projects", "save 往返无损")


# ── 4. TopNavManager 构建二级子菜单 ──────────────────────────
class _PopMW(_StubMW):
    def __init__(self):
        super().__init__()
        self.populated = []
    def _populate_recent_projects(self, menu):
        self.populated.append(menu)
        menu.addAction("填充项")

def test_topnav_build(app):
    mw = _PopMW()
    # 直接构造一个含 submenu 项的 TopNavItem
    from workers.shell.top_nav.top_nav_registry import TopNavItem, TopNavSubItem
    class _FakeReg:
        button_min_width = 70
        button_height = 30
    item = TopNavItem(id="file_menu", item_type="menu_button", text="文件", position=1,
                      menu_items=[
                          TopNavSubItem(id="open_project", text="打开项目", position=1, callback="_on_open_project"),
                          TopNavSubItem(id="recent_projects_menu", text="打开最近项目", position=2,
                                        submenu=True, populate_callback="_populate_recent_projects"),
                      ])
    mgr = TopNavManager(mw, _FakeReg())
    btn, menu = mgr._build_menu_button(item, 70, 30)
    check(btn.menu() is menu, "按钮绑定菜单")
    # 找到嵌套子菜单 action
    subs = [a for a in menu.actions() if a.menu() is not None]
    check(len(subs) == 1, "存在一个二级子菜单")
    submenu = subs[0].menu()
    check(submenu.objectName() == "topNavMenu", "子菜单 objectName=topNavMenu")
    # 触发 aboutToShow → populate 被调用
    submenu.aboutToShow.emit()
    check(len(mw.populated) == 1 and submenu.actions()[0].text() == "填充项",
          "aboutToShow 触发 populate 回调并填充")


# ── 5 & 6. explorer 菜单填充 + 切换 ──────────────────────────
def test_explorer(app):
    from workers.shell.project_explorer.explorer_manager import ProjectExplorerManager
    with tempfile.TemporaryDirectory() as tmp:
        cfg_file = os.path.join(tmp, "config.json")
        good = os.path.join(tmp, "GoodProj")
        os.makedirs(good)
        gone = os.path.join(tmp, "GoneProj")  # 不存在

        class _MW(_StubMW):
            def __init__(self):
                super().__init__()
                self._app_cfg = AppConfigManager(self, cfg_file, os.path.join(tmp, "api.json"))
                self.built = []
                self.saved_paths = []
                self._stdb_editor_mgr = None
            def _build_tree_from_path(self, p):
                self.built.append(p)
            def _save_config(self, p=None, **kw):
                if p: self.saved_paths.append(p)
        mw = _MW()
        # 注入两个 recent（一个有效一个失效）+ 当前项目
        mw._app_cfg.add_recent_project(gone)
        mw._app_cfg.add_recent_project(good)
        exp = ProjectExplorerManager(mw)
        exp._root_path = good  # 当前打开 good

        menu = QMenu()
        exp.populate_recent_menu(menu)
        texts = [a.text() for a in menu.actions()]
        check(any("暂无" not in t for t in texts), "非空列表渲染")
        # good 是当前项目 → 打点；gone 失效 → 置灰
        good_act = [a for a in menu.actions() if "GoodProj" in a.text()][0]
        gone_act = [a for a in menu.actions() if "GoneProj" in a.text()][0]
        check(good_act.text().startswith("●"), "当前项目打点 ●")
        check(good_act.isEnabled(), "当前项目条目状态")
        check(not gone_act.isEnabled(), "失效路径置灰")
        check(menu.actions()[-1].text() == "清除最近项目记录", "底部含清除项")

        # 空列表
        mw._app_cfg.clear_recent_projects()
        menu2 = QMenu()
        exp.populate_recent_menu(menu2)
        check(menu2.actions()[0].text() == "暂无最近项目" and not menu2.actions()[0].isEnabled(),
              "空列表显示置灰提示")

        # open_recent_project：同项目不切换
        exp._root_path = good
        mw._app_cfg.add_recent_project(good)
        exp.open_recent_project(good)
        check(mw.built == [], "点击当前项目为空操作")
        # 切到别的有效项目（有未保存弹窗需 editor；此处 editor=None 直接通过）
        other = os.path.join(tmp, "Other")
        os.makedirs(other)
        exp.open_recent_project(other)
        check(mw.built == [other], "切换有效项目重建树")
        check(mw._app_cfg.get_recent_projects()[0] == other, "切换后新置顶 recent")
        # 失效条目已置灰（不可点）；点击路径会弹模态框，offscreen 下不触发
        check(not [a for a in menu.actions() if "GoneProj" in a.text()][0].isEnabled(),
              "失效条目置灰不可点")


def main():
    app = QApplication.instance() or QApplication([])
    test_facade()
    test_auto_load()
    test_registry()
    test_topnav_build(app)
    test_explorer(app)
    print("\n" + ("全部通过 ✅" if not FAILS else f"失败 {len(FAILS)} 项 ❌"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
