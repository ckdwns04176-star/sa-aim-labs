"""Small Windows helpers: mouse acceleration, deep links, admin check, window size lock."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import urlparse

MOUSE_KEY = r"Control Panel\Mouse"
GAMEBAR_KEY = r"Software\Microsoft\GameBar"
GAME_MODE_VALUE = "AutoGameModeEnabled"
POWER_ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"   # 최고 성능(Ultimate Performance)
POWER_HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"       # 고성능(High performance)
POWER_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"  # 균형 조정
_GUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
SPI_SETMOUSE = 0x0004
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02
ALLOWED_SCHEMES = {"steam", "https", "http"}

# 창 고정 크기 (논리 px · 96 DPI 기준)
WINDOW_WIDTH = 1440   # v2.0.7 — 우측 세로 배너(160)를 넣어도 본문이 찌그러지지 않는 폭
WINDOW_HEIGHT = 880  # v2.0.7 — 하단 가로 배너(90) 포함


# ------------------------------------------------------------------ 64비트 안전 Win32 (v2.0.9)
# ctypes 는 argtypes/restype 를 지정하지 않으면 반환값을 32비트 ``int`` 로 읽는다.
# Win64 에서 HWND·HANDLE·HGLOBAL 은 64비트 포인터라 그대로 두면 잘리거나 음수가 되어
# FindWindowW·GetForegroundWindow·OpenProcess·GlobalAlloc 같은 호출이 조용히 실패한다.
# (그 결과 게임 창을 못 찾아 오버레이 위치가 어긋나고, 클립보드 복사도 실패했다.)
# 이 앱이 부르는 함수만 서명을 못박아 한 곳에서 관리한다.
_NT_LIBS: dict[str, Any] = {}
_NT_LOCK = threading.Lock()


def _nt_sigs() -> dict[str, tuple[Any, tuple[Any, ...] | None]]:
    """함수 이름 → (restype, argtypes).  argtypes None 이면 restype 만 지정한다."""
    import ctypes
    from ctypes import wintypes

    H = ctypes.c_void_p
    LP = ctypes.c_void_p
    return {
        # ---- user32 · 창
        "GetForegroundWindow": (H, ()),
        "SetForegroundWindow": (wintypes.BOOL, (H,)),
        "BringWindowToTop": (wintypes.BOOL, (H,)),
        "FindWindowW": (H, (wintypes.LPCWSTR, wintypes.LPCWSTR)),
        "FindWindowExW": (H, (H, H, wintypes.LPCWSTR, wintypes.LPCWSTR)),
        "GetWindowRect": (wintypes.BOOL, (H, LP)),
        "GetClientRect": (wintypes.BOOL, (H, LP)),
        "ClientToScreen": (wintypes.BOOL, (H, LP)),
        "ScreenToClient": (wintypes.BOOL, (H, LP)),
        "SetWindowPos": (wintypes.BOOL, (H, H, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, wintypes.UINT)),
        "ShowWindow": (wintypes.BOOL, (H, ctypes.c_int)),
        "IsWindowVisible": (wintypes.BOOL, (H,)),
        "IsIconic": (wintypes.BOOL, (H,)),
        "IsZoomed": (wintypes.BOOL, (H,)),
        # v2.2.12 — 창이 '응답 없음' 인지 확인. 백그라운드 스레드가 멈춘 창에
        #   SetWindowPos 를 계속 보내면 복구가 더 어려워진다 (서든 실행 시 먹통).
        "IsHungAppWindow": (wintypes.BOOL, (H,)),
        "GetWindowTextW": (ctypes.c_int, (H, wintypes.LPWSTR, ctypes.c_int)),
        "GetWindowTextLengthW": (ctypes.c_int, (H,)),
        "GetWindowThreadProcessId": (wintypes.DWORD, (H, ctypes.POINTER(wintypes.DWORD))),
        "GetDpiForWindow": (wintypes.UINT, (H,)),
        "GetSystemMetrics": (ctypes.c_int, (ctypes.c_int,)),
        "GetWindowLongPtrW": (ctypes.c_ssize_t, (H, ctypes.c_int)),
        "SetWindowLongPtrW": (ctypes.c_ssize_t, (H, ctypes.c_int, ctypes.c_ssize_t)),
        "EnumWindows": (wintypes.BOOL, None),      # 콜백 타입은 부르는 쪽 WINFUNCTYPE
        "MonitorFromPoint": (H, (wintypes.POINT, wintypes.DWORD)),
        "MonitorFromWindow": (H, (H, wintypes.DWORD)),
        "GetMonitorInfoW": (wintypes.BOOL, (H, LP)),
        "SystemParametersInfoW": (wintypes.BOOL, (wintypes.UINT, wintypes.UINT, LP, wintypes.UINT)),
        "GetCursorPos": (wintypes.BOOL, (LP,)),
        "SetCursorPos": (wintypes.BOOL, (ctypes.c_int, ctypes.c_int)),
        "GetAsyncKeyState": (ctypes.c_short, (ctypes.c_int,)),
        "PostMessageW": (wintypes.BOOL, (H, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)),
        "SendMessageW": (ctypes.c_ssize_t, (H, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)),
        # v2.2.12 — SendMessage 는 UI 스레드가 묶이면 콜러도 영원히 기다린다.  시간을 끊는 판을 쓴다.
        "SendMessageTimeoutW": (ctypes.c_ssize_t, (H, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                                  wintypes.UINT, wintypes.UINT,
                                                  ctypes.POINTER(ctypes.c_size_t))),
        "ReleaseCapture": (wintypes.BOOL, ()),
        "RegisterHotKey": (wintypes.BOOL, (H, ctypes.c_int, wintypes.UINT, wintypes.UINT)),
        "UnregisterHotKey": (wintypes.BOOL, (H, ctypes.c_int)),
        "OpenClipboard": (wintypes.BOOL, (H,)),
        "EmptyClipboard": (wintypes.BOOL, ()),
        "CloseClipboard": (wintypes.BOOL, ()),
        "SetClipboardData": (H, (wintypes.UINT, H)),
        "GetClipboardData": (H, (wintypes.UINT,)),
        "CreateWindowExW": (H, (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, H, H, H, LP)),
        "DefWindowProcW": (ctypes.c_ssize_t, (H, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)),
        "DestroyWindow": (wintypes.BOOL, (H,)),
        "RegisterClassW": (wintypes.ATOM, (LP,)),
        "RegisterClassExW": (wintypes.ATOM, (LP,)),
        "LoadIconW": (H, (H, H)),
        "LoadCursorW": (H, (H, H)),
        "LoadImageW": (H, (H, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int,
                          ctypes.c_int, wintypes.UINT)),
        "DestroyMenu": (wintypes.BOOL, (H,)),
        "CreatePopupMenu": (H, ()),
        "AppendMenuW": (wintypes.BOOL, (H, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR)),
        "TrackPopupMenu": (wintypes.BOOL, (H, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_int, H, LP)),
        "SetMenuDefaultItem": (wintypes.BOOL, (H, wintypes.UINT, wintypes.UINT)),
        "GetMessageW": (wintypes.BOOL, (LP, H, wintypes.UINT, wintypes.UINT)),
        "TranslateMessage": (wintypes.BOOL, (LP,)),
        "DispatchMessageW": (ctypes.c_ssize_t, (LP,)),
        "PostQuitMessage": (None, (ctypes.c_int,)),
        "PostThreadMessageW": (wintypes.BOOL, (wintypes.DWORD, wintypes.UINT,
                                               wintypes.WPARAM, wintypes.LPARAM)),
        "UpdateLayeredWindow": (wintypes.BOOL, (H, H, LP, LP, H, LP, wintypes.DWORD, LP, wintypes.DWORD)),
        # ---- kernel32 · 프로세스/메모리/클립보드
        "OpenProcess": (H, (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)),
        "CloseHandle": (wintypes.BOOL, (H,)),
        "GlobalAlloc": (H, (wintypes.UINT, ctypes.c_size_t)),
        "GlobalLock": (H, (H,)),
        "GlobalUnlock": (wintypes.BOOL, (H,)),
        "GlobalFree": (H, (H,)),
        "VirtualAllocEx": (H, (H, H, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD)),
        "VirtualFreeEx": (wintypes.BOOL, (H, H, ctypes.c_size_t, wintypes.DWORD)),
        "WriteProcessMemory": (wintypes.BOOL, (H, H, LP, ctypes.c_size_t,
                                              ctypes.POINTER(ctypes.c_size_t))),
        "ReadProcessMemory": (wintypes.BOOL, (H, LP, LP, ctypes.c_size_t,
                                             ctypes.POINTER(ctypes.c_size_t))),
        "GetCurrentThreadId": (wintypes.DWORD, ()),
        "GetModuleHandleW": (H, (wintypes.LPCWSTR,)),
        "GetLastError": (wintypes.DWORD, ()),
        "LoadLibraryW": (H, (wintypes.LPCWSTR,)),
        "FreeLibrary": (wintypes.BOOL, (H,)),
        "GetProcAddress": (H, (H, ctypes.c_char_p)),
        # ---- gdi32 · 화면 DC
        "GetDC": (H, (H,)),
        "GetWindowDC": (H, (H,)),
        "ReleaseDC": (ctypes.c_int, (H, H)),
        "GetDeviceCaps": (ctypes.c_int, (H, ctypes.c_int)),
        # ---- shell32 · 권한
        "IsUserAnAdmin": (wintypes.BOOL, ()),
        "ShellExecuteW": (H, (H, wintypes.LPCWSTR, wintypes.LPCWSTR,
                              wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int)),
    }


def win_lib(name: str = "user32") -> Any:
    """user32·kernel32·shell32 를 64비트 안전 서명과 함께 돌려준다 (한 번만 설정).

    윈도우가 아니면 ``OSError`` — 부르는 쪽은 이미 os.name 을 확인한다.
    """
    key = str(name or "user32").lower()
    cached = _NT_LIBS.get(key)
    if cached is not None:
        return cached
    if os.name != "nt":
        raise OSError("Windows 전용 기능입니다")
    import ctypes

    with _NT_LOCK:
        cached = _NT_LIBS.get(key)
        if cached is not None:
            return cached
        dll = ctypes.WinDLL(key, use_last_error=True)  # type: ignore[attr-defined]
        for fname, (restype, argtypes) in _nt_sigs().items():
            try:
                fn = getattr(dll, fname)
            except AttributeError:
                continue
            try:
                fn.restype = restype
                if argtypes is not None:
                    fn.argtypes = list(argtypes)
            except (AttributeError, TypeError):  # noqa: PERF203 - 없는 함수는 건너뛴다
                continue
        _NT_LIBS[key] = dll
        return dll


# ------------------------------------------------------------------ mouse accel
def mouse_values(enabled: bool) -> dict[str, str]:
    """Registry values that toggle '포인터 정확도 향상'."""
    if enabled:
        return {"MouseSpeed": "1", "MouseThreshold1": "6", "MouseThreshold2": "10"}
    return {"MouseSpeed": "0", "MouseThreshold1": "0", "MouseThreshold2": "0"}


def mouse_params(enabled: bool) -> tuple[int, int, int]:
    """SPI_SETMOUSE 의 int[3] *(threshold1, threshold2, acceleration)*.

    안티앨리어싱 호환(가속) = (0,0,0), 켜기 = (6,10,1) — 윈도우 기본값.
    """
    return (6, 10, 1) if enabled else (0, 0, 0)


def read_mouse_values() -> dict[str, str] | None:
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MOUSE_KEY) as key:
            out = {}
            for name in ("MouseSpeed", "MouseThreshold1", "MouseThreshold2"):
                try:
                    out[name], _ = winreg.QueryValueEx(key, name)
                except OSError:
                    out[name] = "0"
            return {k: str(v) for k, v in out.items()}
    except OSError:
        return None


def accel_enabled_from(values: dict[str, str] | None) -> bool | None:
    if values is None:
        return None
    try:
        return int(values.get("MouseSpeed", "0")) != 0
    except ValueError:
        return values.get("MouseSpeed") not in ("0", "")


def get_mouse_accel() -> bool | None:
    return accel_enabled_from(read_mouse_values())


def set_mouse_accel(enabled: bool) -> dict[str, Any]:
    if os.name != "nt":
        return {"ok": False, "unsupported": True, "enabled": None,
                "message": "마우스 가속 설정은 윈도우에서만 바뀝니다"}
    import ctypes
    import winreg

    values = mouse_values(bool(enabled))
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MOUSE_KEY, 0, winreg.KEY_SET_VALUE) as key:
            for name, value in values.items():
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    except OSError as exc:
        return {"ok": False, "enabled": get_mouse_accel(), "message": f"레지스트리를 쓰지 못했습니다 · {exc}"}

    # SPI_SETMOUSE 는 pvParam 이 **int[3] 배열 포인터**여야 한다. None 을 넘기면
    # Windows 가 즉시 거부해서 레지스트리만 바뀌고 재부팅 전까지 반영되지 않았다 (v1.0.0 수정).
    applied = False
    try:
        params = mouse_params(bool(enabled))
        gain = (ctypes.c_int * 3)(*params)
        applied = bool(win_lib("user32").SystemParametersInfoW(  # type: ignore[attr-defined]
            SPI_SETMOUSE, 0, ctypes.byref(gain), SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
        ))
    except Exception:  # noqa: BLE001 - 레지스트리 값은 이미 저장됐다
        applied = False

    return {
        "ok": True,
        "enabled": bool(enabled),
        "live": applied,
        "params": mouse_params(bool(enabled)),
        "values": values,
        "message": (("마우스 가속 끄기 완료 · 포인터 정확도 향상 해제 (재부팅 불필요)"
                     if not enabled else
                     "마우스 가속을 다시 켰습니다 · 포인터 정확도 향상 복원")
                    + ("" if applied else " · 일부만 적용됨 · 로그아웃 후 다시 확인해 주세요")),
    }


# ------------------------------------------------------------------ deep links
def normalize_target(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise ValueError("실행할 주소가 비어 있습니다")
    scheme = urlparse(url).scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise ValueError(f"허용되지 않은 실행 주소입니다: {scheme or url[:32]}")
    return url


def kovak_scenario_url(name: str) -> str:
    """Steam one-click jump used by the sheet (no redirect, so Chrome cannot block it)."""
    if not name:
        return "steam://run/824270"
    return f"steam://run/824270/?action=jump-to-scenario;name={name}"


def aimlab_url(name: str = "") -> str:
    """Aim Lab deep link. Falls back to the app's Steam entry when no scenario is given."""
    if not name:
        return "steam://run/714010"
    return f"aimlab://scenario/{name}"


