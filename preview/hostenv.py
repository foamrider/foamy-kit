"""Host-environment helpers for plugin tests: load the host's shell QML and
data, never its scripts, the machine's audio server or its system bus.

Shared from the foamy-kit checkout; plugins import it the way they import the
harness (it is not synced into plugins):

  KIT = Path(os.environ.get("FOAMY_KIT", Path.home() / "GitHub/Personal/foamy-kit"))
  sys.path.insert(0, str(KIT / "preview"))
  import harness, hostenv

harness.Run already applies isolate() to every run. Use these for what runs
outside it, or for more than it does:

  env = hostenv.isolate(dict(os.environ), base)      # a qs, notify-send… a test starts itself
                                                     # (session_bus=… for its own bus)
  env.update(hostenv.make(base, app))                # private OMARCHY_PATH, logging omarchy-* stubs
  …
  hostenv.check(env, log_text, *hostenv.calls(base)) # no host script could run, and none did
  plugin = hostenv.fake_helper_plugin(PLUGIN, work / "plugin", "foamy-x-helper", script)
  with hostenv.ProcessGroup(["qs", "-p", str(app)], env=env) as shell:  # its own qs, killed with
      shell.wait(60)                                 # everything its Processes started

The Omarchy tree is the installed /usr/share/omarchy: OMARCHY_TEST_ROOT (a
tree with shell/ and default/) selects another one; FOAMY_HOST_45, FOAMY_HOST_46 or
OMARCHY_SHELL_PATH (a shell/ directory) select its parent. The tree only
says which bin directories to block and which data to expose; which release
a run simulates is the harness's choice (harness.resolve_host()).
Standard library only.
"""

import ctypes
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

INSTALLED_BIN = "/usr/share/omarchy/bin"
ARCHES = ("x86_64", "aarch64")
CALLS_LOG = "omarchy-calls.log"
# What fake_helper_plugin() leaves out of the copy by default.
COPY_IGNORE = (".git", "bin", "target", "tests", "__pycache__", "preview.png")
try:
    _LIBC = ctypes.CDLL(None, use_errno=True)
except OSError:
    _LIBC = None
PR_SET_PDEATHSIG = 1


def host_variable(name):
    """The environment variable that points at host `name` (FOAMY_HOST_46)."""
    return f"FOAMY_HOST_{name.replace('.', '')}"


# Host shells. A host name is an Omarchy release whose shell the harness
# knows how to simulate ("4.5", "4.6"); INSTALLED is the installed shell,
# whatever release it is. The installed release comes from the package
# manager's record of the `omarchy` package (pacman's local database), never
# from /usr/share/omarchy/version, which the package leaves stale.
# FOAMY_HOST_45 / FOAMY_HOST_46 point at a shell of that release (an
# extracted package's usr/share/omarchy/shell). An override that is the
# installed shell of another release (a symlink, a bind mount, a copy) is
# ignored with a note, and one inside an extracted package whose .PKGINFO
# names another release, or whose Bar.qml draws the other bar window shape,
# is refused, so a run is never labelled with a release it does not run.
#
# Legacy: plugin tests written for 4.5 call Run("4.5") literally. Until they
# move to available_hosts() or INSTALLED, a non-strict "4.5" with no 4.5
# shell runs on the installed shell under its own name (run.host_name,
# FOAMY_HOST), with a note on stderr. Remove the alias once no plugin passes
# "4.5" literally. Strict callers (render.py --host 4.5) get 4.5 or an error.
# 4.0 support ended with kit 0.9.0: asking for it fails with a clear message;
# FOAMY_HOST_40 is ignored.
INSTALLED = "installed"
KNOWN_HOSTS = ("4.5", "4.6")
TEST_ROOT = "test-root"
LEGACY_HOST = "4.5"
RETIRED_HOSTS = {
    "4.0": "Omarchy 4.0 is no longer supported (foamy-kit 0.9.0 dropped it; FOAMY_HOST_40 is ignored); "
    "drop the 4.0 case"
}
# How each release's bar window is shaped: 4.5 maps one window over the
# whole screen and paints the strip inside it; 4.6 maps a window the size of
# the strip on its edge. ScreenSim builds the matching window
# (FOAMY_BAR_WINDOW).
BAR_WINDOW = {"4.5": "screen", "4.6": "strip"}
# The root the installed system lives under (pacman's --root); tests point it
# at a fake root.
PACKAGE_ROOT = Path(os.environ.get("FOAMY_PACKAGE_ROOT") or "/")
INSTALLED_SHELL = PACKAGE_ROOT / "usr/share/omarchy/shell"
# Files whose bytes tell two shell trees apart (the bar and popup geometry).
_FINGERPRINT = ("Ui/KeyboardPanel.qml", "Ui/PopupCard.qml", "plugins/bar/Bar.qml")
_NOTED = set()


