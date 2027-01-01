# checks/cloud-ftp-test.py: tests FTP servers as cloud accounts in Sona
# Manager's Cloud Storage (sona-tools/sona): how the way there is protected,
# and what is said when that doesn't work.
#
#     python3 checks/cloud-ftp-test.py [FOLDER [RCLONE OPENSSL]]
#
# FOLDER is the Sona folder (this one if left out). Without RCLONE, rclone
# is a stand-in that answers as the real one did on January 1, 2027. With
# RCLONE and OPENSSL (the real programs), the same checks run with the real
# rclone against made-up FTP servers, written below, that only this computer
# can reach. Either way everything is in a scratch folder that is its own
# home folder. No real server, account or settings are used.
#
# What it proves: the protected way is the first one; the password is never
# on a command line, and never sent to a server without protection unless
# that was chosen; a server without protection, one that needs it, a
# certificate that can't be trusted and a wrong password are each said
# plainly, and nothing is added or changed then.

import atexit
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading

TOP = os.path.abspath(sys.argv[1] if len(sys.argv) > 1
                      else os.path.join(os.path.dirname(__file__), ".."))
REAL, OPENSSL = sys.argv[2:4] if len(sys.argv) > 3 else (None, None)
scratch = tempfile.mkdtemp(prefix="cloud-ftp-test-")
atexit.register(shutil.rmtree, scratch, ignore_errors=True)
HOME, BIN = os.path.join(scratch, "home"), os.path.join(scratch, "bin")
LOG, SERVERS = os.path.join(scratch, "calls.log"), os.path.join(scratch, "servers.json")
CERT, KEY = os.path.join(scratch, "cert.pem"), os.path.join(scratch, "key.pem")
os.makedirs(HOME)
os.makedirs(BIN)
os.environ.update(HOME=HOME, XDG_CONFIG_HOME=os.path.join(HOME, ".config"),
                  XDG_STATE_HOME=os.path.join(HOME, ".local/state"),
                  XDG_CACHE_HOME=os.path.join(HOME, ".cache"), XDG_RUNTIME_DIR=scratch,
                  STANDIN_LOG=LOG, STANDIN_SERVERS=SERVERS, STANDIN_REAL=REAL or "",
                  PATH=BIN + os.pathsep + os.environ.get("PATH", ""))
for k in [k for k in os.environ if k.startswith("RCLONE_")] + ["SSL_CERT_FILE"]:
    os.environ.pop(k, None)

