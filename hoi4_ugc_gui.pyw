#!/usr/bin/env python3
"""A simple window for the HOI4 Workshop Checker.

Double-click this file to run it. On Windows the ``.pyw`` ending opens it
without a console window. It uses the same code as ``hoi4_ugc.py``, so the
same safety rules apply: backups before every change, and only mods whose
folder is really gone can be removed.
"""

from __future__ import annotations

import contextlib
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import tkinter as tk  # noqa: E402
from tkinter import filedialog, messagebox, ttk  # noqa: E402
import tkinter.font as tkfont  # noqa: E402
from tkinter.scrolledtext import ScrolledText  # noqa: E402

import hoi4_ugc as core  # noqa: E402

SEPARATOR = "; "
LOG_ITEMS_PER_TICK = 200

# Only one task at a time may redirect sys.stdout (it is process-wide).
_REDIRECT_LOCK = threading.Lock()

# Problems first, OK last.
STATUS_ORDER = ["error", "missing", "outdated", "orphan", "broken", "kept", "ok"]
STATUS_TEXT = {
    "error": "Error",
    "missing": "Missing",
    "outdated": "Outdated",
    "orphan": "Orphaned",
    "broken": "Broken",
    "kept": "Kept",
    "ok": "OK",
}
ROW_COLOURS = {
    "error": "#f6c9c9",
    "missing": "#fde2b8",
    "outdated": "#fde2b8",
    "orphan": "#e2d6f3",
    "broken": "#e8e8e8",
    "kept": "#e8e8e8",
    "ok": "#ffffff",
}


def describe(r: core.ModStatus) -> str:
    """Plain-English explanation of one mod's status for the table."""
    text = {
        "missing": "No ugc file yet - will be created",
        "outdated": "Differs from the workshop mod - will be updated",
        "orphan": f"Mod folder is gone - can be removed ({r.detail})",
        "broken": "No descriptor.mod or zip in the workshop folder (still downloading?)",
        "ok": "Up to date",
        "kept": f"Left alone - {r.detail}",
        "error": f"Could not be checked - {r.detail}",
    }.get(r.status, r.detail)
    if r.problems:
        text += "  |  Note: descriptor.mod is malformed: " + "; ".join(r.problems[:2])
    return text


def gui_summary(results: List[core.ModStatus]) -> str:
    counts = {s: sum(1 for r in results if r.status == s) for s in STATUS_ORDER}
    words = [("ok", "OK"), ("missing", "missing"), ("outdated", "outdated"), ("orphan", "orphaned"),
             ("broken", "broken"), ("kept", "left alone"), ("error", "errors")]
    parts = [f"{counts[k]} {w}" for k, w in words if counts[k] or k == "ok"]
    return f"{len(results)} mods: " + ", ".join(parts)


class _QueueWriter:
    """File-like object that sends printed text to the window's log."""

    def __init__(self, q: "queue.Queue"):
        self.q = q

    def write(self, s: str) -> int:
        if s:
            self.q.put(("log", s))
        return len(s)

    def flush(self) -> None:
        pass


