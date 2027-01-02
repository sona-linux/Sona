# checks/cloud-place-test.py: tests where a cloud account shows up on this
# computer and how it works there (sona-tools/sona_cloud.py, and Cloud
# Storage in sona-tools/sona), against a stand-in rclone.
#
#     python3 checks/cloud-place-test.py [FOLDER]
#
# FOLDER is the Sona folder (this one if left out). It needs Python, and
# bwrap (bubblewrap): the test runs itself again in a private view of the
# files, where it may open and close made-up drives. Each is a piece of
# memory (tmpfs) that says it comes from a made-up device, with a made-up
# list of UUIDs. No real drive, account, rclone, service or home folder is
# used. The folders are opened and closed by the real kernel, as on a real
# computer; the stand-in rclone opens an empty piece of memory too.
#
# What it proves: an account without a choice is handled as before, call for
# call; each way of working gives rclone the right options; each folder that
# can't be used is refused in plain words; an account whose drive is away
# waits, makes and opens nothing on the computer's own disk, and opens by
# itself when the drive comes, also in another place; another drive is not
# taken for it; it lets go when the drive is about to be removed, and comes
# back if the drive stays; changing there and back leaves nothing behind;
# what doesn't work is put back; removing an account deletes nobody's files.

import atexit
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

TOP = os.path.abspath(sys.argv[1] if len(sys.argv) > 1
                      else os.path.join(os.path.dirname(__file__), ".."))

if os.environ.get("CLOUD_PLACE_TEST") != "inside":
    # A private /run, /media and /tmp for the made-up drives, and the right
    # to open and close folders in this view only.
    bwrap = shutil.which("bwrap")
    if not bwrap:
        sys.exit("bwrap (bubblewrap) is needed for this test.")
    sys.exit(subprocess.run(
        [bwrap, "--dev-bind", "/", "/", "--tmpfs", "/run", "--tmpfs", "/tmp",
         # No home folder of anybody is there to be seen.
         *(["--tmpfs", "/home"] if os.path.isdir("/home") else []),
         "--ro-bind", TOP, "/tmp/sona", "--ro-bind", os.path.abspath(__file__), "/tmp/test.py",
         "--dir", "/run/media/tester", "--unshare-user", "--unshare-pid", "--proc", "/proc",
         "--cap-add", "CAP_SYS_ADMIN", "--die-with-parent",
         "--setenv", "CLOUD_PLACE_TEST", "inside", "--setenv", "TMPDIR", "/tmp",
         sys.executable, "/tmp/test.py", "/tmp/sona"]).returncode)

scratch = tempfile.mkdtemp(prefix="cp-", dir="/tmp")
atexit.register(shutil.rmtree, scratch, ignore_errors=True)
HOME = os.path.join(scratch, "home")
BIN = os.path.join(scratch, "bin")
LOG = os.path.join(scratch, "calls.log")
RUN = os.path.join(scratch, "run")
DISKS = os.path.join(scratch, "by-uuid")
MEDIA = "/run/media/tester"
for d in (HOME, BIN, RUN, DISKS):
    os.makedirs(d)
os.environ.update(HOME=HOME, XDG_CONFIG_HOME=os.path.join(HOME, ".config"), USER="tester",
                  XDG_STATE_HOME=os.path.join(HOME, ".local/state"),
                  XDG_CACHE_HOME=os.path.join(HOME, ".cache"), XDG_RUNTIME_DIR=RUN,
                  DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent",
                  SONA_CLOUD_DISKS=DISKS, SONA_CLOUD_REST="4", STANDIN_LOG=LOG,
                  PATH=BIN + os.pathsep + os.environ.get("PATH", ""))
for k in ("RCLONE_CONFIG", "NOTIFY_SOCKET", "SONA_CLOUD_FOLDER"):
    os.environ.pop(k, None)
# Opening and closing folders, asked of the kernel itself: the commands mount
# and umount want to know more about the computer than Nix's sandbox has.
KERNEL = r'''
import ctypes, os
libc = ctypes.CDLL(None, use_errno=True)
def open_memory(source, folder):
    """Open an empty piece of memory at a folder."""
    if libc.mount(source.encode(), os.fsencode(folder), b"tmpfs", 0, None):
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()), folder)
def close_folder(folder, in_use=False):
    """Close what is open at a folder. "" if that worked, or why not."""
    if libc.umount2(os.fsencode(folder), 2 if in_use else 0):
        return os.strerror(ctypes.get_errno())
    return ""
'''
kernel = {}
exec(KERNEL, kernel)
open_memory, close_folder = kernel["open_memory"], kernel["close_folder"]

