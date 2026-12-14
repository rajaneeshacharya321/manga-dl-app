"""Build the files for a GitHub release that the in-app updater understands.

    python make_release.py 1.1.0 "What changed"            -> dist/release/manga_dl_update.zip + version.json
    python make_release.py 1.1.0 "notes" --bake            -> also sets BASE_VERSION in overlay_boot.py (do this BEFORE building
                                                              the exe / APK of that version, so they ship as 1.1.0)
    python make_release.py 1.1.0 "notes" --apk path.apk    -> also copies the APK next to them as manga_dl.apk

Then create a GitHub release tagged v1.1.0 and upload everything in dist/release/.
"""
import json
import os
import re
import shutil
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "dist", "release")
# Same rules as android/sync.py, plus the files that must never travel inside an update (see updater.PROTECTED_PY).
SKIP_PREFIX = ("probe", "retest", "verify_all", "cf_retest", "_an_test", "_headless", "_test")
SKIP_NAMES = {"launcher.py", "solve_window.py", "android_main.py", "overlay_boot.py", "make_release.py"}


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 1
    version = args[0].lstrip("vV")
    notes = args[1] if len(args) > 1 else ""
    if not re.match(r"^\d+(\.\d+){0,3}$", version):
        print("Version must look like 1.2.3")
        return 1

    if "--bake" in argv:
        p = os.path.join(ROOT, "overlay_boot.py")
        src = open(p, encoding="utf-8").read()
        src = re.sub(r'BASE_VERSION = "[^"]*"', 'BASE_VERSION = "%s"' % version, src, count=1)
        open(p, "w", encoding="utf-8").write(src)
        print("overlay_boot.BASE_VERSION ->", version)

    code_file = os.path.join(ROOT, "android", "version_code.txt")
    try:
        apk_code = int(open(code_file).read().strip())
    except (OSError, ValueError):
        apk_code = None

    meta = {"version": version, "notes": notes}
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    n = 0
    zpath = os.path.join(OUT, "manga_dl_update.zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("version.json", json.dumps({"version": version, "notes": notes}, indent=2))
        for name in sorted(os.listdir(ROOT)):
            p = os.path.join(ROOT, name)
            if os.path.isfile(p) and name.endswith(".py") and name not in SKIP_NAMES and not name.startswith(SKIP_PREFIX):
                z.write(p, name)
                n += 1
        static = os.path.join(ROOT, "static")
        for d, _dirs, files in os.walk(static):
            for f in files:
                full = os.path.join(d, f)
                z.write(full, os.path.relpath(full, ROOT).replace(os.sep, "/"))
                n += 1
    if "--apk" in argv:
        apk = argv[argv.index("--apk") + 1]
        shutil.copy2(apk, os.path.join(OUT, "manga_dl.apk"))
        if apk_code:
            meta["apk_version_code"] = apk_code
    with open(os.path.join(OUT, "version.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print("wrote %d files into %s" % (n, zpath))
    print("Upload everything in %s to a GitHub release tagged v%s" % (OUT, version))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
