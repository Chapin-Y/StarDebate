"""把目录重排后的新路径同步到文档与注释（与 relocate_module.py 配套）。

relocate_module.py 只改 `import` 语句；本工具负责剩下的三类：
markdown 正文里的路径、代码注释/文档串里的路径、以及点分模块名形态的引用。

用法：
    # 1) 先改本文件里的 MAPPING（与 relocate_map.json 保持一致）
    # 2) 改文档 / 规则 / 记忆
    .venv\\Scripts\\python.exe tools\\sync_doc_paths.py
    # 3) 批量扫 .py 里的注释残留（apply_to 对任意文件路径可用）
    #    import sys; sys.path.insert(0, "tools"); import sync_doc_paths as S
    #    for f in files: S.apply_to(f)

幂等：新路径不会再命中旧键；PRE_FIX 会先反转早期版本逐段拼接遗留的
`workers/shell.settings` 这类斜杠/点混排假路径。
"""
import glob
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 旧路径 -> 新路径（先长后短，避免子串抢先命中）
MAPPING = [
    # components: 平铺模块归位
    ("components/res_path.py", "components/resources/res_path.py"),
    ("components/icon_loader.py", "components/resources/icon_loader.py"),
    ("components/theme_colors.py", "components/theme/theme_colors.py"),
    ("components/app_qss.py", "components/theme/app_qss.py"),
    ("components/deferred_style.py", "components/theme/deferred_style.py"),
    ("components/placeholder_color.py", "components/theme/placeholder_color.py"),
    ("components/loading_button.py", "components/widgets/loading_button.py"),
    ("components/button_auto_size.py", "components/widgets/button_auto_size.py"),
    ("components/timeout_progress_loader.py",
     "components/widgets/timeout_progress_loader.py"),
    ("components/error_card.py", "components/widgets/error_card.py"),
    ("components/undo_commands.py", "components/undo/undo_commands.py"),
    ("components/undo_coordinator.py", "components/undo/undo_coordinator.py"),
    # components: 空壳包拍平
    ("components/star_button/", "components/widgets/"),
    ("components/star_checkbox/", "components/widgets/"),
    ("components/star_spinbox/", "components/widgets/"),
    ("components/shadow_container/", "components/widgets/"),
    ("components/title_bar/", "components/widgets/"),
    ("components/popup_dialog/", "components/dialogs/"),
    ("components/svg_renderer/", "components/graphics/svg_renderer/"),
    ("components/star_button", "components/widgets/star_button"),
    ("components/star_checkbox", "components/widgets/star_checkbox"),
    ("components/star_spinbox", "components/widgets/star_spinbox"),
    ("components/shadow_container", "components/widgets/shadow_container"),
    ("components/title_bar", "components/widgets/title_bar"),
    ("components/popup_dialog", "components/dialogs/popup_dialog"),
    # workers: 35 平铺目录 -> 8 个域
    ("workers/ai_analysis/", "workers/ai/analysis/"),
    ("workers/ai_control/", "workers/ai/control/"),
    ("workers/ai_expand/", "workers/ai/expand/"),
    ("workers/framework/", "workers/ai/framework/"),
    ("workers/structure/", "workers/ai/structure/"),
    ("workers/web_ai/", "workers/ai/web/"),
    ("workers/speech_editor/", "workers/authoring/speech_editor/"),
    ("workers/speech_writer/", "workers/authoring/speech_writer/"),
    ("workers/stardebate_format/", "workers/authoring/stardebate_format/"),
    ("workers/material_pool/", "workers/materials/material_pool/"),
    ("workers/ref_doc/", "workers/materials/ref_doc/"),
    ("workers/notes/", "workers/materials/notes/"),
    ("workers/new_debate/", "workers/debate/new_debate/"),
    ("workers/tournament/", "workers/debate/tournament/"),
    ("workers/cross_examination/", "workers/debate/cross_examination/"),
    ("workers/training/", "workers/debate/training/"),
    ("workers/star_debate/", "workers/shell/star_debate/"),
    ("workers/nav_bar/", "workers/shell/nav_bar/"),
    ("workers/top_nav/", "workers/shell/top_nav/"),
    ("workers/project_explorer/", "workers/shell/project_explorer/"),
    ("workers/welcome_guide/", "workers/shell/welcome_guide/"),
    ("workers/shortcuts/", "workers/shell/shortcuts/"),
    ("workers/settings/", "workers/shell/settings/"),
    ("workers/plugin_manager/", "workers/extensibility/plugin_manager/"),
    ("workers/extension_manager/", "workers/extensibility/extension_manager/"),
    ("workers/stp_installer/", "workers/extensibility/stp_installer/"),
    ("workers/plugin_panel/", "workers/extensibility/plugin_panel/"),
    ("workers/app_config/", "workers/platform/app_config/"),
    ("workers/api_config_encrypt/", "workers/platform/api_config_encrypt/"),
    ("workers/storage/", "workers/platform/storage/"),
    ("workers/common/", "workers/platform/common/"),
    ("workers/integrity/", "workers/platform/integrity/"),
    ("workers/crash_monitor/", "workers/platform/crash_monitor/"),
    ("workers/startup_banner/", "workers/platform/startup_banner/"),
    ("workers/changelog/", "workers/platform/changelog/"),
    ("workers/updater/", "workers/platform/updater/"),
    ("workers/debug_console/", "workers/diagnostics/debug_console/"),
]