HEAD = r'''#!PYTHON
# SONA-STANDIN
import configparser, json, os, signal, subprocess, sys, time
home = os.environ["HOME"]
name = os.path.basename(sys.argv[0])
a = sys.argv[1:]
with open(os.environ["STANDIN_LOG"], "a") as f:
    f.write(json.dumps([name] + a) + "\n")
''' + KERNEL
RCLONE = HEAD + r'''
# A stand-in for rclone. "rclone mount" opens an empty piece of memory in the
# folder, and ends when it is closed, as the real one does.
path = os.path.join(home, ".config", "rclone", "rclone.conf")
def load():
    c = configparser.RawConfigParser(delimiters=("=",))
    c.optionxform = str
    c.read(path)
    return c
def save(c):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        c.write(f)
def there(folder):
    with open("/proc/self/mountinfo") as f:
        return any(line.split(" ")[4] == folder.replace(" ", "\\040") for line in f)
if a[:2] == ["listremotes", "--long"]:
    c = load()
    for n in c.sections():
        print(f"{n}: {c[n]['type']}")
elif a[:2] == ["config", "dump"]:
    c = load()
    print(json.dumps({n: dict(c[n]) for n in c.sections()}))
elif a[:2] == ["config", "create"]:
    c = load()
    c[a[2]] = {"type": a[3]}
    for kv in a[4:]:
        k, v = kv.split("=", 1)
        c[a[2]][k] = v
    save(c)
elif a[:2] == ["config", "delete"]:
    c = load()
    c.remove_section(a[2])
    save(c)
elif a[:1] == ["lsf"]:
    print("a-file")
elif a[:1] == ["mount"]:
    if os.path.exists(os.path.join(home, "no-internet")):
        sys.exit("stand-in rclone: no internet")
    if os.environ.get("NOTIFY_SOCKET"):
        sys.exit("stand-in rclone: it must not tell systemd anything")
    folder = a[2]
    if os.listdir(folder):
        sys.exit("stand-in rclone: not empty")
    source = a[a.index("--devname") + 1]
    def end(*_):
        subprocess.run(["fusermount3", "-uz", folder])
        sys.exit(0)
    signal.signal(signal.SIGTERM, end)
    open_memory(source, folder)
    while there(folder):
        time.sleep(0.05)
else:
    sys.exit(f"stand-in rclone: not expected: {a}")
'''
FUSERMOUNT = HEAD + r'''
# A stand-in for fusermount3: -u closes a folder, -uz also one in use.
wrong = close_folder(a[1], "z" in a[0])
if wrong:
    sys.exit(f"stand-in fusermount3 {a}: {wrong}")
'''
BUSCTL = HEAD + r'''
# A stand-in for busctl: says what is written into the file "bus".
bus = os.path.join(os.path.dirname(os.environ["STANDIN_LOG"]), "bus")
open(bus, "a").close()
with open(bus) as f:
    f.seek(0, 2)
    while True:
        line = f.readline()
        if line:
            print(line, end="", flush=True)
        else:
            time.sleep(0.02)
'''
SYSTEMCTL = HEAD + r'''
# A stand-in for "systemctl --user", which runs the service of a cloud
# account with a choice as home.nix says: start comes back when it is ready.
import re, socket
run = os.environ["XDG_RUNTIME_DIR"]
args = [x for x in a if not x.startswith("--")]
if args[0] not in ("start", "stop"):
    sys.exit(0)
unit = args[1]
if args[0] == "start" and os.environ.get("STANDIN_START_FAILS", "no such") in unit:
    sys.exit("Job for " + unit + " failed.")
m = re.fullmatch(r"sona-cloud-place@(.*)\.service", unit)
if not m:
    sys.exit(0)
pid_file = os.path.join(run, m.group(1) + ".pid")
def alive():
    try:
        pid = int(open(pid_file).read())
        with open(f"/proc/{pid}/stat") as f:
            return pid if f.read().rsplit(")", 1)[1].split()[0] != "Z" else None
    except (OSError, ValueError):
        return None
if args[0] == "stop":
    pid = alive()
    if pid:
        os.kill(pid, signal.SIGTERM)
        while alive():
            time.sleep(0.02)
    sys.exit(0)
if alive():
    sys.exit(0)
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
address = os.path.join(run, "n%d" % os.getpid())
s.bind(address)
s.settimeout(0.1)
with open(os.path.join(run, "journal"), "a") as journal:
    p = subprocess.Popen([sys.executable, os.environ["SONA_CLOUD_PY"], "run", m.group(1)],
                         env=dict(os.environ, NOTIFY_SOCKET=address),
                         stdin=subprocess.DEVNULL, stdout=journal, stderr=journal,
                         start_new_session=True)
with open(pid_file, "w") as f:
    f.write(str(p.pid))
if "--no-block" in a:
    sys.exit(0)
while True:
    try:
        if s.recv(100) == b"READY=1":
            sys.exit(0)
    except TimeoutError:
        if p.poll() is not None:
            sys.exit("Job for " + unit + " failed because the control process exited.")
'''
for name, text in (("rclone", RCLONE), ("fusermount3", FUSERMOUNT), ("busctl", BUSCTL),
                   ("systemctl", SYSTEMCTL), ("udisksctl", HEAD), ("sudo", HEAD)):
    p = os.path.join(BIN, name)
    with open(p, "w") as f:
        f.write(text.replace("PYTHON", sys.executable))
    os.chmod(p, stat.S_IRWXU)
