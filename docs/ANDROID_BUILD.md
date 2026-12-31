# Building LuminusOS

How to build the Android side of LuminusOS for Meta Quest 2 (hollywood) from source.

> **The source-built GSI has not been built end to end.** Treat this as an initial build path and expect adjustments. The guide ends at image files; it does not cover headset booting or installation. See the roadmap for future bring-up work.
## Overview

```
 Windows or Linux                               Linux or WSL2
 ───────────────────────────────────            ──────────────────────────────────────────
 1. ota/extract_ota.py                          2. make-splits.sh, repo init, repo sync
    → vendor.img, odm.img, dtbo.img, ...  ───►  3. extract-files.py --apply --stage-images
 kernel/ and boot/ workstreams                  4. lunch, m
    → Image, dtbs, dtbo.img               ───►  5. package system.img for DSU
    → temporary boot image
```

The order of 1 to 3 matters: the blobs come from the OTA, and the vendor makefiles from the blobs. The
bring-up image (`hzos_hollywood_dsu`) needs neither blobs nor a kernel, so you can start with step 2.

Set LUMINUSOS_ROOT to this checkout on both hosts (PowerShell: $env:LUMINUSOS_ROOT = (Get-Location).Path; WSL: export LUMINUSOS_ROOT="$(pwd -P)"). The order of steps 1 to 3 matters: blobs come from the OTA, and the vendor makefiles come from the blobs. The bring-up image (hzos_hollywood_dsu) needs neither blobs nor a kernel, so you can start with step 2.

## Prerequisites

Android can only be built on Linux. On this Windows host, only the preparation works natively: OTA
extraction, a blob dry run, and the offline tests. Use WSL2, a Linux machine or a build server for the
rest.

- 64-bit Ubuntu 22.04 or newer. WSL2 is fine, WSL1 is not.
- About 400 GB of free space on an SSD, on a **case sensitive Linux file system**. Do not build below
  `/mnt/c` or `/mnt/h`.
- 32 GB of RAM or more, 64 GB recommended. WSL2 only gets half of the host's memory by default. Raise it
  in `%UserProfile%\.wslconfig` and add swap:

  ```ini
  [wsl2]
  memory=48GB
  swap=32GB
  ```

