#!/usr/bin/env python3
"""checks/files-window-test.py: Sona Files (sona-desktop files), typed with the
keyboard on a hidden display: into folders and out again, back and forward,
typing a folder, hidden files, several files copied into another folder, a
second window, that Alt and Shift+F10 open the menus, and a cloud account that
answers slowly. (The trash needs GNOME's gvfs, so it is in
checks/desktop-keys-test.py, in a whole Sona.)

    dbus-run-session -- PYTHON checks/files-window-test.py SONA XVFB XDOTOOL WORK

It is the files-window check (flake.nix), which runs it in Nix's sandbox:
    nix build -L .#checks.x86_64-linux.files-window
"""

import contextlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import time

if sys.argv[1] == "--inside":
    SONA = sys.argv[2]
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader("sona_desktop", os.path.join(SONA, "sona-tools", "sona-desktop"))
    sd = importlib.util.module_from_spec(importlib.util.spec_from_loader("sona_desktop", loader))
    loader.exec_module(sd)
    report = open(os.environ["REPORT"], "a", buffering=1)

    def note(kind, what):
        report.write(json.dumps([kind, what]) + "\n")
    say, fill, build, show_rows = sd.FileList.say, sd.Files.fill, sd.Files.build_menu, sd.FileList.show_rows
    sd.FileList.say = lambda self, text: (note("said", text), say(self, text))[1]

    def new_fill(self, *args):
        fill(self, *args)
        note("rows", [row[0] for row in self.store])
        return False

    def new_show(self, rows):
        show_rows(self, rows)
        note("rows", [row[0] for row in self.store])
        line, column = self.view.get_cursor()
        if line:
            note("focused", [self.get_title(), column is not None])

    def new_build(self, row, event):
        menu = build(self, row, event)
        note("menu", [row[0] if row else None, [i.get_label() for i in menu.get_children()
                                               if i.get_label()]])
        return menu
    properties = sd.FileList.properties

    def new_properties(self):
        note("properties", (self.selected() or [None])[0])
        return properties(self)
    sd.Files.fill, sd.Files.build_menu, sd.FileList.show_rows = new_fill, new_build, new_show
    sd.FileList.properties = new_properties

    # A cloud account (or a server) that answers slowly: each look into a folder of it takes
    # as long as the file SLOW says ("broken": it ends in an error), and so
    # does each question of the window itself whether there is a folder. A
    # file SLOW.copy: how long it takes to copy something. Noted: whenever
    # the window had to wait, whether a window's list has the keyboard, and
    # which folders were looked into. The signal USR1: as if a drive came or
    # went. USR2: and the window in the folder Zoo is closed at once. As long
    # as there is a file SLOW.stall, what is done with a file there gets no
    # answer, as from a service that has stopped in the middle.
    if os.environ.get("SLOW"):
        quick, is_there, seen = os.scandir, os.path.isdir, [time.monotonic()]

        def pause(place):
            if "/Cloud/" in os.path.realpath(place) or sd.is_far(place):
                with open(os.environ["SLOW"]) as f:
                    how = f.read()
                if how == "broken":
                    raise OSError(5, "Input/output error", place)
                time.sleep(float(how))

        class Unsure:
            """Something of which the service doesn't say what it is."""
            def __init__(self, entry):
                self.name, self.path = entry.name, entry.path

            def is_dir(self):
                raise OSError(5, "Input/output error")

        class Late:
            """What was in the folder when it was asked for. It comes later."""
            def __init__(self, place="."):
                note("looked", place)
                try:
                    with quick(place) as entries:
                        self.entries = iter([Unsure(e) if e.name.startswith("Unsure") else e for e in entries])
                finally:
                    pause(place)
            __iter__ = __enter__ = lambda self: self  # noqa: E731
            __next__ = lambda self: next(self.entries)  # noqa: E731
            close = __exit__ = lambda self, *_: None  # noqa: E731

        def slow_isdir(place):
            if sd.threading.current_thread() is sd.threading.main_thread() or "is_folder" in sys._getframe(1).f_code.co_qualname:
                pause(os.path.dirname(os.path.realpath(place)))     # (whether the account is there, the service isn't asked)
            return is_there(place)

        def drive(closes=None):
            for w in sd.Gtk.Window.list_toplevels():
                if isinstance(w, sd.Files) and w.get_visible():
                    w.drives_changed()
                    if w.get_title() == closes:
                        w.destroy()
            return False

        bar = []

        def beat():
            now = time.monotonic()
            if not bar:       # where the menus are, for the mouse
                bar.extend((i.get_label(), i.get_allocation().x + i.get_allocation().width // 2) for w in sd.Gtk.Window.list_toplevels()
                           if isinstance(w, sd.Files) and w.get_mapped() for i in w.bar.get_children())
                note("bar", dict(bar))
            if now - seen[0] > 1.5:
                note("stuck", round(now - seen[0], 1))
            seen[0] = now
            for w in sd.Gtk.Window.list_toplevels():
                if isinstance(w, sd.Files) and w.get_visible() and with_it.get(w) != w.view.is_focus():
                    with_it[w] = w.view.is_focus()
                    note("keyboard", with_it[w])
            return True

        def slow_stat(place, *args, **more):
            """(Only errors. What takes its time is above.)"""
            with open(os.environ["SLOW"]) as f:
                if f.read() == "broken" and "/Cloud/" in str(place):
                    raise OSError(5, "Input/output error", place)
            return ask(place, *args, **more)

        def slow_bring(*what):
            target = bring(*what)
            if os.path.exists(os.environ["SLOW"] + ".copy"):
                with open(os.environ["SLOW"] + ".copy") as f:
                    time.sleep(float(f.read()))
            return target

        def slow_connect(self, file, done):
            """The server box: a second later it is a folder, where gvfs has them."""
            def connected():
                note("connected", file.get_uri())
                done(os.path.join(os.environ["XDG_RUNTIME_DIR"], "gvfs", "box"))
                return False
            if not file.get_uri().startswith("sftp://box"):
                connect(self, file, done)
                return
            self.say("Connecting.")
            sd.GLib.timeout_add(1000, connected)
        connect, sd.Files.connect_to = sd.Files.connect_to, slow_connect

        def stall(place):
            while place and "/Cloud/" in os.path.realpath(place) and os.path.exists(os.environ["SLOW"] + ".stall"):
                time.sleep(0.05)

        def stalls(where, name):
            work = getattr(where, name)

            def later(what, *more):
                stall(what if isinstance(what, str) else what.get_path())
                return work(what, *more)
            setattr(where, name, later)
        for where, name in ((os, "mkdir"), (os, "rename"), (sd.Gio.File, "trash"), (sd.Gio.File, "query_info"), (sd, "shortcut")):
            stalls(where, name)

        def follow(folder, facts, flags, cancel):
            """Where links are followed, a folder is there when each of them was answered."""
            if folder.get_path() and not flags & sd.Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS:
                for entry in quick(folder.get_path()):
                    stall(entry.is_symlink() and entry.path)
            return children(folder, facts, flags, cancel)
        children, sd.Gio.File.enumerate_children = sd.Gio.File.enumerate_children, follow
        with_it, bring, sd.bring = {}, sd.bring, slow_bring
        launch = sd.Gio.AppInfo.launch_default_for_uri_async
        sd.Gio.AppInfo.launch_default_for_uri_async = lambda *what: sd.GLib.timeout_add(
            1000, lambda: launch(*what) and False)
        ask, os.stat = os.stat, slow_stat
        os.scandir, os.path.isdir, sd.PATIENCE, sd.SOON, sd.LIMIT = Late, slow_isdir, 2, 1, 2.5
        sd.GLib.timeout_add(50, beat)
        signal.signal(signal.SIGUSR1, lambda *_: sd.GLib.idle_add(drive))
        signal.signal(signal.SIGUSR2, lambda *_: sd.GLib.idle_add(drive, "Zoo - Files"))

    # Drives: made up, as the sandbox has none. STICK is ready; BACKUP is
    # there but not open yet. DRIVES: the folder they are in.
    if os.environ.get("DRIVES"):
        class Mount:
            def __init__(self, name):
                self.name = name
            get_name = lambda self: self.name  # noqa: E731
            get_root = lambda self: sd.Gio.File.new_for_path(os.path.join(os.environ["DRIVES"], self.name))  # noqa: E731
            is_shadowed = lambda self: False  # noqa: E731
            get_volume = lambda self: self  # noqa: E731
            get_drive = can_eject = lambda self: None  # noqa: E731

            def unmount_with_operation(self, _flags, _operation, _cancel, done, how):
                mounts.remove(self)
                note("unplugged", self.name)
                sd.GLib.idle_add(lambda: done(self, None, how) and False)
            unmount_with_operation_finish = lambda self, result: True  # noqa: E731

        class Volume:
            mounted = None
            get_name = lambda self: "BACKUP"  # noqa: E731
            can_mount = lambda self: True  # noqa: E731
            get_mount = lambda self: self.mounted  # noqa: E731

            def mount(self, _flags, _operation, _cancel, done):
                self.mounted = Mount("BACKUP")
                mounts.append(self.mounted)
                sd.GLib.idle_add(lambda: done(self, None) and False)
            mount_finish = lambda self, result: True  # noqa: E731
        mounts, volumes, set_up = [Mount("STICK")], [Volume()], sd.Files.set_up

        class Monitor:
            get_mounts = lambda self: list(mounts)  # noqa: E731
            get_volumes = lambda self: volumes  # noqa: E731
            connect = lambda self, *_: 0  # noqa: E731

        def new_set_up(self, *args):
            set_up(self, *args)
            self.volumes = Monitor()
        sd.Files.set_up = new_set_up
    lines = sd.Files.place_lines

    def new_lines(self):
        got = lines(self)
        note("places", [ln[0] for ln in got if ln])
        return got
    sd.Files.place_lines = new_lines
    sys.argv = ["sona-desktop", "files", *sys.argv[3:]]
    sys.exit(sd.main())

SONA, XVFB, XDOTOOL, WORK = sys.argv[1:5]
BIN, HOME, RUN = (os.path.join(WORK, n) for n in ("bin", "home", "run"))
for folder in (BIN, RUN, *(os.path.join(HOME, n) for n in ("Desktop", "Music/Album/Deep", "Papers", ".secret"))):
    os.makedirs(folder, exist_ok=True)
os.chmod(RUN, 0o700)
for name in ("a.txt", "b.txt", "c.txt"):
    with open(os.path.join(HOME, "Papers", name), "w") as f:
        f.write(name)
open(os.path.join(HOME, "zebra.txt"), "w").close()
REPORT = os.path.join(WORK, "report")
OPENED = os.path.join(WORK, "opened")
for name in ("spd-say", "mate-terminal", "engrampa", "sona", "reader"):
    with open(os.path.join(BIN, name), "w") as f:
        f.write(f"#!{sys.executable}\n")
        if name in ("mate-terminal", "reader", "spd-say"):
            f.write(f"import sys\nopen({OPENED!r}, 'a').write(' '.join([{name!r}, *sys.argv[1:]]) + chr(10))\n")
    os.chmod(os.path.join(BIN, name), 0o755)
for name, text in ((".local/share/applications/reader.desktop",
                    f"[Desktop Entry]\nType=Application\nName=Reader\nExec={BIN}/reader %f\nMimeType=text/plain;\n"),
                   (".config/mimeapps.list", "[Default Applications]\ntext/plain=reader.desktop\n")):
    os.makedirs(os.path.dirname(os.path.join(HOME, name)), exist_ok=True)
    with open(os.path.join(HOME, name), "w") as f:
        f.write(text)

# Another program that has a file on the clipboard. It hands it over when it may (a file is there that says so).
HOLDER = """
import gi, os, sys, time
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk
def get(_window, data, _info, _time):
    while not os.path.exists(sys.argv[2]):
        time.sleep(0.05)
    data.set(data.get_target(), 8, f"file://{sys.argv[1]}\\r\\n".encode())
window = Gtk.Window()
window.realize()
Gtk.selection_add_target(window, Gdk.SELECTION_CLIPBOARD, Gdk.Atom.intern("text/uri-list", False), 0)
window.connect("selection-get", get)
Gtk.selection_owner_set(window, Gdk.SELECTION_CLIPBOARD, 0)
Gtk.main()
"""
failures, started = [], []


def check(ok, what, detail=""):
    print(("ok   " if ok else "FAIL ") + what + (f" ({detail})" if detail != "" and not ok else ""), flush=True)
    if not ok:
        failures.append(what)


def notes(kind):
    try:
        with open(REPORT) as f:
            return [w for k, w in map(json.loads, f) if k == kind]
    except OSError:
        return []


def wait(test, seconds=6.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not test():
        time.sleep(0.1)
    return test()


def stop(p):
    if p.poll() is None:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


# ----- addresses of servers -----
loader = importlib.machinery.SourceFileLoader("sona_desktop", os.path.join(SONA, "sona-tools", "sona-desktop"))
sys.dont_write_bytecode = True
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
sd = importlib.util.module_from_spec(importlib.util.spec_from_loader("sona_desktop", loader))
loader.exec_module(sd)
for typed, want in (
        (("ftp", "ftp.example.com"), "ftp://ftp.example.com/"),
        (("ftps", " ftp.example.com:2121 ", "/Music/My songs/", "chase"), "ftps://chase@ftp.example.com:2121/Music/My%20songs"),
        (("sftp", "box", "", "a@b"), "sftp://a%40b@box/"),
        (("sftp", "ftp://me@old.example.com/pub"), "ftp://me@old.example.com/pub"),
        (("smb", r"\\\\PC\\Shared"), "smb://PC/Shared"), (("davs", "cloud.example.com/dav/me"), "davs://cloud.example.com/dav/me"),
        (("ftp", "[::1]:2121"), "ftp://[::1]:2121/")):
    check(sd.server_address(*typed) == (want, None), f"address: {typed}", sd.server_address(*typed))
for typed in (("ftp", ""), ("ftp", "two words"), ("ftp", "host:port"), ("smb", "PC"), ("ftp", "gopher://x/"),
              ("ftp", "host:99999")):
    got = sd.server_address(*typed)
    check(got[0] is None and got[1].endswith("."), f"no address: {typed}", got)
sd.save_servers([("Daniel", "ftp://d@example.com/")])
check(sd.load_servers() == [("Daniel", "ftp://d@example.com/")] and os.stat(sd.SERVERS).st_mode & 0o777 == 0o600,
      "servers are kept, for their owner only")
sd.save_servers([])
got = sd.server_rows(os.path.join(HOME, "Papers"), "name", False) + sd.server_rows(HOME, "kind", False)
check([n for n, _ in got] == ["a.txt", "b.txt", "c.txt", "Desktop, folder", "Music, folder", "Papers, folder",
                              "zebra.txt"], "a folder on a server is read as plain files", got)


class NoDate:
    """A folder of which a server doesn't say when it was changed."""
    name, is_dir, path = "Letters", lambda self: True, os.path.join(HOME, "Cloud", "account", "Letters")

    def stat(self):
        raise OSError(5, "Input/output error")


class Unknown(NoDate):
    """And something of which it doesn't even say whether it is a folder."""
    name, is_dir, path = "Zoo", NoDate.stat, os.path.join(HOME, "Cloud", "account", "Zoo")


class Link:
    """A link into an account: the Menu key may not ask there what it is."""
    name = "song.mp3"

    def is_dir(self, follow_symlinks=True):
        asked.append(follow_symlinks)
        return False


asked, look, os.scandir = [], os.scandir, lambda _place: contextlib.nullcontext([Link()])
got = sd.music_in("/here")
os.scandir = look
check(got == ["/here/song.mp3"] and asked == [False], "looking for music follows no links", (got, asked))
for name in ("b/2.mp3", "b/1.mp3", "B c/x/4.ogg", "a.mp3", "b/words.txt"):
    os.makedirs(os.path.dirname(os.path.join(HOME, "Songs", name)), exist_ok=True)
    open(os.path.join(HOME, "Songs", name), "w").close()
os.symlink(HOME, os.path.join(HOME, "Songs", "round"))
got = [os.path.relpath(path, os.path.join(HOME, "Songs")) for path in sd.music_in(os.path.join(HOME, "Songs"))]
check(got == ["a.mp3", "b/1.mp3", "b/2.mp3", "B c/x/4.ogg"], "music is found in order, each folder after what is before it", got)
shutil.rmtree(os.path.join(HOME, "Songs"))
look, os.scandir = os.scandir, lambda _place: contextlib.nullcontext([Unknown(), NoDate()])
got = sd.server_rows("/far", "date", False)
os.scandir = look
check(got == [("Letters, folder", NoDate.path), ("Zoo, can't be read now", Unknown.path)],
      "and one without its date is still a folder", got)
os.environ["HOME"], known = HOME, os.environ.get("HOME")
os.makedirs(Unknown.path)
check([sd.is_folder(*row) for row in [*got, ("Zoo", Unknown.path)]] == [True, True, False],
      "what couldn't be read is asked about again when it is used", got)
os.removedirs(Unknown.path)
cloud, link, ask = os.path.join(HOME, "Cloud"), os.path.join(HOME, "link"), os.stat
os.symlink(f"{cloud}/one/a", link)
check([sd.account_of(link), sd.account_of(link, follow=False), sd.account_of(f"{cloud}/one/a/b")] == [f"{cloud}/one", None, f"{cloud}/one"],
      "a link on the Desktop is a file of this computer, and leads to the account")
gone = sd.behind(link)


def no_good(path, *more, **how):
    if path == link:
        raise OSError(5, "Input/output error")
    return ask(path, *more, **how)


os.stat = no_good
check(gone[:2] == (False, False) and sd.behind(link) is None, "a link is only called gone if the service says so, and not if it has trouble", gone)
os.stat = ask
os.unlink(link)


class Waiting:
    """What a window does when it waits for an account itself."""
    picked, unfinished, did, begun, keep_running = set(), {}, [], [], lambda self: lambda: self.did.append("ended")  # noqa: E731
    files = lambda self: [(path[-1], path) for path in paths]  # noqa: E731
    after_menu = lambda self, done: done()  # noqa: E731
    show_done = lambda self, words, gone: self.did.append((words, [path[-1] for path in gone]))  # noqa: E731

    def patiently(self, _work, path, more, begun, late):
        self.begun.append(begun)
        if "/one/" in path:
            time.sleep(0.01)
            raise TimeoutError(110, "no answer." + more)


window, waits = Waiting(), (sd.SOON, sd.LIMIT, sd.say)
paths = [f"{cloud}/one/a", f"{cloud}/two/b", f"{HOME}/c", f"{cloud}/one/d"]
sd.FileList.to_trash(window)
check(window.did == [("Moved 2 things to the trash. Couldn't move the other 2 to the trash: no answer. a may still be moved later.", ["b", "c"])],
      "an account that doesn't answer doesn't hold up the files of another one", window.did)
check(len(window.begun) == 3 and window.begun[1] - window.begun[0] >= 0.01, "and each account has its own minute", window.begun)
sd.SOON, sd.LIMIT, sd.say = 0.3, 0.9, lambda words: window.did.append(words)


def parts(seconds, number):
    """A piece of work with several parts: how many were done, and the trouble there was."""
    window.did, begun = [], time.monotonic()
    for n in range(number):
        try:
            sd.FileList.patiently(window, lambda: time.sleep(seconds) or "done", f"{cloud}/one/{n}", more=" Later.", begun=begun,
                                  late=lambda asked: window.did.append(asked.answer))
        except TimeoutError as e:
            return n, e.strerror, window.did[:], round(time.monotonic() - begun, 1)
    return number, "", window.did[:], 0


loud = "Waiting for the service."
got = parts(0.1, 15), parts(0.7, 5)
check(got[0] == (15, "", [loud], 0), "a service that answers isn't cut off, and that it waits is said once", got[0])
check(got[1] == (1, "the service takes too long to answer. Later.", [loud], 1.0), "one that takes long for each part is, after the limit for all", got[1])
check(parts(0.1, 2)[1] == "the service is still busy with 1.", "nothing else is done with a file that it is still busy with", window.unfinished)
loop_until = time.monotonic() + 1
while time.monotonic() < loop_until:
    sd.GLib.MainContext.default().iteration(False)
    time.sleep(0.01)
check(window.did == ["done", "ended"] and parts(0.1, 2)[:2] == (2, ""), "and when it has done that, it is told, and the file can be used again",
      (window.did, window.unfinished))
sd.SOON, sd.LIMIT, sd.say = waits
os.environ.pop("HOME") if known is None else os.environ.update(HOME=known)

# What services say late: each is asked once, waited for once, and what comes later is told once.
far = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/run/user/0", "gvfs")
gate, asked, told = sd.threading.Event(), [], []
answers = sd.Answers(lambda path: (asked.append(path[-1]), path[-1] == "z" or gate.wait(20), (path[-1].upper(), len(asked)))[2],
                     lambda answer: answer[0])


def about(*paths):
    begun = time.monotonic()
    got = answers.about([f"{far}/{path}" for path in paths], "/here", 0.5, lambda: told.append(1))
    return "".join(letter for letter, _ in got.values()), round(time.monotonic() - begun, 1)


def loop(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        sd.GLib.MainContext.default().iteration(False)
        time.sleep(0.01)


check([about("one/a", "one/b"), about("one/a", "one/b"), about("one/a", "one/b", "one/c")] == [("", 0.5), ("", 0.0), ("", 0.0)]
      and asked == ["a"], "a service that doesn't answer is asked once, and waited for once", asked)
check(about("one/a", "one/b", "two/z") == ("Z", 0.0), "another one answers all the same", asked)
gate.set()
loop(0.5)
check(told == [1] and about("one/a", "one/b", "two/z") == ("ABZ", 0.0), "what it says later is told, and there at once", told)
loop(0.5)
check(told == [1] and asked.count("a") == 2 and about("one/a", "one/b", "one/c") == ("ABC", 0.0),
      "it is asked again all the same, and if nobody would see a difference, nothing is told", (told, asked))
gate.clear()
answers.known[f"{far}/one/b"] = ("old", 0)
check(about("one/a", "one/b") == ("Aold", 0.5), "until it answers, what was known is good enough")
gate.set()
loop(0.5)
check(told == [1, 1] and about("one/a", "one/b") == ("AB", 0.0), "and something else than that is told", told)

try:
    read_fd, write_fd = os.pipe()
    started.append(subprocess.Popen(
        [XVFB, "-displayfd", str(write_fd), "-screen", "0", "1280x900x24", "-nolisten", "tcp"],
        pass_fds=(write_fd,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    os.close(write_fd)
    with os.fdopen(read_fd) as f:       # the whole line: if this end is closed before, Xvfb ends
        number = f.readline().strip()
    assert number.isdigit() and (number != "0" or os.environ.get("NIX_BUILD_TOP")), number
    X = {"DISPLAY": f":{number}"}

    def xdo(*args):
        out = subprocess.run([XDOTOOL, *args], env=X, capture_output=True, text=True).stdout.split()
        time.sleep(0.15)
        return out

    def key(*names):
        for name in names:
            xdo("key", name)

    def windows(title=" - Files$"):
        return xdo("search", "--onlyvisible", "--name", title)

    def front(title=" - Files$", seconds=6):
        found = wait(lambda: windows(title), seconds)
        if found:
            xdo("windowfocus", "--sync", found[-1])
        return found

    def opened():
        """What the programs beside Files were asked for."""
        try:
            with open(OPENED) as f:
                return f.read().splitlines()
        except OSError:
            return []
    said = lambda: notes("said")  # noqa: E731
    rows = lambda: notes("rows")[-1]  # noqa: E731

    def on():
        """The line the keyboard is on, by its menu."""
        key("Menu")
        got = notes("menu")[-1][0]
        key("Escape")
        return got

    env = {**X, "PATH": BIN + ":" + os.path.dirname(sys.executable), "HOME": HOME, "XDG_RUNTIME_DIR": RUN,
           "XDG_CONFIG_HOME": os.path.join(HOME, ".config"), "REPORT": REPORT,
           "XDG_DATA_DIRS": os.environ.get("XDG_DATA_DIRS", ""), "GIO_USE_VFS": "local",
           "GIO_USE_VOLUME_MONITOR": "unix", "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
           "GI_TYPELIB_PATH": os.environ.get("GI_TYPELIB_PATH", ""), "PYTHONDONTWRITEBYTECODE": "1",
           "NO_AT_BRIDGE": "1", "GDK_BACKEND": "x11", "GSETTINGS_BACKEND": "memory", "LANG": "C.UTF-8"}
    log = open(os.path.join(WORK, "log"), "w")

    def files(*args):
        p = subprocess.Popen([sys.executable, __file__, "--inside", SONA, *args], env=env,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        started.append(p)
        return p
    app = files()
    check(wait(lambda: windows("^Your home folder - Files$"), 30), "it opens on the home folder")
    time.sleep(1)
    front()
    check(xdo("search", "--onlyvisible", "--class", "^sona-files$"), "its window has the class its menu entry names")
    check(rows() == ["Desktop, folder", "Music, folder", "Papers, folder", "zebra.txt"], "its files are there", rows())

    key("m", "Return")
    check(wait(lambda: windows("^Music - Files$")) and "Music, 1 thing." in said(), "Enter goes into a folder", said()[-2:])
    key("Return", "Return")
    check("Deep, empty." in said(), "and deeper, and an empty one is said to be empty", said()[-2:])
    key("Menu")
    menu = [ln.replace("_", "") for ln in notes("menu")[-1][1]]
    key("Escape")
    check("New" in menu and "Out of this folder" in menu and "Open" not in menu, "its menu has what can be done there", menu)
    key("BackSpace")
    check(on() == "Deep, folder", "Backspace goes out, onto the folder you came from", on())
    key("alt+Up", "alt+Up")
    check(windows("^Your home folder - Files$") and on() == "Music, folder", "Alt+Up twice is home again", on())
    key("alt+Left")
    check(windows("^Music - Files$"), "Alt+Left goes back", said()[-1:])
    key("alt+Right")
    check(windows("^Your home folder - Files$"), "Alt+Right goes forward", said()[-1:])

    # Shift+Enter: the menu, and nothing is opened.
    count, place = len(notes("menu")), rows()
    key("m", "shift+Return")
    check(len(notes("menu")) == count + 1 and notes("menu")[-1][0] == "Music, folder",
          "Shift+Enter opens the menu of the line", notes("menu")[-1:])
    key("Escape")
    check(rows() == place and windows("^Your home folder - Files$"), "and does not go into the folder", rows())

    # The buttons: Back (Alt+B) to where you were, and Menu (Alt+M).
    key("m", "Return", "alt+b")
    check(wait(lambda: windows("^Your home folder - Files$")) and on() == "Music, folder",
          "the Back button goes back, onto the folder", said()[-1:])
    count = len(notes("menu"))
    key("alt+m")
    check(wait(lambda: len(notes("menu")) > count), "the Menu button opens the menu")
    key("o")
    check(wait(lambda: windows("^Music - Files$")), "and its letters work", windows())
    key("BackSpace")
    time.sleep(0.3)
    front()
    key("alt+Home")

    key("ctrl+h")
    check(".secret, folder" in rows(), "Control+H shows hidden files", rows())
    key("ctrl+h")
    check(".secret, folder" not in rows(), "and leaves them out again", rows())

    key("ctrl+l")
    front("^Go to a folder$")
    key("ctrl+a")
    xdo("type", "--delay", "30", "~/Papers")
    key("Return")
    time.sleep(0.4)
    front()
    check(rows() == ["a.txt", "b.txt", "c.txt"], "Control+L goes to the folder that is typed", rows())
    key("ctrl+l")
    front("^Go to a folder$")
    key("ctrl+a")
    xdo("type", "--delay", "30", "/no/such")
    key("Return")
    time.sleep(0.4)
    front()
    check("Couldn't open such: No such file or directory." in said() and windows("^Papers - Files$"),
          "one that is not there is said, and you stay", said()[-1:])
    for typed in ("~/Papers/a.txt", f"file://{HOME}/Papers/a.txt"):
        count = len(said())
        key("ctrl+l")
        front("^Go to a folder$")
        key("ctrl+a")
        xdo("type", "--delay", "30", typed)
        key("Return")
        time.sleep(0.4)
        front()
        check(said()[count:] == ["Couldn't open a.txt: Not a directory."] and windows("^Papers - Files$"),
              f"and so is one that is a file: {typed.split('/')[0]}", said()[count:])

    key("Home", "space", "Down", "space", "ctrl+c")
    check(said()[-1] == "2 things copied. Control+V pastes it.", "two files are picked and copied", said()[-3:])
    key("alt+Home", "d", "Return", "ctrl+v")
    desk = os.path.join(HOME, "Desktop")
    check(wait(lambda: sorted(os.listdir(desk)) == ["a.txt", "b.txt"]), "and pasted in another folder", os.listdir(desk))
    check(wait(lambda: "Copied 2 things to Desktop." in said()), "and it says where", said()[-1:])
    open(os.path.join(desk, "new.txt"), "w").close()
    check(wait(lambda: "new.txt" in rows()), "a file made by another program appears", rows())

    # ----- searching -----
    for name in ("Music/Album/Deep/Jam song.mp3", "Music/jam.txt", ".secret/jam hidden.txt"):
        open(os.path.join(HOME, name), "w").close()
    key("alt+Home", "ctrl+f")
    front("^Find files$")
    xdo("type", "--delay", "30", "JAM")
    key("Return")
    check(wait(lambda: windows("^Found JAM - Files$")), "Control+F finds files by a part of the name", said()[-3:])
    front()
    check(rows() and notes("rows") and on() == "jam.txt, in Music", "with the folder each is in", on())
    key("Down")
    check(on() == "Jam song.mp3, in Music/Album/Deep", "also deep down, whatever the capitals", on())
    key("Menu", "j")
    check(wait(lambda: windows("^Deep - Files$")) and on() == "Jam song.mp3", "and the menu goes to where it is", on())
    key("alt+Home", "ctrl+f")
    front("^Find files$")
    xdo("type", "--delay", "30", "no such thing")
    key("Return")
    time.sleep(0.5)
    front()
    check(wait(lambda: "Nothing with no such thing in its name was found." in said())
          and windows("^Your home folder - Files$"), "nothing found is said, and you stay", said()[-2:])
    key("ctrl+f")
    front("^Find files$")
    xdo("type", "--delay", "30", "jam")
    key("Return")
    time.sleep(0.5)
    front()
    key("BackSpace")
    check(wait(lambda: windows("^Your home folder - Files$")), "Backspace goes back to the folder", windows())

    # ----- connecting: the window, as far as it goes without a network -----
    key("alt+g", "s", "c")
    check(front("^Connect to a server$"), "Go, Servers, Connect to a server opens its window")
    key("alt+k", "Down", "Down", "alt+a")
    xdo("type", "--delay", "30", "ftp.example.com")
    key("Return")
    check(front("^Not protected$"), "FTP without protection: it says so and asks first")
    key("Return")
    time.sleep(0.3)
    check(not windows("^Not protected$") and front("^Connect to a server$"), "and Enter goes back, not on")
    key("Escape")
    time.sleep(0.3)
    front()

    # A server that was kept is in the Go menu of a window that is open already.
    sd.save_servers([("Zoo", "ftp://zoo.example.com/")])
    key("alt+Home")
    key("alt+g", "s", "z")
    check(wait(lambda: "Connecting." in said()), "a kept server is in the Go menu at once", said()[-2:])
    key("Escape", "Escape")
    time.sleep(0.5)
    sd.save_servers([])
    front()

    # ----- windows and tabs -----
    key("alt+Home", "p", "ctrl+Return")
    check(wait(lambda: windows("^Papers - Files$")) and len(windows()) == 2
          and windows("^Your home folder - Files$"), "Control+Enter opens the folder in a separate window", windows())
    front("^Papers - Files$")
    check(rows() == ["a.txt", "b.txt", "c.txt"], "with its files", rows())
    key("ctrl+w")
    check(wait(lambda: len(windows()) == 1), "Control+W closes it")
    front()

    key("alt+Home", "p", "ctrl+shift+Return")
    check(wait(lambda: windows("^Papers - Files$")) and len(windows()) == 1 and said()[-1] == "Tab 2 of 2, Papers.",
          "Control+Shift+Enter opens it in another tab, and says so", said()[-2:])
    key("b", "ctrl+Tab")
    check(wait(lambda: windows("^Your home folder - Files$")) and said()[-1] == "Tab 1 of 2, your home folder."
          and on() == "Papers, folder", "Control+Tab: the other tab, on the line it was on", (said()[-1:], on()))
    key("ctrl+shift+Tab")
    check(wait(lambda: windows("^Papers - Files$")) and on() == "b.txt", "Control+Shift+Tab goes back, also there",
          (said()[-1:], on()))
    key("alt+Left")
    check(said()[-1] == "There is nothing to go back to.", "each tab has its own way back", said()[-1:])
    key("ctrl+t")
    check(said()[-1] == "Tab 3 of 3, Papers.", "Control+T: another tab with this folder", said()[-1:])
    key("ctrl+f")
    front("^Find files$")
    xdo("type", "--delay", "30", "c.t")
    key("Return")
    check(wait(lambda: windows("^Found c.t - Files$")), "a search in a tab", said()[-1:])
    front()
    key("ctrl+Tab", "ctrl+Page_Up")
    check(said()[-1] == "Tab 3 of 3, found c.t." and on().startswith("c.txt"), "is still there when you come back to the tab", (said()[-2:], rows()))
    key("ctrl+w")
    check(wait(lambda: said()[-1] == "Tab closed. Tab 2 of 2, Papers."), "Control+W closes the tab only", said()[-1:])
    locked = os.path.join(HOME, "Locked")
    os.mkdir(locked, 0)
    key("alt+Home")
    wait(lambda: "Locked, folder" in rows())
    key("l", "ctrl+shift+Return")
    check(wait(lambda: said()[-1] == "Couldn't open Locked: Permission denied."), "a folder that can't be read: said",
          said()[-2:])
    key("ctrl+Tab")
    check(said()[-1] == "Tab 1 of 2, your home folder.", "and there is no tab for it", said()[-1:])
    main = windows()
    files(locked)
    new = wait(lambda: [w for w in windows() if w not in main], 20)
    before = len(said())
    check(wait(lambda: said()[before:] == ["Couldn't open Locked: Permission denied."]) and windows("^Your home folder - Files$"),
          "a window of its own for it: the home folder, and when it is there, why", (windows(), said()[before:]))
    xdo("windowfocus", "--sync", *new)
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    front()
    os.rmdir(locked)
    os.mkdir(os.path.join(HOME, "Brief"))
    wait(lambda: "Brief, folder" in rows())
    key("b", "ctrl+shift+Return", "ctrl+Tab")
    wait(lambda: said()[-1].startswith("Tab 3 of 3"))
    os.rmdir(os.path.join(HOME, "Brief"))
    key("ctrl+shift+Tab")
    check(wait(lambda: said()[-1] == "Tab 2 of 3, your home folder.")
          and "Couldn't open Brief: No such file or directory." in said(),
          "a tab whose folder is gone goes home", said()[-3:])
    key("ctrl+w", "ctrl+w")
    check(said()[-1] == "Tab closed. Your home folder." and len(windows()) == 1, "one tab is left", said()[-1:])
    key("ctrl+Tab")
    check(said()[-1] == "There is only this one tab. Control+T makes another.", "which is said", said()[-1:])

    # No two lines of a menu with the same letter: on a folder, and on a file.
    for start, what in (("p", "Papers, folder"), ("m", "Music, folder"), ("z", "zebra.txt")):
        key("alt+Home", start, "Menu")
        name, lines = notes("menu")[-1]
        key("Escape")
        letters = [ln[ln.index("_") + 1].lower() for ln in lines if "_" in ln]
        check(name == what and len(letters) == len(set(letters)), f"each line of the menu of {what} has its own letter",
              sorted(lines))
        check(("Open in a _separate window" in lines) == ("folder" in what), "a separate window is for folders", lines)

    # Places and drives: none here.
    key("alt+Home", "alt+p")
    check(wait(lambda: notes("places") and notes("places")[-1][0].replace("_", "") == "No drives are plugged in"),
          "Alt+P opens Places and drives, and says there are none", notes("places")[-1:])
    key("w")
    check(wait(lambda: windows("^The whole computer - Files$")), "a letter goes to a place", notes("places")[-1:])
    key("alt+Home")

    # Folders before files, or mixed.
    open(os.path.join(HOME, "apple.txt"), "w").close()
    wait(lambda: "apple.txt" in rows())
    first = rows()
    check([", folder" in n for n in first] == sorted((", folder" in n for n in first), reverse=True)
          and "apple.txt" in first, "folders come before files", first)
    key("alt+v", "f")
    check(wait(lambda: said()[-1] == "Folders and files are mixed.") and rows()[0] == "apple.txt",
          "View has the switch: mixed", (said()[-1:], rows()))
    key("alt+v", "f")
    check(wait(lambda: said()[-1] == "Folders come before files.") and rows() == first, "and back", rows())
    # The same and more in Preferences.
    key("ctrl+comma")
    check(front("^Preferences$"), "Control+Comma opens Preferences")
    key("alt+f")
    check(wait(lambda: rows()[0] == "apple.txt") and sd.load_settings().get("folders_first") is False,
          "Folders before files: off, at once, and kept", (rows(), sd.load_settings()))
    key("alt+f")
    check(wait(lambda: rows() == first), "and on again", rows())
    key("alt+w")
    check(wait(lambda: sd.load_settings().get("each_window") is True), "a window for each folder", sd.load_settings())
    key("alt+w", "alt+s", "Down")
    check(wait(lambda: sd.load_settings().get("sort") == "date"), "the order", sd.load_settings())
    key("Up")
    # Where it starts: the last folder, then one of your own.
    key("alt+i", "End")
    check(wait(lambda: sd.load_settings().get("start") == "last"), "start in the last folder", sd.load_settings())
    key("alt+p")
    check(front("^Pick the folder to start in$"), "a folder of your own can be picked")
    xdo("type", "--delay", "40", os.path.join(HOME, "Papers"))
    time.sleep(0.5)
    key("Return")
    time.sleep(0.6)
    if windows("^Pick the folder to start in$"):
        key("Return")
    check(wait(lambda: sd.load_settings().get("start") == os.path.join(HOME, "Papers")), "and is kept",
          (sd.load_settings(), said()[-2:]))
    front("^Preferences$")
    key("Escape")
    time.sleep(0.3)
    check(sd.start_folder() == os.path.join(HOME, "Papers"), "a new window starts there", sd.start_folder())
    sd.save_setting("start", "/no/such/drive")
    check(sd.start_folder() == HOME, "one that is gone: the home folder", sd.start_folder())
    sd.save_setting("start", "last")
    sd.save_setting("last", os.path.join(HOME, "Music"))
    check(sd.start_folder() == os.path.join(HOME, "Music"), "the last one", sd.start_folder())
    kept = {k: v for k, v in sd.load_settings().items() if k not in ("start", "last")}
    front()
    check(not windows("^Preferences$") and kept == {"folders_first": True, "each_window": False, "sort": "name"},
          "Escape closes it, and all of it is kept", sd.load_settings())
    os.remove(os.path.join(HOME, "apple.txt"))
    wait(lambda: "apple.txt" not in rows())
    got = sd.server_rows(HOME, "name", False, False), sd.server_rows(HOME, "date", False)
    check(got[0][-1][0] == "zebra.txt" and got[1][-1][0] == "zebra.txt", "on a server too", got)
    os.remove(sd.SETTINGS)

    # A window for each folder: the switch, beside the order that was chosen.
    sd.save_setting("sort", "name")
    key("alt+v", "o")
    check(wait(lambda: said()[-1] == "Each folder opens in a window of its own."), "View has the switch", said()[-1:])
    check(sd.load_settings() == {"sort": "name", "each_window": True}, "kept beside the other choices", sd.load_settings())
    key("alt+Home", "p", "Return")
    check(wait(lambda: len(windows()) == 2) and windows("^Your home folder - Files$"), "then Enter opens a window", windows())
    front("^Papers - Files$")
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    front()
    key("alt+v", "o")
    check(wait(lambda: said()[-1] == "Folders open in the same window."), "and it goes off again", said()[-1:])

    # The menu bar: Alt alone, and Go has the folders.
    def menus_open():
        # (A menu is a window without a name or a class of its own.)
        return xdo("search", "--onlyvisible", "--name", "")
    plain = len(menus_open())
    key("Alt_L")
    time.sleep(0.3)
    check(len(menus_open()) > plain, "Alt by itself opens the menus")
    key("Escape", "Escape")
    key("alt+g")
    time.sleep(0.3)
    key("h")
    check(wait(lambda: windows("^Your home folder - Files$")), "Go, Home folder", said()[-1:])

    # ----- "Show in folder", as a web browser asks for it -----
    bus = sd.Gio.bus_get_sync(sd.Gio.BusType.SESSION, None)

    def show(method, *paths):
        uris = [p if "://" in p else sd.Gio.File.new_for_path(p).get_uri() for p in paths]
        bus.call_sync("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                      "org.freedesktop.FileManager1", method, sd.GLib.Variant("(ass)", (uris, "")),
                      None, sd.Gio.DBusCallFlags.NO_AUTO_START, 8000, None)
    papers = os.path.join(HOME, "Papers")
    show("ShowItems", os.path.join(papers, "b.txt"), os.path.join(papers, "c.txt"))
    check(front("^Papers - Files$") and len(windows()) == 2 and on() == "b.txt",
          "Show in folder: one window, on the file", (windows(), on()))
    key("ctrl+w")
    show("ShowItems", papers)
    check(wait(lambda: len(windows("^Your home folder - Files$")) == 2), "a folder is shown in the one it is in", windows())
    front("^Your home folder - Files$")
    check(on() == "Papers, folder", "and the keyboard is on it", on())
    key("ctrl+w")
    show("ShowFolders", papers)
    check(front("^Papers - Files$") and rows() == ["a.txt", "b.txt", "c.txt"], "Open the folder: what is in it", rows())
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    files("computer:///")
    check(front("^The whole computer - Files$"), "the address of Computer opens the whole computer", windows())
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    files("network:///")
    check(front("^Connect to a server$"), "the address of Network opens Connect to a server", windows())
    key("Escape")
    time.sleep(0.4)
    front()
    key("ctrl+w")
    check(wait(lambda: len(windows()) == 1), "one window is left", windows())
    front()

    second = files(os.path.join(HOME, "Papers", "b.txt"))
    check(wait(lambda: len(windows()) == 2, 20), "asked again, another window opens", windows())
    check(wait(lambda: second.poll() == 0, 10), "in the program that runs already", second.poll())
    found = windows("^Papers - Files$")
    if found:
        xdo("windowfocus", "--sync", found[-1])
        check(on() == "b.txt", "on the file it was asked for", on())
        key("ctrl+w")
    check(wait(lambda: len(windows()) == 1) and app.poll() is None, "Control+W closes only that window")
    front()
    key("ctrl+w")
    check(wait(lambda: app.poll() == 0, 10), "and the last one ends the program", app.poll())

    # ----- with a USB stick, and a drive that is not open yet -----
    drives = os.path.join(WORK, "drives")
    for name in ("STICK", "BACKUP"):
        os.makedirs(os.path.join(drives, name, "Photos of " + name))
    env["DRIVES"] = drives
    app = files()
    check(wait(lambda: windows("^Your home folder - Files$"), 30), "it opens again")
    front()
    check(wait(lambda: "Drive: STICK. Alt+P goes there." in said()), "it says that a drive is plugged in", said()[-3:])
    key("alt+p")
    wait(lambda: any("STICK" in ln for ln in notes("places")[-1]))
    got = [ln.replace("_", "") for ln in notes("places")[-1]]
    check(got[0].startswith("STICK, drive, ") and got[0].endswith(" free") and got[1] == "BACKUP, drive, not open yet"
          and got[2] == "Safely remove STICK" and "Home folder" in got, "the drives come first, with their room", got)
    letters = [ln[ln.index("_") + 1].lower() for ln in notes("places")[-1] if "_" in ln]
    check(len(letters) == len(set(letters)) == len(got), "each line has its own letter", notes("places")[-1])
    key("Return")
    check(wait(lambda: windows("^STICK - Files$")) and rows() == ["Photos of STICK, folder"], "Enter goes to the drive", rows())
    key("alt+p", "Down", "Return")
    check(wait(lambda: windows("^BACKUP - Files$")) and "Opening BACKUP." in said(), "a drive that was not open is opened",
          said()[-3:])
    key("alt+Left", "alt+p")
    place = [ln.replace("_", "") for ln in notes("places")[-1]].index("Safely remove STICK")
    key(*["Down"] * place, "Return")
    check(wait(lambda: "STICK can be unplugged now." in said()) and notes("unplugged") == ["STICK"]
          and windows("^Your home folder - Files$"), "Safely remove leaves the drive first", (said()[-3:], windows()))
    key("m", "Menu")
    check("Places and dri_ves" in notes("menu")[-1][1], "the Menu key has Places and drives too", notes("menu")[-1])
    key("v")
    time.sleep(0.3)
    key("Escape", "Escape", "ctrl+w")
    check(wait(lambda: app.poll() == 0, 10), "and it ends", app.poll())

    # ----- a cloud account that answers slowly -----
    account = os.path.join(HOME, "Cloud", "onedrive")
    for name in ("Letters/Old", "Music/Album", "Zoo"):
        os.makedirs(os.path.join(account, name))
    for name in ("Letters/b.txt", "Letters/d.txt", "Letters/.hidden.txt", "Music/Album/song.mp3", "Zoo/lion.txt"):
        with open(os.path.join(account, name), "w") as f:
            f.write(name)
    os.symlink(account, os.path.join(desk, "My OneDrive"))
    # Somebody has the Documents in the account. (For each folder that opens, the Go menu is made anew.)
    os.symlink(os.path.join(account, "Letters"), os.path.join(HOME, ".docs"))
    with open(os.path.join(HOME, ".config", "user-dirs.dirs"), "w") as f:
        f.write('XDG_DOCUMENTS_DIR="$HOME/.docs"\n')
    del env["DRIVES"]
    env["SLOW"] = os.path.join(WORK, "slow")

    def slow(seconds):
        with open(env["SLOW"] + ".new", "w") as f:
            f.write(str(seconds))
        os.replace(env["SLOW"] + ".new", env["SLOW"])

    def into(folder, title):
        """Home, Cloud, the account, and a folder in it."""
        key("alt+Home", "c", "Return", "Return")
        wait(lambda: windows("^Onedrive - Files$"))
        key(folder, "Return")
        return wait(lambda: windows(title))
    reading = lambda: said().count("Still reading.")  # noqa: E731

    def calm():
        """It was just said that it takes long, or a folder came after that: a
        moment later the list has the keyboard again, and takes keys."""
        time.sleep(0.2)
        return wait(lambda: notes("keyboard")[-1])

    def go_there(place, window):
        key("ctrl+l")
        front("^Go to a folder$")
        key("ctrl+a")
        xdo("type", "--delay", "10", place)
        key("Return")
        time.sleep(0.3)
        xdo("windowfocus", "--sync", window)

    def away(*names):
        """Another program deletes them in the account, where they are there."""
        for name in names:
            path = os.path.join(account, name)
            if os.path.lexists(path):
                (os.rmdir if os.path.isdir(path) else os.unlink)(path)
    slow(2)
    app = files()
    check(wait(lambda: windows("^Your home folder - Files$"), 30), "it opens, with a slow cloud account there")
    front()
    key("c", "Return", "Return")
    check(wait(lambda: reading() == 1) and windows("^Cloud - Files$"), "a slow account: it says that it is still reading",
          said()[-2:])
    check(wait(lambda: windows("^Onedrive - Files$")) and said()[-1] == "Onedrive, 3 things.", "and then what is in it",
          said()[-2:])
    calm()
    key("l", "Return", "alt+Home")
    check(wait(lambda: windows("^Your home folder - Files$"), 1.4), "Alt+Home goes home while a folder is read", windows())
    count = reading()
    time.sleep(2.5)
    check(windows("^Your home folder - Files$") and reading() == count, "and then that folder is forgotten", said()[-2:])

    # Its menu does not look into the account; the music is looked for later.
    key("c", "Return", "Menu")
    name, lines = notes("menu")[-1]
    key("Escape")
    check(name == "onedrive, folder" and any(ln.replace("_", "") == "Play the music in it" for ln in lines),
          "the menu of the account opens", notes("menu")[-1])
    count = len(notes("menu"))
    key("BackSpace", "Menu")
    check(wait(lambda: len(notes("menu")) > count, 1) and notes("menu")[-1][0] == "Cloud, folder",
          "so does the one of the folder that the accounts are in", notes("menu")[count:])
    wait(lambda: len(notes("menu")) > count, 20)
    key("Escape", "Return")
    wait(lambda: windows("^Cloud - Files$"))
    slow(0.1)
    key("Menu", "l")
    check(wait(lambda: said()[-1].startswith("No program is chosen for music.")), "its music is looked for when asked",
          said()[-2:])
    key("Return", "l", "Menu", "l")
    check(wait(lambda: said()[-1] == "There is no music in it."), "and it says when there is none", said()[-2:])
    key("Home")
    os.makedirs(os.path.join(account, "Letters", *"123456789"))
    for how, want in (("broken", "Couldn't look into it: Input/output error."),
                      (0.7, "It takes too long to look for the music in it.")):
        slow(how)
        key("Menu", "l")
        check(wait(lambda: said()[-1] == want), f"the music, when the service is {how}", said()[-2:])
    time.sleep(1)
    count = len(notes("looked"))
    time.sleep(1.5)
    check(len(notes("looked")) == count, "and then the service has peace: nobody waits for more", notes("looked")[count:])
    shutil.rmtree(os.path.join(account, "Letters", "1"))

    # What was just made has the keyboard, though the list comes later.
    slow(0.5)
    check(into("l", "^Letters - Files$"), "a folder of the account opens", windows())
    key("ctrl+shift+n")
    front("^New folder$")
    xdo("type", "--delay", "30", "Trip")
    key("Return")
    time.sleep(0.3)
    front()
    check(wait(lambda: said()[-1] == "Made Trip. Enter opens it.") and on() == "Trip, folder",
          "a new folder there has the keyboard", (said()[-2:], on()))
    key("Return")
    check(wait(lambda: windows("^Trip - Files$")), "and Enter opens it", windows())
    key("BackSpace")
    wait(lambda: windows("^Letters - Files$"))
    key("b", "F2")
    front("^Rename$")
    key("ctrl+a")
    xdo("type", "--delay", "30", "zebra.txt")
    key("Return")
    time.sleep(0.3)
    front()
    check(wait(lambda: said()[-1] == "Renamed to zebra.txt.") and on() == "zebra.txt", "so has one with a new name",
          (said()[-2:], on()))
    key("Home", "d", "ctrl+c", "ctrl+v")
    check(wait(lambda: said()[-1] == "Copied d (copy).txt to Letters.") and on() == "d (copy).txt", "and a copy",
          (said()[-2:], on()))
    key("Delete")
    check(wait(lambda: said()[-1] == "Moved d (copy).txt to the trash.") and on() == "d.txt", "Delete: on to the next one",
          (said()[-2:], on()))
    open(os.path.join(account, "Letters", "other.txt"), "w").close()
    check(wait(lambda: "other.txt" in rows()), "a file made by another program appears", rows())
    key("F5")
    check(wait(lambda: said()[-1] == "Read again: 5 things."), "F5 counts what it has read", (said()[-1:], rows()))

    # A shortcut has the name that is in it, here too.
    with open(os.path.join(account, "Letters", "News.desktop"), "w") as f:
        f.write("[Desktop Entry]\nType=Link\nName=News\nURL=https://example.com/\n")
    check(wait(lambda: "News, web page" in rows()), "a shortcut to a web page has its own name", rows())
    key("n", "F2")
    front("^Rename$")
    key("ctrl+a")
    xdo("type", "--delay", "30", "Daily")
    key("Return")
    time.sleep(0.3)
    front()
    check(wait(lambda: said()[-1] == "Renamed to Daily.") and "Daily, web page" in rows(), "and a new one", (said()[-2:], rows()))

    # What was done is shown and said at once, so that the next key is for the
    # right file. The service is asked only after that.
    for name in ("x1.txt", "x2.txt", "x3.txt"):
        open(os.path.join(account, "Letters", name), "w").close()
    wait(lambda: "x3.txt" in rows())
    time.sleep(1)
    slow(3)
    key("x", "Delete", "Delete")
    check(wait(lambda: said()[-2:] == ["Moved x1.txt to the trash.", "Moved x2.txt to the trash."], 0.8) and on() == "x3.txt",
          "Delete twice: two files, without waiting for the service", (said()[-2:], on()))
    key("F2")
    front("^Rename$")
    key("ctrl+a")
    xdo("type", "--delay", "30", "a last one.txt")
    key("Return")
    time.sleep(0.3)
    front()
    check(said()[-1] == "Renamed to a last one.txt." and on() == "a last one.txt" == rows()[2],
          "a new name is in its place in the list at once", (said()[-1], on(), rows()))
    time.sleep(3.5)
    check(on() == "a last one.txt", "and the keyboard is still on it when the folder was read again", on())
    key("Delete")
    time.sleep(3.5)

    # The person goes on while the list is read again, which takes its time.
    slow(1.5)
    count = reading()
    open(os.path.join(account, "Letters", "quiet.txt"), "w").close()
    check(wait(lambda: "quiet.txt" in rows()) and reading() == count, "a change that nobody asked about is not announced",
          (said()[-2:], rows()))
    key("z", "F2")
    front("^Rename$")
    key("ctrl+a")
    xdo("type", "--delay", "30", "moved.txt")
    key("Return")
    time.sleep(0.3)
    front()
    key("Home", "o", "t")
    time.sleep(2)
    check(on() == "other.txt", "who went on to another line stays there", (said()[-2:], on(), rows()))
    away("Letters/other.txt")
    key("Delete")
    check(wait(lambda: said()[-1].startswith("Couldn't move other.txt to the trash"), 0.8), "what went wrong is said at once",
          said()[-2:])
    time.sleep(2.5)
    key("m", "space")
    time.sleep(1.1)             # letters typed quickly make one word
    key("d", "space", "ctrl+c")
    slow(3)
    key("ctrl+v")
    check(wait(lambda: said()[-1] == "Copied 2 things to Letters.", 1) and on() == "d (copy).txt",
          "two files that were picked are copied, and the first copy has the keyboard", (said()[-2:], on()))
    check(not any(name.endswith(", picked") for name in rows()), "and nothing is picked any more", rows())
    time.sleep(3.5)
    slow(1.5)
    key("Home", "ctrl+c", "ctrl+v")
    time.sleep(0.3)
    key("q")
    check(wait(lambda: said()[-1] == "Copied Old (copy) to Letters.") and on() == "quiet.txt" and rows()[0] == "Old (copy), folder",
          "a copy that takes a while: who went on stays there as well", (said()[-2:], on(), rows()))
    key("Home", "Delete")
    check(wait(lambda: said()[-1] == "Moved Old (copy), folder to the trash."), "and it can be deleted", said()[-2:])
    away(*(f"Letters/{name}" for name in ("moved (copy).txt", "d (copy).txt", "moved.txt", "quiet.txt", "News.desktop")))
    for name in ("zebra.txt", "other.txt"):
        with open(os.path.join(account, "Letters", name), "w") as f:
            f.write(name)
    time.sleep(3.7)

    # Answers that come in another order than they were asked for.
    slow(1.5)
    key("ctrl+h")
    slow(0.1)
    key("ctrl+h")
    time.sleep(2)
    check(".hidden.txt" not in rows() and said()[-1] == "Hidden files are left out.",
          "an older answer does not replace a newer one", (said()[-2:], rows()))
    slow(2)
    key("F5")
    time.sleep(0.2)
    slow(0.1)
    open(os.path.join(account, "Letters", "quick.txt"), "w").close()
    wait(lambda: "quick.txt" in rows())
    check(wait(lambda: said()[-1] == f"Read again: {len(rows())} things."), "F5 is answered, also when another program "
          "changes something meanwhile", (said()[-2:], rows()))
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    slow(2)
    key("l", "Return")
    time.sleep(0.7)
    away("Letters/quick.txt")
    wait(lambda: windows("^Letters - Files$"))
    check(wait(lambda: "quick.txt" not in rows(), 4), "what changes while a folder is on its way is seen too", rows())
    calm()

    # A folder does not arrive behind an open menu, or a question: what is
    # chosen there is for the line and the folder that the person was on.
    slow(0.1)
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    for name in ("note.txt", "zzz.txt"):
        open(os.path.join(account, name), "w").close()
    wait(lambda: "zzz.txt" in rows())
    time.sleep(0.5)
    slow(3)
    count = reading()
    key("l", "Return")
    wait(lambda: reading() > count)
    calm()
    key("n", "Menu")
    time.sleep(3)
    check(windows("^Onedrive - Files$"), "a folder doesn't come while a menu is open", windows())
    key("t")
    check(wait(lambda: "Moved note.txt to the trash." in said()) and not os.path.exists(os.path.join(account, "note.txt"))
          and os.path.exists(os.path.join(account, "Letters", "d.txt")), "what is chosen there is for the right file", said()[-3:])
    check(wait(lambda: windows("^Letters - Files$")), "and then it comes", windows())
    calm()
    slow(0.1)
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    slow(3)
    count = reading()
    key("l", "Return")
    wait(lambda: reading() > count)
    calm()
    key("ctrl+shift+n")
    front("^New folder$")
    time.sleep(3)
    xdo("type", "--delay", "30", "Where I was")
    key("Return")
    time.sleep(0.3)
    front()
    check(os.path.isdir(os.path.join(account, "Where I was")), "a new folder is made where its name was asked for",
          [where.removeprefix(account) for where, _, _ in os.walk(account)])
    wait(lambda: windows("^Letters - Files$"))
    slow(0.1)
    away("Where I was", "Letters/Where I was", "zzz.txt")

    # Somebody who types quickly: Enter, and at once what is meant for the
    # folder that opens. That waits for it, as in every other folder. When it
    # is said that it takes long, that is forgotten.
    with open(os.path.join(account, "Letters", "zz.txt"), "w") as f:
        f.write("zz")
    time.sleep(1)
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    slow(1)
    key("l", "Return", "End", "Delete")
    check(wait(lambda: said()[-1] == "Moved zz.txt to the trash.") and windows("^Letters - Files$"),
          "Enter, End, Delete, typed at once: the last file in the folder that opens", (said()[-2:], os.listdir(account)))
    slow(0.1)
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))

    # While the window doesn't have the keyboard, GTK's list does nothing with Enter and the arrow keys. But what
    # comes after them was done, and to the wrong file. So it is right after a menu was closed,
    for name in ("za.txt", "zb.txt", "zc.txt", "zz.txt"):
        with open(os.path.join(account, "Letters", name), "w") as f:
            f.write(name)
    key("l", "Return")
    wait(lambda: windows("^Letters - Files$") and "zc.txt" in rows())
    key("z", "Menu")
    time.sleep(0.3)
    count = len(said())
    xdo("key", "--delay", "0", "t", "Down", "Delete")
    check(wait(lambda: said()[count:] == ["Moved za.txt to the trash.", "Moved zc.txt to the trash."]),
          "To the trash from the menu, Down, Delete, typed at once: the next but one", said()[count:])
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))

    # and when somebody has typed for a slow folder and then goes to another window.
    here = windows()
    key("ctrl+n")
    wait(lambda: len(windows("^Onedrive - Files$")) == 2)
    xdo("windowfocus", "--sync", here[0])
    slow(1)
    key("l", "Return", "End", "Delete")
    xdo("windowfocus", "--sync", *(w for w in windows() if w not in here))
    check(wait(lambda: said()[-1].startswith("Moved ")) and said()[-1] == "Moved zz.txt to the trash.",
          "and then another window: also the last file", (said()[-2:], os.listdir(os.path.join(account, "Letters"))))
    slow(0.1)
    key("ctrl+w")
    wait(lambda: windows() == here)
    front()
    away("Letters/zb.txt")
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    slow(0.6)
    count = len(notes("keyboard"))
    key("l", "Return", "Home", "Return")
    check(wait(lambda: windows("^Old - Files$")), "Enter, Home, Enter: the first folder in it", windows())
    check(wait(lambda: notes("keyboard")[count:] == [False, True] * 2), "meanwhile the old list is without the keyboard, "
          "or the screen reader would look in it for a letter that is typed", notes("keyboard")[count:])
    key("alt+Up", "alt+Up")
    check(wait(lambda: windows("^Onedrive - Files$")), "Alt+Up twice: out of two folders", windows())
    key("l", "Return", "Home", "alt+Return")
    check(wait(lambda: notes("properties") == ["Old, folder"]), "Alt+Enter: the properties of the first thing in it",
          notes("properties"))
    front("^Properties$")
    key("Escape")
    time.sleep(0.3)
    front()
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    key("z", "Return", "F5")
    check(wait(lambda: said()[-1] == "Read again: 1 thing.") and windows("^Zoo - Files$"), "F5: it reads that one again",
          (windows(), said()[-3:]))
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    count = len(notes("menu"))
    key("l", "Return", "alt+m")
    check(wait(lambda: [m[0] for m in notes("menu")[count:]] == ["Old, folder"]), "Alt+M: the menu of the first thing in it",
          notes("menu")[count:])
    key("Escape", "BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    for keys in (("alt+e", "t"), ("Alt_L", "e", "t")):
        key("l", "Return", *keys)
        check(wait(lambda: said()[-1] == "Old, folder cut. It moves when you paste it."), f"{keys}: cuts the first thing in it",
              (windows(), said()[-2:]))
        key("BackSpace")
        wait(lambda: windows("^Onedrive - Files$"))
    for keys in (("F2", "Escape"), ("Menu", "Escape"), ("Control_L", "ctrl+l", "Escape")):
        before = len(said())
        key("l", "Return", "Home", *keys, "BackSpace")
        check(wait(lambda: [w.split(",")[0] for w in said()[before:]] == ["Letters", "Onedrive"], 4),
              f"{keys} and Backspace: each one in its turn", (windows(), said()[before:]))
        if not windows("^Onedrive - Files$"):
            key("Escape", "BackSpace")
            wait(lambda: windows("^Onedrive - Files$"))
    slow(1)
    key("l", "Return", "d")
    time.sleep(1.1)
    key("o")
    check(on() == "other.txt", "a letter that waited, and another more than a second later: two words", (on(), rows()))
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    slow(3)
    count, before = reading(), sorted(os.walk(account))
    known = len(notes("keyboard"))
    key("l", "Return", "Delete")
    wait(lambda: reading() > count)
    calm()
    check(windows("^Onedrive - Files$") and notes("keyboard")[known:] == [False, True],
          "and when it takes long, it has it again", notes("keyboard")[known:])
    wait(lambda: windows("^Letters - Files$"))
    time.sleep(0.5)
    check(reading() > count and sorted(os.walk(account)) == before, "Enter, Delete, when it takes long: nothing is deleted",
          said()[-3:])
    slow(0.1)
    into("l", "^Letters - Files$")
    key("alt+Left")
    wait(lambda: windows("^Onedrive - Files$"))
    slow(2.5)
    key("F5")
    time.sleep(0.2)
    slow(0.8)
    key("z", "Return")
    check(wait(lambda: windows("^Zoo - Files$")), "another folder, while this one is read again", windows())
    time.sleep(2)
    check(rows() == ["lion.txt"], "and it keeps its own files", rows())
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    slow(1.5)
    key("l", "Return")
    slow(0.1)
    key("ctrl+h")
    check(wait(lambda: windows("^Letters - Files$")) and wait(lambda: ".hidden.txt" in rows()),
          "hidden files, switched on while a folder is on its way, are shown there", rows())
    key("ctrl+h")
    wait(lambda: ".hidden.txt" not in rows())
    key("ctrl+comma")
    front("^Preferences$")
    for letter, want, top in (("f", "Folders and files are mixed.", False), ("f", "Folders come before files.", True)):
        key("alt+" + letter)
        check(wait(lambda: said()[-1] == want, 3) and (rows()[0] == "Old, folder") == top and windows("^Preferences$"),
              f"in Preferences it is said and shown at once: {want}", (said()[-2:], rows()))
    key("Escape")
    time.sleep(0.3)
    front()
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    before = len(said())
    slow(1.5)
    key("ctrl+h")
    slow(0.1)
    key("z", "Return")
    wait(lambda: windows("^Zoo - Files$"))
    check(wait(lambda: "Hidden files are shown." in said()[before:]), "that they are shown is said, also to who went on meanwhile",
          said()[before:])
    key("ctrl+h")

    # Tabs: one that takes long is passed by, and a new one can be closed.
    key("alt+Left", "ctrl+t", "l", "Return", "ctrl+Tab")
    wait(lambda: said()[-1] == "Tab 1 of 2, onedrive.")
    key("z", "ctrl+shift+Return")
    wait(lambda: said()[-1] == "Tab 2 of 3, Zoo.")
    key("ctrl+shift+Tab")
    wait(lambda: said()[-1] == "Tab 1 of 3, onedrive.")
    slow(0.6)
    key("ctrl+Tab", "ctrl+Tab")
    check(wait(lambda: said()[-1] == "Tab 3 of 3, Letters."), "Control+Tab twice, typed at once: two tabs on", said()[-3:])
    slow(0.1)
    key("ctrl+Tab")
    wait(lambda: said()[-1] == "Tab 1 of 3, onedrive.")
    slow(3)
    count = reading()
    key("ctrl+Tab")
    wait(lambda: reading() > count)
    calm()
    slow(0.1)
    key("ctrl+Tab")
    check(wait(lambda: said()[-1] == "Tab 3 of 3, Letters.", 1.5), "and one tab further while the next one is read", said()[-3:])
    slow(0.6)
    key("ctrl+t", "ctrl+w")
    check(wait(lambda: said()[-1] == "Tab closed. Tab 3 of 3, Letters."), "Control+T, Control+W, typed at once: that tab is closed",
          (windows(), said()[-3:]))
    key("ctrl+t", "alt+Home")
    check(wait(lambda: said()[-1].startswith("Your home folder, ")), "Control+T, Alt+Home, typed at once: home", said()[-3:])
    key("ctrl+shift+Tab")
    check(wait(lambda: said()[-1] == "Tab 3 of 4, Letters."), "and that in the new tab", said()[-3:])
    key("ctrl+Tab")
    wait(lambda: said()[-1].startswith("Tab 4 of 4, "))
    key("ctrl+w")
    wait(lambda: said()[-1] == "Tab closed. Tab 3 of 3, Letters.")
    for again in ("ctrl+Tab", "ctrl+w"):
        slow(0.1)
        key("ctrl+Tab")
        wait(lambda: said()[-1].startswith("Tab 1 of 3, "))
        slow(3)
        count = reading()
        key("ctrl+w")
        wait(lambda: reading() > count)
        calm()
        slow(0.1)
        key(again)
        check(wait(lambda: said()[-1] == "Tab closed. Tab 2 of 2, Letters.", 1.5),
              f"Control+W next to a tab that takes long, and then {again}: it is closed, and the one after that comes", said()[-3:])
        if again == "ctrl+Tab":
            key("ctrl+t")
            wait(lambda: said()[-1] == "Tab 3 of 3, Letters.")
    key("ctrl+w")
    wait(lambda: said()[-1] == "Tab closed. Letters.")

    # One goes on in the old list until the other tab is there. And the other one is passed by.
    slow(0.1)
    key("ctrl+t")
    wait(lambda: said()[-1] == "Tab 2 of 2, Letters.")
    slow(3)
    count = reading()
    key("ctrl+Tab")
    wait(lambda: reading() > count)
    calm()
    key("End")
    wait(lambda: said()[-1] == "Tab 1 of 2, Letters.")
    calm()
    count = reading()
    key("ctrl+Tab")
    wait(lambda: reading() > count)
    calm()
    key("ctrl+Tab")
    check(wait(lambda: said()[-1] == "Tab 1 of 2, Letters.", 1), "Control+Tab again, and the next tab is the one in front: at once",
          said()[-3:])
    key("ctrl+Tab")
    xdo("mousemove", "--window", windows()[0], str([b for b in notes("bar") if b][-1]["_View"]), "10", "click", "1")
    key("Down", "p")
    wait(lambda: said()[-1] == "Tab 1 of 2, Letters.", 1)
    time.sleep(0.3)
    check(said()[-1] == "Tab 1 of 2, Letters." and notes("keyboard")[-1], "also with the mouse, before it is said that it takes long: "
          "the list has the keyboard", (said()[-3:], notes("keyboard")[-3:]))
    slow(0.1)
    key("ctrl+Tab")
    wait(lambda: said()[-1] == "Tab 2 of 2, Letters.")
    check(on() == rows()[-1], "a tab has the keyboard on the line where it was last, not where it was when the other one was asked for", on())
    key("ctrl+w")
    wait(lambda: said()[-1] == "Tab closed. Letters.")

    # What the service says nothing about isn't asked about again when something is done beside it.
    os.mkdir(os.path.join(account, "Letters", "Unsure 1"))
    os.mkdir(os.path.join(account, "Letters", "Unsure 2"))
    check(wait(lambda: "Unsure 1, can't be read now" in rows() and "Unsure 2, can't be read now" in rows()),
          "what the service can't say anything about", rows())
    slow(3)
    key("ctrl+shift+n")
    front("^New folder$")
    xdo("type", "--delay", "30", "Made here")
    key("Return")
    check(wait(lambda: said()[-1] == "Made Made here. Enter opens it.", 1.5), "and a new folder beside it, when the service is slow",
          (said()[-3:], rows()))
    time.sleep(0.3)
    front()
    slow(0.1)
    key("End", "u", "F2")
    front("^Rename$")
    xdo("type", "--delay", "30", "Unsure 3")
    listed = len(notes("rows"))
    key("Return")
    wait(lambda: said()[-1] == "Renamed to Unsure 3.")
    check("Unsure 3, folder" in notes("rows")[listed], "a new name for it: what it is, is asked about before that", notes("rows")[listed:])
    time.sleep(0.3)
    front()
    away("Letters/Made here", "Letters/Unsure 1", "Letters/Unsure 2", "Letters/Unsure 3")

    # A shortcut that was read before its account was there. What it is, nobody knows yet.
    os.symlink(os.path.join(account, "Zoo"), os.path.join(desk, "Later"))
    os.symlink(os.path.join(account, "Zoo", "lion.txt"), os.path.join(desk, "read later.txt"))
    os.rename(account, account + " away")
    key("alt+Home", "d", "Return")
    check(wait(lambda: "Later, shortcut to something that is gone" in rows()), "a shortcut to an account that isn't there", rows())
    os.rename(account + " away", account)
    slow(3)
    count = len(notes("menu"))
    key("l", "Menu")
    check(wait(lambda: len(notes("menu")) > count, 1.2), "its menu is there at once, also when the service doesn't answer",
          notes("menu")[count:])
    key("Escape", "ctrl+Return")
    check(wait(lambda: windows("^Later - Files$")), "in a window of its own: what is on the line, not the folder that it is in", windows())
    front("^Later - Files$")
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    front("^Desktop - Files$")
    key("Menu", "i")
    check(wait(lambda: opened()[-1:] == [f"mate-terminal --working-directory={desk}/Later"]), "and so is a terminal there", opened()[-1:])
    front("^Desktop - Files$")
    slow(1)
    key("Return")
    check(wait(lambda: windows("^Later - Files$")) and len(windows()) == 1 and rows() == ["lion.txt"],
          "goes there as soon as it is", (windows(), said()[-2:]))
    key("alt+Left")
    wait(lambda: windows("^Desktop - Files$"))

    def away_and_back():
        """The shortcuts are read while the account is away, and then it is there again."""
        calm()
        os.rename(account, account + " away")
        key("F5")
        wait(lambda: rows()[-1] == "read later.txt, shortcut to something that is gone")
        os.rename(account + " away", account)
    for each in (False, True):
        sd.save_setting("each_window", each)
        away_and_back()
        with open(OPENED, "w"):
            pass
        count = len(said())
        key("r", "Return")
        check(wait(lambda: opened() == [f"reader {desk}/read later.txt"]) and said()[count:] == [] and len(windows()) == 1,
              f"one to a file there opens that file (a window for each folder: {each})", (opened(), said()[count:], windows()))
    away_and_back()
    key("l", "Return")
    check(wait(lambda: windows("^Later - Files$")) and windows("^Desktop - Files$"), "and the folder has a window of its own then",
          windows())
    front("^Later - Files$")
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    front("^Desktop - Files$")
    sd.save_setting("each_window", False)
    slow(0.1)
    for name in ("Later", "read later.txt"):
        os.remove(os.path.join(desk, name))

    # By way of a shortcut, in a window of its own, and from the start.
    slow(2)
    key("alt+Home", "d", "Return", "m", "Return")
    check(wait(lambda: windows("^My OneDrive - Files$")), "a shortcut on the Desktop goes to the account", windows())
    files(account)
    check(wait(lambda: windows("^Onedrive - Files$"), 20) and wait(lambda: said()[-1] == "Onedrive, 3 things."),
          "a window that was there before its files says when they come", said()[-2:])
    front("^Onedrive - Files$")
    calm()
    key("Down")
    check(on() == "Music, folder" and [f for f in notes("focused") if not f[1]] == [],
          "its first line has the keyboard, also for the screen reader, and Down goes to the next",
          (on(), notes("focused")[-3:]))
    key("Menu", "i")
    check(wait(lambda: opened()[-1:] == [f"mate-terminal --working-directory={account}/Music"]), "Terminal here is in that folder",
          opened()[-2:])
    key("ctrl+w")
    files(os.path.join(account, "Zoo"))
    check(wait(lambda: windows("^Zoo - Files$"), 20) and wait(lambda: said()[-1] == "Zoo, 1 thing."),
          "a folder in the account, asked for by another program", (windows(), said()[-2:]))
    front("^Zoo - Files$")
    key("ctrl+w")
    files(os.path.join(account, "Letters", "other.txt"))
    check(wait(lambda: windows("^Letters - Files$"), 20) and wait(lambda: said()[-1].startswith("Letters, ")),
          "and a file there", (windows(), said()[-2:]))
    front("^Letters - Files$")
    check(on() == "other.txt", "has the keyboard", on())
    key("Return")
    check(wait(lambda: opened()[-1:] == [f"reader {account}/Letters/other.txt"]), "and Enter opens it in its program",
          (opened()[-2:], said()[-2:]))
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    files(os.path.join(account, "Letters", "just gone.txt"))
    wait(lambda: len(windows()) == 2, 20)
    check(wait(lambda: windows("^Letters - Files$")) and wait(lambda: said()[-1].startswith("Letters, ")),
          "a file that is gone: the folder that it was in", (windows(), said()[-3:]))
    front("^Letters - Files$")
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    front()
    key("F1")
    wait(lambda: windows("^Keyboard help$"))
    files(os.path.join(account, "Zoo"))
    wait(lambda: windows("^Zoo - Files$"), 20)
    check(wait(lambda: said()[-1] == "Zoo, 1 thing."), "a window that another program asks for, while help is open in the first one",
          (said()[-3:], rows()))
    front("^Keyboard help$")
    key("Escape")
    time.sleep(0.3)
    front("^Zoo - Files$")
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)

    # Such a window is in its folder from the start, not in the home folder
    # until the answer comes.
    slow(3)
    before, listed = len(said()), len(notes("rows"))
    files(account)
    check(wait(lambda: windows("^Onedrive - Files$"), 20) and "Onedrive, 3 things." not in said()[before:],
          "a window of its own has the name of its folder while that is read", (windows(), said()[before:]))
    front("^Onedrive - Files$")
    key("F5")
    time.sleep(0.5)
    check(not any(w.startswith("Read again") for w in said()[before:]), "F5 counts nothing that isn't there yet", said()[before:])
    key("ctrl+shift+n")
    front("^New folder$")
    xdo("type", "--delay", "30", "Early")
    key("Return")
    time.sleep(0.3)
    front("^Onedrive - Files$")
    check(wait(lambda: os.path.isdir(os.path.join(account, "Early"))) and not os.path.exists(os.path.join(HOME, "Early")),
          "a folder made meanwhile is made there, not in the home folder", (os.listdir(account), os.listdir(HOME)))
    check(wait(lambda: said()[-1] == "Onedrive, 4 things.") and "Made Early." in said()[before:], "and it is in the list that comes",
          said()[before:])
    check(not any("Papers, folder" in got for got in notes("rows")[listed:]), "which never was the one of the home folder",
          notes("rows")[listed:])
    calm()
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    before = len(said())
    slow(5)
    files(account)
    wait(lambda: windows("^Onedrive - Files$"), 20)
    front("^Onedrive - Files$")
    key("ctrl+h")
    check(said()[-1] == "Hidden files are shown.", "what is switched on meanwhile is said at once", said()[before:])
    for place in ("~/Nowhere", "~/Cloud/onedrive/Nope"):
        key("ctrl+l")
        front("^Go to a folder$")
        key("ctrl+a")
        xdo("type", "--delay", "10", place)
        key("Return")
        time.sleep(0.3)
        front("^Onedrive - Files$")
    check(wait(lambda: any(w.startswith("Onedrive, ") for w in said()[before:]), 12) and windows("^Onedrive - Files$") and
          "Couldn't open Nowhere: No such file or directory." in said()[before:],
          "something else that isn't there does not keep its folder away", (windows(), said()[before:]))
    check(wait(lambda: "Couldn't open Nope: No such file or directory." in said()[before:]) and windows("^Onedrive - Files$"),
          "nor does it take its place", (windows(), said()[before:]))
    calm()
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    slow(3)
    main = windows()
    before = len(said())
    files(os.path.join(account, "Letters", "other.txt"))
    new = wait(lambda: [w for w in windows() if w not in main], 20)[0]
    xdo("windowfocus", "--sync", new)
    go_there("~/Nowhere", new)
    check(wait(lambda: any(w.startswith("Letters, ") for w in said()[before:]), 9) and on() == "other.txt"
          and "Couldn't open Nowhere: No such file or directory." in said()[before:],
          "a file that was asked for is shown in its folder then, too", (windows("^Letters - Files$"), on(), said()[before:]))
    calm()
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    files(os.path.join(account, "Letters", "other.txt"))
    new = wait(lambda: [w for w in windows() if w not in main], 20)[0]
    xdo("windowfocus", "--sync", new)
    key("alt+Home")
    wait(lambda: said()[-1].startswith("Your home folder, "))
    key("alt+Left")
    check(wait(lambda: said()[-1] == "There is nothing to go back to."), "and if its folder never came, Alt+Left doesn't try to go there",
          said()[-3:])
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)

    # A window for a server that it can't connect to (here there is none), and then into the account.
    before = len(said())
    files("sftp://nowhere.example/")
    new = wait(lambda: [w for w in windows("^Files$") if w not in main], 20)[0]
    wait(lambda: any(w.startswith("Couldn't connect") for w in said()[before:]))
    xdo("windowfocus", "--sync", new)
    key("F5")
    wait(lambda: said()[-1].startswith("Read again"))
    count = reading()
    go_there("~/Cloud/onedrive/Zoo", new)
    wait(lambda: reading() > count)
    check(not windows("^Zoo - Files$") and "zebra.txt" in rows(), "a server window without its server, and then the account: as long "
          "as the other files are listed, it isn't called by its name", (windows("^Zoo - Files$"), rows()))
    check(wait(lambda: windows("^Zoo - Files$")) and rows() == ["lion.txt"], "and then it is there", (windows(), rows()))
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)

    # What is typed at once in it waits for its files, or for those of another
    # folder that is asked for there, whichever of the two comes first.
    slow(1)
    files(account)
    wait(lambda: windows("^Onedrive - Files$"), 20)
    front("^Onedrive - Files$")
    key("z", "Return")
    check(wait(lambda: windows("^Zoo - Files$")), "a letter and Enter, typed at once in a new window", (windows(), said()[-3:]))
    slow(0.1)
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    slow(0.6)
    before = sorted(os.walk(account))
    key("l", "Return", "Home", "ctrl+w", "Delete")
    wait(lambda: len(windows()) == 1)
    time.sleep(0.3)
    check(sorted(os.walk(account)) == before, "Control+W, Delete, typed at once: nothing is deleted in the closed window", said()[-2:])
    front()
    files(account)
    wait(lambda: windows("^Onedrive - Files$"), 20)
    front("^Onedrive - Files$")
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    front()
    slow(0.1)
    into("l", "^Letters - Files$")
    key("d", "ctrl+c")
    slow(2)
    files(account)
    wait(lambda: windows("^Onedrive - Files$"), 20)
    front("^Onedrive - Files$")
    with open(env["SLOW"] + ".copy", "w") as f:
        f.write("4")
    count = len(said())
    key("ctrl+v")
    wait(lambda: any(w.startswith("Onedrive, ") for w in said()[count:]))
    calm()
    key("z")
    check(wait(lambda: said()[-1] == "Copied d.txt to onedrive.") and on() == "Zoo, folder",
          "a copy into it that ends later: who went on to another line stays there", (said()[count:], on()))
    os.remove(env["SLOW"] + ".copy")
    away("d.txt")
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    front()
    main = windows()
    for first in (1, 3):
        slow(first)
        key("ctrl+n")
        wait(lambda: len(windows()) == 2)
        xdo("windowfocus", "--sync", *[w for w in windows() if w not in main])
        slow(1)
        key("alt+Up", "z", "Return")
        check(wait(lambda: windows("^Zoo - Files$")), f"out of it, a letter and Enter, when its own files take {first} s",
              (windows(), said()[-3:]))
        key("ctrl+w")
        wait(lambda: len(windows()) == 1)
        front()
    slow(3)
    before = sorted(os.walk(account))
    files(os.path.join(account, "Zoo"))
    wait(lambda: windows("^Zoo - Files$"), 20)
    front("^Zoo - Files$")
    key("alt+Up", "ctrl+v")
    check(wait(lambda: windows("^Onedrive - Files$")) and sorted(os.walk(account)) == before,
          "out of it, and Control+V, when both take long: nothing is pasted into the one that was left",
          (said()[-3:], sorted(os.walk(account))))
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    front()
    files(account)
    wait(lambda: windows("^Onedrive - Files$"), 20)
    front("^Onedrive - Files$")
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    before = len(said())
    time.sleep(3.5)
    check(said()[before:] == [], "a window closed while it reads says nothing any more", said()[before:])
    slow(0.1)
    files(account)
    wait(lambda: windows("^Onedrive - Files$"), 20)
    front("^Onedrive - Files$")
    slow(3)
    key("F5")
    time.sleep(0.2)
    slow(0.1)
    key("F5")
    wait(lambda: said()[-1].startswith("Read again"))
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)
    before = len(said())
    time.sleep(3)
    check(said()[before:] == [], "nor does one that was read again", said()[before:])

    slow(3)
    files(account)
    wait(lambda: windows("^Onedrive - Files$"), 20)
    front("^Onedrive - Files$")
    slow(0.1)
    key("ctrl+f")
    front("^Find files$")
    xdo("type", "--delay", "30", "lion")
    key("Return")
    time.sleep(0.3)
    check(wait(lambda: front("^Found lion - Files$", 0.2), 3), "a search in a window whose folder is still on its way", windows())
    time.sleep(3)
    check(windows("^Found lion - Files$") and rows() == ["lion.txt, in Zoo"], "what it found stays", (windows(), rows()))
    key("BackSpace")
    check(wait(lambda: windows("^Onedrive - Files$")) and "Zoo, folder" in rows(), "and Backspace goes to the folder", rows())
    key("ctrl+w")
    wait(lambda: len(windows()) == 1)

    # All at once the keys are for another list: for the old one again, when it
    # is said that it takes long, and for the new one, when that comes at last.
    # What follows at once was typed before this could be heard, so it isn't
    # done; where the keyboard is now is said again.
    front()
    slow(0.1)
    key("alt+Home", "c", "Return", "Return")
    wait(lambda: windows("^Onedrive - Files$"))
    slow(3)
    before = sorted(os.walk(account))
    key("l", "Return", *["Down"] * 9, "Delete")
    calm()
    check(sorted(os.walk(account)) == before and windows("^Onedrive - Files$") and on() == "Letters, folder",
          "Enter, and Down and Delete typed on until it is said that it takes long: nothing is done in the old list", said()[-3:])
    wait(lambda: windows("^Letters - Files$"))
    calm()
    slow(0.1)
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    slow(3)
    count = reading()
    key("l", "Return")
    wait(lambda: reading() > count)
    calm()
    key("Down")
    check(on() == "Music, folder", "a moment later the old list can be used", on())
    key(*["Up", "Down"] * 5, "Delete")
    check(windows("^Letters - Files$") and sorted(os.walk(account)) == before,
          "and Delete, typed on until the folder comes, deletes nothing there", said()[-3:])
    calm()
    check(said()[-2:] == ["Letters, 5 things."] * 2 != said()[-3:-1], "but the folder is said again, once the keys are quiet",
          said()[-5:])
    key("Down")
    check(on() == rows()[1], "a moment later the new one can be used", on())
    slow(0.1)
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))
    os.mkdir(os.path.join(account, "Soon gone"))
    wait(lambda: "Soon gone, folder" in rows())
    key("s", "ctrl+shift+Return")
    wait(lambda: said()[-1] == "Tab 2 of 2, Soon gone.")
    key("ctrl+Tab")
    wait(lambda: said()[-1] == "Tab 1 of 2, onedrive.")
    away("Soon gone")
    slow(0.6)
    before = sorted(os.listdir(HOME))
    key("ctrl+Tab", *["Down"] * 6, "Delete")
    calm()
    check("Tab 2 of 2, your home folder." in said()[-9:] and sorted(os.listdir(HOME)) == before and on() == rows()[0],
          "nor when it is a tab whose folder is gone, and that is at home instead", (said()[-9:], on(), sorted(os.listdir(HOME))))
    key("ctrl+w")
    wait(lambda: said()[-1] == "Tab closed. Onedrive.")
    # The same in a new window, where nothing was listed before. It can also be the home folder that comes.
    slow(3)
    os.mkdir(os.path.join(account, "Locked"), 0)
    wait(lambda: "Locked, folder" in rows())
    main, before = windows(), sorted(os.walk(account))
    for folder, comes in ((account, "Onedrive, "), (os.path.join(account, "Locked"), "Couldn't open Locked: Permission denied.")):
        count = len(said())
        files(folder)
        new = wait(lambda: [w for w in windows() if w not in main], 20)[0]
        xdo("windowfocus", "--sync", new)
        while not any(w.startswith(comes) for w in said()[count:]) and len(said()) < count + 9:
            key("Down")
        key("Return" if folder != account else "Delete")
        calm()
        check("Still reading." in said()[count:] and said()[-3] != said()[-2] == said()[-1] and on() == rows()[0]
              and sorted(os.walk(account)) == before, f"nor in a new window, typed on until this comes: {comes}",
              (said()[count:], on(), windows()))
        key("Down")
        check(on() == rows()[1], "a moment later it can be used", on())
        key("ctrl+w")
        wait(lambda: len(windows()) == 1)
        front()
    os.rmdir(os.path.join(account, "Locked"))

    # A folder that is renamed while it is on its way, in the old list, doesn't come under its old name.
    slow(3)
    count = reading()
    key("z", "Return")
    wait(lambda: reading() > count)
    calm()
    key("F2")
    front("^Rename$")
    xdo("type", "--delay", "30", "Zoo 2")
    key("Return")
    check(wait(lambda: said()[-1] == "Couldn't open Zoo: No such file or directory.") and windows("^Onedrive - Files$")
          and on() == "Zoo 2, folder", "a folder that is renamed while it is on its way", (said()[-3:], on(), windows()))
    slow(0.1)
    os.rename(os.path.join(account, "Zoo 2"), os.path.join(account, "Zoo"))
    wait(lambda: "Zoo, folder" in rows())
    slow(2)
    with open(env["SLOW"] + ".copy", "w") as f:
        f.write("0.6")
    key("z", "ctrl+x", "ctrl+v", "Return")
    check(wait(lambda: windows("^Zoo - Files$")) and "Moved Zoo to onedrive." in said()[-4:],
          "one that is moved to where it is already comes", said()[-4:])
    os.remove(env["SLOW"] + ".copy")
    calm()
    slow(0.1)
    key("BackSpace")
    wait(lambda: windows("^Onedrive - Files$"))

    # Another program has the files on the clipboard, and hands them over when
    # the folder that was asked for has come.
    ready = os.path.join(WORK, "ready")
    started.append(subprocess.Popen([sys.executable, "-c", HOLDER, os.path.join(HOME, "Papers", "a.txt"), ready], env=env,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=log))
    time.sleep(1.5)
    slow(3)
    count = reading()
    key("l", "Return")
    wait(lambda: reading() > count)
    calm()
    key("ctrl+v")
    wait(lambda: windows("^Letters - Files$"))
    open(ready, "w").close()
    check(wait(lambda: said()[-1].startswith("Copied a.txt to ")) and os.path.exists(os.path.join(account, "a.txt")),
          "Control+V in the old list, and the files are handed over later: pasted where it was typed",
          (said()[-3:], sorted(os.walk(account))))
    away("a.txt", "Letters/a.txt")
    stop(started.pop())

    # A server: the old list is used while it is connected to, and until its folder is there.
    box = os.path.join(RUN, "gvfs", "box")
    os.makedirs(os.path.join(box, "Far"))
    main = windows()[0]
    go_there("sftp://box/", main)
    wait(lambda: notes("connected"))
    key("F2")
    check(wait(lambda: windows("^Rename$"), 0.8), "F2 while a server's first folder is read: in the old list, at once", windows())
    key("Escape")
    time.sleep(0.3)
    front()
    check(wait(lambda: windows("^Box - Files$")) and rows() == ["Far, folder"], "and then the server's folder comes",
          (windows(), rows()))
    calm()
    slow(0.6)
    files("sftp://box/")
    wait(lambda: len(windows()) == 2, 20)
    new = [w for w in windows() if w != main][0]
    xdo("windowfocus", "--sync", new)
    wait(lambda: len(notes("connected")) == 2)
    key("f", "F2")
    wait(lambda: said()[-1].startswith("Box, "))
    calm()
    check(not windows("^Rename$") and on() == "Far, folder", "in a window of its own, what is typed while the server connects "
          "doesn't wait for its files", (windows("."), said()[-3:]))
    key("Escape", "ctrl+w")
    wait(lambda: len(windows()) == 1)
    front()

    # Nothing tells of changes there. What was done while the folder was read
    # again is in the list all the same.
    slow(4)
    count = reading()
    key("ctrl+t")
    wait(lambda: reading() > count)
    calm()
    key("ctrl+shift+n")
    front("^New folder$")
    xdo("type", "--delay", "30", "Made here")
    key("Return")
    time.sleep(0.3)
    front()
    check("Made Made here. Enter opens it." in said() and not said()[-1].startswith("Tab "), "a folder made on a server, while a "
          "new tab is on its way", said()[-3:])
    slow(0.1)
    check(wait(lambda: said()[-1] == "Tab 2 of 2, box.") and wait(lambda: rows() == ["Far, folder", "Made here, folder"]),
          "is in the list of that tab", (said()[-3:], rows()))
    calm()
    key("ctrl+w")
    wait(lambda: said()[-1].startswith("Tab closed."))

    # A long wait is not silent, and something else can be done meanwhile.
    front()
    slow(0.1)
    key("alt+Home", "c", "Return", "Return")
    wait(lambda: windows("^Onedrive - Files$"))
    slow(30)
    count = reading()
    key("l", "Return")
    slow(0.1)
    key("F5")
    check(wait(lambda: reading() == count + 2, 11), "after a while it says again that it is still reading", said()[-3:])
    slow(0.1)
    check(into("l", "^Letters - Files$"), "the same account, as soon as it answers", windows())

    # A drive comes: whether this folder is still there takes its time as well.
    slow(3)
    app.send_signal(signal.SIGUSR1)
    time.sleep(3.5)
    check(windows("^Letters - Files$"), "a drive that comes changes nothing in the account", windows())
    slow("broken")
    app.send_signal(signal.SIGUSR1)
    time.sleep(1)
    check(windows("^Letters - Files$"), "nor when the service can't be reached just then", windows())
    slow(0.1)

    # A service that stops answering: the window waits for what is done there, but not for minutes. And
    # if it answers after all, the list shows what was done.
    def no_answer(yes=True):
        open(env["SLOW"] + ".stall", "w").close() if yes else os.unlink(env["SLOW"] + ".stall")
    for name in ("Notes/bee.txt", "Notes/cow.txt", "Notes/one.txt", "Notes/two.txt",
                 "Programs/first.desktop", "Programs/second.desktop"):
        os.makedirs(os.path.dirname(os.path.join(account, name)), exist_ok=True)
        with open(os.path.join(account, name), "w") as f:
            f.write(f"[Desktop Entry]\nType=Link\nName=The {name[9:-8]} page\nURL=https://example.com/\n")
    front()
    into("n", "^Notes - Files$")
    time.sleep(1)
    waits = [len(notes("stuck"))]
    no_answer()
    late = "the service takes too long to answer."
    for letter, press, title, name, words in (
            ("o", "Delete", None, None, f"Couldn't move one.txt to the trash: {late} It may still be done later."),
            ("o", "F2", "^Rename$", "other.txt", "Couldn't rename it: the service is still busy with one.txt."),
            ("t", "F2", "^Rename$", "late.txt", f"Couldn't rename it: {late} It may still be done later."),
            ("c", "F2", "^Rename$", "late.txt", "Couldn't rename it: the service is still busy with late.txt."),
            ("o", "ctrl+shift+n", "^New folder$", "Made late", f"Couldn't make Made late: {late} It may still be done later."),
            ("c", "alt+Return", None, None, f"Couldn't read cow.txt: {late}")):
        key("Home", letter, press)
        if title:
            front(title)
            key("ctrl+a")
            xdo("type", "--delay", "10", name)
            key("Return")
            time.sleep(0.3)
            front("^Notes - Files$")
        check(wait(lambda: said()[-1] == words, 8), f"{press} in an account that doesn't answer: that is said", said()[-3:])
    check(on() == "cow.txt", "and then the keys work again", on())
    key("Home", "space", "Down", "space", "Delete")
    words = f"Couldn't move 2 things to the trash: {late} bee.txt may still be moved later."
    check(wait(lambda: said()[-1] == words, 8), "with several files, it waits only for the first one", said()[-3:])
    check(opened().count("spd-say -P important -- Waiting for the service.") == 5, "that it waits is said before", opened()[-6:])
    no_answer(False)
    check(wait(lambda: rows() == ["Made late, folder", "cow.txt, picked", "late.txt"]),
          "what the service does later is in the list then, and the other files are untouched", rows())
    done = {"Moved one.txt to the trash.", "Renamed to late.txt.", "Made Made late.", "Moved bee.txt to the trash."}
    check(wait(lambda: done <= {*said()}), "and it is said", said()[-5:])
    no_answer()
    key("Home", "c", "F2")
    front("^Rename$")
    key("ctrl+a")
    xdo("type", "--delay", "10", "zebra.txt")
    key("Return")
    time.sleep(0.3)
    front("^Notes - Files$")
    wait(lambda: said()[-1].startswith("Couldn't rename it"), 8)
    no_answer(False)
    check(wait(lambda: said()[-1] == "Renamed to zebra.txt.") and on() == "zebra.txt",
          "who is still on a file that gets its new name late stays on it", (rows(), said()[-2:]))
    with open(env["SLOW"] + ".copy", "w") as f:
        f.write("1")
    key("ctrl+c", "ctrl+v", "Menu")
    time.sleep(1.5)
    before = rows()
    key("Escape")
    check(len(before) == 3 and wait(lambda: len(rows()) == 4) and said()[-1].startswith("Copied "),
          "a copy that ends while a menu is open waits for it", (before, rows(), said()[-2:]))
    os.remove(env["SLOW"] + ".copy")
    no_answer()
    key("Home", "l", "Delete")
    wait(lambda: said()[-1].startswith("Couldn't move late.txt"), 8)
    key("Menu")
    no_answer(False)
    time.sleep(0.6)
    before = rows()
    key("Escape")
    check("late.txt" in before and wait(lambda: "late.txt" not in rows()), "and so does what the service does late", (before, rows()))

    def find(words):
        key("ctrl+f")
        front("^Find files$")
        xdo("type", "--delay", "10", words)
        key("Return")
        time.sleep(0.3)
        return front(f"^Found {words} - Files$") and [name.split(",")[0] for name in rows()]
    check("zebra.txt" in find("zebra"), "a search in an account", rows())
    key("Home")
    gone = os.path.join(account, "Notes", rows()[0])
    no_answer()
    key("Delete")
    wait(lambda: said()[-1].startswith("Couldn't move zebra"), 8)
    no_answer(False)
    check(wait(lambda: len(rows()) == 1) and said()[-1].startswith("Moved zebra"), "what went to the trash late is no longer in what was found",
          (rows(), said()[-2:]))
    count = len(notes("rows"))
    key("ctrl+t")
    wait(lambda: windows("^Notes - Files$"))
    key("ctrl+Page_Up")
    check(wait(lambda: windows("^Found zebra - Files$")) and len(rows()) == 1 and not any(
        os.path.basename(gone) in shown for shown in notes("rows")[count:]), "nor when you come back to it from another tab", notes("rows")[count:])
    key("ctrl+Page_Down", "ctrl+w")
    wait(lambda: windows("^Found zebra - Files$"))
    for there in (2, 1):          # as if it was put back, and as another program does it
        open(gone, "w").close() if there == 2 else os.unlink(gone)
        before = said().count("Read again: 2 things."), said().count("Read again: 1 thing.")
        key("F5")
        check(wait(lambda: len(rows()) == there and said().count(f"Read again: {there} thing{'s' * (there - 1)}.") > before[2 - there]),
              "with F5 it is there again" if there == 2 else "and it leaves it with F5, when another program deletes it", (rows(), said()[-2:]))
    key("BackSpace")
    wait(lambda: windows("^Notes - Files$"))
    no_answer()
    plain, named = ["first.desktop", "second.desktop"], ["The first page, web page", "The second page, web page"]
    check(into("p", "^Programs - Files$") and rows() == plain, "a folder with shortcuts is there, also when nobody says what they are called",
          (windows(), rows()))
    no_answer(False)
    check(wait(lambda: rows() == named), "and with their names, as soon as they are known", rows())
    calm()
    no_answer()
    for name, what in (("second", "other"), ("third", "third")):
        with open(os.path.join(account, "Programs", f"{name}.desktop"), "w") as f:
            f.write(f"[Desktop Entry]\nType=Link\nName=The {what} page\nURL=https://example.com/\n")
    os.chmod(os.path.join(account, "Programs", "first.desktop"), 0)     # the service gives an error for this one
    key("F5")
    check(wait(lambda: rows() == [*named, "third.desktop"], 8), "names that are known stay, when it is read again", rows())
    no_answer(False)
    check(wait(lambda: rows() == [named[0], "The other page, web page", "The third page, web page"]), "and new ones come soon after that", rows())
    time.sleep(1)
    check(named[0] in rows(), "one that can't be read now keeps its name", rows())
    os.chmod(os.path.join(account, "Programs", "first.desktop"), 0o644)
    no_answer()
    key("Home", "Return")
    check(wait(lambda: said()[-1] == f"Couldn't open The first page, web page: {late}", 8), "Enter on one of them doesn't wait for ever either",
          said()[-3:])
    os.symlink(os.path.join(account, "Notes"), os.path.join(desk, "Notes of mine"))
    go_there(desk, main)
    check(wait(lambda: windows("^Desktop - Files$"), 8) and "Notes of mine, shortcut, can't be read now" in rows(),
          "the Desktop doesn't wait for an account that one of its shortcuts leads to", (windows(), rows()))
    time.sleep(0.5)
    before = len(notes("stuck"))
    key("alt+Home", "alt+Left")
    check(wait(lambda: windows("^Desktop - Files$")) and len(notes("stuck")) == before, "nor again, when you come back", notes("stuck"))
    no_answer(False)
    check(wait(lambda: "Notes of mine, folder, shortcut" in rows()), "and shows what the shortcut is, when the account answers", rows())
    os.unlink(os.path.join(desk, "Notes of mine"))
    time.sleep(0.3)
    waits.append(len(notes("stuck")))
    check(notes("stuck")[waits[0]:] and max(notes("stuck")[waits[0]:]) < 4, "none of it held the window up for long", notes("stuck"))
    into("l", "^Letters - Files$")
    files(os.path.join(account, "Zoo"))
    wait(lambda: windows("^Zoo - Files$"), 20)
    time.sleep(0.5)
    front("^Letters - Files$")
    before, there = len(said()), sorted(os.listdir(HOME))
    os.rename(account, account + " away")
    app.send_signal(signal.SIGUSR2)
    wait(lambda: said()[before:])
    key("Delete")
    calm()
    check(windows("^Your home folder - Files$") and sorted(os.listdir(HOME)) == there and on() == rows()[0],
          "an account that is gone: home, and a key of that moment does nothing there", (windows(), on(), said()[before:]))
    with open(os.path.join(WORK, "log")) as f:
        check(len(windows()) == 1 and "Traceback" not in f.read() and said()[before:] == ["Your home folder, 5 things."] * 2,
              "but not the window that was closed meanwhile", (windows(), said()[before:]))
    front()
    os.rename(account + " away", account)
    slow(0.5)
    key("ctrl+w")
    wait(lambda: app.poll() is not None, 10)
    sd.save_setting("start", "last")
    for last, want in ((os.path.join(account, "Letters"), "Letters"), (os.path.join(account, "Gone"), "Your home folder")):
        sd.save_setting("last", last)
        slow(0.5 if want == "Letters" else 3)
        before = len(said())
        app = files()
        if want != "Letters":     # something else that fails meanwhile
            wait(lambda: windows("^Gone - Files$"), 30)
            front("^Gone - Files$")
            key("ctrl+f")
            front("^Find files$")
            xdo("type", "--delay", "10", "nix")
            key("Return")
        check(wait(lambda: any(w.startswith(f"{want}, ") for w in said()[before:]), 30) and windows(f"^{want} - Files$"),
              f"it starts in the last folder: {os.path.basename(last)}", (windows(), said()[before:]))
        front()
        if want == "Letters":
            key("d", "Return")
        key("ctrl+w")
        wait(lambda: app.poll() is not None, 10)
    check(opened()[-1:] == [f"reader {account}/Letters/d.txt"], "a file still opens when Files was closed right after Enter",
          opened()[-2:])
    with open(os.path.join(account, "Letters", "quaint.xyzzy"), "wb") as f:
        f.write(bytes(range(256)))
    sd.save_setting("last", os.path.join(account, "Letters"))
    slow(0.1)
    app = files()
    wait(lambda: windows("^Letters - Files$"), 30)
    front()
    wait(lambda: "quaint.xyzzy" in rows())
    key("q", "Return", "ctrl+w")
    wait(lambda: app.poll() is not None, 10)
    check(opened()[-1].startswith("spd-say -P important -- Couldn't open quaint.xyzzy: "),
          "and if it can't be opened, that is said aloud", opened()[-2:])
    check("Couldn't open Gone: No such file or directory." in said(), "one that is gone is said", said()[-3:])
    check(not notes("stuck")[:waits[0]] and not notes("stuck")[waits[1]:], "and the window never had to wait for the account otherwise",
          notes("stuck"))
    app = files()
    wait(lambda: windows("^Letters - Files$"), 30)
    front()
    no_answer()
    key("q", "Delete")
    wait(lambda: said()[-1].startswith("Couldn't move quaint.xyzzy "), 8)
    key("ctrl+w")
    check(wait(lambda: not windows()) and not wait(lambda: app.poll() is not None, 1), "what the service hasn't done yet isn't cut off when the "
          "window is closed", (said()[-1], app.poll()))
    no_answer(False)
    check(wait(lambda: app.poll() is not None) and not os.path.exists(os.path.join(account, "Letters", "quaint.xyzzy")),
          "it is done, and then Files ends", app.poll())
    check(opened()[-1:] == ["spd-say -P important -- Moved quaint.xyzzy to the trash."], "and that is said aloud", opened()[-2:])
finally:
    for p in reversed(started):
        stop(p)

with open(os.path.join(WORK, "log")) as f:
    trouble = [ln for ln in f.read().splitlines() if "Traceback" in ln or "Error" in ln or "CRITICAL" in ln]
check(not trouble, "it had no errors of its own", trouble[:4])
if failures:
    with open(os.path.join(WORK, "log")) as f:
        print("\nIts own messages:\n" + f.read()[-3500:])
print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