class App:
    def __init__(self, root: tk.Tk, workshop_dirs: Optional[List[Path]] = None,
                 mod_dir: Optional[Path] = None, threaded: bool = True):
        self.root = root
        self.threaded = threaded
        self.queue: "queue.Queue" = queue.Queue()
        self.results: List[core.ModStatus] = []
        self.checked_dirs: List[Path] = []
        self.checked_mod_dir: Optional[Path] = None
        self.emptied: List[Path] = []
        self.checked_emptied: List[Path] = []
        self.auto_workshop_text: Optional[str] = None
        self.busy = False
        self.task_kind = ""      # "check" or "apply" while busy
        self.generation = 0      # bumped whenever the folders change
        self.poll_id: Optional[str] = None

        # Sizes are written for a 96-DPI screen and scaled up on high-DPI screens.
        self.scale = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
        root.title("HOI4 Workshop Checker")
        root.geometry(f"{self.px(980)}x{self.px(640)}")
        root.minsize(self.px(720), self.px(480))
        self._build()

        if workshop_dirs is None:
            workshop_dirs = self._autodetect()
            self.auto_workshop_text = SEPARATOR.join(str(d) for d in workshop_dirs)
        self.workshop_var.set(SEPARATOR.join(str(d) for d in workshop_dirs))
        self.mod_var.set(str(mod_dir if mod_dir is not None else core.default_mod_dir()))
        self.workshop_var.trace_add("write", self._folders_changed)
        self.mod_var.trace_add("write", self._folders_changed)
        self._update_controls()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.poll_id = self.root.after(100, self._poll)

    def px(self, n: int) -> int:
        return int(round(n * self.scale))

    # ------------------------------------------------------------------ layout

    def _build(self) -> None:
        pad = {"padx": 8, "pady": 4}
        style = ttk.Style(self.root)
        default_font = tkfont.nametofont("TkDefaultFont")
        style.configure("Treeview", rowheight=default_font.metrics("linespace") + self.px(6))
        # Work around Tk 8.6.9 (shipped with some Python 3.8 installers), where
        # Treeview row colours are otherwise not shown.
        for option in ("foreground", "background"):
            style.map("Treeview", **{option: [
                elm for elm in style.map("Treeview", query_opt=option)
                if elm[:2] != ("!disabled", "!selected")]})

        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)
        top.columnconfigure(1, weight=1)

        self.workshop_var = tk.StringVar()
        self.mod_var = tk.StringVar()
        ttk.Label(top, text="Workshop folder(s):").grid(row=0, column=0, sticky="w")
        self.workshop_entry = ttk.Entry(top, textvariable=self.workshop_var)
        self.workshop_entry.grid(row=0, column=1, sticky="ew", padx=4)
        self.workshop_browse = ttk.Button(top, text="Browse...", command=self._browse_workshop)
        self.workshop_browse.grid(row=0, column=2)
        ttk.Label(top, text="HOI4 mod folder:").grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.mod_entry = ttk.Entry(top, textvariable=self.mod_var)
        self.mod_entry.grid(row=1, column=1, sticky="ew", padx=4, pady=(4, 0))
        self.mod_browse = ttk.Button(top, text="Browse...", command=self._browse_mod)
        self.mod_browse.grid(row=1, column=2, pady=(4, 0))
        self.check_button = ttk.Button(top, text="Check mods", command=self.check)
        self.check_button.grid(row=0, column=3, rowspan=2, sticky="ns", padx=(8, 0))

        table = ttk.Frame(self.root)
        table.pack(fill="both", expand=True, **pad)
        columns = ("mod", "status", "details")
        self.tree = ttk.Treeview(table, columns=columns, selectmode="browse")
        self.tree.heading("#0", text="Workshop ID")
        self.tree.heading("mod", text="Mod")
        self.tree.heading("status", text="Status")
        self.tree.heading("details", text="Details")
        self.tree.column("#0", width=self.px(110), stretch=False)
        self.tree.column("mod", width=self.px(260))
        self.tree.column("status", width=self.px(90), stretch=False)
        self.tree.column("details", width=self.px(480))
        for status, colour in ROW_COLOURS.items():
            self.tree.tag_configure(status, background=colour)
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.tree.bind("<<TreeviewSelect>>", self._show_selected)
        self.selected_var = tk.StringVar(value="Click a mod to see its full details here.")
        selected = ttk.Label(self.root, textvariable=self.selected_var, anchor="w",
                             foreground="#444444", justify="left")
        selected.pack(fill="x", padx=8)
        # Wrap the details text to the window's current width.
        selected.bind("<Configure>", lambda e: selected.configure(wraplength=max(100, e.width - 8)))

        self.summary_var = tk.StringVar(value="Press \"Check mods\" to start. Nothing is changed until you choose to.")
        bold = default_font.copy()
        bold.configure(weight="bold")
        self._bold_font = bold  # keep a reference so Tk doesn't drop the font
        ttk.Label(self.root, textvariable=self.summary_var, anchor="w", font=bold).pack(fill="x", **pad)

        actions = ttk.Frame(self.root)
        actions.pack(fill="x", **pad)
        self.update_button = ttk.Button(actions, text="Create / update files",
                                        command=lambda: self.apply(prune=False))
        self.prune_button = ttk.Button(actions, text="Create / update + remove orphaned",
                                       command=lambda: self.apply(prune=True))
        self.update_button.pack(side="left")
        self.prune_button.pack(side="left", padx=6)
        ttk.Button(actions, text="Open mod folder", command=self._open_mod_folder).pack(side="left")
        self.progress = ttk.Progressbar(actions, mode="indeterminate", length=self.px(160))
        self.working_label = ttk.Label(actions, text="Working...")

        self.log = ScrolledText(self.root, height=8, state="disabled", wrap="word")
        self.log.pack(fill="both", **pad)

    # ----------------------------------------------------------------- helpers

    def _autodetect(self) -> List[Path]:
        found = core.discover(core.default_steam_roots())
        self.emptied = found.emptied_workshop_dirs
        if found.workshop_dirs:
            self.write_log("Found workshop folder(s):\n" + "".join(f"  {d}\n" for d in found.workshop_dirs))
        else:
            self.write_log("Could not find your HOI4 workshop folder automatically. "
                           "Use Browse... to choose steamapps\\workshop\\content\\394360.\n")
        for lib in found.unreachable_libraries:
            self.write_log(f"Steam library not reachable (drive disconnected?): {lib}\n"
                           "  ugc files for mods there are left alone.\n")
        return found.workshop_dirs

    def write_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    @staticmethod
    def _full_path(text: str) -> Optional[Path]:
        """An absolute path from an entry, or None if it is empty or not a full path."""
        text = text.strip().strip('"')
        if not text:
            return None
        p = Path(os.path.expanduser(text))
        return core.absolute(p) if p.is_absolute() else None

    def _workshop_dirs(self) -> Optional[List[Path]]:
        parts = [p for p in self.workshop_var.get().split(";") if p.strip()]
        paths = [self._full_path(p) for p in parts]
        if not paths or any(p is None for p in paths):
            return None
        return [p for p in paths if p is not None]

    def _mod_dir(self) -> Optional[Path]:
        return self._full_path(self.mod_var.get())

    def _browse_workshop(self) -> None:
        chosen = filedialog.askdirectory(title="Choose steamapps/workshop/content/394360")
        if chosen:
            self.workshop_var.set(str(Path(chosen)))

    def _browse_mod(self) -> None:
        chosen = filedialog.askdirectory(title="Choose the Hearts of Iron IV 'mod' folder")
        if chosen:
            self.mod_var.set(str(Path(chosen)))

    def _open_mod_folder(self) -> None:
        folder = self._mod_dir()
        if folder is None or not folder.is_dir():
            messagebox.showinfo("Mod folder", f"This folder does not exist yet:\n{folder or '(empty)'}")
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(folder))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])
        except Exception as exc:
            messagebox.showerror("Mod folder", f"Could not open the folder:\n{folder}\n\n{exc}")

    def _clear_results(self, message: str) -> None:
        self.results = []
        self.tree.delete(*self.tree.get_children())
        self.selected_var.set("")
        self.summary_var.set(message)

    def _folders_changed(self, *_args) -> None:
        # Anything checked or still running belongs to the old folders.
        self.generation += 1
        if self.results or self.busy:
            self._clear_results("Folders changed - press \"Check mods\" again.")
        self._update_controls()

    def _update_controls(self) -> None:
        def count(status):
            return sum(1 for r in self.results if r.status == status)
        ready = not self.busy and bool(self.results)
        can_update = ready and (count("missing") + count("outdated")) > 0
        can_prune = ready and count("orphan") > 0
        self.update_button.state(["!disabled"] if can_update else ["disabled"])
        self.prune_button.state(["!disabled"] if can_prune else ["disabled"])
        idle = ["!disabled"] if not self.busy else ["disabled"]
        for widget in (self.check_button, self.workshop_entry, self.mod_entry,
                       self.workshop_browse, self.mod_browse):
            widget.state(idle)

    # ------------------------------------------------------- background tasks

    def _run_task(self, kind: str, func: Callable, on_done: Callable) -> None:
        if self.busy:
            return
        self.busy = True
        self.task_kind = kind
        generation = self.generation
        self._update_controls()
        self.progress.pack(side="right")
        self.working_label.pack(side="right", padx=6)
        self.progress.start(12)

        def work():
            writer = _QueueWriter(self.queue)
            try:
                with _REDIRECT_LOCK, contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
                    result = func()
                self.queue.put(("done", generation, on_done, result, None))
            except Exception as exc:  # shown to the user, never a silent crash
                self.queue.put(("done", generation, on_done, None, exc))

        if self.threaded:
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
            self._drain(limit=None)

    def _poll(self) -> None:
        try:
            self._drain(limit=LOG_ITEMS_PER_TICK)
        finally:  # keep polling even if something above went wrong
            try:
                self.poll_id = self.root.after(100, self._poll)
            except tk.TclError:  # window already closed
                self.poll_id = None

    def _drain(self, limit: Optional[int]) -> None:
        pending_log: List[str] = []
        handled = 0
        while limit is None or handled < limit:
            try:
                item = self.queue.get_nowait()
            except queue.Empty:
                break
            handled += 1
            if item[0] == "log":
                pending_log.append(item[1])
                continue
            if pending_log:
                self.write_log("".join(pending_log))
                pending_log = []
            self._finish(*item[1:])
        if pending_log:
            self.write_log("".join(pending_log))

    def _finish(self, generation: int, on_done: Callable, result, exc: Optional[BaseException]) -> None:
        kind = self.task_kind
        self.busy = False
        self.task_kind = ""
        self.progress.stop()
        self.progress.pack_forget()
        self.working_label.pack_forget()
        try:
            if generation != self.generation:
                self.write_log("The folders were changed while this was running, so its results "
                               "were thrown away. Press \"Check mods\" again.\n")
                self._clear_results("Folders changed - press \"Check mods\" again.")
            elif exc is not None:
                self._report_error(exc, kind)
            else:
                on_done(result)
        except Exception as callback_exc:
            self._report_error(callback_exc, kind)
        finally:
            self._update_controls()

    def _report_error(self, exc: BaseException, kind: str) -> None:
        text = core.describe_os_error(exc)
        self.write_log(f"\nStopped: {text}\n")
        if kind == "apply" or not self.results:
            # After a failed apply the old results may no longer be true.
            self._clear_results("Something went wrong - press \"Check mods\" again.")
        messagebox.showerror("HOI4 Workshop Checker", f"Something went wrong:\n\n{text}")

    # ---------------------------------------------------------------- actions

    def check(self) -> None:
        if self.busy:
            return
        dirs = self._workshop_dirs()
        if dirs is None:
            messagebox.showerror(
                "Workshop folder",
                "Enter the full path of your workshop folder, or use Browse...\n"
                "(it ends in steamapps\\workshop\\content\\394360).")
            return
        missing = [d for d in dirs if not d.is_dir()]
        if missing:
            messagebox.showerror("Workshop folder",
                                 "This workshop folder was not found:\n" + "\n".join(str(d) for d in missing))
            return
        mod_dir = self._mod_dir()
        if mod_dir is None:
            messagebox.showerror(
                "Mod folder",
                "Enter the full path of your HOI4 mod folder, or use Browse...\n"
                "(usually Documents\\Paradox Interactive\\Hearts of Iron IV\\mod).")
            return
        if mod_dir.exists() and not mod_dir.is_dir():
            messagebox.showerror("Mod folder", f"This is a file, not a folder:\n{mod_dir}")
            return
        # Auto-detected "emptied" libraries only apply to the auto-detected folders.
        emptied = self.emptied if self.workshop_var.get() == self.auto_workshop_text else []
        self.checked_dirs, self.checked_mod_dir, self.checked_emptied = dirs, mod_dir, emptied
        self.write_log(f"\nChecking {len(dirs)} workshop folder(s)...\n")
        self._run_task("check", lambda: core.scan(dirs, mod_dir, emptied), self._show_results)

    def _show_results(self, results: List[core.ModStatus]) -> None:
        self.results = results
        self.tree.delete(*self.tree.get_children())
        self.selected_var.set("Click a mod to see its full details here.")
        ordered = sorted(results, key=lambda r: (STATUS_ORDER.index(r.status), r.name.lower()))
        for r in ordered:
            self.tree.insert("", "end", text=r.workshop_id, tags=(r.status,),
                             values=(r.name, STATUS_TEXT.get(r.status, r.status), describe(r)))
        summary = gui_summary(results)
        if self.checked_mod_dir is not None and not self.checked_mod_dir.is_dir():
            summary += "   (the mod folder does not exist yet)"
        self.summary_var.set(summary)
        self.write_log(summary + "\n")

    def _show_selected(self, _event=None) -> None:
        sel = self.tree.selection()
        if sel:
            item = self.tree.item(sel[0])
            name, status, details = item["values"][:3]
            self.selected_var.set(f"{name} ({item['text']}) - {status}: {details}")

    def apply(self, prune: bool) -> None:
        if self.busy or not self.results or self.checked_mod_dir is None:
            return
        if self._workshop_dirs() != self.checked_dirs or self._mod_dir() != self.checked_mod_dir:
            self._clear_results("Folders changed - press \"Check mods\" again.")
            self._update_controls()
            return
        mod_dir = self.checked_mod_dir
        orphans = [r for r in self.results if r.status == "orphan"]
        if prune and orphans:
            names = "\n".join(f"  - {r.name}" for r in orphans[:15])
            if len(orphans) > 15:
                names += f"\n  ...and {len(orphans) - 15} more"
            if not messagebox.askyesno(
                    "Remove orphaned files?",
                    f"These {len(orphans)} ugc file(s) point at mod folders that no longer exist "
                    f"(usually unsubscribed mods):\n\n{names}\n\n"
                    f"A backup copy of each is kept in:\n{mod_dir / core.BACKUP_DIR_NAME}\n\nRemove them?"):
                return
        if not mod_dir.is_dir():
            if not messagebox.askyesno(
                    "Create mod folder?",
                    f"Your HOI4 mod folder does not exist yet:\n{mod_dir}\n\n"
                    "Usually that means the game launcher has never been started on this PC, "
                    "or this is the wrong folder.\n\nCreate it and continue?"):
                return
        dirs, emptied = self.checked_dirs, self.checked_emptied
        # What the user saw and agreed to, per ugc file.
        agreed = {str(r.ugc_path): (r.status, r.expected) for r in self.results}
        self.write_log("\nApplying changes...\n")

        def work():
            # Look again right before changing anything: the check may be old.
            fresh = core.scan(dirs, mod_dir, emptied)
            todo, skipped = [], []
            for r in fresh:
                wanted = r.status in ("missing", "outdated") or (prune and r.status == "orphan")
                if not wanted:
                    continue
                if agreed.get(str(r.ugc_path)) == (r.status, r.expected):
                    todo.append(r)
                else:
                    skipped.append(r)
            for r in skipped:
                print(f"  skipped {r.ugc_path.name}  ({r.name}): changed since the check")
            failures = core.apply(todo, mod_dir, prune=prune, dry_run=False)
            return failures, len(skipped), core.scan(dirs, mod_dir, emptied)

        self._run_task("apply", work, self._applied)

    def _applied(self, outcome) -> None:
        failures, skipped, results = outcome
        self._show_results(results)
        if failures:
            messagebox.showwarning("HOI4 Workshop Checker",
                                   f"{failures} file(s) could not be changed. See the log for details.")
        elif skipped:
            messagebox.showinfo(
                "HOI4 Workshop Checker",
                f"{skipped} mod(s) changed after you pressed \"Check mods\", so they were not touched.\n"
                "The table now shows their current state; review it and apply again if needed.")
        else:
            self.write_log("Done. Open the Paradox launcher to see your mods.\n")

    def _on_close(self) -> None:
        if self.busy and self.task_kind == "apply" and not messagebox.askyesno(
                "Still working", "Files are still being changed. Close anyway?"):
            return
        if self.poll_id is not None:
            try:
                self.root.after_cancel(self.poll_id)
            except tk.TclError:
                pass
            self.poll_id = None
        self.root.destroy()


def main() -> None:
    if sys.platform.startswith("win"):
        try:  # sharp text on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
