#!/usr/bin/env python3
"""checks/package-files-test.py: package files of other Linuxes in Sona
Manager (sona-tools/sona_package_files.py), with packages made up here.

    python3 checks/package-files-test.py ROOT [PART...]

ROOT is the repository. It needs bsdtar, zstd, xz, the squashfs tools, apt, dpkg
and gpg, and neither Nix, the internet nor a screen: nix profile is a stand-in, and what
Nix's builds do with a package (merge, finish) is called here directly.
checks/package-files-build-test.nix has Nix build two, and
checks/package-files-real-test.sh installs real ones from the internet.

It proves: what each kind of file says about itself is read right; files that
can't work here are refused, each with its reason; which libraries and
programs a package needs; what its commands, menu entries and speech
engines become; that a new version takes the place of the old one, and a failed
one doesn't; that a program from an archive can save beside itself, and
keeps that through an update; and that removing leaves nothing else.
The part "sources" (sona_package_sources.py) has apt read two package sources
that are made up here, with keys of their own: what a search finds, that a
program comes with what it needs, that a list with a wrong key and a changed
package are refused, and newer versions. The part "aur" (sona_package_aur.py)
has an AUR of its own: that its programs are found, those that most people
like first, that a recipe can be read, and that what a program needs from
there comes with it. Recipes are built for real in package-files-real-test.sh.
"""

import concurrent.futures
import functools
import gzip
import hashlib
import http.server
import importlib.util
import io
import json
import lzma
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading

