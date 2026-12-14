"""自动更新：查 GitHub Releases → WinHTTP 下载 → BCrypt 校验 → 退出时替换自己。

全程只用系统 DLL，不引入 ssl / hashlib，EXE 体积不变：

* HTTPS 下载走 `winhttp.dll`（自动跟随 GitHub 的 302 跳转、读系统代理设置）
* SHA-256 走 `bcrypt.dll`
* 替换自身走「新 exe 等旧进程退出后 CopyFile 蓋回去」，不需要 cmd 脚本

流程：
1. `check()`：请求 releases/latest，比版本号；有新版就下载到 `TopMostPro.new.exe` 并校验
2. 校验通过 → INI 写 `update_ready=<版本>`，界面/托盘提示「重启生效」
3. 用户点「重启更新」或下次启动时，旧进程拉起 new.exe 并退出；
   new.exe 带 `--swap <旧pid>` 启动，等旧进程消失后把自己复制成正式文件名，清掉标记
4. 正式 exe 下次启动时会顺手删掉残留的 `.new.exe`
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

OWNER = "80by80"
REPO = "TopMostPro"
API_HOST = "api.github.com"
API_LATEST = f"/repos/{OWNER}/{REPO}/releases/latest"
UA = "TopMostPro-Updater"
NEW_NAME = "TopMostPro.new.exe"

# ---------------------------------------------------------------- WinHTTP
HINTERNET = ctypes.c_void_p
WINHTTP_ACCESS_TYPE_DEFAULT_PROXY = 0
WINHTTP_FLAG_SECURE = 0x00800000
WINHTTP_QUERY_STATUS_CODE = 19
WINHTTP_QUERY_FLAG_NUMBER = 0x20000000
WINHTTP_OPTION_REDIRECT_POLICY = 76
WINHTTP_OPTION_REDIRECT_POLICY_ALWAYS = 0
WINHTTP_ADDREQ_FLAG_ADD = 0x20000000

_w = ctypes.windll.winhttp
_w.WinHttpOpen.argtypes = [wt.LPCWSTR, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD]
_w.WinHttpOpen.restype = HINTERNET
_w.WinHttpConnect.argtypes = [HINTERNET, wt.LPCWSTR, wt.WORD, wt.DWORD]
_w.WinHttpConnect.restype = HINTERNET
_w.WinHttpOpenRequest.argtypes = [HINTERNET, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR,
                                  wt.LPCWSTR, ctypes.POINTER(wt.LPCWSTR), wt.DWORD]
_w.WinHttpOpenRequest.restype = HINTERNET
_w.WinHttpSetOption.argtypes = [HINTERNET, wt.DWORD, ctypes.c_void_p, wt.DWORD]
_w.WinHttpSetOption.restype = wt.BOOL
_w.WinHttpSetTimeouts.argtypes = [HINTERNET, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int]
_w.WinHttpSendRequest.argtypes = [HINTERNET, wt.LPCWSTR, wt.DWORD, ctypes.c_void_p,
                                  wt.DWORD, wt.DWORD, ctypes.c_void_p]
_w.WinHttpAddRequestHeaders.argtypes = [HINTERNET, wt.LPCWSTR, wt.DWORD, wt.DWORD]
_w.WinHttpAddRequestHeaders.restype = wt.BOOL
_w.WinHttpReceiveResponse.argtypes = [HINTERNET, ctypes.c_void_p]
_w.WinHttpQueryHeaders.argtypes = [HINTERNET, wt.DWORD, wt.LPCWSTR, ctypes.c_void_p,
                                   ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
_w.WinHttpQueryHeaders.restype = wt.BOOL
_w.WinHttpReadData.argtypes = [HINTERNET, ctypes.c_void_p, wt.DWORD,
                               ctypes.POINTER(wt.DWORD)]
_w.WinHttpCloseHandle.argtypes = [HINTERNET]


class UpdateError(Exception):
    pass


def _open_session():
    sess = _w.WinHttpOpen(UA, WINHTTP_ACCESS_TYPE_DEFAULT_PROXY, None, None, 0)
    if not sess:
        raise UpdateError("WinHttpOpen 失败")
    # 连接/发送/接收超时（毫秒）：慢网别让线程挂死
    _w.WinHttpSetTimeouts(sess, 4000, 4000, 6000, 12000)
    return sess


def _get(sess, host: str, path: str):
    """打开一个 GET 请求并返回 (request, status)。调用方负责关句柄。"""
    conn = _w.WinHttpConnect(sess, host, 443, 0)
    if not conn:
        raise UpdateError("连接失败：" + host)
    req = _w.WinHttpOpenRequest(conn, "GET", path, None, None, None,
                                WINHTTP_FLAG_SECURE)
    _w.WinHttpCloseHandle(conn)          # 请求句柄自带连接引用，conn 可以关了
    if not req:
        raise UpdateError("建请求失败：" + path)
    # GitHub 的资产下载会 302 到 objects.githubusercontent.com，必须放行跳转
    pol = ctypes.c_int(WINHTTP_OPTION_REDIRECT_POLICY_ALWAYS)
    _w.WinHttpSetOption(req, WINHTTP_OPTION_REDIRECT_POLICY,
                        ctypes.cast(ctypes.byref(pol), ctypes.c_void_p), 4)
    # 不带头的话 GitHub API 会 403，必须自报 User-Agent
    head = ("Accept: application/vnd.github+json\r\n"
            "User-Agent: " + UA + "\r\n")
    _w.WinHttpAddRequestHeaders(req, head, 0xFFFFFFFF, WINHTTP_ADDREQ_FLAG_ADD)
    if not _w.WinHttpSendRequest(req, None, 0, None, 0, 0, None):
        _w.WinHttpCloseHandle(req)
        raise UpdateError("发送请求失败")
    if not _w.WinHttpReceiveResponse(req, None):
        _w.WinHttpCloseHandle(req)
        raise UpdateError("无响应")
    code = wt.DWORD(0)
    size = wt.DWORD(4)
    _w.WinHttpQueryHeaders(req, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                           None, ctypes.byref(code), ctypes.byref(size), None)
    return req, int(code.value)


def _read_all(req, limit: int = 4 << 20) -> bytes:
    buf = ctypes.create_string_buffer(65536)
    got = wt.DWORD(0)
    out = bytearray()
    while True:
        if not _w.WinHttpReadData(req, buf, 65536, ctypes.byref(got)):
            break
        if not got.value:
            break
        out += buf.raw[:got.value]
        if len(out) > limit:
            raise UpdateError("响应过大")
    return bytes(out)


def fetch_json(host: str, path: str) -> dict:
    sess = _open_session()
    try:
        req, code = _get(sess, host, path)
        try:
            if code != 200:
                raise UpdateError(f"HTTP {code}")
            return json.loads(_read_all(req).decode("utf-8", "replace"))
        finally:
            _w.WinHttpCloseHandle(req)
    finally:
        _w.WinHttpCloseHandle(sess)


def download(url: str, dest: Path, on_progress=None) -> int:
    """下载 url 到 dest（先写 .part 再改名），返回字节数。"""
    host, path = _split(url)
    sess = _open_session()
    part = dest.with_suffix(dest.suffix + ".part")
    try:
        req, code = _get(sess, host, path)
        try:
            if code != 200:
                raise UpdateError(f"下载 HTTP {code}")
            buf = ctypes.create_string_buffer(65536)
            got = wt.DWORD(0)
            total = 0
            with open(part, "wb") as f:
                while True:
                    if not _w.WinHttpReadData(req, buf, 65536, ctypes.byref(got)):
                        break
                    if not got.value:
                        break
                    f.write(buf.raw[:got.value])
                    total += got.value
                    if on_progress:
                        on_progress(total)
            if total < 1024:
                raise UpdateError("下载内容过小，可能不是 exe")
            os.replace(part, dest)
            return total
        finally:
            _w.WinHttpCloseHandle(req)
    finally:
        _w.WinHttpCloseHandle(sess)
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass


def _split(url: str):
    rest = url.split("://", 1)[-1]
    host, _, path = rest.partition("/")
    return host, "/" + path


# ---------------------------------------------------------------- SHA-256
_b = ctypes.windll.bcrypt
BCRYPT_USE_SYSTEM_PREFERRED_RNG = 0x00000002
_BCRYPT_SHA256_ALGORITHM = "SHA256"


def sha256_file(path: Path) -> str:
    alg = ctypes.c_void_p()
    if _b.BCryptOpenAlgorithmProvider(ctypes.byref(alg), _BCRYPT_SHA256_ALGORITHM,
                                      None, 0) < 0:
        raise UpdateError("打不开 SHA256")
    try:
        obj_len = wt.ULONG(0)
        cb = wt.ULONG(0)
        _b.BCryptGetProperty(alg, "ObjectLength", ctypes.byref(obj_len), 4,
                             ctypes.byref(cb), 0)
        obj = ctypes.create_string_buffer(obj_len.value)
        h = ctypes.c_void_p()
        if _b.BCryptCreateHash(alg, ctypes.byref(h), obj, obj_len.value,
                               None, 0, 0) < 0:
            raise UpdateError("建哈希失败")
        try:
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(1 << 20)
                    if not chunk:
                        break
                    _b.BCryptHashData(h, chunk, len(chunk), 0)
            out = ctypes.create_string_buffer(32)
            if _b.BCryptFinishHash(h, out, 32, 0) < 0:
                raise UpdateError("算哈希失败")
            return out.raw.hex()
        finally:
            _b.BCryptDestroyHash(h)
    finally:
        _b.BCryptCloseAlgorithmProvider(alg, 0)


# ---------------------------------------------------------------- 版本比较
def ver_tuple(text: str) -> tuple[int, ...]:
    nums = []
    for part in str(text).strip().lstrip("vV").replace("-", ".").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if digits:
            nums.append(int(digits))
    return tuple(nums) or (0,)


def is_newer(remote: str, local: str) -> bool:
    a, b = ver_tuple(remote), ver_tuple(local)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


# ---------------------------------------------------------------- 主流程
def new_exe_path() -> Path:
    from config import app_dir
    return app_dir() / NEW_NAME


def check(local_version: str, progress=None) -> dict:
    """查最新版；有新版就下载并校验。返回 status 字典，不抛异常。"""
    try:
        info = fetch_json(API_HOST, API_LATEST)
    except UpdateError as exc:
        if "404" in str(exc):
            # 还没有发布任何 Release：当作“已是最新”，不打扰用户
            return {"status": "latest", "version": local_version}
        return {"status": "error", "error": f"检查失败：{exc}"}
    except Exception as exc:
        return {"status": "error", "error": f"检查失败：{exc}"}
    tag = str(info.get("tag_name") or "")
    if not is_newer(tag, local_version):
        return {"status": "latest", "version": tag}
    asset = None
    for a in info.get("assets") or []:
        if str(a.get("name", "")).lower().endswith(".exe"):
            asset = a
            break
    if not asset:
        return {"status": "error", "error": f"{tag} 没有可下载的 exe"}
    dest = new_exe_path()
    try:
        download(asset["browser_download_url"], dest, progress)
    except Exception as exc:
        return {"status": "error", "error": f"下载失败：{exc}"}
    # GitHub 会给资产算 sha256（digest 字段）；有就核对，没有就只查大小
    digest = str(asset.get("digest") or "")
    if digest.startswith("sha256:"):
        try:
            actual = sha256_file(dest)
        except Exception as exc:
            dest.unlink(missing_ok=True)
            return {"status": "error", "error": f"校验失败：{exc}"}
        if actual.lower() != digest[7:].lower():
            dest.unlink(missing_ok=True)
            return {"status": "error", "error": "下载内容校验不通过"}
    else:
        want = int(asset.get("size") or 0)
        if want and dest.stat().st_size != want:
            dest.unlink(missing_ok=True)
            return {"status": "error", "error": "下载大小不符"}
    return {"status": "ready", "version": tag, "path": str(dest)}


# ---------------------------------------------------------------- 替换自身
DETACHED_PROCESS = 0x00000008
CREATE_NO_WINDOW = 0x08000000


_k32 = ctypes.windll.kernel32
_k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_k32.OpenProcess.restype = ctypes.c_void_p
_k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.DWORD)]
_k32.GetExitCodeProcess.restype = wt.BOOL
_k32.CloseHandle.argtypes = [ctypes.c_void_p]
_k32.CloseHandle.restype = wt.BOOL
STILL_ACTIVE = 259


def _pid_alive(pid: int) -> bool:
    # 句柄是 64 位，不声明 restype 会被截成 32 位，OpenProcess 看似成功实则无效
    h = _k32.OpenProcess(0x1000, False, pid)     # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = wt.DWORD(0)
        if not _k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        _k32.CloseHandle(h)


def restart_to_apply(new_path: Path) -> bool:
    """拉起 new.exe 让它替自己换文件，然后调用方应立刻退出。"""
    try:
        subprocess.Popen([str(new_path), "--swap", str(os.getpid()),
                          str(Path(sys.executable))],
                         creationflags=DETACHED_PROCESS | CREATE_NO_WINDOW,
                         close_fds=True)
        return True
    except Exception:
        return False


def handle_swap(argv: list[str]) -> bool:
    """在 new.exe 里执行：等旧进程退出 → 覆盖正式 exe → 清标记。"""
    try:
        old_pid = int(argv[argv.index("--swap") + 1])
        target = Path(argv[argv.index("--swap") + 2])
    except (ValueError, IndexError):
        return False
    me = Path(sys.executable)
    for _ in range(60):                           # 最多等 15 秒
        if not _pid_alive(old_pid):
            break
        time.sleep(0.25)
    # 旧进程退出后正式 exe 的锁就释放了，直接把自己复制过去
    for _ in range(20):
        try:
            with open(me, "rb") as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    dst.write(chunk)
            break
        except OSError:
            time.sleep(0.3)          # 文件还被占着，等一下再试
    else:
        return False
    try:
        from config import Config
        cfg = Config()
        cfg.set("update_ready", "")
        cfg.save()
    except Exception:
        pass
    return True


def cleanup_leftover(exe: Path) -> None:
    """正式 exe 启动时清掉残留的 new.exe / .old / .part。"""
    from config import app_dir
    d = exe.parent if exe else app_dir()
    for name in (NEW_NAME, NEW_NAME + ".part", "TopMostPro.old.exe"):
        p = d / name
        if p.exists() and p != exe:
            try:
                p.unlink()
            except OSError:
                pass
