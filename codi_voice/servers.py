"""Named machines for app-server chat. Only SSH aliases and project paths are stored."""

from __future__ import annotations

import json
import os
import secrets
import select
import shlex
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from . import config, paths, policy, remote_session
from .engine import check, terminate
from .workspace import Scope, directory


def ssh(alias, *arguments, forward=None):
    policy.require_current()
    if not policy.valid_host(alias):
        raise ValueError("Enter an SSH host name, configured alias or user@host.")
    if not policy.current.permits_host(alias):
        raise PermissionError("This SSH host is not enabled in Codi Voice.")
    options = [
        "/usr/bin/ssh",
        "-T",
        "-oBatchMode=yes",
        "-oStrictHostKeyChecking=yes",
        "-oForwardAgent=no",
        "-oForwardX11=no",
        "-oConnectTimeout=7",
        "-oServerAliveInterval=12",
        "-oServerAliveCountMax=2",
        "-oPermitLocalCommand=no",
        "-oControlMaster=no",
        "-oControlPath=none",
        "-oExitOnForwardFailure=yes",
    ]
    if forward:
        options += ["-oStreamLocalBindMask=0177", "-oStreamLocalBindUnlink=no", "-L", forward]
    helper = Path(remote_session.__file__).read_text()
    return [*options, "--", alias, shlex.join(["python3", "-I", "-c", helper, *arguments])]


def query(alias, *arguments):
    try:
        proc = subprocess.run(
            ssh(alias, *arguments),
            timeout=14,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        return json.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            "SSH check failed. Verify your alias, trusted host key, key login and Python 3 on that host."
        ) from exc


@dataclass(frozen=True)
class Machine:
    name: str
    alias: str
    home: str
    scope: Scope

    @classmethod
    def local(cls):
        return cls(
            "Ally" if socket.gethostname().lower() == "rog" else "This computer",
            "",
            str(paths.HOME),
            Scope.local(),
        )

    @classmethod
    def discover(cls, name, alias):
        name = name.strip()
        if not name or not name.isprintable() or len(name) > 32:
            raise ValueError("Enter a machine name of 1–32 characters.")
        alias = alias.strip()
        data = query(alias, "info")
        home = directory(data["home"])
        return cls(name, alias, home, Scope(home + "/Projects"))

    @property
    def key(self):
        return self.alias + "@" + self.home if self.alias else "local"

    def projects(self, *, create=False):
        if self.alias:
            result = (
                query(self.alias, "create-projects", self.home) if create else query(self.alias, "info")
            )
        else:
            result = remote_session.create_projects() if create else remote_session.info()
        if result["home"] != self.home:
            raise RuntimeError("The SSH account changed. Remove and reconnect this machine.")
        return result["exists"], tuple(directory(p) for p in result["projects"])

    def folders(self):
        return self.projects()[1]

    def validate(self, scope):
        if self.alias:
            data = query(self.alias, "validate", *scope.roots)
            if data.get("home") != self.home or not data.get("valid"):
                raise ValueError(f"Check your project folders on {self.name}.")
        else:
            scope.validate_local()


