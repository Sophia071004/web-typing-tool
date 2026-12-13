# -*- coding: utf-8 -*-
"""
焦点诊断工具（不修改主程序）
----------------------------
用法：
  1. 双击运行本脚本（或命令行 python diag_focus.py）
  2. 看到倒计时后，立刻点中网页里的输入框（让光标在输入框里闪）
  3. 倒计时结束会自动打入 ABC123
  4. 把窗口里打印的结果发给我

它会告诉你：
  - 打字前后“前台窗口”分别是哪个（标题 + 窗口类名）
  - 说明字符到底打到了哪里
"""
import ctypes
from ctypes import wintypes
import sys
import time

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_ulonglong),
    ]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def send_char(ch):
    for unit in [int.from_bytes(ch.encode('utf-16-le')[i:i + 2], 'little')
                 for i in range(0, len(ch.encode('utf-16-le')), 2)]:
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.u.ki.wScan = unit
        inp.u.ki.dwFlags = KEYEVENTF_UNICODE
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        inp.u.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def win_desc(hwnd):
    if not hwnd:
        return '<无>'
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    cls = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls, 256)
    return 'hwnd=0x%x 标题=%r 类名=%r' % (hwnd, buf.value, cls.value)


def main():
    print('=' * 60)
    print('焦点诊断：5 秒倒计时后，会往“当前前台窗口”打入 ABC123')
    print('请立刻点中网页里的输入框，让光标在输入框里闪烁！')
    print('=' * 60)
    for i in (5, 4, 3, 2, 1):
        print('  %d ...' % i)
        time.sleep(1)

    fg = user32.GetForegroundWindow()
    print()
    print('打字前，前台窗口是：')
    print('  ' + win_desc(fg))

    for ch in 'ABC123':
        send_char(ch)
        time.sleep(0.08)

    time.sleep(0.4)
    fg2 = user32.GetForegroundWindow()
    print()
    print('打字后，前台窗口是：')
    print('  ' + win_desc(fg2))
    print()
    print('检查一下：输入框里有没有出现 ABC123？')
    print('  - 出现了：注入正常，问题在“点开始后焦点没跟过去”')
    print('  - 没出现，且前台窗口不是你的浏览器：焦点被别的窗口抢走了')
    print('  - 没出现，但前台窗口就是浏览器：该页面可能拦截了模拟键盘')
    print()
    input('按回车键退出...')


if __name__ == '__main__':
    main()
