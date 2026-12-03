@echo off
chcp 65001 >nul
title Personal-TTS
start "" "%~dp0python\pythonw.exe" "%~dp0app\panel.py"