def _note(text):
    if text not in _NOTED:
        _NOTED.add(text)
        print(f"harness: {text}", file=sys.stderr, flush=True)


def release_of(version):
    """'4.6.0-1' -> '4.6'; None for a version that is not major.minor[...]."""
    match = re.fullmatch(r"(?:[0-9]+:)?([0-9]+)\.([0-9]+)(?:[.\w+~-]*)", version or "")
    return f"{match.group(1)}.{match.group(2)}" if match else None


def _package_fields(text):
    """pacman `desc` fields: {"NAME": ["omarchy"], "VERSION": ["4.6.0-1"], …}."""
    fields, key = {}, None
    for line in text.splitlines():
        if line.startswith("%") and line.endswith("%") and len(line) > 2:
            key = line[1:-1]
            fields[key] = []
        elif line and key:
            fields[key].append(line)
        elif not line:
            key = None
    return fields


def installed_package():
    """(version, problem): the installed `omarchy` package's version from
    pacman's local database under PACKAGE_ROOT, or why it can't be told."""
    db = PACKAGE_ROOT / "var/lib/pacman/local"
    found = []
    try:
        entries = sorted(db.glob("omarchy-*/desc"))
    except OSError as error:
        return None, f"cannot read the package database {db}: {error}"
    for desc in entries:
        try:
            fields = _package_fields(desc.read_text(encoding="utf-8", errors="replace"))
        except OSError as error:
            return None, f"cannot read {desc}: {error}"
        if fields.get("NAME") == ["omarchy"] and len(fields.get("VERSION", [])) == 1:
            found.append(fields["VERSION"][0])
    if not found:
        return None, f"no installed omarchy package in {db}; set {host_variable('4.6')} or {host_variable('4.5')}"
    if len(found) > 1:
        return None, f"several omarchy packages in {db}: {', '.join(found)}"
    return found[0], None


def installed_host():
    """(release, problem): the installed shell's release, e.g. "4.6"."""
    version, problem = installed_package()
    if problem:
        return None, problem
    release = release_of(version)
    if release not in KNOWN_HOSTS:
        return (
            None,
            f"the installed shell is Omarchy {version}, which the harness does not know (known: {', '.join(KNOWN_HOSTS)})",
        )
    if not (INSTALLED_SHELL / "Commons").is_dir() or not (INSTALLED_SHELL / "Ui").is_dir():
        return None, f"the omarchy {version} package is installed but {INSTALLED_SHELL} has no shell"
    shape = _bar_window_of(INSTALLED_SHELL)
    if shape is not None and shape != BAR_WINDOW[release]:
        return None, f"the omarchy package says {version}, but {INSTALLED_SHELL} draws a {shape} bar window"
    return release, None


def _same_directory(a, b):
    try:
        return a.samefile(b)
    except OSError:
        return False


def _copied_geometry(a, b):
    """Compare the files used to recognize legacy unlabelled copies of the installed tree."""
    try:
        return all((a / name).read_bytes() == (b / name).read_bytes() for name in _FINGERPRINT)
    except OSError:
        return False


def _packaged_release(shell):
    """(Release, problem) from the extracted omarchy package, when its metadata exists."""
    path = Path(shell).resolve()
    if path.parts[-4:] != ("usr", "share", "omarchy", "shell"):
        return None, None
    info = path.parents[3] / ".PKGINFO"
    try:
        text = info.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None, None
    except OSError as error:
        return None, f"cannot read {info}: {error}"
    names = re.findall(r"^pkgname = (.+)$", text, re.M)
    versions = re.findall(r"^pkgver = (.+)$", text, re.M)
    if names != ["omarchy"] or len(versions) != 1:
        return None, f"{info} does not identify one omarchy package version"
    return release_of(versions[0]) or versions[0], None


