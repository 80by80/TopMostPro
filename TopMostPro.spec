# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包脚本（单文件 + UPX）。

瘦身思路：
1. 第三方依赖为零（全部 ctypes / 标准库），能用不到的模块直接 exclude；
2. tkinter 只用 ttk + messagebox + font，其余子模块、示例程序全砍；
3. Tcl 自带的 80 个编码表只留中文/西文这几个，其余（日韩、各种古董代码页）删掉；
4. UPX 压一层，vcruntime140.dll 不压（压过之后启动会出怪问题）。
"""

import os

# 图标可选：仓库里不带 app.ico / app_gray.ico（见 README「仓库说明」），
# 缺了就用 PyInstaller 默认图标，不影响出包。
ICONS = [p for p in ("app.ico", "app_gray.ico") if os.path.exists(p)]

KEEP_TCL_ENCODINGS = {
    "ascii.enc", "cp1252.enc", "cp936.enc", "gb2312.enc", "gb2312-raw.enc",
}

EXCLUDES = [
    "psutil", "PIL", "pystray", "unittest", "email", "http", "xml", "xmlrpc",
    "pydoc", "pydoc_data", "doctest", "sqlite3", "bz2", "lzma",
    "multiprocessing", "asyncio", "concurrent", "tkinter.test", "test",
    "distutils", "setuptools", "pkg_resources", "numpy", "lib2to3", "pdb",
    "pickletools", "tarfile",
    # 联网 / 加密一整套都不需要（省下 libcrypto-3-x64.dll 约 2 MB）
    "ssl", "_ssl", "hashlib", "_hashlib", "_blake2", "_md5", "_sha1",
    "_sha2", "_sha3", "hmac", "secrets", "decimal", "_decimal", "gettext",
    "csv",
    # tkinter 只用 ttk / messagebox / font
    "tkinter.filedialog", "tkinter.colorchooser", "tkinter.simpledialog",
    "tkinter.scrolledtext", "tkinter.dnd", "tkinter.tix",
    # 用不到的交互式玩具 / 环境工具
    "idlelib", "turtle", "turtledemo", "ensurepip", "venv", "zipapp",
    "curses", "_curses", "webbrowser", "antigravity",
    # 界面文字都是中文，不做 Unicode 规范化
    "unicodedata",
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=[(p, ".") for p in ICONS],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=2,
)


def _keep(entry) -> bool:
    dest = str(entry[0]).replace("/", "\\")
    if "_tcl_data\\encoding\\" in dest:
        return os.path.basename(dest) in KEEP_TCL_ENCODINGS
    return True


a.datas = [d for d in a.datas if _keep(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [("O", None, "OPTION"), ("O", None, "OPTION")],
    name="TopMostPro",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_dir="tools",
    upx_exclude=["vcruntime140.dll"],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="app.ico" if os.path.exists("app.ico") else None,
    version="version_info.txt",
)