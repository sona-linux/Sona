# package-files/makepkg.nix: a view of the files as Arch Linux has them, in
# which Arch's makepkg follows a recipe from the AUR (sona_package_aur.py).
#
# names is a file with {Arch's name: [what it may be called in nixpkgs]}.
# The result has run, which runs a command in there, and unknown, the names
# that nixpkgs doesn't have.
#
# A recipe is a program by somebody that nobody checked. It runs as the
# person, but of this computer's files it sees only its own folder
# (SONA_RECIPE, which is /build there), the folder for what it makes
# (SONA_MADE), /nix/store and /etc. It has the internet, to download what it
# builds.

{ nixpkgs, names, system ? builtins.currentSystem }:

let
  pkgs = import nixpkgs { inherit system; config.allowUnfree = true; overlays = [ ]; };
  inherit (pkgs) lib;
  asked = builtins.fromJSON (builtins.readFile names);

  get = name:
    let
      p = lib.attrByPath (lib.splitString "." name) null pkgs;
      r = builtins.tryEval (if lib.isDerivation p then builtins.seq p.drvPath p else null);
    in
    if r.success then r.value else null;
  found = lib.mapAttrs (_: guesses: lib.findFirst (p: p != null) null (map get guesses)) asked;
  here = lib.filter (p: p != null) (lib.attrValues found);
  # Python finds its modules only when they are put together with it.
  python = pkgs.python3.withPackages (ps: [ ps.setuptools ps.wheel ps.build ps.installer ]
    ++ lib.filter (p: (p.pythonModule or null) == pkgs.python3) here);

  # makepkg lays out the files with fakeroot, where a program thinks that it
  # is the administrator. The real one knows no newer way to change what may
  # be done with a file (fchmodat2, which install uses), so every program
  # came out as one that can't be run. Here the kernel does it: the person is
  # called root, and can do no more than before.
  owners = pkgs.runCommand "owners" { } ''
    mkdir -p $out/bin
    for name in chown chgrp; do
      # There is nobody else in there that a file could belong to.
      printf '#!%s\n%s "$@" 2> /dev/null || true\n' ${pkgs.runtimeShell} ${pkgs.coreutils}/bin/$name > $out/bin/$name
      chmod +x $out/bin/$name
    done
  '';
  asRoot = pkgs.writeShellScriptBin "fakeroot" ''
    if [ "$1" = -- ]; then shift; fi
    export FAKEROOTKEY=none PATH=${owners}/bin:$PATH
    exec ${pkgs.util-linux}/bin/unshare --user --map-root-user -- "$@"
  '';

  # Arch's base-devel and base: what every recipe may use without a word.
  base = with pkgs; [
    pacman asRoot bash coreutils findutils diffutils gnugrep gnused gawk gnutar gzip bzip2 xz zstd
    libarchive unzip which file curl cacert git openssl gnupg util-linux less
    gcc binutils gnumake pkg-config autoconf automake libtool m4 bison flex patch gettext texinfo groff
    perl glibc linuxHeaders
  ];

  settings = pkgs.writeText "makepkg.conf" ''
    DLAGENTS=('file::/usr/bin/curl -qgC - -o %o %u'
              'ftp::/usr/bin/curl -qgfC - --ftp-pasv --retry 3 --retry-delay 3 -o %o %u'
              'http::/usr/bin/curl -qgb "" -fLC - --retry 3 --retry-delay 3 -o %o %u'
              'https::/usr/bin/curl -qgb "" -fLC - --retry 3 --retry-delay 3 -o %o %u')
    VCSCLIENTS=('bzr::breezy' 'fossil::fossil' 'git::git' 'hg::mercurial' 'svn::subversion')
    CARCH="${pkgs.stdenv.hostPlatform.uname.processor}"
    CHOST="${pkgs.stdenv.hostPlatform.uname.processor}-pc-linux-gnu"
    CFLAGS="-O2 -pipe"
    CXXFLAGS="$CFLAGS"
    MAKEFLAGS="-j$SONA_JOBS"
    BUILDENV=(!distcc color !ccache !check !sign)
    OPTIONS=(strip docs !libtool !staticlibs emptydirs zipman purge !debug !lto !autodeps)
    INTEGRITY_CHECK=(sha256)
    STRIP_BINARIES="--strip-all"
    STRIP_SHARED="--strip-unneeded"
    STRIP_STATIC="--strip-debug"
    MAN_DIRS=(usr{,/local}{,/share}/{man,info})
    DOC_DIRS=(usr/{,local/}{,share/}{doc,gtk-doc})
    PURGE_TARGETS=(usr/{,share}/info/dir .packlist *.pod)
    COMPRESSZST=(zstd -c -q -1 -T0 -)
    PKGEXT='.pkg.tar.zst'
    SRCEXT='.src.tar.gz'
    PKGDEST=/made
    PACKAGER="Made on this computer"
  '';
  # What nixpkgs' compiler adds to a program by itself, by the name it uses.
  target = lib.replaceStrings [ "-" "." ] [ "_" "_" ] pkgs.stdenv.hostPlatform.config;

  view = pkgs.buildFHSEnv {
    name = "sona-makepkg";
    targetPkgs = _: base ++ [ python ] ++ lib.filter (p: !(p ? pythonModule)) here;
    extraOutputsToInstall = [ "dev" "out" "lib" "bin" ];
    profile = ''
      export HOME=/build/.home MAKEPKG_CONF=${settings} SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt
      export GIT_SSL_CAINFO=$SSL_CERT_FILE CURL_CA_BUNDLE=$SSL_CERT_FILE GOTOOLCHAIN=auto
      export XDG_CACHE_HOME=$HOME/.cache GOPATH=$HOME/go CARGO_HOME=$HOME/cargo npm_config_cache=$HOME/npm
      export PATH=/usr/bin:/usr/sbin
      # nixpkgs' CMake looks in no place by itself.
      export CMAKE_PREFIX_PATH=/usr CMAKE_LIBRARY_PATH=/usr/lib CMAKE_INCLUDE_PATH=/usr/include
      # The program is to run in a view like this one too (default.nix), with
      # libraries that are looked up in there: not with those of today's
      # Nix store, which may be cleaned away.
      export NIX_DYNAMIC_LINKER_${target}=${{
        x86_64 = "/lib64/ld-linux-x86-64.so.2";
        aarch64 = "/lib/ld-linux-aarch64.so.1";
      }.${pkgs.stdenv.hostPlatform.uname.processor}}
      export NIX_DONT_SET_RPATH_${target}=1
      mkdir -p "$HOME"
      cd /build
    '';
    runScript = pkgs.writeShellScript "start" ''exec "$@"'';
    chdirToPwd = false;
    unshareIpc = true;
    unsharePid = true;
    extraPreBwrapCmds = ''
      # Without this, every folder there is at the top is in the view.
      for dir in /*; do ignored+=("$dir"); done
    '';
    extraBwrapArgs = [
      "--tmpfs /tmp" "--tmpfs /run" "--tmpfs /nix/var" "--dir /var/lib/pacman/local" "--symlink /run /var/run"
      "--new-session"
      # Names on the internet are looked up through these.
      "--ro-bind-try /run/systemd/resolve /run/systemd/resolve" "--ro-bind-try /run/nscd /run/nscd"
      "--ro-bind-try /run/NetworkManager/resolv.conf /run/NetworkManager/resolv.conf"
      "--bind \"$SONA_RECIPE\" /build" "--bind \"$SONA_MADE\" /made"
    ];
  };
in
pkgs.runCommand "sona-makepkg-view"
{
  unknown = lib.concatStringsSep "\n" (lib.attrNames (lib.filterAttrs (_: p: p == null) found));
  passAsFile = [ "unknown" ];
  preferLocalBuild = true;
  allowSubstitutes = false;
} ''
  mkdir $out
  ln -s ${view}/bin/sona-makepkg $out/run
  cp $unknownPath $out/unknown
''
