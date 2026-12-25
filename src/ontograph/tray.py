"""Optional lightweight Linux system-tray companion for OntoGraph index lifecycle status."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_MAX_STATE_BYTES = 65_536
_ACTIVE_STATES = frozenset({"DISCOVERING", "INDEXING", "FINALIZING", "UPDATING"})
_VALID_COMMANDS = frozenset({"pause", "resume", "cancel"})
_STATUS_COLORS: dict[str, str] = {
    "ready": "#2E7D32",
    "indexing": "#C77700",
    "failed": "#B3261E",
    "paused": "#666661",
    "idle": "#666661",
}


def default_cache_root_stdlib() -> Path:
    env_dir = os.environ.get("ONTOGRAPH_CACHE_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return (Path(xdg).expanduser() / "ontograph").resolve()
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            return (Path(local_app) / "ontograph" / "cache").resolve()
    return (Path.home() / ".cache" / "ontograph").resolve()


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return int(exit_code.value) == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_state_file(path: Path) -> dict[str, Any] | None:
    try:
        if not path.is_file() or path.is_symlink():
            return None
        if path.stat().st_size > _MAX_STATE_BYTES:
            return None
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def _is_safe_child_dir(cache_root: Path, child: Path) -> bool:
    try:
        if child.is_symlink() or not child.is_dir():
            return False
        root_r = cache_root.resolve()
        child_r = child.resolve()
        return child_r.parent == root_r and child_r != root_r
    except OSError:
        return False


def scan_lifecycle_states(
    cache_root: Path,
    *,
    max_items: int = 10,
    pid_alive_fn: Callable[[int], bool] = _pid_alive,
) -> list[dict[str, Any]]:
    if not cache_root.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    try:
        children = list(cache_root.iterdir())
    except OSError:
        return []
    for child in children:
        if not _is_safe_child_dir(cache_root, child):
            continue
        raw = _read_state_file(child / "lifecycle_state.json")
        if raw is None:
            continue
        state = str(raw.get("state", "UNKNOWN")).upper()
        try:
            generation = int(raw.get("generation", 0) or 0)
        except (TypeError, ValueError):
            generation = 0
        try:
            owner_pid = int(raw.get("owner_pid", 0) or 0)
        except (TypeError, ValueError):
            owner_pid = 0
        if state in _ACTIVE_STATES and not pid_alive_fn(owner_pid):
            state = "STALE" if generation > 0 else "FAILED"
            stage = "interrupted_owner_exited"
        else:
            stage = str(raw.get("stage", ""))
        repo_path = str(raw.get("repository", child.name))
        repo_name = Path(repo_path).name or child.name
        try:
            disc_n = max(0, int(raw.get("files_discovered", 0) or 0))
            proc_n = max(0, int(raw.get("files_processed", 0) or 0))
            idx_n = max(0, int(raw.get("files_indexed", 0) or 0))
        except (TypeError, ValueError):
            disc_n, proc_n, idx_n = 0, 0, 0
        entries.append(
            {
                "workspace_id": child.name,
                "repository": repo_path,
                "name": repo_name,
                "state": state,
                "stage": stage,
                "generation": generation,
                "files_discovered": disc_n,
                "files_processed": proc_n,
                "files_indexed": idx_n,
                "eta_ms": raw.get("eta_ms"),
                "eta_qualified": bool(raw.get("eta_qualified", False)),
                "updated_at": str(raw.get("updated_at", "")),
                "has_error": bool(raw.get("last_error")) or state == "FAILED",
            }
        )

    active = [e for e in entries if e["state"] in _ACTIVE_STATES]
    paused = [e for e in entries if e["state"] == "PAUSED"]
    failed = [e for e in entries if e["state"] in ("FAILED", "STALE")]
    ready = [e for e in entries if e["state"] == "READY"]
    other = [
        e
        for e in entries
        if e["state"] not in _ACTIVE_STATES | {"PAUSED", "FAILED", "STALE", "READY"}
    ]
    for grp in (active, paused, failed, ready, other):
        grp.sort(key=lambda x: str(x["updated_at"]), reverse=True)
    ordered = active + paused + failed + ready + other
    return ordered[: max(1, int(max_items))]


def summarize_tray_state(entries: list[dict[str, Any]]) -> dict[str, Any]:
    active = [e for e in entries if e["state"] in _ACTIVE_STATES]
    paused = [e for e in entries if e["state"] == "PAUSED"]
    failed = [e for e in entries if e["state"] == "FAILED"]
    stale = [e for e in entries if e["state"] == "STALE"]
    ready = [e for e in entries if e["state"] == "READY"]
    if active:
        first = active[0]
        disc = int(first["files_discovered"])
        proc = int(first["files_processed"])
        pct = f" {int(round(100.0 * min(proc, disc) / disc))}%" if disc > 0 else ""
        label = f"Indexing {first['name']}{pct}"
        overall = "indexing"
    elif failed:
        overall = "failed"
        label = f"{len(failed)} repo error{'s' if len(failed) != 1 else ''}"
    elif paused:
        overall = "paused"
        label = f"{len(paused)} repo{'s' if len(paused) != 1 else ''} paused"
    elif stale:
        overall = "failed"
        label = f"{len(stale)} repo{'s' if len(stale) != 1 else ''} stale"
    elif ready:
        overall = "ready"
        label = f"{len(ready)} repo{'s' if len(ready) != 1 else ''} ready"
    else:
        overall = "idle"
        label = "No indexed repos yet"
    return {
        "overall": overall,
        "color": _STATUS_COLORS[overall],
        "label": label,
        "active_count": len(active),
        "paused_count": len(paused),
        "failed_count": len(failed),
        "stale_count": len(stale),
        "ready_count": len(ready),
        "entries": entries,
    }


def format_entry_label(entry: dict[str, Any]) -> str:
    name = str(entry.get("name", "repo"))
    state = str(entry.get("state", "UNKNOWN"))
    disc = int(entry.get("files_discovered", 0) or 0)
    proc = int(entry.get("files_processed", 0) or 0)
    idx = int(entry.get("files_indexed", 0) or 0)
    eta_ms = entry.get("eta_ms")
    eta_ok = bool(entry.get("eta_qualified", False))
    if state in _ACTIVE_STATES and disc > 0:
        pct = int(round(100.0 * min(proc, disc) / disc))
        eta = (
            f" · eta {eta_ms / 1000.0:.1f}s"
            if eta_ok and isinstance(eta_ms, (int, float)) and eta_ms > 0
            else ""
        )
        return f"{name} — {state} {pct}% ({proc:,}/{disc:,}{eta})"
    if state == "READY":
        cnt = idx if idx > 0 else disc
        return f"{name} — READY ({cnt:,} indexed)" if cnt > 0 else f"{name} — READY"
    return f"{name} — {state}"


def write_tray_control(cache_root: Path, workspace_id: str, command: str) -> Path:
    norm = command.strip().lower()
    if norm not in _VALID_COMMANDS:
        raise ValueError(f"Unsupported control command: {command!r}")
    if (
        not workspace_id
        or "/" in workspace_id
        or "\\" in workspace_id
        or workspace_id in (".", "..")
    ):
        raise ValueError(f"Invalid workspace id: {workspace_id!r}")
    target_dir = cache_root / workspace_id
    if not _is_safe_child_dir(cache_root, target_dir):
        raise ValueError(f"Workspace cache directory not allowed: {workspace_id!r}")
    ctrl_path = target_dir / "lifecycle_control.json"
    if norm == "resume":
        with contextlib.suppress(OSError):
            ctrl_path.unlink()
        return ctrl_path
    payload = {
        "command": norm,
        "requested_at": datetime.now(tz=UTC).isoformat(),
        "pid": os.getpid(),
    }
    tmp = target_dir / f".lifecycle_control.json.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(tmp, 0o600)
    os.replace(tmp, ctrl_path)
    return ctrl_path


def render_status_svg(color: str) -> str:
    hex_ok = (
        len(color) == 7
        and color.startswith("#")
        and all(ch in "0123456789abcdefABCDEF" for ch in color[1:])
    )
    safe_color = color if hex_ok else "#666661"
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 22 22">'
        '<circle cx="11" cy="11" r="9" fill="#191918" stroke="#E3E2DB" stroke-width="1"/>'
        '<circle cx="11" cy="11" r="5" fill="none" stroke="#F7F7F2" stroke-width="1.6"/>'
        f'<circle cx="16.5" cy="16.5" r="4" fill="{safe_color}" '
        'stroke="#F7F7F2" stroke-width="1.2"/>'
        "</svg>\n"
    )


def write_icon_files(icon_dir: Path) -> dict[str, Path]:
    icon_dir.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(icon_dir, 0o700)
    paths: dict[str, Path] = {}
    for key, color in _STATUS_COLORS.items():
        p = icon_dir / f"ontograph-{key}.svg"
        svg = render_status_svg(color)
        if not p.is_file() or p.read_text(encoding="utf-8") != svg:
            tmp = icon_dir / f".{p.name}.{os.getpid()}.tmp"
            tmp.write_text(svg, encoding="utf-8")
            with contextlib.suppress(OSError):
                os.chmod(tmp, 0o600)
            os.replace(tmp, p)
        paths[key] = p
    return paths


def default_autostart_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "autostart"


def build_autostart_desktop(
    exec_cmd: Sequence[str],
    *,
    autostart_dir: Path | None = None,
) -> tuple[Path, str]:
    target_dir = autostart_dir or default_autostart_dir()
    desktop_path = target_dir / "ontograph-tray.desktop"
    exec_line = " ".join(shlex.quote(str(part)) for part in exec_cmd)
    body = "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            "Name=OntoGraph Status Tray",
            "Comment=Monitor local OntoGraph repository indexing status",
            f"Exec={exec_line}",
            "Terminal=false",
            "StartupNotify=false",
            "X-GNOME-Autostart-enabled=true",
            "",
        ]
    )
    return desktop_path, body


def install_autostart(
    exec_cmd: Sequence[str], *, autostart_dir: Path | None = None
) -> Path:
    path, body = build_autostart_desktop(exec_cmd, autostart_dir=autostart_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".desktop.tmp")
    tmp.write_text(body, encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(tmp, 0o644)
    os.replace(tmp, path)
    return path


def remove_autostart(*, autostart_dir: Path | None = None) -> bool:
    path = (autostart_dir or default_autostart_dir()) / "ontograph-tray.desktop"
    if path.is_file() or path.is_symlink():
        path.unlink()
        return True
    return False


def _has_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _probe_gi_backend() -> str | None:
    try:
        import gi  # type: ignore[import-not-found]

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk  # type: ignore[import-not-found] # noqa: F401
    except Exception:
        return None
    for mod, ver, label in (
        ("AyatanaAppIndicator3", "0.1", "ayatana-appindicator3"),
        ("AppIndicator3", "0.1", "appindicator3"),
        ("XApp", "1.0", "xapp"),
    ):
        try:
            gi.require_version(mod, ver)
            __import__(f"gi.repository.{mod}")
            return label
        except Exception:
            continue
    return "gtk-status-icon"


def _probe_pystray() -> bool:
    try:
        import pystray  # type: ignore[import-not-found] # noqa: F401
        from PIL import Image  # type: ignore[import-not-found] # noqa: F401

        return True
    except Exception:
        return False


def _detect_system_gi_python() -> str | None:
    cur_exe = os.path.abspath(sys.executable)
    for cand in (shutil.which("python3"), "/usr/bin/python3"):
        if not cand:
            continue
        if os.path.abspath(cand) == cur_exe:
            continue
        try:
            res = subprocess.run(
                [
                    cand,
                    "-c",
                    "import gi; gi.require_version('Gtk', '3.0'); from gi.repository import Gtk",
                ],
                capture_output=True,
                timeout=5,
                check=False,
            )
            if res.returncode == 0:
                return cand
        except OSError:
            continue
    return None


def _default_ontograph_bin() -> str:
    cand = Path(os.path.abspath(sys.executable)).parent / "ontograph"
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    found = shutil.which("ontograph")
    return found or "ontograph"


def _open_dashboard(ontograph_bin: str) -> None:
    cmd = [ontograph_bin, "ui", "--open"]
    with contextlib.suppress(OSError):
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def _run_gtk_tray(
    *,
    cache_root: Path,
    ontograph_bin: str,
    backend: str,
    poll_seconds: int = 2,
) -> int:
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    icon_paths = write_icon_files(cache_root / "tray_icons")
    icon_dir = str(cache_root / "tray_icons")

    indicator: Any = None
    xapp_icon: Any = None
    status_icon: Any = None
    menu = Gtk.Menu()

    if backend == "ayatana-appindicator3":
        gi.require_version("AyatanaAppIndicator3", "0.1")
        from gi.repository import AyatanaAppIndicator3

        indicator = AyatanaAppIndicator3.Indicator.new(
            "ontograph-status",
            "ontograph-idle",
            AyatanaAppIndicator3.IndicatorCategory.APPLICATION_STATUS,
        )
        indicator.set_icon_theme_path(icon_dir)
        indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.ACTIVE)
        indicator.set_menu(menu)
    elif backend == "appindicator3":
        gi.require_version("AppIndicator3", "0.1")
        from gi.repository import AppIndicator3

        indicator = AppIndicator3.Indicator.new(
            "ontograph-status",
            "ontograph-idle",
            AppIndicator3.IndicatorCategory.APPLICATION_STATUS,
        )
        indicator.set_icon_theme_path(icon_dir)
        indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
        indicator.set_menu(menu)
    elif backend == "xapp":
        gi.require_version("XApp", "1.0")
        from gi.repository import XApp

        xapp_icon = XApp.StatusIcon()
        xapp_icon.set_secondary_menu(menu)
        xapp_icon.set_primary_menu(menu)
    else:
        status_icon = Gtk.StatusIcon()

        def _on_popup(icon: Any, button: int, activate_time: int) -> None:
            menu.popup(None, None, Gtk.StatusIcon.position_menu, icon, button, activate_time)

        status_icon.connect("popup-menu", _on_popup)
        status_icon.connect("activate", lambda _i: _open_dashboard(ontograph_bin))

    last_sig: list[str] = [""]

    def _rebuild_menu(summary: dict[str, Any]) -> None:
        for child in menu.get_children():
            menu.remove(child)
        header = Gtk.MenuItem(label=f"OntoGraph — {summary['label']}")
        header.set_sensitive(False)
        menu.append(header)
        menu.append(Gtk.SeparatorMenuItem())
        entries: list[dict[str, Any]] = summary["entries"]
        if not entries:
            empty = Gtk.MenuItem(label="No repository lifecycle state found")
            empty.set_sensitive(False)
            menu.append(empty)
        for entry in entries:
            item = Gtk.MenuItem(label=format_entry_label(entry))
            st = str(entry["state"])
            ws_id = str(entry["workspace_id"])
            if st in _ACTIVE_STATES:
                sub = Gtk.Menu()
                pause_item = Gtk.MenuItem(label="Pause indexing")
                pause_item.connect(
                    "activate",
                    lambda _w, wsid=ws_id: _safe_ctrl(cache_root, wsid, "pause"),
                )
                sub.append(pause_item)
                item.set_submenu(sub)
            elif st == "PAUSED":
                sub = Gtk.Menu()
                resume_item = Gtk.MenuItem(label="Resume indexing")
                resume_item.connect(
                    "activate",
                    lambda _w, wsid=ws_id: _safe_ctrl(cache_root, wsid, "resume"),
                )
                sub.append(resume_item)
                item.set_submenu(sub)
            else:
                item.set_sensitive(False)
            menu.append(item)
        menu.append(Gtk.SeparatorMenuItem())
        open_item = Gtk.MenuItem(label="Open Dashboard")
        open_item.connect("activate", lambda _w: _open_dashboard(ontograph_bin))
        menu.append(open_item)
        refresh_item = Gtk.MenuItem(label="Refresh Now")
        refresh_item.connect("activate", lambda _w: _refresh(force=True))
        menu.append(refresh_item)
        quit_item = Gtk.MenuItem(label="Quit")
        quit_item.connect("activate", lambda _w: Gtk.main_quit())
        menu.append(quit_item)
        menu.show_all()

    def _safe_ctrl(root: Path, ws_id: str, cmd: str) -> None:
        with contextlib.suppress(ValueError, OSError):
            write_tray_control(root, ws_id, cmd)
        _refresh(force=True)

    def _refresh(*, force: bool = False) -> bool:
        summary = summarize_tray_state(scan_lifecycle_states(cache_root))
        sig = json.dumps(summary, sort_keys=True)
        if not force and sig == last_sig[0]:
            return True
        last_sig[0] = sig
        overall = str(summary["overall"])
        icon_name = f"ontograph-{overall}"
        icon_file = str(icon_paths.get(overall, icon_paths["idle"]))
        tooltip = f"OntoGraph: {summary['label']}"
        if indicator is not None:
            indicator.set_icon_full(icon_name, tooltip)
            indicator.set_title(tooltip)
        elif xapp_icon is not None:
            xapp_icon.set_icon_name(icon_file)
            xapp_icon.set_tooltip_text(tooltip)
        elif status_icon is not None:
            status_icon.set_from_file(icon_file)
            status_icon.set_tooltip_text(tooltip)
        _rebuild_menu(summary)
        return True

    _refresh(force=True)
    GLib.timeout_add_seconds(max(1, int(poll_seconds)), _refresh)
    Gtk.main()
    return 0


def _run_pystray_tray(*, cache_root: Path, ontograph_bin: str, poll_seconds: int = 2) -> int:
    import pystray
    from PIL import Image, ImageDraw

    def _make_img(color: str) -> Any:
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.ellipse((4, 4, 60, 60), fill=(25, 25, 24, 255), outline=(227, 226, 219, 255), width=3)
        draw.ellipse((18, 18, 46, 46), outline=(247, 247, 242, 255), width=5)
        draw.ellipse((38, 38, 60, 60), fill=color, outline=(247, 247, 242, 255), width=3)
        return img

    summary_box = [summarize_tray_state(scan_lifecycle_states(cache_root))]
    stop_evt = threading.Event()

    def _quit_icon(ic: Any, _item: Any) -> None:
        stop_evt.set()
        ic.stop()

    def _build_menu() -> Any:
        s = summary_box[0]
        items = [pystray.MenuItem(f"OntoGraph — {s['label']}", None, enabled=False)]
        for e in s["entries"]:
            items.append(pystray.MenuItem(format_entry_label(e), None, enabled=False))
        items.append(
            pystray.MenuItem("Open Dashboard", lambda _i, _m: _open_dashboard(ontograph_bin))
        )
        items.append(pystray.MenuItem("Quit", _quit_icon))
        return pystray.Menu(*items)

    icon = pystray.Icon(
        "ontograph",
        _make_img(summary_box[0]["color"]),
        f"OntoGraph: {summary_box[0]['label']}",
        menu=_build_menu(),
    )

    def _updater() -> None:
        while not stop_evt.wait(max(1, int(poll_seconds))):
            nxt = summarize_tray_state(scan_lifecycle_states(cache_root))
            if nxt != summary_box[0]:
                summary_box[0] = nxt
                icon.icon = _make_img(nxt["color"])
                icon.title = f"OntoGraph: {nxt['label']}"
                icon.menu = _build_menu()

    t = threading.Thread(target=_updater, daemon=True)
    t.start()
    icon.run()
    return 0


def launch_tray(
    *,
    cache_root: Path | None = None,
    ontograph_bin: str | None = None,
    poll_seconds: int = 2,
    check_only: bool = False,
    status_json: bool = False,
    do_install_autostart: bool = False,
    do_remove_autostart: bool = False,
) -> int:
    root = (cache_root or default_cache_root_stdlib()).resolve()
    bin_path = ontograph_bin or _default_ontograph_bin()

    if status_json:
        print(json.dumps(summarize_tray_state(scan_lifecycle_states(root)), indent=2))
        return 0
    if do_install_autostart:
        p = install_autostart([bin_path, "tray"])
        print(f"Installed autostart entry: {p}")
        return 0
    if do_remove_autostart:
        removed = remove_autostart()
        print("Removed autostart entry." if removed else "No autostart entry present.")
        return 0

    gi_backend = _probe_gi_backend()
    sys_py = None if gi_backend else _detect_system_gi_python()
    pystray_ok = False if (gi_backend or sys_py) else _probe_pystray()
    display_ok = _has_display()

    if check_only:
        backend_name = (
            gi_backend
            or ("system-python-gi" if sys_py else ("pystray" if pystray_ok else None))
        )
        info = {
            "display": display_ok,
            "backend": backend_name,
            "system_python": sys_py,
            "cache_root": str(root),
            "ontograph_bin": bin_path,
        }
        print(json.dumps(info, indent=2))
        return 0 if (display_ok and info["backend"] is not None) else 2

    if not display_ok:
        print(
            "error: No graphical session detected ($DISPLAY / $WAYLAND_DISPLAY unset). "
            "Use `ontograph tray --status-json` or `ontograph ui` instead.",
            file=sys.stderr,
        )
        return 2
    if gi_backend is not None:
        return _run_gtk_tray(
            cache_root=root,
            ontograph_bin=bin_path,
            backend=gi_backend,
            poll_seconds=poll_seconds,
        )
    if sys_py is not None:
        cmd = [
            sys_py,
            str(Path(__file__).resolve()),
            "--cache-dir",
            str(root),
            "--ontograph-bin",
            bin_path,
            "--poll-seconds",
            str(max(1, int(poll_seconds))),
        ]
        os.execv(sys_py, cmd)
    if pystray_ok:
        return _run_pystray_tray(
            cache_root=root, ontograph_bin=bin_path, poll_seconds=poll_seconds
        )
    print(
        "error: No Linux tray backend found. Install PyGObject + AyatanaAppIndicator3 "
        "(e.g., `python3-gi gir1.2-ayatanaappindicator3-0.1`) or optional `pystray` + `Pillow`.",
        file=sys.stderr,
    )
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ontograph-tray",
        description="Optional lightweight Linux status tray for OntoGraph.",
    )
    parser.add_argument("--cache-dir", default=None)
    parser.add_argument("--ontograph-bin", default=None)
    parser.add_argument("--poll-seconds", type=int, default=2)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--status-json", action="store_true")
    parser.add_argument("--install-autostart", action="store_true")
    parser.add_argument("--remove-autostart", action="store_true")
    args = parser.parse_args(argv)
    return launch_tray(
        cache_root=Path(args.cache_dir) if args.cache_dir else None,
        ontograph_bin=args.ontograph_bin,
        poll_seconds=args.poll_seconds,
        check_only=bool(args.check),
        status_json=bool(args.status_json),
        do_install_autostart=bool(args.install_autostart),
        do_remove_autostart=bool(args.remove_autostart),
    )


if __name__ == "__main__":
    raise SystemExit(main())
