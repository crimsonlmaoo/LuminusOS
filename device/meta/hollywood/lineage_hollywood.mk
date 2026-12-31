#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
# Plain LineageOS for Quest 2, without any HZOS component. Useful as a baseline
# when bisecting whether a problem comes from HZOS or from the platform port.
#

# Inherit from those products. Most specific first.
$(call inherit-product, $(SRC_TARGET_DIR)/product/core_64_bit.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/full_base.mk)

# Inherit from hollywood device
$(call inherit-product, device/meta/hollywood/device.mk)

# Inherit some common Lineage stuff. There is no telephony hardware.
$(call inherit-product, vendor/lineage/config/common_full_tablet_wifionly.mk)

PRODUCT_NAME := lineage_hollywood
PRODUCT_DEVICE := hollywood
PRODUCT_MANUFACTURER := Oculus
PRODUCT_MODEL := Quest 2

# Never "oculus": tools/run_boot_trial.py tells stock Meta apart from our builds
# by the "oculus/" fingerprint prefix, and HZOS does not impersonate stock. For
# the same reason BUILD_FINGERPRINT is not overridden anywhere in this tree.
PRODUCT_BRAND := hzos
