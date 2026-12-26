from pathlib import Path



"""
AutoScale Manager v4.0
Windows Display Scale Auto Manager

Features
--------
1. Unlimited application profiles
2. Enable / Disable each application
3. Priority system
4. Remember original Windows Scale
5. Restore original Scale
6. Multi-monitor support
7. Start with Windows
8. Launch application
9. psutil process detection
10. Configurable polling interval
11. System Tray
12. Close behavior:
    - Exit completely
    - Minimize to System Tray
13. Auto Monitor on startup
14. Start hidden to System Tray
15. Single-instance protection
16. Re-open existing GUI when launched again
17. Double-click Tray icon restores GUI
18. Safe SetDpi retry
19. Rotating file logging
20. Safe config save
21. Stable application IDs
22. Clean monitor thread shutdown
23. Duplicate Tkinter after() protection

Requires
--------
Python 3.10+
Windows
SetDpi.exe

Optional
--------
psutil
pystray
Pillow
"""

import os
import sys
import json
import uuid
import csv
import ctypes
import logging
import threading
import subprocess
import re
from pathlib import Path
from datetime import datetime
from io import StringIO
from logging.handlers import RotatingFileHandler

import tkinter as tk
from tkinter import ttk, messagebox, filedialog


# ============================================================
# APPLICATION INFO
# ============================================================

APP_NAME = "AutoScale Manager"
VERSION = "4.0"
APP_TITLE = f"{APP_NAME} v{VERSION}"

CHECK_INTERVAL_DEFAULT = 1.0

SCALE_OPTIONS = [
    "100%",
    "125%",
    "150%",
    "175%",
    "200%",
    "225%",
    "250%",
    "300%",
]

DEFAULT_CONFIG = {
    "normal_scale": "200%",
    "monitor": "",
    "poll_interval": 1.0,

    "auto_start_monitor": True,
    "start_with_windows": False,
    "start_hidden_to_tray": False,

    "restore_on_exit": True,

    "close_action": "tray",

    # SetDpi retry
    "retry_count": 3,
    "retry_delay": 0.5,

    # Delay after program startup
    "startup_delay": 0.5,

    "applications": []
}


# ============================================================
# PATH
# ============================================================

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent

    try:
        RESOURCE_DIR = Path(sys._MEIPASS)
    except Exception:
        RESOURCE_DIR = APP_DIR
else:
    APP_DIR = Path(__file__).resolve().parent
    RESOURCE_DIR = APP_DIR


CONFIG_FILE = APP_DIR / "config.json"
LOG_FILE = APP_DIR / "autoscale.log"

SETDPI_EXE = RESOURCE_DIR / "SetDpi.exe"

if not SETDPI_EXE.exists():
    SETDPI_EXE = APP_DIR / "SetDpi.exe"


# ============================================================
# OPTIONAL MODULES
# ============================================================

try:
    import psutil

    PSUTIL_AVAILABLE = True
except ImportError:
    psutil = None
    PSUTIL_AVAILABLE = False


try:
    import pystray
    from PIL import Image, ImageDraw

    TRAY_AVAILABLE = True
except ImportError:
    pystray = None
    Image = None
    ImageDraw = None
    TRAY_AVAILABLE = False


# ============================================================
# LOGGING
# ============================================================

logger = logging.getLogger("AutoScaleManager")
logger.setLevel(logging.INFO)
logger.propagate = False


def setup_logging():
    """
    Create rotating file logger.
    """

    if logger.handlers:
        return

    try:
        handler = RotatingFileHandler(
            LOG_FILE,
            maxBytes=1024 * 1024,
            backupCount=3,
            encoding="utf-8"
        )

        formatter = logging.Formatter(
            "%(asctime)s | %(levelname)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        )

        handler.setFormatter(formatter)
        logger.addHandler(handler)

    except Exception:
        pass


setup_logging()


# ============================================================
# WINDOWS HELPERS
# ============================================================

CREATE_NO_WINDOW = 0x08000000

ERROR_ALREADY_EXISTS = 183

SW_RESTORE = 9
SW_SHOW = 5


def hide_console_startupinfo():
    """
    Hide console window when launching SetDpi.exe.
    """

    startupinfo = None

    if os.name == "nt":

        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE

    return startupinfo


# ============================================================
# SINGLE INSTANCE
# ============================================================

class SingleInstance:
    """
    Windows Named Mutex based single-instance protection.
    """

    def __init__(self, name):
        self.name = name
        self.handle = None
        self.already_running = False

        if os.name != "nt":
            return

        try:
            kernel32 = ctypes.WinDLL(
                "kernel32",
                use_last_error=True
            )

            self._kernel32 = kernel32

            kernel32.CreateMutexW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_bool,
                ctypes.c_wchar_p
            ]

            kernel32.CreateMutexW.restype = ctypes.c_void_p

            kernel32.CloseHandle.argtypes = [
                ctypes.c_void_p
            ]

            kernel32.CloseHandle.restype = ctypes.c_bool

            self.handle = kernel32.CreateMutexW(
                None,
                False,
                name
            )

            if not self.handle:
                raise ctypes.WinError(
                    ctypes.get_last_error()
                )

            self.already_running = (
                ctypes.get_last_error()
                == ERROR_ALREADY_EXISTS
            )

        except Exception as e:

            logger.exception(
                "SingleInstance initialization failed: %s",
                e
            )

            self.handle = None

    def close(self):

        if self.handle:

            try:
                self._kernel32.CloseHandle(
                    self.handle
                )
            except Exception:
                pass

            self.handle = None


def restore_existing_window():
    """
    Find existing AutoScale Manager window and restore/focus it.
    """

    if os.name != "nt":
        return False

    try:

        user32 = ctypes.windll.user32

        hwnd = user32.FindWindowW(
            None,
            APP_TITLE
        )

        if not hwnd:
            return False

        user32.ShowWindow(
            hwnd,
            SW_RESTORE
        )

        user32.ShowWindow(
            hwnd,
            SW_SHOW
        )

        user32.SetForegroundWindow(
            hwnd
        )

        return True

    except Exception as e:

        logger.exception(
            "Could not restore existing window: %s",
            e
        )

        return False


# Keep the mutex alive for the complete process lifetime.
SINGLE_INSTANCE = None


# ============================================================
# CONFIG
# ============================================================

def normalize_app(item):
    """
    Make sure application configuration has all required fields.
    """

    if not isinstance(item, dict):
        item = {}

    try:
        priority = int(
            item.get(
                "priority",
                100
            )
        )
    except Exception:
        priority = 100

    if priority < 0:
        priority = 0

    result = {
        "id": str(
            item.get("id")
            or uuid.uuid4().hex
        ),

        "exe": str(
            item.get("exe", "")
        ).strip(),

        "path": str(
            item.get("path", "")
        ).strip(),

        "scale": str(
            item.get("scale", "100%")
        ).strip(),

        "priority": priority,

        "enabled": bool(
            item.get(
                "enabled",
                True
            )
        ),
    }

    if result["scale"] not in SCALE_OPTIONS:
        result["scale"] = "100%"

    return result


def load_config():
    """
    Load config.json and migrate older versions.
    """

    config = DEFAULT_CONFIG.copy()

    if not CONFIG_FILE.exists():

        config["applications"] = []

        return config

    try:

        with CONFIG_FILE.open(
            "r",
            encoding="utf-8"
        ) as f:

            data = json.load(f)

        if not isinstance(data, dict):
            raise ValueError(
                "config.json ต้องเป็น JSON object"
            )

        config.update(data)

        # ----------------------------------------------------
        # Migration from old v3.x
        # ----------------------------------------------------

        if (
            "auto_start" in data
            and "auto_start_monitor" not in data
        ):

            config["auto_start_monitor"] = bool(
                data["auto_start"]
            )

        applications = config.get(
            "applications",
            []
        )

        if not isinstance(
            applications,
            list
        ):

            applications = []

        config["applications"] = [
            normalize_app(item)
            for item in applications
        ]

        try:

            config["poll_interval"] = float(
                config.get(
                    "poll_interval",
                    CHECK_INTERVAL_DEFAULT
                )
            )

        except Exception:

            config["poll_interval"] = (
                CHECK_INTERVAL_DEFAULT
            )

        if config["poll_interval"] < 0.2:
            config["poll_interval"] = 0.2

        try:

            config["retry_count"] = int(
                config.get(
                    "retry_count",
                    3
                )
            )

        except Exception:

            config["retry_count"] = 3

        config["retry_count"] = max(
            1,
            min(
                config["retry_count"],
                10
            )
        )

        try:

            config["retry_delay"] = float(
                config.get(
                    "retry_delay",
                    0.5
                )
            )

        except Exception:

            config["retry_delay"] = 0.5

        config["retry_delay"] = max(
            0.1,
            min(
                config["retry_delay"],
                10.0
            )
        )

        try:

            config["startup_delay"] = float(
                config.get(
                    "startup_delay",
                    0.5
                )
            )

        except Exception:

            config["startup_delay"] = 0.5

        config["startup_delay"] = max(
            0.0,
            min(
                config["startup_delay"],
                30.0
            )
        )

        if config.get(
            "close_action"
        ) not in (
            "exit",
            "tray"
        ):

            config["close_action"] = "tray"

        config["start_hidden_to_tray"] = bool(
            config.get(
                "start_hidden_to_tray",
                False
            )
        )

        config["restore_on_exit"] = bool(
            config.get(
                "restore_on_exit",
                True
            )
        )

        config["auto_start_monitor"] = bool(
            config.get(
                "auto_start_monitor",
                True
            )
        )

        config["start_with_windows"] = bool(
            config.get(
                "start_with_windows",
                False
            )
        )

        return config

    except Exception as e:

        logger.exception(
            "Config load error: %s",
            e
        )

        # Preserve broken config for troubleshooting.
        try:

            backup = CONFIG_FILE.with_suffix(
                ".broken.json"
            )

            if CONFIG_FILE.exists():
                shutil.copy2(
                    CONFIG_FILE,
                    backup
                )

        except Exception:
            pass

        return DEFAULT_CONFIG.copy()


