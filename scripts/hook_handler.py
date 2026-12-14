#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fast (<35ms) synchronous lifecycle hook handler for Antigravity Pet.
Records real-time conversation status transitions & ensures the desktop pet GUI is running
(while strictly respecting manual tray '退出' for the lifetime of the current Antigravity session).
"""

import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
STATE_DIR = os.path.join(HOME, ".gemini", "antigravity", "plugin_data", "antigravity-pet")
HOOKS_DIR = os.path.join(STATE_DIR, "hooks")
LS_CONN_FILE = os.path.join(STATE_DIR, "ls_conn.json")
HEARTBEAT_FILE = os.path.join(STATE_DIR, "pet_heartbeat.json")
MANUAL_STOP_FILE = os.path.join(STATE_DIR, "manual_stopped.json")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PET_APP = os.path.join(SCRIPT_DIR, "pet_app.py")

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259


def _is_pid_alive(pid):
    if not pid or int(pid) <= 0 or os.name != "nt":
        return False
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = wintypes.DWORD(0)
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value == STILL_ACTIVE)
    finally:
        k32.CloseHandle(h)


def _is_pet_mutex_alive():
    """Zero-disk-I/O check (<0.05ms) via Win32 named mutex."""
    if os.name != "nt":
        return False
    try:
        k32 = ctypes.windll.kernel32
        h = k32.OpenMutexW(SYNCHRONIZE, False, "Local\\AntigravitySproutDesktopPetV1")
        if h:
            k32.CloseHandle(h)
            return True
    except Exception:
        pass
    return False


def ensure_pet_running():
    if _is_pet_mutex_alive():
        return

    # Respect user clicking '退出' in system tray for the entire current Antigravity instance
    if os.path.isfile(MANUAL_STOP_FILE):
        try:
            with open(MANUAL_STOP_FILE, "r", encoding="utf-8-sig") as f:
                ms = json.load(f)
            if _is_pid_alive(ms.get("ls_pid")) or _is_pid_alive(ms.get("agy_pid")):
                return
            cur_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
            if cur_addr and ms.get("ls_address") == cur_addr:
                return
        except Exception:
            pass

    try:
        if os.path.isfile(HEARTBEAT_FILE):
            with open(HEARTBEAT_FILE, "r", encoding="utf-8-sig") as f:
                hb = json.load(f)
            if (time.time() - float(hb.get("ts", 0))) < 25.0 and _is_pid_alive(hb.get("pid")):
                return
    except Exception:
        pass

    py_dir = os.path.dirname(sys.executable)
    pythonw = os.path.join(py_dir, "pythonw.exe")
    exe = pythonw if os.path.isfile(pythonw) else sys.executable
    try:
        subprocess.Popen(
            [exe, PET_APP],
            cwd=HOME,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
        )
    except Exception:
        pass


def main():
    if not os.path.isdir(HOOKS_DIR):
        os.makedirs(HOOKS_DIR, exist_ok=True)

    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    if addr and token:
        try:
            with open(LS_CONN_FILE, "w", encoding="utf-8") as f:
                json.dump({"address": addr, "token": token, "ts": time.time()}, f)
        except Exception:
            pass

    try:
        raw_bytes = sys.stdin.buffer.read()
        raw = raw_bytes.decode("utf-8", errors="replace")
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}

    cid = payload.get("conversationId", "")
    event = payload.get("hookEventName", "")
    last_input = (payload.get("lastUserInput") or "").strip()

    # SessionStart fires when opening an empty chat or spawning a background subagent (before any user prompt).
    # Never mark a session as 'running' on SessionStart; only record PreInvocation (with real user input) & Stop.
    if cid and event in ("PreInvocation", "Stop"):
        hook_file = os.path.join(HOOKS_DIR, f"{cid}.json")
        existed = os.path.isfile(hook_file)
        title = ""
        if last_input:
            title = last_input.splitlines()[0][:36]
        elif existed:
            try:
                with open(hook_file, "r", encoding="utf-8-sig") as f:
                    title = json.load(f).get("title", "")
            except Exception:
                title = ""

        if event == "PreInvocation" and title:
            try:
                with open(hook_file, "w", encoding="utf-8") as f:
                    json.dump(
                        {
                            "conversationId": cid,
                            "title": title,
                            "status": "running",
                            "subtitle": "正在思考",
                            "event": event,
                            "ts": time.time(),
                        },
                        f,
                        ensure_ascii=False,
                    )
            except Exception:
                pass
        elif event == "Stop" and existed:
            reason = payload.get("terminationReason", "")
            cont = bool(payload.get("continuationActive", False))
            if cont:
                try:
                    with open(hook_file, "w", encoding="utf-8") as f:
                        json.dump(
                            {
                                "conversationId": cid,
                                "title": title,
                                "status": "running",
                                "subtitle": "正在继续下一阶段...",
                                "event": event,
                                "continuationActive": True,
                                "terminationReason": reason,
                                "ts": time.time(),
                            },
                            f,
                            ensure_ascii=False,
                        )
                except Exception:
                    pass
            elif reason in (
                "NO_TOOL_CALL",
                "TERMINAL_STEP_TYPE",
                "INJECTED_RESPONSE",
                "ERROR",
                "USER_CANCELED",
            ):
                try:
                    with open(hook_file, "w", encoding="utf-8") as f:
                        json.dump(
                            {
                                "conversationId": cid,
                                "title": title,
                                "status": "canceled" if reason == "USER_CANCELED" else "completed",
                                "subtitle": "已取消" if reason == "USER_CANCELED" else "已完成",
                                "event": event,
                                "continuationActive": False,
                                "terminationReason": reason,
                                "ts": time.time(),
                            },
                            f,
                            ensure_ascii=False,
                        )
                except Exception:
                    pass

    ensure_pet_running()
    sys.stdout.buffer.write(b"{}\n")
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
