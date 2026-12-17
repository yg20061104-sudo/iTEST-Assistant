#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
iTest 自动化助手 - 主入口
使用 PyQt5 界面与 ChatGPT 账号连接
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 启动桌面界面
from gui.main_window import main

if __name__ == "__main__":
    sys.exit(main())
