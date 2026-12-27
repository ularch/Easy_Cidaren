import json
from pathlib import Path
import threading
import time

from log.log import Log
from util.storage import data_path, read_object, update_object
from util.text_norm import norm_key, norm_text

MEM_FILE = 'wrong_memory.json'
_lock = threading.Lock()
_memory = None

memory_logger = Log('wrong_memory')


def _mem_path():
    return data_path(Path(__file__).resolve().parents[1], MEM_FILE)


def _legacy_path():
    return Path(__file__).resolve().parents[1] / 'config' / MEM_FILE


def _key(mode, content, remark):
    # 保留空位、连字符和标点, 防止不同填空位置/词形的题目共用答案。
    return json.dumps([mode, norm_text(content), norm_text(remark)], ensure_ascii=False)


def merge_memory(current, incoming):
    """旧键可能有碰撞，以完整题干识别同题。已有纠正优先，不拼接不同答案。"""
    result = current.copy()
    seen = set(current)
    for layer in (current, incoming):
        for entry in layer.values():
            if (not isinstance(entry, dict) or type(entry.get('mode')) is not int
                    or not isinstance(entry.get('content'), str)
                    or not isinstance(entry.get('remark'), str)
                    or not isinstance(entry.get('answers'), list)
                    or not all(isinstance(a, str) for a in entry['answers'])):
                raise ValueError('错题记录格式错误')
            key = _key(entry['mode'], entry['content'], entry['remark'])
            if layer is incoming and key not in seen:
                result[key] = {k: entry[k] for k in ('mode', 'content', 'remark', 'answers', 'updated') if k in entry}
            seen.add(key)
    return result


def load_memory(force=False):
    global _memory
    with _lock:
        if _memory is None or force:
            try:
                _memory = read_object(_mem_path(), _legacy_path())
            except (OSError, ValueError) as exc:
                memory_logger.error(f"加载错题记忆失败: {exc}")
                _memory = {}
        return _memory


def lookup(mode, content, remark):
    """按 题型+题干+中文释义 查错题记忆, 返回标准答案内容列表或 None"""
    memory = load_memory()
    key = _key(mode, content, remark)
    entry = memory.get(key)
    if entry is None:
        # 兼容旧格式, 但必须核对记录内的完整题干, 避免复用碰撞键下的其他题目。
        legacy = memory.get(f"{mode}|{norm_key(content)}|{norm_key(remark)}")
        if isinstance(legacy, dict) and _key(legacy.get('mode'), legacy.get('content'), legacy.get('remark')) == key:
            entry = legacy
    if not isinstance(entry, dict):
        return None
    answers = entry.get('answers')
    if not isinstance(answers, list):
        return None
    answers = [a for a in answers if isinstance(a, str) and a.strip()]
    return answers or None


def record(mode, content, remark, answers):
    """判错后记录服务端返回的标准答案(选项内容/短语), 再次判错覆盖旧值"""
    global _memory
    clean = [a for a in answers if isinstance(a, str) and a.strip()]
    if not clean:
        return
    key = _key(mode, content, remark)
    with _lock:
        entry = {
            'mode': mode,
            'content': content if isinstance(content, str) else '',
            'remark': remark if isinstance(remark, str) else '',
            'answers': clean,
            'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
        }
        try:
            _memory = update_object(_mem_path(), {key: entry}, _legacy_path())
        except (OSError, ValueError, TypeError) as exc:
            memory_logger.error(f"保存错题记忆失败: {exc}")
