# v71 sounds on the HZOS GSI

**Offline status (2026-12-30):** the local known-good LineageOS 21 base GSI and the staged Quest 2 v71 OTA were inspected. No headset, USB, ADB, or fastboot operation was run for this work. The generated replacements are in ignored `artifacts/v71-sounds/`; the GSI image was opened read-only.

## Current sound inventory

The base GSI image (`<QUEST2_ANDROID_ROOT>\artifacts\quest2android-a14-gilla-v67.img`) has 249 standalone audio files. They all live at `/system/product/media/audio/{alarms,notifications,ringtones,ui}`. `/product` is the runtime alias of `/system/product`; there are no separate files under `/system/media/audio` or `/system/system_ext/media/audio` in this image.

| Category | GSI files | Same-category v71 filename | Same filename in another v71 category | No exact v71 filename |
| --- | ---: | ---: | ---: | ---: |
| Alarms | 26 | 9 | 0 | 17 |
| Notifications | 88 | 11 | 5 | 72 |
| Ringtones | 111 | 12 | 0 | 99 |
| UI | 24 | 19 | 0 | 5 |
| **Total** | **249** | **51** | **5** | **193** |

The existing HZOS GSI image builder writes the 51 same-path v71 files over the GSI files. The other 198 paths in that image still have their Lineage/AOSP audio. Five of those other paths share a filename with a v71 sound in a different category. The new staging script preserves each target directory while sourcing those clips from v71's other category. The v71 standalone inventory is:

| GSI notification target | Same-named v71 source |
| --- | --- |
| `Argon.ogg`, `Helium.ogg`, `Krypton.ogg` | `product/media/audio/alarms/` |
| `ChargingStarted.ogg`, `WirelessChargingStarted.ogg` | `product/media/audio/ui/` |

| Category | Quest v71 files from `product/media/audio/` |
| --- | --- |
| Alarms | `Argon.ogg`, `Carbon.ogg`, `Helium.ogg`, `Krypton.ogg`, `Neon.ogg`, `Osmium.ogg`, `Oxygen.ogg`, `Platinum.ogg`, `Timer.ogg` |
| Notifications | `Ariel.ogg`, `Carme.ogg`, `Ceres.ogg`, `Elara.ogg`, `Europa.ogg`, `Iapetus.ogg`, `Io.ogg`, `Rhea.ogg`, `Salacia.ogg`, `Tethys.ogg`, `Titan.ogg` |
| Ringtones | `Atria.ogg`, `Callisto.ogg`, `Dione.ogg`, `Ganymede.ogg`, `Luna.ogg`, `Oberon.ogg`, `Phobos.ogg`, `Pyxis.ogg`, `Sedna.ogg`, `Titania.ogg`, `Triton.ogg`, `Umbriel.ogg` |
| UI | `ChargingStarted.ogg`, `Dock.ogg`, `Effect_Tick.ogg`, `InCallNotification.ogg`, `KeypressDelete.ogg`, `KeypressInvalid.ogg`, `KeypressReturn.ogg`, `KeypressSpacebar.ogg`, `KeypressStandard.ogg`, `Lock.ogg`, `LowBattery.ogg`, `Trusted.ogg`, `Undock.ogg`, `Unlock.ogg`, `VideoRecord.ogg`, `VideoStop.ogg`, `WirelessChargingStarted.ogg`, `camera_click.ogg`, `camera_focus.ogg` |

### Stock GSI names without an exact v71 filename

The staging script records a chosen v71 source for each target below in `artifacts/v71-sounds/manifest.json`.

**Alarms (17):** `Alarm_Beep_01.ogg`, `Alarm_Beep_02.ogg`, `Alarm_Beep_03.ogg`, `Alarm_Buzzer.ogg`, `Alarm_Rooster_02.ogg`, `Argon-old.ogg`, `Barium.ogg`, `Carbon-old.ogg`, `CyanAlarm.ogg`, `Hassium.ogg`, `Krypton-old.ogg`, `Neon-old.ogg`, `NuclearLaunch.ogg`, `Osmium-old.ogg`, `Oxygen-old.ogg`, `Platinum-old.ogg`, `Scandium.ogg`.

