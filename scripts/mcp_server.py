#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ultra-lightweight Stdio MCP server for the Antigravity Pet plugin.
Uses lazy imports + Win32 working-set trimming so idle resident RAM stays minimal (~5-9 MB),
and checks the Win32 named mutex (<0.05ms) to avoid redundant pet launches.
"""

import ctypes
from ctypes import wintypes
import gc
import json
import os
import subprocess
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
STATE_DIR = os.path.join(HOME, ".gemini", "antigravity", "plugin_data", "antigravity-pet")
HOOKS_DIR = os.path.join(STATE_DIR, "hooks")
PET_APP = os.path.join(SCRIPT_DIR, "pet_app.py")
HEARTBEAT_FILE = os.path.join(STATE_DIR, "pet_heartbeat.json")
CMD_FILE = os.path.join(STATE_DIR, "pet_cmd.json")
LS_CONN_FILE = os.path.join(STATE_DIR, "ls_conn.json")
MANUAL_STOP_FILE = os.path.join(STATE_DIR, "manual_stopped.json")

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259


def _trim_self_memory():
    gc.collect()
    if os.name == "nt":
        try:
            k32 = ctypes.windll.kernel32
            k32.SetProcessWorkingSetSize(k32.GetCurrentProcess(), ctypes.c_size_t(-1), ctypes.c_size_t(-1))
        except Exception:
            pass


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


def is_pet_alive():
    hb = {}
    if os.path.isfile(HEARTBEAT_FILE):
        try:
            with open(HEARTBEAT_FILE, "r", encoding="utf-8-sig") as f:
                hb = json.load(f)
        except Exception:
            hb = {}
    if _is_pet_mutex_alive():
        return True, hb
    if hb and (time.time() - float(hb.get("ts", 0))) < 30.0 and _is_pid_alive(hb.get("pid")):
        return True, hb
    return False, {}


def _is_manually_stopped_this_session():
    if not os.path.isfile(MANUAL_STOP_FILE):
        return False
    try:
        with open(MANUAL_STOP_FILE, "r", encoding="utf-8-sig") as f:
            ms = json.load(f)
        if _is_pid_alive(ms.get("ls_pid")) or _is_pid_alive(ms.get("agy_pid")):
            return True
        addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
        if addr and ms.get("ls_address") == addr:
            return True
    except Exception:
        pass
    return False


def launch_pet(force=False):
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

    if force and os.path.isfile(MANUAL_STOP_FILE):
        try:
            os.remove(MANUAL_STOP_FILE)
        except Exception:
            pass
    elif not force and _is_manually_stopped_this_session():
        return {}

    alive, hb = is_pet_alive()
    if alive:
        if force and hb and not hb.get("visible", True):
            send_pet_cmd({"action": "show"})
        return hb

    py_dir = os.path.dirname(sys.executable)
    pythonw = os.path.join(py_dir, "pythonw.exe")
    exe = pythonw if os.path.isfile(pythonw) else sys.executable
    subprocess.Popen(
        [exe, PET_APP],
        cwd=HOME,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
    )
    for _ in range(15):
        time.sleep(0.12)
        alive, hb = is_pet_alive()
        if alive and hb:
            return hb
    return {"running": _is_pet_mutex_alive()}


def send_pet_cmd(payload):
    if not os.path.isdir(STATE_DIR):
        os.makedirs(STATE_DIR, exist_ok=True)
    with open(CMD_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f)


def _get_quota_tracker():
    if SCRIPT_DIR not in sys.path:
        sys.path.insert(0, SCRIPT_DIR)
    from session_tracker import QuotaTracker
    return QuotaTracker()


TOOLS = [
    {
        "name": "pet_status",
        "description": "Ensure the Sprout Desktop Pet is running on the Windows desktop and return its live pose, active session count, topmost state, and 4 model quota circle percentages.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "pet_control",
        "description": "Control the Antigravity Desktop Pet: switch skin ('set_skin' with skin='sprout' or 'golden_cat'), set idle pose ('auto', 'stand', 'sofa'), pop up the 4 quota circles ('show_quota'), run demo ('demo'), bring Antigravity to front ('open_main'), or restart ('restart').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["set_skin", "show_quota", "demo", "set_pose", "open_main", "restart", "quit"],
                },
                "skin": {
                    "type": "string",
                    "description": "Skin ID when action is 'set_skin' (e.g. 'sprout' or 'golden_cat').",
                },
                "mode": {
                    "type": "string",
                    "enum": ["auto", "stand", "sofa"],
                    "description": "Idle mode when action is 'set_pose'.",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "pet_calibrate_quota",
        "description": "Sync/calibrate the 4 circular model quota gauges below the desktop pet using text copied from Antigravity Settings -> Models.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "settings_text": {
                    "type": "string",
                    "description": "Text containing Gemini Models / Claude and GPT models Weekly & Five Hour Limit Remaining percentages and refresh countdowns.",
                }
            },
            "required": ["settings_text"],
        },
    },
]


def handle_call_tool(name, args):
    if name == "pet_status":
        hb = launch_pet(force=True)
        qt = _get_quota_tracker()
        circles = qt.get_four_circles(force_refresh=True)
        return {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps({"running": bool(hb), "heartbeat": hb, "quota_circles": circles}, ensure_ascii=False, indent=2),
                }
            ]
        }
    elif name == "pet_control":
        act = args.get("action", "show_quota")
        if act == "restart":
            send_pet_cmd({"action": "quit", "manual": False})
            time.sleep(0.8)
            hb = launch_pet(force=True)
            return {"content": [{"type": "text", "text": f"Restarted Sprout Desktop Pet (pid={hb.get('pid')})."}]}
        if act == "quit":
            send_pet_cmd({"action": "quit", "manual": True})
            return {"content": [{"type": "text", "text": "Closed Sprout Desktop Pet."}]}
        launch_pet(force=True)
        send_pet_cmd({"action": act, "mode": args.get("mode", "auto"), "skin": args.get("skin", "sprout")})
        return {"content": [{"type": "text", "text": f"Sent '{act}' command to Antigravity Desktop Pet."}]}
    elif name == "pet_calibrate_quota":
        qt = _get_quota_tracker()
        ok = qt.update_from_settings_text(args.get("settings_text", ""))
        launch_pet(force=True)
        send_pet_cmd({"action": "show_quota"})
        return {
            "content": [
                {
                    "type": "text",
                    "text": "Quota synced and displayed on desktop pet." if ok else "Could not find 4 percentage values in text.",
                }
            ]
        }
    return {"isError": True, "content": [{"type": "text", "text": f"Unknown tool: {name}"}]}


def main():
    try:
        launch_pet()
    except Exception:
        pass
    _trim_self_memory()

    for raw_line in sys.stdin.buffer:
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue

        method = msg.get("method", "")
        req_id = msg.get("id")

        if req_id is None:
            continue

        if method == "initialize":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "antigravity-pet-companion", "version": "1.0.0"},
                },
            }
        elif method == "ping":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {}}
        elif method == "tools/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        elif method == "tools/call":
            params = msg.get("params") or {}
            res = handle_call_tool(params.get("name", ""), params.get("arguments") or {})
            resp = {"jsonrpc": "2.0", "id": req_id, "result": res}
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }

        out_bytes = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
        sys.stdout.buffer.write(out_bytes)
        sys.stdout.buffer.flush()
        if method == "initialize":
            _trim_self_memory()


if __name__ == "__main__":
    main()
