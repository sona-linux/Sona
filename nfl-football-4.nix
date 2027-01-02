# nfl-football-4.nix: NFL Football 4, an audio football game by Josh Kennedy,
# inspired by Jim Kitchen's game of that name (Sona Manager: Get Software,
# Games; sona add nfl-football-4). It speaks through Speech Dispatcher.
#
# The recipe is package.nix in its own repository, one exact commit of it
# (program-versions.json). The game's code is under the MIT license. Jim
# Kitchen's 26 original sound files are in it too, and no license covers
# them: SOUNDS_NOTICE.txt there says where they come from. So the package is
# marked as not free, and it never goes into Sona's store of ready-built
# parts (ready-built.py, NEVER).
#
# Wrapped in buildEnv with a static name and meta so looking up its name in
# sona-tools.nix (popularState) does not fetch the repository from GitHub
# during evaluation (which broke offline and no-GitHub installs from the
# install discs).

{ lib, callPackage, buildEnv, fetchFromGitHub
, sonaVersions ? import ./program-versions.nix lib }:

let
  own = callPackage "${fetchFromGitHub {
    owner = "sona-linux";
    repo = "nfl-football-4-audio-game";
    inherit (sonaVersions.nfl-football-4) rev hash;
  }}/package.nix" { };
in
buildEnv {
  name = "nfl-football-4-${sonaVersions.nfl-football-4.version}";
  paths = [ own ];
  passthru = {
    inherit own;
    pname = "nfl-football-4";
    version = sonaVersions.nfl-football-4.version;
  };
  meta = {
    description = "Football game played by keyboard and speech, for blind players";
    homepage = "https://github.com/joshknnd1982/nfl-football-4-audio-game";
    license = [ lib.licenses.mit lib.licenses.unfreeRedistributable ];
    mainProgram = "nfl-football-4";
    platforms = lib.platforms.linux;
  };
}