# How a shell's own Bar.qml sizes its bar window: 4.6 sizes the surface to
# the strip (surfaceThickness), 4.5 to the screen. A tree with neither line
# says nothing, and its variable is trusted.
_BAR_WINDOW_MARKERS = {
    "strip": "property int surfaceThickness",
    "screen": "implicitHeight: root.vertical ? 0 : (screen ? screen.height : thickness)",
}


def _bar_window_of(shell):
    """The bar window shape `shell`'s Bar.qml draws: "strip", "screen" or None."""
    try:
        text = (Path(shell) / "plugins/bar/Bar.qml").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    shapes = [shape for shape, marker in _BAR_WINDOW_MARKERS.items() if marker in text]
    return shapes[0] if len(shapes) == 1 else None


def _fixture_host(path, name=None):
    """Resolve an extracted shell. Only a named override may supply a missing release."""
    path = Path(path).absolute()
    source = f"{host_variable(name)}={path}" if name else str(path)
    if not (path / "Commons").is_dir() or not (path / "Ui").is_dir():
        return None, None, f"host {name or TEST_ROOT} not found at {path}"
    packaged, problem = _packaged_release(path)
    if problem:
        return None, None, problem
    installed_tree = _same_directory(path, INSTALLED_SHELL) or (
        not packaged and _copied_geometry(path, INSTALLED_SHELL)
    )
    if installed_tree:
        installed, problem = installed_host()
        if problem:
            return None, None, problem
        if packaged and packaged != installed:
            return None, None, f"{source}: .PKGINFO says {packaged}, but the installed package is {installed}"
        if name and name != installed:
            _note(f"{source} is the installed shell, which is Omarchy {installed}; ignored")
            return None, None, None
        return installed, path, None
    if name and packaged and packaged != name:
        return None, None, f"{source} is Omarchy {packaged} (its .PKGINFO), not {name}"
    shape = _bar_window_of(path)
    release = packaged or name or next((r for r in KNOWN_HOSTS if BAR_WINDOW[r] == shape), None)
    if release not in KNOWN_HOSTS:
        return None, None, f"cannot identify a supported Omarchy release at {path} (package: {packaged})"
    if shape and shape != BAR_WINDOW[release]:
        return None, None, f"{source} draws a {shape} bar window, which Omarchy {release} does not"
    return release, path, None


def test_shell():
    """Selector and shell directory for tests that run once on one configured host."""
    if root_path := os.environ.get("OMARCHY_TEST_ROOT"):
        return "test-root", Path(root_path).absolute() / "shell"
    for selector, key in (("4.5", "FOAMY_HOST_45"), ("4.6", "FOAMY_HOST_46"), ("test-root", "OMARCHY_SHELL_PATH")):
        if shell := os.environ.get(key):
            # A legacy release alias can point back at a newer installed shell.
            # Leave the next explicit fixture eligible when that alias is ignored.
            if selector in KNOWN_HOSTS and _fixture_host(shell, selector) == (None, None, None):
                continue
            return selector, Path(shell).absolute()
    return "installed", Path(os.environ.get("FOAMY_PACKAGE_ROOT") or "/") / "usr/share/omarchy/shell"


def root():
    """The Omarchy tree the tests load (shell/, default/)."""
    return test_shell()[1].parent


def host_bins(*extra):
    """Real paths of Omarchy's bin directories: the installed one, the test
    tree's, the caller's $OMARCHY_PATH/bin and any `extra`."""
    bins = [INSTALLED_BIN, root() / "bin", *extra]
    if os.environ.get("OMARCHY_PATH"):
        bins.append(Path(os.environ["OMARCHY_PATH"]) / "bin")
    return {os.path.realpath(b) for b in bins}


def in_appdir(path):
    """True for a path inside the running AppImage ($APPDIR)."""
    appdir = (os.environ.get("APPDIR") or "").rstrip("/")
    return bool(appdir) and (path == appdir or path.startswith(appdir + "/"))


