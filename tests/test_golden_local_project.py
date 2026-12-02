# -*- coding: utf-8 -*-
"""本机真实辩论项目的对拍测试（默认 skip，不进 CI 也不污染仓库）

开启方式（二选一，均不提交）：
1. 新建 gitignore 掉的本地文件 ``tests/fixtures/local_project.json``::

     {"enabled": true, "project_dir": "C:/path/to/MyProject"}

2. 或设置环境变量 ``STARDEBATE_LOCAL_PROJECT`` 指向项目目录。

对拍口径（不上传任何真实内容，只做本机内比较）：
- 幂等性：同一份稿件 round-trip 两次结果必须完全一致（否则保存会抖）
- 无损性：连续 保存 -> 读取 再保存，content 与 custom_glossary 不丢失
- 段落漂移可见化：报告文件内已存 paragraphs 与重新切分结果的差异条数
"""

import json
import os

import pytest

from tests.harness.speech_record import (
    leaf_slugs_from_tree,
    legacy_load_state,
    round_trip,
)

_LOCAL_CONFIG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "fixtures", "local_project.json"
)


def _resolve_project_dir():
    env = os.environ.get("STARDEBATE_LOCAL_PROJECT")
    if env and os.path.isdir(env):
        return env
    if os.path.isfile(_LOCAL_CONFIG):
        try:
            with open(_LOCAL_CONFIG, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except (json.JSONDecodeError, OSError):
            return None
        if cfg.get("enabled"):
            path = cfg.get("project_dir", "")
            if path and os.path.isdir(path):
                return path
    return None


def _speech_files(project_dir):
    files = [
        os.path.join(root, name)
        for root, _dirs, names in os.walk(project_dir)
        for name in names
        if name.endswith("一辩稿.json")
    ]
    return sorted(files)


@pytest.mark.local_project
def test_local_project_roundtrip_is_idempotent():
    """真实稿件必须满足：round-trip 两次结果一致。"""
    project_dir = _resolve_project_dir()
    if not project_dir:
        pytest.skip("未配置本机项目目录（见本文件 docstring），跳过真实数据对拍")

    files = _speech_files(project_dir)
    assert files, f"目录存在但没有一辩稿文件：{project_dir}"

    checked = 0
    for path in files:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            # 纯文本形态的历史文件：读取本就该落空为空态，无需对拍
            state = legacy_load_state(path, [])
            assert state["load_failed"] is True, f"{os.path.basename(path)} 非 JSON 却未标记失败"
            continue

        leaf_slugs = leaf_slugs_from_tree(data.get("structure_tree") or [])
        structure_data = data.get("structure_tree") or []

        first = round_trip(path, leaf_slugs, structure_data)
        # 把第一次结果当作"已落盘文件"再走一遍：必须逐字段相同
        second = round_trip_from_record(first, leaf_slugs, structure_data)

        assert first == second, (
            f"{os.path.basename(path)} round-trip 不幂等，"
            f"字段差异：{_diff_keys(first, second)}"
        )
        assert first["content"] == (data.get("content", "") or "").strip(), (
            f"{os.path.basename(path)} content 在往返中发生变化"
        )
        assert first["custom_glossary"] == data.get("custom_glossary", {}), (
            f"{os.path.basename(path)} custom_glossary 在往返中丢失或被改写"
        )
        checked += 1

    if checked == 0:
        pytest.skip("项目目录内全部是一辩稿非 JSON 形态，无可用对拍样本")


def round_trip_from_record(record, leaf_slugs, structure_data):
    """把内存中的 record 当成已落盘文件再走一次 round-trip（不落真实文件）。"""
    state = {
        "content": record.get("content", ""),
        "custom_glossary": record.get("custom_glossary", {}),
        "keywords": record.get("keywords", []),
        "paragraphs": record.get("paragraphs", []),
    }
    from tests.harness.speech_record import legacy_save_record

    return legacy_save_record(
        content=state["content"],
        leaf_slugs=leaf_slugs,
        custom_glossary=state["custom_glossary"],
        structure_data=structure_data,
        keywords=state["keywords"],
    )


def _diff_keys(a, b):
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
