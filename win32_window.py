import ctypes
import time
from ctypes import wintypes

from motion import motion_frame, motion_settings

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
dwmapi = ctypes.windll.dwmapi
winmm = ctypes.windll.winmm

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_TOPMOST = 0x00000008
WS_EX_LAYERED = 0x00080000

LWA_ALPHA = 0x00000002

HWND_TOPMOST = ctypes.c_void_p(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
SW_SHOWNA = 8

SPI_GETWORKAREA = 0x0030

DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
DWMWA_BORDER_COLOR = 34
DWMWA_COLOR_NONE = 0xFFFFFFFE


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long

user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long

user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL

user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL

user32.SetLayeredWindowAttributes.argtypes = [
    wintypes.HWND,
    wintypes.COLORREF,
    ctypes.c_ubyte,
    wintypes.DWORD,
]
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL

user32.SystemParametersInfoW.argtypes = [
    wintypes.UINT,
    wintypes.UINT,
    ctypes.c_void_p,
    wintypes.UINT,
]
user32.SystemParametersInfoW.restype = wintypes.BOOL

user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND

user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = wintypes.BOOL

user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
user32.SetWindowRgn.restype = ctypes.c_int

gdi32.CreateRoundRectRgn.argtypes = [
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
]
gdi32.CreateRoundRectRgn.restype = wintypes.HANDLE

gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
gdi32.DeleteObject.restype = wintypes.BOOL

if hasattr(user32, "GetDpiForWindow"):
    user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    user32.GetDpiForWindow.restype = wintypes.UINT

dwmapi.DwmSetWindowAttribute.argtypes = [
    wintypes.HWND,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
]
dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long


def get_dpi_scale(hwnd: int = 0) -> float:
    try:
        if hwnd and hasattr(user32, "GetDpiForWindow"):
            dpi = user32.GetDpiForWindow(hwnd)
            if dpi > 0:
                return dpi / 96.0
        hdc = user32.GetDC(0)
        dpi = gdi32.GetDeviceCaps(hdc, 88)
        user32.ReleaseDC(0, hdc)
        return dpi / 96.0 if dpi > 0 else 1.0
    except Exception:
        return 1.0


def get_work_area() -> tuple[int, int, int, int]:
    rect = RECT()
    user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0)
    return rect.left, rect.top, rect.right, rect.bottom


def apply_popup_window_style(hwnd: int) -> None:
    if not hwnd:
        return
    try:
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex_style = (ex_style | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_LAYERED) & ~WS_EX_APPWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)

        corner_pref = ctypes.c_int(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(corner_pref),
            ctypes.sizeof(corner_pref),
        )

        border_none = ctypes.c_uint(DWMWA_COLOR_NONE)
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            DWMWA_BORDER_COLOR,
            ctypes.byref(border_none),
            ctypes.sizeof(border_none),
        )

        user32.SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
    except Exception:
        pass


def round_popup(hwnd: int, width: int, height: int, scale: float = 1.0) -> None:
    """Apply crisp 30px logical rounded region matching CSS border-radius: 30px."""
    if not hwnd or width <= 0 or height <= 0:
        return
    try:
        diameter = max(12, int(round(60 * max(0.5, scale))))
        rgn = gdi32.CreateRoundRectRgn(0, 0, width + 1, height + 1, diameter, diameter)
        if rgn:
            if not user32.SetWindowRgn(hwnd, rgn, True):
                gdi32.DeleteObject(rgn)
    except Exception:
        pass


def compute_popup_position(
    width_logical: int,
    height_logical: int,
    position: str = "bottom_center",
    hwnd: int = 0,
    margin_logical: int = 20,
) -> tuple[int, int, int, int]:
    scale = get_dpi_scale(hwnd)
    phys_w = int(round(width_logical * scale))
    phys_h = int(round(height_logical * scale))
    margin = int(round(margin_logical * scale))

    left, top, right, bottom = get_work_area()
    area_w = right - left

    if position == "bottom_center":
        x = left + (area_w - phys_w) // 2
        y = bottom - phys_h - margin
    elif position == "top_center":
        x = left + (area_w - phys_w) // 2
        y = top + margin
    elif position == "bottom_left":
        x = left + margin
        y = bottom - phys_h - margin
    else:
        x = right - phys_w - margin
        y = bottom - phys_h - margin

    return x, y, phys_w, phys_h