CLOUD_PY = os.path.join(TOP, "sona-tools", "sona_cloud.py")
os.environ["SONA_CLOUD_PY"] = CLOUD_PY

sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("sona_manager",
                                              os.path.join(TOP, "sona-tools/sona"))
spec = importlib.util.spec_from_loader("sona_manager", loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)
for name in ("rclone", "fusermount3", "busctl", "systemctl", "udisksctl", "sudo"):
    assert shutil.which(name) == os.path.join(BIN, name), f"stand-in {name} not first"
assert m.CLOUD_DIR.startswith(HOME) and m.CLOUD_FOLDERS.startswith(HOME)
sc = m.cloud_places()
assert sc.HOME == HOME and sc.DISKS == DISKS

failures = []


def journal():
    """What the service said, when the test fails or stops halfway."""
    try:
        with open(os.path.join(RUN, "journal")) as f:
            print("\nWhat the service said:\n" + f.read()[-3000:], flush=True)
    except OSError:
        pass


def stopped(*what):
    journal()
    sys.__excepthook__(*what)


sys.excepthook = stopped


def check(ok, what, detail=None):
    print(("ok   " if ok else "FAIL ") + what + ("" if ok or detail is None else f": {detail}"),
          flush=True)
    if not ok:
        failures.append(what)


def wait(test, seconds=15):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if test():
            return True
        time.sleep(0.05)
    return bool(test())


def calls(program=None):
    with open(LOG) as f:
        return [c for c in map(json.loads, f) if program in (None, c[0])]


def fresh():
    open(LOG, "w").close()


def fails(f, *a, **k):
    try:
        f(*a, **k)
    except RuntimeError as e:
        return str(e)
    return None


def quiet(*_):
    pass


def add(name, **more):
    return m.cloud_add(name, "sftp", {"host": "h", "user": "u"}, log=quiet, **more)


def change(name="box", **more):
    return m.cloud_change(name, {}, m.cloud_folder(name), log=quiet, **more)


def plug(device, uuid, at):
    """Open a made-up drive at a folder, as the computer does it."""
    os.makedirs(at, exist_ok=True)
    open_memory(f"/dev/{device}", at)
    link = os.path.join(DISKS, uuid)
    if not os.path.islink(link):
        os.symlink(f"/dev/{device}", link)


def unplug(at, force=False):
    """Close it, as udisks does. True if that worked."""
    ok = not close_folder(at, force)
    if ok:
        os.rmdir(at)
    return ok


def mounted(path, name="box"):
    return sc.showing(name, path)


def anywhere(name="box"):
    return any(sc.is_ours(x, name) for x in sc.mounts())


def state(name="box"):
    return sc.state(name).get("state")


