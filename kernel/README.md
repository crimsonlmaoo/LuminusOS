# Kernel

Builds the Quest 2 kernel (4.19.325) from Meta's published source,
[facebookincubator/oculus-linux-kernel](https://github.com/facebookincubator/oculus-linux-kernel), branch
`oculus-quest2-kernel-master`. Background is in [docs/KERNEL_BOOT.md](../docs/KERNEL_BOOT.md).

**Status:** the kernel builds, all 27 stock vendor modules match it, and the three base DTBs are identical to
the ones in the stock boot image. It has not been booted.

| Path | Purpose |
|---|---|
| `kernel.env` | Pinned commit, defconfigs and compiler |
| `configs/hzos.config` | HZOS options on top of Meta's defconfigs |
| `configs/hzos-debug.config` | Extra diagnostics, with `--debug` |
| `scripts/build.sh` | The build, on Linux or in WSL2 |
| `scripts/build.ps1` | The same from Windows, through WSL2 |
| `scripts/check_config.py` | Fragment checks: symbols exist, values were applied, module ABI at risk |
| `scripts/check_modules.py` | Will the stock vendor modules load on this kernel? |
| `scripts/resolve_kconfig.py` | Resolve the configuration without a compiler (needs `kconfiglib`) |
| `scripts/extract_config.py` | Read the configuration out of a stock boot image |

## Setup

In Linux or WSL2, on a case-sensitive file system, with 10 GB free:

```bash
sudo apt install build-essential flex bison bc perl python3 git libssl-dev libelf-dev dwarves
```

The stock kernel was built with Android clang `r450784e` (14.0.7). It is the directory `clang-r450784e` on
branch `android14-release` of
[platform/prebuilts/clang/host/linux-x86](https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86/+/refs/heads/android14-release/).
Unpack it to `~/.cache/hzos-kernel/toolchain/clang-r450784e` or pass `--clang DIR`. The build refuses other
versions unless you add `--any-clang`.

## Build

```powershell
kernel\scripts\build.ps1 -Check          # what is missing?
kernel\scripts\build.ps1                 # uses kernel/qcom/kona from the Android source tree
```

```bash
kernel/scripts/build.sh                  # fetches the pinned commit from GitHub, about 45 minutes
kernel/scripts/build.sh --clone /path/to/oculus-linux-kernel
kernel/scripts/build.sh --stage dtbs     # device trees only, about two minutes
kernel/scripts/build.sh --stock-config   # without the HZOS options
```

The export from the clone takes several minutes on a hard disk and is 1.1 GB. Use `-ArchiveDir` to put it on
a faster drive. The clone is only read. Its working copy cannot be built on Windows or through WSL: it has
CRLF line endings, text files instead of symlinks, and lacks `aux.c`, a name Windows does not allow.

The result is in `artifacts/kernel/hollywood`, or in `--out DIR`:

```
Image               raw arm64 kernel
dtbs/*.dtb          kona-oculus, kona-v2-oculus, kona-v2.1-oculus
dtbo.img            all six board overlays, without AVB footer
overlays/ modules/ config System.map Module.symvers build-info.txt
```

This is the layout that `HZOS_PREBUILT_KERNEL_DIR` in the device tree and `boot/assemble.py --kernel-dir`
expect. `dtbo.img` is only for the full Android build; a temporary boot uses the stock dtbo partition.

## Before a new kernel is booted

The modules in the vendor partition (Wi-Fi, audio) have to load on it:

```bash
python3 kernel/scripts/check_modules.py --symvers artifacts/kernel/hollywood/Module.symvers \
    --config artifacts/kernel/hollywood/config ${LUMINUSOS_ROOT}/artifacts/kernel/vendor_ko/*.ko
```

After changing a fragment, also run `check_config.py symbols` and `check_config.py kmi`. `kmi` lists the
changed options that appear in kernel headers. Those can change a structure and break every vendor module.

## Tests

```powershell
python -u -X utf8 -m unittest discover -s kernel\tests
```