Install the packages from the [LineageOS wiki](https://wiki.lineageos.org/devices/FP4/build/#install-the-build-packages),
which are the same for all devices:

```sh
sudo apt install bc bison build-essential ccache curl flex g++-multilib gcc-multilib git git-lfs \
    gnupg gperf imagemagick lib32readline-dev lib32z1-dev libdw-dev libelf-dev libsdl1.2-dev \
    libssl-dev libxml2 libxml2-utils lz4 lzop pngcrush python3 python3-protobuf rsync \
    schedtool squashfs-tools xsltproc zip zlib1g-dev
mkdir -p ~/bin
curl https://storage.googleapis.com/git-repo-downloads/repo > ~/bin/repo
chmod a+x ~/bin/repo
export PATH="$HOME/bin:$PATH"
git lfs install
```

## 1. Extract the stock OTA

Skip this for `hzos_hollywood_dsu`. Otherwise use build `52371960014100150`, which matches the pinned
kernel source. See [OTA.md](OTA.md) for the download.

```powershell
python -u -X utf8 ota\extract_ota.py path\to\q2_52371960014100150.zip
```

This creates `artifacts/ota/extracted/q2_52371960014100150/`. You can check right away what would be used
from it. This does not write anything:

```powershell
python -u -X utf8 vendor\meta\hollywood\extract-files.py artifacts\ota\extracted\q2_52371960014100150 --dependencies
```

## 2. Get the source

HZOS is based on **LineageOS 21** (Android 14), like the GSI that already booted on this device.

```sh
# HZOS directories have to be committed and split to branches first
cd ${LUMINUSOS_ROOT}
bash manifests/make-splits.sh --apply

mkdir -p ~/android/hzos && cd ~/android/hzos
repo init -u https://github.com/LineageOS/android.git -b lineage-21.0 --git-lfs --no-clone-bundle
mkdir -p .repo/local_manifests
cp ${LUMINUSOS_ROOT}/manifests/hzos.xml .repo/local_manifests/
repo sync -c -j8
```

[manifests/README.md](../manifests/README.md) explains the branches and what to do if the repository is
somewhere else.

## 3. Extract the blobs

Skip this for `hzos_hollywood_dsu`. Run it in the Android tree, since the generated makefiles have to be
there:

```sh
cd ~/android/hzos
python3 vendor/meta/hollywood/extract-files.py \
    ${LUMINUSOS_ROOT}/artifacts/ota/extracted/q2_52371960014100150 --apply --stage-images
```

By default, the stock `vendor.img` and `odm.img` are packaged without changes. Without this step, the
build still works, but it does not have a vendor and odm partition. See
[vendor/meta/hollywood/README.md](../vendor/meta/hollywood/README.md).

## 4. Build

```sh
cd ~/android/hzos
source build/envsetup.sh
hzos_check          # reports missing parts
```

### Bring-up image for DSU

```sh
lunch hzos_hollywood_dsu-ap2a-userdebug
m systemimage
```

The result is `out/target/product/generic_arm64/system.img`. It is a single raw ext4 image that includes
product and system_ext.

### Full device build

```sh
lunch hzos_hollywood-ap2a-userdebug
m systemimage systemextimage productimage bootimage vbmetaimage
```

The images are in `out/target/product/hollywood/`. **Do not flash any of them**, not even `boot.img` or
`vbmeta.img`. They exist to develop the target architecture. `m bacon` and `brunch` do not work, because
OTA packages are disabled on purpose.

Use `lunch lineage_hollywood-ap2a-userdebug` for the same without HZOS components. All products and
options are listed in [device/meta/hollywood/README.md](../device/meta/hollywood/README.md).

## 5. Package for DSU

DSU needs the raw image. Check it, then copy it together with its checksum to the ignored `artifacts/`
directory:

```sh
cd ~/android/hzos
IMAGE=out/target/product/generic_arm64/system.img
file "$IMAGE"                              # has to say ext4, not "Android sparse image"
e2fsck -fn "$IMAGE"
stat -c '%s bytes' "$IMAGE"                # the DSU system size

DEST=${LUMINUSOS_ROOT}/artifacts/aosp
mkdir -p "$DEST"
cp "$IMAGE" "$DEST/hzos-dsu-system.img"
(cd "$DEST" && sha256sum hzos-dsu-system.img > hzos-dsu-system.img.sha256)
```

If `file` reports a sparse image, convert it with `simg2img`. DynamicSystemInstallationService expects a
gzip file instead, created with `gzip -c hzos-dsu-system.img > hzos-dsu-system.raw.gz`.

This is as far as offline work goes. The steps on the headset are described in
[LEGACY_GSI_PORT.md](LEGACY_GSI_PORT.md) and only allowed after approval: one-shot DSU plus a temporary
`fastboot boot`, never a permanent installation.

## Kernel and boot image

| Situation | Kernel | Boot image |
|---|---|---|
| Bring-up with DSU | `kernel/` or stock | From `boot/`, booted temporarily. The Android build does not create one. |
| Full build, default | Built inline from `kernel/meta/hollywood` | `boot.img` in the output directory, for comparison only |
| Full build, prebuilt kernel | From `kernel/` | Same |

The inline build uses only Meta's two configs, without `kernel/configs/hzos.config`. To use a kernel from
the `kernel/` workstream, copy its output into the Android tree and name the directory:

```sh
export HZOS_PREBUILT_KERNEL_DIR=out-kernel/hollywood
# out-kernel/hollywood/Image         raw arm64 image
# out-kernel/hollywood/dtbs/*.dtb    kona-oculus.dtb, kona-v2-oculus.dtb, kona-v2.1-oculus.dtb
# out-kernel/hollywood/dtbo.img      optional
```

Things to keep in sync:

- The stock vendor image contains kernel modules such as the Wi-Fi driver. They only load if the kernel is
  compatible with stock build `52371960014100150`.
- `BoardConfig.mk` has the stock command line, page size and boot partition size. `boot/` has to use the
  same values.
- The legacy boot shim binds flattened APEX directories from the GSI. Images built here have normal
  `.apex` files and need the regular `apexd`, so that part of the shim has to be off for them.

## LineageOS 22.2

22.2 (Android 15 QPR2) should work with the same files, but was not looked at as closely:

- `repo init -b lineage-22.2`, and `bp1a` instead of `ap2a` in `lunch`.
- Stay on 21 until the bring-up image has booted. The stock vendor image is from Android 14, and a newer
  framework adds more differences at once.
- VNDK v34 for the stock vendor image comes from `PRODUCT_EXTRA_VNDK_VERSIONS`, which is already set.
- `init.hzos.surfaceflinger.rc` is a copy of the Android 14 service. Compare it with
  `frameworks/native/services/surfaceflinger/surfaceflinger.rc` first.
- Linux 4.19 is older than what Android 15 supports, mostly regarding eBPF. LineageOS has workarounds for
  other 4.19 devices, but check them before the switch.

## Troubleshooting

| Problem | Cause and fix |
|---|---|
| `Invalid lunch combo` | The release name is missing. Use `<product>-ap2a-userdebug`. |
| `lunch` cannot find the product | `device/meta/hollywood` was not synced. Check `.repo/local_manifests/hzos.xml` and that `make-splits.sh --apply` was run. |
| `repo sync` cannot find `split/...` | The directory was not committed when `make-splits.sh` ran. It lists such directories as `MISSING`. |
| `repo sync` reports dubious ownership | `git config --global --add safe.directory ${LUMINUSOS_ROOT}/.git` |
| `HZOS_VENDOR_MODE=blobs needs blobs` | Do step 3, or unset the variable. |
| `VERIFIED entries are missing` | Wrong build, or `odm` or `system_ext` was not extracted from the OTA. |
| `is an Android sparse image` | `simg2img vendor.img vendor.raw.img`, then use that file as `vendor.img`. |
| `NO KERNEL` | `kernel/meta/hollywood` was not synced and `HZOS_PREBUILT_KERNEL_DIR` is not set. |
| No dtbo in the output | Normal without a stock `dtbo.img` in step 3, because its partition size is unknown. |
| `checkvintf` fails with the stock images staged | The `vendor.oculus.*` HALs are not in a framework matrix. Add them to one in `device/meta/hollywood`, as noted in `BoardConfig.mk`. |
| `sepolicy` neverallow in `horizoncompat` | Fix the rule in `sepolicy/private/`. Do not disable neverallow checks. |
| Module already defined | Two copies of a component in the tree, often a second workspace checkout. Keep it outside of the Android tree. |
| Killed, or `ninja` exits without an error | Out of memory. Use `m -j4` and see [Prerequisites](#prerequisites). |
| Very slow build | The tree is below `/mnt`. Move it to the Linux file system. |

## Offline checks

These need neither an Android tree nor a headset:

```powershell
python -u -X utf8 hzos.py validate
python -u -X utf8 -m unittest discover -s vendor\meta\hollywood\tests -p "test_*.py"
```
