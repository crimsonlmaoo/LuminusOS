# Boot images

Offline tools for Quest 2 boot images. Nothing here talks to a device. The format, the boot chain and the
test plan are in [docs/KERNEL_BOOT.md](../docs/KERNEL_BOOT.md).

| Path | Purpose |
|---|---|
| `assemble.py` | Stock image + shim + profile, and optionally a new kernel → temporary boot image |
| `bootimg.py` | `info`, `verify`, `ls`, `cat`, `unpack`, `repack` |
| `dtbo.py` | `info`, `unpack`, `build` for DTBO images |
| `init/` | The [boot shim](init/README.md) |
| `profiles/` | `gsi` (LineageOS GSI, legacy behaviour) and `hzos` (HZOS DSU image) |

```powershell
$stock = Join-Path $env:LUMINUSOS_ROOT 'artifacts\boot\stock-boot-original-backup.img'
$donor = Join-Path $env:LUMINUSOS_ROOT 'artifacts\boot\quest2android-diagnostic-v134.img'
python -u -X utf8 boot\assemble.py --profile gsi --template $stock --donor $donor
python -u -X utf8 boot\assemble.py --profile gsi --template $stock --donor $donor `
    --set sensors=shim --set tracking=1 --out artifacts\boot\hzos-boot-gsi-tracking.img
python -u -X utf8 boot\bootimg.py verify artifacts\boot\hzos-boot-gsi.img
```

Images go to `artifacts\boot`, next to a `.json` file with the hash of every input. They contain Meta's
kernel and init and must not be committed.

The template must match the installed stock build because its kernel and vendor modules belong together.
Verify the build identifier of the local backup before using it.


## Tests

```powershell
python -u -X utf8 -m unittest discover -s boot\tests
```

Set `HZOS_STOCK_BOOT` and `HZOS_STOCK_DTBO` to local dumps to also check that both formats are reproduced
bit for bit.
