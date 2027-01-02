"""sona_package_sources.py: programs from the package sources of Debian and
Ubuntu, and of some makers who keep one for their own programs (what
"apt-get" installs from there), and from the AUR of Arch Linux
(sona_package_aur.py). Debian, Ubuntu and Arch Programs in Sona Manager and
"sona package search" use it; it is loaded from share/sona beside Sona
Manager.

It is apt itself that works with them, in a folder of its own for each source
(~/.cache/sona/package-sources), as the person, never as the administrator.
apt reads the source's list, makes sure that it is signed with the key that
comes with Sona (package-files/keys), and downloads packages, which have to be
the ones in that list. It installs nothing: it would have to write into
/usr, which NixOS doesn't have. That is done by sona_package_files.py, as
for a file that somebody downloaded by hand.

What a package needs comes from nixpkgs where that has it, and only the rest
from the source: the other parts of a game, say, or a library in a version
that nixpkgs doesn't have.
"""

import concurrent.futures
import contextlib
import fcntl
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.realpath(__file__))
PARTS = os.path.join(HERE, "package-files")
# sona_package_files.py and sona_package_aur.py, which Sona Manager puts here.
files = recipes = None

AN_AGE = 24 * 3600      # a list is read again after a day
MOST = 150              # packages for one program
MOST_BYTES = 4 * 10 ** 9


def _home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def work_folder(*parts):
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or _home(".cache"), "sona", "package-sources", *parts)


def choices_file():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or _home(".config"), "sona", "package-sources.json")


# ---------- which sources ----------

def sources():
    """Every source that Sona knows: [{id, name, about, ...}] (sources.json)."""
    return files._load(os.path.join(PARTS, "sources.json"), [])


def source(ident):
    for s in sources():
        if s["id"] == ident:
            return s
    raise files.PackageError(f"There is no package source called {ident}.")


def chosen():
    """The names (id) of the sources that are on."""
    own = files._load(choices_file(), {})
    return [s["id"] for s in sources() if own.get(s["id"], s.get("on", False))]


def choose(idents):
    """Have these sources on, and the others off."""
    files._save(choices_file(), {s["id"]: s["id"] in idents for s in sources()})


def clear():
    """Delete the lists of the sources that are off. It waits for an apt that
    is still at work there."""
    on = chosen()
    needed = {s.get("with") for s in sources() if s["id"] in on}
    for s in sources():
        if s["id"] not in on and s["id"] not in needed and os.path.isdir(work_folder(s["id"])):
            with _only_one(s):
                shutil.rmtree(work_folder(s["id"]), ignore_errors=True)


# ---------- apt ----------

def _key(s):
    """The file with the keys that a source is signed with."""
    if s["id"] == "debian" and os.environ.get("SONA_DEBIAN_KEYRING"):
        return os.environ["SONA_DEBIAN_KEYRING"]
    return os.path.join(PARTS, "keys", s["key"])


def _tool(name):
    """apt-get or apt-cache: the one that comes with Sona Manager, also where
    there is another."""
    own = os.environ.get("SONA_APT")
    path = os.path.join(own, "bin", name) if own else shutil.which(name)
    if not path:
        raise files._missing_tool(name)
    return path


