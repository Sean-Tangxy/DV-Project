"""Local-only integration checks. No real credentials or external requests."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
from traceatlas.store import Store
from traceatlas.monitor import start, stop
from traceatlas.files import scan
from traceatlas.codex_hook import capture_hook


class MockRelay(BaseHTTPRequestHandler):
    requests = []
    def log_message(self, *args): pass
    def do_GET(self):
        assert self.headers['Authorization'] == 'Bearer sk-local-fixture'
        self.send_response(200);self.end_headers()
        self.wfile.write(json.dumps({'data':[{'id':'gpt-local-fixture'}]}).encode())
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.requests.append((self.path,body))
        assert self.headers['Authorization'] == 'Bearer sk-local-fixture'
        self.send_response(200);self.end_headers()
        if self.path.endswith('/responses'):
            data={'output':[{'content':[{'type':'output_text','text':'本地模拟分析 [run:r1]'}]}]}
        else:
            data={'choices':[{'message':{'content':'本地模拟分析 [run:r1]'}}]}
        self.wfile.write(json.dumps(dict(data,model='gpt-local-fixture',usage={'total_tokens':22})).encode())


class Integration(unittest.TestCase):
    def test_station_guide_defaults_and_explicit_prefix(self):
        relay=server.Relay()
        self.assertEqual(relay.base,'https://api.opentech.top')
        self.assertEqual(relay.protocol,'responses')
        self.assertEqual(server.api_base('https://api.opentech.top/'),'https://api.opentech.top')
        self.assertEqual(server.api_base('https://api.opentech.top/v1'),'https://api.opentech.top/v1')
        self.assertEqual(server.api_base('https://api.opentech.top/responses'),'https://api.opentech.top')
        seen=[]
        relay.request=lambda suffix,body: (seen.append((suffix,body)) or {'output_text':'fixture'})
        relay.analyze({'prompt':'fixture','context':{}})
        self.assertEqual(seen[0][0],'/responses')
        self.assertFalse(seen[0][1]['store'])

    def test_relay_protocols_and_credential_lifecycle(self):
        with ThreadingHTTPServer(('127.0.0.1',0),MockRelay) as mock:
            t=threading.Thread(target=mock.serve_forever,daemon=True);t.start()
            relay=server.Relay();base='http://127.0.0.1:'+str(mock.server_port)+'/v1'
            public=relay.configure({'base_url':base,'api_key':'sk-local-fixture','model':'gpt-local-fixture'})
            self.assertNotIn('api_key',public);self.assertTrue(public['has_key'])
            self.assertEqual(relay.models(),['gpt-local-fixture'])
            for protocol in ['chat','responses']:
                relay.configure({'base_url':base,'protocol':protocol,'model':'gpt-local-fixture'})
                r=relay.analyze({'prompt':'解释测试范围','context':{'run_id':'r1'}})
                self.assertIn('[run:r1]',r['answer']);self.assertEqual(r['usage']['total_tokens'],22)
            relay.configure({'base_url':base+'/other'})
            self.assertFalse(relay.public()['has_key'])
            mock.shutdown()

    def test_hook_scan_and_windows_monitor(self):
        with tempfile.TemporaryDirectory(prefix='traceatlas-integration-') as temp:
            root=Path(temp);project=root/'工程';project.mkdir();state=root/'state'
            f=project/'sample.py';f.write_text('value = 1\n',encoding='utf-8')
            store=Store(project,state);scan(store)
            for event in ['UserPromptSubmit','PreToolUse','PostToolUse','Stop']:
                capture_hook(store,{'cwd':str(project),'hook_event_name':event,'session_id':'session-local','turn_id':'turn-local',
                    'tool_use_id':'call-local','tool_name':'Bash','prompt':'检查 sample.py',
                    'tool_input':{'command':'python -m pytest -q'},'tool_response':{'exit_code':0},'last_assistant_message':'1 passed'})
            self.assertEqual(len(store.events(event_type='tool.started')),1)
            self.assertEqual(len(store.events(event_type='claim.extracted')),1)
            try:
                info=start(store,interval=.1);self.assertEqual(info['status'],'running')
                f.write_text('value = 2\n',encoding='utf-8')
                deadline=time.monotonic()+6
                while time.monotonic()<deadline and not store.events(event_type='file.modified'):time.sleep(.15)
                self.assertTrue(store.events(event_type='file.modified'))
            finally:stop(store)

    def test_snapshot_hook_merge_and_local_action_guard(self):
        with tempfile.TemporaryDirectory(prefix='traceatlas-http-') as temp:
            p=Path(temp)/'project';p.mkdir();(p/'file.py').write_text('x=1\n')
            app=server.App.__new__(server.App)
            app.token='local-fixture-token';app.relay=server.Relay();app.lock=threading.RLock();app.cache=None;app.source_generation=0
            app.store=Store(p,Path(temp)/'state');app.project=p;app.monitors=[];scan(app.store)
            cfg=p/'.codex/hooks.json';cfg.parent.mkdir();cfg.write_text(json.dumps({'hooks':{'Stop':[{'hooks':[{'type':'command','command':'echo existing'}]}]}}))
            first=app.install_hooks();self.assertTrue(Path(first['backup']).exists())
            app.install_hooks();data=json.loads(cfg.read_text(encoding='utf-8'))
            self.assertEqual(len(data['hooks']['Stop']),2)
            self.assertIn('hook_entry.py',data['hooks']['Stop'][1]['hooks'][0]['command'])
            snapshot=app.snapshot();self.assertEqual(snapshot['atlas']['project'],'project')
            with ThreadingHTTPServer(('127.0.0.1',0),server.make_handler(app)) as http:
                threading.Thread(target=http.serve_forever,daemon=True).start()
                base='http://127.0.0.1:'+str(http.server_port)
                with urlopen(base+'/api/snapshot') as r:self.assertEqual(json.load(r)['atlas']['schema_version'],1)
                body=json.dumps({'model':'local'}).encode()
                for headers in [{},{'Origin':'https://untrusted.example','X-TraceAtlas-Token':app.token}]:
                    with self.assertRaises(HTTPError) as e:urlopen(Request(base+'/api/ai/config',data=body,headers=dict(headers,**{'Content-Type':'application/json'})))
                    self.assertEqual(e.exception.code,403)
                good=Request(base+'/api/ai/config',data=body,headers={'Origin':base,'X-TraceAtlas-Token':app.token,'Content-Type':'application/json'})
                with urlopen(good) as r:self.assertEqual(json.load(r)['model'],'local')
                http.shutdown()


if __name__=='__main__':unittest.main(verbosity=2)
