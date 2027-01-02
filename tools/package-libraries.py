#!/usr/bin/env python3
"""tools/package-libraries.py INDEX-FOLDER NIXPKGS

Makes sona-tools/package-files/libraries.json: which program of nixpkgs has
each library (libgtk-3.so.0 is in gtk3). Sona Manager needs it to install a
package file made for another Linux (sona-tools/sona_package_files.py): the
programs in there only say the names of the libraries they use.

Run it by hand, now and then, when NixOS moves to a new release:

  mkdir index
  curl -L -o index/files https://github.com/nix-community/nix-index-database/releases/latest/download/index-x86_64-linux-stable
  nix shell --inputs-from . nixpkgs#nix-index -c python3 tools/package-libraries.py index \\
      "$(nix eval --raw --inputs-from . nixpkgs#path)"

An old list does no harm: a name that is gone from nixpkgs is passed over
(package-files/default.nix), and the person is told what is missing.
"""

import collections
import json
import os
import re
import subprocess
import sys

TOP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
OUT = os.path.join(TOP, "sona-tools", "package-files", "libraries.json")
# Sets with one program's own copies, or another kind of computer's libraries.
NOT = re.compile(r"^(python\d*Packages|python\d+Packages|haskell|linux|rPackages|perl\d*Packages|cuda|rocm"
                 r"|ocaml|sbcl|node|emacs|vim|gnomeExtensions|pkgs|texlive|android|steam|wine|driver"
                 r"|nvidia|musl|uclibc|glibc|gcc|clang|llvmPackages|rust|ghc|beam|php|lua\d|julia|matlab"
                 r"|libreoffice|firefox|thunderbird|chromium|electron|jetbrains|zulu|temurin|jdk|openjdk"
                 r"|graalvm|corretto|semeru|microsoft|dotnet|mono4|ue4|cplex|intel|mkl|tests\."
                 # 1625 libraries with names like libutil.so, and gigabytes.
                 r"|xla)")
LIBRARY = re.compile(r"^lib[^/]*\.so(\.[0-9][0-9A-Za-z.]*)?$")
# Two programs have it, and the shorter name is the wrong one.
BETTER = {"libjack.so.0": "libjack2", "libssl.so.3": "openssl", "libcrypto.so.3": "openssl",
          "libudev.so.1": "systemdLibs", "libsystemd.so.0": "systemdLibs", "libGL.so.1": "libglvnd",
          "libEGL.so.1": "libglvnd", "libGLX.so.0": "libglvnd", "libOpenGL.so.0": "libglvnd",
          "libgbm.so.1": "libgbm", "libjpeg.so.62": "libjpeg", "libjpeg.so.8": "libjpeg8",
          "libspeechd.so.2": "speechd", "libcurl.so.4": "curl", "libcurl-gnutls.so.4": "curlWithGnuTls",
          "libpulse.so.0": "libpulseaudio", "libz.so.1": "zlib", "libSDL2-2.0.so.0": "SDL2",
          "libSDL-1.2.so.0": "SDL", "libopenal.so.1": "openal", "libasound.so.2": "alsa-lib",
          "libstdc++.so.6": "stdenv.cc.cc", "libgcc_s.so.1": "stdenv.cc.cc", "libgomp.so.1": "stdenv.cc.cc"}

# Qt 5's own libraries are not in the index, but many
# programs still use it.
QT5 = {"qtbase": "Core Gui Widgets Network DBus Sql Xml PrintSupport Test Concurrent OpenGL XcbQpa",
       "qtdeclarative": "Qml QmlModels Quick QuickWidgets QuickTest", "qtsvg": "Svg",
       "qtquickcontrols2": "QuickControls2 QuickTemplates2", "qtmultimedia": "Multimedia MultimediaWidgets",
       "qtx11extras": "X11Extras", "qtwebsockets": "WebSockets", "qtwebchannel": "WebChannel",
       "qtserialport": "SerialPort", "qtspeech": "TextToSpeech", "qtwayland": "WaylandClient"}
BETTER.update({f"libQt5{lib}.so.5": "libsForQt5." + part for part, libs in QT5.items() for lib in libs.split()})


