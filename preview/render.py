#!/usr/bin/env python3
"""Render a foamy plugin's popup states to PNGs in an isolated offscreen shell.

  preview/render.py <plugin-dir> [--host installed|4.5|4.6|both] [--out DIR]
                    [--preview FILE] [--states a,b] [--theme dark|light|FILE]
                    [--language da] [--position top|bottom|left|right] [--rounding 6]

The plugin supplies <plugin>/preview/Preview.qml (see README.md, "Preview"):
an Item with `required property QtObject bar`, `required property Item
anchorItem`, `property var previewStates`, `property string previewState`
and `readonly property var popup` (its FoamyPopup, fed mock data). For each
state the harness writes <state>-screen.png (1920x1080: bar strip plus the
popup where FoamyPopup's real geometry puts it) and <state>.png (the card).
`popup` may be a FoamyPopup, a FoamyPopupCard (declare it `var`; its card is
copied onto the screen at its anchor), or for service plugins any Item with a
`cardItem`, drawn in screen coordinates. Without a cardItem only the screen
is captured.

Host: the installed shell by default (/usr/share/omarchy/shell, its release
read from the omarchy package). `--host 4.5` or `--host 4.6` renders exactly
that release (FOAMY_HOST_45 / FOAMY_HOST_46 point at an extracted shell) or
fails; `--host both` renders every configured release into <out>/<release>/.
4.0 support ended with foamy-kit 0.9.0: `--host 4.0` fails with a message.

Nothing touches ~/.config, the live session or its D-Bus: see preview/harness.py.
"""

import argparse
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness  # noqa: E402


def render(
    plugin,
    host,
    out,
    preview=None,
    states=None,
    theme="dark",
    language=None,
    position="top",
    rounding=6,
    keep=False,
    timeout=120,
    bus="private",
    lenient=False,
    scale=1.0,
    log=None,
    strict=False,
):
    plugin = Path(plugin).resolve()
    preview = Path(preview).resolve() if preview else plugin / "preview/Preview.qml"
    if not preview.is_file():
        raise SystemExit(f"no preview file: {preview}")
    try:
        relative = preview.relative_to(plugin)
    except ValueError:
        raise SystemExit("the preview file must live inside the plugin directory") from None
    shell = (
        (Path(__file__).resolve().parent / "PreviewShell.qml.in").read_text().replace("@PREVIEW@", relative.as_posix())
    )
    run = harness.Run(
        host,
        shell,
        plugin=plugin,
        theme=theme,
        language=language,
        prefix=f"foamy-kit-preview-{host}-",
        bus=bus,
        scale=scale,
        strict=strict,
    )
    host = run.host_name
    run.env.update(
        {"FOAMY_POSITION": position, "FOAMY_ROUNDING": str(rounding), "FOAMY_STATES": ",".join(states or [])}
    )
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    log = Path(log) if log else out / "render.log"
    shots = []
    try:
        run.run(timeout=timeout)
        for line in run.log.splitlines():
            if "FOAMY SHOT " in line:
                path = Path(line.split("FOAMY SHOT ", 1)[1].split()[0])
                target = out / path.name
                shutil.copyfile(path, target)
                shots.append((target, line.split("FOAMY SHOT ", 1)[1][len(str(path)) :].strip()))
        log.write_text(run.log)
        if lenient and not run.ok and shots and "FOAMY DONE" in run.log and "FOAMY FAIL" not in run.log:
            print(
                f"note: {host} render finished with {len(run.failures())} QML error line(s) (old code); see {log}",
                file=sys.stderr,
            )
            return shots
        if not run.ok:
            print("\n".join(run.failures() or run.log.splitlines()[-40:]), file=sys.stderr)
            print(f"render failed on {host}; log at {log}", file=sys.stderr)
            return None
        return shots
    finally:
        if keep:
            run.stop()
            print(f"kept {run.base} (sockets in {run.sockets})", file=sys.stderr)
        else:
            run.cleanup()


# Language codes people type that Omarchy names differently: its Norwegian
# is "no" (default/i18n/locales.json has no "nb").
LANGUAGE_ALIASES = {"nb": "no"}


def catalog_language(plugin, language):
    """The language to render for `--language`: as given when the plugin has
    i18n/<language>.json (or its base language's), the Omarchy code when
    only that catalog exists (nb -> no). Without a catalog the shell would
    show English, so that stops the render (SystemExit). None and en pass."""
    if not language or language == "en":
        return language
    catalogs = {path.stem for path in (Path(plugin) / "i18n").glob("*.json")}
    if language in catalogs or language.split("-")[0] in catalogs:
        return language
    alias = LANGUAGE_ALIASES.get(language)
    if alias in catalogs:
        print(f"render: --language {language}: Omarchy calls it {alias!r}; rendering {alias}", file=sys.stderr)
        return alias
    have = ", ".join(sorted(catalogs)) or "none"
    raise SystemExit(
        f"render: --language {language}: {Path(plugin).name} has no i18n/{language}.json (catalogs: {have}), "
        "so the render would show English"
    )