def is_mise_shim_dir(path):
    """True for mise's shim or command-wrapper directories: under an isolated
    HOME or XDG_STATE_HOME, mise rejects mise.toml as untrusted and exits 1."""
    for candidate in (Path(path), Path(os.path.realpath(path))):
        parts = candidate.parts
        if parts[-2:] == ("mise", "shims") or parts[-3:] == ("mise", "command-wrappers", "bin"):
            return True
    return False


# sun_path is 108 bytes with its NUL; a longer socket path can't be bound.
SOCKET_PATH_MAX = 107
# Where qs binds its IPC socket under XDG_RUNTIME_DIR. Instance ids are 11
# characters on Quickshell 0.3; 16 leaves room.
QS_IPC_SOCKET = "quickshell/by-id/" + "x" * 16 + "/ipc.sock"


def socket_problem(runtime):
    """Why qs's IPC socket under `runtime` can't be bound, or None."""
    socket = Path(runtime) / QS_IPC_SOCKET
    length = len(os.fsencode(str(socket)))
    if length <= SOCKET_PATH_MAX:
        return None
    return (
        f"harness: qs's IPC socket under {runtime} would be about {length} bytes, past the unix limit of "
        f"{SOCKET_PATH_MAX}; use a shorter XDG_RUNTIME_DIR"
    )


def socket_dir(prefix="foamy-kit-s-"):
    """A new 0700 directory for a run's sockets whose paths fit
    SOCKET_PATH_MAX: in the temp dir when that is short enough, else /tmp."""
    full_prefix = f"{prefix}{os.getpid()}-"
    for parent in dict.fromkeys((tempfile.gettempdir(), "/tmp")):
        # mkdtemp adds 8 characters.
        if socket_problem(Path(parent) / (full_prefix + "x" * 8) / "runtime") is None:
            return Path(tempfile.mkdtemp(prefix=full_prefix, dir=parent))
    raise SystemExit(socket_problem(Path("/tmp") / (full_prefix + "x" * 8) / "runtime"))


def library_path(value=None):
    """LD_LIBRARY_PATH (or `value`) without an AppImage's bundled libraries."""
    value = os.environ.get("LD_LIBRARY_PATH", "") if value is None else value
    return ":".join(p for p in value.split(":") if p and not in_appdir(p))


def isolated_path(value=None, *extra_bins):
    """PATH (or `value`) without Omarchy's bin directories, mise shims and $APPDIR."""
    value = os.environ.get("PATH", "/usr/bin:/bin") if value is None else value
    bins = host_bins(*extra_bins)
    return ":".join(
        p
        for p in value.split(":")
        if p and os.path.realpath(p) not in bins and not in_appdir(p) and not is_mise_shim_dir(p)
    )


