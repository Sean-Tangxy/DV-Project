from pathlib import Path
import os
import subprocess
import sys
import unittest
import tempfile
from unittest.mock import patch

from traceatlas.codex_client import Capture, controlled_write, record_feedback, run_codex, submit_interaction
from traceatlas.codex_hook import capture_hook
from traceatlas.files import scan
from traceatlas.store import Store


class CodexCaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.project=root/"project"
        self.project.mkdir()
        self.store=Store(self.project,root/"state")

    def test_repeated_value_creates_independent_versions_and_preserves_mode(self):
        p=self.project/"sample.py"
        p.write_bytes(b"A")
        p.chmod(0o640)
        original_mode = p.stat().st_mode & 0o777
        scan(self.store)
        for value in b"BCBDA":
            controlled_write(self.store,"sample.py",bytes([value]))
        controlled_write(self.store,"sample.py",b"A")
        edits=self.store.events(event_type="file.modified")
        self.assertEqual(len(edits),5)
        self.assertEqual(len({e["payload"]["after_version_id"] for e in edits}),5)
        self.assertEqual(edits[0]["payload"]["blob_hash"],edits[2]["payload"]["blob_hash"])
        if os.name != "nt":
            self.assertEqual(original_mode, 0o640)
        self.assertEqual(p.stat().st_mode & 0o777, original_mode)
        self.assertTrue(all(e["payload"]["before_quality"]=="captured_prewrite" for e in edits))

    def test_scope_rejects_parent_and_excluded_file(self):
        outside=Path(self.temp.name)/"outside"
        outside.write_text("safe", encoding="utf-8")
        for path in ("../outside",".env"):
            with self.assertRaises(ValueError):
                controlled_write(self.store,path,b"new")
        self.assertEqual(outside.read_text(encoding="utf-8"),"safe")

    def test_no_test_instances_from_claim_or_unrecognized_item(self):
        cap=Capture(self.store,"check",None)
        cap.consume({"type":"thread.started","thread_id":"thread-1"})
        cap.consume({"type":"turn.started"})
        cap.consume({"type":"item.completed","item":{"type":"reasoning","id":"hidden","text":"NEVER_PERSIST_MARKER"}})
        cap.consume({"type":"item.completed","item":{"type":"agent_message","id":"msg","text":"171 passed"}})
        rows=self.store.events()
        self.assertFalse(any("NEVER_PERSIST_MARKER" in str(e) for e in rows))
        self.assertFalse(any(e["event_type"].startswith("execution.") for e in rows))
        claim=self.store.events(event_type="claim.extracted")[0]
        self.assertIsNone(claim["turn_id"])
        self.assertEqual(claim["payload"]["claimed_passed"],171)

    def test_native_scope_filter_and_unattributed_changes(self):
        capture_hook(self.store,{"cwd":self.temp.name,"hook_event_name":"Stop","last_assistant_message":"secret"})
        self.assertFalse(self.store.events())
        (self.project/"script.py").write_text("x=1")
        capture_hook(self.store,{"cwd":str(self.project),"turn_id":"T","tool_use_id":"C",
                    "hook_event_name":"PreToolUse","tool_name":"apply_patch",
                    "tool_input":{"command":"*** Update File: script.py\n"}})
        self.assertEqual(len(self.store.events(event_type="hook.path_observed")),1)
        self.assertEqual(self.store.events(event_type="tool.started")[0]["tool_call_id"],"C")

    def test_interaction_reserves_once_before_server_launch_and_records_feedback(self):
        with patch("traceatlas.codex_server.run_app_server",return_value=("failed",None,None,None,[],[])) as server:
            self.assertEqual(submit_interaction(self.store,"question",{},interaction_id="one"),1)
            with self.assertRaises(ValueError):
                submit_interaction(self.store,"question",{},interaction_id="one")
            server.assert_called_once()
        event=record_feedback(self.store,"Open file","Shows A",{"path":"sample.py"})
        self.assertEqual(event["event_type"],"manual.feedback")
        self.assertEqual(len(self.store.events(event_type="interaction.submitted")),1)

    def test_process_failure_retains_stderr_and_gap(self):
        rc=run_codex(self.store,"ok",executable=str(self.project/"absent"))
        self.assertEqual(rc,127)
        self.assertEqual(self.store.events(event_type="codex.process_ended")[0]["payload"]["process_status"],"spawn_failed")
        self.assertTrue(self.store.events(event_type="capture.gap"))

    def test_wrapper_handles_malformed_jsonl_and_bounded_timeout(self):
        script=self.project/"fake.py"
        script.write_text("import time\nprint('invalid',flush=True)\ntime.sleep(6)\n", encoding="utf-8")
        popen = subprocess.Popen

        def launch_fixture(argv, **kwargs):
            return popen([sys.executable, str(script), *argv[1:]], **kwargs)

        with patch("traceatlas.codex_client.subprocess.Popen", side_effect=launch_fixture):
            self.assertEqual(run_codex(self.store,"ok",timeout=2),124)
        reasons=[e["payload"]["reason"] for e in self.store.events(event_type="capture.gap")]
        self.assertIn("invalid_jsonl",reasons)
        self.assertIn("no_turn_end_observed",reasons)


if __name__=="__main__":
    unittest.main()
