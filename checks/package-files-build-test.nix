# checks/package-files-build-test.nix: two packages of another Linux, made up
# here, that Nix really makes into packages for Sona
# (sona-tools/package-files/default.nix) and that really run: programs that look
# for Linux's own loader in /lib64, their own library and files in /usr, a
# library from nixpkgs that only the list of libraries knows, one whose file
# has another name than is written in it, and, for one from an archive, a
# folder to save in. In the package-files check
# (flake.nix).

{ pkgs }:

let
  inherit (pkgs) lib;
  tools = ../sona-tools;
  libraries = builtins.fromJSON (builtins.readFile (tools + "/package-files/libraries.json"));
  # The nixpkgs program that has this library, by the list.
  has = library: lib.head (lib.attrNames (lib.filterAttrs (_: libs: lib.elem library (lib.splitString " " libs)) libraries));

  files = pkgs.runCommandCC "space-files" { nativeBuildInputs = [ pkgs.patchelf ]; buildInputs = [ pkgs.libsndfile ]; } ''
    cat > own.c <<EOF
    #include <stdio.h>
    void words(void) {
      char line[80] = "";
      FILE *f = fopen("/usr/share/space/words", "r");
      if (f && fgets(line, sizeof line, f)) printf("%s", line);
    }
    EOF
    # As Debian's libcurl-gnutls.so.4: nixpkgs has a file of that name, with
    # the name libcurl.so.4 written in it.
    echo 'const char *curl_version(void) { return ""; }' > curl.c
    $CC -shared -fPIC -o libcurl-gnutls.so -Wl,-soname,libcurl-gnutls.so.4 curl.c
    cat > space.c <<EOF
    #include <sndfile.h>
    #include <stdio.h>
    #include <stdlib.h>
    void words(void);
    const char *curl_version(void);
    int main(int count, char **said) {
      words();
      printf("%s\n%s\n", sf_version_string(), count > 1 ? said[1] : "nothing");
      printf("%s\n", getenv("HOME"));
      printf("%s\n", curl_version());
      return system("python3 -c 'import yaml; print(\"yaml\", yaml.safe_load(\"1\"))'");
    }
    EOF
    mkdir -p $out/usr/{bin,lib/space,share/space,share/applications}
    $CC -shared -fPIC -o $out/usr/lib/space/libown.so.1 -Wl,-soname,libown.so.1 own.c
    ln -s libown.so.1 libown.so; cp $out/usr/lib/space/libown.so.1 .
    $CC -o $out/usr/bin/space space.c -L. -lown -lcurl-gnutls -lsndfile
    # As another Linux has them: nothing of Nix's store in them.
    patchelf --set-interpreter /lib64/ld-linux-x86-64.so.2 --set-rpath /usr/lib/space $out/usr/bin/space
    patchelf --remove-rpath $out/usr/lib/space/libown.so.1
    echo "from its own files" > $out/usr/share/space/words
    printf '[Desktop Entry]\nType=Application\nName=Space\nExec=/usr/bin/space menu\n' \
      > $out/usr/share/applications/space.desktop
  '';
  archive = pkgs.runCommand "saver-files" { } ''
    mkdir -p $out/opt/saver
    printf '#!/bin/bash\necho "$(cat score 2>/dev/null || echo 0)1" > score\ncat score; pwd\n' > $out/opt/saver/saver
    chmod +x $out/opt/saver/saver
  '';
  make = files: spec: import (tools + "/package-files") {
    inherit files;
    nixpkgs = pkgs.path;
    inherit (pkgs.stdenv.hostPlatform) system;
    tool = tools + "/sona_package_files.py";
    spec = builtins.toFile "spec.json" (builtins.toJSON ({
      version = "1.0"; about = "Made up"; env = { }; libs32 = [ ]; multi = false; libs = [ ];
      programs = { }; python = ""; modules = { }; writable = ""; desktops = "usr/share/applications";
    } // spec));
  };
  space = make files {
    pname = "space"; title = "Space"; kind = "deb";
    commands.space.run = [ "/usr/bin/space" ];
    libs = [ (has "libsndfile.so.1") (has "libcurl-gnutls.so.4") ];
    programs = { sox = "sox"; zz-nobody-has-this = "nobody-has-this"; };
    python = "python3"; modules = { pyyaml = "yaml"; };
  };
  saver = make archive {
    pname = "saver"; title = "Saver"; kind = "archive"; desktops = "opt/saver"; writable = "/opt/saver";
    commands.saver = { run = [ "./saver" ]; "in" = "/opt/saver"; };
  };
in
pkgs.runCommand "sona-package-files-build-test" { nativeBuildInputs = [ pkgs.jq ]; } ''
  export HOME=$TMPDIR/home; mkdir -p $HOME
  report=${space}/share/sona-package/space.json
  cat $report
  test "$(jq -c '[.missing, .unknown, .menu[0][0]]' $report)" = '[[],["nobody-has-this"],"Space"]'
  ${space}/bin/space "two words" | tee said
  grep -qx "from its own files" said
  grep -q "^libsndfile" said
  grep -qx "two words" said
  grep -qx "$HOME" said
  grep -qx "yaml 1" said
  grep -q "^libcurl/.*GnuTLS" said
  # The menu entry starts it too.
  $(sed -n 's/^Exec=//p' ${space}/share/applications/space.desktop) | grep -qx menu
  ${saver}/bin/saver
  ${saver}/bin/saver | tee said
  grep -qx 011 said
  grep -qx /opt/saver said
  test "$(cat $HOME/.local/share/sona/package-files/saver/files/score)" = 011
  echo "Packages of another Linux run." | tee $out
''
