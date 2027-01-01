"""Invalidate short-lived I/O when the desktop locks or the machine sleeps.

No inhibitors and no power changes. A paused or active meeting may span a
desktop lock, but a suspended device cannot be a continuous audio source.
"""

from __future__ import annotations

import time

from . import policy

SCREEN_SAVERS = (
    ("org.xfce.ScreenSaver", "/org/xfce/ScreenSaver"),
    ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver"),
    ("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver"),
)
MANAGER = "org.freedesktop.login1.Manager"
LOGIN = "org.freedesktop.login1"
POWER = ("PrepareForSleep", "PrepareForShutdown")
GAP = 2.0


def sleep_time():
    # Unlike civil time, these two Linux clocks are unaffected by setting the
    # date. Retry if the worker was descheduled between the two reads.
    for _ in range(3):
        first = time.clock_gettime(time.CLOCK_MONOTONIC)
        boot = time.clock_gettime(time.CLOCK_BOOTTIME)
        end = time.clock_gettime(time.CLOCK_MONOTONIC)
        if end - first < 0.05:
            break
    return boot - end


class Session:
    def __init__(self):
        self.absence = self.suspension = 0
        self.blocks = frozenset()

    def update(self, reason, active):
        if active:
            if reason in self.blocks:
                return False
            self.blocks = self.blocks | {reason}
            self.invalidate(reason in POWER)
            return True
        if reason not in self.blocks and reason in POWER:
            # A process might receive the wake notification only.
            self.invalidate(True)
            return True
        self.blocks = self.blocks - {reason}
        return False

    def invalidate(self, sleep):
        self.absence += 1
        if sleep:
            self.suspension += 1


current = Session()


def away():
    return bool(current.blocks) or not policy.fresh()


class Guard:
    """Keep checking in worker threads, even when GTK cannot process a signal."""

    def __init__(self, *, meeting=False):
        self.meeting = meeting
        self.start = self.generation()
        self.denied = away()
        self.slept = sleep_time()

    def generation(self):
        return current.suspension if self.meeting else current.absence

    def expired(self):
        return (
            self.denied
            or not policy.fresh()
            or self.generation() != self.start
            or sleep_time() - self.slept > GAP
        )


class Playback:
    def __init__(self, token):
        self.token = token
        self.guard = Guard()

    def is_set(self):
        return self.token.is_set() or self.guard.expired()

    def wait(self, timeout):
        return self.is_set() or self.token.wait(timeout) or self.is_set()


class Watch:
    """Use only the desktop service and logind. No network or session enumeration."""

    def __init__(self, owner, callback):
        from gi.repository import Gio, GLib

        self.closed = False
        self.callback = callback
        self.subscriptions = []
        self.slept = sleep_time()
        self.timer = GLib.timeout_add_seconds(1, self.poll)
        owner.connect("destroy", self.close)
        for bus in (Gio.BusType.SYSTEM, Gio.BusType.SESSION):
            try:
                connection = Gio.bus_get_sync(bus, None)
            except GLib.Error:
                continue
            if bus == Gio.BusType.SYSTEM:
                for signal in POWER:
                    self.listen(connection, LOGIN, MANAGER, signal, "/org/freedesktop/login1")
                continue
            for service, path in SCREEN_SAVERS:
                self.listen(connection, service, service, "ActiveChanged", path)
                self.listen(
                    connection,
                    "org.freedesktop.DBus",
                    "org.freedesktop.DBus",
                    "NameOwnerChanged",
                    "/org/freedesktop/DBus",
                    service,
                )
                # Query only a running screensaver. Never start one as a side effect.
                try:
                    status = connection.call_sync(
                        service,
                        path,
                        service,
                        "GetActive",
                        None,
                        GLib.VariantType.new("(b)"),
                        Gio.DBusCallFlags.NO_AUTO_START,
                        160,
                        None,
                    )
                except GLib.Error:
                    continue
                if status.unpack() == (True,):
                    self.change(service, True)

    def listen(self, connection, sender, interface, member, path, name=None):
        from gi.repository import Gio

        key = connection.signal_subscribe(
            sender, interface, member, path, name, Gio.DBusSignalFlags.NONE, self.signal
        )
        self.subscriptions.append((connection, key))

    def signal(self, _, sender, path, interface, member, params):
        if self.closed:
            return
        if member == "NameOwnerChanged":
            name, previous, new = params.unpack()
            if previous and not new and name in current.blocks:
                self.change(name, False)
        elif params.get_type_string() == "(b)":
            self.change(member if interface == MANAGER else interface, params.unpack()[0])

    def change(self, reason, active):
        if reason in POWER:
            self.slept = sleep_time()
        if current.update(reason, active):
            self.callback(reason in POWER)

    def poll(self):
        elapsed = sleep_time()
        if elapsed - self.slept > GAP:
            self.slept = elapsed
            current.invalidate(True)
            self.callback(True)
        return True

    def close(self, *_):
        from gi.repository import GLib

        if self.closed:
            return
        self.closed = True
        GLib.source_remove(self.timer)
        for connection, key in self.subscriptions:
            connection.signal_unsubscribe(key)
        self.subscriptions.clear()
        current.blocks = frozenset()
