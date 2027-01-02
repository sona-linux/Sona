#!/usr/bin/env bash
# checks/package-files-real-test.sh: package files from the internet, as
# people download them, each installed with "sona package", tried, and removed.
#
#     checks/package-files-real-test.sh SONA KIND...
#
# SONA is Sona Manager's program (sona-manager's bin/sona). It installs into
# the nix profile of whoever runs it, and downloads from the internet, so it is
# not one of "nix flake check"'s checks: run it by hand, on a computer or in a
# virtual machine where that is fine, after a change to
# sona-tools/sona_package_files.py or package-files/. KIND is one or more of
# the names of the functions below, without "try_"; all of them if left out.

set -euo pipefail
sona=$1
shift
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"

get() { curl -fsSL --retry 5 --retry-all-errors -o "$1" "$2"; }
say() { printf '\n=== %s\n' "$*"; }
# The name of a package's newest file in a Debian mirror's folder.
newest() { curl -fsSL "$1" | grep -o "href=\"$2\"" | cut -d'"' -f2 | sort -V | tail -1; }

# install FILE NAME: and it has to be in the list.
install() {
  "$sona" package look "$1"
  "$sona" package install --yes "$1"
  "$sona" package list | tee list
  grep -q "^$2: " list
}
remove() {
  "$sona" package remove "$1"
  if "$sona" package list | grep -q "^$1: "; then echo "$1 is still there"; exit 1; fi
}
# has FILE WORDS: the words are in it.
has() { grep -q -- "$2" "$1" || { echo "no \"$2\" in $1:"; head -20 "$1"; exit 1; }; }
run() { timeout 60 "$HOME/.nix-profile/bin/$1" "${@:2}"; }

debian=https://deb.debian.org/debian/pool/main

# A program with a library and data of its own in two more packages beside it.
try_deb() {
  say "Debian: eSpeak NG with its library and its data"
  for p in espeak-ng_ espeak-ng-data_ libespeak-ng1_; do
    f=$(newest $debian/e/espeak-ng/ "${p}[^\"]*_amd64.deb")
    get "$f" "$debian/e/espeak-ng/$f"
  done
  install espeak-ng_*.deb espeak-ng
  run espeak-ng --version | tee said
  has said "eSpeak NG"
  run espeak-ng -w hello.wav "hello from Debian"
  test "$(stat -c %s hello.wav)" -gt 20000
  remove espeak-ng
}

# A game with a window, whose pictures and sounds are in another package.
try_game() {
  say "Debian: a game with its data"
  for p in supertux_ supertux-data_; do
    f=$(newest $debian/s/supertux/ "${p}[^\"]*\(amd64\|all\).deb")
    get "$f" "$debian/s/supertux/$f"
  done
  "$sona" package look supertux_*.deb | tee said
  has said "It needs supertux-data, which is in the same folder"
  # Debian's newest can need a library in a version that NixOS doesn't have.
  # Sona Manager then says which packages have it: this does as it says.
  for _ in 1 2 3; do
    printf 'yes\nno\n' | "$sona" package install supertux_*.deb | tee said || true
    grep -q "Better: download" said || break
    for p in $(sed -n 's/.*Better: download \(.*\) from where.*/\1/p' said | tr -d , | sed 's/ and / /'); do
      # Where Debian has it: the folder is named after its source.
      source=$(curl -fsSL "https://packages.debian.org/sid/$p" | grep -o 'href="/source/sid/[^"]*"' | head -1 | cut -d/ -f4 | tr -d '"')
      f=$(newest "$debian/${source:0:1}/$source/" "${p}_[^\"]*_\(amd64\|all\).deb")
      get "$f" "$debian/${source:0:1}/$source/$f"
      echo "Got $f"
    done
  done
  install supertux_*.deb supertux
  run supertux2 --version | tee said
  has said "supertux2"
  # It goes on until it is stopped: that it found its data, too.
  code=0
  SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy timeout 20 "$HOME/.nix-profile/bin/supertux2" --renderer sdl || code=$?
  test $code = 124
  remove supertux
}

# A speech engine for Speech Dispatcher.
try_voice() {
  say "Debian: a speech engine"
  f=$(newest $debian/s/speech-dispatcher/ "speech-dispatcher-espeak-ng_[^\"]*_amd64.deb")
  get "$f" "$debian/s/speech-dispatcher/$f"
  install "$f" speech-dispatcher-espeak-ng
  # Not in the place of Sona's own, where that is set up.
  engine=~/.local/libexec/speech-dispatcher-modules/sd_espeak-ng
  if grep -qs '"espeak-ng"' /etc/speech-dispatcher/speechd.conf; then engine=$engine-2; fi
  printf 'INIT\nQUIT\n' | timeout 60 "$engine" ~/.config/speech-dispatcher/modules/"${engine##*/sd_}".conf | tee said
  has said "299"
  remove speech-dispatcher-espeak-ng
  test -z "$(ls ~/.local/libexec/speech-dispatcher-modules)"
}

