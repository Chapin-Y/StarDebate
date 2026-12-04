"""结构化日志条目 — LogEntry

调试台 V2 引入结构化日志条目，供右侧详情面板与结构化导出使用。
通过 __str__ / raw 兼容旧版字符串用法，确保 LogManager 及所有既有调用方不回归。

字段说明：
    time:   时间戳字符串 "HH:MM:SS.mmm"
    level:  日志级别 DEBUG / INFO / WARN / ERROR
    source: 来源（模块名或标签，如 "VAR" / "FUNC" / "api_helper" / 空）
    target: 关联监视目标名（未关联为空字符串）
    raw:    原始完整文本（与旧落盘格式一致）
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class LogEntry:
    time: str
    level: str
    source: str
    target: str
    raw: str

    def __str__(self) -> str:
        """返回与旧落盘一致的文本形式，保证兼容。"""
        return self.raw

    def to_dict(self) -> dict:
        """转为可 JSON 序列化的字典（供结构化导出使用）。"""
        return {
            "time": self.time,
            "level": self.level,
            "source": self.source,
            "target": self.target,
            "raw": self.raw,
        }

    @classmethod
    def from_raw(cls, raw: str) -> "LogEntry":
        """从旧版纯文本日志行解析出结构化字段（尽力而为）。

        兼容格式：`[HH:MM:SS.mmm] [LEVEL] [TAG] message` 或
        `[HH:MM:SS.mmm] [LEVEL] message`。
        """
        level = "INFO"
        source = ""
        target = ""
        time_str = ""

        # 解析时间戳
        if raw.startswith("[") and "]" in raw:
            end = raw.index("]")
            time_str = raw[1:end]
            rest = raw[end + 1:].lstrip()
        else:
            rest = raw

        # 解析级别
        for lvl in ("DEBUG", "INFO", "WARN", "ERROR"):
            if rest.startswith(f"[{lvl}]"):
                level = lvl
                rest = rest[len(lvl) + 2:].lstrip()
                break

        # 解析监视标签（[VAR] / [FUNC] / [PLUGIN] / [API] / [AI]）
        for tag in ("VAR", "FUNC", "PLUGIN", "API", "AI"):
            if rest.startswith(f"[{tag}]"):
                source = tag
                rest = rest[len(tag) + 2:].lstrip()
                break

        return cls(time=time_str, level=level, source=source, target=target, raw=raw)
