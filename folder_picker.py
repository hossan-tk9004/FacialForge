"""Modern Windows folder picker with editable address bar; no external packages."""
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import uuid
import os
import threading


class GUID(ctypes.Structure):
    _fields_=[('data',ctypes.c_ubyte*16)]
    def __init__(self,value):super().__init__((ctypes.c_ubyte*16).from_buffer_copy(uuid.UUID(value).bytes_le))


def choose(initial='',show=True):
    ole=ctypes.WinDLL('ole32');shell=ctypes.WinDLL('shell32')
    HRESULT=ctypes.c_long;pointer=ctypes.c_void_p
    ole.CoInitializeEx.argtypes=[pointer,wintypes.DWORD];ole.CoInitializeEx.restype=HRESULT
    ole.CoCreateInstance.argtypes=[ctypes.POINTER(GUID),pointer,wintypes.DWORD,ctypes.POINTER(GUID),ctypes.POINTER(pointer)]
    ole.CoCreateInstance.restype=HRESULT
    ole.CoTaskMemFree.argtypes=[pointer]
    shell.SHCreateItemFromParsingName.argtypes=[wintypes.LPCWSTR,pointer,ctypes.POINTER(GUID),ctypes.POINTER(pointer)]
    shell.SHCreateItemFromParsingName.restype=HRESULT
    def check(result):
        if result<0:raise OSError(f'Windows folder dialog failed: 0x{result&0xffffffff:08X}')
    def call(obj,index,result,args,*values):
        table=ctypes.cast(obj,ctypes.POINTER(ctypes.POINTER(pointer))).contents
        return ctypes.WINFUNCTYPE(result,pointer,*args)(table[index])(obj,*values)
    check(ole.CoInitializeEx(None,2))
    dialog=pointer();item=pointer();result_item=pointer();allocated=pointer()
    shell_iid=GUID('43826D1E-E718-42EE-BC55-A1E261C37BFE')
    try:
        check(ole.CoCreateInstance(ctypes.byref(GUID('DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7')),None,1,
            ctypes.byref(GUID('D57C7288-D4AD-4768-BE02-9D969532D960')),ctypes.byref(dialog)))
        options=wintypes.DWORD()
        check(call(dialog,10,HRESULT,[ctypes.POINTER(wintypes.DWORD)],ctypes.byref(options)))
        check(call(dialog,9,HRESULT,[wintypes.DWORD],options.value|0x20|0x40|0x800|0x8|0x02000000))
        check(call(dialog,17,HRESULT,[wintypes.LPCWSTR],'Facial Forge 作業フォルダを選択（アドレスバーへパス入力可）'))
        check(call(dialog,18,HRESULT,[wintypes.LPCWSTR],'このフォルダを使用'))
        if initial:
            start=Path(initial)
            while not start.is_dir() and start!=start.parent:start=start.parent
            if start.is_dir():
                check(shell.SHCreateItemFromParsingName(str(start),None,ctypes.byref(shell_iid),ctypes.byref(item)))
                check(call(dialog,12,HRESULT,[pointer],item))
        if not show:return 'DIALOG_SETUP_PASSED'
        from desktop_integration import focus_process_dialog
        threading.Thread(target=focus_process_dialog,args=(os.getpid(),),daemon=True).start()
        status=call(dialog,3,HRESULT,[wintypes.HWND],None)
        if status&0xffffffff==0x800704C7:return ''
        check(status)
        check(call(dialog,20,HRESULT,[ctypes.POINTER(pointer)],ctypes.byref(result_item)))
        check(call(result_item,5,HRESULT,[wintypes.DWORD,ctypes.POINTER(pointer)],0x80058000,ctypes.byref(allocated)))
        return ctypes.wstring_at(allocated)
    finally:
        if allocated:ole.CoTaskMemFree(allocated)
        for obj in (result_item,item,dialog):
            if obj:call(obj,2,wintypes.ULONG,[])
        ole.CoUninitialize()


if __name__=='__main__':
    args=sys.argv[1:];test='--self-test' in args;args=[arg for arg in args if arg!='--self-test']
    result=choose(args[0] if args else '',show=not test)
    sys.stdout.buffer.write(result.encode('utf-8'))
