# infovox-330.nix: Infovox 330, sixteen voices in twelve languages, for Speech Dispatcher,
# ported by joshknnd1982 (Sona Manager: "Infovox 330"; sona add infovox-330).
# The engine and its voices are the original ones for Windows, by
# Babel-Infovox AB. They are freeware, not free software: the porter asked
# Acapela Group about the Infovox engines and was told so, and says that the
# owner gave permission to pass this one on. A small 32-bit Linux program
# loads them itself, without Wine; that part is under the MIT license.
# infovox_host.dll, which comes with it, switches the engine's own license
# check off. It is never put in Sona's store of ready-built parts.
#
# The recipe is package.nix in its own repository, one exact commit of it
# (program-versions.json). It checks the engine as it is built: the module
# must load, say a sentence with every voice, obey every setting and stop at
# once. infovox-330-module.nix gives the voice to everybody on the computer.

{ lib, callPackage, buildEnv, fetchFromGitHub
, sonaVersions ? import ./program-versions.nix lib }:

let
  own = callPackage "${fetchFromGitHub {
    owner = "sona-linux";
    repo = "infovox330sapi5";
    inherit (sonaVersions.infovox-330) rev hash;
  }}/package.nix" { };
in
# Without the command and the menu entry that set a voice up for one person.
buildEnv {
  name = "sona-infovox-330-${sonaVersions.infovox-330.version}";
  paths = [ own ];
  pathsToLink = [ "/bin" "/etc" "/lib" "/libexec" "/share/doc" ];
  postBuild = "rm -f $out/bin/*-voice-setup $out/bin/*-linda-setup";
  inherit (own) meta;
  passthru = { inherit own; };
}
