"""Stage the app's Python + web files into the Android project (run before every build; CI does it too).

    python android/sync.py

python/ -> android/app/src/main/python        (importable by Chaquopy)
static/, data/ -> android/app/src/main/assets/mangadl   (copied to app storage on first run by android_main.py)
"""
import os
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY_DST = os.path.join(ROOT, "android", "app", "src", "main", "python")
AS_DST = os.path.join(ROOT, "android", "app", "src", "main", "assets", "mangadl")

SKIP_PREFIX = ("probe", "retest", "verify_all", "cf_retest", "_an_test", "_headless")
SKIP_NAMES = {"launcher.py", "solve_window.py", "make_release.py"}


def main():
    for d in (PY_DST, AS_DST):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
    n = 0
    for name in sorted(os.listdir(ROOT)):
        p = os.path.join(ROOT, name)
        if not (os.path.isfile(p) and name.endswith(".py")) or name in SKIP_NAMES or name.startswith(SKIP_PREFIX):
            continue
        shutil.copy2(p, os.path.join(PY_DST, name))
        n += 1
    for name in ("static", "data"):
        src = os.path.join(ROOT, name)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(AS_DST, name))
    # Site plugins are loaded from a folder at run time, so they travel as assets (backups and notes left behind).
    plugins = os.path.join(ROOT, "plugins")
    shutil.copytree(plugins, os.path.join(AS_DST, "plugins"),
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.bak*", "*.txt"))
    print("staged %d python files + static/data/plugins" % n)


if __name__ == "__main__":
    main()
