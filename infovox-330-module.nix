# infovox-330-module.nix: Infovox 330 on a Sona computer, when added in Sona Manager
# (sona add infovox-330). It comes from infovox-330.nix and is a Speech Dispatcher
# engine: for Linda's Speech Dispatcher choice, Orca, Fenrir and Sona Manager's
# Speech category. Try it in a terminal: spd-say -o infovox330 "Hello."

{ config, lib, pkgs, ... }:

let
  enabled = config.sona.programs.infovox-330.enable;
  voice = pkgs.callPackage ./infovox-330.nix { };
in
{
  config = lib.mkIf enabled {
    environment.systemPackages = [ voice ];
    services.speechd.config = lib.mkAfter ''
      AddModule "infovox330" "${voice}/libexec/speech-dispatcher-modules/sd_infovox330" "infovox330.conf"
    '';
    environment.etc."speech-dispatcher/modules/infovox330.conf".source =
      "${voice}/etc/speech-dispatcher/modules/infovox330.conf";
  };
}
