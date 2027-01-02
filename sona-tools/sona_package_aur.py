"""sona_package_aur.py: programs from the AUR, the collection of recipes that
Arch Linux users write for each other (aur.archlinux.org), and recipes of that
kind in a file (PKGBUILD). It is loaded from share/sona beside Sona Manager;
sona_package_sources.py and sona_package_files.py use it.

The AUR has no packages, only recipes: a PKGBUILD says where a program is
downloaded from, and has the commands that build it and lay out its files.
Arch's own makepkg follows it. Here that runs in a view of the files as Arch
Linux has them (package-files/makepkg.nix), with the tools and libraries
that the recipe asks for taken from nixpkgs, as the person. A recipe is a
program by somebody that nobody checked, so while it builds it sees only its
own folder and the internet, and not the home folder. What comes out is an
Arch package, and sona_package_files.py goes on with that as with one that
was downloaded.
"""

import gzip
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.realpath(__file__))
PARTS = os.path.join(HERE, "package-files")
# sona_package_files.py, which Sona Manager puts here.
files = None

MOST = 200 * 10 ** 6        # of a list or a recipe, in bytes
MOST_RECIPES = 12           # for one program
KINDS = ("depends", "makedepends")
LONGEST = 4 * 3600          # to build one, in seconds


# ---------- the list ----------

def _get(address, path):
    """Download into a file."""
    request = urllib.request.Request(address, headers={"User-Agent": "sona-manager"})
    with urllib.request.urlopen(request, timeout=60) as answer, open(path, "wb") as f:
        size = 0
        while piece := answer.read(1 << 20):
            size += len(piece)
            if size > MOST:
                raise files.PackageError("The AUR sent something far too large.")
            f.write(piece)


def words_for(error):
    if isinstance(error, files.PackageError):
        return str(error)
    if isinstance(error, urllib.error.HTTPError):
        return f"The AUR can't be used now: it answered with error {error.code}."
    if isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError)):
        return "The AUR can't be reached. Is the internet connected?"
    return f"The AUR can't be used now: {error}"


def read_list(s, folder):
    """({name: [version, about, 0, 1, votes, the recipe's name]}, {}), as
    _read_list in sona_package_sources.py, from the AUR's own file."""
    path = os.path.join(folder, "packages.json.gz")
    try:
        _get(s["address"] + "/packages-meta-v1.json.gz", path)
        with gzip.open(path) as f:
            data = json.loads(f.read(4 * MOST))
    except (OSError, EOFError, ValueError) as e:
        raise files.PackageError(words_for(e)) from e
    finally:
        if os.path.exists(path):
            os.remove(path)
    rows = {}
    for p in data if isinstance(data, list) else []:
        name, base = str(p.get("Name", "")), str(p.get("PackageBase", ""))
        if re.fullmatch(r"[a-z0-9@_+][a-z0-9@._+-]*", name) and re.fullmatch(r"[A-Za-z0-9@_+][A-Za-z0-9@._+-]*", base):
            rows[name] = [str(p.get("Version", "")), files.first_line(str(p.get("Description") or "")), 0, 1,
                          int(p.get("NumVotes") or 0), base]
    return rows, {}


# ---------- a recipe ----------

def said(text):
    """What a .SRCINFO says: {"pkgbase": ..., "pkgver": ..., "depends":
    [...], "packages": {name: {...}}}."""
    whole, packages = {}, {}
    here = whole
    for line in text.splitlines():
        key, equals, value = (part.strip() for part in line.partition("="))
        if not equals:
            continue
        key = re.sub(r"_x86_64$", "", key)
        if key == "pkgname":
            here = packages.setdefault(value, {})
        elif key in ("pkgbase", "pkgver", "pkgrel", "epoch", "pkgdesc", "install"):
            here[key] = value
        else:
            here.setdefault(key, []).append(value)
    return {**whole, "packages": packages}


def version(info):
    epoch = info.get("epoch", "0")
    return f"{epoch + ':' if epoch not in ('', '0') else ''}{info.get('pkgver', '')}-{info.get('pkgrel', '1')}"


def _bare(names):
    return [n for n in (re.split(r"[<>=:]", w)[0].strip() for w in names) if n]


def unpack(path, folder):
    """A recipe's files out of a snapshot; returns the folder with PKGBUILD."""
    os.makedirs(folder, exist_ok=True)
    if os.path.basename(path) == "PKGBUILD":
        # And what is beside it, when it has a folder of its own.
        here = os.path.dirname(path)
        names = ["PKGBUILD"] if files._everyday(here) else os.listdir(here)
        for name in names:
            source = os.path.join(here, name)
            if os.path.isfile(source) and not os.path.islink(source) and os.path.getsize(source) < 10 ** 8:
                shutil.copy(source, folder)
        return folder
    out = files._run(["bsdtar", "-C", folder, "-xf", path])
    files._untar((out.returncode, out.stderr.decode("utf-8", "replace")))
    for home in [folder, *(os.path.join(folder, n) for n in sorted(os.listdir(folder)))]:
        if os.path.isfile(os.path.join(home, "PKGBUILD")) and not os.path.islink(home):
            return home
    raise files.PackageError("There is no recipe (PKGBUILD) in it.")