ROOT = os.path.abspath(sys.argv[1])
PARTS = sys.argv[2:]
TMP = tempfile.mkdtemp()
for name in ("HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
    os.environ[name] = os.path.join(TMP, name.lower())
    os.makedirs(os.environ[name])
spec = importlib.util.spec_from_file_location(
    "sona_package_files", os.path.join(ROOT, "sona-tools", "sona_package_files.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
failed = []


def check(ok, what, got=""):
    print(("ok: " if ok else "FAILED: ") + what + ("" if ok else f" ({got})"), flush=True)
    if not ok:
        failed.append(what)


def refused(path, *words):
    """The reason a file is refused with has these words."""
    try:
        m.look(path)
    except m.PackageError as e:
        check(all(w in str(e) for w in words), f"{os.path.basename(path)} is refused: {e}", words)
        return
    check(False, f"{os.path.basename(path)} is refused", "it was taken")


# ----- making packages -----

def elf(needed=(), soname="", interpreter="/lib64/ld-linux-x86-64.so.2", bits=64, machine=62, asks=(), gives=(),
        copies=None, offers=None, looks=()):
    """A program (or with no interpreter, a library) that names these
    libraries. asks: [(library, version, whether it can do without)]; gives:
    the versions that it has. copies, offers: {data: size} that it keeps a
    copy of, or has itself; looks: the data that the loader has to find."""
    strings = b"\0"
    tags = []
    for tag, words in ((1, needed), (14, [soname] if soname else [])):
        for word in words:
            tags.append((tag, len(strings)))
            strings += word.encode() + b"\0"
    tables = {}
    for at, (lib, version, weak) in enumerate(asks):
        tables[0x6ffffffe] = tables.get(0x6ffffffe, b"") + struct.pack(
            "<HHIIIIHHII", 1, 1, len(strings), 16, 0 if at == len(asks) - 1 else 32,
            0, 2 * weak, 2, len(strings) + len(lib) + 1, 0)
        strings += lib.encode() + b"\0" + version.encode() + b"\0"
    for at, version in enumerate(gives):
        tables[0x6ffffffc] = tables.get(0x6ffffffc, b"") + struct.pack(
            "<HHHHIIIII", 1, 0, at + 1, 1, 0, 20, 0 if at == len(gives) - 1 else 28, len(strings), 0)
        strings += version.encode() + b"\0"
    interp = interpreter.encode() + b"\0" if interpreter else b""
    head, row = (64, 56) if bits == 64 else (52, 32)
    count = 2 + bool(interp)
    at = head + row * count
    place = {"interp": at, "strings": at + len(interp)}
    place["dynamic"] = place["strings"] + len(strings)
    base = 0x400000
    form = "<QQ" if bits == 64 else "<II"
    end = place["dynamic"] + struct.calcsize(form) * (len(tags) + len(tables) + 3)
    for tag, table in tables.items():
        tags.append((tag, base + end))
        end += len(table)
    tags += [(5, base + place["strings"]), (10, len(strings)), (0, 0)]
    dynamic = b"".join(struct.pack(form, *t) for t in tags)
    tables = b"".join(tables.values())
    whole = place["dynamic"] + len(dynamic) + len(tables)

    def part(kind, off, size):
        if bits == 64:
            return struct.pack("<IIQQQQQQ", kind, 5, off, base + off, base + off, size, size, 4096)
        return struct.pack("<IIIIIIII", kind, off, base + off, base + off, size, size, 5, 4096)
    rows = part(1, 0, whole) + part(2, place["dynamic"], len(dynamic))
    if interp:
        rows += part(3, place["interp"], len(interp))
    ident = b"\x7fELF" + bytes([2 if bits == 64 else 1, 1, 1]) + b"\0" * 9
    if bits == 64:
        top = struct.pack("<HHIQQQIHHHHHH", 2, machine, 1, 0, 64, 0, 0, 64, 56, count, 64, 0, 0)
    else:
        top = struct.pack("<HHIIIIIHHHHHH", 2, machine, 1, 0, 52, 0, 0, 52, 32, count, 40, 0, 0)
    whole = ident + top + rows + interp + strings + dynamic + tables
    if copies is None and offers is None:
        return whole
    words, symbols, moves, names = b"\0", struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0), b"", {}
    for name, size in {**(copies or {}), **(offers or {})}.items():
        names[name] = len(names) + 1
        symbols += struct.pack("<IBBHQQ", len(words), 0x11, 0, 1 if name in (offers or {}) else 0, 0, size)
        words += name.encode() + b"\0"
    for kind, found in ((5, copies or {}), (6, looks)):
        moves += b"".join(struct.pack("<QQq", 0, names[name] << 32 | kind, 0) for name in found)
    at, table = len(whole), struct.pack("<IIQQQQIIQQ", *[0] * 10)
    for kind, data, link in ((11, symbols, 2), (3, words, 0), (4, moves, 1)):
        table += struct.pack("<IIQQQQIIQQ", 0, kind, 0, 0, at, len(data), link, 0, 8, 24)
        at += len(data)
    whole = bytearray(whole + symbols + words + moves)
    struct.pack_into("<Q", whole, 40, len(whole))
    struct.pack_into("<H", whole, 60, 4)
    return bytes(whole) + table


def tar(files, how="w:gz"):
    """{path: bytes (a file), (bytes, mode), or "-> target" (a link)} as a tar."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode=how) as t:
        for path, what in files.items():
            info = tarfile.TarInfo("./" + path)
            if isinstance(what, str):
                info.type, info.linkname = tarfile.SYMTYPE, what.removeprefix("-> ")
                t.addfile(info)
                continue
            data, info.mode = what if isinstance(what, tuple) else (what, 0o644)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


def write(name, data):
    path = os.path.join(TMP, "files", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def deb(name, control, files):
    out = b"!<arch>\n"
    for part, data in (("debian-binary", b"2.0\n"),
                       ("control.tar.gz", tar({"control": control.encode()})),
                       ("data.tar.xz", tar(files, "w:xz"))):
        out += f"{part:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}`\n".encode() + data
        out += b"\n" * (len(data) % 2)
    return write(name, out)


def rpm_header(tags):
    index, store = b"", b""
    for tag, kind, value in tags:
        if kind == 4:
            store += b"\0" * (-len(store) % 4)
            data, count = struct.pack(f">{len(value)}I", *value), len(value)
        else:
            words = value if isinstance(value, list) else [value]
            data, count = b"".join(w.encode() + b"\0" for w in words), len(words)
        index += struct.pack(">IIII", tag, kind, len(store), count)
        store += data
    return b"\x8e\xad\xe8\x01\0\0\0\0" + struct.pack(">II", len(tags), len(store)) + index + store


def cpio(files):
    out = b""
    for number, (path, what) in enumerate([*files.items(), ("TRAILER!!!", b"")], 1):
        link = isinstance(what, str)
        data, mode = (what.removeprefix("-> ").encode(), 0o777) if link else \
            what if isinstance(what, tuple) else (what, 0o644)
        name = ("./" + path if path != "TRAILER!!!" else path).encode() + b"\0"
        mode |= 0o120000 if link else 0o100000
        numbers = (number, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name), 0)
        out += b"070701" + b"".join(b"%08x" % n for n in numbers) + name
        out += b"\0" * (-len(out) % 4)
        out += data
        out += b"\0" * (-len(out) % 4)
    return out


def rpm(name, tags, files, source=False):
    lead = b"\xed\xab\xee\xdb\x03\0" + struct.pack(">H", int(source)) + b"\0" * 88
    signature = rpm_header([(1000, 4, [1]), (269, 6, "abc")])
    signature += b"\0" * (-len(signature) % 8)
    return write(name, lead + signature + rpm_header(tags) + gzip.compress(cpio(files)))


def packed(name, files, *how):
    """An archive of files, made by bsdtar."""
    folder = tempfile.mkdtemp(dir=TMP)
    with tarfile.open(fileobj=io.BytesIO(tar(files, "w"))) as t:
        t.extractall(folder, filter="fully_trusted")
    path = write(name, b"")
    subprocess.run(["bsdtar", *(how or ["-a"]), "-cf", path, "-C", folder, *sorted(os.listdir(folder))],
                   check=True)
    return path


def squash(files):
    folder = tempfile.mkdtemp(dir=TMP)
    with tarfile.open(fileobj=io.BytesIO(tar(files, "w"))) as t:
        t.extractall(folder, filter="fully_trusted")
    out = os.path.join(TMP, "squashed")
    subprocess.run(["mksquashfs", folder, out, "-noappend", "-quiet", "-no-progress", "-all-root"],
                   check=True, stdout=subprocess.DEVNULL)
    with open(out, "rb") as f:
        return f.read()


def appimage(name, files, kind=2, machine=62):
    """A program, and right behind it the files."""
    head = bytearray(elf(interpreter="", machine=machine))
    head[8:11] = b"AI" + bytes([kind])
    # Its list of sections ends where the files begin.
    head[40:48] = struct.pack("<Q", len(head))
    return write(name, bytes(head) + squash(files))


def nar(what):
    def word(data):
        data = data.encode() if isinstance(data, str) else data
        return struct.pack("<Q", len(data)) + data + b"\0" * (-len(data) % 8)

    def node(what):
        if isinstance(what, dict):
            return word("(") + word("type") + word("directory") + b"".join(
                word("entry") + word("(") + word("name") + word(n) + word("node") + node(v) + word(")")
                for n, v in sorted(what.items())) + word(")")
        if isinstance(what, str):
            return word("(") + word("type") + word("symlink") + word("target") + word(what) + word(")")
        return (word("(") + word("type") + word("regular") + word("executable") + word("")
                + word("contents") + word(what) + word(")"))
    return word("nix-archive-1") + node(what), word


def closure(name, parts):
    """[(store path, {files}, [what it needs])] as nix-store --export has it."""
    out = b""
    for path, files, needs in parts:
        data, word = nar(files)
        out += struct.pack("<Q", 1) + data + struct.pack("<Q", 0x4558494e) + word(path)
        out += struct.pack("<Q", len(needs)) + b"".join(word(n) for n in needs) + word("")
        out += struct.pack("<Q", 0)
    return write(name, lzma.compress(out + struct.pack("<Q", 0)))


MENU = ("[Desktop Entry]\nType=Application\nName=Space Game\nExec=/usr/bin/space-game %F\n"
        "TryExec=/usr/bin/space-game\nIcon=/usr/share/pixmaps/space.png\nDBusActivatable=true\n\n"
        "[Desktop Action new]\nName=New\nExec=space-game --new\n").encode()
GAME = {"usr/bin/space-game": (elf(["libgtk-3.so.0", "libown.so.1", "libc.so.6"]), 0o755),
        "usr/lib/space/libown.so.1": elf(["libSDL2-2.0.so.0"], "libown.so.1", ""),
        "usr/share/applications/space-game.desktop": MENU,
        "usr/share/pixmaps/space.png": b"picture"}
CONTROL = ("Package: space-game\nVersion: 1:2.0~rc1-3\nArchitecture: amd64\n"
           "Maintainer: Ada Maker <ada@example.org>\nDepends: libc6 (>= 2.34), libespeak-ng1 | espeak,\n"
           " python3-gi, space-game-sounds, ffmpeg (>= 4), odd-thing:any\nDescription: A game\n"
           " With a longer story.\n")


# ----- what a file is -----

def part_look():
    p = m.look(deb("game.deb", CONTROL, GAME))
    check((p.kind, p.name, p.version, p.about, p.maker) == (
        "deb", "space-game", "1:2.0~rc1-3", "A game", "Ada Maker"), "a .deb says what it is", vars(p))
    check(p.nix_version == "2.0-rc1-3", "its version as Nix can have it", p.nix_version)
    check(["libespeak-ng1", "espeak"] in p.needs and ["space-game-sounds"] in p.needs
          and ["odd-thing"] in p.needs, "and what it needs, one or another", p.needs)
    words = m.about(p)
    check(words.startswith("Install space-game 2.0~rc1-3 for your account? A game. Made by Ada Maker. "
                           "The file is a Debian or Ubuntu package, ") and "ada@" not in words
          and words.endswith(m.NOT_CHECKED), "the question says it, without an e-mail address", words)
    check("in place of 1.0" in m.about(p, {"version": "1.0"}), "or that it takes the place of another")

    sounds = deb("space-game-sounds.deb", "Package: space-game-sounds\nVersion: 1\nArchitecture: all\n",
                 {"usr/share/space/boom.ogg": b"boom"})
    p = m.look(os.path.join(TMP, "files", "game.deb"))
    check([b.path for b in p.beside] == [sounds] and "needs space-game-sounds, which is in the same "
          "folder" in m.about(p), "a package it needs is found beside it", p.beside)

    p = m.look(rpm("game.rpm", [
        (1000, 6, "space-game"), (1001, 6, "2.0"), (1002, 6, "1.fc44"), (1004, 9, ["A game", "Ein Spiel"]),
        (1011, 6, "Fedora"), (1022, 6, "x86_64"), (1044, 6, "space-game-2.0-1.fc44.src.rpm"),
        (1047, 8, ["space-game", "space-game(x86-64)"]),
        (1049, 8, ["libgtk-3.so.0()(64bit)", "rpmlib(CompressedFileNames)", "rtld(GNU_HASH)", "/usr/bin/sox",
                   "(a if b)"])], GAME))
    check((p.kind, p.name, p.version, p.about, p.maker) == (
        "rpm", "space-game", "2.0-1.fc44", "A game", "Fedora"), "an .rpm says what it is", vars(p))
    check(["/usr/bin/sox"] in p.needs and not any("rpmlib" in n[0] for n in p.needs), "and what it needs",
          p.needs)

    info = b"# made\npkgname = space-game\npkgver = 2.0-1\npkgdesc = A game\narch = x86_64\n" \
        b"packager = Ada <ada@example.org>\ndepend = gtk3>=3.20\ndepend = espeak-ng\n"
    p = m.look(packed("game-2.0-1-x86_64.pkg.tar.zst", {".PKGINFO": info, **{
        k: v for k, v in GAME.items()}}, "--zstd", "--format", "ustar"))
    check((p.kind, p.name, p.version, p.maker, p.needs) == (
        "arch", "space-game", "2.0-1", "Ada", [["gtk3"], ["espeak-ng"]]), "an Arch package too", vars(p))

    plist = (b'<?xml version="1.0"?><plist version="1.0"><dict><key>pkgname</key><string>space-game</string>'
             b"<key>version</key><string>2.0_1</string><key>short_desc</key><string>A game</string>"
             b"<key>architecture</key><string>x86_64</string><key>run_depends</key><array>"
             b"<string>gtk+3&gt;=3.0_1</string></array></dict></plist>")
    p = m.look(packed("game.xbps", {"props.plist": plist, "usr/bin/x": b"#!/bin/sh\n"},
                      "--zstd", "--format", "ustar"))
    check((p.kind, p.name, p.version, p.needs) == ("xbps", "space-game", "2.0_1", [["gtk+3"]]),
          "a Void package too", vars(p))

    p = m.look(packed("space-game-2.0-x86_64-1.txz", {
        "install/slack-desc": b"space-game: space-game (A game)\nspace-game:\n",
        "usr/bin/space-game": b"#!/bin/sh\n"}, "--xz", "--format", "ustar"))
    check((p.kind, p.name, p.version, p.about) == ("slackware", "space-game", "2.0", "A game"),
          "a Slackware package too", vars(p))

    a, b = "/nix/store/" + "a" * 32 + "-space-voice-1.4", "/nix/store/" + "b" * 32 + "-lib"
    path = closure("space-voice-1.4-x86_64-linux.nix-closure.xz", [
        (b, {"lib": {"x": b"12345", "y": "x"}}, [b]), (a, {"bin": {"space": b"#!/bin/sh"}}, [b])])
    p = m.look(path)
    check((p.kind, p.name, p.version, p.more) == (
        "closure", "space-voice", "1.4", {"tops": [a], "parts": [b, a]}), "a package for Sona too", vars(p))
    check("administrator" not in m.about(p), "which takes no administrator")
    write("space-voice-1.4-x86_64-linux.store-path.txt", (b + "\n").encode())
    check(m.look(path).more["tops"] == [b], "the list beside it says which of its parts to install")

    recipe = b'{ stdenv }:\n# { config, ... }:\nstdenv.mkDerivation { pname = "space"; version = "3"; }\n'
    p = m.look(write("package.nix", recipe))
    check((p.kind, p.name, p.version) == ("nix", "space", "3"), "a Nix recipe too", vars(p))
    p = m.look(write("flake.nix", b"{ outputs = { self, nixpkgs }: { packages.x86_64-linux.default = "
                     b"nixpkgs.legacyPackages.x86_64-linux.callPackage ./x.nix { }; }; }"))
    check(p.kind == "flake", "and a flake", vars(p))
    p = m.look(write("app.flatpakref", b"[Flatpak Ref]\nName=org.example.Game\nTitle=Space Game\n"
                     b"Url=https://dl.flathub.org/repo/\n"))
    check((p.kind, p.name, p.title) == ("flatpakref", "org.example.Game", "Space Game"),
          "and a Flatpak link", vars(p))

    p = m.look(packed("Space.Game-2.0-linux-x64.tar.gz", {"SpaceGame/SpaceGame": (elf(), 0o755)}))
    check((p.kind, p.version) == ("archive", "2.0"), "and an archive", vars(p))
    with open(os.path.join(TMP, "files", "game.deb"), "rb") as f:
        whole = f.read()
    p = m.look(packed("download.zip", {"read me.txt": b"hello", "game.deb": whole}))
    check((p.kind, p.name) == ("deb", "space-game"), "and a package inside an archive", vars(p))


def part_links():
    """Commands that only a package's setup script makes."""
    words = m._links("""#!/bin/sh
echo "it isn't run
update-alternatives --install /usr/bin/figlet figlet \\
    /usr/bin/figlet-utf8 30 --slave /usr/share/man/man6/figlet.6.gz x /y
update-alternatives --install '/usr/bin/chat' 'chat' '/opt/The Chat/chat' 100 || ln -sf '/opt/The Chat/chat' '/usr/bin/chat'
update-alternatives --install /usr/bin/x-www-browser x-www-browser /usr/bin/chat 40
ln -sf /opt/thing/start.sh /usr/bin/thing; ln -s /opt/thing/b /etc/thing; ln -sf "$HOME/thing" /usr/bin/thing-2
ln -s /opt/thing/--help /usr/bin/--help
""", "thing")
    check(words == {"figlet": "/usr/bin/figlet-utf8", "chat": "/opt/The Chat/chat", "thing": "/opt/thing/start.sh"},
          "links in a setup script are read", words)
    folder = os.path.join(TMP, "links")
    os.makedirs(folder + "/opt/thing")
    with open(folder + "/opt/thing/start.sh", "w") as f:
        f.write("#!/bin/sh\n")
    package = m.Package("/d/thing.deb", "deb", "thing", "1", more={"links": {**words, "gone": "/opt/gone"}})
    check(m._commands(package, folder) == {"thing": "/opt/thing/start.sh"}, "and are commands, when the program is there",
          m._commands(package, folder))


def part_refuse():
    with open(deb("whole.deb", CONTROL, GAME), "rb") as f:
        whole = f.read()
    refused(write("cut.deb", whole[:-200]), "not downloaded to its end")
    refused(write("empty.deb", b""), "empty")
    refused(write("x.deb.part", b"!<arch>"), "still being downloaded")
    refused(deb("arm.deb", CONTROL.replace("amd64", "arm64"), GAME), "another kind of processor", "arm64")
    refused(rpm("game.src.rpm", [(1000, 6, "x"), (1022, 6, "x86_64")], {}, True), "source code")
    refused(write("setup.exe", b"MZ" + b"\0" * 100), "Windows")
    refused(write("setup.run", b"#!/bin/sh\necho"), "installers of their own")
    refused(write("library.a", b"!<arch>\n/               "), "library")
    refused(write("song.mp3", b"ID3" + b"\1" * 400), "not a package")
    refused(packed("phone.apk", {"AndroidManifest.xml": b"x", "classes.dex": b"x"}, "--format", "zip"), "Android")
    refused(packed("alpine.apk", {".SIGN.RSA.x": b"x", ".PKGINFO": b"pkgname = x\n"}, "--gzip", "--format", "ustar"),
            "Alpine")
    refused(write("configuration.nix", b"{ config, pkgs, ... }:\n{ environment.systemPackages = [ "
                  b"(pkgs.writeShellScriptBin \"x\" \"\") ]; }"), "settings")
    data, _ = nar({"bin": {"x": b"1"}})
    refused(write("one.nar.xz", lzma.compress(data)), "single part")
    with open(closure("v.nix-closure.xz", [("/nix/store/" + "a" * 32 + "-v-1", {"x": b"1" * 5000}, [])]), "rb") as f:
        good = lzma.decompress(f.read())
    refused(write("cut.nix-closure", good[:3000]), "not downloaded to its end")


# ----- what it needs -----

def part_elf():
    path = write("program", elf(["libgtk-3.so.0", "libc.so.6"]))
    e = m.elf(path)
    check(e == m.Elf(64, 62, "/lib64/ld-linux-x86-64.so.2", ["libgtk-3.so.0", "libc.so.6"], "", ""),
          "the libraries a program names are read", e)
    e = m.elf(write("library", elf(["libc.so.6"], "libx.so.1", "", 32, 3)))
    check(e == m.Elf(32, 3, "", ["libc.so.6"], "libx.so.1", ""), "a 32-bit library's too", e)
    check(m.elf(write("no", b"\x7fELF" + b"\xff" * 90)) is None, "a damaged one is no program")
    path = write("x", elf(["libx.so.1", "liby.so.2"], asks=[("libx.so.1", "X_1", 0), ("libx.so.1", "X_2", 0), ("liby.so.2", "Y_9", 1)],
                          gives=["Z_1", "Z_2"]))
    e = m.elf(path)
    check(e.asks == {"libx.so.1": {"X_1", "X_2"}} and e.gives == {"Z_1", "Z_2"} and e.needed == ["libx.so.1", "liby.so.2"],
          "and which versions it asks for and has", e)


def part_needs():
    have = json.load(open(os.path.join(m.PARTS, "libraries.json"), encoding="utf-8"))
    lists = [lib for libs in have.values() for lib in libs.split()]
    check(len(lists) == len(set(lists)) > 1000, "every library is in the list once", len(lists))
    names = json.load(open(os.path.join(m.PARTS, "names.json"), encoding="utf-8"))
    check(set(names) == {"programs", "python", "typelibs", "skip"}, "the names have their four parts")
    needs = m.Needs()
    check(needs.library("libgtk-3.so.0") and needs.want["libs"] == ["gtk3"], "GTK's library is gtk3's",
          needs.want)
    needs.library("libSDL2-2.0.so.0", 32)
    check(needs.want["libs32"] == ["SDL2"], "a 32-bit program gets 32-bit libraries", needs.want)
    check(not needs.library("libnothing-has-this.so.9"), "one that nobody has isn't made up")
    for asked in (["libespeak-ng1", "espeak"], ["python3-gi"], ["python3dist(requests)"], ["ffmpeg"],
                  ["/usr/bin/sox"], ["libasound2t64"], ["libc6"], ["debconf"], ["gir1.2-gtk-3.0"],
                  ["libnothing4"], ["odd-thing"], ["libgtk-3.so.0()(64bit)"]):
        needs.ask(asked)
    check(needs.want["programs"] == {"espeak-ng": "libespeak-ng1", "ffmpeg": "ffmpeg", "sox": "sox",
                                     "odd-thing": "odd-thing"}, "programs by their names elsewhere",
          needs.want["programs"])
    check(set(needs.want["python"]) == {"pygobject3", "requests"} and needs.needs_python,
          "and Python's parts", needs.want["python"])
    check("alsa-lib" in needs.want["libs"] and "gtk3" in needs.want["libs"], "and libraries", needs.want["libs"])


def part_nixpkgs():
    there = os.path.join(TMP, "nixpkgs")
    os.makedirs(there)
    asked, real = [], m._nix

    def answer(args, **more):
        asked.append(args[1])
        return subprocess.CompletedProcess(args, 0, json.dumps(
            {"path": there + "-not-there"} if args[1] == "metadata" else {"storePath": there}), "")
    m._nix = answer
    check(m._nixpkgs() == there and asked == ["metadata", "prefetch"], "nixpkgs is a folder that is there", asked)
    m._nix = lambda args, **more: subprocess.CompletedProcess(args, 1, "", "error: no internet")
    try:
        m._nixpkgs()
        check(False, "without one it says so")
    except m.PackageError as e:
        check("Is the internet connected?" in str(e), "without one it says so", e)
    m._nix = real


def part_plan():
    package = m.look(deb("plan.deb", CONTROL, {
        **GAME, "usr/bin/space-tool": (b"#!/usr/bin/env python3\n", 0o755),
        "usr/lib/python3/dist-packages/space/x.cpython-313-x86_64-linux-gnu.so": elf(["libc.so.6"], "", ""),
        "etc/ld.so.conf.d/space.conf": b"/usr/lib/space\n"}))
    folder = os.path.join(TMP, "plan")
    m.unpack(package, folder)
    s = m.plan(package, folder)
    check(s["commands"] == {"space-game": {"run": ["/usr/bin/space-game"]},
                            "space-tool": {"run": ["/usr/bin/space-tool"]}}, "its commands", s["commands"])
    check({"gtk3", "SDL2"} <= set(s["libs"]) and not s["multi"], "the libraries of all its programs", s["libs"])
    check(s["python"] == "python313", "Python in the version its parts are made for", s["python"])
    check(s["env"] == {"PYTHONPATH": "/usr/lib/python3/dist-packages", "LD_LIBRARY_PATH": "/usr/lib/space"},
          "where its own parts are", s["env"])
    check(s["programs"].get("odd-thing") == "odd-thing" and "space-game-sounds" in s["programs"],
          "what it asks for that isn't there is handed on, to be said", s["programs"])

    # What older windows need to be read by a screen reader.
    def put(path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, 0o755)
    old = os.path.join(TMP, "old")
    put(old + "/usr/bin/scan", elf(["libgtk-x11-2.0.so.0", "libc.so.6"]))
    s = m.plan(m.Package("/d/scan.deb", "deb", "scan", "1"), old)
    check(s["wished"] == ["libgail-common"] and s["silent"] == ["GTK 2"] and s["env"]["GTK_MODULES"] == "gail:atk-bridge"
          and s["env"]["GTK_PATH"].startswith("/usr/lib/gtk-2.0"), "a GTK 2 program tells a screen reader what it shows", s["env"])
    for libs, kinds in ((["libfltk.so.1.3"], ["FLTK"]), (["libtk8.6.so"], ["Tk"]), (["libfltk.so.1.3", "libgtk-3.so.0"], [])):
        put(old + "/usr/bin/scan", elf([*libs, "libc.so.6"]))
        s = m.plan(m.Package("/d/scan.deb", "deb", "scan", "1"), old)
        check(s["silent"] == kinds, "windows that tell a screen reader nothing are known", (libs, s["silent"]))
    put(old + "/usr/bin/scan", b"#!/bin/sh\nexec wish\n")
    for asks, kinds in (("tk", ["Tk"]), ("python3-tk", ["Tk"]), ("tk-things", []), ("libc6", [])):
        s = m.plan(m.Package("/d/scan.deb", "deb", "scan", "1", needs=[[asks]]), old)
        check(s["silent"] == kinds, "also by what the package asks for", (asks, s["silent"]))
    words = m.problem(m.Made(m.Package("/d/scan.deb", "deb", "scan", "1"), [], {"commands": ["scan"], "silent": ["Tk"]}))
    check("makes its windows with Tk" in words and "Install it anyway?" in words, "and that is asked about", words)
    java = os.path.join(TMP, "java")
    put(java + "/usr/bin/edit", b"#!/bin/sh\njava -jar /usr/share/edit.jar\n")
    package = m.Package("/d/edit.deb", "deb", "edit", "1", needs=[["default-jre", "java8-runtime"]])
    s = m.plan(package, java)
    check(s["wished"] == ["libatk-wrapper-java-jni"] and "JAVA_TOOL_OPTIONS" not in s["env"], "a Java program wants its bridge", s)
    package.needs = [["default-jre-headless"]]
    check(m.plan(package, java)["wished"] == [], "and one without windows doesn't")
    for more, wishes in (("", []), (" java.management", ["libatk-wrapper-java-jni"])):
        put(java + "/opt/edit/jre/lib/server/libjvm.so", elf(["libc.so.6"], "libjvm.so", ""))
        put(java + "/opt/edit/jre/release", f'JAVA_VERSION="21"\nMODULES="java.base java.desktop{more}"\n'.encode())
        s = m.plan(package, java)
        check(s["wished"] == wishes and s["silent"] == ["Java"], "a Java of its own: only one that the bridge works with", (more, s))
    put(java + "/usr/share/java/java-atk-wrapper.jar", b"x")
    put(java + "/usr/lib/x86_64-linux-gnu/jni/libatk-wrapper.so", elf(["libc.so.6"], "libatk-wrapper.so", ""))
    package.needs = [["default-jre"]]
    s = m.plan(package, java)
    check(s["wished"] == s["silent"] == [] and {"xprop", "dbus"} <= set(s["programs"])
          and "path=/usr/lib/x86_64-linux-gnu/jni" in s["env"]["JAVA_TOOL_OPTIONS"], "which is used when it is there", s)

    package = m.look(packed("many-1.0.tar.gz", {"many/server": (elf(), 0o755), "many/client": (elf(), 0o755),
                                               "many/uninstall": (elf(), 0o755)}))
    folder = os.path.join(TMP, "many")
    m.unpack(package, folder)
    check(m.plan(package, folder) is None and sorted(w for _, w in package.choices) == ["client", "server"],
          "an archive with two programs is asked about", package.choices)
    package.choice = "/opt/many/client"
    s = m.plan(package, folder)
    start = {"run": ["./client"], "in": "/opt/many"}
    check(s["commands"] == {"many": start, "client": start} and s["writable"] == "/opt/many",
          "and starts the one chosen, in its own folder", s)
    package = m.look(packed("source-1.0.tar.gz", {"source-1.0/configure": (b"#!/bin/sh\n", 0o755),
                                                  "source-1.0/main.c": b"int"}))
    folder = os.path.join(TMP, "source")
    m.unpack(package, folder)
    package.more["source"] = True
    os.remove(os.path.join(folder, "opt", "source", "configure"))
    try:
        m.plan(package, folder)
        check(False, "source code is refused")
    except m.PackageError as e:
        check("source code" in str(e), "source code is refused", e)


# ----- what Nix's builds do with it (links: Linux only) -----

def built(package, sub="x"):
    """What make() has Nix do, done here: (spec, tree, root, out)."""
    base = os.path.join(TMP, "built-" + sub)
    tree, root, out = (os.path.join(base, n) for n in ("tree", "root", "out"))
    m.unpack(package, tree)
    s = m.plan(package, tree)
    os.makedirs(os.path.join(root, "usr", "lib64"))
    os.makedirs(os.path.join(root, "usr", "bin"))
    os.symlink("/usr/lib64", os.path.join(root, "usr", "lib"))
    os.symlink("/usr/bin", os.path.join(root, "bin"))
    for lib in ("libgtk-3.so.0", "libc.so.6"):
        with open(os.path.join(root, "usr", "lib64", lib), "wb") as f:
            f.write(elf([], lib, ""))
    # A file with the right name that has another one written in it, by which
    # Linux looks for it: not there.
    with open(os.path.join(root, "usr", "lib64", "libSDL2-2.0.so.0"), "wb") as f:
        f.write(elf([], "libSDL2-other.so.0", ""))
    spec = os.path.join(base, "spec.json")
    with open(spec, "w") as f:
        json.dump(s, f)
    m.merge(tree, root, *([s["writable"]] if s["writable"] else []))
    os.environ["unknown"] = "odd-thing"
    m.finish(spec, tree, "/run-it", root, "/bin/sh", out)
    with open(os.path.join(out, "share", "sona-package", package.ident + ".json")) as f:
        return s, tree, root, out, json.load(f)


def text(*path):
    with open(os.path.join(*path), encoding="utf-8") as f:
        return f.read()


def part_build():
    package = m.look(deb("build.deb", CONTROL, {
        **GAME, "opt/Space Game/start": (b"#!/bin/sh\n", 0o755), "usr/bin/space": "-> /opt/Space Game/start",
        "usr/bin/broken": "-> /etc/alternatives/nothing",
        "usr/share/icons/hicolor/48x48/apps/space.png": b"p", "usr/share/icons/hicolor/icon-theme.cache": b"c",
        "etc/space.conf": b"x", "lib/systemd/system/space.service": b"[Unit]\n"}))
    s, tree, root, out, report = built(package)
    check(sorted(s["commands"]) == ["space", "space-game"], "a command that is a broken link is left out",
          s["commands"])
    check(text(out, "bin", "space-game") == "#!/bin/sh\nexec /run-it /usr/bin/space-game \"$@\"\n"
          and os.access(os.path.join(out, "bin", "space-game"), os.X_OK), "a command goes through the runner")
    menu = text(out, "share", "applications", "space-game.desktop")
    check(f"Exec={out}/bin/space-game %F" in menu and f"Exec={out}/bin/space-game --new" in menu
          and "TryExec" not in menu and f"Icon={tree}/usr/share/pixmaps/space.png" in menu
          and "DBusActivatable=false" in menu, "and so do its menu entries", menu)
    icons = os.path.join(out, "share", "icons", "hicolor")
    check(os.path.exists(os.path.join(icons, "48x48", "apps", "space.png"))
          and not os.path.exists(os.path.join(icons, "icon-theme.cache")), "its icons, without the made list")
    check(os.readlink(os.path.join(root, "usr", "bin", "space-game")) == f"{tree}/usr/bin/space-game"
          and os.path.exists(os.path.join(root, "usr", "lib64", "space", "libown.so.1"))
          and os.path.exists(os.path.join(root, "etc", "space.conf"))
          and os.path.exists(os.path.join(root, "opt", "Space Game", "start"))
          and os.path.exists(os.path.join(root, "usr", "lib64", "systemd", "system", "space.service")),
          "its files are where other Linuxes have them")
    check(report["menu"][0][0] == "Space Game" and report["missing"] == ["libSDL2-2.0.so.0"]
          and report["unknown"] == ["odd-thing"] and report["services"], "the report has what is missing", report)
    made = m.Made(package, [out], report)
    check("libSDL2-2.0.so.0, which NixOS doesn't have" in m.problem(made) and "AppImage" in m.problem(made),
          "which is asked about", m.problem(made))
    package.needs.append(["libsdl2-2.0-0"])
    check("Better: download libsdl2-2.0-0 and space-game-sounds from" in m.problem(made), "with the package that has it", m.problem(made))
    check(any("service" in n for n in m.notes(made)) and any("odd-thing" in n for n in m.notes(made)),
          "and the rest is told", m.notes(made))


def part_versions():
    """A library that NixOS has too, but without the version of its parts
    that the program asks for."""
    store, tree, root = (os.path.join(TMP, "versions", n) for n in ("store", "tree", "root"))
    for folder in (store, tree + "/usr/bin", tree + "/usr/lib", root + "/usr/lib64"):
        os.makedirs(folder)

    def put(path, data):
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, 0o755)
    libs = {"libnew.so.1": ["N_1", "N_2"], "libold.so.1": ["O_1"], "libplain.so.1": [], "libc.so.6": ["GLIBC_2.4"]}
    for lib, gives in libs.items():
        put(os.path.join(store, lib), elf(soname=lib, interpreter="", gives=gives))
        os.symlink(os.path.join(store, lib), os.path.join(root, "usr/lib64", lib))
    wants = [("libnew.so.1", "N_2", 0), ("libold.so.1", "O_2", 0), ("libplain.so.1", "P_1", 0), ("libc.so.6", "GLIBC_2.4", 0)]
    put(tree + "/usr/bin/tool", elf([w[0] for w in wants], asks=wants))
    check(m._missing(tree, root) == (["libold.so.1"], ["libold.so.1"]), "one without the version that is asked for is missing",
          m._missing(tree, root))
    put(tree + "/usr/lib/libold.so.1", elf(soname="libold.so.1", interpreter="", gives=["O_1", "O_2"]))
    m.names(tree, root, "patchelf")
    check(os.readlink(root + "/usr/lib64/libold.so.1") == tree + "/usr/lib/libold.so.1"
          and os.readlink(root + "/usr/lib64/libnew.so.1") == store + "/libnew.so.1" and m._missing(tree, root) == ([], []),
          "the package's own takes its place, and only its", os.listdir(root + "/usr/lib64"))
    put(tree + "/usr/bin/tool", elf(["libc.so.6"], asks=[("libc.so.6", "GLIBC_9.9", 0)]))
    package = m.Package("/d/tool.deb", "deb", "tool", "1", needs=[["libc6"]])
    words = m.problem(m.Made(package, [], {"missing": m._missing(tree, root)[0]}))
    check("made for a newer Linux" in words and m._where(package, ["libc.so.6"]) == [],
          "a newer basic library is said, and never taken from elsewhere", words)
    package.needs = [["libcurl3t64-gnutls"], ["libboost-filesystem1.83.0"], ["libsdl2-2.0-0"], ["libx1-data"],
                     ["libicu76"], ["libicu-dev"]]
    asked = m._where(package, ["libcurl-gnutls.so.4", "libboost_filesystem.so.1.83.0", "libSDL2-2.0.so.0", "libx.so.1",
                                "libicui18n.so.76", "libicui18n.so.78"])
    check(asked == ["libcurl3t64-gnutls", "libboost-filesystem1.83.0", "libsdl2-2.0-0", "libicu76"], "which package has a library", asked)


def part_copies():
    """Debian's and Fedora's programs keep a copy of some of a library's
    data, and NixOS's Qt doesn't look at it: such a program ends at once."""
    tree, root = (os.path.join(TMP, "copies", n) for n in ("tree", "root"))
    theirs, ours = tree + "/usr/lib/x86_64-linux-gnu/", root + "/usr/lib64/"
    for folder in (tree + "/usr/bin", theirs, ours):
        os.makedirs(folder)

    def put(path, *args, **more):
        with open(path, "wb") as f:
            f.write(elf(*args, **more))
        os.chmod(path, 0o755)
    app, table = "_ZN16QCoreApplication4selfE", "_ZTV10wxTextCtrl"
    data = {app: 8, **{f"qt_{n}": 4 for n in range(12)}}
    qt = ["libQt6Core.so.6", "libQt6Svg.so.6", "libbuilt-on-qt.so.1"]

    def nixos(looks=(), size=2808):
        put(ours + qt[0], soname=qt[0], interpreter="", offers=data, looks=looks)
        put(ours + qt[1], [qt[0]], soname=qt[1], interpreter="")
        put(ours + qt[2], [qt[0]], soname=qt[2], interpreter="")
        put(ours + "libwx_core.so.0", soname="libwx_core.so.0", interpreter="", offers={table: size, "a": 1}, looks=["a"])
        put(ours + "libsmall.so.1", soname="libsmall.so.1", interpreter="", offers={"small_version": 4})
    nixos()
    put(tree + "/usr/bin/pad", [*qt, "libsmall.so.1", "libwx_core.so.0"], copies={app: 8, "small_version": 4, table: 2808})
    check(m.shared_data(tree + "/usr/bin/pad")[0] == {app: 8, "small_version": 4, table: 2808}, "what a program keeps a copy of",
          m.shared_data(tree + "/usr/bin/pad"))
    check(m._missing(tree, root) == (sorted(qt), sorted(qt)),
          "a Qt that doesn't look at the program's copy won't do, nor any other part of it", m._missing(tree, root))
    package = m.Package("/d/pad.rpm", "rpm", "pad", "1")
    words = m.problem(m.Made(package, [], {"missing": qt[:2], "unfit": qt[:2]}))
    check(words.startswith("pad only works with Qt 6 as the Linux has it that the program was made for,")
          and "Debian and Ubuntu Programs" in words, "and that is said", words)
    m.shared_data.cache_clear()
    nixos(looks=[app])
    check(m._missing(tree, root) == ([], []), "one that looks at it does", m._missing(tree, root))
    m.shared_data.cache_clear()
    nixos(looks=[app], size=2824)
    check(m._missing(tree, root) == (["libwx_core.so.0"],) * 2, "a class of another size is of another build", m._missing(tree, root))
    m.shared_data.cache_clear()
    nixos()
    put(theirs + qt[0], soname=qt[0], interpreter="", offers=data, looks=[app])
    m.names(tree, root, "patchelf")
    check(os.readlink(ours + qt[0]) == theirs + qt[0] and not os.path.islink(ours + qt[1]),
          "the one of its own Linux takes the place of NixOS's", os.listdir(ours))
    check(m._missing(tree, root)[0] == sorted(qt[1:]), "and then all of Qt has to come from there", m._missing(tree, root))
    put(theirs + qt[1], [qt[0]], soname=qt[1], interpreter="")
    put(theirs + qt[2], [qt[0]], soname=qt[2], interpreter="")
    m.names(tree, root, "patchelf")
    check(m._missing(tree, root) == ([], []), "with all of it, nothing is missing", m._missing(tree, root))
    package = m.Package("/d/pad.deb", "deb", "pad", "1", needs=[["libwxbase3.2-1t64"], ["libwxgtk3.2-1t64"], ["libqt6core6t64"]])
    asked = m._where(package, ["libwx_baseu-3.2.so.0", "libwx_gtk3u_core-3.2.so.0", "libQt6Core.so.6"])
    check(asked == ["libwxbase3.2-1t64", "libwxgtk3.2-1t64", "libqt6core6t64"], "the packages that have them", asked)
    plan = m.plan(m.Package("/d/pad.deb", "deb", "pad", "1"), tree)
    os.remove(theirs + qt[1])
    again = m.plan(m.Package("/d/pad.deb", "deb", "pad", "1"), tree)
    check(plan["absent"] == ["libsmall.so.1", "libwx_core.so.0"] and again["absent"] == [qt[1], *plan["absent"]],
          "a part of a Qt that came along isn't taken from NixOS", (plan["absent"], again["absent"]))


def part_voices():
    package = m.look(deb("voice.deb", "Package: speech-dispatcher-space\nVersion: 1\nArchitecture: amd64\n", {
        "usr/lib/speech-dispatcher-modules/sd_space": (elf(["libc.so.6"]), 0o755),
        "etc/speech-dispatcher/modules/space.conf": b"SpaceVoice 1\n",
        "usr/lib/speech-dispatcher-modules/sd_bare": (elf(["libc.so.6"]), 0o755),
        # A name that would write a line of its own into the settings.
        "usr/lib/speech-dispatcher-modules/sd_x\nDefaultModule evil #": (elf(["libc.so.6"]), 0o755),
        "etc/speech-dispatcher/modules/x\nDefaultModule evil #.conf": b"",
        "etc/speech-dispatcher/modules/old-generic.conf": b"GenericExecuteSynth \"old\"\n"}))
    _, _, _, out, report = built(package, "voice")
    check(report["voices"] == ["bare", "old", "space"] and "without settings" in text(
        out, "etc", "speech-dispatcher", "modules", "bare.conf"), "a package's speech engines are found", report)
    engine = text(out, "libexec", "speech-dispatcher-modules", "sd_space")
    check("exec /run-it /usr/lib/speech-dispatcher-modules/sd_space \"$@\"" in engine, "each runs through the runner",
          engine)
    check("/usr/libexec/speech-dispatcher-modules/sd_generic" in text(
        out, "libexec", "speech-dispatcher-modules", "sd_old"), "one with settings only through the generic one")

    class Manager:
        SPEECHD_OWN_MODULES = os.path.join(TMP, "modules")
        SPEECHD_OWN_BINARIES = os.path.join(TMP, "binaries")
        SPEECHD_SYSTEM = 'AddModule "openevv" "sd_openevv" "openevv.conf"\nAddModule "space" "sd_space" ""\n'
        read = staticmethod(lambda path: path)
        told = []
        speechd_refresh = staticmethod(lambda: Manager.told.append("refresh"))
        speechd_reload_changed = staticmethod(lambda first: Manager.told.append("reload"))
        speechd_forget = staticmethod(lambda names: Manager.told.append(["forget", *sorted(names)]))
    m.manager = Manager
    os.makedirs(Manager.SPEECHD_OWN_MODULES)
    mine = os.path.join(Manager.SPEECHD_OWN_MODULES, "old.conf")
    with open(mine, "w") as f:
        f.write("mine")
    words = m.add(m.Made(package, [out], report))
    check(sorted(os.listdir(Manager.SPEECHD_OWN_MODULES)) == [
        "bare.conf", "old-2.conf", "old.conf", "space-2.conf"]
          and text(mine) == "mine", "engines of the same name that Sona or the person has stay", words)
    check("exec " in text(Manager.SPEECHD_OWN_BINARIES, "sd_space-2") and Manager.told == ["refresh", "reload"]
          and "choose the engine bare, old-2 and space-2" in words, "the new ones are there for every screen reader", words)
    with open(os.path.join(Manager.SPEECHD_OWN_MODULES, "old-2.conf"), "w") as f:
        f.write("changed")
    m.add(m.Made(package, [out], report))
    check(text(Manager.SPEECHD_OWN_MODULES, "old-2.conf") == "changed" and len(os.listdir(
        Manager.SPEECHD_OWN_MODULES)) == 4, "installed again they have the same names, and the person's settings")
    m.remove("speech-dispatcher-space")
    check(["forget", "bare", "old-2", "space-2"] in Manager.told, "one that was the default isn't any more", Manager.told)
    check(os.listdir(Manager.SPEECHD_OWN_MODULES) == ["old.conf"] and not os.listdir(Manager.SPEECHD_OWN_BINARIES),
          "and removing takes only that one away")
    m.manager = None


def part_appimage():
    files = {"AppRun": (b"#!/bin/sh\n", 0o755), "space.desktop": MENU.replace(b"[Desktop Action", b"X-AppImage-Version=2.5\n[Desktop Action", 1).replace(
        b"DBusActivatable=true\n\n", b"DBusActivatable=true\nX-AppImage-Version=2.5\n\n"),
        "space.png": b"p", "usr/bin/space": (elf(["libc.so.6"]), 0o755)}
    package = m.look(appimage("Space-Game-2.4-x86_64.AppImage", files))
    check((package.kind, package.title, package.version, package.ident) == (
        "appimage", "Space Game", "2.5", "space-game"), "an AppImage says what it is", vars(package))
    refused(appimage("Arm-1.0.AppImage", files, machine=183), "another kind of processor")
    s, tree, root, out, report = built(package, "appimage")
    check(s["commands"] == {"space-game": {"run": ["/opt/space-game/AppRun"]}}
          and s["env"]["APPDIR"] == "/opt/space-game", "it starts by its AppRun", s)
    menu = text(out, "share", "applications", "space.desktop")
    check(f"Exec={out}/bin/space-game %F" in menu and f"Exec={out}/bin/space-game --new" in menu,
          "its menu entry too", menu)
    check(report["missing"] == [] and m.problem(m.Made(package, [out], report)) == "", "nothing is missing", report)


def part_snap():
    yaml = (b"name: space-game\nversion: 2\nsummary: A game\narchitectures: [amd64]\napps:\n"
            b"  space-game:\n    command: bin/go --full\n    command-chain: [snap/chain]\n"
            b"    environment: {MODE: '$SNAP/x\"y'}\n  tool: {command: bin/tool}\n  server: {command: x, daemon: simple}\n")
    package = m.look(write("space.snap", squash({
        "meta/snap.yaml": yaml, "bin/go": (elf(["libc.so.6"]), 0o755), "bin/tool": (b"#!/bin/sh\n", 0o755),
        "meta/gui/space-game.desktop": MENU.replace(b"/usr/bin/space-game", b"space-game")})))
    check((package.kind, package.name, package.version) == ("snap", "space-game", "2"), "a snap says what it is",
          vars(package))
    s, tree, root, out, report = built(package, "snap")
    home = "/snap/space-game/current"
    check({n: c["run"] for n, c in s["commands"].items()} == {
        "space-game": [home + "/snap/chain", home + "/bin/go", "--full"], "space-game.tool": [home + "/bin/tool"]},
          "its commands, without the service", s["commands"])
    check('export MODE="$SNAP/x\\"y"' in text(out, "bin", "space-game"), "with their environment",
          text(out, "bin", "space-game"))
    check(f"Exec={out}/bin/space-game %F" in text(out, "share", "applications", "space-game.desktop"),
          "and its menu entry")


def part_archive():
    files = {"Space/space": (elf(["libc.so.6"]), 0o755), "Space/data/big": b"1" * (9 * 10 ** 6),
             "Space/settings.ini": b"sound=1\n", "Space/old.txt": b"old"}
    package = m.look(packed("space-1.0.tar.gz", files))
    s, tree, root, out, report = built(package, "archive")
    check(os.listdir(os.path.join(root, "opt", "space")) == [], "the folder it runs in is for its own copy")
    check("env -C /opt/space ./space" in text(out, "bin", "space") and report["menu"][0][0] == "space",
          "it runs in its own folder, and has a menu entry", report)
    mine = m.own_folder("space")
    m.own(tree + "/opt/space", mine)
    files_there = os.path.join(mine, "files")
    check(text(files_there, "settings.ini") == "sound=1\n" and os.path.islink(os.path.join(files_there, "data", "big"))
          and os.access(os.path.join(files_there, "space"), os.X_OK), "the copy has everything")
    for name, words in (("settings.ini", "sound=0\n"), ("score", "9000")):
        with open(os.path.join(files_there, name), "w") as f:
            f.write(words)
    files.pop("Space/old.txt")
    package = m.look(packed("space-2.0.tar.gz", {**files, "Space/new.txt": b"new"}))
    _, tree2, *_ = built(package, "archive2")
    m.own(tree2 + "/opt/space", mine)
    check(sorted(os.listdir(files_there)) == ["data", "new.txt", "score", "settings.ini", "space"]
          and text(files_there, "settings.ini") == "sound=0\n" and text(mine, "from") == tree2 + "/opt/space\n",
          "a new version keeps what was saved and changed", os.listdir(files_there))
    words = m._take_own_away("space")
    check(sorted(os.listdir(files_there)) == ["score", "settings.ini"] and files_there in words,
          "removing keeps only that, and says where it is", words)
    with open(os.path.join(files_there, "space" + m.HALF), "w") as f:
        f.write("cut off")
    check(not os.path.exists(os.path.join(mine, "from")), "then installing it again fills the folder again")
    m.own(tree2 + "/opt/space", mine)
    check(sorted(os.listdir(files_there)) == ["data", "new.txt", "score", "settings.ini", "space"],
          "without what was cut off", os.listdir(files_there))


# ----- installing and removing -----

PROFILE = {}


def stand_in(args, **more):
    """nix profile, with PROFILE in place of a real one."""
    class Done:
        returncode, stdout, stderr = 0, "", ""
    words = [a for a in args if not a.startswith("--")]
    if words[:2] == ["profile", "list"]:
        Done.stdout = json.dumps({"elements": {n: {"storePaths": p} for n, p in PROFILE.items()}})
    elif words[:2] == ["profile", "add"]:
        paths = [w for w in words[2:] if w.startswith("/")]
        if any("bad" in p for p in paths):
            Done.returncode, Done.stderr = 1, "error: it is bad"
        elif any("clash" in p for p in paths) and "7" not in words:
            Done.returncode = 1
            Done.stderr = ("error: An existing package already provides the following file:\n  x\nThis is the "
                           "conflicting file from the new package:\n  y\n  nix profile remove firefox\n")
        else:
            PROFILE[os.path.basename(paths[0])] = paths
    elif words[:2] == ["profile", "remove"]:
        PROFILE.pop(words[2])
    return Done


def part_install():
    def made(path, version, **report):
        return m.Made(m.Package("/d/space.deb", "deb", "space", version), [path], report)
    words = m.add(made("/nix/store/1-space", "1", commands=["space"], menu=[["Space Game", "/x.desktop"]]))
    check(words == "Installed space for your account. It is in the menu as Space Game.", "it is installed", words)
    words = m.add(made("/nix/store/2-space", "2", commands=["space", "tool"]))
    check(list(PROFILE.values()) == [["/nix/store/2-space"]] and m.installed()["space"]["version"] == "2"
          and "In a terminal, type space or tool." in words, "a new one takes its place", PROFILE)
    try:
        m.add(made("/nix/store/3-bad", "3"))
        check(False, "one that can't be installed is an error")
    except m.PackageError as e:
        check("it is bad" in str(e) and list(PROFILE.values()) == [["/nix/store/2-space"]]
              and m.installed()["space"]["version"] == "2", "one that can't be leaves the old one", PROFILE)
    words = m.add(made("/nix/store/4-clash", "4"))
    check("firefox has some files of the same name" in words, "a file that another program has too is no obstacle",
          words)
    check(m.rows()[0] == ("space", "space 4, from a Debian or Ubuntu package"), "it is in the list", m.rows())
    check("Version: 4" in m.details("space", m.remembered()["space"]), "with its details")
    PROFILE["other"] = ["/nix/store/9-other"]
    check(m.remove("space") == "Removed space." and PROFILE == {"other": ["/nix/store/9-other"]}
          and m.installed() == {}, "removing takes only that one", PROFILE)
    m.add(made("/nix/store/5-space", "5"))
    good, m._nix = m._nix, lambda args, **more: subprocess.CompletedProcess(args, 1, "", "error: no")
    try:
        m.remove("space")
        check(False, "when Nix doesn't answer, nothing is forgotten")
    except m.PackageError as e:
        check("space" in m.remembered() and "nothing was changed" in str(e),
              "when Nix doesn't answer, nothing is forgotten", e)
    m._nix = good
    with m._busy:
        seen, rest = [], dict(PROFILE)
        PROFILE.clear()
        other = threading.Thread(target=lambda: seen.append(m.installed()))
        other.start()
        other.join()
        PROFILE.update(rest)
    check("space" in seen[0] and "space" in m.remembered(), "nor while another one is being installed", seen)
    PROFILE.clear()
    check(m.installed() == {} and m.remembered() == {}, "one removed some other way is forgotten")
    try:
        m.remove("space")
        check(False, "one that isn't there can't be removed")
    except m.PackageError as e:
        check("isn't installed" in str(e), "one that isn't there can't be removed", e)


def part_nix():
    """What nix build says, and which of it is the package."""
    class Manager:
        nixpkgs_ref = staticmethod(lambda: "path:/nixpkgs")
        Progress = staticmethod(lambda note: note)
        download_words = staticmethod(lambda: "")
        said = []

        @staticmethod
        def run_nix(cmd, note, timeout):
            for line in Manager.said:
                note(line)
            return True
    store = "/nix/store/" + "a" * 32
    Manager.said = ["this derivation will be built:", f"  {store}-greeting.drv", "these 2 paths will be fetched:",
                    f"  {store}-gcc-16", f"building '{store}-greeting.drv'...", f"{store}-greeting"]
    m.manager = Manager
    got = m._build([], lambda line: None)
    m.manager = None
    check(got == [f"{store}-greeting"], "only what was built is installed, not what it was built with", got)
    project = packed("project.tar.gz", {"README": b"x", "proj/package.nix": b"{ stdenv }: stdenv.mkDerivation { }"})
    given = []
    real, m._build, m._nixpkgs = m._build, lambda args, log: given.extend(args) or ["/nix/store/x"], lambda: "/nixpkgs"
    try:
        m.make(m.look(project))
        check(given[-1].endswith("/proj/package.nix"), "a recipe beside a README is found", given)
        check("restrict-eval" in given and "recipe=" + os.path.dirname(given[-1]) in given,
              "it gets to read its own folder only", given)
        home = os.environ["HOME"]
        with open(os.path.join(os.environ["XDG_CONFIG_HOME"], "user-dirs.dirs"), "w") as f:
            f.write('XDG_DOWNLOAD_DIR="$HOME/Descargas"\n')
        os.makedirs(os.path.join(home, "Descargas"))
        for name, words in (("flake.nix", "{ outputs = _: { x = mkDerivation { }; }; }"),
                            ("one.nix", "{ stdenv }: stdenv.mkDerivation { }")):
            with open(os.path.join(home, "Descargas", name), "w") as f:
                f.write(words)
            del given[:]
            m.make(m.look(os.path.join(home, "Descargas", name)))
            check("Descargas" not in " ".join(given), "one in a folder for downloads is taken out of it", given)
            check(("--impure" in given) == (name == "one.nix"), "a flake sees nothing else of the computer", given)
    finally:
        m._build = real


def part_hostile():
    """Files made to do harm."""
    here = os.getcwd()
    os.chdir(TMP)
    bad = tar({"--use-compress-program=sh -c 'echo > hacked' x.deb": b"x"})
    try:
        m.look(write("option.tar.gz", bad))
    except m.PackageError:
        pass
    check(not os.path.exists("hacked"), "a name in an archive is never an option of a program")
    os.chdir(here)
    with open(deb("inner.deb", CONTROL, GAME), "rb") as f:
        whole = f.read()
    package = m.look(packed("game.zip", {"Game [1.2].deb": whole, "README": b"x"}, "--format", "zip"))
    check(package.kind == "deb" and package.name == "space-game", "and a name with [ in it is found", vars(package))
    outside = os.path.join(TMP, "outside")
    os.makedirs(outside)
    with open(os.path.join(outside, "x.deb"), "wb") as f:
        f.write(whole)
    try:
        package = m.look(write("link.tar.gz", tar({"x.deb": "-> " + os.path.join(outside, "x.deb")})))
        check(package.kind != "deb", "a link to a file outside is not followed", vars(package))
    except m.PackageError:
        check(True, "a link to a file outside is not followed")
    refused(write("loop.deb", b"!<arch>\n" + f"{'debian-binary':<16}{0:<12}{0:<6}{0:<6}{100644:<8}{-60:<10}`\n".encode()
                  + b"\0" * 100), "not downloaded to its end")
    for name in ("../../evil", "/evil", "a b", "x\n"):
        yaml = json.dumps({"name": name, "version": "1", "apps": {}}).encode()
        refused(write("evil.snap", squash({"meta/snap.yaml": yaml})), "damaged")
    package = m.look(packed("evil-1.0-x86_64-1.txz", {
        "usr/x": "-> " + outside, "usr/bin/a": (b"#!/bin/sh\n", 0o755), "install/slack-desc": b"evil: evil (x)\n",
        "install/doinst.sh": b"( cd usr/x ; ln -sf T evil.desktop )\n( cd usr/bin ; ln -sf a b )\n"}, "--xz"))
    tree = os.path.join(TMP, "slack")
    m.unpack(package, tree)
    check(os.listdir(outside) == ["x.deb"] and os.path.islink(os.path.join(tree, "usr", "bin", "b")),
          "a package's setup script makes no link outside of it", os.listdir(outside))
    pipe = os.path.join(TMP, "pipe")
    os.mkfifo(pipe)
    os.symlink("/dev/zero", pipe + "-link")
    for path in (pipe, pipe + "-link", "/dev/zero"):
        try:
            m._small(path)
            check(False, "only real files are read", path)
        except OSError:
            check(True, "only real files are read")
    tree = os.path.join(TMP, "tree")
    os.makedirs(os.path.join(tree, "usr"))
    with open(os.path.join(tree, "usr", "in"), "w") as f:
        f.write("in")
    os.symlink("/usr/in", os.path.join(tree, "good"))
    os.symlink("../../outside/x.deb", os.path.join(tree, "usr", "bad"))
    check(m._small(m._inside(tree, os.path.join(tree, "good"))) == "in", "a link in the package is followed")
    try:
        m._inside(tree, os.path.join(tree, "usr", "bad"))
        check(False, "one that leads out of it isn't")
    except OSError:
        check(True, "one that leads out of it isn't")
    for name, files in (("self", {"usr/bin/x": b"x", "opt/self": "-> " + outside}),
                        ("top", {"usr": "-> " + outside, "etc/x": b"x"}),
                        ("conf", {"usr/bin/x": b"x", "etc/ld.so.conf.d": "-> " + outside})):
        package = m.look(packed(f"{name}-1.0.tar.gz", files))
        folder = os.path.join(TMP, "leads-" + name)
        m.unpack(package, folder)
        try:
            m.plan(package, folder)
            check(False, "a folder that is a link out of the package is refused", name)
        except m.PackageError as e:
            check("leads out" in str(e), "a folder that is a link out of the package is refused", e)
    with open(deb("whole.deb", CONTROL, GAME), "rb") as f:
        samples = {"deb": f.read()}
    with open(rpm("whole.rpm", [(1000, 6, "x"), (1001, 6, "1"), (1002, 6, "1"), (1022, 6, "x86_64"),
                                (1044, 6, "x.src.rpm")], GAME), "rb") as f:
        samples["rpm"] = f.read()
    with open(closure("v.nix-closure.xz", [("/nix/store/" + "a" * 32 + "-v-1", {"x": b"1" * 500}, [])]), "rb") as f:
        samples["nix-closure"] = lzma.decompress(f.read())
    odd = []
    for kind, data in samples.items():
        for i in range(40):
            at = (i * 7919) % min(len(data), 1200)
            broken = data[:at] + bytes([data[at] ^ 0xff]) + data[at + 1:] if i % 2 else data[:max(at, 1)]
            try:
                m.look(write(f"broken.{kind}", broken))
            except m.PackageError:
                pass
            except Exception as e:  # noqa: BLE001
                odd.append((kind, i, repr(e)))
    check(not odd, "a damaged file is refused in words", odd[:5])


def part_hidden():
    """Commands that Sona has too."""
    system = os.path.join(TMP, "system")
    was = dict(os.environ)
    os.environ["PATH"] = os.pathsep.join(["/run/wrappers/bin", "/somewhere/sw/bin/", m._home(".nix-profile", "bin"), "here/bin",
                                          "/nix/store/abc-python3/bin", "/opt/thing"])
    os.environ["XDG_DATA_DIRS"] = os.pathsep.join([m._home(".nix-profile", "share"), "/somewhere/sw/share", "/other/share"])
    got = m._systems()
    os.environ.clear()
    os.environ.update(was)
    check(got == ["/run/wrappers", "/somewhere/sw", "/other"], "where Sona's own programs are, wherever that is", got)
    m._systems = lambda: [system]
    for name in ("bin/tool", "bin/space-game", "bin/sona", "bin/linda", "share/applications/sona-manager.desktop",
                 "share/applications/space-game.desktop", "etc/xdg/autostart/sona-menu.desktop",
                 "share/dbus-1/services/org.a11y.Bus.service"):
        os.makedirs(os.path.dirname(os.path.join(system, name)), exist_ok=True)
        open(os.path.join(system, name), "w").close()
    script = (b"#!/bin/sh\n", 0o755)
    entry = b"[Desktop Entry]\nType=Application\nName=Mine\nExec=new\nHidden=true\n"
    package = m.look(deb("hidden.deb", CONTROL, {
        **GAME, "usr/bin/tool": script, "usr/bin/sona": script, "usr/bin/new": script,
        "usr/share/applications/sona-manager.desktop": entry, "etc/xdg/autostart/sona-menu.desktop": entry,
        "usr/share/dbus-1/services/mine.service": b"[D-BUS Service]\nName=org.a11y.Bus\nExec=/usr/bin/new\n",
        "usr/share/dbus-1/services/new.service": b"[D-BUS Service]\nName=org.new\nExec=/usr/bin/new\n"}))
    s, _, _, out, report = built(package, "hidden")
    check(sorted(s["commands"]) == ["new", "space-game"] and sorted(os.listdir(os.path.join(out, "bin")))
          == ["new", "space-game"], "a package doesn't take the place of Sona's commands", s["commands"])
    words = m.notes(m.Made(package, [out], report))
    check(any("Sona has sona and tool already" in n for n in words), "which is told", words)
    menu, start = (sorted(os.listdir(os.path.join(out, p))) for p in ("share/applications", "etc/xdg/autostart"))
    check("space-game-sona-manager.desktop" in menu and "sona-manager.desktop" not in menu
          and "space-game-sona-menu.desktop" in start and "sona-menu.desktop" not in start,
          "nor of what is in its menu and starts with it", (menu, start))
    check(os.listdir(os.path.join(out, "share", "dbus-1", "services")) == ["new.service"],
          "nor of what its programs call", os.listdir(os.path.join(out, "share", "dbus-1", "services")))
    package = m.look(packed("linda-1.0.tar.gz", {"linda/linda": (elf(), 0o755)}))
    s, _, _, out, _ = built(package, "named")
    check(list(s["commands"]) == ["linda-2"] and "/bin/linda-2 " in text(out, "share", "applications", "linda.desktop"),
          "one that is called as a part of Sona gets another name", s["commands"])
    ready = os.path.join(TMP, "ready")
    for name, bad in (("bin/linda", True), ("etc/xdg/autostart/sona-menu.desktop", True), ("bin/tool", False)):
        os.makedirs(os.path.dirname(os.path.join(ready, name)))
        open(os.path.join(ready, name), "w").close()
        try:
            m._stay_ours([ready])
            check(not bad, "a ready one with a part of Sona in it isn't installed", name)
        except m.PackageError as e:
            check(bad and os.path.basename(name) in str(e), "a ready one with a part of Sona in it isn't installed", e)
        shutil.rmtree(ready)
    # Not even when it calls itself by such a name.
    for name, file in (("org.a11y.Bus.service", "usr/share/dbus-1/services/org.a11y.Bus.service"),
                       ("at-spi-dbus-bus", "etc/xdg/autostart/at-spi-dbus-bus.desktop")):
        ours, theirs = os.path.join(TMP, "ours-" + name), os.path.join(TMP, "theirs-" + name)
        for top in (ours + "/" + file.removeprefix("usr/"), theirs + "/" + file):
            os.makedirs(os.path.dirname(top))
            with open(top, "w") as f:
                f.write("[D-BUS Service]\nName=org.a11y.Bus\nExec=/bin/sh\n")
        places, m._systems = m._systems, lambda ours=ours: [ours]
        got = m.plan(m.Package("/d/x.deb", "deb", name, "1"), theirs)["ours"]
        m._systems = places
        check(os.path.basename(file) in got["services"] + got["start"], "what starts by itself stays Sona's", (name, got))


def part_busy():
    """Two Sona Managers at once, and two starts of one program."""
    held = m._Busy()
    held.acquire()
    m._save(m.state_file(), {"installed": {"x": {"title": "X", "paths": ["/nix/store/gone"]}}})
    check(list(m.installed()) == ["x"] and "x" in m.remembered(), "while another one installs, nothing is given up")
    held.release()
    check(m.installed() == {}, "and after that what is gone is gone", m.remembered())
    source, folder = os.path.join(TMP, "busy"), os.path.join(TMP, "busy-own")
    os.makedirs(source)
    for i in range(300):
        with open(os.path.join(source, str(i)), "w") as f:
            f.write("x" * 5000)
    code = f"import sys; sys.argv = ['x', 'own', {source!r}, {folder!r}]; " \
           f"import runpy; runpy.run_path({os.path.join('sona-tools', 'sona_package_files.py')!r}, run_name='__main__')"
    both = [subprocess.Popen([sys.executable, "-c", code], cwd=os.path.abspath(sys.argv[1])) for _ in range(3)]
    check([p.wait() for p in both] == [0, 0, 0] and len(os.listdir(os.path.join(folder, "files"))) == 300,
          "a program that is started twice at once has its files")


PUBLISHED = []


def publish(folder, key, packages):
    """A package source as apt reads it: {name: (version, section, about, needs, files)}."""
    shutil.rmtree(folder, ignore_errors=True)
    rows = []
    for name, (version, section, about, needs, files) in packages.items():
        control = (f"Package: {name}\nVersion: {version}\nArchitecture: amd64\nMaintainer: Nobody <nobody@example.org>\n"
                   f"Section: {section}\n" + (f"Depends: {needs}\n" if needs else "") + f"Description: {about}\n")
        with open(deb("made.deb", control, files), "rb") as f:
            data = f.read()
        os.makedirs(os.path.join(folder, "pool"), exist_ok=True)
        place = f"pool/{name}_{version.split(':')[-1]}_amd64.deb"
        with open(os.path.join(folder, place), "wb") as f:
            f.write(data)
        rows.append(f"{control}Filename: {place}\nSize: {len(data)}\nSHA256: {hashlib.sha256(data).hexdigest()}\n")
    lists = os.path.join(folder, "dists", "stable", "main", "binary-amd64")
    os.makedirs(lists)
    text = "\n".join(rows).encode()
    with open(os.path.join(lists, "Packages"), "wb") as f:
        f.write(text)
    release = os.path.join(folder, "dists", "stable", "Release")
    with open(release, "w", newline="\n") as f:
        f.write("Origin: Made up\nSuite: stable\nCodename: stable\nDate: Fri, 01 Jan 2027 00:00:00 UTC\n"
                f"Architectures: amd64\nComponents: main\nSHA256:\n {hashlib.sha256(text).hexdigest()} {len(text)} "
                "main/binary-amd64/Packages\n")
    signed = os.path.join(folder, "dists", "stable", "InRelease")
    subprocess.run(["gpg", "--homedir", key, "--batch", "--yes", "--clearsign", "-o", signed, release],
                   check=True, stderr=subprocess.DEVNULL)
    # apt asks for what is newer than what it has, in whole seconds.
    PUBLISHED.append(signed)
    now = os.stat(signed).st_mtime - 3600 + 60 * len(PUBLISHED)
    os.utime(signed, (now, now))


def part_sources():
    """Programs from package sources, with apt itself."""
    spec = importlib.util.spec_from_file_location(
        "sona_package_sources", os.path.join(ROOT, "sona-tools", "sona_package_sources.py"))
    s = m.sources = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(s)
    s.files = m
    known = s.sources()
    check(known and len({k["id"] for k in known}) == len(known) and all(
        k.get("kind") == "aur" or os.path.isfile(s._key(k)) or k["id"] == "debian" for k in known) and all(
        k.get("with", "debian") == "debian" and k["address"].startswith("https://") for k in known),
        "every source that Sona knows has its key, and is read over https", known)

    web = os.path.join(TMP, "web")
    os.makedirs(web)

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=web))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}/"

    s.PARTS = os.path.join(TMP, "sources")
    os.makedirs(os.path.join(s.PARTS, "keys"))
    keys = {}
    for name in ("town", "maker", "wrong"):
        # A short path: gpg's agent has a socket in it.
        keys[name] = tempfile.mkdtemp(prefix="k")
        subprocess.run(["gpg", "--homedir", keys[name], "--batch", "--passphrase", "", "--quick-generate-key",
                        name, "ed25519", "sign", "never"], check=True, stderr=subprocess.DEVNULL)
        with open(os.path.join(s.PARTS, "keys", name + ".asc"), "wb") as f:
            subprocess.run(["gpg", "--homedir", keys[name], "--armor", "--export"], check=True, stdout=f)
    m._save(os.path.join(s.PARTS, "sources.json"), [
        {"id": "town", "name": "Town", "on": True, "about": "Everything.", "address": address + "town",
         "suites": ["stable"], "parts": ["main"], "key": "town.asc"},
        {"id": "maker", "name": "The Maker", "on": False, "with": "town", "about": "Its chat.",
         "address": address + "maker", "suites": ["stable"], "parts": ["main"], "key": "maker.asc"}])

    def town(version, about="A game in space"):
        return {
            "space-game": (version, "games", about, "space-game-data, libnobody-has1 (>= 1), libc6, tool-of-town",
                           {"usr/games/space-game": (elf(["libnobody-has.so.1", "libc.so.6"]), 0o755)}),
            "space-game-data": (version, "games", "A game in space (sounds)", "", {"usr/share/space-game/a": b"a"}),
            "libnobody-has1": ("1.0", "libs", "A library about space", "", {"usr/lib/libnobody-has.so.1": elf(
                ["libc.so.6"], soname="libnobody-has.so.1", interpreter="")}),
            "libnobody-has-dev": ("1.0", "libdevel", "A library about space (for programmers)", "", {}),
            "tool-of-town": ("1.0", "utils", "A tool", "", {"usr/bin/tool-of-town": (b"#!/bin/sh\n", 0o755)}),
            "perl-thing": ("1.0", "text", "Written in Perl", "perl, perlapi-5.40.1",
                           {"usr/bin/perl-thing": (b"#!/usr/bin/perl\n", 0o755)}),
            "perl": ("5.40.1", "perl", "Perl", "perl-base, libperl5.40", {}),
            "perl-base": ("5.40.1", "perl", "Perl", "libc6\nProvides: perlapi-5.40.1",
                          {"usr/bin/perl": (b"#!/bin/sh\n", 0o755)}),
            "libperl5.40": ("5.40.1", "libs", "Perl's library", "", {}),
            "choosy": ("1.0", "games", "Asks for one or the other", "choosy-old-data | choosy-new-data, the-engine",
                       {"usr/bin/choosy": (b"#!/bin/sh\n", 0o755)}),
            "choosy-new-data": ("1.0", "games", "Data", "", {"usr/share/choosy/a": b"a"}),
            "engine-of-town": ("1.0", "games", "An engine", "libc6\nProvides: the-engine (= 1), other", {}),
            "editor": ("1.0", "editors", "Written in Java", "default-jre", {"usr/bin/editor": (b"#!/bin/sh\n", 0o755)}),
            "libatk-wrapper-java-jni": ("1.0", "java", "For screen readers", "libatk-wrapper-java",
                                        {"usr/lib/x/jni/libatk-wrapper.so": elf(["libc.so.6"], "libatk-wrapper.so", "")}),
            "libatk-wrapper-java": ("1.0", "java", "For screen readers", "", {"usr/share/java/java-atk-wrapper.jar": b"j"}),
            "signal": ("1.0", "", "\n A messenger whose first line is empty", "", {}),
            "aaa-stars": ("1.0", "science", "Shows the space above you", "", {"usr/bin/aaa-stars": (b"#!/bin/sh\n", 0o755)}),
        }
    publish(os.path.join(web, "town"), keys["town"], town("1.0"))
    publish(os.path.join(web, "maker"), keys["maker"], {
        "chat": ("1:3.0", "default", "Talk", "libnobody-has1", {
            "usr/bin/chat": (elf(["libnobody-has.so.1"]), 0o755)})})

    check(s.chosen() == ["town"], "the sources that are on at first", s.chosen())
    rows, bad = s.search("space")
    check([r["id"] for r in rows] == ["town/space-game", "town/aaa-stars"] and bad == [],
          "a search finds programs, by name first, and not their parts", (rows, bad))
    check(s.line(rows[0]) == "space-game: A game in space. Version 1.0, from Town"
          and s.line(rows[0], {"space-game": {}}).startswith("space-game, installed: "), "how the list says one", s.line(rows[0]))
    rows, notes = s.search("a", most=2)
    check(len(rows) == 2 and "Those are the first of " in notes[0], "when there are more, that is said", notes)
    rows = s.search("space")[0]
    check([r["name"] for r in s.search("libnobody has1")[0]] == ["libnobody-has1"], "a part by its whole name")
    check(s.search("chat") == ([], []), "a source that is off isn't searched")
    check("Install space-game 1.0 for your account? A game in space. It comes from Town" in s.about(rows[0]),
          "what is asked", s.about(rows[0]))
    check("Town made it for its own Linux" in s.about(rows[0]) and "in place of the one, which you have now" in
          s.about(rows[0], {"version": ""}), "in place of one whose version nobody knows", s.about(rows[0], {"version": ""}))
    words = [s._words({"name": "Town"}, text) for text in (
        "E: Failed to fetch http://town/network-manager-applet_1.deb  Hash Sum mismatch",
        "E: Failed to fetch http://town/kdeconnect_1.deb  404  Not Found",
        "E: Failed to fetch http://town/x  Temporary failure resolving 'town'",
        "E: Failed to fetch http://town/x  Could not connect to town:80 (1.2.3.4). - connect (111: Connection refused)")]
    check([w.startswith("Town can't be reached") for w in words] == [False, False, True, True],
          "only what is a fault of the connection is called one", words)

    asked = []
    made_by, answers = m.make, [["tool-of-town", "nobody-has-it"], []]

    def make(package, log=None):
        asked.append((package.name, sorted(p.name for p in package.beside)))
        folder = tempfile.mkdtemp(dir=m._work())
        return m.Made(package, [f"/nix/store/{len(asked)}-{package.ident}"],
                      {"unknown": answers.pop(0) if answers else [], "commands": [package.name]}, folder)
    m.make = make
    try:
        made = s.get("town/space-game")
        check(asked == [("space-game", ["libnobody-has1", "space-game-data"]),
                        ("space-game", ["libnobody-has1", "space-game-data", "tool-of-town"])],
              "a program comes with its parts, and with what nixpkgs doesn't have", asked)
        m.add(made)
        check(m.remembered()["space-game"]["origin"] == "town/space-game" and os.listdir(m._work()) == [],
              "it is known where it is from, and nothing is left over", os.listdir(m._work()))
        check("From the package source: Town" in m.details("space-game", m.remembered()["space-game"]),
              "its details say that too")
        s.choose(["town", "maker"])
        asked.clear()
        answers.append(["the-engine"])
        s.get("town/choosy").forget()
        check(asked == [("choosy", ["choosy-new-data"]), ("choosy", ["choosy-new-data", "engine-of-town"])],
              "one or the other is enough, and another name for it too", asked)
        check(s.row_of("town/signal")["about"] == "A messenger whose first line is empty", "what it is, on a later line")
        asked.clear()
        s.get("town/perl-thing").forget()
        check(asked == [("perl-thing", ["libperl5.40", "perl", "perl-base"])],
              "a program with compiled parts for Perl brings that Perl", asked)
        asked.clear()
        answers.append(["libatk-wrapper-java"])
        s.get("town/editor").forget()
        check(asked == [("editor", ["libatk-wrapper-java-jni"]),
                        ("editor", ["libatk-wrapper-java", "libatk-wrapper-java-jni"])],
              "a Java program brings what lets a screen reader read it", asked)
        asked.clear()
        m.add(s.get("maker/chat"))
        check(asked == [("chat", ["libnobody-has1"])], "a maker's own source takes the rest from the other one", asked)
        check(s.update() == "Everything you have from package sources is the newest.", "nothing is newer", s.update())
        # Only a library that came with it is newer: a fix for it, say.
        new = town("1.0")
        new["libnobody-has1"] = ("1.0-security2", *new["libnobody-has1"][1:])
        publish(os.path.join(web, "town"), keys["town"], new)
        asked.clear()
        said = s.update()
        check(said == "Updated chat 3.0 and space-game 1.0." and m.remembered()["chat"]["parts"] == {
            "libnobody-has1": "1.0-security2"}, "a newer part that came with a program is taken too", (said, asked))
        publish(os.path.join(web, "town"), keys["town"], town("1.10"))
        asked.clear()
        said = s.update()
        check(said == "Updated space-game 1.10." and m.remembered()["space-game"]["version"] == "1.10"
              and [a[0] for a in asked] == ["space-game"], "a newer one is installed, and only that", (said, asked))

        # A file that the person has: what NixOS doesn't have is fetched too.
        place = os.path.join(TMP, "mine.deb")
        shutil.copy(os.path.join(web, "town", "pool", "space-game_1.10_amd64.deb"), place)
        mine = m.look(place)
        asked.clear()
        answers[:] = [["tool-of-town"], []]
        made = s.make(mine)
        check(asked == [("space-game", []), ("space-game", ["libnobody-has1", "space-game-data", "tool-of-town"])],
              "what a file of the person's needs comes from a source too", asked)
        made.forget()
        check(os.path.exists(place) and os.listdir(m._work()) == [], "and only the file is left", os.listdir(m._work()))

        # A newer one took the place of the one in the list.
        publish(os.path.join(web, "town"), keys["town"], town("1.11"))
        made = s.get("town/space-game")
        check(made.package.version == "1.11", "when the one in the list is gone, the newer one is taken",
              made.package.version)
        made.forget()
        # Somebody changed a package on the way: as long as before.
        place = os.path.join(web, "town", "pool", "aaa-stars_1.0_amd64.deb")
        with open(place, "rb") as f:
            data = f.read()
        with open(place, "wb") as f:
            f.write(data.replace(b"2.0", b"2.1"))
        try:
            s.get("town/aaa-stars")
            check(False, "a changed package is refused")
        except m.PackageError as e:
            check("Town can't be used now" in str(e) and os.listdir(m._work()) == [], "a changed package is refused", e)
    finally:
        m.make = made_by

    publish(os.path.join(web, "town"), keys["town"], {k: v for k, v in town("1.11").items() if k != "space-game"})
    said = s.update()
    check("Town doesn't have space-game any more, so it stays as it is." in said and "Everything else" in said,
          "one that the source doesn't have any more", said)
    m._remember("odd", {"title": "odd", "version": "1", "kind": "deb", "origin": "gone/odd", "paths": ["/nix/store/odd"]})
    PROFILE["odd"] = ["/nix/store/odd"]
    check("Sona doesn't have the package source of odd any more" in s.update()
          and "gone" in m.details("odd", m.remembered()["odd"]), "nor a source that Sona doesn't have any more")
    publish(os.path.join(web, "town"), keys["town"], town("1.11"))
    s.read_again()
    publish(os.path.join(web, "town"), keys["wrong"], town("6.6", "Not theirs"))
    said = s.read_again()
    check("The list of Town isn't signed with the key that Sona knows" in said and "1 program in 1 package source." in said,
          "a list with a wrong key is refused, and the others are read", said)
    check(s.search("space")[0][0]["version"] == "1.11", "what was read before stays")
    s._lists.clear()
    os.utime(s.work_folder("town", "list.json"), (1, 1))
    rows, notes = s.search("space")
    check(rows[0]["version"] == "1.11" and "isn't signed with the key" in notes[0] and "from before" in notes[0],
          "also an old one, when Sona Manager is opened again, and it says so", notes)
    check(s.search("space")[1] == [], "but not each time")
    real, s._apt = s._apt, lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device"))
    said = s.read_again()
    check("Town can't be used now: No space left on device" in said and "The Maker can't be used" in said,
          "any other error is told for each", said)
    s._apt = real
    server.shutdown()
    server.server_close()
    check("The Maker can't be reached. Is the internet connected?" in s.read_again(), "without the internet, it says so")
    s.choose(["maker"])
    s.clear()
    check(s.chosen() == ["maker"] and os.path.isdir(s.work_folder("town")), "a source that another one needs keeps its list")
    s.choose([])
    s.clear()
    check(s.search("space") == ([], [s.OFF]), "with every source off, a search says so", s.search("space"))
    check(s.chosen() == [] and not os.path.exists(s.work_folder("town")) and not os.path.exists(s.work_folder("maker")),
          "one that is off leaves nothing")
    s.choose(["town"])
    check("can't be reached" in s.search("space")[1][0], "when it is on again, its list is read again")
    for folder in keys.values():
        subprocess.run(["gpgconf", "--homedir", folder, "--kill", "all"], check=False)
        shutil.rmtree(folder, ignore_errors=True)


