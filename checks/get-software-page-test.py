#!/usr/bin/env python3
"""checks/get-software-page-test.py: Sona Manager's Get Software page (which
took the place of Find New Software, All Software and Community Programs), on
a hidden display:

- "sona gui" opens on it, in the search box, and so do "--tab get-software"
  and the old names popular, all-software and find;
- the page's Tab stops are named, in order: the search box, Kinds of
  software, Programs, the buttons; the community's buttons are there only
  while Community is chosen;
- the arrow keys choose a kind (Games), Enter goes to its programs: Sona's
  picks first, then the community's, then the others (from a small made-up
  nixpkgs); how many is said;
- Enter on a program opens a window that says what it is and whether you
  have it, with the keyboard on Install; Escape closes it, and the keyboard
  is on the program again;
- a search finds programs of every kind, the community's too, and puts the
  programming libraries behind its last line; one for a library finds it;
- Advanced opens on its list, and shows what is included with Sona;
- Alt+L, Alt+N and Alt+P go to the search box, and Control+J finds the page
  by "app store";
- when Sona Community's list doesn't come (a server that never answers), a
  search goes on without it after a few seconds;
- nothing is installed: no key that installs, removes or tries is pressed.

    env -u DISPLAY -u WAYLAND_DISPLAY dbus-run-session -- \\
        PYTHON checks/get-software-page-test.py SONA-FOLDER XVFB XDOTOOL WORK

PYTHON has GTK 3's pygobject (and GI_TYPELIB_PATH set for it). WORK is an
empty scratch folder. Everything runs on a hidden display of its own (Xvfb
picks a free number), with its own HOME, XDG_CONFIG_HOME, XDG_CACHE_HOME and
XDG_RUNTIME_DIR, on the session bus dbus-run-session gives it, with
NO_AT_BRIDGE=1 (no accessibility bus) and a stand-in spd-say. nixpkgs is not
read: the test puts a small made-up one in the private HOME's cache, which
Sona Manager takes for this system's (it also proves the page works from
what is kept, without nix). xdotool types only into that display. Only the
processes this test started are stopped.
"""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time

SONA, XVFB, XDOTOOL, WORK = sys.argv[1:5]
SONA_BIN = os.path.join(SONA, "sona-tools", "sona")

OUT, BIN = os.path.join(WORK, "out"), os.path.join(WORK, "bin")
HOME, RUN = os.path.join(WORK, "home"), os.path.join(WORK, "run")
CACHE = os.path.join(HOME, ".cache")
for folder in (OUT, BIN, HOME, RUN, os.path.join(CACHE, "sona-manager")):
    os.makedirs(folder, exist_ok=True)
os.chmod(RUN, 0o700)
SAID = os.path.join(OUT, "said")
with open(os.path.join(BIN, "spd-say"), "w") as f:
    f.write(f"#!{sys.executable}\nimport sys\n"
            f"open({SAID!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n")
os.chmod(os.path.join(BIN, "spd-say"), 0o755)
PATH = BIN + ":" + os.path.dirname(sys.executable) + ":" + os.path.dirname(XDOTOOL)
assert shutil.which("spd-say", path=PATH) == os.path.join(BIN, "spd-say")
for name in ("linda", "orca", "speech-dispatcher"):
    assert shutil.which(name, path=PATH) is None, name
assert not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"), \
    "unset DISPLAY and WAYLAND_DISPLAY first"
assert "/run/user/" not in os.environ.get("DBUS_SESSION_BUS_ADDRESS", "/run/user/"), \
    "run this inside dbus-run-session"