def look(path):
    """A recipe in a file, as a Package."""
    folder = tempfile.mkdtemp(prefix="inside-", dir=files._work())
    try:
        home = unpack(path, os.path.join(folder, "recipe"))
        try:
            info = said(files._small(os.path.join(home, ".SRCINFO")))
        except OSError:
            # Only the recipe itself: what stands in it plainly.
            text = files._small(os.path.join(home, "PKGBUILD"))
            plain = dict(re.findall(r"(?m)^(pkgname|pkgver|pkgrel|epoch|pkgdesc)=[('\"]*([^$()'\"\n]+)", text))
            name = plain.pop("pkgname", "").split(" ")[0] or os.path.basename(os.path.dirname(path))
            info = {**plain, "packages": {name: {}}}
    finally:
        files._wipe(folder)
    names = list(info["packages"]) or [info.get("pkgbase", "")]
    if not names[0]:
        raise files.PackageError("The recipe doesn't say what it makes.")
    return files.Package(path, "recipe", names[0], version(info) if info.get("pkgver") else "",
                         about=info.get("pkgdesc") or info["packages"].get(names[0], {}).get("pkgdesc", ""))


# ---------- building one ----------

def _names(info):
    """What of nixpkgs is there while it builds, by Arch's names."""
    asked = [info, *info.get("packages", {}).values()]
    return list(dict.fromkeys(_bare(n for part in asked for kind in KINDS for n in part.get(kind, []))))


def nixpkgs_names(names):
    """{Arch's name: what it may be called in nixpkgs, the likeliest first}."""
    known = files._load(os.path.join(PARTS, "arch.json"), {})
    libraries = files._libraries()
    out = {}
    for name in names:
        if name.startswith("lib32-"):
            continue        # for 32-bit programs: looked at when it is built
        guesses = [known[name]] if name in known else []
        if ".so" in name:
            guesses += [attr for lib, attr in libraries.items() if lib == name or lib.startswith(name + ".")][:1]
        if m := re.fullmatch(r"(electron|llvm|clang|gcc|go|php|postgresql|nodejs)(\d+)", name):
            guesses.append("_".join(m.groups()))
        language, _, rest = name.partition("-")
        if language == "python" and rest:
            guesses += ["python3Packages." + rest, "python3Packages." + rest.replace("_", "-")]
        elif language == "perl" and rest:
            guesses.append("perlPackages." + "".join(w[:1].upper() + w[1:] for w in rest.split("-")))
        elif language in ("ruby", "lua") and rest:
            guesses.append(f"{language}Packages.{rest}")
        out[name] = list(dict.fromkeys([*guesses, name, name.replace("-", "_"), name.replace("-", "")]))
    return out


def _view(info, folder, log):
    """Build the view of the files in which makepkg runs. Returns its
    program, and the names that nixpkgs doesn't have."""
    spec = os.path.join(folder, "view.json")
    files._save(spec, nixpkgs_names(_names(info)))
    paths = files._build(["--impure", "--out-link", os.path.join(folder, "view"), "-f",
                          os.path.join(PARTS, "makepkg.nix"), "--argstr", "nixpkgs", files._nixpkgs(),
                          "--argstr", "names", spec], log)
    with open(os.path.join(paths[-1], "unknown"), encoding="utf-8") as f:
        return os.path.join(paths[-1], "run"), f.read().split()


SAYS = (("Retrieving sources", "Downloading what the recipe names."), ("Extracting sources", "Unpacking."),
        ("Starting build()", "Building the program. That can take long."),
        ("Entering fakeroot", "Laying out its files."), ("Creating package", "Making an Arch package of it."))


def _why(lines):
    """Why makepkg gave up, in its own words."""
    plain = [re.sub(r"\x1b\[[0-9;]*m", "", ln).strip() for ln in lines]
    for start in ("==> ERROR: One or more files did not pass", "curl: ", "error: ", "fatal error: ", "==> ERROR: "):
        for line in plain:
            if start.strip() in line:
                if "did not pass" in line:
                    return ("What it downloaded is not what its author checked. The maker may have put out a newer "
                            "version since. Try again in some days.")
                return f"This may be why: {line.split('ERROR: ')[-1][:300]}"
    return f"This may be why: {plain[-1][:300]}" if plain else "The Log has the details."


