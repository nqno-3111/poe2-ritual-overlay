"""ส่วนที่คุยกับ Windows: หาหน้าต่างเกม อ่านสถานะปุ่ม จับภาพหนึ่งครั้ง ไม่มีการส่งปุ่มหรือคลิกเข้าเกม"""
import ctypes
import sys
from ctypes import wintypes

KEYS = {f"F{i}": 0x6F + i for i in range(1, 13)}
KEYS.update({"เมาส์ข้าง 1 (Mouse4)": 0x05, "เมาส์ข้าง 2 (Mouse5)": 0x06, "เมาส์กลาง": 0x04,
             "Insert": 0x2D, "Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22, "` (ตัวหนอน)": 0xC0})
WINDOWS = sys.platform == "win32"
if WINDOWS:
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.FindWindowW.restype = wintypes.HWND
    u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    u32.GetForegroundWindow.restype = wintypes.HWND
    u32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    u32.GetAsyncKeyState.restype = ctypes.c_short
    u32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    u32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    u32.EnumWindows.argtypes = [ENUM, wintypes.LPARAM]
    u32.IsWindowVisible.argtypes = [wintypes.HWND]
    for _f in (u32.GetClassNameW, u32.GetWindowTextW):
        _f.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]


def _name(hwnd, fn):
    buf = ctypes.create_unicode_buffer(256)
    fn(hwnd, buf, 256)
    return buf.value


def _is_game(hwnd, title):
    """ดูจากชนิดหน้าต่างของตัวเกม ไม่ใช่แค่ชื่อ เพราะโฟลเดอร์หรือแท็บเว็บก็ชื่อ Path of Exile 2 ได้"""
    kind = _name(hwnd, u32.GetClassNameW)
    if kind == "POEWindowClass":
        return "2" in _name(hwnd, u32.GetWindowTextW)
    other = ("CabinetWClass", "ExploreWClass", "ApplicationFrameWindow", "Chrome_WidgetWin_1", "MozillaWindowClass")
    return kind not in other and _name(hwnd, u32.GetWindowTextW).strip() == title


def find_game(title):
    """(hwnd, อยู่หน้าสุดไหม) ดูหน้าต่างที่ใช้อยู่ก่อน แล้วค่อยหาทั้งเครื่อง"""
    hwnd = u32.GetForegroundWindow()
    if hwnd and _is_game(hwnd, title):
        return hwnd, True
    found = []

    def each(h, _):
        if u32.IsWindowVisible(h) and _is_game(h, title):
            found.append(h)
            return False
        return True
    u32.EnumWindows(ENUM(each), 0)
    return (found[0] if found else None), False


def game_rect(title):
    """(x, y, w, h) ของพื้นที่เกม และเกมอยู่หน้าสุดไหม"""
    hwnd, front = find_game(title)
    if not hwnd:
        return None, False
    r, pt = wintypes.RECT(), wintypes.POINT(0, 0)
    u32.GetClientRect(hwnd, ctypes.byref(r))
    u32.ClientToScreen(hwnd, ctypes.byref(pt))
    if r.right < 300 or r.bottom < 300:
        return None, False
    return (pt.x, pt.y, r.right, r.bottom), front


def in_front(title):
    hwnd = u32.GetForegroundWindow()
    return bool(hwnd and _is_game(hwnd, title))


def game_is_admin(title):
    """เกมเปิดแบบ Run as administrator แต่โปรแกรมนี้ไม่ได้เปิดแบบนั้น = Windows ไม่ยอมให้เห็นปุ่มที่กดในเกม"""
    try:
        if ctypes.windll.shell32.IsUserAnAdmin():
            return False
        hwnd, _ = find_game(title)
        if not hwnd:
            return False
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        k32, adv = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("advapi32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        proc = k32.OpenProcess(0x1000, False, pid.value)         # ขอแค่ดูข้อมูลทั่วไปของโปรเซส
        if not proc:
            return ctypes.get_last_error() == 5
        token = wintypes.HANDLE()
        ok = adv.OpenProcessToken(proc, 0x0008, ctypes.byref(token))
        denied = not ok and ctypes.get_last_error() == 5
        if ok:
            k32.CloseHandle(token)
        k32.CloseHandle(proc)
        return denied
    except Exception:
        return False


def left_button():
    """ปุ่มซ้ายจริง รองรับคนที่สลับปุ่มเมาส์"""
    return 0x02 if u32.GetSystemMetrics(23) else 0x01


def old_copy():
    """มีหน้าต่างของโปรแกรมนี้เวอร์ชันก่อน 3.5 เปิดอยู่ไหม"""
    names = [""] + [f" {v}" for v in ("2.0", "2.1", "3.0", "3.1", "3.2", "3.3", "3.4")]
    return WINDOWS and any(u32.FindWindowW(None, "PoE2 Ritual Overlay" + n) for n in names)


def key_down(vk):
    """กดอยู่ หรือเพิ่งกดแล้วปล่อยไปตั้งแต่ถามครั้งก่อน (กันพลาดคลิกเร็วๆ ตอนเครื่องหน่วง)"""
    return bool(u32.GetAsyncKeyState(vk) & 0x8001)


def cursor():
    pt = wintypes.POINT()
    u32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def hide_from_capture(hwnd):
    """ให้การจับภาพมองไม่เห็น overlay เอง (Windows 10 2004 ขึ้นไป)"""
    return bool(u32.SetWindowDisplayAffinity(int(hwnd), 0x11))


def grab(rect):
    import mss
    import numpy as np
    x, y, w, h = rect
    make = getattr(mss, "MSS", None) or mss.mss
    with make() as s:
        im = s.grab({"left": x, "top": y, "width": w, "height": h})
        return np.frombuffer(im.bgra, np.uint8).reshape(im.height, im.width, 4)[..., :3].copy()


# ---------- เสียง ----------
def stop_sound():
    if WINDOWS:
        import winsound
        winsound.PlaySound(None, 0)
        ctypes.windll.winmm.mciSendStringW("close ritual_snd", None, 0, None)


def play_wav(path):
    if WINDOWS:
        import winsound
        stop_sound()
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


def play_mci(path, volume):
    """เล่น mp3 ด้วยตัวเล่นที่มากับ Windows คืนความยาวเป็นมิลลิวินาที"""
    if not WINDOWS:
        return 0
    stop_sound()
    send = ctypes.windll.winmm.mciSendStringW
    if send(f'open "{path}" type mpegvideo alias ritual_snd', None, 0, None):
        raise OSError("Windows เปิดไฟล์นี้ไม่ได้")
    send(f"setaudio ritual_snd volume to {int(volume * 10)}", None, 0, None)
    buf = ctypes.create_unicode_buffer(64)
    send("status ritual_snd length", buf, 64, None)
    if send("play ritual_snd", None, 0, None):
        raise OSError("Windows เล่นไฟล์นี้ไม่ได้")
    return int(buf.value) if buf.value.isdigit() else 1500
