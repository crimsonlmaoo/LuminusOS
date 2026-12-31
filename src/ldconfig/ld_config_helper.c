/* ============================================================================
 * ld_config_helper.c - static fallback /linkerconfig/ld.config.txt writer
 * for /dev/claude-apex-setup (apex_setup.c in diagnostic-boot-v116/117+).
 *
 * WHY: linkerconfig aborts with
 *   "Check failed: !"undefined var" SANITIZER_DEFAULT_PRODUCT is not defined"
 * before it ever opens /linkerconfig/ld.config.txt, because
 * LoadVndkLibraryListVariables() returns early when
 * /apex/com.android.vndk.v34 is not accessible (or its etc/vndkcore.libraries.34.txt
 * is missing/empty), leaving SANITIZER_DEFAULT_PRODUCT undefined.
 * With the VNDK bind-mount fixed linkerconfig should succeed, but this fallback
 * guarantees that a valid ld.config.txt is always present.
 *
 * WHERE: call write_static_ld_config() from main() right after setup_apexes()
 * (and before setting apexd.status=activated on the default-namespace run).
 *   - apexd-bootstrap run (initial/bootstrap mount ns, early-init):
 *       /linkerconfig is bind-mounted to /linkerconfig/bootstrap
 *       -> writes /linkerconfig/bootstrap/ld.config.txt
 *   - apexd run after enter_default_mount_ns (default mount ns, post-fs-data):
 *       /linkerconfig is bind-mounted to /linkerconfig/default
 *       -> writes /linkerconfig/default/ld.config.txt
 *   - If /linkerconfig is not bind-mounted yet (no bind mount active), it also
 *     tries /linkerconfig/bootstrap/ld.config.txt and
 *     /linkerconfig/default/ld.config.txt when those directories already exist.
 *
 * BEHAVIOUR: never replaces a real linkerconfig-generated config. If the
 * existing file is >= 4096 bytes and does not contain our marker
 * ("static fallback linker configuration"), it is left alone. The empty "#"
 * placeholder written by init.rc is replaced. If linkerconfig runs later and
 * succeeds, it overwrites our fallback with the full generated configuration;
 * if it fails (SIGABRT happens in GetConfiguration() before the output file is
 * opened/truncated), our fallback stays intact.
 *
 * Requires the existing static klog(const char *, long, long) in apex_setup.c.
 * ========================================================================== */

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void klog(const char *msg, long a, long b); /* defined in apex_setup.c */

