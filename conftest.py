"""Pytest 引导：保证无论用 ``pytest`` 还是 ``python -m pytest``、
无论从哪个目录发起，都能导入仓库根下的 ``app`` 包。
"""
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
