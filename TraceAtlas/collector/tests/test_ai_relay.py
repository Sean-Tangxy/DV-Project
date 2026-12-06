"""AI endpoint regression tests with an isolated loopback mock, no external key."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.request import Request, build_opener, ProxyHandler

import pytest

from traceatlas.ai_relay import Relay, api_base
from traceatlas import ui_server


@pytest.fixture
def ai_server(tmp_path, monkeypatch):
    received = []
    class Mock(BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_POST(self):
            received.append({"path": self.path, "authorization": self.headers.get("Authorization"),
                             "data": json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
            answer = "## 观察\n\n**已获取证据**，`engine.py` 有一项通过记录。[file:engine.py]\n\n- 静态引用不等于动态覆盖。"
            data = {"id": "mock-response", "model": "mock-gpt", "output_text": answer, "choices": [{"message": {"content": answer}}], "usage": {"total_tokens": 10}}
            raw=json.dumps(data).encode();self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        def do_GET(self):
            raw=b'{"data":[{"id":"mock-gpt"}]}';self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
    upstream=ThreadingHTTPServer(("127.0.0.1",0),Mock)
    threading.Thread(target=upstream.serve_forever,daemon=True).start()
    frontend=tmp_path/"frontend";frontend.mkdir();(frontend/"index.html").write_text(ui_server.TOKEN_PLACEHOLDER)
    class Hub:
        def __init__(self,*a,**k):pass
        @staticmethod
        def _ensure_venv_pytest_plugin(*a):pass
        def shutdown(self):pass
    monkeypatch.setattr(ui_server,"WorkspaceHub",Hub)
    server_factory=ui_server.ThreadingHTTPServer
    servers=[];ready=threading.Event()
    def factory(address,handler):
        server=server_factory(address,handler);servers.append(server);ready.set();return server
    monkeypatch.setattr(ui_server,"ThreadingHTTPServer",factory)
    thread=threading.Thread(target=ui_server.serve_ui,args=(frontend,tmp_path/"projects.json",0),daemon=True);thread.start();assert ready.wait(5)
    opener=build_opener(ProxyHandler({}));url=f"http://127.0.0.1:{servers[0].server_port}"
    token=opener.open(url).read().decode()
    def request(path,body=None,auth=True):
        headers={"X-TraceAtlas-Token":token} if auth else {}
        if body is not None:headers.update({"Content-Type":"application/json","Origin":url})
        response=opener.open(Request(url+path,data=json.dumps(body).encode() if body is not None else None,headers=headers))
        return json.load(response)
    yield request,f"http://127.0.0.1:{upstream.server_port}",received
    servers[0].shutdown();thread.join(5);upstream.shutdown();upstream.server_close()


def test_config_is_memory_only_and_endpoints_support_both_protocols(ai_server):
    request,base,received=ai_server
    assert "api_key" not in request('/api/ai/config')
    config=request('/api/ai/config',{"base_url":base,"api_key":"local-dummy-key","model":"mock-gpt","protocol":"responses"})
    assert config['has_key'] and 'local-dummy-key' not in json.dumps(config)
    result=request('/api/ai/chat',{"prompt":"检查证据","context":{"case":"one"},"history":[]})
    assert '观察' in result['answer'] and received[-1]['path']=='/responses'
    assert received[-1]['authorization']=='Bearer local-dummy-key'
    request('/api/ai/config',{"protocol":"chat"})
    request('/api/ai/chat',{"prompt":"检查证据","context":{}})
    assert received[-1]['path']=='/chat/completions'
    assert request('/api/ai/models',{})['models']==['mock-gpt']
    assert not request('/api/ai/config',{"clear_key":True})['has_key']


def test_missing_key_and_invalid_origin_are_rejected(ai_server):
    from urllib.error import HTTPError
    request,base,_=ai_server
    request('/api/ai/config',{"clear_key":True})
    with pytest.raises(HTTPError) as error:request('/api/ai/chat',{"prompt":"hello","context":{}})
    assert error.value.code==400
    with pytest.raises(HTTPError) as error:request('/api/ai/config',auth=False)
    assert error.value.code==403


def test_changing_destination_clears_key_and_rejects_bad_urls(monkeypatch):
    monkeypatch.delenv('TRACEATLAS_API_KEY',raising=False)
    relay=Relay();relay.configure({"api_key":"local-dummy-key"})
    assert not relay.configure({"base_url":"https://example.org/v1"})['has_key']
    for url in ['http://example.org','https://user:key@example.org','https://example.org/?key=value']:
        with pytest.raises(ValueError):api_base(url)


def test_common_credentials_in_evidence_are_redacted(monkeypatch):
    relay=Relay();captured=[]
    def mock_request(path,body):
        captured.append(body)
        return {"output_text":"ok"}
    monkeypatch.setattr(relay,'request',mock_request)
    secret='sk-'+'a'*32
    relay.analyze({"prompt":"检查 "+secret,"context":{"output":secret},"history":[{"role":"assistant","content":secret}]})
    assert secret not in json.dumps(captured)
    assert '[REDACTED]' in json.dumps(captured)
