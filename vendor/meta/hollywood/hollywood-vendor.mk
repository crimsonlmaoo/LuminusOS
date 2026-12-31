#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
# Vendor side blobs (vendor, odm). Inherited by device/meta/hollywood/device.mk.
# With HZOS_VENDOR_MODE=prebuilt the stock images are used as a whole, see
# BoardConfigVendor.mk.
#

ifeq ($(HZOS_VENDOR_MODE),blobs)
PRODUCT_SOONG_NAMESPACES += \
    vendor/meta/hollywood

$(call inherit-product-if-exists, vendor/meta/hollywood/proprietary/vendor-blobs.mk)
endif
