#!/usr/bin/env bash
# Build the Quest 2 (hollywood) kernel from Meta's published source.
#
# Usage: build.sh [options]
#   --clone DIR        take the pinned commit from a local clone (it is only read)
#   --source-tar FILE  take the source from a `git archive` tar of the pinned commit
#   --source DIR       build this tree as it is
#                      (default: fetch the pinned commit from GitHub)
#   --commit REV       build another commit
#   --clang DIR        clang toolchain root, the directory that contains bin/clang
#   --any-clang        accept a clang other than the one the stock kernel was built with
#   --work DIR         scratch space on a case-sensitive file system (default ~/.cache/hzos-kernel)
#   --out DIR          where to put the results (default <repo>/artifacts/kernel/hollywood)
#   --stock-config     leave out configs/hzos.config
#   --debug            add configs/hzos-debug.config
#   --stage STAGE      stop after: source, config, dtbs, all (default all)
#   --check            report missing tools and exit
#   --jobs N
#
# Result, in the layout HZOS_PREBUILT_KERNEL_DIR expects:
#   Image  dtbs/*.dtb  dtbo.img  overlays/*.dtbo  modules/*.ko  config  System.map  Module.symvers
#   build-info.txt
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../.." && pwd)
# shellcheck source=../kernel.env
. "$here/../kernel.env"

clone='' source_tar='' source_dir='' clang='' any_clang=0 stock_config=0 debug=0 stage=all check=0
work=${HZOS_KERNEL_WORK:-$HOME/.cache/hzos-kernel}
out=$repo/artifacts/kernel/hollywood
commit=$KERNEL_COMMIT
jobs=$(nproc)

die() { echo "build: $*" >&2; exit 1; }
note() { echo "==> $*"; }

while [ $# -gt 0 ]; do
    case $1 in
        --clone|--source-tar|--source|--commit|--clang|--work|--out|--stage|--jobs)
            [ $# -ge 2 ] || die "$1 needs a value" ;;
    esac
    case $1 in
        --clone) clone=$2; shift ;;
        --source-tar) source_tar=$2; shift ;;
        --source) source_dir=$2; shift ;;
        --commit) commit=$2; shift ;;
        --clang) clang=$2; shift ;;
        --work) work=$2; shift ;;
        --out) out=$2; shift ;;
        --stage) stage=$2; shift ;;
        --jobs) jobs=$2; shift ;;
        --any-clang) any_clang=1 ;;
        --stock-config) stock_config=1 ;;
        --debug) debug=1 ;;
        --check) check=1 ;;
        -h|--help) sed -n '2,/^set -euo/{/^set/d;s/^# \{0,1\}//;p}' "$0"; exit 0 ;;
        *) die "unknown option $1 (see --help)" ;;
    esac
    shift
done
case $stage in source|config|dtbs|all) ;; *) die "unknown stage $stage" ;; esac

# --- host tools ------------------------------------------------------------------------------

find_clang() {
    local dir
    for dir in "$clang" "${CLANG_DIR:-}" "$work/toolchain/clang-$CLANG_REVISION"; do
        [ -n "$dir" ] && [ -x "$dir/bin/clang" ] && { (cd "$dir" && pwd); return; }
    done
    return 1
}

missing=()
for tool in make flex bison bc perl python3 tar gzip git; do
    command -v "$tool" >/dev/null || missing+=("$tool")
done
for header in openssl/bio.h libelf.h; do
    echo "#include <$header>" | cc -E -x c - >/dev/null 2>&1 || missing+=("$header")
done
# CONFIG_DEBUG_INFO_BTF is on in the stock config; link-vmlinux.sh needs pahole 1.16 or later.
command -v pahole >/dev/null || missing+=("pahole")
if ! toolchain=$(find_clang); then
    missing+=("clang-$CLANG_REVISION")
elif ! "$toolchain/bin/clang" --version | grep -q "$CLANG_REVISION" && [ $any_clang = 0 ]; then
    die "$toolchain is not clang $CLANG_REVISION; use that one or pass --any-clang"
