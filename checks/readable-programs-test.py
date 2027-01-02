# checks/readable-programs-test.py: programs that were started before the screen
# reader, in a virtual machine nobody sees, with Linda.
#
# Programs made with Chromium or Electron (web browsers, Discord, VSCodium and
# many more) ask once, as they start, whether anything wants to read them. If
# not, they stay silent until they are started again. So a program that starts
# at login beside Linda, or while no screen reader runs, has to be told another
# way: by the settings in sona.nix (ACCESSIBILITY_ENABLED and its Qt sister).
#
# A small Electron program with one button stands in for them all. Linda must
# speak the button (her log, "Speaking [...]").
#
#     nix build -L .#sona-readable-programs-test
#
# Every step is tried even when one before it failed; the test fails at the end
# if anything did.

import datetime
import re
import time

LOG = "/home/sona/.local/state/linda/nvda.log"
NAMES = ("ACCESSIBILITY_ENABLED", "QT_LINUX_ACCESSIBILITY_ALWAYS_ON")
RESULTS = []


def secs(n):
    return datetime.timedelta(seconds=n)


def person(command):
    return "sona-test-as " + "'" + command.replace("'", "'\\''") + "'"


def background(command):
    machine.execute(person(command) + " >/dev/null 2>&1 &")


def answer(command):
    return machine.execute(command + " || true")[1].strip()


def spoken(start):
    said = []
    for line in answer(f"tail -c +{start + 1} {LOG}").splitlines():
        if line.startswith("Speaking ["):
            said.extend(re.findall(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"", line))
    return " | ".join(a or b for a, b in said if not re.fullmatch(r"[a-z]{2,3}_[A-Z]{2}", a or b))


def result(name, good, detail):
    RESULTS.append((name, good, detail))
    print(f"{'PASS' if good else 'FAIL'} {name}: {detail}", flush=True)


def accessibility_on():
    return "true" in answer(person(
        "busctl --user get-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled"))


def wait(what, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if what():
            return True
        time.sleep(0.5)
    return False


def session():
    return answer("pgrep -o -u sona -f 'bin/[.]?sona-session'")


def from_the_desktop(command):
    """Starts a program with exactly the environment Sona's desktop gives its programs."""
    machine.execute(
        "setpriv --reuid=sona --regid=$(id -g sona) --init-groups "
        f"xargs -0 -a /proc/{session()}/environ sh -c 'cd; exec env -i \"$@\" {command}' sh >/dev/null 2>&1 &")


def has_settings(environment):
    return [n for n in NAMES if f"{n}=1" not in environment.split()]


def reads(name, title):
    """Goes to the window; Linda must say its button."""
    there = wait(lambda: answer(person(f"xdotool search --onlyvisible --name '^{title}$'")), 60)
    start = int(answer(f"stat -c %s {LOG}") or 0)
    answer(person(f"xdotool search --onlyvisible --name '^{title}$' windowactivate --sync"))
    time.sleep(2)
    for k in ("tab", "tab", "shift-tab", "tab"):
        machine.send_key(k, log=False)
        time.sleep(1.5)
    said = spoken(start)
    result(name, there and "Send it" in said, f"window: {there}. Linda: {said[:300] or 'nothing'}")


start_all()
machine.wait_for_unit("multi-user.target")
machine.wait_for_x()
machine.wait_until_succeeds("pgrep -u sona -f 'bin/[.]?sona-session'", timeout=secs(180))
machine.wait_until_succeeds(person("linda -k"), timeout=secs(240))
machine.wait_for_file("/home/sona/.Xauthority")
machine.succeed("xauth merge /home/sona/.Xauthority")
machine.wait_for_window("Sona tour", timeout=secs(240))
time.sleep(12)
machine.send_key("esc")
time.sleep(3)

# What the desktop gives its programs, and what systemd and the message bus
# give those they start.
for who, environment in (
        ("the desktop's programs", answer(f"tr '\\0' '\\n' < /proc/{session()}/environ")),
        ("programs that systemd starts", answer(person("systemctl --user show-environment")))):
    missing = has_settings(environment)
    result(f"The two settings reach {who}", not missing, f"missing: {', '.join(missing) or 'none'}")

# A program opened while no screen reader runs.
answer(person("linda -q"))
off = wait(lambda: not accessibility_on(), 30)
result("With Linda gone, the computer says nothing wants to read programs", off,
       f"IsEnabled {accessibility_on()}")
from_the_desktop("sona-test-news Later")
machine.wait_until_succeeds(person("xdotool search --onlyvisible --name '^Later$'"), timeout=secs(90))
time.sleep(5)

# Linda comes back, and writes down what she says.
background("linda --debug-logging")
machine.wait_until_succeeds(f"grep -q 'Speaking \\[' {LOG}", timeout=secs(120))
time.sleep(8)
reads("Linda reads a program opened while no screen reader ran", "Later")
reads("Linda reads a program that started at login, beside her", "At login")
told = [ln for ln in answer(f"cat {LOG}").splitlines() if "started before" in ln]
result("Linda does not ask to start anything again", not told, " / ".join(told)[:300] or "she does not")

print("\n===== Programs started before the screen reader =====")
for name, good, detail in RESULTS:
    print(("PASS " if good else "FAIL ") + name + (f": {detail}" if detail else ""))
failed = [name for name, good, _ in RESULTS if not good]
print(f"{len(RESULTS) - len(failed)} passed, {len(failed)} failed")
if failed:
    raise Exception("Failed: " + "; ".join(failed))
