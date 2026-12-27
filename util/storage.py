"""运行数据与随程序提供的资源分开存放。只依赖标准库。"""

import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from threading import RLock


_write_lock = RLock()


def runtime_root(root):
    if getattr(sys, 'frozen', False):
        local = os.environ.get('LOCALAPPDATA')
        return Path(local) / 'Easy_Cidaren' if local else Path.home() / '.Easy_Cidaren'
    return Path(root).resolve() / 'runtime'


def data_path(root, name):
    return runtime_root(root) / 'config' / name


def read_object(path, fallback=None):
    """仅在文件不存在时读取旧数据。损坏的文件不可被空对象覆盖。"""
    try:
        with Path(path).open(encoding='utf-8') as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return read_object(fallback) if fallback is not None else {}
    if not isinstance(data, dict):
        raise ValueError(f'{Path(path).name} 的顶层数据必须是对象')
    return data


def atomic_write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n', dir=path.parent,
                                prefix=f'.{path.name}.', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows 要求替换前关闭临时文件。放在同一目录可避免跨卷移动。
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def atomic_write_json(path, data):
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def update_object(path, changes, fallback=None):
    with _write_lock:
        data = read_object(path, fallback)
        data.update(changes)
        atomic_write_json(path, data)
        return data
