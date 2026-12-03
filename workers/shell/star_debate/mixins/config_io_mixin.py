# -*- coding: utf-8 -*-
"""配置读写桥 Mixin —— 从 glue.py 拆出（纯搬迁，无行为改动）。

由 StarDebateApp 通过多重继承组合；方法体与 glue.py 逐字符一致。
"""

class ConfigIOMixin:
    """供外部 manager 回调的配置读写桥。"""

    def _save_config(self, project_path: str = None, **kwargs):
        """供外部 manager 回调，保存配置"""
        self._app_cfg.save_config(project_path, **kwargs)

    def _load_api_config(self) -> dict:
        """供外部 manager（如 framework_manager）回调，读取 API 配置"""
        return self._app_cfg.load_api_config()

    def _save_api_config(self, config: dict):
        """供外部 manager 回调，保存 API 配置"""
        self._app_cfg.save_api_config(config)

    def _load_full_config(self) -> dict:
        """供外部 manager 回调，读取完整配置"""
        return self._app_cfg.load_full_config()
