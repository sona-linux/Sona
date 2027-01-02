# checks/files-servers-test.py: Sona Files with real servers, in a whole Sona
# nobody sees, with Linda reading: FTP, FTPS and SFTP on the machine itself.
# For each: connect with the password asked for, read a folder, copy a file
# from it and one to it, and delete one there (which asks). Run it with:
#     nix build -L .#sona-files-servers-test
# (Unset DISPLAY and WAYLAND_DISPLAY first, or a window opens.)

import re
import time

LOG = "/home/sona/.local/state/linda/nvda.log"


def person(command):
    return "sona-test-as " + "'" + command.replace("'", "'\\''") + "'"


def run(command, timeout=60):
    return machine.succeed(person(command), timeout=timeout)


def key(*keys):
    for k in keys:
        run(f"xdotool key --clearmodifiers {k}")
        time.sleep(0.5)


def type_it(text):
    run(f"xdotool type --delay 60 '{text}'")
    time.sleep(0.3)


def front(title, timeout=40):
    """Wait until a window with this title has the keyboard."""
    end = time.time() + timeout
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


def said(since, *words, timeout=40):
    end, text = time.time() + timeout, ""
    while time.time() < end:
        lines = machine.succeed(f"tail -c +{since + 1} {LOG} || true").splitlines()
        text = " | ".join(a or b for ln in lines if ln.startswith("Speaking [")
                          for a, b in re.findall(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"", ln))
        if text and all(w.lower() in text.lower() for w in words):
            return text
        time.sleep(1)
    machine.screenshot("not-said")
    raise AssertionError(f"Linda did not say {words}; she said: {text[-900:]}")


machine.start()
machine.wait_for_unit("multi-user.target")
machine.wait_for_unit("test-ftp.service")
machine.wait_for_open_port(2121)
machine.wait_for_open_port(2122)
machine.wait_for_open_port(22)
machine.wait_for_x()
machine.wait_until_succeeds(person("linda -k"), timeout=240)
machine.wait_for_file("/home/sona/.Xauthority")
machine.succeed("xauth merge /home/sona/.Xauthority")
machine.wait_for_window("Sona tour", timeout=240)
time.sleep(15)
key("Escape")
# From here on Linda writes down what she says.
run("linda -q")
machine.wait_until_fails(person("linda -k"), timeout=60)
machine.execute(person("linda --debug-logging") + " >/dev/null 2>&1 &")
machine.wait_until_succeeds(person("linda -k"), timeout=90)
time.sleep(8)
run("echo mine > /home/sona/mine.txt")

failures = []
for kind, downs, host, port in (("ftp", 2, "127.0.0.1", 2121), ("ftps", 1, "localhost", 2122), ("sftp", 0, "localhost", 22)):
    with subtest(kind):
        folder = "/srv/files" if kind == "sftp" else ""
        machine.succeed("rm -rf /srv/files/*; mkdir -p /srv/files/Songs; echo tune > /srv/files/Songs/one.mp3; "
                        "echo bye > /srv/files/Songs/two.mp3; chown -R guest1: /srv/files; rm -f /home/sona/Desktop/one.mp3")
        machine.execute(person("setsid -f sona-files >/dev/null 2>&1"))
        front("^Your home folder - Files$")
        key("alt+g", "s", "c")
        front("^Connect to a server$")
        key("alt+k", *["Down"] * downs, "alt+a")
        type_it(f"{host}:{port}")
        key("alt+f")
        type_it(folder + "/Songs")
        key("alt+u")
        type_it("guest1")
        key("alt+n")
        type_it(f"My {kind} box")
        since = mark()
        key("Return")
        if kind == "ftp":
            front("^Not protected$")
            said(since, "others on the way can read them")
            key("alt+c")
        # GTK's own questions: is this the right computer (a key or a
        # certificate seen for the first time), and the password.
        for _ in range(4):
            time.sleep(4)
            now = machine.execute(person("xdotool getactivewindow getwindowname"))[1].strip()
            print(f"{kind}: in front now: {now!r}; Linda: {said(since)[-300:]!r}")
            if re.search("^Songs - Files$", now):
                break
            heard = said(since).lower()
            if "password" in heard.rsplit("|", 12)[-1] or "password" in heard[-400:]:
                type_it("plum-jam-7")
                key("Return")
            else:
                machine.screenshot(f"{kind}-question")
                key("Tab", "Return")
        front("^Songs - Files$")
        said(since, "Songs", "one.mp3")
        machine.screenshot(f"{kind}-folder")

        since = mark()
        key("Home", "ctrl+c")
        said(since, "one.mp3 copied")
        key("alt+Home", "Home", "Return")      # the first line is Desktop
        front("^Desktop - Files$")
        since = mark()
        key("ctrl+v")
        said(since, "Copied one.mp3 to Desktop")
        assert machine.succeed("cat /home/sona/Desktop/one.mp3").strip() == "tune"

        key("alt+Home")
        since = mark()
        type_it("mine")
        key("ctrl+c")
        said(since, "mine.txt copied")
        since = mark()
        key("alt+g", "s", "m")           # My ... box, kept in the Go menu
        front("^Songs - Files$")
        key("ctrl+v")
        said(since, "to Songs")
        machine.wait_until_succeeds("test \"$(cat /srv/files/Songs/mine.txt)\" = mine", timeout=20)

        since = mark()
        key("Home")
        type_it("two")
        key("Delete")
        front("^Delete from the server$")
        said(since, "has no trash")
        key("alt+d")
        front("^Songs - Files$")
        said(since, "Deleted two.mp3")
        machine.fail("test -e /srv/files/Songs/two.mp3")

        since = mark()
        key("alt+g", "s", "d")
        said(since, "Disconnected from")
        front("^Your home folder - Files$")
        key("ctrl+w")
        run("rm -f ~/.config/sona/servers.json")
        time.sleep(2)
print("all passed")
