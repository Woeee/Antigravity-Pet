#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Multi-source Antigravity session & real-time model quota tracker for Antigravity Pet.

Features & Optimizations:
- Auto-discovers the active Antigravity Language Server across restarts via
  ~/.gemini/antigravity/daemon/hub_*.json (verifying live PID via Win32 OpenProcess).
- Uses 127.0.0.1 + persistent HTTP/1.1 Keep-Alive (http.client.HTTPConnection) for <6ms RPCs.
- Detects 'waiting' user-input / permission states (CORTEX_STEP_STATUS_WAITING on root or child
  subagents, ask_question tool calls, RequestFeedback plan reviews) to display a yellow '!' badge.
- Prevents premature intermediate chimes in Antigravity's multi-stage execution by tracking active
  child subagents, background tasks, continuation hooks, a 2.8s settle debounce, and 1-chime-per-turn
  deduplication.
"""

import ctypes
from ctypes import wintypes
from datetime import datetime
import http.client
import json
import os
import re
import threading
import time

HOME = os.path.expanduser("~")
AGY_DIR = os.path.join(HOME, ".gemini", "antigravity")
BRAIN_DIR = os.path.join(AGY_DIR, "brain")
PRESENCE_DIR = os.path.join(AGY_DIR, "presence")
DAEMON_DIR = os.path.join(AGY_DIR, "daemon")
STATE_DIR = os.path.join(AGY_DIR, "plugin_data", "antigravity-pet")
HOOKS_DIR = os.path.join(STATE_DIR, "hooks")
QUOTA_FILE = os.path.join(STATE_DIR, "quota_state.json")
LS_CONN_FILE = os.path.join(STATE_DIR, "ls_conn.json")
MANUAL_STOP_FILE = os.path.join(STATE_DIR, "manual_stopped.json")

USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
BG_TASK_START_RE = re.compile(r"Tool is running as a background task with task id:\s*([A-Za-z0-9_-]+/task-\d+)")
BG_TASK_DONE_RE = re.compile(r'(?:sender=|Task id\\?\s*\\?")([A-Za-z0-9_-]+/task-\d+)')

COMPLETION_SETTLE_SEC = 2.8
BG_TASK_MAX_AGE_SEC = 1200.0  # 20-minute safety cap for unmonitored background tasks

TOOL_STATUS_LABELS = {
    "run_command": "正在执行终端命令",
    "read_file": "正在读取文件",
    "write_file": "正在创建文件",
    "edit_file": "正在修改代码",
    "search_web": "正在搜索网页",
    "invoke_subagent": "正在协作调度子智能体",
    "send_message": "正在与子智能体同步",
    "run_workflow": "正在运行工作流",
    "search_marketplace": "正在检索插件市场",
    "ask_question": "等待你选择或输入回答",
}

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_kernel32 = ctypes.windll.kernel32 if os.name == "nt" else None

_ls_cache = {"address": "", "token": "", "pid": 0, "checked_at": 0.0}
_http_lock = threading.Lock()
_http_conn = None
_http_conn_addr = ""

_transcript_cache = {}
_hook_file_cache = {}
_last_hook_prune_ts = 0.0


def ensure_dirs():
    if not os.path.isdir(HOOKS_DIR):
        os.makedirs(HOOKS_DIR, exist_ok=True)


def is_pid_alive(pid):
    if not pid or int(pid) <= 0:
        return False
    if _kernel32 is None:
        return True
    h = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = wintypes.DWORD(0)
        if _kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
            return code.value == _STILL_ACTIVE
        return False
    finally:
        _kernel32.CloseHandle(h)


def _parse_iso_ts(val, default_ts=0.0):
    if not val or not isinstance(val, str):
        return default_ts
    try:
        return datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp()
    except Exception:
        return default_ts


def _discover_live_daemon_hub():
    """Find the newest active Antigravity Language Server from ~/.gemini/antigravity/daemon/hub_*.json."""
    if not os.path.isdir(DAEMON_DIR):
        return "", "", 0
    candidates = []
    try:
        for entry in os.scandir(DAEMON_DIR):
            if entry.is_file() and entry.name.startswith("hub_") and entry.name.endswith(".json"):
                try:
                    candidates.append((entry.stat().st_mtime, entry.path))
                except OSError:
                    pass
    except OSError:
        return "", "", 0

    candidates.sort(reverse=True)
    for _mtime, path in candidates[:8]:
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                d = json.load(f)
            pid = int(d.get("pid") or 0)
            port = int(d.get("httpPort") or 0)
            tok = d.get("csrfToken") or ""
            if port > 0 and tok and is_pid_alive(pid):
                return f"127.0.0.1:{port}", tok, pid
        except Exception:
            continue
    return "", "", 0


def _close_http_conn():
    global _http_conn, _http_conn_addr
    if _http_conn is not None:
        try:
            _http_conn.close()
        except Exception:
            pass
    _http_conn = None
    _http_conn_addr = ""


def invalidate_ls_cache():
    _ls_cache["checked_at"] = 0.0
    _ls_cache["address"] = ""
    _ls_cache["token"] = ""
    _ls_cache["pid"] = 0
    with _http_lock:
        _close_http_conn()


def get_live_ls_identity(force_discover=False):
    """Return (address, csrf_token, pid) for the active Antigravity Language Server."""
    now = time.time()
    if (
        not force_discover
        and _ls_cache["address"]
        and _ls_cache["token"]
        and (now - _ls_cache["checked_at"]) < 45.0
    ):
        if not _ls_cache["pid"] or is_pid_alive(_ls_cache["pid"]):
            return _ls_cache["address"], _ls_cache["token"], _ls_cache["pid"]

    d_addr, d_tok, d_pid = _discover_live_daemon_hub()
    if d_addr and d_tok:
        _ls_cache.update({"address": d_addr, "token": d_tok, "pid": d_pid, "checked_at": now})
        return d_addr, d_tok, d_pid

    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").replace("localhost:", "127.0.0.1:")
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    if addr and token:
        _ls_cache.update({"address": addr, "token": token, "pid": 0, "checked_at": now})
        return addr, token, 0

    if os.path.isfile(LS_CONN_FILE):
        try:
            with open(LS_CONN_FILE, "r", encoding="utf-8-sig") as f:
                d = json.load(f)
            f_addr = (d.get("address", "") or "").replace("localhost:", "127.0.0.1:")
            f_tok = d.get("token", "")
            if f_addr and f_tok:
                _ls_cache.update({"address": f_addr, "token": f_tok, "pid": 0, "checked_at": now})
                return f_addr, f_tok, 0
        except Exception:
            pass
    return "", "", 0


def load_ls_conn(force_discover=False):
    addr, token, _pid = get_live_ls_identity(force_discover=force_discover)
    return addr, token


def _ls_post_json(path, body_bytes, headers, timeout=1.2):
    """Execute a fast HTTP/1.1 Keep-Alive POST against 127.0.0.1 Language Server."""
    global _http_conn, _http_conn_addr
    for attempt in range(2):
        addr, token = load_ls_conn(force_discover=(attempt == 1))
        if not addr or not token:
            return None

        req_headers = {
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "Connection": "keep-alive",
        }
        for k, v in headers.items():
            req_headers[k] = token if v == "__TOKEN__" else v

        with _http_lock:
            try:
                if _http_conn is None or _http_conn_addr != addr:
                    _close_http_conn()
                    _http_conn = http.client.HTTPConnection(addr, timeout=timeout)
                    _http_conn_addr = addr
                else:
                    _http_conn.timeout = timeout

                _http_conn.request("POST", path, body=body_bytes, headers=req_headers)
                resp = _http_conn.getresponse()
                raw = resp.read()
                if resp.status == 200:
                    return json.loads(raw.decode("utf-8", errors="ignore"))
                _close_http_conn()
            except Exception:
                _close_http_conn()

        invalidate_ls_cache()
    return None


def clean_one_line(text, max_len=44):
    if not text:
        return ""
    text = MD_LINK_RE.sub(r"\1", text)
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("```") or s.startswith("#"):
            s = s.lstrip("#").strip()
        s = s.replace("**", "").replace("`", "").strip()
        if s:
            if len(s) > max_len:
                return s[: max_len - 1] + "…"
            return s
    return ""


def strip_json_quotes(val):
    if isinstance(val, str) and len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        try:
            return json.loads(val)
        except Exception:
            return val.strip('"')
    return str(val) if val is not None else ""


def inspect_transcript(conv_id):
    """Cached by (mtime, size): extracts live tool status, pending background tasks,
    ask_question / RequestFeedback waiting prompts, and latest user-turn key."""
    tpath = os.path.join(BRAIN_DIR, conv_id, ".system_generated", "logs", "transcript.jsonl")
    try:
        st = os.stat(tpath)
    except OSError:
        return None
    mtime = st.st_mtime
    size = st.st_size
    if size <= 0:
        return None

    cached = _transcript_cache.get(conv_id)
    if cached is not None and cached[0] == mtime and cached[1] == size:
        return cached[2]

    try:
        first_title = cached[2]["fallback_title"] if cached is not None else ""
        has_user_input = cached[2].get("has_user_input", False) if cached is not None else False
        with open(tpath, "rb") as f:
            if not first_title:
                head = f.read(min(size, 6144)).decode("utf-8", errors="ignore")
                first_nl = head.find("\n")
                first_line = head[:first_nl] if first_nl >= 0 else head
                try:
                    d0 = json.loads(first_line)
                    if d0.get("type") == "USER_INPUT":
                        has_user_input = True
                        c0 = d0.get("content", "")
                        m = USER_REQ_RE.search(c0)
                        raw_q = m.group(1) if m else c0
                        first_title = clean_one_line(raw_q, max_len=32)
                except Exception:
                    pass

            tail_offset = max(0, size - 65536)
            f.seek(tail_offset)
            tail_text = f.read().decode("utf-8", errors="ignore")

        lines = [ln for ln in tail_text.splitlines() if ln.strip()]
        if tail_offset > 0 and len(lines) > 1:
            lines = lines[1:]

        focus_status = ""
        live_status = "正在思考"
        final_answer = ""
        last_step_is_final_reply = False
        last_user_step_idx = -1
        pending_bg_tasks = {}  # task_id -> created_ts
        last_cmd_is_daemon = False
        active_ask_question = False
        awaiting_artifact_feedback = False
        has_unfinished_steps = False
        paused_for_user_question = False

        for ln in lines:
            try:
                step = json.loads(ln)
            except Exception:
                continue
            stype = step.get("type", "")
            step_ts = _parse_iso_ts(step.get("created_at"), mtime)

            if stype == "USER_INPUT":
                has_user_input = True
                last_user_step_idx = int(step.get("step_index", last_user_step_idx + 1))
                c = step.get("content", "")
                m = USER_REQ_RE.search(c)
                if m and not first_title:
                    first_title = clean_one_line(m.group(1), max_len=32)
                live_status = "正在思考"
                last_step_is_final_reply = False
                # Reset per-turn waiting & background task trackers on new user message
                pending_bg_tasks.clear()
                last_cmd_is_daemon = False
                active_ask_question = False
                awaiting_artifact_feedback = False
                paused_for_user_question = False

            elif stype == "SYSTEM_MESSAGE":
                scontent = step.get("content") or ""
                for done_tid in BG_TASK_DONE_RE.findall(scontent):
                    pending_bg_tasks.pop(done_tid, None)
                if "stopped due to server restart" in scontent:
                    pending_bg_tasks.clear()

            elif stype == "PLANNER_RESPONSE":
                tcalls = step.get("tool_calls") or []
                content = step.get("content") or ""
                active_ask_question = False
                paused_for_user_question = False
                last_cmd_is_daemon = False

                if tcalls:
                    last_step_is_final_reply = False
                    picked = ""
                    for tc in tcalls:
                        tname = tc.get("name", "")
                        targs = tc.get("args") or {}
                        if tname == "ask_question":
                            active_ask_question = True
                            picked = "等待你选择或输入回答"
                        elif tname == "update_focus":
                            foc = strip_json_quotes(targs.get("focus", ""))
                            if foc:
                                focus_status = clean_one_line(foc, 40)
                                if not active_ask_question:
                                    picked = focus_status
                        elif tname == "update_steps":
                            raw_steps = strip_json_quotes(targs.get("steps", ""))
                            try:
                                parsed_steps = json.loads(raw_steps) if isinstance(raw_steps, str) else raw_steps
                                if isinstance(parsed_steps, list):
                                    has_unfinished_steps = any(
                                        isinstance(it, dict) and it.get("status") in ("pending", "in_progress")
                                        for it in parsed_steps
                                    )
                            except Exception:
                                pass
                        elif tname == "run_command":
                            is_d = str(strip_json_quotes(targs.get("IsDaemon", ""))).lower() == "true"
                            if is_d:
                                last_cmd_is_daemon = True
                            tsum = strip_json_quotes(targs.get("toolSummary", ""))
                            if not active_ask_question:
                                picked = f"正在执行: {clean_one_line(tsum, 30)}" if tsum else "正在执行终端命令"
                        elif tname == "manage_task":
                            act = strip_json_quotes(targs.get("Action", ""))
                            tid = strip_json_quotes(targs.get("TaskId", ""))
                            if act == "kill" and tid:
                                pending_bg_tasks.pop(tid, None)
                        elif tname in ("write_file", "edit_file"):
                            am = str(targs.get("ArtifactMetadata", "")).replace(" ", "").lower()
                            if '"requestfeedback":true' in am or "'requestfeedback':true" in am:
                                awaiting_artifact_feedback = True
                            if not picked and not active_ask_question:
                                picked = TOOL_STATUS_LABELS[tname]
                        elif tname in TOOL_STATUS_LABELS and not picked and not active_ask_question:
                            picked = TOOL_STATUS_LABELS[tname]
                    live_status = picked or focus_status or "正在调用工具..."
                elif content.strip():
                    final_answer = clean_one_line(content, max_len=42)
                    last_step_is_final_reply = True
                    # Detect mid-stage pause where agent stopped to ask user to login/verify/answer
                    stripped = content.strip()
                    if has_unfinished_steps and (
                        stripped.endswith("?")
                        or stripped.endswith("？")
                        or any(kw in stripped for kw in ("请登录", "请先登录", "验证码", "CAPTCHA", "请确认", "Proceed"))
                    ):
                        paused_for_user_question = True
                else:
                    live_status = focus_status or "正在思考"
                    last_step_is_final_reply = False

            elif stype == "GENERIC":
                if step.get("status") not in ("RUNNING", "WAITING", "PENDING"):
                    active_ask_question = False
                last_step_is_final_reply = False
                live_status = focus_status or "正在思考"
                gcontent = step.get("content") or ""
                if not last_cmd_is_daemon:
                    for tid in BG_TASK_START_RE.findall(gcontent):
                        pending_bg_tasks[tid] = step_ts
                last_cmd_is_daemon = False

        now = time.time()
        active_bg_ids = [
            tid for tid, cts in pending_bg_tasks.items() if (now - cts) < BG_TASK_MAX_AGE_SEC
        ]

        waiting_reason = ""
        if active_ask_question:
            waiting_reason = "等待你选择或输入回答"
        elif awaiting_artifact_feedback and last_step_is_final_reply:
            waiting_reason = "等待你审阅方案并确认"
        elif paused_for_user_question and last_step_is_final_reply:
            waiting_reason = final_answer or "等待你的确认或输入"

        result = {
            "mtime": mtime,
            "fallback_title": first_title,
            "has_user_input": has_user_input,
            "last_user_step_idx": last_user_step_idx,
            "live_status": live_status,
            "final_answer": final_answer,
            "last_step_is_final_reply": last_step_is_final_reply,
            "has_pending_bg_task": bool(active_bg_ids),
            "active_ask_question": active_ask_question,
            "awaiting_artifact_feedback": awaiting_artifact_feedback,
            "paused_for_user_question": paused_for_user_question,
            "waiting_reason": waiting_reason,
        }
        if len(_transcript_cache) > 24:
            _transcript_cache.clear()
        _transcript_cache[conv_id] = (mtime, size, result)
        return result
    except Exception:
        return None


class SessionTracker:
    """Tracks active, waiting-for-user, and genuinely completed Antigravity conversations."""

    def __init__(self):
        ensure_dirs()
        self.sessions = {}
        self.known_baseline_idle = set()
        self._chimed_turn_keys = {}  # conv_id -> turn_key (guarantees at most 1 chime per user request!)
        self._initialized = False
        self.demo_sessions = []

    def _fetch_ls_conversations(self):
        body = _ls_post_json(
            "/product.v1.ConversationService/ListConversations",
            b'{"pageSize": 15, "includeArchived": false}',
            {"x-antigravity-csrf-token": "__TOKEN__"},
            timeout=0.9,
        )
        if body is None:
            return None
        return body.get("conversations") or []

    def _fetch_cascade_trajectories(self):
        body = _ls_post_json(
            "/exa.language_server_pb.LanguageServerService/GetAllCascadeTrajectories",
            b"{}",
            {"x-codeium-csrf-token": "__TOKEN__"},
            timeout=0.8,
        )
        if body is None:
            return None
        return body.get("trajectorySummaries") or {}

    def _inspect_live_waiting_step(self, cascade_id, step_count, is_browser_subagent=False):
        """Fetch only the last 5 steps (<2ms via stepOffset) of a RUNNING trajectory to check
        whether Antigravity is currently blocked on CORTEX_STEP_STATUS_WAITING (permission/input)."""
        if step_count <= 0:
            return False, ""
        offset = max(0, int(step_count) - 5)
        res = _ls_post_json(
            "/exa.language_server_pb.LanguageServerService/GetCascadeTrajectorySteps",
            json.dumps({"cascadeId": cascade_id, "stepOffset": offset}).encode("utf-8"),
            {"x-codeium-csrf-token": "__TOKEN__"},
            timeout=0.7,
        )
        steps = (res or {}).get("steps") or []
        for st in reversed(steps):
            s_status = st.get("status", "")
            s_type = st.get("type", "")
            if "ASK_QUESTION" in s_type and s_status in (
                "CORTEX_STEP_STATUS_WAITING",
                "CORTEX_STEP_STATUS_RUNNING",
                "CORTEX_STEP_STATUS_PENDING",
            ):
                return True, "等待你选择或输入回答"
            if s_status == "CORTEX_STEP_STATUS_WAITING":
                if is_browser_subagent:
                    return True, "等待你授权浏览器访问"
                if s_type == "CORTEX_STEP_TYPE_RUN_COMMAND":
                    return True, "等待你确认执行终端命令"
                if s_type in ("CORTEX_STEP_TYPE_CODE_ACTION", "CORTEX_STEP_TYPE_WRITE_FILE"):
                    return True, "等待你授权文件修改"
                return True, "等待你的确认或输入"
        return False, ""

    def _read_hook_states(self):
        global _last_hook_prune_ts
        out = {}
        if not os.path.isdir(HOOKS_DIR):
            return out
        now = time.time()
        do_prune = (now - _last_hook_prune_ts) > 300.0
        if do_prune:
            _last_hook_prune_ts = now
            if len(_hook_file_cache) > 32:
                _hook_file_cache.clear()

        try:
            for entry in os.scandir(HOOKS_DIR):
                if not entry.is_file() or not entry.name.endswith(".json"):
                    continue
                try:
                    mtime = entry.stat().st_mtime
                except OSError:
                    continue
                age = now - mtime
                if do_prune and age > 3600.0:
                    try:
                        os.remove(entry.path)
                        _hook_file_cache.pop(entry.path, None)
                    except OSError:
                        pass
                    continue
                if age > 120.0:
                    continue
                cached = _hook_file_cache.get(entry.path)
                if cached is not None and cached[0] == mtime:
                    d = cached[1]
                else:
                    try:
                        with open(entry.path, "r", encoding="utf-8-sig") as f:
                            d = json.load(f)
                        _hook_file_cache[entry.path] = (mtime, d)
                    except Exception:
                        continue
                cid = d.get("conversationId")
                if cid:
                    out[cid] = d
        except OSError:
            pass
        return out

    def poll(self):
        now = time.time()
        newly_completed = []

        ls_convs = self._fetch_ls_conversations()
        trajectories = self._fetch_cascade_trajectories() or {}
        hook_states = self._read_hook_states()

        # Map child/descendant subagents to their root top-level user conversation
        subagents_by_root = {}
        subagent_ids = set()
        for t_cid, t_sum in trajectories.items():
            t_meta = t_sum.get("trajectoryMetadata") or {}
            parent_cid = t_meta.get("parentConversationId") or ""
            root_cid = t_meta.get("rootConversationId") or ""
            is_sub = bool(t_meta.get("subagentSpec")) or (parent_cid and parent_cid != t_cid) or (root_cid and root_cid != t_cid)
            if is_sub:
                subagent_ids.add(t_cid)
                target_root = root_cid or parent_cid
                if target_root:
                    subagents_by_root.setdefault(target_root, []).append((t_cid, t_sum))

        observed = {}

        if ls_convs is not None:
            for c in ls_convs:
                cid = c.get("id", "")
                if not cid or cid in subagent_ids:
                    continue
                ann = c.get("annotations") or {}
                st = c.get("state") or {}
                t_sum = trajectories.get(cid) or {}

                run_state = st.get("runState", "RUN_STATE_IDLE")
                t_status = t_sum.get("status", "")
                root_running = (
                    run_state in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING")
                    or t_status in ("CASCADE_RUN_STATUS_RUNNING", "CASCADE_RUN_STATUS_CANCELLING")
                )

                # Check active child subagents (e.g. browser subagent compiling Overleaf while root is IDLE!)
                running_children = []
                for sub_cid, sub_sum in subagents_by_root.get(cid, []):
                    if sub_sum.get("status") in ("CASCADE_RUN_STATUS_RUNNING", "CASCADE_RUN_STATUS_CANCELLING") and not sub_sum.get("killed"):
                        running_children.append((sub_cid, sub_sum))

                title = (
                    (ann.get("title") or "").strip()
                    or ((t_sum.get("annotations") or {}).get("title") or "").strip()
                    or clean_one_line(st.get("summary") or t_sum.get("summary") or "", 30)
                )

                need_inspect = root_running or bool(running_children) or (cid in self.sessions)
                tinfo = inspect_transcript(cid) if need_inspect else None
                if not title and tinfo:
                    title = tinfo.get("fallback_title") or "新对话"

                # Determine turn_key so we never chime twice for the same user prompt
                turn_idx = t_sum.get("lastUserInputStepIndex")
                if turn_idx is None and tinfo is not None:
                    turn_idx = tinfo.get("last_user_step_idx", -1)
                turn_time = t_sum.get("lastUserInputTime") or ""
                turn_key = f"{turn_idx}:{turn_time}" if (turn_idx is not None or turn_time) else None

                term_reason = t_sum.get("latestExecutorTerminationReason") or ""
                hk = hook_states.get(cid) or {}
                if hk.get("terminationReason") == "USER_CANCELED" and (now - hk.get("ts", 0)) < 15.0:
                    term_reason = "EXECUTOR_TERMINATION_REASON_USER_CANCELED"

                # --- Classify exact user-visible state: 'waiting' | 'running' | 'idle' ---
                obs_state = "idle"
                live_status = (tinfo.get("live_status") if tinfo else None) or "正在思考"

                # 1. Check live CORTEX_STEP_STATUS_WAITING on root or running child subagents
                is_wait = False
                wait_msg = ""
                if root_running:
                    sc = int(t_sum.get("stepCount") or 0)
                    is_wait, wait_msg = self._inspect_live_waiting_step(cid, sc, is_browser_subagent=False)
                    if not is_wait and tinfo and tinfo.get("active_ask_question"):
                        is_wait, wait_msg = True, "等待你选择或输入回答"

                if not is_wait and running_children:
                    for sub_cid, sub_sum in running_children:
                        sub_meta = sub_sum.get("trajectoryMetadata") or {}
                        sub_spec = sub_meta.get("subagentSpec") or {}
                        is_b = sub_spec.get("typeName") == "browser"
                        sub_sc = int(sub_sum.get("stepCount") or 0)
                        w_sub, w_sub_msg = self._inspect_live_waiting_step(sub_cid, sub_sc, is_browser_subagent=is_b)
                        if w_sub:
                            is_wait, wait_msg = True, w_sub_msg
                            break

                if is_wait:
                    obs_state = "waiting"
                    live_status = wait_msg or "等待你的确认或输入"
                elif root_running:
                    obs_state = "running"
                elif running_children:
                    # Root turn paused while child subagent works -> intermediate stage, keep running!
                    obs_state = "running"
                    sub_spec = ((running_children[0][1].get("trajectoryMetadata") or {}).get("subagentSpec") or {})
                    role = clean_one_line(sub_spec.get("role") or sub_spec.get("typeName") or "子智能体", 24)
                    live_status = f"子智能体协作中: {role}"
                elif tinfo and tinfo.get("has_pending_bg_task"):
                    # Root turn ended while async background task runs -> intermediate stage, keep running!
                    obs_state = "running"
                    live_status = "后台任务运行中，等待下一阶段..."
                elif hk.get("continuationActive") and (now - hk.get("ts", 0)) < 6.0:
                    obs_state = "running"
                    live_status = "正在继续下一阶段..."
                elif tinfo and tinfo.get("waiting_reason") and cid in self.sessions:
                    # Agent stopped mid-plan (RequestFeedback=true / explicit question) waiting on user!
                    obs_state = "waiting"
                    live_status = tinfo["waiting_reason"]

                observed[cid] = {
                    "title": title or "Antigravity 会话",
                    "obs_state": obs_state,
                    "live_status": live_status,
                    "final_answer": (tinfo.get("final_answer") if tinfo else None) or "已完成",
                    "updated_at": (tinfo.get("mtime") if tinfo else now),
                    "from_ls": True,
                    "turn_key": turn_key,
                    "canceled": "USER_CANCELED" in term_reason,
                }
        else:
            # Fallback only when Language Server is unreachable (avoid aborting active sessions on 1 transient timeout)
            candidate_ids = set(hook_states.keys()) | set(self.sessions.keys())
            for cid in candidate_ids:
                if cid in subagent_ids:
                    continue
                tinfo = inspect_transcript(cid)
                if tinfo and not tinfo.get("has_user_input", False):
                    continue
                hk = hook_states.get(cid) or {}
                hk_running = (
                    hk.get("status") == "running"
                    and bool(hk.get("title"))
                    and (now - hk.get("ts", 0)) < 180
                )
                transcript_active = bool(
                    tinfo
                    and tinfo.get("has_user_input", False)
                    and (not tinfo["last_step_is_final_reply"] or tinfo.get("has_pending_bg_task"))
                    and (now - tinfo["mtime"]) < 45
                )
                obs_state = "running" if (hk_running or transcript_active) else "idle"
                if tinfo and tinfo.get("waiting_reason") and (obs_state == "running" or cid in self.sessions):
                    obs_state = "waiting"
                title = (
                    clean_one_line(hk.get("title") or "", 30)
                    or (tinfo.get("fallback_title") if tinfo else "")
                    or "Antigravity 会话"
                )
                t_idx = tinfo.get("last_user_step_idx", -1) if tinfo else -1
                observed[cid] = {
                    "title": title,
                    "obs_state": obs_state,
                    "live_status": (tinfo.get("waiting_reason") if obs_state == "waiting" and tinfo else None)
                    or (hk.get("subtitle") if hk_running and hk.get("subtitle") else None)
                    or (tinfo.get("live_status") if tinfo else "正在思考"),
                    "final_answer": (tinfo.get("final_answer") if tinfo else "") or "已完成",
                    "updated_at": tinfo["mtime"] if tinfo else now,
                    "from_ls": False,
                    "turn_key": f"{t_idx}:" if t_idx >= 0 else None,
                    "canceled": hk.get("status") == "canceled",
                }

        # Short 4s PreInvocation bridge right after user hits Enter on a brand-new chat
        for cid, hk in hook_states.items():
            if cid in subagent_ids:
                continue
            age = now - hk.get("ts", 0)
            if cid in observed:
                if age <= 6.0 and hk.get("status") == "running" and hk.get("subtitle") and observed[cid]["obs_state"] == "running":
                    if observed[cid]["live_status"] == "正在思考":
                        observed[cid]["live_status"] = hk["subtitle"]
            elif (
                hk.get("status") == "running"
                and hk.get("event") == "PreInvocation"
                and bool((hk.get("title") or "").strip())
                and age <= 4.0
            ):
                tinfo = inspect_transcript(cid)
                if tinfo is not None and not tinfo.get("has_user_input", False):
                    continue
                observed[cid] = {
                    "title": clean_one_line(hk.get("title"), 30),
                    "obs_state": "running",
                    "live_status": hk.get("subtitle") or "正在思考",
                    "final_answer": "已完成",
                    "updated_at": hk.get("ts", now),
                    "from_ls": False,
                    "turn_key": None,
                    "canceled": False,
                }

        if not self._initialized:
            for cid, info in observed.items():
                if info["obs_state"] in ("running", "waiting"):
                    self.sessions[cid] = {
                        "id": cid,
                        "title": info["title"],
                        "status": info["obs_state"],
                        "subtitle": info["live_status"],
                        "updated_at": info["updated_at"],
                        "completed_at": 0.0,
                        "dismissed": False,
                        "from_ls": bool(info.get("from_ls")),
                        "_idle_since": 0.0,
                    }
                else:
                    self.known_baseline_idle.add(cid)
                    if info.get("turn_key"):
                        self._chimed_turn_keys[cid] = info["turn_key"]
            self._initialized = True
        else:
            for cid, info in observed.items():
                prev = self.sessions.get(cid)
                ostate = info["obs_state"]

                if ostate in ("running", "waiting"):
                    self.known_baseline_idle.discard(cid)
                    self.sessions[cid] = {
                        "id": cid,
                        "title": info["title"] or (prev["title"] if prev else "新对话"),
                        "status": ostate,
                        "subtitle": info["live_status"],
                        "updated_at": now,
                        "completed_at": 0.0,
                        "dismissed": False,
                        "from_ls": bool(info.get("from_ls")) or bool(prev and prev.get("from_ls")),
                        "_idle_since": 0.0,
                    }
                else:
                    # Observed as idle
                    if prev and prev["status"] in ("running", "waiting"):
                        if info.get("canceled"):
                            # User canceled execution manually -> remove cleanly without completion chime
                            self.sessions.pop(cid, None)
                            continue

                        idle_since = prev.get("_idle_since") or 0.0
                        if idle_since <= 0.0:
                            prev["_idle_since"] = now
                            continue
                        if (now - idle_since) < COMPLETION_SETTLE_SEC:
                            # Debounce inter-stage reactive wakeups before confirming final completion!
                            continue

                        prev["title"] = info["title"] or prev["title"]
                        prev["status"] = "completed"
                        prev["subtitle"] = info["final_answer"] or "已完成"
                        prev["completed_at"] = now
                        prev["updated_at"] = now
                        prev["dismissed"] = False
                        prev["_idle_since"] = 0.0

                        tkey = info.get("turn_key")
                        already_chimed = bool(tkey and self._chimed_turn_keys.get(cid) == tkey)
                        if tkey:
                            self._chimed_turn_keys[cid] = tkey
                        if not already_chimed:
                            newly_completed.append(dict(prev))
                    elif prev and prev["status"] == "completed":
                        # Keep final summary fresh if late epilogue updated text on same turn
                        if info.get("final_answer") and info["final_answer"] != "已完成":
                            prev["subtitle"] = info["final_answer"]

            # Reconcile any previously active session no longer in observed
            if ls_convs is not None:
                for cid, prev in list(self.sessions.items()):
                    if cid in observed or prev.get("status") not in ("running", "waiting"):
                        continue
                    hk = hook_states.get(cid) or {}
                    if prev.get("from_ls") and hk.get("status") == "completed":
                        tinfo = inspect_transcript(cid)
                        prev["status"] = "completed"
                        prev["subtitle"] = (tinfo.get("final_answer") if tinfo else "") or "已完成"
                        prev["completed_at"] = now
                        prev["updated_at"] = now
                        prev["dismissed"] = False
                        prev["_idle_since"] = 0.0
                        newly_completed.append(dict(prev))
                    else:
                        self.sessions.pop(cid, None)

        # Evict old dismissed sessions (>10 min)
        stale_ids = [
            cid
            for cid, s in self.sessions.items()
            if s.get("dismissed") and (now - s.get("updated_at", 0)) > 600.0
        ]
        for cid in stale_ids:
            self.sessions.pop(cid, None)

        visible = []
        for s in list(self.demo_sessions) + list(self.sessions.values()):
            if s.get("dismissed"):
                continue
            if s["status"] == "completed" and not s.get("is_demo"):
                if (now - s.get("completed_at", now)) > 120:
                    s["dismissed"] = True
                    continue
            visible.append(s)

        def sort_key(item):
            # 0: waiting on user input (yellow '!') -> always frontmost!
            # 1: just completed (<6s, green '✔')
            # 2: running
            # 3: older completed
            is_wait = item["status"] == "waiting"
            just_done = item["status"] == "completed" and (now - item.get("completed_at", 0)) < 6.0
            is_run = item["status"] == "running"
            prio = 0 if is_wait else (1 if just_done else (2 if is_run else 3))
            return (prio, -item.get("updated_at", 0))

        visible.sort(key=sort_key)
        return visible, newly_completed

    def dismiss_session(self, conv_id):
        if conv_id in self.sessions:
            self.sessions[conv_id]["dismissed"] = True
        self.demo_sessions = [d for d in self.demo_sessions if d["id"] != conv_id]

    def clear_completed(self):
        for s in self.sessions.values():
            if s["status"] == "completed":
                s["dismissed"] = True
        self.demo_sessions = [d for d in self.demo_sessions if d["status"] != "completed"]


class QuotaTracker:
    """Connects directly to Antigravity's live LanguageServerService/RetrieveUserQuotaSummary
    (auto-reconnecting across Antigravity restarts via daemon/hub_*.json) to fetch the real
    remaining percentages in exact order:
      1. Gemini 5-Hour      (Google Light Blue #7cb8fa)
      2. Gemini Weekly      (Google Light Blue #7cb8fa)
      3. Claude/GPT 5-Hour  (Anthropic Orange  #e3967a)
      4. Claude/GPT Weekly  (Anthropic Orange  #e3967a)
    """

    GOOGLE_BLUE = "#7cb8fa"
    ANTHROPIC_ORANGE = "#e3967a"

    def __init__(self):
        ensure_dirs()
        self.cached = self._load_cache()
        self._last_fetch = 0.0

    def _load_cache(self):
        if os.path.isfile(QUOTA_FILE):
            try:
                with open(QUOTA_FILE, "r", encoding="utf-8-sig") as f:
                    d = json.load(f)
                if "gemini-5h" in d and "gemini-weekly" in d:
                    return d
            except Exception:
                pass
        return {
            "gemini-5h": 100,
            "gemini-weekly": 100,
            "3p-5h": 100,
            "3p-weekly": 100,
            "live": False,
            "ts": 0.0,
        }

    def _save_cache(self):
        try:
            with open(QUOTA_FILE, "w", encoding="utf-8") as f:
                json.dump(self.cached, f, indent=2)
        except Exception:
            pass

    def fetch_live_quota(self, force=False, min_interval=25.0):
        now = time.time()
        if not force and (now - self._last_fetch) < min_interval:
            return False
        self._last_fetch = now

        data = _ls_post_json(
            "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary",
            b"{}",
            {"x-codeium-csrf-token": "__TOKEN__"},
            timeout=2.2,
        )
        if not data:
            return False

        groups = (data.get("response") or data).get("groups") or []
        parsed = {}
        for grp in groups:
            for b in grp.get("buckets") or []:
                bid = b.get("bucketId", "")
                frac = b.get("remainingFraction")
                if bid and frac is not None:
                    parsed[bid] = max(0, min(100, int(round(float(frac) * 100.0))))
        if parsed:
            changed = False
            for k in ("gemini-5h", "gemini-weekly", "3p-5h", "3p-weekly"):
                if k in parsed and self.cached.get(k) != parsed[k]:
                    self.cached[k] = parsed[k]
                    changed = True
            was_live = self.cached.get("live")
            self.cached["live"] = True
            self.cached["ts"] = now
            if changed or not was_live:
                self._save_cache()
            return True
        return False

    def get_four_circles(self, force_refresh=False, min_interval=25.0):
        self.fetch_live_quota(force=force_refresh, min_interval=min_interval)
        return [
            {
                "key": "gemini-5h",
                "pct": int(self.cached.get("gemini-5h", 100)),
                "color": self.GOOGLE_BLUE,
            },
            {
                "key": "gemini-weekly",
                "pct": int(self.cached.get("gemini-weekly", 100)),
                "color": self.GOOGLE_BLUE,
            },
            {
                "key": "3p-5h",
                "pct": int(self.cached.get("3p-5h", 100)),
                "color": self.ANTHROPIC_ORANGE,
            },
            {
                "key": "3p-weekly",
                "pct": int(self.cached.get("3p-weekly", 100)),
                "color": self.ANTHROPIC_ORANGE,
            },
        ]

    def update_from_settings_text(self, raw_text):
        pcts = [int(x) for x in re.findall(r"(\d{1,3})\s*%", raw_text)]
        if len(pcts) < 4:
            return False
        self.cached["gemini-weekly"] = max(0, min(100, pcts[0]))
        self.cached["gemini-5h"] = max(0, min(100, pcts[1]))
        self.cached["3p-weekly"] = max(0, min(100, pcts[2]))
        self.cached["3p-5h"] = max(0, min(100, pcts[3]))
        self.cached["ts"] = time.time()
        self._save_cache()
        return True
