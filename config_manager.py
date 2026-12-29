import copy
import json
import sys
import winreg
from pathlib import Path

IS_FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR)) if IS_FROZEN else APP_DIR
CONFIG_PATH = APP_DIR / "config.json"

THEME_PRESETS = {
    "harmony_light": {
        "name": "雾白",
        "desc": "浅灰白底与深色文字",
        "card_bg_start": "#F2F3F5",
        "card_bg_end": "#F7F8F9",
        "card_opacity": 0.96,
        "text_primary": "#17181A",
        "text_secondary": "#606977",
        "accent_color": "#0067EC",
        "accent_secondary": "#54B8FF",
        "border_color": "rgba(10, 89, 247, 0.14)",
        "surface_color": "rgba(15, 23, 42, 0.055)",
        "glow_color": "#72B8FF",
        "glow_intensity": 0.0,
        "is_dark": False,
        "bg_image": "",
        "bg_image_opacity": 0.28,
        "show_particles": False,
    },
    "matebook_dark": {
        "name": "曜石暗夜黑",
        "desc": "深邃暗夜玻璃 · MateBook 旗舰风",
        "card_bg_start": "#141822",
        "card_bg_end": "#0C0F16",
        "card_opacity": 0.96,
        "text_primary": "#F4F7FF",
        "text_secondary": "#95A0B8",
        "accent_color": "#3894FF",
        "accent_secondary": "#2DD4BF",
        "border_color": "rgba(255, 255, 255, 0.12)",
        "surface_color": "rgba(255, 255, 255, 0.07)",
        "glow_color": "#3894FF",
        "glow_intensity": 0.65,
        "is_dark": True,
        "bg_image": "",
        "bg_image_opacity": 0.32,
        "show_particles": True,
    },
    "harmony_starlight": {
        "name": "鸿蒙星河",
        "desc": "深空靛蓝星辉 · 灵动光晕",
        "card_bg_start": "#111A3A",
        "card_bg_end": "#1D1438",
        "card_opacity": 0.96,
        "text_primary": "#F2F6FF",
        "text_secondary": "#A5B4DA",
        "accent_color": "#5CA8FF",
        "accent_secondary": "#A78BFA",
        "border_color": "rgba(130, 177, 255, 0.22)",
        "surface_color": "rgba(255, 255, 255, 0.08)",
        "glow_color": "#6C8CFF",
        "glow_intensity": 0.8,
        "is_dark": True,
        "bg_image": "",
        "bg_image_opacity": 0.32,
        "show_particles": True,
    },
    "sakura_blossom": {
        "name": "樱花流光",
        "desc": "温润柔粉珠光 · 轻盈浪漫",
        "card_bg_start": "#FFF5F8",
        "card_bg_end": "#FDE7F0",
        "card_opacity": 0.96,
        "text_primary": "#2D1822",
        "text_secondary": "#855A6C",
        "accent_color": "#EC4899",
        "accent_secondary": "#FB7185",
        "border_color": "rgba(236, 72, 153, 0.18)",
        "surface_color": "rgba(236, 72, 153, 0.07)",
        "glow_color": "#F472B6",
        "glow_intensity": 0.55,
        "is_dark": False,
        "bg_image": "",
        "bg_image_opacity": 0.28,
        "show_particles": True,
    },
    "cyber_neon": {
        "name": "赛博霓虹",
        "desc": "暗影碳纤 · 青紫霓虹光效",
        "card_bg_start": "#0A0C14",
        "card_bg_end": "#140B24",
        "card_opacity": 0.96,
        "text_primary": "#ECFEFF",
        "text_secondary": "#8BB4C4",
        "accent_color": "#00F0FF",
        "accent_secondary": "#D946EF",
        "border_color": "rgba(0, 240, 255, 0.30)",
        "surface_color": "rgba(0, 240, 255, 0.08)",
        "glow_color": "#00F0FF",
        "glow_intensity": 0.95,
        "is_dark": True,
        "bg_image": "",
        "bg_image_opacity": 0.35,
        "show_particles": True,
    },
    "emerald_silk": {
        "name": "极简翡翠",
        "desc": "浅玉温润底色 · 雅致翠绿点缀",
        "card_bg_start": "#F2FBF7",
        "card_bg_end": "#E2F4EC",
        "card_opacity": 0.96,
        "text_primary": "#11261E",
        "text_secondary": "#4E7062",
        "accent_color": "#059669",
        "accent_secondary": "#34D399",
        "border_color": "rgba(5, 150, 105, 0.18)",
        "surface_color": "rgba(5, 150, 105, 0.07)",
        "glow_color": "#10B981",
        "glow_intensity": 0.45,
        "is_dark": False,
        "bg_image": "",
        "bg_image_opacity": 0.28,
        "show_particles": True,
    },
}

