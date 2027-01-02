# checks/askpass-window-test.py: the window in which ssh and git ask for a
# password (sona-askpass), read through the accessibility layer as a screen
# reader reads it, on a hidden display.
#
#     nix build -L .#checks.x86_64-linux.askpass-window
#
#     python3 checks/askpass-window-test.py SONA-ASKPASS XVFB XDOTOOL \
#         DBUS-DAEMON AT-SPI2-CORE WORK-FOLDER MARCO
#
# The real ssh-add and git start the window, as SSH_ASKPASS tells them to.
# Everything is private: a display, an accessibility bus and a session bus of
# its own. Nothing goes to a network: git only asks for a name and a password.

import faulthandler
import json
import os
import signal
import subprocess
import sys
import time


def parts_of(part):
    """This part of a window and all in it: role, name, whether the keyboard is
    in it, and text."""
    import pyatspi
    try:
        t = part.queryText()
        text = t.getText(0, t.characterCount)
    except NotImplementedError:
        text = ""
    here = part.getState().contains(pyatspi.STATE_FOCUSED)
    found = [(part.getRoleName(), part.name or "", here, text)]
    for child in part:
        found += parts_of(child)
    return found


def look():
    """Writes what window() gives."""
    import pyatspi
    for app in pyatspi.Registry.getDesktop(0):
        # Marco has a window of its own on the bus, without a name.
        if app and app.name != "marco":
            for frame in app:
                # GTK says "frame" of a dialog too, and this beside it: what Linda goes by.
                kind = (frame.get_attributes() or {}).get("window-type") or frame.getRoleName()
                print(json.dumps((frame.name, kind, parts_of(frame))))
                return
    print("null")


if sys.argv[1:] == ["look"]:
    look()
    sys.exit()


PROGRAM, XVFB, XDOTOOL, DBUS, ATSPI, WORK, MARCO = sys.argv[1:8]
SECRET = "pw-Secret-4711"
os.makedirs(WORK, exist_ok=True)
failures, children = [], []


def check(what, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + what + ("" if ok else f"\n      {detail}"), flush=True)
    if not ok:
        failures.append(what)


def start(cmd, **kw):
    p = subprocess.Popen(cmd, **kw)
    children.append(p)
    return p


r, w = os.pipe()
start([XVFB, "-displayfd", str(w), "-screen", "0", "1280x900x24", "-nolisten", "tcp"],
      pass_fds=(w,), stderr=subprocess.DEVNULL)
os.close(w)
number = b""
while not number.endswith(b"\n"):
    number += os.read(r, 16)
os.environ["DISPLAY"] = ":" + number.decode().strip()
bus = os.path.join(WORK, "a11y")
start([DBUS, "--config-file", os.path.join(ATSPI, "share/defaults/at-spi2/accessibility.conf"),
       "--address", f"unix:path={bus}", "--nofork", "--nopidfile"])
for _ in range(100):
    if os.path.exists(bus):
        break
    time.sleep(0.1)
os.environ["AT_SPI_BUS_ADDRESS"] = f"unix:path={bus}"
start([os.path.join(ATSPI, "libexec", "at-spi2-registryd")], stderr=subprocess.DEVNULL)
start([MARCO, "--no-composite", "--replace"], env=dict(os.environ, GSETTINGS_BACKEND="memory"),
      stderr=subprocess.DEVNULL)
time.sleep(1)

# The program as SSH_ASKPASS names it: a file that can be run.
askpass = os.path.join(WORK, "askpass")
with open(askpass, "w") as f:
    f.write(f'#!/bin/sh\nexec "{sys.executable}" "{PROGRAM}" "$@"\n')
os.chmod(askpass, 0o755)
os.environ.update(SSH_ASKPASS=askpass, HOME=WORK, GIT_CONFIG_NOSYSTEM="1")
for name in ("GIT_ASKPASS", "SSH_ASKPASS_PROMPT"):
    os.environ.pop(name, None)


def window():
    """The window on the accessibility bus: its title, kind and parts; or None.
    Each look is a process of its own, which remembers nothing of the last one
    and cannot hold up this one."""
    try:
        out = subprocess.run([sys.executable, __file__, "look"], capture_output=True,
                             text=True, timeout=10, check=False)
    except subprocess.TimeoutExpired:
        print("      (a look at the window took too long)", flush=True)
        return None
    if out.returncode:  # the window closed in the middle
        print("      (a look at the window failed:", out.stderr.strip()[-200:] + ")", flush=True)
        return None
    return json.loads(out.stdout)