# What isolate() drops unless display=True: the live compositor, Hyprland
# and X11.
DISPLAY_VARIABLES = ("WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "DISPLAY")
# isolate(): the private Omarchy tree in `base` (OMARCHY_PATH), and the log
# of the host commands its stubs refused.
_ISOLATED_TREE = "omarchy-isolated"
_REFUSED_LOG = "host-commands.log"
# A host command isolate() shadows: it logs the call and exits 127, as a
# missing command would (harness.Run's stubs do the same).
_REFUSING_STUB = """#!/bin/sh
printf '%s\\n' "${0##*/} $*" >> "@LOG@"
echo "foamy-kit hostenv: ${0##*/} is a host command; give the test a stand-in" >&2
exit 127
"""
# Tests never show anything on the live desktop unless the user sets this to
# 1 for the run: a validate run used to put test surfaces on the user's screen.
DESKTOP_OPT_IN = "FOAMY_TEST_DESKTOP"


def desktop_problem(env, what):
    """Why `what` must not run with `env`: it keeps a variable that reaches the
    live desktop (DISPLAY_VARIABLES) and the user has not set
    FOAMY_TEST_DESKTOP=1 in this process's environment. None when it may."""
    kept = [name for name in DISPLAY_VARIABLES if env.get(name)]
    if not kept or os.environ.get(DESKTOP_OPT_IN) == "1":
        return None
    return (
        f"{what} keeps {', '.join(kept)}, which reach the live desktop; tests never show anything there "
        f"unless the user opts in: set {DESKTOP_OPT_IN}=1 to run it on purpose"
    )


def isolate(env, base, session_bus=None, display=False):
    """`env` (a dict, changed in place and returned) for a process a test
    starts itself: no Omarchy bin directory or AppImage entry on PATH or
    LD_LIBRARY_PATH, no audio server, no system bus, and, like harness.Run,
    not the desktop's session bus or display. `base` is the test's temp
    dir; the dead sockets are named inside it.

    The session bus is a dead address unless `session_bus` names the test's
    own (a unix: address, e.g. `os.environ["DBUS_SESSION_BUS_ADDRESS"]`
    inside dbus-run-session): the caller's address is the desktop's in a
    terminal, where a test's qs would reach the live notification daemon and
    media players. WAYLAND_DISPLAY, HYPRLAND_INSTANCE_SIGNATURE and DISPLAY
    leave unless `display=True` (a test that runs on the live compositor
    on purpose), which raises RuntimeError unless FOAMY_TEST_DESKTOP=1 is
    set.

    No host command runs, by name or through OMARCHY_PATH: OMARCHY_PATH is
    a private tree in `base` (`omarchy-isolated`: the host's shell/ and
    default/ only, as make()'s), and every `omarchy`/`omarchy-*` command
    left on PATH (/usr/bin, a wrapper in ~/.local/bin) or in the host's bin
    directories is a stub in its bin/, first on PATH, that logs the call to
    <base>/host-commands.log and exits 127. make() puts its own stubs in
    front."""
    if session_bus is not None and not str(session_bus).startswith("unix:"):
        raise ValueError(f"session_bus must be a unix: address, not {session_bus!r}")
    if display:
        problem = desktop_problem(env, "hostenv.isolate(display=True)")
        if problem:
            raise RuntimeError(problem)
    base, host = Path(base), root()
    tree = base / _ISOLATED_TREE
    # The caller's OMARCHY_PATH is a host tree too (the session's), also when
    # it is not this process's.
    omarchy_bin = [Path(env["OMARCHY_PATH"]) / "bin"] if env.get("OMARCHY_PATH") else []
    path = [p for p in isolated_path(env.get("PATH", "/usr/bin:/bin"), *omarchy_bin).split(":") if p]
    names = {n for b in host_bins(*omarchy_bin) if os.path.isdir(b) for n in os.listdir(b) if n.startswith("omarchy-")}
    for folder in path:
        try:
            names |= {n for n in os.listdir(folder) if n == "omarchy" or n.startswith("omarchy-")}
        except OSError:
            continue
    write_commands(tree / "bin", dict.fromkeys(names, _REFUSING_STUB.replace("@LOG@", str(base / _REFUSED_LOG))))
    for name, source in (("shell", test_shell()[1]), ("default", host / "default")):
        if source.is_dir() and not (tree / name).is_symlink():
            (tree / name).symlink_to(source, target_is_directory=True)
    env["PATH"] = ":".join([str(tree / "bin"), *path])
    env["OMARCHY_PATH"] = str(tree)
    libraries = library_path(env.get("LD_LIBRARY_PATH", ""))
    if libraries:
        env["LD_LIBRARY_PATH"] = libraries
    else:
        env.pop("LD_LIBRARY_PATH", None)
    env.update(
        {
            "PULSE_SERVER": f"unix:{base}/no-pulse",
            "PIPEWIRE_REMOTE": f"{base}/no-pipewire",
            "DBUS_SYSTEM_BUS_ADDRESS": f"unix:path={base}/no-system-bus",
            # Set even when the caller had none: an unset address falls back
            # to $XDG_RUNTIME_DIR/bus, the login session's.
            "DBUS_SESSION_BUS_ADDRESS": str(session_bus) if session_bus else f"unix:path={base}/no-session-bus",
        }
    )
    for name in ("PULSE_RUNTIME_PATH", "PIPEWIRE_RUNTIME_DIR", "PULSE_COOKIE"):
        env.pop(name, None)
    if not display:
        for name in DISPLAY_VARIABLES:
            env.pop(name, None)
    return env


def write_commands(folder, commands):
    """Executable scripts {name: text} in `folder` (created)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in commands.items():
        (folder / name).write_text(text)
        (folder / name).chmod(0o755)
    return folder


def logging_stub(log):
    """A command that logs "$0 $*" to `log` and succeeds."""
    return f'#!/bin/sh\nprintf "%s\\n" "$0 $*" >> "{log}"\nexit 0\n'


def make(base, app, env=None, stubs=None, names=()):
    """A private Omarchy tree and logging stubs; returns the environment
    overrides (OMARCHY_PATH, OMARCHY_SHELL_PATH, PATH, LD_LIBRARY_PATH).

    Only `shell/` and `default/` of root() are exposed through OMARCHY_PATH;
    its `bin/` and every `omarchy-*` name of the host's bin directories (plus
    `names`) are stubs that log to <base>/omarchy-calls.log and succeed.
    `omarchy-shell` reaches this test's own shell only (`qs ipc -n -p APP`,
    APP being the shell root the test runs), never the live session. `stubs`
    ({name: script}) replaces or adds commands. PATH is `env`'s (default the
    caller's) with the stubs first and the host's bin directories gone."""
    base, host = Path(base), root()
    tree = base / "omarchy-host"
    (tree / "bin").mkdir(parents=True)
    (tree / "shell").symlink_to(test_shell()[1], target_is_directory=True)
    if (host / "default").is_dir():
        (tree / "default").symlink_to(host / "default", target_is_directory=True)
    log = base / CALLS_LOG
    found = {n for b in host_bins() if os.path.isdir(b) for n in os.listdir(b) if n.startswith("omarchy-")}
    commands = {name: logging_stub(log) for name in found | set(names) | {"omarchy-shell"}}
    commands["omarchy-shell"] = (
        f'#!/bin/sh\nprintf "%s\\n" "$0 $*" >> "{log}"\n[ "$1" = -q ] && shift\nexec qs ipc -n -p "{app}" call "$@"\n'
    )
    commands.update(stubs or {})
    stub_dir = write_commands(base / "stub-bin", commands)
    write_commands(tree / "bin", commands)
    source = env if env is not None else os.environ
    path = [str(stub_dir)] + isolated_path(source.get("PATH", "/usr/bin:/bin")).split(":")
    return {
        "OMARCHY_PATH": str(tree),
        "OMARCHY_SHELL_PATH": str(tree / "shell"),
        "PATH": ":".join(p for p in path if p),
        "LD_LIBRARY_PATH": library_path(source.get("LD_LIBRARY_PATH", "")),
    }


def calls(base):
    """Lines the make() stubs logged ("<path> <args>")."""
    log = Path(base) / CALLS_LOG
    return log.read_text(errors="replace").splitlines() if log.exists() else []


def check(env, *outputs):
    """Fails (AssertionError) when a host script could run (the host's bin
    directories on PATH, OMARCHY_PATH/bin not the stubs: a host tree such
    as the session's /usr/share/omarchy) or did (its path in one of
    `outputs`)."""
    bins = host_bins()
    assert not any(os.path.realpath(p) in bins for p in env["PATH"].split(":") if p), env["PATH"]
    if env.get("OMARCHY_PATH"):
        tree = Path(env["OMARCHY_PATH"])
        bin_dir = os.path.realpath(tree / "bin")
        assert bin_dir not in bins and Path(bin_dir).is_relative_to(os.path.realpath(tree.parent)), (
            "OMARCHY_PATH/bin must be the stub directory"
        )
    named = bins | {str(root() / "bin"), INSTALLED_BIN}
    for text in outputs:
        assert not any(b + "/" in str(text) for b in named), "a host script ran"


# kit/clipboard.sh stand-ins (clipboard_fakes()). wl-paste and
# clipboard-fixture are this one script: bash builtins only, so it starts in
# milliseconds (clipboard.sh gives a paste 2 s in all, and a Python stand-in's
# start-up alone took longer than that on a loaded machine).
CLIPBOARD_STAND_IN = r"""#!/bin/bash
state=$TEST_CLIPBOARD_STATE
if [[ ${0##*/} == clipboard-fixture ]]; then
  printf '%s' "$1" >"$state"
  exit 0
fi
mode=$(<"$state")
printf '%s' "$$" >"$state.pid"
args=$(printf ',"%s"' "$@")
printf '[%s]' "${args#,}" >"$state.args"
xs() { local s; printf -v s '%*s' "$1" ''; printf '%s' "${s// /x}"; }
case $mode in
  failure) exit 1 ;;
  ignore) trap '' TERM; exec sleep 30 ;;
  stall) exec sleep 30 ;;
  stream) while :; do xs 4096; done ;;
  slow) while :; do printf x; sleep 0.1; done ;;
  delayed) sleep 0.4; printf later ;;
  loaded) sleep 2.5; printf late ;;
  unicode) printf '%s' "/home/test/Blåbær 📁" ;;
  text:*) printf '%s' "${mode#text:}" ;;
  empty) ;;
  limit) xs 16384 ;;
  large) xs 16385 ;;
  nul) printf 'a\0b' ;;
  lines) printf 'one\r\ntwo\xe2\x80\xa8three' ;;
  breaks) printf 'a\rb\n\nc\xe2\x80\xa9d\r\n' ;;
  long) xs 400 ;;
  *) printf folder ;;