HARDWARE_PRESETS = {
    "ceramic_white": {
        "name": "陶瓷白",
        "case_color": "#F5F7FA",
        "bud_color": "#FAFBFD",
        "accent_metal": "#D6DCE5",
        "finish": "glossy",
    },
    "obsidian_black": {
        "name": "曜石黑",
        "case_color": "#1E222A",
        "bud_color": "#252A34",
        "accent_metal": "#5D6675",
        "finish": "matte",
    },
    "frost_silver": {
        "name": "冰霜银",
        "case_color": "#CFD6E0",
        "bud_color": "#DCE2EB",
        "accent_metal": "#FFFFFF",
        "finish": "metallic",
    },
    "sakura_pink": {
        "name": "樱花粉",
        "case_color": "#F7D3DE",
        "bud_color": "#FCE0E9",
        "accent_metal": "#F3B0C5",
        "finish": "glossy",
    },
    "sky_blue": {
        "name": "晴空蓝",
        "case_color": "#BBD8F7",
        "bud_color": "#CFE5FC",
        "accent_metal": "#8FB9EA",
        "finish": "glossy",
    },
    "nebula_purple": {
        "name": "流光紫",
        "case_color": "#C7B8EA",
        "bud_color": "#D7CCF2",
        "accent_metal": "#A592D6",
        "finish": "metallic",
    },
}

DEFAULT_CONFIG = {
    "theme_preset": "harmony_light",
    "theme": copy.deepcopy(THEME_PRESETS["harmony_light"]),
    "hardware_preset": "ceramic_white",
    "hardware": copy.deepcopy(HARDWARE_PRESETS["ceramic_white"]),
    "popup": {
        "position": "bottom_center",
        "duration_sec": 7,
        "window_animation": "spring",
        "window_speed": 1.2,
        "model_animation": "classic",
        "auto_rotate": False,
        "animation_speed": 1.0,
        "custom_device_name": "",
        "width": 368,
        "height": 334,
        "click_action": "device",
        "info_delay_ms": 1600,
        "media_focus": 50,
    },
    "device": {
        "name": "HUAWEI FreeBuds 7i",
        "address": "",
        "spp_port": 1,
    },
    "triggers": {
        "enabled": True,
        "auto_switch_devices": True,
        "trigger_on_connect": True,
        "trigger_on_case_wake": True,
        "trigger_on_charging_change": False,
        "ble_enabled": True,
        "ble_rssi_threshold": -68,
        "ble_cooldown_sec": 10,
        "ble_bound_signature": "",
        "ble_bound_address": "",
        "ble_only_when_bound": False,
    },
    "auto_start": True,
}


def _deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


class ConfigManager:
    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self.config = self.load()

    def load(self) -> dict:
        if self.path.exists():
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                return _deep_merge(DEFAULT_CONFIG, raw)
            except Exception:
                pass
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        self.save(cfg)
        return cfg

    def save(self, cfg: dict | None = None) -> dict:
        if cfg is not None:
            self.config = _deep_merge(DEFAULT_CONFIG, cfg)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        with temporary.open("w", encoding="utf-8") as f:
            json.dump(self.config, f, ensure_ascii=False, indent=2)
        temporary.replace(self.path)
        return self.config

    def get(self) -> dict:
        return copy.deepcopy(self.config)

    def update(self, partial: dict) -> dict:
        self.config = _deep_merge(self.config, partial)
        self.save()
        if "auto_start" in partial:
            self.set_auto_start(bool(partial["auto_start"]))
        return self.get()

    def apply_theme_preset(self, preset_id: str) -> dict:
        if preset_id in THEME_PRESETS:
            self.config["theme_preset"] = preset_id
            self.config["theme"] = copy.deepcopy(THEME_PRESETS[preset_id])
            self.save()
        return self.get()

    def apply_hardware_preset(self, preset_id: str) -> dict:
        if preset_id in HARDWARE_PRESETS:
            self.config["hardware_preset"] = preset_id
            self.config["hardware"] = copy.deepcopy(HARDWARE_PRESETS[preset_id])
            self.save()
        return self.get()

    def get_presets(self) -> dict:
        return {
            "themes": copy.deepcopy(THEME_PRESETS),
            "hardware": copy.deepcopy(HARDWARE_PRESETS),
        }

    def _startup_command(self) -> tuple[str, str]:
        if IS_FROZEN:
            exe = str(Path(sys.executable).resolve())
            return f'"{exe}" --silent', exe
        vbs = str(APP_DIR / "start_popup.vbs")
        return f'wscript.exe "{vbs}" --silent', vbs

    def set_auto_start(self, enable: bool) -> bool:
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        cmd, _ = self._startup_command()
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                if enable:
                    winreg.SetValueEx(key, "FreeBudsPopup3D", 0, winreg.REG_SZ, cmd)
                else:
                    try:
                        winreg.DeleteValue(key, "FreeBudsPopup3D")
                    except FileNotFoundError:
                        pass
            self.config["auto_start"] = enable
            self.save()
            return True
        except Exception:
            return False

    def is_auto_start_enabled(self) -> bool:
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        _, needle = self._startup_command()
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
                cmd, _ = winreg.QueryValueEx(key, "FreeBudsPopup3D")
                return needle.casefold() in str(cmd).casefold()
        except Exception:
            return False