@contextlib.contextmanager
def _only_one(s):
    """One apt at a time in the folder of a source, also when Sona Manager is
    open twice."""
    os.makedirs(work_folder(s["id"]), exist_ok=True)
    with open(work_folder(s["id"], "lock"), "w", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _set_up(s):
    """apt's settings for one source, in its own folder: written each time,
    because apt and the keys are in another place after an update."""
    home = work_folder(s["id"])
    for folder in ("etc/apt.conf.d", "etc/preferences.d", "etc/sources.list.d", "etc/auth.conf.d",
                   "etc/trusted.gpg.d", "state/lists/partial", "cache/archives/partial", "log"):
        os.makedirs(os.path.join(home, folder), exist_ok=True)
    methods = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(_tool("apt-get")))), "libexec", "apt", "methods")
    with open(os.path.join(home, "etc", "sources.list"), "w", encoding="utf-8") as f:
        for place in [s, *s.get("also", [])]:
            for suite in place["suites"]:
                f.write(f"deb [signed-by={_key(s)} arch=amd64] {place['address']} {suite} {' '.join(s['parts'])}\n")
    open(os.path.join(home, "status"), "a", encoding="utf-8").close()
    with open(os.path.join(home, "apt.conf"), "w", encoding="utf-8") as f:
        f.write("".join(f'{name} "{value}";\n' for name, value in (
            ("Dir", "/"), ("Dir::Etc", home + "/etc"), ("Dir::State", home + "/state"),
            ("Dir::State::status", home + "/status"), ("Dir::Cache", home + "/cache"),
            ("Dir::Log", home + "/log"), ("Dir::Bin::Methods", methods),
            ("APT::Architecture", "amd64"), ("APT::Architectures::", "amd64"), ("APT::Sandbox::User", ""),
            ("APT::Update::Error-Mode", "any"), ("Acquire::Languages", "none"), ("Acquire::Retries", "2"),
            ("Acquire::http::Timeout", "20"), ("Acquire::https::Timeout", "20"), ("Acquire::GzipIndexes", "true"),
            # Debian's "stable" has another name every two years.
            ("Acquire::AllowReleaseInfoChange", "true"))))
    return {**os.environ, "APT_CONFIG": os.path.join(home, "apt.conf"), "LC_ALL": "C.UTF-8", "LANGUAGE": "C"}


def _words(s, text):
    """What went wrong, from what apt said."""
    if re.search(r"NO_PUBKEY|is not signed|EXPKEYSIG|BADSIG|signatures? (were|was|couldn't|could not)", text):
        return (f"The list of {s['name']} isn't signed with the key that Sona knows, so nothing was taken from "
                "it. If that stays so after an update of Sona, tell the Sona team.")
    # Without the addresses, which have names of packages in them.
    plain = re.sub(r"\S*/\S*", " ", text)
    if re.search(r"(?i)could not (resolve|connect)|temporary failure|connection (failed|refused|reset|timed out)|"
                 r"timed out|unreachable|unable to connect|not known|no route", plain):
        return f"{s['name']} can't be reached. Is the internet connected?"
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    why = next((ln.split(":", 1)[1].strip() for ln in lines if ln.startswith("E:")), lines[-1] if lines else "")
    return f"{s['name']} can't be used now" + (f": {why[:300]}" if why else ".")


def _reason(s, error):
    """Any error, in words that say which source it is about."""
    if isinstance(error, files.PackageError):
        return str(error)
    return f"{s['name']} can't be used now: {getattr(error, 'strerror', None) or error}"


def _apt(s, tool, *args):
    out = subprocess.run([_tool(tool), *args], env=_set_up(s), stdin=subprocess.DEVNULL, capture_output=True,
                         text=True, errors="replace")
    # When a new list has a wrong signature, apt goes on with the one from
    # before, and only warns.
    if out.returncode or re.search(r"previous index files will be used|[Ff]ailed to fetch|failed to download",
                                   out.stderr):
        raise files.PackageError(_words(s, out.stderr))
    return out.stdout


# ---------- its list ----------

# Not programs that somebody opens: found only by their whole name.
PARTS_OF = {"libs", "libdevel", "oldlibs", "debug", "doc", "localization", "python", "perl", "ruby", "haskell",
            "golang", "rust", "javascript", "java", "php", "ocaml", "lisp", "gnu-r", "kernel", "introspection",
            "metapackages", "zope", "raku", "translations", "fonts"}
PART_NAME = re.compile(r"-(data|common|dev|dbg|dbgsym|doc|docs|l10n-.*|locale-.*|lang-.*|headers.*|source)$|^lib.*\d$")


