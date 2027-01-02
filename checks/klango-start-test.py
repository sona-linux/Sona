"""The start script of Klango (klango.nix), with a stand-in download.

usage: klango-start-test.py KLANGO WORK VOICE
KLANGO: bin/klango, built with a stand-in curl that gives the files in
$FAKE_WEB. VOICE: the OpenEVV library for processors without AVX2.
What matters most: on a processor without AVX2 Klango's own voice library
is replaced, as Klango says nothing at all with it there.
"""
import os, pathlib, subprocess, sys, tarfile, time

klango, work, voice = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
bin_ = work / "bin"; bin_.mkdir(parents=True)
spoken = work / "spoken"
say = bin_ / "spd-say"
say.write_text(f'#!/bin/sh\nfor a; do :; done\necho "$a" >> {spoken}\n'); say.chmod(0o755)
link = "https://klango.online/downloads/klango4/Klango4-9.9.9-linux.tar.gz"
failed = []


def check(what, ok):
    print(("ok: " if ok else "FAILED: ") + what, flush=True)
    if not ok:
        failed.append(what)


def web(name, page=f'<a href="{link}">', archive=None):
    folder = work / name; folder.mkdir()
    (folder / "page").write_text(page)
    if archive is None:
        top = folder / "Klango4"; lib = top / "_internal/vendor/openevv_linux"; lib.mkdir(parents=True)
        (top / "Klango4").write_text('#!/bin/sh\necho "started in $PWD with $*"\n'); (top / "Klango4").chmod(0o755)
        (lib / "libeci.so.1").write_text("needs AVX2")
        with tarfile.open(folder / "archive", "w:gz") as t:
            t.add(top, "Klango4")
    else:
        (folder / "archive").write_bytes(archive)
    return folder


def env(home, folder, flags):
    (work / "cpu").mkdir(exist_ok=True)
    cpu = work / "cpu" / (home + ".txt"); cpu.write_text(f"flags\t\t: {flags}\n")
    (work / home).mkdir(exist_ok=True); spoken.write_text("")
    return {"PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(work / home), "FAKE_WEB": str(folder), "SONA_KLANGO_CPUINFO": str(cpu)}


def run(home, folder, flags, *args):
    return subprocess.run([klango, *args], env=env(home, folder, flags), capture_output=True, text=True, timeout=60)


def lib(home):
    return work / home / ".local/share/sona-klango/Klango4/_internal/vendor/openevv_linux/libeci.so.1"


good = web("good")
r = run("new", good, "sse4_2 avx avx2", "a file")
check("the first start downloads Klango and starts it", r.returncode == 0 and "started in" in r.stdout and "with a file" in r.stdout)
check("it says that it downloads", "Downloading Klango" in spoken.read_text())
check("a newer processor keeps Klango's own voice", lib("new").read_text() == "needs AVX2")
check("nothing of the download is left", not list(lib("new").parents[4].glob("download.*")))
r = run("new", work / "nowhere", "sse4_2 avx avx2")
check("the next start downloads nothing and is quiet", r.returncode == 0 and "started in" in r.stdout and not spoken.read_text())

r = run("old", good, "sse4_2 avx")
check("a processor without AVX2 gets the voice that works there", r.returncode == 0 and lib("old").read_bytes() == voice.read_bytes())
lib("old").write_text("needs AVX2")
run("old", good, "sse4_2")
check("and gets it again after an update", lib("old").read_bytes() == voice.read_bytes())

r = run("damaged", web("bad", archive=b"not an archive"), "avx2")
check("a damaged download is refused, aloud", r.returncode == 1 and "damaged" in spoken.read_text() and not lib("damaged").exists())
r = run("nolink", web("none", page="<p>nothing here</p>"), "avx2")
check("a page without a Linux version is said", r.returncode == 1 and "no Linux version" in spoken.read_text())
r = run("elsewhere", web("evil", page='<a href="https://example.org/Klango4-1-linux.tar.gz">'), "avx2")
check("a download from somewhere else is refused", r.returncode == 1 and not lib("elsewhere").exists())
r = run("offline", work / "nowhere", "avx2")
check("no internet is said", r.returncode == 1 and "internet" in spoken.read_text())

e = env("twice", good, "avx2"); e["FAKE_SLOW"] = "4"
first = subprocess.Popen([klango], env=e, stdout=subprocess.PIPE, text=True); time.sleep(2)
second = subprocess.run([klango], env=e, capture_output=True, text=True, timeout=60)
out = first.communicate(timeout=60)[0]
check("a second start during the download only says so", "still being downloaded" in spoken.read_text() and "started in" not in second.stdout and "started in" in out)
sys.exit(1 if failed else 0)
