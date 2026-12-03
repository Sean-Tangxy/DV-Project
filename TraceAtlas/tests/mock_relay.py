"""Local UI test double. Accepts only the fictional test credential."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import re


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        self.send_response(200);self.end_headers()
        self.wfile.write(b'{"data":[{"id":"gpt-local-fixture"}]}')
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.headers.get('Authorization')!='Bearer sk-local-fixture':
            self.send_response(401);self.end_headers();return
        content=body.get('messages',body.get('input',[]))[-1]['content']
        run=re.search(r'"run_id":\s*"([^"]+)"',content)
        answer='【本机模拟接口，仅验证交互】\n观察：已收到当前选区的证据摘要。\n边界：此回复不是实际模型分析。'
        if run:answer+='\n引用：[run:'+run[1]+']'
        self.send_response(200);self.end_headers()
        self.wfile.write(json.dumps({'model':'gpt-local-fixture','choices':[{'message':{'content':answer}}],'usage':{'total_tokens':32}}).encode())


if __name__=='__main__':
    ThreadingHTTPServer(('127.0.0.1',8898),Handler).serve_forever()