static const char kStaticLdConfig[] =
  "# ld.config.txt - static fallback linker configuration for LineageOS 21 (Android 14) GSI on Quest 2\n"
  "#\n"
  "# Written by /dev/claude-apex-setup (claude-apex-setup) into /linkerconfig/ld.config.txt,\n"
  "# which is /linkerconfig/bootstrap/ld.config.txt in the bootstrap mount namespace and\n"
  "# /linkerconfig/default/ld.config.txt in the default mount namespace.\n"
  "#\n"
  "# Purpose: give bionic linker64 a valid, permissive namespace configuration even when\n"
  "# linkerconfig aborts (SIGABRT) or has not run yet. If linkerconfig later succeeds it\n"
  "# overwrites this file with the full generated configuration.\n"
  "#\n"
  "# Format verified against bionic/linker/linker_config.cpp (Android 14):\n"
  "#   - all dir.<section> lines must precede the first [section]\n"
  "#   - first dir.* whose prefix matches realpath(executable) selects the section\n"
  "#   - ${LIB} expands to lib64 (64-bit) / lib (32-bit); search paths are realpath-resolved\n"
  "#     and non-existent directories are silently dropped at parse time\n"
  "#   - every linked namespace must be in additional.namespaces and have either\n"
  "#     .link.<to>.shared_libs or .link.<to>.allow_all_shared_libs = true (never both)\n"
  "#\n"
  "# Keep lines short of \"+=\" inside values: bionic splits the first \"+=\" as append.\n"
  "\n"
  "# ---------------------------------------------------------------------------\n"
  "# Section selection (first matching prefix wins; must precede every [section])\n"
  "# ---------------------------------------------------------------------------\n"
  "dir.system = /system/bin/\n"
  "dir.system = /system/xbin/\n"
  "dir.system = /system/system_ext/bin/\n"
  "dir.system = /system_ext/bin/\n"
  "dir.system = /apex/\n"
  "dir.product = /product/bin/\n"
  "dir.product = /system/product/bin/\n"
  "dir.vendor = /odm/bin/\n"
  "dir.vendor = /vendor/bin/\n"
  "dir.vendor = /system/vendor/bin/\n"
  "dir.vendor = /data/nativetest/odm\n"
  "dir.vendor = /data/nativetest64/odm\n"
  "dir.vendor = /data/benchmarktest/odm\n"
  "dir.vendor = /data/benchmarktest64/odm\n"
  "dir.vendor = /data/nativetest/vendor\n"
  "dir.vendor = /data/nativetest64/vendor\n"
  "dir.vendor = /data/benchmarktest/vendor\n"
  "dir.vendor = /data/benchmarktest64/vendor\n"
  "dir.unrestricted = /data/nativetest/unrestricted\n"
  "dir.unrestricted = /data/nativetest64/unrestricted\n"
  "dir.unrestricted = /data/local/tmp\n"
  "dir.postinstall = /postinstall\n"
  "# Fallback: any other binary (e.g. under /data, /sbin-resolved paths) uses [system]\n"
  "dir.system = /data\n"
  "\n"
  "[system]\n"
  "additional.namespaces = sphal,vndk,rs\n"
  "\n"
  "# \"default\" namespace for framework / system / APEX binaries.\n"
  "# isolated = false: permissive (same as the bionic no-config default namespace),\n"
  "# plus every APEX library directory is searchable so APEX-only libraries resolve.\n"
  "namespace.default.isolated = false\n"
  "namespace.default.visible = true\n"
  "# search order: runtime bionic -> runtime -> system -> system_ext -> product -> APEXes -> vndk -> vendor (last resort)\n"
  "namespace.default.search.paths = /apex/com.android.runtime/${LIB}/bionic\n"
  "namespace.default.search.paths += /apex/com.android.runtime/${LIB}\n"
  "namespace.default.search.paths += /system/${LIB}\n"
  "namespace.default.search.paths += /system_ext/${LIB}\n"
  "namespace.default.search.paths += /system/system_ext/${LIB}\n"
  "namespace.default.search.paths += /system/product/${LIB}\n"
  "namespace.default.search.paths += /product/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.adbd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.adservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.apex.cts.shim.v1_with_prebuilts/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.appsearch/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.art/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.btservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.cellbroadcast/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.compos/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.configinfrastructure/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.conscrypt/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.devicelock/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.extservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.healthfitness/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.i18n/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.ipsec/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.media/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.media.swcodec/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.mediaprovider/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.neuralnetworks/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.ondevicepersonalization/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.os.statsd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.permission/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.resolv/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.rkpd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.scheduling/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.sdkext/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.tethering/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.tzdata/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.uwb/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.virt/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.wifi/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.vndk.v34/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.vndk.${VNDK_APEX_VER}/${LIB}\n"
  "namespace.default.search.paths += /odm/${LIB}\n"
  "namespace.default.search.paths += /odm/${LIB}/hw\n"
  "namespace.default.search.paths += /odm/${LIB}/egl\n"
  "namespace.default.search.paths += /vendor/${LIB}\n"
  "namespace.default.search.paths += /vendor/${LIB}/hw\n"
  "namespace.default.search.paths += /vendor/${LIB}/egl\n"
  "namespace.default.search.paths += /system/vendor/${LIB}\n"
  "namespace.default.search.paths += /system/vendor/${LIB}/hw\n"
  "namespace.default.search.paths += /system/vendor/${LIB}/egl\n"
  "# permitted.paths are advisory while isolated = false; kept so the block is ready if\n"
  "# isolated is ever flipped to true.\n"
  "namespace.default.permitted.paths = /system/${LIB}/drm\n"
  "namespace.default.permitted.paths += /system/${LIB}/extractors\n"
  "namespace.default.permitted.paths += /system/${LIB}/hw\n"
  "namespace.default.permitted.paths += /system/${LIB}/bootstrap\n"
  "namespace.default.permitted.paths += /system/framework\n"
  "namespace.default.permitted.paths += /system/app\n"
  "namespace.default.permitted.paths += /system/priv-app\n"
  "namespace.default.permitted.paths += /system_ext/${LIB}\n"
  "namespace.default.permitted.paths += /system_ext/framework\n"
  "namespace.default.permitted.paths += /system_ext/app\n"
  "namespace.default.permitted.paths += /system_ext/priv-app\n"
  "namespace.default.permitted.paths += /product/${LIB}\n"
  "namespace.default.permitted.paths += /product/framework\n"
  "namespace.default.permitted.paths += /product/app\n"
  "namespace.default.permitted.paths += /product/priv-app\n"
  "namespace.default.permitted.paths += /vendor/framework\n"
  "namespace.default.permitted.paths += /vendor/app\n"
  "namespace.default.permitted.paths += /vendor/priv-app\n"
  "namespace.default.permitted.paths += /odm/framework\n"
  "namespace.default.permitted.paths += /odm/app\n"
  "namespace.default.permitted.paths += /odm/priv-app\n"
  "namespace.default.permitted.paths += /oem/app\n"
  "namespace.default.permitted.paths += /apex\n"
  "namespace.default.permitted.paths += /data\n"
  "namespace.default.permitted.paths += /mnt/expand\n"
  "\n"
  "# \"sphal\" namespace: exported for vendor EGL/GLES/Vulkan/HAL drivers (libEGL, SurfaceFlinger,\n"
  "# media/camera code call android_get_exported_namespace(\"sphal\") + android_dlopen_ext).\n"
  "namespace.sphal.isolated = true\n"
  "namespace.sphal.visible = true\n"
  "namespace.sphal.search.paths = /odm/${LIB}\n"
  "namespace.sphal.search.paths += /odm/${LIB}/hw\n"
  "namespace.sphal.search.paths += /odm/${LIB}/egl\n"
  "namespace.sphal.search.paths += /vendor/${LIB}\n"
  "namespace.sphal.search.paths += /vendor/${LIB}/hw\n"
  "namespace.sphal.search.paths += /vendor/${LIB}/egl\n"
  "namespace.sphal.search.paths += /system/vendor/${LIB}\n"
  "namespace.sphal.search.paths += /system/vendor/${LIB}/hw\n"
  "namespace.sphal.search.paths += /system/vendor/${LIB}/egl\n"
  "namespace.sphal.search.paths += /apex/com.android.vndk.${VNDK_APEX_VER}/${LIB}\n"
  "namespace.sphal.search.paths += /apex/com.android.vndk.v34/${LIB}\n"
  "namespace.sphal.permitted.paths = /odm\n"
  "namespace.sphal.permitted.paths += /vendor\n"
  "namespace.sphal.permitted.paths += /system/vendor\n"
  "namespace.sphal.permitted.paths += /apex\n"
  "namespace.sphal.links = default\n"
  "namespace.sphal.link.default.allow_all_shared_libs = true\n"
  "\n"
  "# \"vndk\" namespace: exported VNDK view (VNDK / VNDK-SP libraries).\n"
  "namespace.vndk.isolated = true\n"
  "namespace.vndk.visible = true\n"
  "namespace.vndk.search.paths = /odm/${LIB}/vndk-sp\n"
  "namespace.vndk.search.paths += /odm/${LIB}/vndk\n"
  "namespace.vndk.search.paths += /vendor/${LIB}/vndk-sp\n"
  "namespace.vndk.search.paths += /vendor/${LIB}/vndk\n"
  "namespace.vndk.search.paths += /apex/com.android.vndk.${VNDK_APEX_VER}/${LIB}\n"
  "namespace.vndk.search.paths += /apex/com.android.vndk.v34/${LIB}\n"
  "namespace.vndk.search.paths += /odm/${LIB}\n"
  "namespace.vndk.search.paths += /vendor/${LIB}\n"
  "namespace.vndk.permitted.paths = /odm\n"
  "namespace.vndk.permitted.paths += /vendor\n"
  "namespace.vndk.permitted.paths += /system/vendor\n"
  "namespace.vndk.permitted.paths += /apex\n"
  "namespace.vndk.links = default\n"
  "namespace.vndk.link.default.allow_all_shared_libs = true\n"
  "\n"
  "# \"rs\" namespace: renderscript (libRS_internal.so etc.); tiny, exported for parity with AOSP.\n"
  "namespace.rs.isolated = true\n"
  "namespace.rs.visible = true\n"
  "namespace.rs.search.paths = /odm/${LIB}/vndk-sp\n"
  "namespace.rs.search.paths += /vendor/${LIB}/vndk-sp\n"
  "namespace.rs.search.paths += /apex/com.android.vndk.${VNDK_APEX_VER}/${LIB}\n"
  "namespace.rs.search.paths += /apex/com.android.vndk.v34/${LIB}\n"
  "namespace.rs.search.paths += /odm/${LIB}\n"
  "namespace.rs.search.paths += /vendor/${LIB}\n"
  "namespace.rs.permitted.paths = /odm\n"
  "namespace.rs.permitted.paths += /vendor\n"
  "namespace.rs.permitted.paths += /system/vendor\n"
  "namespace.rs.permitted.paths += /apex\n"
  "namespace.rs.permitted.paths += /data\n"
  "namespace.rs.links = default\n"
  "namespace.rs.link.default.allow_all_shared_libs = true\n"
  "\n"
  "[vendor]\n"
  "# Vendor / odm binaries: vendor, odm and VNDK libraries take priority over system libs.\n"
  "namespace.default.isolated = false\n"
  "namespace.default.visible = true\n"
  "namespace.default.search.paths = /odm/${LIB}\n"
  "namespace.default.search.paths += /odm/${LIB}/hw\n"
  "namespace.default.search.paths += /odm/${LIB}/egl\n"
  "namespace.default.search.paths += /vendor/${LIB}\n"
  "namespace.default.search.paths += /vendor/${LIB}/hw\n"
  "namespace.default.search.paths += /vendor/${LIB}/egl\n"
  "namespace.default.search.paths += /system/vendor/${LIB}\n"
  "namespace.default.search.paths += /system/vendor/${LIB}/hw\n"
  "namespace.default.search.paths += /system/vendor/${LIB}/egl\n"
  "namespace.default.search.paths += /apex/com.android.vndk.${VNDK_APEX_VER}/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.vndk.v34/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.runtime/${LIB}/bionic\n"
  "namespace.default.search.paths += /apex/com.android.runtime/${LIB}\n"
  "namespace.default.search.paths += /system/${LIB}\n"
  "namespace.default.search.paths += /system_ext/${LIB}\n"
  "namespace.default.search.paths += /system/system_ext/${LIB}\n"
  "namespace.default.search.paths += /system/product/${LIB}\n"
  "namespace.default.search.paths += /product/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.adbd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.adservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.apex.cts.shim.v1_with_prebuilts/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.appsearch/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.art/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.btservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.cellbroadcast/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.compos/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.configinfrastructure/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.conscrypt/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.devicelock/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.extservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.healthfitness/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.i18n/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.ipsec/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.media/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.media.swcodec/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.mediaprovider/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.neuralnetworks/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.ondevicepersonalization/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.os.statsd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.permission/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.resolv/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.rkpd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.scheduling/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.sdkext/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.tethering/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.tzdata/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.uwb/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.virt/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.wifi/${LIB}\n"
  "namespace.default.permitted.paths = /odm\n"
  "namespace.default.permitted.paths += /vendor\n"
  "namespace.default.permitted.paths += /system/vendor\n"
  "namespace.default.permitted.paths += /system\n"
  "namespace.default.permitted.paths += /apex\n"
  "namespace.default.permitted.paths += /data\n"
  "\n"
  "[product]\n"
  "namespace.default.isolated = false\n"
  "namespace.default.visible = true\n"
  "namespace.default.search.paths = /product/${LIB}\n"
  "namespace.default.search.paths += /system/product/${LIB}\n"
  "namespace.default.search.paths += /system/${LIB}\n"
  "namespace.default.search.paths += /system_ext/${LIB}\n"
  "namespace.default.search.paths += /system/system_ext/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.runtime/${LIB}/bionic\n"
  "namespace.default.search.paths += /apex/com.android.runtime/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.adbd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.adservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.apex.cts.shim.v1_with_prebuilts/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.appsearch/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.art/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.btservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.cellbroadcast/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.compos/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.configinfrastructure/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.conscrypt/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.devicelock/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.extservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.healthfitness/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.i18n/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.ipsec/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.media/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.media.swcodec/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.mediaprovider/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.neuralnetworks/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.ondevicepersonalization/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.os.statsd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.permission/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.resolv/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.rkpd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.scheduling/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.sdkext/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.tethering/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.tzdata/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.uwb/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.virt/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.wifi/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.vndk.v34/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.vndk.${VNDK_APEX_VER}/${LIB}\n"
  "namespace.default.search.paths += /odm/${LIB}\n"
  "namespace.default.search.paths += /odm/${LIB}/hw\n"
  "namespace.default.search.paths += /odm/${LIB}/egl\n"
  "namespace.default.search.paths += /vendor/${LIB}\n"
  "namespace.default.search.paths += /vendor/${LIB}/hw\n"
  "namespace.default.search.paths += /vendor/${LIB}/egl\n"
  "namespace.default.search.paths += /system/vendor/${LIB}\n"
  "namespace.default.search.paths += /system/vendor/${LIB}/hw\n"
  "namespace.default.search.paths += /system/vendor/${LIB}/egl\n"
  "namespace.default.permitted.paths = /product\n"
  "namespace.default.permitted.paths += /system/product\n"
  "namespace.default.permitted.paths += /system\n"
  "namespace.default.permitted.paths += /apex\n"
  "namespace.default.permitted.paths += /data\n"
  "namespace.default.permitted.paths += /mnt/expand\n"
  "\n"
  "[unrestricted]\n"
  "namespace.default.isolated = false\n"
  "namespace.default.visible = true\n"
  "namespace.default.search.paths = /apex/com.android.runtime/${LIB}/bionic\n"
  "namespace.default.search.paths += /apex/com.android.runtime/${LIB}\n"
  "namespace.default.search.paths += /system/${LIB}\n"
  "namespace.default.search.paths += /system_ext/${LIB}\n"
  "namespace.default.search.paths += /system/system_ext/${LIB}\n"
  "namespace.default.search.paths += /system/product/${LIB}\n"
  "namespace.default.search.paths += /product/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.adbd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.adservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.apex.cts.shim.v1_with_prebuilts/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.appsearch/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.art/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.btservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.cellbroadcast/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.compos/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.configinfrastructure/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.conscrypt/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.devicelock/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.extservices/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.healthfitness/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.i18n/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.ipsec/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.media/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.media.swcodec/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.mediaprovider/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.neuralnetworks/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.ondevicepersonalization/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.os.statsd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.permission/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.resolv/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.rkpd/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.scheduling/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.sdkext/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.tethering/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.tzdata/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.uwb/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.virt/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.wifi/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.vndk.v34/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.vndk.${VNDK_APEX_VER}/${LIB}\n"
  "namespace.default.search.paths += /odm/${LIB}\n"
  "namespace.default.search.paths += /odm/${LIB}/hw\n"
  "namespace.default.search.paths += /odm/${LIB}/egl\n"
  "namespace.default.search.paths += /vendor/${LIB}\n"
  "namespace.default.search.paths += /vendor/${LIB}/hw\n"
  "namespace.default.search.paths += /vendor/${LIB}/egl\n"
  "namespace.default.search.paths += /system/vendor/${LIB}\n"
  "namespace.default.search.paths += /system/vendor/${LIB}/hw\n"
  "namespace.default.search.paths += /system/vendor/${LIB}/egl\n"
  "namespace.default.permitted.paths = /system\n"
  "namespace.default.permitted.paths += /system_ext\n"
  "namespace.default.permitted.paths += /product\n"
  "namespace.default.permitted.paths += /apex\n"
  "namespace.default.permitted.paths += /vendor\n"
  "namespace.default.permitted.paths += /odm\n"
  "namespace.default.permitted.paths += /data\n"
  "namespace.default.permitted.paths += /mnt/expand\n"
  "\n"
  "[postinstall]\n"
  "namespace.default.isolated = false\n"
  "namespace.default.search.paths = /system/${LIB}\n"
  "namespace.default.search.paths += /system_ext/${LIB}\n"
  "namespace.default.search.paths += /system/system_ext/${LIB}\n"
  "namespace.default.search.paths += /system/product/${LIB}\n"
  "namespace.default.search.paths += /product/${LIB}\n"
  "namespace.default.search.paths += /apex/com.android.runtime/${LIB}/bionic\n"
  "namespace.default.search.paths += /apex/com.android.runtime/${LIB}\n"
  "\n";

