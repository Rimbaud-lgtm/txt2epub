[app]

title = TXT转EPUB
package.name = txt2epub
package.domain = org.txt2epub.app
source.dir = .
source.include_exts = py,png,jpg,jpeg,kv,atlas,ttf,ttc,otf,css,txt,json
source.include_patterns = fonts/*,chardet/*,assets/icon/icon.png
source.exclude_dirs = tests, bin, venv, .git, .buildozer, build, build_fast, build_fast_new, dist, dist_fast, dist_fast_backup, dist_fast_new, __pycache__, pydeps
version = 1.2.0
icon.filename = %(source.dir)s/assets/icon/icon.png
requirements = python3,kivy
orientation = portrait
fullscreen = 0
android.api = 33
android.minapi = 21
android.ndk = 25b
android.ndk_api = 21
android.private_storage = True
android.archs = arm64-v8a, armeabi-v7a
android.allow_backup = True
android.accept_sdk_license = True
# CI sets APP_ANDROID_SKIP_UPDATE=True after installing stable SDK packages itself
android.skip_update = False
# Pin python-for-android to its last stable release (Python 3.11, Kivy 2.3)
p4a.branch = v2024.01.21

[buildozer]

log_level = 2
warn_on_root = 0
build_dir = /home/user/.buildozer/app_build
bin_dir = ./bin
