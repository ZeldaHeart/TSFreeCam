"""抓取游戏窗口画面存成 BMP（无需 PIL）。用法: python shot.py out.bmp"""
import ctypes, struct, sys, os
from ctypes import wintypes as w

u32 = ctypes.WinDLL('user32', use_last_error=True)
g32 = ctypes.WinDLL('gdi32', use_last_error=True)
k32 = ctypes.WinDLL('kernel32', use_last_error=True)

u32.EnumWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
u32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
u32.IsWindowVisible.argtypes = [w.HWND]
u32.GetClientRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
u32.ClientToScreen.argtypes = [w.HWND, ctypes.POINTER(w.POINT)]
u32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
u32.GetDC.restype = w.HDC
u32.GetDC.argtypes = [w.HWND]
u32.ReleaseDC.argtypes = [w.HWND, w.HDC]
u32.PrintWindow.argtypes = [w.HWND, w.HDC, w.UINT]

g32.CreateCompatibleDC.restype = w.HDC
g32.CreateCompatibleDC.argtypes = [w.HDC]
g32.CreateCompatibleBitmap.restype = w.HBITMAP
g32.CreateCompatibleBitmap.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int]
g32.SelectObject.restype = w.HGDIOBJ
g32.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
g32.BitBlt.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                       w.HDC, ctypes.c_int, ctypes.c_int, w.DWORD]
g32.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p,
                          ctypes.c_void_p, w.UINT]
g32.DeleteObject.argtypes = [w.HGDIOBJ]
g32.DeleteDC.argtypes = [w.HDC]


def find_window(pid):
    found = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def cb(hwnd, lparam):
        p = w.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and u32.IsWindowVisible(hwnd):
            rc = w.RECT()
            if u32.GetClientRect(hwnd, ctypes.byref(rc)):
                area = (rc.right - rc.left) * (rc.bottom - rc.top)
                if area > 100000:
                    found.append((area, hwnd, rc.right - rc.left, rc.bottom - rc.top))
        return True

    u32.EnumWindows(cb, 0)
    found.sort(reverse=True)
    return found[0] if found else None


def grab(hwnd, ww, hh, use_printwindow=False):
    hdc = u32.GetDC(hwnd)
    mdc = g32.CreateCompatibleDC(hdc)
    bmp = g32.CreateCompatibleBitmap(hdc, ww, hh)
    g32.SelectObject(mdc, bmp)
    if use_printwindow:
        u32.PrintWindow(hwnd, mdc, 2)          # PW_RENDERFULLCONTENT
    else:
        g32.BitBlt(mdc, 0, 0, ww, hh, hdc, 0, 0, 0x00CC0020)

    class BIH(ctypes.Structure):
        _fields_ = [("biSize", w.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                    ("biPlanes", w.WORD), ("biBitCount", w.WORD), ("biCompression", w.DWORD),
                    ("biSizeImage", w.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", w.DWORD),
                    ("biClrImportant", w.DWORD)]
    bih = BIH()
    bih.biSize = ctypes.sizeof(BIH)
    bih.biWidth = ww
    bih.biHeight = -hh                      # 负数 = 自上而下
    bih.biPlanes = 1
    bih.biBitCount = 32
    bih.biCompression = 0
    buf = ctypes.create_string_buffer(ww * hh * 4)
    g32.GetDIBits(mdc, bmp, 0, hh, buf, ctypes.byref(bih), 0)

    g32.DeleteObject(bmp)
    g32.DeleteDC(mdc)
    u32.ReleaseDC(hwnd, hdc)
    return buf.raw


def save_bmp(path, ww, hh, data):
    hdr = struct.pack('<2sIHHI', b'BM', 14 + 40 + len(data), 0, 0, 14 + 40)
    bih = struct.pack('<IiiHHIIiiII', 40, ww, -hh, 1, 32, 0, len(data), 2835, 2835, 0, 0)
    open(path, 'wb').write(hdr + bih + data)


def main():
    pid = None
    for name in ('digimon story time stranger.exe',):
        import freecam
        pid = freecam.find_proc(name)
    if not pid:
        raise SystemExit('game not running')
    win = find_window(pid)
    if not win:
        raise SystemExit('window not found')
    area, hwnd, ww, hh = win
    out = sys.argv[1] if len(sys.argv) > 1 else 'shot.bmp'
    data = grab(hwnd, ww, hh)
    # 判断是否全黑
    nonzero = sum(1 for i in range(0, len(data), 4000) if data[i])
    if nonzero < 5:
        data = grab(hwnd, ww, hh, use_printwindow=True)
        nonzero = sum(1 for i in range(0, len(data), 4000) if data[i])
    save_bmp(out, ww, hh, data)
    print('%s %dx%d  sampled-nonzero=%d' % (out, ww, hh, nonzero))


if __name__ == '__main__':
    main()