def save_config(config):
    """
    Save config.json atomically.
    """

    try:

        temp_file = CONFIG_FILE.with_suffix(
            ".tmp"
        )

        with temp_file.open(
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(
                config,
                f,
                ensure_ascii=False,
                indent=4
            )

        temp_file.replace(
            CONFIG_FILE
        )

        return True

    except Exception as e:

        logger.exception(
            "Config save error: %s",
            e
        )

        return False


# ============================================================
# SET DPI
# ============================================================

def ensure_setdpi():

    return SETDPI_EXE.exists()


def run_setdpi(arguments):
    """
    Execute SetDpi.exe without opening a console.
    """

    if not ensure_setdpi():

        return (
            False,
            "",
            "ไม่พบ SetDpi.exe"
        )

    command = [
        str(SETDPI_EXE),
        *[
            str(x)
            for x in arguments
        ]
    ]

    try:

        startupinfo = hide_console_startupinfo()

        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=15,
            startupinfo=startupinfo,
            creationflags=CREATE_NO_WINDOW,
            encoding="utf-8",
            errors="replace"
        )

        stdout = (
            result.stdout or ""
        ).strip()

        stderr = (
            result.stderr or ""
        ).strip()

        if result.returncode != 0:

            return (
                False,
                stdout,
                stderr
            )

        return (
            True,
            stdout,
            stderr
        )

    except subprocess.TimeoutExpired:

        return (
            False,
            "",
            "SetDpi.exe timeout"
        )

    except Exception as e:

        return (
            False,
            "",
            str(e)
        )


def set_scale(scale, monitor=""):

    value = str(
        scale
    ).replace(
        "%",
        ""
    ).strip()

    if not value.isdigit():

        return (
            False,
            f"ค่า Scale ไม่ถูกต้อง: {scale}"
        )

    args = [value]

    if str(monitor).strip():

        args.append(
            str(monitor).strip()
        )

    success, stdout, stderr = run_setdpi(
        args
    )

    if success:

        return (
            True,
            stdout or "Scale changed"
        )

    return (
        False,
        stderr
        or stdout
        or "ไม่สามารถเปลี่ยน Scale ได้"
    )


def get_current_scale(monitor=""):
    """
    Read current Windows scale.
    """

    monitor = str(
        monitor
    ).strip()

    attempts = []

    if monitor:

        attempts.append([
            "value",
            monitor
        ])

        attempts.append([
            "get",
            monitor
        ])

    else:

        attempts.append([
            "value"
        ])

        attempts.append([
            "get"
        ])

    for args in attempts:

        success, stdout, stderr = run_setdpi(
            args
        )

        if not success:
            continue

        text = (
            stdout or ""
        ).strip()

        matches = re.findall(
            r"(\d{3})\s*%?",
            text
        )

        for value in matches:

            number = int(value)

            if number in (
                100,
                125,
                150,
                175,
                200,
                225,
                250,
                300
            ):

                return f"{number}%"

        if text.isdigit():

            number = int(text)

            if number in (
                100,
                125,
                150,
                175,
                200,
                225,
                250,
                300
            ):

                return f"{number}%"

    return None


# ============================================================
# PROCESS DETECTION
# ============================================================

def get_running_processes():

    processes = []

    if PSUTIL_AVAILABLE:

        try:

            for proc in psutil.process_iter(
                [
                    "name",
                    "exe"
                ]
            ):

                try:

                    name = (
                        proc.info.get(
                            "name"
                        )
                        or ""
                    )

                    exe = (
                        proc.info.get(
                            "exe"
                        )
                        or ""
                    )

                    if name:

                        processes.append({
                            "name": name.lower(),
                            "exe": exe.lower()
                        })

                except (
                    psutil.NoSuchProcess,
                    psutil.AccessDenied,
                    psutil.ZombieProcess
                ):

                    continue

            return processes

        except Exception as e:

            logger.exception(
                "psutil process detection error: %s",
                e
            )

    # --------------------------------------------------------
    # Fallback tasklist
    # --------------------------------------------------------

    try:

        result = subprocess.run(
            [
                "tasklist",
                "/FO",
                "CSV",
                "/NH"
            ],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
            encoding="utf-8",
            errors="replace"
        )

        reader = csv.reader(
            StringIO(
                result.stdout
            )
        )

        for row in reader:

            if not row:
                continue

            name = (
                row[0]
                .strip()
                .lower()
            )

            if name:

                processes.append({
                    "name": name,
                    "exe": ""
                })

    except Exception as e:

        logger.exception(
            "tasklist detection error: %s",
            e
        )

    return processes


def app_matches(app, processes):

    if not app.get(
        "enabled",
        True
    ):

        return False

    target_exe = (
        app.get(
            "exe",
            ""
        )
        .strip()
        .lower()
    )

    target_path = (
        app.get(
            "path",
            ""
        )
        .strip()
        .lower()
    )

    if not target_exe:
        return False

    for proc in processes:

        proc_name = (
            proc.get(
                "name",
                ""
            )
            .lower()
        )

        proc_path = (
            proc.get(
                "exe",
                ""
            )
            .lower()
        )

        if proc_name != target_exe:
            continue

        if target_path and proc_path:

            try:

                if (
                    os.path.normcase(
                        proc_path
                    )
                    ==
                    os.path.normcase(
                        target_path
                    )
                ):

                    return True

            except Exception:

                if proc_path == target_path:
                    return True

            continue

        return True

    return False


# ============================================================
# START WITH WINDOWS
# ============================================================

def get_startup_folder():

    appdata = os.environ.get(
        "APPDATA"
    )

    if not appdata:
        return None

    return (
        Path(appdata)
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
    )


def get_startup_shortcut():

    folder = get_startup_folder()

    if not folder:
        return None

    return folder / "AutoScale Manager.lnk"


def create_startup_shortcut(
    start_hidden=False
):
    """
    Create Windows Startup shortcut.

    start_hidden=True:
        launch application with --tray
    """

    shortcut = get_startup_shortcut()

    if not shortcut:

        return (
            False,
            "ไม่พบ Startup Folder"
        )

    try:

        shortcut.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        if getattr(
            sys,
            "frozen",
            False
        ):

            target = Path(
                sys.executable
            ).resolve()

            working_dir = target.parent

            arguments = (
                "--tray"
                if start_hidden
                else ""
            )

        else:

            target = Path(
                sys.executable
            ).resolve()

            working_dir = APP_DIR

            script = Path(
                __file__
            ).resolve()

            arguments = (
                f'"{script}"'
            )

            if start_hidden:
                arguments += " --tray"

        ps_target = str(
            target
        ).replace(
            "'",
            "''"
        )

        ps_working = str(
            working_dir
        ).replace(
            "'",
            "''"
        )

        ps_shortcut = str(
            shortcut
        ).replace(
            "'",
            "''"
        )

        ps_arguments = str(
            arguments
        ).replace(
            "'",
            "''"
        )

        command = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$s = $ws.CreateShortcut('{ps_shortcut}'); "
            f"$s.TargetPath = '{ps_target}'; "
            f"$s.Arguments = '{ps_arguments}'; "
            f"$s.WorkingDirectory = '{ps_working}'; "
            "$s.WindowStyle = 7; "
            "$s.Description = 'AutoScale Manager'; "
            "$s.Save()"
        )

        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                command
            ],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=CREATE_NO_WINDOW
        )

        if shortcut.exists():

            return (
                True,
                str(shortcut)
            )

        error = (
            result.stderr.strip()
            if result.stderr
            else "สร้าง Shortcut ไม่สำเร็จ"
        )

        return (
            False,
            error
        )

    except Exception as e:

        return (
            False,
            str(e)
        )


