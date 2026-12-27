"""
词形还原
"""
from functools import lru_cache

# 屈折后缀规则：从词表里的原形出发，枚举它可能出现的表面词形
_SUFFIX_RULES = ('s', 'es', 'd', 'ed', 'ing', 'ings', 'er', 'est', 'ly')


@lru_cache(maxsize=4096)
def _inflections(base: str) -> frozenset:
    """枚举 base 可能的屈折形式: 规则后缀 + lemminflect 词典(不规则动词/名词复数等)"""
    forms = {base}
    for suffix in _SUFFIX_RULES:
        forms.add(base + suffix)
    if base.endswith('y'):
        stem = base[:-1]
        forms.update({stem + 'ies', stem + 'ied', stem + 'ier', stem + 'iest', stem + 'ily'})
    if base.endswith('e'):
        stem = base[:-1]
        forms.update({stem + 'ed', stem + 'ing', stem + 'es', stem + 'er', stem + 'est'})
    if len(base) > 2 and base[-1] not in 'aeiou':
        # 双写辅音: stop -> stopped / stopping
        forms.update({base + base[-1] + s for s in ('ed', 'ing', 'er', 'est')})
    try:
        from lemminflect import getAllInflections
        for words in (getAllInflections(base) or {}).values():
            forms.update(words)
    except Exception:
        pass
    return frozenset(forms)


def _library_lemmas(surface: str) -> list:
    """lemminflect 反查原型候选(不规则动词等); 库不可用时返回空列表"""
    try:
        from lemminflect import getLemma
    except Exception:
        return []
    lemmas = []
    for upos in ('VERB', 'NOUN', 'ADJ', 'ADV'):
        try:
            for lemma in getLemma(surface, upos=upos) or ():
                if lemma and lemma != surface and lemma not in lemmas:
                    lemmas.append(lemma)
        except Exception:
            continue
    return lemmas


def match_in_list(surface: str, word_list) -> str or None:
    """把表面词形还原成 word_list 中真实存在的词。
    :param surface: 题干里出现的词
    :param word_list: 本单元词表
    :return: word_list中的词，无法还原返回 None
    """
    if not surface or not word_list:
        return None
    target = surface.strip().strip('*').lower()
    if not target:
        return None
    table = {}
    for word in word_list:
        if word:
            table.setdefault(word.lower(), word)
    if target in table:
        return table[target]
    for base, original in table.items():
        if target in _inflections(base):
            return original
    for lemma in _library_lemmas(target):
        if lemma in table:
            return table[lemma]
    return None
