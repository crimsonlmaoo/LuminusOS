#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
# Values marked VERIFIED were read from one of these sources, both for stock
# build 52371960014100150:
#   [boot]   header, AVB footer and ramdisk of the stock boot_a backup image
#   [kernel] Meta's published kernel tree at the commit matching that build
# Values marked UNVERIFIED have to be confirmed before anything relies on them.
#

DEVICE_PATH := device/meta/hollywood

# hzos_hollywood does not match lineage_*, see hzos_hollywood.mk
ifeq ($(LINEAGE_BUILD),)
LINEAGE_BUILD := hollywood
endif

HZOS_VENDOR_MODE ?= prebuilt
ifeq ($(filter prebuilt blobs,$(HZOS_VENDOR_MODE)),)
$(error HZOS_VENDOR_MODE must be "prebuilt" or "blobs", not "$(HZOS_VENDOR_MODE)")
endif

# Include the proprietary files BoardConfig. Comes first because the partition
# settings below depend on what has been staged.
include vendor/meta/hollywood/BoardConfigVendor.mk

# A/B
AB_OTA_UPDATER := true

AB_OTA_PARTITIONS += \
    boot \
    product \
    system \
    system_ext \
    vbmeta \
    vbmeta_system \
    $(HZOS_VENDOR_PARTITIONS)

# HZOS is only ever booted through DSU plus a temporary "fastboot boot". Do not
# produce an OTA zip that would write to boot_b or to the stock super partition.
TARGET_SKIP_OTA_PACKAGE := true

# Architecture
TARGET_ARCH := arm64
TARGET_ARCH_VARIANT := armv8-a
TARGET_CPU_ABI := arm64-v8a
TARGET_CPU_VARIANT := generic
TARGET_CPU_VARIANT_RUNTIME := kryo385

TARGET_2ND_ARCH := arm
TARGET_2ND_ARCH_VARIANT := armv8-a
TARGET_2ND_CPU_ABI := armeabi-v7a
TARGET_2ND_CPU_ABI2 := armeabi
TARGET_2ND_CPU_VARIANT := generic
TARGET_2ND_CPU_VARIANT_RUNTIME := kryo385

# Bootloader
TARGET_BOOTLOADER_BOARD_NAME := hollywood
TARGET_NO_BOOTLOADER := true

# Kernel - boot image (VERIFIED [boot]). The stock load offsets are the
# mkbootimg defaults, so they do not have to be passed.
BOARD_BOOT_HEADER_VERSION := 2
BOARD_INCLUDE_DTB_IN_BOOTIMG := true
BOARD_KERNEL_BASE := 0x00000000
BOARD_KERNEL_IMAGE_NAME := Image
BOARD_KERNEL_PAGESIZE := 4096
BOARD_MKBOOTIMG_ARGS += --header_version $(BOARD_BOOT_HEADER_VERSION)

# Kernel - command line (VERIFIED [boot]). buildvariant= is left out because the
# build system adds it.
BOARD_KERNEL_CMDLINE := \
    androidboot.hardware=hollywood \
    androidboot.memcg=1 \
    cgroup_disable=pressure \
    dhash_entries=16384 \
    ihash_entries=16384 \
    loop.max_part=7 \
    lpm_levels.sleep_disabled=1 \
    mhash_entries=2048 \
    mphash_entries=2048 \
    msm_rtb.filter=0x237 \
    print-fatal-signals=1 \
    printk.devkmsg=on \
    service_locator.enable=1 \
    softdog.soft_panic=1 \
    swiotlb=2048

# Kernel - bring-up only, like the verified legacy boot. init ignores this on
# user builds. Set HZOS_SELINUX_PERMISSIVE=false to work on enforcing.
HZOS_SELINUX_PERMISSIVE ?= true
ifeq ($(HZOS_SELINUX_PERMISSIVE),true)
ifneq ($(TARGET_BUILD_VARIANT),user)
BOARD_KERNEL_CMDLINE += androidboot.selinux=permissive
endif
endif

# Kernel - source (VERIFIED [kernel]: README.meta.md merges these two configs)
TARGET_KERNEL_CONFIG := \
    vendor/oculus_kona_defconfig \
    vendor/oculus_hollywood_defconfig
TARGET_KERNEL_SOURCE := kernel/qcom/kona

# Kernel - use the output of the kernel/ workstream instead of building inline.
# Expects Image and dtbs/*.dtb, and optionally dtbo.img.
ifneq ($(HZOS_PREBUILT_KERNEL_DIR),)
BOARD_PREBUILT_DTBIMAGE_DIR := $(HZOS_PREBUILT_KERNEL_DIR)/dtbs
TARGET_FORCE_PREBUILT_KERNEL := true
TARGET_PREBUILT_KERNEL := $(HZOS_PREBUILT_KERNEL_DIR)/Image
endif

# Metadata (VERIFIED [boot])
BOARD_USES_METADATA_PARTITION := true

# Partitions
BOARD_BOOTIMAGE_PARTITION_SIZE := 83886080
BOARD_FLASH_BLOCK_SIZE := 262144 # (BOARD_KERNEL_PAGESIZE * 64)
BOARD_USERDATAIMAGE_FILE_SYSTEM_TYPE := f2fs
TARGET_USERIMAGES_USE_EXT4 := true
TARGET_USERIMAGES_USE_F2FS := true

