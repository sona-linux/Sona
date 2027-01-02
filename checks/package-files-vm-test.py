# checks/package-files-vm-test.py: package files in a whole Sona nobody sees,
# with Linda reading and only the keyboard: Enter on a .deb in Sona Files, the
# question, Enter to install it, yes to open it, its window, and Delete in
# Package Files. Then a program found and installed in Debian, Ubuntu and Arch Programs,
# and Debian's own speech engine, as a voice of the system that is measured.
# flake.nix says what the machine is made of.
#
# Installing takes Nix's downloads, so the machine needs the internet, which
# it doesn't have in "nix build" (that stops after the question). Run it so:
#     nix build .#sona-package-files-test.driver && ./result/bin/nixos-test-driver
# (Unset DISPLAY and WAYLAND_DISPLAY first, or a window opens. The machine has
# its programs from this computer's disk, with every file it read held open. When
# its log says "No more file descriptors available", raise the limit before:
#     sudo prlimit --pid $$ --nofile=1048576:1048576
# Its disk is made in $XDG_RUNTIME_DIR, which needs room for 10 GB: give it
# another folder when that one is in memory.)

import contextlib
import re
import time

LOG = "/home/sona/.local/state/linda/nvda.log"
DEBIAN = "https://deb.debian.org/debian/pool/main/s/speech-dispatcher/"


def person(command):
    return "sona-test-as " + "'" + command.replace("'", "'\\''") + "'"


def run(command, timeout=60):
    return machine.succeed(person(command), timeout=timeout)


def key(*keys):
    for k in keys:
        run(f"xdotool key --clearmodifiers {k}")
        time.sleep(0.5)


def front(title, timeout=60):
    """Wait until a window with this title has the keyboard."""
    end, now = time.time() + timeout, ""
    while time.time() < end:
        now = machine.execute(person("xdotool getactivewindow getwindowname"))[1].strip()
        if re.search(title, now):
            time.sleep(1)
            return
        time.sleep(0.5)
    machine.screenshot("not-in-front")
    raise AssertionError(f"no window {title} in front, but {now!r}")


def mark():
    return int(machine.succeed(f"stat -c %s {LOG} || echo 0").strip().splitlines()[-1])


def said(since, *words, timeout=60):
    end, text = time.time() + timeout, ""
    while time.time() < end:
        lines = machine.succeed(f"tail -c +{since + 1} {LOG} || true").splitlines()
        text = " | ".join(a or b for ln in lines if ln.startswith("Speaking [")
                          for a, b in re.findall(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"", ln))
        if text and all(w.lower() in text.lower() for w in words):
            print("Linda:", text[:1500])
            return text
        if "| Error | dialog |" in text:
            break
        time.sleep(1)
    machine.screenshot("not-said")
    raise AssertionError(f"Linda did not say {words}; she said: {text[-1500:]}")


problems: list[str] = []


@contextlib.contextmanager
def part(name):
    """A part of the test. When one fails, those after it are tried too."""
    try:
        with subtest(name):
            yield
    except Exception as e:  # noqa: BLE001
        problems.append(f"{name}: {e}")
        machine.screenshot(f"problem-{len(problems)}")
        machine.execute("pkill -u sona -f 'sona.* gui'")
        time.sleep(3)


start_all()
machine.wait_for_unit("multi-user.target")
machine.wait_for_x()
machine.wait_until_succeeds("pgrep -u sona -f 'bin/[.]?marco'", timeout=180)
machine.wait_until_succeeds(person("linda -k"), timeout=240)
machine.succeed("xauth merge /home/sona/.Xauthority")
machine.wait_for_window("Sona tour", timeout=240)
time.sleep(15)
key("Escape")
time.sleep(3)
machine.execute(person("linda --debug-logging") + " >/dev/null 2>&1 &")
machine.wait_until_succeeds(f"grep -q 'Speaking \\[' {LOG}", timeout=120)
time.sleep(5)
online = machine.execute("curl -fsS -m 20 -o /dev/null https://cache.nixos.org/nix-cache-info")[0] == 0
print("The internet is there." if online else "There is no internet: this stops after the question.")

run("mkdir -p ~/Downloads && cp /etc/space-game.deb ~/Downloads/ && chmod u+w ~/Downloads/space-game.deb")
with part("Enter on a .deb in Sona Files asks, and Linda reads it"):
    machine.execute(person("sona-files ~/Downloads") + " >/dev/null 2>&1 &")
    front("Downloads")
    m = mark()
    key("Home")
    time.sleep(1)
    m = mark()
    key("Return")
    said(m, "Install space-game 1.0 for your account?", "The file is a Debian or Ubuntu package",
         "Nobody at Sona has checked this file", "Install", timeout=90)

