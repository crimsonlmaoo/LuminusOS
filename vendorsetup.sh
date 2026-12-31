#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
# Sourced by build/envsetup.sh. Only defines a helper: it has to stay silent and
# free of side effects, because it is sourced for every other device as well.
#

function hzos_check()
{
    local T=$(gettop)
    if [ ! "$T" ]; then
        echo "Couldn't locate the top of the tree. Try setting TOP." >&2
        return 1
    fi

    local vendor="$T/vendor/meta/hollywood"
    local kernel="$T/kernel/qcom/kona"
    local missing=0

    if [ -f "$vendor/hzos-vendor.mk" ]; then
        echo "vendor tree: ok"
    else
        echo "vendor tree: MISSING ($vendor)"
        missing=1
    fi

    if [ -f "$kernel/arch/arm64/configs/vendor/oculus_hollywood_defconfig" ]; then
        echo "kernel: source"
    elif [ -n "$HZOS_PREBUILT_KERNEL_DIR" ] && [ -f "$T/$HZOS_PREBUILT_KERNEL_DIR/Image" ]; then
        echo "kernel: prebuilt ($HZOS_PREBUILT_KERNEL_DIR)"
    else
        echo "kernel: MISSING, only hzos_hollywood_dsu can be built"
        missing=1
    fi

    if [ -f "$vendor/proprietary/images/vendor.img" ]; then
        echo "stock vendor/odm images: ok"
    else
        echo "stock vendor/odm images: not staged, they will not be packaged"
    fi

    local project
    for project in horizon identity ui/hzos-shell; do
        if [ -f "$T/hzos/$project/Android.bp" ]; then
            echo "hzos/$project: ok"
        else
            echo "hzos/$project: no Android.bp, left out of the build"
        fi
    done

    return $missing
}
