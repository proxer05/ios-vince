#!/usr/bin/env python3
"""Package 0212c: iOS draws 750x1624 (the 0212 canvas, @2x) and the kernel scales it onto the panel itself.

The VIG0 handover never takes on daisy's MDP (the 0212a photo: the panel kept fetching the 24-bpp 1080x2280
splash, so iOS's 750x1624 XRGB frames showed sheared, the grey/white line pattern, and the shim's colour bars
stayed below them). So this package drops fbw/fbh -- the shim hands over the proven 24-bpp panel -- and binary
patches the 0211 kernel's AppleCLCD::start so the logical display it presents is 750x1624 instead of the iPhone
X's 1125x2436. The existing scale-to-fit (flushPanel, nearest while frames come, bilinear when settled) samples
it up to 1056x2280 at x 12: the same geometry the 1125x2436 picture had, so the touch mapping is unchanged.

The source change is xnu/patches/0212-daisy-fb-logical-size.patch (boot-args fblw/fblh); fblw=750 fblh=1624 are
passed too, so a kernel built from it behaves the same."""
import argparse
import hashlib
import os
from pathlib import Path
import struct
import subprocess

from build_daisy_fbscale import properties

ROOT = Path(__file__).resolve().parents[1]
KERNEL_0211 = ROOT / "artifacts/kernel-0211/kernel.development.vince"
KERNEL_0211_SHA = "8df1ed9af7ee5b2ae5b65fb779524644b18c8fb56ae3316bc7ade4e009d91cf3"
# AppleCLCD::start (0xfffffff007adf104): mov w9, #1125; mov w10, #2436 -> mov w9, #750; mov w10, #1624.
# The checks before them (fWidth <= 1125, fHeight <= 2436) still pass for the 1080x2280 panel.
movz = lambda rd, imm: 0x52800000 | imm << 5 | rd
OLD = struct.pack("<II", movz(9, 1125), movz(10, 2436))
NEW = struct.pack("<II", movz(9, 750), movz(10, 1624))
OFFSET = 0xadb104


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new output directory")
    parser.add_argument("--artwork-scale", type=int, choices=(2, 3), default=3)
    parser.add_argument("--canvas", default="750x1624",
                        help="iOS canvas at 2x: 750x1624 (375x812 points) or 828x1792 (414x896, the iPhone XR, "
                             "whose width UIKit has a status bar layout for)")
    parser.add_argument("--smp", action="store_true",
                        help="all eight cores: DAISY_ALL_CPUS=1, cpus=8, daisylog=0 (the logger's snapshot path is "
                             "single-core only; pull the unified log instead)")
    parser.add_argument("--kernel", type=Path, help="a kernel built with 0212-daisy-fb-logical-size.patch "
                        "(adjacent SHA256SUMS); omitted, the 0211 kernel is binary patched")
    args = parser.parse_args()
    cw, ch = (int(v) for v in args.canvas.split("x"))
    assert (cw, ch) in ((750, 1624), (828, 1792)), args.canvas
    out = args.output.resolve()
    if out.exists():
        parser.error("use a new output directory")

    if args.kernel:
        kernel = args.kernel.resolve()
        data = kernel.read_bytes()
        ksha = hashlib.sha256(data).hexdigest()
        checksums = {line.split()[1].lstrip("*"): line.split()[0]
                     for line in kernel.with_name("SHA256SUMS").read_text().splitlines()}
        assert checksums[kernel.name] == ksha
        for marker in (b"SWEET FB: logical size %ux%u from fblw/fblh", b"DAISY HID: enabled",
                       b"DAISY GPU CLOCK: configured 650 MHz"):
            assert marker in data, marker
        patched = NEW
    else:
        data = bytearray(KERNEL_0211.read_bytes())
        assert hashlib.sha256(data).hexdigest() == KERNEL_0211_SHA
        assert data.count(OLD) == 1 and data.index(OLD) == OFFSET
        data[OFFSET:OFFSET + 8] = NEW
        kdir = ROOT / "artifacts/kernel-0212c"
        kdir.mkdir(exist_ok=True)
        kernel = kdir / "kernel.development.vince"
        kernel.write_bytes(data)
        ksha = hashlib.sha256(data).hexdigest()
        (kdir / "SHA256SUMS").write_text("%s  %s\n" % (ksha, kernel.name))
        patched = NEW

    reference = ROOT / "artifacts/daisy-gpu-fbscale-0211"
    previous = (reference / "daisy.payload").read_bytes()[0x48:0x48 + 608].split(b"\0")[0].decode().split()
    assert {"adreno=11", "daisygpu_mhz=650", "daisygpu_pool=512", "daisysurface_dma=1", "glfetch=0",
            "fbw=750", "fbh=1624", "cpus=1", "daisylog=1"}.issubset(previous)
    drop = {"glblit", "fbw", "fbh"} | ({"cpus", "daisylog"} if args.smp else set())
    extra = ["glblit=0", "fblw=%d" % cw, "fblh=%d" % ch] + (["cpus=8"] if args.smp else [])
    cmd = " ".join([a for a in previous if a.split("=", 1)[0] not in drop] + extra)
    assert len(cmd.encode()) < 608

    dtb = ROOT / "artifacts/daisy-dtb.bin"
    env = dict(os.environ, VINCE_NO_FBCON="1", DTB=str(dtb), PAYLOAD_CMDLINE=cmd,
               DAISY_CANVAS=args.canvas, DAISY_ARTWORK_SCALE=str(args.artwork_scale))
    env.pop("DAISY_ALL_CPUS", None)
    if args.smp:
        env["DAISY_ALL_CPUS"] = "1"
    subprocess.run([str(ROOT / "tools/build_daisy.sh"), str(kernel), str(out)], env=env, check=True)

    image = (out / "daisy-boot.img").read_bytes()
    shim = (out / "Image").read_bytes()
    payload = (out / "daisy.payload").read_bytes()
    magic, ks, ka, rs, ra, ss, sa, ta, page, hv, osv, name, bootcmd, digest, more = struct.unpack_from("<8s10I16s512s32s1024s", image)
    assert magic == b"ANDROID!" and page == 2048 and hv == 0 and ss == 0
    assert (ka, ra, sa, ta) == (0x80008000, 0x81000000, 0x80f00000, 0x80000100)
    assert shim == (reference / "Image").read_bytes()
    assert image[page:page + ks] == shim + dtb.read_bytes() == (out / "Image.dtb").read_bytes()
    aligned = lambda n: (n + page - 1) // page * page
    assert image[page + aligned(ks):page + aligned(ks) + rs] == payload
    assert len(image) == page + aligned(ks) + aligned(rs)
    digest_check = hashlib.sha1()
    for block in (shim + dtb.read_bytes(), payload, b""):
        digest_check.update(block)
        digest_check.update(struct.pack("<I", len(block)))
    assert digest == digest_check.digest().ljust(32, b"\0")
    assert payload[0x48:0x48 + 608].split(b"\0")[0] == cmd.encode()
    if not args.kernel:
        assert patched in payload and OLD not in payload
    else:
        assert data in payload or b"from fblw/fblh" in payload
    u32 = lambda v: struct.pack("<I", v)
    expected = properties((reference / "daisy.adt").read_bytes())
    actual = properties((out / "daisy.adt").read_bytes())
    if args.smp:
        cpus = sorted(path for path, key in actual if key == "reg" and path.startswith("/device-tree/cpus/"))
        assert len(cpus) == 8, cpus
        assert not any(a.startswith("daisylog") for a in cmd.split()) and "cpus=8" in cmd.split()
        # the cpu1 node is the only addition to the 0211 ADT; the phandles after it shift by one
        keep = lambda k: not k[0].startswith("/device-tree/cpus") and k[1] != "AAPL,phandle"
        expected = {k: v for k, v in expected.items() if keep(k)}
        actual = {k: v for k, v in actual.items() if keep(k)}
    for path, key, value in (("/device-tree/arm-io/disp0", "canvas-width", cw), ("/device-tree/arm-io/disp0", "canvas-height", ch),
                             ("/device-tree/chosen", "display-scale", 2),
                             ("/device-tree/product", "artwork-scale-factor", args.artwork_scale),
                             ("/device-tree/product", "artwork-device-subtype", 2436 if ch == 1624 else 1792)):
        assert (path, key) in expected
        expected[path, key] = expected[path, key][0], u32(value)
    if not args.smp:
        actual = properties((out / "daisy.adt").read_bytes())
    assert actual == expected
    print("PASS: %s (sha %s), no fbw/fbh, 0211 shim, canvas %s @2x, artwork @%dx"
          % ("kernel " + str(kernel) if args.kernel else "0211 kernel + logical 750x1624 patch", ksha, args.canvas, args.artwork_scale))
    print("Boot arguments:", cmd)
    print("Image SHA-256:", hashlib.sha256(image).hexdigest())


if __name__ == "__main__":
    main()