def place_file(name="box"):
    try:
        with open(sc.place_file(name)) as f:
            return json.load(f)
    except FileNotFoundError:
        return None


USER_UNITS = os.path.join(HOME, ".config/systemd/user")


def links():
    d = os.path.join(USER_UNITS, "default.target.wants")
    return {n: os.readlink(os.path.join(d, n)) for n in os.listdir(d)}


def rclone_mounts():
    return [c for c in calls("rclone") if c[1] == "mount"]


# ----- 1. nothing chosen: call for call as it always was -----
fresh()
said = add("box")
check([c for c in calls("rclone") if c[1] == "config" and c[2] != "dump"]
      == [["rclone", "config", "create", "box", "sftp", "host=h", "user=u"]],
      "adding without a choice: rclone is asked what it always was", calls())
check(calls("systemctl") == [["systemctl", "--user", "daemon-reload"],
                             ["systemctl", "--user", "start", "sona-cloud@box.service"]],
      "it starts the service it always had, and no other", calls())
check(said == "box is in the Cloud folder in your home folder.", "it says what it always said",
      said)
check(os.listdir(USER_UNITS) == ["default.target.wants"] and links() == {
    "sona-cloud@box.service": os.path.join(USER_UNITS, "sona-cloud@.service")},
      "it has the link it always had", links())
check(not os.path.exists(m.CLOUD_FOLDERS), "no settings file is written")
check(m.cloud_place("box") == os.path.join(HOME, "Cloud/box"), "it is in the same folder")
check("Nothing to change" in change(place="", way="needed"),
      "saving the form unchanged changes nothing")
check(m.cloud_where("box", True) == "in the Cloud folder"
      and m.cloud_where("box", False) == "not showing as a folder yet",
      "its line in the list is as it was")
with open(os.path.join(TOP, "home.nix")) as f:
    nix = f.read()
start = nix.index('systemd.user.services."sona-cloud@"')
old = [line.strip() for line in nix[start:nix.index("\n  };", start)].splitlines()[1:]]
old = [line for line in old if line and not line.startswith("#")]
check(old == [
    'Unit = {',
    'Description = "Cloud storage %i, in the Cloud folder";',
    'After = [ "network-online.target" ];',
    '};',
    'Service = {',
    'Type = "notify";',
    'Environment = "PATH=/run/wrappers/bin";',
    'ExecStartPre = [',
    '"-/run/wrappers/bin/fusermount3 -uzq %h/Cloud/%i"',
    '"${pkgs.coreutils}/bin/mkdir -p %h/Cloud/%i"',
    '];',
    'EnvironmentFile = "-%h/.config/sona/cloud/%i.env";',
    'ExecStart = "${pkgs.rclone}/bin/rclone mount %i:\\${SONA_CLOUD_FOLDER} %h/Cloud/%i '
    '--vfs-cache-mode full --dir-cache-time 24h --poll-interval 1m '
    '--contimeout 15s --timeout 60s --low-level-retries 3";',
    'ExecStop = "/run/wrappers/bin/fusermount3 -u %h/Cloud/%i";',
    'ExecStopPost = "-/run/wrappers/bin/fusermount3 -uzq %h/Cloud/%i";',
    'Restart = "on-failure";',
    'RestartSec = 15;',
    '};'], "the service it always had is letter for letter as it was, so an update leaves "
           "an open account alone", old)
start = nix.index('systemd.user.services."sona-cloud-place@"')
new = nix[start:nix.index("\n  };", start)]
check('X-SwitchMethod = "keep-old";' in new, "an update leaves one in a chosen folder alone too")
check("sona_cloud.py} run %i" in new and '"-%h/.config/sona/cloud/%i.env"' in new,
      "the new service starts sona_cloud.py with the account's start folder")

# ----- 2. folders that can't be used -----
plug("fakeA", "AAAA-1111", f"{MEDIA}/DISK")
for d in (f"{HOME}/full/inside", f"{HOME}/mine", f"{HOME}/locked", f"{HOME}/net",
          f"{MEDIA}/DISK/full/x"):
    os.makedirs(d)
