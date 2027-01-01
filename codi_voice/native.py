"""Bind the embedded TUI and the readable view to one native app-server thread.

Each terminal gets its own Unix socket under the private runtime directory.
The terminal answers its own prompts. Retain only their routing IDs while
pending so the reader can take the user back to the right terminal.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from contextlib import suppress
from pathlib import Path

from . import bridge, chats, decisions, paths, policy

MAX_MESSAGE = 64 * 1024 * 1024


def command(product, listen, cwd, chat=None, *, binary=None):
    home = bridge.socket_path(product).parent.parent
    executable = binary or home / "packages/app-server-daemon/current/bin/codex"
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise RuntimeError(f"Install the native {product} runtime on this device first.")
    args = [str(executable), "--remote", "unix://" + str(listen), "--no-alt-screen"]
    if chat:
        if chat.product != product or not re.fullmatch(r"[0-9A-Fa-f-]{32,40}", chat.id):
            raise ValueError("Select a saved chat with a valid thread ID.")
        args.extend(["resume", chat.id])
    else:
        args.extend(["--cd", cwd, "--sandbox", "workspace-write", "--ask-for-approval", "on-request"])
    return args, home


class Binding:
    def __init__(self, product, host, scope, shown=None):
        self.product = product
        self.host = host
        self.scope = scope
        self.expected = shown
        self.attached = None
        self.pending = {}
        self.prompts = {}
        self.prompt_changes = 0
        self._prompt_lock = threading.Lock()
        if shown and (shown.host != host or shown.product != product or shown.archived or shown.child):
            raise ValueError("Open this thread in its original project.")

    def input_version(self):
        """A prompt appearing even briefly invalidates an insertion in review."""
        with self._prompt_lock:
            return None if self.prompts else self.prompt_changes

    def prompt(self, chat, turn):
        with self._prompt_lock:
            return bool(
                self.attached
                and self.attached.key == chat.key
                and self.attached.cwd == chat.cwd
                and turn
                and (chat.id, turn) in self.prompts.values()
            )

    def observe(self, packet, to_server):
        """Do not copy prompt contents or provide any reply on behalf of the TUI."""
        kind = packet.get("method")
        params = packet.get("params") or {}
        rpc = packet.get("id")
        with self._prompt_lock:
            if to_server:
                if not kind and decisions.valid_rpc(rpc):
                    return self.prompts.pop(rpc, (None, None))[0]
                return None
            if kind == "serverRequest/resolved" and decisions.valid_rpc(params.get("requestId")):
                return self.prompts.pop(params["requestId"], (None, None))[0]
            if kind == "turn/completed":
                target = params.get("threadId"), (params.get("turn") or {}).get("id")
                self.prompts = {k: v for k, v in self.prompts.items() if v != target}
                return target[0]
            if kind in decisions.PROMPTS and decisions.valid_rpc(rpc):
                thread, turn = params.get("threadId"), params.get("turnId")
                self.prompt_changes += 1
                if len(self.prompts) < 64:
                    valid = decisions.valid_id(thread) and decisions.valid_id(turn)
                    self.prompts[rpc] = (thread, turn) if valid else ("", "")
                    return thread if valid else None
        return None

    def request(self, packet):
        kind = packet.get("method")
        params = packet.get("params") or {}
        if kind in ("thread/start", "thread/resume", "thread/fork"):
            # The native TUI creates its own temporary helper threads (for
            # example after a turn). Those never become the selected chat.
            if params.get("ephemeral") is True:
                return False
            first = self.attached is None and not self.pending
            if first:
                if self.expected and (
                    kind != "thread/resume" or params.get("threadId") != self.expected.id
                ):
                    raise RuntimeError(
                        "The terminal tried to open another conversation. Reopen the saved chat."
                    )
                if not self.expected and kind != "thread/start":
                    raise RuntimeError("Start a new chat or select a saved conversation first.")
            if kind == "thread/resume":
                # A TUI on a different host may propose its local cwd or defaults.
                for key in (
                    "cwd",
                    "runtimeWorkspaceRoots",
                    "sandbox",
                    "permissions",
                    "approvalPolicy",
                    "approvalsReviewer",
                    "model",
                    "modelProvider",
                    "history",
                    "path",
                    "config",
                ):
                    params.pop(key, None)
            elif kind == "thread/start":
                params.pop("permissions", None)
                params.update(self.scope.start())
            self.pending[packet["id"]] = (kind, first, params.get("threadId"))
            packet["params"] = params
            return True
        return False

    def response(self, packet):
        ident = packet.get("id")
        if "method" in packet or ident not in self.pending:
            return None
        kind, first, requested = self.pending.pop(ident)
        if "error" in packet:
            return None
        result = packet["result"]
        if not first and result["thread"].get("ephemeral"):
            return None
        chat = chats.Chat.parse(self.product, result["thread"], host=self.host)
        if result.get("modelProvider") != bridge.PROVIDERS[self.product]:
            raise RuntimeError("The terminal received a different provider.")
        if kind == "thread/resume" and (
            requested != chat.id
            or chat.cwd != result.get("cwd")
            or (
                first and self.expected and (chat.key != self.expected.key or chat.cwd != self.expected.cwd)
            )
        ):
            raise RuntimeError("The resumed chat does not match the selected project.")
        if kind == "thread/start":
            self.scope.confirm(result)
            if chat.cwd != self.scope.cwd:
                raise RuntimeError("The terminal did not open the selected folder.")
        self.attached = chat
        return chat


class TerminalLink:
    def __init__(self, connection, scope, shown, stop, notify):
        policy.require("terminal")
        policy.require("agent_tasks")
        policy.require_provider(connection.product)
        self.connection = connection
        self.product = connection.product
        self.scope = scope
        self.shown = shown
        self.notify = notify
        self.binding = Binding(self.product, connection.machine.key, scope, shown)
        self.error = ""
        self._lock = threading.Lock()
        self._active = None
        self._used = False
        self.closed = False
        with bridge.connect(self.product, stop, start=True, connection=connection) as session:
            if shown:
                matches = chats.list_chats(session, only=shown.id).chats
                if len(matches) != 1 or matches[0].cwd != shown.cwd:
                    raise RuntimeError("Refresh before reopening this conversation.")
            else:
                session.validate_scope(scope)
        self.address = bridge.endpoint(self.product, stop, connection=connection)
        self._dir = tempfile.TemporaryDirectory(prefix="t-", dir=paths.RUN)
        self.listen = Path(self._dir.name) / "ui"
        from websockets.sync.server import unix_serve

        try:
            self.server = unix_serve(
                self._serve,
                path=str(self.listen),
                origins=[None],
                compression=None,
                open_timeout=8,
                close_timeout=1,
                max_size=MAX_MESSAGE,
            )
            self.thread = threading.Thread(
                target=self.server.serve_forever, name="terminal-bridge", daemon=True
            )
            self.thread.start()
            policy.audit("terminal", self.product)
        except BaseException:
            self._dir.cleanup()
            raise

    def command(self, **kwargs):
        return command(
            self.product,
            self.listen,
            self.shown.cwd if self.shown else self.scope.cwd,
            self.shown,
            **kwargs,
        )

    def _serve(self, client):
        from websockets.exceptions import ConnectionClosed, WebSocketException
        from websockets.sync.client import unix_connect

        with self._lock:
            if self.closed or self._used:
                client.close()
                return
            self._used = True
            self._active = client
        client_done = threading.Event()

        def disconnected():
            if not self.closed and not client_done.is_set():
                if not self.error:
                    self.error = (
                        "Connection lost. Reopen the chat and check the last message before retrying."
                    )
                self.notify(self, "disconnected", self.error)

        def exchange(source, dest, to_server):
            try:
                for data in source:
                    if self.closed:
                        return
                    if isinstance(data, str):
                        packet = json.loads(data)
                        changed = self.binding.observe(packet, to_server)
                        if changed:
                            self.notify(self, "prompt", changed)
                        if to_server:
                            if self.binding.request(packet):
                                data = json.dumps(packet)
                        else:
                            chat = self.binding.response(packet)
                            if chat:
                                self.notify(self, "attached", chat)
                            if packet.get("method") in (
                                "turn/started",
                                "turn/completed",
                                "thread/status/changed",
                                "thread/name/updated",
                            ):
                                self.notify(self, "changed", packet.get("params", {}).get("threadId"))
                    if to_server:
                        policy.require("terminal")
                    elif not policy.fresh():
                        return
                    dest.send(data)
            except ConnectionClosed, OSError:
                pass
            except (KeyError, TypeError, ValueError, RuntimeError) as exc:
                self.error = (
                    str(exc)
                    if isinstance(exc, RuntimeError)
                    else "The server returned an unexpected terminal response."
                )
                self.notify(self, "error", self.error)
            finally:
                if to_server:
                    client_done.set()
                else:
                    disconnected()
                with suppress(ConnectionClosed, OSError):
                    dest.close()

        try:
            with unix_connect(
                str(self.address),
                uri="ws://localhost/",
                proxy=None,
                open_timeout=7,
                close_timeout=1,
                compression=None,
                max_size=MAX_MESSAGE,
            ) as upstream:
                reader = threading.Thread(
                    target=exchange, args=(upstream, client, False), daemon=True, name="terminal-events"
                )
                reader.start()
                exchange(client, upstream, True)
                reader.join(timeout=2)
        except OSError, WebSocketException:
            disconnected()
        finally:
            with self._lock:
                self._active = None

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.server.shutdown()
        with self._lock:
            client = self._active
        if client is not None:
            with suppress(OSError):
                client.close()
        self.thread.join(timeout=2)
        self._dir.cleanup()
