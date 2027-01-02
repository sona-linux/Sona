#!/usr/bin/env python3
"""checks/files-window-test.py: Sona Files (sona-desktop files), typed with the
keyboard on a hidden display: into folders and out again, back and forward,
typing a folder, hidden files, several files copied into another folder, a
second window, and that Alt and Shift+F10 open the menus. (The trash needs
GNOME's gvfs, so it is in checks/desktop-keys-test.py, in a whole Sona.)

    dbus-run-session -- PYTHON checks/files-window-test.py SONA XVFB XDOTOOL WORK

It is the files-window check (flake.nix), which runs it in Nix's sandbox:
    nix build -L .#checks.x86_64-linux.files-window
"""

import importlib.machinery
import importlib.util
import json
import os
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
    say, fill, build = sd.FileList.say, sd.Files.fill, sd.Files.build_menu
    sd.FileList.say = lambda self, text: (note("said", text), say(self, text))[1]

    def new_fill(self):
        fill(self)
        note("rows", [row[0] for row in self.store])
        return False

    def new_build(self, row, event):
        menu = build(self, row, event)
        note("menu", [row[0] if row else None, [i.get_label() for i in menu.get_children()
                                               if i.get_label()]])
        return menu
    sd.Files.fill, sd.Files.build_menu = new_fill, new_build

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
for name in ("spd-say", "mate-terminal", "engrampa", "sona"):
    with open(os.path.join(BIN, name), "w") as f:
        f.write(f"#!{sys.executable}\n")
    os.chmod(os.path.join(BIN, name), 0o755)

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

try:
    read_fd, write_fd = os.pipe()
    started.append(subprocess.Popen(
        [XVFB, "-displayfd", str(write_fd), "-screen", "0", "1280x900x24", "-nolisten", "tcp"],
        pass_fds=(write_fd,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    os.close(write_fd)
    number = os.read(read_fd, 32).decode().strip()
    os.close(read_fd)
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

    def front(title=" - Files$"):
        found = wait(lambda: windows(title))
        if found:
            xdo("windowfocus", "--sync", found[-1])
        return found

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
