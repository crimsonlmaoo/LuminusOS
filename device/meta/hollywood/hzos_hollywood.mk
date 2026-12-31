#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
# Full HZOS device product: system, system_ext, product, boot and vbmeta images,
# plus the stock vendor/odm images when they have been staged.
#

# lunch only exports LINEAGE_BUILD for products named lineage_*. When it is
# empty, build/make skips BoardConfigLineage.mk, which silently drops the inline
# kernel build and all Lineage Soong config variables.
LINEAGE_BUILD := hollywood

$(call inherit-product, device/meta/hollywood/lineage_hollywood.mk)
$(call inherit-product, device/meta/hollywood/hzos.mk)

PRODUCT_NAME := hzos_hollywood
PRODUCT_DEVICE := hollywood
