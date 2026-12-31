#
# SPDX-FileCopyrightText: The HZOS Project
# SPDX-License-Identifier: Apache-2.0
#
# What an AOSP system needs in order to boot on the unmodified stock vendor and
# odm images. Each entry replaces a runtime bind mount of the legacy GSI port
# (src/wrapper/compat.c, src/apex-helper/apex_setup.c) with a build time setting.
#
# Everything here must be installed to system, system_ext or product. None of it
# has been booted yet, so keep the matching boot shim options until it has.
#

LOCAL_PATH := device/meta/hollywood

# The stock odm image sets ro.zygote=zygote64_stub32, which has no secondary
# zygote. init loads the product partition last, so this value wins without
# having to patch /odm/etc/build.prop.
PRODUCT_PRODUCT_PROPERTIES += \
    ro.zygote=zygote64_32

# The stock init.kona.rc overrides the surfaceflinger service. This overrides it
# back to the AOSP definition.
PRODUCT_PACKAGES += \
    init.hzos.surfaceflinger.rc

# LineageSetupWizard crashes without a WifiManager, which system_server only
# creates when the Wi-Fi feature is declared.
PRODUCT_COPY_FILES += \
    frameworks/native/data/etc/android.hardware.wifi.xml:$(TARGET_COPY_OUT_PRODUCT)/etc/permissions/android.hardware.wifi.xml

# Keep DeviceLockService from starting. It crashed system_server on this device.
PRODUCT_COPY_FILES += \
    $(LOCAL_PATH)/permissions/hollywood-unavailable-features.xml:$(TARGET_COPY_OUT_SYSTEM_EXT)/etc/permissions/hollywood-unavailable-features.xml