os.chmod(f"{HOME}/locked", 0o500)
open(f"{HOME}/a-file", "w").close()
os.symlink(f"{HOME}/.config", f"{HOME}/sneaky")
open_memory("server:/share", f"{HOME}/net")
add("other")
add("third", place="~/third place")
check(mounted(f"{HOME}/third place", "third"), "a folder can be chosen when adding")
for typed, words in (
        (HOME, "home folder itself"), ("~", "home folder itself"), ("~/", "home folder itself"),
        (os.path.dirname(HOME), "home folder is inside"), ("/", "home folder is inside"),
        ("~/Cloud", "the Cloud folder itself"),
        ("~/Cloud/other", "other already shows up"),
        ("~/Cloud/other/deep/er", "inside the folder of other"),
        ("~/third place/x", "inside the folder of third"),
        ("~/third place", "third already shows up"),
        ("~/.config/thing", "hidden folder"), ("~/sneaky/thing", "hidden folder"),
        ("/etc/cloud", "belongs to the system"), ("/nix/store/x", "belongs to the system"),
        ("/usr/share/x", "belongs to the system"), ("/run/user/5/x", "belongs to the system"),
        ("/tmp/x", "belongs to the system"), ("/boot", "belongs to the system"),
        (f"{HOME}/../../../etc/x", "belongs to the system"),
        ("~/a-file", "a file, not a folder"), ("~/full", "is not empty"),
        (f"{MEDIA}/DISK/full", "is not empty"), ("~/locked", "can't write in"),
        ("~/locked/new", "can't write in"), ("~/net/x", "can't recognise again"),
        (f"{MEDIA}/DISK", "the whole drive"), (f"{MEDIA}/GONE/Cloud", "No drive is open"),
        ("/media/GONE/Cloud", "No drive is open"), (MEDIA, "No drive is open"),
        ("just-a-name", "whole path"), ("~/a\nb", "more than one line")):
    fresh()
    e = fails(add, "new", place=typed)
    check(e and words in e and e.startswith("Couldn't add it") and "Nothing was added" in e
          and not calls("systemctl") and not any(c[2] == "create" for c in calls("rclone")),
          f"refused, and nothing done: {typed!r}", (e, calls()))
    e = fails(change, place=typed)
    check(e and words in e and e.startswith("Nothing was changed") and not calls("systemctl"),
          f"  and when changing: {typed!r}", (e, calls()))
check(place_file("new") is None and "new" not in m.cloud_settings(), "nothing was added")
check(not os.path.exists(f"{MEDIA}/GONE") and not os.path.exists("/media/GONE"),
      "no folder was made for a drive that isn't there")
e = fails(add, "new", way="fast")
check(e and "needed, keep, small, look" in e, "a way that isn't one is refused", e)
m.cloud_remove("third")
m.cloud_remove("other")
check(not anywhere("third"), "an account that is removed is closed")

# ----- 3. a chosen folder on the computer's own disk, and each way -----
m.cloud_change("box", {}, "www", log=quiet)
fresh()
said = change(place="~/my files/Box", way="needed")
where = f"{HOME}/my files/Box"
check(mounted(where), "the account opens in the folder that was chosen", said)
check(f"box is in {where}." in said, "that is said", said)
check(place_file() == {"way": "needed", "folder": where, "drive": None},
      "the choice is kept beside the other settings", place_file())
check(m.cloud_folder("box") == "www", "apart from the folder inside the account")
check(links() == {"sona-cloud-place@box.service":
                  os.path.join(USER_UNITS, "sona-cloud-place@.service")},
      "only the new service starts at login", links())
c = calls()
check(c.index(["systemctl", "--user", "stop", "sona-cloud@box.service"])
      < c.index(["systemctl", "--user", "start", "sona-cloud-place@box.service"]),
      "the old one was closed first")
e = fails(change, place=where + "/deeper")
check(e and "itself shows up in" in e, "a folder inside its own is refused", e)
BASE = ["--vfs-cache-mode", "full", "--dir-cache-time", "24h", "--poll-interval", "1m",
        "--contimeout", "15s", "--timeout", "60s", "--low-level-retries", "3"]
# (systemd reads the start folder for the service; its stand-in doesn't.)
check(rclone_mounts() == [["rclone", "mount", "box:", where, *BASE, "--devname", "box:"]],
      "open when needed: the same options as always", rclone_mounts())
