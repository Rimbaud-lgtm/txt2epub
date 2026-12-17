#!/bin/bash
# Linux/Mac 上构建APK

echo "==================================="
echo "  TXT转EPUB APK构建脚本"
echo "==================================="
echo ""

# 检查buildozer
if ! command -v buildozer &> /dev/null; then
    echo "[1/3] 安装buildozer..."
    pip install buildozer cython
fi

# 检查Java
if ! command -v javac &> /dev/null; then
    echo "[错误] 未找到Java，请先安装JDK"
    echo "  Ubuntu/Debian: sudo apt-get install default-jdk"
    echo "  Mac: brew install openjdk"
    exit 1
fi

echo "[2/3] 开始构建APK（首次需要下载SDK，约30分钟）..."
echo "y" | buildozer android debug

if [ $? -eq 0 ]; then
    echo ""
    echo "==================================="
    echo "  构建成功！"
    echo "  APK文件: bin/*.apk"
    echo "==================================="
else
    echo "[错误] 构建失败"
    exit 1
fi