def remove_startup_shortcut():

    shortcut = get_startup_shortcut()

    if not shortcut:
        return False

    try:

        if shortcut.exists():
            shortcut.unlink()

        return True

    except Exception:

        return False


def startup_enabled():

    shortcut = get_startup_shortcut()

    return bool(
        shortcut
        and shortcut.exists()
    )


# ============================================================
# TRAY
# ============================================================

def create_tray_image():

    if not TRAY_AVAILABLE:
        return None

    image = Image.new(
        "RGBA",
        (64, 64),
        (30, 30, 30, 255)
    )

    draw = ImageDraw.Draw(
        image
    )

    draw.rounded_rectangle(
        (8, 8, 56, 42),
        radius=5,
        outline=(255, 255, 255, 255),
        width=3
    )

    draw.line(
        (32, 42, 32, 53),
        fill=(255, 255, 255, 255),
        width=3
    )

    draw.line(
        (20, 54, 44, 54),
        fill=(255, 255, 255, 255),
        width=3
    )

    return image


# ============================================================
# AUTO SCALE ENGINE
# ============================================================

class AutoScaleEngine:

    def __init__(
        self,
        manager
    ):

        self.manager = manager

        self.running = False
        self.thread = None

        self.lock = threading.RLock()
        self.stop_event = threading.Event()

        self.active_app_id = None
        self.original_scale = None
        self.last_scale = None

        self.last_restore_attempt = None

    # --------------------------------------------------------
    # START
    # --------------------------------------------------------

    def start(self):

        with self.lock:

            if self.running:
                return

            self.stop_event.clear()
            self.running = True

            self.thread = threading.Thread(
                target=self.monitor_loop,
                name="AutoScaleMonitor",
                daemon=True
            )

            self.thread.start()

        self.manager.log(
            "Auto Monitor เริ่มทำงาน"
        )

        self.manager.update_status_async(
            "กำลัง Monitor..."
        )

    # --------------------------------------------------------
    # STOP
    # --------------------------------------------------------

    def stop(
        self,
        restore=True
    ):

        with self.lock:

            was_running = self.running

            self.running = False
            self.stop_event.set()

            thread = self.thread

        if (
            thread
            and thread.is_alive()
            and threading.current_thread()
            != thread
        ):

            thread.join(
                timeout=3
            )

        with self.lock:
            self.thread = None

        if restore:

            self.restore_original()

        if was_running:

            self.manager.log(
                "Auto Monitor หยุดทำงาน"
            )

        self.manager.update_status_async(
            "หยุด Monitor"
        )

    # --------------------------------------------------------
    # MONITOR
    # --------------------------------------------------------

    def monitor_loop(self):

        while not self.stop_event.is_set():

            try:

                self.check_once()

            except Exception as e:

                logger.exception(
                    "Monitor Error: %s",
                    e
                )

                self.manager.log(
                    f"Monitor Error: {e}"
                )

            interval = (
                self.manager.get_poll_interval()
            )

            self.stop_event.wait(
                interval
            )

    # --------------------------------------------------------
    # SET WITH RETRY
    # --------------------------------------------------------

    def set_scale_with_retry(
        self,
        scale
    ):

        retry_count = (
            self.manager.get_retry_count()
        )

        retry_delay = (
            self.manager.get_retry_delay()
        )

        last_error = (
            "ไม่ทราบสาเหตุ"
        )

        for attempt in range(
            1,
            retry_count + 1
        ):

            if self.stop_event.is_set():
                return False, "Monitor stopped"

            success, result = set_scale(
                scale,
                self.manager.get_monitor()
            )

            if success:

                if attempt > 1:

                    self.manager.log(
                        f"SetDpi สำเร็จในการลองครั้งที่ {attempt}"
                    )

                return True, result

            last_error = result

            if attempt < retry_count:

                self.manager.log(
                    f"SetDpi ไม่สำเร็จ "
                    f"(ครั้งที่ {attempt}/{retry_count}) "
                    f"→ {result}"
                )

                self.stop_event.wait(
                    retry_delay
                )

        return (
            False,
            last_error
        )

    # --------------------------------------------------------
    # CHECK
    # --------------------------------------------------------

    def check_once(self):

        processes = get_running_processes()

        config = self.manager.config

        candidates = []

        for app in config.get(
            "applications",
            []
        ):

            if app_matches(
                app,
                processes
            ):

                try:

                    priority = int(
                        app.get(
                            "priority",
                            100
                        )
                    )

                except Exception:

                    priority = 100

                candidates.append(
                    (
                        priority,
                        app
                    )
                )

        if not candidates:

            if (
                self.active_app_id is not None
                or self.original_scale is not None
            ):

                self.manager.log(
                    "ไม่พบโปรแกรมเป้าหมาย → Restore Scale"
                )

                self.restore_original()

            return

        candidates.sort(
            key=lambda x: x[0]
        )

        selected = candidates[0][1]

        selected_id = selected.get(
            "id"
        )

        target_scale = selected.get(
            "scale",
            "100%"
        )

        # ----------------------------------------------------
        # First target
        # ----------------------------------------------------

        if self.original_scale is None:

            current_scale = get_current_scale(
                self.manager.get_monitor()
            )

            if current_scale:

                self.original_scale = (
                    current_scale
                )

                self.manager.log(
                    f"จำ Scale เดิม: {current_scale}"
                )

            else:

                normal_scale = config.get(
                    "normal_scale",
                    "200%"
                )

                self.original_scale = (
                    normal_scale
                )

                self.manager.log(
                    "อ่าน Scale เดิมไม่ได้ "
                    f"→ ใช้ Normal Scale: {normal_scale}"
                )

        # ----------------------------------------------------
        # Change target
        # ----------------------------------------------------

        if (
            self.active_app_id
            != selected_id
            or self.last_scale
            != target_scale
        ):

            self.manager.log(
                f"พบ {selected.get('exe')} "
                f"→ Scale {target_scale}"
            )

            success, result = (
                self.set_scale_with_retry(
                    target_scale
                )
            )

            if success:

                self.last_scale = (
                    target_scale
                )

                self.active_app_id = (
                    selected_id
                )

                self.last_restore_attempt = None

                self.manager.log(
                    f"เปลี่ยน Scale สำเร็จ: "
                    f"{target_scale}"
                )

                self.manager.update_status_async(
                    f"{selected.get('exe')} → {target_scale}"
                )

            else:

                self.manager.log(
                    f"เปลี่ยน Scale ไม่สำเร็จ: "
                    f"{result}"
                )

                # Do NOT mark app active on failure.
                # Next polling cycle will retry.

    # --------------------------------------------------------
    # RESTORE
    # --------------------------------------------------------

    def restore_original(self):

        if self.original_scale is None:

            self.active_app_id = None
            self.last_scale = None

            return True

        scale = self.original_scale

        success, result = (
            self.set_scale_with_retry(
                scale
            )
        )

        if success:

            self.manager.log(
                f"Restore สำเร็จ: {scale}"
            )

            self.manager.update_status_async(
                f"Restore → {scale}"
            )

            self.original_scale = None
            self.last_scale = None
            self.active_app_id = None
            self.last_restore_attempt = None

            return True

        self.manager.log(
            f"Restore ไม่สำเร็จ: {result}"
        )

        # Keep original_scale so next monitor cycle
        # can retry instead of losing the user's original scale.
        self.last_restore_attempt = datetime.now()

        return False


# ============================================================
# MAIN APPLICATION
# ============================================================

