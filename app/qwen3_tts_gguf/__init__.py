# Qwen3-TTS GGUF 核心逻辑包
# 遵循低耦合、高内聚原则

import os
import sys
from app_log import configure

# 1. 确定路径
# 当前包目录
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
# 项目根目录 (假设包在根目录下的一级目录)
PROJECT_ROOT = os.path.dirname(PACKAGE_DIR)
# 日志目录
LOG_DIR = os.path.join(os.path.dirname(PROJECT_ROOT), "log")

# 确保日志目录存在

# 2. 配置统一的 Logger
# 使用固定名称以保证全局单例性
logger = configure('engine', name='qwen3_tts_gguf')



__all__ = ['logger', 'inference', 'export']
