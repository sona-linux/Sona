"""sona_package_files.py: package files from the internet, made for any common
Linux, installed and removed with Sona Manager alone. Package Files in Sona
Manager, Enter on such a file in the file manager, and "sona package" use it;
it is loaded from share/sona beside Sona Manager (sona-tools.nix).

What it takes: Debian and Ubuntu (.deb), Fedora, Red Hat and openSUSE (.rpm),
Arch (.pkg.tar.zst), Void (.xbps) and Slackware (.txz) packages, AppImages,
snaps, Flatpaks, packages made for Sona and NixOS (.nix-closure.xz, .nix,
a folder or archive with a flake), and archives with a program in them.

How a package of another Linux becomes one for Sona:

1. look() reads what the file says about itself. Nothing in it is run.
2. make() unpacks it into a scratch folder, reads which libraries its
   programs name (scan), finds the nixpkgs programs that have them
   (package-files/libraries.json) and the other things it asks for
   (package-files/names.json), and has Nix build a package of it
   (package-files/default.nix). Its programs run in nixpkgs' buildFHSEnv: a
   view of the files in which /usr, /opt and /lib are where other Linuxes
   have them, with the package's own files in them. So it needs no changes.
3. add() puts that package in the person's own nix profile, as Sona Community
   does: for them alone, without a password, and gone again with remove().
   A speech engine in it (a Speech Dispatcher module) is put in the
   person's own engines folder, where Sona finds it (speechd_own_modules).

The package's own setup scripts (postinst and so on) are never run, and
nothing in it gets to be root. A service for the whole computer is not set up.

This file also runs inside Nix's builds, as a program ("merge" and "finish"
at the end), for the parts that need the finished files.
"""

import bz2
import collections
import fcntl
import functools
import gzip
import hashlib
import json
import lzma
import os
import plistlib
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

HERE = os.path.dirname(os.path.realpath(__file__))
PARTS = os.path.join(HERE, "package-files")
# What of Sona Manager this uses (sona's package_files_module sets it): its
# way to run Nix, to read nixpkgs, Flathub and Speech Dispatcher.
manager = None
# sona_package_sources.py and sona_package_aur.py, which Sona Manager puts
# here too.
sources = recipes = None


NOT_CHECKED = ("Nobody at Sona has checked this file. A program can read and change your files, "
               "so install only what you trust.")

KINDS = {
    "deb": "a Debian or Ubuntu package",
    "rpm": "a Fedora, Red Hat or openSUSE package",
    "arch": "an Arch Linux package",
    "xbps": "a Void Linux package",
    "slackware": "a Slackware package",
    "appimage": "an AppImage",
    "snap": "a snap package",
    "flatpak": "a Flatpak package",
    "flatpakref": "a link to a Flatpak package",
    "closure": "a package for Sona and NixOS",
    "nix": "a Nix recipe",
    "flake": "a Nix flake",
    "recipe": "a recipe for Arch Linux (PKGBUILD)",
    "archive": "an archive with a program in it",
}
# The ones whose files are unpacked and made into a Nix package here.
CONVERTED = ("deb", "rpm", "arch", "xbps", "slackware", "appimage", "snap", "archive")


class PackageError(RuntimeError):
    """What is wrong with a file, in words for the person."""


class NotAPackage(PackageError):
    """A file that Sona Manager has nothing to install from."""


def _home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def state_file():
    return os.path.join(os.environ.get("XDG_STATE_HOME") or _home(".local", "state"),
                        "sona", "package-files.json")


def work_folder():
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or _home(".cache"), "sona", "package-files")


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(path + ".tmp", path)


def size_words(size):
    if size >= 10 ** 9:
        return f"{size / 10 ** 9:.1f} GB"
    if size >= 10 ** 6:
        return f"{round(size / 10 ** 6)} MB"
    return f"{max(1, round(size / 1000))} KB"


def _and(words):
    words = list(words)
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1] if words else ""


def _missing_tool(name):
    return PackageError(f"The program {name}, which opens this kind of file, is missing on this "
                        "computer. Update Sona, then try again.")


def _run(cmd, **more):
    try:
        return subprocess.run(cmd, capture_output=True, **more)
    except FileNotFoundError:
        raise _missing_tool(cmd[0]) from None


def _first(cmd, most=4 << 20):
    """The first bytes that a program writes. It is stopped after that many:
    a small file can hold an endless one."""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        raise _missing_tool(cmd[0]) from None
    data = p.stdout.read(most)
    p.stdout.close()
    p.wait()
    return data


def _small(path, most=1 << 20):
    """The words in a small file from a package: a real file, not a link, a
    device or a pipe, which could lead out of the package or never end."""
    handle = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with open(handle, "rb") as f:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise OSError("not a file")
        return f.read(most).decode("utf-8", "replace")


# ---------- what a file is ----------

class Package:
    """A package file, and what it says about itself."""

    def __init__(self, path, kind, name="", version="", **more):
        def line(words):
            return " ".join(re.sub(r"[\0-\x1f\x7f-\x9f]", " ", str(words or "")).split())
        self.path, self.kind = path, kind
        self.name, self.version = line(name), line(version)
        self.title = line(more.get("title")) or self.name   # what people call it
        self.about = line(more.get("about"))        # one line
        self.maker = line(more.get("maker"))
        self.machine = more.get("machine", "")      # the processor, in its own words
        self.needs = more.get("needs", [])          # [[one name, or another], ...]
        self.gives = more.get("gives", [])          # other names it answers to
        self.beside = []                            # packages it needs, found in the same folder
        self.more = more.get("more", {})
        # An archive with more than one program: [(path in it, words)], to ask.
        self.choices = []
        self.choice = None

    def forget(self):
        """It was in an archive, and was taken out for this: not needed now."""
        if self.more.get("scratch"):
            _wipe(self.more.pop("scratch"))

    @property
    def ident(self):
        """The name it is remembered by, and that Nix gives its package."""
        name = re.sub(r"[^a-z0-9+._-]+", "-", (self.name or "package").lower()).strip("-._")
        return name or "package"

    @property
    def nix_version(self):
        version = self.version.split(":", 1)[-1]
        return re.sub(r"[^A-Za-z0-9+._-]+", "-", version).strip("-._") or "0"


NIX_MAGIC = struct.pack("<Q", 13) + b"nix-archive-1"


def _head(path, size=600):
    """The first bytes of a file, taken out of its compression if it has one."""
    with open(path, "rb") as f:
        raw = f.read(65536)
    try:
        if raw[:2] == b"\x1f\x8b":
            with gzip.open(path) as f:
                return raw, f.read(size)
        if raw[:6] == b"\xfd7zXZ\0" or raw[:3] == b"\x5d\0\0":
            with lzma.open(path) as f:
                return raw, f.read(size)
        if raw[:3] == b"BZh":
            with bz2.open(path) as f:
                return raw, f.read(size)
        if raw[:4] == b"\x28\xb5\x2f\xfd":
            p = _unpacked(path, raw)
            inner = p.stdout.read(size)
            p.stdout.close()
            p.wait()
            return raw, inner
    except (OSError, EOFError, lzma.LZMAError) as e:
        raise PackageError("The file is damaged, or was not downloaded to its end. "
                           "Download it again.") from e
    return raw, raw[:size]


def _unpacked(path, raw=None):
    """A process whose stdout is the file, out of its compression."""
    if raw is None:
        with open(path, "rb") as f:
            raw = f.read(8)
    tool = (["zstd", "-dcq"] if raw[:4] == b"\x28\xb5\x2f\xfd" else
            ["xz", "-dc"] if raw[:6] == b"\xfd7zXZ\0" else
            ["gzip", "-dc"] if raw[:2] == b"\x1f\x8b" else
            ["bzip2", "-dc"] if raw[:3] == b"BZh" else ["cat"])
    with open(path, "rb") as f:
        try:
            return subprocess.Popen(tool, stdin=f, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            raise _missing_tool(tool[0]) from None


def _names_in(path):
    """The names of the files in an archive (bsdtar reads tar, zip, 7z, rar...)."""
    out = _run(["bsdtar", "-tf", path])
    names = out.stdout.decode("utf-8", "replace").splitlines()
    if out.returncode and not names:
        raise PackageError("The file is damaged, or is not a kind of archive that can be opened.")
    return [n.removeprefix("./") for n in names]


PACKAGE_NAME = re.compile(r"\.(deb|rpm|pkg\.tar\.(zst|xz|gz)|xbps|appimage|snap|flatpak|flatpakref"
                          r"|nix-closure(\.(xz|zst|gz|bz2))?)$", re.I)


def kind_of(path):
    """(kind, names in it or None). Told from what is in the file, as a
    downloaded file's name can be anything; NotAPackage says what it is
    instead, when that is known."""
    if os.path.isdir(path):
        for name in ("flake.nix", "package.nix", "default.nix"):
            if os.path.exists(os.path.join(path, name)):
                return "flake" if name == "flake.nix" else "nix", None
        raise NotAPackage("There is no package in that folder.")
    if os.path.getsize(path) == 0:
        raise PackageError("The file is empty. Download it again.")
    lower = os.path.basename(path).lower()
    if lower == "pkgbuild":
        return "recipe", None
    raw, inner = _head(path)
    if raw[:8] == b"!<arch>\n":
        if raw[8:21] == b"debian-binary":
            return "deb", None
        raise NotAPackage("It is a programming library, not a package.")
    if raw[:4] == b"\xed\xab\xee\xdb":
        return "rpm", None
    if raw[:4] == b"\x7fELF":
        if raw[8:10] == b"AI" and raw[10:11] in (b"\x01", b"\x02"):
            return "appimage", None
        raise NotAPackage("It is a program by itself, not a package. Some such files are "
                          "installers of their own, which Sona Manager can't take apart.")
    if raw[:4] == b"hsqs":
        return "snap", None
    if raw[:7] == b"flatpak" or lower.endswith(".flatpak"):
        return "flatpak", None
    if raw.lstrip()[:13] == b"[Flatpak Ref]":
        return "flatpakref", None
    if inner[:8] == struct.pack("<Q", 1) and inner[8:8 + len(NIX_MAGIC)] == NIX_MAGIC:
        return "closure", None
    if inner[:len(NIX_MAGIC)] == NIX_MAGIC:
        raise NotAPackage("It is a single part from a Nix store, without the list of what it "
                          "needs, so it can't be installed by itself. Look for a file whose "
                          "name ends in .nix-closure.xz.")
    if raw[:2] == b"MZ" or lower.endswith(".msi"):
        raise NotAPackage("It is a Windows program. Open it in the file manager: it then runs "
                          "with Wine.")
    if lower.endswith((".exe", ".dmg", ".pkg")) or raw[:4] == b"xar!":
        raise NotAPackage("It is made for Windows or a Mac, not for Linux.")
    if raw[:2] == b"#!":
        raise NotAPackage("It is a script, not a package. Some such files are installers of "
                          "their own, which want to change the whole computer. Sona Manager "
                          "can't take them apart. See if its maker also has a .deb or .rpm "
                          "file, or an AppImage.")
    archive = (inner[257:262] == b"ustar" or raw[:4] == b"PK\x03\x04" or raw[:6] == b"7z\xbc\xaf\x27\x1c"
               or raw[:4] == b"Rar!")
    if archive:
        names = _names_in(path)
        first = set(names[:40])
        if "AndroidManifest.xml" in names:
            raise NotAPackage("It is an app for Android phones, not for Linux.")
        if any(n.startswith(".SIGN.") for n in first):
            raise NotAPackage("It is a package for Alpine Linux, whose programs are made for "
                              "another kind of basic library and can't run on Sona. See if "
                              "there is a .deb or .rpm file of the same program.")
        if ".PKGINFO" in first:
            return "arch", names
        if "props.plist" in first:
            return "xbps", names
        if "install/slack-desc" in names or "install/doinst.sh" in names:
            return "slackware", names
        top = [n for n in names if n.count("/") <= 1]
        if any(n.rsplit("/", 1)[-1] == "PKGBUILD" for n in top):
            return "recipe", names
        for wanted, kind in (("flake.nix", "flake"), ("package.nix", "nix"), ("default.nix", "nix")):
            if any(n.rsplit("/", 1)[-1] == wanted for n in top):
                return kind, names
        return "archive", names
    if lower.endswith(".nix"):
        return "nix", None
    raise NotAPackage("It is not a package that Sona Manager knows.")


def _fields(text):
    """A Debian control file's first paragraph."""
    out, key = {}, None
    for line in text.splitlines():
        if not line.strip():
            if out:
                break
        elif line[0] in " \t" and key:
            out[key] += "\n" + line.strip()
        elif ":" in line:
            key, value = line.split(":", 1)
            key = key.strip().lower()
            out[key] = value.strip()
    return out


def _ar(path):
    """{name: (where it starts, its size)} of the parts of a .deb."""
    out, at, whole = {}, 8, os.path.getsize(path)
    with open(path, "rb") as f:
        while at + 60 <= whole:
            f.seek(at)
            head = f.read(60)
            try:
                size = int(head[48:58])
            except ValueError:
                break
            out[head[:16].decode("ascii", "replace").strip().rstrip("/")] = (at + 60, size)
            if size < 0 or at + 60 + size > whole:
                raise PackageError("The file was not downloaded to its end. Download it again.")
            at += 60 + size + size % 2
    return out


def _part_to(path, part, cmd):
    """Run cmd with one part of a .deb on its stdin: (code, the first bytes of
    its stdout, stderr)."""
    at, size = part
    with tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as out:
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err)
        except FileNotFoundError:
            raise _missing_tool(cmd[0]) from None
        first = subprocess.Popen(["head", "-c", str(4 << 20)], stdin=p.stdout, stdout=out)
        p.stdout.close()
        try:
            with open(path, "rb") as f:
                f.seek(at)
                while size > 0:
                    some = f.read(min(size, 1 << 20))
                    if not some:
                        break
                    size -= len(some)
                    p.stdin.write(some)
            p.stdin.close()
        except BrokenPipeError:
            pass
        code = p.wait()
        first.wait()
        out.seek(0)
        err.seek(0)
        return code, out.read(), err.read().decode("utf-8", "replace")


def _alternatives(text):
    """Debian's "a (>= 1) | b, c" as [["a", "b"], ["c"]]."""
    out = []
    for item in text.replace("\n", " ").split(","):
        names = [re.split(r"[\s(:\[<]", n.strip(), maxsplit=1)[0] for n in item.split("|")]
        names = [n for n in names if n]
        if names:
            out.append(names)
    return out


def first_line(text):
    """The first line with something in it: some makers begin with an empty one."""
    return next((ln.strip() for ln in (text or "").split("\n") if ln.strip(" .")), "")


def _person(text):
    """Who made it, without their e-mail address."""
    return re.sub(r"\s*<[^>]*>", "", text or "").strip()


def _links(script, name):
    """{command: program} of the commands that only the setup script of the
    package called name makes: links in /usr/bin. The script is read, never
    run. Names that many programs share, such as x-www-browser, are left out."""
    out = {}
    for line in script.replace("\\\n", " ").splitlines():
        try:
            words = [w.rstrip(";") for w in shlex.split(line, comments=True)]
        except ValueError:
            continue
        for i, word in enumerate(words):
            if word == "--install" and len(words) > i + 3:
                link, target = words[i + 1], words[i + 3]
            elif word == "ln" and len(words) > i + 3 and re.fullmatch(r"-[a-z]*s[a-z]*", words[i + 1]):
                target, link = words[i + 2], words[i + 3]
            else:
                continue
            command, program = os.path.basename(link), os.path.basename(target)
            if os.path.dirname(link).lstrip("/") in BIN and re.fullmatch(r"/[\w./+ -]+", target) and re.fullmatch(
                    r"\w[\w.+-]*", command) and (program.startswith(command) or name.startswith(command)):
                out.setdefault(command, target)
    return out


