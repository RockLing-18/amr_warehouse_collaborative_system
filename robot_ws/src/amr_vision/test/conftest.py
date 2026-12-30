"""pytest 配置：允许在未 colcon install 的情况下直接从包根目录运行离线单测（V0）。"""

import os
import sys

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PKG_ROOT not in sys.path:
    sys.path.insert(0, PKG_ROOT)
