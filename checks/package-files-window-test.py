#!/usr/bin/env python3
"""checks/package-files-window-test.py: Package Files in Sona Manager, on a
hidden display, with package files made up here.

    env -u DISPLAY -u WAYLAND_DISPLAY XDG_RUNTIME_DIR=FOLDER/run HOME=FOLDER/home \\
        dbus-run-session -- PYTHON checks/package-files-window-test.py ROOT XVFB XDOTOOL FOLDER

ROOT is the repository. PYTHON has GTK 3's pygobject (and GI_TYPELIB_PATH set
for it) and pyyaml, XVFB and XDOTOOL are the programs, FOLDER an empty
scratch folder; bsdtar is on PATH. Nix is not asked: what it would build is
made by the same code here, and nix profile is a stand-in. Nothing is spoken,
and only the processes this test started are stopped.

It proves, with the keyboard alone and from where the focus goes: a package
opened as the file manager opens it (sona gui --package) says what it is and
asks, with the keyboard on Install; Enter installs it and offers to open it;
it is in the list and in Installed Programs; one that lacks a library is asked
about first, and No leaves nothing; a file that can't be installed says why;
an AppImage can be run without installing it; Delete asks and removes;
every button has its name; and a .nix file with settings in it goes to the
text editor without a window. In Debian, Ubuntu and Arch Programs (the lists and the
download are stand-ins): a search goes to the first program found, Enter
installs it, the list then says so, Delete removes it, and the sources can be
chosen.
"""

import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
import time


def load(root):
    loader = importlib.machinery.SourceFileLoader("sona_manager", os.path.join(root, "sona-tools", "sona"))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("sona_manager", loader))
    sys.modules["sona_manager"] = m
    loader.exec_module(m)
    return m


if sys.argv[1] == "--window":
    # Sona Manager itself, in its own process: --window ROOT FOLDER FILES...
    ROOT, WORK, FILES = sys.argv[2], sys.argv[3], sys.argv[4:]
    sys.stdout.reconfigure(line_buffering=True)
    m = load(ROOT)
    m.backend = m.NixOSBackend()        # wherever this test runs
    m.linda_running = m.orca_running = m.cthulhu_running = lambda: False
    m.say_aloud = lambda text: print("aloud:", text)
    F = m.package_files_module()
    PROFILE = os.path.join(WORK, "profile.json")

    def nix(args, **more):
        have = F._load(PROFILE, {})
        words = [a for a in args if not a.startswith("--")]
        if words[1] == "add":
            have[os.path.basename(words[2])] = {"storePaths": words[2:]}
        elif words[1] == "remove":
            del have[words[2]]
        F._save(PROFILE, have)

        class Done:
            returncode, stdout, stderr = 0, json.dumps({"elements": have}), ""
        return Done

    def build(args, log):
        """What package-files/default.nix has Nix do."""
        spec = args[args.index("spec") + 1]
        s = F._load(spec, {})
        base = os.path.join(WORK, "store", s["pname"])
        root, out = os.path.join(base, "root"), os.path.join(base, "out")
        os.makedirs(os.path.join(root, "usr", "bin"))
        F.merge(s["tree"], root)
        F.finish(spec, s["tree"], "/run-it", root, "/bin/sh", out)
        log("Progress: 50 percent done.")
        return [out]
    F._nix, F._build, F._nixpkgs = nix, build, lambda: "/nixpkgs"
    # The page with the package sources: one program, which is a file here.
    F.sources.listed = lambda ident, fresh=False: {
        "space-game": ["1.0", "A made-up game", 1000, 1],
        "space-game-data": ["1.0", "A made-up game (sounds)", 1000, 0]} if ident == "debian" else {
        "space-recipe": ["2.0", "A made-up recipe", 0, 1, 7, "space-recipe"]} if ident == "aur" else {}
    F.recipes.words = lambda s, row, base: f"pkgname={base}"
    F.sources._download = lambda s, names, folder, log: [
        F.shutil.copy(os.path.join(WORK, "files", n + ".deb"), os.path.join(folder, n + "_1.0_all.deb")) for n in names]
    real = subprocess.Popen

    def popen(cmd, *args, **more):
        if cmd[0] in ("gio", "appimage-run"):
            print("started:", *cmd)
            cmd = ["true"]
        return real(cmd, *args, **more)
    F.subprocess.Popen = m.subprocess.Popen = popen
    m.open_in_editor = lambda path: print("editor:", path)

    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk
    watched = set()

    def dialog_focus(win, widget):
        if widget is not None:
            acc = widget.get_accessible()
            print("focus:", acc.get_role().value_nick if acc else "", "|", acc.get_name() if acc else "",
                  "| dialog", flush=True)

    def scan():
        for win in Gtk.Window.list_toplevels():
            if isinstance(win, Gtk.MessageDialog) and win not in watched and win.get_visible():
                watched.add(win)
                print("dialog:", win.get_property("text").replace("\n", " "), flush=True)
                win.connect("set-focus", dialog_focus)
                if win.get_focus() is not None:
                    dialog_focus(win, win.get_focus())
            elif type(win) is Gtk.Dialog and win not in watched and win.get_visible() and win.get_focus() is not None:
                watched.add(win)
                print("window:", win.get_title(), flush=True)
                dialog_focus(win, win.get_focus())
        return True
    GLib.timeout_add(150, scan)
    sys.exit(m.cli(["gui", "--tab", "sources"] if FILES == ["sources"] else ["gui", "--package", *FILES]))

