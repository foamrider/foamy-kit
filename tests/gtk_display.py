"""Private GTK display for widget integration tests; never inherit a desktop socket."""

import contextlib
import os
import select
import subprocess
import tempfile
from unittest.mock import patch


@contextlib.contextmanager
def private_display():
    with tempfile.TemporaryDirectory() as scratch, contextlib.ExitStack() as cleanup:
        cleanup.enter_context(
            patch.dict(
                os.environ,
                {
                    "PATH": "/usr/bin",
                    "HOME": scratch,
                    "XDG_RUNTIME_DIR": scratch,
                    "DBUS_SESSION_BUS_ADDRESS": f"unix:path={scratch}/unused-bus",
                    "GDK_BACKEND": "broadway",
                    "BROADWAY_DISPLAY": ":0",
                    "GSETTINGS_BACKEND": "memory",
                    "GTK_A11Y": "test",
                },
                clear=True,
            )
        )
        daemon = subprocess.Popen(
            ["gtk4-broadwayd", "--unixsocket", f"{scratch}/http.socket", ":0"], stdout=subprocess.PIPE
        )
        cleanup.callback(daemon.stdout.close)
        cleanup.callback(daemon.wait, 5)
        cleanup.callback(daemon.terminate)
        # This line is emitted when the daemon can accept a client on the private socket.
        if not select.select([daemon.stdout], [], [], 5)[0] or not daemon.stdout.readline().startswith(
            b"Listening on "
        ):
            raise RuntimeError("Private GTK test display did not start")
        yield


def descendants(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from descendants(child)
        child = child.get_next_sibling()