def until(what, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        got = what()
        if got:
            return got
        time.sleep(0.1)
    return None


def focused(seen):
    return next(((role, name) for role, name, here, _t in seen[2] if here), None)


def opened(title, *words):
    """Waits for the window with this title, and for the keyboard to be in it."""
    seen = until(lambda: (s := window()) and s[0] == title and focused(s) and s)
    check(f"a window comes up: {title}", bool(seen), f"on the bus: {window()}")
    if not seen:
        return None
    check("  it is a dialog", seen[1] == "dialog", seen[1])
    names = " | ".join(name for _r, name, _s, _t in seen[2])
    for word in words:
        check(f"  it says: {word}", word in names, names)
    active = subprocess.run([XDOTOOL, "getactivewindow", "getwindowname"],
                            capture_output=True, text=True, timeout=30, check=False).stdout.strip()
    check("  the window manager has it in front", active == title, active)
    return seen


def press(*keys):
    subprocess.run([XDOTOOL, "key", "--delay", "60", *keys], check=True, timeout=30)


def write(text):
    subprocess.run([XDOTOOL, "type", "--delay", "60", text], check=True, timeout=30)


def ask(cmd, **kw):
    return start(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                 text=True, start_new_session=True, **kw)


def result(process, text=None):
    try:
        out, err = process.communicate(text, timeout=20)
    except subprocess.TimeoutExpired:
        # With the window that it started, which holds its output open.
        os.killpg(process.pid, signal.SIGKILL)
        try:
            out, err = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out = err = ""
        err += " (it did not end by itself)"
    return process.returncode, out, err


# If it hangs, it says where and ends, whatever it is waiting for.
faulthandler.dump_traceback_later(600, exit=True)
try:
    print("ssh-add, with a key that has a passphrase:")
    key = os.path.join(WORK, "key")
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", SECRET, "-f", key], check=True)
    agent = os.path.join(WORK, "agent")
    start(["ssh-agent", "-D", "-a", agent], stdout=subprocess.DEVNULL)
    until(lambda: os.path.exists(agent))
    os.environ["SSH_AUTH_SOCK"] = agent
    p = ask(["ssh-add", key])
    seen = opened("Passphrase needed", f"Enter passphrase for {key}", "Show passphrase")
    if seen:
        check("  the keyboard is in the hidden field",
              focused(seen) == ("password text", "Passphrase"), focused(seen))
        write("wrong")
        press("Return")
        seen = until(lambda: (s := window()) and "Bad passphrase" in str(s[2]) and focused(s) and s)
        check("  after a wrong one it asks again", bool(seen), window())
        write(SECRET)
        seen = window()
        check("  what is typed is not in what a screen reader gets",
              seen and SECRET not in str([(n, t) for _r, n, _s, t in seen[2]]), "it is")
        press("Return")
    code, out, err = result(p)
    check("  ssh-add has the key", code == 0 and "Identity added" in out + err, (code, out, err))

    print("git, which needs a name and a password:")
    p = ask(["git", "credential", "fill"])
    p.stdin.write("protocol=https\nhost=example.org\n\n")
    p.stdin.flush()
    seen = opened("Name needed", "Username for https://example.org")
    if seen:
        check("  the keyboard is in the field", focused(seen) == ("text", "Name"), focused(seen))
        write("someone")
        seen = window()
        check("  a name can be read as it is typed",
              seen and any(t == "someone" for _r, _n, _s, t in seen[2]), seen)
        press("Return")
    if opened("Password needed", "Password for https://someone@example.org"):
        write(SECRET)
        press("Return")
    code, out, err = result(p)
    check("  git has both", code == 0 and "username=someone" in out and f"password={SECRET}" in out,
          (code, err))

    print("the window alone:")
    p = ask([askpass, "chase@server's password: "])
    if opened("Password needed", "chase@server's password"):
        press("Escape")
    code, out, err = result(p)
    check("  Escape: nothing is answered, and the program hears of it",
          (code, out) == (1, ""), (code, out, err))
    p = ask([askpass, "Are you sure you want to continue connecting (yes/no/[fingerprint])? "])
    seen = opened("Question", "Are you sure you want to continue connecting")
    if seen:
        check("  yes or no is not hidden", focused(seen) == ("text", "Answer"), focused(seen))
        write("yes")
        press("Return")
    check("  the answer is given", result(p)[:2] == (0, "yes\n"))
    for keys, wanted in ((["alt+y"], 0), (["alt+n"], 1), (["Return"], 0)):
        p = ask([askpass, "Allow use of key?"], env=dict(os.environ, SSH_ASKPASS_PROMPT="confirm"))
        if opened("Question", "Allow use of key?", "Yes", "No"):
            press(*keys)
        code, out, err = result(p)
        check(f"  {keys[0]} ends with {wanted}", code == wanted, (code, out, err))
    p = ask([askpass, "Confirm user presence for key"],
            env=dict(os.environ, SSH_ASKPASS_PROMPT="none"))
    opened("Message", "Confirm user presence for key", "Close")
    p.send_signal(signal.SIGTERM)
    p.wait(10)
    check("  ssh can close a message itself", until(lambda: window() is None))
    p = ask([askpass, "Password: "], env={k: v for k, v in os.environ.items() if k != "DISPLAY"})
    code, out, err = result(p)
    check("  without a screen it gives up, and git asks in the terminal",
          code == 1 and "no screen" in err, (code, out, err))
finally:
    for p in reversed(children):
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()

print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