class Machines:
    def __init__(self):
        local = Machine.local()
        self.known = {"local": local}
        self.active = "local"
        self.error = False
        self.path = paths.SETTINGS.parent / (
            "servers-managed.json" if policy.current.managed else "servers.json"
        )
        if not policy.current.providers:
            return
        self.document = config.Document(self.path, 4 * 1024**2)
        if self.document.raw is None and not self.document.blocked:
            return
        try:
            obj = self.document.load()
            if not isinstance(obj["machines"], list):
                raise ValueError()
            seen = set()
            names = set()
            for data in obj["machines"]:
                name = data["name"]
                alias = data["alias"]
                if not isinstance(name, str) or not name.isprintable() or not 0 < len(name) <= 32:
                    raise ValueError()
                if alias != "":
                    ssh(alias, "info")
                home = directory(data["home"]) if alias else local.home
                scope = data["scope"]
                if not isinstance(scope["extra"], list):
                    raise ValueError()
                choice = Scope(home + "/Projects", tuple(scope["extra"]), scope["selected"])
                m = Machine(name, alias, home, choice) if alias else replace(local, scope=choice)
                if m.key in seen or m.name.casefold() in names:
                    raise ValueError()
                seen.add(m.key)
                names.add(m.name.casefold())
                self.known[m.key] = m
            if obj["active"] not in self.known:
                raise ValueError()
            self.active = obj["active"]
        except ValueError, TypeError, AttributeError, KeyError, OSError, RecursionError:
            self.document.repair = True
            self.known = {"local": local}
            self.active = "local"
            self.error = True

    @property
    def current(self):
        return self.known[self.active]

    def save(self, machine=None, remove=None):
        if not policy.current.providers:
            raise PermissionError("Assistant servers are disabled.")
        new = self.known.copy()
        if remove and remove != "local":
            new.pop(remove, None)
        if machine:
            if any(
                v.name.casefold() == machine.name.casefold() and v.key != machine.key for v in new.values()
            ):
                raise ValueError("That machine name is already in use.")
            new[machine.key] = machine
        current = machine.key if machine else (self.active if self.active in new else "local")
        value = {"machines": [asdict(v) for v in new.values()], "active": current}
        self.document.save(value, indent=2)
        self.known = new
        self.active = current
        self.error = False


class Connection:
    """Hold the private SSH stream for as long as this desktop session needs it."""

    def __init__(self, machine, product):
        if product not in ("QCodex", "Codex"):
            raise ValueError("Select QCodex or Codex.")
        policy.require_provider(product)
        if machine.alias and not policy.current.permits_host(machine.alias):
            raise PermissionError("SSH to this computer is disabled.")
        self.machine = machine
        self.product = product
        self._lock = threading.Lock()
        self._path = self._process = self._directory = None
        self.closed = False

    def ensure(self, stop):
        policy.require_provider(self.product)
        with self._lock:
            check(stop)
            if self.closed:
                raise RuntimeError("The connection has closed.")
            if not self.machine.alias:
                from .bridge import socket_path

                return socket_path(self.product)
            if self._process and self._process.poll() is None and self._path.is_socket():
                return self._path
            self._disconnect()
            try:
                self._directory = tempfile.TemporaryDirectory(prefix="s-", dir=paths.RUN)
                self._path = Path(self._directory.name) / "rpc"
                if len(os.fsencode(self._path)) >= 106 or ":" in str(self._path):
                    raise RuntimeError("Use a shorter private runtime directory for SSH.")
                directory = "/tmp/codi-voice-" + secrets.token_hex(12)
                cmd = ssh(
                    self.machine.alias,
                    "serve",
                    self.product,
                    directory,
                    forward=f"{self._path}:{directory}/rpc",
                )
                proc = self._process = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
                )
                deadline = time.monotonic() + 48
                while time.monotonic() < deadline and not self.closed:
                    check(stop)
                    if select.select([proc.stdout], [], [], 0.18)[0]:
                        line = proc.stdout.readline(2048)
                        if not line:
                            break
                        try:
                            info = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(info, dict) and info.get("ready") == self.product:
                            if info.get("home") != self.machine.home:
                                raise RuntimeError("The remote account changed. Reconnect this machine.")
                            if self._path.is_socket():
                                return self._path
                            break
                raise RuntimeError(
                    f"Could not open {self.product} on {self.machine.name}. Check the SSH connection, launcher and sign-in."
                )
            except BaseException:
                self._disconnect()
                raise

    def _disconnect(self):
        if proc := self._process:
            self._process = None
            proc.stdin.close()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                terminate(proc)
            proc.stdout.close()
        if self._directory:
            self._directory.cleanup()
            self._directory = self._path = None

    def close(self):
        self.closed = True
        with self._lock:
            self._disconnect()