def open_target(url: str) -> dict[str, Any]:
    target = normalize_target(url)
    scheme = urlparse(target).scheme.lower()
    try:
        if os.name == "nt" and scheme == "steam":
            os.startfile(target)  # type: ignore[attr-defined]
            return {"ok": True, "method": "startfile", "url": target}
        if os.name == "nt" and scheme in {"http", "https"}:
            os.startfile(target)  # type: ignore[attr-defined]
            return {"ok": True, "method": "startfile", "url": target}
        import webbrowser

        opened = webbrowser.open(target)
        return {"ok": bool(opened), "method": "browser", "url": target}
    except OSError as exc:
        # No handler registered for steam:// — tell the user instead of failing silently.
        return {"ok": False, "method": None, "url": target,
                "message": f"실행 앱을 찾지 못했습니다 · Steam 설치를 확인해 주세요 ({exc})"}


def copy_text(text: str) -> dict[str, Any]:
    """클립보드 복사 (v1.5.0 · 내전 팀 결과).  Windows API 만 쓴다."""
    value = str(text or "")
    if not value:
        return {"ok": False, "message": "복사할 내용이 없습니다"}
    if os.name != "nt":
        return {"ok": False, "message": "클립보드는 Windows 전용 기능입니다"}
    try:
        import ctypes

        user32 = win_lib("user32")
        kernel32 = win_lib("kernel32")
        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        if not user32.OpenClipboard(None):
            return {"ok": False, "message": "클립보드를 열지 못했습니다"}
        try:
            user32.EmptyClipboard()
            size = (len(value) + 1) * ctypes.sizeof(ctypes.c_wchar)
            handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
            if not handle:
                return {"ok": False, "message": "클립보드 메모리를 잡지 못했습니다"}
            locked = kernel32.GlobalLock(handle)
            ctypes.memmove(locked, ctypes.create_unicode_buffer(value), size)
            kernel32.GlobalUnlock(handle)
            user32.SetClipboardData(CF_UNICODETEXT, handle)
            return {"ok": True, "length": len(value)}
        finally:
            user32.CloseClipboard()
    except Exception as exc:  # noqa: BLE001 - 복사 실패는 치명적이지 않다
        return {"ok": False, "message": f"복사 실패 · {exc}"}