for way, more in (("keep", ["--vfs-cache-max-age", "2160h", "--vfs-cache-min-free-space", "10G"]),
                  ("small", ["--vfs-cache-max-age", "5m", "--vfs-cache-max-size", "500M"]),
                  ("look", ["--read-only"]), ("needed", [])):
    fresh()
    said = change(way=way)
    check(rclone_mounts() == [["rclone", "mount", "box:", where, *BASE, *more,
                               "--devname", "box:"]], f"{way}: the right options",
          rclone_mounts())
    check(mounted(where) and sc.WAY_NAMES[way] in said, "  it says what it means", said)
    check(not any(c[1] == "lsf" for c in calls("rclone")), "  the account isn't tried again")
open(f"{where}/in-the-cloud", "w").close()
check(change(place=where, way="needed")
      == "Nothing to change: box already has those settings.",
      "its own folder, open and full, is no reason to refuse")
env = dict(os.environ, SONA_CLOUD_FOLDER="/home/my things")
m.cloud_close("box")
fresh()
p = subprocess.Popen([sys.executable, CLOUD_PY, "run", "box"], env=env,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
check(wait(lambda: mounted(where)) and rclone_mounts()[0][2] == "box:/home/my things",
      "the folder inside the account goes to rclone as one word", rclone_mounts())
p.terminate()
check(p.wait(20) == 0 and not mounted(where), "told to stop, it closes the folder")

# Changes that are not uploaded yet: not made read only now.
m.cloud_show("box", quiet)
meta = os.path.join(HOME, ".cache/rclone/vfsMeta/box/www")
os.makedirs(meta)
with open(os.path.join(meta, "letter.txt"), "w") as f:
    json.dump({"Size": 3, "Dirty": True}, f)
e = fails(change, way="look")
check(e and "still being uploaded" in e and mounted(where),
      "files still going up: not made read only", e)
check("1 changed file is not uploaded yet" in m.cloud_close("box"), "closing says so too")
check(not mounted(where) and os.path.isdir(where), "closing closes it, and keeps the folder")
shutil.rmtree(os.path.join(HOME, ".cache/rclone"))
check(m.cloud_show("box", quiet) == f"box is in {where}." and mounted(where), "it opens again")

# Another way, in the Cloud folder.
fresh()
said = change(place="", way="look")
check(mounted(f"{HOME}/Cloud/box") and "--read-only" in rclone_mounts()[0],
      "read only in the Cloud folder works too", said)
check(m.cloud_where("box", True) == "in the Cloud folder, Look, don't change",
      "its line says so", m.cloud_where("box", True))

# ----- 4. back to how it was -----
said = change(place="", way="needed")
check(place_file() is None and m.cloud_unit("box") == "sona-cloud@box.service"
      and list(links()) == ["sona-cloud@box.service"], "changing back leaves nothing behind",
      said)
check(not anywhere(), "the new service has let go")
check(calls("systemctl")[-1] == ["systemctl", "--user", "start", "sona-cloud@box.service"],
      "the service it always had is started", calls()[-1])

# What doesn't work is put back.
os.environ["STANDIN_START_FAILS"] = "sona-cloud-place@"
e = fails(change, place="~/mine")
del os.environ["STANDIN_START_FAILS"]
check(e and "Nothing was changed" in e and place_file() is None
      and m.cloud_unit("box") == "sona-cloud@box.service",
      "a folder that won't open: all is put back", e)
change(place="~/mine")
open(f"{HOME}/no-internet", "w").close()
e = fails(change, place="~/mine too")
check(e and "internet" in e and place_file()["folder"] == f"{HOME}/mine",
      "the reason is said, and the folder is the one before", e)
os.remove(f"{HOME}/no-internet")
m.cloud_show("box", quiet)
check(wait(lambda: mounted(f"{HOME}/mine")), "it opens there again")

# ----- 5. a drive -----
there = f"{MEDIA}/DISK/Cloud/Box"
said = change(place=there, way="keep")
check(mounted(there), "the account opens on the drive, in a folder made there", said)
check(place_file() == {"way": "keep", "folder": there, "drive": {
    "uuid": "AAAA-1111", "root": "/", "inside": "Cloud/Box", "name": "DISK"}},
      "the drive is kept by its UUID", place_file())
check("busy" in close_folder(f"{MEDIA}/DISK"),
      "(a drive with something open on it can't be closed)")


def going(at):
    """What Files and the Desktop say before they close a drive."""
    with open(os.path.join(scratch, "bus"), "a") as f:
        f.write(json.dumps({"type": "signal", "member": "MountPreUnmount", "payload": {
            "type": "ss(ssssssbsassa{sv})", "data": [
                "org.gtk.vfs.UDisks2VolumeMonitor", "0x1",
                ["0x1", "DISK", "", "", "", f"file://{at}", True, "", [], "", {}]]}}) + "\n")


going(f"{MEDIA}/OTHER")
time.sleep(0.5)
check(mounted(there), "another drive that goes is not its business")
going(f"{MEDIA}/DISK")
began = time.monotonic()
check(wait(lambda: unplug(f"{MEDIA}/DISK"), 5), "its own: it lets go, and the drive can go")
check(time.monotonic() - began < 2, "within two seconds", time.monotonic() - began)
check(wait(lambda: state() == "waiting"), "then it waits", sc.state("box"))
check(m.cloud_where("box", False).startswith("waiting for the drive DISK"),
      "its line says for what", m.cloud_where("box", False))
fresh()
time.sleep(4)
check(rclone_mounts() == [] and not os.path.exists(f"{MEDIA}/DISK"),
      "nothing is made or opened while the drive is away", os.listdir(MEDIA))
check(change(place=there, way="keep").startswith("Nothing to change"),
      "the form can be saved while the drive is away")
said = change(way="small")
check("waits for the drive DISK" in said and place_file()["way"] == "small",
      "another way can be chosen meanwhile", said)

# A folder of the same name on the computer's own disk, and another drive there.
os.makedirs(there)
m.cloud_close("box")
said = m.cloud_show("box", quiet)
check(not anywhere() and "waits for" in said and os.listdir(there) == [],
      "an ordinary folder in the drive's place is not used", said)
shutil.rmtree(f"{MEDIA}/DISK")
plug("fakeB", "BBBB-2222", f"{MEDIA}/DISK")
os.makedirs(there)
time.sleep(4)
check(not anywhere(), "another drive of the same name is not used")
check(unplug(f"{MEDIA}/DISK"), "(nor held)")

# It comes back, under another name.
plug("fakeA", "AAAA-1111", f"{MEDIA}/DISK1")
moved = f"{MEDIA}/DISK1/Cloud/Box"
check(wait(lambda: mounted(moved)), "the drive comes, under another name: it opens by itself",
      sc.state("box"))
check(m.cloud_place("box") == moved and m.cloud_where("box", True) == f"in {moved}, Save space",
      "it is shown where it is now", m.cloud_where("box", True))

# Pulled out without asking.
check(unplug(f"{MEDIA}/DISK1", force=True), "(pulled out)")
check(wait(lambda: state() == "waiting"), "pulled out: it waits again", sc.state("box"))
running = [p for p in os.listdir("/proc") if p.isdigit() and os.path.exists(f"/proc/{p}/cmdline")
           and b"rclone\0mount" in open(f"/proc/{p}/cmdline", "rb").read()]
check(not running, "its rclone has ended", running)

# Let go of, and then the drive stays.
plug("fakeA", "AAAA-1111", f"{MEDIA}/DISK")
with open(f"{MEDIA}/DISK/mine.txt", "w") as f:
    f.write("mine")
check(wait(lambda: mounted(there)), "it is back again", sc.state("box"))
going(f"{MEDIA}/DISK")
check(wait(lambda: not anywhere(), 5) and wait(lambda: state() == "letting go", 5),
      "let go of: it stays away at first", sc.state("box"))
check(wait(lambda: mounted(there), 12), "the drive was not removed after all: it comes back")

# There is something in its folder on the drive.
m.cloud_close("box")
with open(f"{there}/letter.txt", "w") as f:
    f.write("keep me")
e = fails(m.cloud_show, "box", quiet)
check(e and "is not empty" in e and not anywhere(), "a folder with files in it is never covered",
      e)
with open(f"{there}/letter.txt") as f:
    check(f.read() == "keep me", "they are as they were")
check("is not empty" in m.cloud_where("box", False), "its line says why",
      m.cloud_where("box", False))
os.remove(f"{there}/letter.txt")
m.cloud_show("box", quiet)
check(mounted(there), "emptied: it opens")

# Sona Manager's own Drives: lets go first, and waits afterwards.
check(sc.leave([f"{MEDIA}/DIS"]) == [] and mounted(there), "Drives: only for its own drive")
m.unmount_part({"path": "/dev/fakeA", "mounts": [f"{MEDIA}/DISK"]})
check(not anywhere() and calls("udisksctl")[-1] == ["udisksctl", "unmount", "-b", "/dev/fakeA"],
      "Drives closes the account first, then the drive", calls("udisksctl"))
check(wait(lambda: mounted(there), 12), "a drive that stays open: the account comes back")

# The program behind it is killed: what it leaves is cleared away.
with open(os.path.join(RUN, "box.pid")) as f:
    os.kill(int(f.read()), signal.SIGKILL)
time.sleep(0.3)
check(mounted(there), "(killed: the folder is left behind)")
subprocess.run([sys.executable, CLOUD_PY, "tidy", "box"], check=True)
check(not anywhere(), "what a killed one leaves is cleared away")
m.cloud_show("box", quiet)
check(mounted(there), "it opens again")

# ----- 6. disk space, backup -----
change(place="~/Documents/Box", way="needed")
for path in (f"{HOME}/Documents/Box/film", f"{HOME}/Documents/letter"):
    with open(path, "w") as f:
        f.write("x")
seen = []
real_run = m.run_logged
m.run_logged = lambda cmd, log, **k: seen.append(cmd) or 0
m.backup_files(f"{scratch}/drive", quiet)
m.run_logged = real_run
check(any("--exclude=/Documents/Box" in c for c in seen), "a backup leaves the account out", seen)
change(place="~/Boxes")
check(m.cloud_folders_chosen() == [f"{HOME}/Boxes"],
      "Disk Space and the backup know its folder", m.cloud_folders_chosen())

# ----- 7. removing -----
change(place=there, way="look")
said = m.cloud_remove("box")
check("box" not in m.cloud_settings() and place_file() is None and links() == {}
      and m.cloud_folder("box") == "", "removed, with its settings and its link", links())
check(not anywhere(), "and closed")
with open(f"{MEDIA}/DISK/mine.txt") as f:
    check(f.read() == "mine"
          and os.path.exists(f"{HOME}/Documents/letter"), "the person's own files are all there")
check(os.path.isdir(there) and f"The folder {there} is still there" in said,
      "the folder is left, and that is said", said)

# ----- 8. settings that can't be read -----
m.cloud_add("two", "dropbox", {}, log=quiet, place=f"{MEDIA}/DISK/Two", way="look")
check(mounted(f"{MEDIA}/DISK/Two", "two"), "every kind of account can have a folder")
m.cloud_close("two")
with open(sc.place_file("two"), "w") as f:
    f.write('{"way": "look", "folder": "../x"}')
e = fails(m.cloud_show, "two", quiet)
check(e and "can't be read" in e, "settings that can't be read open nothing", e)
change("two", place="", way="needed")
check(place_file("two") is None, "a new choice mends them", place_file("two"))

# ----- 9. in a terminal -----


def cli(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = m.cloud_cli(list(args))
    return code, out.getvalue()


two = f"{MEDIA}/DISK/Two"
code, text = cli()
check(code == 0 and text.startswith("two, Dropbox, "), "sona cloud lists the accounts", text)
code, text = cli("folder", "two", two)
check(code == 0 and mounted(two, "two"), "sona cloud folder", text)
code, text = cli("way", "two", "keep")
check(code == 0 and place_file("two")["way"] == "keep", "sona cloud way", text)
code, text = cli("close", "two")
check(code == 0 and not anywhere("two"), "sona cloud close", text)
code, text = cli("open", "two")
check(code == 0 and mounted(two, "two"), "sona cloud open", text)
cli("folder", "two", "cloud")
code, text = cli("way", "two", "needed")
check(place_file("two") is None, "sona cloud folder NAME cloud goes back", text)
check(cli("close", "nobody")[0] == 1 and cli("dance")[0] == 2, "a slip is answered plainly")
check("sona cloud folder NAME" in " ".join(m.__doc__.split()), "sona help has it")

for path in (f"{MEDIA}/DISK", f"{HOME}/net"):
    close_folder(path, in_use=True)
if failures:
    journal()
    print(f"\n{len(failures)} failed: " + "; ".join(failures))
    sys.exit(1)
print("\nall passed")
