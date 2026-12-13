# -*- coding: utf-8 -*-
"""
ComputerUse 式网页输入测试工具（Tk 可视化）
------------------------------------------------
用途：在你自己开发的网页 / 表单里，按“真人打字”的方式逐字符输入文本，
      用于前端测试（模拟用户输入、验证输入事件与防抖逻辑等）。

技术要点：
  * 逐字符发送 Windows SendInput(KEYEVENTF_UNICODE) 键盘事件，
    支持中文、emoji（自动拆分 UTF-16 代理对）；
    不用 set value，也不依赖输入法，浏览器/输入框收到的是真实按键。
  * 可调打字速度（毫秒/字符）与随机抖动（模拟真人节奏）。
  * 倒计时启动：点“开始”后工具自动隐藏，留出时间让你点中网页输入框。
  * F9 全局热键随时停止（后台隐藏窗口注册）。
  * 剪贴板模式兜底：整段文本写剪贴板 + Ctrl+V（部分网站只认 paste 事件时使用）。

依赖：仅 Python 标准库（tkinter + ctypes），无需安装第三方包。
运行：python typing_tool.py
"""

import ctypes
from ctypes import wintypes
import queue
import random
import threading
import time
import tkinter as tk
from tkinter import ttk, scrolledtext

# ----------------------------------------------------------------------------
# Win32 常量与结构
# ----------------------------------------------------------------------------
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK_CONTROL = 0x11
VK_V = 0x56
VK_RETURN = 0x0D
VK_TAB = 0x09
VK_F9 = 0x78
WM_HOTKEY = 0x0312

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# 让窗口按物理像素布局（高分屏下 UI 清晰、坐标一致）
try:
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

# 消息回调里要把 LPARAM 原样传回 DefWindowProcW，必须声明参数类型
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _INPUTUNION(ctypes.Union):
    # x64: MOUSEINPUT 为 32 字节，是联合体中最大成员；INPUT 因此为 40 字节。
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _send_input(inp):
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _char_units(ch):
    """把单字符拆成 UTF-16 码元（emoji 会变成两个代理码元）。"""
    data = ch.encode("utf-16-le", "surrogatepass")
    return [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]


def send_unicode_char(ch):
    """逐字符发送 Unicode 键盘事件（真实按键，不依赖输入法）。"""
    for unit in _char_units(ch):
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.u.ki.wVk = 0
        inp.u.ki.wScan = unit
        inp.u.ki.dwFlags = KEYEVENTF_UNICODE
        _send_input(inp)
        inp.u.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
        _send_input(inp)


def send_vk(vk):
    """发送普通虚拟键（Enter / Tab / Ctrl 等）。"""
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki.wVk = vk
    inp.u.ki.wScan = 0
    inp.u.ki.dwFlags = 0
    _send_input(inp)
    inp.u.ki.dwFlags = KEYEVENTF_KEYUP
    _send_input(inp)


def send_ctrl_v():
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki.wVk = VK_CONTROL
    inp.u.ki.dwFlags = 0
    _send_input(inp)
    time.sleep(0.02)
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki.wVk = VK_V
    inp.u.ki.dwFlags = 0
    _send_input(inp)
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki.wVk = VK_V
    inp.u.ki.dwFlags = KEYEVENTF_KEYUP
    _send_input(inp)
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki.wVk = VK_CONTROL
    inp.u.ki.dwFlags = KEYEVENTF_KEYUP
    _send_input(inp)


def set_clipboard_text(text):
    """写入剪贴板（CF_UNICODETEXT）。"""
    data = text.encode("utf-16-le") + b"\x00\x00"
    user32.OpenClipboard(None)
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(0x0042, len(data))  # GMEM_MOVEABLE | GMEM_ZEROINIT
        p = kernel32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        kernel32.GlobalUnlock(h)
        user32.SetClipboardData(13, h)  # CF_UNICODETEXT
    finally:
        user32.CloseClipboard()


# ----------------------------------------------------------------------------
# 打字核心
# ----------------------------------------------------------------------------
def type_text(text, speed_ms=60, jitter=0.2, mode="unicode",
              enter_at_end=False, stop_event=None, progress_cb=None):
    """把 text 打入当前前台窗口的输入框。返回 (完成?, 已打字符数)。"""
    stop_event = stop_event or threading.Event()
    count = 0
    total = len(text)

    if mode == "paste":
        if stop_event.is_set():
            return False, 0
        set_clipboard_text(text)
        time.sleep(0.15)
        send_ctrl_v()
        count = total
        if progress_cb:
            progress_cb(count, total)
    else:
        for ch in text:
            if stop_event.is_set():
                return False, count
            if ch == "\n":
                send_vk(VK_RETURN)
            elif ch == "\r":
                continue
            elif ch == "\t":
                send_vk(VK_TAB)
            else:
                send_unicode_char(ch)
            count += 1
            if progress_cb:
                progress_cb(count, total)
            # 可中断的随机延迟
            delay = (speed_ms / 1000.0) * (1.0 + random.uniform(-jitter, jitter))
            end = time.time() + max(0.005, delay)
            while time.time() < end:
                if stop_event.is_set():
                    return False, count
                time.sleep(0.005)

    if enter_at_end and not stop_event.is_set():
        send_vk(VK_RETURN)
    return True, count