def steam_installed() -> bool:
    if os.name != "nt":
        return False
    candidates = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Steam\steam.exe"),
        os.path.expandvars(r"%ProgramFiles%\Steam\steam.exe"),
    ]
    return any(os.path.exists(p) for p in candidates) or bool(shutil.which("steam"))


def is_admin() -> bool:
    if os.name != "nt":
        return os.geteuid() == 0 if hasattr(os, "geteuid") else False
    import ctypes

    try:
        return bool(win_lib("shell32").IsUserAnAdmin())  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return False


def open_folder(path: str) -> dict[str, Any]:
    """Open a folder in Explorer (used by '기록 폴더 열기')."""
    try:
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return {"ok": True, "path": path}
    except OSError as exc:
        return {"ok": False, "path": path, "message": str(exc)}


# ------------------------------------------------------------------ window style · drag (v1.3.1)
WS_MAXIMIZEBOX = 0x00010000
WS_THICKFRAME = 0x00040000
WS_MAXIMIZE = 0x01000000
GWL_STYLE = -16
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
# v2.2.12 — 다른 스레드(UI 스레드)가 소유한 창에 SetWindowPos 를 부르면 Windows 는
#   WM_WINDOWPOSCHANGING/WM_WINDOWPOSCHANGED 를 그 스레드에 **동기(SendMessage)** 로
#   보낸다.  화면 감시·이동·크기 루프는 모두 백그라운드 스레드에서 도는데, 서든어택이
#   켜지며 해상도·전체화면이 바뀌는 순간 UI 스레드가 WebView2 쪽 일을 붙잡고 있으면
#   서로 기다리는 교착이 생겨 창 전체가 '응답 없음'(움직이지도, 닫히지도 않음)이 된다.
#   SWP_ASYNCWINDOWPOS 는 그 통지를 Queue(post)로 바꿔 교착을 만들지 않는다.
SWP_ASYNCWINDOWPOS = 0x4000
VK_LBUTTON = 0x01

_DRAG_STATE: dict[str, Any] = {"thread": None, "stop": threading.Event(), "origin": None}


def fixed_style(style: int) -> int:
    """최대화·크기조절 비트를 지운 창 스타일 (순수 함수 · 테스트용).

    1200×750 고정 창에서 최대화 후 복귀가 어긋나던 문제를 원천 차단한다.
    """
    return int(style) & ~(WS_MAXIMIZEBOX | WS_THICKFRAME | WS_MAXIMIZE)


def resizable_style(style: int) -> int:
    """최대화만 막고 **크기 조절 테두리는 남긴** 창 스타일 (v2.2.9 · 순수 함수).

    창을 640×480 까지 줄일 수 있게 하면서, 예전의 '최대화 후 복귀 어긋남' 문제는
    그대로 막는다.
    """
    return int(style) & ~(WS_MAXIMIZEBOX | WS_MAXIMIZE)


def resizable_window_style(hwnd: int) -> dict[str, Any]:
    """실제 창에 '크기 조절 가능 · 최대화 불가' 스타일을 적용한다 (v2.2.9)."""
    if os.name != "nt" or not hwnd:
        return {"ok": False, "supported": False}
    try:
        import ctypes

        user32 = win_lib("user32")  # type: ignore[attr-defined]
        get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        style = int(get_long(ctypes.c_void_p(hwnd), GWL_STYLE))
        target = resizable_style(style)
        if target != style:
            set_long(ctypes.c_void_p(hwnd), GWL_STYLE, target)
        return {"ok": True, "supported": True, "before": f"0x{style:08X}", "after": f"0x{target:08X}",
                "maximize": False, "resizable": bool(target & WS_THICKFRAME)}
    except Exception as exc:  # noqa: BLE001 - 스타일 변경은 최선 노력
        return {"ok": False, "supported": True, "message": str(exc)}


def fixed_window_style(hwnd: int) -> dict[str, Any]:
    """실제 창에 고정 스타일을 적용한다 (Windows 전용 · 실패는 조용히)."""
    if os.name != "nt" or not hwnd:
        return {"ok": False, "supported": False}
    try:
        import ctypes

        user32 = win_lib("user32")  # type: ignore[attr-defined]
        get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        style = int(get_long(ctypes.c_void_p(hwnd), GWL_STYLE))
        target = fixed_style(style)
        if target != style:
            set_long(ctypes.c_void_p(hwnd), GWL_STYLE, target)
        return {"ok": True, "supported": True, "before": f"0x{style:08X}", "after": f"0x{target:08X}",
                "maximize": False, "resizable": bool(target & WS_THICKFRAME)}
    except Exception as exc:  # noqa: BLE001 - 스타일 고정은 최선 노력
        return {"ok": False, "supported": True, "message": str(exc)}


