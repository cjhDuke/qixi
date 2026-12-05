"""将单个文件交给 Windows 回收站。"""
import ctypes
import os
from pathlib import Path
from uuid import UUID


_CLSID_FILE_OPERATION = UUID("3ad05575-8857-4850-9277-11b85bdb8e09")
_IID_FILE_OPERATION = UUID("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8")
_IID_SHELL_ITEM = UUID("43826d1e-e718-42ee-bc55-a1e261c37bfe")
_FOFX_RECYCLEONDELETE = 0x00080000


def _guid(value):
    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                    ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]
    return GUID.from_buffer_copy(value.bytes_le)


def _method(pointer, index, restype, *argtypes):
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(table[index])


def recycle_file(path: Path) -> None:
    if os.name != "nt":
        raise OSError("当前平台不支持 Windows 回收站")
    path = Path(path).absolute()
    ole32 = ctypes.OleDLL("ole32")
    shell32 = ctypes.OleDLL("shell32")
    initialized = ole32.CoInitializeEx(None, 2)
    if initialized not in (0, 1):
        raise OSError(initialized, "无法初始化 Windows Shell")
    operation = ctypes.c_void_p()
    item = ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(ctypes.byref(_guid(_CLSID_FILE_OPERATION)), None, 1,
                                    ctypes.byref(_guid(_IID_FILE_OPERATION)), ctypes.byref(operation))
        if hr < 0:
            raise OSError(hr, "无法创建 Windows 文件操作")
        hr = _method(operation, 5, ctypes.c_long, ctypes.c_uint)(operation, _FOFX_RECYCLEONDELETE)
        if hr < 0:
            raise OSError(hr, "无法设置回收站删除选项")
        hr = shell32.SHCreateItemFromParsingName(ctypes.c_wchar_p(str(path)), None,
                                                  ctypes.byref(_guid(_IID_SHELL_ITEM)), ctypes.byref(item))
        if hr < 0:
            raise OSError(hr, "无法打开待回收文件")
        hr = _method(operation, 18, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(operation, item, None)
        if hr < 0:
            raise OSError(hr, "无法安排回收文件")
        hr = _method(operation, 21, ctypes.c_long)(operation)
        if hr < 0:
            raise OSError(hr, "回收文件操作失败")
        aborted = ctypes.c_int()
        hr = _method(operation, 22, ctypes.c_long, ctypes.POINTER(ctypes.c_int))(operation, ctypes.byref(aborted))
        if hr < 0 or aborted.value:
            raise OSError(hr if hr < 0 else 1, "回收文件操作已中止")
    finally:
        for pointer in (item, operation):
            if pointer:
                _method(pointer, 2, ctypes.c_ulong)(pointer)
        ole32.CoUninitialize()
