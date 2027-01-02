# klango.nix: Klango 4, the desktop program of the Klango network
# (klango.online): forums, messages, conferences, blogs, radio, podcasts, a
# media player and add-on programs, made for blind people.
#
# Klango talks by itself (OpenEVV and eSpeak NG, both its own) and has no
# window for a screen reader to read, so Linda stays quiet while it runs.
#
# It has an official Linux build, with its own updater. That is what this
# starts. The start script (klango):
#   - On the first start, asks Klango's download page for the newest Linux
#     archive, downloads it and unpacks it into ~/.local/share/sona-klango.
#     That needs no root. The page gives no fingerprint to check it against:
#     it comes over https from klango.online only, and is not used unless the
#     whole archive is sound. Klango's own data (settings, login, logs) is in
#     ~/.klango4, as on any computer.
#   - Runs it through nix-ld, which Sona turns on (sona.nix). Klango brings
#     what it needs; the rest is in nix-ld's list already.
#   - On a processor without AVX2 (most from before 2013, and many cheap
#     ones after), puts Linda's OpenEVV library in the place of Klango's.
#     Klango's is made for AVX2 only. Without it, its speech helper ends with
#     "Illegal instruction" and Klango runs without saying one word. Linda's
#     has the same functions and works on every 64-bit processor. An update
#     brings Klango's own back, so this is looked at on every start.
#
# Klango's program files are not kept in Sona's store: Klango replaces them
# itself when it updates, and they are not ours to pass on. They stay in the
# home folder when Klango is removed.

{ lib, stdenvNoCC, writeShellScript, makeDesktopItem, copyDesktopItems,
  coreutils, curl, diffutils, gnugrep, gnutar, gzip, util-linux, openevv-libeci }:

let
  start = writeShellScript "klango" ''
    set -u
    # Its own tools first; the rest of PATH (spd-say, xdg-open) after.
    PATH=${lib.makeBinPath [ coreutils curl diffutils gnugrep gnutar gzip ]}:$PATH
    export PATH

    page=https://klango.online/download
    root="''${XDG_DATA_HOME:-$HOME/.local/share}/sona-klango"
    app="$root/Klango4"

    say() {
      echo "Klango: $1" >&2
      timeout 30 spd-say -P important -w -- "$1" >/dev/null 2>&1 || true
    }
    fail() {
      say "$1"
      exit 1
    }

    install_klango() {
      say "Downloading Klango. It is about 320 megabytes, so this can take a few minutes. Klango starts by itself when it is ready."
      html=$(curl -fsSL --proto '=https' --proto-redir '=https' --max-time 60 "$page") ||
        fail "Klango could not be downloaded. Is the internet connected?"
      url=$(printf '%s' "$html" |
        grep -oE 'https://klango\.online/downloads/klango4/Klango4-[0-9A-Za-z.]+-linux\.tar\.gz' | head -n 1)
      [ -n "$url" ] ||
        fail "Klango's download page has no Linux version that Sona can find, so Klango was not installed."
      mkdir -p "$root"
      work=$(mktemp -d "$root/download.XXXXXX") || fail "Klango could not be installed: the home folder is not writable."
      trap 'rm -rf "$work"' EXIT
      trap 'exit 1' HUP INT TERM
      curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 --max-time 3600 -o "$work/klango.tar.gz" "$url" ||
        fail "The Klango download stopped before it was finished. Start Klango again to try again."
      gzip -t "$work/klango.tar.gz" 2>/dev/null ||
        fail "The Klango download was damaged, so it was not installed. Start Klango again to try again."
      tar -xzf "$work/klango.tar.gz" -C "$work" --no-same-owner 2>"$work/tar.log" && [ -x "$work/Klango4/Klango4" ] ||
        fail "Klango could not be unpacked, so it was not installed. Is there enough free space? It needs about 1.2 gigabytes."
      rm -rf "$app"
      mv "$work/Klango4" "$app"
      rm -rf "$work"
      trap - EXIT HUP INT TERM
    }

    # Two starts at once (Enter pressed twice while it downloads, in silence)
    # would download it twice. The second one only says what is going on.
    if [ ! -x "$app/Klango4" ]; then
      mkdir -p "$root"
      exec 9>"$root/lock"
      if ! ${lib.getExe' util-linux "flock"} -n 9; then
        say "Klango is still being downloaded. It starts by itself when it is ready."
        exit 0
      fi
      [ -x "$app/Klango4" ] || install_klango
      exec 9>&-
    fi

    # The voice for processors without AVX2 (see the top of klango.nix).
    evv="$app/_internal/vendor/openevv_linux/libeci.so.1"
    if [ -e "$evv" ] && ! grep -qw avx2 "''${SONA_KLANGO_CPUINFO:-/proc/cpuinfo}" &&
       ! cmp -s ${openevv-libeci}/lib/libeci.so.1 "$evv"; then
      install -m 755 ${openevv-libeci}/lib/libeci.so.1 "$evv.new" && mv -f "$evv.new" "$evv"
    fi

    # Nix-ld gives downloaded programs their libraries. Where it is not
    # there (not NixOS), the system's own loader is.
    cd "$app" || fail "Klango's folder could not be opened."
    exec ./Klango4 "$@"
  '';
in
stdenvNoCC.mkDerivation {
  pname = "klango";
  version = "4";
  dontUnpack = true;
  nativeBuildInputs = [ copyDesktopItems ];
  desktopItems = [
    (makeDesktopItem {
      name = "klango";
      desktopName = "Klango";
      comment = "Self-voicing audio portal and social network for blind people";
      exec = "klango %f";
      categories = [ "Network" "Chat" ];
      keywords = [ "Klango" "Radio" "Forum" "Podcast" ];
      startupWMClass = "Klango4";
    })
  ];
  installPhase = ''
    runHook preInstall
    install -Dm755 ${start} $out/bin/klango
    runHook postInstall
  '';
  meta = {
    description = "Klango 4, a self-voicing audio portal and social network for blind people";
    homepage = "https://klango.online";
    # Only this recipe is ours; Klango itself is free of charge, not free software.
    platforms = [ "x86_64-linux" ];
    mainProgram = "klango";
  };
}
