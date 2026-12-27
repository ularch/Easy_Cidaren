import requests
import json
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



def get_update() -> str:
    try:
        response = requests.get("https://api.github.com/repos/ularch/Easy_Cidaren/releases/latest", timeout=(3, 5))
        if response.status_code == 200:
            data = json.loads(response.text)
            return data["tag_name"]
        else:
            update.logger.error("获取更新失败")
            return '0'
    except (requests.exceptions.RequestException, ValueError, KeyError, TypeError):
        update.logger.error("获取更新失败")
        return '0'


def get_update_detail() -> str:
    try:
        response = requests.get("https://api.github.com/repos/ularch/Easy_Cidaren/releases/latest", timeout=(3, 5))
        if response.status_code == 200:
            data = json.loads(response.text)
            return data["body"]
        else:
            update.logger.error("获取更新内容失败")
            return 'null'
    except (requests.exceptions.RequestException, ValueError, KeyError, TypeError):
        update.logger.error("获取更新内容失败")
        return 'null'
