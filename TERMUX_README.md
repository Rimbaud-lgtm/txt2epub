# Termux 使用指南

## 什么是Termux？

Termux是Android上的Linux终端模拟器，不需要root，可以直接运行Python。

## 安装步骤

### 1. 安装Termux

从F-Droid下载（推荐）：
https://f-droid.org/packages/com.termux/

**注意**：不要从Google Play安装，版本太旧。

### 2. 运行安装脚本

```bash
# 把 termux_install.sh 放到手机下载目录
# 在Termux中执行：
cd /sdcard/Download
bash termux_install.sh
```

或者手动安装：

```bash
# 更新软件源
apt update

# 安装Python和依赖
apt install -y python python-pip
pip install kivy chardet

# 获取存储权限
termux-setup-storage
```

### 3. 运行程序

```bash
# 进入存放main.py的目录
cd /sdcard/Download

# 运行
python main.py
```

## 文件路径说明

- **Termux内部路径**: `/data/data/com.termux/files/home/`
- **手机存储**: `/sdcard/` 或 `/storage/emulated/0/`

## 常用命令

```bash
# 查看当前目录
pwd

# 列出文件
ls

# 进入下载目录
cd /sdcard/Download

# 复制文件到Termux
cp /sdcard/Download/main.py ~/

# 运行程序
python main.py
```

## 界面操作

Termux中运行后，和电脑版一样的图形界面：
1. 点击"浏览"选择TXT文件
2. 点击"预览章节"
3. 点击"开始转换"

转换后的EPUB文件会在同一目录。

## 优势

- ✅ 无需打包APK
- ✅ 直接运行源码
- ✅ 随时更新
- ✅ 占用空间小

## 问题排查

**Q: 提示没有权限**
A: 运行 `termux-setup-storage`

**Q: pip安装失败**
A: 运行 `apt update && apt upgrade`

**Q: 界面显示异常**
A: 安装完整版Kivy: `pip install kivy[base]`
