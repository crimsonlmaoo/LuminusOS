# OTA sourcing and extraction

HZOS uses local Quest 2 firmware packages as research inputs for stock apps, vendor interfaces, and UI asset discovery. This pipeline is offline after the archive ZIP is present and never talks to a headset.

## Recommended sources

| Role | Build | Use |
|---|---|---|
| Current stock | `52371960014100150` / v2.10.0, Android 14 | First choice for the apps and vendor blobs matching the build recorded for this Quest 2 in the fork handoff. |
| UI fallback | `51203760112800150` / v71, Android 12 | Historical Quest 2 UI reference following v69. |
| Optional baseline | `51093690179300150` / v69, Android 12 | Compare UI and framework changes against the pre-v71 release. |
| V70 target | unavailable for `hollywood` | No verified Quest 2 V70 package is publicly listed; do not substitute a Quest 3/3S package. |

The archive listing reports the expected fingerprints and SHA-256 values in [`ota/catalog.json`](../ota/catalog.json). The current-stock role means the exact build recorded for the local headset, not necessarily the newest build that appears in the archive. OTA package sizes were checked with HEAD and a one-byte Range request on 2026-12-29.

### V70 finding and UI target

Quest 2's public archive goes from v69 to v71; parent research confirms Meta skipped V70 for Quest 2 and shipped V70 only for Quest 3/3S. The “streamlined Navigator / Theater environment” PTC article is about Horizon OS 2.10 PTC in 2026, not a Quest 2 V70 release. Keep the UI target configurable: use v71 as the historical fallback for the post-v69 Quest 2 interface, and compare against current-stock v2.10.0 assets as the alternate target. There is no verified Quest 2 V70 ZIP to fetch.

## Exact commands

Run from `$env:LUMINUSOS_ROOT`. Python 3.11+ is sufficient for the fetcher and scanner; extraction uses the local payload dumper for `payload.bin` OTAs.

```powershell
# Metadata only; default mode does not create an OTA file.
python -u -X utf8 ota\fetch_ota.py --id current-stock
python -u -X utf8 ota\fetch_ota.py --id v71-fallback

# Deliberate full downloads (roughly 1.1 GB each).
python -u -X utf8 ota\fetch_ota.py --id current-stock --download
python -u -X utf8 ota\fetch_ota.py --id v71-fallback --download

# Extract all payload partitions, or selected partitions.
python -u -X utf8 ota\extract_ota.py $env:LUMINUSOS_ROOT\artifacts\ota\q2_52371960014100150.zip
python -u -X utf8 ota\extract_ota.py $env:LUMINUSOS_ROOT\artifacts\ota\q2_52371960014100150.zip --partitions system system_ext product vendor odm

# Inventory a payload-dumper output folder or one partition image.
python -u -X utf8 ota\blob_inventory.py $env:LUMINUSOS_ROOT\artifacts\ota\extracted\q2_52371960014100150 -o $env:LUMINUSOS_ROOT\artifacts\ota\current-stock-inventory.json
python -u -X utf8 ota\blob_inventory.py $env:LUMINUSOS_ROOT\artifacts\ota\extracted\q2_52371960014100150\vendor.img -o $env:LUMINUSOS_ROOT\artifacts\ota\vendor-inventory.json

# Synthetic-only offline checks.
python -u -X utf8 -m unittest discover -s ota\tests -v
```

The downloader defaults to `$env:LUMINUSOS_ROOT\artifacts\ota`, uses `.part` files to resume, and requires a catalog SHA-256 match before publishing the final ZIP name. It uses HEAD and a one-byte Range request to determine current size and range support. For custom paths inside the repository, it refuses destinations outside `artifacts/`.

The extractor defaults to `$env:LUMINUSOS_ROOT\artifacts\ota\extracted\<zip-stem>`. It uses `payload-dumper-go.exe on PATH` if available. For a zip that already contains partition `.img` entries, its standard-library fallback copies the requested images. It inspects the Android payload manifest: when a partition update has `old_partition_info`, the package is incremental and needs matching old images named `<partition>.img`. Pass `--old-images <directory>` to supply them; the script checks the required names and forwards the directory to payload-dumper-go's `-old` option. Without matching base images it reports the missing partitions and stops. A verified full OTA is the simpler reproducible input.

## How workstreams consume results

- **Vendor/device tree:** use the exact current-stock build first. Inventory `vendor.img` and `odm.img` to locate HAL/service files and vendor libraries; keep extracted proprietary files under `artifacts/`. The device/vendor workstream can then select only the files needed for a local extraction manifest. v69/v71 are comparison references when a service or file differs.
- **UI:** use v71 for the historical Quest 2 interface following the skipped version, then compare with the current-stock v2.10.0 package. Inventory system, system_ext, product, and vendor roots/images for Horizon shell APK paths, package names, and visual assets. Do not treat another headset's V70 package as a Quest 2 source.
- **Apps:** current-stock build is the matching source for apps on the locally recorded headset. The inventory identifies package/path candidates; APK extraction, signing, and redistribution are separate decisions and do not happen in this pipeline.

## Inventory limits

For directory trees the scanner reads build.prop files, APK manifests, and file paths. For raw ext filesystems it tries 7-Zip, then read-only `debugfs`. If neither can list/read the image, raw scanning can recover some `ro.*` strings and ZIP local-file headers, but it cannot reliably reconstruct filesystem paths or package names. Binary APK manifests are decoded when the APK can be read; malformed or unsupported formats are left with a null package and a warning or heuristic path. Asset/vendor matches are path heuristics and require human review.

## Provenance, legal handling, and safety

The package metadata and hashes come from the community [Quest 2 firmware archive](https://cocaine.trade/Quest_2_firmware); package URLs are on its [Quest 2 file index](https://files.cocaine.trade/firmware/meta/Quest%202/). The archive is not operated by Meta. Use these files only when authorized for local research and follow applicable platform terms and law. No proprietary Meta firmware, APK, OTA, image, vendor blob, or extracted asset may be committed or uploaded. Keep all such source and derived files in ignored `artifacts/` paths. These tools only read local files and archive metadata; they perform no device interaction.