def build(home, folder, log):
    """Follow the recipe in home. Returns ([the Arch packages it made], [what
    it asks for that nixpkgs doesn't have])."""
    try:
        info = said(files._small(os.path.join(home, ".SRCINFO")))
    except OSError:
        info = {"packages": {}}
        run, _ = _view(info, folder, log)
        out = subprocess.run([run, "makepkg", "--printsrcinfo"], env=_environment(home, folder), text=True,
                             capture_output=True, errors="replace", stdin=subprocess.DEVNULL)
        if out.returncode:
            raise files.PackageError("The recipe can't be read. " + _why((out.stderr + out.stdout).splitlines()))
        info = said(out.stdout)
    machines = info.get("arch", []) + [a for p in info["packages"].values() for a in p.get("arch", [])]
    if machines and not {"any", os.uname().machine} & set(machines):
        raise files.PackageError(f"The recipe is for another kind of processor ({', '.join(machines)}).")
    log("Progress: Getting the tools that the recipe asks for.")
    run, unknown = _view(info, folder, log)
    made = os.path.join(folder, "made")
    lines = []
    with subprocess.Popen([run, "makepkg", "--nodeps", "--skippgpcheck", "--nocheck", "--noconfirm", "--force"],
                          env=_environment(home, folder), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace") as p:
        # What it started ends with it: it has its own view of what runs.
        late = threading.Timer(LONGEST, p.kill)
        late.start()
        try:
            for line in p.stdout:
                lines = [*lines[-400:], line.rstrip()]
                for start, words in SAYS:
                    if start in line:
                        log("Progress: " + words)
        finally:
            late.cancel()
            if p.poll() is None and not p.stdout.closed:
                p.kill()
    out = sorted(os.path.join(made, n) for n in os.listdir(made) if ".pkg.tar" in n and "-debug-" not in n)
    if p.returncode or not out:
        for line in lines[-60:]:
            log(line)
        raise files.PackageError("The recipe didn't work on Sona. " + (
            f"It asks for {files._and(unknown[:5])}, which NixOS doesn't have under that name. " if unknown else "")
            + _why(lines))
    return out, unknown


def _environment(home, folder):
    """makepkg's, and where makepkg.nix finds the folders. Nothing else of the
    person's environment: it can have passwords in it."""
    made = os.path.join(folder, "made")
    os.makedirs(made, exist_ok=True)
    return {**{k: os.environ[k] for k in ("http_proxy", "https_proxy", "no_proxy") if k in os.environ},
            # makepkg says how far it is in English, which SAYS goes by.
            "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "HOME": "/build/.home", "USER": "sona", "LOGNAME": "sona",
            "SONA_RECIPE": home, "SONA_MADE": made, "SONA_JOBS": str(os.cpu_count() or 1)}


def make(package, folder, log):
    """A recipe from a file, as an Arch package: a Package of it."""
    made, _ = build(unpack(package.path, os.path.join(folder, "recipe")), folder, log)
    return _pick(made, package.name)


def _pick(made, name):
    """Of the packages that one recipe made, the one that was asked for."""
    for path in made:
        if files._look_arch(path).name == name:
            return files.look(path)
    if len(made) == 1:
        return files.look(made[0])
    raise files.PackageError(f"The recipe made no package called {name}.")


# ---------- one from the AUR ----------

def recipe(s, base, folder):
    """Download a recipe; returns the folder with its PKGBUILD."""
    path = os.path.join(folder, "recipe.tar.gz")
    try:
        _get(f"{s['address']}/cgit/aur.git/snapshot/{base}.tar.gz", path)
    except OSError as e:
        raise files.PackageError(words_for(e)) from e
    return unpack(path, os.path.join(folder, "recipe"))


def words(s, row, base):
    """The recipe itself, to read before it is followed."""
    folder = tempfile.mkdtemp(prefix="inside-", dir=files._work())
    try:
        return files._small(os.path.join(recipe(s, base, folder), "PKGBUILD"))
    finally:
        files._wipe(folder)


def get(s, name, rows, into, log):
    """Build a program of the AUR, and what it needs that only the AUR has,
    and put the Arch packages into one folder. Returns the program's."""
    todo, done, wanted = [name], [], None
    while todo:
        each = todo.pop(0)
        if each in done or each not in rows:
            continue
        done.append(each)
        if len(done) > MOST_RECIPES:
            raise files.PackageError("It needs too many other recipes to be installed this way.")
        log(f"Progress: Getting the recipe of {each}.")
        folder = tempfile.mkdtemp(prefix="make-", dir=files._work())
        try:
            made, unknown = build(recipe(s, rows[each][5], folder), folder, log)
            got = _pick(made, each)
            shutil.move(got.path, into)
            if each == name:
                wanted = os.path.join(into, os.path.basename(got.path))
            # What it needs to run, and nixpkgs doesn't have.
            runs = {n for asked in got.needs for n in asked}
            todo += [n for n in unknown if n in rows and n in runs]
        finally:
            files._wipe(folder)
    return wanted
