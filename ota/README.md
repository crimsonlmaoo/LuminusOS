# HZOS OTA sourcing and extraction

This directory contains a small, offline-oriented pipeline for Quest 2 (`hollywood`) OTA research. The catalog is metadata only; proprietary packages and extracted images belong under ignored `artifacts/`, never in Git.

## Candidate catalog

`catalog.json` keeps four explicit roles: the exact current-stock build from the local fork brief, an unavailable V70 target, V71 as the nearest Quest 2 fallback, and V69 as an optional baseline. The `verification` field distinguishes archive-listed entries from V70, which has no verified Quest 2 package. `size_bytes` is populated from HTTP HEAD plus a one-byte Range preflight; it is the remote ZIP size, not the expanded payload size.

## Fetch

All commands below run from `$env:LUMINUSOS_ROOT` with Python 3.11+ and use only the standard library.

```powershell
python -u -X utf8 ota\fetch_ota.py --help
python -u -X utf8 ota\fetch_ota.py --id current-stock       # default is dry-run
python -u -X utf8 ota\fetch_ota.py --id v71-fallback         # default is dry-run
python -u -X utf8 ota\fetch_ota.py --id current-stock --download
```

The default mode sends HEAD and `Range: bytes=0-0` metadata preflights and prints the URL, known hash, and size. It does not create a file. `--download` is the only mode that writes an OTA. Downloads go to `$env:LUMINUSOS_ROOT\artifacts\ota` by default, resume through a sibling `.part` file, and are renamed to `.zip` only after the catalog SHA-256 matches. If the server ignores a resume range, the downloader restarts the partial from byte zero. Existing complete files are verified before reuse. A corrupt completed partial is discarded.

A dry-run for `v70-target` fails with an explicit message because no verified Quest 2 URL/hash exists. The CLI will not guess another headset's file.

## Extract partition images

```powershell
python -u -X utf8 ota\extract_ota.py --help
python -u -X utf8 ota\extract_ota.py $env:LUMINUSOS_ROOT\artifacts\ota\q2_52371960014100150.zip
python -u -X utf8 ota\extract_ota.py $env:LUMINUSOS_ROOT\artifacts\ota\q2_52371960014100150.zip --partitions system vendor odm
```

The default output is `$env:LUMINUSOS_ROOT\artifacts\ota\extracted\<zip-stem>`. A `payload.bin` is handed to `payload-dumper-go.exe on PATH` when present. Partition filters are passed to that tool. If the OTA already contains standalone partition `.img` entries, Python's `zipfile` module copies only the selected image entries as a fallback.

The extractor reads the Android `CrAU` header and protobuf manifest to detect `old_partition_info`. Incremental packages require matching old images named `<partition>.img`; pass `--old-images <directory>` and the script forwards that directory to payload-dumper-go's `-old` option. If the matching files are absent, extraction stops and names the missing partitions. A full payload needs the local payload dumper. `--out-dir` is supported; any output path inside the repository must remain below `artifacts/`.

## Inventory

```powershell
python -u -X utf8 ota\blob_inventory.py $env:LUMINUSOS_ROOT\artifacts\ota\extracted\q2_52371960014100150 -o $env:LUMINUSOS_ROOT\artifacts\ota\current-stock-inventory.json
python -u -X utf8 ota\blob_inventory.py $env:LUMINUSOS_ROOT\artifacts\ota\extracted\q2_52371960014100150\vendor.img -o $env:LUMINUSOS_ROOT\artifacts\ota\vendor-inventory.json
```

For an extracted directory, the scanner walks files directly. For partition images it tries 7-Zip, then read-only `debugfs`; if neither can inspect the filesystem it scans raw bytes for `ro.*` build properties and ZIP local-file headers. APK package names are parsed from text or binary Android manifests when an APK can be read. The inventory includes build properties, APK paths/package names, likely UI assets, likely vendor blobs, tool/warning information, and heuristic raw-scan hits. It is an index, not an extraction or licensing tool.

## Synthetic checks

```powershell
python -u -X utf8 -m unittest discover -s ota\tests -v
```

Tests use tiny local HTTP and ZIP fixtures only. They do not use a Quest, USB, ADB, fastboot, Kugel, or any real firmware package.

## Provenance and handling

Catalog metadata is transcribed from the [Quest 2 archive listing](https://cocaine.trade/Quest_2_firmware), and the package links point at its [Quest 2 file index](https://files.cocaine.trade/firmware/meta/Quest%202/). This is a community archive, not an official Meta download service. Confirm the archive listing and hash before deliberately fetching a package. Meta firmware, APKs, partition images, and derived blobs remain local-only for this research. The tools do not grant redistribution rights: do not commit or upload firmware, APKs, extracted proprietary files, or inventories that reveal proprietary package contents. Keep downloaded and extracted data under ignored `artifacts/` paths.