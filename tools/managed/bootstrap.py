"""Run from a selected managed release. The interpreter must be isolated."""

import os
import runpy
import sys
from pathlib import Path


def start():
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        raise SystemExit("Use the managed Codi Voice launcher.")
    os.umask(0o077)
    root = Path(__file__).resolve().parent
    sys._codi_release = root
    sys.path.extend((str(root / "app"), str(root / "python"), "/usr/lib/python3/dist-packages"))
    if sys.argv[1:] == ["--control-worker"]:
        from codi_voice import control_scan

        return control_scan.main()
    if sys.argv[1:2] == ["--cluster-worker"]:
        from codi_voice import policy

        policy.initialize()
        if policy.current.shared or len(sys.argv) != 3 or sys.argv[2] not in map(str, range(21)):
            return 2
        del sys.argv[1]
        runpy.run_module("codi_voice.diarize", run_name="__main__")
        return 0
    from codi_voice.__main__ import main

    return main()


if __name__ == "__main__":
    sys.exit(start())
