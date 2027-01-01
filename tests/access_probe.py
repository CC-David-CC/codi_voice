"""Inspect only the designated fixture process on a private accessibility bus."""

import json
import os
import sys

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402


def inspect(node, found, level=0):
    if node.get_state_set().contains(Atspi.StateType.SHOWING):
        role = node.get_role_name()
        name = node.get_name()
        if name:
            found.append((role, name))
    if level > 28:
        return
    for i in range(node.get_child_count()):
        child = node.get_child_at_index(i)
        if child:
            inspect(child, found, level + 1)


def main():
    assert os.environ.get("CODI_TEST_DISPLAY") == os.environ["DISPLAY"]
    assert os.environ["DISPLAY"] not in (":0", ":0.0")
    assert int(sys.argv[1]) == os.getppid()
    Atspi.init()
    try:
        root = Atspi.get_desktop(0)
        found = []
        for i in range(root.get_child_count()):
            app = root.get_child_at_index(i)
            if app.get_process_id() == os.getppid():
                inspect(app, found)
        print(json.dumps(found))
    finally:
        Atspi.exit()


if __name__ == "__main__":
    main()
