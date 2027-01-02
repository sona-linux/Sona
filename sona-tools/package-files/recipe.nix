# package-files/recipe.nix: builds a Nix recipe that somebody gave out as a
# file (package.nix, default.nix and so on), with this computer's nixpkgs.
# sona_package_files.py, beside this folder, uses it.

{ nixpkgs, file, system ? builtins.currentSystem }:

let
  pkgs = import nixpkgs { inherit system; config.allowUnfree = true; overlays = [ ]; };
  inherit (pkgs) lib;
  recipe = import (/. + file);
  # A function gets what it asks for by name ({ lib, stdenv, ... }: and
  # { pkgs ? import <nixpkgs> { } }: both), or all of nixpkgs when it names
  # nothing (pkgs:). Anything else is taken as it is.
  made =
    if !builtins.isFunction recipe then recipe
    else if builtins.functionArgs recipe == { } then recipe pkgs
    else pkgs.callPackage recipe { };
  programs = lib.filterAttrs (_: lib.isDerivation) made;
  names = lib.attrNames programs;
in
if lib.isDerivation made then made
else if !builtins.isAttrs made then throw "there is no program in this file"
else if made ? default && lib.isDerivation made.default then made.default
else if lib.length names == 1 then programs.${lib.head names}
else if names == [ ] then throw "there is no program in this file"
else throw "this file has more than one program: ${lib.concatStringsSep ", " names}"
