"""CI verifies staged/relocated backend readiness without installed Python/uv."""
from pathlib import Path
import argparse
import json
import os
import secrets
import subprocess
import tempfile
import threading
import queue
import urllib.request

STAGE = Path(__file__).resolve().parents[1] / "src-tauri" / "installer-runtime"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", type=Path, default=STAGE)
    stage = parser.parse_args().runtime.resolve(strict=True)
    manifest = json.loads((stage / "manifest.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="Axon user data ") as td:
        root = Path(td).resolve()
        token = secrets.token_hex(32)
        env = os.environ | {
            "SESSION_TOKEN": token, "AXON_DESKTOP_DATA_DIR": str(root / "data"),
            "PATH": "", "HOME": str(root), "LOCALAPPDATA": str(root),
            "USERPROFILE": str(root),
        }
        p = subprocess.Popen([str(stage / manifest["python"]), "-I", "-B", "-u",
                              str(stage / "bootstrap.py")], env=env, cwd=root,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True)
        try:
            output = queue.Queue()
            threading.Thread(target=lambda: output.put(p.stdout.readline()), daemon=True).start()
            ready = json.loads(output.get(timeout=50))
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            request = urllib.request.Request(f"http://127.0.0.1:{ready['port']}/api/skills",
                                             headers={"Authorization": f"Bearer {token}"})
            with opener.open(request, timeout=5) as response:
                assert response.status == 200
            assert (root / "data" / "workspace" / "axon.sqlite").is_file()
            # Real installed SSH onboarding, restricted to the disposable user
            # profile. No GitHub access, server activation, or remote network.
            base = f"http://127.0.0.1:{ready['port']}"
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            def action(name):
                req = urllib.request.Request(base + "/api/ssh/action",
                    data=json.dumps({"action": name}).encode(), headers=headers)
                with opener.open(req, timeout=15) as response:
                    return json.load(response)
            initialized = action("initialize")
            assert initialized["initialized"] and initialized["github_public_key"] is None
            github = action("enable_github")
            assert github["github_public_key"] != initialized["remote_public_key"]
            assert action("finish")["completed"]
            p.stdin.close()
            assert p.wait(timeout=20) == 0
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
    print("Packaged sidecar readiness, private workspace, SSH setup and EOF shutdown passed.")

if __name__ == "__main__":
    main()
