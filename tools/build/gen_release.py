"""StarDebate 全量发布包生成器（manifest 差分更新版）。

一个命令产出发行物：
  1. dist/StarDebate_v{ver}_full.zip  — 全量 ZIP（干净项目目录，成员级差分更新载体）
  2. dist/manifest.json               — 文件清单（sha256/大小/ZIP 偏移），差分下载依据
  3. dist/*.exe                       — Inno Setup 安装包（可选，--iss 启用）

差分更新原理（与 workers/platform/updater/diff_downloader.py 配套）：
  - manifest.files 列出每个文件的 path/sha256/size/zoff/zsize
  - zoff = 该文件在 ZIP 中的 local header 偏移，zsize = 压缩后字节数
  - 客户端比对本地文件 sha256 → 仅对不一致的成员发起 HTTP Range 请求
  - delete 判定：客户端持有一份「已安装 manifest」（installed_manifest.json），
    新 manifest 中不存在而已安装 manifest 中存在的文件 = 需删除

用法：
    python tools/gen_release.py                          # 源码全量 ZIP + manifest
    python tools/gen_release.py --to 6.5.0               # 指定目标版本号
    python tools/gen_release.py --to 6.5.0 --bump        # 同时写入 config.json
    python tools/gen_release.py --exe Packaged/v6_5_0/StarDebate.exe    # 嵌入 boot EXE
    python tools/gen_release.py --iss Packaged/v6_5_0/StarDebate_Setup.iss  # 编译安装包
    python tools/gen_release.py --upload                 # gh CLI 创建 draft Release 并上传
    python tools/gen_release.py --dry-run                # 仅预览

前置条件：
  - gh CLI（--upload 时）：winget install GitHub.cli && gh auth login
    注：winget 装完后当前终端 PATH 可能未刷新（gh 命令找不到），
    脚本已内置 C:\\Program Files\\GitHub CLI\\gh.exe 兜底，无需重开终端
  - Inno Setup 6（--iss 时）：ISCC.exe 默认查找 %ProgramFiles(x86)%\\Inno Setup 6
"""

TOOL_META = {
    "cmd": "release",
    "desc": "生成全量发布包与 manifest",
    "danger": True,
    "timeout": 600,
}

import os
import sys
import json
import hashlib
import zipfile
import subprocess
import shutil
import tempfile
import re
import importlib.util
from datetime import datetime, timezone

# Windows 下强制 UTF-8 输出
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ── 排除规则（与 gen_patch.py / update_utils._EXCLUDED_DIRS 保持一致） ──
EXCLUDED_DIRS = {
    "plugins",
    "tests",
    "__pycache__",
    ".git",
    "_update_staging",
    "backups",
    ".codebuddy",
    ".codegraph",
    ".reasonix",
    "exercise_sessions",
    "tools",
    "docs",
    "screenshots",
    "web",
    "extensions",
    "generated-images",
    "Packaged",
    "PRE_Packaged",
    "_patch_tmp",
    "node_modules",
    "temp",
    "exe_log",
    "updata_packages",
    "HarmonyApp",
    "PyQt-SiliconUI-main",
    "临时文件",
}

EXCLUDED_FILES = {
    "_run_update.bat",
    "_post_update.bat",
    ".gitignore",
    ".gitattributes",
    "requirements.txt",
    "requirements-dev.txt",
    "pytest.ini",
    "README.md",
    "README.zh.md",
    "LICENSE",
    "manifest.json",
}

# 运行时可变状态文件：不进 manifest（本地内容与构建时必然不同，纳入会导致每次更新都误判变更）
RUNTIME_STATE_PATHS = {
    "config/aliases.json",
    "config/api_config.example.json",
    "config/api_config.json",
    "config/installed_extensions.json",
    "config/installed_plugins.json",
    "config/keyboard_shortcuts.json",
    "config/log_settings.json",
    "config/menu_main_window.json",
    "config/storage_settings.json",
    "config/stardebate_index.json",
}
# config/config.json 保留字段级升级；完整性修复仍跳过它。
RUNTIME_STATE_PREFIXES = ("config/web_ai_sessions/",)

ISCC_CANDIDATES = [
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"),
]

# EXE 版 boot 只把 exe 同级目录加入 sys.path，pip 包必须随发行物外置
VENDORED_PACKAGES = ["qfluentwidgets", "qframelesswindow", "darkdetect", "dulwich"]

