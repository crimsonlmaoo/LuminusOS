# Proprietary files for Meta Quest 2 (hollywood)

This directory has the tools to obtain Meta's files, but none of the files. Everything extracted goes to
`proprietary/`, which is ignored by git and must never be committed or shared.

## Extracting

`extract-files.py` needs Python 3.9 or newer and nothing else. It reads a local directory with the stock
partitions and never talks to a device. Raw ext4 images are read directly, without mounting them, so it
also runs on Windows.

```sh
# Show what would be extracted
python3 vendor/meta/hollywood/extract-files.py path/to/extracted-ota

# Extract, and stage the stock vendor.img and odm.img
python3 vendor/meta/hollywood/extract-files.py path/to/extracted-ota --apply --stage-images
```

The source directory may contain `<partition>.img`, `<partition>_a.img` or an unpacked `<partition>/` for
`system`, `system_ext`, `product`, `vendor` and `odm`. This is what `ota/extract_ota.py` creates. Keep
`dtbo.img` next to them, its size is needed to build a dtbo.

| Option | Effect |
|---|---|
| `--apply` | Write the files. Without it, nothing is changed. |
| `--stage-images` | Copy the whole `vendor.img` and `odm.img` too, for `HZOS_VENDOR_MODE=prebuilt`. |
| `--dependencies` | List libraries that the blobs need but `proprietary-files.txt` does not have. |
| `--allow-missing` | Continue although `VERIFIED` entries are missing. |

It exits with 1 if `VERIFIED` entries are missing and with 2 on errors.

## Generated files

| In `proprietary/` | Used by |
|---|---|
| `images/vendor.img`, `images/odm.img` | `BoardConfigVendor.mk`, with `HZOS_VENDOR_MODE=prebuilt` |
| `BoardConfigStock.mk` | `BoardConfigVendor.mk`, for measured partition sizes |
| `Android.bp` | Soong, in the `vendor/meta/hollywood` namespace |
| `vendor-blobs.mk` | `hollywood-vendor.mk`, with `HZOS_VENDOR_MODE=blobs` |
| `framework-blobs.mk` | `hzos-vendor.mk`, with `HZOS_WITH_META_FRAMEWORK_BLOBS=true` |
| `extraction-manifest.json` | The next run, to remove stale files. Has the SHA-256 of every file. |

## Updating the list

`proprietary-files.txt` was written from paths that are documented in this repository. After the first
run against a real OTA:

1. Check the `UNVERIFIED` entries that do not exist and fix or remove them.
2. Add the libraries that `--dependencies` reports.
3. Replace wildcards with the real names and mark the entries `VERIFIED`.
4. Copy the printed stock properties to the matching `UNVERIFIED` values in `device/meta/hollywood`.

## Known limitations

- Sparse and EROFS images are rejected with a hint how to convert them.
- File owners, modes, capabilities and SELinux labels are not extracted. The build assigns its own.
- Symlinks are extracted as a copy of the file they point to.
- APKs keep Meta's signature. They do not get permissions that need the platform certificate.

## Tests

```sh
python3 -m unittest discover -s vendor/meta/hollywood/tests -p "test_*.py"
```
