# checks/cloud-place-vm-test.py: cloud accounts in a folder on a USB stick,
# on a whole Sona in a virtual machine nobody sees, with the real rclone,
# the real services and the real programs that open and close drives.
#
# There is no internet and no real account: each account is a folder of the
# virtual machine (rclone calls that an alias).
#
#   - An account with no choice is opened by the service it always had.
#   - Another one shows up in a folder on the stick. It lets go when the
#     stick is removed the way Files and the Desktop do it, waits, and comes
#     back by itself when the stick does, also under another name.
#   - Nothing is ever made in the stick's place on the computer's disk.
#   - The stick is pulled out without asking; the computer starts with and
#     without it.
#   - Look, don't change: nothing can be written.
#   - None of this touches the first account.
#
# Run it with:   nix build -L .#sona-cloud-place-test
#
# "machine" and "subtest" are handed to this file by the NixOS test driver.
import shlex
import subprocess


def person(command):
    return "sona-test-as " + shlex.quote(command)


def sona(words):
    return machine.succeed(person(f"sona cloud {words} 2>&1")).strip()


def opened(path):
    """What is open at path: (kind, where it comes from), or None."""
    got = machine.execute(f"findmnt -rno FSTYPE,SOURCE --mountpoint {shlex.quote(path)}")[1]
    return tuple(got.split()[:2]) if got.strip() else None


def wait_open(path):
    machine.wait_until_succeeds(f"findmnt -t fuse.rclone --mountpoint {shlex.quote(path)}",
                                timeout=60)


def plug():
    """Open the stick, as Files and the Desktop do it."""
    machine.succeed(f"udevadm trigger --action=change {STICK}; udevadm settle; sleep 1")
    machine.succeed(person(f"gio mount -d {STICK} 2>&1 || findmnt {STICK}"))


def service(what):
    return machine.succeed(person("systemctl --user show sona-cloud-place@far.service "
                                  f"-p {what} --value")).strip()


image = machine.state_dir / "stick.img"
subprocess.run(["truncate", "-s", "300M", str(image)], check=True)
start_all()
machine.wait_for_unit("display-manager.service", timeout=600)
machine.wait_until_succeeds("pgrep -u sona -f sona-desktop", timeout=300)
STICK = machine.succeed("lsblk -dno PATH,TRAN | awk '$2 == \"usb\" { print $1 }'").strip()
machine.succeed(f"mkfs.vfat -n STICK {STICK}")
TOP = "/run/media/sona/STICK"
THERE = f"{TOP}/My cloud/Far"
OLD = "/home/sona/Cloud/plain"

machine.succeed(person(
    "mkdir -p far plain .config/rclone && echo far > far/hello && echo plain > plain/hello && "
    "printf '[far]\\ntype = alias\\nremote = /home/sona/far\\n\\n"
    "[plain]\\ntype = alias\\nremote = /home/sona/plain\\n' > .config/rclone/rclone.conf"))

with subtest("An account with no choice: in Cloud, by the service it always had"):
    said = sona("open plain")
    assert said == "plain is in the Cloud folder in your home folder.", said
    wait_open(OLD)
    assert machine.succeed(person(f"cat {OLD}/hello")).strip() == "plain"
    old_pid = machine.succeed(person(
        "systemctl --user show sona-cloud@plain.service -p MainPID --value")).strip()
    assert old_pid != "0"
    machine.fail("ls /home/sona/.config/sona/cloud/plain.place.json")

with subtest("Another one in a folder on the stick"):
    plug()
    assert opened(TOP), machine.succeed("findmnt")
    said = sona(f"folder far '{THERE}'")
    print(said)
    assert f"far is in {THERE}." in said, said
    assert opened(THERE) == ("fuse.rclone", "far:"), opened(THERE)
    assert machine.succeed(person(f"cat '{THERE}/hello'")).strip() == "far"
    machine.succeed(person(f"echo new > '{THERE}/new'"))
    machine.wait_until_succeeds("grep new /home/sona/far/new", timeout=60)
    print(sona(""))

with subtest("Without being told, the stick can't be closed (the limit in the manual)"):
    machine.fail(person(f"udisksctl unmount -b {STICK}"))
    assert opened(THERE)
    sona("close far")
    machine.succeed(person(f"udisksctl unmount -b {STICK}"))
    machine.fail(f"test -e {TOP}")

with subtest("With the stick away it waits, and makes nothing in its place"):
    said = sona("open far")
    assert "waits for the drive STICK" in said, said
    machine.sleep(5)
    assert service("ActiveState") == "active", service("ActiveState")
    machine.fail(f"test -e {TOP}")
    assert "waiting for the drive STICK" in sona(""), sona("")

with subtest("The stick comes: the account opens by itself"):
    plug()
    wait_open(THERE)
    assert machine.succeed(person(f"cat '{THERE}/hello'")).strip() == "far"