# 出厂配置：git 里的 config.json 是开发者本机状态，发行物必须抹掉用户级开关与机器相关路径。
# 只改 staging 副本，不动工作区的 config.json（开发机继续保留自己的设置）。
FACTORY_CONFIG_OVERRIDES = {
    "developer_mode": False,          # 开发者模式默认关闭
    "update_beta_channel": False,     # 更新尝鲜（接收测试版）默认关闭
    "auto_check_github_update": True,
    "last_project": "",               # 开发机的最近项目路径不可外发
    "disabled_features": [],
    "vcs_remote_url": "",             # 远程仓库地址属于开发机配置不可外发
    "vcs_remote_user": "",
    "vcs_auto_commit": False,
    "vcs_auto_push": False,
    "pypi_mirror": "aliyun",
}
# 机器相关的检查结果缓存/凭据密文/本机路径不可进发行物：
# update_check_cache 会让新装用户首屏就显示「发现新版本」；
# vcs_remote_token_enc 是开发机 DPAPI 密文；recent_projects 与 pe_expanded_keys 含本机路径。
FACTORY_CONFIG_DROP_KEYS = (
    "update_check_cache",
    "vcs_remote_token_enc",
    "recent_projects",
    "pe_expanded_keys",
)


# ════════════════════════════════════════════════════════════════════════
#  基础工具
# ════════════════════════════════════════════════════════════════════════

def run_cmd(args: list, cwd: str = PROJECT_ROOT) -> tuple:
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    return result.returncode, (result.stdout or "").strip(), (result.stderr or "").strip()