class AutoScaleManager:

    def __init__(
        self,
        root
    ):

        self.root = root

        self.config = load_config()

        self.engine = AutoScaleEngine(
            self
        )

        self.tray_icon = None
        self.tray_thread = None

        self.real_exit = False

        self.refresh_after_id = None
        self.start_monitor_after_id = None
        self.start_hidden_after_id = None

        self.status_var = tk.StringVar(
            value="พร้อมทำงาน"
        )

        self.close_action_var = tk.StringVar(
            value=self.config.get(
                "close_action",
                "tray"
            )
        )

        self.auto_monitor_var = tk.BooleanVar(
            value=self.config.get(
                "auto_start_monitor",
                True
            )
        )

        self.start_windows_var = tk.BooleanVar(
            value=self.config.get(
                "start_with_windows",
                False
            )
        )

        self.start_hidden_var = tk.BooleanVar(
            value=self.config.get(
                "start_hidden_to_tray",
                False
            )
        )

        self.restore_exit_var = tk.BooleanVar(
            value=self.config.get(
                "restore_on_exit",
                True
            )
        )

        self.normal_scale_var = tk.StringVar(
            value=self.config.get(
                "normal_scale",
                "200%"
            )
        )

        self.monitor_var = tk.StringVar(
            value=str(
                self.config.get(
                    "monitor",
                    ""
                )
            )
        )

        self.poll_var = tk.StringVar(
            value=str(
                self.config.get(
                    "poll_interval",
                    1.0
                )
            )
        )

        self.retry_count_var = tk.StringVar(
            value=str(
                self.config.get(
                    "retry_count",
                    3
                )
            )
        )

        self.retry_delay_var = tk.StringVar(
            value=str(
                self.config.get(
                    "retry_delay",
                    0.5
                )
            )
        )

        self.startup_delay_var = tk.StringVar(
            value=str(
                self.config.get(
                    "startup_delay",
                    0.5
                )
            )
        )

        self.create_gui()

        self.root.protocol(
            "WM_DELETE_WINDOW",
            self.on_close
        )

        self.update_startup_state()
        self.refresh_list()

        # Tray is required for tray close action
        # and for start-hidden mode.
        if (
            self.close_action_var.get()
            == "tray"
            or self.start_hidden_var.get()
        ):

            self.create_tray()

        # Auto Monitor
        if self.auto_monitor_var.get():

            delay_ms = int(
                max(
                    0.0,
                    self.get_startup_delay()
                )
                * 1000
            )

            self.start_monitor_after_id = (
                self.root.after(
                    delay_ms,
                    self.start_monitor
                )
            )

        # Start hidden
        if self.start_hidden_var.get():

            delay_ms = int(
                max(
                    0.0,
                    self.get_startup_delay()
                )
                * 1000
            ) + 100

            self.start_hidden_after_id = (
                self.root.after(
                    delay_ms,
                    self.start_hidden_if_requested
                )
            )

    # ========================================================
    # GUI
    # ========================================================

    def create_gui(self):

        self.root.title(
            APP_TITLE
        )

        self.root.geometry(
            "1220x820"
        )

        self.root.minsize(
            980,
            680
        )

        self.root.columnconfigure(
            0,
            weight=1
        )

        self.root.rowconfigure(
            2,
            weight=1
        )

        # ====================================================
        # TITLE
        # ====================================================

        title_frame = ttk.Frame(
            self.root,
            padding=(12, 10)
        )

        title_frame.grid(
            row=0,
            column=0,
            sticky="ew"
        )

        title_frame.columnconfigure(
            0,
            weight=1
        )

        ttk.Label(
            title_frame,
            text=APP_TITLE,
            font=(
                "Segoe UI",
                18,
                "bold"
            )
        ).grid(
            row=0,
            column=0,
            sticky="w"
        )

        ttk.Label(
            title_frame,
            text=(
                "Automatic Windows Display Scale Manager"
            ),
            foreground="#666666"
        ).grid(
            row=1,
            column=0,
            sticky="w"
        )

        # ====================================================
        # TOOLBAR
        # ====================================================

        toolbar = ttk.Frame(
            self.root,
            padding=(10, 0, 10, 8)
        )

        toolbar.grid(
            row=1,
            column=0,
            sticky="ew"
        )

        buttons = [
            (
                "➕ เพิ่มรายการ",
                self.add_application
            ),
            (
                "🗑 ลบรายการ",
                self.delete_application
            ),
            (
                "▶ ทดสอบ Scale",
                self.test_scale
            ),
            (
                "🔍 อ่าน Scale ปัจจุบัน",
                self.read_current_scale
            ),
            (
                "↩ Restore Scale",
                self.manual_restore
            ),
            (
                "🚀 เปิดโปรแกรม",
                self.launch_selected
            ),
        ]

        for i, (text, command) in enumerate(
            buttons
        ):

            ttk.Button(
                toolbar,
                text=text,
                command=command
            ).grid(
                row=0,
                column=i,
                padx=3
            )

        self.monitor_button = ttk.Button(
            toolbar,
            text="▶ เริ่ม Auto Monitor",
            command=self.toggle_monitor
        )

        self.monitor_button.grid(
            row=0,
            column=len(buttons),
            padx=3
        )

        # ====================================================
        # MAIN
        # ====================================================

        main = ttk.Frame(
            self.root,
            padding=(10, 0, 10, 10)
        )

        main.grid(
            row=2,
            column=0,
            sticky="nsew"
        )

        main.columnconfigure(
            0,
            weight=1
        )

        main.rowconfigure(
            1,
            weight=1
        )

        # ====================================================
        # SETTINGS
        # ====================================================

        settings = ttk.LabelFrame(
            main,
            text="ตั้งค่าระบบ",
            padding=10
        )

        settings.grid(
            row=0,
            column=0,
            sticky="ew",
            pady=(0, 8)
        )

        settings.columnconfigure(
            9,
            weight=1
        )

        ttk.Label(
            settings,
            text="Normal Scale:"
        ).grid(
            row=0,
            column=0,
            padx=5,
            sticky="w"
        )

        ttk.Combobox(
            settings,
            textvariable=self.normal_scale_var,
            values=SCALE_OPTIONS,
            state="readonly",
            width=10
        ).grid(
            row=0,
            column=1,
            padx=5
        )

        ttk.Label(
            settings,
            text="Monitor:"
        ).grid(
            row=0,
            column=2,
            padx=(15, 5)
        )

        ttk.Combobox(
            settings,
            textvariable=self.monitor_var,
            values=[
                "",
                "1",
                "2",
                "3",
                "4",
                "5"
            ],
            width=8,
            state="readonly"
        ).grid(
            row=0,
            column=3,
            padx=5
        )

        ttk.Label(
            settings,
            text="Polling:"
        ).grid(
            row=0,
            column=4,
            padx=(15, 5)
        )

        ttk.Entry(
            settings,
            textvariable=self.poll_var,
            width=8
        ).grid(
            row=0,
            column=5,
            padx=5,
            sticky="w"
        )

        ttk.Label(
            settings,
            text="วินาที"
        ).grid(
            row=0,
            column=6,
            padx=3
        )

        ttk.Label(
            settings,
            text="Retry:"
        ).grid(
            row=0,
            column=7,
            padx=(15, 5)
        )

        ttk.Entry(
            settings,
            textvariable=self.retry_count_var,
            width=6
        ).grid(
            row=0,
            column=8,
            padx=3
        )

        ttk.Label(
            settings,
            text="ครั้ง"
        ).grid(
            row=0,
            column=9,
            padx=3,
            sticky="w"
        )

        ttk.Button(
            settings,
            text="💾 บันทึกการตั้งค่า",
            command=self.save_settings
        ).grid(
            row=0,
            column=10,
            padx=(15, 5)
        )

        # ====================================================
        # OPTIONS
        # ====================================================

        options = ttk.LabelFrame(
            main,
            text="ตัวเลือกการทำงาน",
            padding=10
        )

        options.grid(
            row=1,
            column=0,
            sticky="nsew",
            pady=(0, 8)
        )

        options.rowconfigure(
            3,
            weight=1
        )

        options.columnconfigure(
            0,
            weight=1
        )

        # Row 0
        ttk.Checkbutton(
            options,
            text=(
                "เริ่ม Auto Monitor อัตโนมัติเมื่อเปิดโปรแกรม"
            ),
            variable=self.auto_monitor_var,
            command=self.on_options_changed
        ).grid(
            row=0,
            column=0,
            sticky="w",
            padx=5,
            pady=3
        )

        ttk.Checkbutton(
            options,
            text=(
                "Restore Scale เมื่อปิดโปรแกรม"
            ),
            variable=self.restore_exit_var,
            command=self.on_options_changed
        ).grid(
            row=0,
            column=1,
            sticky="w",
            padx=25,
            pady=3
        )

        ttk.Checkbutton(
            options,
            text="เริ่มพร้อม Windows",
            variable=self.start_windows_var,
            command=self.on_start_windows_changed
        ).grid(
            row=0,
            column=2,
            sticky="w",
            padx=25,
            pady=3
        )

        # Row 1
        ttk.Checkbutton(
            options,
            text=(
                "เริ่มโปรแกรมแล้วซ่อนลง System Tray"
            ),
            variable=self.start_hidden_var,
            command=self.on_start_hidden_changed
        ).grid(
            row=1,
            column=0,
            sticky="w",
            padx=5,
            pady=3
        )

        ttk.Label(
            options,
            text="Startup Delay:"
        ).grid(
            row=1,
            column=1,
            sticky="e",
            padx=(25, 5)
        )

        ttk.Entry(
            options,
            textvariable=self.startup_delay_var,
            width=8
        ).grid(
            row=1,
            column=2,
            sticky="w",
            padx=5
        )

        ttk.Label(
            options,
            text="วินาที"
        ).grid(
            row=1,
            column=3,
            sticky="w",
            padx=3
        )

        # Row 2
        ttk.Label(
            options,
            text="เมื่อกดปิดหน้าต่าง:"
        ).grid(
            row=2,
            column=0,
            sticky="w",
            padx=5,
            pady=(10, 3)
        )

        ttk.Radiobutton(
            options,
            text="ปิดโปรแกรมทันที",
            value="exit",
            variable=self.close_action_var,
            command=self.on_close_action_changed
        ).grid(
            row=2,
            column=1,
            sticky="w",
            padx=25,
            pady=(10, 3)
        )

        ttk.Radiobutton(
            options,
            text="ย่อลง System Tray",
            value="tray",
            variable=self.close_action_var,
            command=self.on_close_action_changed
        ).grid(
            row=2,
            column=2,
            sticky="w",
            padx=25,
            pady=(10, 3)
        )

        # ====================================================
        # APPLICATION LIST
        # ====================================================

        list_frame = ttk.LabelFrame(
            options,
            text="รายการ Auto Scale",
            padding=8
        )

        list_frame.grid(
            row=3,
            column=0,
            columnspan=4,
            sticky="nsew",
            pady=(10, 0)
        )

        list_frame.rowconfigure(
            0,
            weight=1
        )

        list_frame.columnconfigure(
            0,
            weight=1
        )

        columns = (
            "enabled",
            "exe",
            "scale",
            "priority",
            "status",
            "path"
        )

        self.tree = ttk.Treeview(
            list_frame,
            columns=columns,
            show="headings",
            selectmode="extended"
        )

        headings = {
            "enabled": "ใช้งาน",
            "exe": "โปรแกรม",
            "scale": "Scale",
            "priority": "Priority",
            "status": "สถานะ",
            "path": "Path"
        }

        widths = {
            "enabled": 70,
            "exe": 180,
            "scale": 90,
            "priority": 80,
            "status": 110,
            "path": 500
        }

        for column in columns:

            self.tree.heading(
                column,
                text=headings[column]
            )

            self.tree.column(
                column,
                width=widths[column],
                anchor=(
                    "center"
                    if column in (
                        "enabled",
                        "scale",
                        "priority",
                        "status"
                    )
                    else "w"
                )
            )

        self.tree.grid(
            row=0,
            column=0,
            sticky="nsew"
        )

        scrollbar = ttk.Scrollbar(
            list_frame,
            orient="vertical",
            command=self.tree.yview
        )

        scrollbar.grid(
            row=0,
            column=1,
            sticky="ns"
        )

        self.tree.configure(
            yscrollcommand=scrollbar.set
        )

        self.tree.bind(
            "<Double-1>",
            self.edit_selected
        )

        self.tree.bind(
            "<Button-1>",
            self.tree_click
        )

        # ====================================================
        # STATUS / LOG
        # ====================================================

        log_frame = ttk.LabelFrame(
            main,
            text="สถานะ / Log",
            padding=8
        )

        log_frame.grid(
            row=2,
            column=0,
            sticky="nsew"
        )

        main.rowconfigure(
            2,
            weight=1
        )

        self.log_text = tk.Text(
            log_frame,
            height=8,
            wrap="word",
            state="disabled"
        )

        self.log_text.pack(
            fill="both",
            expand=True
        )

        status_bar = ttk.Label(
            self.root,
            textvariable=self.status_var,
            relief="sunken",
            anchor="w",
            padding=(8, 4)
        )

        status_bar.grid(
            row=3,
            column=0,
            sticky="ew"
        )

        self.log(
            f"{APP_NAME} v{VERSION} พร้อมใช้งาน"
        )

        if not PSUTIL_AVAILABLE:

            self.log(
                "คำเตือน: ไม่พบ psutil → ใช้ tasklist แทน"
            )

        if not TRAY_AVAILABLE:

            self.log(
                "คำเตือน: ไม่พบ pystray/Pillow → System Tray ไม่พร้อม"
            )

        if not ensure_setdpi():

            self.log(
                "คำเตือน: ไม่พบ SetDpi.exe"
            )

    # ========================================================
    # SETTINGS
    # ========================================================

    def validate_numeric_settings(self):

        try:

            poll = float(
                self.poll_var.get()
            )

            if poll < 0.2:
                raise ValueError

        except Exception:

            messagebox.showerror(
                "ค่าไม่ถูกต้อง",
                "Polling ต้องเป็นตัวเลขตั้งแต่ 0.2 วินาทีขึ้นไป"
            )

            return False

        try:

            retry_count = int(
                self.retry_count_var.get()
            )

            if not 1 <= retry_count <= 10:
                raise ValueError

        except Exception:

            messagebox.showerror(
                "ค่าไม่ถูกต้อง",
                "Retry ต้องเป็นตัวเลข 1 - 10"
            )

            return False

        try:

            retry_delay = float(
                self.retry_delay_var.get()
            )

            if not 0.1 <= retry_delay <= 10:
                raise ValueError

        except Exception:

            messagebox.showerror(
                "ค่าไม่ถูกต้อง",
                "Retry Delay ต้องอยู่ระหว่าง 0.1 - 10 วินาที"
            )

            return False

        try:

            startup_delay = float(
                self.startup_delay_var.get()
            )

            if not 0 <= startup_delay <= 30:
                raise ValueError

        except Exception:

            messagebox.showerror(
                "ค่าไม่ถูกต้อง",
                "Startup Delay ต้องอยู่ระหว่าง 0 - 30 วินาที"
            )

            return False

        return True

    def save_settings(
        self,
        show_message=True
    ):

        if not self.validate_numeric_settings():
            return False

        self.config["normal_scale"] = (
            self.normal_scale_var.get()
        )

        self.config["monitor"] = (
            self.monitor_var.get()
        )

        self.config["poll_interval"] = float(
            self.poll_var.get()
        )

        self.config["auto_start_monitor"] = (
            self.auto_monitor_var.get()
        )

        self.config["restore_on_exit"] = (
            self.restore_exit_var.get()
        )

        self.config["start_with_windows"] = (
            self.start_windows_var.get()
        )

        self.config["start_hidden_to_tray"] = (
            self.start_hidden_var.get()
        )

        self.config["close_action"] = (
            self.close_action_var.get()
        )

        self.config["retry_count"] = int(
            self.retry_count_var.get()
        )

        self.config["retry_delay"] = float(
            self.retry_delay_var.get()
        )

        self.config["startup_delay"] = float(
            self.startup_delay_var.get()
        )

        # Keep Startup shortcut arguments in sync.
        if self.start_windows_var.get():

            success, result = (
                create_startup_shortcut(
                    self.start_hidden_var.get()
                )
            )

            if not success:

                self.log(
                    f"อัปเดต Startup Shortcut ไม่สำเร็จ: {result}"
                )

            else:

                self.log(
                    "อัปเดต Startup Shortcut แล้ว"
                )

        success = save_config(
            self.config
        )

        if success:

            self.log(
                "บันทึกการตั้งค่าแล้ว"
            )

            if show_message:

                messagebox.showinfo(
                    "บันทึกสำเร็จ",
                    "บันทึกการตั้งค่าเรียบร้อยครับ"
                )

            return True

        if show_message:

            messagebox.showerror(
                "ผิดพลาด",
                "ไม่สามารถบันทึก config.json ได้"
            )

        return False

    def on_options_changed(self):

        self.config["auto_start_monitor"] = (
            self.auto_monitor_var.get()
        )

        self.config["restore_on_exit"] = (
            self.restore_exit_var.get()
        )

        save_config(
            self.config
        )

    def on_close_action_changed(self):

        action = (
            self.close_action_var.get()
        )

        self.config["close_action"] = action

        save_config(
            self.config
        )

        if action == "tray":

            if not self.create_tray():

                messagebox.showwarning(
                    "System Tray",
                    "ไม่สามารถเปิด System Tray ได้\n"
                    "กรุณาติดตั้ง pystray และ Pillow"
                )

            self.log(
                "ตั้งค่าปิดหน้าต่าง → ย่อลง System Tray"
            )

        else:

            self.log(
                "ตั้งค่าปิดหน้าต่าง → ปิดโปรแกรม"
            )

    def on_start_hidden_changed(self):

        enabled = (
            self.start_hidden_var.get()
        )

        self.config[
            "start_hidden_to_tray"
        ] = enabled

        if enabled:

            if not self.create_tray():

                self.start_hidden_var.set(
                    False
                )

                self.config[
                    "start_hidden_to_tray"
                ] = False

                messagebox.showwarning(
                    "System Tray",
                    "ไม่สามารถใช้ Start Hidden ได้\n\n"
                    "กรุณาติดตั้ง:\n"
                    "pystray\n"
                    "Pillow"
                )

                return

            self.log(
                "เปิด Start Hidden to Tray"
            )

        else:

            self.log(
                "ปิด Start Hidden to Tray"
            )

        if self.start_windows_var.get():

            success, result = (
                create_startup_shortcut(
                    enabled
                )
            )

            if not success:

                self.log(
                    f"อัปเดต Startup Shortcut ไม่สำเร็จ: {result}"
                )

        save_config(
            self.config
        )

    def on_start_windows_changed(self):

        enabled = (
            self.start_windows_var.get()
        )

        if enabled:

            success, result = (
                create_startup_shortcut(
                    self.start_hidden_var.get()
                )
            )

            if success:

                self.log(
                    "เปิด Start with Windows แล้ว"
                )

            else:

                self.start_windows_var.set(
                    False
                )

                self.config[
                    "start_with_windows"
                ] = False

                messagebox.showerror(
                    "Start with Windows",
                    "ไม่สามารถสร้าง Startup Shortcut ได้\n\n"
                    f"{result}"
                )

                return

        else:

            remove_startup_shortcut()

            self.log(
                "ปิด Start with Windows แล้ว"
            )

        self.config[
            "start_with_windows"
        ] = enabled

        save_config(
            self.config
        )

    def update_startup_state(self):

        enabled = startup_enabled()

        self.start_windows_var.set(
            enabled
        )

        self.config[
            "start_with_windows"
        ] = enabled

    # ========================================================
    # APP LIST
    # ========================================================

    def refresh_list(self):

        if self.real_exit:
            return

        if self.refresh_after_id:

            try:

                self.root.after_cancel(
                    self.refresh_after_id
                )

            except Exception:
                pass

            self.refresh_after_id = None

        selected_ids = set(
            self.tree.selection()
        )

        for item in self.tree.get_children():

            self.tree.delete(
                item
            )

        processes = get_running_processes()

        apps = list(
            self.config.get(
                "applications",
                []
            )
        )

        def priority_key(app):

            try:
                return int(
                    app.get(
                        "priority",
                        100
                    )
                )

            except Exception:
                return 100

        apps.sort(
            key=priority_key
        )

        for app in apps:

            app_id = app.get(
                "id"
            )

            running = app_matches(
                app,
                processes
            )

            enabled = (
                "✓"
                if app.get(
                    "enabled",
                    True
                )
                else "✕"
            )

            status = (
                "กำลังทำงาน"
                if running
                else "ไม่ทำงาน"
            )

            self.tree.insert(
                "",
                "end",
                iid=app_id,
                values=(
                    enabled,
                    app.get(
                        "exe",
                        ""
                    ),
                    app.get(
                        "scale",
                        ""
                    ),
                    app.get(
                        "priority",
                        100
                    ),
                    status,
                    app.get(
                        "path",
                        ""
                    )
                )
            )

        for iid in selected_ids:

            if self.tree.exists(iid):

                self.tree.selection_add(
                    iid
                )

        if not self.real_exit:

            self.refresh_after_id = (
                self.root.after(
                    2000,
                    self.periodic_refresh
                )
            )

    def periodic_refresh(self):

        self.refresh_after_id = None

        if self.real_exit:
            return

        try:

            if self.root.winfo_exists():

                self.refresh_list()

        except Exception:
            pass

    def get_selected_apps(self):

        selected = []

        ids = set(
            self.tree.selection()
        )

        for app in self.config.get(
            "applications",
            []
        ):

            if app.get("id") in ids:

                selected.append(
                    app
                )

        return selected

    def tree_click(self, event):

        region = self.tree.identify(
            "region",
            event.x,
            event.y
        )

        if region != "cell":
            return

        column = self.tree.identify_column(
            event.x
        )

        if column != "#1":
            return

        row = self.tree.identify_row(
            event.y
        )

        if not row:
            return

        for app in self.config.get(
            "applications",
            []
        ):

            if app.get("id") == row:

                app["enabled"] = not app.get(
                    "enabled",
                    True
                )

                save_config(
                    self.config
                )

                self.refresh_list()

                break

    # ========================================================
    # ADD
    # ========================================================

    def add_application(self):

        dialog = AppDialog(
            self.root,
            title="เพิ่ม Auto Scale",
            app=None
        )

        self.root.wait_window(
            dialog.window
        )

        if dialog.result:

            app = normalize_app(
                dialog.result
            )

            self.config[
                "applications"
            ].append(
                app
            )

            save_config(
                self.config
            )

            self.refresh_list()

            self.log(
                f"เพิ่มรายการ: {app['exe']}"
            )

    # ========================================================
    # EDIT
    # ========================================================

    def edit_selected(
        self,
        event=None
    ):

        selected = (
            self.get_selected_apps()
        )

        if len(selected) != 1:

            if len(selected) > 1:

                messagebox.showinfo(
                    "แก้ไขรายการ",
                    "กรุณาเลือกรายการเดียวครับ"
                )

            return

        app = selected[0]

        dialog = AppDialog(
            self.root,
            title="แก้ไข Auto Scale",
            app=app
        )

        self.root.wait_window(
            dialog.window
        )

        if dialog.result:

            new_app = normalize_app(
                dialog.result
            )

            # Preserve stable ID.
            new_app["id"] = app.get(
                "id"
            )

            for i, item in enumerate(
                self.config[
                    "applications"
                ]
            ):

                if item.get("id") == app.get(
                    "id"
                ):

                    self.config[
                        "applications"
                    ][i] = new_app

                    break

            save_config(
                self.config
            )

            self.refresh_list()

            self.log(
                f"แก้ไขรายการ: {new_app['exe']}"
            )

    # ========================================================
    # DELETE
    # ========================================================

    def delete_application(self):

        selected = (
            self.get_selected_apps()
        )

        if not selected:

            messagebox.showinfo(
                "ลบรายการ",
                "กรุณาเลือกรายการก่อนครับ"
            )

            return

        if not messagebox.askyesno(
            "ยืนยัน",
            f"ต้องการลบ {len(selected)} รายการหรือไม่?"
        ):

            return

        ids = {
            app.get("id")
            for app in selected
        }

        self.config[
            "applications"
        ] = [
            app
            for app in self.config[
                "applications"
            ]
            if app.get("id") not in ids
        ]

        save_config(
            self.config
        )

        self.refresh_list()

        self.log(
            f"ลบรายการแล้ว {len(selected)} รายการ"
        )

    # ========================================================
    # TEST SCALE
    # ========================================================

    def test_scale(self):

        selected = (
            self.get_selected_apps()
        )

        if not selected:

            messagebox.showinfo(
                "ทดสอบ Scale",
                "กรุณาเลือกรายการก่อนครับ"
            )

            return

        app = selected[0]

        scale = app.get(
            "scale",
            "100%"
        )

        if not messagebox.askyesno(
            "ทดสอบ Scale",
            f"ต้องการเปลี่ยน Scale เป็น {scale} หรือไม่?"
        ):

            return

        success, result = (
            self.engine.set_scale_with_retry(
                scale
            )
        )

        if success:

            self.log(
                f"ทดสอบ Scale สำเร็จ → {scale}"
            )

            self.status_var.set(
                f"Scale ปัจจุบัน → {scale}"
            )

        else:

            messagebox.showerror(
                "Test Scale",
                result
            )

            self.log(
                f"Test Scale Error: {result}"
            )

    # ========================================================
    # READ SCALE
    # ========================================================

    def read_current_scale(self):

        scale = get_current_scale(
            self.get_monitor()
        )

        if scale:

            self.normal_scale_var.set(
                scale
            )

            self.log(
                f"Scale ปัจจุบัน: {scale}"
            )

            messagebox.showinfo(
                "Scale ปัจจุบัน",
                f"Windows Scale ปัจจุบันคือ {scale}"
            )

        else:

            self.log(
                "ไม่สามารถอ่าน Scale ปัจจุบันได้"
            )

            messagebox.showerror(
                "อ่าน Scale",
                "ไม่สามารถอ่าน Scale จาก SetDpi.exe ได้ครับ"
            )

    # ========================================================
    # RESTORE
    # ========================================================

    def manual_restore(self):

        scale = (
            self.engine.original_scale
        )

        if not scale:

            scale = (
                self.normal_scale_var.get()
            )

        success, result = (
            self.engine.set_scale_with_retry(
                scale
            )
        )

        if success:

            self.engine.original_scale = None
            self.engine.active_app_id = None
            self.engine.last_scale = None
            self.engine.last_restore_attempt = None

            self.log(
                f"Manual Restore → {scale}"
            )

            self.status_var.set(
                f"Restore → {scale}"
            )

        else:

            messagebox.showerror(
                "Restore",
                result
            )

            self.log(
                f"Manual Restore Error: {result}"
            )

    # ========================================================
    # LAUNCH
    # ========================================================

    def launch_selected(self):

        selected = (
            self.get_selected_apps()
        )

        if len(selected) != 1:

            messagebox.showinfo(
                "เปิดโปรแกรม",
                "กรุณาเลือกรายการเดียวครับ"
            )

            return

        app = selected[0]

        path = (
            app.get(
                "path",
                ""
            )
            .strip()
        )

        if not path:

            messagebox.showerror(
                "เปิดโปรแกรม",
                "รายการนี้ไม่มี Path โปรแกรม"
            )

            return

        if not Path(path).exists():

            messagebox.showerror(
                "เปิดโปรแกรม",
                f"ไม่พบไฟล์:\n{path}"
            )

            return

        try:

            subprocess.Popen(
                [path],
                cwd=str(
                    Path(path).parent
                )
            )

            self.log(
                f"เปิดโปรแกรม: {path}"
            )

        except Exception as e:

            messagebox.showerror(
                "เปิดโปรแกรม",
                str(e)
            )

    # ========================================================
    # MONITOR
    # ========================================================

    def toggle_monitor(self):

        if self.engine.running:

            self.stop_monitor()

        else:

            self.start_monitor()

    def start_monitor(self):

        self.start_monitor_after_id = None

        if self.real_exit:
            return

        if self.engine.running:
            return

        if not ensure_setdpi():

            messagebox.showerror(
                "Auto Monitor",
                "ไม่พบ SetDpi.exe\n\n"
                "กรุณาวาง SetDpi.exe "
                "ไว้ในโฟลเดอร์เดียวกับ AutoScale.py"
            )

            return

        self.engine.start()

        self.update_monitor_button()

    def stop_monitor(self):

        self.engine.stop(
            restore=self.restore_exit_var.get()
        )

        self.update_monitor_button()

    def update_monitor_button(self):

        try:

            if self.engine.running:

                self.monitor_button.configure(
                    text="■ หยุด Auto Monitor"
                )

            else:

                self.monitor_button.configure(
                    text="▶ เริ่ม Auto Monitor"
                )

        except Exception:
            pass

    # ========================================================
    # STATUS / LOG
    # ========================================================

    def update_status_async(
        self,
        text
    ):

        if self.real_exit:
            return

        try:

            self.root.after(
                0,
                lambda: self.status_var.set(
                    text
                )
            )

        except Exception:
            pass

    def log(
        self,
        text
    ):

        timestamp = datetime.now().strftime(
            "%H:%M:%S"
        )

        message = (
            f"[{timestamp}] {text}\n"
        )

        try:

            logger.info(
                text
            )

        except Exception:
            pass

        try:

            if self.real_exit:

                print(
                    message,
                    end=""
                )

                return

            self.root.after(
                0,
                self._write_log,
                message
            )

        except Exception:

            print(
                message,
                end=""
            )

    def _write_log(
        self,
        message
    ):

        try:

            self.log_text.configure(
                state="normal"
            )

            self.log_text.insert(
                "end",
                message
            )

            self.log_text.see(
                "end"
            )

            self.log_text.configure(
                state="disabled"
            )

        except Exception:
            pass

    # ========================================================
    # SETTINGS HELPERS
    # ========================================================

    def get_monitor(self):

        return str(
            self.monitor_var.get()
        ).strip()

    def get_poll_interval(self):

        try:

            value = float(
                self.poll_var.get()
            )

            return max(
                0.2,
                value
            )

        except Exception:

            return 1.0

    def get_retry_count(self):

        try:

            return max(
                1,
                min(
                    10,
                    int(
                        self.retry_count_var.get()
                    )
                )
            )

        except Exception:

            return 3

    def get_retry_delay(self):

        try:

            return max(
                0.1,
                min(
                    10.0,
                    float(
                        self.retry_delay_var.get()
                    )
                )
            )

        except Exception:

            return 0.5

    def get_startup_delay(self):

        try:

            return max(
                0.0,
                min(
                    30.0,
                    float(
                        self.startup_delay_var.get()
                    )
                )
            )

        except Exception:

            return 0.5

    # ========================================================
    # TRAY
    # ========================================================

    def create_tray(self):

        if not TRAY_AVAILABLE:

            return False

        if self.tray_icon is not None:

            return True

        try:

            image = create_tray_image()

            menu = pystray.Menu(
                pystray.MenuItem(
                    "เปิด AutoScale Manager",
                    self.tray_show,
                    default=True
                ),

                pystray.Menu.SEPARATOR,

                pystray.MenuItem(
                    "เริ่ม Auto Monitor",
                    self.tray_start_monitor,
                    enabled=lambda item: (
                        not self.engine.running
                    )
                ),

                pystray.MenuItem(
                    "หยุด Auto Monitor",
                    self.tray_stop_monitor,
                    enabled=lambda item: (
                        self.engine.running
                    )
                ),

                pystray.Menu.SEPARATOR,

                pystray.MenuItem(
                    "ปิดโปรแกรม",
                    self.tray_exit
                )
            )

            self.tray_icon = pystray.Icon(
                "AutoScaleManager",
                image,
                APP_NAME,
                menu
            )

            self.tray_thread = threading.Thread(
                target=self.tray_icon.run,
                name="AutoScaleTray",
                daemon=True
            )

            self.tray_thread.start()

            self.log(
                "System Tray พร้อมใช้งาน"
            )

            return True

        except Exception as e:

            self.tray_icon = None
            self.tray_thread = None

            logger.exception(
                "Create tray failed: %s",
                e
            )

            self.log(
                f"สร้าง System Tray ไม่สำเร็จ: {e}"
            )

            return False

    def tray_show(
        self,
        icon=None,
        item=None
    ):

        try:

            self.root.after(
                0,
                self.show_window
            )

        except Exception:
            pass

    def tray_start_monitor(
        self,
        icon=None,
        item=None
    ):

        try:

            self.root.after(
                0,
                self.start_monitor
            )

        except Exception:
            pass

    def tray_stop_monitor(
        self,
        icon=None,
        item=None
    ):

        try:

            self.root.after(
                0,
                self.stop_monitor
            )

        except Exception:
            pass

    def tray_exit(
        self,
        icon=None,
        item=None
    ):

        try:

            self.root.after(
                0,
                self.real_exit_program
            )

        except Exception:
            pass

    def hide_to_tray(self):

        if not TRAY_AVAILABLE:

            messagebox.showwarning(
                "System Tray",
                "ไม่สามารถย่อลง System Tray ได้\n\n"
                "กรุณาติดตั้ง pystray และ Pillow"
            )

            return False

        if not self.create_tray():

            messagebox.showerror(
                "System Tray",
                "ไม่สามารถสร้าง System Tray ได้"
            )

            return False

        self.root.withdraw()

        self.log(
            "ย่อโปรแกรมลง System Tray"
        )

        self.status_var.set(
            "ทำงานอยู่ใน System Tray"
        )

        return True

    def show_window(self):

        try:

            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()

            self.log(
                "เปิดหน้าต่าง AutoScale Manager"
            )

        except Exception:
            pass

    def start_hidden_if_requested(self):

        self.start_hidden_after_id = None

        if self.real_exit:
            return

        if not self.start_hidden_var.get():
            return

        if self.hide_to_tray():

            self.log(
                "Start Hidden → System Tray"
            )

    # ========================================================
    # CLOSE
    # ========================================================

    def on_close(self):

        if self.real_exit:
            return

        action = (
            self.close_action_var.get()
        )

        if action == "tray":

            self.hide_to_tray()

        else:

            self.real_exit_program()

    def real_exit_program(self):

        if self.real_exit:
            return

        self.real_exit = True

        logger.info(
            "กำลังปิด AutoScale Manager..."
        )

        # Cancel scheduled callbacks.
        for attr in (
            "refresh_after_id",
            "start_monitor_after_id",
            "start_hidden_after_id"
        ):

            after_id = getattr(
                self,
                attr,
                None
            )

            if after_id:

                try:

                    self.root.after_cancel(
                        after_id
                    )

                except Exception:
                    pass

                setattr(
                    self,
                    attr,
                    None
                )

        # Stop monitor and restore.
        try:

            self.engine.stop(
                restore=self.restore_exit_var.get()
            )

        except Exception as e:

            logger.exception(
                "Shutdown restore error: %s",
                e
            )

        # Stop tray.
        try:

            if self.tray_icon:

                icon = self.tray_icon

                self.tray_icon = None

                icon.stop()

        except Exception as e:

            logger.exception(
                "Tray stop error: %s",
                e
            )

        # Save final config.
        self.config[
            "close_action"
        ] = self.close_action_var.get()

        self.config[
            "auto_start_monitor"
        ] = self.auto_monitor_var.get()

        self.config[
            "start_with_windows"
        ] = self.start_windows_var.get()

        self.config[
            "start_hidden_to_tray"
        ] = self.start_hidden_var.get()

        self.config[
            "restore_on_exit"
        ] = self.restore_exit_var.get()

        self.config[
            "normal_scale"
        ] = self.normal_scale_var.get()

        self.config[
            "monitor"
        ] = self.monitor_var.get()

        try:

            save_config(
                self.config
            )

        except Exception:
            pass

        try:

            self.root.destroy()

        except Exception:
            pass