**Notifications (72):** `Adara.ogg`, `Aldebaran.ogg`, `Altair.ogg`, `Alya.ogg`, `Antares.ogg`, `Antimony.ogg`, `Arcturus.ogg`, `Beat_Box_Android.ogg`, `Bellatrix.ogg`, `Beryllium.ogg`, `Betelgeuse.ogg`, `CaffeineSnake.ogg`, `Canopus.ogg`, `Capella.ogg`, `Castor.ogg`, `CetiAlpha.ogg`, `Cobalt.ogg`, `Cricket.ogg`, `CyanDoink.ogg`, `CyanMail.ogg`, `CyanMessage.ogg`, `DearDeer.ogg`, `Deneb.ogg`, `Doink.ogg`, `DontPanic.ogg`, `Drip.ogg`, `Electra.ogg`, `F1_New_SMS.ogg`, `Fluorine.ogg`, `Fomalhaut.ogg`, `Gallium.ogg`, `Heaven.ogg`, `Highwire.ogg`, `Hojus.ogg`, `Iridium.ogg`, `KzurbSonar.ogg`, `Laser.ogg`, `Merope.ogg`, `Mira.ogg`, `moonbeam.ogg`, `Naughty.ogg`, `OnTheHunt.ogg`, `Palladium.ogg`, `pixiedust.ogg`, `pizzicato.ogg`, `Plastic_Pipe.ogg`, `Polaris.ogg`, `Pollux.ogg`, `Pong.ogg`, `Procyon.ogg`, `Proxima.ogg`, `Radon.ogg`, `Rang.ogg`, `regulus.ogg`, `Rubidium.ogg`, `Selenium.ogg`, `Shaula.ogg`, `sirius.ogg`, `Sirrah.ogg`, `Spica.ogg`, `Stone.ogg`, `Strontium.ogg`, `Syrma.ogg`, `TaDa.ogg`, `Talitha.ogg`, `Thallium.ogg`, `tweeters.ogg`, `Upsilon.ogg`, `Vega.ogg`, `Voila.ogg`, `Xenon.ogg`, `Zirconium.ogg`.

**Ringtones (99):** `Andromeda.ogg`, `Aquila.ogg`, `ArgoNavis.ogg`, `Backroad.ogg`, `BeatPlucker.ogg`, `BentleyDubs.ogg`, `Big_Easy.ogg`, `BirdLoop.ogg`, `Bollywood.ogg`, `BOOTES.ogg`, `Boxbeat.ogg`, `BussaMove.ogg`, `Cairo.ogg`, `Calypso_Steel.ogg`, `CanisMajor.ogg`, `CaribbeanIce.ogg`, `Carina.ogg`, `CASSIOPEIA.ogg`, `Centaurus.ogg`, `Champagne_Edition.ogg`, `Club_Cubano.ogg`, `CrayonRock.ogg`, `CrazyDream.ogg`, `CurveBall.ogg`, `CyanTone.ogg`, `Cygnus.ogg`, `DancinFool.ogg`, `DonMessWivIt.ogg`, `Draco.ogg`, `DreamTheme.ogg`, `Eastern_Sky.ogg`, `Enter_the_Nexus.ogg`, `Eridani.ogg`, `EtherShake.ogg`, `FreeFlight.ogg`, `FriendlyGhost.ogg`, `Funk_Yall.ogg`, `GameOverGuitar.ogg`, `Gimme_Mo_Town.ogg`, `Girtab.ogg`, `Glacial_Groove.ogg`, `Growl.ogg`, `HalfwayHome.ogg`, `Highscore.ogg`, `Hydra.ogg`, `InsertCoin.ogg`, `Kuma.ogg`, `LoopyLounge.ogg`, `LoveFlute.ogg`, `Lyon.ogg`, `Lyra.ogg`, `Machina.ogg`, `MidEvilJaunt.ogg`, `Nairobi.ogg`, `Nassau.ogg`, `NewPlayer.ogg`, `No_Limits.ogg`, `Noises2.ogg`, `Noises3.ogg`, `OrganDub.ogg`, `Orion.ogg`, `Paradise_Island.ogg`, `Pegasus.ogg`, `Perseus.ogg`, `Playa.ogg`, `Rasalas.ogg`, `Revelation.ogg`, `Rigel.ogg`, `Ring_Classic_02.ogg`, `Ring_Digital_02.ogg`, `Ring_Synth_02.ogg`, `Ring_Synth_04.ogg`, `Road_Trip.ogg`, `Rockin.ogg`, `RomancingTheTone.ogg`, `Safari.ogg`, `Savannah.ogg`, `Scarabaeus.ogg`, `Sceptrum.ogg`, `Seville.ogg`, `Sheep.mp3`, `Shes_All_That.ogg`, `SilkyWay.ogg`, `SitarVsSitar.ogg`, `Solarium.ogg`, `SpringyJalopy.ogg`, `Steppin_Out.ogg`, `Terminated.ogg`, `Testudo.ogg`, `Themos.ogg`, `Third_Eye.ogg`, `Thunderfoot.ogg`, `TwirlAway.ogg`, `UrsaMinor.ogg`, `VeryAlarmed.ogg`, `Vespa.ogg`, `World.ogg`, `Yukaay.ogg`, `Zeta.ogg`.

