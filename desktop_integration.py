"""Open workspace folders and bring Windows dialogs to the foreground."""
import ctypes
from ctypes import wintypes
import os
import subprocess
import sys
import threading
import time


def activate(window):
    if os.name!='nt' or not window:return False
    user=ctypes.WinDLL('user32');kernel=ctypes.WinDLL('kernel32')
    for name in ('GetForegroundWindow',):getattr(user,name).restype=wintypes.HWND
    user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype=wintypes.DWORD
    user.AttachThreadInput.argtypes=[wintypes.DWORD,wintypes.DWORD,wintypes.BOOL]
    for name in ('BringWindowToTop','SetForegroundWindow','IsIconic'):
        getattr(user,name).argtypes=[wintypes.HWND]
    user.ShowWindow.argtypes=[wintypes.HWND,ctypes.c_int]
    kernel.GetCurrentThreadId.restype=wintypes.DWORD
    user.PeekMessageW.argtypes=[ctypes.POINTER(wintypes.MSG),wintypes.HWND,wintypes.UINT,wintypes.UINT,wintypes.UINT]
    message=wintypes.MSG();user.PeekMessageW(ctypes.byref(message),None,0,0,0)
    current=kernel.GetCurrentThreadId();foreground=user.GetForegroundWindow()
    threads={user.GetWindowThreadProcessId(foreground,None),user.GetWindowThreadProcessId(window,None)}-{0,current}
    attached=[]
    try:
        for other in threads:
            if user.AttachThreadInput(current,other,True):attached.append(other)
        user.ShowWindow(window,9 if user.IsIconic(window) else 5)
        user.BringWindowToTop(window);user.SetForegroundWindow(window)
        return user.GetForegroundWindow()==window
    finally:
        for other in reversed(attached):user.AttachThreadInput(current,other,False)


def focus_process_dialog(process_id,timeout=5):
    """Run off the modal dialog thread, activating only this process's file dialog."""
    if os.name!='nt':return
    user=ctypes.WinDLL('user32');callback_type=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    user.EnumWindows.argtypes=[callback_type,wintypes.LPARAM]
    user.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
    user.GetClassNameW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int]
    user.IsWindowVisible.argtypes=[wintypes.HWND]
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        found=[]
        @callback_type
        def visit(window,_):
            pid=wintypes.DWORD();user.GetWindowThreadProcessId(window,ctypes.byref(pid))
            if pid.value==process_id and user.IsWindowVisible(window):
                name=ctypes.create_unicode_buffer(256);user.GetClassNameW(window,name,len(name))
                if name.value=='#32770':found.append(window)
            return True
        user.EnumWindows(visit,0)
        if found:
            activate(found[0]);return
        time.sleep(.05)


def _focus_explorer(path):
    # The path is stdin, never interpolated as PowerShell code. Match the actual folder,
    # including a window reused by Explorer, rather than activating an arbitrary window.
    script=r'''[Console]::InputEncoding=[Text.Encoding]::UTF8
$target=[Console]::In.ReadToEnd().TrimEnd([char]92)
$shell=New-Object -ComObject Shell.Application
for($attempt=0;$attempt -lt 20;$attempt++) {
  foreach($window in $shell.Windows()) {
    try {
      $uri=[Uri]$window.LocationURL
      if($uri.IsFile -and $uri.LocalPath.TrimEnd([char]92) -eq $target) {
        [Console]::Write([Int64]$window.HWND);exit 0
      }
    } catch {}
  }
  Start-Sleep -Milliseconds 100
}
exit 1'''
    try:
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script],
            input=path,encoding='utf-8',stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            timeout=8,creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode==0 and result.stdout.strip().isdigit():activate(int(result.stdout.strip()))
    except (OSError,subprocess.SubprocessError):pass


def open_folder(path,focus=True):
    if sys.platform == 'darwin':
        subprocess.run(['/usr/bin/open', path], check=True, timeout=5)
    elif os.name == 'nt':
        os.startfile(path)
        if focus:threading.Thread(target=_focus_explorer,args=(path,),daemon=True).start()
    else:
        raise ValueError('この環境ではファイル管理アプリで作業フォルダを開いてください')
