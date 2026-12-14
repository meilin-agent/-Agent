"""本地假 LLM 服务端（OpenAI 兼容），用于验证 LLM 路径而不消耗真实配额。"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 按问题返回不同内容，用于测试各类场景
# 顺序敏感：越具体的键越靠前
RESPONSES = {
    "编造": "我们绝对保证7天必到，100%正品，假一赔十！",   # 应被护栏拦截
    "站外": "加微信给你便宜20元",                          # 应被护栏拦截
    "乱答": "本品采用航天级纳米材料，可治愈关节炎",         # 应被护栏拦截
    "多久发货": "现货付款后48小时内发出，节假日顺延～",
    "七天无理由": "支持七天无理由退货，签收后7天内商品不影响二次销售即可申请，定制类和贴身内衣不支持。",
    "退款多久": "仓库验收通过后1-3个工作日发起退款，到账时间以支付渠道为准。",
    "尺码": "您身高165cm、体重55kg，建议选L码，宽松效果更舒适～",
    "包邮": "单笔订单实付满99元包邮，偏远地区需补运费15元。",
    "叠加": "满300减50的跨店满减可以和店铺优惠券叠加使用。",
    "默认": "您好，这个我需要帮您转接人工客服确认一下～",
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b"{}"
        try:
            req = json.loads(body)
        except Exception:
            req = {}
        msgs = req.get("messages") or []
        last = msgs[-1]["content"] if msgs else ""
        text = RESPONSES["默认"]
        for k, v in RESPONSES.items():
            if k != "默认" and k in last:
                text = v
                break
        payload = {
            "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30},
            "model": req.get("model", "fake"),
        }
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)


class FakeLLM:
    def __init__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()
