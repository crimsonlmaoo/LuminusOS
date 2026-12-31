#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
# Bring-up flavor: one GSI-shaped system.img, with product and system_ext merged
# into /system, for one-shot DSU on top of the untouched stock vendor/odm.
#
# This is lineage_gsi_arm64 without telephony, plus HZOS. It deliberately uses
# the generic_arm64 board so that nothing from BoardConfig.mk in this directory
# (kernel, AVB chain, partition layout) can leak into the image.
#

# See hzos_hollywood.mk
LINEAGE_BUILD := hollywood_dsu

$(call inherit-product, device/generic/common/gsi_arm64.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/full_base.mk)
$(call inherit-product, vendor/lineage/config/common_full_tablet_wifionly.mk)

$(call inherit-product, device/meta/hollywood/stock_vendor_compat.mk)
$(call inherit-product, device/meta/hollywood/hzos.mk)

PRODUCT_USE_DYNAMIC_PARTITION_SIZE := true

TARGET_NO_KERNEL_OVERRIDE := true

PRODUCT_NAME := hzos_hollywood_dsu
PRODUCT_DEVICE := generic_arm64
PRODUCT_BRAND := hzos
PRODUCT_MANUFACTURER := Oculus
PRODUCT_MODEL := Quest 2

PRODUCT_ENFORCE_ARTIFACT_PATH_REQUIREMENTS :=
