"""
StarDebate 资料池模块
====================
多文件规则结构：
- material_pool_manager.py : MaterialPoolManager 类（搜索流程 + 文件管理 + 对外 API）
- search_meta.py           : 结果分类/排序/筛选/建议/标签等纯函数（可单测）
- search_page.py           : 检索结果页（筛选条 + 结果流 + 右信息栏）
- detail_page.py           : 结果详情页（概要/匹配段落/全文三页签 + 右栏 + 上下条）
- pool_widgets.py          : 两页共用轻量控件（主题化图标、徽章、右栏卡片）
- local_search.py          : BM25 本地搜索引擎（倒排索引 + 评分）
- ai_search.py             : AI 语义搜索 + 精排
- file_parser.py           : 多格式文件解析器（PDF/DOCX/XLSX/CSV/MD/TXT）
- index_manager.py         : 索引持久化 + 增量更新 + 缓存管理
- md_viewer.py             : 通用 MD 文件查看器组件

风格文件：
- style/qss_templates/material_pool.qss : 资料池专属 QSS（检索页 / 详情页 / 文件面板）

对外 API（主窗口调用）：
| 属性/方法 | 说明 |
|----------|------|
| build_panel() | 构建面板 UI，返回 QFrame |
| build_nav_button() | 创建导航按钮 + 标签 |
| toggle_visibility() | 切换面板显示/隐藏 |
| close_if_open() | 关闭面板（互斥调用） |
| visible | @property 面板可见状态 |
| panel | @property QFrame 面板引用 |
"""

from .material_pool_manager import MaterialPoolManager

__all__ = ["MaterialPoolManager"]
