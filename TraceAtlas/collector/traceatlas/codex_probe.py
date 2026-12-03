"""Probe a new stdio App Server. Emit a sanitized schema/handshake summary only."""
import argparse
import json
import queue
import subprocess
import threading
from pathlib import Path


def probe(directory, executable="codex", probe_hook=False):
    directory = Path(directory).resolve()
    command=[executable, "app-server", "--listen", "stdio://"]
    if probe_hook:
        command += ["-c",'hooks.SessionStart=[{hooks=[{type="command",command="/usr/bin/true"}]}]']
    with subprocess.Popen(command,
                          cwd=directory, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, encoding="utf-8") as process:
        lines = queue.Queue()
        def read():
            for line in process.stdout:
                lines.put(line)
            lines.put(None)
        threading.Thread(target=read, daemon=True).start()
        def request(method, request_id, params):
            message = {"method": method, "params": params}
            if request_id is not None:
                message["id"] = request_id
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()
            if request_id is None:
                return None
            import time
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                line = lines.get(timeout=max(.01,deadline - time.monotonic()))
                if line is None:
                    raise EOFError("App Server closed stdio")
                event = json.loads(line)
                if event.get("id") == request_id:
                    if "error" in event:
                        raise RuntimeError(str(event["error"].get("code","RPC error")))
                    return event["result"]
            raise TimeoutError("App Server request expired")
        result = {}
        try:
            init = request("initialize", 1, {"clientInfo":{"name":"traceatlas_probe","title":"TraceAtlas","version":"1"}})
            request("initialized", None, {})
            result["initialize"] = {"keys": sorted(init), "userAgent":init.get("userAgent")}
            models = request("model/list", 2, {"limit":100})
            result["models"] = [m["id"] for m in models.get("data",[]) if not m.get("hidden", False)]
            hooks = request("hooks/list", 3, {"cwds":[str(directory)]})
            result["hooks"] = {"keys":sorted(hooks),"entries":len(hooks.get("data",[]))}
            # Report only counts and enums, never global hook scripts or paths.
            result["hook_states"] = [[{k:h.get(k) for k in ("eventName","status","source","trustStatus") if k in h}
                                     for h in group.get("hooks",[]) if isinstance(h,dict)]
                                    for group in hooks.get("data",[]) if isinstance(group,dict)]
        except (TimeoutError,queue.Empty,EOFError,RuntimeError,BrokenPipeError,ValueError) as error:
            result["error"] = type(error).__name__
        finally:
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
        return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory")
    parser.add_argument("--executable",default="codex")
    parser.add_argument("--probe-hook",action="store_true",help="List one inline /usr/bin/true hook; the probe never trusts it")
    opts=parser.parse_args()
    print(json.dumps(probe(opts.directory, opts.executable, opts.probe_hook), indent=2))