esac
"""
# Modes whose outcome is clipboard.sh's own 2 s deadline.
CLIPBOARD_DEADLINE_MODES = ("stall", "slow", "ignore")
# timeout(1) on the test's PATH. Only clipboard.sh's read (`timeout
# --signal=KILL 2s bash <clipboard.sh> _read …`) changes: the deadline modes
# keep the real 2 s, every other mode (it ends by itself) gets 60 s. Any other
# command, also one with the same 2 s, keeps its own deadline.
CLIPBOARD_TIMEOUT = r"""#!/bin/bash
case $(<"$TEST_CLIPBOARD_STATE") in
  stall | slow | ignore) ;;
  *) [[ $1 == --signal=KILL && $2 == 2s && $3 == bash && $5 == _read ]] && set -- "$1" 60s "${@:3}" ;;
esac
exec @TIMEOUT@ "$@"
"""


def clipboard_fakes(folder, env=None):
    """Stand-ins for a test of kit/clipboard.sh (run directly, or through
    SafeTextField in a qs) in `folder` (created): `wl-paste`,
    `clipboard-fixture MODE` (what the next paste does) and `timeout`.
    Returns the environment overrides: TEST_CLIPBOARD_STATE (the mode file,
    "normal" to start) and PATH, `env`'s (default the caller's) with
    `folder` first.

    Modes: normal ("folder"), text:VALUE, unicode, empty, limit (16384 bytes), large
    (16385), nul, lines (CR LF and U+2028), breaks (CR, LF LF, U+2029 and
    a trailing CR LF), long (400 bytes), delayed (0.4
    s), loaded (2.5 s: a paste on a loaded machine), failure (exit 1),
    stream (endless), and the deadline modes stall, slow (a byte per 0.1 s)
    and ignore (ignores SIGTERM). Each paste writes its argv to
    <state>.args (JSON) and its pid to <state>.pid.

    The stand-in timeout keeps clipboard.sh's 2 s for the deadline modes,
    whose outcome is that deadline, and gives every other mode 60 s, so a
    loaded machine (the paste is six processes) can't turn a paste that
    works into a timeout. It changes clipboard.sh's read only: any other
    command the test runs under timeout keeps its deadline. clipboard.sh
    itself is unchanged."""
    folder = Path(folder)
    path = (env if env is not None else os.environ).get("PATH", "/usr/bin:/bin")
    real = shutil.which("timeout", path=path)
    if not real:
        raise FileNotFoundError(f"timeout(1) is not on PATH ({path})")
    write_commands(
        folder,
        {
            "wl-paste": CLIPBOARD_STAND_IN,
            "clipboard-fixture": CLIPBOARD_STAND_IN,
            "timeout": CLIPBOARD_TIMEOUT.replace("@TIMEOUT@", real),
        },
    )
    state = folder / "clipboard-mode"
    state.write_text("normal")
    return {"TEST_CLIPBOARD_STATE": str(state), "PATH": f"{folder}:{path}"}


def die_with_parent():
    """preexec_fn: SIGKILL this child when the Python process dies."""
    if _LIBC is not None:
        _LIBC.prctl(PR_SET_PDEATHSIG, signal.SIGKILL)


def _session_of(pid):
    """(state, session id) of `pid` from /proc, or None once it is gone."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return fields[0], int(fields[3])
    except (OSError, IndexError, ValueError):
        return None


