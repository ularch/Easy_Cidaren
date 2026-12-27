"""显式导入用户选定的旧 config 目录，不遍历子目录，也不修改来源文件。"""

from pathlib import Path

from util.storage import (atomic_write_json, data_path, legacy_data, merge_answers,
                          merge_pool, read_object)
from util.wrong_memory import merge_memory


def merge_settings(current, incoming):
    result = current.copy()
    for key in ('min_time', 'max_time', 'spend_min_time', 'spend_max_time',
                'br_choices', 'compat_mode', 'accept_encoding', 'know_version', 'read',
                'play_music', 'music_path', 'self_learn_lib', 'self_learn_pool'):
        if key in current or key not in incoming:
            continue
        value = incoming[key]
        if key.endswith('_time'):
            valid = type(value) is int and 0 <= value <= 2147483647
        elif key in ('accept_encoding', 'know_version', 'music_path'):
            valid = isinstance(value, str) and not any(c in value for c in '\r\n\0')
        else:
            valid = isinstance(value, bool)
        if not valid:
            raise ValueError('旧设置字段格式错误')
        result[key] = value
    for prefix in ('', 'spend_'):
        low, high = prefix + 'min_time', prefix + 'max_time'
        if low in result and high in result and result[low] > result[high]:
            raise ValueError('时间区间冲突')
    return result


MERGERS = {
    'config.json': merge_settings,
    'answer_lib.json': merge_answers,
    'word_pool.json': merge_pool,
    'wrong_memory.json': merge_memory,
}


def _linked(path):
    return path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())


def migrate_directory(root, directory):
    """在任务停止时调用。每个文件独立提交，返回各文件的处理结果。"""
    folder = Path(directory)
    if _linked(folder) or not folder.is_dir():
        raise ValueError('请选择实际的旧版 config 目录')
    if folder.resolve() == data_path(root, 'config.json').parent.resolve():
        raise ValueError('不能导入当前个人数据目录')
    report = {}
    for name, merge in MERGERS.items():
        source = folder / name
        target = data_path(root, name)
        try:
            if _linked(source) or _linked(target):
                raise ValueError('链接文件')
            if not source.exists():
                continue
            if not source.is_file():
                raise ValueError('不是普通文件')
            incoming = read_object(source)
            fallback = legacy_data(root, name) if name != 'config.json' else None
            current = read_object(target, fallback)
            merged = merge(current, incoming)
            if merged == current:
                report[name] = '无需更改'
                continue
            atomic_write_json(target, merged)
            report[name] = '已导入'
        except (ValueError, TypeError, RecursionError):
            report[name] = '失败（格式、链接或设置区间异常）'
        except OSError:
            report[name] = '失败（读取或写入错误）'
    if not report:
        raise ValueError('未找到可导入的数据，请选择包含旧版 JSON 文件的 config 目录')
    return report
