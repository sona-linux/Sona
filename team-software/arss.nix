{
  lib,
  stdenvNoCC,
  meson,
  ninja,
  pkg-config,
  python3,
  gobject-introspection,
  wrapGAppsHook4,
  gtk4,
  libadwaita,
  glib-networking,
  gst_all_1,
  wireplumber,
  appstream,
  gitMinimal,
  desktop-file-utils,
  app,
  src,
}:

let
  python = python3.withPackages (ps: [
    ps.pygobject3
    ps.requests
  ]);
in
stdenvNoCC.mkDerivation {
  pname = "arss";
  inherit (app) version;
  inherit src;

  nativeBuildInputs = [
    python
    meson
    ninja
    pkg-config
    gobject-introspection
    wrapGAppsHook4
    desktop-file-utils
  ];
  buildInputs = [
    gtk4
    libadwaita
    glib-networking
    wireplumber
    gst_all_1.gstreamer
    gst_all_1.gst-plugins-base
    gst_all_1.gst-plugins-good
    gst_all_1.gst-plugins-bad
    gst_all_1.gst-libav
  ];

  postPatch = ''
    # Linda can miss the first focus event while GTK joins the accessibility
    # bus. Report the feed count once, only if focus stayed on the RSS tab.
    substituteInPlace arss/ui.py \
      --replace-fail 'self._initial_page_focus_pending = False' \
        'self._initial_page_focus_pending = False

                        def announce_feeds():
                            page = self.rss_page
                            if (self.is_active() and target.has_focus()
                                    and self.current_page() == 0 and page.store_error is None):
                                message = "ARSS. {}. {}".format(self.t("rss_heading"), len(page.items))
                                self.announce(message, Gtk.AccessibleAnnouncementPriority.MEDIUM)
                            return GLib.SOURCE_REMOVE

                        GLib.timeout_add(800, announce_feeds)'

    # At 22 pt, inserting hyphens makes "TV program" take four lines
    # in Sona's default font. Keep the full label and allow it to wrap.
    substituteInPlace arss/ui.py \
      --replace-fail 'child.set_wrap_mode(Pango.WrapMode.WORD_CHAR)' \
        'child.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                    child.set_attributes(Pango.AttrList.from_string("insert-hyphens false"))'
  '';

  preConfigure = ''
    export HOME="$TMPDIR"
  '';
  doCheck = true;
  nativeCheckInputs = [ appstream gitMinimal ];
  checkPhase = ''
    runHook preCheck
    (
      cd ..
      # The desktop entry test needs an interpreter that exists in the sandbox.
      substituteInPlace tests/test_packaging.py \
        --replace-fail /usr/bin/python3 "${python}/bin/python3"
      python3 -m unittest discover -s tests
      python3 tools/validate_appstream_catalog.py
      python3 tools/validate_vendored_contract.py
    )
    runHook postCheck
  '';

  postInstall = ''
    # All three entry points must execute the GApps wrapper directly.
    substituteInPlace \
      "$out/share/applications/cz.pvlcek.arss.desktop" \
      "$out/share/dbus-1/services/cz.pvlcek.arss.service" \
      "$out/share/systemd/user/arss-monitor@.service" \
      --replace-fail '"${python}/bin/python3" ' ""
    # A running session may not yet see a newly created user profile
    # on D-Bus. Launch directly from the menu, keeping the service for
    # notification actions.
    substituteInPlace "$out/share/applications/cz.pvlcek.arss.desktop" \
      --replace-fail 'DBusActivatable=true' 'DBusActivatable=false'
    desktop-file-validate "$out/share/applications/cz.pvlcek.arss.desktop"
  '';
  preFixup = ''
    gappsWrapperArgs+=(--prefix PYTHONPATH : "$out/${python3.sitePackages}")
  '';

  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    # An empty profile has no subscriptions and no scheduled checks.
    (cd "$TMPDIR" && "$out/bin/arss" --background-check rss)
    runHook postInstallCheck
  '';

  meta = {
    description = app.about;
    homepage = "https://github.com/${app.repo}";
    license = with lib.licenses; [ gpl3Plus cc0 mit ];
    mainProgram = "arss";
    platforms = lib.platforms.linux;
  };
}