def dev_copy(plugin, ref, before_preview):
    """Extract `ref` of the plugin repo (git archive: the repo is not touched)
    into a temp dir and make it renderable offscreen. Returns the copy, or
    None when the ref doesn't exist."""
    try:
        data = subprocess.run(
            ["git", "-C", str(plugin), "archive", "--format=tar", ref], capture_output=True, check=True, timeout=60
        ).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    base = Path(tempfile.mkdtemp(prefix=f"foamy-kit-dev-{os.getpid()}-"))
    copy = base / plugin.name
    copy.mkdir()
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(copy, filter="data")
    if before_preview is not None:
        (copy / "preview").mkdir(exist_ok=True)
        shutil.copyfile(before_preview, copy / "preview/Before.qml")
    if not (copy / "kit").exists() and (plugin / "kit").is_dir():
        shutil.copytree(plugin / "kit", copy / "kit")  # helpers for the Before preview
    for qml in copy.rglob("*.qml"):
        text = qml.read_text(errors="replace")
        original = text
        # Pre-kit popups fork KeyboardPanel (a PanelWindow), and some panels
        # own overlay windows: swap only the windows (and their own anchors
        # blocks) for the offscreen stand-in; everything else stays as written.
        if re.search(r"\bPanelWindow\s*\{|WlrLayershell\.", text):
            text = harness.transform_panel_windows(text, qualified=True)
        # Qt 6.12 shadows a bare `Color` with QtQuick's: qualify it so the dev
        # UI looks the way it did when it was written.
        if re.search(r"(?<![\w.$])Color\.[a-z]", text):
            text = re.sub(r"(?<![\w.$])Color\.(?=[a-z])", "Commons.Color.", text)
            if "import qs.Commons as Commons" not in text:
                text = re.sub(r"^(import QtQuick\s*\n)", r"\1import qs.Commons as Commons\n", text, count=1, flags=re.M)
        if text != original:
            qml.write_text(text)
    return copy