# ----------------------------------------------------------------------------
# F9 全局热键（隐藏窗口 + 消息循环，仅支持 Windows）
# ----------------------------------------------------------------------------
class GlobalHotkey(threading.Thread):
    def __init__(self, callback, vk=VK_F9):
        super().__init__(daemon=True)
        self.callback = callback
        self.vk = vk
        self.ok = False
        self._wndproc = None
        self._hwnd = 0

    def run(self):
        try:
            WNDPROC = ctypes.WINFUNCTYPE(
                ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
            )

            def handler(hwnd, msg, wparam, lparam):
                if msg == WM_HOTKEY:
                    try:
                        self.callback()
                    except Exception:
                        pass
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc = WNDPROC(handler)

            class WNDCLASSW(ctypes.Structure):
                _fields_ = [
                    ("style", wintypes.UINT),
                    ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HICON),
                    ("hCursor", ctypes.c_void_p),
                    ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR),
                ]

            cls = WNDCLASSW()
            hinst = kernel32.GetModuleHandleW(None)
            cls.lpfnWndProc = self._wndproc
            cls.hInstance = hinst
            cls.lpszClassName = "DshTypingHotkeyWnd"
            if not user32.RegisterClassW(ctypes.byref(cls)):
                return
            hwnd = user32.CreateWindowExW(0, cls.lpszClassName, "hk", 0, 0, 0, 0, 0,
                                          None, None, hinst, None)
            if not hwnd:
                return
            self._hwnd = hwnd
            if not user32.RegisterHotKey(hwnd, 1, 0, self.vk):
                return
            self.ok = True
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            self.ok = False


