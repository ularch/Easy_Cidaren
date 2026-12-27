from log.log import Log
from util.storage import data_path, legacy_data, update_object

from api.response import InvalidResponseError, decode_data


def handle_word_result(public_info) -> dict:
    word_list = []
    word_dict = {}
    data = decode_data(public_info.get_word_list_result, '单元词表')
    if not isinstance(data.get('word_list'), list):
        raise InvalidResponseError('单元响应缺少词表')
    for word in data['word_list']:
        if not isinstance(word, dict) or not isinstance(word.get('word'), str) or 'word_zh' not in word:
            raise InvalidResponseError('单元词表条目格式错误')
        word_list.append(word['word'])
        word_dict[word['word_zh']] = word['word']
    # 当前单元词表覆盖 word_list(判词依赖当前单元)
    public_info.word_list = word_list
    # word_dict 跨单元合并(全局词表池: mode 73 前缀单词可能在其他单元词表)
    if not isinstance(getattr(public_info, 'word_dict', None), dict):
        public_info.word_dict = {}
    public_info.word_dict.update(word_dict)
    # 持久化(跨进程累积: 单任务/不同刷题顺序下全局池完整); 词表池自学习关闭时不写入
    if getattr(public_info, '_self_learn_pool', True):
        try:
            path = data_path(public_info.path, 'word_pool.json')
            pending = getattr(public_info, 'pending_words', {})
            pending.update(word_dict)
            update_object(path, pending, legacy_data(public_info.path, path.name))
            pending.clear()
        except (OSError, ValueError, TypeError) as exc:
            Log("word_pool").warning(f"保存词表池失败，本次变更仅保存在内存中: {exc}")
    return data