# The made-up nixpkgs, under the key Sona Manager will look for.
os.environ["HOME"] = HOME
loader = importlib.machinery.SourceFileLoader("sona_manager", SONA_BIN)
spec = importlib.util.spec_from_loader("sona_manager", loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)
KEY = m.NixSoftware.nixpkgs_key()
assert KEY, "this computer's nixpkgs has no key"
PACKAGES = [
    ["supertux", "0.6.3", "Classic 2D jump'n run sidescroller game"],
    ["zz-test-arcade", "1.0", "Arcade game made up for this test"],
    ["audacity", "3.7", "Sound editor with graphical UI"],
    ["zz-test-player", "1.0", "Plays your music collection"],
    ["libpng", "1.6", "Official reference implementation for the PNG file format"],
    ["python3Packages.zz-test-lib", "1.0", "HTTP library for Python made up for this test"],
    ["hello", "2.12", "Program that produces a familiar, friendly greeting"],
    ["zz-test-mail", "1.0", "Email program made up for this test"],
    ["python3Packages.zz-test-maillib", "1.0", "Library for email made up for this test"],
]
INDEX = {
    "supertux": ["pkgs/by-name", "", True, False],
    "zz-test-arcade": ["pkgs/by-name", "Game;ArcadeGame;", True, True],
    "audacity": ["pkgs/by-name", "", True, True],
    "zz-test-player": ["pkgs/by-name", "", True, False],
    "libpng": ["pkgs/by-name", "", False, False],
    "hello": ["pkgs/by-name", "", True, False],
    "zz-test-mail": ["pkgs/by-name", "", True, True],
}
with open(os.path.join(CACHE, "sona-manager", "nixpkgs-all.json"), "w") as f:
    json.dump({"key": KEY, "packages": PACKAGES}, f)
with open(os.path.join(CACHE, "sona-manager", "nixpkgs-categories.json"), "w") as f:
    json.dump({"key": KEY, "index": INDEX}, f)

# Sona Community's list, in a folder.
SHOP = os.path.join(WORK, "community")
os.makedirs(SHOP, exist_ok=True)
with open(os.path.join(SHOP, "index.json"), "w") as f:
    json.dump({"format": 1, "catalogRev": "1" * 40, "programs": [
        {"name": "zz-berry-quest", "about": "Audio adventure game made up for this test",
         "author": "Pat Example", "homepage": "https://github.com/pat/zz-berry-quest",
         "license": "MIT", "rev": "e" * 40}]}, f)
with open(os.path.join(SHOP, "takedowns.json"), "w") as f:
    json.dump({"takedowns": []}, f)

failures = []


def check(ok, what, detail=""):
    print(("ok   " if ok else "FAIL ") + what + (f" ({detail})" if detail and not ok else ""),
          flush=True)
    if not ok:
        failures.append(what)


def wait(test, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = test()
        if got:
            return got
        time.sleep(0.2)
    return test()


started = []


def start(args, env, **kw):
    p = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, **kw)
    started.append(p)
    return p


def stop(p):
    if p.poll() is None:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()


