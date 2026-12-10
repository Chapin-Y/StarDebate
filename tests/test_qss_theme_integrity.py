# -*- coding: utf-8 -*-
"""回归清单：QSS 主题体系的静态一致性

这三条不依赖 GUI，纯静态扫描，用来兜住一类不会报错、只会「样式静默失效」的缺陷：

  1. ``DEFERRED_QSS_CONTAINERS`` 里的容器 objectName 必须真的被某个控件设置——
     容器名写错时 DeferredStyleApplier 永远等不到匹配的 Show 事件，整份 QSS
     一条规则都不会应用，控件回落到 Qt 默认浅色调色板（深色主题下出现白块）。
  2. 每份延迟样式表必须真实存在。
  3. 模板里用到的每个 ``@key@`` 必须在 notion_dark / notion_light 两套
     theme.json 里都有定义，否则渲染时属性失效并刷 warning。
"""

import json
import os
import re

import pytest

from workers.platform.app_config.config_manager import AppConfigManager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_DIR = os.path.join(ROOT, "style", "qss_templates")
THEME_NAMES = ("notion_dark", "notion_light")
SKIP_DIRS = {".venv", "__pycache__", ".git", "临时文件", "PRE_Packaged",
             "Packaged", "backups", "dist", ".pytest_cache"}

SET_OBJECT_NAME = re.compile(r"setObjectName\(\s*[\"']([^\"']+)[\"']")
PLACEHOLDER = re.compile(r"@(\w+)@")
CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)

# 由运行期代码注入的路径占位符，不属于 theme.json 的颜色键。
# 例：debug_console_window.py 在渲染前把 @icon_dir@ 替换为 icon/common 的绝对路径。
RUNTIME_PLACEHOLDERS = {"icon_dir"}


def _iter_py_files():
    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            if name.endswith(".py"):
                yield os.path.join(root, name)


@pytest.fixture(scope="module")
def declared_object_names():
    """全仓 ``setObjectName("...")`` 字面量集合。"""
    names = set()
    for path in _iter_py_files():
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                names.update(SET_OBJECT_NAME.findall(f.read()))
        except OSError:
            continue
    return names


def test_deferred_container_names_exist(declared_object_names):
    """延迟样式的容器 objectName 必须能在源码里找到，否则整份 QSS 静默失效。"""
    missing = {
        qss: container
        for qss, container in AppConfigManager.DEFERRED_QSS_CONTAINERS.items()
        if container not in declared_object_names
    }
    assert not missing, (
        "以下延迟样式的容器 objectName 在源码中不存在（这些 QSS 将一条规则都不生效）: "
        f"{missing}"
    )


def test_deferred_qss_files_exist():
    """延迟注册的每份 QSS 模板都必须真实存在。"""
    missing = [
        qss for qss in AppConfigManager.DEFERRED_QSS_CONTAINERS
        if not os.path.isfile(os.path.join(TEMPLATE_DIR, qss))
    ]
    assert not missing, f"DEFERRED_QSS_CONTAINERS 指向的模板不存在: {missing}"


def test_qss_placeholders_defined_in_both_themes():
    """所有模板的 @key@ 必须在深浅两套 theme.json 中都有定义。"""
    colors = {}
    for theme in THEME_NAMES:
        with open(os.path.join(ROOT, "style", "themes", theme, "theme.json"),
                  encoding="utf-8") as f:
            colors[theme] = set(json.load(f)["colors"])

    problems = {}
    for name in sorted(os.listdir(TEMPLATE_DIR)):
        if not name.endswith(".qss"):
            continue
        with open(os.path.join(TEMPLATE_DIR, name), encoding="utf-8") as f:
            text = CSS_COMMENT.sub("", f.read())
        keys = set(PLACEHOLDER.findall(text)) - RUNTIME_PLACEHOLDERS
        for theme in THEME_NAMES:
            missing = sorted(keys - colors[theme])
            if missing:
                problems[f"{theme}/{name}"] = missing

    assert not problems, f"模板引用了主题里未定义的占位符: {problems}"