def _read_list(text):
    """({name: [version, about, bytes, 1 for a program]}, {another name that
    one package answers to: that package}) from apt-cache dumpavail."""
    rows, gives = {}, {}
    for block in text.split("\n\n"):
        said = dict(re.findall(r"(?m)^(Package|Version|Description|Size|Section|Tag|Provides): ?(.*(?:\n .*)*)$", block))
        name = said.get("Package", "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", name) or not said.get("Version"):
            continue
        part = said.get("Section", "").rsplit("/", 1)[-1] in PARTS_OF or PART_NAME.search(name) or (
            "role::" in said.get("Tag", "") and "role::program" not in said["Tag"]
            and "role::metapackage" not in said["Tag"])
        size = said.get("Size", "")
        rows[name] = [said["Version"], files.first_line(said.get("Description", "")),
                      int(size) if re.fullmatch(r"[0-9]{1,15}", size) else 0, 0 if part else 1]
        for other in files._alternatives(said.get("Provides", "")) if not name.endswith("-dev") else []:
            gives.setdefault(other[0], set()).add(name)
    # With more than one to choose from, it isn't for Sona Manager to choose.
    return rows, {n: min(by) for n, by in gives.items() if len(by) == 1 and n not in rows}


_lists, _reading = {}, threading.Lock()


def listed(ident, fresh=False):
    """The list of a source, read from the internet when that was not done
    today. Without the internet, the one from before goes on, and it is read
    again an hour later at the earliest."""
    s = source(ident)
    with _reading:
        mine = _lists.setdefault(ident, {"lock": threading.Lock()})
    with mine["lock"]:
        aur = s.get("kind") == "aur"
        file, what = work_folder(ident, "list.json"), [s["address"], s.get("suites"), s.get("parts"), 2]
        try:
            age = time.time() - os.stat(file).st_mtime
        except OSError:
            age = None
        # Another source under the same name, after an update of Sona.
        if age is not None and mine.get("rows") is None:
            kept = files._load(file, {})
            if kept.get("from") == what:
                mine["rows"], mine["gives"] = kept["rows"], kept["gives"]
        old = age is not None and not 0 <= age < AN_AGE
        if mine.get("rows") is None or fresh or age is None or (
                old and not 0 <= time.time() - mine.get("tried", 0) < 3600):
            mine["tried"] = time.time()
            try:
                with _only_one(s):
                    if aur:
                        rows, gives = recipes.read_list(s, work_folder(ident))
                    else:
                        _apt(s, "apt-get", "update")
                        rows, gives = _read_list(_apt(s, "apt-cache", "dumpavail"))
                if not rows:
                    raise files.PackageError(f"The list of {s['name']} is empty.")
                mine["rows"], mine["gives"] = rows, gives
                files._save(file, {"from": what, "rows": rows, "gives": gives})
            except (files.PackageError, OSError, ValueError) as e:
                if mine.get("rows") is None or fresh:
                    raise files.PackageError(_reason(s, e)) from e
                mine["stale"] = _reason(s, e) + " So its list from before was searched."
        return mine["rows"]


def _all_lists(idents, fresh=False):
    """({id: list}, [what went wrong, in words]), all of them at the same time."""
    good, bad = {}, []
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for ident, work in [(i, pool.submit(listed, i, fresh)) for i in idents]:
            try:
                good[ident] = work.result()
                bad.append(_lists.get(ident, {}).pop("stale", ""))
            except files.PackageError as e:
                bad.append(str(e))
    return good, [words for words in dict.fromkeys(bad) if words]


OFF = "Every package source is off. Switch some on first."


def read_again(log=lambda line: None):
    """Read every list again. Returns what to say."""
    log("Progress: Reading the lists of programs.")
    good, bad = _all_lists(chosen(), fresh=True)
    count = sum(row[3] for rows in good.values() for row in rows.values())
    said = [f"{count} program{'s' * (count != 1)} in {len(good)} package source{'s' * (len(good) != 1)}."] if good else []
    return " ".join(said + bad) or OFF


