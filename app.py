import ctypes
import functools
import http.server
import json
import os
import socketserver
import sys
import threading
import urllib.request
from pathlib import Path

_BASE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
PORT_FILE = _BASE_DIR / ".running_port"


def _try_notify_existing_instance(open_settings: bool = False) -> bool:
    ctypes.windll.kernel32.CreateMutexW.restype = ctypes.c_void_p
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\FreeBudsPopup3D_Mutex_v1")
    already_exists = ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    if already_exists:
        if PORT_FILE.exists():
            try:
                port = int(PORT_FILE.read_text(encoding="utf-8").strip())
                path = "settings" if open_settings else "show"
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/__control__/{path}", timeout=1.5):
                    return True
            except Exception:
                pass
        return True
    _try_notify_existing_instance._mutex = mutex
    return False


if __name__ == "__main__" and _try_notify_existing_instance("--settings" in sys.argv):
    sys.exit(0)

# Import the UI stack only in the process hosting the popup.
import pystray
import webview
from PIL import Image, ImageDraw

from config_manager import APP_DIR, RESOURCE_DIR, ConfigManager
from device_monitor import DeviceMonitor
from user_media import UserMedia
from win32_window import (
    animate_popup,
    apply_popup_window_style,
    compute_popup_position,
    reposition_popup,
    round_popup,
    wake_popup_hidden,
)

WEB_DIR = (APP_DIR / "web") if (APP_DIR / "web").is_dir() else (RESOURCE_DIR / "web")