# ============================================================
# APPLICATION DIALOG
# ============================================================

class AppDialog:

    def __init__(
        self,
        parent,
        title,
        app=None
    ):

        self.result = None

        self.window = tk.Toplevel(
            parent
        )

        self.window.title(
            title
        )

        self.window.geometry(
            "620x360"
        )

        self.window.resizable(
            False,
            False
        )

        self.window.transient(
            parent
        )

        self.window.grab_set()

        self.path_var = tk.StringVar(
            value=(
                app.get(
                    "path",
                    ""
                )
                if app
                else ""
            )
        )

        self.exe_var = tk.StringVar(
            value=(
                app.get(
                    "exe",
                    ""
                )
                if app
                else ""
            )
        )

        self.scale_var = tk.StringVar(
            value=(
                app.get(
                    "scale",
                    "100%"
                )
                if app
                else "100%"
            )
        )

        self.priority_var = tk.StringVar(
            value=str(
                app.get(
                    "priority",
                    100
                )
                if app
                else 100
            )
        )

        self.enabled_var = tk.BooleanVar(
            value=(
                app.get(
                    "enabled",
                    True
                )
                if app
                else True
            )
        )

        self.create_gui()

        self.window.protocol(
            "WM_DELETE_WINDOW",
            self.cancel
        )

    def create_gui(self):

        frame = ttk.Frame(
            self.window,
            padding=20
        )

        frame.pack(
            fill="both",
            expand=True
        )

        frame.columnconfigure(
            1,
            weight=1
        )

        ttk.Label(
            frame,
            text="โปรแกรม:"
        ).grid(
            row=0,
            column=0,
            sticky="w",
            pady=8
        )

        path_entry = ttk.Entry(
            frame,
            textvariable=self.path_var
        )

        path_entry.grid(
            row=0,
            column=1,
            sticky="ew",
            pady=8,
            padx=10
        )

        ttk.Button(
            frame,
            text="เลือก...",
            command=self.browse
        ).grid(
            row=0,
            column=2,
            pady=8
        )

        ttk.Label(
            frame,
            text="Process EXE:"
        ).grid(
            row=1,
            column=0,
            sticky="w",
            pady=8
        )

        ttk.Entry(
            frame,
            textvariable=self.exe_var
        ).grid(
            row=1,
            column=1,
            columnspan=2,
            sticky="ew",
            pady=8,
            padx=10
        )

        ttk.Label(
            frame,
            text="Scale:"
        ).grid(
            row=2,
            column=0,
            sticky="w",
            pady=8
        )

        ttk.Combobox(
            frame,
            textvariable=self.scale_var,
            values=SCALE_OPTIONS,
            state="readonly",
            width=15
        ).grid(
            row=2,
            column=1,
            sticky="w",
            pady=8,
            padx=10
        )

        ttk.Label(
            frame,
            text="Priority:"
        ).grid(
            row=3,
            column=0,
            sticky="w",
            pady=8
        )

        ttk.Entry(
            frame,
            textvariable=self.priority_var,
            width=15
        ).grid(
            row=3,
            column=1,
            sticky="w",
            pady=8,
            padx=10
        )

        ttk.Label(
            frame,
            text="เลขน้อย = สำคัญกว่า"
        ).grid(
            row=3,
            column=2,
            sticky="w"
        )

        ttk.Checkbutton(
            frame,
            text="เปิดใช้งานรายการนี้",
            variable=self.enabled_var
        ).grid(
            row=4,
            column=0,
            columnspan=3,
            sticky="w",
            pady=12
        )

        button_frame = ttk.Frame(
            frame
        )

        button_frame.grid(
            row=6,
            column=0,
            columnspan=3,
            pady=(25, 0)
        )

        ttk.Button(
            button_frame,
            text="บันทึก",
            command=self.save
        ).pack(
            side="left",
            padx=5
        )

        ttk.Button(
            button_frame,
            text="ยกเลิก",
            command=self.cancel
        ).pack(
            side="left",
            padx=5
        )

        ttk.Label(
            frame,
            text=(
                "ตัวอย่าง: C:\\Program Files\\App\\app.exe"
            ),
            foreground="#666666"
        ).grid(
            row=7,
            column=0,
            columnspan=3,
            pady=(15, 0)
        )

    def browse(self):

        path = filedialog.askopenfilename(
            title="เลือกไฟล์โปรแกรม",
            filetypes=[
                (
                    "Executable",
                    "*.exe"
                ),
                (
                    "All files",
                    "*.*"
                )
            ]
        )

        if not path:
            return

        self.path_var.set(
            path
        )

        self.exe_var.set(
            Path(path).name
        )

    def save(self):

        path = (
            self.path_var.get()
            .strip()
        )

        exe = (
            self.exe_var.get()
            .strip()
        )

        if not exe and path:

            exe = Path(path).name

        if not exe:

            messagebox.showerror(
                "ข้อมูลไม่ครบ",
                "กรุณาระบุ Process EXE"
            )

            return

        try:

            priority = int(
                self.priority_var.get()
            )

        except Exception:

            messagebox.showerror(
                "Priority",
                "Priority ต้องเป็นตัวเลข"
            )

            return

        if priority < 0:

            messagebox.showerror(
                "Priority",
                "Priority ต้องไม่ติดลบ"
            )

            return

        scale = (
            self.scale_var.get()
        )

        if scale not in SCALE_OPTIONS:

            messagebox.showerror(
                "Scale",
                "กรุณาเลือก Scale ที่ถูกต้อง"
            )

            return

        self.result = {
            "id": uuid.uuid4().hex,
            "exe": exe,
            "path": path,
            "scale": scale,
            "priority": priority,
            "enabled": (
                self.enabled_var.get()
            )
        }

        self.window.destroy()

    def cancel(self):

        self.result = None

        self.window.destroy()


# ============================================================
# MAIN
# ============================================================

def main():

    global SINGLE_INSTANCE

    if os.name != "nt":

        print(
            "AutoScale Manager รองรับ Windows เท่านั้น"
        )

        return

    # --------------------------------------------------------
    # Single instance
    # --------------------------------------------------------

    SINGLE_INSTANCE = SingleInstance(
        "Global\\AutoScaleManager_v4_0"
    )

    if SINGLE_INSTANCE.already_running:

        restored = restore_existing_window()

        if not restored:

            # Existing process may still be creating its Tk window.
            # Give it a moment and try once more.
            import time
            time.sleep(0.25)

            restore_existing_window()

        SINGLE_INSTANCE.close()

        return

    # --------------------------------------------------------
    # Tk
    # --------------------------------------------------------

    root = tk.Tk()

    try:

        style = ttk.Style()

        if "vista" in style.theme_names():

            style.theme_use(
                "vista"
            )

    except Exception:
        pass

    app = AutoScaleManager(
        root
    )

    # Keep reference alive.
    root._autoscale_manager = app
    root._single_instance = SINGLE_INSTANCE

    root.mainloop()


if __name__ == "__main__":
    main()

