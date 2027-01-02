"""sona_cloud.py: where a cloud account shows up on this computer, and how
it works there.

Sona Manager's Cloud Storage shows each account as a folder. Without any
choice, that is ~/Cloud/NAME, and the service sona-cloud@NAME (home.nix)
runs rclone for it. This file is not used for those accounts at all.

An account with a choice of its own (another folder, or another way of
working) has a file beside its other one:

    ~/.config/sona/cloud/NAME.env         the folder INSIDE the account
                                          that it starts in
    ~/.config/sona/cloud/NAME.place.json  the folder ON THIS COMPUTER where
                                          it shows up, and how it works

and is run by the service sona-cloud-place@NAME, which starts

    python3 sona_cloud.py run NAME

A folder on another drive is kept with that drive's UUID and the way to the
folder from the top of the drive. While the drive is not there, the account
waits. Nothing is made and nothing is opened in its place on the computer's
own disk. When the drive comes, under whatever name, the account opens on
it; when the drive is about to be removed, the account lets go of it.

Sona Manager (sona-tools/sona) reads this file too, for the same rules.
It needs Python only. checks/cloud-place-test.py tests it.
"""

import json
import os
import re
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
import urllib.parse

HOME = os.path.expanduser("~")
CLOUD_DIR = os.path.join(HOME, "Cloud")
SETTINGS = os.path.join(HOME, ".config/sona/cloud")
# Where the system lists its drives by UUID (a test has its own).
DISKS = os.environ.get("SONA_CLOUD_DISKS") or "/dev/disk/by-uuid"

# (what it is kept as, its name, what it means)
WAYS = [
    ("needed", "Open files when needed", "kept here for an hour after you last used them"),
    ("keep", "Keep what I used on this computer",
     "for 90 days after you last used it; takes more space"),
    ("small", "Save space", "kept here for five minutes, 500 MB at most"),
    ("look", "Look, don't change",
     "nothing in the account can be changed or deleted from here"),
]
WAY_NAMES = {way: name for way, name, _ in WAYS}

# What sona-cloud@ gives rclone (home.nix), and what each way adds to it.
# Keeping more stops before the disk is full: rclone lets go of the files
# used longest ago while less than 10 GB is free.
EVERY_WAY = ["--vfs-cache-mode", "full", "--dir-cache-time", "24h", "--poll-interval", "1m",
             "--contimeout", "15s", "--timeout", "60s", "--low-level-retries", "3"]
WAY_FLAGS = {
    "needed": [],
    "keep": ["--vfs-cache-max-age", "2160h", "--vfs-cache-min-free-space", "10G"],
    "small": ["--vfs-cache-max-age", "5m", "--vfs-cache-max-size", "500M"],
    "look": ["--read-only"],
}


class Refused(Exception):
    """A folder that can't be used, in a plain sentence."""


class Waiting(Exception):
    """The drive the folder is on is not there now."""


# ---------- the settings ----------

def place_file(name):
    return os.path.join(SETTINGS, name + ".place.json")


def load(name):
    """What was chosen for an account: {"way", "folder", "drive"}, or None
    when nothing was. folder: "" for ~/Cloud/NAME. drive: None for the
    computer's own disk, or {"uuid", "root", "inside", "name"}: the way to
    the folder from the top of the drive is "inside". Raises Refused for a
    file that can't be read: guessing would open it in the wrong place."""
    try:
        with open(place_file(name), encoding="utf-8") as f:
            got = json.load(f)
        way, folder, drive = got.get("way", "needed"), got.get("folder", ""), got.get("drive")
        if (way not in WAY_FLAGS or not isinstance(folder, str)
                or (folder and not folder.startswith("/"))
                or (drive is not None and not (
                    drive["uuid"] and drive["inside"] and folder
                    and all(isinstance(drive[k], str) for k in ("uuid", "root", "inside", "name"))
                    and ".." not in drive["inside"].split("/")))):
            raise ValueError
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Refused(f"The settings of {name} can't be read. Choose its folder again in Sona "
                      "Manager, Cloud Storage, Change the selected account.") from None
    return {"way": way, "folder": folder, "drive": drive}


