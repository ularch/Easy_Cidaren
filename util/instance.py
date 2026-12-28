"""同一安装目录只启动一个 GUI 实例，进程结束时由系统回收锁。"""
import hashlib
import os

from util.storage import runtime_root


def instance_lock(root):
    """成功返回释放函数，已有实例返回 None，其他错误抛出 OSError。"""
    folder = runtime_root(root).parent
    if os.name == 'nt':
        return _windows_mutex(folder)

    import fcntl

    # macOS/Linux 直接锁定目录，不需要写权限，也不会复制遗留锁文件。
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except OSError:
        os.close(fd)
        raise
    return lambda: os.close(fd)


def _windows_mutex(folder):
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    key = hashlib.sha256(os.fsencode(os.path.normcase(str(folder)))).hexdigest()
    # 以命名对象的存在表示占用，不依赖 TEMP、目录权限或旧 .instance.lock。
    ctypes.set_last_error(0)
    handle = create(None, False, 'Global\\Easy_Cidaren_' + key)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    if error == 183:  # ERROR_ALREADY_EXISTS
        close(handle)
        return None
    return lambda: close(handle)