def _kill_session(sid, timeout=5.0):
    """SIGKILL what is left of session `sid` (a process the caller started
    with start_new_session) until no live member remains, or `timeout`
    seconds. A child that leads a process group of its own (coreutils
    timeout, and the helper under it) is outside the group that a stop
    signals, but still in this session; only setsid leaves it. harness.Run
    uses this too."""
    deadline = time.monotonic() + timeout
    while True:
        members = []
        for entry in Path("/proc").iterdir():
            info = _session_of(entry.name) if entry.name.isdigit() else None
            if info and info[1] == sid and info[0] != "Z":
                members.append(int(entry.name))
        if not members or time.monotonic() >= deadline:
            return
        for pid in members:
            # The pidfd holds the process the pid names now; it is checked
            # again through /proc, so a pid reused since the scan above never
            # gets the signal (at worst it goes to a process already gone).
            try:
                fd = os.pidfd_open(pid)
            except OSError:
                continue
            try:
                info = _session_of(pid)
                if info and info[1] == sid:
                    signal.pidfd_send_signal(fd, signal.SIGKILL)
            except OSError:
                pass
            finally:
                os.close(fd)
        time.sleep(0.02)


class ProcessGroup:
    """`argv` (a qs or service a test starts itself) as the leader of its own
    process group; `popen` goes to subprocess.Popen. stop() signals the
    whole group, so the scripts a shell's `Process`es started go with it:
    Popen.terminate() reaches qs alone, and a `sh -c` child's own children
    outlived it. A child that leads a group of its own (coreutils timeout)
    stays in the leader's session, and stop() kills what is left of that
    too; only a child that makes its own session (setsid) leaves. The leader
    also dies with the Python process (its children then don't). Wait
    through wait(), not `.process.wait()`: the leader stays unreaped until
    stop(), so its pid, the group and session id, can't name another group
    or session while stop() signals it.

      with hostenv.ProcessGroup(["qs", "-p", str(app), "--no-color"], env=env, stdout=log) as shell:
          shell.wait(60)       # None while it still runs
    """

    def __init__(self, argv, **popen):
        self.process = subprocess.Popen(argv, start_new_session=True, preexec_fn=die_with_parent, **popen)
        self.pid = self.process.pid
        self.returncode = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.stop()
        return False

    def exit_status(self):
        """The leader's exit status (negative: killed by that signal) once
        it has exited, else None. It is not reaped."""
        if self.returncode is not None:
            return self.returncode
        info = os.waitid(os.P_PID, self.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        if info is None:
            return None
        return info.si_status if info.si_code == os.CLD_EXITED else -info.si_status

    def wait(self, timeout=None):
        """Wait up to `timeout` seconds (None: as long as it takes) for the
        leader to exit; its exit_status(), or None when it still runs."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while (status := self.exit_status()) is None:
            if deadline is not None and time.monotonic() >= deadline:
                return None
            time.sleep(0.02)
        return status

    def _signal(self, sig):
        # Only while the leader is unreaped (running or a zombie): then no
        # other process group can have its id.
        if self.returncode is None:
            try:
                os.killpg(self.pid, sig)
            except ProcessLookupError:
                pass

    def stop(self, grace=2.0):
        """SIGTERM the group, SIGKILL what is left once the leader has exited
        or `grace` seconds have passed, then reap the leader. Returns its exit
        status; later calls return the same."""
        if self.returncode is not None:
            return self.returncode
        self._signal(signal.SIGTERM)
        self.wait(grace)
        # Members that ignored SIGTERM, and children the leader left behind.
        self._signal(signal.SIGKILL)
        # Children that lead a group of their own (coreutils timeout). The
        # leader is still unreaped, so the session id names no other session.
        _kill_session(self.pid)
        self.returncode = self.process.wait()
        return self.returncode


def fake_helper_plugin(plugin, dest, helper, script, ignore=COPY_IGNORE):
    """A copy of `plugin` at `dest` (must not exist) whose bundled helper
    bin/<arch>/<helper> is `script` for both arches, so FoamyNative runs the
    fake. `ignore` names what the copy leaves out (shutil.ignore_patterns)."""
    dest = Path(dest)
    shutil.copytree(plugin, dest, ignore=shutil.ignore_patterns(*ignore))
    for arch in ARCHES:
        write_commands(dest / "bin" / arch, {helper: script})
    return dest
