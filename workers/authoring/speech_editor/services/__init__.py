"""SpeechEditorManager 的职责簇（collaborator / service 层）

每个 service 都是无状态协作对象：构造签名 ``XxxService(host)``，状态一律住在
``host.model`` 与 host 的控件引用上。manager 保留同名转发 shim，外部调用点不变。

详见 docs/dev-docs/dev-guide/refactor_pattern_guide.md。
"""
