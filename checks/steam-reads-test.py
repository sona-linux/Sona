#!/usr/bin/env python3
# checks/steam-reads-test.py: whether Linda reads the Windows games that
# Steam starts (sona.nix, programs.steam.package; sona-tools/sona, "sona game
# steam"; the last check box of Sona Manager's Audio Games).
#
#     python3 checks/steam-reads-test.py [FOLDER]
#
# In a made-up home folder. It proves: it is on for everyone who never chose;
# off writes the file that Steam's start looks for, and on takes it away;
# both say what to do with a Steam that is open; choosing the same twice does
# no harm; and sona.nix looks for the same file.

import atexit
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import shutil
import sys
import tempfile

TOP = os.path.abspath(sys.argv[1] if len(sys.argv) > 1
                      else os.path.join(os.path.dirname(__file__), ".."))
home = tempfile.mkdtemp(prefix="steam-reads-test-")
atexit.register(shutil.rmtree, home, ignore_errors=True)
os.environ.update(HOME=home, USERPROFILE=home, XDG_CONFIG_HOME=os.path.join(home, ".config"))

loader = importlib.machinery.SourceFileLoader("sona_manager", os.path.join(TOP, "sona-tools", "sona"))
spec = importlib.util.spec_from_loader("sona_manager", loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)
m.backend = m.NixOSBackend()
failures = []


def check(what, ok):
    print(("ok    " if ok else "FAIL  ") + what)
    if not ok:
        failures.append(what)


def sona(*args):
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        code = m.cli(["game", *args])
    return code, said.getvalue()


kept = os.path.join(home, ".config", "sona", "steam-without-linda")
check("it is on for someone who never chose", m.steam_reads() and not os.path.exists(kept))
for _ in range(2):
    code, said = sona("steam", "off")
    check("off is kept, and says so", not code and os.path.exists(kept) and not m.steam_reads()
          and "no longer reads" in said and "Exit Steam" in said)
check("the command says how it stands", "(now off)" in sona("steam")[1])
for _ in range(2):
    code, said = sona("steam", "on")
    check("on takes it away again, and says so", not code and not os.path.exists(kept) and m.steam_reads()
          and "Linda reads" in said and "Exit Steam" in said)
with open(os.path.join(TOP, "sona.nix"), encoding="utf-8") as f:
    check("Steam's start looks for the same file", '"$HOME/.config/sona/steam-without-linda"' in f.read())
sys.exit(1 if failures else 0)
