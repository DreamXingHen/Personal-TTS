@echo off
chcp 65001 >nul
title Personal-TTS服务
setlocal enabledelayedexpansion

set HERE=%~dp0
set PY=%HERE%python\python.exe
set BIN=%HERE%app\qwen3_tts_gguf\inference\bin

if not exist "%PY%" (
    echo [错误] 找不到内置 Python: %PY%
    echo 请确认整个「Personal-TTS」文件夹完整复制。
    pause
    exit /b 1
)

set PATH=%BIN%;%PATH%
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set PYTHONUNBUFFERED=1

if not "%~1"=="" (
    set XINGMENG_PORT=%~1
) else (
    set XINGMENG_PORT=9880
)

echo ============================================
echo    Personal-TTS服务  Qwen3-TTS 0.6B GGUF
echo ============================================
echo    地址:  http://127.0.0.1:!XINGMENG_PORT!
echo    测试:  浏览器打开上面的地址
echo    关闭:  按 Ctrl+C 或直接关窗口
echo ============================================
echo.

"%PY%" "%HERE%app\server.py"

echo.
echo [服务已停止]
pause
