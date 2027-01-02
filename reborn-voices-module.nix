# reborn-voices-module.nix: Reborn voices on a Sona computer, when added in
# Sona Manager (sona add reborn-voices). The engines come from
# reborn-voices.nix. Each is a Speech Dispatcher engine of its own, for
# Linda's Speech Dispatcher choice, Orca, Fenrir and Sona Manager's Speech
# category, and the NAME-say commands say a text in a terminal.
# Try one in a terminal: spd-say -o mitalk "Hello."

{ config, lib, pkgs, ... }:

let
  enabled = config.sona.programs.reborn-voices.enable;
  reborn-voices = pkgs.callPackage ./reborn-voices.nix { };
in
{
  config = lib.mkIf enabled {
    environment.systemPackages = [ reborn-voices ];
    services.speechd.config = lib.mkAfter (lib.concatMapStrings (n: ''
      AddModule "${n}" "${reborn-voices}/libexec/speech-dispatcher-modules/sd_${n}" "${n}.conf"
    '') reborn-voices.modules);
    environment.etc = lib.listToAttrs (map (n: {
      name = "speech-dispatcher/modules/${n}.conf";
      value.source = "${reborn-voices}/etc/speech-dispatcher/modules/${n}.conf";
    }) reborn-voices.modules);
  };
}
