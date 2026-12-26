"""GTK 4 front end for the Minerva archiso builder.

The UI is a thin layer over ``iso.py``: every action starts the CLI as a child
process, streams its combined output into the log pane and never imports the
build internals directly.  That keeps the GUI and the command line on exactly
the same code path.
"""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from archiso_creation import __version__  # noqa: E402
from . import guimodel  # noqa: E402
from .guimodel import REPO_ROOT, ProfileChoice, UsbRow  # noqa: E402
from archiso_creation.usb import usb_disks  # noqa: E402

APP_ID = "org.minervarr.IsoBuilder"
APP_NAME = "Minerva ISO Builder"
LOG_MAX_LINES = 20_000
LOG_KEEP_LINES = 15_000

_CSS = b"""
.status-ok { color: #26a269; font-weight: bold; }
.status-error { color: #c01c28; font-weight: bold; }
.status-warn { color: #9a6700; font-weight: bold; }
.page-title { font-size: 1.45em; font-weight: 800; }
.profile-name { font-weight: bold; font-size: 1.1em; }
.build-path { font-family: monospace; }
"""


class CommandRunner:
    """Run one CLI command from a worker thread and report output to GTK."""

    def __init__(
        self,
        argv: list[str],
        *,
        cwd: Path,
        on_lines,
        on_done,
    ) -> None:
        self.argv = argv
        self.cwd = cwd
        self.on_lines = on_lines
        self.on_done = on_done
        self.process: subprocess.Popen[str] | None = None
        self.cancelled = False
        self._thread: threading.Thread | None = None
        self._kill_source = 0

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self) -> None:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["NO_COLOR"] = "1"
        self.process = subprocess.Popen(
            self.argv,
            cwd=str(self.cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
        self._thread = threading.Thread(
            target=self._pump, name="minerva-command", daemon=True
        )
        self._thread.start()

    def _pump(self) -> None:
        process = self.process
        assert process is not None and process.stdout is not None
        batch: list[str] = []
        try:
            for line in process.stdout:
                batch.append(line)
                if len(batch) >= 64:
                    GLib.idle_add(self.on_lines, batch)
                    batch = []
        finally:
            if batch:
                GLib.idle_add(self.on_lines, batch)
        returncode = process.wait()
        GLib.idle_add(self.on_done, returncode)

    def _signal_group(self, sig: int) -> None:
        if self.process is None:
            return
        try:
            os.killpg(self.process.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def cancel(self) -> None:
        self.cancelled = True
        self._signal_group(signal.SIGTERM)
        if not self._kill_source:
            self._kill_source = GLib.timeout_add_seconds(8, self._force_kill)

    def _force_kill(self) -> bool:
        if self.process is not None and self.process.poll() is None:
            self._signal_group(signal.SIGKILL)
        self._kill_source = 0
        return GLib.SOURCE_REMOVE

    def terminate_now(self) -> None:
        self.cancelled = True
        self._signal_group(signal.SIGKILL)

    def cleanup(self) -> None:
        if self._kill_source:
            GLib.source_remove(self._kill_source)
            self._kill_source = 0


class BuilderWindow(Gtk.ApplicationWindow):
    def __init__(self, application: Gtk.Application) -> None:
        super().__init__(application=application)
        self.set_title(APP_NAME)
        self.set_default_size(1120, 760)
        self.set_size_request(820, 560)

        self._syncing_profiles = False
        self._profile_dropdowns: list[Gtk.DropDown] = []
        self._profile_desc_labels: list[tuple[Gtk.DropDown, Gtk.Label]] = []
        self._run_buttons: list[Gtk.Button] = []
        self._choices: list[ProfileChoice] = []
        self._busy = False
        self._closing = False
        self._runner: CommandRunner | None = None
        self._action: str | None = None
        self._captured: list[str] = []
        self._pending: list[str] = []
        self._flush_source = 0
        self._built_iso: Path | None = None
        self._usb_by_row: dict[Gtk.ListBoxRow, UsbRow] = {}
        self._startup_error: str | None = None

        self._load_choices()

        self._build_header()
        self._build_body()
        self._populate_defaults()

        self._append_immediate(
            f"{APP_NAME} {__version__} — {REPO_ROOT}\n"
        )
        if self._startup_error:
            self._append_immediate(f"error: {self._startup_error}\n", "error")
        self._render_profiles_list()
        self.connect("close-request", self._on_close_request)

    # ------------------------------------------------------------------ setup

    def _load_choices(self) -> None:
        try:
            choices = guimodel.profile_choices(REPO_ROOT)
        except Exception as exc:  # noqa: BLE001 - bad profile must not kill the GUI
            self._startup_error = str(exc)
            choices = []
        if not choices:
            choices = [
                ProfileChoice(
                    name=guimodel.DEFAULT_PROFILE,
                    description="Default profile",
                    machines=(),
                    iso_name="minerva-live",
                )
            ]
        self._choices = choices

    def _build_header(self) -> None:
        header = Gtk.HeaderBar()

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        title = Gtk.Label(label=APP_NAME, xalign=0)
        title.add_css_class("title")
        subtitle = Gtk.Label(label=str(REPO_ROOT), xalign=0)
        subtitle.add_css_class("subtitle")
        subtitle.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        title_box.append(title)
        title_box.append(subtitle)
        header.set_title_widget(title_box)

        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)
        self._cancel_button = Gtk.Button(label="Cancel")
        self._cancel_button.add_css_class("destructive-action")
        self._cancel_button.set_visible(False)
        self._cancel_button.connect("clicked", self._on_cancel)
        header.pack_end(self._cancel_button)
        header.pack_end(self._spinner)
        self.set_titlebar(header)

    def _build_body(self) -> None:
        self._stack = Gtk.Stack()
        self._stack.set_hexpand(True)
        self._stack.set_vexpand(True)
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        self._doctor_page = self._build_doctor_page()
        self._profiles_page = self._build_profiles_page()
        self._render_page = self._build_render_page()
        self._build_page = self._build_build_page()
        self._verify_page = self._build_verify_page()
        self._usb_page = self._build_usb_page()

        for page, key, title in (
            (self._doctor_page, "doctor", "Doctor"),
            (self._profiles_page, "profiles", "Profiles"),
            (self._render_page, "render", "Render"),
            (self._build_page, "build", "Build"),
            (self._verify_page, "verify", "Verify"),
            (self._usb_page, "usb", "USB"),
        ):
            self._stack.add_titled(page, key, title)

        sidebar = Gtk.StackSidebar(stack=self._stack)
        sidebar.set_size_request(180, -1)
        sidebar.set_vexpand(True)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        top.set_vexpand(True)
        top.append(sidebar)
        top.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        top.append(self._stack)

        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        paned.set_start_child(top)
        paned.set_end_child(self._build_log_panel())
        paned.set_resize_start_child(True)
        paned.set_resize_end_child(True)
        paned.set_shrink_start_child(False)
        paned.set_shrink_end_child(False)
        paned.set_position(460)
        self.set_child(paned)

        self._stack.connect("notify::visible-child", self._on_page_changed)

    def _populate_defaults(self) -> None:
        latest = guimodel.latest_iso(REPO_ROOT / "out")
        if latest is not None:
            self._verify_iso_entry.set_text(str(latest))
            self._usb_iso_entry.set_text(str(latest))

    # ------------------------------------------------------------------- pages

    def _new_page(self, title: str, subtitle: str) -> tuple[Gtk.Widget, Gtk.Box, Gtk.Grid]:
        outer = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            margin_top=24,
            margin_bottom=24,
            margin_start=28,
            margin_end=28,
        )
        title_label = Gtk.Label(label=title, xalign=0)
        title_label.add_css_class("page-title")
        outer.append(title_label)

        subtitle_label = Gtk.Label(label=subtitle, xalign=0, wrap=True)
        subtitle_label.add_css_class("dim-label")
        outer.append(subtitle_label)

        grid = Gtk.Grid(row_spacing=10, column_spacing=14)
        grid.set_hexpand(True)
        outer.append(grid)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_hexpand(True)
        scroll.set_vexpand(True)
        scroll.set_child(outer)
        return scroll, outer, grid

    def _attach_label(self, grid: Gtk.Grid, row: int, text: str) -> None:
        label = Gtk.Label(label=text, xalign=1.0, valign=Gtk.Align.CENTER)
        label.add_css_class("dim-label")
        grid.attach(label, 0, row, 1, 1)

    def _attach_field(self, grid: Gtk.Grid, row: int, widget: Gtk.Widget, label: str) -> None:
        self._attach_label(grid, row, label)
        widget.set_hexpand(True)
        widget.set_halign(Gtk.Align.FILL)
        grid.attach(widget, 1, row, 1, 1)

    def _path_field(
        self,
        grid: Gtk.Grid,
        row: int,
        label: str,
        *,
        placeholder: str = "",
        folder: bool = False,
        title: str = "Choose a path",
        patterns: tuple[str, ...] | None = None,
    ) -> Gtk.Entry:
        entry = Gtk.Entry(placeholder_text=placeholder)
        entry.set_hexpand(True)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.append(entry)
        button = Gtk.Button(icon_name="folder-open-symbolic")
        button.set_tooltip_text("Browse…")
        if folder:
            button.connect("clicked", lambda *_: self._pick_folder(entry, title))
        else:
            button.connect("clicked", lambda *_: self._pick_file(entry, title, patterns))
        box.append(button)
        self._attach_field(grid, row, box, label)
        return entry

    def _profile_selector(self, grid: Gtk.Grid, row: int) -> Gtk.DropDown:
        names = [choice.name for choice in self._choices]
        dropdown = Gtk.DropDown(model=Gtk.StringList.new(names))
        dropdown.set_selected(0)
        description = Gtk.Label(xalign=0, wrap=True)
        description.add_css_class("dim-label")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(dropdown)
        box.append(description)
        self._attach_field(grid, row, box, "Profile")
        self._profile_dropdowns.append(dropdown)
        self._profile_desc_labels.append((dropdown, description))
        dropdown.connect("notify::selected", self._on_profile_selected)
        self._update_profile_description(dropdown, description)
        return dropdown

    def _action_button(self, label: str, callback) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.add_css_class("suggested-action")
        button.set_halign(Gtk.Align.START)
        button.connect("clicked", lambda *_: callback())
        self._run_buttons.append(button)
        return button

    def _build_doctor_page(self) -> Gtk.Widget:
        page, outer, grid = self._new_page(
            "Doctor",
            "Check the source tree, archiso toolchain, required tools, rootless "
            "user namespaces, optional QEMU/OVMF and free disk space.",
        )
        self._profile_selector(grid, 0)
        self._doctor_source = self._path_field(
            grid,
            1,
            "Source",
            folder=True,
            title="Choose the 14ARP10 source tree",
            placeholder="profile default (~/code/vacamu/14ARP10)",
        )
        self._doctor_toolchain = self._path_field(
            grid,
            2,
            "Toolchain",
            folder=True,
            title="Choose the archiso toolchain root",
            placeholder="auto: build/toolchain, /tmp/minerva-toolchain, /usr",
        )
        outer.append(self._action_button("Run doctor", self._run_doctor))
        return page

    def _build_profiles_page(self) -> Gtk.Widget:
        page, outer, _grid = self._new_page(
            "Profiles",
            "Profiles live in profiles/*.toml. Each one selects machines, packages "
            "and ISO metadata; the same list feeds the Profile menus.",
        )
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        reload_button = Gtk.Button(label="Reload profiles")
        reload_button.set_halign(Gtk.Align.START)
        reload_button.connect("clicked", lambda *_: self._refresh_profiles())
        toolbar.append(reload_button)
        outer.append(toolbar)

        self._profiles_list = Gtk.ListBox()
        self._profiles_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._profiles_list.add_css_class("boxed-list")
        outer.append(self._profiles_list)
        return page

    def _build_render_page(self) -> Gtk.Widget:
        page, outer, grid = self._new_page(
            "Render",
            "Render the archiso tree without building an ISO. Useful to inspect "
            "generated configs; validation failures abort unless Force is set.",
        )
        self._profile_selector(grid, 0)
        self._render_source = self._path_field(
            grid, 1, "Source", folder=True, placeholder="profile default"
        )
        self._render_build_dir = self._path_field(
            grid,
            2,
            "Build dir",
            folder=True,
            placeholder="auto: build/<timestamp>-<profile>",
        )
        self._render_toolchain = self._path_field(
            grid, 3, "Toolchain", folder=True, placeholder="auto"
        )
        self._render_force = Gtk.CheckButton(
            label="Ignore render validation errors (--force)"
        )
        grid.attach(self._render_force, 1, 4, 1, 1)
        outer.append(self._action_button("Render profile", self._run_render))
        return page

    def _build_build_page(self) -> Gtk.Widget:
        page, outer, grid = self._new_page(
            "Build",
            "Render, validate and build the ISO with mkarchiso. This is the long "
            "step: it needs network access and roughly 12 GiB of free space.",
        )
        self._profile_selector(grid, 0)
        self._build_source = self._path_field(
            grid, 1, "Source", folder=True, placeholder="profile default"
        )
        self._build_build_dir = self._path_field(
            grid,
            2,
            "Build dir",
            folder=True,
            placeholder="auto: build/<timestamp>-<profile>",
        )
        self._build_out_dir = self._path_field(
            grid, 3, "Output dir", folder=True, placeholder="auto: out/"
        )
        self._build_toolchain = self._path_field(
            grid, 4, "Toolchain", folder=True, placeholder="auto"
        )
        self._build_force = Gtk.CheckButton(
            label="Ignore render validation errors (--force)"
        )
        grid.attach(self._build_force, 1, 5, 1, 1)

        note = Gtk.Label(
            label="The mkarchiso log is kept in <build dir>/logs/mkarchiso.log.",
            xalign=0,
            wrap=True,
        )
        note.add_css_class("dim-label")
        grid.attach(note, 1, 6, 1, 1)

        outer.append(self._action_button("Build ISO", self._run_build))

        self._build_result = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=8
        )
        self._build_result.set_visible(False)
        self._build_iso_label = Gtk.Label(
            xalign=0, selectable=True, ellipsize=Pango.EllipsizeMode.MIDDLE
        )
        self._build_iso_label.set_hexpand(True)
        self._build_iso_label.add_css_class("build-path")
        self._build_result.append(self._build_iso_label)

        open_button = Gtk.Button(label="Open folder")
        open_button.connect("clicked", lambda *_: self._open_built_folder())
        self._build_result.append(open_button)

        verify_button = Gtk.Button(label="Verify this ISO")
        verify_button.connect("clicked", lambda *_: self._verify_built_iso())
        self._build_result.append(verify_button)

        outer.append(self._build_result)
        return page

    def _build_verify_page(self) -> Gtk.Widget:
        page, outer, grid = self._new_page(
            "Verify",
            "Extract airootfs.sfs and the boot files from a built ISO, then check "
            "the live user, locked root, sudoers, services, machine layouts and "
            "systemd-boot entries.",
        )
        self._verify_iso_entry = self._path_field(
            grid,
            0,
            "ISO",
            title="Choose an ISO",
            placeholder="choose a built ISO",
            patterns=("*.iso",),
        )
        self._verify_dir = self._path_field(
            grid,
            1,
            "Verify dir",
            folder=True,
            placeholder="auto: build/verify-<iso>",
        )
        self._verify_toolchain = self._path_field(
            grid, 2, "Toolchain", folder=True, placeholder="auto"
        )
        outer.append(self._action_button("Verify ISO", self._run_verify))
        return page

    def _build_usb_page(self) -> Gtk.Widget:
        page, outer, grid = self._new_page(
            "USB",
            "Write a built ISO to a USB disk. The whole disk is overwritten; "
            "mounted disks are rejected before anything is written.",
        )
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        refresh = Gtk.Button(label="Refresh devices")
        refresh.connect("clicked", lambda *_: self._refresh_usb())
        self._usb_summary = Gtk.Label(
            label="The device list is loaded when this page opens.",
            xalign=0,
            ellipsize=Pango.EllipsizeMode.END,
        )
        self._usb_summary.set_hexpand(True)
        self._usb_summary.add_css_class("dim-label")
        toolbar.append(refresh)
        toolbar.append(self._usb_summary)
        outer.append(toolbar)

        self._usb_list = Gtk.ListBox()
        self._usb_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        placeholder = Gtk.Label(label="No USB disks found.")
        placeholder.add_css_class("dim-label")
        placeholder.set_margin_top(18)
        placeholder.set_margin_bottom(18)
        self._usb_list.set_placeholder(placeholder)

        device_scroll = Gtk.ScrolledWindow()
        device_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        device_scroll.set_min_content_height(150)
        device_scroll.set_child(self._usb_list)
        frame = Gtk.Frame()
        frame.set_child(device_scroll)
        outer.append(frame)

        self._usb_iso_entry = self._path_field(
            grid,
            0,
            "Image",
            title="Choose an ISO",
            placeholder="choose a built ISO",
            patterns=("*.iso",),
        )

        warn = Gtk.Label(
            label="Root authentication is requested through pkexec when the GUI "
            "is not running as root. Unmount every partition first.",
            xalign=0,
            wrap=True,
        )
        warn.add_css_class("dim-label")
        grid.attach(warn, 1, 1, 1, 1)

        self._burn_button = Gtk.Button(label="Write ISO to selected disk")
        self._burn_button.add_css_class("destructive-action")
        self._burn_button.set_halign(Gtk.Align.START)
        self._burn_button.connect("clicked", lambda *_: self._run_burn())
        self._run_buttons.append(self._burn_button)
        outer.append(self._burn_button)
        return page

    def _build_log_panel(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.set_size_request(-1, 170)

        toolbar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=8,
            margin_top=6,
            margin_bottom=6,
            margin_start=10,
            margin_end=10,
        )
        title = Gtk.Label(label="Output", xalign=0)
        title.add_css_class("heading")
        toolbar.append(title)

        self._status_label = Gtk.Label(label="Ready.", xalign=0)
        self._status_label.set_hexpand(True)
        self._status_label.set_ellipsize(Pango.EllipsizeMode.END)
        toolbar.append(self._status_label)

        self._autoscroll = Gtk.CheckButton(label="Auto-scroll")
        self._autoscroll.set_active(True)
        toolbar.append(self._autoscroll)

        copy_button = Gtk.Button(label="Copy")
        copy_button.set_tooltip_text("Copy the visible log to the clipboard")
        copy_button.connect("clicked", lambda *_: self._copy_log())
        toolbar.append(copy_button)

        save_button = Gtk.Button(label="Save…")
        save_button.set_tooltip_text("Save the visible log to a file")
        save_button.connect("clicked", lambda *_: self._save_log())
        toolbar.append(save_button)

        clear_button = Gtk.Button(label="Clear")
        clear_button.connect("clicked", lambda *_: self._clear_log())
        toolbar.append(clear_button)
        box.append(toolbar)

        self._log_view = Gtk.TextView()
        self._log_view.set_editable(False)
        self._log_view.set_cursor_visible(False)
        self._log_view.set_monospace(True)
        self._log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self._log_view.set_top_margin(6)
        self._log_view.set_bottom_margin(6)
        self._log_view.set_left_margin(8)
        self._log_view.set_right_margin(8)

        self._log_buffer = self._log_view.get_buffer()
        self._log_buffer.create_tag("cmd", weight=Pango.Weight.BOLD)
        self._log_buffer.create_tag("ok", foreground="#26a269")
        self._log_buffer.create_tag("error", foreground="#c01c28", weight=Pango.Weight.BOLD)
        self._log_buffer.create_tag("warn", foreground="#9a6700")

        self._log_scroll = Gtk.ScrolledWindow()
        self._log_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self._log_scroll.set_vexpand(True)
        self._log_scroll.set_child(self._log_view)
        box.append(self._log_scroll)
        return box

    # -------------------------------------------------------------- profiles

    def _selected_profile(self) -> str:
        if not self._profile_dropdowns:
            return guimodel.DEFAULT_PROFILE
        index = self._profile_dropdowns[0].get_selected()
        if 0 <= index < len(self._choices):
            return self._choices[index].name
        return guimodel.DEFAULT_PROFILE

    def _on_profile_selected(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._syncing_profiles:
            return
        index = dropdown.get_selected()
        self._syncing_profiles = True
        for other in self._profile_dropdowns:
            if other is not dropdown:
                other.set_selected(index)
        self._syncing_profiles = False
        for item, description in self._profile_desc_labels:
            self._update_profile_description(item, description)

    def _update_profile_description(
        self, dropdown: Gtk.DropDown, label: Gtk.Label
    ) -> None:
        index = dropdown.get_selected()
        if not (0 <= index < len(self._choices)):
            label.set_text("")
            return
        choice = self._choices[index]
        text = choice.description
        if choice.machines:
            text += f"  ·  Machines: {', '.join(choice.machines)}"
        label.set_text(text)

    def _refresh_profiles(self) -> None:
        try:
            choices = guimodel.profile_choices(REPO_ROOT)
        except Exception as exc:  # noqa: BLE001 - report instead of crashing
            self._append_immediate(f"error: {exc}\n", "error")
            self._set_status("Could not reload profiles.", "error")
            return
        if not choices:
            self._set_status("No profiles found in profiles/.", "error")
            return

        current = self._selected_profile()
        self._choices = choices
        names = [choice.name for choice in choices]
        self._syncing_profiles = True
        for dropdown in self._profile_dropdowns:
            dropdown.set_model(Gtk.StringList.new(names))
            dropdown.set_selected(names.index(current) if current in names else 0)
        self._syncing_profiles = False
        for item, description in self._profile_desc_labels:
            self._update_profile_description(item, description)
        self._render_profiles_list()
        self._set_status(f"Loaded {len(names)} profile(s).", "ok")

    def _render_profiles_list(self) -> None:
        child = self._profiles_list.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self._profiles_list.remove(child)
            child = next_child

        for choice in self._choices:
            row = Gtk.ListBoxRow()
            row.set_activatable(False)
            row.set_selectable(False)
            content = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                spacing=4,
                margin_top=10,
                margin_bottom=10,
                margin_start=12,
                margin_end=12,
            )
            name = Gtk.Label(label=choice.name, xalign=0)
            name.add_css_class("profile-name")
            content.append(name)

            if choice.description:
                description = Gtk.Label(label=choice.description, xalign=0, wrap=True)
                content.append(description)

            details = (
                f"Machines: {', '.join(choice.machines) or 'none'}"
                f"  ·  ISO name: {choice.iso_name}-<version>-x86_64.iso"
            )
            detail_label = Gtk.Label(label=details, xalign=0, wrap=True)
            detail_label.add_css_class("dim-label")
            content.append(detail_label)
            row.set_child(content)
            self._profiles_list.append(row)

    # ------------------------------------------------------------------- usb

    def _on_page_changed(self, _stack, _pspec) -> None:
        if self._stack.get_visible_child() is self._usb_page:
            if self._usb_list.get_row_at_index(0) is None:
                self._refresh_usb()

    def _refresh_usb(self) -> None:
        child = self._usb_list.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self._usb_list.remove(child)
            child = next_child
        self._usb_by_row.clear()

        try:
            rows = guimodel.usb_rows(usb_disks())
        except Exception as exc:  # noqa: BLE001 - lsblk errors are reportable
            self._usb_summary.set_text("Could not read the device list.")
            self._append_immediate(f"error: {exc}\n", "error")
            return

        for usb_row in rows:
            row = Gtk.ListBoxRow()
            content = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=12,
                margin_top=8,
                margin_bottom=8,
                margin_start=10,
                margin_end=10,
            )
            device = Gtk.Label(label=usb_row.device or "?", xalign=0)
            device.add_css_class("build-path")
            device.set_width_chars(11)
            content.append(device)

            size = Gtk.Label(label=usb_row.size, xalign=1)
            size.set_width_chars(7)
            content.append(size)

            model = Gtk.Label(label=usb_row.model or "USB disk", xalign=0)
            model.set_hexpand(True)
            model.set_ellipsize(Pango.EllipsizeMode.END)
            content.append(model)

            if usb_row.mounts:
                mounts = Gtk.Label(label=f"mounted: {usb_row.mounts}", xalign=0)
                mounts.add_css_class("status-error")
                content.append(mounts)
            else:
                mounts = Gtk.Label(label="not mounted", xalign=0)
                mounts.add_css_class("dim-label")
                content.append(mounts)

            tooltip = f"{usb_row.device}"
            if usb_row.serial:
                tooltip += f"\nserial: {usb_row.serial}"
            row.set_tooltip_text(tooltip)
            row.set_child(content)
            self._usb_by_row[row] = usb_row
            self._usb_list.append(row)

        self._usb_summary.set_text(f"{len(rows)} USB disk(s) found.")

    def _selected_usb(self) -> UsbRow | None:
        row = self._usb_list.get_selected_row()
        if row is None:
            return None
        return self._usb_by_row.get(row)

    # -------------------------------------------------------------- commands

    def _common_argv(
        self,
        *,
        source: Gtk.Entry,
        toolchain: Gtk.Entry,
    ) -> dict[str, object]:
        return {
            "profile": self._selected_profile(),
            "source": source.get_text().strip() or None,
            "toolchain": toolchain.get_text().strip() or None,
        }

    def _run_doctor(self) -> None:
        self._start(
            "doctor",
            guimodel.doctor_argv(
                profile=self._selected_profile(),
                source=self._doctor_source.get_text().strip() or None,
                toolchain=self._doctor_toolchain.get_text().strip() or None,
            ),
        )

    def _run_render(self) -> None:
        self._start(
            "render",
            guimodel.render_argv(
                **self._common_argv(
                    source=self._render_source,
                    toolchain=self._render_toolchain,
                ),
                build_dir=self._render_build_dir.get_text().strip() or None,
                force=self._render_force.get_active(),
            ),
        )

    def _run_build(self) -> None:
        self._start(
            "build",
            guimodel.build_argv(
                **self._common_argv(
                    source=self._build_source,
                    toolchain=self._build_toolchain,
                ),
                build_dir=self._build_build_dir.get_text().strip() or None,
                out_dir=self._build_out_dir.get_text().strip() or None,
                force=self._build_force.get_active(),
            ),
        )

    def _run_verify(self) -> None:
        iso = self._verify_iso_entry.get_text().strip()
        if not iso:
            self._set_status("Choose an ISO first.", "error")
            return
        iso_path = self._user_path(iso)
        if not iso_path.is_file():
            self._set_status(f"ISO not found: {iso_path}", "error")
            return
        self._start(
            "verify",
            guimodel.verify_argv(
                iso=str(iso_path),
                verify_dir=self._verify_dir.get_text().strip() or None,
                toolchain=self._verify_toolchain.get_text().strip() or None,
            ),
        )

    def _run_burn(self) -> None:
        usb_row = self._selected_usb()
        if usb_row is None:
            self._set_status("Select a USB disk in the list first.", "error")
            return
        iso = self._usb_iso_entry.get_text().strip()
        if not iso:
            self._set_status("Choose an ISO first.", "error")
            return
        iso_path = self._user_path(iso)
        if not iso_path.is_file():
            self._set_status(f"ISO not found: {iso_path}", "error")
            return
        if usb_row.mounts:
            self._set_status(
                f"{usb_row.device} is mounted; unmount it before writing.", "error"
            )
            return

        details = [
            ("Device", usb_row.device),
            ("Size", usb_row.size),
            ("Model", usb_row.model or "unknown"),
            ("Serial", usb_row.serial or "unknown"),
            ("Image", str(iso_path)),
        ]
        self._ask_confirmation(
            title="Confirm USB write",
            heading=f"Overwrite {usb_row.device}?",
            body=(
                "Every partition and file on this disk will be destroyed. "
                "This cannot be undone."
            ),
            action_label="Erase and write",
            details=details,
            require_text=usb_row.device,
            on_confirm=lambda: self._start(
                "burn",
                guimodel.usb_burn_argv(iso=str(iso_path), device=usb_row.device),
                needs_root=True,
            ),
        )

    def _start(
        self,
        action: str,
        argv: list[str],
        *,
        needs_root: bool = False,
    ) -> None:
        if self._busy:
            return
        argv = [str(argument) for argument in argv]
        if needs_root:
            argv = guimodel.with_privileges(argv)

        self._action = action
        self._captured = []
        self._pending.clear()
        self._busy = True
        self._set_busy(True)
        waiting = bool(argv) and Path(argv[0]).name == "pkexec"
        self._set_status(
            "Waiting for administrator authentication…" if waiting else f"Running {action}…",
            "warn",
        )
        self._append_immediate(f"$ {shlex.join(argv)}\n", "cmd")

        runner = CommandRunner(
            argv,
            cwd=REPO_ROOT,
            on_lines=self._on_command_lines,
            on_done=self._on_command_done,
        )
        try:
            runner.start()
        except OSError as exc:
            self._busy = False
            self._set_busy(False)
            self._set_status(f"Could not start: {exc}", "error")
            self._append_immediate(f"error: {exc}\n", "error")
            return
        self._runner = runner

    def _on_command_lines(self, lines: list[str]) -> None:
        if self._closing:
            return
        self._captured.extend(lines)
        self._pending.extend(lines)
        if not self._flush_source:
            self._flush_source = GLib.timeout_add(40, self._flush_log)

    def _append_immediate(self, text: str, tag: str | None = None) -> None:
        self._flush_pending()
        buffer = self._log_buffer
        if tag:
            buffer.insert_with_tags_by_name(buffer.get_end_iter(), text, tag)
        else:
            buffer.insert(buffer.get_end_iter(), text)
        self._trim_log()
        if self._autoscroll.get_active():
            self._scroll_log_to_end()

    def _flush_log(self) -> bool:
        self._flush_source = 0
        self._flush_pending()
        return GLib.SOURCE_REMOVE

    def _flush_pending(self) -> None:
        if not self._pending:
            return
        pending = self._pending
        self._pending = []
        buffer = self._log_buffer
        for line in pending:
            text = line if line.endswith("\n") else line + "\n"
            tag = guimodel.line_tag(line)
            if tag:
                buffer.insert_with_tags_by_name(buffer.get_end_iter(), text, tag)
            else:
                buffer.insert(buffer.get_end_iter(), text)
        self._trim_log()
        if self._autoscroll.get_active():
            self._scroll_log_to_end()

    def _trim_log(self) -> None:
        buffer = self._log_buffer
        if buffer.get_line_count() > LOG_MAX_LINES:
            end = buffer.get_iter_at_line(buffer.get_line_count() - LOG_KEEP_LINES)
            buffer.delete(buffer.get_start_iter(), end)

    def _scroll_log_to_end(self) -> None:
        self._log_view.scroll_to_iter(
            self._log_buffer.get_end_iter(), 0.0, False, 0.0, 1.0
        )

    def _on_command_done(self, returncode: int) -> None:
        if self._closing:
            return
        runner = self._runner
        if runner is None:
            return
        runner.cleanup()
        self._runner = None
        if self._flush_source:
            GLib.source_remove(self._flush_source)
            self._flush_source = 0
        self._flush_pending()

        summary = guimodel.summarize(
            self._action or "",
            returncode,
            self._captured,
            cancelled=runner.cancelled,
        )
        if summary.ok is True:
            kind = "ok"
        elif summary.ok is False:
            kind = "error"
        else:
            kind = "warn"
        self._set_status(summary.text, kind)

        if self._action == "build" and returncode == 0:
            iso = guimodel.parse_build_iso(self._captured)
            if iso is not None:
                self._set_built_iso(iso)

        self._busy = False
        self._set_busy(False)
        self._action = None

    def _on_cancel(self) -> None:
        if self._runner is None:
            return
        self._runner.cancel()
        self._cancel_button.set_sensitive(False)
        self._set_status("Cancelling…", "warn")

    def _set_busy(self, busy: bool) -> None:
        for button in self._run_buttons:
            button.set_sensitive(not busy)
        self._cancel_button.set_visible(busy)
        self._cancel_button.set_sensitive(busy)
        if busy:
            self._spinner.start()
            self._spinner.set_visible(True)
        else:
            self._spinner.stop()
            self._spinner.set_visible(False)

    def _set_status(self, text: str, kind: str | None) -> None:
        self._status_label.set_text(text)
        for css_class in ("status-ok", "status-error", "status-warn"):
            self._status_label.remove_css_class(css_class)
        if kind:
            self._status_label.add_css_class(f"status-{kind}")

    def _set_built_iso(self, iso: Path) -> None:
        self._built_iso = iso
        self._build_iso_label.set_text(str(iso))
        self._build_iso_label.set_tooltip_text(str(iso))
        self._build_result.set_visible(True)
        self._verify_iso_entry.set_text(str(iso))
        self._usb_iso_entry.set_text(str(iso))

    def _open_built_folder(self) -> None:
        if self._built_iso is None:
            return
        try:
            Gio.AppInfo.launch_default_for_uri(
                Gio.File.new_for_path(str(self._built_iso.parent)).get_uri(), None
            )
        except GLib.Error as exc:
            self._set_status(f"Could not open folder: {exc.message}", "error")

    def _verify_built_iso(self) -> None:
        if self._built_iso is None:
            return
        self._verify_iso_entry.set_text(str(self._built_iso))
        self._stack.set_visible_child(self._verify_page)
        self._set_status("ISO loaded into Verify.", "ok")

    # ------------------------------------------------------------ log actions

    def _copy_log(self) -> None:
        buffer = self._log_buffer
        text = buffer.get_text(
            buffer.get_start_iter(), buffer.get_end_iter(), True
        )
        clipboard = Gdk.Display.get_default().get_clipboard()
        clipboard.set(text)
        self._set_status("Log copied to the clipboard.", "ok")

    def _save_log(self) -> None:
        dialog = Gtk.FileDialog(title="Save output log")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dialog.set_initial_name(f"minerva-gui-{stamp}.log")
        dialog.set_initial_folder(Gio.File.new_for_path(str(REPO_ROOT)))

        def done(dlg: Gtk.FileDialog, result) -> None:
            try:
                file = dlg.save_finish(result)
            except GLib.Error:
                return
            path = file.get_path()
            if not path:
                self._set_status("Choose a local file.", "error")
                return
            buffer = self._log_buffer
            text = buffer.get_text(
                buffer.get_start_iter(), buffer.get_end_iter(), True
            )
            try:
                Path(path).write_text(text, encoding="utf-8")
            except OSError as exc:
                self._set_status(f"Could not save: {exc}", "error")
                return
            self._set_status(f"Log saved to {path}", "ok")

        dialog.save(self, None, done)

    def _clear_log(self) -> None:
        self._log_buffer.set_text("")
        self._pending.clear()
        self._set_status("Log cleared.", None)

    # ------------------------------------------------------------- file dialogs

    def _pick_file(
        self,
        entry: Gtk.Entry,
        title: str,
        patterns: tuple[str, ...] | None = None,
    ) -> None:
        dialog = Gtk.FileDialog(title=title)
        self._set_initial_folder(dialog, entry)
        if patterns:
            file_filter = Gtk.FileFilter()
            file_filter.set_name("ISO images")
            for pattern in patterns:
                file_filter.add_pattern(pattern)
            store = Gio.ListStore.new(Gtk.FileFilter)
            store.append(file_filter)
            dialog.set_filters(store)
            dialog.set_default_filter(file_filter)

        def done(dlg: Gtk.FileDialog, result) -> None:
            try:
                file = dlg.open_finish(result)
            except GLib.Error:
                return
            path = file.get_path()
            if path:
                entry.set_text(path)

        dialog.open(self, None, done)

    def _pick_folder(self, entry: Gtk.Entry, title: str) -> None:
        dialog = Gtk.FileDialog(title=title)
        self._set_initial_folder(dialog, entry)

        def done(dlg: Gtk.FileDialog, result) -> None:
            try:
                file = dlg.select_folder_finish(result)
            except GLib.Error:
                return
            path = file.get_path()
            if path:
                entry.set_text(path)

        dialog.select_folder(self, None, done)

    def _user_path(self, text: str) -> Path:
        path = Path(text).expanduser()
        if not path.is_absolute():
            path = REPO_ROOT / path
        return path

    def _set_initial_folder(self, dialog: Gtk.FileDialog, entry: Gtk.Entry) -> None:
        value = entry.get_text().strip()
        if not value:
            return
        path = self._user_path(value)
        folder = path if path.is_dir() else path.parent
        if folder.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(folder)))

    # --------------------------------------------------------------- dialogs

    def _ask_confirmation(
        self,
        *,
        title: str,
        heading: str,
        body: str,
        action_label: str,
        details: list[tuple[str, str]],
        on_confirm,
        require_text: str | None = None,
    ) -> None:
        window = Gtk.Window()
        window.set_transient_for(self)
        window.set_modal(True)
        window.set_title(title)
        window.set_default_size(540, -1)

        header = Gtk.HeaderBar()
        header.set_show_title_buttons(False)
        cancel = Gtk.Button(label="Cancel")
        action = Gtk.Button(label=action_label)
        action.add_css_class("destructive-action")
        header.pack_start(cancel)
        header.pack_end(action)
        window.set_titlebar(header)

        outer = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=18,
            margin_bottom=18,
            margin_start=18,
            margin_end=18,
        )
        heading_label = Gtk.Label(label=heading, xalign=0, wrap=True)
        heading_label.add_css_class("profile-name")
        outer.append(heading_label)

        body_label = Gtk.Label(label=body, xalign=0, wrap=True)
        body_label.add_css_class("status-error")
        outer.append(body_label)

        detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for key, value in details:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            key_label = Gtk.Label(label=key, xalign=0)
            key_label.add_css_class("dim-label")
            key_label.set_width_chars(8)
            value_label = Gtk.Label(label=value, xalign=0, wrap=True, selectable=True)
            value_label.set_hexpand(True)
            row.append(key_label)
            row.append(value_label)
            detail_box.append(row)
        outer.append(detail_box)

        error = Gtk.Label(xalign=0, wrap=True)
        error.add_css_class("status-error")
        error.set_visible(False)
        outer.append(error)

        entry: Gtk.Entry | None = None
        if require_text:
            prompt = Gtk.Label(
                label=f"Type {require_text} to confirm.", xalign=0, wrap=True
            )
            outer.append(prompt)
            entry = Gtk.Entry()
            entry.set_placeholder_text(require_text)
            outer.append(entry)

        window.set_child(outer)

        def close(*_args) -> None:
            window.close()

        def confirm(*_args) -> None:
            if entry is not None and entry.get_text().strip() != require_text:
                error.set_text("The typed value does not match; nothing was written.")
                error.set_visible(True)
                return
            window.close()
            on_confirm()

        cancel.connect("clicked", close)
        action.connect("clicked", confirm)
        if entry is not None:
            entry.connect("activate", confirm)
            entry.grab_focus()
        window.set_default_widget(action)
        window.present()

    def _on_close_request(self, *_args) -> bool:
        if self._runner is None or not self._runner.running:
            return False

        self._ask_confirmation(
            title="Quit while running?",
            heading="A command is still running.",
            body=(
                "Quitting terminates the whole process group. Partial build "
                "trees can remain on disk; the ISO is only written at the end."
            ),
            action_label="Quit",
            details=[],
            on_confirm=self._quit_now,
        )
        return True

    def terminate_runner(self) -> None:
        self._closing = True
        if self._runner is not None:
            self._runner.terminate_now()
            self._runner.cleanup()
            self._runner = None

    def _quit_now(self) -> None:
        self._closing = True
        self.terminate_runner()
        self.destroy()


class IsoBuilderApplication(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )
        self._window: BuilderWindow | None = None

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        display = Gdk.Display.get_default()
        if display is not None:
            provider = Gtk.CssProvider()
            provider.load_from_data(_CSS)
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def do_activate(self) -> None:
        if self._window is None:
            self._window = BuilderWindow(application=self)
        self._window.present()

    def do_shutdown(self) -> None:
        if self._window is not None:
            self._window.terminate_runner()
        Gtk.Application.do_shutdown(self)


def main(argv: list[str] | None = None) -> int:
    GLib.set_application_name(APP_NAME)
    GLib.set_prgname("minerva-iso-gui")
    app = IsoBuilderApplication()
    return app.run(sys.argv if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
