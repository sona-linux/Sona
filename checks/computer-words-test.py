#!/usr/bin/env python3
"""checks/computer-words-test.py: what Sona Task Manager's This computer tab
says (sona-tools/sona-task-manager), on made-up computers: a fine one, one
that is full, hot and busy, and one that can tell very little. No window.

    python3 checks/computer-words-test.py sona-tools/sona-task-manager
"""

import importlib.machinery
import importlib.util
import os
import shutil
import sys
import tempfile
import types

sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("tm", sys.argv[1])
tm = importlib.util.module_from_spec(importlib.util.spec_from_loader("tm", loader))
loader.exec_module(tm)
failures, count = [], 0
GB = 1024 ** 3


def check(name, ok, detail=""):
    global count
    count += 1
    print(("ok   " if ok else "FAIL ") + name + (f" ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(name)


def write(root, files):
    for path, text in files.items():
        path = os.path.join(root, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(str(text))


def program(name, gigabytes):
    return types.SimpleNamespace(label=name, comm=name, rss=int(gigabytes * GB))


def machine(first, second, disks, procs, cpu, card=None):
    """Two readings, a second apart by a clock of its own."""
    root = tempfile.mkdtemp()
    clock = [100.0]
    real, tm.time.monotonic = tm.time.monotonic, lambda: clock[0]
    stat, tm.os.statvfs = tm.os.statvfs, lambda place: types.SimpleNamespace(
        f_blocks=disks[place][1], f_frsize=GB, f_bavail=disks[place][0])
    try:
        computer = tm.Computer(root)
        computer.card = card
        write(root, first)
        computer.facts(procs, cpu)
        clock[0] += 1
        write(root, second)
        return {f.name: f for f in computer.facts(procs, cpu)}
    finally:
        tm.time.monotonic, tm.os.statvfs = real, stat
        shutil.rmtree(root)


for name in ("LC_ALL", "LC_MEASUREMENT"):
    os.environ.pop(name, None)
os.environ["LANG"] = "en_US.UTF-8"
check("sizes", [tm.size_text(n) for n in (10, 5000, 1024 ** 2, 3.24 * GB, 2 * GB, 400 * GB, 1.5 * 1024 * GB)] ==
      ["next to nothing", "5 kilobytes", "1 megabyte", "3.2 gigabytes", "2 gigabytes", "400 gigabytes", "1.5 terabytes"])
check("times", [tm.how_long(n) for n in (20, 60, 3700, 90000)] ==
      ["less than a minute", "1 minute", "1 hour and 1 minute", "1 day and 1 hour"],
      [tm.how_long(n) for n in (20, 60, 3700, 90000)])

common = {"proc/self/mounts": "/dev/sda2 / ext4 rw 0 0\n/dev/sda2 /nix/store ext4 ro 0 0\n/dev/sda1 /boot vfat rw 0 0\n"
                              "/dev/sdb1 /run/media/me/MY\\040STICK vfat rw 0 0\ntmpfs /tmp tmpfs rw 0 0\n",
          "proc/uptime": "3600.0 1.0", "sys/class/hwmon/hwmon0/name": "coretemp",
          "sys/class/hwmon/hwmon0/temp1_crit": 100000, "sys/class/hwmon/hwmon1/name": "board",
          "sys/class/hwmon/hwmon1/fan1_input": 900, "sys/class/hwmon/hwmon1/fan2_input": 0,
          "sys/block/sda/device/x": "", "sys/class/net/eth0/device/x": ""}
fine = machine({**common, "proc/stat": "cpu 0 0 0 0 0 0 0 0", "sys/class/hwmon/hwmon0/temp1_input": 40000,
                "proc/meminfo": f"MemTotal: {16 * 1024 ** 2} kB\nMemAvailable: {10 * 1024 ** 2} kB\n",
                "proc/diskstats": "8 0 sda 0 0 0 0 0 0 0 0 0 0 0\n", "proc/pressure/io": "some avg10=0.00 avg60=0 total=0",
                "proc/net/dev": "a\nb\n eth0: 0 0 0 0 0 0 0 0 0 0\n lo: 9 0 0 0 0 0 0 0 9 0\n"},
               {"proc/stat": "cpu 5 0 5 90 0 0 0 0", "proc/diskstats": "8 0 sda 0 0 8192 0 0 0 0 0 0 0 0\n"
                "8 1 sda1 0 0 99999999 0 0 0 0 0 0 0 0\n",
                "proc/net/dev": f"a\nb\n eth0: {2 * 1024 ** 2} 0 0 0 0 0 0 0 0 0\n lo: 99999999 0 0 0 0 0 0 0 9 0\n"},
               {"/": (400, 1000), "/run/media/me/MY STICK": (30, 60)},
               {1: program("Firefox", 2), 2: program("Firefox", 1), 3: program("Files", 0.1)}, {1: 4, 2: 3, 3: 0})
check("all is well", fine["Overall"].text() == "Overall: everything is fine.", fine["Overall"].text())
check("processor", fine["Processor"].text() == "Processor: hardly busy. 10 percent. Firefox uses the most.",
      fine["Processor"].text())
check("memory, a program of several parts is one", fine["Memory"].text() ==
      "Memory: plenty left. 6 gigabytes of 16 gigabytes in use. Firefox uses the most, 3 gigabytes.", fine["Memory"].text())
check("the main disk once, the stick by its name, not the rest",
      [n for n in fine if "disk" in n.lower()] == ["Main disk", "Disk MY STICK", "Disk work"], list(fine))
check("disk work counts whole disks", fine["Disk work"].text() ==
      "Disk work: working. Reading 4 megabytes a second, writing next to nothing.", fine["Disk work"].text())
check("heat in Fahrenheit in the United States", fine["Heat"].text() ==
      "Heat: normal. The processor is at 104 degrees Fahrenheit.", fine["Heat"].text())
check("only fans that turn", fine["Fans"].words == "1 fan turning", fine["Fans"].words)
check("network, without the computer's own", fine["Network"].text() ==
      "Network: in use. Coming in: 2 megabytes a second. Going out: next to nothing.", fine["Network"].text())
check("no battery, no line", "Battery" not in fine and "Graphics card" not in fine, list(fine))

os.environ["LANG"] = "de_DE.UTF-8"
bad = machine({**common, "proc/stat": "cpu 0 0 0 0 0 0 0 0", "sys/class/hwmon/hwmon0/temp1_input": 97000,
               "proc/meminfo": f"MemTotal: {8 * 1024 ** 2} kB\nMemAvailable: {1024 ** 2 // 3} kB\n",
               "proc/diskstats": "8 0 sda 0 0 0 0 0 0 0 0 0 0 0\n", "proc/pressure/io": "some avg10=71.50 avg60=0 total=0",
               "sys/class/power_supply/BAT0/type": "Battery", "sys/class/power_supply/BAT0/capacity": 5,
               "sys/class/power_supply/BAT0/status": "Discharging", "sys/class/power_supply/mouse/type": "Battery",
               "sys/class/power_supply/mouse/scope": "Device", "sys/class/power_supply/mouse/capacity": 1},
              {"proc/stat": "cpu 97 0 0 3 0 0 0 0"},
              {"/": (1, 250), "/run/media/me/MY STICK": (1, 60)}, {1: program("Game", 5)}, {1: 90},
              (50, 60, GB, 8 * GB))
check("too much at once: the worst is said first, with what helps", bad["Overall"].level == tm.BAD
      and "everything is fine" not in bad["Overall"].text() and bad["Overall"].numbers, bad["Overall"].text())
for name, want in (("Processor", "as busy as it can be"), ("Memory", "nearly full"), ("Main disk", "nearly full"),
                   ("Disk work", "programs have to wait for it"), ("Heat", "too hot"), ("Battery", "nearly empty")):
    check(f"{name}: {want}", bad[name].words == want and (bad[name].fix or name == "Battery"), bad[name].text())
check("heat in Celsius elsewhere", "at 97 degrees" in bad["Heat"].text() and "Fahr" not in bad["Heat"].text(), bad["Heat"].text())
check("a mouse's battery is not the computer's", "5 percent" in bad["Battery"].text(), bad["Battery"].text())
check("the graphics card", bad["Graphics card"].text() == "Graphics card: busy. 50 percent, at 60 degrees.",
      bad["Graphics card"].text())

little = machine({}, {}, {}, {}, {})
check("a computer that tells nothing: no crash", little["Overall"].words == "everything is fine", list(little))
for f in (*fine.values(), *bad.values()):
    check(f"{f.name}: a whole sentence", f.text().endswith(".") and ".." not in f.text() and ".." not in f.more, f.text())
print(f"{count - len(failures)} of {count} passed")
sys.exit(1 if failures else 0)