# ----------------------------------------------------------------------------
# Tk 界面
# ----------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("ComputerUse 式网页输入测试工具")
        self.geometry("760x620")
        self.minsize(640, 520)

        self.stop_event = threading.Event()
        self.typing = False
        self.countdown_after = None
        self.msg_queue = queue.Queue()

        self._build_ui()
        self._hotkey = GlobalHotkey(self._on_hotkey)
        self._hotkey.start()
        self.after(500, self._check_hotkey)
        self.after(100, self._poll_queue)

    # ---------------- UI ----------------
    def _build_ui(self):
        pad = dict(padx=10, pady=5)

        title = ttk.Label(self, text="ComputerUse 式网页输入测试工具",
                          font=("Microsoft YaHei UI", 14, "bold"))
        title.pack(anchor="w", **pad)

        tip = ttk.Label(
            self,
            text="流程：把要输入的文本粘贴到下面 → 点「开始打字」→ 倒计时内点中网页输入框 → 自动逐字输入。\n"
                 "F9 随时停止；中文/emoji 走 Unicode 键盘注入，不依赖输入法。",
            foreground="#555")
        tip.pack(anchor="w", padx=10)

        self.txt = scrolledtext.ScrolledText(self, height=10, font=("Microsoft YaHei UI", 11),
                                             wrap="char", undo=True)
        self.txt.pack(fill="both", expand=True, padx=10, pady=6)
        self.txt.insert("1.0", "测试文本：Hello, 你好！这是一段用于验证输入框的模拟打字内容。123 😀")

        opts = ttk.Frame(self)
        opts.pack(fill="x", padx=10)

        ttk.Label(opts, text="速度(毫秒/字符)").grid(row=0, column=0, sticky="w")
        self.speed = tk.IntVar(value=60)
        ttk.Spinbox(opts, from_=5, to=500, increment=5, width=6,
                    textvariable=self.speed).grid(row=0, column=1, padx=(4, 16))

        ttk.Label(opts, text="随机抖动(%)").grid(row=0, column=2, sticky="w")
        self.jitter = tk.IntVar(value=20)
        ttk.Spinbox(opts, from_=0, to=50, increment=5, width=5,
                    textvariable=self.jitter).grid(row=0, column=3, padx=(4, 16))

        ttk.Label(opts, text="倒计时(秒)").grid(row=0, column=4, sticky="w")
        self.delay = tk.IntVar(value=5)
        ttk.Spinbox(opts, from_=1, to=30, increment=1, width=5,
                    textvariable=self.delay).grid(row=0, column=5, padx=(4, 16))

        ttk.Label(opts, text="输入方式").grid(row=0, column=6, sticky="w")
        self.mode = tk.StringVar(value="逐字模拟(Unicode 注入)")
        ttk.Combobox(opts, textvariable=self.mode, width=24, state="readonly",
                     values=["逐字模拟(Unicode 注入)", "剪贴板粘贴(Ctrl+V)"]).grid(
            row=0, column=7, padx=(4, 0))

        self.enter_end = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="末尾按回车", variable=self.enter_end).grid(
            row=0, column=8, padx=(16, 0))

        btns = ttk.Frame(self)
        btns.pack(fill="x", padx=10, pady=8)
        self.btn_start = ttk.Button(btns, text="开始打字", command=self.start_typing)
        self.btn_start.pack(side="left")
        ttk.Button(btns, text="停止 (F9)", command=self.stop_typing).pack(side="left", padx=6)
        ttk.Button(btns, text="清空", command=lambda: self.txt.delete("1.0", "end")).pack(side="left", padx=6)
        ttk.Button(btns, text="打开本地测试页", command=self.open_test_page).pack(side="left", padx=6)
        ttk.Button(btns, text="自测(输入到本窗口)", command=self.self_test).pack(side="left", padx=6)

        selftest = ttk.Frame(self)
        selftest.pack(fill="x", padx=10)
        ttk.Label(selftest, text="自测输入框：").pack(side="left")
        self.selftest_entry = ttk.Entry(selftest)
        self.selftest_entry.pack(side="left", fill="x", expand=True, padx=4)

        self.status = ttk.Label(self, text="就绪", foreground="#1a6b1a")
        self.status.pack(anchor="w", padx=10, pady=6)

    # ---------------- 行为 ----------------
    def _mode_key(self):
        return "paste" if self.mode.get().startswith("剪贴板") else "unicode"

    def start_typing(self):
        if self.typing:
            return
        text = self.txt.get("1.0", "end-1c")
        if not text.strip():
            self._set_status("文本为空，先粘贴要输入的内容", warn=True)
            return
        self.typing = True
        self.stop_event.clear()
        self.btn_start.state(["disabled"])
        self.withdraw()  # 隐藏自身，让浏览器重新获得前台
        remaining = max(1, int(self.delay.get()))
        self._countdown(remaining)

    def _countdown(self, remaining):
        if not self.typing:
            return
        if remaining <= 0:
            self._do_type()
            return
        self._set_status(f"{remaining} 秒后开始打字，请点中网页输入框…")
        self.countdown_after = self.after(1000, self._countdown, remaining - 1)

    def _do_type(self):
        text = self.txt.get("1.0", "end-1c")
        threading.Thread(target=self._typing_worker, args=(text,), daemon=True).start()

    def _typing_worker(self, text):
        total = len(text)

        def progress(done, tot):
            pct = int(done * 100 / max(1, tot))
            self.msg_queue.put(("progress", done, tot, pct))

        ok, done = type_text(
            text,
            speed_ms=max(5, int(self.speed.get())),
            jitter=max(0, int(self.jitter.get())) / 100.0,
            mode=self._mode_key(),
            enter_at_end=bool(self.enter_end.get()),
            stop_event=self.stop_event,
            progress_cb=progress,
        )
        self.msg_queue.put(("done", ok, done, total))

    def _poll_queue(self):
        try:
            while True:
                msg = self.msg_queue.get_nowait()
                if msg[0] == "progress":
                    if self.typing:
                        _, done, tot, pct = msg
                        self._set_status(f"打字中… {done}/{tot}（{pct}%）")
                elif msg[0] == "status":
                    self._set_status(msg[1])
                elif msg[0] == "done":
                    self._finish(msg[1], msg[2], msg[3])
                elif msg[0] == "stop":
                    self.stop_typing()
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _finish(self, ok, done, total):
        self.typing = False
        self.btn_start.state(["!disabled"])
        self.deiconify()
        if ok:
            self._set_status(f"完成：已输入 {done}/{total} 个字符")
        else:
            self._set_status(f"已停止：已输入 {done}/{total} 个字符", warn=True)

    def stop_typing(self):
        if self.typing:
            self.stop_event.set()
            self._set_status("正在停止…")

    def _on_hotkey(self):
        # 来自后台线程：交给主线程的消息队列处理
        self.msg_queue.put(("stop",))

    def _check_hotkey(self):
        if getattr(self, "_hotkey", None) and not self._hotkey.ok:
            self._set_status("就绪（F9 热键不可用，可点「停止」按钮）")
        else:
            self._set_status("就绪（F9 可随时停止）")

    def open_test_page(self):
        import os
        import webbrowser
        page = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_page.html")
        webbrowser.open("file:///" + page.replace("\\", "/"))

    def self_test(self):
        """把测试文本打到自己窗口的输入框里，用于验证注入链路。"""
        text = self.txt.get("1.0", "end-1c")
        self.selftest_entry.delete(0, "end")
        self.selftest_entry.focus_set()
        self.update()
        self._set_status("自测中…")

        def worker():
            type_text(text, speed_ms=20, jitter=0.1, mode="unicode")
            got = self.selftest_entry.get()
            if got == text:
                self.msg_queue.put(("status", f"自测完成：输入框收到 {len(got)} 个字符"))
            else:
                self.msg_queue.put(("status", f"自测结果不一致：收到 {len(got)} 字 / 期望 {len(text)} 字"))

        threading.Thread(target=worker, daemon=True).start()

    def _set_status(self, msg, warn=False):
        self.status.config(text=msg, foreground="#b3261e" if warn else "#1a6b1a")


if __name__ == "__main__":
    App().mainloop()
