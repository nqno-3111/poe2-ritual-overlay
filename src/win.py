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


def game_rect(title):
    """(x, y, w, h) ของพื้นที่เกม และเกมอยู่หน้าสุดไหม"""
    hwnd = u32.FindWindowW(None, title)
    if not hwnd:
        return None, False
    r, pt = wintypes.RECT(), wintypes.POINT(0, 0)
    u32.GetClientRect(hwnd, ctypes.byref(r))
    u32.ClientToScreen(hwnd, ctypes.byref(pt))
    if r.right < 300 or r.bottom < 300:
        return None, False
    return (pt.x, pt.y, r.right, r.bottom), u32.GetForegroundWindow() == hwnd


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