class QuietStaticHandler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".webm": "video/webm",
        ".webp": "image/webp",
        ".js": "application/javascript; charset=utf-8",
        ".mjs": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".html": "text/html; charset=utf-8",
        ".svg": "image/svg+xml",
        ".json": "application/json; charset=utf-8",
    }

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path.startswith("/__animation__/"):
            try:
                media = self.server.media.read(self.path) if self.headers.get("X-FreeBuds") == "1" else None
            except OSError:
                media = None
            if not media:
                self.send_error(404)
                return
            mime, data = media
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/__control__/show":
            cb = getattr(self.server, "on_remote_show", None)
            if cb:
                threading.Thread(target=cb, daemon=True).start()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"ok")
            return
        if self.path == "/__control__/settings":
            cb = getattr(self.server, "on_remote_settings", None)
            if cb:
                threading.Thread(target=cb, daemon=True).start()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"ok")
            return
        if self.path == "/__control__/device":
            cb = getattr(self.server, "on_remote_device", None)
            if cb:
                threading.Thread(target=cb, daemon=True).start()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"ok")
            return
        if self.path == "/__control__/timing":
            cb = getattr(self.server, "on_remote_timing", None)
            body = json.dumps(cb() if cb else {}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/__control__/snapshot":
            cb = getattr(self.server, "on_remote_snapshot", None)
            body = json.dumps(cb() if cb else {}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()


class ThreadingTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _get_hwnd(win) -> int:
    try:
        native = getattr(win, "native", None)
        if native is not None:
            handle = getattr(native, "Handle", None)
            if handle is not None:
                return int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)
    except Exception:
        pass
    try:
        title = getattr(win, "title", None)
        if title:
            return int(ctypes.windll.user32.FindWindowW(None, str(title)) or 0)
    except Exception:
        pass
    return 0


def _create_tray_icon_image() -> Image.Image:
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([4, 4, 60, 60], radius=18, fill=(0, 103, 236, 255))
    draw.rounded_rectangle([14, 18, 50, 48], radius=14, fill=(248, 250, 255, 255))
    draw.line([(16, 30), (48, 30)], fill=(0, 103, 236, 210), width=3)
    draw.ellipse([29, 36, 35, 42], fill=(24, 203, 124, 255))
    return img


class PopupJsApi:
    """Clean JS bridge facade so pywebview only exposes explicit API methods."""

    def __init__(self, app: "FreeBudsPopupApp"):
        self._app = app

    def get_initial_data(self) -> dict:
        return self._app.get_initial_data()

    def get_snapshot(self) -> dict:
        return self._app.monitor.get_snapshot()

    def save_animation(self, name: str, data: str) -> dict:
        try:
            self._app.media.replace(name, data)
        except (ValueError, OSError) as exc:
            return {"error": str(exc)}
        self._app.update_config({"popup": {"model_animation": "custom"}})
        return self._app.media.info()

    def clear_animation(self) -> bool:
        self._app.media.clear()
        mode = self._app.cfg_mgr.get()["popup"]["model_animation"]
        self._app.update_config({"popup": {"model_animation": "classic" if mode == "custom" else mode}})
        return True

    def update_config(self, partial: dict) -> dict:
        return self._app.update_config(partial)

    def apply_theme_preset(self, preset_id: str) -> dict:
        return self._app.apply_theme_preset(preset_id)

    def apply_hardware_preset(self, preset_id: str) -> dict:
        return self._app.apply_hardware_preset(preset_id)

    def set_anc_mode(self, mode: str) -> bool:
        return self._app.set_anc_mode(mode)

    def get_ble_radar(self) -> dict:
        return self._app.get_ble_radar()

    def list_paired_devices(self) -> list[dict]:
        return self._app.list_paired_devices()

    def select_device(self, name: str, address: str) -> dict:
        return self._app.select_device(name, address)

    def preview_popup(self) -> bool:
        return self._app.preview_popup()

    def hide_popup(self, sequence=None) -> bool:
        return self._app.hide_popup(sequence=sequence)

    def activate_popup(self, sequence=None) -> bool:
        return self._app.activate_popup(sequence=sequence)

    def open_settings(self, page: str = "motion") -> bool:
        return self._app.open_settings(page=page)

    def open_device(self) -> bool:
        return self._app.open_settings(page="device")

    def open_bluetooth_settings(self) -> bool:
        return self._app.open_bluetooth_settings()


class FreeBudsPopupApp:
    def __init__(self, show_on_start: bool = True):
        self.cfg_mgr = ConfigManager()
        self.show_on_start = show_on_start
        self._exiting = False
        self._popup_visible = False
        self._popup_loaded = threading.Event()
        self.media = UserMedia(APP_DIR)
        self._condition = threading.Condition()
        self._requested = None
        self._cancel_motion = threading.Event()
        self._config_lock = threading.RLock()
        self._sent_config = None
        self._region_size = None
        self._last_state = None
        self._visible_options = {}
        self._last_rect = (0, 0, 368, 334)
        self._sequence = 0

        self.popup_win = None
        self.settings_win = None
        self._settings_lock = threading.Lock()
        self._gui_started = threading.Event()
        self.tray_icon = None
        self.httpd = None
        self.port = 0

        self.monitor = DeviceMonitor(
            get_config=self.cfg_mgr.get,
            on_trigger=self._on_device_trigger,
            on_state_update=self._on_state_update,
            on_close=self._on_device_close,
            popup_active=self.is_popup_active,
        )

    def is_popup_active(self) -> bool:
        with self._condition:
            pending_show = bool(self._requested and self._requested[0])
            return self._popup_visible or pending_show

    # ---------- Static HTTP Server ----------
    def _start_http_server(self) -> int:
        handler = functools.partial(QuietStaticHandler, directory=str(WEB_DIR))
        self.httpd = ThreadingTCPServer(("127.0.0.1", 0), handler)
        self.httpd.media = self.media
        self.httpd.on_remote_show = lambda: self.show_popup(auto_close=True, reason="manual")
        self.httpd.on_remote_settings = lambda: self.open_settings(page="motion")
        self.httpd.on_remote_device = lambda: self.open_settings(page="device")
        self.httpd.on_remote_timing = self.monitor.get_timing_diagnostics
        self.httpd.on_remote_snapshot = self.monitor.get_snapshot
        self.port = self.httpd.server_address[1]
        try:
            PORT_FILE.write_text(str(self.port), encoding="utf-8")
        except Exception:
            pass
        t = threading.Thread(target=self.httpd.serve_forever, name="WebStaticServer", daemon=True)
        t.start()
        return self.port

    # ---------- JS Bridge API ----------
    def get_initial_data(self) -> dict:
        cfg = self.cfg_mgr.get()
        cfg["auto_start"] = self.cfg_mgr.is_auto_start_enabled()
        return {
            "config": cfg,
            "presets": self.cfg_mgr.get_presets(),
            "media": self.media.info(),
            "snapshot": self.monitor.get_snapshot(),
        }

    def update_config(self, partial: dict) -> dict:
        with self._config_lock:
            updated = self.cfg_mgr.update(partial or {})
            self._push_config_to_popup(updated)
            return updated

    def apply_theme_preset(self, preset_id: str) -> dict:
        with self._config_lock:
            updated = self.cfg_mgr.apply_theme_preset(preset_id)
            self._push_config_to_popup(updated)
            return updated

    def apply_hardware_preset(self, preset_id: str) -> dict:
        with self._config_lock:
            updated = self.cfg_mgr.apply_hardware_preset(preset_id)
            self._push_config_to_popup(updated)
            return updated

    def set_anc_mode(self, mode: str) -> bool:
        return self.monitor.set_anc_mode(mode)

    def get_ble_radar(self) -> dict:
        return self.monitor.get_ble_radar()

    def list_paired_devices(self) -> list[dict]:
        return self.monitor.list_paired_devices(refresh=True)

    def select_device(self, name: str, address: str) -> dict:
        updated = self.update_config({"device": {"name": name, "address": address}})
        self.monitor.select_device(name, address)
        return updated

    def preview_popup(self) -> bool:
        self.show_popup(reason="preview")
        return True

    def hide_popup(self, sequence=None) -> bool:
        with self._condition:
            if sequence is not None and int(sequence) != self._sequence:
                return False
        self._request(False, False, "hide")
        return True

    def activate_popup(self, sequence=None) -> bool:
        with self._condition:
            if sequence is not None and int(sequence) != self._sequence:
                return False
            active_seq = self._sequence
        action = self.cfg_mgr.get().get("popup", {}).get("click_action", "device")
        ok = self.open_bluetooth_settings() if action == "bluetooth" else self.open_settings(page="device")
        if ok:
            self.hide_popup(sequence=active_seq)
        return ok

    def open_settings(self, page: str = "motion") -> bool:
        if not self._gui_started.wait(timeout=10):
            return False
        tab = "device" if page == "device" else "motion"
        with self._settings_lock:
            if self.settings_win is None:
                url = f"http://127.0.0.1:{self.port}/settings.html" + ("#device" if tab == "device" else "")
                self.settings_win = webview.create_window(
                    title="FreeBuds · 耳机与弹窗",
                    url=url,
                    js_api=PopupJsApi(self),
                    width=858,
                    height=670,
                    min_size=(710, 540),
                    resizable=True,
                )
                self.settings_win.events.closing += self._on_settings_closing
            else:
                try:
                    self.settings_win.show()
                    self.settings_win.restore()
                    self.settings_win.evaluate_js(f"void window.openSettingsPage?.({json.dumps(tab)})")
                except Exception:
                    return False
        return True

    def _on_settings_closing(self):
        if self._exiting:
            return True
        self.settings_win.hide()
        return False

    def open_bluetooth_settings(self) -> bool:
        try:
            os.startfile("ms-settings:bluetooth")
            return True
        except Exception:
            return False

    # ---------- Popup Window Lifecycle ----------
    def _eval_popup(self, js_code: str) -> bool:
        if self.popup_win is None or not self._popup_loaded.is_set():
            return False
        try:
            self.popup_win.evaluate_js(js_code)
            return True
        except Exception:
            return False

    def _visual_config(self, cfg):
        return {key: cfg[key] for key in ("theme", "hardware", "popup")} | {"media": self.media.info()}

    def _push_config_to_popup(self, cfg: dict) -> None:
        visual = self._visual_config(cfg)
        if visual == self._sent_config:
            return
        delta = {k: v for k, v in visual.items() if (self._sent_config or {}).get(k) != v}
        payload = json.dumps(delta, ensure_ascii=False)
        if self._eval_popup(f"window.__FREEBUDS_APP__.onConfigUpdate({payload})"):
            self._sent_config = visual

    def _on_state_update(self, snapshot: dict) -> None:
        if self._popup_visible:
            state = {k: v for k, v in snapshot.items() if k != "updated_at"}
            if state != self._last_state:
                payload = json.dumps(state, ensure_ascii=False)
                if self._eval_popup(f"window.__FREEBUDS_APP__.onStateUpdate({payload})"):
                    self._last_state = state

    def _on_device_trigger(self, reason: str, snapshot: dict) -> None:
        self.show_popup(reason=reason)

    def _on_device_close(self, reason: str) -> None:
        self._request(False, False, reason)

    def _request(self, show, auto_close, reason):
        with self._condition:
            pending = self._requested
            if show and pending and pending[0] and pending[2] in ("preview", "manual"):
                reason = pending[2]
            if not show and pending and pending[0] and not self._popup_visible:
                # Cancel a queued show before it even rendered
                self._requested = None
                self._cancel_motion.set()
                self._condition.notify()
                return
            self._requested = (show, auto_close, reason)
            if show != self._popup_visible:
                self._cancel_motion.set()
            self._condition.notify()

    def show_popup(self, auto_close: bool = True, reason: str = "preview") -> None:
        self._request(True, auto_close, reason)

    def _popup_worker(self):
        self._popup_loaded.wait()
        while not self._exiting:
            with self._condition:
                self._condition.wait_for(lambda: self._requested is not None or self._exiting)
                if self._exiting:
                    return
                show, auto_close, reason = self._requested
                self._requested = None
                self._cancel_motion.clear()
            try:
                if show:
                    self._show_popup_impl(auto_close, reason)
                else:
                    self._hide_popup_impl()
            except Exception:
                import traceback
                traceback.print_exc()

    def _show_popup_impl(self, auto_close, reason):
        hwnd = _get_hwnd(self.popup_win)
        if not hwnd:
            return
        with self._config_lock:
            cfg = self.cfg_mgr.get()
            pop = cfg["popup"]
            visual = self._visual_config(cfg)
            delta = (
                {k: v for k, v in visual.items() if (self._sent_config or {}).get(k) != v}
                if visual != self._sent_config
                else None
            )
            rect = compute_popup_position(int(pop["width"]), int(pop["height"]), pop["position"], hwnd=hwnd)
            if self._region_size != rect[2:]:
                round_popup(hwnd, *rect[2:], rect[2] / max(1, int(pop["width"])))
                self._region_size = rect[2:]
            visible = self._popup_visible
            if not visible:
                # Wake WebView2 out of hidden-tab throttling at alpha=0 so onShow + video.play run instantaneously
                wake_popup_hidden(hwnd, rect)
            elif self._last_rect != rect:
                reposition_popup(hwnd, rect)
            self._last_rect = rect
            self._visible_options = pop
            snap = self.monitor.get_snapshot()
            if reason not in ("preview", "manual", "startup"):
                snap["trigger_reason"] = reason
            with self._condition:
                self._sequence += 1
                seq = self._sequence
            msg = {"snapshot": snap, "auto_close": auto_close, "sequence": seq}
            if delta:
                msg["config"] = delta
            payload = json.dumps(msg, ensure_ascii=False)
            replay = not visible or reason in ("preview", "manual")
            fn = "onShow" if replay else "onRefresh"
            self._last_state = None
            self._popup_visible = True
            if not self._eval_popup(f"window.__FREEBUDS_APP__.{fn}({payload})"):
                self._popup_visible = visible
                if not visible:
                    ctypes.windll.user32.ShowWindow(hwnd, 0)
                return
            if delta:
                self._sent_config = visual
        if replay:
            animate_popup(hwnd, rect, pop, True, self._cancel_motion)

    def _hide_popup_impl(self):
        if not self._popup_visible:
            return
        self._popup_visible = False
        hwnd = _get_hwnd(self.popup_win)
        animate_popup(hwnd, self._last_rect, self._visible_options, False, self._cancel_motion)
        self._eval_popup("window.__FREEBUDS_APP__.onHide()")

    # ---------- System Tray ----------
    def _toggle_triggers(self, icon, item) -> None:
        cur = self.cfg_mgr.get().get("triggers", {}).get("enabled", True)
        self.update_config({"triggers": {"enabled": not cur}})

    def _toggle_autostart(self, icon, item) -> None:
        cur = self.cfg_mgr.is_auto_start_enabled()
        with self._config_lock:
            self.cfg_mgr.set_auto_start(not cur)

    def _quit_app(self, icon=None, item=None) -> None:
        self._exiting = True
        with self._condition:
            self._cancel_motion.set()
            self._condition.notify()
        self.monitor.stop()
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
            except Exception:
                pass
        try:
            if PORT_FILE.exists():
                PORT_FILE.unlink()
        except Exception:
            pass
        for win in (self.popup_win, self.settings_win):
            if win is not None:
                try:
                    win.destroy()
                except Exception:
                    pass
        os._exit(0)

    def _start_tray(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem(
                "立即预览弹窗",
                lambda icon, item: self.preview_popup(),
                default=True,
            ),
            pystray.MenuItem(
                "耳机详情",
                lambda icon, item: self.open_settings(page="device"),
            ),
            pystray.MenuItem(
                "动效与外观设置",
                lambda icon, item: self.open_settings(page="motion"),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "开启自动开盖弹窗",
                self._toggle_triggers,
                checked=lambda item: self.cfg_mgr.get().get("triggers", {}).get("enabled", True),
            ),
            pystray.MenuItem(
                "Windows 蓝牙设置",
                lambda icon, item: self.open_bluetooth_settings(),
            ),
            pystray.MenuItem(
                "开机自动启动",
                self._toggle_autostart,
                checked=lambda item: self.cfg_mgr.is_auto_start_enabled(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self._quit_app),
        )
        self.tray_icon = pystray.Icon(
            "FreeBudsPopup3D",
            _create_tray_icon_image(),
            "FreeBuds 3D 耳机弹窗（多品牌支持）",
            menu,
        )
        self.tray_icon.run_detached()

    # ---------- Main Run ----------
    def run(self) -> None:
        port = self._start_http_server()
        base_url = f"http://127.0.0.1:{port}"
        cfg = self.cfg_mgr.get()
        pop = cfg.get("popup", {})
        w = int(pop.get("width", 368))
        h = int(pop.get("height", 334))

        js_api = PopupJsApi(self)

        self.popup_win = webview.create_window(
            title="FreeBuds 3D Popup",
            url=f"{base_url}/popup.html",
            js_api=js_api,
            width=w,
            height=h,
            x=-3000,
            y=-3000,
            frameless=True,
            on_top=True,
            resizable=False,
            easy_drag=False,
            shadow=True,
            focus=False,
        )

        def on_popup_loaded():
            hwnd = _get_hwnd(self.popup_win)
            if hwnd:
                apply_popup_window_style(hwnd)
                ctypes.windll.user32.ShowWindow(hwnd, 0)
            with self._config_lock:
                self._sent_config = None
                self._popup_loaded.set()
                self._push_config_to_popup(self.cfg_mgr.get())

        def on_popup_closing():
            if self._exiting:
                return True
            self.hide_popup()
            return False

        self.popup_win.events.loaded += on_popup_loaded
        self.popup_win.events.closing += on_popup_closing

        def on_webview_started():
            self._gui_started.set()
            threading.Thread(target=self._popup_worker, name="PopupMotion", daemon=True).start()
            if "--settings" in sys.argv:
                self.open_settings(page="motion")
            elif "--device" in sys.argv:
                self.open_settings(page="device")
            elif self.show_on_start:
                self.show_popup(reason="startup")
            self._start_tray()
            self.monitor.start()

        webview.start(func=on_webview_started, gui="edgechromium", debug=False)


if __name__ == "__main__":
    app = FreeBudsPopupApp(show_on_start="--silent" not in sys.argv)
    app.run()
