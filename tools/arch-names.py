#!/usr/bin/env python3
"""tools/arch-names.py FOLDER

Makes sona-tools/package-files/arch.json: what nixpkgs calls the packages of
Arch Linux, where that is another name (sdl2-compat is SDL2). Sona Manager
needs it for packages of Arch Linux and recipes from the AUR, which say by
name what they need (sona-tools/sona_package_aur.py).

It goes by the libraries that are in a package, with libraries.json, so make
that first (tools/package-libraries.py). Run it by hand, now and then:

  mkdir arch
  for r in core extra; do
    curl -L -o arch/$r.files https://geo.mirror.pkgbuild.com/$r/os/x86_64/$r.files.tar.gz
  done
  python3 tools/arch-names.py arch

An old list does no harm: a name that isn't in it is looked for in nixpkgs
as it is.
"""

import collections
import json
import os
import re
import sys
import tarfile

PARTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sona-tools", "package-files")
# What has no library to go by, or what Arch only calls a thing in general.
KNOWN = {
    "at-spi2-atk": "at-spi2-core", "base-devel": "gnumake", "cmake-extras": "cmake", "gcc-libs": "libgcc",
    "java-environment": "jdk", "java-runtime": "jre", "java-runtime-headless": "jre_headless",
    "jdk-openjdk": "jdk", "jre-openjdk": "jre", "jre-openjdk-headless": "jre_headless",
    "libgl": "libglvnd", "libgcc": "libgcc", "libstdc++": "libgcc", "linux-api-headers": "linuxHeaders",
    "nodejs-lts-iron": "nodejs", "nodejs-lts-jod": "nodejs", "nodejs-lts-krypton": "nodejs", "npm": "nodejs",
    "libjpeg-turbo": "libjpeg", "lua51": "lua5_1", "lua52": "lua5_2", "lua53": "lua5_3", "lua54": "lua5_4",
    "opengl-driver": "libglvnd", "7zip": "_7zz", "python": "python3", "python-gobject": "python3Packages.pygobject3",
    "python-opengl": "python3Packages.pyopengl", "python-opencv": "python3Packages.opencv4",
    "python-pillow": "python3Packages.pillow", "python-yaml": "python3Packages.pyyaml", "qt6-tools": "kdePackages.qttools",
    "rust": "rustc", "sh": "bash", "ttf-dejavu": "dejavu_fonts", "ttf-font": "dejavu_fonts",
    "ttf-liberation": "liberation_ttf", "vulkan-driver": "vulkan-loader", "vulkan-icd-loader": "vulkan-loader",
    "xorg-server-xvfb": "xvfb", "xorg-xrandr": "xrandr", "xorg-xprop": "xprop", "xorg-xwininfo": "xwininfo",
}


def main(folder):
    with open(os.path.join(PARTS, "libraries.json"), encoding="utf-8") as f:
        here = json.load(f)
    exact, loose = {}, collections.defaultdict(collections.Counter)
    for attr, libraries in here.items():
        for lib in libraries.split():
            exact.setdefault(lib, attr)
            loose[lib.split(".so")[0]][attr] += 1
    out = {}
    for repository in ("core", "extra"):
        with tarfile.open(os.path.join(folder, repository + ".files"), "r:*") as t:
            for member in t:
                if not member.name.endswith("/files"):
                    continue
                name = member.name.split("/")[0].rsplit("-", 2)[0]
                libraries = [line.rsplit("/", 1)[-1] for line in t.extractfile(member).read().decode().splitlines()
                             if re.fullmatch(r"usr/lib/lib[^/]*\.so(\.[0-9][0-9A-Za-z.]*)?", line)]
                # A name with a version first: libfoo.so alone is in many.
                found = (collections.Counter(exact[lib] for lib in libraries if lib in exact and ".so." in lib)
                         or collections.Counter(exact[lib] for lib in libraries if lib in exact)
                         or collections.Counter(loose[lib.split(".so")[0]].most_common(1)[0][0] for lib in libraries
                                                if lib.split(".so")[0] in loose))
                if found and name not in here:
                    out[name] = found.most_common(1)[0][0]
    out = {name: attr for name, attr in sorted({**out, **KNOWN}.items()) if name != attr}
    with open(os.path.join(PARTS, "arch.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, indent=0, sort_keys=True)
        f.write("\n")
    print(f"{len(out)} names")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
