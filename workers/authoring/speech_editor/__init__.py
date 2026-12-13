"""一辩稿编辑模块

提供：
- SpeechEditor: 稿纸流编辑器（节标题分层 + 左槽序号 + 索引悬停）
- SpeechEditorManager: 一辩稿编辑管理器（UI构建+业务逻辑）
"""

from .speech_editor_widget import SpeechEditor, _wrap_tooltip_text
from .speech_editor_manager import SpeechEditorManager
