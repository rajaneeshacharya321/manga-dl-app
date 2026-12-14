"""
Boot-time half of the in-app updater (the runtime half is updater.py).

This file is NOT part of update zips: it must stay as shipped in the exe / APK, because it runs before any update is loaded.

Updates live in an "overlay" folder next to the app's data:

    <home>/update/        the active update: version.json, static/, and top-level *.py files
    <home>/update.prev/   the update that was active before (kept for rollback)
    <home>/update.new/    a downloaded update waiting for the next start
    <home>/update.revert  marker file: "go back to the version bundled in the app" at the next start

At start-up the entry points (launcher.py on the PC, android_main.py on the phone) call
    apply_staged(home)  ->  swaps in update.new / honours update.revert
    use_overlay(home)   ->  makes Python prefer the overlay's .py files and returns its static/ folder (or None)
before importing anything else of the app.
"""
import importlib.abc
import importlib.util
import json
import os
import re
import shutil
import sys

# Rewritten by make_release.py. This is the version of the files bundled in this exe / APK.
BASE_VERSION = "1.0.0"

ACTIVE_VERSION = None      # set by use_overlay(): version of the overlay in use, or None when running the bundled files


def vtuple(v):
    """'v1.2.10' -> (1, 2, 10) so versions compare numerically."""
    return tuple(int(x) for x in re.findall(r"\d+", str(v or "0"))[:4]) or (0,)


def _rm(path):
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def read_version(folder):
    try:
        with open(os.path.join(folder, "version.json"), encoding="utf-8") as f:
            return str(json.load(f).get("version") or "")
    except (OSError, ValueError):
        return ""


def apply_staged(home):
    """Promote a staged update (or a staged rollback) to the active one. Safe to call every start."""
    upd, prev, new = (os.path.join(home, n) for n in ("update", "update.prev", "update.new"))
    marker = os.path.join(home, "update.revert")
    try:
        if os.path.exists(marker):
            _rm(prev)
            _rm(upd)
            _rm(marker)
            _rm(new)
            return "reverted"
        if os.path.isdir(new):
            if not read_version(new):             # incomplete download: drop it
                _rm(new)
                return ""
            _rm(prev)
            if os.path.isdir(upd):
                os.rename(upd, prev)
            os.rename(new, upd)
            return "applied"
    except OSError:
        pass
    return ""


class _OverlayFinder(importlib.abc.MetaPathFinder):
    """Serves top-level modules from the overlay folder before anything else (works for the frozen exe and Chaquopy too)."""

    def __init__(self, folder):
        self.folder = folder

    def find_spec(self, name, path=None, target=None):
        if "." in name:
            return None
        f = os.path.join(self.folder, name + ".py")
        if os.path.isfile(f):
            return importlib.util.spec_from_file_location(name, f)
        return None


def use_overlay(home, stamp=None):
    """Activate <home>/update if it is valid. Returns its static/ folder, or None to keep the bundled files.

    An overlay older than the bundled app is discarded (the app was reinstalled with newer files). On Android `stamp`
    identifies the installed APK: an overlay made under a different APK is discarded for the same reason."""
    global ACTIVE_VERSION
    d = os.path.join(home, "update")
    ver = read_version(d)
    if not ver:
        return None
    if vtuple(ver) < vtuple(BASE_VERSION):
        _rm(d)
        return None
    stamp_file = os.path.join(d, ".stamp")
    if stamp is not None:
        try:
            with open(stamp_file, encoding="utf-8") as f:
                same = f.read().strip() == stamp
        except OSError:
            same = False
        if not same:
            _rm(d)
            return None
    for f in sys.meta_path:
        if isinstance(f, _OverlayFinder):
            sys.meta_path.remove(f)
            break
    sys.meta_path.insert(0, _OverlayFinder(d))
    ACTIVE_VERSION = ver
    static = os.path.join(d, "static")
    return static if os.path.isdir(static) else None


def forget_modules(*names):
    for n in names:
        sys.modules.pop(n, None)
