@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ===================================
echo   TXT转EPUB
echo ===================================
python --version
if errorlevel 1 (
    echo [错误] 未找到 Python 3.8+
    pause
    exit /b 1
)
if not exist "%~dp0\.deps_ready" (
    echo [1/2] 安装依赖...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [错误] 依赖安装失败
        pause
        exit /b 1
    )
    type nul > "%~dp0\.deps_ready"
)
echo [2/2] 启动程序...
python main.py
if errorlevel 1 pause