def candidates(index):
    """{library: {attribute: the program's name and version}} from nix-locate."""
    p = subprocess.Popen(["nix-locate", "--db", index, "--at-root", "--regex",
                          r"/lib/lib[^/]*[.]so([.][0-9][0-9A-Za-z.]*)?$"],
                         stdout=subprocess.PIPE, text=True, errors="replace")
    found = collections.defaultdict(dict)
    for line in p.stdout:
        parts = line.split()
        if len(parts) < 4 or parts[0].startswith("("):
            continue
        attr, path = parts[0], parts[-1]
        attr = re.sub(r"\.(out|lib|dev|bin|libs)$", "", attr)
        name = path.rsplit("/", 1)[-1]
        if LIBRARY.match(name) and not NOT.match(attr):
            found[name][attr] = path.split("/")[3].partition("-")[2]
    if p.wait():
        sys.exit("nix-locate did not work")
    return found


def version(name):
    """The numbers in icu4c-76.1: ["76", "1"]."""
    m = re.search(r"-(\d[\d.]*)", name)
    return m[1].strip(".").split(".") if m else []


def main():
    index, nixpkgs = sys.argv[1:3]
    found = candidates(index)
    # Of libfoo.so, libfoo.so.1 and libfoo.so.1.2.3 in one program, other
    # programs ask for libfoo.so.1: the shortest name with a number, or
    # the one without when there is no number at all.
    per = collections.defaultdict(lambda: collections.defaultdict(set))
    for name, attrs in found.items():
        for attr in attrs:
            per[attr][name.split(".so")[0]].add(name)
    wanted = collections.defaultdict(list)
    for attr, bases in per.items():
        for names in bases.values():
            numbered = {n for n in names if not n.endswith(".so")}
            keep = {n for n in numbered
                    if not any(o != n and n.startswith(o + ".") for o in numbered)} or names
            for n in keep:
                wanted[n].append(attr)
    for name in BETTER:
        wanted[name]        # also when the index doesn't have it
    # The index names each program once: what it saw as icu is icu76 too, and
    # this nixpkgs's icu may be icu78 by now.
    others = collections.defaultdict(list)
    for name, them in wanted.items():
        for attr in them:
            first, second = (version(found[name].get(attr, "")) + ["", ""])[:2]
            others[name, attr] = [a for a in (f"{attr}{first}", f"{attr}_{first}", f"{attr}_{first}_{second}") if first]
    attrs = sorted({a for them in wanted.values() for a in them} | set(BETTER.values())
                   | {a for them in others.values() for a in them})
    print(len(wanted), "libraries in", len(attrs), "programs", flush=True)
    with open("attrs.json", "w") as f:
        json.dump(attrs, f)
    good = json.loads(subprocess.run(
        ["nix", "eval", "--impure", "--json", "--expr", """
          let
            pkgs = import %s { config = { allowUnfree = true; }; };
            inherit (pkgs) lib;
            ok = name: let
              p = lib.attrByPath (lib.splitString "." name) null pkgs;
              r = builtins.tryEval (if p != null && lib.isDerivation p then builtins.seq p.drvPath true else false);
            in r.success && r.value;
          in lib.genAttrs (builtins.filter ok (builtins.fromJSON (builtins.readFile %s)))
            (name: (lib.attrByPath (lib.splitString "." name) null pkgs).name)
        """ % (nixpkgs, os.path.abspath("attrs.json"))],
        check=True, capture_output=True, text=True).stdout)
    print(len(good), "of them are in this nixpkgs", flush=True)

    def rank(name, attr):
        base = re.sub(r"[^a-z0-9]", "", name.split(".so")[0].lower().removeprefix("lib"))
        own = re.sub(r"[^a-z0-9]", "", attr.lower().removeprefix("lib"))
        alike = own == base or own.startswith(base) or base.startswith(own)
        return (BETTER.get(name) != attr, "." in attr and not attr.startswith(("qt6.", "gst_all_1.")),
                not alike, len(attr), attr)

    out = collections.defaultdict(list)
    for name, attrs in sorted(wanted.items()):
        attrs = [a for a in set(attrs) | ({BETTER[name]} if name in BETTER else set()) if a in good]
        if attrs:
            best = min(attrs, key=lambda a: rank(name, a))
            seen = version(found[name].get(best, ""))[:1]
            if seen and name not in BETTER and seen != version(good[best])[:1]:
                best = next((a for a in others[name, best] if version(good.get(a, ""))[:1] == seen), best)
            out[best].append(name)
    with open(OUT, "w", newline="\n") as f:
        f.write("{\n" + ",\n".join(f"{json.dumps(a)}: {json.dumps(' '.join(sorted(out[a])))}"
                                   for a in sorted(out)) + "\n}\n")
    print(sum(map(len, out.values())), "libraries in", len(out), "programs written to",
          os.path.relpath(OUT), os.path.getsize(OUT), "bytes")


if __name__ == "__main__":
    main()