def set_window_alpha(hwnd: int, alpha: int) -> None:
    if not hwnd:
        return
    a = max(0, min(255, int(alpha)))
    try:
        user32.SetLayeredWindowAttributes(hwnd, 0, a, LWA_ALPHA)
    except Exception:
        pass


def wake_popup_hidden(hwnd: int, rect: tuple[int, int, int, int]) -> None:
    """Show the layered popup at alpha=0 so WebView2 leaves hidden-tab throttling before JS executes."""
    if not hwnd:
        return
    x, y, phys_w, phys_h = rect
    set_window_alpha(hwnd, 0)
    user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, phys_w, phys_h, SWP_NOACTIVATE | SWP_SHOWWINDOW)
    user32.ShowWindow(hwnd, SW_SHOWNA)


def reposition_popup(hwnd: int, rect: tuple[int, int, int, int]) -> None:
    if not hwnd:
        return
    x, y, phys_w, phys_h = rect
    user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, phys_w, phys_h, SWP_NOACTIVATE)


def animate_popup(
    hwnd: int,
    rect: tuple[int, int, int, int],
    popup: dict,
    entering: bool,
    cancel=None,
) -> None:
    if not hwnd:
        return
    target_x, target_y, phys_w, phys_h = rect
    position = (popup or {}).get("position", "bottom_center")
    style, duration = motion_settings(popup, entering)
    scale = get_dpi_scale(hwnd)

    if style == "instant" or duration <= 0:
        if entering:
            set_window_alpha(hwnd, 255)
            user32.SetWindowPos(
                hwnd, HWND_TOPMOST, target_x, target_y, phys_w, phys_h, SWP_NOACTIVATE | SWP_SHOWWINDOW
            )
        else:
            user32.ShowWindow(hwnd, SW_HIDE)
            set_window_alpha(hwnd, 255)
        return

    if entering:
        dx0, dy0, a0 = motion_frame(style, position, True, 0.0)
        set_window_alpha(hwnd, a0)
        user32.SetWindowPos(
            hwnd,
            HWND_TOPMOST,
            target_x + int(round(dx0 * scale)),
            target_y + int(round(dy0 * scale)),
            phys_w,
            phys_h,
            SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )
        user32.ShowWindow(hwnd, SW_SHOWNA)

    t0 = time.perf_counter()
    step_s = 1.0 / 60.0
    hi_res = False
    try:
        hi_res = winmm.timeBeginPeriod(1) == 0
    except Exception:
        pass
    try:
        while True:
            if cancel is not None and cancel.is_set():
                return
            elapsed = time.perf_counter() - t0
            p = min(1.0, elapsed / duration)
            dx, dy, alpha = motion_frame(style, position, entering, p)
            user32.SetWindowPos(
                hwnd,
                HWND_TOPMOST,
                target_x + int(round(dx * scale)),
                target_y + int(round(dy * scale)),
                phys_w,
                phys_h,
                SWP_NOACTIVATE,
            )
            set_window_alpha(hwnd, alpha)
            if p >= 1.0:
                break
            if cancel is not None:
                if cancel.wait(step_s):
                    return
            else:
                time.sleep(step_s)
    finally:
        if hi_res:
            try:
                winmm.timeEndPeriod(1)
            except Exception:
                pass

    if entering:
        user32.SetWindowPos(hwnd, HWND_TOPMOST, target_x, target_y, phys_w, phys_h, SWP_NOACTIVATE)
        set_window_alpha(hwnd, 255)
    else:
        user32.ShowWindow(hwnd, SW_HIDE)
        set_window_alpha(hwnd, 255)
