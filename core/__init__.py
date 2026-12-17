#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
核心功能模块
"""

from importlib import import_module

_EXPORTS = {
    'ITest': '.itest_core', 'ITestError': '.itest_core',
    'Kimi': '.ai_model', 'ItestKimi': '.ai_model',
    'mp3_to_wav': '.audio_processor', 'wav_to_str': '.audio_processor', 'AudioProcessor': '.audio_processor',
    'BrowserManager': '.browser_manager', 'get_browser_manager': '.browser_manager',
}


def __getattr__(name):
    # Text indexing / OCR must not preload Vosk's native DLLs into their process.
    if name not in _EXPORTS:
        raise AttributeError(name)
    value = getattr(import_module(_EXPORTS[name], __name__), name)
    globals()[name] = value
    return value

__all__ = [
    'ITest', 'ITestError',
    'Kimi', 'ItestKimi',
    'mp3_to_wav', 'wav_to_str', 'AudioProcessor',
    'BrowserManager', 'get_browser_manager'
]
