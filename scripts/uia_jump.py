#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency Windows UI Automation helper to switch Antigravity to a specific
conversation by clicking/invoking its matching entry in Antigravity's left sidebar.

Uses standard Windows COM IUIAutomation (UIAutomationCore.dll via ctypes) — no extra
pip packages required, runs on a background thread so the desktop pet UI stays 0ms-responsive.
"""

import ctypes
from ctypes import wintypes
import time

ole32 = ctypes.windll.ole32
oleaut32 = ctypes.windll.oleaut32
user32 = ctypes.windll.user32

ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
ole32.CoInitializeEx.restype = ctypes.c_long
ole32.CoUninitialize.argtypes = []
ole32.CoUninitialize.restype = None
ole32.CoCreateInstance.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.c_void_p,
    ctypes.POINTER(ctypes.c_void_p),
]
ole32.CoCreateInstance.restype = ctypes.c_long
oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
oleaut32.SysFreeString.restype = None
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL

COINIT_MULTITHREADED = 0x0
CLSCTX_INPROC_SERVER = 0x1
TREESCOPE_DESCENDANTS = 4

UIA_InvokePatternId = 10000
UIA_SelectionItemPatternId = 10010

# Interactive Chromium/Electron control types preferred over plain Text/Group
INTERACTIVE_TYPES = {
    50000,  # Button
    50005,  # Hyperlink
    50007,  # ListItem
    50011,  # MenuItem
    50019,  # TabItem
    50024,  # TreeItem
}
SEARCHABLE_TYPES = INTERACTIVE_TYPES | {
    50020,  # Text
    50026,  # Group
    50033,  # Custom
}


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(s):
    s = s.strip("{}").replace("-", "")
    d1 = int(s[0:8], 16)
    d2 = int(s[8:12], 16)
    d3 = int(s[12:16], 16)
    d4 = (ctypes.c_ubyte * 8)(*[int(s[16 + i * 2 : 18 + i * 2], 16) for i in range(8)])
    return GUID(d1, d2, d3, d4)


CLSID_CUIAutomation = _guid("{FF48DBA4-60EF-4201-AA87-54103EEF594E}")
IID_IUIAutomation = _guid("{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}")


def _vcall(ptr, slot, restype, argtypes, *args):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[slot])
    return fn(ptr, *args)


def _release(ptr):
    if ptr and ptr.value:
        try:
            _vcall(ptr, 2, ctypes.c_ulong, ())
        except Exception:
            pass


def _norm_title(s):
    if not s:
        return ""
    s = s.strip().rstrip("….").strip()
    return " ".join(s.lower().split())


def _bstr_to_str(bstr_ptr):
    if not bstr_ptr or not bstr_ptr.value:
        return ""
    try:
        return ctypes.wstring_at(bstr_ptr.value)
    finally:
        oleaut32.SysFreeString(bstr_ptr)


def _synthetic_click_restore(hwnd, cx, cy):
    """Click (cx, cy) inside verified foreground Antigravity window and immediately restore cursor."""
    if int(user32.GetForegroundWindow()) != int(hwnd):
        return False
    orig = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(orig))
    try:
        user32.SetCursorPos(int(cx), int(cy))
        time.sleep(0.015)
        # Re-verify foreground right before click
        if int(user32.GetForegroundWindow()) != int(hwnd):
            return False
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
        time.sleep(0.012)
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP
        time.sleep(0.012)
        return True
    finally:
        user32.SetCursorPos(orig.x, orig.y)


def _try_invoke_or_select(elem_ptr):
    """Try clean UIA InvokePattern (10000) or SelectionItemPattern (10010) without moving mouse."""
    pat_ptr = ctypes.c_void_p()
    hr = _vcall(
        elem_ptr,
        16,  # IUIAutomationElement::GetCurrentPattern
        ctypes.c_long,
        (ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)),
        UIA_InvokePatternId,
        ctypes.byref(pat_ptr),
    )
    if hr == 0 and pat_ptr.value:
        try:
            hr2 = _vcall(pat_ptr, 3, ctypes.c_long, ())  # IUIAutomationInvokePattern::Invoke
            if hr2 == 0:
                return True
        finally:
            _release(pat_ptr)

    pat_ptr = ctypes.c_void_p()
    hr = _vcall(
        elem_ptr,
        16,
        ctypes.c_long,
        (ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)),
        UIA_SelectionItemPatternId,
        ctypes.byref(pat_ptr),
    )
    if hr == 0 and pat_ptr.value:
        try:
            hr2 = _vcall(pat_ptr, 3, ctypes.c_long, ())  # IUIAutomationSelectionItemPattern::Select
            if hr2 == 0:
                return True
        finally:
            _release(pat_ptr)
    return False


def focus_conversation_in_antigravity(hwnd, title):
    """Locate the conversation matching `title` in Antigravity's left sidebar via UI Automation
    and invoke/click it to switch directly to that conversation. Safe no-op if not found."""
    norm_target = _norm_title(title)
    if not hwnd or not norm_target or norm_target in ("新对话", "antigravity 会话"):
        return False

    wrect = wintypes.RECT()
    if not user32.GetWindowRect(int(hwnd), ctypes.byref(wrect)):
        return False
    win_w = wrect.right - wrect.left
    win_h = wrect.bottom - wrect.top
    if win_w < 300 or win_h < 200:
        return False

    # Sidebar lives on the left side of Antigravity (below the titlebar)
    sidebar_right = wrect.left + min(440, max(260, int(win_w * 0.36)))
    header_bottom = wrect.top + 44

    hr_init = ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
    should_uninit = hr_init in (0, 1)  # S_OK or S_FALSE
    uia = ctypes.c_void_p()
    root = ctypes.c_void_p()
    cond = ctypes.c_void_p()

    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(CLSID_CUIAutomation),
            None,
            CLSCTX_INPROC_SERVER,
            ctypes.byref(IID_IUIAutomation),
            ctypes.byref(uia),
        )
        if hr != 0 or not uia.value:
            return False

        # IUIAutomation::ElementFromHandle (slot 6)
        hr = _vcall(
            uia,
            6,
            ctypes.c_long,
            (wintypes.HWND, ctypes.POINTER(ctypes.c_void_p)),
            int(hwnd),
            ctypes.byref(root),
        )
        if hr != 0 or not root.value:
            return False

        # IUIAutomation::CreateTrueCondition (slot 21)
        hr = _vcall(
            uia,
            21,
            ctypes.c_long,
            (ctypes.POINTER(ctypes.c_void_p),),
            ctypes.byref(cond),
        )
        if hr != 0 or not cond.value:
            return False

        # Chromium/Electron initializes its accessibility tree lazily on the very first UIA call;
        # retry once after 220ms if the initial tree is still warming up (<15 nodes).
        best = None  # (score, is_interactive, -area, elem_ptr, cx, cy)
        for attempt in range(2):
            arr = ctypes.c_void_p()
            # IUIAutomationElement::FindAll (slot 6)
            hr = _vcall(
                root,
                6,
                ctypes.c_long,
                (ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)),
                TREESCOPE_DESCENDANTS,
                cond,
                ctypes.byref(arr),
            )
            if hr != 0 or not arr.value:
                break

            try:
                length = ctypes.c_int(0)
                _vcall(arr, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(length))
                count = length.value
                if count < 15 and attempt == 0:
                    time.sleep(0.24)
                    continue

                # Cap scan at 1500 nodes to keep worst-case latency low
                limit = min(count, 1500)
                for i in range(limit):
                    el = ctypes.c_void_p()
                    if _vcall(arr, 4, ctypes.c_long, (ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)), i, ctypes.byref(el)) != 0 or not el.value:
                        continue

                    keep_el = False
                    try:
                        ctype = ctypes.c_int(0)
                        _vcall(el, 21, ctypes.c_long, (ctypes.POINTER(ctypes.c_int),), ctypes.byref(ctype))
                        if ctype.value not in SEARCHABLE_TYPES:
                            continue

                        rect = wintypes.RECT()
                        if _vcall(el, 43, ctypes.c_long, (ctypes.POINTER(wintypes.RECT),), ctypes.byref(rect)) != 0:
                            continue
                        rw = rect.right - rect.left
                        rh = rect.bottom - rect.top
                        # Must be a visible row strictly inside the left sidebar
                        if rw < 20 or rh < 12 or rh > 110:
                            continue
                        if rect.left < wrect.left - 4 or rect.left >= sidebar_right:
                            continue
                        if rect.right > sidebar_right + 40:
                            continue
                        if rect.top < header_bottom or rect.bottom > wrect.bottom:
                            continue

                        bstr = ctypes.c_void_p()
                        if _vcall(el, 23, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(bstr)) != 0:
                            continue
                        name = _norm_title(_bstr_to_str(bstr))
                        if not name:
                            continue

                        score = 0
                        if name == norm_target:
                            score = 3
                        elif len(norm_target) >= 4 and (name.startswith(norm_target) or norm_target.startswith(name)):
                            score = 2
                        elif len(norm_target) >= 4 and norm_target in name:
                            score = 1
                        if score == 0:
                            continue

                        is_inter = 1 if ctype.value in INTERACTIVE_TYPES else 0
                        area = rw * rh
                        cand_key = (score, is_inter, -area)
                        if best is None or cand_key > best[0]:
                            if best is not None:
                                _release(best[1])
                            cx = (rect.left + rect.right) // 2
                            cy = (rect.top + rect.bottom) // 2
                            best = (cand_key, el, cx, cy, is_inter)
                            keep_el = True
                    finally:
                        if not keep_el:
                            _release(el)
            finally:
                _release(arr)

            if best is not None or attempt == 1:
                break

        if best is not None:
            _key, best_el, cx, cy, is_inter = best
            try:
                # Try clean Invoke/Select first if interactive; fallback to cursor-restoring click
                if is_inter and _try_invoke_or_select(best_el):
                    return True
                return _synthetic_click_restore(hwnd, cx, cy)
            finally:
                _release(best_el)
        return False
    except Exception:
        return False
    finally:
        _release(cond)
        _release(root)
        _release(uia)
        if should_uninit:
            try:
                ole32.CoUninitialize()
            except Exception:
                pass
