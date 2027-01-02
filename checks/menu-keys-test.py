#!/usr/bin/env python3
"""checks/menu-keys-test.py: Shift+F10 and the Applications key open an
entry's own menu in the Main Menu (sona-tools/sona-menu), typed with the
keyboard on a hidden display that has Sona's own keyboard map.

Sona's map (sonaXkb in sona.nix) turns Shift+F10 into the Menu key, and the
program sees it with Shift still held. A display with the usual map sends F10
instead, so a test on one passes while the key does nothing on a Sona
computer.

Each key is pressed on a made-up program, in the classic menu and in the
search list; then O (Open), which only the entry's own menu has, must start
the program. It is also pressed on Programs itself, where G (New group) must
open its window, and on the group Games, where R (Rename group) must.

    dbus-run-session -- PYTHON checks/menu-keys-test.py SONA XVFB XDOTOOL XKBCOMP XKBDIR WORK

It is the menu-keys check (flake.nix), which runs it in Nix's sandbox:
    nix build -L .#checks.x86_64-linux.menu-keys
"""

import os
import signal
import shutil
import subprocess
import sys
import time

SONA, XVFB, XDOTOOL, XKBCOMP, XKBDIR, WORK = sys.argv[1:7]
MENU = os.path.join(SONA, "sona-tools", "sona-menu")
BIN, HOME, RUN = (os.path.join(WORK, n) for n in ("bin", "home", "run"))
APPS = os.path.join(WORK, "share", "applications")
for folder in (BIN, HOME, RUN, APPS):
    os.makedirs(folder, exist_ok=True)
os.chmod(RUN, 0o700)
STARTED = os.path.join(WORK, "started")

# The Applications key of a PC keyboard, by its number: asked for "Menu",
# xdotool could press Shift+F10 instead, which gives the same symbol here.
KEYS = (("Shift+F10", "shift+F10"), ("the Applications key", "135"), ("Shift+Enter", "shift+Return"))

spd_say = os.path.join(BIN, "spd-say")
with open(spd_say, "w") as f:
    f.write(f"#!{sys.executable}\n# SONA-STANDIN\n")
os.chmod(spd_say, 0o755)
game = os.path.join(WORK, "space-game")
with open(game, "w") as f:
    f.write(f"#!{sys.executable}\nopen({STARTED!r}, 'a').write('started\\n')\n")
os.chmod(game, 0o755)
with open(os.path.join(APPS, "space-game.desktop"), "w") as f:
    f.write("[Desktop Entry]\nType=Application\nName=Space Game\nComment=A game\n"
            f"Exec={game}\nCategories=Game;\nActions=practice;\n\n"
            f"[Desktop Action practice]\nName=Practice Flight\nExec={game}\n")
# A terminal that writes down where it was opened.
with open(os.path.join(BIN, "mate-terminal"), "w") as f:
    f.write(f"#!{sys.executable}\nimport sys\nopen({STARTED!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n")
os.chmod(os.path.join(BIN, "mate-terminal"), 0o755)
os.makedirs(os.path.join(HOME, "Music"), exist_ok=True)

PATH = BIN + ":" + os.path.dirname(sys.executable)
if shutil.which("spd-say", path=PATH) != spd_say:
    sys.exit("spd-say is not the stand-in, so the test does not start.")

failures = []
started = []


def check(ok, what, detail=""):
    print(("ok   " if ok else "FAIL ") + what + (f" ({detail})" if detail and not ok else ""),
          flush=True)
    if not ok:
        failures.append(what)