def search(words, log=lambda line: None, most=200):
    """([{id, name, version, about, bytes, source}], [what else to say]),
    the likeliest first."""
    words = words.lower().split()
    if not words or not chosen():
        return [], [OFF] if words else []
    good, bad = _all_lists(chosen())
    found = []
    whole = "-".join(words)
    for order, (ident, rows) in enumerate(good.items()):
        for name, (version, about, size, program, *more) in rows.items():
            if name != whole and (not program or not all(w in name or w in about.lower() for w in words)):
                continue
            rank = 0 if name == whole else 1 if name.startswith(whole) else 2 if all(w in name for w in words) else 3
            # The AUR has much that is alike: what most people voted for first,
            # and after what Debian or a maker gives out.
            found.append(((rank, *((1, -more[0]) if more else (0, 0)), name, order), {
                "id": f"{ident}/{name}", "name": name, "version": version, "about": about, "bytes": size,
                "source": ident}))
    found.sort(key=lambda item: item[0])
    if len(found) > most:
        bad.insert(0, f"Those are the first of {len(found)}. With another word there are fewer.")
    return [row for _, row in found[:most]], bad


def row_of(ident):
    """What a source says about one program, "debian/supertux"."""
    where, _, name = ident.partition("/")
    rows = listed(where)
    if name not in rows:
        raise files.PackageError(f"{source(where)['name']} has no package called {name}.")
    version, about, size = rows[name][:3]
    return {"id": ident, "name": name, "version": version, "about": about, "bytes": size, "source": where}


def _short(version):
    return version.split(":", 1)[-1]


def line(row, have=()):
    """How the list says a program."""
    return (f"{row['name']}{', installed' if mine(row, have) else ''}: {row['about'] or 'no description'}. "
            f"Version {_short(row['version'])}, from {_from(source(row['source']))}")


def _from(s):
    return "the AUR" if s.get("kind") == "aur" else s["name"]


def mine(row, have):
    """The name under which a program is remembered when it is installed, from
    here or from a file; else None."""
    ident = files.Package("", "deb", row["name"]).ident
    return ident if ident in have else None


def name_of(origin):
    """The name of the source that something came from."""
    ident = origin.split("/")[0]
    return next((s["name"] for s in sources() if s["id"] == ident), ident)


def about(row, have=None):
    """What is asked before a program is installed."""
    s = source(row["source"])
    if have and have.get("version") == row["version"]:
        said = [f"You have {row['name']} {_short(row['version'])} already. Install it again?"]
    elif have:
        said = [f"Install {row['name']} {_short(row['version'])} in place of "
                f"{_short(have.get('version') or 'the one')}, which you have now?"]
    else:
        said = [f"Install {row['name']} {_short(row['version'])} for your account?"]
    if row["about"]:
        said.append(row["about"].rstrip(".") + ".")
    if s.get("kind") == "aur":
        votes = listed(s["id"])[row["name"]][4]
        said.append(f"It comes from the AUR, where {votes or 'no'} {'person' if votes == 1 else 'people'} voted for it. "
                    "It is made on this computer, which can take a minute or an hour, and what it needs for that is "
                    "downloaded.")
        return (f"{' '.join(said)}\n\nThe AUR has recipes that anybody can write, and nobody at Arch Linux or Sona has "
                "checked this one. A recipe and its program can do harm, so take only what you trust. Read the recipe "
                "first if you can: the button for that is on the page. Not every such program works on Sona.")
    said.append(f"It comes from {s['name']}, and is {files.size_words(row['bytes'])}. What it needs besides is "
                "downloaded too: the first time that can be a few hundred megabytes.")
    made = "Its maker made it for Debian and Ubuntu" if s.get("with") else f"{s['name']} made it for its own Linux"
    return f"{' '.join(said)}\n\n{made}, and nobody at Sona has checked it. Not every such program works on Sona."


