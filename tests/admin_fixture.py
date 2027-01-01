"""Negative release tests and optional full signed deployment in check-managed.sh."""

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, "/qa")
HELPERS = Path("/usr/local/libexec/codi-voice")


def run(*cmd, ok=True):
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=200)
    if bool(result.returncode == 0) != ok:
        raise AssertionError((cmd, result.returncode, result.stdout[-480:], result.stderr[-480:]))
    if not ok:
        assert result.stderr.strip() and "Traceback" not in result.stderr
    return result.stdout


def tool(*args, ok=True):
    return run("/usr/bin/python3", "-I", "-B", "-S", HELPERS / "codi_admin.py", *args, ok=ok)


def sign(root):
    data = root / "manifest.json"
    run("gpg", "--batch", "--yes", "--detach-sign", "--output", root / "manifest.sig", data)
    return hashlib.sha256(data.read_bytes()).hexdigest()


def sample(module, version):
    folder = Path("/opt") / version
    folder.mkdir(mode=0o700)
    files = {}
    for name in module.REQUIRED:
        f = folder / name
        f.parent.mkdir(exist_ok=True, parents=True)
        data = f"Inert release fixture {version}\n".encode()
        if name == "app/codi_voice/policy_schema.py":
            data = (HELPERS / "policy_schema.py").read_bytes()
        f.write_bytes(data)
        files[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    (folder / "manifest.json").write_bytes(
        module.canonical(
            dict(format=1, app="codi-voice", target=module.TARGET, version=version, files=files)
        )
    )
    return folder


def basic(admin):
    a, b = (sample(admin, v) for v in ("1.0.0", "1.1.0"))
    first = sign(a)
    tool("stage", b, first, ok=False)
    second = sign(b)
    tool("stage", b, first, ok=False)
    (b / "manifest.sig").write_bytes((a / "manifest.sig").read_bytes())
    tool("stage", b, second, ok=False)
    sign(b)
    admin.TRUST.chmod(0o666)
    tool("stage", a, first, ok=False)
    admin.TRUST.chmod(0o644)
    tool("stage", a, first)
    assert not admin.ACTIVE.is_symlink()
    tool("activate", first, ok=False)
    shutil.copyfile("/fixtures/local.json", admin.POLICY)
    admin.POLICY.chmod(0o664)
    tool("activate", first, ok=False)
    admin.POLICY.chmod(0o644)
    admin.POLICY.write_text('{"version":1,"profile":"shared","allow":["terminal"]}')
    tool("activate", first, ok=False)
    shutil.copyfile("/fixtures/local.json", admin.POLICY)
    validator = HELPERS / "policy_schema.py"
    schema = validator.read_bytes()
    validator.write_bytes(schema + b"\n")
    tool("activate", first, ok=False)
    validator.write_bytes(schema)
    admin.BIN.parent.mkdir(exist_ok=True)
    admin.BIN.write_text("other program")
    tool("activate", first, ok=False)
    assert not admin.ACTIVE.is_symlink() and admin.BIN.read_text() == "other program"
    admin.BIN.unlink()
    tool("activate", first)
    assert admin.current() == first
    assert first in tool("verify")
    leaf = b / "launch"
    original = leaf.read_bytes()
    leaf.write_bytes(b"!" * len(original))
    tool("stage", b, second, ok=False)
    assert not (admin.VERSIONS / second).exists()
    leaf.unlink()
    leaf.symlink_to(a / "launch")
    tool("stage", b, second, ok=False)
    leaf.unlink()
    leaf.write_bytes(original)
    assert first in tool("verify") and admin.current() == first
    tool("stage", b, second)
    stray = admin.VERSIONS / second / "app" / "unlisted.py"
    stray.write_text("unexpected")
    tool("activate", second, ok=False)
    assert admin.current() == first
    stray.unlink()
    tool("activate", second)
    assert admin.current() == second
    change = admin.VERSIONS / second / "launch"
    change.chmod(0o755)
    tool("verify", ok=False)
    change.write_bytes(b"!" * len(original))
    change.chmod(0o555)
    tool("verify", ok=False)
    tool("activate", first)
    assert first in tool("verify") and admin.current() == first
    print(
        "Verified signatures, digest, policy permissions, path conflicts, modified files, links, extra files and rollback.",
        flush=True,
    )
    return first


def desktop(admin):
    # Xvfb sees only the test namespace. The display socket and home are disposable.
    with subprocess.Popen(
        ["/qa/Xvfb", ":87", "-screen", "0", "1280x720x24", "-nolisten", "tcp", "-noreset"],
        stdout=subprocess.DEVNULL,
    ) as display:
        try:
            for _ in range(100):
                if Path("/tmp/.X11-unix/X87").is_socket() or display.poll() is not None:
                    break
                time.sleep(0.05)
            assert display.poll() is None
            env = dict(
                os.environ,
                DISPLAY=":87",
                GDK_BACKEND="x11",
                NO_AT_BRIDGE="1",
                DBUS_SESSION_BUS_ADDRESS="unix:path=/tmp/no-user-bus",
                GIO_USE_VFS="local",
                G_DEBUG="fatal-criticals",
            )
            for flag, profile in (("--shared", "Shared"), ("--notes", "Managed")):
                old = admin.POLICY.read_bytes()
                with subprocess.Popen([admin.BIN, flag], env=env, stderr=subprocess.PIPE, text=True) as app:
                    try:
                        title = "Codi Voice • " + profile
                        for _ in range(120):
                            if app.poll() is not None:
                                break
                            if title in run("xwininfo", "-display", ":87", "-root", "-tree"):
                                time.sleep(0.4)
                                break
                            time.sleep(0.05)
                        else:
                            raise AssertionError(f"Window did not appear for {profile}")
                        if app.poll() is not None:
                            raise AssertionError((profile, app.stderr.read()[-750:]))
                        if flag == "--shared":
                            admin.POLICY.unlink()
                        else:
                            replacement = admin.POLICY.with_name("next.json")
                            shutil.copyfile("/fixtures/shared.json", replacement)
                            replacement.chmod(0o644)
                            replacement.replace(admin.POLICY)
                        for _ in range(90):
                            tree = run("xwininfo", "-display", ":87", "-root", "-tree")
                            if "Codi Voice • Restart required" in tree:
                                break
                            time.sleep(0.05)
                        else:
                            raise AssertionError(f"{profile} kept using its old policy")
                        for line in tree.splitlines():
                            if title in line:
                                mapping = run("xwininfo", "-display", ":87", "-id", line.split()[0])
                                assert "IsUnMapped" in mapping
                    finally:
                        app.terminate()
                        _, errors = app.communicate(timeout=5)
                        admin.POLICY.write_bytes(old)
                        admin.POLICY.chmod(0o644)
                        assert "Traceback" not in errors and "CRITICAL" not in errors, errors[-700:]
            print("Verified Shared and Managed GTK windows through the installed launcher.", flush=True)
            print("Verified removal and replacement of a running installation's policy.", flush=True)
        finally:
            display.terminate()


def full(admin, previous):
    # Use a separate copy in the private filesystem. Never sign the caller's input.
    unsigned = Path("/unsigned")
    dest = Path("/opt/qa-release")
    shutil.copytree(unsigned, dest, symlinks=True)
    assert not (dest / "manifest.sig").exists() and not (dest / "manifest.sig").is_symlink()
    approved = sign(dest)
    print(tool("stage", dest, approved), end="", flush=True)
    print(tool("activate", approved), end="", flush=True)
    print(tool("verify"), end="", flush=True)
    app = admin.BIN
    home = Path.home()
    assert home == Path("/home/tester")
    run("desktop-file-validate", admin.DESKTOP)
    assert json.loads(run(app, "--policy"))["profile"] == "managed"
    assert json.loads(run(app, "--check-policy", "../fixtures/history.json"))["allow"] == ["agent_activity"]
    run(app, "--chats", ok=False)
    run(app, "--screen", ok=False)
    policy = admin.POLICY
    shutil.copyfile("/fixtures/shared.json", policy)
    assert json.loads(run(app, "--policy"))["profile"] == "shared"
    for flag in ("--screen", "--notes", "--chats", "--recordings"):
        run(app, flag, ok=False)
    policy.unlink()
    run(app, "--policy", ok=False)
    folder = policy.parent
    folder.rename("/etc/disabled")
    run(app, "--policy", ok=False)
    Path("/etc/disabled").rename(folder)
    assert not (home / ".local").exists()
    shutil.copyfile("/fixtures/local.json", policy)
    policy.chmod(0o644)
    os.environ["PYTHONPATH"] = "/home/tester"
    (home / "sitecustomize.py").write_text("raise SystemExit('unexpected import')")
    result = run(app, "--doctor")
    print(
        "Verified desktop entry, isolated Python, required policy and",
        result.count("Ready"),
        "doctor checks.",
        flush=True,
    )
    if Path("/qa/Xvfb").exists():
        desktop(admin)
    subprocess.run(["/usr/bin/python3", "-I", "-B", "-S", "/qa/release_smoke.py"], check=True, timeout=280)
    marker = home / ".local/share/codi-voice/recordings/fixture.txt"
    marker.write_text("Retain this example.")
    tool("activate", previous)
    assert marker.read_text() == "Retain this example."
    print("Verified rollback preserved independent user state.", flush=True)


def main():
    assert os.getenv("CODI_MANAGED_TEST") == "yes" and os.getuid() == 0
    assert Path("/proc/self/uid_map").read_text().split()[1] != "0"
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    assert os.environ["GNUPGHOME"] == "/tmp/key" and str(Path.cwd()) == "/qa"
    import codi_admin as admin

    for folder in ("/opt", "/etc", "/usr", "/usr/local"):
        Path(folder).chmod(0o755)
    HELPERS.mkdir(parents=True)
    HELPERS.chmod(0o755)
    HELPERS.parent.chmod(0o755)
    for name in ("codi_admin.py", "policy_schema.py"):
        shutil.copyfile(Path("/qa") / name, HELPERS / name)
        (HELPERS / name).chmod(0o644)
    Path("/tmp/key").mkdir(mode=0o700)
    admin.TRUST.parent.mkdir(mode=0o755)
    admin.TRUST.parent.chmod(0o755)
    run(
        "gpg",
        "--batch",
        "--pinentry-mode",
        "loopback",
        "--passphrase",
        "",
        "--quick-gen-key",
        "Codi disposable installer test <fixture@example.invalid>",
        "ed25519",
        "sign",
        "1d",
    )
    run("gpg", "--batch", "--output", admin.TRUST, "--export")
    admin.TRUST.chmod(0o644)
    previous = basic(admin)
    if Path("/unsigned/manifest.json").is_file():
        full(admin, previous)


if __name__ == "__main__":
    main()
