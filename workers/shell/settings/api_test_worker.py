"""API 连接测试异步线程

v3.1: 弃用 urllib 直连，改为复用 monitored_api_post()（requests 栈）。

原因：urllib 分叉栈在 CPython 3.12 + sys.setprofile（native c_exception 钩子）
环境下点击"测试连接"时触发 `SystemError: deallocated BytesIO object has
exported buffers` 并导致进程崩溃（debug_20261128_165828.log）。
生产管道 requests 栈长期稳定，测试连接应与真实调用路径完全一致——
测试通过本就等价于所有 AI Worker 可用。
"""

import time

from PyQt5.QtCore import QThread, pyqtSignal


class APITestWorker(QThread):
    """异步测试 API 连接（走统一 monitored_api_post 管道）"""

    test_finished = pyqtSignal(bool, str)

    def __init__(self, config: dict):
        super().__init__()
        self._config = config

    def run(self):
        t0 = time.perf_counter()
        try:
            from workers.platform.common.api_helper import monitored_api_post

            # 强制 API 模式：测试连接的目的是验证 API 本身，
            # 即使无 Key 也不应静默跳转网页版
            test_cfg = dict(self._config)
            test_cfg["provider_type"] = "api"

            payload = {
                "model": test_cfg.get("model", "deepseek-v4-flash"),
                "messages": [{"role": "user", "content": "Hi"}],
                "max_tokens": 10,
                "temperature": 0,
            }
            resp, _elapsed = monitored_api_post(
                test_cfg, payload, timeout=10, feature_name="测试连接",
            )
            elapsed = (time.perf_counter() - t0) * 1000

            status = resp.status_code
            if 200 <= status < 300:
                try:
                    data = resp.json()
                except Exception:
                    data = {}
                model_used = data.get("model", "?")
                result = (
                    f"连接成功！\n响应模型: {model_used}\n耗时: {elapsed:.0f} ms"
                )
                self.test_finished.emit(True, result)
            else:
                err_text = ""
                try:
                    err_text = str(resp.json())[:300]
                except Exception:
                    err_text = (resp.text or "")[:300]
                err_msg = f"HTTP {status}: {resp.reason}\n{err_text}".rstrip()
                self.test_finished.emit(False, err_msg)

        except Exception as e:
            elapsed = (time.perf_counter() - t0) * 1000
            err_msg = f"连接失败: {e}"
            self.test_finished.emit(False, err_msg)