def save(name, chosen):
    """Remember what was chosen. Nothing chosen (the Cloud folder, and the
    usual way) takes the file away, and the account is as it always was."""
    path = place_file(name)
    if not chosen or (not chosen.get("folder") and chosen.get("way", "needed") == "needed"):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    os.makedirs(SETTINGS, exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump({"way": chosen.get("way", "needed"), "folder": chosen.get("folder", ""),
                   "drive": chosen.get("drive")}, f, indent=1)
        f.write("\n")
    os.replace(path + ".new", path)


def flags(way):
    return EVERY_WAY + WAY_FLAGS[way]


# ---------- the drives ----------

def plain(text):
    """A path as /proc/self/mountinfo writes it (a space is \\040)."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)),
                  text.encode("utf-8", "surrogateescape").decode("latin-1")
                  ).encode("latin-1").decode("utf-8", "surrogateescape")


def mounts():
    """Everything that is opened as a folder now, in the kernel's order."""
    found = []
    with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as f:
        for line in f:
            left, _, right = line.rstrip("\n").partition(" - ")
            a, b = left.split(" "), right.split(" ")
            found.append({"id": int(a[0]), "parent": int(a[1]), "root": plain(a[3]),
                          "at": plain(a[4]), "kind": b[0], "from": plain(b[1])})
    return found


def mount_id(fd):
    with open(f"/proc/self/fdinfo/{fd}") as f:
        return int(re.search(r"^mnt_id:\s*(\d+)", f.read(), re.M).group(1))


def nearest(path):
    """The path itself, or the nearest folder above it that exists."""
    while not os.path.lexists(path) and path != "/":
        path = os.path.dirname(path)
    return path


def mount_of(path, among=None):
    """What the path (or the nearest folder above it) is on."""
    fd = os.open(nearest(path), os.O_PATH | os.O_CLOEXEC)
    try:
        ident = mount_id(fd)
    finally:
        os.close(fd)
    return next((m for m in (mounts() if among is None else among) if m["id"] == ident), None)


def uuid_of(mount):
    """The UUID of the drive behind a mount, or None."""
    if not mount["from"].startswith("/"):
        return None
    device = os.path.realpath(mount["from"])
    try:
        names = sorted(os.listdir(DISKS))
    except OSError:
        return None
    return next((n for n in names
                 if os.path.realpath(os.path.join(DISKS, n)) == device), None)


def find_drive(drive, folder=""):
    """The drive an account's folder is on, as it is opened now, or None.
    It is known by its UUID, wherever it is opened."""
    found = [m for m in mounts() if m["root"] == drive["root"] and uuid_of(m) == drive["uuid"]]
    # Opened in two places: the one the folder was chosen in comes first.
    return next((m for m in found if os.path.join(m["at"], drive["inside"]) == folder),
                found[0] if found else None)


def is_ours(mount, name):
    """Whether a mount is the one sona-cloud-place@ made for this account
    (it gives rclone this name for it: --devname)."""
    return mount["from"] == name + ":"


def under(path, top):
    return path == top or path.startswith(top.rstrip("/") + "/")


def place(name, chosen="read"):
    """The folder an account shows up in, as things are now. On a drive
    that is away: where it was."""
    if chosen == "read":
        try:
            chosen = load(name)
        except Refused:
            chosen = None
    if not chosen or not chosen["folder"]:
        return os.path.join(CLOUD_DIR, name)
    if chosen["drive"]:
        drive = find_drive(chosen["drive"], chosen["folder"])
        if drive:
            return os.path.join(drive["at"], chosen["drive"]["inside"])
    return chosen["folder"]


def showing(name, path):
    """Whether sona-cloud-place@ has the account open at path now."""
    return any(m["at"] == path and is_ours(m, name) for m in mounts())


# ---------- which folders can be used ----------

# Folders of the system, and of programs. What is in them is made by the
# system at every start, or belongs to a program.
SYSTEM = ("/bin", "/boot", "/dev", "/efi", "/etc", "/lib", "/lib32", "/lib64", "/nix",
          "/proc", "/root", "/run", "/sbin", "/sys", "/tmp", "/usr", "/var")
# Where drives are opened. A folder here has to be on a drive.
DRIVES = ("/run/media", "/media", "/mnt")


def written(typed):
    """A folder as it was typed: ~ is the home folder."""
    return os.path.expanduser(typed.strip())


def choose(name, typed, others=(), now=None):
    """Check a folder that was typed or picked for an account, and give
    (folder, drive) as they are kept. Raises Refused, with the reason.
    others: [(account, its folder)]. now: the folder it has at present."""
    if any(ord(c) < 32 or ord(c) == 127 for c in typed):
        raise Refused("A folder name can't go over more than one line, or have tabs in it.")
    path = written(typed)
    if not path:
        return "", None
    if not path.startswith("/"):
        raise Refused("Type the whole path of the folder, starting with / or with ~ for your "
                      "home folder, or press Browse.")
    path = os.path.normpath("/" + path.lstrip("/"))
    if path == os.path.join(CLOUD_DIR, name):
        return "", None
    real = os.path.realpath(path)
    now = os.path.realpath(now) if now else None
    if now and under(real, now) and real != now:
        raise Refused(f"{path} is inside the folder {name} itself shows up in. Choose a folder "
                      "outside it.")
    home = os.path.realpath(HOME)
    if real == home:
        raise Refused("That is your home folder itself. Choose a folder inside it, such as "
                      f"{os.path.join(HOME, name)}.")
    if under(home, real):
        raise Refused(f"Your home folder is inside {path}, so an account can't show up there. "
                      "Choose a folder inside your home folder, or on another drive.")
    if real == os.path.realpath(CLOUD_DIR):
        raise Refused("That is the Cloud folder itself, which has a folder for each account. "
                      "Leave the box empty for a folder in it.")
    for other, folder in others:
        if other == name:
            continue
        for theirs in {folder, os.path.realpath(folder)}:
            if real == theirs:
                raise Refused(f"{other} already shows up in {path}. Choose another folder.")
            if under(real, theirs):
                raise Refused(f"{path} is inside the folder of {other}, another cloud account. "
                              "Choose a folder outside it.")
            if under(theirs, real):
                raise Refused(f"The folder of {other}, another cloud account, is inside {path}. "
                              "Choose another folder.")
    if under(real, home) and os.path.relpath(real, home).startswith("."):
        raise Refused(f"{path} is in a hidden folder, where programs keep their settings. "
                      "Choose another folder.")
    top = next((d for d in DRIVES if under(real, d)), None)
    if top is None and not under(real, home) and any(under(real, s) for s in SYSTEM):
        raise Refused(f"{path} belongs to the system. Choose a folder in your home folder, or "
                      "on another drive.")
    if os.path.lexists(real) and not os.path.isdir(real):
        raise Refused(f"{path} is a file, not a folder.")
    # A folder the account is open in now: what it is on is what is under it.
    here = os.path.dirname(real) if now == real else real
    listed = mounts()
    on = mount_of(here, listed)
    own = {m["id"] for m in (mount_of(home, listed), mount_of("/", listed)) if m}
    drive = None
    if on is None or (top and not under(on["at"], top)):
        raise Refused(f"No drive is open at {path}. Plug the drive in, and open it in Files "
                      "once if it doesn't show up, then try again.")
    if on["id"] not in own:
        uuid = uuid_of(on)
        if not uuid:
            raise Refused(f"{path} is on something Sona can't recognise again, such as a "
                          "network folder. Choose a folder on this computer, or on a drive "
                          "that is plugged in.")
        inside = os.path.relpath(real, on["at"])
        if inside == ".":
            raise Refused(f"{path} is the whole drive, and its own files would be hidden. "
                          f"Choose a folder on it, such as {os.path.join(path, name)}.")
        drive = {"uuid": uuid, "root": on["root"], "inside": inside,
                 "name": os.path.basename(on["at"]) or uuid}
    if now != real:
        usable(real, path)
    return real, drive


def usable(real, said=None):
    """Raises Refused unless an account can open at this folder: one that
    is empty and the person's to write in, or one that can be made."""
    said = said or real
    there = os.path.lexists(real)
    look = real if there else nearest(real)
    try:
        info = os.stat(look)
        # Linux lets a person open something over a folder only when they
        # may write in it, and not in one like /tmp that is somebody else's.
        if (not os.path.isdir(look) or not os.access(look, os.W_OK | os.X_OK)
                or (there and info.st_mode & stat.S_ISVTX and info.st_uid != os.getuid())):
            raise Refused(f"You can't write in {look}, so an account can't show up "
                          f"{'there' if look == said else 'at ' + said}. Choose a folder that "
                          "is yours.")
        if there and os.listdir(real):
            raise Refused(f"{said} is not empty. What is in it would be hidden while the account "
                          "is open. Choose an empty folder, or type the name of a new one.")
    except OSError as e:
        raise Refused(f"{said} can't be opened: {e.strerror}.") from None


def make_ready(name, chosen):
    """The folder an account opens at now: (path, the mount it is on).
    Made if it is not there, on the right drive and nowhere else. Raises
    Waiting while its drive is away, and Refused."""
    if not chosen["folder"]:
        path = os.path.join(CLOUD_DIR, name)
        os.makedirs(path, exist_ok=True)
        path = os.path.realpath(path)    # the Cloud folder may be a link
        usable(path)
        return path, mount_of(path)
    drive = chosen["drive"]
    if not drive:
        path = chosen["folder"]
        listed = mounts()
        on = mount_of(path, listed)
        own = {m["id"] for m in (mount_of(HOME, listed), mount_of("/", listed)) if m}
        if on is None or on["id"] not in own:
            print(f"at {path}: {on}; the computer's own: {own}", flush=True)
            raise Refused(f"{path} was on the computer's own disk, and something else is open "
                          "there now.")
        usable(path)
        os.makedirs(path, exist_ok=True)
        return path, on
    on = find_drive(drive, chosen["folder"])
    if on is None:
        raise Waiting(drive["name"])
    path = os.path.join(on["at"], drive["inside"])
    # Folder by folder, each one opened from the one before, starting at the
    # drive itself. If the drive goes meanwhile, this is still about the
    # drive, and not about the folder it leaves on the computer's disk.
    how = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(on["at"], how)
    except OSError:
        raise Waiting(drive["name"]) from None
    try:
        if mount_id(fd) != on["id"]:
            raise Waiting(drive["name"])
        for part in drive["inside"].split("/"):
            try:
                try:
                    inner = os.open(part, how, dir_fd=fd)
                except FileNotFoundError:
                    os.mkdir(part, dir_fd=fd)
                    inner = os.open(part, how, dir_fd=fd)
            except OSError as e:
                raise Refused(f"{path} can't be opened: {e.strerror}.") from None
            os.close(fd)
            fd = inner
            if mount_id(fd) != on["id"]:
                raise Refused(f"Something else is open at {path}.")
        if os.listdir(fd):
            raise Refused(f"{path} is not empty. What is in it would be hidden while the account "
                          "is open. Move it somewhere else, or choose another folder.")
        if not os.access(f"/proc/self/fd/{fd}", os.W_OK | os.X_OK):
            raise Refused(f"You can't write in {path}, so the account can't show up there.")
    finally:
        os.close(fd)
    return path, on


# ---------- what is going on, for Sona Manager ----------

def state_file(name):
    top = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(top, "sona-cloud", name + ".json")


def say_state(name, state, words="", path=""):
    """state: "open", "waiting" (for its drive), "letting go", "problem"."""
    print(f"{state}: {words or path}", flush=True)
    target = state_file(name)
    try:
        os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
        with open(target + ".new", "w", encoding="utf-8") as f:
            json.dump({"state": state, "words": words, "path": path}, f)
        os.replace(target + ".new", target)
    except OSError:
        pass


def state(name):
    try:
        with open(state_file(name), encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def forget_state(name):
    try:
        os.remove(state_file(name))
    except OSError:
        pass


def not_uploaded(name):
    """How many files changed on this computer are still waiting to be
    uploaded: rclone notes it for each file it keeps."""
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(HOME, ".cache")
    top = os.path.join(cache, "rclone", "vfsMeta")
    count = 0
    try:
        folders = [f for f in os.listdir(top) if f == name or f.startswith(name + "{")]
    except OSError:
        return 0
    for folder in folders:
        for at, _, files in os.walk(os.path.join(top, folder)):
            for file in files:
                try:
                    with open(os.path.join(at, file), encoding="utf-8") as f:
                        count += bool(json.load(f).get("Dirty"))
                except (OSError, ValueError, AttributeError):
                    pass
    return count


# ---------- the program behind the folder ----------

def let_go(path):
    """Close the folder at path. A program that still has a file open there
    keeps that file, and nothing else is held up (-z)."""
    for how in ("-u", "-uz"):
        try:
            # (What is wrong with the second one goes into the log.)
            if subprocess.run(["fusermount3", how, path], stdin=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL if how == "-u" else None,
                              timeout=10).returncode == 0:
                return
        except (OSError, subprocess.TimeoutExpired):
            pass


def leave(folders):
    """Close each account that shows up somewhere in these folders: drives
    that are about to be closed, which they can't be while something is open
    on them. The account's own program sees it, stays away until the drive
    is gone, and waits for it then (Keeper.rest). For programs that close a
    drive themselves: those that only tell it to (GIO) are heard by Keeper,
    a moment late."""
    try:
        names = [f[:-len(".place.json")] for f in os.listdir(SETTINGS)
                 if f.endswith(".place.json")]
    except OSError:
        return []
    left = [m for m in mounts() if any(is_ours(m, n) for n in names)
            and any(under(m["at"], os.path.realpath(f)) for f in folders)]
    for m in left:
        let_go(m["at"])
    return [m["from"][:-1] for m in left]


def tidy(name):
    """Close what is left of this account after its program was killed: its
    folder is there then, but "not connected", and nothing can be done
    with it. Only where Sona opened it: a folder the person opened with
    rclone themselves is theirs."""
    path = state(name).get("path")
    if path and showing(name, path):
        let_go(path)


def tell_systemd(words):
    """What systemd's sd_notify does: READY=1, the account is taken care of."""
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_CLOEXEC) as s:
            s.connect(address)
            s.sendall(words.encode())
    except OSError:
        pass


class Keeper:
    """Keeps one account's folder open for as long as it can be, until it is
    told to stop."""

    # After letting go for "safely remove": if the drive is still there when
    # this many seconds have gone, it was not removed after all.
    REST = float(os.environ.get("SONA_CLOUD_REST") or 60)

    def __init__(self, name, chosen, start_in):
        self.name, self.chosen, self.start_in = name, chosen, start_in
        self.rclone = self.listener = None
        self.heard = b""
        self.path = ""
        self.on = None
        self.stop = False
        self.ready = False
        # Signals, and the end of rclone, wake the loop up.
        self.wake, wake_up = os.pipe()
        for fd in (self.wake, wake_up):
            os.set_blocking(fd, False)
        signal.set_wakeup_fd(wake_up, warn_on_full_buffer=False)
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, self.told_to_stop)
        signal.signal(signal.SIGCHLD, lambda *_: None)
        # The kernel says when a drive is opened or closed (POLLPRI).
        self.table = open("/proc/self/mountinfo")
        self.poll = select.poll()
        self.poll.register(self.table, select.POLLPRI | select.POLLERR)
        self.poll.register(self.wake, select.POLLIN)

    def told_to_stop(self, *_):
        self.stop = True

    def is_ready(self):
        """Said once the account is open, or waits for its drive: a login
        must not wait for a drive."""
        if not self.ready:
            self.ready = True
            tell_systemd("READY=1")

    def sleep(self, seconds=None):
        """Wait until something happens, or for so many seconds. True if
        the drive is about to be removed."""
        going = False
        for fd, _ in self.poll.poll(None if seconds is None else max(0, seconds) * 1000):
            if fd == self.wake:
                try:
                    os.read(self.wake, 512)
                except BlockingIOError:
                    pass
            elif self.listener and fd == self.listener.stdout.fileno():
                going = self.hear() or going
        return going

    # ----- safely remove -----

    def listen(self):
        """Files and the Desktop say on the session's bus that they are
        about to close a drive (GIO's MountPreUnmount)."""
        try:
            self.listener = subprocess.Popen(
                ["busctl", "--user", "monitor", "--json=short",
                 "--match=type='signal',interface='org.gtk.Private.RemoteVolumeMonitor',"
                 "member='MountPreUnmount'"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            return    # the account works without it
        os.set_blocking(self.listener.stdout.fileno(), False)
        self.poll.register(self.listener.stdout, select.POLLIN)
        self.heard = b""

    def hear(self):
        try:
            got = os.read(self.listener.stdout.fileno(), 65536)
        except BlockingIOError:
            return False
        if not got:
            self.deaf()
            return False
        *lines, self.heard = (self.heard + got).split(b"\n")
        return any(self.about_us(line) for line in lines)

    def about_us(self, line):
        def texts(value):
            if isinstance(value, str):
                yield value
            elif isinstance(value, (list, dict)):
                for v in value.values() if isinstance(value, dict) else value:
                    yield from texts(v)
        try:
            said = json.loads(line)
        except ValueError:
            return False
        return any(t.startswith("file://") and self.on is not None
                   and os.path.normpath(urllib.parse.unquote(t[7:])) == self.on["at"]
                   for t in texts(said))

    def deaf(self):
        if self.listener:
            self.poll.unregister(self.listener.stdout)
            self.listener.stdout.close()
            if self.listener.poll() is None:
                self.listener.terminate()
            self.listener.wait()
            self.listener = None

    # ----- opening and closing -----

    def open(self):
        """Open the account's folder. True if it is open now. Raises Waiting
        and Refused."""
        tidy(self.name)
        self.path, self.on = make_ready(self.name, self.chosen)
        say_state(self.name, "opening", path=self.path)
        # rclone tells systemd it is ready by itself. Here this program does.
        env = {k: v for k, v in os.environ.items() if k != "NOTIFY_SOCKET"}
        self.rclone = subprocess.Popen(
            ["rclone", "mount", f"{self.name}:{self.start_in}", self.path,
             *flags(self.chosen["way"]), "--devname", self.name + ":"],
            env=env, stdin=subprocess.DEVNULL)
        while not self.stop:
            if self.rclone.poll() is not None:
                self.close()
                raise Refused("The account couldn't be opened. Is the internet connected?")
            mine = next((m for m in mounts() if m["at"] == self.path
                         and is_ours(m, self.name)), None)
            if mine:
                # The drive went in the very moment the folder was opened:
                # then it is open on the computer's own disk. Close it again.
                if mine["parent"] != self.on["id"]:
                    self.close()
                    raise Refused(f"Something else was opened at {self.path} meanwhile.")
                say_state(self.name, "open", path=self.path)
                return True
            if self.sleep():
                self.close()
                self.rest()
                return False
        return False

    def close(self):
        """Close the folder, and wait for rclone to end. What was not
        uploaded yet stays in rclone's folder in ~/.cache, and is uploaded
        when the account is opened again."""
        was_open = showing(self.name, self.path)
        if was_open:
            let_go(self.path)
        if self.rclone:
            for end in ([None] if was_open else []) + [self.rclone.terminate, self.rclone.kill]:
                if end:
                    end()
                try:
                    self.rclone.wait(timeout=8)
                    break
                except subprocess.TimeoutExpired:
                    pass
            self.rclone = None

    def drive_is_there(self):
        return any(m["id"] == self.on["id"] for m in mounts())

    def watch(self):
        """The folder is open. Comes back when it is not any more: "gone"
        (the drive), "rest" (let go of it, the drive is there still), "stop",
        or "ended" (rclone, by itself)."""
        while True:
            going = self.sleep()
            if self.stop:
                return "stop"
            drive = self.chosen["drive"]
            if drive and not self.drive_is_there():
                return "gone"
            if drive and (going or not showing(self.name, self.path)):
                return "rest"
            if self.rclone.poll() is not None:
                return "ended"

    def rest(self):
        """The drive is about to be removed. Stay away until it is gone. If
        it is there still after a while, it was not removed."""
        name = self.chosen["drive"]["name"]
        say_state(self.name, "letting go", f"closed, so that the drive {name} can be removed")
        until = time.monotonic() + self.REST
        while not self.stop and self.drive_is_there() and time.monotonic() < until:
            self.sleep(until - time.monotonic())

    def run(self):
        if self.chosen["drive"]:
            self.listen()
        try:
            return self.keep()
        finally:
            self.close()
            self.deaf()

    def keep(self):
        again, look_again = 15, True
        while not self.stop:
            try:
                if not self.open():
                    continue
                again, look_again = 15, True
            except Waiting as e:
                say_state(self.name, "waiting", f"waiting for the drive {e}")
                self.is_ready()
                # Until a drive is opened or closed. Its UUID can come a
                # moment after the drive itself, so look twice each time.
                self.sleep(3 if look_again else None)
                look_again = not look_again
                continue
            except Refused as e:
                say_state(self.name, "problem", str(e), self.path)
                if not self.ready:
                    return 1    # systemd tries again in 15 seconds
                self.sleep(again)
                again = min(again * 2, 300)
                continue
            self.is_ready()
            how = self.watch()
            if how == "ended":
                code = self.rclone.returncode
                self.close()
                if code == 0:
                    return 0    # closed by hand (fusermount3 -u): it stays closed
                say_state(self.name, "problem", "its program stopped, and is started again "
                          "in a moment", self.path)
                return 1
            self.close()
            if how == "rest":
                self.rest()
        return 0


def run(name):
    try:
        chosen = load(name) or {"way": "needed", "folder": "", "drive": None}
    except Refused as e:
        say_state(name, "problem", str(e))
        return 1
    for program in ("rclone", "fusermount3"):
        if not shutil.which(program):
            say_state(name, "problem", f"the program {program} is missing")
            return 1
    code = Keeper(name, chosen, os.environ.get("SONA_CLOUD_FOLDER", "")).run()
    if code == 0:
        forget_state(name)
    return code


def main(argv):
    if len(argv) == 2 and argv[0] == "run":
        return run(argv[1])
    if len(argv) == 2 and argv[0] == "tidy":
        tidy(argv[1])
        return 0
    print("Say it like this: sona_cloud.py run NAME")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