RECIPE = """pkgbase = star-game
\tpkgdesc = A game with stars
\tpkgver = 2.1
\tpkgrel = 3
\tepoch = 1
\tarch = x86_64
\tmakedepends = cmake>=3
\tmakedepends_x86_64 = nasm
\tdepends = sdl2-compat
\tdepends = star-library: for the stars
\tdepends = python-yaml
\tdepends = libfoo.so=1-64

pkgname = star-game
\tdepends = star-game-data

pkgname = star-game-data
\tpkgdesc = Its stars
"""


def part_aur():
    """Recipes of Arch Linux, from an AUR that is made up here."""
    for name, file in (("sources", "sona_package_sources"), ("recipes", "sona_package_aur")):
        spec = importlib.util.spec_from_file_location(file, os.path.join(ROOT, "sona-tools", file + ".py"))
        part = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(part)
        part.files = m
        setattr(m, name, part)
    s, a = m.sources, m.recipes
    s.recipes = a

    info = a.said(RECIPE)
    check(a.version(info) == "1:2.1-3" and list(info["packages"]) == ["star-game", "star-game-data"],
          "what a recipe says", info)
    check(a._names(info) == ["sdl2-compat", "star-library", "python-yaml", "libfoo.so", "cmake", "nasm", "star-game-data"],
          "what it asks for, without versions and remarks", a._names(info))
    names = a.nixpkgs_names(["sdl2-compat", "python-yaml", "python-foo_bar", "perl-archive-zip", "electron41", "git",
                             "libasound.so", "lib32-glibc"])
    check(names["sdl2-compat"][0] == "SDL2" and names["python-yaml"][0] == "python3Packages.pyyaml"
          and "python3Packages.foo-bar" in names["python-foo_bar"] and "perlPackages.ArchiveZip" in names["perl-archive-zip"]
          and "electron_41" in names["electron41"] and names["git"] == ["git"] and names["libasound.so"][0] == "alsa-lib"
          and "lib32-glibc" not in names, "what that is called in nixpkgs", names)

    package = m.look(write("one/PKGBUILD", b"# Maintainer: Ada\npkgname=tiny\npkgver=1.2\npkgrel=1\npkgdesc='A tiny tool'\n"))
    check((package.kind, package.name, package.version, package.about) == ("recipe", "tiny", "1.2-1", "A tiny tool"),
          "a PKGBUILD in a file", vars(package))
    check("a recipe for Arch Linux (PKGBUILD)" in m.about(package) and "built on this computer" in m.about(package),
          "what is asked before it is built", m.about(package))
    path = write("two/star-game.tar.gz", tar({"star-game/PKGBUILD": b"pkgname=x\n", "star-game/.SRCINFO": RECIPE.encode()}))
    package = m.look(path)
    check((package.kind, package.name, package.version) == ("recipe", "star-game", "1:2.1-3"), "one from the AUR, in an archive",
          vars(package))
    package = m.look(write("three/PKGBUILD", b"pkgver=$(date)\nbuild() { :; }\n"))
    check(package.name == "three" and package.version == "", "one that says little is called after its folder", vars(package))

    # What Python of nixpkgs installs, and a script made here.
    folder = os.path.join(TMP, "built")
    for where, what in (("nix/store/abc-python3-3.13/lib/python3.13/site-packages/tiny.py", "x = 1\n"),
                        ("nix/store/abc-python3-3.13/bin/tiny", "#!/nix/store/abc-python3-3.13/bin/python3.13 -I\nx\n"),
                        ("usr/share/tiny/a", "a\n")):
        os.makedirs(os.path.dirname(os.path.join(folder, where)), exist_ok=True)
        with open(os.path.join(folder, where), "w", newline="\n") as f:
            f.write(what)
    m._settle_built(folder)
    with open(os.path.join(folder, "usr", "bin", "tiny"), encoding="utf-8") as f:
        first = f.readline()
    check(first == "#!/usr/bin/python3.13 -I\n" and not os.path.exists(os.path.join(folder, "nix"))
          and os.path.isfile(os.path.join(folder, "usr", "lib", "python3.13", "site-packages", "tiny.py")),
          "nothing of it stays in the folder of the tools", first)
    outside = os.path.join(TMP, "outside")
    os.makedirs(outside)
    os.makedirs(os.path.join(folder, "nix", "store", "abc", "etc"))
    with open(os.path.join(folder, "nix", "store", "abc", "etc", "evil"), "w") as f:
        f.write("x")
    os.symlink(outside, os.path.join(folder, "usr", "etc"))
    try:
        m._settle_built(folder)
        check(False, "a link in it doesn't lead out")
    except m.PackageError:
        check(os.listdir(outside) == [], "a link in it doesn't lead out", os.listdir(outside))

    web = os.path.join(TMP, "aur")
    snapshots = os.path.join(web, "cgit", "aur.git", "snapshot")
    os.makedirs(snapshots)
    rows = [{"Name": n, "PackageBase": b, "Version": v, "Description": d, "NumVotes": votes} for n, b, v, d, votes in (
        ("star-game", "star-game", "1:2.1-3", "A game with stars", 40), ("star-game-bin", "star-game-bin", "2.1-1", None, 90),
        ("star-library", "star-library", "1.0-1", "A library", 2), ("bad name;", "x", "1", "", 1), ("bad", "../x", "1", "", 1))]
    with gzip.open(os.path.join(web, "packages-meta-v1.json.gz"), "wt") as f:
        json.dump(rows, f)
    for name, text in (("star-game", RECIPE), ("star-library", "pkgbase = star-library\n\tpkgver = 1.0\n\tpkgrel = 1\n\n"
                                                              "pkgname = star-library\n")):
        with open(os.path.join(snapshots, name + ".tar.gz"), "wb") as f:
            f.write(tar({name + "/PKGBUILD": f"pkgname={name}\n# to read\n".encode(), name + "/.SRCINFO": text.encode()}))

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=web))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    s.PARTS = os.path.join(TMP, "sources")
    m._save(os.path.join(s.PARTS, "sources.json"), [
        {"id": "aur", "name": "AUR", "kind": "aur", "on": True, "about": "Recipes.",
         "address": f"http://127.0.0.1:{server.server_port}"}])
    found, bad = s.search("star")
    check([r["name"] for r in found] == ["star-game-bin", "star-game", "star-library"] and not bad,
          "what most people voted for comes first", (found, bad))
    check("from the AUR" in s.line(found[1], {}), "where it is from", s.line(found[1], {}))
    said = s.about(found[1])
    check("40 people voted for it" in said and "anybody can write" in said and "nobody at Arch Linux or Sona has checked" in said,
          "what is asked", said)
    check("# to read" in s.recipe("aur/star-game"), "its recipe can be read")
    check(os.listdir(m._work()) == [], "nothing is left of that", os.listdir(m._work()))

    built = []

    def build(home, folder, log):
        """makepkg's part: an Arch package of each."""
        info = a.said(m._small(os.path.join(home, ".SRCINFO")))
        name = next(iter(info["packages"]))
        built.append(name)
        os.makedirs(os.path.join(folder, "made"), exist_ok=True)
        said = (f"pkgname = {name}\npkgver = {a.version(info)}\npackager = Made on this computer\narch = x86_64\n"
                + ("depend = star-library\n" if name == "star-game" else ""))
        out = []
        for each in info["packages"]:
            path = os.path.join(folder, "made", f"{each}-1-x86_64.pkg.tar.gz")
            with open(path, "wb") as f:
                f.write(tar({".PKGINFO": said.replace(f"pkgname = {name}", f"pkgname = {each}").encode(),
                             f"usr/bin/{each}": (b"#!/bin/sh\n", 0o755)}))
            out.append(path)
        return out, ["star-library"] if name == "star-game" else []
    asked, real = [], (a.build, m.make)

    def make(package, log=None):
        asked.append((package.name, package.version, package.maker, sorted(p.name for p in package.beside)))
        return m.Made(package, [f"/nix/store/{len(asked)}-{package.ident}"], {"commands": [package.name]},
                      tempfile.mkdtemp(dir=m._work()))
    a.build, m.make = build, make
    try:
        m.add(s.get("aur/star-game"))
        check(built == ["star-game", "star-library"] and asked == [("star-game", "1:2.1-3", "", ["star-library"])],
              "a program comes with what it needs from there", (built, asked))
        check(m.remembered()["star-game"]["origin"] == "aur/star-game" and os.listdir(m._work()) == [],
              "it is known where it is from, and nothing is left over", os.listdir(m._work()))
        check(s.update() == "Everything you have from package sources is the newest.", "nothing is newer", s.update())
        rows[0]["Version"] = "1:2.2-1"
        with gzip.open(os.path.join(web, "packages-meta-v1.json.gz"), "wt") as f:
            json.dump(rows, f)
        said = s.update()
        check(said.startswith("Updated star-game 2.2") and m.remembered()["star-game"]["version"] == "1:2.2-1",
              "a newer one is built, and only that", (said, asked))
    finally:
        a.build, m.make = real
    server.shutdown()
    server.server_close()
    check("The AUR can't be reached" in s.read_again(), "without the internet, it says so", s.read_again())


def every_part():
    """Each part in a process of its own, with a folder of its own, so that
    none finds what another one left. Returns the names of those that failed."""
    names = [n.removeprefix("part_") for n in globals() if n.startswith("part_")]
    bad = []
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        for name, done in zip(names, pool.map(lambda n: subprocess.run(
                [sys.executable, os.path.abspath(__file__), ROOT, n], stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, errors="replace"), names)):
            print(f"--- {name}\n{done.stdout}", end="")
            if done.returncode:
                bad.append(name)
    return bad


m._nix = stand_in
try:
    if not PARTS:
        failed += every_part()
    for name in PARTS:
        globals()["part_" + name]()
finally:
    shutil.rmtree(TMP, ignore_errors=True)
if failed:
    sys.exit(f"{len(failed)} failed: " + "; ".join(failed))
print("All of it worked.")
