# reborn-voices.nix: eleven speech synthesizers of the 1970s to 1990s whose
# engines were rebuilt as portable C, for Speech Dispatcher (Sona Manager:
# "Reborn voices"; sona add reborn-voices): WinSpeech, ProVoice, CyberTalk,
# AcuVoice, SmoothTalker (the voice of Dr. Sbaitso), SoftVoice, Keynote GOLD,
# Infovox 230, Prose 2000, MITalk and Orpheus.
#
# Each is a repository of its own with its own recipe, package.nix, one exact
# commit of it (program-versions.json). What a computer gets from each:
#   libexec/speech-dispatcher-modules/sd_NAME   the speech-dispatcher module:
#       one program with the engine in it, which hands its sound to the
#       server as it is made. No Wine, no emulator and no original files.
#   etc/speech-dispatcher/modules/NAME.conf     its settings
#   bin/NAME-say                                says a text in a terminal
#   bin/NAME-settings                           the engine's own settings, those
#       that a screen reader has no name for; heard from the next message on
#
# They cost nothing, and part of them is free software. The code of WinSpeech,
# ProVoice, CyberTalk, AcuVoice, SmoothTalker, SoftVoice and Keynote GOLD, by
# Josh Kennedy, is under the MIT license. The voice data built into it is not:
# it comes from the original commercial programs, whose owners gave no
# permission that we know of. OpenOrpheus's code is MIT as well, but not its
# voices and language data. Infovox 230 is freeware, as Acapela Group told Josh
# Kennedy. Its code, and that of Prose 2000 and MITalk, began as rommix0's
# projects and has no license yet. So, like DECtalk (dectalk.nix) and Retro
# voices, they are marked unfree, are never put in Sona's store of ready-built
# parts (ready-built.py) and are not carried on the install disc: each
# computer that adds them fetches and builds them itself.
#
# Each recipe tests its engine as it is built: the module must load, list its
# voices, say a sentence with every one of them (up to a limit), send its
# index marks, and stop at once.

{ lib, callPackage, buildEnv, fetchFromGitHub
, sonaVersions ? import ./program-versions.nix lib }:

let
  engine = repo: v:
    let
      own = callPackage "${fetchFromGitHub {
        owner = "sona-linux";
        inherit repo;
        inherit (v) rev hash;
      }}/package.nix" { };
    in
    # Without the command and the menu entry that set a voice up for one
    # person: here reborn-voices-module.nix does it for everybody.
    buildEnv {
      name = "sona-reborn-${lib.getName own}-${v.version}";
      paths = [ own ];
      pathsToLink = [ "/bin" "/etc" "/libexec" "/share/doc" ];
      postBuild = "rm -f $out/bin/*-voice-setup";
      inherit (own) meta;
      passthru = { inherit own; };
    };

  # By the names Speech Dispatcher knows them by.
  engines = {
    winspeech = engine "winspeech-c89" sonaVersions.winspeech-c89;
    provoice = engine "provoice-c89" sonaVersions.provoice-c89;
    cybertalk = engine "cybertalk-c89" sonaVersions.cybertalk-c89;
    acuvoice = engine "acuvoice-c89" sonaVersions.acuvoice-c89;
    sbtalker = engine "sbtalker-c89" sonaVersions.sbtalker-c89;
    softvoice = engine "softvoice-c89" sonaVersions.softvoice-c89;
    keynote-gold = engine "keynote-gold-c89" sonaVersions.keynote-gold-c89;
    infovox230 = engine "infovox-230-reborn" sonaVersions.infovox-230-reborn;
    prose2000 = engine "prose2000_reborn" sonaVersions.prose2000-reborn;
    mitalk = engine "mitalk_reborn" sonaVersions.mitalk-reborn;
    openorpheus = engine "OpenOrpheus" sonaVersions.openorpheus;
  };
in
buildEnv {
  name = "sona-reborn-voices-1";
  paths = lib.attrValues engines;
  passthru = {
    inherit engines;
    modules = lib.attrNames engines;
  };
  meta = {
    description = "Eleven old speech synthesizers, rebuilt in C, as speech-dispatcher voices";
    homepage = "https://github.com/joshknnd1982";
    license = lib.licenses.unfree;
    platforms = [ "x86_64-linux" ];
  };
}
