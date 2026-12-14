import json

import api.request_header as requests
import brotli
from decryptencrypt.encrypt_md5 import encrypt_md5
from log.log import Log
from util.basic_util import create_timestamp

# 基础url
basic_url = 'https://app.vocabgo.com/student/api/'
# 初始化log
login = Log("login")


def verify_token(token):
    requests.set_token(token)
    timestamp = create_timestamp()
    url = f'Student/Main?timestamp={timestamp}&version=2.6.1.231204&app_type=1'
    try:
        response = requests.rqs_session.get(basic_url + url)
        login.logger.info(f"压缩编码格式：{response.headers.get('Content-Encoding')}")
        response.raise_for_status()  # 检查HTTP状态码
        result = response.json()
    except requests.exceptions.HTTPError as e:
        login.logger.error(f"【HTTP请求错误】: {e}")
        return 2
    except requests.exceptions.Timeout as e:
        login.logger.error(f"【连接超时，请检查网络连接】: {e}")
        return 3
    except json.JSONDecodeError as e:
        login.logger.error(f"【响应内容不是有效的JSON格式】: {e}")
        login.logger.error(f"响应内容: {response.text}")
        return 4
    except requests.exceptions.SSLError as e:
        login.logger.error(f"【SSL错误】：{e}")
        return 5
    except requests.exceptions.ProxyError as e:
        login.logger.error(f"【代理服务器异常】：{e}")
        return 6
    except requests.exceptions.ConnectionError as e:
        login.logger.error(f"【连接错误】: {e}")
        return 7

    # 回包结构校验放在 try 之外: 结构异常要返回明确状态, 不能让 KeyError 逃出调用方
    if not isinstance(result, dict):
        login.logger.error(f"【登录回包不是对象】: {type(result).__name__}")
        return 9
    code = result.get('code')
    # 11003 是「需安全验证」, 不是 token 过期: 混在一起会让用户反复重抓 token
    if code == 11003:
        login.logger.error(f"【需安全验证】: {result.get('msg')}")
        return 8
    # 判断是否过期 code = 1 为未过期
    if code != 1:
        login.logger.error("【token已过期】")
        return 1
    data = result.get('data')
    if not isinstance(data, dict) or not isinstance(data.get('user_info'), dict):
        # 例: Student/Main 改为 AES-GCM 加密信封(jv=99) 时为 {version, iv, cipher_text, aad}
        data_keys = list(data) if isinstance(data, dict) else type(data).__name__
        login.logger.error(f"【登录回包结构异常】jv={result.get('jv')} data_keys={data_keys}")
        return 9
    return result
