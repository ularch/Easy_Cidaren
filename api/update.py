import requests
import re

from log.log import Log

update = Log("update")


def version_key(version) -> tuple:
    """把版本号归一化成可逐段比较的元组, 如 '1.10.0' -> (1, 10, 0, 0)。

    直接按字符串比较会得出 '1.9.0' > '1.10.0' 的错误结论（逐字符比到 '9' > '1'），
    这里统一解析成数字再比较。非数字片段按 0 处理, 不足 4 段补 0,
    使 '1.6' / '1.6.0' / '1.6.0.0' 视为同一版本。
    """
    core = str(version or '').strip()
    # 去掉预发布/构建后缀(1.6.1-beta.2 -> 1.6.1), 只比较主干版本号
    core = re.split(r'[-+]', core)[0]
    parts = [int(piece) for piece in re.findall(r'\d+', core)]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


def get_release() -> tuple[str, str]:
    """一次请求取得同一版本的标签与 Markdown 正文，失败时不提示更新。"""
    try:
        response = requests.get("https://api.github.com/repos/ularch/Easy_Cidaren/releases/latest", timeout=(3, 5))
        response.raise_for_status()
        data = response.json()
        tag = data["tag_name"]
        if not isinstance(tag, str) or not tag.strip():
            raise ValueError("无效的版本标签")
        body = data.get("body")
        return tag.strip(), body.strip() if isinstance(body, str) else ""
    except (requests.exceptions.RequestException, ValueError, KeyError, TypeError):
        update.logger.error("获取更新失败")
        return "0", ""