try:
    read_fd, write_fd = os.pipe()
    start([XVFB, "-displayfd", str(write_fd), "-screen", "0", "1280x900x24", "-nolisten", "tcp"],
          {"PATH": PATH}, pass_fds=(write_fd,), stdout=subprocess.DEVNULL,
          stderr=open(os.path.join(OUT, "xvfb.log"), "w"))
    os.close(write_fd)
    number = os.read(read_fd, 32).decode().strip()
    os.close(read_fd)
    assert number.isdigit() and number != "0", f"Xvfb gave display {number!r}"
    display = f":{number}"

    env = {
        "PATH": PATH, "HOME": HOME, "XDG_RUNTIME_DIR": RUN,
        "XDG_CONFIG_HOME": os.path.join(HOME, ".config"),
        "XDG_STATE_HOME": os.path.join(HOME, ".local", "state"),
        "XDG_CACHE_HOME": CACHE,
        "DISPLAY": display, "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
        "NO_AT_BRIDGE": "1", "GDK_BACKEND": "x11", "GSETTINGS_BACKEND": "memory",
        "LANG": "C.UTF-8", "SONA_DEBUG_FOCUS": "1", "SONA_SW_LIMIT": "3", "SONA_COMMUNITY_URL": SHOP,
        "XDG_CURRENT_DESKTOP": "Sona",
        "GI_TYPELIB_PATH": os.environ.get("GI_TYPELIB_PATH", ""),
        "XDG_DATA_DIRS": os.environ.get("XDG_DATA_DIRS", ""),
    }
    for name in ("HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        assert env[name].startswith(WORK), (name, env[name])
    assert "/run/user/" not in env["DBUS_SESSION_BUS_ADDRESS"], env["DBUS_SESSION_BUS_ADDRESS"]

    LOG = os.path.join(OUT, "sona.log")
    open(LOG, "w").close()

    def open_manager(*tab):
        with open(LOG, "a") as f:
            f.write(f"=== sona gui {' '.join(tab)}\n")
        p = start([sys.executable, "-I", "-B", SONA_BIN, "gui", *tab], env,
                  stdout=open(LOG, "a"), stderr=subprocess.STDOUT)
        return p

    def log():
        with open(LOG, errors="replace") as f:
            return f.read()

    def focus_lines():
        return [line for line in log().splitlines() if line.startswith("focus:")]

    def xdo(*args):
        subprocess.run([XDOTOOL, *args], env={"DISPLAY": display, "PATH": PATH}, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.3)

    def key(*keys):
        for k in keys:
            xdo("key", "--clearmodifiers", k)

    def typed(text):
        xdo("type", "--delay", "8", text)

    def last_focus():
        lines = focus_lines()
        return lines[-1] if lines else ""

    def name_of(line):
        return line.split("|")[1].strip() if "|" in line else line

    def page_of(line):
        return line.rsplit("page:", 1)[-1].strip() if "page:" in line else ""

    def activate():
        wid = wait(lambda: subprocess.run([XDOTOOL, "search", "--name", "^Sona Manager$"],
                                          env={"DISPLAY": display}, capture_output=True,
                                          text=True).stdout.split(), 20)
        if wid:
            xdo("windowactivate", "--sync", wid[0])
            xdo("windowfocus", "--sync", wid[0])
        return wid

    SEARCH = "Get Software, search for a program"

    def here():
        return name_of(last_focus())

    def goes(name, seconds=8):
        return wait(lambda: here() == name, seconds)

    def tab_to(test, back=False):
        for _ in range(16):
            if test(here()):
                return True
            key("shift+Tab" if back else "Tab")
        return test(here())

    def into(title):
        """The keyboard into a small window: there is no window manager here
        to do it."""
        wid = wait(lambda: subprocess.run([XDOTOOL, "search", "--name", f"^{title}$"],
                                          env={"DISPLAY": display}, capture_output=True,
                                          text=True).stdout.split(), 8)
        if wid:
            xdo("windowfocus", "--sync", wid[-1])
        return bool(wid)

    def out():
        """And back into Sona Manager, when that window is closed."""
        time.sleep(0.5)
        activate()

    # ----- every way in lands in the search box -----
    for tab in ((), ("--tab", "popular"), ("--tab", "find")):
        n = len(focus_lines())
        old = open_manager(*tab)
        check(wait(lambda: len(focus_lines()) > n and here() == SEARCH, 40),
              f"sona gui {' '.join(tab)} opens in Get Software's search box",
              log()[-1500:])
        stop(old)
        time.sleep(0.5)
    n = len(focus_lines())
    manager = open_manager("--tab", "get-software")
    check(wait(lambda: len(focus_lines()) > n and here() == SEARCH, 40),
          "sona gui --tab get-software too", last_focus())
    activate()
    time.sleep(1)

    # ----- the Tab stops -----
    seen = []
    for _ in range(9):
        key("Tab")
        seen.append(here())
    check(seen[0] == "Recommended", "Tab goes from the search box to Kinds of software",
          repr(seen))
    check(", Recommended" in seen[1] or ", Made by the Sona team" in seen[1],
          "then Programs, on one of Sona's picks", repr(seen))
    check(seen[2:7] == ["Details, to install or remove it", "Pick or unpick the selected one",
                        "Install picked programs", "Advanced...", "Install a package file..."],
          "then the buttons, without the community's", repr(seen))
    check(seen[8] == SEARCH, "then the categories, and the search box again", repr(seen))

    # ----- browse a kind: down to Games, Enter -----
    key("Tab")
    kinds = [here()]
    for _ in range(14):
        key("Down")
        if here() == kinds[-1]:
            break
        kinds.append(here())
    check(kinds == [name for _, name, _ in m.SOFTWARE_KINDS],
          "the Down arrow reads every kind of software", repr(kinds))
    for _ in range(14):
        if here() == "Games":
            break
        key("Up")
    before = len(log())
    key("Return")
    got = wait(lambda: "said:" in log()[before:] and (", Recommended" in here()
                                                      or ", Made by" in here()), 30)
    said = [line for line in log()[before:].splitlines() if line.startswith("said:")]
    check(got, "Enter on Games goes to its programs, a pick of Sona's first",
          repr((said[-3:], last_focus())))
    check(any(" programs." in line for line in said), "and says how many", repr(said[-3:]))
    games, more_lines = [], 0
    for _ in range(40):
        line = here()
        if line.startswith("Show more: "):
            # Three programs at a time in this test (SONA_SW_LIMIT): Enter on
            # the last line shows the next ones, and the keyboard goes to the
            # first new one.
            more_lines += 1
            key("Return")
            time.sleep(1)
            continue
        games.append(line)
        key("Down")
        if here() == games[-1]:
            break
    check(more_lines >= 1, "a long list ends in Show more, and Enter on it shows the next programs",
          repr(games))

    def at(start):
        return next((i for i, g in enumerate(games) if g.startswith(start)), -1)
    picks = [i for i, g in enumerate(games) if ", Recommended" in g or ", Made by the Sona" in g]
    check(picks and max(picks) < at("zz-berry-quest: ") < at("supertux: ") < at("zz-test-arcade: "),
          "Sona's picks come first, then the community's, then the others by name", repr(games))
    check("not checked by the Sona team" in games[at("zz-berry-quest")],
          "the community's says that the Sona team didn't check it", games[at("zz-berry-quest")])
    check(not any("libpng" in g or "hello" in g for g in games), "and nothing that is not a game",
          repr(games))

    # ----- Enter on a program: its window -----
    for _ in range(30):
        if here().startswith("supertux"):
            break
        key("Up")
    before = len(log())
    key("Return")
    check(goes("Install"), "Enter on a program opens its window, on Install", last_focus())
    check(into("supertux"), "the window has the program's name")
    key("Tab")
    check(here() == "Try it", "Try it is next", last_focus())
    key("Tab")
    check(here() == "Close", "and Close", last_focus())
    key("Escape")
    out()
    key("Down")
    key("Up")
    check(here().startswith("supertux"), "Escape goes back to the program", last_focus())
    check("said: Installing" not in log()[before:], "and nothing was installed")

    # ----- Community: its buttons -----
    tab_to(lambda name: name in kinds, back=True)
    for _ in range(14):
        if here().startswith("Community, "):
            break
        key("Up")
    key("Return")
    check(wait(lambda: here().startswith("zz-berry-quest: "), 20),
          "Enter on Community goes to its programs", last_focus())
    key("Return")
    check(goes("Install"), "a community program's window opens on Install", last_focus())
    into("zz-berry-quest")
    key("Tab")
    check(here() == "Open its home page", "with its home page", last_focus())
    key("Escape")
    out()
    seen = []
    for _ in range(7):
        key("Tab")
        seen.append(here())
    check(seen[3:6] == ["Update community programs", "Submit a program to the community...",
                        "Read the community list again"],
          "while Community is chosen, its buttons are there", repr(seen))

    # ----- a search -----
    key("ctrl+f")
    check(goes(SEARCH), "Control+F goes to the search box", last_focus())
    typed("made up test")
    key("Return")
    check(wait(lambda: here().startswith("zz-berry-quest: "), 30),
          "a search finds the community's program", last_focus())
    found = [here()]
    for _ in range(12):
        key("Down")
        if here() == found[-1]:
            break
        if here().startswith("Show more: "):
            key("Return")
            time.sleep(1)
        found.append(here())
    check(any(f.startswith("zz-test-mail: ") for f in found) and
          any(f.startswith("zz-test-arcade: ") for f in found), "and the others", repr(found))
    check(not any("programming library" in f for f in found)
          and found[-1].startswith("Show 2 programming libraries too"),
          "the programming libraries wait behind the last line", repr(found))
    key("Return")
    check(wait(lambda: ", programming library: " in here(), 5), "Enter on it shows them", last_focus())
    key("ctrl+f")
    key("ctrl+a")
    typed("zz-test-lib")
    before = len(log())
    key("Return")
    check(wait(lambda: "python3Packages.zz-test-lib, programming library" in here(), 30),
          "a search for a library finds it at once", repr((log()[before:][-600:], last_focus())))
    seen = []
    for _ in range(5):
        key("Tab")
        seen.append(here())
    check("Update community programs" not in seen, "the community's buttons are gone in a search",
          repr(seen))

    # ----- Advanced -----
    tab_to(lambda name: name == "Advanced...")
    key("space")
    check(wait(lambda: here().startswith("What python3Packages.zz-test-lib needs"), 5),
          "Advanced opens on its list, first what the selected program needs", last_focus())
    into("Advanced")
    key("Down")
    check(here() == "Included with Sona", "then what is included with Sona", last_focus())
    before = len(log())
    key("Return")
    check(wait(lambda: "said:" in log()[before:], 20), "Enter shows it", last_focus())
    out()

    # ----- keys that lead here -----
    for letter in "lnp":
        key("alt+i")
        check(goes("Installed Programs"), "Alt+I goes to Installed Programs", last_focus())
        key("alt+" + letter)
        check(goes(SEARCH), f"Alt+{letter.upper()} goes to Get Software's search box", last_focus())
    key("alt+i")
    goes("Installed Programs")
    key("ctrl+j")
    time.sleep(0.8)
    typed("app store")
    time.sleep(0.5)
    key("Return")
    check(goes(SEARCH), "Control+J, app store, finds Get Software", "\n".join(focus_lines()[-3:]))

    check(manager.poll() is None, "Sona Manager is still running")
    stop(manager)

    # ----- a search while Sona Community's list doesn't come -----
    silent = socket.create_server(("127.0.0.1", 0))
    env["SONA_COMMUNITY_URL"] = f"http://127.0.0.1:{silent.getsockname()[1]}"
    n = len(focus_lines())
    manager = open_manager()
    check(wait(lambda: len(focus_lines()) > n and here() == SEARCH, 40), "Sona Manager opens again",
          last_focus())
    activate()
    typed("zz-test-mail")
    began = time.monotonic()
    key("Return")
    got = wait(lambda: here().startswith("zz-test-mail: "), 40)
    took = time.monotonic() - began
    check(got and took < 15, "a search doesn't wait long for a server that never answers",
          f"{took:.0f} seconds, {last_focus()}")
    shutil.rmtree(os.path.join(CACHE, "sona", "community"), ignore_errors=True)
    stop(manager)
    n = len(focus_lines())
    manager = open_manager("--tab", "community")
    check(wait(lambda: len(focus_lines()) > n and here().startswith("Community, "), 40),
          "sona gui --tab community opens on Community", last_focus())
    activate()
    before = len(log())
    key("Return")
    check(wait(lambda: "said: The list of community programs " in log()[before:], 35),
          "Community says so when its list doesn't come", log()[before:][-600:])
    errors = [line for line in log().splitlines() if "Traceback" in line]
    check(not errors, "no errors in Sona Manager's output", log()[-2500:])
finally:
    for p in reversed(started):
        stop(p)

if failures:
    print(f"{len(failures)} FAILED: " + "; ".join(failures))
    sys.exit(1)
print("Get Software page checks passed.")