**UI (5):** `NFCFailure.ogg`, `NFCInitiated.ogg`, `NFCSuccess.ogg`, `NFCTransferComplete.ogg`, `NFCTransferInitiated.ogg`.

## Shell and panel sounds

The checked-in Shell sources currently stage **three** raw v71 clips (the task brief mentioned four):

| Shell role | v71 source in `VrShell.apk` | HZOS resource |
| --- | --- | --- |
| Button / panel audio event | `assets/audio/shell_ui_button_general.ogg` | `hzos_ui_press` |
| Panel becomes visible | `assets/audio/shell_ui_show.ogg` | `hzos_ui_show` |
| Overlay closes | `assets/audio/shell_ui_hide.ogg` | `hzos_ui_hide` |

`ui/hzos-shell/build.py:22-25` copies these files. `UiSounds.java:22-36` loads them into a `SoundPool`. `ShellActivity.java:302` plays hide, line 326 plays show, line 374 maps every panel `audio ...` command to the generic press clip, and line 711 plays press for HZOS-owned click targets. The Anytime dock and hosted panels share the `audio ...` path; the device report says a dock tap emitted audio before its launch command. Thus the current click/dock action has a sound, but there is no distinct host-side launch cue.

In `ShellActivity.java:482-487`, back either closes a local overlay or sends `BUTTON_BACK` to the panel; it does not play a dedicated back clip. There is no hover/focus sound callback in HZOS Shell. The current hosted Library and Settings APK ZIPs contain no standalone audio members; their sound request goes through the panel protocol and the host SoundPool. v71 `SystemUX.apk` has `assets/audio/keypad_action_save.ogg` and `assets/audio/keypad_action_remove.ogg` for keypad actions.

Small follow-up, if focus/back/launch should have distinct cues: add the v71 `VrShell.apk` assets `shell_ui_button_hover.ogg`, `shell_ui_press_indirect.ogg`, and `shell_ui_app_immersive_open.ogg` to `V71_RESOURCES` in `ui/hzos-shell/build.py`; add corresponding `UiSounds` IDs/loads; then wire hover in the click-target helper (`ShellActivity.java:704-712`), back in `ShellActivity.java:482-487`, and launch in the `onPanelCommand` launch branch (`ShellActivity.java:371-390`). Preserve the existing generic `audio ...` event to avoid double-playing the dock press. These are nearest named v71 cues, and should be listened to on the headset before deciding the final back mapping.

## Staging script and mapping

Run from the repository root. The default input is the read-only local base GSI noted above; override it for another raw ext4 GSI image.

```powershell
python -u -X utf8 ui\v71-sounds\stage_sounds.py
python -u -X utf8 ui\v71-sounds\stage_sounds.py --gsi-image <QUEST2_ANDROID_ROOT>\artifacts\quest2android-a14-gilla-v67.img
```

Outputs:

- `artifacts\v71-sounds\tree\` mirrors target filesystem paths, including `/system/product/media/audio/...`.
- `artifacts\v71-sounds\manifest.json` records each target path, the v71 source path, the copied file SHA-256, byte size, and mapping method.
- `artifacts\v71-sounds\README.txt` describes the local output.

The generated tree has 249 files: 51 same-category filename matches; 5 cross-category same-name matches; 7 `*-old.ogg` alarm aliases to their v71 current-name files; 5 named NFC UI aliases; and 181 same-category fallback copies. The generic fallbacks are `Timer.ogg` for alarms, `Ariel.ogg` for notifications, `Atria.ogg` for ringtones, and `Effect_Tick.ogg` for UI. They are staging proposals, not verified semantic matches. The manifest makes every alias visible for review.

The broad v71 audio extraction manifest contains 230 recognized sound files for build `51203760112800150`: 51 standalone product sounds and 179 members of APKs. `VrShell.apk` has 40 audio members, of which HZOS Shell currently stages three. `SystemUX.apk` has two keypad audio assets. ZIP inspection found no audio entries under `assets/` or `res/raw/` in the v71 LibraryPanelApp and SettingsPanelApp; their `audio` protocol events are handled by HZOS Shell. One documentation count differs: `V71_UI_EXTRACTION.md`'s summary says 9 alarms / 10 notifications / 12 ringtones / 20 UI sounds, while both extraction manifests classify the same 51 standalone files as 9 / 11 / 12 / 19. Counts in this document follow the manifests.

## Parent device test

After staging, the parent can test from the GSI with root remount:

```powershell
adb root
adb remount
adb push artifacts\v71-sounds\tree\system\product\media\audio /system/product/media/
adb shell restorecon -R /system/product/media/audio
adb shell sha256sum /system/product/media/audio/alarms/Timer.ogg /system/product/media/audio/notifications/Ariel.ogg /system/product/media/audio/ringtones/Atria.ogg /system/product/media/audio/ui/Effect_Tick.ogg
```

Compare those hashes with the manifest. Restart or reboot the test GSI, then preview one alarm, notification, ringtone, and UI sound from Settings; exercise lock/unlock, keypress, dock/undock, low battery test if available, Shell panel show/hide, hosted panel click/back, and dock app launch. Listen for the approximate fallback names in particular. For an image build, copy the staged tree into the GSI root before final filesystem validation. `image/build_hzos_gsi.py` currently consumes the 51 exact product sounds itself and does not yet consume this generated fallback tree.

## Evidence and limits

- The standalone v71 source inventory is `artifacts/v71-ui/51203760112800150/manifest.json`; the broader APK-member sound extraction is indexed by `artifacts/v71-ui/Sounds/manifest.json`.
- The known image build report `artifacts/gsi/hzos-gsi-test.json` lists all 51 v71 sound destinations and records the v71 audio byte count.
- The staging script was run offline and produced 249 hash-checked files. It does not alter its source GSI image, install anything, or establish what is currently audible on the headset.
- No volume, audio route, panel sound selection, or fallback mapping were device-tested offline. The 181 category fallback aliases are intentionally explicit and should be reviewed by the parent before adopting them as the final system sound set.

## Device application (2026-12-30, parent, headset GSI, display asleep)

Applied the staged tree to the running GSI's `/system/product/media/audio` (the DSU system image, so it persists
across GSI boots until the DSU is reinstalled):

```
adb root
adb shell 'mount -o remount,rw /'
adb push artifacts\v71-sounds\tree\system\product\media\audio\alarms        /system/product/media/audio/
adb push artifacts\v71-sounds\tree\system\product\media\audio\notifications /system/product/media/audio/
adb push artifacts\v71-sounds\tree\system\product\media\audio\ringtones     /system/product/media/audio/
adb push artifacts\v71-sounds\tree\system\product\media\audio\ui            /system/product/media/audio/
adb shell 'restorecon -R /system/product/media/audio; sync'
```

(On this GSI `/system` is the root mount, so `mount -o remount,rw /` is the remount that works; `adb remount` is not
needed.) Pushed 26 + 88 + 111 + 24 = 249 files. Verified from the device: `sha256sum` of all 249 files under
`/system/product/media/audio/{alarms,notifications,ringtones,ui}` matches the manifest 249/249; SELinux context is
`u:object_r:system_file:s0` (restorecon). MediaStore still indexes the same paths
(`content://media/internal/audio/media` rows carry `_data=/system/product/media/audio/...`), and the current default
tone settings resolve to rows that were replaced: `ringtone` = row 190 (`Orion.ogg`, fallback -> v71 `Atria.ogg`),
`notification_sound` = row 61 (`Argon.ogg`, v71 `alarms/Argon.ogg`), `alarm_alert` = row 48 (`Hassium.ogg`, fallback ->
v71 `Timer.ogg`).

HZOS Shell's own three v71 clips (`hzos_ui_press/show/hide`) and the hosted panels are unchanged by this step; the
suggested distinct hover/back/launch cues were not added (only documented above). Not verified on device: audible
playback through the headset speakers (no listening test was possible), and the 181 fallback mappings are still the
proposals listed in the manifest.
