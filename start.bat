@echo off
setlocal
chcp 65001 >nul
title EduCode AI 代码评审系统 - 一键启动

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] 启动过程中出现错误（退出码: %EXIT_CODE%），请根据上方提示排查后重试。
    pause
)

exit /b %EXIT_CODE%
