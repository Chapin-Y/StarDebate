"""Web AI Provider 抽象层"""

from workers.ai.web.providers.base_provider import BaseWebAIProvider
from workers.ai.web.providers.deepseek_provider import DeepSeekProvider

__all__ = ["BaseWebAIProvider", "DeepSeekProvider"]