try_rpm() {
  say "Fedora: sl, an .rpm"
  base=https://dl.fedoraproject.org/pub/fedora/linux/releases
  release=$(curl -fsSL $base/ | grep -oE 'href="[0-9]+/' | tr -dc '0-9\n' | sort -n | tail -1)
  f=$(newest "$base/$release/Everything/x86_64/os/Packages/f/" "figlet-[^\"]*x86_64.rpm")
  get "$f" "$base/$release/Everything/x86_64/os/Packages/f/$f"
  install "$f" figlet
  run figlet Sona | tee said
  has said "____"
  remove figlet
}

try_arch() {
  say "Arch: an Arch package"
  get figlet.pkg.tar.zst https://archlinux.org/packages/extra/x86_64/figlet/download/
  install figlet.pkg.tar.zst figlet
  run figlet Sona | tee said
  has said "____"
  remove figlet
}

try_appimage() {
  say "An AppImage"
  get appimagetool-x86_64.AppImage https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  install appimagetool-x86_64.AppImage appimagetool
  run appimagetool --version 2>&1 | tee said
  has said "appimagetool"
  remove appimagetool
}

try_snap() {
  say "A snap"
  url=$(curl -fsSL -H 'Snap-Device-Series: 16' 'https://api.snapcraft.io/v2/snaps/info/hello?fields=download' \
    | grep -oE 'https://[^"]*\.snap' | head -1)
  get hello.snap "$url"
  install hello.snap hello
  run hello | tee said
  has said "Hello, world!"
  remove hello
}

try_archive() {
  say "An archive with a ready-made program"
  get ripgrep.tar.gz https://github.com/BurntSushi/ripgrep/releases/download/14.1.1/ripgrep-14.1.1-x86_64-unknown-linux-musl.tar.gz
  install ripgrep.tar.gz ripgrep
  run ripgrep --version | tee said
  has said "ripgrep 14"
  remove ripgrep
}

