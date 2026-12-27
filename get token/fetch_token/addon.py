from mitmproxy import http
import os

script_dir = os.path.dirname(os.path.abspath(__file__))


class TokenCatcher:
    def response(self, flow: http.HTTPFlow):
        if flow.request.host != "app.vocabgo.com":
            return

        token = flow.request.headers.get("UserToken")
        if token:
            token_file = os.path.join(script_dir, "token.txt")
            with open(token_file, "w", encoding="utf-8") as f:
                f.write(token)

addons = [TokenCatcher()]
