#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Antigravity Pet (桌面小宠物：草芽 & 小布丁) for Google Antigravity.

Features:
1. Stateful fine-pixel sprout pet:
   - Active conversation -> carries Apple Silver MacBook (Apple logo) over & types
   - Standing idle & working -> natural ~3s open-eye / quick blink animation
   - 5 minutes with no new Q&A -> goes to sleep on the muted warm-gray sofa (eyes closed)
2. Long pill status bar above head:
   - Bold conversation title on top, live status / final summary below
   - Multi-session collapsed by default; expands after 1.0s mouse hover
   - Completion chime + green checkmark circle (✔) on completed bubble
3. Minimalist 4 quota rings below pet on single-click (live RetrieveUserQuotaSummary data):
   - Left-to-right: [Gemini 5h, Gemini Weekly, Claude/GPT 5h, Claude/GPT Weekly]
   - Google light blue (#5ca4f6) for first 2, Anthropic orange (#d97757) for last 2
   - Thick ring stroke, centered numbers only, NO sub-labels, NO bottom bubble
   - Second click or 5.0s inactivity auto-retracts; double-click opens Antigravity main window
4. Always-on-top except fullscreen games; minimal text-only right-click menu & tray toggle
"""

import ctypes
from ctypes import wintypes
import gc
import json
import os
import random
import subprocess
import sys
import threading
import time
import winsound

from PyQt5.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QThread,
    QTimer,
    pyqtProperty,
    pyqtSignal,
)
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from session_tracker import (
    MANUAL_STOP_FILE,
    QuotaTracker,
    SessionTracker,
    STATE_DIR,
    ensure_dirs,
    get_live_ls_identity,
    is_pid_alive,
    load_ls_conn,
)
from uia_jump import focus_conversation_in_antigravity

PLUGIN_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
PLUGIN_DIR_NAME = os.path.basename(PLUGIN_DIR)
ASSETS_DIR = os.path.join(PLUGIN_DIR, "assets")
SKINS_DIR = os.path.join(ASSETS_DIR, "skins")
SPRITES_DIR = os.path.join(ASSETS_DIR, "sprites")
CHIME_WAV = os.path.join(ASSETS_DIR, "complete.wav")
LOGO_PNG = os.path.join(ASSETS_DIR, "logo.png")
SETTINGS_FILE = os.path.join(STATE_DIR, "pet_settings.json")
HEARTBEAT_FILE = os.path.join(STATE_DIR, "pet_heartbeat.json")
CMD_FILE = os.path.join(STATE_DIR, "pet_cmd.json")

SOFA_IDLE_SECONDS = 300.0  # 5 minutes without new Q&A before sleeping on sofa


def discover_skins():
    """Auto-discover all skins installed under assets/skins/<skin_id>/ for easy extensibility."""
    skins = []
    if os.path.isdir(SKINS_DIR):
        for entry in os.scandir(SKINS_DIR):
            if not entry.is_dir():
                continue
            meta_path = os.path.join(entry.path, "skin.json")
            meta = {}
            if os.path.isfile(meta_path):
                try:
                    with open(meta_path, "r", encoding="utf-8-sig") as f:
                        meta = json.load(f)
                except Exception:
                    meta = {}
            sid = meta.get("id") or entry.name
            avatar = os.path.join(entry.path, "avatar.png")
            if not os.path.isfile(avatar):
                avatar = os.path.join(entry.path, "stand_0.png")
            tray = os.path.join(entry.path, "tray.png")
            if not os.path.isfile(tray):
                tray = avatar
            skins.append(
                {
                    "id": sid,
                    "name": meta.get("name") or sid,
                    "order": int(meta.get("order", 99)),
                    "dir": entry.path,
                    "avatar": avatar,
                    "tray": tray,
                }
            )
    skins.sort(key=lambda s: (s["order"], s["id"]))
    if not skins:
        skins.append({"id": "sprout", "name": "草芽", "order": 1, "dir": SPRITES_DIR, "avatar": LOGO_PNG, "tray": LOGO_PNG})
    return skins


def build_crisp_tray_icon(icon_path):
    """Build a multi-size full-bleed QIcon so Windows taskbar renders the tray pet big & sharp."""
    pm = QPixmap(icon_path)
    if pm.isNull():
        return QIcon()
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64):
        icon.addPixmap(pm.scaled(sz, sz, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    return icon


# ---------------------------------------------------------------------------
# Win32 Helpers: Fullscreen Game Detection, Topmost Z-Order & App Activation
# ---------------------------------------------------------------------------
user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SW_RESTORE = 9
SW_SHOW = 5
MONITOR_DEFAULTTONEAREST = 2
GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_EX_TOPMOST = 0x00000008
QUNS_BUSY = 2
QUNS_RUNNING_D3D_FULL_SCREEN = 3
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


def trim_working_set():
    """Ask Windows to reclaim one-time startup/Qt initialization pages from physical RAM."""
    try:
        h = kernel32.GetCurrentProcess()
        kernel32.SetProcessWorkingSetSize(h, ctypes.c_size_t(-1), ctypes.c_size_t(-1))
    except Exception:
        pass


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


_cached_agy_pid = 0


def get_cached_agy_pid():
    return _cached_agy_pid


def is_antigravity_running():
    """O(1) cached PID check (<0.005ms); falls back to Toolhelp32Snapshot only when cached PID exits."""
    global _cached_agy_pid
    if _cached_agy_pid and is_pid_alive(_cached_agy_pid):
        return True

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE or not snap:
        return True  # Fail-safe: do not exit on transient API error
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                if pe.szExeFile.lower() == "antigravity.exe":
                    _cached_agy_pid = int(pe.th32ProcessID)
                    return True
                if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                    break
        _cached_agy_pid = 0
        return False
    except Exception:
        return True
    finally:
        kernel32.CloseHandle(snap)


def is_session_locked():
    """Return True when Windows is on the Winlogon Lock Screen / UAC secure desktop so animation can pause."""
    try:
        hdesk = user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
        if not hdesk:
            return True
        try:
            buf = ctypes.create_unicode_buffer(64)
            needed = wintypes.DWORD(0)
            if user32.GetUserObjectInformationW(hdesk, 2, buf, ctypes.sizeof(buf), ctypes.byref(needed)):
                return buf.value.lower() == "winlogon"
            return False
        finally:
            user32.CloseDesktop(hdesk)
    except Exception:
        return False


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def get_process_exe_name(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not hproc:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
    finally:
        kernel32.CloseHandle(hproc)
    return ""


def get_window_class(hwnd):
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def is_fullscreen_game_active(own_hwnd):
    """Detect D3D/Vulkan exclusive fullscreen games AND borderless fullscreen games/apps."""
    try:
        fg = user32.GetForegroundWindow()
        fg_exe = get_process_exe_name(fg) if fg and fg != int(own_hwnd) else ""
        fg_cls = get_window_class(fg) if fg and fg != int(own_hwnd) else ""

        # Ignore Windows desktop shell, taskbar, and Antigravity itself
        shell_classes = (
            "Progman",
            "WorkerW",
            "Shell_TrayWnd",
            "Shell_SecondaryTrayWnd",
            "XamlExplorerHostIslandWindow",
            "NotifyIconOverflowWindow",
        )
        ignored_exes = (
            "explorer.exe",
            "antigravity.exe",
            "searchhost.exe",
            "shellexperiencehost.exe",
            "startmenuexperiencehost.exe",
            "applicationframehost.exe",
            "lockapp.exe",
        )

        quns = ctypes.c_int(0)
        if shell32.SHQueryUserNotificationState(ctypes.byref(quns)) == 0:
            # Exclusive D3D fullscreen game (note: do NOT trigger on QUNS_BUSY alone, because
            # Wallpaper Engine / dual-monitor video / presentation mode sets QUNS_BUSY globally
            # even when the user clicks a small normal window!)
            if quns.value == QUNS_RUNNING_D3D_FULL_SCREEN and fg and fg != int(own_hwnd):
                if fg_exe not in ignored_exes and fg_cls not in shell_classes:
                    return True

        if not fg or fg == int(own_hwnd):
            return False
        if fg_cls in shell_classes or fg_exe in ignored_exes:
            return False

        wrect = wintypes.RECT()
        if not user32.GetWindowRect(fg, ctypes.byref(wrect)):
            return False

        hmon_fg = user32.MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST)
        if not hmon_fg:
            return False
        # Multi-monitor friendly: only hide if the fullscreen game/app is on the SAME monitor as the pet!
        hmon_pet = user32.MonitorFromWindow(int(own_hwnd), MONITOR_DEFAULTTONEAREST)
        if hmon_pet and hmon_fg != hmon_pet:
            return False

        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(hmon_fg, ctypes.byref(mi)):
            return False

        # Any non-shell foreground window covering the entire monitor (including taskbar area)
        # is a fullscreen game / borderless fullscreen game / fullscreen media app.
        # If the user uses an auto-hidden taskbar (rcWork == rcMonitor), require borderless style
        # (no WS_CAPTION) so normal maximized windows do not false-positive.
        tol = 2
        covers_monitor = (
            wrect.left <= mi.rcMonitor.left + tol
            and wrect.top <= mi.rcMonitor.top + tol
            and wrect.right >= mi.rcMonitor.right - tol
            and wrect.bottom >= mi.rcMonitor.bottom - tol
        )
        if covers_monitor:
            has_visible_taskbar = (
                abs(mi.rcMonitor.bottom - mi.rcWork.bottom) > 6
                or abs(mi.rcMonitor.top - mi.rcWork.top) > 6
                or abs(mi.rcMonitor.left - mi.rcWork.left) > 6
                or abs(mi.rcMonitor.right - mi.rcWork.right) > 6
            )
            if has_visible_taskbar:
                return True
            style = user32.GetWindowLongW(fg, GWL_STYLE)
            if not (style & WS_CAPTION):
                return True
    except Exception:
        pass
    return False


def apply_topmost_state(hwnd, topmost, force=False):
    ihwnd = int(hwnd)
    if not force:
        ex = user32.GetWindowLongW(ihwnd, GWL_EXSTYLE)
        currently_top = bool(ex & WS_EX_TOPMOST)
        if currently_top == bool(topmost):
            return
    flag = HWND_TOPMOST if topmost else HWND_NOTOPMOST
    user32.SetWindowPos(ihwnd, flag, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


_cached_agy_hwnd = 0


def activate_antigravity_main_window():
    global _cached_agy_hwnd
    target = 0
    if _cached_agy_hwnd and user32.IsWindow(_cached_agy_hwnd) and user32.IsWindowVisible(_cached_agy_hwnd):
        if get_process_exe_name(_cached_agy_hwnd) == "antigravity.exe":
            target = _cached_agy_hwnd

    if not target:
        found_hwnds = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_cb(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                if user32.GetWindowTextLengthW(hwnd) > 0:
                    if get_process_exe_name(hwnd) == "antigravity.exe":
                        wrect = wintypes.RECT()
                        user32.GetWindowRect(hwnd, ctypes.byref(wrect))
                        area = max(0, wrect.right - wrect.left) * max(0, wrect.bottom - wrect.top)
                        if area > 40000:
                            found_hwnds.append((area, hwnd))
            return True

        user32.EnumWindows(enum_cb, 0)
        if found_hwnds:
            found_hwnds.sort(reverse=True)
            target = found_hwnds[0][1]
            _cached_agy_hwnd = target

    if target:
        user32.ShowWindow(target, SW_RESTORE if user32.IsIconic(target) else SW_SHOW)

        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            user32.BringWindowToTop(target)
            user32.SetForegroundWindow(target)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        return target

    candidates = [
        os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Antigravity.lnk"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\run_antigravity_proxy.bat"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\antigravity\Antigravity.exe"),
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                os.startfile(path)
                return 0
            except Exception:
                subprocess.Popen(["cmd", "/c", "start", "", path], shell=False)
                return 0
    return 0


def jump_to_antigravity_conversation(conv_id, title):
    """Bring Antigravity to front immediately (<1ms) and switch to the specific conversation
    in a background thread (so the desktop pet UI never blocks)."""
    hwnd = activate_antigravity_main_window()
    if hwnd and title:
        threading.Thread(
            target=focus_conversation_in_antigravity,
            args=(hwnd, title),
            daemon=True,
        ).start()


# ---------------------------------------------------------------------------
# Background Polling Worker (Event-driven sleep + adaptive backoff -> ~0% idle CPU)
# ---------------------------------------------------------------------------
class PollWorker(QThread):
    state_updated = pyqtSignal(list, list, list)

    def __init__(self, session_tracker, quota_tracker):
        super().__init__()
        self.session_tracker = session_tracker
        self.quota_tracker = quota_tracker
        self._stop_evt = threading.Event()
        self._wake_evt = threading.Event()
        self._force_quota = True
        self._pet_visible = True
        self._quota_active = False
        self._session_locked = False

    def stop(self):
        self._stop_evt.set()
        self._wake_evt.set()

    def set_hint(self, visible=None, quota_active=None, locked=None):
        if visible is not None:
            self._pet_visible = bool(visible)
        if quota_active is not None:
            self._quota_active = bool(quota_active)
        if locked is not None:
            self._session_locked = bool(locked)

    def request_quota_refresh(self):
        self._force_quota = True
        self._wake_evt.set()

    def run(self):
        last_sig = None
        while not self._stop_evt.is_set():
            is_active = False
            try:
                sessions, newly_done = self.session_tracker.poll()
                is_active = any(s["status"] in ("running", "waiting") for s in sessions)
                force = self._force_quota or bool(newly_done)
                self._force_quota = False
                # Poll quota every 25s when rings are visible/pinned, 60s when hidden
                q_interval = 25.0 if (self._pet_visible and self._quota_active) else 60.0
                circles = self.quota_tracker.get_four_circles(force_refresh=force, min_interval=q_interval)

                # Only emit Qt signal & repaint when data actually changed!
                sig = (
                    tuple((s["id"], s["title"], s["status"], s["subtitle"]) for s in sessions),
                    tuple((c["key"], c["pct"]) for c in circles),
                    bool(newly_done),
                )
                if sig != last_sig or newly_done:
                    last_sig = sig
                    self.state_updated.emit(sessions, newly_done, circles)
            except Exception:
                pass

            # Adaptive sleep: 1.5s active/waiting, 3.0s idle, 5.0s hidden, 10.0s when Windows screen is locked
            if self._session_locked:
                interval = 10.0
            else:
                interval = 1.5 if is_active else (3.0 if self._pet_visible else 5.0)
            self._wake_evt.wait(timeout=interval)
            self._wake_evt.clear()


# ---------------------------------------------------------------------------
# Apple iOS-Style Toggle Switch & 3-Switch Right-Click Control Popover
# ---------------------------------------------------------------------------
class AppleToggleSwitch(QWidget):
    """Smooth iOS/Apple-Alarm pill toggle switch: green (#34c759) when ON, gray when OFF."""

    toggled = pyqtSignal(bool)

    def __init__(self, checked=True, parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        self._pos = 1.0 if self._checked else 0.0
        self.setFixedSize(40, 22)
        self.setCursor(Qt.PointingHandCursor)

        self._anim = QPropertyAnimation(self, b"thumbPos", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    @pyqtProperty(float)
    def thumbPos(self):
        return self._pos

    @thumbPos.setter
    def thumbPos(self, v):
        self._pos = v
        self.update()

    def isChecked(self):
        return self._checked

    def setChecked(self, val, animate=True):
        val = bool(val)
        if val == self._checked:
            return
        self._checked = val
        if animate:
            self._anim.stop()
            self._anim.setStartValue(self._pos)
            self._anim.setEndValue(1.0 if val else 0.0)
            self._anim.start()
        else:
            self._pos = 1.0 if val else 0.0
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setChecked(not self._checked, animate=True)
            self.toggled.emit(self._checked)
            event.accept()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = h / 2.0

        # Interpolate track color: OFF (#d3d5da) -> ON (Apple iOS Green #34c759)
        t = max(0.0, min(1.0, self._pos))
        cr = int(211 + (52 - 211) * t)
        cg = int(213 + (199 - 213) * t)
        cb = int(218 + (89 - 218) * t)

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(cr, cg, cb))
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), r, r)

        # Circular white thumb with subtle Apple shadow
        pad = 2.0
        td = h - pad * 2.0
        tx = pad + t * (w - td - pad * 2.0)
        p.setBrush(QColor(0, 0, 0, 26))
        p.drawEllipse(QRectF(tx, pad + 0.8, td, td))
        p.setBrush(QColor(255, 255, 255))
        p.drawEllipse(QRectF(tx, pad, td, td))


class SkinAvatarChip(QWidget):
    """Larger, left-aligned minimalist avatar selector chip (38x38) with hover name tooltip."""

    clicked = pyqtSignal(str)

    def __init__(self, skin_info, selected=False, parent=None):
        super().__init__(parent)
        self.skin_id = skin_info["id"]
        self._selected = bool(selected)
        self._hovered = False
        self.setFixedSize(38, 38)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(skin_info.get("name", self.skin_id))
        pm = QPixmap(skin_info.get("avatar", ""))
        self._pm = pm.scaled(30, 30, Qt.KeepAspectRatio, Qt.SmoothTransformation) if not pm.isNull() else QPixmap()

    def setSelected(self, val):
        val = bool(val)
        if val != self._selected:
            self._selected = val
            self.update()

    def enterEvent(self, _e):
        self._hovered = True
        self.update()

    def leaveEvent(self, _e):
        self._hovered = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.skin_id)
            event.accept()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)

        if self._selected:
            p.setBrush(QColor(255, 255, 255, 245))
            p.setPen(QPen(QColor(52, 199, 89), 1.9))
        elif self._hovered:
            p.setBrush(QColor(0, 0, 0, 14))
            p.setPen(QPen(QColor(40, 42, 46, 26), 1.0))
        else:
            p.setBrush(QColor(0, 0, 0, 7))
            p.setPen(QPen(QColor(40, 42, 46, 14), 1.0))
        p.drawRoundedRect(rect, 9.5, 9.5)

        if not self._pm.isNull():
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            px = (self.width() - self._pm.width()) // 2
            py = (self.height() - self._pm.height()) // 2
            p.drawPixmap(px, py, self._pm)


