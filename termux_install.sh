#!/bin/bash
# Termux安装脚本 - 在Android手机上运行

echo "==================================="
echo "  TXT转EPUB Termux安装脚本"
echo "==================================="
echo ""

# 检查是否在Termux中
if [ -z "$TERMUX_VERSION" ] && [ ! -d "/data/data/com.termux" ]; then
    echo "[错误] 请在Termux中运行此脚本"
    echo "安装Termux: https://f-droid.org/packages/com.termux/"
    exit 1
fi

echo "[1/5] 更新软件源..."
apt update -y

echo "[2/5] 安装Python..."
apt install -y python python-pip git

echo "[3/5] 安装依赖..."
pip install kivy chardet

echo "[4/5] 安装Kivy..."
pip install kivy

echo "[5/5] 设置存储权限..."
termux-setup-storage

echo ""
echo "==================================="
echo "  安装完成！"
echo "==================================="
echo ""
echo "使用方法:"
echo "  1. 把main.py放到手机存储"
echo "  2. cd /sdcard/Download"
echo "  3. python main.py"
echo ""
echo "或者运行:"
echo "  python main.py"
echo ""