def _window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        rect = wintypes.RECT()
        if not win_lib("user32").GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):  # type: ignore[attr-defined]
            return None
        return int(rect.left), int(rect.top), int(rect.right - rect.left), int(rect.bottom - rect.top)
    except Exception:  # noqa: BLE001
        return None


def _cursor_pos() -> tuple[int, int] | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        point = wintypes.POINT()
        if not win_lib("user32").GetCursorPos(ctypes.byref(point)):  # type: ignore[attr-defined]
            return None
        return int(point.x), int(point.y)
    except Exception:  # noqa: BLE001
        return None


def _place(hwnd: int, x: int, y: int) -> bool:
    """크기는 그대로, 위치만 옮긴다 (SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        return bool(win_lib("user32").SetWindowPos(  # type: ignore[attr-defined]
            ctypes.c_void_p(hwnd), 0, int(x), int(y), 0, 0,
            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS))
    except Exception:  # noqa: BLE001
        return False


SMTO_NORMAL = 0x0000
SMTO_ABORTIFHUNG = 0x0002


def send_message_timeout(hwnd: int, msg: int, wparam: int = 0, lparam: int = 0,
                         timeout_ms: int = 1200) -> dict[str, Any]:
    """UI 스레드에 메시지를 보내되 **대기 시간을 끊는다** (v2.2.12).

    ``SendMessageW`` 는 받는 스레드(UI/WebView2)가 묶여 있으면 영원히 기다린다.
    서든어택이 전체화면으로 바뀌는 순간이 그런 순간이라, 시간 제한과
    '응답 없음이면 바로 포기'(SMTO_ABORTIFHUNG)를 함께 건다.
    """
    if os.name != "nt" or not hwnd:
        return {"ok": False, "supported": False}
    try:
        import ctypes

        result = ctypes.c_size_t(0)
        sent = win_lib("user32").SendMessageTimeoutW(  # type: ignore[attr-defined]
            ctypes.c_void_p(hwnd), int(msg), int(wparam), int(lparam),
            SMTO_NORMAL | SMTO_ABORTIFHUNG, int(timeout_ms), ctypes.byref(result))
        return {"ok": bool(sent), "supported": True, "result": int(result.value),
                "timeout": bool(sent) is False}
    except Exception as exc:  # noqa: BLE001 - 최선 노력
        return {"ok": False, "supported": True, "message": str(exc)}


def start_drag_loop(hwnd: int, *, max_seconds: float = 120.0) -> dict[str, Any]:
    """마우스 왼쪽 버튼을 누르고 있는 동안 창을 커서에 붙여 움직인다.

    pywebview 의 JS 브리지는 백그라운드 스레드에서 돌기 때문에 모달 이동 루프
    (``WM_NCLBUTTONDOWN``)를 쓰면 실패할 수 있다.  여기서는 커서 위치를 직접
    읽어 ``SetWindowPos`` 로만 옮기므로 스레드·DOM 이벤트와 무관하게 동작한다.
    """
    if os.name != "nt" or not hwnd:
        return {"ok": False, "supported": False}
    rect = _window_rect(hwnd)
    cursor = _cursor_pos()
    if rect is None or cursor is None:
        return {"ok": False, "supported": False, "message": "창/커서 위치를 읽지 못했습니다"}
    thread = _DRAG_STATE.get("thread")
    if thread is not None and thread.is_alive():
        _DRAG_STATE["stop"].set()
        thread.join(timeout=0.2)
    stop = threading.Event()
    _DRAG_STATE.update({"stop": stop, "origin": {"x": rect[0], "y": rect[1], "cx": cursor[0], "cy": cursor[1]},
                        "hwnd": hwnd})

    def _run() -> None:
        import time as _time

        ox, oy = rect[0], rect[1]
        cx0, cy0 = cursor[0], cursor[1]
        deadline = _time.monotonic() + max(1.0, float(max_seconds))
        try:
            user32 = win_lib("user32")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            return
        moved = False
        while not stop.is_set() and _time.monotonic() < deadline:
            try:
                if not (int(user32.GetAsyncKeyState(VK_LBUTTON)) & 0x8000):
                    break
            except Exception:  # noqa: BLE001
                break
            point = _cursor_pos()
            if point is None:
                break
            x = ox + (point[0] - cx0)
            y = oy + (point[1] - cy0)
            if _place(hwnd, x, y):
                moved = True
            _time.sleep(0.008)
        _DRAG_STATE["origin"] = None
        _DRAG_STATE["moved"] = moved

    thread = threading.Thread(target=_run, name="sa-window-drag", daemon=True)
    _DRAG_STATE["thread"] = thread
    thread.start()
    return {"ok": True, "supported": True, "start": [rect[0], rect[1]]}


def end_drag_loop() -> None:
    stop = _DRAG_STATE.get("stop")
    if isinstance(stop, threading.Event):
        stop.set()


def move_window_by(hwnd: int, dx: int, dy: int) -> dict[str, Any]:
    """드래그 시작 지점 기준 (dx, dy) 만큼 이동 — JS mousemove 폴백.

    CSS px 로 들어오므로 DPI 배율(96 기준)을 곱해 실제 픽셀만큼 옮긴다.
    """
    if os.name != "nt" or not hwnd:
        return {"ok": False, "supported": False}
    origin = _DRAG_STATE.get("origin")
    rect = _window_rect(hwnd)
    if rect is None:
        return {"ok": False, "supported": False}
    if not origin:
        origin = {"x": rect[0], "y": rect[1]}
        _DRAG_STATE["origin"] = origin
    try:
        import ctypes

        dpi = int(win_lib("user32").GetDpiForWindow(ctypes.c_void_p(hwnd))) or 96  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        dpi = 96
    scale = (dpi / 96.0) if dpi else 1.0
    x = int(origin["x"]) + int(round(float(dx) * scale))
    y = int(origin["y"]) + int(round(float(dy) * scale))
    ok = _place(hwnd, x, y)
    return {"ok": ok, "supported": True, "x": x, "y": y}


# ---------------------------------------------------------------- v2.2.9 · 크기 변경
_RESIZE_STATE: dict[str, Any] = {"thread": None, "stop": None, "rect": None, "cursor": None}


def _set_rect(hwnd: int, x: int, y: int, w: int, h: int) -> bool:
    """크기(와 왼쪽/위 가장자리일 때 위치)를 함께 바꿘다."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        return bool(win_lib("user32").SetWindowPos(  # type: ignore[attr-defined]
            ctypes.c_void_p(hwnd), 0, int(x), int(y), int(w), int(h),
            SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS))
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- resize ceiling
# v2.2.9 점검 — 창 크기 상한은 **앱 시작 크기**로 고정한다.  예전에는 드래그를 시작한
#   순간의 창 크기를 상한으로 썼는데, 한 번 줄이면 그 작은 크기가 다음 드래그의
#   상한이 되어 다시 키울 수 없었다.  main.py 가 창을 만들 때 시작 크기(논리 px)를
#   넘기고, 첫 크기조절 때 실제 px 크기를 한 번만 기억해 DPI 배율 차이도 흡수한다.
_APP_START: dict[str, int] = {"w": 0, "h": 0}       # 논리 px (main.py)
_APP_START_PX: dict[str, int] = {"w": 0, "h": 0}    # 실제 px (첫 크기조절 때 관찰)