def _look_deb(path):
    parts = _ar(path)
    control = next((p for n, p in parts.items() if n.startswith("control.tar")), None)
    if not control or not any(n.startswith("data.tar") for n in parts):
        raise PackageError("The file is damaged: it lacks a part that every Debian package has.")
    code, out, _ = _part_to(path, control, ["bsdtar", "-xOf", "-", "./control"])
    if code or not out:
        code, out, _ = _part_to(path, control, ["bsdtar", "-xOf", "-", "control"])
    f = _fields(out.decode("utf-8", "replace"))
    if not f.get("package"):
        raise PackageError("The file is damaged: it doesn't say which package it is.")
    script = b""
    for spelled in ("./postinst", "postinst"):
        script = script or _part_to(path, control, ["bsdtar", "-xOf", "-", spelled])[1]
    return Package(path, "deb", f["package"], f.get("version", ""),
                   about=first_line(f.get("description")), maker=_person(f.get("maintainer")),
                   machine=f.get("architecture", ""),
                   needs=_alternatives(f.get("pre-depends", "") + "," + f.get("depends", "")),
                   gives=[n[0] for n in _alternatives(f.get("provides", ""))],
                   more={"links": _links(script.decode("utf-8", "replace"), f["package"])})


def _rpm_header(f):
    head = f.read(16)
    if head[:3] != b"\x8e\xad\xe8":
        raise PackageError("The file is damaged, or was not downloaded to its end. Download it again.")
    count, size = struct.unpack(">II", head[8:16])
    index, store = f.read(16 * count), f.read(size)
    if len(store) < size:
        raise PackageError("The file was not downloaded to its end. Download it again.")
    out = {}
    for i in range(count):
        tag, kind, at, n = struct.unpack(">IIII", index[16 * i:16 * i + 16])
        if kind in (6, 8, 9):
            words = []
            for _ in range(n if kind != 6 else 1):
                end = store.index(b"\0", at)
                words.append(store[at:end].decode("utf-8", "replace"))
                at = end + 1
            out[tag] = words
        elif kind == 4:
            out[tag] = list(struct.unpack(f">{n}I", store[at:at + 4 * n]))
    return out, size


def _look_rpm(path):
    with open(path, "rb") as f:
        lead = f.read(96)
        _, size = _rpm_header(f)
        f.read(-size % 8)
        tags, _ = _rpm_header(f)

    def one(tag):
        return (tags.get(tag) or [""])[0]
    if struct.unpack(">H", lead[6:8])[0] == 1 or 1044 not in tags:
        raise NotAPackage("It holds the source code of a program, not the program itself. Look "
                          "for a file without .src in its name.")
    needs = [[n] for n in dict.fromkeys(tags.get(1049, [])) if not n.startswith(("rpmlib(", "config(", "rtld("))]
    return Package(path, "rpm", one(1000), f"{one(1001)}-{one(1002)}".strip("-"),
                   about=one(1004), maker=_person(one(1011) or one(1015)), machine=one(1022),
                   needs=needs, gives=[re.split(r"[\s(]", n)[0] for n in tags.get(1047, [])],
                   more={"links": _links(one(1024), one(1000))})


def _member(path, *names):
    for name in names:
        for spelled in ("./" + name, name):
            out = _first(["bsdtar", "-xOf", path, "--", spelled])
            if out:
                return out
    return b""


# Who made a package, in one that a recipe made here (package-files/makepkg.nix).
BUILT_HERE = "Made on this computer"


def _look_arch(path):
    f = collections.defaultdict(list)
    for line in _member(path, ".PKGINFO").decode("utf-8", "replace").splitlines():
        if " = " in line and not line.startswith("#"):
            key, value = line.split(" = ", 1)
            f[key.strip()].append(value.strip())
    name = (f["pkgname"] or [""])[0]
    if not name:
        raise PackageError("The file is damaged: it doesn't say which package it is.")

    def bare(words):
        return [re.split(r"[<>=:]", w)[0] for w in words]
    maker = _person((f["packager"] or [""])[0])
    return Package(path, "arch", name, (f["pkgver"] or [""])[0], about=(f["pkgdesc"] or [""])[0],
                   maker="" if maker in ("Unknown Packager", BUILT_HERE) else maker,
                   machine=(f["arch"] or [""])[0], needs=[[n] for n in bare(f["depend"])],
                   gives=bare(f["provides"]))


def _look_xbps(path):
    try:
        f = plistlib.loads(_member(path, "props.plist"))
    except Exception as e:  # noqa: BLE001 (plistlib raises several kinds)
        raise PackageError("The file is damaged: it doesn't say which package it is.") from e
    return Package(path, "xbps", f.get("pkgname", ""), f.get("version", ""),
                   about=f.get("short_desc", ""), maker=_person(f.get("maintainer", "")),
                   machine=f.get("architecture", ""),
                   needs=[[re.split(r"[<>=]|-\d", n)[0]] for n in f.get("run_depends", [])])


def _look_slackware(path):
    base = re.sub(r"\.(txz|tgz|tbz|tlz|tar\.\w+)$", "", os.path.basename(path))
    parts = base.rsplit("-", 3)
    name, version, machine = parts[:3] if len(parts) == 4 else (base, "", "")
    words = [ln.split(":", 1)[1].strip() for ln in
             _member(path, "install/slack-desc").decode("utf-8", "replace").splitlines()
             if ln.startswith(name + ":")]
    about = re.sub(r"^\S+\s*\((.*)\)$", r"\1", words[0]) if words else ""
    return Package(path, "slackware", name, version, about=about, machine=machine)


def _desktop(text):
    """The [Desktop Entry] part of a .desktop file, as {key: value}."""
    out, here = {}, False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            here = line == "[Desktop Entry]"
        elif here and "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            out.setdefault(key.strip(), value.strip())
    return out


def _appimage_start(path):
    """Where the files of a newer (type 2) AppImage begin: after the program."""
    with open(path, "rb") as f:
        head = f.read(64)
    if head[4] == 2:
        at, each, count = struct.unpack("<Q", head[40:48])[0], *struct.unpack("<HH", head[58:62])
    else:
        at, each, count = struct.unpack("<I", head[32:36])[0], *struct.unpack("<HH", head[46:50])
    return at + each * count


def _unsquash(path, folder, start=0, *only):
    # Only looking: the files wanted are small, and one that isn't is cut off.
    small = ["sh", "-c", 'ulimit -f 20480; exec "$@"', "sh"] if only else []
    # One at a time: asked for two parts at once, unsquashfs 4.7.5 crashes on
    # some files, such as Audacity's AppImage.
    ends = {_run([*small, "unsquashfs", "-no-progress", "-no-xattrs", "-force", "-offset", str(start),
                  "-dest", folder, path, *part]).returncode for part in ([[p] for p in only] or [[]])}
    if 127 in ends:
        raise _missing_tool("unsquashfs")
    # 2: everything came out but for what only root may do.
    if not {0, 2} & ends or not os.path.isdir(folder):
        raise PackageError("The files in it can't be unpacked. The file may be damaged, or not "
                           "downloaded to its end.")


def _look_appimage(path):
    with open(path, "rb") as f:
        head = f.read(20)
    machine = {62: "x86_64", 3: "i386", 183: "aarch64", 40: "arm"}.get(
        struct.unpack("<H", head[18:20])[0], "another")
    base = re.sub(r"\.appimage$", "", os.path.basename(path), flags=re.I)
    name = re.split(r"[-_ ](?=v?\d)|[-_](?:x86|amd64|linux)", base, flags=re.I)[0]
    version = (re.search(r"[-_ ]v?(\d[\w.]*?)(?=[-_ ]|$)", base) or [None, ""])[1]
    entry = {}
    if head[10] == 2:
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "files")
            _unsquash(path, folder, _appimage_start(path), "*.desktop", "usr/share/applications/*.desktop")
            for file in sorted(os.listdir(folder)):
                if file.endswith(".desktop"):
                    try:        # or it is a link to one further down
                        entry = _desktop(_small(_find(folder, file) or os.path.join(folder, file)))
                    except OSError:
                        pass
                    break
    return Package(path, "appimage", name, entry.get("X-AppImage-Version") or version,
                   title=entry.get("Name"), about=entry.get("Comment", ""), machine=machine)


def _find(folder, name):
    for where, _, files in os.walk(folder):
        if name in files and not os.path.islink(os.path.join(where, name)):
            return os.path.join(where, name)
    return None


def _look_snap(path):
    import yaml
    with tempfile.TemporaryDirectory() as tmp:
        folder = os.path.join(tmp, "files")
        _unsquash(path, folder, 0, "meta/snap.yaml")
        try:
            said = yaml.safe_load(_small(os.path.join(folder, "meta", "snap.yaml")))
        except (OSError, yaml.YAMLError) as e:
            raise NotAPackage("It is a packed folder of files, but not a snap package.") from e
    # Its name becomes the name of a folder.
    if not isinstance(said, dict) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(said.get("name"))):
        raise PackageError("The file is damaged: it doesn't say which package it is.")
    if said.get("type", "app") != "app":
        raise NotAPackage("It is a part of the snap system itself, not a program.")
    machines = said.get("architectures") or ["all"]
    return Package(path, "snap", said.get("name", ""), str(said.get("version", "")),
                   title=said.get("title"), about=said.get("summary", ""),
                   machine="amd64" if "amd64" in machines else str(machines[0]),
                   more={"snap": said})


class _Closure:
    """Reads the stream that nix-store --export writes, without keeping any of
    the files in it: [(store path, [what it needs])]."""

    def __init__(self, f):
        self.f = f

    def take(self, n):
        data = self.f.read(n)
        if len(data) < n:
            raise PackageError("The file was not downloaded to its end. Download it again.")
        return data

    def number(self):
        return struct.unpack("<Q", self.take(8))[0]

    def word(self):
        n = self.number()
        if n > 1 << 16:
            raise PackageError("The file is damaged. Download it again.")
        return self.take(n + -n % 8)[:n].decode("utf-8", "replace")

    def skip(self):
        n = self.number()
        left = n + -n % 8
        while left:
            left -= len(self.take(min(left, 1 << 20)))

    def files(self):
        if (self.word(), self.word()) != ("(", "type"):
            raise PackageError("The file is damaged. Download it again.")
        self.word()
        while True:
            word = self.word()
            if word == ")":
                return
            if word == "contents":
                self.skip()
            elif word in ("executable", "target"):
                self.word()
            elif word == "entry":
                for _ in range(4):      # ( name NAME node
                    self.word()
                self.files()
                self.word()
            else:
                raise PackageError("The file is damaged. Download it again.")

    def read(self):
        out = []
        while self.number() == 1:
            self.word()
            self.files()
            self.number()
            path = self.word()
            needs = [self.word() for _ in range(self.number())]
            self.word()
            if self.number():
                self.word()
            out.append((path, needs))
        return out


def _look_closure(path):
    p = _unpacked(path)
    try:
        parts = _Closure(p.stdout).read()
    finally:
        p.stdout.close()
        p.wait()
    needed = {n for own, needs in parts for n in needs if n != own}
    tops = [own for own, _ in parts if own not in needed]
    # The list beside it, as the releases on GitHub have it, says which.
    listed = re.sub(r"\.nix-closure(\.\w+)?$", "", path) + ".store-path.txt"
    if os.path.isfile(listed):
        with open(listed, encoding="utf-8", errors="replace") as f:
            said = f.read().split()
        tops = [s for s in said if s in {own for own, _ in parts}] or tops
    if not tops or not all(re.fullmatch(r"/nix/store/[a-z0-9]{32}-[\w+.?=-]+", own) for own, _ in parts):
        raise PackageError("The file is damaged: there is no program in it.")
    full = os.path.basename(tops[-1])[33:]
    m = re.match(r"(.+?)-(\d.*)$", full)
    return Package(path, "closure", m.group(1) if m else full, m.group(2) if m else "",
                   more={"tops": tops, "parts": [own for own, _ in parts]})


# What a file has that makes a package, and what one has that is part of a
# computer's settings.
RECIPE = re.compile(r"\b(mkDerivation|build\w+(Package|Application|Module|Env|Image)|writeShell\w+"
                    r"|writeScriptBin|runCommand\w*|symlinkJoin|appimageTools|buildEnv|buildFHSEnv"
                    r"|rustPlatform|callPackage|builtins\.derivation)\b")
SETTINGS = re.compile(r"\b(environment\.systemPackages|home\.packages|imports\s*=|options\s*="
                      r"|config\s*=\s*(lib\.)?mk|services\.\w+|boot\.\w+|networking\.\w+)")