ROOT, XVFB, XDOTOOL, WORK = (os.path.abspath(p) for p in sys.argv[1:5])
HOME, RUN = os.path.join(WORK, "home"), os.path.join(WORK, "run")
FILES = os.path.join(WORK, "files")
for d in (HOME, RUN, FILES):
    os.makedirs(d, exist_ok=True)
os.chmod(RUN, 0o700)
if os.environ.get("XDG_RUNTIME_DIR") != RUN or os.environ.get("HOME") != HOME:
    sys.exit(f"Run this with XDG_RUNTIME_DIR={RUN} and HOME={HOME} (see the top of the file).")
if not os.environ.get("DBUS_SESSION_BUS_ADDRESS") or "DISPLAY" in os.environ:
    sys.exit("Run this under dbus-run-session, without DISPLAY (see the top of the file).")


def tar(files):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as t:
        for path, data in files.items():
            info = tarfile.TarInfo("./" + path)
            info.size, info.mode = len(data), 0o755
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


def deb(name, title, needs=b""):
    menu = f"[Desktop Entry]\nType=Application\nName={title}\nExec={name}\n".encode()
    parts = [("debian-binary", b"2.0\n"), ("control.tar.gz", tar({"control": (
        f"Package: {name}\nVersion: 1.0\nArchitecture: all\nDescription: {title}, made up\n").encode()})),
             ("data.tar.gz", tar({f"usr/bin/{name}": needs or b"#!/bin/sh\n",
                                  f"usr/share/applications/{name}.desktop": menu}))]
    path = os.path.join(FILES, name + ".deb")
    with open(path, "wb") as f:
        f.write(b"!<arch>\n")
        for part, data in parts:
            f.write(f"{part:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}`\n".encode() + data
                    + b"\n" * (len(data) % 2))
    return path


