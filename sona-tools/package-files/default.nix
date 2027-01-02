# package-files/default.nix: makes a Nix package of a package file that was
# made for another Linux (sona_package_files.py, beside this folder, has
# unpacked it and written down in spec what its programs need).
#
# The programs are not changed. They run in nixpkgs' buildFHSEnv: a view of
# the files with /usr, /lib and /opt as on other Linuxes, with the package's
# own files in it, and everything else (the home folder, sound, the screen,
# the accessibility bus, Speech Dispatcher) as it is. The libraries every
# desktop program expects are the ones nixpkgs gives AppImages, which a Sona
# computer has already; the others are added by what the programs name.

{ nixpkgs, spec, tool, system ? builtins.currentSystem
  # The package's files, when they are in the store already (the test,
  # checks/package-files-build-test.nix).
, files ? null }:

let
  s = builtins.fromJSON (builtins.readFile spec);
  pkgs = import nixpkgs { inherit system; config.allowUnfree = true; overlays = [ ]; };
  inherit (pkgs) lib;

  # The program called name in set, or null: when there is none, when it
  # is marked unsafe or broken, or when it is not for this computer.
  get = set: name:
    let
      p = lib.attrByPath (lib.splitString "." name) null set;
      r = builtins.tryEval (if lib.isDerivation p then builtins.seq p.drvPath p else null);
    in
    if r.success then r.value else null;
  some = set: names: lib.filter (p: p != null) (map (get set) names);

  # What it asks for that nixpkgs doesn't have, by the name it used.
  unknown = lib.unique (lib.attrValues (lib.filterAttrs (name: _: get pkgs name == null) s.programs)
    ++ lib.attrValues (lib.filterAttrs (name: _: get python.pkgs name == null) s.modules));

  # Python of the version the package has parts for, when nixpkgs has it.
  python = let p = if s.python == "" then null else get pkgs s.python; in
    if p == null then pkgs.python3 else p;
  pythonHere = python.withPackages (ps: some ps (lib.attrNames s.modules));

  tree = if files != null then files
    else builtins.path { path = s.tree; name = "${s.pname}-files"; };
  module = builtins.path { path = tool; name = "sona_package_files.py"; };
  run = "${pkgs.python3}/bin/python3 -I ${module}";
  base = pkgs.appimageTools.defaultFhsEnvArgs;

  there = pkgs.buildFHSEnv {
    inherit (s) pname version;
    executableName = "run";
    targetPkgs = p: base.targetPkgs p
      # spd-say, and what a speech engine or a game needs to talk.
      ++ [ p.speechd p.libnotify p.glib p.gobject-introspection ]
      ++ lib.optional (s.python != "") pythonHere
      ++ some p s.libs
      ++ some p (lib.attrNames s.programs);
    multiArch = s.multi;
    multiPkgs = p: base.multiPkgs p ++ [ p.libpulseaudio p.alsa-plugins ] ++ some p s.libs32;
    extraBuildCommands = ''
      ${run} merge ${tree} $out ${s.writable}
      ${run} names ${tree} $out ${pkgs.patchelf}/bin/patchelf
      # What a GNOME program's settings are made of: without it, it ends at
      # once. A snap has its own in another folder.
      schemas=$out/usr/share/glib-2.0/schemas
      for own in ${tree}/usr/share/glib-2.0/schemas ${tree}/snap/*/current/usr/share/glib-2.0/schemas; do
        if [ -d "$own" ]; then
          chmod u+w $out/usr/share
          mkdir -p "$schemas"
          chmod -R u+w $out/usr/share/glib-2.0
          cp -n "$own"/*.xml "$own"/*.override "$schemas"/ 2>/dev/null || true
          rm -f "$schemas/gschemas.compiled"
          ${pkgs.glib.dev}/bin/glib-compile-schemas "$schemas"
        fi
      done
    '';
    profile = ''
      export PATH="/usr/local/bin:/usr/games:/usr/local/games:$PATH"
      export GI_TYPELIB_PATH="/usr/lib/girepository-1.0:/usr/lib/x86_64-linux-gnu/girepository-1.0''${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
      # The desktop's own Qt parts are for another version of Qt than the
      # one a package brings.
      unset QT_PLUGIN_PATH QML2_IMPORT_PATH NIXPKGS_QT6_QML_IMPORT_PATH
    '' + lib.concatStrings (lib.mapAttrsToList (name: value: ''
      export ${name}="${value}"
    '') s.env);
    runScript = pkgs.writeShellScript "start" ''exec "$@"'';
    # It goes on when the program that started it (the menu, the file
    # manager) ends.
    dieWithParent = false;
    extraBwrapArgs = lib.optional (s.writable != "") ''--bind "$SONA_PACKAGE_OWN/files" ${s.writable}'';
  };

  # A program from an archive runs in a copy of its own, in the home folder
  # (own in sona_package_files.py says why).
  start =
    if s.writable == "" then "${there}/bin/run"
    else pkgs.writeShellScript "run" ''
      export SONA_PACKAGE_OWN="''${XDG_DATA_HOME:-$HOME/.local/share}/sona/package-files/${s.pname}"
      if [ "$(cat "$SONA_PACKAGE_OWN/from" 2>/dev/null)" != "${tree}${s.writable}" ]; then
        if ! ${run} own ${tree}${s.writable} "$SONA_PACKAGE_OWN"; then
          ${pkgs.libnotify}/bin/notify-send ${lib.escapeShellArg "${s.title} can't start"} \
            "Its files couldn't be copied to your home folder. Is the disk full?"
          exit 1
        fi
      fi
      exec ${there}/bin/run "$@"
    '';
in
pkgs.runCommand "${s.pname}-${s.version}"
{
  inherit (s) pname version;
  unknown = lib.concatStringsSep "\n" unknown;
  spec = builtins.toJSON (removeAttrs s [ "tree" ]);
  passAsFile = [ "spec" ];
  preferLocalBuild = true;
  allowSubstitutes = false;
  meta.description = s.about;
} ''
  ${run} finish $specPath ${tree} ${start} ${there.fhsenv} ${pkgs.runtimeShell} $out
''