def compute_sha256(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _count_files(directory: str) -> int:
    """统计目录下文件数（用于日志输出）。"""
    return sum(len(f) for _, _, f in os.walk(directory))


def is_excluded(rel_path: str) -> bool:
    parts = rel_path.replace("\\", "/").split("/")
    if any(p in EXCLUDED_DIRS for p in parts):
        return True
    if parts[-1] in EXCLUDED_FILES:
        return True
    if parts[-1].endswith((".pyc", ".pyo")):
        return True
    if re.match(r"update_v.+_to_v.+\.zip$", parts[-1]):
        return True
    if rel_path.replace("\\", "/").startswith(RUNTIME_STATE_PREFIXES):
        return True
    if rel_path.replace("\\", "/") in RUNTIME_STATE_PATHS:
        return True
    return False


def apply_factory_defaults(cfg: dict) -> dict:
    """把用户级开关与机器相关状态重置为出厂值（就地修改传入的 dict）。"""
    cfg.update(FACTORY_CONFIG_OVERRIDES)
    for key in FACTORY_CONFIG_DROP_KEYS:
        cfg.pop(key, None)
    return cfg


def read_config_version() -> str:
    path = os.path.join(PROJECT_ROOT, "config", "config.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f).get("version", "1.0.0")


def bump_patch(version: str) -> str:
    parts = version.split(".")
    parts[-1] = str(int(parts[-1]) + 1)
    return ".".join(parts)


def write_config_version(new_version: str):
    path = os.path.join(PROJECT_ROOT, "config", "config.json")
    with open(path, "r", encoding="utf-8") as f:
        config = json.load(f)
    config["version"] = new_version
    config["last_viewed_intro_version"] = new_version
    with open(path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
    print(f"  [bump] config.json version -> {new_version}")


# ── Release「## 摘要」区块（供更新弹窗展示，发布侧强制校验）─────────────
SUMMARY_HEADING = "## 摘要"
SUMMARY_COUNT = 3
SUMMARY_MAX_LEN = 24

_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]"
)
_COMMIT_PREFIX_RE = re.compile(
    r"^(feat|fix|refactor|opt|chore|docs|style|test|perf|build|ci|revert)"
    r"(\([^)]*\))?\s*[:：]\s*",
    re.IGNORECASE,
)
_AUTO_FALLBACKS = ["优化整体使用体验", "修复若干已知问题", "提升运行稳定性"]


def _clean_highlight(text: str) -> str:
    """去掉 emoji 与 commit 前缀，压平空白并截断到 SUMMARY_MAX_LEN 字。"""
    s = _COMMIT_PREFIX_RE.sub("", text.strip())
    s = _EMOJI_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip(" -—")
    return s[:SUMMARY_MAX_LEN]


def extract_release_summary(notes: str) -> list[str]:
    """解析 Release body 的「## 摘要」区块，返回其中的条目（最多 3 条）。"""
    if not notes:
        return []
    lines = notes.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^#{2}\s*摘要\s*$", line.strip()):
            start = i
            break
    if start is None:
        return []
    items = []
    for line in lines[start + 1:]:
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(r"^#{1,6}\s+", stripped):
            break
        m = re.match(r"^[-*•]\s+(.+)$", stripped)
        if m:
            items.append(m.group(1).strip())
        elif items:
            break
    return [i for i in items if i][:SUMMARY_COUNT]


def validate_release_notes(notes: str) -> None:
    """校验「## 摘要」：存在、恰好 3 条、每条 ≤24 字、无 emoji。"""
    items = extract_release_summary(notes)
    if not items:
        raise ValueError(
            "Release body 缺少「## 摘要」区块；请按发布规范补充 3 条摘要（每条 ≤24 字）"
        )
    if len(items) != SUMMARY_COUNT:
        raise ValueError(
            f"「## 摘要」需恰好 {SUMMARY_COUNT} 条，当前为 {len(items)} 条"
        )
    for i, item in enumerate(items, 1):
        if len(item) > SUMMARY_MAX_LEN:
            raise ValueError(
                f"「## 摘要」第 {i} 条超长（{len(item)} 字 > {SUMMARY_MAX_LEN}）: {item}"
            )
        if _EMOJI_RE.search(item):
            raise ValueError(f"「## 摘要」第 {i} 条含 emoji: {item}")


def auto_release_notes(from_tag: str, to_version: str) -> str:
    """从 git commits 自动生成 Release Notes（含合规「## 摘要」区块）。"""
    rc, out, _ = run_cmd(
        ["git", "log", "--oneline", f"{from_tag}..HEAD", "--no-merges"])
    body_lines = []
    summary = []
    if rc == 0 and out:
        for line in out.split("\n"):
            m = re.match(r"^[0-9a-f]+\s+(.+)$", line.strip())
            if not m:
                continue
            msg = m.group(1)
            if msg.startswith("feat:"):
                body_lines.append(f"- ✨ {msg[5:].strip()}")
            elif msg.startswith("fix:"):
                body_lines.append(f"- 🐛 {msg[4:].strip()}")
            elif msg.startswith("refactor:"):
                body_lines.append(f"- ♻ {msg[9:].strip()}")
            else:
                body_lines.append(f"- {msg}")
            cleaned = _clean_highlight(msg)
            if cleaned and cleaned not in summary:
                summary.append(cleaned)
            if len(summary) >= SUMMARY_COUNT:
                break
    # 自动模式不足 3 条时用通用文案补齐（正式发布请手写 --notes）
    if len(summary) < SUMMARY_COUNT:
        for fallback in _AUTO_FALLBACKS:
            if len(summary) >= SUMMARY_COUNT:
                break
            if fallback not in summary:
                summary.append(fallback)

    summary_block = "\n".join(f"- {s}" for s in summary)
    detail_block = "\n".join(body_lines) or "- 未记录变更详情"
    return (
        f"## v{to_version}\n\n"
        f"{SUMMARY_HEADING}\n{summary_block}\n\n"
        f"{detail_block}"
    )


# ════════════════════════════════════════════════════════════════════════
#  staging 构建（git archive 保证干净）
# ════════════════════════════════════════════════════════════════════════

def build_staging(target_version: str) -> str:
    """git archive HEAD 导出到临时目录，返回 staging 路径。"""
    staging = tempfile.mkdtemp(prefix="stdb_release_")
    # git archive 输出到 stdout —— 落盘再解压
    tmp_zip = os.path.join(tempfile.gettempdir(), "_stdb_archive.zip")
    rc, out_bytes, err = run_cmd_bytes(["git", "archive", "--format=zip", "HEAD"])
    if rc != 0:
        raise RuntimeError(f"git archive 失败: {err}")
    with open(tmp_zip, "wb") as f:
        f.write(out_bytes)
    with zipfile.ZipFile(tmp_zip, "r") as zf:
        zf.extractall(staging)
    os.remove(tmp_zip)

    # 同步版本号到 staging 的 config.json（保持发布一致性）
    cfg_path = os.path.join(staging, "config", "config.json")
    if os.path.isfile(cfg_path):
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        cfg["version"] = target_version
        apply_factory_defaults(cfg)
        # last_viewed_intro_version 保持上一版本，升级后才会自动展示更新日志
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        print("  [config] 出厂值：开发者模式 / 更新尝鲜 已置为关闭")
    else:
        print("  [config] 警告：staging 缺少 config/config.json，跳过出厂值重置")

    # git archive 不含未跟踪的 pip 包，需手动注入供 EXE 版直接 import
    vendor_pip_packages(staging)
    return staging


def _resolve_vendored_source(package: str):
    """定位外置 pip 包源目录：优先项目根目录副本，其次构建环境的 site-packages。

    这两个目录都不在 git 里（见 .gitignore「Vendored pip packages」），
    所以只能从打包机的安装环境取。
    """
    local = os.path.join(PROJECT_ROOT, package)
    if os.path.isdir(local):
        return local, "项目根目录"
    try:
        spec = importlib.util.find_spec(package)
    except Exception:
        spec = None
    for loc in (spec.submodule_search_locations or []) if spec else []:
        if os.path.isdir(loc):
            return loc, "site-packages"
    return None, ""


def vendor_pip_packages(staging: str) -> list:
    """把 EXE 版外置 pip 包注入 staging。

    缺失必须报错而不是跳过：静默跳过会让发行包少模块，用户端表现为
    启动即 ModuleNotFoundError（v6.8.0-beta.4 就因 dulwich 未注入而无法启动）。
    """
    injected, missing = [], []
    for package in VENDORED_PACKAGES:
        src, origin = _resolve_vendored_source(package)
        if not src:
            missing.append(package)
            continue
        dest = os.path.join(staging, package)
        if os.path.isdir(dest):
            shutil.rmtree(dest)
        shutil.copytree(
            src, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        injected.append(package)
        print(f"  [vendor] {package} ← {origin}")
    if missing:
        raise RuntimeError(
            "外置 pip 包缺失，打包中止：" + ", ".join(missing)
            + "。请先 pip install，再复制到项目根目录或用安装了这些包的"
              " Python 环境执行打包；缺少它们会导致 EXE 版启动即 ModuleNotFoundError。"
        )
    return injected


def run_cmd_bytes(args: list) -> tuple:
    result = subprocess.run(args, cwd=PROJECT_ROOT, capture_output=True)
    return result.returncode, result.stdout or b"", (result.stderr or b"").decode(
        "utf-8", errors="replace").strip()


# ════════════════════════════════════════════════════════════════════════
#  全量 ZIP + manifest 生成
# ════════════════════════════════════════════════════════════════════════

def collect_files(staging: str) -> list:
    """收集 staging 内参与发布的文件（相对路径列表）。"""
    files = []
    for dirpath, dirnames, filenames in os.walk(staging):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS]
        for fname in filenames:
            rel = os.path.relpath(os.path.join(dirpath, fname), staging).replace("\\", "/")
            if not is_excluded(rel):
                files.append(rel)
    files.sort()
    return files


def build_full_zip(staging: str, target_version: str, out_dir: str,
                   exe_path: str | None = None) -> tuple:
    """打包全量 ZIP 并生成 manifest.json。

    ZIP 成员 = 项目根布局（StarDebate.py, workers/...），无 new_files/ 前缀，
    解压即首次安装。manifest.files 记录差分下载所需的 zoff/zsize。

    Args:
        exe_path: onedir 产物里的 StarDebate.exe。同级的 `_internal/` 会一并
            复制进 staging —— onedir 版 exe 不含依赖，缺 _internal 无法启动；
            同时把 _internal 纳入 manifest 才能让差分更新覆盖依赖变更。

    Returns:
        (zip_path, manifest_path, manifest_dict)
    """
    os.makedirs(out_dir, exist_ok=True)

    # 可选：嵌入引导器（首次安装即用；差分下载时未变则不下载）
    if exe_path:
        dst_exe = os.path.join(staging, "StarDebate.exe")
        shutil.copy2(exe_path, dst_exe)
        # onedir 形态：exe 同级必须带 _internal/
        internal_src = os.path.join(os.path.dirname(os.path.abspath(exe_path)),
                                    "_internal")
        if os.path.isdir(internal_src):
            internal_dst = os.path.join(staging, "_internal")
            if os.path.isdir(internal_dst):
                shutil.rmtree(internal_dst)
            shutil.copytree(internal_src, internal_dst,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            print(f"  [_internal] 已嵌入 ({_count_files(internal_dst)} 个文件)")
        else:
            print(f"  [WARN] {exe_path} 同级缺少 _internal/ —— "
                  f"该产物不是 onedir，安装后将无法启动")

    files = collect_files(staging)
    if not files:
        raise RuntimeError("staging 中没有可发布的文件")

    zip_name = f"StarDebate_v{target_version}_full.zip"
    zip_path = os.path.join(out_dir, zip_name)

    entries = []
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in files:
            src = os.path.join(staging, rel)
            size = os.path.getsize(src)
            sha = compute_sha256(src)
            zf.write(src, rel)
            info = zf.getinfo(rel)
            entries.append({
                "path": rel,
                "sha256": sha,
                "size": size,
                "zoff": info.header_offset,     # local header 偏移
                "zsize": info.compress_size,    # 压缩后字节数
            })

    zip_size = os.path.getsize(zip_path)

    manifest = {
        "manifest_version": 2,
        "kind": "full_release",
        "version": target_version,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "zip_file": zip_name,
        "zip_size": zip_size,
        "has_exe": bool(exe_path),
        "files": entries,
    }
    manifest_path = os.path.join(out_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    # manifest.json 也放进 ZIP（供首次安装用户离线留档；不在 files 清单内）
    with zipfile.ZipFile(zip_path, "a", zipfile.ZIP_DEFLATED) as zf:
        zf.write(manifest_path, "manifest.json")

    return zip_path, manifest_path, manifest


# ════════════════════════════════════════════════════════════════════════
#  Inno Setup / 上传
# ════════════════════════════════════════════════════════════════════════

def find_iscc() -> str | None:
    for p in ISCC_CANDIDATES:
        if os.path.isfile(p):
            return p
    rc, out, _ = run_cmd(["where", "ISCC.exe"])
    if rc == 0 and out:
        return out.split("\n")[0].strip()
    return None


# ISS 需要但不在 git 追踪内的运行时目录（工作区存在则注入 staging 供 ISS 编译）
UNTRACKED_ISS_DIRS = ["plugin_manager", "custom_formats"]


def inject_untracked_dirs(staging: str) -> list:
    """把 ISS 引用但 git archive 拿不到的运行时目录复制进 staging。"""
    injected = []
    for d in UNTRACKED_ISS_DIRS:
        src = os.path.join(PROJECT_ROOT, d)
        if not os.path.isdir(src):
            continue
        dst = os.path.join(staging, d)
        if os.path.exists(dst):
            continue
        shutil.copytree(src, dst,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        injected.append(d)
    return injected


def prepare_iss(staging: str, target_version: str, iss_src: str) -> str:
    """把 ISS 同步到 staging：替换版本号、清理旧架构行。

    ISS 的 Source 相对于其所在目录，放进 staging 后即打包 staging（= manifest 同源内容），
    避免 Packaged/vX 旧内容混入新版安装包。
    """
    with open(iss_src, "r", encoding="utf-8") as f:
        content = f.read()
    content = re.sub(r'#define MyAppVersion "[^"]+"',
                     f'#define MyAppVersion "{target_version}"', content)
    content = re.sub(r'OutputBaseFilename=StarDebate_v[\d.]+_Setup',
                     f'OutputBaseFilename=StarDebate_v{target_version}_Setup', content)
    # 逐行删除引用 staging 中不存在的顶层源目录/文件的 Source 行
    # （自动覆盖：旧架构 StarDebate\* 子目录、未随发行物分发的 extensions/plugins 等）
    kept = []
    for line in content.split("\n"):
        s = line.strip()
        m = re.match(r'Source:\s*"([^"\\]+)(?:\\.*)?"', s)
        if m:
            raw = m.group(1)
            if "*" in raw:
                base = raw.split("*")[0].rstrip("\\/").rstrip(".\\")
                if base and not os.path.exists(os.path.join(staging, base)):
                    print(f"  [iss] 移除缺失源行: {s[:60]}")
                    continue
            elif not os.path.exists(os.path.join(staging, raw)):
                print(f"  [iss] 移除缺失源行: {s[:60]}")
                continue
        kept.append(line)
    content = "\n".join(kept)

    # 注入外置 pip 包（EXE 版 sys.path 只含 exe 根目录，缺包会导致设置页等模块导入失败）
    vendor_sources = [
        f'Source: "{package}\\*"; DestDir: "{{app}}\\{package}"; '
        "Flags: ignoreversion recursesubdirs createallsubdirs"
        for package in VENDORED_PACKAGES
        if os.path.isdir(os.path.join(staging, package))
    ]
    if vendor_sources:
        kept = content.split("\n")
        for index, line in enumerate(kept):
            if 'Source: "components\\*"' in line:
                kept[index + 1:index + 1] = vendor_sources
                break
        content = "\n".join(kept)

    dst = os.path.join(staging, "StarDebate_Setup.iss")
    with open(dst, "w", encoding="utf-8") as f:
        f.write(content)
    return dst


def compile_iss(iss_path: str, out_dir: str) -> str | None:
    iscc = find_iscc()
    if not iscc:
        print("  [iss] 未找到 ISCC.exe，跳过安装包编译（可用 --iscc 指定路径）")
        return None
    print(f"  [iss] 编译: {iss_path}")
    rc, out, err = run_cmd([iscc, f"/O{out_dir}", "/Q", iss_path])
    if rc != 0:
        print(f"  [iss] 编译失败:\n{err or out}")
        return None
    # 找产物
    for fname in os.listdir(out_dir):
        if fname.lower().endswith(".exe") and "setup" in fname.lower():
            return os.path.join(out_dir, fname)
    return None


_GH_CANDIDATES = [
    "gh",  # PATH 可用时优先
    r"C:\Program Files\GitHub CLI\gh.exe",  # winget 刚装完、终端未刷新 PATH 时兜底
]


def find_gh() -> str | None:
    """定位 gh CLI；兼容 winget 安装后当前终端 PATH 未刷新的情况。"""
    for candidate in _GH_CANDIDATES:
        try:
            rc, _, _ = run_cmd([candidate, "--version"])
            if rc == 0:
                return candidate
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def upload_release(tag: str, dist_files: list, notes: str, prerelease: bool) -> bool:
    """gh CLI 创建 draft Release 并上传附件。"""
    gh = find_gh()
    if not gh:
        print("  [gh] gh CLI 未安装。前置：winget install GitHub.cli && gh auth login")
        return False
    rc, _, err = run_cmd([gh, "auth", "status"])
    if rc != 0:
        print("  [gh] gh 未登录。前置：gh auth login（或设置 GH_TOKEN 环境变量）")
        return False

    args = [gh, "release", "create", tag, "--draft", "--title", f"StarDebate v{tag.lstrip('v')}"]
    if prerelease:
        args.append("--prerelease")
    notes_file = os.path.join(tempfile.gettempdir(), "_stdb_release_notes.md")
    with open(notes_file, "w", encoding="utf-8") as f:
        f.write(notes)
    args += ["--notes-file", notes_file]
    args += dist_files
    print(f"  [gh] 创建 draft Release {tag}（{len(dist_files)} 个附件）...")
    rc, out, err = run_cmd(args)
    if rc != 0:
        print(f"  [gh] 上传失败:\n{err or out}")
        return False
    print(f"  [gh] draft Release 已创建: {out or tag}")
    print("  [gh] 请到 GitHub Releases 页面检查后手动 Publish")
    return True


# ════════════════════════════════════════════════════════════════════════
#  主流程
# ════════════════════════════════════════════════════════════════════════

def main():
    import argparse
    parser = argparse.ArgumentParser(
        description="StarDebate 全量发布包生成器（manifest 差分更新版）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--to", dest="to_ver", help="目标版本号 (如 6.5.0)，默认 patch+1")
    parser.add_argument("--bump", "-b", action="store_true", help="同步写入 config.json 版本号")
    parser.add_argument("--exe", help="boot EXE 路径（嵌入全量 ZIP，如 Packaged/vX/StarDebate.exe）")
    parser.add_argument("--iss", help="ISS 脚本路径（编译 Inno Setup 安装包）")
    parser.add_argument("--iscc", help="ISCC.exe 路径（默认自动查找）")
    parser.add_argument("--notes", "-n", help="Release Notes 文件路径 (.md)")
    parser.add_argument("--notes-auto", "-a", action="store_true", help="从 git commits 自动生成 notes")
    parser.add_argument("--prerelease", action="store_true", help="标记为 prerelease（beta 通道）")
    parser.add_argument("--upload", action="store_true", help="gh CLI 创建 draft Release 并上传")
    parser.add_argument("--dry-run", "-d", action="store_true", help="仅预览")
    parser.add_argument("--out", "-o", default=os.path.join(PROJECT_ROOT, "dist"),
                        help="输出目录 (默认 dist/)")
    args = parser.parse_args()

    if args.iscc:
        global ISCC_CANDIDATES
        ISCC_CANDIDATES.insert(0, args.iscc)

    # ── 版本号 ──
    current = read_config_version()
    target = args.to_ver.lstrip("v") if args.to_ver else bump_patch(current)
    tag = f"v{target}"

    print(f"\n{'=' * 60}")
    print(f"  StarDebate Release Generator (manifest 差分版)")
    print(f"  {current} -> {target}")
    print(f"{'=' * 60}\n")

    # ── 1. staging ──
    print("[1/4] 构建 staging (git archive HEAD)...")
    staging = build_staging(target)
    print(f"  staging: {staging}")

    # ── 2. 全量 ZIP + manifest ──
    print("[2/4] 打包全量 ZIP + manifest...")
    zip_path, manifest_path, manifest = build_full_zip(
        staging, target, args.out, exe_path=args.exe)
    total_mb = manifest["zip_size"] / 1024 / 1024
    print(f"  ZIP: {os.path.basename(zip_path)}  ({total_mb:.1f} MB, {len(manifest['files'])} 个文件)")

    # ── 3. ISS 编译 ──
    setup_exe = None
    print("[3/4] Inno Setup...")
    if args.iss:
        if not os.path.isfile(args.iss):
            print(f"  [iss] ISS 不存在: {args.iss}")
        else:
            injected = inject_untracked_dirs(staging)
            if injected:
                print(f"  [iss] 注入未追踪目录: {', '.join(injected)}")
            iss_path = prepare_iss(staging, target, os.path.abspath(args.iss))
            setup_exe = compile_iss(iss_path, os.path.abspath(args.out))
            if setup_exe:
                print(f"  安装包: {os.path.basename(setup_exe)}")
    else:
        print("  跳过（未指定 --iss）")

    # ── release notes ──
    if args.notes:
        with open(args.notes, "r", encoding="utf-8") as f:
            notes = f.read().strip()
    elif args.notes_auto:
        notes = auto_release_notes(f"v{current}", target)
        print(f"\n📝 Release Notes:\n{notes[:400]}")
    else:
        notes = f"## v{target}\n\n{SUMMARY_HEADING}\n- （请补充更新说明）"

    # 校验「## 摘要」：缺失/条数/字数/emoji 不合规时拒绝继续
    try:
        validate_release_notes(notes)
    except ValueError as e:
        print(f"\n[ERROR] Release 摘要校验失败: {e}", file=sys.stderr)
        raise SystemExit(1)

    # notes 落盘（便于后续手动 gh 上传 / 桥接补丁引用）
    notes_path = os.path.join(args.out, "release_notes.md")
    with open(notes_path, "w", encoding="utf-8") as f:
        f.write(notes + "\n")

    if args.dry_run:
        print(f"\n[DRY RUN] staging 保留: {staging}")
        print(f"[DRY RUN] 产物已生成于: {args.out}")
        return

    # ── 4. 上传 ──
    print("[4/4] 上传...")
    if args.upload:
        dist_files = [zip_path, manifest_path]
        if setup_exe:
            dist_files.append(setup_exe)
        upload_release(tag, dist_files, notes, prerelease=args.prerelease)
    else:
        print("  跳过（未指定 --upload）")

    # ── 收尾 ──
    shutil.rmtree(staging, ignore_errors=True)
    print(f"\n{'=' * 60}")
    print(f"  ✅ 发布包已生成: {args.out}")
    print(f"     {os.path.basename(zip_path)}")
    print(f"     manifest.json")
    if setup_exe:
        print(f"     {os.path.basename(setup_exe)}")
    print(f"\n  发布顺序提醒（桥接规则）:")
    print(f"     1. 先确认存量用户已通过旧式补丁链更新到带新更新器的版本")
    print(f"     2. 再 Publish 本 draft Release")
    if args.bump:
        write_config_version(target)
        print(f"\n  下一步: git commit config/config.json (bump to v{target}) && git tag {tag}")
    print(f"{'=' * 60}")


if __name__ == "__main__":
    main()
