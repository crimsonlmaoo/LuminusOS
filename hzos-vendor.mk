#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
# Framework side blobs (system, system_ext, product), such as mrsystemservice.
# Inherited by device/meta/hollywood/hzos.mk for all HZOS products.
#
# Off by default. These replace what the stock system_ext partition provides, and
# none of them has been started on an AOSP framework yet. Enable them with
# HZOS_WITH_META_FRAMEWORK_BLOBS=true after running extract-files.py --apply.
#

ifeq ($(HZOS_WITH_META_FRAMEWORK_BLOBS),true)
PRODUCT_SOONG_NAMESPACES += \
    vendor/meta/hollywood

$(call inherit-product, vendor/meta/hollywood/proprietary/framework-blobs.mk)
endif
