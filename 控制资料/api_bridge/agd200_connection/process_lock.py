"""Windows machine-wide lock with persistent unconfirmed-session marker."""
import msvcrt
import os
from pathlib import Path
from .paths import ProgramDataPaths


class OwnershipError(RuntimeError):
    def __init__(self, message, code='OWNERSHIP_UNAVAILABLE'):
        super().__init__(message)
        self.code = code


class ControllerOwnership:
    def __init__(self, directory=None):
        self.path = (Path(directory) / 'controller.lock' if directory is not None
                     else ProgramDataPaths().controller_lock)
        self._file = None

    def acquire(self):
        if self._file is not None:
            raise OwnershipError('控制器锁已由当前对象持有')
        try:
            descriptor = os.open(self.path, os.O_RDWR)
        except FileNotFoundError as exc:
            raise OwnershipError('机器级所有权状态未初始化，禁止自动创建锁文件',
                                 'OWNERSHIP_STATE_UNINITIALIZED') from exc
        except PermissionError as exc:
            raise OwnershipError('机器级控制器锁访问被拒绝', 'OWNERSHIP_ACCESS_DENIED') from exc
        except OSError as exc:
            raise OwnershipError('无法打开机器级控制器锁', 'OWNERSHIP_UNAVAILABLE') from exc
        try:
            handle = os.fdopen(descriptor, 'r+b')
        except BaseException:
            os.close(descriptor)
            raise
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            handle.close()
            raise OwnershipError('无法取得机器级控制器锁（可能被占用）',
                                 'OWNERSHIP_UNAVAILABLE') from exc
        self._file = handle
        handle.seek(0)
        if handle.read() != b'0':
            self.release()
            raise OwnershipError('远端会话状态未知，需要先核验并显式恢复',
                                 'OWNERSHIP_STATE_UNKNOWN')
        self._write(b'1')

    def _write(self, value):
        self._file.seek(0)
        self._file.write(value)
        self._file.flush()
        os.fsync(self._file.fileno())

    def confirm_closed(self):
        if self._file is None:
            raise OwnershipError('未持有控制器锁')
        self._write(b'0')
        self.release()

    def release(self):
        if self._file is not None:
            handle, self._file = self._file, None
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            finally:
                handle.close()