def _look_nix(path, kind, names=None):
    base = re.sub(r"\.(nix|zip|t[gx]z|tar(\.\w+)?)$", "", os.path.basename(path.rstrip("/")))
    if kind == "nix" and not names and os.path.isfile(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read(1 << 20)
        bare = re.sub(r"#.*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))
        if os.path.basename(path) == "flake.nix":
            kind = "flake"
        elif not RECIPE.search(bare) or (SETTINGS.search(bare) and re.match(r"\s*\{[^}]*\bconfig\b", bare)):
            raise NotAPackage("It holds settings or other Nix code, not a recipe for a program.")

        def said(key):
            m = re.search(rf'\b{key}\s*=\s*"([^"$]+)"', bare)
            return m.group(1) if m else ""
        name = said("pname") or said("name")
        if not name:
            name = os.path.basename(os.path.dirname(path)) if base in ("default", "package", "flake") else base
        return Package(path, kind, name, said("version"), about=said("description"),
                       more={"text": True})
    return Package(path, kind, base)


def _look_archive(path, names):
    inside = [n for n in names if PACKAGE_NAME.search(n)]
    if len(inside) == 1 and not path.startswith(os.path.realpath(_work()) + os.sep):
        # A package in an archive, as some makers give it out. Its name is
        # anybody's: after -- it is no option, and the signs of a pattern
        # in it are only letters.
        name = re.sub(r"([\\*?\[\]])", r"\\\1", inside[0])
        folder = os.path.realpath(tempfile.mkdtemp(prefix="inside-", dir=_work()))
        try:
            _run(["bsdtar", "-C", folder, "-xf", path, "--", name, "./" + name])
            found = os.path.normpath(os.path.join(folder, inside[0]))
            if os.path.realpath(found) == found and found.startswith(folder + os.sep) and os.path.isfile(found):
                package = look(found, beside=False)
                package.more["scratch"] = folder
                return package
        except BaseException:
            _wipe(folder)
            raise
        _wipe(folder)
    lower = {n.rsplit("/", 1)[-1].lower() for n in names if n.count("/") <= 1}
    base = re.sub(r"\.(zip|7z|rar|t[gbx]z\d?|tar(\.\w+)?)$", "", os.path.basename(path), flags=re.I)
    name = re.split(r"[-_ ](?=v?\d)|[-_ .](?:x86|x64|amd64|linux)", base, flags=re.I)[0] or base
    version = (re.search(r"[-_ ]v?(\d[\w.]*?)(?=[-_ ]|$)", base) or [None, ""])[1]
    package = Package(path, "archive", name, version)
    package.more["source"] = bool(lower & {"configure", "cmakelists.txt", "makefile", "meson.build",
                                           "setup.py", "pyproject.toml", "cargo.toml", "go.mod"})
    return package


def _work():
    """The scratch folder, without what was left there by work that was cut
    off days ago (the computer was switched off, say)."""
    os.makedirs(work_folder(), exist_ok=True)
    for name in os.listdir(work_folder()):
        path = os.path.join(work_folder(), name)
        if name.startswith(("make-", "inside-")) and time.time() - os.lstat(path).st_mtime > 2 * 86400:
            _wipe(path)
    return work_folder()


def _wipe(folder):
    """Delete a scratch folder, also when folders from a package in it
    can't be written to."""
    for where, folders, _ in os.walk(folder):
        for name in folders:
            if not os.path.islink(os.path.join(where, name)):
                os.chmod(os.path.join(where, name), 0o700)
    shutil.rmtree(folder, ignore_errors=True)


MACHINES = {"amd64": "x86_64", "x86_64": "x86_64", "x64": "x86_64", "i386": "i386", "i486": "i386",
            "i586": "i386", "i686": "i386", "x86": "i386", "arm64": "aarch64", "aarch64": "aarch64",
            "x86_64_v2": "x86_64", "x86_64_v3": "x86_64", "x86_64-v3": "x86_64"}
ANY = ("", "all", "any", "noarch", "fw")


def _fits(package):
    """Stop when the package is for another kind of processor."""
    here = os.uname().machine
    machine = package.machine.lower()
    if machine in ANY or MACHINES.get(machine) == here or \
            (here == "x86_64" and MACHINES.get(machine) == "i386"):
        return
    raise PackageError(f"{package.title} is made for another kind of processor ({package.machine}). "
                       f"This computer needs the one for {'64-bit Intel and AMD computers, often called amd64 or x86_64' if here == 'x86_64' else here}.")


def look(path, beside=True):
    """What a package file is, from what it says itself. Takes seconds at
    most, but for a large package for Sona, which is read to its end."""
    try:
        return _look(path, beside)
    except (struct.error, zlib.error, ValueError, LookupError, AttributeError, TypeError, EOFError,
            RecursionError) as e:
        raise PackageError("The file is damaged, or was not downloaded to its end. Download it "
                           "again.") from e


def _look(path, beside):
    path = os.path.realpath(os.path.expanduser(path))
    if not os.path.exists(path):
        raise PackageError(f"There is no file {path}.")
    if path.endswith((".part", ".crdownload")):
        raise PackageError("The file is still being downloaded. Wait until that is done.")
    kind, names = kind_of(path)
    package = (_look_deb(path) if kind == "deb" else _look_rpm(path) if kind == "rpm" else
               _look_arch(path) if kind == "arch" else _look_xbps(path) if kind == "xbps" else
               _look_slackware(path) if kind == "slackware" else
               _look_appimage(path) if kind == "appimage" else _look_snap(path) if kind == "snap" else
               _look_closure(path) if kind == "closure" else recipes.look(path) if kind == "recipe" else
               _look_nix(path, kind, names) if kind in ("nix", "flake") else
               _look_archive(path, names) if kind == "archive" else _look_flatpak(path, kind))
    _fits(package)
    if beside and package.kind in ("deb", "rpm", "arch", "xbps"):
        package.beside = _beside(package)
    return package


def _look_flatpak(path, kind):
    said = {}
    if kind == "flatpakref":
        with open(path, encoding="utf-8", errors="replace") as f:
            said = dict(ln.strip().split("=", 1) for ln in f.read(1 << 20).splitlines() if "=" in ln)
    return Package(path, kind, said.get("Name") or re.sub(r"\.flatpak(ref)?$", "", os.path.basename(path)),
                   title=said.get("Title"), about=said.get("Comment", ""), more={"from": said.get("Url", "")})


def _beside(package):
    """The packages that this one asks for by name and that are in the same
    folder: many games come in two, the program and its sounds."""
    folder = os.path.dirname(package.path)
    ending = {"deb": r"\.deb$", "rpm": r"\.rpm$", "xbps": r"\.xbps$"}.get(package.kind, r"\.pkg\.tar\.\w+$")
    others, files = {}, []
    for file in os.listdir(folder):
        other = os.path.join(folder, file)
        if re.search(ending, file) and os.path.isfile(other) and os.path.realpath(other) != package.path:
            files.append((os.stat(other).st_mtime, other))
    for _, other in sorted(files)[-200:]:
        try:
            found = look(other, beside=False)
        except (PackageError, OSError):
            continue
        if found.kind == package.kind and found.name != package.name:
            for name in [*found.gives, found.name]:
                others[name] = found
    out, todo = [], [package]
    while todo:
        for names in todo.pop().needs:
            found = next((others[n] for n in names if n in others), None)
            if found and found not in out:
                out.append(found)
                todo.append(found)
    return out


def about(package, have=None):
    """What the window asks before it installs: what the file is, in words."""
    title = f"{package.title} {package.version.split(':', 1)[-1]}".strip()
    if have and have.get("version") and have["version"] != package.version:
        said = [f"Install {title} in place of {have['version']}, which you have now?"]
    elif have:
        said = [f"You have {title} already. Install it again?"]
    else:
        said = [f"Install {title} for your account?"]
    if package.about:
        said.append(package.about.strip().rstrip(".") + ".")
    if package.maker:
        said.append(f"Made by {package.maker}.")
    size = os.path.getsize(package.path) if os.path.isfile(package.path) else 0
    said.append(f"The file is {KINDS[package.kind]}" + (f", {size_words(size)}." if size else "."))
    if package.beside:
        said.append(f"It needs {_and(p.name for p in package.beside)}, which "
                    f"{'is' if len(package.beside) == 1 else 'are'} in the same folder, and "
                    f"{'is' if len(package.beside) == 1 else 'are'} installed with it.")
    if package.kind in CONVERTED:
        said.append("Sona Manager makes a package for Sona of it. What it needs besides is "
                    "downloaded: the first time that can be a few hundred megabytes.")
    if package.kind in ("nix", "flake", "recipe"):
        said.append("It is built on this computer, which can take a while.")
    return " ".join(said) + "\n\n" + NOT_CHECKED


# ---------- unpacking ----------

HARMLESS = re.compile(r"Operation not permitted|Can't (set|restore|create '.*dev/)|mknod|"
                      r"Error exit delayed|extended attributes", re.I)


def _untar(cmd_result):
    code, err = cmd_result
    bad = [ln for ln in err.splitlines() if ln.strip() and not HARMLESS.search(ln)]
    if code and bad:
        raise PackageError("The files in it can't be unpacked. The file may be damaged, or not "
                           f"downloaded to its end. ({bad[0].removeprefix('bsdtar: ')[:200]})")


def unpack(package, folder):
    """The package's files, in folder, as they are on the Linux it is made for."""
    os.makedirs(folder, exist_ok=True)
    extract = ["bsdtar", "--no-same-owner", "--no-same-permissions", "-C", folder]
    if package.kind == "deb":
        data = next(p for n, p in _ar(package.path).items() if n.startswith("data.tar"))
        code, _, err = _part_to(package.path, data, [*extract, "-xf", "-"])
        _untar((code, err))
    elif package.kind in ("appimage", "snap"):
        home = os.path.join(folder, "opt", package.ident) if package.kind == "appimage" else \
            os.path.join(folder, "snap", package.name, "current")
        os.makedirs(os.path.dirname(home))
        with open(package.path, "rb") as f:
            kind = f.read(11)[10]
        if package.kind == "appimage" and kind == 1:
            os.makedirs(home)
            out = _run(["bsdtar", "-C", home, "-xf", package.path])
            _untar((out.returncode, out.stderr.decode("utf-8", "replace")))
        else:
            _unsquash(package.path, home, _appimage_start(package.path)
                      if package.kind == "appimage" else 0)
        if package.kind == "snap":
            # Programs of a "classic" snap name the basic library of one of these.
            for base in ("core", "core18", "core20", "core22", "core24", "core26"):
                os.makedirs(os.path.join(folder, "snap", base))
                os.symlink("/", os.path.join(folder, "snap", base, "current"))
    else:
        out = _run([*extract, "-xf", package.path])
        _untar((out.returncode, out.stderr.decode("utf-8", "replace")))
    if package.kind == "archive":
        _tidy(folder)
        _settle_archive(package, folder)
    for name in (".PKGINFO", ".MTREE", ".BUILDINFO", ".INSTALL", ".CHANGELOG", "props.plist",
                 "files.plist", "INSTALL", "REMOVE"):
        if package.kind in ("arch", "xbps") and os.path.lexists(os.path.join(folder, name)):
            os.remove(os.path.join(folder, name))
    if package.kind == "arch":
        _tidy(folder)
        _settle_built(folder)
    if package.kind == "slackware":
        _tidy(folder)
        _slackware_links(folder)
        shutil.rmtree(os.path.join(folder, "install"), ignore_errors=True)
    _tidy(folder)


def _settle_built(folder):
    """What a recipe built here (sona_package_aur.py) with the tools of
    nixpkgs: their Python installs into its own folder of the Nix store and
    not into /usr, and a script can name a program in there. That folder may
    be gone tomorrow, when Nix cleans up. The package itself doesn't say
    where it was built: a recipe can write its own maker into it."""
    store, usr = (os.path.join(os.path.realpath(folder), *p) for p in (("nix", "store"), ("usr",)))
    for name in os.listdir(store) if os.path.realpath(store) == store and os.path.isdir(store) else []:
        for where, folders, names in os.walk(os.path.join(store, name)):
            to = os.path.normpath(os.path.join(usr, os.path.relpath(where, os.path.join(store, name))))
            if os.path.realpath(to) != to:
                raise PackageError("A link in it leads out of the package, so it isn't installed.")
            os.makedirs(to, exist_ok=True)
            for each in names + [n for n in folders if os.path.islink(os.path.join(where, n))]:
                if not os.path.lexists(os.path.join(to, each)):
                    os.rename(os.path.join(where, each), os.path.join(to, each))
    if os.path.realpath(store) == store:
        _wipe(os.path.join(folder, "nix"))
    for where, _, names in os.walk(folder):
        for each in names:
            path = os.path.join(where, each)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            with open(path, "rb") as f:
                if f.read(13) != b"#!/nix/store/":
                    continue
                f.seek(0)
                first, rest = f.readline(), f.read()
            mode = os.stat(path).st_mode
            with open(path, "wb") as f:
                f.write(re.sub(rb"^#!/nix/store/[^/\s]+/bin/", b"#!/usr/bin/", first) + rest)
            os.chmod(path, mode)


def _slackware_links(folder):
    """Slackware's packages make their links in a script: the same plain
    lines in every one, which are read here and not run."""
    try:
        text = _small(os.path.join(folder, "install", "doinst.sh"))
    except OSError:
        return
    folder = os.path.realpath(folder)
    for where, target, name in re.findall(r"\( cd (\S+) ; ln -sf (\S+) (\S+) \)", text):
        # Where that really is: a link in the package could lead out of it.
        home = os.path.realpath(os.path.join(folder, where))
        if home.startswith(folder + os.sep) and "/" not in name and os.path.isdir(home):
            link = os.path.join(home, name)
            if not os.path.lexists(link):
                os.symlink(target, link)


def _settle_archive(package, folder):
    """An archive's files go into a folder of their own, /opt/NAME, unless it
    is laid out as a whole Linux is (usr/bin/...)."""
    inside = os.listdir(folder)
    if "usr" in inside and set(inside) <= {"usr", "etc", "opt", "bin", "lib", "lib64", "var"}:
        return
    top = folder
    while len(inside) == 1 and os.path.isdir(os.path.join(top, inside[0])) \
            and not os.path.islink(os.path.join(top, inside[0])):
        top = os.path.join(top, inside[0])
        inside = os.listdir(top)
    holding = folder + "-files"
    os.rename(top, holding)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(os.path.join(folder, "opt"))
    os.rename(holding, os.path.join(folder, "opt", package.ident))


def _tidy(folder):
    """What Nix can't keep, or this account couldn't read again, is put right."""
    for where, folders, files in os.walk(folder):
        os.chmod(where, 0o755)
        for name in folders:
            path = os.path.join(where, name)
            if not os.path.islink(path):
                os.chmod(path, 0o755)
        for name in files:
            path = os.path.join(where, name)
            mode = os.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                continue
            if not stat.S_ISREG(mode):
                os.remove(path)
            else:
                os.chmod(path, 0o755 if mode & 0o111 else 0o644)


# ---------- what its programs need ----------

# asks: {library: the versions of its parts that it can't do without}; gives:
# the versions that a library has (none, when its maker doesn't write any).
Elf = collections.namedtuple("Elf", "bits machine interpreter needed soname runpath asks gives",
                             defaults=({}, frozenset()))


def elf(path):
    """What a program or library (an ELF file) says it needs, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            if head[:4] != b"\x7fELF" or len(head) < 52 or head[5] != 1:
                return None
            big = head[4] == 2
            machine = struct.unpack("<H", head[18:20])[0]
            if big:
                at, each, count = struct.unpack("<Q", head[32:40])[0], *struct.unpack("<HH", head[54:58])
            else:
                at, each, count = struct.unpack("<I", head[28:32])[0], *struct.unpack("<HH", head[42:46])
            f.seek(at)
            table = f.read(each * count)
            loads, dynamic, interpreter = [], None, ""
            for i in range(count):
                row = table[i * each:(i + 1) * each]
                if big:
                    kind, _, off, virt, _, size = struct.unpack("<IIQQQQ", row[:40])
                else:
                    kind, off, virt, _, size = struct.unpack("<IIIII", row[:20])
                if kind == 1:
                    loads.append((virt, off, size))
                elif kind == 2:
                    dynamic = (off, size)
                elif kind == 3:
                    f.seek(off)
                    interpreter = f.read(min(size, 4096)).split(b"\0")[0].decode("utf-8", "replace")
            needed, soname, runpath, asks, gives = [], "", "", {}, set()
            if dynamic:
                f.seek(dynamic[0])
                data = f.read(min(dynamic[1], 1 << 20))
                step, form = (16, "<QQ") if big else (8, "<II")
                tags = [struct.unpack(form, data[i:i + step]) for i in range(0, len(data) - step + 1, step)]
                strings = next((v for t, v in tags if t == 5), None)
                length = next((v for t, v in tags if t == 10), 0)

                def at(address):
                    return next((address - v + o for v, o, s in loads if address is not None
                                 and v <= address < v + s), None)
                place = at(strings)
                if place is not None:
                    f.seek(place)
                    text = f.read(min(length, 1 << 24))

                    def word(i):
                        return text[i:text.find(b"\0", i)].decode("utf-8", "replace")
                    for tag, value in tags:
                        if tag == 0:
                            break
                        if tag == 1:
                            needed.append(word(value))
                        elif tag == 14:
                            soname = word(value)
                        elif tag in (15, 29):
                            runpath = word(value)
                    # The tables of versions (DT_VERNEED, DT_VERDEF).
                    for kind, head, part in ((0x6ffffffe, "<HHIII", "<IHHII"), (0x6ffffffc, "<HHHHIII", "<II")):
                        table = at(next((v for t, v in tags if t == kind), None))
                        for _ in range(4096 if table is not None else 0):
                            f.seek(table)
                            row = struct.unpack(head, f.read(struct.calcsize(head)))
                            inner = table + row[-2]
                            for _ in range(row[1] if part == "<IHHII" else 1):
                                f.seek(inner)
                                one = struct.unpack(part, f.read(struct.calcsize(part)))
                                if part == "<II":
                                    gives.add(word(one[0]))
                                elif not one[1] & 2:        # one that it can do without
                                    asks.setdefault(word(row[2]), set()).add(word(one[3]))
                                inner += one[-1]
                            if not row[-1]:
                                break
                            table += row[-1]
            return Elf(64 if big else 32, machine, interpreter, needed, soname, runpath, asks, frozenset(gives))
    except (OSError, struct.error, ValueError, IndexError):
        return None


@functools.lru_cache(maxsize=None)
def shared_data(path):
    """What a program and a library have in common besides functions: the
    data of libraries that a program keeps a copy of, {name: size}; the data
    that a library offers, {name: size}; and whether the library then uses
    the program's copy, as it has to, or goes on using its own."""
    copied, offers, strong, asked = {}, {}, set(), set()
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            if head[:4] != b"\x7fELF" or len(head) < 52 or head[5] != 1:
                return copied, offers, True
            big = head[4] == 2
            at, each, count = (struct.unpack("<Q", head[40:48])[0], *struct.unpack("<HH", head[58:62])) if big \
                else (struct.unpack("<I", head[32:36])[0], *struct.unpack("<HH", head[46:50]))

            def part(row):
                f.seek(row[4])
                return f.read(row[5])
            f.seek(at)
            table = f.read(each * count)
            rows = list(struct.iter_unpack("<IIQQQQIIQQ" if big else "<10I", table))
            # SHT_DYNSYM: the names it shares with others.
            mine = next((i for i, row in enumerate(rows) if row[1] == 11), None)
            if mine is None:
                return copied, offers, True
            words, names = part(rows[rows[mine][6]]), []
            for row in struct.iter_unpack("<IBBHQQ" if big else "<IIIBBH", part(rows[mine])):
                at, info, where, size = (row[0], row[1], row[3], row[5]) if big else (row[0], row[3], row[5], row[2])
                name = words[at:words.find(b"\0", at)].decode("utf-8", "replace")
                names.append((name, size))
                if where and info & 15 == 1:        # data that is in this file
                    offers[name] = size
                    if info >> 4 == 1:              # and not only as one of several
                        strong.add(name)
            for row in rows:
                if row[1] not in (4, 9) or row[6] != mine:      # SHT_RELA, SHT_REL
                    continue
                form = ("<QQq" if big else "<IIi") if row[1] == 4 else ("<QQ" if big else "<II")
                for one in struct.iter_unpack(form, part(row)):
                    kind, which = (one[1] & 0xffffffff, one[1] >> 32) if big else (one[1] & 255, one[1] >> 8)
                    if kind in (5, 1024):           # R_X86_64_COPY, R_AARCH64_COPY
                        copied[names[which][0]] = names[which][1]
                    elif kind in (1, 6, 257, 1025):     # the address of it, as the loader finds it
                        asked.add(names[which][0])
    except (OSError, struct.error, ValueError, IndexError):
        return {}, {}, True
    # A library with a handful of names may just not use them itself.
    return copied, offers, len(strong) < 10 or bool(asked & strong)


def scan(folder):
    """Every program and library in folder: {path from folder: Elf}, and the
    languages its scripts are written in."""
    programs, scripts = {}, collections.Counter()
    for where, _, files in os.walk(folder):
        for name in files:
            path = os.path.join(where, name)
            if os.path.islink(path):
                continue
            try:
                with open(path, "rb") as f:
                    start = f.read(128)
            except OSError:
                continue
            if start[:4] == b"\x7fELF":
                found = elf(path)
                if found:
                    programs[os.path.relpath(path, folder)] = found
            elif start[:2] == b"#!":
                words = start[2:].split(b"\n")[0].decode("utf-8", "replace").split()
                if words and words[0].endswith("/env"):
                    words = [w for w in words[1:] if not w.startswith("-") and "=" not in w]
                if words:
                    language = re.sub(r"[\d.]+$", "", os.path.basename(words[0]))
                    scripts["python2" if os.path.basename(words[0]).startswith("python2") else language] += 1
    return programs, scripts


def _libraries():
    """{library: nixpkgs program}, from libraries.json ({program: "library library"})."""
    return {lib: attr for attr, libs in _load(os.path.join(PARTS, "libraries.json"), {}).items()
            for lib in libs.split()}


# Of these, all parts have to be of one build: Qt and wxWidgets.
ONE_BUILD = re.compile(r"(libQt[56]|libwx_)(Core\.|base)?")
# Part of every Linux's basic library, which every program finds.
BASIC = re.compile(r"^(ld-linux.*|lib(c|m|dl|pthread|rt|resolv|util|nsl|anl|mvec|crypt|thread_db|BrokenLocale))\.so\.")
GRAPHICS = re.compile(r"^lib(nvidia|cuda|nvcuvid|EGL_|GLX_|nvoptix|amdocl|ze_)")


def _place(folder, path):
    """Whether path (as a program of the package names it) is in folder; links
    are followed inside it."""
    for _ in range(20):
        full = os.path.join(folder, path.lstrip("/"))
        if not os.path.islink(full):
            return os.path.exists(full)
        target = os.readlink(full)
        path = target if target.startswith("/") else os.path.normpath(
            os.path.join("/", os.path.dirname(path), target))
    return False


class Needs:
    """Turns what a package asks for into names of nixpkgs."""

    def __init__(self, arch=False):
        names = _load(os.path.join(PARTS, "names.json"), {})
        # Arch's own names for what has another name in nixpkgs.
        self.arch = _load(os.path.join(PARTS, "arch.json"), {}) if arch else {}
        self.libraries = _libraries()
        self.lower = {lib.lower(): lib for lib in self.libraries}
        self.programs = names.get("programs", {})
        self.python = names.get("python", {})
        self.typelibs = names.get("typelibs", {})
        self.skip = re.compile("^(" + "|".join(names.get("skip", ["$^"])) + ")$")
        self.want = {"libs": [], "libs32": [], "programs": {}, "python": {}}
        self.needs_python = False

    def library(self, soname, bits=64):
        attr = self.libraries.get(soname)
        if attr:
            self.want["libs32" if bits == 32 else "libs"].append(attr)
        return bool(attr)

    def module(self, name, asked):
        name = name.lower().replace("_", "-")
        self.needs_python = True
        attrs = self.python.get(name, name)
        for attr in attrs.split():
            self.want["python"][attr] = asked

    def _debian_library(self, name):
        """libfoo2, libfoo-1.2-3t64: Debian's names of library packages say
        what the library is called."""
        m = re.match(r"(lib.+?)-?(\d[\d.]*)(t64|v5|[a-z]|debian\d*|ubuntu\d*)?(-\w+)?$", name)
        for base, version in ([(m.group(1), m.group(2))] if m else []) + [(name, "")]:
            lib = self.lower.get(f"{base}.so.{version}".rstrip(".").lower())
            if lib:
                return self.library(lib)
        return False

    def ask(self, names):
        """One thing it needs, under any of these names. What can't be had
        is found out by Nix (default.nix), which has the list of programs."""
        for name in names:
            m = re.match(r"(lib[^()\s]*\.so[^()\s]*)(\([^)]*\))?(\(64bit\))?", name)
            if m:       # an rpm names the libraries themselves
                return
            if name.startswith("/"):
                name = os.path.basename(name)
            if name in self.arch and not self.skip.match(name):
                attr = self.arch[name]
                if attr.startswith("python3Packages."):
                    self.needs_python = True
                    self.want["python"][attr.split(".", 1)[1]] = name
                else:
                    self.want["programs"][attr] = name
                return
            if name in self.programs:
                for attr in self.programs[name].split():
                    self.want["programs"][attr] = name
                return
            if not name or name.startswith("(") or self.skip.match(name):
                return
            m = re.match(r"gir1\.2-(.+)$", name)
            if m:
                for attr in self.typelibs.get(m.group(1), "").split():
                    self.want["libs"].append(attr)
                return
            m = re.match(r"python(?:3(?:\.\d+)?)?(?:-|dist\()([\w.-]+)", name)
            if m:
                self.module(m.group(1), name)
                return
            if re.match(r"python(3(\.\d+)?)?(\(abi\))?$", name):
                self.needs_python = True
                return
            if re.match(r"(perl|pkgconfig|font|ruby|npm|mvn|cmake|tex|golang|ocaml|kernel|group|user)\(", name):
                return
            if self._debian_library(name):
                return
        name = names[0]
        if re.match(r"lib.*\d", name):
            return          # a library: what the programs really use is looked at itself
        self.want["programs"][re.sub(r"^/usr/s?bin/", "", name)] = names[0]


LANGUAGES = {"perl": "perl", "ruby": "ruby", "node": "nodejs", "nodejs": "nodejs", "java": "jre",
             "mono": "mono", "lua": "lua", "wish": "tk", "tclsh": "tcl", "php": "php",
             "gjs": "gjs", "pwsh": "powershell", "zsh": "zsh", "fish": "fish", "ksh": "ksh"}
BIN = ("usr/bin", "bin", "usr/games", "usr/local/bin", "usr/local/games", "usr/sbin", "sbin")
NOT_MAIN = re.compile(r"(un)?install|setup|updat|crash|sandbox|^xdg-|^lib|\.so(\.|$)|helper|"
                      r"post(inst|rm)|pre(inst|rm)|config$|^chrome_", re.I)


def _commands(package, folder):
    """{name: path} of the commands a package brings."""
    out = {}
    for place in BIN:
        here = os.path.join(folder, place)
        if os.path.isdir(here) and not os.path.islink(here):
            for name in sorted(os.listdir(here)):
                path = os.path.join(here, name)
                if name in out or os.path.isdir(path) and not os.path.islink(path):
                    continue
                if os.path.islink(path):
                    if _place(folder, "/" + os.path.join(place, name)):
                        out[name] = "/" + os.path.join(place, name)
                elif os.access(path, os.X_OK):
                    out[name] = "/" + os.path.join(place, name)
    for name, target in package.more.get("links", {}).items():
        if name not in out and _place(folder, target):
            out[name] = target
    if not out and package.kind in ("deb", "rpm", "arch", "xbps", "slackware"):
        # Some makers link the command in a setup script, which isn't run.
        for top in ("opt", "usr/share", "usr/lib"):
            here = os.path.join(folder, top)
            for home in sorted(os.listdir(here)) if os.path.isdir(here) else []:
                place = os.path.join(here, home, "bin")
                for name in sorted(os.listdir(place)) if os.path.isdir(place) else []:
                    path = os.path.join(place, name)
                    if os.path.isfile(path) and os.access(path, os.X_OK) and not NOT_MAIN.search(name):
                        out.setdefault(name, f"/{top}/{home}/bin/{name}")
    return out


def _archive_programs(package, folder, programs):
    """The files of an archive that look like the program to open, the
    likeliest first."""
    home = os.path.join(folder, "opt", package.ident)
    if not os.path.isdir(home):
        return []
    plain = re.sub(r"[^a-z0-9]", "", package.ident)
    found = []
    for where, folders, files in os.walk(home):
        deep = os.path.relpath(where, home).count("/") + (where != home)
        if deep > 2:
            folders[:] = []
            continue
        for name in files:
            path = os.path.join(where, name)
            inner = os.path.relpath(path, folder)
            if os.path.islink(path) or NOT_MAIN.search(name):
                continue
            e = programs.get(inner)
            if e is None:
                with open(path, "rb") as f:
                    if f.read(2) != b"#!":
                        continue
            elif not e.interpreter and e.soname or name.endswith((".so", ".o", ".node")):
                continue
            own = re.sub(r"[^a-z0-9]", "", re.sub(r"\.(sh|x86_64|x86|py|bin|run)$", "", name.lower()))
            alike = own == plain or own.startswith(plain) or plain.startswith(own) and len(own) > 2
            start = own in ("start", "run", "play", "launch", "startgame", "game")
            place = os.path.basename(where)
            found.append(((not (alike or start), not (where == home or place == "bin"),
                           e is not None, deep, name), "/" + inner, alike or start))
    found.sort()
    return [(path, sure) for _, path, sure in found]


def _systems():
    """Where the programs that belong to Sona on this computer are: every
    place that commands and menu entries come from, but for what the person
    installed, and what Sona Manager's own package brings along for itself."""
    home, out = os.path.realpath(_home()), []
    for value, last in ((os.environ.get("PATH", ""), "bin"),
                        (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share", "share")):
        for place in value.split(os.pathsep):
            top, name = os.path.split(place.rstrip("/"))
            if name == last and top.startswith("/") and top not in out \
                    and not (top + "/").startswith((home + "/", _home() + "/", "/nix/store/")):
                out.append(top)
    return out


# What Sona and its updates run by name: no package takes its place, even one
# of the same name.
ALWAYS_OURS = re.compile(r"sona|sona-.*|nix|nix-.*|nixos-.*|linda|linda-.*|sudo|su|pkexec|passwd|systemctl"
                         r"|sh|bash|env|python3?|spd-say")


def _hidden(package, names, *places, every=False):
    """Those of these files of a package that Sona has too, in one of these
    places. What the person installs comes before what Sona has, so a
    package that happens to bring such a one would change what other
    programs run. One that is the package itself, such as a newer espeak-ng,
    does take its place, but not (every) when it starts by itself or answers
    other programs."""
    there = set()
    for place in places:
        there |= set(os.listdir(place)) if os.path.isdir(place) else set()

    def own(name):
        name = name.removesuffix(".desktop")
        return not every and name in (package.name, package.ident) and not ALWAYS_OURS.fullmatch(name)
    return sorted(n for n in set(names) & there if not own(n))


def _places(*inner):
    return [os.path.join(top, *inner) for top in _systems()]


def _service_places():
    """Where D-Bus looks for the programs it starts."""
    try:
        with open("/etc/dbus-1/session.conf", encoding="utf-8") as f:
            return _places("share", "dbus-1", "services") + re.findall(r"<servicedir>([^<]+)</servicedir>", f.read())
    except OSError:
        return _places("share", "dbus-1", "services")


def _services(package, folder):
    """The package's files that say what D-Bus starts for a name which
    something of Sona answers to."""
    here = os.path.join(folder, "usr", "share", "dbus-1", "services")
    out = []
    for file in sorted(os.listdir(here)) if os.path.isdir(here) else []:
        try:
            words = _small(_inside(folder, os.path.join(here, file)))
        except OSError:
            continue
        answers = [n.strip() + ".service" for n in re.findall(r"(?m)^\s*Name\s*=(.*)$", words)]
        if _hidden(package, [file, *answers], *_service_places(), every=True):
            out.append(file)
    return out


def _stay_ours(paths):
    """A package that was made with Nix goes into the profile as it is. Not
    when it has what Sona and its updates start by name."""
    found = [n for n in _bins(paths) if ALWAYS_OURS.fullmatch(n) and any(
        os.path.lexists(os.path.join(p, n)) for p in _places("bin"))]
    for inner, places, every in (
            (("share", "applications"), _places("share", "applications"), False),
            (("etc", "xdg", "autostart"), _places("etc", "xdg", "autostart") + ["/etc/xdg/autostart"], True),
            (("share", "dbus-1", "services"), _service_places(), True)):
        for path in paths:
            here = os.path.join(path, *inner)
            for name in sorted(os.listdir(here)) if os.path.isdir(here) else []:
                if (every or ALWAYS_OURS.fullmatch(name.removesuffix(".desktop"))) and any(
                        os.path.lexists(os.path.join(p, name)) for p in places):
                    found.append(name)
    if found:
        raise PackageError(f"It has its own {_and(list(dict.fromkeys(found))[:4])}, which Sona has already and "
                           "other programs depend on. So it can't be installed this way. If that is a program "
                           "that you added to Sona, remove that one first.")


# Packages with a part of a program: when one of these isn't there, nothing in
# nixpkgs takes its place.
PART = re.compile(r"(?!x11-|xfonts-|dbus-|libpam)(.+-(data|common|sounds?|music|assets|resources|maps|levels)|fonts-.+|ttf-.+)(:\w+)?$")


def plan(package, folder):
    """Everything Nix has to know to make a package of the files in folder."""
    # Where this looks itself: a link could lead it to the person's files.
    for inner in ("usr", "etc", "opt", "usr/share", "usr/lib", "etc/ld.so.conf.d", "usr/share/dbus-1/services",
                  "opt/" + package.ident if package.kind in ("archive", "appimage") else "opt"):
        if os.path.lexists(os.path.join(folder, inner)) and not (
                os.path.realpath(os.path.join(folder, inner)) + "/").startswith(os.path.realpath(folder) + "/"):
            raise PackageError(f"The folder {inner} in it is a link that leads out of the package. No "
                               "proper package has that, so it isn't installed.")
    programs, scripts = scan(folder)
    here = {"x86_64": {62, 3}, "aarch64": {183}}.get(os.uname().machine, set())
    if programs and not any(e.machine in here for e in programs.values()):
        raise PackageError(f"The programs in {package.title} are made for another kind of processor.")
    programs = {p: e for p, e in programs.items() if e.machine in here}
    # A library for musl (Alpine, Void's musl) can't work with this one's.
    if programs and all("ld-musl" in e.interpreter for e in programs.values() if e.interpreter) \
            and any(e.interpreter for e in programs.values()):
        raise PackageError(f"{package.title} is made for a Linux with another kind of basic library "
                           "(musl), and can't run on Sona. Look for the one for glibc.")
    needs = Needs(arch=package.kind == "arch")
    absent = []
    own = {os.path.basename(p) for p in programs} | {e.soname for e in programs.values()}
    for where, _, files in os.walk(folder):
        own |= {f for f in files if ".so" in f}
    brought = _brought(own)
    for e in programs.values():
        for lib in e.needed:
            lib = os.path.basename(lib)
            if lib not in own and not GRAPHICS.match(lib) and not BASIC.match(lib) \
                    and (_build_of(lib) in brought or not needs.library(lib, e.bits)):
                absent.append(lib)
    lacking = []
    for each in [package, *package.beside]:
        names = {package.name, *package.gives, *(n for p in package.beside for n in (p.name, *p.gives))}
        for asked in each.needs:
            if not names & set(asked):
                needs.ask(asked)
                if all(PART.match(n) for n in asked):
                    lacking.append(asked[0].split(":")[0])
    for language in scripts:
        if language.startswith("python"):
            needs.needs_python = needs.needs_python or language != "python2"
            if language == "python2":
                needs.want["programs"]["python2"] = "Python 2"
        elif language in LANGUAGES:
            needs.want["programs"][LANGUAGES[language]] = language
    commands, env, hidden = {}, {}, []
    home = f"/opt/{package.ident}"
    desktops = "usr/share/applications"
    writable = ""
    if package.kind == "appimage":
        commands = {package.ident: {"run": [home + "/AppRun"]}}
        env = {"APPDIR": home, "APPIMAGE": home + "/AppRun", "ARGV0": package.ident}
        desktops = home.lstrip("/")
    elif package.kind == "snap":
        commands, env = _snap(package)
        desktops = f"snap/{package.name}/current/meta/gui"
    elif package.kind == "archive" and os.path.isdir(os.path.join(folder, home.lstrip("/"))):
        found = _archive_programs(package, folder, programs)
        if package.choice:
            found = [(package.choice, True)]
        elif not found:
            raise NotAPackage(
                "It holds the source code of a program, not a program that is ready to run. See if "
                "its maker has a package for Linux, such as a .deb or .rpm file or an AppImage."
                if package.more.get("source") else "There is no program for Linux in it.")
        elif len(found) > 1 and [s for _, s in found].count(True) != 1:
            package.choices = [(p, p.removeprefix(home + "/")) for p, _ in found[:40]]
            return None
        main = next((p for p, sure in found if sure), found[0][0])
        os.chmod(os.path.join(folder, main.lstrip("/")), 0o755)
        start = {"run": ["./" + os.path.basename(main)], "in": os.path.dirname(main)}
        commands = {package.ident: start}
        # Its own name too (ripgrep's is rg), unless that is another command.
        if "." not in os.path.basename(main) and not shutil.which(os.path.basename(main)):
            commands[os.path.basename(main)] = start
        desktops = home.lstrip("/")
        # A game from an archive keeps its scores beside itself.
        writable = home
    else:
        commands = {name: {"run": [path]} for name, path in _commands(package, folder).items()}
    hidden = _hidden(package, commands, *_places("bin"))
    if desktops == "usr/share/applications":
        commands = {n: c for n, c in commands.items() if n not in hidden}
    else:
        # Its only ones, which the menu starts: under another name.
        commands, hidden = {n + "-2" if n in hidden else n: c for n, c in commands.items()}, []
    menu = [f for _, _, files in os.walk(os.path.join(folder, desktops)) for f in files]
    start = os.path.join(folder, "etc", "xdg", "autostart")
    ours = {"menu": _hidden(package, [*menu, package.ident + ".desktop"], *_places("share", "applications")),
            "start": _hidden(package, os.listdir(start) if os.path.isdir(start) else [],
                             *_places("etc", "xdg", "autostart"), "/etc/xdg/autostart", every=True),
            "services": _services(package, folder)}
    python = ""
    if needs.needs_python:
        seen = collections.Counter(re.findall(
            r"\.cpython-3(\d\d)-[\w-]+\.so", "\n".join(
                os.path.relpath(os.path.join(w, f), folder) for w, _, fs in os.walk(folder) for f in fs)))
        python = f"python3{seen.most_common(1)[0][0]}" if seen else "python3"
    paths = []
    for where, folders, _ in os.walk(os.path.join(folder, "usr")):
        if os.path.basename(where) in ("site-packages", "dist-packages"):
            if re.fullmatch(r"[\w./+-]+", os.path.relpath(where, folder)):
                paths.append("/" + os.path.relpath(where, folder))
            folders[:] = []
    if paths:
        env["PYTHONPATH"] = ":".join(sorted(paths))
    if os.path.isdir(os.path.join(folder, "usr", "share", "perl5")):
        env["PERL5LIB"] = "/usr/share/perl5"
    folders = []
    listed = os.path.join(folder, "etc", "ld.so.conf.d")
    for file in sorted(os.listdir(listed)) if os.path.isdir(listed) else []:
        try:
            folders += [ln.strip() for ln in _small(os.path.join(listed, file)).splitlines()
                        if re.fullmatch(r"/[\w./+-]+", ln.strip())]
        except OSError:
            continue
    if folders:
        env["LD_LIBRARY_PATH"] = ":".join(folders)
    wished, bridge = [], _java_bridge(folder)
    if any("libgtk-x11-2.0.so.0" in e.needed for e in programs.values()):
        # GTK 2 tells a screen reader about its windows with these two. NixOS
        # has the second; the first comes with GTK 2, which it has no more.
        env.update(GTK_MODULES="gail:atk-bridge", GTK_PATH="/usr/lib/gtk-2.0${GTK_PATH:+:$GTK_PATH}")
        if "libgail.so" not in own:
            wished.append("libgail-common")
    if bridge:
        needs.want["programs"].update(bridge.pop("programs"))
        env.update(bridge)
    elif _own_java(folder) or any(re.match(r"(?!.*headless)(default-jre|openjdk-\d+-jre|java\d*-runtime)", n)
                                  for p in [package, *package.beside] for asked in p.needs for n in asked):
        wished.append("libatk-wrapper-java-jni")
    # Windows that tell a screen reader nothing.
    uses = {lib for e in programs.values() for lib in e.needed}
    silent = {kind for kind, libs in SILENT.items() if any(re.match(libs, lib) for lib in uses)}
    asks = {n for asked in package.needs for n in asked}
    if "wish" in scripts or any(re.fullmatch(r"(python3?-|perl-)?tk(inter|\d[\d.]*)?", n) for n in asks):
        silent.add("Tk")
    if any(re.match(SPEAKING, lib) for lib in uses) or any(re.match(r"gir1\.2-(gtk|wx|webkit)", n) for n in asks):
        silent = set()
    if "libgail-common" in wished:
        silent.add("GTK 2")
    if ("libatk-wrapper-java-jni" in wished or not bridge and _own_java(folder) is False) and not any(
            "swt" in f for _, _, files in os.walk(folder) for f in files):      # (made with GTK 3)
        silent.add("Java")
    return {
        "pname": package.ident, "version": package.nix_version, "title": package.title,
        "kind": package.kind, "about": package.about, "tree": folder, "env": env,
        "commands": commands, "hidden": hidden, "desktops": desktops, "writable": writable,
        "libs": sorted(set(needs.want["libs"])), "libs32": sorted(set(needs.want["libs32"])),
        "multi": any(e.bits == 32 for e in programs.values()),
        "programs": needs.want["programs"], "python": python, "modules": needs.want["python"],
        "ours": ours, "lacking": sorted(set(lacking)), "absent": sorted(set(absent)), "wished": wished,
        "silent": sorted(silent),
    }


# The libraries that windows are made with: those without a word for a screen
# reader, and those that have them.
SILENT = {"FLTK": r"libfltk[._]", "Tk": r"libtk\d", "Motif": r"libXm\.", "Xaw": r"libXaw\d?\."}
SPEAKING = r"libgtk-(x11-2|3|4)|libQt\d(Widgets|Quick)|libwx_gtk|libSDL"


def _own_java(folder):
    """Whether a package brings a Java that its bridge to a screen reader
    works with; None when it brings none. Many bring only the parts that they
    use: without the second of these two, the bridge would keep the program
    from starting."""
    for where, _, files in os.walk(folder):
        if "release" in files and os.path.isfile(os.path.join(where, "lib", "server", "libjvm.so")):
            try:
                said = _small(os.path.join(where, "release")).split('"')
            except OSError:
                continue
            return {"java.desktop", "java.management"} <= {n for part in said for n in part.split()}
    return None


def _java_bridge(folder):
    """What makes Java tell a screen reader about its windows, when the
    package source's own part for that (Debian's libatk-wrapper-java-jni) is
    here: it asks for two small programs, one of them by its full path."""
    jar, lib = "usr/share/java/java-atk-wrapper.jar", "libatk-wrapper.so"
    place = next((w for w, _, files in os.walk(os.path.join(folder, "usr", "lib")) if lib in files), None)
    if not place or not os.path.exists(os.path.join(folder, jar)):
        return {}
    return {"programs": {"xprop": "xprop", "dbus": "dbus-send"}, "JAVA_TOOL_OPTIONS": " ".join([
        "-Djavax.accessibility.assistive_technologies=org.GNOME.Accessibility.AtkWrapper",
        "-Xbootclasspath/a:/" + jar, "-Dsun.boot.library.path=/" + os.path.relpath(place, folder)])
        + "${JAVA_TOOL_OPTIONS:+ $JAVA_TOOL_OPTIONS}"}


def wanted(package):
    """The names of the packages that this one asks for and that have to come
    from where it comes from (sona_package_sources.py): with the libraries
    that nixpkgs doesn't have, and the other parts of the program."""
    folder = tempfile.mkdtemp(prefix="make-", dir=_work())
    try:
        for each in [*package.beside, package]:
            unpack(each, os.path.join(folder, "files"))
        said = plan(package, os.path.join(folder, "files"))
    finally:
        _wipe(folder)
    needs, out = Needs(), []
    for lib in said["absent"]:
        # By its name, or else every library that it asks for and that
        # nixpkgs doesn't have under that name.
        out += _where(package, [lib]) or [
            n for p in [package, *package.beside] for asked in p.needs for n in asked[:1]
            if re.match(r"lib.*\d", n) and not needs._debian_library(n)]
    out = [n for n in out if not needs.skip.match(n)]
    for name in (n for p in [package, *package.beside] for asked in p.needs for n in asked):
        # Compiled parts of a Perl program work with one version of Perl only.
        m = re.fullmatch(r"perlapi-(5\.\d+)[\d.]*", name)
        if m:
            out += ["perl", "perl-base", "perl-modules-" + m.group(1), "libperl" + m.group(1)]
    return list(dict.fromkeys(out + said["lacking"] + said["wished"]))


def _environment(said):
    """The environment in a snap's own words, which may use $SNAP and so on."""
    return {str(k): re.sub(r'(["`\\])', r"\\\1", str(v)).replace("$(", "\\$(")
            for k, v in (said.get("environment") or {}).items() if re.fullmatch(r"[A-Za-z_]\w*", str(k))}


def _snap(package):
    """The commands of a snap, and what its programs find in their environment."""
    said = package.more["snap"]
    home = f"/snap/{package.name}/current"
    env = {"SNAP": home, "SNAP_NAME": package.name, "SNAP_INSTANCE_NAME": package.name,
           "SNAP_VERSION": package.nix_version, "SNAP_ARCH": "amd64", "SNAP_REVISION": "1",
           "SNAP_USER_DATA": "$HOME/snap/" + package.name + "/current",
           "SNAP_USER_COMMON": "$HOME/snap/" + package.name + "/common",
           "SNAP_DATA": f"/var/snap/{package.name}/current",
           "SNAP_COMMON": f"/var/snap/{package.name}/common",
           "PATH": f"{home}/usr/sbin:{home}/usr/bin:{home}/sbin:{home}/bin:$PATH",
           "XDG_DATA_DIRS": f"{home}/share:{home}/usr/share:$XDG_DATA_DIRS"}
    env.update(_environment(said))
    libraries = [home + p for p in ("/lib", "/usr/lib", "/lib/x86_64-linux-gnu", "/usr/lib/x86_64-linux-gnu")]
    env["LD_LIBRARY_PATH"] = ":".join(libraries)
    # The script that many snaps start with looks for a second snap, with
    # the desktop's libraries, and ends without it. Those libraries are
    # here anyway.
    plugs = [*(said.get("plugs") or {}).values()]
    shared = any(isinstance(p, dict) and p.get("interface") == "content" for p in plugs)
    commands = {}
    for name, app in (said.get("apps") or {}).items():
        if app.get("daemon") or not app.get("command"):
            continue
        run = shlex.split(app["command"])
        chain = [] if shared else [home + "/" + c for c in app.get("command-chain") or []]
        commands[name if name == package.name else f"{package.name}.{name}"] = {
            "run": [*chain, home + "/" + run[0].removeprefix("$SNAP/"), *run[1:]],
            "env": _environment(app)}
    if not commands:
        raise NotAPackage(f"{package.title} is a service for a server, with no program to open.")
    return commands, env


# ---------- making a Nix package of it ----------

class Made:
    """A package that is built, and not yet installed."""

    def __init__(self, package, paths, report, folder=None):
        self.package, self.paths, self.report, self.folder = package, paths, report, folder

    def forget(self):
        if self.folder:
            _wipe(self.folder)
        self.package.forget()


def _nix(args, **more):
    return subprocess.run(["nix", "--extra-experimental-features", "nix-command flakes", *args],
                          capture_output=True, text=True, **more)


def _nixpkgs():
    """The folder of this computer's own nixpkgs."""
    ref = manager.nixpkgs_ref() if manager else "nixpkgs"
    if ref.startswith("path:/"):
        return ref.removeprefix("path:")
    # Nix can also name a folder that it has not written yet: then the second.
    for what, where in (("metadata", "path"), ("prefetch", "storePath")):
        out = _nix(["flake", what, "--json", ref])
        try:
            folder = json.loads(out.stdout)[where]
        except (ValueError, KeyError):
            continue
        if os.path.isdir(folder):
            return folder
    raise PackageError("NixOS's list of programs can't be read. Is the internet connected?")


def _build(args, log):
    """nix build, with how far it is said: the store paths it printed."""
    cmd = ["nix", "--extra-experimental-features", "nix-command flakes", "build",
           "--print-out-paths", "-I", "nixpkgs=" + _nixpkgs(), *args]
    said = []

    def note(line):
        said.append(line)
        if line.startswith(("Progress:", "Percent:")):
            log(line)
    if manager:
        ok = manager.run_nix(cmd, manager.Progress(note), timeout=4 * 3600)
    else:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        said, ok = p.stdout.splitlines(), p.returncode == 0
    if not ok:
        for line in said[-60:]:
            log(line)
        errors = [ln.split("error:", 1)[1].strip() for ln in said if "error:" in ln]
        why = next((e for e in reversed(errors) if e and not e.startswith(
            ("builder for", "Cannot build", "1 dependencies", "build of", "some substitutes for"))
                    and "but there is no substituter" not in e), "")
        words = manager.download_words() if manager else ""
        raise PackageError("Nix couldn't make a package of it." + (
            words or (f" This may be why: {why[:400]}" if why else " The Log has the details.")))
    # The lists of what Nix is going to fetch have them too, with spaces before.
    return [ln for ln in map(str.rstrip, said) if re.fullmatch(r"/nix/store/[a-z0-9]{32}-\S+", ln)]


def _room(package, folder):
    """Stop before the disk is full: what is packed takes about four times
    its size while it is made ready."""
    need = 4 * sum(os.path.getsize(p.path) for p in [package, *package.beside] if os.path.isfile(p.path))
    free = shutil.disk_usage(folder).free
    if free < need + 3 * 10 ** 8:
        raise PackageError(f"There isn't enough free space on the disk: {package.title} needs about "
                           f"{size_words(need + 3 * 10 ** 8)}, and {size_words(free)} is free.")


def make(package, log=lambda line: None):
    """Build a Nix package of the file. None when package.choices has to be
    asked first (then again, with package.choice). Nothing is installed."""
    folder = tempfile.mkdtemp(prefix="make-", dir=_work())
    try:
        _room(package, folder)
        if package.kind == "closure":
            return _make_closure(package, folder, log)
        if package.kind in ("nix", "flake"):
            return _make_nix(package, folder, log)
        if package.kind == "recipe":
            made = make(recipes.make(package, folder, log), log)
            _wipe(folder)
            return made
        log("Progress: Unpacking.")
        files = os.path.join(folder, "files")
        for each in [*package.beside, package]:
            unpack(each, files)
        wanted = plan(package, files)
        if wanted is None:
            _wipe(folder)
            return None
        spec = os.path.join(folder, "spec.json")
        _save(spec, wanted)
        log("Progress: Making a package for Sona.")
        link = os.path.join(folder, "result")
        paths = _build(["--impure", "--out-link", link, "-f", os.path.join(PARTS, "default.nix"),
                        "--argstr", "nixpkgs", _nixpkgs(), "--argstr", "spec", spec,
                        "--argstr", "tool", os.path.join(HERE, "sona_package_files.py")], log)
        _wipe(files)
        report = _load(os.path.join(paths[-1], "share", "sona-package", package.ident + ".json"), {})
        return Made(package, paths[-1:], report, folder)
    except BaseException:
        _wipe(folder)
        package.forget()
        raise


def _everyday(folder):
    """Whether this is a folder with all kinds of files of the person in it,
    such as Downloads (in any language), and not one of a project."""
    places = [_home(), "/tmp", *(_home(n) for n in ("Downloads", "Desktop", "Documents"))]
    try:
        with open(os.path.join(os.environ.get("XDG_CONFIG_HOME") or _home(".config"), "user-dirs.dirs"),
                  encoding="utf-8") as f:
            places += [p.replace("$HOME", _home()) for p in re.findall(r'(?m)^\s*XDG_\w+_DIR="?([^"\n]+)', f.read())]
    except OSError:
        pass
    return os.path.realpath(folder) in map(os.path.realpath, places)


def _alone(path, folder):
    """Nix copies or reads the whole folder that a recipe is in. So one in
    Downloads goes into a folder of its own first."""
    if not _everyday(os.path.dirname(path)):
        return path
    alone = os.path.join(folder, "recipe")
    os.makedirs(alone)
    for name in {os.path.basename(path), "flake.lock"} if path.endswith("/flake.nix") else {os.path.basename(path)}:
        if os.path.exists(os.path.join(os.path.dirname(path), name)):
            shutil.copy(os.path.join(os.path.dirname(path), name), alone)
    return os.path.join(alone, os.path.basename(path))


def _make_nix(package, folder, log):
    path = package.path
    if os.path.isfile(path) and not package.more.get("text"):
        # An archive of a whole project.
        files = os.path.join(folder, "files")
        os.makedirs(files)
        out = _run(["bsdtar", "-C", files, "-xf", path])
        _untar((out.returncode, out.stderr.decode("utf-8", "replace")))
        path = files
    if os.path.isdir(path):
        homes = [path, *(os.path.join(path, n) for n in sorted(os.listdir(path)))]
        path = next((os.path.join(home, n) for home in homes for n in ("flake.nix", "package.nix", "default.nix")
                     if os.path.isfile(os.path.join(home, n))), None)
        if not path:
            raise PackageError("There is no Nix recipe in it that can be read.")
    log("Progress: Building it.")
    link = ["--out-link", os.path.join(folder, "result")]
    # Somebody else's recipe is a program that Nix runs to find out what to
    # build. It gets to read its own folder and nixpkgs, and nothing else of
    # this computer: a flake by itself, any other by these settings.
    path = os.path.realpath(_alone(path, folder))
    if os.path.basename(path) == "flake.nix":
        paths = _build([*link, "--no-write-lock-file", "path:" + os.path.dirname(path)], log)
    else:
        paths = _build(["--impure", "--option", "restrict-eval", "true", "--option", "allowed-uris",
                        "https:// http://", "-I", "recipe=" + os.path.dirname(path),
                        "-I", "sona=" + os.path.realpath(PARTS), *link,
                        "-f", os.path.realpath(os.path.join(PARTS, "recipe.nix")),
                        "--argstr", "nixpkgs", _nixpkgs(), "--argstr", "file", path], log)
    _stay_ours(paths)
    return Made(package, paths, {"menu": _menu(paths), "commands": _bins(paths)}, folder)


def _menu(paths):
    """The names in the menu of what is in these store paths: [[name, file]]."""
    out = []
    for path in paths:
        here = os.path.join(path, "share", "applications")
        for file in sorted(os.listdir(here)) if os.path.isdir(here) else []:
            if file.endswith(".desktop"):
                try:
                    with open(os.path.join(here, file), encoding="utf-8", errors="replace") as f:
                        entry = _desktop(f.read())
                except OSError:
                    continue
                if entry.get("NoDisplay", "").lower() != "true" and entry.get("Name"):
                    out.append([entry["Name"], os.path.join(here, file)])
    return out


def _bins(paths):
    return sorted({n for p in paths if os.path.isdir(os.path.join(p, "bin"))
                   for n in os.listdir(os.path.join(p, "bin")) if not n.startswith(".")})


def _make_closure(package, folder, log):
    """A ready-built package for Sona. Nobody signed it. Put into the store
    as it is, which only the administrator can, it could claim the name of
    a part of the system that isn't there yet, and a later update would
    take that for its own. So it goes into a store of its own in the
    scratch folder first, and from there into this computer's under names
    made from what is in it. Nobody can claim such a name, so Nix takes
    it from anyone, and nothing here runs as the administrator."""
    log("Progress: Unpacking.")
    alone = os.path.join(folder, "store")
    p = _unpacked(package.path)
    out = subprocess.run(["nix-store", "--store", alone, "--import"], stdin=p.stdout,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
    p.stdout.close()
    p.wait()
    if out.returncode:
        raise PackageError("It couldn't be unpacked: " + (_reason(out.stderr) or "the file may be damaged."))
    log("Progress: Putting it in this computer's store.")
    tops = package.more["tops"]
    out = _nix(["store", "make-content-addressed", "--json", "--from", alone, *tops])
    try:
        new = {os.path.basename(a): "/nix/store/" + os.path.basename(b)
               for a, b in json.loads(out.stdout)["rewrites"].items()}
        paths = [new[os.path.basename(t)] for t in tops]
    except (ValueError, KeyError, AttributeError):
        raise PackageError("It couldn't be put in this computer's store: " + _reason(out.stderr)) from None
    # Kept from being cleaned away until it is installed.
    _nix(["build", "--out-link", os.path.join(folder, "result"), *paths])
    if not all(os.path.exists(p) for p in paths):
        raise PackageError("The package didn't reach this computer's store.")
    _stay_ours(paths)
    return Made(package, paths, {"menu": _menu(paths), "commands": _bins(paths)}, folder)


def _where(package, libs):
    """Which of the packages that it asks for have these libraries, going by
    their names: libfoo_bar.so.1.2 is in libfoo-bar1.2."""
    def plain(name):
        return re.sub(r"[^a-z0-9]", "", name.lower())

    def alike(lib, name):
        lib, _, number = lib.partition(".so")
        number = number.lstrip(".").split(".")[0]
        if lib.startswith("libwx_"):    # libwx_gtk3u_core-3.2.so.0 is in libwxgtk3.2-1t64
            return name.startswith("libwxbase" if "base" in lib else "libwxgtk")
        if lib.startswith("libicu"):    # libicui18n.so.76 is in libicu76
            return name == "libicu" + number
        # Also libcurl3t64-gnutls, which has libcurl-gnutls.so.4.
        return re.fullmatch(re.escape(plain(lib)) + r"\d.*", plain(name)) or plain(lib) == plain(
            re.sub(r"\d[\d.]*(t64|v5)?(?=-|$)", "", name))
    asked = dict.fromkeys(n for p in [package, *package.beside] for names in p.needs for n in names
                          if re.fullmatch(r"lib[\w.+-]*\d[\w.+-]*", n)
                          and not re.search(r"-(data|common|dev|bin|doc|dbg|tools|utils)$", n))
    return list(dict.fromkeys(n for lib in libs if not BASIC.match(lib) for n in asked if alike(lib, n)))


def problem(made):
    """What speaks against installing it, in words, or ""."""
    missing, lacking = made.report.get("missing", []), made.report.get("lacking", [])
    if any(BASIC.match(lib) for lib in missing):
        return (f"{made.package.title} is made for a newer Linux than this one: it needs a newer version of the "
                "basic library that every program uses. It won't start. An update of Sona may bring that, or "
                "its maker may have a file for older Linuxes. Install it anyway?")
    if lacking and not missing and made.package.more.get("origin"):     # it was looked for there
        return (f"{made.package.title} is only a part of the program without {_and(lacking)}, which its package "
                "source doesn't have. It may not start. Install it anyway?")
    if lacking and not missing:
        return (f"{made.package.title} is only a part of the program without {_and(lacking)}, and may not "
                f"start. Better: download {_and(lacking)} from where this file came from, into the same "
                "folder, and open this file again. Install it anyway?")
    if missing and set(missing) == set(made.report.get("unfit", ())) and not made.package.more.get("origin"):
        # Here, but of another build than the program wants.
        families = {"libQt5": "Qt 5", "libQt6": "Qt 6", "libwx_": "wxWidgets"}
        libs = _and(list(dict.fromkeys(families.get(_build_of(lib), lib) for lib in missing))[:4])
        return (f"{made.package.title} only works with {libs} as the Linux has it that the program was made for, "
                "and not with the one that NixOS has. It probably won't start. See if its maker also has an "
                "AppImage, which brings what it needs, or look for the program in Get Software, or in Debian and "
                "Ubuntu Programs. Install it anyway?")
    if missing:
        libs = _and(missing[:4]) + (f" and {len(missing) - 4} more" if len(missing) > 4 else "")
        where = _where(made.package, missing)
        if made.package.more.get("origin"):     # it was looked for there
            return (f"{made.package.title} needs {libs}, which neither NixOS nor its package source has. It "
                    "probably won't start. Install it anyway?")
        how = "" if where else "See if its maker also has an AppImage, which brings what it needs. "
        if where + lacking:
            how += (f"Better: download {_and(where + lacking)} from where this file came from, into the same "
                    "folder, and open this file again. ")
        return (f"{made.package.title} needs {libs}, which NixOS doesn't have. It probably won't "
                f"start. {how}Install it anyway?")
    if made.package.kind in CONVERTED and not (
            made.report.get("commands") or made.report.get("menu") or made.report.get("voices")
            or made.report.get("parts")):
        if made.report.get("hidden"):
            return f"Sona has everything that is in {made.package.title} already. Install it anyway?"
        return (f"There is no program to open in {made.package.title}. It is a part that other "
                "programs use. Install it anyway?")
    silent = made.report.get("silent", [])
    if silent:
        better = "" if made.package.more.get("origin") or not {"Java", "GTK 2"} & set(silent) else (
            "If Debian and Ubuntu Programs has it, take it from there: that one comes with what a screen "
            "reader needs. ")
        return (f"{made.package.title} makes its windows with {_and(silent)}, and they tell a screen reader "
                f"nothing. Linda and Orca would only say the title of a window. {better}Install it anyway?")
    return ""


# ---------- installed ----------

def _profile():
    """{name in the profile: [store paths]} of this person, or None when Nix
    can't say it."""
    out = _nix(["profile", "list", "--json"])
    try:
        elements = json.loads(out.stdout)["elements"] if out.returncode == 0 else None
    except (ValueError, KeyError):
        elements = None
    if elements is None:
        return None
    if isinstance(elements, list):
        elements = dict(enumerate(elements))
    return {str(n): e.get("storePaths", []) for n, e in elements.items()}


def remembered():
    """What installed() gives, from the notes alone: at once."""
    have = _load(state_file(), {}).get("installed", {})
    return have if isinstance(have, dict) else {}


def details(name, entry):
    """Everything about an installed one, a line for each thing."""
    lines = [entry["title"]]
    if entry.get("about"):
        lines.append(entry["about"])
    if entry.get("version"):
        lines.append("Version: " + entry["version"])
    lines.append(f"Made from: {entry.get('file', '')}, {KINDS.get(entry.get('kind'), 'a package')}")
    if entry.get("origin") and sources:
        lines.append(f"From the package source: {sources.name_of(entry['origin'])}")
    if entry.get("when"):
        lines.append("Installed: " + time.strftime("%A %d %B %Y, %H:%M", time.localtime(entry["when"])))
    menu = list(dict.fromkeys(n for n, _ in entry.get("menu", [])))
    lines.append("In the menu as: " + _and(menu) if menu else "It has no entry in the menu.")
    if entry.get("commands"):
        lines.append("Commands for a terminal: " + ", ".join(entry["commands"]))
    if entry.get("voices"):
        lines.append("Speech engines: " + ", ".join(entry["voices"]))
    if os.path.isdir(os.path.join(own_folder(name), "files")):
        lines.append("Its own folder, where it saves things: " + os.path.join(own_folder(name), "files"))
    lines += ["Installed for your account only.", NOT_CHECKED]
    return "\n".join(lines)


class _Busy:
    """Held while something is installed or removed: for a moment neither the
    old nor the new one is there, and installed(), asked from another thread
    or by another Sona Manager, must not take that for a removal."""

    def __init__(self):
        self.thread, self.deep, self.file = threading.RLock(), 0, None

    def acquire(self, blocking=True):
        if not self.thread.acquire(blocking=blocking):
            return False
        if not self.deep:
            try:
                os.makedirs(os.path.dirname(state_file()), exist_ok=True)
                self.file = open(state_file() + ".lock", "a", encoding="utf-8")
                fcntl.flock(self.file, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:
                self.file.close()
                self.thread.release()
                return False
            except OSError:
                pass        # a folder that can't lock files
        self.deep += 1
        return True

    def release(self):
        self.deep -= 1
        if not self.deep and self.file:
            self.file.close()
            self.file = None
        self.thread.release()

    def __enter__(self):
        self.acquire()

    def __exit__(self, *_):
        self.release()


_busy = _Busy()


def installed():
    """{name: what is known of it} for the packages this person installed
    from files. One that was removed some other way is forgotten here too."""
    if not _busy.acquire(blocking=False):
        return remembered()
    try:
        return _installed()
    finally:
        _busy.release()


def _installed():
    state = _load(state_file(), {})
    have = state.get("installed", {})
    if not isinstance(have, dict):
        return {}
    profile = _profile() if have else {}
    flatpaks = None
    gone = []
    for name, entry in have.items():
        if entry.get("flatpak"):
            # With Flatpak switched off they are still there, and can't be asked.
            if not manager or not manager.flatpak_on():
                continue
            if flatpaks is None:
                flatpaks = {a.removeprefix("flatpak:") for a, _ in manager.flatpak_installed()}
            if entry["flatpak"] not in flatpaks:
                gone.append(name)
        elif profile is not None:
            there = {p for paths in profile.values() for p in paths}
            if not set(entry.get("paths", [])) & there:
                gone.append(name)
    if gone:
        for name in gone:
            _take_voices_away(have[name].get("voices", []))
            _take_own_away(name)
            del have[name]
        _save(state_file(), {**state, "installed": have})
    return have


def _remember(name, entry):
    state = _load(state_file(), {})
    have = state.get("installed", {})
    have = have if isinstance(have, dict) else {}
    have.pop(name, None)
    if entry is not None:
        have[name] = entry
    _save(state_file(), {**state, "installed": have})


def _out_of_profile(paths):
    profile = _profile()
    if profile is None:
        raise PackageError("Nix can't say what is installed, so nothing was changed. Try again.")
    for name, there in profile.items():
        if set(there) & set(paths):
            r = _nix(["profile", "remove", name])
            if r.returncode:
                raise PackageError("Couldn't remove it: " + _reason(r.stderr))


def _reason(text):
    return next((ln.split("error:", 1)[1].strip() for ln in text.splitlines()
                 if "error:" in ln and ln.split("error:", 1)[1].strip()), text.strip()[-300:])


def add(made, log=lambda line: None):
    """Install what make() built, for this person. Returns what to say."""
    try:
        with _busy:
            return _add(made)
    finally:
        made.forget()


def _add(made):
    package, name = made.package, made.package.ident
    old = installed().get(name)
    if old:
        _out_of_profile(old.get("paths", []))
    clash = ""
    # A file that another program of theirs has too, such as a manual page:
    # the other program's stays the one in use, and this one comes after it.
    for priority in ((), ("--priority", "6"), ("--priority", "7"), ("--priority", "8"), ("--priority", "9")):
        r = _nix(["profile", "add", *priority, *made.paths])
        if r.returncode == 0 or "conflict" not in r.stderr:
            break
        m = re.search(r"nix profile remove '?([^\s']+)", r.stderr)
        clash = clash or (m.group(1) if m else "another program of yours")
    if r.returncode:
        if old:
            _nix(["profile", "add", *old.get("paths", [])])
        raise PackageError(f"{package.title} is ready, but couldn't be installed: {_reason(r.stderr)}")
    entry = {"title": package.title, "version": package.version, "kind": package.kind,
             "about": package.about, "file": os.path.basename(package.path), "paths": made.paths,
             "menu": made.report.get("menu", []), "commands": made.report.get("commands", []),
             "when": int(time.time()), "voices": (old or {}).get("voices", [])}
    if package.more.get("origin"):
        # For newer versions, also of the parts that came with it (update in
        # sona_package_sources.py).
        entry.update(origin=package.more["origin"], parts={p.name: p.version for p in package.beside},
                     despite=bool(problem(made)))
    # Known from here on, also when something goes wrong with its voices.
    _remember(name, entry)
    entry["voices"] = _add_voices(name, made.paths)
    if old:
        _take_voices_away([v for v in old.get("voices", []) if v not in entry["voices"]])
    _remember(name, entry)
    said = [said_installed(entry), *notes(made)]
    if clash:
        said.append(f"{clash} has some files of the same name, and those stay the ones in use.")
    return " ".join(said)


def said_installed(entry):
    """How to get at what was installed."""
    said = [f"Installed {entry['title']} for your account."]
    menu = list(dict.fromkeys(n for n, _ in entry.get("menu", [])))
    if menu:
        said.append(f"It is in the menu as {_and(menu[:3])}.")
    elif entry.get("commands"):
        first = entry["commands"][:3]
        said.append(f"It has no window of its own in the menu. In a terminal, type {' or '.join(first)}.")
    if entry.get("voices"):
        said.append(f"Its voices are ready: in Speech, choose the engine {_and(entry['voices'])}.")
    return " ".join(said)


def notes(made):
    """What about it is not as on the Linux it was made for."""
    report, out = made.report, []
    unknown, hidden = report.get("unknown", []), report.get("hidden", [])
    if hidden:
        out.append(f"Sona has {_and(hidden[:4])} already, and in a terminal that one still starts.")
    if unknown:
        out.append(f"It also asks for {_and(unknown[:4])}. NixOS has nothing of that name, so if a part "
                   "of it doesn't work, that may be why.")
    if report.get("services"):
        out.append("It has a service that runs in the background for the whole computer. Sona "
                   "Manager doesn't set that up, so what depends on it won't work.")
    return out


def remove(name, log=lambda line: None):
    with _busy:
        return _remove(name, log)


def _remove(name, log):
    have = installed()
    if name not in have:
        raise PackageError(f"{name} isn't installed from a package file.")
    entry = have[name]
    if entry.get("flatpak"):
        if not manager.flatpak_on():
            raise PackageError(FLATPAK_OFF)
        manager.flatpak_remove(entry["flatpak"], log)
    else:
        _out_of_profile(entry.get("paths", []))
        _take_voices_away(entry.get("voices", []))
    _remember(name, None)
    return f"Removed {entry['title']}." + _take_own_away(name)


# ---------- a program's own folder ----------

def own_folder(name):
    return os.path.join(os.environ.get("XDG_DATA_HOME") or _home(".local", "share"),
                        "sona", "package-files", name)


HALF = ".sona-half"     # a copy that was cut off


def _not_changed(path):
    """Whether a file there is as the package has it. (Every file in Nix's
    store is from the first second of 1970, and so are the copies.)"""
    return os.lstat(path).st_mtime == 1 or path.endswith(HALF) or \
        (os.path.islink(path) and os.readlink(path).startswith("/nix/store/"))


def _sweep(folder):
    """Take away everything but what the program saved or the person changed."""
    for where, folders, files in os.walk(folder, topdown=False):
        for name in files + [f for f in folders if os.path.islink(os.path.join(where, f))]:
            if _not_changed(os.path.join(where, name)):
                os.remove(os.path.join(where, name))
        if not os.listdir(where):
            os.rmdir(where)


def own(source, folder):
    """A program from an archive expects to be in a folder it can write to:
    a game keeps its scores and settings beside itself. So it runs in a
    copy of its own in the home folder. Large files that only get read
    are links to the ones in the store. A new version comes in place of the
    old one, and what the program saved stays."""
    files, origin = os.path.join(folder, "files"), os.path.join(folder, "from")
    os.makedirs(folder, exist_ok=True)
    # Started twice, the second one waits until the first has made the copy.
    with open(os.path.join(folder, ".lock"), "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(origin, encoding="utf-8") as f:
                there = f.read() == source + "\n"
        except OSError:
            there = False
        if not there:
            _own(source, files, origin)


def _own(source, files, origin):
    # Until all of it is there, the next start does this again.
    if os.path.lexists(origin):
        os.remove(origin)
    if os.path.isdir(files):
        _sweep(files)
    for where, folders, names in os.walk(source):
        place = os.path.normpath(os.path.join(files, os.path.relpath(where, source)))
        os.makedirs(place, exist_ok=True)
        for name in names + [f for f in folders if os.path.islink(os.path.join(where, f))]:
            old, new = os.path.join(where, name), os.path.join(place, name)
            if os.path.lexists(new):
                continue
            if os.path.islink(old):
                os.symlink(os.readlink(old), new)
                os.utime(new, (1, 1), follow_symlinks=False)
            elif os.path.getsize(old) > 8 * 10 ** 6 and not os.access(old, os.X_OK):
                os.symlink(old, new)
                os.utime(new, (1, 1), follow_symlinks=False)
            else:
                shutil.copyfile(old, new + HALF)
                os.chmod(new + HALF, 0o755 if os.access(old, os.X_OK) else 0o644)
                os.utime(new + HALF, (1, 1))
                os.replace(new + HALF, new)
    with open(origin, "w", encoding="utf-8") as f:
        f.write(source + "\n")


def _take_own_away(name):
    """Remove that copy. What the program saved stays, and it is said where."""
    folder = own_folder(name)
    if not os.path.isdir(folder):
        return ""
    # Without this note, installing it again fills the folder again.
    if os.path.lexists(os.path.join(folder, "from")):
        os.remove(os.path.join(folder, "from"))
    if os.path.isdir(os.path.join(folder, "files")):
        _sweep(os.path.join(folder, "files"))
    if os.path.isdir(os.path.join(folder, "files")):
        return f" What it saved is still in {os.path.join(folder, 'files')}."
    shutil.rmtree(folder, ignore_errors=True)
    return ""


# ---------- speech engines ----------

VOICE_MARK = "# Made by Sona Manager for the package "
# What an engine can be called: its name goes into Speech Dispatcher's settings.
ENGINE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*")


def voices_in(path):
    """The Speech Dispatcher engines in a store path: {engine: (program, settings file)}."""
    programs = os.path.join(path, "libexec", "speech-dispatcher-modules")
    out = {}
    for settings in ("etc", "share"):
        here = os.path.join(path, settings, "speech-dispatcher", "modules")
        for file in sorted(os.listdir(here)) if os.path.isdir(here) else []:
            name = file.removesuffix(".conf")
            program = os.path.join(programs, "sd_" + name)
            if file.endswith(".conf") and ENGINE.fullmatch(name) and os.access(program, os.X_OK):
                out.setdefault(name, (program, os.path.join(here, file)))
    return out


def _engine_script(name):
    """What is in the person's own engine of that name, or None."""
    try:
        with open(os.path.join(manager.SPEECHD_OWN_BINARIES, "sd_" + name), encoding="utf-8",
                  errors="replace") as f:
            return f.read(4096)
    except OSError:
        return None


def _engine_name(name, package, taken):
    """What to call an engine of a package. Sona has an espeak-ng of its own,
    and the person may have put engines there too: those stay, and the
    package's is then espeak-ng-2."""
    for n in range(1, 100):
        own = name if n == 1 else f"{name}-{n}"
        script = _engine_script(own)
        if script is not None and f"{VOICE_MARK}{package}.\n" in script:
            return own
        if own not in taken and script is None and not os.path.lexists(
                os.path.join(manager.SPEECHD_OWN_MODULES, own + ".conf")):
            return own
    raise PackageError(f"There are too many speech engines called {name}.")


def _sum(data):
    return hashlib.sha256(data).hexdigest()


def _add_voices(package, paths):
    """Put the engines of a package in the person's own folder of engines.
    Returns their names there."""
    done = []
    if not manager:
        return done
    taken = set(re.findall(r'^\s*AddModule\s+"?([^"\s]+)', manager.read(manager.SPEECHD_SYSTEM), re.M))
    for path in paths:
        for engine, (program, settings) in voices_in(path).items():
            name = _engine_name(engine, package, taken)
            conf = os.path.join(manager.SPEECHD_OWN_MODULES, name + ".conf")
            binary = os.path.join(manager.SPEECHD_OWN_BINARIES, "sd_" + name)
            os.makedirs(os.path.dirname(conf), exist_ok=True)
            os.makedirs(os.path.dirname(binary), exist_ok=True)
            with open(settings, "rb") as f:
                new = f.read()
            try:
                with open(conf, "rb") as f:
                    changed = _sum(f.read()) not in (_engine_script(name) or "")
            except OSError:
                changed = False
            if not changed:     # settings that the person wrote in stay
                with open(conf, "wb") as f:
                    f.write(new)
            with open(binary, "w", encoding="utf-8") as f:
                f.write(f'#!/bin/sh\n{VOICE_MARK}{package}.\n# Its settings were {_sum(new)}.\n'
                        f'exec {shlex.quote(program)} "$@"\n')
            os.chmod(binary, 0o755)
            done.append(name)
    if done:
        manager.speechd_reload_changed(manager.speechd_refresh())
    return done


def _take_voices_away(names):
    """Remove engines that Sona Manager put there for a package."""
    if not names or not manager:
        return
    for name in names:
        if VOICE_MARK in (_engine_script(name) or ""):
            for file in (os.path.join(manager.SPEECHD_OWN_BINARIES, "sd_" + name),
                         os.path.join(manager.SPEECHD_OWN_MODULES, name + ".conf")):
                if os.path.lexists(file):
                    os.remove(file)
    manager.speechd_forget(names)
    manager.speechd_reload_changed(manager.speechd_refresh())


# ---------- Flatpak ----------

FLATPAK_OFF = ("Flatpak is switched off on this computer. Switch it on first: Sona Manager, "
               "Services.")


def add_flatpak(package, log=lambda line: None):
    """A Flatpak file, with Flatpak itself (which has to be on, in Services)."""
    try:
        return _add_flatpak(package, log)
    finally:
        package.forget()


def _add_flatpak(package, log):
    if not manager.flatpak_on():
        raise PackageError(FLATPAK_OFF)
    before = dict(manager.flatpak_installed())
    manager.flathub_ready(log)
    said = []

    def note(line):
        said.append(line)
        log(line)
    how = ["--bundle"] if package.kind == "flatpak" else ["--from"]
    if not manager.run_logged(["flatpak", "install", "--user", "-y", "--noninteractive", *how,
                               package.path], note):
        raise PackageError(f"Couldn't install {package.title}: " + manager.flatpak_reason(said, log))
    now = dict(manager.flatpak_installed())
    new = [a for a in now if a not in before] or ["flatpak:" + package.name]
    app = new[0].removeprefix("flatpak:")
    title = now.get(new[0], package.title).split(",")[0]
    entry = {"title": title, "version": "", "kind": package.kind, "about": package.about,
             "file": os.path.basename(package.path), "flatpak": app, "menu": [], "commands": [],
             "voices": [], "when": int(time.time())}
    with _busy:
        _remember(Package("", "flatpak", app).ident, entry)
    return f"Installed {title} for your account. It is in the menu."


# ---------- in a terminal ----------

HELP = """sona package install FILE   install a package file, whatever Linux it is made for:
                            .deb, .rpm, .pkg.tar.zst, .xbps, AppImage, .snap,
                            .flatpak, .nix-closure.xz, .nix, or an archive with
                            a program in it
sona package look FILE      what a package file is, without installing it
sona package list           what you installed from package files
sona package remove NAME    remove one of them
--yes after install or get answers its questions with yes."""


def rows(have=None):
    """[(name, a line about it)] of what is installed."""
    have = installed() if have is None else have
    return [(name, f"{e['title']}{' ' + e['version'].split(':', 1)[-1] if e.get('version') else ''}, from "
                   f"{KINDS.get(e.get('kind'), 'a package')}{': ' + e['about'] if e.get('about') else ''}")
            for name, e in sorted(have.items(), key=lambda item: item[1]["title"].lower())]


def _ask(text, yes):
    if yes:
        print(text)
        return True
    try:
        return input(text + " Type yes or no: ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def cli(argv):
    yes = "--yes" in argv or "-y" in argv
    argv = [a for a in argv if a not in ("--yes", "-y")]
    cmd, args = (argv or ["help"])[0], argv[1:]
    log = print
    try:
        if cmd in ("install", "add") and args:
            for path in args:
                package, build = look(path), sources.make if sources else make
                if not _ask(about(package, installed().get(package.ident)), yes):
                    package.forget()
                    print("Nothing was installed.")
                    return 1
                if package.kind in ("flatpak", "flatpakref"):
                    print(add_flatpak(package, log))
                    continue
                made = build(package, log)
                while made is None:
                    print("There is more than one program in it:")
                    for i, (_, words) in enumerate(package.choices, 1):
                        print(f"{i}. {words}")
                    try:
                        answer = 1 if yes else int(input("Which one starts it? Type its number: "))
                        package.choice = package.choices[answer - 1][0]
                    except (ValueError, IndexError, EOFError):
                        package.forget()
                        print("Nothing was installed.")
                        return 1
                    made = build(package, log)
                wrong = problem(made)
                if wrong and not _ask(wrong, yes):
                    made.forget()
                    print("Nothing was installed.")
                    return 1
                print(add(made, log))
            return 0
        if cmd in ("look", "info") and args:
            for path in args:
                package = look(path)
                package.forget()
                print(about(package).split("\n\n")[0].split("? ", 1)[-1])
                print(f"Name: {package.name}\nVersion: {package.version}")
            return 0
        if sources and (done := sources.cli(cmd, args, yes)) is not None:
            return done
        if cmd == "list":
            lines = rows()
            print("\n".join(f"{name}: {words}" for name, words in lines)
                  or "You have installed nothing from package files.")
            return 0
        if cmd in ("remove", "uninstall") and args:
            for name in args:
                print(remove(name, log))
            return 0
    except (PackageError, RuntimeError, OSError) as e:
        print(f"Error: {e}")
        return 1
    print(HELP + ("\n" + sources.HELP if sources else ""))
    return 0 if cmd in ("help", "--help") else 2


# ---------- inside Nix's builds (package-files/default.nix) ----------

PLACES = {"bin": "usr/bin", "sbin": "usr/sbin", "lib": "usr/lib64", "lib64": "usr/lib64",
          "lib32": "usr/lib32", "libexec": "usr/libexec"}
# The computer's own, which a package must not hide.
NOT_OURS = ("var", "home", "tmp", "run", "root", "dev", "proc", "sys", "nix", "boot", "mnt",
            "media", "srv", "usr")


def merge(tree, root, empty=""):
    """Add a package's files to a made-up root folder, as links into tree.
    The folder empty is made there, but stays empty (the program's own copy
    goes there, see own)."""
    empty = os.path.normpath(root + empty) if empty else ""
    if empty:
        os.makedirs(empty)

    def put(source, place):
        if place == empty:
            return
        if all(os.path.isdir(p) and not os.path.islink(p) for p in (source, place)):
            for name in os.listdir(source):
                put(os.path.join(source, name), os.path.join(place, name))
            return
        if os.path.lexists(place):
            if os.path.isdir(place) and not os.path.islink(place):
                return
            os.remove(place)
        os.symlink(source, place)

    def each(folder, inner):
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            source = os.path.join(folder, name)
            if inner or name not in NOT_OURS:
                place = os.path.join(root, PLACES.get(name, "usr/" + name if inner else name))
                if os.path.islink(source) and name in PLACES:
                    continue        # lib -> usr/lib, which is so here too
                if name in PLACES:
                    os.makedirs(place, exist_ok=True)
                os.makedirs(os.path.dirname(place), exist_ok=True)
                put(source, place)
    each(tree, False)
    each(os.path.join(tree, "usr"), True)


def _inside(tree, path, steps=20):
    """Where a file of the package really is, through the links in it, which
    mean the package's own /usr and so on; OSError when that is not in the
    package."""
    while os.path.islink(path) and steps:
        to, steps = os.readlink(path), steps - 1
        path = os.path.normpath(tree + to if to.startswith("/") and not to.startswith(tree)
                                else os.path.join(os.path.dirname(path), to))
    if not os.path.realpath(path).startswith(os.path.realpath(tree) + os.sep):
        raise OSError("not in the package")
    return path


def _exec(line, commands, out, runner):
    """A menu entry's Exec line, made to start the program through runner."""
    word, _, rest = line.strip().partition(" ")
    word = word.strip('"')
    name = os.path.basename(word)
    if word in commands or commands.get(name, {}).get("run") == [word]:
        return f"{out}/bin/{name} {rest}".strip()
    if word == name and name + "-2" in commands:    # Sona has one of that name
        return f"{out}/bin/{name}-2 {rest}".strip()
    return f"{runner} {line.strip()}"


MADE_LISTS = ("icon-theme.cache", "index.theme", "fonts.dir", "fonts.scale", ".uuid")


def finish(spec_file, tree, runner, root, shell, out):
    """Make what goes into the person's profile: the commands, the menu
    entries, the speech engines, and a report of what is missing."""
    with open(spec_file, encoding="utf-8") as f:
        spec = json.load(f)
    # One program in a folder of its own, whose menu entries don't know where
    # that is.
    commands, only = spec["commands"], spec["kind"] == "appimage" or bool(spec["writable"])
    ours = spec.get("ours", {})
    os.makedirs(out, exist_ok=True)

    def called(kind, file):
        """What its entry is called here, when Sona has one of that name."""
        return f"{spec['pname']}-{file}" if file in ours.get(kind, ()) else file

    def script(path, lines):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("#!" + shell + "\n" + "\n".join(lines) + "\n")
        os.chmod(path, 0o755)

    for name, command in commands.items():
        run = " ".join(shlex.quote(w) for w in command["run"])
        if command.get("in"):
            run = f"env -C {shlex.quote(command['in'])} {run}"
        script(os.path.join(out, "bin", name),
               [f'export {k}="{v}"' for k, v in command.get("env", {}).items()]
               + [f'exec {runner} {run} "$@"'])

    def entry(source, place):
        """One .desktop file, rewritten."""
        try:
            lines = _small(_inside(tree, source)).splitlines()
        except OSError:
            return False
        folder = next((ln.split("=", 1)[1].strip() for ln in lines if ln.startswith("Path=")), "")
        made = []
        for line in lines:
            key, _, value = line.partition("=")
            key = key.strip()
            if key in ("TryExec", "Path"):
                continue
            if key == "DBusActivatable":
                line = "DBusActivatable=false"
            elif key == "Exec":
                if only:
                    words = value.strip().partition(" ")[2]
                    line = f"Exec={out}/bin/{next(iter(commands))} {words}".rstrip()
                else:
                    line = "Exec=" + (f'{runner} env -C "{folder}" {value.strip()}' if folder
                                      else _exec(value, commands, out, runner))
            elif key == "Icon":
                value = value.strip().replace("${SNAP}", f"/snap/{spec['pname']}/current")
                line = "Icon=" + (tree + value if value.startswith("/") else value)
            made.append(line)
        os.makedirs(os.path.dirname(place), exist_ok=True)
        with open(place, "w", encoding="utf-8") as f:
            f.write("\n".join(made) + "\n")
        return True

    desktops = os.path.join(tree, spec["desktops"])
    shown = []
    for where, folders, files in os.walk(desktops):
        if only and where != desktops:
            folders[:] = []
            continue
        for file in sorted(files):
            source = os.path.join(where, file)
            if file.endswith(".desktop") and entry(source, os.path.join(
                    out, "share", "applications", called("menu", file))):
                shown.append(file)
    if spec["writable"] and not shown:
        # Nothing for the menu in it, so it gets an entry here.
        place = os.path.join(out, "share", "applications", called("menu", spec["pname"] + ".desktop"))
        os.makedirs(os.path.dirname(place), exist_ok=True)
        with open(place, "w", encoding="utf-8") as f:
            f.write(f"[Desktop Entry]\nType=Application\nName={spec['title']}\n"
                    f"Comment={spec['about'] or 'Installed from an archive'}\n"
                    f"Exec={out}/bin/{next(iter(commands))} %F\nTerminal=false\n"
                    "Icon=application-x-executable\nCategories=Utility;\n")
    if only and os.path.isdir(desktops):
        for file in os.listdir(desktops):
            if file.endswith((".png", ".svg", ".xpm")):
                os.makedirs(os.path.join(out, "share", "pixmaps"), exist_ok=True)
                os.symlink(os.path.join(desktops, file), os.path.join(out, "share", "pixmaps", file))
    for top in ("usr/share", "usr/local/share", spec["desktops"] + "/usr/share"):
        for name in ("icons", "pixmaps", "man", "metainfo", "appdata", "mime", "fonts", "sounds", "themes"):
            source, place = os.path.join(tree, top, name), os.path.join(out, "share", name)
            for where, _, files in os.walk(source):
                for file in files:
                    # Lists made of a whole folder are wrong in another one.
                    if file in MADE_LISTS or name == "mime" and os.path.basename(where) != "packages":
                        continue
                    here = os.path.join(place, os.path.relpath(where, source))
                    os.makedirs(here, exist_ok=True)
                    if not os.path.lexists(os.path.join(here, file)):
                        os.symlink(os.path.join(where, file), os.path.join(here, file))
    start = os.path.join(tree, "etc/xdg/autostart")
    for file in sorted(os.listdir(start)) if os.path.isdir(start) else []:
        if file.endswith(".desktop"):
            entry(os.path.join(start, file), os.path.join(out, "etc/xdg/autostart", called("start", file)))
    calls = os.path.join(tree, "usr/share/dbus-1/services")
    for file in sorted(os.listdir(calls)) if os.path.isdir(calls) else []:
        if file in ours.get("services", ()):
            continue
        try:
            lines = [ln for ln in _small(_inside(tree, os.path.join(calls, file))).splitlines()
                     if not ln.startswith("SystemdService")]
        except OSError:
            continue
        os.makedirs(os.path.join(out, "share/dbus-1/services"), exist_ok=True)
        with open(os.path.join(out, "share/dbus-1/services", file), "w", encoding="utf-8") as f:
            f.write("\n".join("Exec=" + _exec(ln[5:], commands, out, runner)
                              if ln.startswith("Exec=") else ln for ln in lines) + "\n")
    _finish_voices(tree, runner, out, script)
    missing, unfit = _missing(tree, root)
    report = {
        "missing": missing, "unfit": unfit,
        "lacking": [n for n in spec.get("lacking", []) if n.startswith(spec["pname"]) or _lost(tree, root)],
        "unknown": [n for n in os.environ.get("unknown", "").split("\n") if n],
        "wished": spec.get("wished", []), "silent": spec.get("silent", []),
        "services": any(f.endswith(".service") for d in ("lib/systemd/system", "usr/lib/systemd/system")
                        if os.path.isdir(os.path.join(tree, d)) for f in os.listdir(os.path.join(tree, d))),
        "parts": any(os.path.isdir(os.path.join(tree, "usr/share", d)) for d in ("fonts", "themes", "sounds")),
        "hidden": spec.get("hidden", []), "menu": _menu([out]), "commands": sorted(commands), "voices": sorted(voices_in(out)),
    }
    # By its name: two packages with a file of the same name are in each
    # other's way in the person's profile.
    _save(os.path.join(out, "share", "sona-package", spec["pname"] + ".json"), report)


def _finish_voices(tree, runner, out, script):
    """A package's Speech Dispatcher engines, each started through runner.
    One with settings only (NAME-generic.conf) runs its commands through
    Speech Dispatcher's own generic engine, which finds them in there too."""
    found = {}
    for where, _, files in os.walk(tree):
        if os.path.basename(where) == "speech-dispatcher-modules":
            for file in files:
                if file.startswith("sd_") and ENGINE.fullmatch(file[3:]):
                    found[file[3:]] = "/" + os.path.relpath(os.path.join(where, file), tree)
    settings = {}
    for folder in ("etc/speech-dispatcher/modules", "usr/share/speech-dispatcher/conf/modules"):
        here = os.path.join(tree, folder)
        for file in sorted(os.listdir(here)) if os.path.isdir(here) else []:
            if file.endswith(".conf") and ENGINE.fullmatch(file.removesuffix(".conf")):
                settings.setdefault(file.removesuffix(".conf"), os.path.join(here, file))
    # Debian has the settings in another package than the engine, which
    # starts without them too. (These two belong to Speech Dispatcher.)
    for name in sorted(set(found) - {"generic", "dummy"}):
        if name not in settings and not (len(found) == 1 and settings):
            settings[name] = ""
    for name, file in settings.items():
        program = found.get(name)
        if not program and name.endswith("-generic"):
            program = "/usr/libexec/speech-dispatcher-modules/sd_generic"
            name = name.removesuffix("-generic")
        elif not program and len(found) == 1:
            program = next(iter(found.values()))
        try:
            words = _small(_inside(tree, file)) if file else f"# {name} came without settings.\n"
        except OSError:
            continue
        if program:
            script(os.path.join(out, "libexec/speech-dispatcher-modules", "sd_" + name),
                   [f'exec {runner} {shlex.quote(program)} "$@"'])
            place = os.path.join(out, "etc/speech-dispatcher/modules", name + ".conf")
            os.makedirs(os.path.dirname(place), exist_ok=True)
            with open(place, "w", encoding="utf-8") as f:
                f.write(words)


def _lost(tree, root):
    """Whether files of the package are links to files that aren't there: in
    another package, such as one with fonts."""
    for where, folders, files in os.walk(os.path.join(tree, "usr", "share")):
        for path in (os.path.join(where, n) for n in files + folders):
            if os.path.islink(path) and "/doc" not in where and "/man" not in where:
                to = os.path.normpath(os.path.join("/", os.path.relpath(where, tree), os.readlink(path)))
                if not _place(tree, to) and not os.path.exists(root + to):
                    return True
    return False


def _own_libraries(tree, programs):
    """{library: path} of the libraries that are in the package itself."""
    by_name = {}
    for where, _, files in os.walk(tree):
        for file in files:
            if ".so" in file:
                by_name.setdefault(file, os.path.relpath(os.path.join(where, file), tree))
    for path, e in programs.items():
        if e.soname:
            by_name.setdefault(e.soname, path)
    return by_name


def _in_root(root, lib):
    """[(path, Elf)] of the files called lib where root has its libraries."""
    places = [os.path.join(root, p) for p in ("usr/lib64", "usr/lib32", "usr/lib")]
    found = [os.path.join(p, lib) for p in places if os.path.isdir(p) and not os.path.islink(p)]
    return [(path, e) for path, e in ((path, elf(path)) for path in found) if e]


def _fits_it(program, lib, e):
    """Whether the library e will do for this program, which asks for lib: of
    the same kind, and with every version of its parts that it names. A
    library without versions does for all."""
    return e.bits == program.bits and (not e.gives or program.asks.get(lib, set()) <= e.gives)


def _build_of(lib):
    """The name of what it is one part of many of, such as libQt6, or None."""
    found = ONE_BUILD.match(lib)
    return found and found[1]


def _brought(own):
    """Those of these that a package brings itself: with the main part."""
    return {found[1] for found in map(ONE_BUILD.match, own) if found and found[2]}


def _serves(copied, path):
    """Whether the library at path does for a program that keeps these copies
    of its data. Debian's and Fedora's programs keep some, and their Qt uses
    those; NixOS's Qt goes on using its own, so the program would find
    nothing in its copy, and end at once. And where the table of a class has
    another size, the library is of another build."""
    _, offers, looks = shared_data(path)
    here = [name for name in copied if name in offers]
    return (looks or not here) and all(copied[n] == offers[n] for n in here if n.startswith("_ZTV"))


def _unfit(tree, programs, root):
    """The libraries of root that don't do for the programs in tree."""
    out, families = set(), _brought(_own_libraries(tree, programs))
    asked = {os.path.basename(lib) for e in programs.values() for lib in e.needed}
    for path, program in programs.items():
        copied = shared_data(os.path.join(tree, path))[0] if program.interpreter else {}
        for lib in map(os.path.basename, program.needed):
            found = [] if BASIC.match(lib) or GRAPHICS.match(lib) else _in_root(root, lib)
            if found and not any(_fits_it(program, lib, e) and _serves(copied, place) for place, e in found):
                out.add(lib)
    families |= {_build_of(lib) for lib in out} - {None}

    def part(lib):
        return _build_of(lib) in families
    # Also what is built on one of them.
    return out | {lib for lib in asked if part(lib) or any(
        part(os.path.basename(n)) for _, e in _in_root(root, lib) for n in e.needed)}


def names(tree, root, patchelf):
    """Linux finds a library by the name that is written in it, not by the
    name of its file. NixOS's libcurl-gnutls.so.4, for one, has libcurl.so.4
    in it. Such a library, when the package asks for it, is copied here with
    the name of its file written in it. And one that NixOS has too, but not
    as the package needs it, gives way to the package's own."""
    programs, _ = scan(tree)
    own = _own_libraries(tree, programs)
    unfit = _unfit(tree, programs, root)
    for program in programs.values():
        for lib in unfit & {os.path.basename(n) for n in program.needed}:
            mine = programs.get(own.get(lib))
            for path, e in _in_root(root, lib) if mine and _fits_it(program, lib, mine) else []:
                if e.bits == program.bits and os.path.realpath(path) != os.path.realpath(os.path.join(tree, own[lib])):
                    os.remove(path)
                    os.symlink(os.path.join(tree, own[lib]), path)
    for lib in sorted({os.path.basename(lib) for e in programs.values() for lib in e.needed} - set(own)):
        for path, e in _in_root(root, lib):
            if e.soname and e.soname != lib:
                real = os.path.realpath(path)
                os.remove(path)
                shutil.copyfile(real, path)
                os.chmod(path, 0o755)
                subprocess.run([patchelf, "--set-soname", lib, path], check=True)


def _missing(tree, root):
    """The libraries that the package's programs can't start without, and
    that are neither in the package nor in root; and which of them root has,
    but not as the programs need them."""
    programs, _ = scan(tree)
    by_name, unfit = _own_libraries(tree, programs), _unfit(tree, programs, root)
    todo = [p for p, e in programs.items() if e.interpreter and not NOT_MAIN.search(os.path.basename(p))]
    seen, missing = set(), set()
    while todo:
        path = todo.pop()
        if path in seen or path not in programs:
            continue
        seen.add(path)
        for lib in programs[path].needed:
            lib = os.path.basename(lib)
            if lib in by_name:
                todo.append(by_name[lib])
            elif not GRAPHICS.match(lib) and not lib.startswith("ld-linux") and (lib in unfit or not any(
                    e.soname in ("", lib) and _fits_it(programs[path], lib, e) for _, e in _in_root(root, lib))):
                missing.add(lib)
    return sorted(missing), sorted(lib for lib in missing & unfit if _in_root(root, lib))


if __name__ == "__main__":
    if sys.argv[1:2] == ["merge"]:
        merge(*sys.argv[2:5])
    elif sys.argv[1:2] == ["names"]:
        names(*sys.argv[2:5])
    elif sys.argv[1:2] == ["own"]:
        own(*sys.argv[2:4])
    elif sys.argv[1:2] == ["finish"]:
        finish(*sys.argv[2:8])
    else:
        sys.exit(cli(sys.argv[1:]))