# Partitions - dtbo. The AVB footer has to end up at the end of the partition, so
# this is only built when the size was measured from the stock dtbo image.
ifneq ($(BOARD_DTBOIMG_PARTITION_SIZE),)
ifeq ($(HZOS_PREBUILT_KERNEL_DIR),)
AB_OTA_PARTITIONS += dtbo
BOARD_KERNEL_SEPARATED_DTBO := true
else ifneq ($(wildcard $(HZOS_PREBUILT_KERNEL_DIR)/dtbo.img),)
AB_OTA_PARTITIONS += dtbo
BOARD_PREBUILT_DTBOIMAGE := $(HZOS_PREBUILT_KERNEL_DIR)/dtbo.img
endif
endif

# Partitions - logical (VERIFIED [boot]: all of them are ext4). The kernel config
# has no EROFS, so do not switch to it like other kona devices did.
BOARD_PRODUCTIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_SYSTEM_EXTIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_SYSTEMIMAGE_FILE_SYSTEM_TYPE := ext4
TARGET_COPY_OUT_ODM := odm
TARGET_COPY_OUT_PRODUCT := product
TARGET_COPY_OUT_SYSTEM_EXT := system_ext
TARGET_COPY_OUT_VENDOR := vendor

ifeq ($(HZOS_VENDOR_MODE),blobs)
BOARD_ODMIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_VENDORIMAGE_FILE_SYSTEM_TYPE := ext4
endif

# Partitions - super. UNVERIFIED: the real sizes are not known, so super metadata
# is only generated when both are passed in. No other image needs them.
ifneq ($(HZOS_SUPER_PARTITION_SIZE),)
ifeq ($(HZOS_DYNAMIC_GROUP_SIZE),)
$(error HZOS_SUPER_PARTITION_SIZE is set, so HZOS_DYNAMIC_GROUP_SIZE is needed too)
endif
BOARD_SUPER_PARTITION_SIZE := $(HZOS_SUPER_PARTITION_SIZE)
BOARD_SUPER_PARTITION_GROUPS := hzos_dynamic_partitions
BOARD_HZOS_DYNAMIC_PARTITIONS_SIZE := $(HZOS_DYNAMIC_GROUP_SIZE)
BOARD_HZOS_DYNAMIC_PARTITIONS_PARTITION_LIST := product system system_ext $(HZOS_VENDOR_PARTITIONS)
endif

# Platform
# Quest 2 is SM8250 (kona, sold as Snapdragon XR2) and not SM8150 (msmnile).
# VERIFIED [kernel]: qcom,kona device trees and oculus_kona_defconfig.
TARGET_BOARD_PLATFORM := kona
ifeq ($(HZOS_VENDOR_MODE),blobs)
BOARD_USES_QCOM_HARDWARE := true
endif

# Recovery
# The stock boot ramdisk has no recovery resources (VERIFIED [boot]) and HZOS
# never writes a boot or recovery partition, so there is nothing to build.
TARGET_NO_RECOVERY := true

# Root
# "System-as-root" means here that the root directory is part of system.img, while
# first stage init runs from the boot ramdisk. BOARD_BUILD_SYSTEM_ROOT_IMAGE is
# the obsolete variant from before dynamic partitions and has to stay unset.
BOARD_ROOT_EXTRA_SYMLINKS += \
    /mnt/vendor/persist:/persist \
    /vendor/firmware_mnt:/firmware

# SEPolicy
ifeq ($(HZOS_VENDOR_MODE),blobs)
include device/qcom/sepolicy_vndr/SEPolicy.mk
BOARD_VENDOR_SEPOLICY_DIRS += $(DEVICE_PATH)/sepolicy/vendor
endif

# Verified Boot
# Same chain as the avb= flags in the stock fstab (VERIFIED [boot]). The rollback
# indexes stay at 0 so that booting HZOS can never advance the tamper-evident
# counters in RPMB. UNVERIFIED: rollback index locations.
BOARD_AVB_ENABLE := true
BOARD_AVB_ROLLBACK_INDEX := 0
BOARD_AVB_VBMETA_SYSTEM := product system system_ext
BOARD_AVB_VBMETA_SYSTEM_KEY_PATH := external/avb/test/data/testkey_rsa2048.pem
BOARD_AVB_VBMETA_SYSTEM_ALGORITHM := SHA256_RSA2048
BOARD_AVB_VBMETA_SYSTEM_ROLLBACK_INDEX := 0
BOARD_AVB_VBMETA_SYSTEM_ROLLBACK_INDEX_LOCATION := 1

ifneq ($(HZOS_VENDOR_PARTITIONS),)
AB_OTA_PARTITIONS += vbmeta_vendor
BOARD_AVB_VBMETA_VENDOR := $(HZOS_VENDOR_PARTITIONS)
BOARD_AVB_VBMETA_VENDOR_KEY_PATH := external/avb/test/data/testkey_rsa2048.pem
BOARD_AVB_VBMETA_VENDOR_ALGORITHM := SHA256_RSA2048
BOARD_AVB_VBMETA_VENDOR_ROLLBACK_INDEX := 0
BOARD_AVB_VBMETA_VENDOR_ROLLBACK_INDEX_LOCATION := 2
endif

# VINTF
# TODO: declare the vendor.oculus.* and vendor.meta.* HALs of the stock manifest
# in a matrix of our own once extract-files.py has been run on a real OTA.
DEVICE_FRAMEWORK_COMPATIBILITY_MATRIX_FILE := \
    vendor/lineage/config/device_framework_matrix.xml