with subtest("Removed the way Files does it, with a file still open: it lets go"):
    said = machine.succeed(person(f"exec 9< '{THERE}/hello'; "
                                  f"timeout 30 test-python /etc/close-as-files.py {TOP} 2>&1"))
    print(said)
    machine.fail(f"findmnt {TOP}")
    machine.fail(f"test -e {TOP}")
    machine.wait_until_succeeds(person("sona cloud | grep 'waiting for the drive STICK'"),
                                timeout=30)
    machine.wait_until_fails("pgrep -f '[r]clone mount far:'", timeout=30)

with subtest("Removed the way the Desktop does it: the account goes first"):
    plug()
    wait_open(THERE)
    machine.succeed(person(
        "test-python -c 'import importlib.machinery as i, importlib.util as u; "
        "l = i.SourceFileLoader(\"c\", \"/etc/sona_cloud.py\"); "
        "m = u.module_from_spec(u.spec_from_loader(\"c\", l)); l.exec_module(m); "
        f"print(m.leave([\"{TOP}\"]))' && gio mount -u {TOP}"))
    machine.fail(f"test -e {TOP}")
    machine.wait_until_succeeds(person("sona cloud | grep 'waiting for the drive STICK'"),
                                timeout=30)

with subtest("The stick itself holds an empty folder, and nothing of the account"):
    machine.succeed(f"mkdir -p /tmp/look && mount -o ro {STICK} /tmp/look")
    assert machine.succeed("find /tmp/look -mindepth 1 -type f").strip() == ""
    machine.succeed("test -d '/tmp/look/My cloud/Far'")
    # Opened by somebody else, somewhere else: the account follows its drive,
    # but can't write there, and covers nothing.
    machine.succeed("umount /tmp/look")
    machine.sleep(2)

with subtest("The same stick under another name"):
    machine.succeed(f"fatlabel {STICK} OTHER")
    plug()
    wait_open("/run/media/sona/OTHER/My cloud/Far")
    machine.fail(f"test -e {TOP}")
    machine.succeed(person("test-python /etc/close-as-files.py /run/media/sona/OTHER"))
    machine.succeed(f"fatlabel {STICK} STICK")
    plug()
    wait_open(THERE)

with subtest("Look, don't change"):
    said = sona("way far look")
    assert "nothing in the account can be changed" in said, said
    assert machine.succeed(person(f"cat '{THERE}/hello'")).strip() == "far"
    machine.fail(person(f"echo x > '{THERE}/hello'"))
    machine.fail(person(f"rm '{THERE}/hello'"))
    assert machine.succeed("cat /home/sona/far/hello").strip() == "far"
    for way, flag in (("keep", "--vfs-cache-max-age 2160h --vfs-cache-min-free-space 10G"),
                      ("small", "--vfs-cache-max-age 5m --vfs-cache-max-size 500M")):
        sona(f"way far {way}")
        machine.succeed(f"pgrep -f -- '[r]clone mount far:.*{flag}'")
        assert machine.succeed(person(f"cat '{THERE}/hello'")).strip() == "far"

with subtest("Its program is killed: the folder is not left broken, and opens again"):
    machine.succeed(f"kill -9 {service('MainPID')}")
    machine.sleep(3)
    wait_open(THERE)
    machine.wait_until_succeeds(person(f"cat '{THERE}/hello'"), timeout=60)

with subtest("The stick is pulled out without asking"):
    machine.send_monitor_command("device_del stickdev")
    machine.wait_until_fails(f"test -b {STICK}", timeout=30)
    machine.wait_until_fails(f"findmnt {TOP}", timeout=30)
    machine.wait_until_succeeds(person("sona cloud | grep 'waiting for the drive STICK'"),
                                timeout=60)
    machine.fail(f"test -e {TOP}")

with subtest("None of this touched the first account"):
    assert machine.succeed(person(
        "systemctl --user show sona-cloud@plain.service -p MainPID --value")).strip() == old_pid
    assert machine.succeed(person(f"cat {OLD}/hello")).strip() == "plain"

with subtest("The computer starts with the stick in: both accounts open by themselves"):
    machine.shutdown()
    machine.start()
    machine.wait_until_succeeds("pgrep -u sona -f sona-desktop", timeout=300)
    wait_open(OLD)
    machine.wait_until_succeeds(f"findmnt {TOP} || " + person(f"gio mount -d {STICK}"),
                                timeout=90)
    wait_open(THERE)

with subtest("Back to the Cloud folder, and removed: the files are all there"):
    sona("way far needed")
    sona("folder far cloud")
    wait_open("/home/sona/Cloud/far")
    machine.fail("ls /home/sona/.config/sona/cloud/far.place.json")
    wants = machine.succeed("ls /home/sona/.config/systemd/user/default.target.wants").split()
    assert "sona-cloud@far.service" in wants and "sona-cloud-place@far.service" not in wants, wants
    machine.succeed(person(f"gio mount -u {TOP}"))    # nothing is on it now
    assert machine.succeed("cat /home/sona/far/hello").strip() == "far"
