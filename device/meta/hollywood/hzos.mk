#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
# HZOS integration set, shared by hzos_hollywood and hzos_hollywood_dsu.
# Everything here must be installed to system, system_ext or product: vendor and
# odm belong to the stock image during bring-up.
#

LOCAL_PATH := device/meta/hollywood

# Overlays
PRODUCT_PACKAGES += \
    HzosHollywoodFrameworksOverlay \
    HzosHollywoodSettingsProviderOverlay

# Optional density override. The panel is 3664x1920 and shared by both eyes, so
# the usable area per eye is about 1832x1920. The stock ro.sf.lcd_density is kept
# unless this is set, because the right value depends on how HZOS Shell renders.
ifneq ($(HZOS_LCD_DENSITY),)
PRODUCT_PRODUCT_PROPERTIES += \
    ro.sf.lcd_density=$(HZOS_LCD_DENSITY)
endif

# SEPolicy
SYSTEM_EXT_PRIVATE_SEPOLICY_DIRS += $(LOCAL_PATH)/sepolicy/private

#
# Integration points owned by other HZOS workstreams, synced to hzos/ by
# manifests/hzos.xml. Each one is skipped while its Soong module does not exist,
# so that a partial checkout still builds.
#

# HorizonCompat (horizon/)
ifneq ($(wildcard hzos/horizon/Android.bp),)
PRODUCT_PACKAGES += \
    horizon-power-gate \
    horizoncompat-aliasd \
    horizoncompat-healthd

PRODUCT_COPY_FILES += \
    hzos/horizon/config/service-aliases.conf:$(TARGET_COPY_OUT_SYSTEM_EXT)/etc/horizoncompat/service-aliases.conf \
    hzos/horizon/init/horizoncompat.rc:$(TARGET_COPY_OUT_SYSTEM_EXT)/etc/init/horizoncompat.rc
endif

# HZOS Shell (ui/hzos-shell/), org.hzos.shell
# PLACEHOLDER: needs an Android.bp that defines android_app "HzosShell". The
# proposed module is in README.md.
ifneq ($(wildcard hzos/ui/hzos-shell/Android.bp),)
PRODUCT_PACKAGES += \
    HzosShell
endif

# identity/ only provides the hzos-identity-auth Java library. Apps link it
# statically, so there is nothing to install for it.

# Meta framework-side blobs
$(call inherit-product, vendor/meta/hollywood/hzos-vendor.mk)
