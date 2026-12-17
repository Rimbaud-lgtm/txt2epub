#!/bin/bash
# Termux一键运行脚本

echo "==================================="
echo "  TXT转EPUB 一键运行"
echo "==================================="

# 检查依赖
if ! command -v python &> /dev/null; then
    echo "[提示] Python未安装，请先运行: bash termux_install.sh"
    exit 1
fi

# 检查main.py
if [ ! -f "main.py" ]; then
    echo "[提示] 未找到main.py"
    echo "请把main.py放到当前目录"
    echo "当前目录: $(pwd)"
    exit 1
fi

echo "[1/2] 检查依赖..."
pip install -q kivy chardet 2>/dev/null

echo "[2/2] 启动程序..."
echo ""
python main.py
