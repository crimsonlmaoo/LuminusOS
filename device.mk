#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#

LOCAL_PATH := device/meta/hollywood

# Where the vendor and odm partitions come from:
#   prebuilt - the stock vendor.img/odm.img staged by extract-files.py (default).
#              When none are staged, vendor and odm are simply not packaged.
#   blobs    - EXPERIMENTAL: assembled from the individual blobs listed in
#              proprietary-files.txt plus rootdir/ and sepolicy/vendor/.
HZOS_VENDOR_MODE ?= prebuilt

# A/B
PRODUCT_PACKAGES += \
    otapreopt_script \
    update_engine \
    update_verifier

# API level
# UNVERIFIED: assumed from the Android 10 launch release. Confirm against
# ro.product.first_api_level in the stock vendor build.prop.
PRODUCT_SHIPPING_API_LEVEL := 29

# Dynamic partitions
PRODUCT_USE_DYNAMIC_PARTITIONS := true
PRODUCT_USE_DYNAMIC_PARTITION_SIZE := true

# Init - first stage init reads this from the boot ramdisk
PRODUCT_COPY_FILES += \
    $(LOCAL_PATH)/rootdir/etc/fstab.hollywood:$(TARGET_COPY_OUT_RAMDISK)/fstab.hollywood

ifeq ($(HZOS_VENDOR_MODE),blobs)
# Init - replaces the stock vendor init files
PRODUCT_PACKAGES += \
    fstab.hollywood \
    fstab.persist \
    init.hollywood.rc \
    init.hollywood.usb.rc \
    ueventd.hollywood.rc

# Graphics (UNVERIFIED: names of the stock Adreno driver libraries)
PRODUCT_VENDOR_PROPERTIES += \
    ro.hardware.egl=adreno \
    ro.hardware.vulkan=adreno
else
$(call inherit-product, device/meta/hollywood/stock_vendor_compat.mk)
endif

# Storage
$(call inherit-product, $(SRC_TARGET_DIR)/product/emulated_storage.mk)

# VNDK
# The stock vendor image is an Android 14 build that uses VNDK v34. Same settings
# as gsi_release.mk, since newer platforms no longer ship it by default.
KEEP_VNDK ?= false
PRODUCT_EXTRA_VNDK_VERSIONS := 34

# Inherit the proprietary files
$(call inherit-product, vendor/meta/hollywood/hollywood-vendor.mk)