def set_start_size(width: int, height: int) -> None:
    """앱을 띄울 때 정한 창 크기(논리 px)를 기억한다 (main.py)."""
    try:
        if int(width) > 0 and int(height) > 0:
            _APP_START.update({"w": int(width), "h": int(height)})
    except (TypeError, ValueError):
        pass


def reset_start_size() -> None:
    """테스트용 — 기억한 시작 크기를 지운다."""
    _APP_START.update({"w": 0, "h": 0})
    _APP_START_PX.update({"w": 0, "h": 0})


def _remember_app_start(rect: tuple[int, int, int, int] | None) -> tuple[int, int] | None:
    """첫 크기조절 시점의 실제 창 크기를 '앱 시작 크기'로 한 번만 기억한다."""
    if rect is not None and not _APP_START_PX.get("w"):
        _APP_START_PX.update({"w": int(rect[2]), "h": int(rect[3])})
    if _APP_START_PX.get("w"):
        return int(_APP_START_PX["w"]), int(_APP_START_PX["h"])
    return None


def resize_limits(*, dpi: int = 96, start: tuple[int, int, int, int] | tuple[int, int] | None = None,
                  logical: tuple[int, int] | None = None,
                  min_size: tuple[int, int] = (640, 480),
                  work: tuple[int, int, int, int] | None = None) -> tuple[tuple[int, int], tuple[int, int]]:
    """크기조절 한계 ``(min_px, max_px)`` — 순수 함수 (v2.2.9 점검).

    * ``min_size`` 는 논리(96dpi) 값 — ``dpi`` 배율로 환산한다.
    * 상한은 **앱 시작 크기**(``logical`` 기본 × 배율)이고, 시작 창이 이미 더 크면
      (QHD 자동 보정·OS 배율) 그 크기를 지킨다 — 첫 드래그에 창이 줄지 않게.
    * ``work`` (모니터 작업 영역) 가 있으면 그 안으로 제한하되, 시작 창보다 작게는
      줄이지 않는다(화면이 작다고 창이 갑자기 줄어들면 안 된다).
    """
    scale = (float(dpi) / 96.0) if dpi else 1.0
    if not logical:
        logical = (_APP_START["w"] or WINDOW_WIDTH, _APP_START["h"] or WINDOW_HEIGHT)
    min_w = max(200, int(round(int(min_size[0]) * scale)))
    min_h = max(150, int(round(int(min_size[1]) * scale)))
    max_w = int(round(int(logical[0]) * scale))
    max_h = int(round(int(logical[1]) * scale))
    start_w, start_h = 0, 0
    if start:
        start_w, start_h = (int(start[2]), int(start[3])) if len(tuple(start)) >= 4 else \
            (int(start[0]), int(start[1]))
        max_w = max(max_w, start_w)
        max_h = max(max_h, start_h)
    if work and int(work[2]) > 200 and int(work[3]) > 200:
        max_w = max(start_w, min(max_w, int(work[2])))
        max_h = max(start_h, min(max_h, int(work[3])))
    return (min_w, min_h), (max(max_w, min_w), max(max_h, min_h))


def start_resize_loop(hwnd: int, edge: str, *, min_size: tuple[int, int] = (640, 480),
                      max_size: tuple[int, int] = (0, 0),
                      max_seconds: float = 120.0) -> dict[str, Any]:
    """가장자리를 끄는 동안 창 크기를 커서에 맞춰 바꿘다 (v2.2.9).

    frameless 창은 OS 테두리가 없어 직접 늘리고 줄여야 한다.  JS 브리지는 백그라운드
    스레드에서 돌기 때문에 모달 크기조절 루프(WM_NCLBUTTONDOWN)를 쓰지 않고,
    커서 위치를 읽어 ``SetWindowPos`` 로만 처리한다(이동 루프와 같은 방식).

    ``min_size`` 는 논리(96dpi) 값 — 창 DPI 로 환산해 쓴다.  ``max_size`` 가 비어 있으면
    **앱 시작 크기**(논리 기본 × DPI 배율 · 작업 영역 제한)가 상한이다.  드래그를
    시작한 순간의 크기는 쓰지 않는다 — 한 번 줄인 창을 다시 키울 수 없기 때문(v2.2.9 점검).
    """
    if os.name != "nt" or not hwnd:
        return {"ok": False, "supported": False}
    rect = _window_rect(hwnd)
    cursor = _cursor_pos()
    if rect is None or cursor is None:
        return {"ok": False, "supported": False, "message": "창/커서 위치를 읽지 못했습니다"}
    try:
        import ctypes as _ct

        dpi = int(win_lib("user32").GetDpiForWindow(_ct.c_void_p(hwnd))) or 96  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        dpi = 96
    scale = (dpi / 96.0) if dpi else 1.0
    min_px = (max(200, int(round(min_size[0] * scale))), max(150, int(round(min_size[1] * scale))))
    if not max_size or (int(max_size[0]) <= 0 and int(max_size[1]) <= 0):
        start = _remember_app_start(rect)
        try:
            work = work_area_of_point(cursor[0], cursor[1])
        except Exception:  # noqa: BLE001 - 작업 영역을 못 읽으면 배율 기준만 쓴다
            work = None
        min_px, max_px = resize_limits(dpi=dpi, start=start, min_size=min_size, work=work)
    else:
        max_px = (int(max_size[0]), int(max_size[1]))
    thread = _RESIZE_STATE.get("thread")
    if thread is not None and thread.is_alive():
        _RESIZE_STATE["stop"].set()
        thread.join(timeout=0.2)
    stop = threading.Event()
    _RESIZE_STATE.update({"stop": stop, "rect": rect, "cursor": cursor, "edge": str(edge or "se")})

    def _run() -> None:
        import time as _time

        deadline = _time.monotonic() + max(1.0, float(max_seconds))
        try:
            user32 = win_lib("user32")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            return
        while not stop.is_set() and _time.monotonic() < deadline:
            try:
                if not (int(user32.GetAsyncKeyState(VK_LBUTTON)) & 0x8000):
                    break
            except Exception:  # noqa: BLE001
                break
            point = _cursor_pos()
            if point is None:
                break
            box = resize_rect(rect, str(edge or "se"), point[0] - cursor[0], point[1] - cursor[1],
                              min_size=min_px, max_size=max_px)
            _set_rect(hwnd, *box)
            _time.sleep(0.008)
        _RESIZE_STATE["rect"] = None

    worker = threading.Thread(target=_run, name="sa-window-resize", daemon=True)
    _RESIZE_STATE["thread"] = worker
    worker.start()
    return {"ok": True, "supported": True, "rect": list(rect), "edge": str(edge or "se")}


def end_resize_loop() -> None:
    stop = _RESIZE_STATE.get("stop")
    if isinstance(stop, threading.Event):
        stop.set()


