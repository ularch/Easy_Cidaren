import threading
from pathlib import Path

from log.log import Log
from util.storage import atomic_write_json, data_path, read_object

answer_lib_logger = Log('answer_lib')

LIB_FILE = 'answer_lib.json'
WORD_KEY = '_word_answers'
_lock = threading.RLock()
_lib = None


def _lib_path():
    return data_path(Path(__file__).resolve().parents[1], LIB_FILE)


def _read_library():
    legacy = Path(__file__).resolve().parents[1] / 'config' / LIB_FILE
    data = read_object(_lib_path(), legacy)
    if not isinstance(data.get(WORD_KEY, {}), dict):
        raise ValueError('单词答案格式错误')
    return data


def load_lib(force=False):
    global _lib
    with _lock:
        if _lib is None or force:
            try:
                _lib = _read_library()
            except (ValueError, OSError) as exc:
                answer_lib_logger.error(f"加载答案库失败: {exc}")
                _lib = {}
        return _lib


def lookup(word_zh):
    if not word_zh:
        return None
    answers = load_lib().get(word_zh)
    if not answers:
        return None
    return answers if isinstance(answers, list) else [answers]


def lookup_word(word_zh):
    """单词级答案(mode 42 选项单词/同义变体), 与短语答案分开存储"""
    if not word_zh:
        return None
    answers = load_lib().get(WORD_KEY, {}).get(word_zh)
    if not answers:
        return None
    return answers if isinstance(answers, list) else [answers]


def _add(word_zh, values, *, words):
    global _lib
    if not word_zh or not values:
        return
    if isinstance(values, str):
        values = [values]
    additions = [v for v in values if isinstance(v, str) and v]
    if not additions:
        return
    with _lock:
        try:
            # 从最后一次成功保存的文件生成新快照。写入失败时缓存保持不变，允许重试。
            candidate = _read_library()
            entries = candidate.setdefault(WORD_KEY, {}) if words else candidate
            previous = entries.get(word_zh, [])
            if not isinstance(previous, list):
                previous = [previous]
            updated = list(previous)
            for item in additions:
                if item not in updated:
                    updated.append(item)
            if updated != previous:
                entries[word_zh] = updated
                atomic_write_json(_lib_path(), candidate)
            _lib = candidate
        except (OSError, ValueError, TypeError) as exc:
            answer_lib_logger.error(f"保存答案库失败: {exc}")


def add_word_answer(word_zh, words):
    _add(word_zh, words, words=True)


def add_answer(word_zh, corrects):
    _add(word_zh, corrects, words=False)
