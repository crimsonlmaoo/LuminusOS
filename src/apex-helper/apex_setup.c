#define _GNU_SOURCE
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/vfs.h>
#include <sys/wait.h>
#include <sys/sysmacros.h>
#include <sys/system_properties.h>
#include <dirent.h>
#include <fcntl.h>
#include <unistd.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <errno.h>
#include <linux/magic.h>

static long pb_varint(const unsigned char *b, long n, long *pos) {
  long val = 0; int shift = 0; long p = *pos;
  while (p < n && shift < 64) {
    unsigned char c = b[p++];
    val |= (long)(c & 0x7f) << shift;
    if (!(c & 0x80)) { *pos = p; return val; }
    shift += 7;
  }
  *pos = p; return -1;
}

static void apex_manifest_info(const char *dir, long *ver_out, char *name_out, size_t name_sz) {
  *ver_out = 1;
  name_out[0] = 0;
  char p[512]; snprintf(p, sizeof(p), "%s/apex_manifest.pb", dir);
  int fd = open(p, O_RDONLY | O_CLOEXEC);
  if (fd < 0) return;
  unsigned char buf[1024]; ssize_t n = read(fd, buf, sizeof(buf)); close(fd);
  if (n <= 0) return;
  long pos = 0;
  while (pos < n) {
    long tag = pb_varint(buf, n, &pos);
    if (tag <= 0) break;
    long field = tag >> 3, wt = tag & 7;
    if (wt == 0) { long v = pb_varint(buf, n, &pos); if (field == 2 && v > 0) *ver_out = v; }
    else if (wt == 2) {
      long len = pb_varint(buf, n, &pos);
      if (len < 0 || pos + len > n) break;
      if (field == 1 && (size_t)len < name_sz) { memcpy(name_out, buf + pos, len); name_out[len] = 0; }
      pos += len;
    } else break;
  }
}

static void klog(const char *msg, long a, long b) {
  int fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
  if (fd >= 0) {
    char buf[220]; int n = snprintf(buf, sizeof(buf), "<6>claude-apex-setup: %s %ld %ld\n", msg, a, b);
    if (n > 0 && n < (int)sizeof(buf)) write(fd, buf, n);
    close(fd);
  }
}

static int bind_apex_pair(const char *src, const char *name, long ver) {
  char dst[512];
  snprintf(dst, sizeof(dst), "/apex/%s", name);
  mkdir(dst, 0755);
  int r1 = mount(src, dst, NULL, MS_BIND | MS_REC, NULL);
  if (r1) klog("apex bind failed for", (long)name[0], errno);
  snprintf(dst, sizeof(dst), "/apex/%s@%ld", name, ver);
  mkdir(dst, 0755);
  mount(src, dst, NULL, MS_BIND | MS_REC, NULL);
  return r1 == 0 ? 0 : -1;
}

