@echo off
chcp 65001 >nul
echo =======================================================
echo          TXT转EPUB Android APK Docker 打包工具
echo =======================================================
echo.
echo [1/3] 检查 Docker 是否正在运行...
docker info >nul 2>&1
if %errorlevel% neq 0 (
    echo [错误] Docker 未运行，请先启动 Docker Desktop！
    pause
    exit /b 1
)

echo [2/3] 开始在 Docker 容器内构建 APK...
echo (首次构建需要下载 Android SDK 和 NDK，请耐心等待...)
echo.

docker run --rm -v "%~dp0:/home/user/hostcwd" -v buildozer_cache:/home/user/.buildozer -e BUILDOZER_WARN_ON_ROOT=0 kivy/buildozer android debug

if %errorlevel% equ 0 (
    echo.
    echo =======================================================
    echo  恭喜！APK 打包成功！
    echo  输出目录: %~dp0bin
    echo =======================================================
) else (
    echo.
    echo [错误] 打包失败，请检查上方日志。
)

pause