def trio(plugin, out, dev_ref="origin/dev", before_preview=None, states=None, theme="dark", url_prefix="", timeout=120):
    """Render <view>-before.png (dev, on the installed shell),
    <view>-after-<release>.png and trio.md (a PR-body table), with each
    render's log (render-before.log, render-after-<release>.log). Returns
    (rows, before_label)."""
    plugin = Path(plugin).resolve()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    after = {}
    before_host, _ = harness.host_dir(harness.INSTALLED, strict=True)
    after_hosts = harness.available_hosts(what="trio after", strict=True)
    work = Path(tempfile.mkdtemp(prefix=f"foamy-kit-trio-{os.getpid()}-"))
    try:
        for host in after_hosts:
            shots = render(
                plugin,
                host,
                work / f"after-{host}",
                states=states,
                theme=theme,
                timeout=timeout,
                log=out / f"render-after-{host}.log",
                strict=True,
            )
            after[host] = {}
            for path, _ in shots or []:
                if not path.name.endswith("-screen.png"):
                    target = out / f"{path.stem}-after-{host}.png"
                    shutil.copyfile(path, target)
                    after[host][path.stem] = target
        before, before_label = {}, ""
        picked = Path(before_preview).resolve() if before_preview else plugin / "preview/Before.qml"
        copy = dev_copy(plugin, dev_ref, picked if picked.is_file() else None)
        if copy is None:
            before_label = f"Before ({dev_ref}: not found)"
        else:
            preview = copy / (
                "preview/Before.qml" if (copy / "preview/Before.qml").is_file() else "preview/Preview.qml"
            )
            if not preview.is_file():
                before_label = "Before (dev: no preview/Before.qml)"
            elif shots := render(
                copy,
                harness.INSTALLED,
                work / "before",
                preview=preview,
                states=states,
                theme=theme,
                timeout=timeout,
                lenient=True,
                log=out / "render-before.log",
                strict=True,
            ):
                for path, _ in shots:
                    if not path.name.endswith("-screen.png"):
                        target = out / f"{path.stem}-before.png"
                        shutil.copyfile(path, target)
                        before[path.stem] = target
                # A pre-kit fork on 4.5's full-screen bar window gets a 120 px
                # card at the wrong edge (the bug the kit fixed): say so.
                clipped = [
                    info
                    for _, info in shots
                    if re.search(r"\bavail (\d+)", info) and int(re.search(r"\bavail (\d+)", info).group(1)) <= 120
                ]
                before_label = f"Before (dev, {before_host} host{'; popup fork clipped' if clipped else ''})"
            else:
                print(f"before: dev did not render on {before_host}", file=sys.stderr)
                before_label = "Before (dev did not render)"
            shutil.rmtree(copy.parent, ignore_errors=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    views = []
    for host in after:
        views += [v for v in after[host] if v not in views]
    views += [v for v in before if v not in views]
    prefix = url_prefix.rstrip("/") + "/" if url_prefix else ""

    def cell(files, view, alt):
        return f"![{alt}]({prefix}{files[view].name})" if view in files else "—"

    lines = [
        "| View | " + " | ".join([before_label] + [f"After {h}" for h in after]) + " |",
        "|---" * (2 + len(after)) + "|",
    ]
    for view in views:
        lines.append(
            f"| {view} | {cell(before, view, view + ' before')} | "
            + " | ".join(cell(after[h], view, f"{view} after {h}") for h in after)
            + " |"
        )
    (out / "trio.md").write_text("\n".join(lines) + "\n")
    return lines, before_label


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plugin")
    parser.add_argument(
        "--host",
        default=harness.INSTALLED,
        choices=[harness.INSTALLED, *harness.KNOWN_HOSTS, "both", *harness.RETIRED_HOSTS],
        help="installed (default): the installed shell; 4.5 or 4.6: exactly that release, or fail; "
        "both: every configured release into <out>/<release>/; 4.0 is retired",
    )
    parser.add_argument("--out", default=None, help="output directory (default /tmp/foamy-preview-<plugin>)")
    parser.add_argument("--preview", default=None)
    parser.add_argument("--states", default="", help="comma-separated subset of previewStates")
    parser.add_argument("--theme", default="dark", help="dark, light, or a colors.toml path")
    parser.add_argument("--language", default=None, help="Omarchy language code with a plugin catalog (nb reads as no)")
    parser.add_argument("--position", default="top", choices=["top", "bottom", "left", "right"])
    parser.add_argument("--rounding", type=int, default=6, help="Hyprland decoration:rounding to simulate")
    parser.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="display scale to simulate (screen device pixel ratio, e.g. 1.25); PNGs are in device pixels",
    )
    parser.add_argument("--keep", action="store_true", help="keep the temporary shell root")
    parser.add_argument("--timeout", type=int, default=120, help="seconds before the render is killed")
    parser.add_argument(
        "--bus",
        default="private",
        choices=["private", "none"],
        help="session D-Bus: a private daemon (default) or none; never the desktop's",
    )
    parser.add_argument(
        "--trio", action="store_true", help="Before (dev) / After (each configured release) per view, plus trio.md"
    )
    parser.add_argument("--dev-ref", default="origin/dev", help="git ref for Before (default origin/dev)")
    parser.add_argument(
        "--before-preview",
        default=None,
        help="preview for the dev tree (default <plugin>/preview/Before.qml, else dev's preview/Preview.qml)",
    )
    parser.add_argument("--url-prefix", default="", help="image URL prefix for trio.md (e.g. the pr-assets raw URL)")
    args = parser.parse_args()
    harness.install_signal_cleanup()
    if args.trio:
        plugin = Path(args.plugin).resolve()
        out = Path(args.out or f"/tmp/foamy-trio-{plugin.name}")
        lines, label = trio(
            plugin,
            out,
            args.dev_ref,
            args.before_preview,
            [s for s in args.states.split(",") if s] or None,
            args.theme,
            args.url_prefix,
            args.timeout,
        )
        print("\n".join(lines))
        print(f"\nPNGs and trio.md in {out}")
        return 0
    plugin = Path(args.plugin).resolve()
    out = Path(args.out or f"/tmp/foamy-preview-{plugin.name}")
    language = catalog_language(plugin, args.language)
    if args.host in harness.RETIRED_HOSTS:
        raise SystemExit(f"render: --host {args.host}: {harness.RETIRED_HOSTS[args.host]}")
    if args.host == "both":
        hosts = [(release, release) for release in harness.available_hosts(what="render", strict=True)]
    else:
        # An explicit release is that release or an error, never the legacy alias.
        release, _, problem = harness.resolve_host(args.host, strict=True)
        if problem:
            raise SystemExit(f"render: --host {args.host}: {problem}")
        hosts = [(args.host, release)]
    status = 0
    for selector, host in hosts:
        target = out / host if args.host == "both" else out
        shots = render(
            plugin,
            selector,
            target,
            args.preview,
            [s for s in args.states.split(",") if s],
            args.theme,
            language,
            args.position,
            args.rounding,
            args.keep,
            args.timeout,
            args.bus,
            scale=args.scale,
            strict=True,
        )
        if shots is None:
            status = 1
            continue
        print(f"{host}: {len(shots)} PNGs in {target}")
        for path, info in shots:
            print(f"  {path}{'  ' + info if info else ''}")
    return status


if __name__ == "__main__":
    sys.exit(main())