RCLONE = r'''#!PYTHON
# SONA-STANDIN for rclone: writes down how it was called, and then is the real
# one, if the test was given one.
import configparser, json, os, sys
a = sys.argv[1:]
with open(os.environ["STANDIN_LOG"], "a") as f:
    f.write(json.dumps(["rclone"] + a) + "\n")
if os.environ["STANDIN_REAL"]:
    os.execv(os.environ["STANDIN_REAL"], ["rclone"] + a)
path = os.path.join(os.environ["HOME"], ".config", "rclone", "rclone.conf")
c = configparser.RawConfigParser(delimiters=("=",))
c.optionxform = str
c.read(path)
def save():
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        c.write(f)
if a[:2] == ["listremotes", "--long"]:
    for n in c.sections():
        print(f"{n}: {c[n]['type']}")
elif a[:2] == ["config", "dump"]:
    print(json.dumps({n: dict(c[n]) for n in c.sections()}))
elif a[:2] == ["config", "file"]:
    print("Configuration file is stored at:\n" + path)
elif a[:2] == ["config", "create"]:
    c[a[2]] = {"type": a[3], **dict(kv.split("=", 1) for kv in a[4:])}
    save()
elif a[:2] == ["config", "delete"]:
    c.remove_section(a[2])
    save()
elif a == ["obscure", "-"]:
    print(sys.stdin.read().strip()[::-1])
elif a[:1] == ["lsf"]:
    s = c[a[3].partition(":")[0]]
    with open(os.environ["STANDIN_SERVERS"]) as f:
        tls = json.load(f)[s["port"]]
    def no(words):
        sys.exit('2027/01/01 03:05:25 CRITICAL: Failed to create file system for "x:": NewFs: '
                 f'failed to make FTP connection to "{s["host"]}:{s["port"]}": {words}')
    wants = "implicit" if s.get("tls") == "true" else \
        "explicit" if s.get("explicit_tls") == "true" else "no"
    if wants == "implicit" and tls != "implicit":
        no("tls: first record does not look like a TLS handshake")
    if wants == "explicit" and tls == "no":
        no('530 "Please login with USER and PASS."')
    if wants != "no" and s["host"] == "127.0.0.1":
        no("tls: failed to verify certificate: x509: cannot validate certificate for "
           "127.0.0.1 because it doesn't contain any IP SANs")
    if wants != "no" and not os.environ.get("SSL_CERT_FILE"):
        no("tls: failed to verify certificate: x509: certificate signed by unknown authority")
    if wants == "no" and tls == "only":
        no("Non-anonymous sessions must use encryption.")
    if (s["user"], s["pass"][::-1]) != ("kevin", "sesame"):
        no('530 "Login incorrect."')
    print("hello")
else:
    sys.exit(f"stand-in rclone: not expected: {a}")
'''.replace("PYTHON", sys.executable)
SYSTEMCTL = "#!/bin/sh\n# SONA-STANDIN\nexit 0\n"
for name, text in (("rclone", RCLONE), ("systemctl", SYSTEMCTL)):
    p = os.path.join(BIN, name)
    with open(p, "w") as f:
        f.write(text)
    os.chmod(p, stat.S_IRWXU)
    assert shutil.which(name) == p, f"stand-in {name} not first"

sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("sona_manager",
                                              os.path.join(TOP, "sona-tools/sona"))
spec = importlib.util.spec_from_loader("sona_manager", loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)
assert m.CLOUD_DIR.startswith(HOME), "Cloud folder is not the scratch one"


class Server:
    """A made-up FTP server with one user and one file, that only this
    computer can reach. tls: "no", "explicit" (when asked), "only" (when
    asked, and nobody signs in without it) or "implicit" (from the start).
    passwords: each one it was sent, and whether that was protected."""

    def __init__(self, tls):
        self.tls, self.passwords, self.ctx = tls, [], None
        if REAL and tls != "no":
            self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.ctx.load_cert_chain(CERT, KEY)
        self.listen = socket.create_server(("127.0.0.1", 0))
        self.port = str(self.listen.getsockname()[1])
        with open(SERVERS, "w") as f:
            json.dump({self.port: tls}, f)
        if REAL:
            threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                s, _ = self.listen.accept()
            except OSError:
                return
            threading.Thread(target=self.quietly, args=(s,), daemon=True).start()

    def quietly(self, s):
        try:
            self.talk(s)
        except (OSError, ValueError):
            pass
        finally:
            s.close()

    def talk(self, s):
        safe = self.tls == "implicit"
        if safe:
            s = self.ctx.wrap_socket(s, server_side=True)
        f = s.makefile("rb")

        def say(text):
            s.sendall((text + "\r\n").encode())
        say("220 Made-up FTP server")
        name, signed, data, private = None, False, None, False
        while True:
            line = f.readline().decode().rstrip("\r\n")
            if not line:
                return
            word, _, arg = line.partition(" ")
            if word == "AUTH" and self.tls in ("explicit", "only"):
                say("234 Proceed with negotiation.")
                s = self.ctx.wrap_socket(s, server_side=True)
                f, safe = s.makefile("rb"), True
            elif word == "USER":
                name = arg
                say("530 Non-anonymous sessions must use encryption."
                    if self.tls == "only" and not safe else "331 Please specify the password.")
            elif word == "PASS":
                self.passwords.append((arg, safe))
                signed = (name, arg) == ("kevin", "sesame")
                say("230 Login successful." if signed else "530 Login incorrect.")
            elif word == "FEAT":
                say("211-Features:\r\n EPSV\r\n UTF8\r\n211 End")
            elif word in ("PBSZ", "PROT"):
                private = private or (word, arg) == ("PROT", "P")
                say("200 OK.")
            elif word in ("TYPE", "OPTS", "NOOP"):
                say("200 OK.")
            elif word == "QUIT":
                say("221 Goodbye.")
                return
            elif not signed:
                say("530 Please login with USER and PASS.")
            elif word == "PWD":
                say('257 "/" is the current directory')
            elif word == "CWD":
                say("250 OK.")
            elif word == "EPSV":
                data = socket.create_server(("127.0.0.1", 0))
                say(f"229 Entering Extended Passive Mode (|||{data.getsockname()[1]}|)")
            elif word == "LIST":
                say("150 Here comes the directory listing.")
                d, _ = data.accept()
                if private:
                    d = self.ctx.wrap_socket(d, server_side=True)
                d.sendall(b"-rw-r--r-- 1 1000 1000 3 Jan 01 2026 hello\r\n")
                if private:
                    d = d.unwrap()
                d.close()
                data.close()
                say("226 Directory send OK.")
            else:
                say("502 Command not implemented.")


