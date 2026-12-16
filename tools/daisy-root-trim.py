#!/usr/bin/env python3
"""Trim the services a daisy boot waits on, in an iOS root made by mkiosroot.sh + sweet-root-tweaks.py.

  sudo tools/daisy-root-trim.py MOUNTED_ROOT          # apply
  sudo tools/daisy-root-trim.py --undo MOUNTED_ROOT   # put everything back

Mount the HFS+ image as for sweet-root-tweaks.py (fsck.hfsplus -fy, then mount -t hfsplus -o loop,force).

Why (docs/UPSTREAM-PORT.md, "0212d boot timeline"): on the single-core boot SpringBoard's main thread
sat in a dispatch_sync on chronod (-[CHSWidgetDescriptorProvider init] in SBSystemAppMain) and later on
MediaRemote's audio routing (-[MRAVLocalEndpoint audioDiscoverySession]), and 15 widget and poster
extensions were killed for "extension check-in timeout" just before the lock screen appeared.

  launchd.plist   com.apple.chronod and com.apple.mediaremoted jobs moved out of LaunchDaemons into
                  _DaisyTrimmed (kept in the file, so --undo restores them): lookups fail at once
                  instead of SpringBoard waiting for a slow daemon to answer.
  extensions      the widget extensions (chronod launches them; gone with it anyway) and the gallery
                  poster extensions renamed *.appex -> *.appex.trimmed, so LaunchServices does not
                  register them. CollectionsPoster and LegacyPoster stay: the lock screen needs a
                  poster to show.
"""
import argparse
import glob
import os
import plistlib

JOBS = ("com.apple.chronod", "com.apple.mediaremoted")
KEEP_POSTERS = ("CollectionsPoster.appex", "LegacyPoster.appex")
EXTENSION_GLOBS = (
    "Applications/*.app/PlugIns/*Widget*.appex",
    "System/Library/AppPlaceholders/*.app/PlugIns/*Widget*.appex",
    "System/Library/PrivateFrameworks/*.framework/PlugIns/*Widget*.appex",
    "private/var/staged_system_apps/*.app/PlugIns/*Widget*.appex",
    "Applications/*.app/PlugIns/*Poster*.appex",
    "System/Library/AppPlaceholders/*.app/PlugIns/*Poster*.appex",
    "System/Library/CoreServices/*.app/PlugIns/*Poster*.appex",
    "System/Library/PrivateFrameworks/*.framework/PlugIns/*Poster*.appex",
)
SUFFIX = ".trimmed"


def launchd(root, undo):
    path = os.path.join(root, "System/Library/xpc/launchd.plist")
    st = os.stat(path)
    with open(path, "rb") as f:
        plist = plistlib.load(f)
    jobs = plist["LaunchDaemons"]
    parked = plist.setdefault("_DaisyTrimmed", {})
    moved = 0
    if undo:
        for key in list(parked):
            jobs[key] = parked.pop(key)
            moved += 1
        del plist["_DaisyTrimmed"]
    else:
        for key, job in list(jobs.items()):
            if isinstance(job, dict) and job.get("Label") in JOBS:
                parked[key] = jobs.pop(key)
                moved += 1
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        plistlib.dump(plist, f, fmt=plistlib.FMT_BINARY)
    os.chown(tmp, st.st_uid, st.st_gid)
    os.chmod(tmp, st.st_mode & 0o7777)
    os.replace(tmp, path)
    print(f"launchd.plist: {moved} jobs {'restored' if undo else 'parked'} ({', '.join(JOBS)})")


def extensions(root, undo):
    renamed = []
    for pattern in EXTENSION_GLOBS:
        for path in sorted(glob.glob(os.path.join(root, pattern + (SUFFIX if undo else "")))):
            name = os.path.basename(path)
            if not undo and name in KEEP_POSTERS:
                continue
            target = path[:-len(SUFFIX)] if undo else path + SUFFIX
            os.rename(path, target)
            renamed.append(os.path.relpath(target, root))
    print(f"extensions: {len(renamed)} {'restored' if undo else 'renamed to *' + SUFFIX}")
    for r in renamed:
        print("  " + r)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", help="the mounted iOS root")
    parser.add_argument("--undo", action="store_true")
    args = parser.parse_args()
    assert os.path.isfile(os.path.join(args.root, "System/Library/xpc/launchd.plist")), "not an iOS root"
    launchd(args.root, args.undo)
    extensions(args.root, args.undo)


if __name__ == "__main__":
    main()