def read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def wait(test, seconds=15.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = test()
        if got:
            return got
        time.sleep(0.2)
    return test()


def stop(p):
    if p.poll() is None:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


try:
    read_fd, write_fd = os.pipe()
    xvfb = subprocess.Popen([XVFB, "-displayfd", str(write_fd), "-screen", "0", "1280x900x24",
                             "-nolisten", "tcp", "-xkbdir", XKBDIR], pass_fds=(write_fd,),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    started.append(xvfb)
    os.close(write_fd)
    number = os.read(read_fd, 32).decode().strip()
    os.close(read_fd)
    # Inside Nix's sandbox Xvfb often gets :0, which there is the sandbox's
    # own (LESSONS.md, section 4); anywhere else never :0.
    assert number.isdigit() and (number != "0" or os.environ.get("NIX_BUILD_TOP")), number
    display = f":{number}"

    keymap = subprocess.run([XKBCOMP, "-w0", display, "-"], capture_output=True, text=True).stdout
    check("SONA_SHIFT_F10_MENU" in keymap, "the hidden display has Sona's keyboard map")

    def xdo(*args):
        subprocess.run([XDOTOOL, *args], env={"DISPLAY": display}, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.4)

    env = {"PATH": PATH, "HOME": HOME, "XDG_RUNTIME_DIR": RUN, "DISPLAY": display,
           "XDG_CONFIG_HOME": os.path.join(HOME, ".config"),
           "XDG_DATA_HOME": os.path.join(HOME, ".local", "share"),
           "XDG_DATA_DIRS": os.path.join(WORK, "share") + ":" + os.environ.get("XDG_DATA_DIRS", ""),
           "DBUS_SESSION_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"],
           "GI_TYPELIB_PATH": os.environ.get("GI_TYPELIB_PATH", ""),
           "NO_AT_BRIDGE": "1", "GDK_BACKEND": "x11", "GSETTINGS_BACKEND": "memory",
           "LANG": "C.UTF-8", "XDG_CURRENT_DESKTOP": "Sona"}

    def window(name):
        return bool(subprocess.run([XDOTOOL, "search", "--onlyvisible", "--name", name],
                                   env={"DISPLAY": display}, capture_output=True,
                                   text=True).stdout.split())

    def game_started():
        return read(STARTED) == "started\n"

    def try_key(args, go, key, letter="o", worked=game_started):
        """Open the menu, go to an entry, press key (None: no key) and then
        the letter of a line in the entry's own menu. Says whether that line
        did its work."""
        open(STARTED, "w").close()
        menu = subprocess.Popen([sys.executable, "-I", "-B", MENU, *args], env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=open(os.path.join(WORK, "menu.log"), "a"))
        started.append(menu)
        wid = wait(lambda: subprocess.run([XDOTOOL, "search", "--onlyvisible", "--name",
                                           "Sona Main Menu"], env={"DISPLAY": display},
                                          capture_output=True, text=True).stdout.split(), 30)
        if wid:
            xdo("windowfocus", "--sync", wid[-1])
        time.sleep(1.5)
        go()
        if key is not None:
            xdo("key", key)
            time.sleep(1)
        xdo("key", letter)
        opened = wait(worked, 3)
        stop(menu)
        return opened

    def classic():
        # Programs, Games, Space Game.
        xdo("key", "Right")
        xdo("key", "Right")

    def search():
        xdo("type", "--delay", "40", "space game")
        time.sleep(1.5)
        xdo("key", "Down")

    for where, args, to_program in (("the classic menu", [], classic),
                                    ("the search list", ["--search"], search)):
        # O alone must do nothing, or the checks below would prove nothing.
        check(not try_key(args, to_program, None), f"in {where}, O alone starts nothing")
        for name, key in KEYS:
            check(try_key(args, to_program, key),
                  f"in {where}, {name} opens the program's own menu, and O there opens it")

    # What the program offers itself (Practice Flight: P), and a place.
    check(not try_key([], classic, None, "p"), "on a program, P alone starts nothing")
    check(try_key([], classic, "shift+F10", "p"),
          "a program's own action (Practice Flight) is in its menu, and starts")

    def music():
        # Programs, Settings, Places; in it Home Folder, then the one folder there is.
        for name in ("Down", "Down", "Right", "Down"):
            xdo("key", name)

    check(try_key([], music, "shift+F10", "t",
                  lambda: read(STARTED) == f"--working-directory={HOME}/Music\n"),
          "Places, Music: Terminal here opens one in that folder",
          read(STARTED) + subprocess.run([sys.executable, "-I", "-B", MENU, "--places"], env=env,
                                         capture_output=True, text=True).stdout)

    # The folders of the menu: Programs, and a group in it.
    for what, go, letter, title in (
            ("Programs", lambda: None, "g", "^New group$"),
            ("the group Games", lambda: xdo("key", "Right"), "r", "^Rename the group Games$")):
        def asked(title=title):
            return window(title)
        check(not try_key([], go, None, letter, asked), f"on {what}, {letter.upper()} alone asks nothing")
        for name, key in KEYS:
            check(try_key([], go, key, letter, asked),
                  f"on {what}, {name} opens its own menu, and {letter.upper()} there works")
finally:
    for p in reversed(started):
        stop(p)

if failures:
    print("\nThe menu's own messages:\n" + read(os.path.join(WORK, "menu.log"))[-3000:])
print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
