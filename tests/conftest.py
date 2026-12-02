# -*- coding: utf-8 -*-
"""pytest 全局配置：路径注入、offscreen Qt、golden 快照比对工具

路径注入复刻 StarDebate.py L147-150 的行为：
    _SIUI_COMPONENTS_DIR = os.path.join(get_resource_root(), "components")
    sys.path.insert(0, _SIUI_COMPONENTS_DIR)
仓库根目录 + components/ 两者都必须在 sys.path 上，否则 `from siui.xxx` 一类的
硬编码导入在测试里会失败。
"""

import json
import os
import sys

import pytest

# ── offscreen：必须在任何 Qt 模块导入之前设置 ──────────────────
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_TESTS_DIR)
for _p in (_REPO_ROOT, os.path.join(_REPO_ROOT, "components")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

FIXTURES_DIR = os.path.join(_TESTS_DIR, "fixtures")
GOLDEN_DIR = os.path.join(_TESTS_DIR, "golden")


# ── 命令行选项 ────────────────────────────────────────────────
def pytest_addoption(parser):
    parser.addoption(
        "--update-golden",
        action="store_true",
        default=False,
        help="重写 golden 基线（仅在重构开始前建立基线时使用）",
    )


@pytest.fixture(scope="session")
def update_golden(request):
    """是否处于基线锁定模式。"""
    return request.config.getoption("--update-golden")


@pytest.fixture(scope="session")
def repo_root():
    return _REPO_ROOT


@pytest.fixture(scope="session")
def fixtures_dir():
    return FIXTURES_DIR


@pytest.fixture(scope="session")
def golden_dir():
    os.makedirs(GOLDEN_DIR, exist_ok=True)
    return GOLDEN_DIR


# ── golden 比对 ───────────────────────────────────────────────
def _dump(payload) -> str:
    """与 workers/speech_editor 落盘时同风格：indent=2 + 不转义中文。"""
    return json.dumps(payload, ensure_ascii=False, indent=2)


def flatten_diff(expected, actual, path="$"):
    """递归比对两个结构，返回 (字段路径, 期望值, 实际值) 差异列表。

    逐字段报告而不是整体比较，便于重构后直接定位是哪个字段漂移。
    """
    diffs = []
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(set(expected) | set(actual)):
            sub = f"{path}.{key}"
            if key not in expected:
                diffs.append((sub, "<absent>", actual.get(key)))
            elif key not in actual:
                diffs.append((sub, expected.get(key), "<absent>"))
            else:
                diffs.extend(flatten_diff(expected[key], actual[key], sub))
    elif isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            diffs.append((f"{path}.__len__", len(expected), len(actual)))
        for idx in range(min(len(expected), len(actual))):
            diffs.extend(flatten_diff(expected[idx], actual[idx], f"{path}[{idx}]"))
    else:
        if expected != actual:
            diffs.append((path, expected, actual))
    return diffs


def assert_match_golden(golden_path, payload, update=False, fmt_error=None):
    """把 payload 与 golden_path 中的基线逐字段比对。

    Args:
        golden_path: 基线 JSON 绝对路径。
        payload: 待校验的可 JSON 化结构。
        update: True 时重写基线（建立基线专用）。
        fmt_error: 自定义失败信息前缀。
    """
    rendered = _dump(payload)
    if update or not os.path.isfile(golden_path):
        os.makedirs(os.path.dirname(golden_path), exist_ok=True)
        with open(golden_path, "w", encoding="utf-8") as f:
            f.write(rendered)
        pytest.skip(f"golden 基线已写入：{os.path.basename(golden_path)}（重跑以校验）")

    with open(golden_path, "r", encoding="utf-8") as f:
        baseline = json.load(f)

    diffs = flatten_diff(baseline, json.loads(rendered))
    if diffs:
        detail = "\n".join(
            f"  {p}\n    期望: {e!r}\n    实际: {a!r}" for p, e, a in diffs[:20]
        )
        prefix = fmt_error or "输出与 golden 基线不一致"
        pytest.fail(
            f"{prefix}\n共 {len(diffs)} 处差异（最多展示 20 处）：\n{detail}\n"
            f"基线文件：{golden_path}"
        )


@pytest.fixture
def golden_checker(update_golden):
    """返回可直接调用的比对函数，自动处理 --update-golden。"""
    def _check(name, payload, fmt_error=None):
        assert_match_golden(
            os.path.join(GOLDEN_DIR, name),
            payload,
            update=update_golden,
            fmt_error=fmt_error,
        )
    return _check