# 点分模块名形态（文档里的 import 示例、插件 manifest 字段等）
# 注意：整段路径统一用 replace("/", ".") 转换，不要逐段拼接——逐段拼接会把
# new_pkg（如 "workers/shell"）里的斜杠泄漏到点分名里，产出
# `workers/shell.settings` 这种斜杠/点混排的假路径。
DOT_MAPPING = []
for old, new in MAPPING:
    if not old.endswith("/"):
        continue
    old_dotted = old[:-1].replace("/", ".") + "."
    new_dotted = new[:-1].replace("/", ".") + "."
    old_mod = old[:-1].rpartition("/")[2]
    new_mod = new[:-1].rpartition("/")[2]
    if old_mod != new_mod:
        # 被拍平的空壳包：components/star_button/ -> components/widgets/，
        # 新目录末段只是分组名，模块名仍是旧目录名
        new_dotted = new_dotted + old_mod + "."
        DOT_MAPPING.append((f"{old_dotted}{old_mod}.", new_dotted))
    DOT_MAPPING.append((old_dotted, new_dotted))
    DOT_MAPPING.append((old_dotted.rstrip("."), new_dotted.rstrip(".")))
# 平铺模块的 .py 映射：补上点分形态（components.theme_colors -> components.theme.theme_colors）
for old, new in MAPPING:
    if not old.endswith(".py"):
        continue
    DOT_MAPPING.append((old[:-3].replace("/", "."), new[:-3].replace("/", ".")))
# 按长度降序，保证「包名.同名模块」的长规则先于短规则命中。
DOT_MAPPING.sort(key=lambda x: -len(x[0]))
# 去重（dir 与 .py 两条途径可能产生相同条目）
_seen = set()
DOT_MAPPING = [x for x in DOT_MAPPING if not (x in _seen or _seen.add(x))]

TARGETS = (glob.glob(os.path.join(REPO, ".qoder", "rules", "*.md"))
           + glob.glob(os.path.join(REPO, ".codebuddy", "rules", "*.md"))
           + [os.path.join(REPO, ".codebuddy", "memory", "MEMORY.md")]
           + glob.glob(os.path.join(REPO, "docs", "dev-docs", "dev-guide", "*.md"))
           + glob.glob(os.path.join(REPO, "docs", "dev-docs", "release-ops", "*.md"))
           + glob.glob(os.path.join(REPO, "docs", "dev-docs", "user-guide", "*.md"))
           + [os.path.join(REPO, "README.md"), os.path.join(REPO, "README.zh.md")])
# 注：docs/dev-docs/bug_fix_records/ 与 docs/log/ 是历史修复记录，不改写其中的
# 当时路径，避免把「故障发生时的布局」伪造成现在的布局。

# 自愈：上一版点分映射把 new_pkg 里的斜杠泄漏进了点分名（如
# `workers/shell.settings`），先精确反转这些确定形状的字符串，再走正常映射。
# 不用模糊正则，避免误伤文档里本来就存在的 `workers/ai_worker.py` 这类正常路径。
PRE_FIX = []
for old, new in MAPPING:
    if not old.endswith("/"):
        continue
    old_mod = old[:-1].rpartition("/")[2]
    new_mod = new[:-1].rpartition("/")[2]
    new_pkg = new[:-1].rpartition("/")[0]
    if old_mod == new_mod and "/" in new_pkg:
        bad = f"{new_pkg}.{new_mod}"
        good = new[:-1].replace("/", ".")
        PRE_FIX.append((bad + ".", good + "."))
        PRE_FIX.append((bad, good))
PRE_FIX.sort(key=lambda x: -len(x[0]))


def apply_to(path):
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    orig = text
    hits = []
    for old, new in PRE_FIX + MAPPING + DOT_MAPPING:
        if old == new or old not in text:
            continue
        n = text.count(old)
        text = text.replace(old, new)
        hits.append((old, new, n))
    if text == orig:
        return None
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return hits


def main():
    changed = {}
    for path in TARGETS:
        hits = apply_to(path)
        if hits is not None:
            changed[os.path.relpath(path, REPO)] = hits
    for rel, hits in changed.items():
        print(f"[UPDATED] {rel}")
        for old, new, n in hits:
            print(f"    {old} -> {new}  x{n}")
    print(f"\n共改写 {len(changed)} 个文件")


if __name__ == "__main__":
    main()