failures = []


def check(ok, what, detail=None):
    print(("ok   " if ok else "FAIL ") + what + ("" if ok or detail is None else f": {detail}"),
          flush=True)
    if not ok:
        failures.append(what)


def calls():
    with open(LOG) as f:
        return f.read()


def quiet(*_):
    pass


def add(name, protection, server, password="sesame", host="localhost"):
    """What Add a cloud account does with the form. Says what went wrong."""
    settings = {"host": host, "user": "kevin", "pass": password}
    settings.update({k: v for k, v in m.ftp_settings(protection, server.port).items() if v})
    try:
        m.cloud_add(name, "ftp", settings, log=quiet)
    except RuntimeError as e:
        return str(e)
    return None


def change(name, protection, port):
    now = m.cloud_settings()[name]
    try:
        m.cloud_change(name, m.ftp_settings(protection, port, now), "", log=quiet)
    except RuntimeError as e:
        return str(e)
    return None


if REAL:
    subprocess.run([OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", KEY,
                    "-out", CERT, "-days", "30", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
print("With the real rclone:" if REAL else "With a stand-in rclone:")

# ----- the questions -----
label, how = next((label, how) for kind, label, how in m.CLOUD_KINDS if kind == "ftp")
check([h[0] for h in how] == ["host", "port", "user", "pass", "protection"]
      and how[1][3] == "21", "it asks host, port (21), user name, password and protection")
check(how[4][3] == m.FTP_PROTECTION[0][0] == "explicit"
      and m.FTP_PROTECTION[0][1].startswith("Protected"), "protected is the first, and chosen")
S = m.ftp_settings
check(S("explicit", "21") == {"port": "21", "explicit_tls": "true", "tls": None},
      "protected: explicit_tls", S("explicit", "21"))
check(S("implicit", "21") == {"port": "990", "explicit_tls": None, "tls": "true"},
      "protected from the start: tls, at port 990", S("implicit", "21"))
check(S("implicit", "2990")["port"] == "2990", "another port that was typed is kept")
check(S("none", "21") == {"port": "21", "explicit_tls": None, "tls": None},
      "not protected: neither", S("none", "21"))
now = {"type": "ftp", "port": "990", "tls": "true"}
check(m.ftp_protection(now) == "implicit" and S("explicit", "990", now)
      == {"port": "21", "explicit_tls": "true", "tls": None}, "changing it back changes the port")
check(S("none", "21", {"type": "ftp", "explicit_tls": "false"})
      == {"port": None, "explicit_tls": "false", "tls": None},
      "an account made with rclone itself, saved unchanged, is as it was")

# ----- protected -----
os.environ["SSL_CERT_FILE"] = CERT
server = Server("explicit")
e = add("good", "explicit", server)
kept = m.cloud_settings().get("good", {})
check(e is None and kept.get("explicit_tls") == "true" and "tls" not in kept,
      "a protected server is added", (e, kept))
check(kept.get("pass") not in (None, "", "sesame") and "sesame" not in calls(),
      "the password is kept scrambled, and was never on a command line")
if REAL:
    check(server.passwords and all(safe for _, safe in server.passwords),
          "the server got the password protected only", server.passwords)
server = Server("implicit")
e = add("start", "implicit", server)
check(e is None and m.cloud_settings()["start"].get("tls") == "true",
      "one protected from the start is added", e)
e = add("bad", "explicit", Server("explicit"), password="wrong")
check(e and "user name or password was not accepted" in e and "Nothing was added" in e,
      "a wrong password is said", e)
check("bad" not in m.cloud_settings(), "  and nothing is added")
server = Server("explicit")
e = add("bad", "explicit", server, host="127.0.0.1")
check(e and "made for another address" in e, "a certificate for another address is refused", e)
check(server.passwords == [] and "bad" not in m.cloud_settings(), "  before the password is sent")
del os.environ["SSL_CERT_FILE"]
for protection, tls in (("explicit", "explicit"), ("implicit", "implicit")):
    server = Server(tls)
    e = add("bad", protection, server)
    check(e and "certificate can't be trusted" in e and "nobody Sona trusts" in e,
          f"a certificate nobody signed is refused ({protection})", e)
    check(server.passwords == [] and "bad" not in m.cloud_settings(),
          "  before the password is sent, and nothing is added", server.passwords)
server = Server("no")
e = add("bad", "explicit", server)
check(e and "the server has no protection" in e and "password was not sent" in e,
      "a server without protection is said", e)
check(server.passwords == [] and "bad" not in m.cloud_settings(),
      "  the password is not sent to it all the same", server.passwords)
e = add("bad", "implicit", Server("no"))
check(e and "isn't protected from the start" in e, "nor one that isn't from the start", e)

# ----- not protected, when that was chosen -----
plain = Server("no")
e = add("plain", "none", plain)
kept = m.cloud_settings().get("plain", {})
check(e is None and "tls" not in kept and "explicit_tls" not in kept,
      "not protected: added, when that was chosen", (e, kept))
e = add("bad", "none", Server("only"))
check(e and "only lets people sign in with protection" in e, "a server that wants it is said", e)
e = add("bad", "none", Server("no"), password="wrong")
check(e and "user name or password was not accepted" in e, "a wrong password is said", e)

# ----- changing it -----
with open(SERVERS, "w") as f:
    json.dump({plain.port: "no"}, f)
before = m.cloud_settings()["plain"]
e = change("plain", "explicit", plain.port)
check(e and "Nothing was changed" in e and "has no protection" in e
      and m.cloud_settings()["plain"] == before, "protection it hasn't got: nothing changes", e)
os.environ["SSL_CERT_FILE"] = CERT
both = Server("explicit")
check(add("both", "none", both) is None and change("both", "explicit", both.port) is None
      and m.cloud_settings()["both"].get("explicit_tls") == "true", "it can be turned on later")
check(change("both", "none", both.port) is None
      and "explicit_tls" not in m.cloud_settings()["both"], "and off")

with open(os.path.join(TOP, "sona-tools/sona")) as f:
    check("no_check_certificate" not in f.read() + calls(),
          "bad certificates are never told to be accepted")
# What other servers say, in rclone's words.
for err, protection, words in (
        ('500 "auth not understood"', "explicit", "has no protection"),
        (": 502 command not implemented.", "explicit", "has no protection"),
        (": 504 security mechanism not implemented", "explicit", "has no protection"),
        ("x509: certificate has expired or is not yet valid", "explicit", "it has expired"),
        ("421 tls is required", "none", "with protection"),
        ("530 user cannot log in.", "explicit", "was not accepted")):
    got = m.ftp_problem(err, protection)
    check(got and words in got, f"understood: {err}", got)
check(m.ftp_problem("dial tcp 1.2.3.4:21: connect: connection refused", "explicit") is None,
      "a server that can't be reached is left to the usual words")

if failures:
    print(f"\n{len(failures)} failed: " + "; ".join(failures))
    sys.exit(1)
print("\nall passed")
