"""离线预览在线更新弹窗 UI（假数据，无需网络）。

用于在不触发真实更新检查的情况下，人工验收 GitHubUpdateDialog 的
摘要模式 / 全文模式 / 测试版 / 多补丁链四种形态。

用法:
    python -X utf8 tools/preview_update_dialog.py            # 正式版（manifest 差分）
    python -X utf8 tools/preview_update_dialog.py --beta     # 测试版（单条）
    python -X utf8 tools/preview_update_dialog.py --chain    # 多补丁链（发现 N 个更新）
    python -X utf8 tools/preview_update_dialog.py --smoke    # 冒烟：0.6s 自动关闭
    （--smoke 可与场景参数叠加，如 --beta --smoke）
"""

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

_STABLE_NOTES = """## 摘要
- 更新弹窗重做为现代卡片风格
- 新增差分更新的文件变更摘要
- 修复主题切换后按钮文字不更新

> 本版本重做在线更新弹窗，并让更新说明更聚焦。

### ✨ 新增
- 在线更新弹窗改版为现代卡片布局
- Release 正文新增「## 摘要」区块

### ⚡ 优化
- 摘要模式不再加载完整 Markdown，打开更快

### 🐛 修复
- 修复关闭更新弹窗后仍提示更新的问题
"""

_BETA_NOTES = """## 摘要
- 更新弹窗重做为现代卡片风格
- 新增测试版更新风险提示
- 修复主题切换后按钮文字不更新

> 测试版包含尚未充分验证的新功能。

### ✨ 新增
- 在线更新弹窗改版为现代卡片布局

### 🐛 修复
- 修复若干已知问题
"""


def make_chain(scenario: str) -> list[dict]:
    """按场景构造假 release_chain（字段与 update_manager 注入的一致）。"""
    if scenario == "beta":
        return [{
            "version": "6.7.0",
            "current_version": "6.6.1",
            "prerelease": True,
            "release_notes": _BETA_NOTES,
            "html_url": "https://github.com/Chapin-Y/StarDebate/releases/tag/v6.7.0",
            "size": 4 * 1024 * 1024,
            "diff_size": 4 * 1024 * 1024,
            "full_size": 150 * 1024 * 1024,
            "member_count": 37,
            "deleted_count": 3,
        }]

    if scenario == "chain":
        return [
            {
                "version": "6.6.2",
                "current_version": "6.6.1",
                "prerelease": False,
                "release_notes": _STABLE_NOTES,
                "html_url": "https://github.com/Chapin-Y/StarDebate/releases/tag/v6.6.2",
                "size": 2 * 1024 * 1024,
            },
            {
                "version": "6.6.3",
                "prerelease": False,
                "release_notes": _STABLE_NOTES,
                "html_url": "https://github.com/Chapin-Y/StarDebate/releases/tag/v6.6.3",
                "size": 1 * 1024 * 1024,
            },
            {
                "version": "6.7.0",
                "prerelease": True,
                "release_notes": _BETA_NOTES,
                "html_url": "https://github.com/Chapin-Y/StarDebate/releases/tag/v6.7.0",
                "size": 3 * 1024 * 1024,
            },
        ]

    # 默认：正式版 manifest 差分
    return [{
        "version": "6.6.1",
        "current_version": "6.6.0",
        "prerelease": False,
        "release_notes": _STABLE_NOTES,
        "html_url": "https://github.com/Chapin-Y/StarDebate/releases/tag/v6.6.1",
        "size": 2 * 1024 * 1024,
        "diff_size": 2 * 1024 * 1024,
        "full_size": 150 * 1024 * 1024,
        "member_count": 12,
        "deleted_count": 2,
    }]


def main():
    scenario = "stable"
    smoke = False
    debug_size = False
    for arg in sys.argv[1:]:
        a = arg.lstrip("-").lower()
        if a in ("beta", "chain"):
            scenario = a
        elif a == "smoke":
            smoke = True
        elif a == "debug-size":
            debug_size = True

    app = QApplication(sys.argv)

    from workers.platform.updater.github_update_dialog import GitHubUpdateDialog
    dlg = GitHubUpdateDialog(None, make_chain(scenario))

    if smoke:
        QTimer.singleShot(600, dlg.close)

    if debug_size:
        def dump():
            screen = app.primaryScreen()
            print("[DEBUG] dialog", dlg.width(), dlg.height(),
                  "sizeHint", dlg.sizeHint().height())
            print("[DEBUG] summary_panel", dlg._summary_panel.width(),
                  dlg._summary_panel.height(),
                  "hint", dlg._summary_panel.sizeHint().height())
            print("[DEBUG] title", dlg._title_bar.height(),
                  "action", dlg._action_bar.height())
            print("[DEBUG] content totalSizeHint",
                  dlg._content_lay.totalSizeHint().height())
            print("[DEBUG] dpi", screen.logicalDotsPerInch(),
                  "scale", screen.devicePixelRatio())
            lay = dlg._summary_panel.layout()
            for i in range(lay.count()):
                item = lay.itemAt(i)
                w = item.widget()
                if w is None:
                    print(f"[DEBUG] item[{i}] stretch")
                    continue
                print(f"[DEBUG] item[{i}] {w.metaObject().className()} "
                      f"{w.objectName()!r} h={w.height()} hint={w.sizeHint().height()}")
        QTimer.singleShot(500, dump)

    dlg.exec_()


if __name__ == "__main__":
    main()