static void setup_apexes(void) {
  struct statfs sf;
  if (statfs("/apex", &sf) || sf.f_type != TMPFS_MAGIC) {
    mkdir("/apex", 0755);
    mount("tmpfs", "/apex", "tmpfs", 0, "mode=755,nosuid,nodev");
  }
  const char *cands[] = { "/system/system_ext/apex", "/system_ext/apex", "/system/apex", NULL };
  const char *chosen = NULL;
  for (int i = 0; cands[i]; i++) {
    char probe[512]; snprintf(probe, sizeof(probe), "%s/com.android.runtime/bin/linker64", cands[i]);
    if (access(probe, X_OK) == 0) { chosen = cands[i]; break; }
  }
  if (!chosen) { klog("NO flattened runtime source found", 0, errno); return; }

  DIR *d = opendir(chosen);
  if (!d) return;
  char xml[131072]; size_t xp = 0;
  xp += snprintf(xml + xp, sizeof(xml) - xp, "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<apex-info-list>\n");
  char emitted[64][64]; int emitted_n = 0;
  struct dirent *e;
  int count = 0, bfail = 0;
  while ((e = readdir(d))) {
    if (e->d_name[0] == '.') continue;
    char src[512];
    snprintf(src, sizeof(src), "%s/%s", chosen, e->d_name);
    struct stat st;
    if (stat(src, &st) || !S_ISDIR(st.st_mode)) continue;
    long ver; char pkg[96];
    apex_manifest_info(src, &ver, pkg, sizeof(pkg));
    if (pkg[0] == 0) strncpy(pkg, e->d_name, sizeof(pkg) - 1);
    bfail += (bind_apex_pair(src, e->d_name, ver) != 0);
    if (strcmp(pkg, e->d_name) != 0) bfail += (bind_apex_pair(src, pkg, ver) != 0);

    for (int k = 0; k < 2; k++) {
      const char *mn = k == 0 ? pkg : e->d_name;
      if (k == 1 && strcmp(pkg, e->d_name) == 0) break;
      int dup = 0;
      for (int q = 0; q < emitted_n; q++) if (!strcmp(emitted[q], mn)) dup = 1;
      if (dup) continue;
      if (emitted_n < 64) strncpy(emitted[emitted_n++], mn, 63);
      if (xp < sizeof(xml) - 1024) {
        xp += snprintf(xml + xp, sizeof(xml) - xp,
          "    <apex-info moduleName=\"%s\" modulePath=\"/apex/%s\" preinstalledModulePath=\"/apex/%s\" versionCode=\"%ld\" versionName=\"\" isFactory=\"true\" isActive=\"true\" lastUpdateMillis=\"1230768000\" provideSharedApexLibs=\"false\">\n    </apex-info>\n",
          mn, mn, mn, ver);
      }
    }
    count++;
  }
  closedir(d);
  xp += snprintf(xml + xp, sizeof(xml) - xp, "</apex-info-list>\n");
  const char *xnames[] = { "/apex/apex-info-list.xml", "/apex/.default-apex-info-list.xml", "/apex/.bootstrap-apex-info-list.xml" };
  for (int i = 0; i < 3; i++) {
    int f = open(xnames[i], O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
    if (f >= 0) { write(f, xml, xp); fsync(f); close(f); }
    chmod(xnames[i], 0644);
  }
  chmod("/apex", 0755);
  klog("APEX setup done count/bfail", count, bfail);
  klog("vndk.v34 and runtime linker64 X_OK", access("/apex/com.android.vndk.v34/lib64", F_OK) == 0, access("/apex/com.android.runtime/bin/linker64", X_OK) == 0);
}

static int find_dm_by_name(const char *wanted, char *dev_out, size_t cap) {
  DIR *d = opendir("/sys/block");
  if (!d) return -1;
  struct dirent *e;
  while ((e = readdir(d))) {
    if (strncmp(e->d_name, "dm-", 3)) continue;
    char p[256], name[128];
    snprintf(p, sizeof(p), "/sys/block/%s/dm/name", e->d_name);
    int f = open(p, O_RDONLY | O_CLOEXEC);
    if (f < 0) continue;
    ssize_t n = read(f, name, sizeof(name) - 1); close(f);
    if (n <= 0) continue;
    name[n] = 0; name[strcspn(name, "\r\n")] = 0;
    if (strcmp(name, wanted)) continue;
    snprintf(dev_out, cap, "/dev/block/%s", e->d_name);
    struct stat st;
    if (stat(dev_out, &st) || !S_ISBLK(st.st_mode)) {
      snprintf(p, sizeof(p), "/sys/block/%s/dev", e->d_name);
      int df = open(p, O_RDONLY | O_CLOEXEC);
      if (df < 0) return -1;
      n = read(df, name, sizeof(name) - 1); close(df);
      unsigned maj = 0, min = 0;
      sscanf(name, "%u:%u", &maj, &min);
      snprintf(dev_out, cap, "/dev/claude-dm-%s", e->d_name);
      unlink(dev_out);
      if (mknod(dev_out, S_IFBLK | 0600, makedev(maj, min)) && errno != EEXIST) return -1;
    }
    closedir(d);
    return 0;
  }
  closedir(d);
  return -1;
}

static void ensure_ext4_data(void) {
  char dev[256];
  if (find_dm_by_name("userdata_gsi", dev, sizeof(dev)) != 0) {
    klog("userdata_gsi dm not found", errno, 0);
    return;
  }
  int fd = open(dev, O_RDONLY | O_CLOEXEC);
  if (fd < 0) { klog("open userdata block failed", errno, 0); return; }
  unsigned char sb[1024];
  ssize_t n = pread(fd, sb, sizeof(sb), 1024);
  close(fd);
  int is_ext4 = (n == 1024 && sb[56] == 0x53 && sb[57] == 0xEF);
  if (!is_ext4) {
    klog("formatting userdata_gsi as ext4", 0, 0);
    pid_t pid = fork();
    if (pid == 0) {
      char *args[] = { "/system/bin/mke2fs", "-t", "ext4", "-F", "-b", "4096", dev, NULL };
      execv(args[0], args);
      _exit(127);
    }
    int st = 0;
    waitpid(pid, &st, 0);
    klog("mke2fs userdata_gsi finished status", st, (st >> 8) & 0xff);
  } else {
    klog("userdata_gsi already ext4", 0, 0);
  }

  // Build patched fstab.hollywood with plain unencrypted ext4 /data on 'dev'
  int in = open("/vendor/etc/fstab.hollywood", O_RDONLY | O_CLOEXEC);
  if (in >= 0) {
    char buf[32768]; ssize_t rn = read(in, buf, sizeof(buf) - 1); close(in);
    if (rn > 0) {
      buf[rn] = 0;
      int out = open("/dev/claude-fstab.hollywood", O_WRONLY | O_CREAT | O_TRUNC, 0644);
      if (out >= 0) {
        char *s = buf, *endp = buf + rn;
        while (s < endp) {
          char *nl = memchr(s, '\n', endp - s);
          char *le = nl ? nl + 1 : endp;
          char line[4096]; int ll = (int)(le - s); if (ll > 4090) ll = 4090;
          memcpy(line, s, ll); line[ll] = 0;
          // Replace fstab entry whose 2nd token is /data
          char t1[512] = {0}, t2[128] = {0};
          sscanf(line, "%511s %127s", t1, t2);
          if (t1[0] && t1[0] != '#' && !strcmp(t2, "/data")) {
            char nl2[1024];
            int wn = snprintf(nl2, sizeof(nl2), "%s /data ext4 rw,noatime,nosuid,nodev wait,latemount\n", dev);
            write(out, nl2, wn);
          } else {
            write(out, s, le - s);
          }
          s = le;
        }
        fsync(out); close(out);
        // Also bind into chroot for helpers reading via /proc root
        if (mount("/dev/claude-fstab.hollywood", "/vendor/etc/fstab.hollywood", NULL, MS_BIND, NULL))
          klog("fstab.hollywood bind failed", errno, 0);
        else klog("fstab.hollywood ext4 /data bound OK", 0, 0);
      }
    }
  }
  // Fix nosymfollow in fstab.persist
  int pin = open("/vendor/etc/fstab.persist", O_RDONLY | O_CLOEXEC);
  if (pin >= 0) {
    char pbuf[8192]; ssize_t pn = read(pin, pbuf, sizeof(pbuf) - 1); close(pin);
    if (pn > 0) {
      pbuf[pn] = 0;
      char *pos;
      while ((pos = strstr(pbuf, "nosymfollow,"))) memmove(pos, pos + 11, strlen(pos + 11) + 1);
      int po = open("/dev/claude-fstab.persist", O_WRONLY | O_CREAT | O_TRUNC, 0644);
      if (po >= 0) {
        write(po, pbuf, strlen(pbuf)); close(po);
        mount("/dev/claude-fstab.persist", "/vendor/etc/fstab.persist", NULL, MS_BIND, NULL);
      }
    }
  }
}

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



static void mask_devicelock_feature(void) {
  static const char rel_paths[][220] = {
    "/apex/com.android.devicelock/etc/permissions/privapp_allowlist_com.android.devicelockcontroller.xml",
    "product/etc/permissions/privapp_allowlist_com.android.devicelockcontroller.xml",
    "/system/system_ext/apex/com.android.devicelock/etc/permissions/privapp_allowlist_com.android.devicelockcontroller.xml",
  };
  int mounted = 0;
  for (int i = 0; i < 3; i++) {
    const char *p = rel_paths[i];
    if (p[0] != '/' && strncmp(p, "product", 7) == 0) {
      // convert to absolute chroot/mount view (helper runs in init's mount ns so use /system/product/... instead)
      continue;
    }
    int fd = open(p, O_RDONLY | O_CLOEXEC);
    if (fd < 0) continue;
    char buf[32768]; ssize_t n = read(fd, buf, sizeof(buf) - 1); close(fd);
    if (n <= 0) continue;
    buf[n] = 0;
    char *out = (char *)malloc(n + 64); size_t op = 0;
    char *s = buf, *endp = buf + n;
    while (s < endp) {
      char *nl = memchr(s, '\n', endp - s);
      char *le = nl ? nl + 1 : endp;
      char line[1024]; int ll = (int)(le - s); if (ll > 1020) ll = 1020;
      memcpy(line, s, ll); line[ll] = 0;
      if (!strstr(line, "android.software.device_lock")) {
        memcpy(out + op, s, le - s); op += le - s;
      }
      s = le;
    }
    const char *tmp = (i == 0) ? "/dev/claude-dl-perm-apex.xml" : "/dev/claude-dl-perm-sys.xml";
    int of = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
    if (of >= 0) {
      write(of, out, op); fsync(of); close(of); chmod(tmp, 0644);
      if (mount(tmp, p, NULL, MS_BIND, NULL) == 0) mounted++;
    }
    free(out);
  }
  klog("devicelock feature xml masked mounts", mounted, 0);
}

int main(int argc, char **argv) {
  (void)argc; (void)argv;
  klog("entered main v123 bootstrap helper", 0, 0);
  setup_apexes();
  mask_devicelock_feature();
  write_static_ld_config();
  ensure_ext4_data();
  klog("v123 bootstrap helper done (leaving apexd.status to real apexd)", 0, 0);
  return 0;
}