def file(name, data):
    path = os.path.join(FILES, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


failures = []


def check(what, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + what + ("" if ok or not detail else f" ({detail})"), flush=True)
    if not ok:
        failures.append(what)


r_fd, w_fd = os.pipe()
xvfb = subprocess.Popen([XVFB, "-displayfd", str(w_fd), "-screen", "0", "1280x1024x24", "-nolisten", "tcp"],
                        pass_fds=(w_fd,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
os.close(w_fd)
DISPLAY = ":" + os.read(r_fd, 20).decode().strip()
os.close(r_fd)
if DISPLAY == ":" or DISPLAY == ":0" and not os.environ.get("NIX_BUILD_TOP"):
    xvfb.terminate()
    sys.exit("Xvfb didn't give a display of its own.")
env = dict(os.environ, DISPLAY=DISPLAY, NO_AT_BRIDGE="1", GTK_A11Y="none", SONA_DEBUG_FOCUS="1",
           XDG_CONFIG_HOME=os.path.join(HOME, ".config"), XDG_CACHE_HOME=os.path.join(HOME, ".cache"),
           XDG_STATE_HOME=os.path.join(HOME, ".local", "state"),
           XDG_DATA_HOME=os.path.join(HOME, ".local", "share"))
LOG = os.path.join(WORK, "window.log")
log = open(LOG, "w")


def open_window(*files):
    return subprocess.Popen([sys.executable, os.path.abspath(__file__), "--window", ROOT, WORK, *files],
                            env=env, stdout=log, stderr=subprocess.STDOUT)


def key(*keys):
    subprocess.run([XDOTOOL, "key", "--clearmodifiers", *keys], env=env, check=False)
    time.sleep(0.4)


def lines():
    with open(LOG, errors="replace") as f:
        return [line.strip() for line in f]


def after(n, words, seconds=20.0):
    """Wait for a line after the first n that has words in it."""
    end = time.monotonic() + seconds
    while True:
        got = next((line for line in lines()[n:] if words in line), None)
        if got or time.monotonic() > end:
            return got
        time.sleep(0.2)


def last_focus():
    return next((line for line in reversed(lines()) if line.startswith("focus:")), "")


def tab_to(words, most=30):
    for _ in range(most):
        if words in last_focus():
            return True
        key("Tab")
    return words in last_focus()


def profile():
    try:
        with open(os.path.join(WORK, "profile.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


window = None
try:
    game = deb("space-game", "Space Game")
    window = open_window(game)
    got = after(0, "dialog:", 60) or ""
    check("a package opened in the file manager says what it is, and asks",
          "Install space-game 1.0 for your account? Space Game, made up. The file is a Debian or Ubuntu "
          "package" in got and "Nobody at Sona has checked this file." in got, got or lines()[-30:])
    if failures:
        raise SystemExit("Sona Manager didn't open on the package.")
    check("with the keyboard on Install", bool(after(0, "| Install | dialog")), last_focus())
    check("nothing is installed before the answer", profile() == {})
    n = len(lines())
    key("Return")
    check("the work is told aloud", bool(after(n, "aloud: Getting space-game ready.")), lines()[n:])
    got = after(n, "dialog:") or ""
    check("Enter installs it, says where it is, and offers to open it",
          "Installed space-game for your account. It is in the menu as Space Game." in got
          and "Open Space Game now?" in got and len(profile()) == 1, got or lines()[n:])
    n = len(lines())
    key("alt+y")
    check("Yes opens it", bool(after(n, "started: gio launch")), lines()[n:])
    check("it is in the list", tab_to("space-game 1.0, from a Debian or Ubuntu package: Space Game, made up"),
          last_focus())
    seen = []
    for _ in range(4):
        key("Tab")
        seen.append(last_focus().split("|")[1].strip())
    check("every button has its name", seen == ["Install a package file...", "Open the selected program",
                                                "Details", "Remove the selected program"], seen)
    check("back to the list", tab_to("space-game 1.0"), last_focus())
    n = len(lines())
    key("Delete")
    check("Delete asks", bool(after(n, "dialog: Remove space-game from your account?")), lines()[n:])
    n = len(lines())
    key("alt+y")
    check("and removes it", bool(after(n, "dialog: Removed space-game.")) and profile() == {}, lines()[n:])
    key("Return")
    window.terminate()
    window.wait(10)

    # A library that nobody has, a file that is no package, and an AppImage.
    lacking = bytearray(64 + 56 * 2 + 200)
    with open(os.path.join(ROOT, "checks", "package-files-test.py"), encoding="utf-8") as f:
        text = f.read()
    maker = {}
    exec("import struct\n" + text[text.index("def elf("):text.index("def tar(")], maker)  # noqa: S102
    lacking = deb("lacking", "Lacking", maker["elf"](["libnobody-has-this.so.7"]))
    image = bytearray(maker["elf"](interpreter=""))
    image[8:11] = b"AI\1"           # the older kind: a disc image, which says nothing of itself
    image = file("Thing-1.0-x86_64.AppImage", bytes(image))
    song = file("song.deb", b"ID3" + b"\1" * 500)
    n = len(lines())
    window = open_window(lacking, song, image)
    check("one that lacks a library asks to install first", bool(after(n, "dialog: Install lacking 1.0", 60)),
          lines()[n:])
    key("Return")
    check("then says what is missing, and asks again",
          bool(after(n, "dialog: lacking needs libnobody-has-this.so.7, which NixOS doesn't have.")), lines()[n:])
    key("alt+n")
    check("No leaves nothing installed", bool(after(n, "said: Nothing was installed.")) and profile() == {},
          lines()[n:])
    check("the next file, which is no package, says so",
          bool(after(n, "dialog: song.deb can't be installed. It is not a package that Sona Manager knows.")),
          lines()[n:])
    key("Return")
    check("and the next one, an AppImage, asks too", bool(after(n, "dialog: Install Thing 1.0 for your account?")),
          lines()[n:])
    key("alt+r")
    check("it can be run without installing it", bool(after(n, f"started: appimage-run {image}"))
          and os.access(image, os.X_OK) and profile() == {}, lines()[n:])
    window.terminate()
    window.wait(10)

    n = len(lines())
    settings = file("configuration.nix", b"{ config, pkgs, ... }:\n{ services.openssh.enable = true; }\n")
    window = open_window(settings)
    check("a .nix file with settings goes to the text editor, without a window",
          window.wait(60) == 0 and f"editor: {settings}" in lines()[n:] and not after(n, "focus:", 0), lines()[n:])
    # Debian, Ubuntu and Arch Programs.
    subprocess.run(["rm", "-rf", os.path.join(WORK, "store")], check=True)
    n = len(lines())
    window = open_window("sources")
    check("the page opens on its name", bool(after(n, "| Debian, Ubuntu and Arch Programs | page:", 60)), lines()[n:])
    time.sleep(1)
    n = len(lines())
    key("Tab")
    check("Tab goes to its search box", bool(after(n, "| Search Debian, Ubuntu and Arch programs | page: sources")), lines()[n:])
    n = len(lines())
    key("s", "p", "a", "c", "e", "Return")
    check("a search says how many there are, and goes to the first",
          bool(after(n, "said: 1 program.")) and bool(after(n, "| space-game: A made-up game. Version 1.0, from Debian |")),
          lines()[n:])
    n = len(lines())
    key("Return")
    got = after(n, "dialog: Install space-game 1.0 for your account? A made-up game. It comes from Debian") or ""
    check("Enter says what it is, and asks", "nobody at Sona has checked it" in got, lines()[n:])
    key("Return")
    check("Enter installs it, and it can be opened",
          bool(after(n, "dialog: Installed space-game for your account.")) and len(profile()) == 1, lines()[n:])
    # The list changes while that question is there. That the keyboard is on
    # it afterwards, the first Tab below says.
    key("alt+n")
    check("then the list says that it is installed", bool(after(n, "| space-game, installed: A made-up game.")),
          lines()[n:])
    seen = []
    for _ in range(7):
        key("Tab")
        seen.append(last_focus().split("|")[1].strip())
    check("every button has its name", seen == [
        "Install the selected program", "Open the selected program", "Remove the selected program",
        "Read its recipe (AUR)", "Update programs from here", "Choose package sources...", "Read the lists again"], seen)
    key("shift+Tab")
    n = len(lines())
    key("Return")
    check("the sources can be chosen", bool(after(n, "| Debian: Debian's newest stable version")), lines()[n:])
    key("space")
    key("Return")
    check("and are saved", bool(after(n, "said: Saved.")), lines()[n:])
    with open(os.path.join(HOME, ".config", "sona", "package-sources.json")) as f:
        saved = json.load(f)
    check("as they were chosen", saved["debian"] is False and saved["chrome"] is True and saved["ubuntu"] is False, saved)
    n = len(lines())
    check("back to the list", tab_to("space-game, installed") or tab_to("Nothing was found."), last_focus())
    check("nothing is found in a source that is off", tab_to("Nothing was found."), last_focus())
    window.terminate()
    window.wait(10)
    n = len(lines())
    with open(os.path.join(HOME, ".config", "sona", "package-sources.json"), "w") as f:
        f.write("{}")
    window = open_window("sources")
    after(n, "| Debian, Ubuntu and Arch Programs | page:", 60)
    time.sleep(1)
    key("Tab")
    key("s", "p", "a", "c", "e", "Return")
    check("opened again, it still says what is installed", bool(after(n, "| space-game, installed: ")), lines()[n:])
    n = len(lines())
    key("Delete")
    check("Delete asks", bool(after(n, "dialog: Remove space-game from your account?")), lines()[n:])
    n = len(lines())
    key("alt+y")
    check("and removes it", bool(after(n, "dialog: Removed space-game.")) and profile() == {}, lines()[n:])
    key("Return")
    check("then the list says so too", bool(after(n, "| space-game: A made-up game.")), lines()[n:])
    n = len(lines())
    key("ctrl+f")
    check("Control+F goes to this page's search box", bool(after(n, "| Search Debian, Ubuntu and Arch programs | page: sources")),
          lines()[n:])
    window.terminate()
    window.wait(10)

    # The AUR, once it is switched on: a recipe can be read before it is used.
    n = len(lines())
    with open(os.path.join(HOME, ".config", "sona", "package-sources.json"), "w") as f:
        f.write('{"aur": true}')
    window = open_window("sources")
    after(n, "| Debian, Ubuntu and Arch Programs | page:", 60)
    time.sleep(1)
    key("Tab")
    n = len(lines())
    key("s", "p", "a", "c", "e", "Return")
    check("programs of the AUR come after the others", bool(after(n, "| space-game: A made-up game.")), lines()[n:])
    n = len(lines())
    key("Down")
    check("and say where they are from", bool(after(n, "| space-recipe: A made-up recipe. Version 2.0, from the AUR |")), lines()[n:])
    check("there is a button for the recipe", tab_to("Read its recipe (AUR)"), last_focus())
    n = len(lines())
    key("Return")
    check("which opens it in a window, with the keyboard in the text",
          bool(after(n, "window: The recipe of space-recipe")) and bool(after(n, "text | The recipe of space-recipe | dialog")),
          lines()[n:])
    n = len(lines())
    key("Escape")
    # The bar goes once the window is closed, and the keyboard stays on the button.
    check("which Escape closes", bool(after(n, "progress bar: hide")), lines()[n:])
    n = len(lines())
    check("back in the list", tab_to("| space-recipe: "), last_focus())
    key("Return")
    got = after(n, "dialog: Install space-recipe 2.0 for your account? A made-up recipe. It comes from the AUR, where 7 people voted for it.") or ""
    check("Enter warns that nobody has checked it", "nobody at Arch Linux or Sona has checked this one" in got, lines()[n:])
    key("Escape")
    check("nothing went wrong on the way", not any("Traceback" in line for line in lines()),
          [line for line in lines() if "Error" in line][:5])
finally:
    for p in (window, xvfb):
        if p is not None and p.poll() is None:
            p.terminate()
            p.wait(10)
    log.close()
if failures:
    print(open(LOG, errors="replace").read()[-6000:])
    sys.exit(f"{len(failures)} failed: " + "; ".join(failures))
print("All of it worked.")
