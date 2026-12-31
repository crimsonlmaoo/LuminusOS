#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
# Included at the top of device/meta/hollywood/BoardConfig.mk. Sets
# HZOS_VENDOR_PARTITIONS to the vendor side partitions that will be packaged.
#

VENDOR_BLOBS_PATH := vendor/meta/hollywood/proprietary

# Partition sizes measured from the stock images
-include $(VENDOR_BLOBS_PATH)/BoardConfigStock.mk

HZOS_VENDOR_PARTITIONS :=

ifeq ($(HZOS_VENDOR_MODE),blobs)
ifeq ($(wildcard $(VENDOR_BLOBS_PATH)/vendor-blobs.mk),)
$(error HZOS_VENDOR_MODE=blobs needs blobs, run vendor/meta/hollywood/extract-files.py --apply first)
endif
HZOS_VENDOR_PARTITIONS := odm vendor

# Kernel modules and DSP libraries are ELF files, but not Android libraries
BUILD_BROKEN_ELF_PREBUILT_PRODUCT_COPY_FILES := true
else
# Both or none: the two stock images only work together
ifneq ($(and $(wildcard $(VENDOR_BLOBS_PATH)/images/odm.img),$(wildcard $(VENDOR_BLOBS_PATH)/images/vendor.img)),)
BOARD_PREBUILT_ODMIMAGE := $(VENDOR_BLOBS_PATH)/images/odm.img
BOARD_PREBUILT_VENDORIMAGE := $(VENDOR_BLOBS_PATH)/images/vendor.img
HZOS_VENDOR_PARTITIONS := odm vendor
endif
endif