if not online:
    key("Escape")
else:
    with part("Enter installs it, and Linda says so"):
        m = mark()
        key("Return")
        said(m, "Getting space-game ready")
        said(m, "Installed space-game for your account. It is in the menu as Space Game.",
             "Open Space Game now?", timeout=1500)
    with part("It opens, and Linda reads its window"):
        m = mark()
        key("alt+y")
        front("Space Game", timeout=90)
        # Of the first GTK 4 window after the computer started, Linda may
        # say the title only, until a key is pressed.
        time.sleep(5)
        key("Tab")
        said(m, "This came out of a Debian package")
        key("Return")
    with part("It is in Package Files, and Delete removes it"):
        front("Sona Manager")
        run("test -x ~/.nix-profile/bin/space-game")
        m = mark()
        for _ in range(12):
            if "Programs from package files" in machine.succeed(f"tail -c +{m + 1} {LOG}"):
                break
            key("Tab")
            time.sleep(1)
        said(m, "space-game 1.0, from a Debian or Ubuntu package")
        m = mark()
        key("Delete")
        said(m, "Remove space-game from your account?")
        key("alt+y")
        said(m, "Removed space-game", timeout=120)
        key("Return")
        run("test ! -e ~/.nix-profile/bin/space-game")
        key("alt+F4")
        time.sleep(2)
    with part("A program of Debian is found in Sona Manager, installed and removed"):
        m = mark()
        machine.execute(person("sona gui --tab sources") + " >/dev/null 2>&1 &")
        said(m, "Debian, Ubuntu and Arch Programs")
        m = mark()
        key("Tab")
        said(m, "Search Debian, Ubuntu and Arch programs")
        key("c", "o", "w", "s", "a", "y", "Return")
        said(m, "Searching.", "cowsay: ", "from Debian", timeout=240)
        m = mark()
        key("Return")
        said(m, "Install cowsay", "It comes from Debian")
        key("Return")
        said(m, "Installed cowsay for your account.", timeout=900)
        # Away from the list and back: it says now that cowsay is installed.
        key("Return")
        time.sleep(2)
        m = mark()
        key("Tab", "shift+Tab")
        said(m, "cowsay, installed")
        print(run("~/.nix-profile/bin/cowsay hello from Debian"))
        m = mark()
        key("Delete")
        said(m, "Remove cowsay from your account?")
        key("alt+y")
        said(m, "Removed cowsay", timeout=120)
        key("Return")
        run("test ! -e ~/.nix-profile/bin/cowsay")
    with part("Debian's own speech engine is a voice of the system"):
        name = machine.succeed(f"curl -fsS {DEBIAN} | grep -o 'speech-dispatcher-espeak-ng_[^\"]*_amd64.deb' "
                               "| sort -V | tail -1").strip()
        run(f"curl -fsS -o ~/Downloads/{name} {DEBIAN}{name}")
        # Speech Dispatcher runs already, as for somebody who uses Orca.
        run("! spd-say -O | grep -x espeak-ng-2")
        print(run(f"sona package install --yes ~/Downloads/{name}", timeout=1500))
        # Sona's own espeak-ng stays, and this is a second one.
        print(run("spd-say -O"))
        run("spd-say -O | grep -x espeak-ng")
        run("spd-say -O | grep -x espeak-ng-2")
        machine.execute(person("timeout -s INT 40 parecord --device=@DEFAULT_MONITOR@ --file-format=wav "
                               "/tmp/voice.wav") + " >/dev/null 2>&1 &")
        machine.wait_for_file("/tmp/voice.wav", timeout=60)
        run("linda -q")
        time.sleep(3)
        began = time.time()
        run("spd-say -w -o espeak-ng-2 'This voice came out of a Debian package.'")
        took = time.time() - began
        machine.execute("pkill -INT -x parecord")
        machine.wait_until_fails("pgrep -x parecord", timeout=60)
        loud = float(machine.succeed("sona-test-loudness /tmp/voice.wav").strip() or 0)
        print(f"Loudness {loud}, {took:.1f} seconds for the sentence")
        assert loud > 0.002, f"the voice was not heard ({loud})"
        print(run("sona package remove speech-dispatcher-espeak-ng", timeout=120))
        # Sona's own voices still speak. (It takes them up again one by one.)
        machine.wait_until_succeeds(person("spd-say -O | grep -x openevv"), timeout=60)
        print(run("spd-say -O"))
        run("! spd-say -O | grep -x espeak-ng-2")
        run("spd-say -O | grep -x espeak-ng")

assert not problems, "\n".join(problems)
