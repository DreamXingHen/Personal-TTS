@echo off
chcp 65001 >nul
title 星梦语音
start "" "%~dp0python\pythonw.exe" "%~dp0app\panel.py"