# ---------- getting one ----------

def _download(s, names, folder, log, again=True):
    """These packages, into folder."""
    rows = listed(s["id"])
    gone = [n for n in names if n not in rows]
    if gone:
        raise files.PackageError(f"{s['name']} doesn't have {files._and(gone)} any more.")
    size = sum(rows[n][2] for n in names)
    if shutil.disk_usage(folder).free < 2 * size + 3 * 10 ** 8:
        raise files.PackageError(f"There isn't enough free space on the disk for {files.size_words(size)} more.")
    before = _filled(folder)
    with tempfile.TemporaryFile() as said, _only_one(s):
        p = subprocess.Popen([_tool("apt-get"), "download", *names], env=_set_up(s), cwd=folder, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=said)
        quarter = 0
        while True:
            try:
                p.wait(0.5)
                break
            except subprocess.TimeoutExpired:
                percent = min(99, 100 * (_filled(folder) - before) // max(size, 1))
                log(f"Percent: {percent}")
                if percent // 25 > quarter:
                    quarter = percent // 25
                    log(f"Progress: {25 * quarter} percent downloaded.")
        said.seek(0)
        words = said.read().decode("utf-8", "replace")
    if p.returncode and again and re.search(r"\b404\b", words):
        # A newer one took its place since the list was read.
        listed(s["id"], fresh=True)
        _download(s, names, folder, log, again=False)
    elif p.returncode:
        raise files.PackageError(_words(s, words))


def _filled(folder):
    total = 0
    for name in os.listdir(folder):
        try:
            total += os.lstat(os.path.join(folder, name)).st_size
        except OSError:
            pass
    return total


def _get_known(s, package, names, folder, log, tried):
    """Download those of the things that a package asks for by these names
    which the source has, or Debian for a maker's own source. Returns whether
    there were any."""
    # "a | b": the first that there is, or else the one that answers to such a name.
    either = {asked[0]: asked for p in [package, *package.beside] for asked in p.needs if asked}
    todo, any_there = [either.get(n, [n]) for n in dict.fromkeys(names) if n not in tried], False
    tried.update(names)
    for where in [s, *([source(s["with"])] if s.get("with") else [])]:
        if not todo:
            break
        rows, here, rest = listed(where["id"]), [], []
        gives = _lists.get(where["id"], {}).get("gives", {})
        # The pictures of a program's buttons: Qt does without that part, so
        # it is only recommended there.
        if ["libqt6gui6"] in todo and "qt6-svg-plugins" not in tried:
            todo.append(["qt6-svg-plugins"])
            tried.add("qt6-svg-plugins")
        for asked in todo:
            found = next((n for n in asked if n in rows), None) or next((gives[n] for n in asked if n in gives), None)
            if not found:
                rest.append(asked)
            elif found not in here and not any(f.startswith(found + "_") for f in os.listdir(folder)):
                here.append(found)
        if len(tried) > MOST or sum(rows[n][2] for n in here) + _filled(folder) > MOST_BYTES:
            raise files.PackageError("It needs too many other packages to be installed this way.")
        if here:
            _download(where, here, folder, log)
            any_there = True
        todo = rest
    return any_there


def get(ident, log=lambda line: None):
    """Download a program and what it needs, and make a package for Sona of
    it: what make() in sona_package_files.py gives. Nothing is installed."""
    row = row_of(ident)
    s = source(row["source"])
    folder, made = os.path.realpath(tempfile.mkdtemp(prefix="inside-", dir=files._work())), None
    try:
        if s.get("kind") == "aur":
            package = files.look(recipes.get(s, row["name"], listed(s["id"]), folder, log))
            # The version that the list has, also when the recipe found out another.
            package.version = row["version"]
            package.more.update(origin=ident, scratch=folder)
            made = files.make(package, log)
            return made
        log(f"Progress: Downloading {row['name']}, {files.size_words(row['bytes'])}.")
        _download(s, [row["name"]], folder, log)
        tried = {row["name"]}
        while True:
            package = _with_needs(s, row["name"], folder, log, tried)
            package.more.update(origin=ident, scratch=folder)
            made = files.make(package, log)
            if not _get_known(s, package, _more(package, made), folder, log, tried):
                return made
            log("Progress: It needs something more, which is downloaded too.")
            files._wipe(made.folder)
    except BaseException:
        files._wipe(folder)
        if made:
            files._wipe(made.folder)
        raise


def recipe(ident):
    """The recipe of a program of the AUR, to read."""
    row = row_of(ident)
    s = source(row["source"])
    if s.get("kind") != "aur":
        raise files.PackageError(f"{row['name']} has no recipe to read: it comes ready-made from {s['name']}.")
    return recipes.words(s, row, listed(s["id"])[row["name"]][5])


def _more(package, made):
    """What only Nix could say that it needs: that nixpkgs has no program of
    that name, or not that version of a library after all."""
    return (made.report.get("unknown", []) + files._where(package, made.report.get("missing", []))
            + made.report.get("lacking", []) + made.report.get("wished", []))


def make(package, log=lambda line: None):
    """Make a package for Sona of a file that the person has: make() in
    sona_package_files.py. What a Debian package needs and NixOS doesn't
    have comes from Debian or Ubuntu, when the person has that source on."""
    made = files.make(package, log)
    if made is None or package.kind != "deb":
        return made
    # Whole distributions, not a maker's own source; the one it is made for first.
    places = [i for i in chosen() if not source(i).get("with") and not source(i).get("kind")]
    for place in sorted(places, key=lambda i: i not in package.version):
        if not _more(package, made):
            break
        s, own, tried = source(place), package.beside, {package.name}
        folder = os.path.realpath(tempfile.mkdtemp(prefix="inside-", dir=files._work()))
        try:
            while _get_known(s, package, _more(package, made), folder, log, tried):
                log(f"Progress: It needs something more, which comes from {s['name']}.")
                while True:
                    package.beside = own + [files.look(os.path.join(folder, f), beside=False)
                                            for f in sorted(os.listdir(folder))]
                    if not _get_known(s, package, files.wanted(package), folder, log, tried):
                        break
                before, made = made, files.make(package, log)
                files._wipe(before.folder)
        except files.PackageError as e:
            # Then it is as it was without: the person is asked about that.
            log(f"Progress: {e}")
        finally:
            package.beside = own
            files._wipe(folder)
    return made


def _with_needs(s, name, folder, log, tried):
    """The package, with every other one beside it that the source has to give."""
    path = next(os.path.join(folder, f) for f in sorted(os.listdir(folder)) if f.startswith(name + "_"))
    while True:
        package = files.look(path)
        # Also what it doesn't ask for itself, such as the part that lets a
        # screen reader read it.
        there = {package.path, *(p.path for p in package.beside)}
        package.beside += [files.look(os.path.join(folder, f), beside=False) for f in sorted(os.listdir(folder))
                           if f.endswith(".deb") and os.path.join(folder, f) not in there]
        if not _get_known(s, package, files.wanted(package), folder, log, tried):
            return package


# ---------- newer versions ----------

def _newer(new, old):
    return subprocess.run(["dpkg", "--compare-versions", new, "gt", old], capture_output=True).returncode == 0


def newer():
    """[(what is known of it, row)] of what was installed from a source and
    has something newer there now, be it the program or a part that came with
    it, and what else to say."""
    have = [e for e in files.installed().values() if e.get("origin")]
    known = {s["id"]: s for s in sources()}
    places = {e["origin"].split("/")[0] for e in have} & set(known)
    good, bad = _all_lists(places | {known[i]["with"] for i in places if known[i].get("with")}, fresh=True)
    out = []
    for entry in have:
        where, _, package = entry["origin"].partition("/")
        if where not in known:
            bad.append(f"Sona doesn't have the package source of {package} any more, so it stays as it is.")
        elif where in good and package not in good[where]:
            bad.append(f"{known[where]['name']} doesn't have {package} any more, so it stays as it is.")
        elif where in good:
            lists = [good.get(i, {}) for i in (where, known[where].get("with"))]
            now = {part: next((rows[part][0] for rows in lists if part in rows), None) for part in entry.get("parts", {})}
            if _newer(good[where][package][0], entry["version"]) or any(
                    now[part] and _newer(now[part], version) for part, version in entry.get("parts", {}).items()):
                out.append((entry, row_of(entry["origin"])))
    return out, bad, bool(have)


def update(log=lambda line: None):
    """Install the newer versions. Returns what to say."""
    log("Progress: Looking for newer versions.")
    todo, bad, any_there = newer()
    if not any_there:
        return "Nothing is installed from a package source yet."
    done = []
    for entry, row in todo:
        try:
            made = get(row["id"], log)
            wrong = files.problem(made)
            # Unless it was installed in spite of something like it.
            if wrong and not entry.get("despite"):
                made.forget()
                bad.append(f"{row['name']} was left as it is. {wrong.split(' Install it anyway?')[0]}")
                continue
            files.add(made, log)
            done.append(f"{row['name']} {_short(row['version'])}")
        except (files.PackageError, OSError, ValueError) as e:
            bad.append(f"{row['name']} was left as it is. {_reason(source(row['source']), e)}")
    said = [f"Updated {files._and(done)}."] if done else [] if todo else [
        f"Everything {'else ' if bad else ''}you have from package sources is the newest."]
    return " ".join(said + bad)


# ---------- in a terminal ----------

HELP = """sona package search WORDS    find programs of Debian, Ubuntu, some makers and the AUR
sona package get NAME        install one of them (or SOURCE/NAME)
sona package recipe NAME     read the recipe of a program of the AUR
sona package update          newer versions of those you have
sona package sources         which sources there are, and which are on
sona package sources on ID   have one on (or off)"""


def _tell(line):
    if not line.startswith("Percent: "):
        print(line, flush=True)


def cli(cmd, args, yes):
    """What sona package does with the sources; None when cmd is something else."""
    if cmd == "search" and args:
        rows, bad = search(" ".join(args))
        have = files.installed()
        for row in rows:
            print(f"{row['id']}{', installed' if mine(row, have) else ''}: {line(row).split(': ', 1)[1]}")
        for words in bad or ([] if rows else ["Nothing was found."]):
            print(words)
        return 0 if rows else 1
    if cmd == "get" and args:
        for name in args:
            if "/" not in name:
                good, bad = _all_lists(chosen())
                name = next((f"{i}/{name}" for i, rows in good.items() if name in rows), None)
                if not name:
                    raise files.PackageError(" ".join(bad) or "No package source that is on has that.")
            row = row_of(name)
            if not files._ask(about(row, files.installed().get(mine(row, files.installed()))), yes):
                print("Nothing was installed.")
                return 1
            made = get(name, _tell)
            wrong = files.problem(made)
            if wrong and not files._ask(wrong, yes):
                made.forget()
                print("Nothing was installed.")
                return 1
            print(files.add(made, _tell))
        return 0
    if cmd == "recipe" and len(args) == 1:
        print(recipe(args[0] if "/" in args[0] else "aur/" + args[0]))
        return 0
    if cmd in ("update", "upgrade"):
        print(update(_tell))
        return 0
    if cmd == "sources":
        on = chosen()
        if len(args) == 2 and args[0] in ("on", "off"):
            source(args[1])
            on = sorted({*on, args[1]} if args[0] == "on" else {*on} - {args[1]})
            choose(on)
            clear()
        for s in sources():
            print(f"{s['id']}: {s['name']}, {'on' if s['id'] in on else 'off'}. {s['about']}")
        return 0
    return None