def resize_window_by(hwnd: int, edge: str, dx: float, dy: float, *,
                     min_size: tuple[int, int] = (640, 480),
                     max_size: tuple[int, int] = (0, 0)) -> dict[str, Any]:
    """JS 폴백 — 시작 사각형 기준 (dx, dy) CSS px 만큼 크기를 바꿘다 (v2.2.9)."""
    if os.name != "nt" or not hwnd:
        return {"ok": False, "supported": False}
    rect = _RESIZE_STATE.get("rect") or _window_rect(hwnd)
    if rect is None:
        return {"ok": False, "supported": False}
    _RESIZE_STATE["rect"] = rect
    try:
        import ctypes

        dpi = int(win_lib("user32").GetDpiForWindow(ctypes.c_void_p(hwnd))) or 96  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        dpi = 96
    scale = (dpi / 96.0) if dpi else 1.0
    if not max_size or (int(max_size[0]) <= 0 and int(max_size[1]) <= 0):
        start = _remember_app_start(rect)
        try:
            work = work_area_of_point(rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)
        except Exception:  # noqa: BLE001
            work = None
        min_size, max_size = resize_limits(dpi=dpi, start=start, min_size=min_size, work=work)
    else:
        scale_min = (max(200, int(round(min_size[0] * scale))),
                     max(150, int(round(min_size[1] * scale))))
        min_size = scale_min
    box = resize_rect(rect, edge, float(dx) * scale, float(dy) * scale,
                      min_size=min_size, max_size=max_size)
    ok = _set_rect(hwnd, *box)
    return {"ok": ok, "supported": True, "x": box[0], "y": box[1],
            "width": box[2], "height": box[3]}


# ------------------------------------------------------------------ window size lock
def work_area_of_point(x: int, y: int) -> tuple[int, int, int, int]:
    """Work area (taskbar excluded) of the monitor that contains the point."""
    if os.name != "nt":
        return 0, 0, 0, 0
    try:
        import ctypes
        from ctypes import wintypes

        MONITOR_DEFAULTTONEAREST = 2
        user32 = win_lib("user32")  # type: ignore[attr-defined]
        hmon = user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return 0, 0, 0, 0
        info = wintypes.MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            return 0, 0, 0, 0
        r = info.rcWork
        return int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)
    except Exception:  # noqa: BLE001
        return 0, 0, 0, 0


def window_fix_plan(rect: tuple[int, int, int, int], logical: tuple[int, int] = (WINDOW_WIDTH, WINDOW_HEIGHT),
                    dpi: int = 96, work: tuple[int, int, int, int] | None = None,
                    tolerance: int = 1) -> dict[str, Any]:
    """창 사각형 → '고정 크기로 되돌릴 값' (순수 함수 · 테스트용).

    서든어택을 4:3 저해상도로 실행했다가 바탕화면으로 돌아오면 DPI·해상도가
    바뀌면서 창이 커지는 현상이 있었다.  논리 1200×750 을 실제 DPI 로 환산한
    크기에서 벗어나면 그 크기로 되돌린다.

    v1.3.0 — **위치는 절대 건드리지 않는다.**  예전에는 작업 영역 안으로 좌표를
    보정했는데, 드래그 중에 감시자가 마지막으로 읽은 좌표를 다시 써 넣어 창이
    커서를 따라오지 못하고 제자리에 붙어 있었다(사용자 제보).  드래그·멀티모니터
    이동은 전적으로 사용자 몫이고, 감시자는 크기만 1200×750 으로 유지한다.
    """
    x, y, w, h = (int(v) for v in rect)
    scale = (float(dpi) / 96.0) if dpi else 1.0
    target_w = int(round(logical[0] * scale))
    target_h = int(round(logical[1] * scale))
    if work:
        left, top, area_w, area_h = work
        if area_w > 200 and area_h > 200:
            target_w = min(target_w, area_w)
            target_h = min(target_h, area_h)
    resize = abs(w - target_w) > tolerance or abs(h - target_h) > tolerance
    return {
        "resize": resize,
        "width": target_w,
        "height": target_h,
        "x": x,
        "y": y,
        "moved": False,
    }


def window_size_plan(rect: tuple[int, int, int, int], *,
                     min_size: tuple[int, int] = (640, 480),
                     max_size: tuple[int, int] = (WINDOW_WIDTH, WINDOW_HEIGHT),
                     dpi: int = 96, work: tuple[int, int, int, int] | None = None,
                     tolerance: int = 2) -> dict[str, Any]:
    """창 사각형 → '범위를 벗어 났을 때만' 되돌릴 크기 (순수 함수 · v2.2.9).

    v1.x 의 :func:`window_fix_plan` 은 항상 논리 1200×750 으로 되돌렸다.  그러면
    사용자가 창을 줄일 수 없다(세로 모니터 대응 불가).  여기서는 **최대·최소 범위
    안에서는 사용자가 고른 크기를 그대로 두고**, 해상도·DPI 가 바뀌며 창이 기본
    크기보다 커졌을 때만 최대 크기로 돌린다.  위치는 여전히 건드리지 않는다.
    """
    x, y, w, h = (int(v) for v in rect)
    scale = (float(dpi) / 96.0) if dpi else 1.0
    min_w = max(320, int(round(int(min_size[0]) * scale)))
    min_h = max(240, int(round(int(min_size[1]) * scale)))
    max_w = int(round(int(max_size[0]) * scale))
    max_h = int(round(int(max_size[1]) * scale))
    if work:
        left, top, area_w, area_h = work
        if area_w > 200 and area_h > 200:
            max_w = min(max_w, area_w)
            max_h = min(max_h, area_h)
    target_w = max(min_w, min(max_w, w))
    target_h = max(min_h, min(max_h, h))
    resize = abs(w - target_w) > tolerance or abs(h - target_h) > tolerance
    return {"resize": resize, "width": target_w, "height": target_h,
            "x": x, "y": y, "moved": False,
            "min": [min_w, min_h], "max": [max_w, max_h]}


def resize_rect(rect: tuple[int, int, int, int], edge: str, dx: float, dy: float, *,
                min_size: tuple[int, int] = (640, 480),
                max_size: tuple[int, int] = (0, 0)) -> tuple[int, int, int, int]:
    """창 사각형 + 가장자리 + 마우스 이동량 → 새 (x, y, w, h) (순수 함수 · v2.2.9).

    ``edge`` = ``n``/``s``/``e``/``w``/``nw``/``ne``/``sw``/``se``.  반대쪽 가장자리는
    제자리에 두고(왼쪽을 끌면 오른쪽 고정), 최소·최대 크기를 지킨다.
    """
    x, y, w, h = (int(v) for v in rect)
    left, top = float(x), float(y)
    right, bottom = float(x + w), float(y + h)
    key = str(edge or "").lower()
    if "w" in key:
        left += float(dx)
    if "e" in key:
        right += float(dx)
    if "n" in key:
        top += float(dy)
    if "s" in key:
        bottom += float(dy)
    min_w = max(200, int(min_size[0] or 0))
    min_h = max(150, int(min_size[1] or 0))
    max_w = int(max_size[0] or 0)
    max_h = int(max_size[1] or 0)

    def _fit(near: float, far: float, minimum: int, maximum: int, low: bool) -> tuple[float, float]:
        """한 축의 두 좌표를 최소·최대 크기에 맞춰 당긴다 (low = 왼쪽/위를 움직였나)."""
        span = far - near
        if span < minimum:
            if low:
                near = far - minimum
            else:
                far = near + minimum
        elif maximum and span > maximum:
            if low:
                near = far - maximum
            else:
                far = near + maximum
        return near, far

    left, right = _fit(left, right, min_w, max_w, "w" in key)
    top, bottom = _fit(top, bottom, min_h, max_h, "n" in key)
    return int(round(left)), int(round(top)), int(round(right - left)), int(round(bottom - top))


