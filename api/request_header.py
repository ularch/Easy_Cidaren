import os

import requests
from requests import exceptions
from api.response import REQUEST_TIMEOUT
from log.log import set_log_token
from publicInfo.publicInfo import PublicInfo

from decryptencrypt.encrypt_md5 import encrypt_md5

path = os.path.dirname(__file__)
root_path = os.path.dirname(path)

Token = ''
user_age = 'Mozilla/5.0 (Linux; Android 8.1.2; LIO-AN00 Build/LIO-AN00; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/92.0.4515.131 Safari/537.36 MMWEBID/4462 MicroMessenger/8.0.20.2100(0x28001438) Process/toolsmp WeChat/arm64 Weixin Android Tablet NetType/WIFI Language/zh_CN ABI/arm64'
headers = {"Host": "app.vocabgo.com",
           "Accept": "application/json, text/plain, */*",
           "Abc": encrypt_md5(user_age),
           "Authorization-V": "cfcd208495d565ef66e7dff9f98764da",
           "X-Requested-With": "XMLHttpRequest",
           "User-Agent": user_age,
           "Accept-Language": "*",
           "Sec-Fetch-Site": "same-origin",
           "Sec-Fetch-Mode": "cors",
           "Sec-Fetch-Dest": "empty",
           "Referer": "https://app.vocabgo.com/student/",
           "Accept-Encoding": PublicInfo(root_path).accept_encoding
           }

rqs_session = rqs2_session = rqs3_session = class_task_request = rsq_self_built = None


class _Session(requests.Session):
    def request(self, method, url, **kwargs):
        if kwargs.get('timeout') is None:
            kwargs['timeout'] = REQUEST_TIMEOUT
        # requests 跨域跳转时可能保留自定义 Usertoken 头。
        kwargs['allow_redirects'] = False
        return super().request(method, url, **kwargs)


def new_session(token):
    session = _Session()
    session.headers = headers.copy()
    session.headers['Usertoken'] = token
    return session


def clear_token():
    global Token, rqs_session, rqs2_session, rqs3_session, class_task_request, rsq_self_built
    previous = (rqs_session, rqs2_session, rqs3_session, class_task_request, rsq_self_built)
    rqs_session = rqs2_session = rqs3_session = class_task_request = rsq_self_built = None
    Token = ''
    set_log_token('')
    for session in previous:
        if session is not None:
            session.close()


def set_token(token):
    global Token, rqs_session, rqs2_session, rqs3_session, class_task_request, rsq_self_built
    clear_token()
    set_log_token(token)
    Token = token
    rqs_session = new_session(token)
    # submit request header
    rqs2_session = new_session(token)
    rqs2_session.headers.update(
        {"Authorization-V": "c4ca4238a0b923820dcc509a6f75849b", 'Usertoken': Token, "Origin": "https://app.vocabgo.com",
         "Content-Type": "application/json", "Content-Length": "393"})
    rqs3_session = new_session(token)
    rqs3_session.headers.update({"Origin": "https://app.vocabgo.com", 'Usertoken': Token,
                                 "Content-Type": "application/json", "Content-Length": "460"})
    class_task_request = new_session(token)
    # self_built request
    rsq_self_built = new_session(token)
    rsq_self_built.headers.update(
        {"Origin": "https://app.vocabgo.com", "Referer": "https://app.vocabgo.com", "Host": 'resource.vocabgo.com',
         "X-Requested-With": 'com.tencent.mm'})
    rsq_self_built.headers.pop('Authorization-V')
    rsq_self_built.headers.pop('Abc')

if __name__ == '__main__':
    path = os.path.dirname(__file__)
    root_path = os.path.dirname(path)
    print(root_path)
    print(PublicInfo(root_path).accept_encoding)
