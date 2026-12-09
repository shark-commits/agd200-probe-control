"""Shared machine paths; directory overrides are explicit and for isolated tests."""
import ctypes
from pathlib import Path
from uuid import UUID


def machine_program_data():
    """Resolve Windows ProgramData via Known Folders, not the process environment."""
    folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(
        UUID('62ab5d82-fdc1-4dc3-a9dd-070d1d495d97').bytes_le)
    result = ctypes.c_void_p()
    shell = ctypes.WinDLL('shell32', use_last_error=True)
    ole = ctypes.WinDLL('ole32', use_last_error=True)
    shell.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
                                            ctypes.POINTER(ctypes.c_void_p)]
    shell.SHGetKnownFolderPath.restype = ctypes.c_long
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    status = shell.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(result))
    if status != 0 or not result.value:
        raise OSError('无法解析系统 ProgramData 路径 (HRESULT %s)' % status)
    try:
        return Path(ctypes.wstring_at(result.value))
    finally:
        ole.CoTaskMemFree(result)


class ProgramDataPaths:
    def __init__(self, program_data=None):
        base = Path(program_data) if program_data is not None else machine_program_data()
        if not base.is_absolute():
            raise ValueError('ProgramData path must be absolute')
        self.root = base / 'AGD200'
        self.locks = self.root / 'locks'
        self.state = self.root / 'state'
        self.controller_lock = self.locks / 'controller.lock'
        self.device_safety = self.state / 'device_safety.json'