static const char kFallbackMarker[] = "static fallback linker configuration";

/* Returns 1 if an existing file at path looks like a real generated config
 * (large and without our marker), 0 otherwise (missing / empty / "#" / ours). */
static int keep_existing_ld_config(const char *path) {
  int fd = open(path, O_RDONLY | O_CLOEXEC);
  if (fd < 0) return 0;
  char buf[4096];
  ssize_t n = read(fd, buf, sizeof(buf) - 1);
  close(fd);
  if (n <= 0) return 0; /* empty */
  buf[n] = 0;
  if (strstr(buf, kFallbackMarker) != NULL) return 0; /* our own previous fallback */
  struct stat st;
  if (stat(path, &st) == 0 && st.st_size >= 4096) {
    klog("ld.config: keeping existing large generated config", (long)st.st_size, 0);
    return 1;
  }
  return 0;
}

static void write_ld_config_file(const char *path) {
  if (keep_existing_ld_config(path)) return;

  int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
  if (fd < 0) {
    klog("ld.config: open failed", (long)errno, 0);
    return;
  }
  size_t len = sizeof(kStaticLdConfig) - 1;
  size_t off = 0;
  int err = 0;
  while (off < len) {
    ssize_t w = write(fd, kStaticLdConfig + off, len - off);
    if (w < 0) {
      if (errno == EINTR) continue;
      err = errno;
      break;
    }
    off += (size_t)w;
  }
  if (err == 0) {
    fsync(fd);
    fchmod(fd, 0644);
  }
  close(fd);
  klog("ld.config: fallback written bytes/err", (long)off, (long)err);
}

static void write_static_ld_config(void) {
  mkdir("/linkerconfig", 0755);

  /* Current namespace's /linkerconfig view (bootstrap -> /linkerconfig/bootstrap,
   * default -> /linkerconfig/default). In the bootstrap namespace this is
   * /linkerconfig/bootstrap/ld.config.txt; in the default namespace this is
   * /linkerconfig/default/ld.config.txt. */
  write_ld_config_file("/linkerconfig/ld.config.txt");

  /* Only reachable when /linkerconfig is not bind-mounted over (early or
   * non-standard namespace); harmless ENOENT otherwise because the parent
   * directories do not exist inside the bind-mounted view. */
  if (access("/linkerconfig/bootstrap", F_OK) == 0) {
    write_ld_config_file("/linkerconfig/bootstrap/ld.config.txt");
  }
  if (access("/linkerconfig/default", F_OK) == 0) {
    write_ld_config_file("/linkerconfig/default/ld.config.txt");
  }
}
/* ==== END ld.config fallback snippet ==== */