# ------------------------------------------------------------------ perf mode (전원 · 게임 모드)
def _run(cmd: list[str], timeout: float = 12.0) -> tuple[int, str]:
    """외부 명령 실행 (shell 없이 · 짧은 타임아웃 · 실패는 조용히)."""
    try:
        proc = subprocess.run(  # noqa: S603 - 인자 고정, shell 미사용
            cmd, capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        return int(proc.returncode), out.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, str(exc)


def read_power_plan() -> dict[str, Any] | None:
    """현재 활성 전원 옵션 {guid, name}."""
    if os.name != "nt":
        return None
    code, out = _run(["powercfg", "/getactivescheme"])
    if code != 0:
        return None
    for line in out.splitlines():
        match = _GUID_RE.search(line)
        if not match:
            continue
        name = ""
        paren = re.search(r"\(([^)]*)\)", line)
        if paren:
            name = paren.group(1).strip()
        if not name:
            name = line.split(match.group(0), 1)[-1].strip(" :\t") or "전원 옵션"
        return {"guid": match.group(0).lower(), "name": name}
    return None


def list_power_plans() -> list[dict[str, str]]:
    if os.name != "nt":
        return []
    code, out = _run(["powercfg", "/list"])
    if code != 0:
        return []
    plans: list[dict[str, str]] = []
    for line in out.splitlines():
        match = _GUID_RE.search(line)
        if not match:
            continue
        paren = re.search(r"\(([^)]*)\)", line)
        plans.append({"guid": match.group(0).lower(), "name": (paren.group(1).strip() if paren else "")})
    return plans


def read_game_mode() -> dict[str, Any]:
    """윈도우 '게임 모드' 레지스트리 값 (AutoGameModeEnabled)."""
    if os.name != "nt":
        return {"supported": False, "exists": False, "enabled": None}
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAMEBAR_KEY) as key:
            try:
                value, _ = winreg.QueryValueEx(key, GAME_MODE_VALUE)
                return {"supported": True, "exists": True, "enabled": bool(int(value))}
            except OSError:
                return {"supported": True, "exists": False, "enabled": None}
    except OSError:
        return {"supported": True, "exists": False, "enabled": None}


def write_game_mode(enabled: bool) -> dict[str, Any]:
    if os.name != "nt":
        return {"ok": False, "unsupported": True}
    import winreg

    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, GAMEBAR_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, GAME_MODE_VALUE, 0, winreg.REG_DWORD, 1 if enabled else 0)
        return {"ok": True, "enabled": bool(enabled)}
    except OSError as exc:
        return {"ok": False, "message": f"게임 모드 레지스트리를 쓰지 못했습니다 · {exc}"}


def restore_game_mode(backup: dict[str, Any] | None) -> dict[str, Any]:
    """적용 전 상태로 되돌린다 — 원래 값이 없었으면 키를 지운다."""
    if os.name != "nt":
        return {"ok": False, "unsupported": True}
    import winreg

    backup = backup or {}
    if not backup.get("exists"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAMEBAR_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, GAME_MODE_VALUE)
        except OSError:
            return {"ok": True, "restored": "absent"}   # 이미 없음 = 원래 상태
        return {"ok": True, "restored": "absent"}
    value = 1 if backup.get("enabled") else 0
    result = write_game_mode(bool(value))
    return {**result, "restored": "value"}


def perf_state() -> dict[str, Any]:
    """유틸 탭 표시용 — 현재 전원 옵션 + 게임 모드."""
    plan = read_power_plan()
    game = read_game_mode()
    return {
        "supported": os.name == "nt",
        "power": plan,
        "game_mode": game,
        "optimal": bool(plan and plan.get("guid") in (POWER_ULTIMATE, POWER_HIGH))
                   and bool(game.get("enabled")),
        "label": (plan or {}).get("name") or ("윈도우에서만 확인됩니다" if os.name != "nt" else "확인하지 못했습니다"),
    }


def apply_perf_mode() -> dict[str, Any]:
    """고성능/최고 성능 전원 옵션 + 게임 모드 원클릭 적용.

    적용 전 상태(전원 GUID·게임 모드 값)를 그대로 돌려주므로 호출한 쪽이 보관하면
    `restore_perf_mode` 로 원래대로 되돌릴 수 있다.
    """
    if os.name != "nt":
        return {"ok": False, "unsupported": True, "simulated": True,
                "message": "전원 옵션·게임 모드는 윈도우에서만 바뀝니다 (지금은 시뮬레이션)"}
    before = read_power_plan()
    game_before = read_game_mode()
    backup = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "power": before, "game_mode": game_before}

    applied_guid, applied_name, attempts = None, None, []
    plans = list_power_plans()
    guids = {p["guid"] for p in plans}
    if POWER_ULTIMATE in guids:
        code, out = _run(["powercfg", "/setactive", POWER_ULTIMATE])
        attempts.append(("ultimate", code))
        if code == 0:
            applied_guid, applied_name = POWER_ULTIMATE, "최고 성능"
    if applied_guid is None:
        # 최고 성능이 없으면 한 번 만들어 본다 (실패해도 무해)
        code, out = _run(["powercfg", "/duplicatescheme", POWER_ULTIMATE])
        attempts.append(("duplicate", code))
        match = _GUID_RE.search(out)
        if code == 0 and match:
            new_guid = match.group(0).lower()
            code2, _ = _run(["powercfg", "/setactive", new_guid])
            attempts.append(("setactive-new", code2))
            if code2 == 0:
                applied_guid, applied_name = new_guid, "최고 성능"
    if applied_guid is None:
        for target_guid, target_name in ((POWER_HIGH, "고성능"),):
            code, _ = _run(["powercfg", "/setactive", target_guid])
            attempts.append(("high", code))
            if code == 0:
                applied_guid, applied_name = target_guid, target_name
        if applied_guid is None:
            code, _ = _run(["powercfg", "/setactive", "SCHEME_MIN"])
            attempts.append(("scheme_min", code))
            if code == 0:
                applied_guid, applied_name = "SCHEME_MIN", "고성능"

    game = write_game_mode(True)
    power_after = read_power_plan()
    ok = applied_guid is not None or bool(game.get("ok"))
    if not ok:
        return {"ok": False, "backup": backup, "attempts": attempts,
                "message": "전원 옵션을 바꾸지 못했습니다 · powercfg 권한을 확인해 주세요"}
    parts = [f"전원 옵션 → {applied_name or (power_after or {}).get('name') or '고성능'}"]
    if game.get("ok"):
        parts.append("게임 모드 켜기")
    return {
        "ok": True,
        "backup": backup,
        "power_before": before,
        "power_now": power_after,
        "game_mode": game,
        "attempts": attempts,
        "message": "⚡ 적용 완료 · " + " · ".join(parts) + " (복구 지점 저장됨)",
    }


