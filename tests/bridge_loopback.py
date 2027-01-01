"""Exercise a real local app-server binary against a synthetic Responses stream.

Use tests/check-bridge.sh. This test requires loopback as the only network
interface and uses an empty temporary home. No saved credentials are used.
"""

import json
import os
import socket
import subprocess as sp
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from gi.repository import GdkPixbuf

from codi_voice import paths
from codi_voice.bridge import connect, socket_path
from codi_voice.engine import terminate

REQUESTS = []
fixture = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 128, 128)
fixture.fill(0x215941FF)
_, FIXTURE = fixture.save_to_bufferv("png", [], [])


class LocalReply(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/responses":
            self.send_error(404)
            return
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        REQUESTS.append(payload)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        def send(msg):
            self.wfile.write(b"data: " + json.dumps(msg).encode() + b"\n\n")
            self.wfile.flush()

        rid = "local-" + str(len(REQUESTS))
        send({"type": "response.created", "response": {"id": rid}})
        item = {
            "type": "message",
            "id": "msg-local",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "Test response from a local fixture."}],
        }
        if len(REQUESTS) == 2:
            item = {
                "type": "function_call",
                "call_id": "call-action-1",
                "id": "fc-1",
                "name": "propose_control",
                "arguments": json.dumps({"label": "Save draft", "x": 370, "y": 700}),
            }
        send({"type": "response.output_item.added", "output_index": 0, "item": item})
        send({"type": "response.output_item.done", "output_index": 0, "item": item})
        send(
            {
                "type": "response.completed",
                "response": {
                    "id": rid,
                    "status": "completed",
                    "output": [item],
                    "usage": {"input_tokens": 32, "output_tokens": 6, "total_tokens": 38},
                },
            }
        )


def main():
    assert os.getenv("HOME") == "/home/tester" and os.environ.get("CODI_QA") == "1"
    assert {name for _, name in socket.if_nameindex()} == {"lo"}, "Use an isolated network namespace"
    paths.prepare()
    sock = socket_path("QCodex")
    sock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    home = sock.parent.parent
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalReply) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        (home / "config.toml").write_text(f"""
model_provider = "ncodex_webos"
model = "gpt-5.4"
web_search = "disabled"
check_for_update_on_startup = false

[model_providers.ncodex_webos]
name = "Local voice test"
base_url = "http://127.0.0.1:{server.server_port}/v1"
wire_api = "responses"
requires_openai_auth = false
supports_websockets = false
""")
        runtime = sp.Popen(
            ["/opt/app-server-under-test", "app-server", "--listen", "unix://" + str(sock)],
            env=dict(os.environ, CODEX_HOME=str(home)),
            cwd=paths.WORK,
            stdin=sp.DEVNULL,
        )
        try:
            for _ in range(160):
                if sock.is_socket():
                    break
                assert runtime.poll() is None, "app server exited"
                time.sleep(0.05)
            assert sock.is_socket()
            for n, image in enumerate((None, FIXTURE)):
                with connect("QCodex", threading.Event()) as sess:
                    assert n == len(REQUESTS)
                    reply = sess.ask("What is the status of the local exercise?", image)
                    assert "Test response from a local fixture." in reply.text, reply.text
                assert len(REQUESTS) == (3 if image else 1)
                if image:
                    assert reply.point and reply.point.label == "Save draft"
                    assert "Marker proposed" in json.dumps(REQUESTS[-1]["input"])
                data = REQUESTS[n]
                tools = [tool.get("name") for tool in data.get("tools", [])]
                assert tools == (["propose_control"] if image else []), tools
                body = json.dumps(data["input"])
                assert "local exercise" in body
                assert ("input_image" in body) == bool(image)
                print("Verified temporary request, attached image", bool(image), "available tools", tools)
        finally:
            terminate(runtime)
            server.shutdown()


if __name__ == "__main__":
    main()