class PetControlPopover(QWidget):
    """OCD-aligned near-square Apple-style control card anchored at bottom-right of pet:
    - Exact 90% opacity (alpha=230), pixel-symmetric margins
    - 3 iOS switches: 提示音 / 模型用量 / 桌面宠物
    - Left-aligned larger avatar switcher strip (hover tooltips: 草芽 / 小布丁)
    """

    def __init__(self, pet):
        super().__init__(None)
        self.pet = pet
        self.setWindowFlags(
            Qt.Popup
            | Qt.FramelessWindowHint
            | Qt.NoDropShadowWindowHint
            | Qt.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedWidth(186)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(21, 20, 21, 20)
        outer.setSpacing(11)

        self.sw_sound = self._add_row(outer, "提示音", pet.sound_enabled, pet._on_switch_sound)
        self.sw_quota = self._add_row(outer, "模型用量", pet.quota_pinned, pet._on_switch_quota_pinned)
        self.sw_pet = self._add_row(outer, "桌面宠物", pet.isVisible() and not pet._hiding_pending, pet._on_switch_pet_power)

        div = QWidget(self)
        div.setFixedHeight(1)
        div.setStyleSheet("background-color: rgba(40, 42, 46, 22);")
        outer.addWidget(div)

        skin_row = QHBoxLayout()
        skin_row.setContentsMargins(0, 1, 0, 0)
        skin_row.setSpacing(0)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self.skin_chips = {}
        cols = 3
        for idx, sk in enumerate(pet.skins):
            chip = SkinAvatarChip(sk, selected=(sk["id"] == pet.current_skin_id), parent=self)
            chip.clicked.connect(self._on_pick_skin)
            grid.addWidget(chip, idx // cols, idx % cols)
            self.skin_chips[sk["id"]] = chip
        skin_row.addLayout(grid)
        skin_row.addStretch(1)
        outer.addLayout(skin_row)

        self.adjustSize()

    def _on_pick_skin(self, skin_id):
        self.pet.set_skin(skin_id)
        self.sync_states()

    def _add_row(self, parent_layout, label_text, initial_state, callback):
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        lbl = QLabel(label_text, self)
        lbl.setFont(QFont("Microsoft YaHei UI", 9, QFont.Normal))
        lbl.setStyleSheet("color: #2c2e33; background: transparent;")
        sw = AppleToggleSwitch(checked=initial_state, parent=self)
        sw.toggled.connect(callback)
        row.addWidget(lbl)
        row.addStretch(1)
        row.addWidget(sw)
        parent_layout.addLayout(row)
        return sw

    def sync_states(self):
        self.sw_sound.setChecked(self.pet.sound_enabled, animate=False)
        self.sw_quota.setChecked(self.pet.quota_pinned, animate=False)
        self.sw_pet.setChecked(self.pet.isVisible() and not self.pet._hiding_pending, animate=False)
        for sid, chip in self.skin_chips.items():
            chip.setSelected(sid == self.pet.current_skin_id)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(8.0, 8.0, self.width() - 16.0, self.height() - 16.0)

        # Smooth rounded-only ambient shadow well inside transparent margin (zero rectangular edge)
        for dy, spread, alpha in ((2.5, 3.5, 10), (1.2, 1.5, 16)):
            srect = rect.adjusted(-spread, -spread + dy, spread, spread + dy)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(24, 26, 30, alpha))
            p.drawRoundedRect(srect, 13.0 + spread, 13.0 + spread)

        # Exact 90% opacity (alpha = round(255 * 0.90) = 230)
        p.setBrush(QColor(248, 248, 247, 230))
        p.setPen(QPen(QColor(40, 42, 46, 22), 1.0))
        p.drawRoundedRect(rect, 13.0, 13.0)


# ---------------------------------------------------------------------------
# Main Transparent Desktop Pet Overlay Widget
# ---------------------------------------------------------------------------
class SproutDesktopPet(QWidget):
    CANVAS_W = 356
    CANVAS_H = 432
    PET_SIZE = 116
    PET_X = (CANVAS_W - PET_SIZE) // 2  # 120
    PET_Y = 238

    def __init__(self):
        super().__init__()
        ensure_dirs()
        # Clear any prior manual stop marker since user/system just started the pet
        try:
            if os.path.isfile(MANUAL_STOP_FILE):
                os.remove(MANUAL_STOP_FILE)
        except Exception:
            pass

        self.settings = self._load_settings()
        self.session_tracker = SessionTracker()
        self.quota_tracker = QuotaTracker()

        self.setWindowTitle("Antigravity Pet")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setFixedSize(self.CANVAS_W, self.CANVAS_H)

        # Discover all installed skins & load selected skin's sprites
        self.skins = discover_skins()
        saved_skin = self.settings.get("skin", self.skins[0]["id"])
        valid_ids = {s["id"] for s in self.skins}
        self.current_skin_id = saved_skin if saved_skin in valid_ids else self.skins[0]["id"]
        self.sprites = self._load_sprites(self.current_skin_id)
        self.pose = "stand"          # stand | sofa | carry | work | happy
        self.frame_idx = 0
        self.pose_until = 0.0
        self.sound_enabled = self.settings.get("sound_enabled", True)
        self.quota_pinned = self.settings.get("quota_pinned", False)
        self._hiding_pending = False
        self._user_hidden = False
        self._hidden_for_fullscreen = False
        self._agy_missing_ticks = 0
        self.forced_idle_mode = None  # None (default: 5min auto sofa) | "stand" | "sofa"
        self.last_qa_ts = time.time()
        self._was_working = False

        # Natural 5-8s random eye-blink timing (active in stand & work poses; sofa stays closed)
        now = time.time()
        self._next_blink_ts = now + random.uniform(5.0, 8.0)
        self._blink_end_ts = 0.0

        # Delayed hide timer (0.75s after turning off '桌面宠物' switch -> hide display, stay in tray!)
        self.delayed_hide_timer = QTimer(self)
        self.delayed_hide_timer.setSingleShot(True)
        self.delayed_hide_timer.setInterval(750)
        self.delayed_hide_timer.timeout.connect(self._finish_hide_to_tray)

        # Apple-style 3-switch right-click popover
        self.control_popover = None

        # Bubbles state
        self.visible_sessions = []
        self.bubbles_expanded = False
        self.bubble_rects = []
        self.bubble_union_rect = QRectF()
        self.hovered_bubble_id = None
        self.hovered_close_id = None

        self.expand_hover_timer = QTimer(self)
        self.expand_hover_timer.setSingleShot(True)
        self.expand_hover_timer.setInterval(300)
        self.expand_hover_timer.timeout.connect(self._expand_bubbles)

        self.collapse_leave_timer = QTimer(self)
        self.collapse_leave_timer.setSingleShot(True)
        self.collapse_leave_timer.setInterval(3000)
        self.collapse_leave_timer.timeout.connect(self._collapse_bubbles)

        # Minimalist 4 Quota Rings state
        self.quota_circles = self.quota_tracker.get_four_circles(force_refresh=False)
        self.quota_visible = bool(self.quota_pinned)
        self._quota_anim_val = 1.0 if self.quota_pinned else 0.0
        self.circle_hit_rects = []

        self.quota_anim = QPropertyAnimation(self, b"quotaAnimVal", self)
        self.quota_anim.setDuration(160)
        self.quota_anim.setEasingCurve(QEasingCurve.OutCubic)

        self.quota_hide_timer = QTimer(self)
        self.quota_hide_timer.setSingleShot(True)
        self.quota_hide_timer.setInterval(5000)
        self.quota_hide_timer.timeout.connect(self.hide_quota_circles)

        # Single-click vs Double-click vs Drag disambiguation
        self._press_global = None
        self._press_win = None
        self._dragging = False
        self._pressed_on_pet = False
        self.single_click_timer = QTimer(self)
        self.single_click_timer.setSingleShot(True)
        self.single_click_timer.setInterval(220)
        self.single_click_timer.timeout.connect(self._on_confirmed_single_click)

        # Cached fonts (avoid recreating QFont/QFontMetrics on every paintEvent)
        self._font_title = QFont("Microsoft YaHei UI", 9, QFont.Bold)
        self._font_sub = QFont("Microsoft YaHei UI", 8, QFont.Normal)
        self._font_badge = QFont("Microsoft YaHei UI", 8, QFont.Bold)
        self._font_num = QFont("Segoe UI", 11, QFont.DemiBold)
        self._fm_title = QFontMetrics(self._font_title)
        self._fm_sub = QFontMetrics(self._font_sub)
        self._fm_badge = QFontMetrics(self._font_badge)

        # Dirty-rect & offscreen QPixmap caches (avoid full 356x432 repaint + vector re-rasterization)
        self._pet_dirty_rect = QRect(self.PET_X - 8, self.PET_Y - 4, self.PET_SIZE + 16, self.PET_SIZE + 12)
        self._last_drawn_pm = None
        self._quota_cache_pm = None
        self._quota_cache_key = None
        self._session_locked = False

        # Adaptive animation timer (240ms working / 480ms standing / 800ms sofa / paused when hidden)
        self._cur_anim_ms = 260
        self.anim_timer = QTimer(self)
        self.anim_timer.setInterval(self._cur_anim_ms)
        self.anim_timer.timeout.connect(self._tick_animation)
        self.anim_timer.start()

        # Dedicated single-shot blink timer (crisp 180ms blink every 5-8s without needing high FPS!)
        self.blink_timer = QTimer(self)
        self.blink_timer.setSingleShot(True)
        self.blink_timer.timeout.connect(self._on_blink_tick)
        self._blink_active = False
        self._schedule_next_blink()

        # Housekeeping: slower 2.0s interval + mtime-cached config check + 15s heartbeat
        self._is_topmost = True
        self._hk_tick_count = 0
        self._last_hb_ts = 0.0
        self._last_hb_state = None
        self._cfg_mtime_cache = -1.0
        self._cfg_disabled_cache = False
        self.housekeeping_timer = QTimer(self)
        self.housekeeping_timer.setInterval(2000)
        self.housekeeping_timer.timeout.connect(self._tick_housekeeping)
        self.housekeeping_timer.start()

        # Demo sequence timer (for MCP demo action)
        self._demo_step = 0
        self.demo_timer = QTimer(self)
        self.demo_timer.timeout.connect(self._tick_demo)

        self._restore_or_place_default()
        self._setup_tray_icon()

        self.worker = PollWorker(self.session_tracker, self.quota_tracker)
        self.worker.set_hint(visible=True, quota_active=self.quota_pinned)
        self.worker.state_updated.connect(self._on_state_updated)
        self.worker.start()
        self._write_heartbeat(force=True)

        # Reclaim one-time Qt startup memory pages 3s after launch
        QTimer.singleShot(3000, self._reclaim_memory)

    @pyqtProperty(float)
    def quotaAnimVal(self):
        return self._quota_anim_val

    @quotaAnimVal.setter
    def quotaAnimVal(self, val):
        self._quota_anim_val = val
        if val <= 0.01 and not self.quota_visible:
            self.circle_hit_rects = []
        self.update()

    # --- Asset, Skin & Settings Helpers ---
    def _get_skin_info(self, skin_id):
        for s in self.skins:
            if s["id"] == skin_id:
                return s
        return self.skins[0]

    def _load_sprites(self, skin_id=None):
        info = self._get_skin_info(skin_id or self.current_skin_id)
        sdir = info["dir"]
        out = {}
        spec = (
            ("stand", 3),
            ("stand_blink", 1),
            ("sofa", 4),
            ("carry", 2),
            ("work", 4),
            ("work_blink", 1),
            ("happy", 2),
        )
        for name, count in spec:
            frames = []
            for i in range(count):
                p = os.path.join(sdir, f"{name}_{i}.png")
                pm = QPixmap(p)
                if not pm.isNull() and (pm.width() != self.PET_SIZE or pm.height() != self.PET_SIZE):
                    pm = pm.scaled(self.PET_SIZE, self.PET_SIZE, Qt.KeepAspectRatio, Qt.FastTransformation)
                frames.append(pm)
            out[name] = frames
        return out

    def set_skin(self, skin_id):
        valid_ids = {s["id"] for s in self.skins}
        if skin_id not in valid_ids:
            return False
        self.current_skin_id = skin_id
        self.sprites = self._load_sprites(skin_id)
        self.frame_idx = 0
        self._save_settings()
        # Update system tray icon to match the active pet character (full-bleed large tray icon)
        if self.tray:
            tr = self._get_skin_info(skin_id).get("tray", LOGO_PNG)
            if os.path.isfile(tr):
                self.tray.setIcon(build_crisp_tray_icon(tr))
        self.update()
        return True

    def _load_settings(self):
        if os.path.isfile(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, "r", encoding="utf-8-sig") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def _save_settings(self):
        self.settings["x"] = self.x()
        self.settings["y"] = self.y()
        self.settings["sound_enabled"] = self.sound_enabled
        self.settings["quota_pinned"] = self.quota_pinned
        self.settings["skin"] = self.current_skin_id
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, indent=2)
        except Exception:
            pass

    def _restore_or_place_default(self):
        screen = QApplication.primaryScreen().availableGeometry()
        x = self.settings.get("x")
        y = self.settings.get("y")
        if isinstance(x, int) and isinstance(y, int):
            x = max(screen.left() - 60, min(screen.right() - self.CANVAS_W + 60, x))
            y = max(screen.top() - 60, min(screen.bottom() - self.CANVAS_H + 80, y))
            self.move(x, y)
        else:
            self.move(screen.right() - self.CANVAS_W - 28, screen.bottom() - self.CANVAS_H + 20)

    def reset_position(self):
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - self.CANVAS_W - 28, screen.bottom() - self.CANVAS_H + 20)
        self._save_settings()

    # --- System Tray (Resident Process Control: Show/Hide & Only Manual Quit) ---
    def _setup_tray_icon(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = None
            return
        tr = self._get_skin_info(self.current_skin_id).get("tray", LOGO_PNG)
        icon_path = tr if os.path.isfile(tr) else LOGO_PNG
        icon = build_crisp_tray_icon(icon_path) if os.path.isfile(icon_path) else self.style().standardIcon(self.style().SP_ComputerIcon)
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Antigravity Pet")
        self._tray_menu = self._build_minimal_menu(for_tray=True)
        self._tray_menu.aboutToShow.connect(self._sync_tray_menu_text)
        self.tray.setContextMenu(self._tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _sync_tray_menu_text(self):
        if hasattr(self, "_act_tray_vis") and self._act_tray_vis is not None:
            self._act_tray_vis.setText("隐藏桌面宠物" if self.isVisible() else "显示桌面宠物")

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.toggle_visibility()
        elif reason == QSystemTrayIcon.DoubleClick:
            activate_antigravity_main_window()

    def _reclaim_memory(self):
        gc.collect()
        trim_working_set()

    def _schedule_next_blink(self):
        self.blink_timer.start(int(random.uniform(5000, 8000)))

    def _on_blink_tick(self):
        if not self.isVisible() or self._session_locked or self.pose not in ("stand", "work"):
            self._blink_active = False
            self._schedule_next_blink()
            return
        if not self._blink_active:
            self._blink_active = True
            self._blink_end_ts = time.time() + 0.19
            self.update(self._pet_dirty_rect)
            self.blink_timer.start(190)
        else:
            self._blink_active = False
            self._blink_end_ts = 0.0
            self.update(self._pet_dirty_rect)
            self._schedule_next_blink()

    def _sync_anim_rate(self):
        if not self.isVisible() or self._session_locked:
            if self.anim_timer.isActive():
                self.anim_timer.stop()
            return
        want_ms = 240 if self.pose in ("work", "carry", "happy") else (800 if self.pose == "sofa" else 480)
        if want_ms != self._cur_anim_ms:
            self._cur_anim_ms = want_ms
            self.anim_timer.setInterval(want_ms)
        if not self.anim_timer.isActive():
            self.anim_timer.start()

    def toggle_visibility(self):
        self.delayed_hide_timer.stop()
        self._hiding_pending = False
        if self.isVisible():
            self._user_hidden = True
            if self.control_popover and self.control_popover.isVisible():
                self.control_popover.hide()
            self.hide()
            self.anim_timer.stop()
            self.worker.set_hint(visible=False)
            self._reclaim_memory()
        else:
            self._user_hidden = False
            self._hidden_for_fullscreen = False
            self.show()
            apply_topmost_state(self.winId(), True, force=True)
            self.worker.set_hint(visible=True)
            self._sync_anim_rate()
        self._sync_tray_menu_text()

    def _finish_hide_to_tray(self):
        self._hiding_pending = False
        self._user_hidden = True
        if self.control_popover and self.control_popover.isVisible():
            self.control_popover.hide()
        self.hide()
        self.anim_timer.stop()
        self.worker.set_hint(visible=False)
        self._reclaim_memory()
        self._sync_tray_menu_text()

    # --- State, Blink & 5-Minute Sofa Sleep Machine ---
    def _play_completion_chime(self):
        if not self.sound_enabled:
            return
        try:
            if os.path.isfile(CHIME_WAV):
                winsound.PlaySound(CHIME_WAV, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            else:
                winsound.MessageBeep(winsound.MB_OK)
        except Exception:
            pass

    def _enter_pose(self, new_pose):
        """Central pose transition handler: auto-retracts quota rings when dozing on sofa,
        and restores pinned quota rings when waking up."""
        if new_pose == self.pose:
            return
        old_pose = self.pose
        self.pose = new_pose
        self.frame_idx = 0
        if new_pose == "sofa":
            # Auto-retract bottom quota rings & trim idle pages when dozing on the sofa!
            self.hide_quota_circles(force=True)
            self._reclaim_memory()
        elif old_pose == "sofa" and self.quota_pinned:
            # Restore pinned quota rings upon waking up from the sofa
            self.show_quota_circles(temporary=False)

    def _on_state_updated(self, sessions, newly_completed, circles):
        now = time.time()
        self.visible_sessions = sessions
        self.quota_circles = circles

        is_active = any(s["status"] in ("running", "waiting") for s in sessions)
        is_typing = any(s["status"] == "running" for s in sessions)

        if is_active or newly_completed:
            self.last_qa_ts = now

        # ONLY play chime & happy bounce on genuine final completion!
        if newly_completed:
            self._play_completion_chime()
            if not is_active:
                self._enter_pose("happy")
                self.pose_until = now + 2.4

        if is_active and not self._was_working:
            self._enter_pose("carry")
            self.pose_until = now + 0.85
        elif not is_active and self._was_working and not newly_completed:
            self._enter_pose("stand")

        # When waiting for user input (and no other session is typing), stop typing & look calmly at user
        if is_active and not is_typing and self.pose == "work":
            self.frame_idx = 0

        self._was_working = is_active

        if len(sessions) <= 1 and self.bubbles_expanded:
            self.bubbles_expanded = False

        self._sync_anim_rate()
        if self.isVisible():
            self.update()

    def _tick_animation(self):
        if not self.isVisible():
            self.anim_timer.stop()
            return
        now = time.time()
        is_active = any(s["status"] in ("running", "waiting") for s in self.visible_sessions)
        is_typing = any(s["status"] == "running" for s in self.visible_sessions)

        if is_active:
            if self.pose == "carry":
                if now >= self.pose_until:
                    self._enter_pose("work")
            elif self.pose != "work":
                self._enter_pose("work")
        else:
            if self.pose == "happy":
                if now >= self.pose_until:
                    self._enter_pose("stand")
            elif self.forced_idle_mode == "sofa":
                self._enter_pose("sofa")
            elif self.forced_idle_mode == "stand":
                self._enter_pose("stand")
            else:
                if (now - self.last_qa_ts) >= SOFA_IDLE_SECONDS:
                    self._enter_pose("sofa")
                else:
                    self._enter_pose("stand")

        self._sync_anim_rate()
        frames = self.sprites.get(self.pose) or self.sprites["stand"]
        if self.pose == "work" and not is_typing:
            # Waiting for user confirmation/input -> pause typing animation & gaze steadily at user
            self.frame_idx = 0
        else:
            self.frame_idx = (self.frame_idx + 1) % max(1, len(frames))

        has_thinking_dots = any(
            s["status"] == "running" and (s.get("subtitle") or "正在思考") == "正在思考"
            for s in self.visible_sessions
        )
        cur_pm = self._current_sprite_pixmap()
        if has_thinking_dots:
            self._last_drawn_pm = cur_pm
            self.update()
        elif cur_pm is not self._last_drawn_pm:
            self._last_drawn_pm = cur_pm
            self.update(self._pet_dirty_rect)

    def _write_heartbeat(self, force=False):
        now = time.time()
        cur_state = (self.current_skin_id, self.pose, len(self.visible_sessions), self._is_topmost, self.isVisible())
        if not force and cur_state == self._last_hb_state and (now - self._last_hb_ts) < 15.0:
            return
        self._last_hb_ts = now
        self._last_hb_state = cur_state
        try:
            with open(HEARTBEAT_FILE, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "pid": os.getpid(),
                        "ts": now,
                        "skin": self.current_skin_id,
                        "pose": self.pose,
                        "sessions": len(self.visible_sessions),
                        "topmost": self._is_topmost,
                        "visible": self.isVisible(),
                    },
                    f,
                )
        except Exception:
            pass

    def _is_plugin_disabled(self):
        cfg_path = os.path.expanduser(r"~\.gemini\config\config.json")
        try:
            mtime = os.path.getmtime(cfg_path)
        except OSError:
            return False
        if mtime == self._cfg_mtime_cache:
            return self._cfg_disabled_cache
        self._cfg_mtime_cache = mtime
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            plugins_cfg = cfg.get("plugins") or {}
            entry = (
                plugins_cfg.get(PLUGIN_DIR_NAME)
                or plugins_cfg.get("antigravity-pet")
                or plugins_cfg.get("sprout-pet")
            )
            self._cfg_disabled_cache = isinstance(entry, dict) and entry.get("enabled") is False
        except Exception:
            self._cfg_disabled_cache = False
        return self._cfg_disabled_cache

    def _process_ipc_command(self):
        if not os.path.isfile(CMD_FILE):
            return
        try:
            with open(CMD_FILE, "r", encoding="utf-8-sig") as f:
                cmd = json.load(f)
            os.remove(CMD_FILE)
        except Exception:
            try:
                os.remove(CMD_FILE)
            except Exception:
                pass
            return

        action = cmd.get("action", "")
        if action == "set_skin":
            self.set_skin(cmd.get("skin", "sprout"))
        elif action == "set_pose":
            mode = cmd.get("mode", "auto")
            if mode == "auto":
                self.forced_idle_mode = None
            elif mode in ("stand", "sofa"):
                self.forced_idle_mode = mode
                if not self._was_working:
                    self._enter_pose(mode)
        elif action == "show_quota":
            if not self.isVisible():
                self._user_hidden = False
                self._hidden_for_fullscreen = False
                self.show()
                self._sync_anim_rate()
            self.show_quota_circles()
        elif action == "show":
            self._user_hidden = False
            self._hidden_for_fullscreen = False
            self.show()
            apply_topmost_state(self.winId(), True, force=True)
            self._sync_anim_rate()
        elif action == "hide":
            self._user_hidden = True
            self.hide()
            self.anim_timer.stop()
        elif action == "demo":
            if not self.isVisible():
                self.show()
            self.start_demo_sequence()
        elif action == "open_main":
            activate_antigravity_main_window()
        elif action == "quit":
            self.close_pet(manual=bool(cmd.get("manual", False)))

    def _tick_housekeeping(self):
        self._hk_tick_count += 1
        # Check Antigravity.exe every 2nd tick (4s; 2 consecutive misses = 8s -> auto-exit cleanly)
        if (self._hk_tick_count % 2) == 0:
            if not is_antigravity_running():
                self._agy_missing_ticks += 1
                if self._agy_missing_ticks >= 2:
                    self.close_pet(manual=False)
                    return
            else:
                self._agy_missing_ticks = 0

        if self._is_plugin_disabled():
            self.close_pet(manual=False)
            return
        self._write_heartbeat(force=False)
        self._process_ipc_command()

        # Pause animation & slow down polling when Windows screen is locked (Win+L)
        locked = is_session_locked()
        if locked != self._session_locked:
            self._session_locked = locked
            self.worker.set_hint(locked=locked)
            self._sync_anim_rate()
        if locked:
            return

        # Fullscreen game hide/restore (completely hides pet & pauses rendering during fullscreen games!)
        if not self._user_hidden:
            fs_game = is_fullscreen_game_active(self.winId())
            if fs_game:
                if not self._hidden_for_fullscreen:
                    self._hidden_for_fullscreen = True
                    self._is_topmost = False
                    if self.control_popover and self.control_popover.isVisible():
                        self.control_popover.hide()
                    self.hide()
                    self.anim_timer.stop()
                    self.worker.set_hint(visible=False)
            else:
                if self._hidden_for_fullscreen:
                    self._hidden_for_fullscreen = False
                    self._is_topmost = True
                    self.show()
                    apply_topmost_state(self.winId(), True, force=True)
                    self.worker.set_hint(visible=True)
                    self._sync_anim_rate()
                    self.worker.set_hint(visible=True)
                    self._sync_anim_rate()
                elif self.isVisible():
                    apply_topmost_state(self.winId(), True, force=False)

    # --- Bubbles Hover Expand / Collapse ---
    def _expand_bubbles(self):
        if len(self.visible_sessions) > 1 and not self.bubbles_expanded:
            self.bubbles_expanded = True
            self.update()

    def _collapse_bubbles(self):
        if self.bubbles_expanded:
            self.bubbles_expanded = False
            self.update()

    # --- Minimalist 4 Quota Rings Toggle & Live Refresh ---
    def _refresh_quota_async(self):
        self.worker.request_quota_refresh()

    def show_quota_circles(self, temporary=True):
        self.worker.set_hint(quota_active=True)
        self._refresh_quota_async()
        self.quota_visible = True
        self.quota_anim.stop()
        self.quota_anim.setStartValue(self._quota_anim_val)
        self.quota_anim.setEndValue(1.0)
        self.quota_anim.start()
        if temporary and (not self.quota_pinned or self.pose == "sofa"):
            self.quota_hide_timer.start(5000)
        else:
            self.quota_hide_timer.stop()

    def hide_quota_circles(self, force=False):
        self.quota_hide_timer.stop()
        if self.quota_pinned and self.pose != "sofa" and not force:
            return
        self.worker.set_hint(quota_active=False)
        if not self.quota_visible and self._quota_anim_val <= 0.01:
            return
        self.quota_visible = False
        self.quota_anim.stop()
        self.quota_anim.setStartValue(self._quota_anim_val)
        self.quota_anim.setEndValue(0.0)
        self.quota_anim.start()

    def toggle_quota_circles(self):
        if self.quota_pinned and self.pose != "sofa":
            # Pinned ON (awake) -> single-click refreshes live values immediately without hiding
            self._refresh_quota_async()
            return
        if self.quota_visible:
            self.hide_quota_circles(force=True)
        else:
            self.show_quota_circles(temporary=True)

    def _on_confirmed_single_click(self):
        self.toggle_quota_circles()

    # --- Demo Mode ---
    def start_demo_sequence(self):
        self._demo_step = 0
        now = time.time()
        self.last_qa_ts = now
        self.session_tracker.demo_sessions = [
            {
                "id": "demo-1",
                "title": "你现在是什么模型",
                "status": "running",
                "subtitle": "正在思考",
                "updated_at": now + 10,
                "completed_at": 0.0,
                "dismissed": False,
                "is_demo": True,
            },
            {
                "id": "demo-2",
                "title": "重构桌面小宠物插件 UI",
                "status": "running",
                "subtitle": "正在编写代码: pet_app.py",
                "updated_at": now + 5,
                "completed_at": 0.0,
                "dismissed": False,
                "is_demo": True,
            },
        ]
        self.demo_timer.start(2600)

    def _tick_demo(self):
        self._demo_step += 1
        now = time.time()
        ds = self.session_tracker.demo_sessions
        if self._demo_step == 1 and len(ds) >= 2:
            # Stage 1: Needs user input -> yellow '!' badge, NO premature chime!
            ds[1]["status"] = "waiting"
            ds[1]["subtitle"] = "等待你确认执行终端命令"
            ds[1]["updated_at"] = now + 20
        elif self._demo_step == 2 and len(ds) >= 1:
            ds[0]["status"] = "completed"
            ds[0]["subtitle"] = "我是 Gemini 4。"
            ds[0]["completed_at"] = now
            ds[0]["updated_at"] = now + 22
            self._play_completion_chime()
        elif self._demo_step == 3 and len(ds) >= 2:
            ds[1]["status"] = "completed"
            ds[1]["subtitle"] = "已完成全部多阶段任务并连接真实额度。"
            ds[1]["completed_at"] = now
            ds[1]["updated_at"] = now + 25
            self._play_completion_chime()
            self._enter_pose("happy")
            self.pose_until = now + 2.4
        elif self._demo_step >= 6:
            self.session_tracker.demo_sessions = []
            self.demo_timer.stop()
        self.update()

    # --- Painting ---
    def pet_hit_rect(self):
        return QRectF(self.PET_X + 8, self.PET_Y + 8, self.PET_SIZE - 16, self.PET_SIZE - 12)

    def _current_sprite_pixmap(self):
        if self._blink_active or time.time() < self._blink_end_ts:
            if self.pose == "work":
                bf = self.sprites.get("work_blink")
                if bf and not bf[0].isNull():
                    return bf[0]
            elif self.pose == "stand":
                bf = self.sprites.get("stand_blink")
                if bf and not bf[0].isNull():
                    return bf[0]
        frames = self.sprites.get(self.pose) or self.sprites["stand"]
        return frames[self.frame_idx % len(frames)] if frames else None

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        # 1. Conversation Pill Bubbles Above Pet
        self._draw_session_bubbles(painter)

        # 2. Fine-Pixel Sprout Pet
        pm = self._current_sprite_pixmap()
        if pm and not pm.isNull():
            painter.save()
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(30, 35, 42, 32))
            shadow_w = 88 if self.pose == "sofa" else 56
            painter.drawEllipse(QPointF(self.CANVAS_W / 2.0, self.PET_Y + self.PET_SIZE - 10), shadow_w / 2.0, 6.0)
            painter.restore()

            painter.save()
            painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
            painter.drawPixmap(self.PET_X, self.PET_Y, pm)
            painter.restore()

        # 3. Minimalist 4 Quota Rings Below Pet (no sub-labels, no bottom bubble!)
        if self._quota_anim_val > 0.01:
            self._draw_quota_circles(painter, self._quota_anim_val)

    def _draw_pill_card(self, painter, rect, alpha_scale=1.0, is_hovered=False):
        radius = rect.height() / 2.0
        for dy, spread, a in ((4.0, 3.0, 12), (2.0, 1.2, 20)):
            srect = rect.adjusted(-spread, -spread + dy, spread, spread + dy)
            spath = QPainterPath()
            spath.addRoundedRect(srect, radius + spread, radius + spread)
            painter.fillPath(spath, QColor(28, 30, 34, int(a * alpha_scale)))

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        bg = (
            QColor(247, 247, 245, int(248 * alpha_scale))
            if is_hovered
            else QColor(243, 243, 241, int(244 * alpha_scale))
        )
        painter.fillPath(path, bg)
        painter.setPen(QPen(QColor(40, 42, 46, int(22 * alpha_scale)), 1.0))
        painter.drawPath(path)

    def _draw_session_bubbles(self, painter):
        self.bubble_rects = []
        self.bubble_union_rect = QRectF()
        if not self.visible_sessions:
            return

        pill_w = 324.0
        pill_h = 54.0
        pill_x = (self.CANVAS_W - pill_w) / 2.0
        base_bottom_y = float(self.PET_Y - 4)

        total = len(self.visible_sessions)
        title_font = self._font_title
        sub_font = self._font_sub
        badge_font = self._font_badge

        if not self.bubbles_expanded or total == 1:
            if total > 1:
                peek_count = min(2, total - 1)
                for pk in range(peek_count, 0, -1):
                    inset = pk * 8.0
                    prect = QRectF(
                        pill_x + inset,
                        base_bottom_y - pill_h - pk * 6.0,
                        pill_w - inset * 2.0,
                        pill_h,
                    )
                    self._draw_pill_card(painter, prect, alpha_scale=0.68)

            front = self.visible_sessions[0]
            frect = QRectF(pill_x, base_bottom_y - pill_h, pill_w, pill_h)
            self._draw_single_bubble_contents(
                painter, frect, front, title_font, sub_font, badge_font, extra_count=(total - 1)
            )
            self.bubble_union_rect = frect.adjusted(-6, -18 if total > 1 else -6, 6, 6)
        else:
            shown = self.visible_sessions[:4]
            gap = 7.0
            union = QRectF()
            for idx, sess in enumerate(shown):
                top_y = base_bottom_y - pill_h - idx * (pill_h + gap)
                rect = QRectF(pill_x, top_y, pill_w, pill_h)
                self._draw_single_bubble_contents(
                    painter, rect, sess, title_font, sub_font, badge_font, extra_count=0
                )
                union = rect if union.isEmpty() else union.united(rect)
            self.bubble_union_rect = union.adjusted(-8, -8, 8, 8)

    def _draw_single_bubble_contents(
        self, painter, rect, sess, title_font, sub_font, badge_font, extra_count=0
    ):
        sid = sess["id"]
        st = sess.get("status", "running")
        is_hov = sid == self.hovered_bubble_id
        is_wait = st == "waiting"
        self._draw_pill_card(painter, rect, alpha_scale=1.0, is_hovered=is_hov)

        left_x = rect.left() + 18.0
        right_limit = rect.right() - 18.0
        close_rect = None

        if st == "completed" and is_hov and extra_count == 0:
            close_rect = QRectF(rect.right() - 32.0, rect.top() + 10.0, 18.0, 18.0)
            right_limit = close_rect.left() - 6.0
            painter.save()
            painter.setPen(Qt.NoPen)
            if self.hovered_close_id == sid:
                painter.setBrush(QColor(226, 232, 240))
                painter.drawEllipse(close_rect)
            painter.setPen(QPen(QColor(100, 116, 139), 1.5))
            cx, cy = close_rect.center().x(), close_rect.center().y()
            painter.drawLine(QPointF(cx - 3.5, cy - 3.5), QPointF(cx + 3.5, cy + 3.5))
            painter.drawLine(QPointF(cx + 3.5, cy - 3.5), QPointF(cx - 3.5, cy + 3.5))
            painter.restore()

        badge_rect = None
        if extra_count > 0:
            btxt = f"+{extra_count}"
            painter.setFont(badge_font)
            bw = max(24.0, self._fm_badge.horizontalAdvance(btxt) + 12.0)
            brect = QRectF(rect.right() - bw - 14.0, rect.top() + (rect.height() - 20.0) / 2.0, bw, 20.0)
            badge_rect = brect.adjusted(-8.0, -10.0, 10.0, 10.0)
            right_limit = brect.left() - 8.0
            bpath = QPainterPath()
            bpath.addRoundedRect(brect, 10.0, 10.0)
            painter.fillPath(bpath, QColor(229, 233, 219))
            painter.setPen(QPen(QColor(122, 145, 76, 95), 1.0))
            painter.drawPath(bpath)
            painter.setPen(QColor(82, 102, 46))
            painter.drawText(brect, Qt.AlignCenter, btxt)

        title_x = left_x
        top_row_y = rect.top() + 8.0
        if st == "completed":
            # Green checkmark circle (✔) — ONLY on genuine final completion!
            chk_r = QRectF(left_x, top_row_y + 1.5, 16.0, 16.0)
            painter.save()
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(24, 168, 82))
            painter.drawEllipse(chk_r)
            pen = QPen(QColor(248, 250, 248), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            cx, cy = chk_r.left(), chk_r.top()
            painter.drawLine(QPointF(cx + 4.2, cy + 8.3), QPointF(cx + 7.0, cy + 11.2))
            painter.drawLine(QPointF(cx + 7.0, cy + 11.2), QPointF(cx + 12.0, cy + 5.3))
            painter.restore()
            title_x += 22.0
        elif is_wait:
            # Clean flat yellow exclamation circle (!) matching the green checkmark style — bubble colors unchanged!
            exc_r = QRectF(left_x, top_row_y + 1.5, 16.0, 16.0)
            painter.save()
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(232, 176, 32))
            painter.drawEllipse(exc_r)
            pen = QPen(QColor(250, 250, 248), 2.0, Qt.SolidLine, Qt.RoundCap)
            painter.setPen(pen)
            cx, cy = exc_r.left() + 8.0, exc_r.top()
            painter.drawLine(QPointF(cx, cy + 3.8), QPointF(cx, cy + 8.9))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(250, 250, 248))
            painter.drawEllipse(QPointF(cx, cy + 12.0), 1.15, 1.15)
            painter.restore()
            title_x += 22.0

        painter.setFont(title_font)
        avail_title_w = max(40, int(right_limit - title_x))
        elided_title = self._fm_title.elidedText(sess.get("title") or "新对话", Qt.ElideRight, avail_title_w)
        painter.setPen(QColor(38, 40, 44))
        painter.drawText(
            QRectF(title_x, top_row_y, avail_title_w, 20.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            elided_title,
        )

        painter.setFont(sub_font)
        avail_sub_w = max(40, int(right_limit - left_x))
        default_sub = "等待你的确认或输入" if is_wait else ("正在思考" if st == "running" else "已完成")
        sub_txt = sess.get("subtitle") or default_sub
        if st == "running" and sub_txt == "正在思考":
            dots = "." * ((self.frame_idx % 3) + 1)
            sub_txt = f"正在思考{dots}"
        elided_sub = self._fm_sub.elidedText(sub_txt, Qt.ElideRight, avail_sub_w)
        painter.setPen(QColor(122, 125, 130))
        painter.drawText(
            QRectF(left_x, rect.top() + 28.0, avail_sub_w, 19.0),
            Qt.AlignLeft | Qt.AlignVCenter,
            elided_sub,
        )

        self.bubble_rects.append((rect, sess, close_rect, badge_rect))

    def _ensure_quota_pixmap_cache(self, circles):
        dpr = max(1.0, float(self.devicePixelRatioF()))
        key = (round(dpr, 2), tuple((c["key"], int(c["pct"]), c["color"]) for c in circles))
        if self._quota_cache_pm is not None and self._quota_cache_key == key:
            return self._quota_cache_pm

        strip_w = self.CANVAS_W
        strip_h = 58
        pm = QPixmap(int(round(strip_w * dpr)), int(round(strip_h * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)

        qp = QPainter(pm)
        qp.setRenderHint(QPainter.Antialiasing, True)
        qp.setRenderHint(QPainter.TextAntialiasing, True)

        dia = 50.0
        gap = 12.0
        total_w = len(circles) * dia + (len(circles) - 1) * gap
        start_x = (strip_w - total_w) / 2.0
        cy_top = 2.0

        for idx, item in enumerate(circles):
            x = start_x + idx * (dia + gap)
            crect = QRectF(x, cy_top, dia, dia)

            qp.setPen(Qt.NoPen)
            qp.setBrush(QColor(24, 26, 30, 12))
            qp.drawEllipse(crect.adjusted(0, 1.5, 0, 2.5))
            qp.setBrush(QColor(250, 250, 249, 224))
            qp.drawEllipse(crect)

            arc_rect = crect.adjusted(5.2, 5.2, -5.2, -5.2)
            qp.setPen(QPen(QColor(228, 230, 234, 195), 6.2, Qt.SolidLine, Qt.RoundCap))
            qp.drawArc(arc_rect, 0, 360 * 16)

            pct = max(0, min(100, int(item["pct"])))
            if pct > 0:
                ring_color = "#e9c452" if pct < 20 else item["color"]
                qp.setPen(QPen(QColor(ring_color), 6.2, Qt.SolidLine, Qt.RoundCap))
                qp.drawArc(arc_rect, 90 * 16, int(-pct * 3.6 * 16))

            qp.setFont(self._font_num)
            qp.setPen(QColor(46, 48, 52))
            qp.drawText(crect, Qt.AlignCenter, str(pct))

        qp.end()
        self._quota_cache_key = key
        self._quota_cache_pm = pm
        return pm

    def _draw_quota_circles(self, painter, anim_t):
        """Blit cached HiDPI QPixmap for the 4 thick progress rings directly below the pet
        (zero vector re-rasterization per animation frame)."""
        self.circle_hit_rects = []
        circles = self.quota_circles
        if not circles:
            return

        dia = 50.0
        gap = 12.0
        total_w = len(circles) * dia + (len(circles) - 1) * gap
        start_x = (self.CANVAS_W - total_w) / 2.0
        slide_dy = (1.0 - anim_t) * -8.0
        cy_top = float(self.PET_Y + self.PET_SIZE + 8) + slide_dy

        for idx in range(len(circles)):
            x = start_x + idx * (dia + gap)
            self.circle_hit_rects.append((QRectF(x, cy_top, dia, dia), idx))

        pm = self._ensure_quota_pixmap_cache(circles)
        painter.save()
        painter.setOpacity(max(0.0, min(1.0, anim_t)))
        painter.drawPixmap(QPointF(0.0, cy_top - 2.0), pm)
        painter.restore()

    # --- Mouse Interaction ---
    def mouseMoveEvent(self, event):
        pos = QPointF(event.pos())

        if self._press_global is not None and (event.buttons() & Qt.LeftButton):
            delta = event.globalPos() - self._press_global
            if not self._dragging and delta.manhattanLength() > 5:
                self._dragging = True
                self.single_click_timer.stop()
            if self._dragging:
                self.move(self._press_win + delta)
                return

        need_update = False

        in_bubbles = not self.bubble_union_rect.isEmpty() and self.bubble_union_rect.contains(pos)
        new_hov_bubble = None
        new_hov_close = None
        for rect, sess, close_r, _badge_r in self.bubble_rects:
            if rect.contains(pos):
                new_hov_bubble = sess["id"]
                if close_r and close_r.contains(pos):
                    new_hov_close = sess["id"]
                break

        if new_hov_bubble != self.hovered_bubble_id or new_hov_close != self.hovered_close_id:
            self.hovered_bubble_id = new_hov_bubble
            self.hovered_close_id = new_hov_close
            need_update = True

        if in_bubbles:
            self.collapse_leave_timer.stop()
            if len(self.visible_sessions) > 1 and not self.bubbles_expanded and not self.expand_hover_timer.isActive():
                self.expand_hover_timer.start(300)
        else:
            self.expand_hover_timer.stop()
            if self.bubbles_expanded and not self.collapse_leave_timer.isActive():
                self.collapse_leave_timer.start(3000)

        in_circle = False
        if self.quota_visible:
            for crect, _idx in self.circle_hit_rects:
                if crect.contains(pos):
                    in_circle = True
                    self.quota_hide_timer.start(5000)
                    break

        if new_hov_close or new_hov_bubble or self.pet_hit_rect().contains(pos) or in_circle:
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.unsetCursor()

        if need_update:
            self.update()

    def leaveEvent(self, _event):
        self.expand_hover_timer.stop()
        if self.bubbles_expanded:
            self.collapse_leave_timer.start(3000)
        if self.hovered_bubble_id is not None or self.hovered_close_id is not None:
            self.hovered_bubble_id = None
            self.hovered_close_id = None
            self.update()

    def mousePressEvent(self, event):
        pos = QPointF(event.pos())
        if event.button() == Qt.LeftButton:
            for rect, sess, close_r, badge_r in self.bubble_rects:
                # 1. Clicking '+N' badge on collapsed stack -> instant 0ms expand
                if badge_r and not self.bubbles_expanded and badge_r.contains(pos):
                    self.expand_hover_timer.stop()
                    self.collapse_leave_timer.stop()
                    self.bubbles_expanded = True
                    self.update()
                    return
                # 2. Clicking '×' on completed bubble -> dismiss cleanly
                if close_r and close_r.adjusted(-3, -3, 3, 3).contains(pos):
                    self.session_tracker.dismiss_session(sess["id"])
                    self.visible_sessions = [s for s in self.visible_sessions if s["id"] != sess["id"]]
                    if len(self.visible_sessions) <= 1:
                        self.bubbles_expanded = False
                    self.update()
                    return
                # 3. Clicking bubble body (waiting / completed / running) -> jump directly to THAT conversation!
                if rect.contains(pos):
                    jump_to_antigravity_conversation(sess.get("id", ""), sess.get("title", ""))
                    return

            # Clicking the stacked peek cards above a collapsed front bubble -> instant 0ms expand
            if (
                len(self.visible_sessions) > 1
                and not self.bubbles_expanded
                and not self.bubble_union_rect.isEmpty()
                and self.bubble_union_rect.contains(pos)
            ):
                self.expand_hover_timer.stop()
                self.collapse_leave_timer.stop()
                self.bubbles_expanded = True
                self.update()
                return

            for crect, _idx in self.circle_hit_rects:
                if self.quota_visible and crect.contains(pos):
                    self.quota_hide_timer.start(5000)
                    return

            self._press_global = event.globalPos()
            self._press_win = self.pos()
            self._dragging = False
            self._pressed_on_pet = self.pet_hit_rect().contains(pos)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._press_global is not None:
            was_dragging = self._dragging
            pressed_pet = self._pressed_on_pet
            self._press_global = None
            self._dragging = False
            self._pressed_on_pet = False
            if was_dragging:
                self._save_settings()
            elif pressed_pet:
                self.single_click_timer.start(220)

    def mouseDoubleClickEvent(self, event):
        pos = QPointF(event.pos())
        if event.button() == Qt.LeftButton and self.pet_hit_rect().contains(pos):
            self.single_click_timer.stop()
            self._press_global = None
            self._dragging = False
            if not self._was_working:
                self.pose = "happy"
                self.pose_until = time.time() + 1.2
                self.update()
            activate_antigravity_main_window()

    def contextMenuEvent(self, _event):
        """Anchor the right-click popover cleanly at the user-specified bottom-right corner
        of the pet's feet (never covering the pet or top bubble; flips cleanly near screen edges)."""
        if self.control_popover is None:
            self.control_popover = PetControlPopover(self)
        self.control_popover.sync_states()
        screen = QApplication.primaryScreen().availableGeometry()

        pop_w = self.control_popover.width()
        pop_h = self.control_popover.height()
        # Visual pet silhouette box inside PET_X..PET_X+PET_SIZE, PET_Y..PET_Y+PET_SIZE
        pet_cx = self.x() + self.PET_X + self.PET_SIZE // 2
        pet_right_foot = pet_cx + 26
        pet_left_foot = pet_cx - 26
        pet_feet_y = self.y() + self.PET_Y + self.PET_SIZE - 12

        # Anchor card's top-left visual corner (offset by 8px shadow margin) at pet's bottom-right foot
        if pet_right_foot + pop_w - 8 <= screen.right():
            px = pet_right_foot - 8
        else:
            px = pet_left_foot - pop_w + 8

        if pet_feet_y + pop_h - 8 <= screen.bottom():
            py = pet_feet_y - 8
        else:
            # Near taskbar bottom edge: anchor upward from taskbar while keeping horizontal alignment
            py = screen.bottom() - pop_h - 4

        px = max(screen.left() + 4, min(screen.right() - pop_w - 4, px))
        py = max(screen.top() + 4, min(screen.bottom() - pop_h - 4, py))
        self.control_popover.move(px, py)
        self.control_popover.show()
        self.control_popover.raise_()

    def _on_switch_sound(self, checked):
        self.sound_enabled = bool(checked)
        self._save_settings()

    def _on_switch_quota_pinned(self, checked):
        self.quota_pinned = bool(checked)
        self._save_settings()
        if self.quota_pinned and self.pose != "sofa":
            self.show_quota_circles(temporary=False)
        else:
            self.hide_quota_circles(force=True)

    def _on_switch_pet_power(self, checked):
        if not checked:
            # Only hide the pet display after 0.75s; stay resident in system tray!
            self._hiding_pending = True
            self.delayed_hide_timer.start(750)
        else:
            self._hiding_pending = False
            self.delayed_hide_timer.stop()

    def _build_minimal_menu(self, for_tray=False):
        """Clean minimal system tray menu (the ONLY manual process exit)."""
        menu = QMenu(self)
        menu.setStyleSheet(
            """
            QMenu {
                background-color: #f8f8f7;
                border: 1px solid #e2e3e5;
                border-radius: 8px;
                padding: 4px;
                font-family: "Microsoft YaHei UI";
                font-size: 9pt;
                color: #2c2e33;
            }
            QMenu::item {
                padding: 5px 18px;
                border-radius: 5px;
            }
            QMenu::item:selected {
                background-color: #e9ebee;
                color: #181a1d;
            }
            QMenu::separator {
                height: 1px;
                background: #e5e6e8;
                margin: 4px 8px;
            }
            """
        )

        self._act_tray_vis = QAction("隐藏桌面宠物" if self.isVisible() else "显示桌面宠物", menu)
        self._act_tray_vis.triggered.connect(self.toggle_visibility)
        menu.addAction(self._act_tray_vis)

        act_open = QAction("打开 Antigravity", menu)
        act_open.triggered.connect(activate_antigravity_main_window)
        menu.addAction(act_open)

        menu.addSeparator()
        act_quit = QAction("退出", menu)
        act_quit.triggered.connect(lambda: self.close_pet(manual=True))
        menu.addAction(act_quit)
        return menu

    def close_pet(self, manual=False):
        if manual:
            # Record current Antigravity LS PID + main PID so hooks won't force-reopen after user explicitly chose Quit
            addr, _tok, ls_pid = get_live_ls_identity()
            is_antigravity_running()
            try:
                with open(MANUAL_STOP_FILE, "w", encoding="utf-8") as f:
                    json.dump(
                        {
                            "ls_address": addr,
                            "ls_pid": ls_pid,
                            "agy_pid": get_cached_agy_pid(),
                            "ts": time.time(),
                        },
                        f,
                    )
            except Exception:
                pass
        self._save_settings()
        self.worker.stop()
        self.worker.wait(1200)
        if self.tray:
            self.tray.hide()
        QApplication.quit()


def acquire_single_instance_mutex():
    mutex = kernel32.CreateMutexW(None, False, "Local\\AntigravitySproutDesktopPetV1")
    if kernel32.GetLastError() == 183:
        return None
    return mutex


def main():
    mutex = acquire_single_instance_mutex()
    if mutex is None:
        return 0

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    pet = SproutDesktopPet()
    pet.show()
    apply_topmost_state(pet.winId(), True)
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