def restore_perf_mode(backup: dict[str, Any] | None) -> dict[str, Any]:
    """적용 전 전원 옵션·게임 모드로 되돌린다."""
    if os.name != "nt":
        return {"ok": False, "unsupported": True, "simulated": True,
                "message": "전원 옵션 복구는 윈도우에서만 동작합니다 (지금은 시뮬레이션)"}
    backup = backup or {}
    power = backup.get("power") or {}
    guid = str(power.get("guid") or "")
    steps, ok = [], False
    if guid and _GUID_RE.fullmatch(guid):
        code, _ = _run(["powercfg", "/setactive", guid])
        steps.append(("power", code))
        ok = code == 0
    game = restore_game_mode(backup.get("game_mode") or {})
    if game.get("ok"):
        ok = True
    now = read_power_plan()
    return {
        "ok": ok,
        "steps": steps,
        "power_now": now,
        "game_mode": read_game_mode(),
        "message": ("↩ 원래 전원 옵션·게임 모드로 되돌렸습니다" if ok
                    else "복구 지점이 없습니다 · 적용을 먼저 실행해 주세요"),
    }


class WindowGuard:
    """기본 크기 상한 · 최소 크기 하한 감시자 (v2.2.9 — 범위 유지).

    해상도·DPI 가 바뀔 때(서든 저해상도 → 바탕화면 복귀) 창이 커지는 문제를
    막기 위해 짧은 간격으로 창 사각형을 읽는다.  v2.2.9 부터는 **최대(기본 크기)와
    최소(640×480) 사이에서는 사용자가 고른 크기를 그대로 존중한다** — 세로 모니터에서
    창을 줄일 수 있게 하기 위해서다.  범위를 벗어 났을 때만 되돌리고, 최소화·최대화
    상태는 건드리지 않는다.
    """

    def __init__(self, title: str, width: int = WINDOW_WIDTH, height: int = WINDOW_HEIGHT,
                 interval: float = 0.3, min_size: tuple[int, int] = (640, 480)) -> None:
        self.title = title
        self.width = int(width)
        self.height = int(height)
        self.interval = float(interval)
        self.min_size = (int(min_size[0]), int(min_size[1]))
        self.fixes = 0
        self.moves = 0
        self.last: dict[str, Any] | None = None
        self._last_rect: tuple[int, int, int, int] | None = None
        self._pause_until = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # v2.2.12 — 같은 크기로 계속 되돌려야 하는 환경(DPI 반올림 등)에서 SetWindowPos 를
        #   0.3초마다 쌓지 않도록 횟수를 세고 간격을 늘린다.
        self._fix_sig: tuple[int, int] | None = None
        self._fix_repeat = 0

    # -- public
    def pause(self, seconds: float = 1.2) -> None:
        """드래그가 시작될 때 감시를 잠깐 멈춘다 (제목표시줄 mousedown → drag_window)."""
        self._pause_until = max(self._pause_until, time.monotonic() + max(0.0, float(seconds)))

    # -- public
    def start(self) -> bool:
        if os.name != "nt":
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._thread = threading.Thread(target=self._loop, name="sa-window-guard", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def fix_once(self) -> dict[str, Any] | None:
        """한 번 점검하고, 필요하면 크기를 되돌린다 (테스트·진단용)."""
        if os.name != "nt":
            return None
        try:
            import ctypes
            from ctypes import wintypes

            user32 = win_lib("user32")  # type: ignore[attr-defined]
            hwnd = user32.FindWindowW(None, self.title)
            if not hwnd:
                return None
            if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
                self.last = {"skipped": "minimized-or-maximized"}
                return self.last
            # v2.2.12 — 이미 '응답 없음' 인 창은 건드리지 않는다.  이 상태에서 크기 보정을
            #   계속 보내면 UI 스레드가 밀린 메시지에 묶여 복구되지 않는다(서든 실행 시 먹통).
            try:
                if user32.IsHungAppWindow(ctypes.c_void_p(hwnd)):
                    self.last = {"skipped": "not-responding"}
                    return self.last
            except Exception:  # noqa: BLE001 - 구형 헤더/미선언
                pass
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return None
            box = (int(rect.left), int(rect.top), int(rect.right - rect.left), int(rect.bottom - rect.top))
            dpi = 96
            try:
                dpi = int(user32.GetDpiForWindow(hwnd)) or 96
            except Exception:  # noqa: BLE001 - older Windows
                dpi = 96
            # 드래그 중(좌표가 방금 바뀐 순간)에는 크기 보정도 하지 않는다 —
            # SetWindowPos 가 이동 루프와 부딪히면 창이 커서를 놓친다.
            moving = self._last_rect is not None and (box[0], box[1]) != (self._last_rect[0], self._last_rect[1])
            self._last_rect = box
            if moving or time.monotonic() < self._pause_until:
                self.moves += 1
                self.last = {"skipped": "moving"}
                return self.last
            plan = window_size_plan(box, min_size=self.min_size,
                                    max_size=(self.width, self.height), dpi=dpi,
                                    work=work_area_of_point(box[0] + 40, box[1] + 20))
            self.last = plan
            if plan["resize"]:
                sig = (int(plan["width"]), int(plan["height"]))
                self._fix_repeat = self._fix_repeat + 1 if sig == self._fix_sig else 1
                self._fix_sig = sig
                # 같은 보정이 3번 넘게 반복되면 SetWindowPos 가 먹히지 않는 환경이다.
                #   그대로 두면 0.3초마다 창 크기를 바꾸려 들어 창이 굳는다 → 간격을 늘린다.
                if self._fix_repeat >= 3:
                    pause = min(30.0, 2.0 ** (self._fix_repeat - 2))
                    self._pause_until = max(self._pause_until, time.monotonic() + pause)
                # SWP_NOMOVE — 크기만 되돌리고 위치는 사용자가 둔 그대로 둔다.
                # v2.2.12 — SWP_ASYNCWINDOWPOS: UI 스레드에 동기 메시지를 보내지 않는다.
                SWP_NOZORDER = 0x0004
                SWP_NOACTIVATE = 0x0010
                SWP_NOMOVE = 0x0002
                user32.SetWindowPos(hwnd, 0, 0, 0,
                                    int(plan["width"]), int(plan["height"]),
                                    SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOMOVE | SWP_ASYNCWINDOWPOS)
                self.fixes += 1
                # 비동기로 적용되므로 다음 판독은 잠깐 뒤에 — 적용 전 사각형을 다시 읽어
                #   같은 보정을 연달아 보내는 일을 막는다.
                self._pause_until = max(self._pause_until, time.monotonic() + 0.7)
            else:
                self._fix_sig = None
                self._fix_repeat = 0
            return plan
        except Exception:  # noqa: BLE001 - 감시는 최선 노력
            return None

    # -- thread
    def _loop(self) -> None:
        while not self._stop.is_set():
            self.fix_once()
            self._stop.wait(self.interval)

