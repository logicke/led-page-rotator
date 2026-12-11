import ctypes
from ctypes import wintypes
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import font, messagebox, ttk
import webbrowser
import winreg

import pyautogui
import pygetwindow as gw


def get_app_dir() -> str:
    """获取程序所在目录（兼容脚本运行与打包后的 EXE 运行）"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def get_startup_target() -> str:
    """获取开机自启目标路径（打包后指向 EXE，脚本运行指向 .py）"""
    if getattr(sys, "frozen", False):
        return os.path.abspath(sys.executable)
    return os.path.abspath(__file__)


BASE_DIR = get_app_dir()
os.makedirs(BASE_DIR, exist_ok=True)

CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
LOG_FILE = os.path.join(BASE_DIR, "led_rotator.log")

DEFAULT_CONFIG = {
    "window_title": "十堰市中心血站LED全屏轮换器",
    "page_title": "十堰市中心血站LED全屏轮换器",
    "urls_label": "网页URL（每行一个）:",
    "icon_file": "icon.ico",
    "urls": [],
    "interval": 5,
    "open_mode": "new",
    "fullscreen": True,
    "auto_start_on_open": False,
    "hotkey_enabled": True,
    "pause_hotkey": "space",
    "quit_hotkey": "ctrl+q",
    "startup_enabled": False,
    "startup_delay_enabled": False,
    "startup_delay": 30,
}


def resolve_icon_path(icon_cfg: str) -> str | None:
    """解析图标路径：优先使用配置指定路径/同目录文件，若不存在则自动查找同目录首个 .ico"""
    candidates = []
    if isinstance(icon_cfg, str) and icon_cfg.strip():
        raw = icon_cfg.strip()
        if os.path.isabs(raw):
            candidates.append(raw)
        else:
            candidates.append(os.path.join(BASE_DIR, raw))

    for path in candidates:
        if os.path.isfile(path):
            return path

    try:
        for fname in sorted(os.listdir(BASE_DIR)):
            if fname.lower().endswith(".ico"):
                full_path = os.path.join(BASE_DIR, fname)
                if os.path.isfile(full_path):
                    return full_path
    except Exception:
        pass

    return None


def apply_window_icon(win: tk.Misc, icon_path: str | None):
    """为窗体应用图标（兼容不支持 iconbitmap 的无边框窗体）"""
    if not icon_path or not os.path.isfile(icon_path):
        return
    try:
        win.iconbitmap(default=icon_path)
    except Exception:
        try:
            win.iconbitmap(icon_path)
        except Exception:
            pass


# Windows 键盘钩子相关常量与结构
WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_QUIT = 0x0012

VK_SHIFT = 0x10
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_CONTROL = 0x11
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_MENU = 0x12
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_SPACE = 0x20
VK_ESCAPE = 0x1B
VK_RETURN = 0x0D
VK_TAB = 0x09
VK_BACK = 0x08

SPECIAL_VK_MAP = {
    "space": VK_SPACE,
    "esc": VK_ESCAPE,
    "escape": VK_ESCAPE,
    "enter": VK_RETURN,
    "return": VK_RETURN,
    "tab": VK_TAB,
    "backspace": VK_BACK,
    **{f"f{i}": 0x70 + i - 1 for i in range(1, 25)},
}

MODIFIER_ALIASES = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
}

if sys.platform == "win32":
    LRESULT = ctypes.c_ssize_t
    HHOOK = wintypes.HANDLE
    WPARAM = wintypes.WPARAM
    LPARAM = ctypes.c_ssize_t

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    LowLevelKeyboardProc = ctypes.WINFUNCTYPE(
        LRESULT, ctypes.c_int, WPARAM, LPARAM
    )

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    user32.SetWindowsHookExW.argtypes = [
        ctypes.c_int,
        LowLevelKeyboardProc,
        wintypes.HINSTANCE,
        wintypes.DWORD,
    ]
    user32.SetWindowsHookExW.restype = HHOOK

    user32.CallNextHookEx.argtypes = [
        HHOOK,
        ctypes.c_int,
        WPARAM,
        LPARAM,
    ]
    user32.CallNextHookEx.restype = LRESULT

    user32.UnhookWindowsHookEx.argtypes = [HHOOK]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL

    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short


def normalize_hotkey(hotkey_str: str, fallback: str) -> str:
    """将热键表达式标准化，如 'Ctrl + Q' -> 'ctrl+q'"""
    if not isinstance(hotkey_str, str):
        return fallback
    parts = [p.strip().lower() for p in hotkey_str.split("+") if p.strip()]
    if not parts:
        return fallback

    mods = []
    key = None
    for part in parts:
        if part in MODIFIER_ALIASES:
            m = MODIFIER_ALIASES[part]
            if m not in mods:
                mods.append(m)
        else:
            key = part

    if not key:
        return fallback

    ordered_mods = [m for m in ("ctrl", "alt", "shift") if m in mods]
    return "+".join(ordered_mods + [key])


def format_hotkey_display(hotkey_expr: str) -> str:
    """将 'ctrl+q' / 'space' 格式化为易读显示，如 'Ctrl+Q' / 'Space'"""
    norm = normalize_hotkey(hotkey_expr, hotkey_expr)
    parts = norm.split("+")
    label_map = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "space": "Space", "esc": "Esc"}
    return "+".join(label_map.get(p, p.upper()) for p in parts)


def vk_to_key_name(vk_code: int) -> str | None:
    """将虚拟键码转换为小写键名"""
    if vk_code in (
        VK_SHIFT, VK_LSHIFT, VK_RSHIFT,
        VK_CONTROL, VK_LCONTROL, VK_RCONTROL,
        VK_MENU, VK_LMENU, VK_RMENU,
    ):
        return None
    for name, code in SPECIAL_VK_MAP.items():
        if code == vk_code:
            return "esc" if name == "escape" else ("enter" if name == "return" else name)
    if 0x30 <= vk_code <= 0x39 or 0x41 <= vk_code <= 0x5A:
        return chr(vk_code).lower()
    if sys.platform == "win32":
        ch = user32.MapVirtualKeyW(vk_code, 2) & 0xFFFF
        if ch:
            return chr(ch).lower()
    return None


def setup_logger() -> logging.Logger:
    logger = logging.getLogger("WebRotator")
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=2 * 1024 * 1024,  # 单个日志文件最大 2MB
        backupCount=3,             # 保留最近 3 个备份日志
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    if sys.stdout is not None:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)

    return logger


logger = setup_logger()


class ToastOverlay:
    """提示信息：显示在屏幕/网页正中居中的自动隐藏置顶提示条"""

    def __init__(
        self,
        master: tk.Tk,
        title_text: str,
        sub_text: str = "",
        duration_ms: int = 3000,
        icon_path: str | None = None,
    ):
        self.master = master
        self._after_id = None

        self.top = tk.Toplevel(master)
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        apply_window_icon(self.top, icon_path)
        try:
            self.top.attributes("-alpha", 0.92)
        except Exception:
            pass

        self.top.configure(bg="#111827")

        outer = tk.Frame(
            self.top,
            bg="#111827",
            highlightbackground="#38bdf8",
            highlightthickness=2,
            padx=32,
            pady=18,
        )
        outer.pack(fill=tk.BOTH, expand=True)

        self.title_label = tk.Label(
            outer,
            text=title_text,
            font=("微软雅黑", 22, "bold"),
            fg="#f8fafc",
            bg="#111827",
        )
        self.title_label.pack()

        if sub_text:
            self.sub_label = tk.Label(
                outer,
                text=sub_text,
                font=("微软雅黑", 13),
                fg="#93c5fd",
                bg="#111827",
            )
            self.sub_label.pack(pady=(6, 0))
        else:
            self.sub_label = None

        self._place_center()
        self.top.lift()

        if duration_ms > 0:
            self._after_id = self.master.after(duration_ms, self.close)

    def update_text(self, title_text: str, sub_text: str = ""):
        try:
            if not self.top.winfo_exists():
                return
            self.title_label.config(text=title_text)
            if self.sub_label is not None:
                self.sub_label.config(text=sub_text)
            self._place_center()
            self.top.lift()
        except Exception:
            pass

    def _place_center(self):
        self.top.update_idletasks()
        win_w = self.top.winfo_reqwidth()
        win_h = self.top.winfo_reqheight()
        screen_w = self.top.winfo_screenwidth()
        screen_h = self.top.winfo_screenheight()
        pos_x = max(0, (screen_w - win_w) // 2)
        pos_y = max(0, (screen_h - win_h) // 2)
        self.top.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")

    def close(self):
        if self._after_id is not None:
            try:
                self.master.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        try:
            if self.top.winfo_exists():
                self.top.destroy()
        except Exception:
            pass


class WebRotator:
    def __init__(self, root):
        self.root = root
        self.config_data = self.load_config()

        self.window_title = str(self.config_data["window_title"])
        self.page_title = str(self.config_data["page_title"])
        self.urls_label = str(self.config_data["urls_label"])
        self.icon_file = str(self.config_data["icon_file"])
        self.icon_path = resolve_icon_path(self.icon_file)

        self.root.title(self.window_title)
        apply_window_icon(self.root, self.icon_path)
        self.root.resizable(True, True)
        self.root.minsize(580, 620)

        logger.info(
            "程序初始化启动，程序目录: %s，配置文件路径: %s，日志文件路径: %s，图标路径: %s",
            BASE_DIR,
            CONFIG_FILE,
            LOG_FILE,
            self.icon_path or "未找到图标",
        )

        # 样式美化
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TFrame", background="#f8f9fa")
        style.configure("TLabel", font=("微软雅黑", 11), background="#f8f9fa", foreground="#333")
        style.configure("TButton", font=("微软雅黑", 11, "bold"), padding=8)
        style.configure("TRadiobutton", font=("微软雅黑", 11), background="#f8f9fa")
        style.configure("TCheckbutton", font=("微软雅黑", 11), background="#f8f9fa")

        self.urls = list(self.config_data["urls"])
        self.interval = int(self.config_data["interval"])
        self.running = False
        self.paused = False
        self._delay_after_id = None
        self.toast_overlay: ToastOverlay | None = None
        self.chrome_window = None
        self.open_mode = tk.StringVar(value=self.config_data["open_mode"])
        self.fullscreen = tk.BooleanVar(value=bool(self.config_data["fullscreen"]))
        self.auto_start_on_open = tk.BooleanVar(value=bool(self.config_data["auto_start_on_open"]))
        self.hotkey_enabled = tk.BooleanVar(value=bool(self.config_data["hotkey_enabled"]))
        self.pause_hotkey = tk.StringVar(value=self.config_data["pause_hotkey"])
        self.quit_hotkey = tk.StringVar(value=self.config_data["quit_hotkey"])
        self.startup_enabled = tk.BooleanVar(value=bool(self.config_data["startup_enabled"]))
        self._last_startup_state = bool(self.config_data["startup_enabled"])
        self.startup_delay_enabled = tk.BooleanVar(
            value=bool(self.config_data["startup_delay_enabled"])
        )
        self.startup_delay = int(self.config_data["startup_delay"])

        self._bound_pause_seq = None
        self._bound_quit_seq = None
        self._hook_handle = None
        self._hook_thread_id = None
        self._hook_proc = None
        self._last_hook_trigger = {}

        self.create_gui()
        self.apply_config_to_ui()
        self.apply_hotkeys()
        self.start_global_key_hook()

        self.root.protocol("WM_DELETE_WINDOW", self.quit)

        if self.auto_start_on_open.get():
            self.root.after(200, self._auto_start_when_opened)

    def _auto_start_when_opened(self):
        if self.running:
            return
        if not self.urls:
            logger.info("已启用打开界面自动启动，但当前未配置网页 URL，跳过自动启动")
            return
        logger.info("打开程序界面自动启动轮换与全屏")
        self.start_rotation()

    def load_config(self) -> dict:
        """读取配置文件，若不存在或损坏则回退到默认配置"""
        config = DEFAULT_CONFIG.copy()
        if not os.path.exists(CONFIG_FILE):
            logger.info("未检测到配置文件，使用默认配置并创建 %s", CONFIG_FILE)
            self.write_config(config)
            return config

        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                if isinstance(loaded.get("window_title"), str) and loaded["window_title"].strip():
                    config["window_title"] = loaded["window_title"].strip()
                if isinstance(loaded.get("page_title"), str) and loaded["page_title"].strip():
                    config["page_title"] = loaded["page_title"].strip()
                if isinstance(loaded.get("urls_label"), str) and loaded["urls_label"].strip():
                    config["urls_label"] = loaded["urls_label"].strip()
                if isinstance(loaded.get("icon_file"), str) and loaded["icon_file"].strip():
                    config["icon_file"] = loaded["icon_file"].strip()
                if isinstance(loaded.get("urls"), list):
                    config["urls"] = [str(u).strip() for u in loaded["urls"] if str(u).strip()]
                if isinstance(loaded.get("interval"), (int, float)) and int(loaded["interval"]) > 0:
                    config["interval"] = int(loaded["interval"])
                if loaded.get("open_mode") in ("new", "existing"):
                    config["open_mode"] = loaded["open_mode"]
                if isinstance(loaded.get("fullscreen"), bool):
                    config["fullscreen"] = loaded["fullscreen"]
                if isinstance(loaded.get("auto_start_on_open"), bool):
                    config["auto_start_on_open"] = loaded["auto_start_on_open"]
                if isinstance(loaded.get("hotkey_enabled"), bool):
                    config["hotkey_enabled"] = loaded["hotkey_enabled"]
                config["pause_hotkey"] = normalize_hotkey(
                    loaded.get("pause_hotkey"), DEFAULT_CONFIG["pause_hotkey"]
                )
                config["quit_hotkey"] = normalize_hotkey(
                    loaded.get("quit_hotkey"), DEFAULT_CONFIG["quit_hotkey"]
                )
                if isinstance(loaded.get("startup_enabled"), bool):
                    config["startup_enabled"] = loaded["startup_enabled"]
                if isinstance(loaded.get("startup_delay_enabled"), bool):
                    config["startup_delay_enabled"] = loaded["startup_delay_enabled"]
                if isinstance(loaded.get("startup_delay"), (int, float)) and int(loaded["startup_delay"]) >= 0:
                    config["startup_delay"] = int(loaded["startup_delay"])
            logger.info("成功加载配置文件: %s", CONFIG_FILE)
        except Exception as e:
            logger.exception("读取配置文件失败，使用默认配置: %s", e)

        return config

    def write_config(self, data: dict) -> bool:
        """将配置字典写入 config.json"""
        try:
            os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
            logger.info("配置文件已保存: %s", CONFIG_FILE)
            return True
        except Exception as e:
            logger.exception("保存配置文件失败: %s", e)
            return False

    def collect_ui_config(self) -> dict:
        """从当前界面收集配置参数（保留配置文件中的名称与图标设置）"""
        urls_text = self.url_text.get("1.0", tk.END).strip()
        urls = [url.strip() for url in urls_text.split("\n") if url.strip()]

        try:
            interval = int(self.time_entry.get().strip())
            if interval <= 0:
                raise ValueError("轮换时间必须大于 0")
        except ValueError:
            interval = 5

        try:
            delay_sec = int(self.delay_entry.get().strip())
            if delay_sec < 0:
                raise ValueError("延时启动时间不能小于 0")
        except ValueError:
            delay_sec = DEFAULT_CONFIG["startup_delay"]

        open_mode = self.open_mode.get() if self.open_mode.get() in ("new", "existing") else "new"
        pause_hk = normalize_hotkey(self.pause_hotkey_entry.get(), DEFAULT_CONFIG["pause_hotkey"])
        quit_hk = normalize_hotkey(self.quit_hotkey_entry.get(), DEFAULT_CONFIG["quit_hotkey"])

        return {
            "window_title": self.window_title,
            "page_title": self.page_title,
            "urls_label": self.urls_label,
            "icon_file": self.icon_file,
            "urls": urls,
            "interval": interval,
            "open_mode": open_mode,
            "fullscreen": bool(self.fullscreen.get()),
            "auto_start_on_open": bool(self.auto_start_on_open.get()),
            "hotkey_enabled": bool(self.hotkey_enabled.get()),
            "pause_hotkey": pause_hk,
            "quit_hotkey": quit_hk,
            "startup_enabled": bool(self.startup_enabled.get()),
            "startup_delay_enabled": bool(self.startup_delay_enabled.get()),
            "startup_delay": delay_sec,
        }

    def apply_config_to_ui(self):
        """将配置填充到界面控件"""
        self.root.title(self.window_title)
        self.page_title_label.config(text=self.page_title)
        self.urls_label_widget.config(text=self.urls_label)
        self.icon_path = resolve_icon_path(self.icon_file)
        apply_window_icon(self.root, self.icon_path)

        self.url_text.delete("1.0", tk.END)
        if self.config_data["urls"]:
            self.url_text.insert("1.0", "\n".join(self.config_data["urls"]))

        self.time_entry.delete(0, tk.END)
        self.time_entry.insert(0, str(self.config_data["interval"]))

        self.open_mode.set(self.config_data["open_mode"])
        self.fullscreen.set(self.config_data["fullscreen"])
        self.auto_start_on_open.set(self.config_data["auto_start_on_open"])
        self.hotkey_enabled.set(self.config_data["hotkey_enabled"])

        self.pause_hotkey.set(self.config_data["pause_hotkey"])
        self.pause_hotkey_entry.delete(0, tk.END)
        self.pause_hotkey_entry.insert(0, self.config_data["pause_hotkey"])

        self.quit_hotkey.set(self.config_data["quit_hotkey"])
        self.quit_hotkey_entry.delete(0, tk.END)
        self.quit_hotkey_entry.insert(0, self.config_data["quit_hotkey"])

        self.startup_enabled.set(self.config_data["startup_enabled"])
        self._last_startup_state = bool(self.config_data["startup_enabled"])
        self.startup_delay_enabled.set(self.config_data["startup_delay_enabled"])
        self.delay_entry.delete(0, tk.END)
        self.delay_entry.insert(0, str(self.config_data["startup_delay"]))

    def reset_hotkeys_default(self):
        """恢复默认热键"""
        self.pause_hotkey_entry.delete(0, tk.END)
        self.pause_hotkey_entry.insert(0, DEFAULT_CONFIG["pause_hotkey"])
        self.quit_hotkey_entry.delete(0, tk.END)
        self.quit_hotkey_entry.insert(0, DEFAULT_CONFIG["quit_hotkey"])
        self.apply_hotkeys()

    def _to_tk_event_sequence(self, hotkey_expr: str) -> str:
        """将 'ctrl+q' / 'space' / 'f8' 转为 Tkinter 事件序列 '<Control-Key-q>'"""
        norm = normalize_hotkey(hotkey_expr, "")
        if not norm:
            return ""
        parts = norm.split("+")
        mods = parts[:-1]
        key = parts[-1]

        tk_mods = []
        if "ctrl" in mods:
            tk_mods.append("Control")
        if "alt" in mods:
            tk_mods.append("Alt")
        if "shift" in mods:
            tk_mods.append("Shift")

        key_map = {
            "space": "space",
            "esc": "Escape",
            "enter": "Return",
            "tab": "Tab",
            "backspace": "BackSpace",
        }
        if key in key_map:
            tk_key = key_map[key]
        elif len(key) == 1 and key.isalpha():
            tk_key = f"Key-{key.lower()}"
        elif len(key) == 1 and key.isdigit():
            tk_key = f"Key-{key}"
        elif key.startswith("f") and key[1:].isdigit():
            tk_key = key.upper()
        else:
            tk_key = key

        return "<" + "-".join(tk_mods + [tk_key]) + ">"

    def apply_hotkeys(self):
        """应用自定义热键绑定"""
        if self._bound_pause_seq:
            try:
                self.root.unbind(self._bound_pause_seq)
            except Exception:
                pass
            self._bound_pause_seq = None

        if self._bound_quit_seq:
            try:
                self.root.unbind(self._bound_quit_seq)
            except Exception:
                pass
            self._bound_quit_seq = None

        pause_norm = normalize_hotkey(self.pause_hotkey_entry.get(), DEFAULT_CONFIG["pause_hotkey"])
        quit_norm = normalize_hotkey(self.quit_hotkey_entry.get(), DEFAULT_CONFIG["quit_hotkey"])

        self.pause_hotkey.set(pause_norm)
        self.quit_hotkey.set(quit_norm)

        pause_seq = self._to_tk_event_sequence(pause_norm)
        quit_seq = self._to_tk_event_sequence(quit_norm)

        if pause_seq:
            self.root.bind(pause_seq, self.handle_hotkey_pause)
            self._bound_pause_seq = pause_seq
        if quit_seq:
            self.root.bind(quit_seq, self.handle_hotkey_quit)
            self._bound_quit_seq = quit_seq

        logger.info("已更新热键配置: 暂停/继续=%s, 退出=%s", pause_norm, quit_norm)

    def _is_typing_in_gui(self) -> bool:
        """判断当前主界面是否处于激活状态且焦点在输入框/文本框内"""
        try:
            if not self.root.winfo_exists():
                return False
            if self.root.focus_displayof() is None:
                return False
            focused = self.root.focus_get()
            return isinstance(focused, (tk.Text, tk.Entry, ttk.Entry))
        except Exception:
            return False

    def start_global_key_hook(self):
        """在 Windows 下启动低级键盘钩子，无论是否全屏或轮换中均可响应热键"""
        if sys.platform != "win32" or self._hook_thread_id is not None:
            return

        def hook_worker():
            self._hook_thread_id = kernel32.GetCurrentThreadId()

            def low_level_handler(nCode, wParam, lParam):
                try:
                    if nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                        if self.hotkey_enabled.get() and not self._is_typing_in_gui():
                            kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                            key_name = vk_to_key_name(kb.vkCode)
                            if key_name:
                                active_mods = set()
                                if user32.GetAsyncKeyState(VK_CONTROL) & 0x8000:
                                    active_mods.add("ctrl")
                                if user32.GetAsyncKeyState(VK_MENU) & 0x8000:
                                    active_mods.add("alt")
                                if user32.GetAsyncKeyState(VK_SHIFT) & 0x8000:
                                    active_mods.add("shift")

                                ordered_mods = [m for m in ("ctrl", "alt", "shift") if m in active_mods]
                                pressed_expr = "+".join(ordered_mods + [key_name])

                                pause_expr = normalize_hotkey(
                                    self.pause_hotkey.get(), DEFAULT_CONFIG["pause_hotkey"]
                                )
                                quit_expr = normalize_hotkey(
                                    self.quit_hotkey.get(), DEFAULT_CONFIG["quit_hotkey"]
                                )

                                now = time.monotonic()
                                if pressed_expr == pause_expr:
                                    if now - self._last_hook_trigger.get("pause", 0.0) > 0.25:
                                        self._last_hook_trigger["pause"] = now
                                        self.root.after(0, self._trigger_pause_from_hotkey)
                                elif pressed_expr == quit_expr:
                                    if now - self._last_hook_trigger.get("quit", 0.0) > 0.25:
                                        self._last_hook_trigger["quit"] = now
                                        self.root.after(0, self.quit)
                except Exception as e:
                    logger.debug("键盘钩子回调异常: %s", e)

                return user32.CallNextHookEx(self._hook_handle, nCode, wParam, lParam)

            self._hook_proc = LowLevelKeyboardProc(low_level_handler)
            self._hook_handle = user32.SetWindowsHookExW(
                WH_KEYBOARD_LL, self._hook_proc, None, 0
            )
            if not self._hook_handle:
                logger.warning("注册全局键盘钩子失败，仅主界面聚焦时响应热键")
                self._hook_thread_id = None
                return

            logger.info("全局键盘钩子已启动")
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

            if self._hook_handle:
                user32.UnhookWindowsHookEx(self._hook_handle)
                self._hook_handle = None
            self._hook_thread_id = None
            logger.info("全局键盘钩子已卸载")

        threading.Thread(target=hook_worker, daemon=True).start()

    def stop_global_key_hook(self):
        """停止全局键盘钩子线程"""
        if sys.platform == "win32" and self._hook_thread_id:
            try:
                user32.PostThreadMessageW(self._hook_thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass

    def show_center_toast(self, title_text: str, sub_text: str = "", duration_ms: int = 3000):
        """显示在屏幕/网页正中居中的自动隐藏置顶提示条"""
        self.hide_center_toast()
        try:
            self.toast_overlay = ToastOverlay(
                self.root,
                title_text=title_text,
                sub_text=sub_text,
                duration_ms=duration_ms,
                icon_path=self.icon_path,
            )
        except Exception as e:
            logger.warning("显示提示信息失败: %s", e)

    def hide_center_toast(self):
        """隐藏并销毁当前提示条"""
        if self.toast_overlay is not None:
            self.toast_overlay.close()
            self.toast_overlay = None

    def save_config_manual(self):
        """手动保存配置按钮回调"""
        self.apply_hotkeys()
        current_cfg = self.collect_ui_config()
        self.config_data = current_cfg
        if self.write_config(current_cfg):
            if bool(current_cfg["startup_enabled"]) != self._last_startup_state:
                self.set_startup(bool(current_cfg["startup_enabled"]))
            messagebox.showinfo("保存配置", f"配置已成功保存到：\n{CONFIG_FILE}")
        else:
            self.show_error("保存配置文件失败，请查看日志文件了解详情。")

    def create_gui(self):
        config_frame = ttk.Frame(self.root, padding=25)
        config_frame.pack(fill=tk.BOTH, expand=True)

        # 最上方页面标题
        title_font = font.Font(family="微软雅黑", size=20, weight="bold")
        self.page_title_label = ttk.Label(
            config_frame,
            text=self.page_title,
            font=title_font,
            foreground="#1e88e5",
        )
        self.page_title_label.pack(pady=(0, 14))

        # URL 输入框（自动撑大）
        self.urls_label_widget = ttk.Label(config_frame, text=self.urls_label)
        self.urls_label_widget.pack(anchor="w")
        self.url_text = tk.Text(
            config_frame, height=6, width=80, font=("微软雅黑", 10), borderwidth=1, relief="solid"
        )
        self.url_text.pack(pady=6, fill=tk.X)

        # 轮换时间与延时启动
        time_frame = ttk.Frame(config_frame)
        time_frame.pack(fill=tk.X, pady=6)
        ttk.Label(time_frame, text="轮换时间（秒）:").pack(side=tk.LEFT)
        self.time_entry = ttk.Entry(time_frame, width=8, font=("微软雅黑", 11))
        self.time_entry.pack(side=tk.LEFT, padx=(10, 24))
        self.time_entry.insert(0, "5")

        ttk.Checkbutton(
            time_frame, text="启用延时启动", variable=self.startup_delay_enabled
        ).pack(side=tk.LEFT)
        self.delay_entry = ttk.Entry(time_frame, width=7, font=("微软雅黑", 11))
        self.delay_entry.pack(side=tk.LEFT, padx=(8, 6))
        self.delay_entry.insert(0, str(DEFAULT_CONFIG["startup_delay"]))
        ttk.Label(time_frame, text="秒").pack(side=tk.LEFT)

        # 打开模式
        ttk.Label(config_frame, text="浏览器打开模式:").pack(anchor="w", pady=(8, 4))
        mode_frame = ttk.Frame(config_frame)
        mode_frame.pack(fill=tk.X)
        ttk.Radiobutton(
            mode_frame, text="新建 Chrome 浏览器窗口", variable=self.open_mode, value="new"
        ).pack(side=tk.LEFT, padx=10)
        ttk.Radiobutton(
            mode_frame, text="在已有 Chrome 浏览器打开", variable=self.open_mode, value="existing"
        ).pack(side=tk.LEFT, padx=10)

        # 全屏模式与打开界面自动启动
        ttk.Checkbutton(
            config_frame, text="启用全屏模式 (F11)", variable=self.fullscreen
        ).pack(anchor="w", pady=3)

        ttk.Checkbutton(
            config_frame,
            text="打开程序界面自动启动轮换（自动全屏，无需手动点开始）",
            variable=self.auto_start_on_open,
        ).pack(anchor="w", pady=3)

        # 热键开关与自定义
        ttk.Checkbutton(
            config_frame, text="启用热键控制（按暂停热键暂停/继续，再按恢复）", variable=self.hotkey_enabled
        ).pack(anchor="w", pady=3)

        hotkey_frame = ttk.Frame(config_frame)
        hotkey_frame.pack(fill=tk.X, pady=(2, 6), padx=20)

        ttk.Label(hotkey_frame, text="暂停/继续热键:").pack(side=tk.LEFT)
        self.pause_hotkey_entry = ttk.Entry(hotkey_frame, width=10, font=("微软雅黑", 10))
        self.pause_hotkey_entry.pack(side=tk.LEFT, padx=(6, 14))
        self.pause_hotkey_entry.insert(0, self.pause_hotkey.get())

        ttk.Label(hotkey_frame, text="退出热键:").pack(side=tk.LEFT)
        self.quit_hotkey_entry = ttk.Entry(hotkey_frame, width=10, font=("微软雅黑", 10))
        self.quit_hotkey_entry.pack(side=tk.LEFT, padx=(6, 12))
        self.quit_hotkey_entry.insert(0, self.quit_hotkey.get())

        ttk.Button(
            hotkey_frame, text="应用热键", command=self.apply_hotkeys, width=9
        ).pack(side=tk.LEFT, padx=3)
        ttk.Button(
            hotkey_frame, text="恢复默认", command=self.reset_hotkeys_default, width=9
        ).pack(side=tk.LEFT, padx=3)

        # 开机启动
        ttk.Checkbutton(
            config_frame, text="开机自动启动网页轮换器", variable=self.startup_enabled
        ).pack(anchor="w", pady=3)

        # 按钮组
        btn_frame = ttk.Frame(config_frame)
        btn_frame.pack(pady=12)
        self.start_button = ttk.Button(
            btn_frame, text="▶ 开始", command=self.start_rotation, width=13
        )
        self.start_button.pack(side=tk.LEFT, padx=6)

        self.pause_button = ttk.Button(
            btn_frame, text="⏸ 暂停", command=self.pause_rotation, width=13, state="disabled"
        )
        self.pause_button.pack(side=tk.LEFT, padx=6)

        ttk.Button(
            btn_frame, text="💾 保存配置", command=self.save_config_manual, width=13
        ).pack(side=tk.LEFT, padx=6)

        ttk.Button(btn_frame, text="退出", command=self.quit, width=13).pack(side=tk.LEFT, padx=6)

    def _cancel_pending_delay(self):
        if self._delay_after_id is not None:
            try:
                self.root.after_cancel(self._delay_after_id)
            except Exception:
                pass
            self._delay_after_id = None

    def start_rotation(self):
        if not self.running:
            self.apply_hotkeys()
            cfg = self.collect_ui_config()
            self.urls = cfg["urls"]
            self.interval = cfg["interval"]
            self.startup_delay = cfg["startup_delay"]
            self.config_data = cfg
            self.write_config(cfg)

            if not self.urls:
                logger.warning("尝试开始轮换但未输入任何 URL")
                self.show_error("请输入至少一个 URL")
                return

            self.running = True
            self.paused = False
            self._cancel_pending_delay()
            self.hide_center_toast()
            self.start_button.config(text="■ 停止", command=self.stop_rotation)
            self.pause_button.config(state="disabled", text="⏸ 暂停")

            if bool(cfg["startup_enabled"]) != self._last_startup_state:
                self.set_startup(bool(cfg["startup_enabled"]))

            if self.startup_delay_enabled.get() and self.startup_delay > 0:
                logger.info("启用延时启动，将在 %d 秒后开始轮换", self.startup_delay)
                self._countdown_and_launch(self.startup_delay)
            else:
                self._launch_rotation_now()

    def _countdown_and_launch(self, remaining: int):
        if not self.running:
            self.hide_center_toast()
            return

        if remaining <= 0:
            self._delay_after_id = None
            self.hide_center_toast()
            self._launch_rotation_now()
            return

        if self.toast_overlay is None:
            self.show_center_toast(
                title_text=f"延时启动：{remaining} 秒后开始轮换",
                sub_text="点击“停止”可取消延时启动",
                duration_ms=0,
            )
        else:
            self.toast_overlay.update_text(
                title_text=f"延时启动：{remaining} 秒后开始轮换",
                sub_text="点击“停止”可取消延时启动",
            )

        self._delay_after_id = self.root.after(1000, lambda: self._countdown_and_launch(remaining - 1))

    def _launch_rotation_now(self):
        if not self.running:
            return

        logger.info(
            "开始轮换，共 %d 个网页，间隔 %d 秒，模式=%s，全屏=%s，暂停热键=%s，退出热键=%s",
            len(self.urls),
            self.interval,
            self.open_mode.get(),
            self.fullscreen.get(),
            self.pause_hotkey.get(),
            self.quit_hotkey.get(),
        )

        self.pause_button.config(state="normal", text="⏸ 暂停")
        self.open_all_tabs()

        self.rotation_thread = threading.Thread(target=self.rotate_tabs, daemon=True)
        self.rotation_thread.start()

    def stop_rotation(self):
        logger.info("停止轮换")
        self._cancel_pending_delay()
        self.running = False
        self.paused = False
        self.hide_center_toast()
        self.close_chrome_window()
        self.start_button.config(text="▶ 开始", command=self.start_rotation)
        self.pause_button.config(state="disabled", text="⏸ 暂停")

    def pause_rotation(self):
        if not self.running:
            return
        self.paused = not self.paused
        quit_disp = format_hotkey_display(self.quit_hotkey.get())
        pause_disp = format_hotkey_display(self.pause_hotkey.get())
        if self.paused:
            logger.info("轮换已暂停")
            self.pause_button.config(text="▶ 恢复")
            self.show_center_toast(
                title_text="已暂停",
                sub_text=f"按 {pause_disp} 继续播放 · 按 {quit_disp} 退出",
                duration_ms=3000,
            )
        else:
            logger.info("轮换已恢复")
            self.pause_button.config(text="⏸ 暂停")
            self.show_center_toast(
                title_text="已恢复",
                sub_text=f"按 {pause_disp} 暂停 · 按 {quit_disp} 退出",
                duration_ms=3000,
            )

    def open_all_tabs(self):
        chrome_path = "C:/Program Files/Google/Chrome/Application/chrome.exe"
        if not os.path.exists(chrome_path):
            chrome_path = "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe"
            if not os.path.exists(chrome_path):
                logger.error("未找到 Chrome 可执行文件")
                self.show_error("未找到 Chrome 可执行文件，请手动指定路径")
                return

        logger.info("使用 Chrome 路径: %s", chrome_path)
        webbrowser.register("chrome", None, webbrowser.BackgroundBrowser(chrome_path))

        try:
            if self.open_mode.get() == "new":
                subprocess.Popen([chrome_path, "--new-window"] + self.urls)
                time.sleep(3)
            else:
                windows = gw.getWindowsWithTitle("Chrome")
                if windows:
                    self.chrome_window = windows[0]
                    self.chrome_window.activate()
                    for url in self.urls:
                        webbrowser.get("chrome").open_new_tab(url)
                else:
                    for i, url in enumerate(self.urls):
                        if i == 0:
                            webbrowser.get("chrome").open(url)
                        else:
                            webbrowser.get("chrome").open_new_tab(url)
                time.sleep(1.5)

            windows = gw.getAllWindows()
            self.chrome_window = None
            for win in windows:
                if "Chrome" in win.title:
                    self.chrome_window = win
                    break

            if self.chrome_window:
                self.chrome_window.maximize()
                self.chrome_window.activate()
                if self.fullscreen.get():
                    time.sleep(0.5)
                    pyautogui.hotkey("f11")
                logger.info("Chrome 窗口已就绪: %s", self.chrome_window.title)
            else:
                logger.warning("未找到 Chrome 窗口句柄")
                self.show_error("未找到 Chrome 窗口")
        except Exception as e:
            logger.exception("打开标签页或设置全屏时出错: %s", e)
            self.show_error(f"打开浏览器失败：{str(e)}")

    def rotate_tabs(self):
        logger.info("轮换线程已启动")
        while self.running:
            if self.paused:
                time.sleep(0.5)
                continue

            if self.chrome_window:
                try:
                    self.chrome_window.activate()
                    pyautogui.hotkey("ctrl", "tab")
                    logger.debug("已切换至下一个标签页")
                except Exception as e:
                    logger.exception("切换标签页异常，停止轮换: %s", e)
                    self.running = False
                    self.root.after(0, self.hide_center_toast)
                    break
            else:
                logger.warning("Chrome 窗口丢失，轮换线程退出")
                self.running = False
                self.root.after(0, self.hide_center_toast)
                break

            # 分段休眠，便于响应停止或退出
            slept = 0.0
            while self.running and slept < self.interval:
                if self.paused:
                    time.sleep(0.2)
                    continue
                step = min(0.2, self.interval - slept)
                time.sleep(step)
                slept += step

        logger.info("轮换线程已结束")

    def close_chrome_window(self):
        if self.chrome_window:
            try:
                self.chrome_window.close()
                logger.info("已关闭 Chrome 轮换窗口")
            except Exception as e:
                logger.warning("关闭 Chrome 窗口时出现异常: %s", e)
            self.chrome_window = None

    def _trigger_pause_from_hotkey(self):
        if not self.hotkey_enabled.get():
            return
        if not self.running:
            logger.info("当前未在轮换中，忽略暂停热键 (%s)", self.pause_hotkey.get())
            return
        logger.info("触发暂停/继续热键 (%s)", self.pause_hotkey.get())
        self.pause_rotation()

    def handle_hotkey_pause(self, event=None):
        if not self.hotkey_enabled.get():
            return
        if event is not None and isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry)):
            return
        self._trigger_pause_from_hotkey()
        return "break"

    def handle_hotkey_quit(self, event=None):
        if not self.hotkey_enabled.get():
            return
        if event is not None and isinstance(event.widget, (tk.Text, tk.Entry, ttk.Entry)):
            return
        logger.info("触发退出热键 (%s)", self.quit_hotkey.get())
        self.quit(event)
        return "break"

    def quit(self, event=None):
        logger.info("正在退出程序并保存当前配置")
        self._cancel_pending_delay()
        self.hide_center_toast()
        self.stop_global_key_hook()
        try:
            current_cfg = self.collect_ui_config()
            self.write_config(current_cfg)
        except Exception as e:
            logger.warning("退出前保存配置失败: %s", e)

        self.running = False
        self.paused = False
        self.close_chrome_window()
        self.root.quit()
        self.root.destroy()

    def set_startup(self, enable):
        """注册开机启动"""
        try:
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE)
            if enable:
                target_path = get_startup_target()
                winreg.SetValueEx(key, "网页轮换器", 0, winreg.REG_SZ, target_path)
                winreg.CloseKey(key)
                self._last_startup_state = True
                logger.info("已设置开机自动启动: %s", target_path)
                messagebox.showinfo("开机启动", "已设置为开机自动启动！")
            else:
                try:
                    winreg.DeleteValue(key, "网页轮换器")
                    logger.info("已取消开机自动启动")
                except FileNotFoundError:
                    pass
                winreg.CloseKey(key)
                self._last_startup_state = False
                messagebox.showinfo("开机启动", "已取消开机自动启动。")
        except Exception as e:
            logger.exception("设置开机启动失败: %s", e)
            self.show_error(f"设置开机启动失败：{str(e)}")

    def show_error(self, msg):
        logger.error("弹窗提示错误: %s", msg)
        messagebox.showerror("错误", msg)


def main():
    root = tk.Tk()
    app = WebRotator(root)
    root.mainloop()


if __name__ == "__main__":
    main()