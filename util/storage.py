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


def legacy_data(root, name):
    """源码旧目录可含个人记录。发行包中的同名目录只提供只读默认资源。"""
    if not getattr(sys, 'frozen', False):
        return Path(root) / 'config' / name


def merge_answers(primary, extra):
    """保持个人候选顺序，分别合并短语与单词，不修改输入。"""
    result = {}
    for layer in (primary, extra):
        words = layer.get('_word_answers', {})
        if not isinstance(words, dict):
            raise ValueError('单词答案格式错误')
        for key, values in layer.items():
            if key == '_word_answers':
                result.setdefault(key, {})
            else:
                _append_answers(result, key, values)
        for key, values in words.items():
            _append_answers(result['_word_answers'], key, values)
    return result


def _append_answers(target, key, values):
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise ValueError('答案必须为字符串或字符串列表')
    entries = target.setdefault(key, [])
    for value in values:
        if value not in entries:
            entries.append(value)


def merge_pool(primary, extra):
    if not all(isinstance(v, str) for layer in (primary, extra) for v in layer.values()):
        raise ValueError('词表池条目格式错误')
    return primary | {k: v for k, v in extra.items() if k not in primary}


def load_resource(root, name, merge, warn):
    """按层容错。加载失败只跳过当前层，不用容错结果回写个人文件。"""
    base = Path(root) / 'config'
    paths = [data_path(root, name), base / name]
    if not getattr(sys, 'frozen', False):
        paths.append(base / 'defaults' / name)
    result = {}
    for path in paths:
        try:
            result = merge(result, read_object(path))
        except (OSError, ValueError, RecursionError) as exc:
            warn(f'加载 {name} 失败，跳过该层数据 ({type(exc).__name__})')
    return result