try_nix() {
  say "A Nix recipe"
  cat > greeting.nix <<'N'
{ writeShellScriptBin }: writeShellScriptBin "greeting" "echo hello from a recipe"
N
  install greeting.nix greeting
  run greeting | tee said
  has said "hello from a recipe"
  # A recipe can't read the person's files while it is built.
  echo "a secret" > ~/secret
  cat > reader.nix <<'N'
{ writeShellScriptBin }: writeShellScriptBin "reader" (builtins.readFile (/. + builtins.getEnv "HOME" + "/secret"))
N
  sed "s|builtins.getEnv \"HOME\"|\"$HOME\"|" reader.nix > reader2.nix
  for f in reader.nix reader2.nix; do
    if "$sona" package install --yes $f > said 2>&1; then cat said; exit 1; fi
    tail -3 said
  done
  if grep -rqs "a secret" /nix/store/*-reader*; then exit 1; fi
  # Only it, and not what it was built with.
  test "$(grep -c '^ *"/nix/store' ~/.local/state/sona/package-files.json)" = 1
  remove greeting
}

# One of the packages that are given out for Sona itself, such as a voice.
try_closure() {
  say "A package for Sona (NAME.nix-closure.xz)"
  # Made here, so that no store on the internet has it: it has to come out of
  # the file.
  path=$(nix --extra-experimental-features 'nix-command flakes' build --impure --no-link --print-out-paths \
    --expr '(import (builtins.getFlake "nixpkgs").outPath { }).writeShellScriptBin "sona-hello" "echo hello from the file"')
  nix-store --query --requisites "$path" | xargs nix-store --export | xz -0 > sona-hello-x86_64-linux.nix-closure.xz
  nix-store --delete "$path"
  test ! -e "$path"
  install sona-hello-x86_64-linux.nix-closure.xz sona-hello
  run sona-hello | tee said
  has said "hello from the file"
  # Under a name made from what is in it, not the one it claims.
  test ! -e "$path"
  remove sona-hello
}

# source_get SOURCE NAME: installs it from there, and it has to be in the list.
source_get() {
  say "From the package source $1: $2"
  "$sona" package search "$2" | tee found
  grep -q "^$1/$2: " found
  "$sona" package get --yes "$1/$2"
  "$sona" package list | tee list
  grep -q "^$2: " list
}

# Debian's own list, read by apt: a game that comes with its data, a library
# that nixpkgs doesn't have in that version and fonts, and a plain program.
try_debian() {
  source_get debian supertux
  run supertux2 --version | tee said
  has said "supertux2"
  code=0
  SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy timeout 20 "$HOME/.nix-profile/bin/supertux2" --renderer sdl || code=$?
  test $code = 124
  "$sona" package update | tee said
  has said "is the newest"
  remove supertux
  source_get debian cowsay
  run cowsay "hello from Debian" | tee said
  has said "hello from Debian"
  remove cowsay
}

try_ubuntu() {
  "$sona" package sources on ubuntu
  source_get ubuntu figlet
  run figlet Sona | tee said
  has said "____"
  remove figlet
  source_get ubuntu gnome-mines
  run gnome-mines --version 2>&1 | tee said
  has said "gnome-mines"
  remove gnome-mines
  "$sona" package sources off ubuntu
  test ! -e ~/.cache/sona/package-sources/ubuntu
}

# page COMMAND: the browser shows a page that it was given.
page() {
  timeout 90 "$HOME/.nix-profile/bin/$1" --headless --disable-gpu --user-data-dir="$work/profile-$1" \
    --dump-dom 'data:text/html,<p id=a>x</p><script>a.textContent="it "+"works"</script>' | tee said
  has said "it works"
}

# The programs that their makers give out themselves.
try_chrome() { source_get chrome google-chrome-stable; page google-chrome-stable; remove google-chrome-stable; }
try_edge() { source_get edge microsoft-edge-stable; page microsoft-edge-stable; remove microsoft-edge-stable; }
try_firefox() {
  source_get firefox firefox
  run firefox --version | tee said
  has said "Mozilla Firefox"
  run firefox --headless --screenshot "$work/firefox.png" 'data:text/html,works'
  test -s firefox.png
  remove firefox
}
try_code() { source_get code code; run code --version | tee said; has said "x64"; remove code; }
try_sublime() { source_get sublime sublime-text; run subl --version | tee said; has said "Sublime Text"; remove sublime-text; }
# A program with a window goes on until it is stopped.
window() {
  code=0
  timeout 40 "$HOME/.nix-profile/bin/$1" > said 2>&1 || code=$?
  tail -20 said
  test $code = 124
}
try_signal() { source_get signal signal-desktop; window signal-desktop; remove signal-desktop; }
# Brave gets parts of itself when it starts, and prints no page before that.
try_brave() {
  source_get brave brave-browser
  run brave-browser --version | tee said
  has said "Brave Browser"
  window brave-browser
  remove brave-browser
}
try_element() { source_get element element-desktop; window element-desktop; remove element-desktop; }

# The AUR: two programs in C that are built here, and a recipe in a file, which looks where it shouldn't.
try_aur() {
  "$sona" package sources on aur
  echo "a secret" > ~/secret
  "$sona" package recipe cbonsai | tee said
  has said "pkgname=cbonsai"
  source_get aur cbonsai
  TERM=xterm run cbonsai -p -L 5 | tee said
  test -s said
  remove cbonsai
  source_get aur vitetris
  "$sona" package update | tee said
  has said "is the newest"
  remove vitetris
  mkdir -p recipe
  cat > recipe/PKGBUILD <<'RECIPE'
pkgname=nosy
pkgver=1
pkgrel=1
pkgdesc="Looks where it shouldn't"
arch=(any)
makedepends=(cmake)
package() {
  mkdir -p "$pkgdir/usr/bin"
  { cmake --version | head -1; ls -A /home /root /run/user /mnt || true; cat /home/*/secret || true; env; } > "$srcdir/saw" 2>&1
  { echo '#!/bin/sh'; echo "cat <<'E'"; cat "$srcdir/saw"; echo E; } > "$pkgdir/usr/bin/nosy"
  chmod 755 "$pkgdir/usr/bin/nosy"
}
RECIPE
  SECRET_IN_ENVIRONMENT=hidden install recipe/PKGBUILD nosy
  run nosy | tee said
  has said "cmake version"
  if grep -E "a secret|hidden" said; then
    echo "The recipe saw what it shouldn't."
    exit 1
  fi
  remove nosy
  "$sona" package sources off aur
}

# Ones that their maker built, which most of the liked ones are. What this
# computer has of the same name stays the one in use, so it goes first.
try_aurready() {
  "$sona" package sources on aur
  source_get aur google-chrome
  page google-chrome-stable
  remove google-chrome
  source_get aur visual-studio-code-bin
  run code --version | tee said
  has said "x64"
  remove visual-studio-code-bin
  source_get aur spotify
  window spotify
  remove spotify
  "$sona" package sources off aur
}
# One in Python, with modules, and a voice.
try_aurpython() {
  "$sona" package sources on aur
  source_get aur python-edge-tts
  run edge-tts --help | tee said
  has said "usage: edge-tts"
  remove python-edge-tts
  source_get aur piper-tts-bin
  remove piper-tts-bin
  "$sona" package sources off aur
}

if [ $# = 0 ]; then
  set -- deb game voice rpm arch appimage snap archive nix closure \
    debian ubuntu chrome edge brave firefox code sublime signal element aur aurready aurpython
fi
for kind; do "try_$kind"; done
say "All of it worked."