fi
if [ ${#missing[@]} -gt 0 ]; then
    echo "Missing: ${missing[*]}" >&2
    echo "  Ubuntu/Debian: sudo apt install build-essential flex bison bc perl python3 git libssl-dev libelf-dev dwarves" >&2
    echo "  clang $CLANG_REVISION: directory clang-$CLANG_REVISION on branch android14-release of" >&2
    echo "    https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86" >&2
    echo "    Unpack it to $work/toolchain/clang-$CLANG_REVISION or pass --clang." >&2
    [ $check = 1 ] && exit 1
    [ "$stage" = source ] || die "install the missing tools first"
fi
[ $check = 1 ] && { note "all tools found, clang in $toolchain"; exit 0; }

# --- source ----------------------------------------------------------------------------------

mkdir -p "$work"
work=$(cd "$work" && pwd)
: >"$work/.hzos-case" && [ -e "$work/.HZOS-CASE" ] &&
    die "$work is on a case-insensitive file system; the kernel has files that differ only in case"

unpack() {  # stdin: tar
    local tree=$1
    rm -rf "$tree.tmp"
    mkdir -p "$tree.tmp"
    tar -xf - -C "$tree.tmp"
    [ -f "$tree.tmp/Makefile" ] || die "the archive does not contain a kernel tree"
    mv "$tree.tmp" "$tree"
}

# Windows cannot check this tree out (a file called aux.c, case collisions, symlinks, CRLF), so read
# the objects of a clone and ignore its working copy.
archive() {
    git --no-optional-locks -c safe.directory='*' -c core.protectNTFS=false -c core.autocrlf=false \
        -c core.eol=lf -C "$1" archive --format=tar "$commit"
}

if [ -n "$source_dir" ]; then
    tree=$(cd "$source_dir" && pwd)
    source_name="tree $tree"
else
    # Symlinks in techpack/audio only resolve if the tree is at <root>/kernel/qcom/kona.
    tree=$work/src-$commit/kernel/qcom/kona
    source_name="commit $commit"
    if [ -d "$tree" ]; then
        note "using $tree"
    elif [ -n "$source_tar" ]; then
        note "unpacking $source_tar"
        embedded=$(git get-tar-commit-id <"$source_tar" 2>/dev/null || true)
        [ -z "$embedded" ] || [ "$embedded" = "$commit" ] || die "$source_tar holds $embedded, not $commit"
        unpack "$tree" <"$source_tar"
    elif [ -n "$clone" ]; then
        note "exporting $commit from $clone"
        archive "$clone" | unpack "$tree"
    else
        note "fetching $commit from $KERNEL_REMOTE"
        [ -d "$work/git" ] || git init -q --bare "$work/git"
        git -C "$work/git" fetch -q --depth 1 "$KERNEL_REMOTE" "$commit"
        archive "$work/git" | unpack "$tree"
    fi
fi
grep -q $'\r' "$tree/scripts/setlocalversion" && die "$tree has CRLF line endings; use --clone or --source-tar"
[ -L "$tree/scripts/dtc/include-prefixes/arm64" ] || die "$tree has no symlinks; use --clone or --source-tar"
[ -e "$tree/techpack/audio/soc/core.h" ] ||
    die "$tree/techpack/audio/soc/core.h is a dangling link; the tree has to be in a directory kernel/qcom/kona"
[ "$stage" = source ] && { note "source ready in $tree"; exit 0; }

# --- configuration ---------------------------------------------------------------------------

build=$work/build
mkdir -p "$build"
fragments=()
[ $stock_config = 1 ] || fragments+=("$here/../configs/hzos.config")
[ $debug = 0 ] || fragments+=("$here/../configs/hzos-debug.config")
defconfigs=()
for config in $DEFCONFIGS; do
    [ -f "$tree/arch/arm64/configs/$config" ] || die "$config is not in this tree"
    defconfigs+=("$tree/arch/arm64/configs/$config")
done

# The variables come from README.meta.md. Its LLVM=1 leaves CC empty in this tree unless REAL_CC is
# set. With the integrated assembler and lld nothing from the GCC 4.9 prebuilts is needed, so the
# GCC_TOOLCHAIN variables point at clang's own directory. The README also sets CROSS_COMPILE_COMPAT,
# but that turns on COMPAT_VDSO, which the stock kernel does not have.
bin=$toolchain/bin
kmake() {
    make -C "$tree" O="$build" -j"$jobs" ARCH=arm64 LLVM=1 LLVM_IAS=1 \
        CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu- \
        GCC_TOOLCHAIN="$toolchain" GCC_TOOLCHAIN_DIR="$bin/" \
        REAL_CC="$bin/clang" LD="$bin/ld.lld" AR="$bin/llvm-ar" LLVM_AR="$bin/llvm-ar" \
        NM="$bin/llvm-nm" LLVM_NM="$bin/llvm-nm" OBJCOPY="$bin/llvm-objcopy" OBJDUMP="$bin/llvm-objdump" \
        READELF="$bin/llvm-readelf" OBJSIZE="$bin/llvm-size" STRIP="$bin/llvm-strip" \
        HOSTCC="$bin/clang" HOSTCXX="$bin/clang++" HOSTAR="$bin/llvm-ar" HOSTLD="$bin/ld.lld" \
        HOSTLDFLAGS=-fuse-ld=lld KBUILD_BUILD_USER=hzos KBUILD_BUILD_HOST=hzos "$@"
}

note "configuring: $DEFCONFIGS ${fragments[*]##*/}"
# merge_config.sh prints every override and leaves its temporary file in the current directory.
(cd "$build" && KCONFIG_CONFIG="$build/.config" sh "$tree/scripts/kconfig/merge_config.sh" -m \
    "${defconfigs[@]}" ${fragments[@]+"${fragments[@]}"} >"$build/merge.log")
kmake olddefconfig
if [ ${#fragments[@]} -gt 0 ]; then
    python3 -B "$here/check_config.py" applied --config "$build/.config" "${fragments[@]}" ||
        die "the kernel dropped part of the HZOS configuration"
fi
[ "$stage" = config ] && { note "configuration ready in $build/.config"; exit 0; }

# --- build -----------------------------------------------------------------------------------

note "building ($stage)"
if [ "$stage" = dtbs ]; then
    kmake dtbs
else
    kmake Image dtbs modules
fi

# --- results ---------------------------------------------------------------------------------

note "collecting results in $out"
staging=$out.tmp
rm -rf "$staging"
mkdir -p "$staging/dtbs" "$staging/overlays"
trees=$build/arch/arm64/boot/dts/oculus
cp "$trees"/kona-oculus.dtb "$trees"/kona-v2-oculus.dtb "$trees"/kona-v2.1-oculus.dtb "$staging/dtbs/"
cp "$trees"/hollywood/hollywood-*-overlay.dtbo "$staging/overlays/"
python3 -B "$repo/boot/dtbo.py" build "$staging/dtbo.img" "$staging"/overlays/*.dtbo
cp "$build/.config" "$staging/config"
release=$(cat "$build/include/config/kernel.release" 2>/dev/null || echo unknown)
if [ "$stage" = all ]; then
    cp "$build/arch/arm64/boot/Image" "$build/System.map" "$build/Module.symvers" "$staging/"
    mkdir "$staging/modules"
    find "$build" -name '*.ko' -exec cp {} "$staging/modules/" \;
    find "$staging/modules" -name '*.ko' -exec "$bin/llvm-strip" --strip-debug {} +
fi
{
    echo "release=$release"
    echo "source=$source_name"
    echo "clang=$("$bin/clang" --version | head -n 1)"
    echo "fragments=${fragments[*]##*/}"
    (cd "$staging" && find . -type f ! -name build-info.txt -print0 | sort -z | xargs -0 sha256sum)
} >"$staging/build-info.txt"
rm -rf "$out"
mv "$staging" "$out"
note "$release is in $out"
