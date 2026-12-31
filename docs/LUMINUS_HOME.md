# Luminus Home

Luminus Home is the shell app's original Android view layer. `ShellActivity` now creates it for the shell route; the hosted v71 Library and Navigator dock are kept behind a labeled compatibility entry. This is an in-source implementation and has not been built or reviewed on a headset.

## Layout

- A left rail carries Luminus branding and Home, Apps, Settings, optional device setup, and a labeled legacy Library route.
- The home page greets by local time, features the most recently launched shell app (or a safe installed-app suggestion), and shows five recent/installed app tiles.
- The Apps page shows a paged 5×3 grid of installed launcher and VR-category activities.
- The dock offers Home, Apps, optional Quick Settings, Settings, and Legacy. It occupies the existing full-width dock crop; it is not yet the small floating pill from the design reference.
- Panels and the dock use source-defined colors/vector icons. App icons and names come from PackageManager at runtime and are not copied into the repository.

## Launch history and app visibility

The shell stores up to 24 launches in private app preferences. It only observes launches made through this shell, so the order does not depend on Usage Access. The system can hide apps from package queries unless a matching `<queries>` declaration exists; the manifest already queries Android launcher and Quest VR categories.

App launches in XR still go through FlatXr's existing VirtualDisplay window manager. A true immersive-app handoff and return path is not implemented. The home does not show a Store or People destination that has no working implementation.

## Runtime constraints

- The panel is rendered in a 1920×1080 shell frame, and the XR client crops its panel and dock regions. Their source geometry is unchanged.
- The visible greeting has no user name because no Luminus account/profile flow exists.
- The dock has no battery or Wi-Fi status yet.
- The hosted v71 Settings/Quick Settings panels still require user-supplied compatible Quest software. They remain subject to the CMS safety guard in [AGENTS.md](../AGENTS.md).
- No build or tests were run for this snapshot. Check UI sizing, receiver behavior, and app launch reliability after the user authorizes testing.
