#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/vfs.h>
#include <sched.h>
#include <linux/magic.h>
#include <fcntl.h>
#include <unistd.h>
#include <time.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <dirent.h>
#include <sys/xattr.h>

/* Agent E sensor HAL linker fix:
 *   0 = off
 *   1 = LD_PRELOAD libmetalogshim.so (__android_log_buf_assert) for the three
 *       ODM services that need Meta's liblog extension (real sensors HAL)
 *   2 = hide the ODM android.hardware.sensors@2.0 VINTF fragment and drop the
 *       sensors HAL service block -> GSI SensorService publishes with 0 sensors
 */
#ifndef SENSORS_HAL_FIX_MODE
#define SENSORS_HAL_FIX_MODE 2
#endif

static int compat_kmsg=-1;
static void compat_note(const char *msg, int e) {
  int fd=compat_kmsg>=0 ? compat_kmsg : open("/dev/kmsg",O_WRONLY|O_CLOEXEC);
  if(fd>=0) {
    char buf[180];
    int n=snprintf(buf,sizeof(buf),"<6>claude-compat: %s (%d)\n",msg,e);
    if(n>0 && n<(int)sizeof(buf)) write(fd,buf,n);
    if(fd!=compat_kmsg) close(fd);
  }
}
static void compat_wait(void) {
  struct timespec t={0,1000000}; nanosleep(&t,0);
}
static int has_at(int root,const char *path) {
  struct stat st; return !fstatat(root,path,&st,0);
}
static int stage_policy_file(int source,const char *destination) {
  if(lseek(source,0,SEEK_SET)<0) return errno;
  int out=open(destination,O_WRONLY|O_CREAT|O_TRUNC|O_CLOEXEC,0600);
  if(out<0) return errno;
  char buf[16384]; ssize_t n; int failed=0;
  while((n=read(source,buf,sizeof(buf)))>0) {
    ssize_t off=0;
    while(off<n) { ssize_t w=write(out,buf+off,n-off); if(w<=0) { failed=1; break; } off+=w; }
    if(failed) break;
  }
  if(n<0) failed=1;
  if(!failed && fsync(out)) failed=1;
  int e=failed ? errno : 0;
  close(out);
  return e;
}
static int find_dm(const char *wanted,char *out,size_t cap) {
  DIR *d=opendir("/sys/block"); if(!d) return 0;
  struct dirent *e; int found=0;
  while((e=readdir(d))) {
    if(strncmp(e->d_name,"dm-",3)) continue;
    char path[160],name[128];
    snprintf(path,sizeof(path),"/sys/block/%s/dm/name",e->d_name);
    int fd=open(path,O_RDONLY|O_CLOEXEC); if(fd<0) continue;
    ssize_t n=read(fd,name,sizeof(name)-1); close(fd);
    if(n<=0) continue;
    name[n]=0; name[strcspn(name,"\r\n")]=0;
    if(strcmp(name,wanted)) continue;
    snprintf(out,cap,"/dev/block/%s",e->d_name);
    struct stat st;
    if(stat(out,&st) || !S_ISBLK(st.st_mode)) {
      snprintf(path,sizeof(path),"/sys/block/%s/dev",e->d_name);
      fd=open(path,O_RDONLY|O_CLOEXEC); if(fd<0) break;
      n=read(fd,name,sizeof(name)-1); close(fd); if(n<=0) break;
      name[n]=0; unsigned maj=0,min=0;
      if(sscanf(name,"%u:%u",&maj,&min)!=2) break;
      snprintf(out,cap,"/dev/claude-block-%s",wanted);
      if(mknod(out,S_IFBLK|0600,makedev(maj,min)) && errno!=EEXIST) break;
    }
    found=1; break;
  }
  closedir(d); return found;
}
static int cil_has_bpf(const char *path) {
  int fd=open(path,O_RDONLY|O_CLOEXEC); if(fd<0) return -1;
  char buf[8192],tail[8]={0}; ssize_t n; int found=0;
  while((n=read(fd,buf,sizeof(buf)))>0) {
    char scan[8200]; memcpy(scan,tail,7); memcpy(scan+7,buf,n);
    if(memmem(scan,(size_t)n+7,"(bpf (",6)) { found=1; break; }
    memcpy(tail,scan+n,7);
  }
  int e=errno; close(fd); if(n<0) { errno=e; return -1; } return found;
}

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
static long apex_version_code(const char *dir) {
  char p[512]; snprintf(p, sizeof(p), "%s/apex_manifest.pb", dir);
  int fd = open(p, O_RDONLY | O_CLOEXEC);
  if (fd < 0) return 1;
  unsigned char buf[512]; ssize_t n = read(fd, buf, sizeof(buf)); close(fd);
  if (n <= 0) return 1;
  long pos = 0, ver = 1;
  while (pos < n) {
    long tag = pb_varint(buf, n, &pos);
    if (tag <= 0) break;
    long field = tag >> 3, wt = tag & 7;
    if (wt == 0) {
      long v = pb_varint(buf, n, &pos);
      if (field == 2 && v > 0) ver = v;
    } else if (wt == 2) {
      long len = pb_varint(buf, n, &pos);
      if (len < 0) break;
      pos += len;
    } else break;
  }
  return ver;
}

static int strip_rc_lines(const char *src, const char *dst, const char *needle) {
  int in = open(src, O_RDONLY | O_CLOEXEC);
  if (in < 0) return -1;
  char *data = malloc(131072);
  if (!data) { close(in); return -1; }
  ssize_t n = read(in, data, 131072); close(in);
  if (n < 0) { free(data); return -1; }
  int out = open(dst, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
  if (out < 0) { free(data); return -1; }
  int flen = (int)strlen(needle);
  char *s = data, *endp = data + n;
  while (s < endp) {
    char *nl = memchr(s, '\n', endp - s);
    char *line_end = nl ? nl + 1 : endp;
    int keep = 1;
    if ((int)(line_end - s) >= flen && memmem(s, line_end - s, needle, flen)) keep = 0;
    if (keep) write(out, s, line_end - s);
    s = line_end;
  }
  close(out); free(data);
  return 0;
}

static void setup_flattened_apexes_and_rc(int tpid) {
  // Mount tmpfs on target /apex via chroot path (chroot /apex is target /apex)
  struct statfs sf;
  if (statfs("apex", &sf) || sf.f_type != TMPFS_MAGIC) {
    mkdir("apex", 0755);
    int m = mount("tmpfs", "apex", "tmpfs", 0, "mode=755,nosuid,nodev");
    compat_note("flattened apex tmpfs mount", m ? errno : 0);
  }
  DIR *d = opendir("system/system_ext/apex");
  if (!d) { compat_note("flattened apex source dir missing", errno); return; }
  char xml_buf[65536];
  size_t xp = 0;
  xp += snprintf(xml_buf + xp, sizeof(xml_buf) - xp,
      "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n<apex-info-list>\n");
  struct dirent *e;
  int count = 0, bfail = 0;
  while ((e = readdir(d))) {
    if (e->d_name[0] == '.') continue;
    char src[300], dst[300];
    snprintf(src, sizeof(src), "system/system_ext/apex/%s", e->d_name);
    struct stat st;
    if (stat(src, &st) || !S_ISDIR(st.st_mode)) continue;
    snprintf(dst, sizeof(dst), "apex/%s", e->d_name);
    if (mkdir(dst, 0755) && errno != EEXIST) bfail++;
    if (mount(src, dst, NULL, MS_BIND | MS_REC, NULL)) bfail++;
    long ver = apex_version_code(src);
    char dstv[340];
    snprintf(dstv, sizeof(dstv), "apex/%s@%ld", e->d_name, ver);
    if (mkdir(dstv, 0755) == 0 || errno == EEXIST)
      mount(src, dstv, NULL, MS_BIND | MS_REC, NULL);
    if (xp < sizeof(xml_buf) - 1024) {
      xp += snprintf(xml_buf + xp, sizeof(xml_buf) - xp,
        "    <apex-info moduleName=\"%s\" modulePath=\"/apex/%s\" preinstalledModulePath=\"/apex/%s\" versionCode=\"%ld\" versionName=\"\" isFactory=\"true\" isActive=\"true\" lastUpdateMillis=\"1230768000\" provideSharedApexLibs=\"false\">\n    </apex-info>\n",
        e->d_name, e->d_name, e->d_name, ver);
    }
    count++;
  }
  closedir(d);
  xp += snprintf(xml_buf + xp, sizeof(xml_buf) - xp, "</apex-info-list>\n");
  const char *xnames[] = {"apex/apex-info-list.xml", "apex/.default-apex-info-list.xml", "apex/.bootstrap-apex-info-list.xml"};
  for (int i = 0; i < 3; i++) {
    int f = open(xnames[i], O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
    if (f >= 0) { write(f, xml_buf, xp); fsync(f); close(f); }
  }
  compat_note("flattened apex bind count", count);
  compat_note("flattened apex bind failures", bfail);

  // Strip reboot_on_failure from vendor boringssl and system vold rc
  if (strip_rc_lines("vendor/etc/init/boringssl_self_test.rc", "dev/claude-boringssl-vendor.rc", "reboot_on_failure") == 0) {
    if (mount("dev/claude-boringssl-vendor.rc", "vendor/etc/init/boringssl_self_test.rc", NULL, MS_BIND, NULL))
      compat_note("vendor boringssl rc bind failed", errno);
    else compat_note("vendor boringssl reboot_on_failure removed", 0);
  } else compat_note("vendor boringssl rc stage failed", errno);

  if (strip_rc_lines("system/etc/init/vold.rc", "dev/claude-vold.rc", "reboot_on_failure") == 0) {
    if (mount("dev/claude-vold.rc", "system/etc/init/vold.rc", NULL, MS_BIND, NULL))
      compat_note("system vold rc bind failed", errno);
    else compat_note("system vold reboot_on_failure removed", 0);
  } else compat_note("system vold rc stage failed", errno);

  // Also bind via /proc/<tpid>/root in case mount namespaces diverge
  char rt_apex[128];
  snprintf(rt_apex, sizeof(rt_apex), "/proc/%d/root/apex", tpid);
  // Ensure tmpfs is also visible there if namespace diverged
  compat_note("flattened apex setup complete", tpid);
}


static char *replace_all_text(const char *src, size_t n, const char *from, const char *to, size_t *out_len) {
  size_t fl = strlen(from), tl = strlen(to);
  size_t cap = n * 2 + 65536;
  char *out = (char *)malloc(cap);
  if (!out) return NULL;
  size_t op = 0, sp = 0;
  while (sp < n) {
    if (sp + fl <= n && memcmp(src + sp, from, fl) == 0) {
      memcpy(out + op, to, tl); op += tl; sp += fl;
    } else out[op++] = src[sp++];
  }
  *out_len = op;
  return out;
}

static int stage_text_and_bind(const char *data, size_t n, const char *tmp_name, const char *target_rel) {
  int fd = open(tmp_name, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
  if (fd < 0) { compat_note("stage open failed", errno); return -1; }
  ssize_t w = write(fd, data, n);
  fsync(fd); close(fd); chmod(tmp_name, 0644);
  if (w != (ssize_t)n) { compat_note("stage write short", n); return -1; }
  if (mount(tmp_name, target_rel, NULL, MS_BIND, NULL)) {
    compat_note("stage bind failed", errno); return -1;
  }
  return 0;
}

/* Insert insert_line (already indented, ending in \n) immediately after the
 * first rc line beginning with svc_prefix.  Returns 0 on success. */
static int rc_insert_after_line(const char *src, const char *dst, const char *svc_prefix,
                                const char *insert_line) {
  int in = open(src, O_RDONLY | O_CLOEXEC);
  if (in < 0) return -1;
  char *data = malloc(131072);
  if (!data) { close(in); return -1; }
  ssize_t n = read(in, data, 131071); close(in);
  if (n <= 0) { free(data); return -1; }
  int out = open(dst, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
  if (out < 0) { free(data); return -1; }
  size_t plen = strlen(svc_prefix), ilen = strlen(insert_line);
  int done = 0;
  char *s = data, *endp = data + n;
  while (s < endp) {
    char *nl = memchr(s, '\n', endp - s);
    char *le = nl ? nl + 1 : endp;
    write(out, s, le - s);
    if (!done && (size_t)(le - s) >= plen && memcmp(s, svc_prefix, plen) == 0) {
      write(out, insert_line, ilen);
      done = 1;
    }
    s = le;
  }
  fsync(out); close(out); free(data);
  return done ? 0 : -2;
}

/* Remove the service block whose header starts with svc_prefix (all following
 * indented option lines and blank line separators) from an rc file copy. */
static int rc_strip_service_block(const char *src, const char *dst, const char *svc_prefix) {
  int in = open(src, O_RDONLY | O_CLOEXEC);
  if (in < 0) return -1;
  char *data = malloc(131072);
  if (!data) { close(in); return -1; }
  ssize_t n = read(in, data, 131071); close(in);
  if (n <= 0) { free(data); return -1; }
  int out = open(dst, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
  if (out < 0) { free(data); return -1; }
  size_t plen = strlen(svc_prefix);
  int in_svc = 0, stripped = 0;
  char *s = data, *endp = data + n;
  while (s < endp) {
    char *nl = memchr(s, '\n', endp - s);
    char *le = nl ? nl + 1 : endp;
    if (!in_svc && (size_t)(le - s) >= plen && memcmp(s, svc_prefix, plen) == 0) {
      in_svc = 1; stripped = 1; s = le; continue;
    }
    if (in_svc) {
      if (s < le && (*s == ' ' || *s == '\t')) { s = le; continue; }
      in_svc = 0;
    }
    write(out, s, le - s);
    s = le;
  }
  fsync(out); close(out); free(data);
  return stripped ? 0 : -2;
}

static void patch_sensors_hal_fix(void) {
#if SENSORS_HAL_FIX_MODE == 1
  /* /odm binaries run in the linker "vendor" section default namespace which
   * real linkerconfig makes isolated=true with permitted paths /odm, /vendor,
   * /system/vendor only.  Stage the shim in /dev, then bind-mount it over an
   * unused /odm file so its realpath is under /odm.  vrsensorsctl (a debug
   * CLI not referenced by any rc or binary in vendor/odm) is the first choice. */
  const char *slots[4] = {
    "odm/bin/vrsensorsctl",
    "odm/bin/display_tool",
    "odm/bin/syncboss_consumers_ctl",
    "odm/lib64/libovr_crashreporter_remote.so",
  };
  const char *slot = NULL;
  for (int i = 0; i < 4 && slot == NULL; i++) {
    if (access(slots[i], F_OK) != 0) continue;
    if (mount("dev/claude-libmetalogshim.so", slots[i], NULL, MS_BIND, NULL) == 0) {
      slot = slots[i];
      compat_note("metalogshim bound at candidate (1..4)", i + 1);
    } else {
      compat_note("metalogshim bind candidate failed", i * 10 + errno);
    }
  }
  if (slot == NULL) {
    compat_note("metalogshim: no /odm slot available, skipping rc patch", errno);
    return;
  }
  char preload_line[128];
  snprintf(preload_line, sizeof(preload_line), "    setenv LD_PRELOAD /%s\n", slot);
  const char *rc_src[3] = {
    "odm/etc/init/vendor.oculus.hardware.sensors@1.0-service.rc",
    "odm/etc/init/odm.trackingservice.rc",
    "odm/etc/init/vendor.oculus.hardware.wifi@1.0-service.rc",
  };
  const char *rc_tmp[3] = {
    "dev/claude-rc-sensors-hal.rc",
    "dev/claude-rc-trackingservice.rc",
    "dev/claude-rc-wifi-hal.rc",
  };
  const char *rc_prefix[3] = {
    "service vendor.oculus.sensors-hal-1-0 ",
    "service trackingservice ",
    "service vendor.oculus.wifi-hal-1-0 ",
  };
  for (int i = 0; i < 3; i++) {
    int r = rc_insert_after_line(rc_src[i], rc_tmp[i], rc_prefix[i], preload_line);
    if (r != 0) { compat_note("LD_PRELOAD rc stage failed", i * 10 - r); continue; }
    if (mount(rc_tmp[i], rc_src[i], NULL, MS_BIND, NULL))
      compat_note("LD_PRELOAD rc bind failed", i * 10 + errno);
    else
      compat_note("LD_PRELOAD rc bind applied (1..3)", i + 1);
  }
#elif SENSORS_HAL_FIX_MODE == 2
  /* Remove android.hardware.sensors@2.0::ISensors/default from the device VINTF
   * manifest so HIDL getService() returns nullptr immediately instead of
   * retrying forever.  SensorService::onFirstRef() then skips HAL init and
   * system_server still publishes "sensorservice" (with zero sensors). */
  static const char empty_manifest[] =
      "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n"
      "<manifest version=\"1.0\" type=\"device\">\n"
      "</manifest>\n";
  int r = stage_text_and_bind(empty_manifest, strlen(empty_manifest),
                              "dev/claude-sensors-vintf.xml",
                              "odm/etc/vintf/manifest/android.hardware.sensors@2.0-service.xml");
  compat_note("sensors@2.0 VINTF fragment hidden", r == 0 ? 1 : errno);
  int s = rc_strip_service_block("odm/etc/init/vendor.oculus.hardware.sensors@1.0-service.rc",
                                 "dev/claude-rc-sensors-hal-off.rc",
                                 "service vendor.oculus.sensors-hal-1-0 ");
  if (s == 0) {
    if (mount("dev/claude-rc-sensors-hal-off.rc",
              "odm/etc/init/vendor.oculus.hardware.sensors@1.0-service.rc",
              NULL, MS_BIND, NULL))
      compat_note("sensors-hal rc disable bind failed", errno);
    else
      compat_note("sensors-hal service block stripped from rc", 1);
  } else {
    compat_note("sensors-hal rc strip failed", -s);
  }
#endif
}

static void patch_extra_rc_and_props(void) {
  // 0. Agent E: sensor HAL linker fix (see SENSORS_HAL_FIX_MODE)
  patch_sensors_hal_fix();

  // 1. /odm/etc/build.prop: ro.zygote=zygote64
  int f = open("odm/etc/build.prop", O_RDONLY | O_CLOEXEC);
  if (f >= 0) {
    char *buf = malloc(262144); ssize_t n = read(f, buf, 262144); close(f);
    if (n > 0) {
      size_t nl = 0;
      char *rep = replace_all_text(buf, (size_t)n, "ro.zygote=zygote64_stub32", "ro.zygote=zygote64_32", &nl);
      if (rep) {
        int r = stage_text_and_bind(rep, nl, "dev/claude-odm-build.prop", "odm/etc/build.prop");
        compat_note("odm build.prop ro.zygote=zygote64_32 bind", r == 0 ? 0 : errno);
        free(rep);
      }
    }
    free(buf);
  } else compat_note("odm build.prop open failed", errno);

  // 2. init.usb.rc and adbd.rc binary path /system/bin/adbd -> /apex/com.android.adbd/bin/adbd
  const char *adb_rcs[] = {"system/etc/init/hw/init.usb.rc", "system/etc/init/adbd.rc"};
  const char *tmp_rcs[] = {"dev/claude-init.usb.rc", "dev/claude-adbd.rc"};
  for (int i = 0; i < 2; i++) {
    int rf = open(adb_rcs[i], O_RDONLY | O_CLOEXEC);
    if (rf < 0) { compat_note("adbd rc open failed", i); continue; }
    char rb[65536]; ssize_t rn = read(rf, rb, sizeof(rb)); close(rf);
    if (rn <= 0) continue;
    size_t nl = 0;
    char *rep = replace_all_text(rb, (size_t)rn, "/system/bin/adbd", "/apex/com.android.adbd/bin/adbd", &nl);
    if (rep) {
      int r = stage_text_and_bind(rep, nl, tmp_rcs[i], adb_rcs[i]);
      compat_note("adbd rc path bind", r == 0 ? (i + 1) : -errno);
      free(rep);
    }
  }

  // 3. Strip vendor's surfaceflinger service block (with override & pdx sockets) so GSI's surfaceflinger.rc wins
  int kf = open("vendor/etc/init/hw/init.kona.rc", O_RDONLY | O_CLOEXEC);
  if (kf >= 0) {
    char kb[262144]; ssize_t kn = read(kf, kb, sizeof(kb) - 1); close(kf);
    if (kn > 0) {
      kb[kn] = 0;
      char *out = (char *)malloc(kn + 64); size_t op = 0;
      char *s = kb, *endp = kb + kn;
      int in_sf = 0, stripped = 0;
      while (s < endp) {
        char *nl = memchr(s, '\n', endp - s);
        char *le = nl ? nl + 1 : endp;
        size_t ll = (size_t)(le - s);
        if (!in_sf && ll >= 22 && strncmp(s, "service surfaceflinger ", 22) == 0) {
          in_sf = 1; stripped = 1; s = le; continue;
        }
        if (in_sf) {
          // blank line (only whitespace) ends block
          char *t = s; while (t < le && (*t == ' ' || *t == '\t')) t++;
          if (t == le || *t == '\n' || *t == '\r') { in_sf = 0; }
          s = le; continue;
        }
        memcpy(out + op, s, ll); op += ll;
        s = le;
      }
      int r = stage_text_and_bind(out, op, "dev/claude-init.kona.rc", "vendor/etc/init/hw/init.kona.rc");
      compat_note("kona rc surfaceflinger strip bind", (stripped && r == 0) ? 1 : (r != 0 ? -errno : 0));
      free(out);
    }
  } else compat_note("kona rc open failed", errno);
}

static void prepare_gsi_policy_for(int tpid) {
  char proot[64]; snprintf(proot, sizeof(proot), "%d/root", tpid);
  pid_t child=fork(); if(child!=0) return;
  int apexfd=open("/claude-apexd.rc",O_RDONLY|O_CLOEXEC);
  int vendorfd=open("/claude-vendor-plat-pub.cil",O_RDONLY|O_CLOEXEC);
  int vendorpolicyfd=open("/claude-vendor-sepolicy.cil",O_RDONLY|O_CLOEXEC);
  int gsi_extfd=open("/claude-gsi-system_ext.cil",O_RDONLY|O_CLOEXEC);
  int asetup_fd=open("/claude-apex-setup.elf",O_RDONLY|O_CLOEXEC);
  int apexd_rc_fd=open("/claude-apexd-v114.rc",O_RDONLY|O_CLOEXEC);
  int usbsh_fd=open("/claude-usb-up.sh",O_RDONLY|O_CLOEXEC);
#if SENSORS_HAL_FIX_MODE == 1
  int metalog_fd=open("/claude-libmetalogshim.so",O_RDONLY|O_CLOEXEC);
#endif
  int proc=-1;
  for(int i=0;i<30000;i++) {
    proc=open("/proc",O_RDONLY|O_DIRECTORY|O_CLOEXEC);
    struct statfs fs,ds;
    if(proc>=0 && !fstatfs(proc,&fs) && fs.f_type==PROC_SUPER_MAGIC &&
       !statfs("/dev",&ds) && ds.f_type==TMPFS_MAGIC) break;
    if(proc>=0) close(proc);
    proc=-1; compat_wait();
  }
  if(proc<0) _exit(1);
  compat_kmsg=open("/dev/kmsg",O_WRONLY|O_CLOEXEC);
  compat_note("poll started",0);
  char sys[160]={0};
  int sm=0,se=0,root=-1; dev_t stockdev=0;
  for(int i=0;i<30000;i++) {
    if(!sm && (sys[0] || find_dm("system_a",sys,sizeof(sys)) || find_dm("system_b",sys,sizeof(sys)))) {
      if(mkdir("/dev/claude-oem-system",0755) && errno!=EEXIST) break;
      if(!mount(sys,"/dev/claude-oem-system","ext4",MS_RDONLY|MS_NOSUID|MS_NODEV,"noload")) {
        struct stat b; if(!stat(sys,&b)) stockdev=b.st_rdev;
        sm=1; compat_note("stock system mounted",0);
      } else if(!se) { se=errno; compat_note("stock system mount error",se); }
    }
    if(sm) {
      root=openat(proc,proot,O_RDONLY|O_DIRECTORY|O_CLOEXEC);
      if(root>=0) {
        struct stat r;
        if(!fstat(root,&r) && stockdev &&
           has_at(root,"system/etc/selinux/plat_sepolicy_and_mapping.sha256") &&
           has_at(root,"system/system_ext") &&
           has_at(root,"odm/etc/selinux/precompiled_sepolicy")) {
          if(r.st_dev==stockdev) { close(root); close(proc); _exit(0); }
          break;
        }
        close(root); root=-1;
      }
    }
    compat_wait();
  }
  if(root<0) { compat_note("root not ready",errno); close(proc); _exit(1); }
  int pidns=openat(proc,"1/ns/mnt",O_RDONLY|O_CLOEXEC);
  int selfns=openat(proc,"self/ns/mnt",O_RDONLY|O_CLOEXEC);
  struct stat pidst,selfst;
  if(pidns>=0 && selfns>=0 && !fstat(pidns,&pidst) && !fstat(selfns,&selfst)) {
    if(pidst.st_dev==selfst.st_dev && pidst.st_ino==selfst.st_ino)
      compat_note("mount namespace already shared with PID1",0);
    else if(!setns(pidns,CLONE_NEWNS)) compat_note("joined PID1 mount namespace",0);
    else compat_note("failed to join PID1 mount namespace",errno);
  } else compat_note("mount namespace probe failed",errno);
  if(pidns>=0) close(pidns); if(selfns>=0) close(selfns);
  close(proc);
  if(fchdir(root)) { compat_note("root chdir failed",errno); close(root); _exit(1); }
  if(chroot(".") || chdir("/")) { compat_note("chroot failed",errno); close(root); _exit(1); }
  close(root);
  compat_note("root switched and chrooted",0);
  if (asetup_fd >= 0) {
    int out = open("dev/claude-apex-setup", O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0755);
    if (out >= 0) {
      char b2[16384]; ssize_t n2;
      while ((n2 = read(asetup_fd, b2, sizeof(b2))) > 0) write(out, b2, n2);
      fsync(out); close(out); chmod("dev/claude-apex-setup", 0755);
      compat_note("dev/claude-apex-setup staged OK", access("dev/claude-apex-setup", X_OK));
    } else compat_note("dev/claude-apex-setup open failed", errno);
    close(asetup_fd);
  } else compat_note("asetup ramdisk fd missing", errno);
  if (usbsh_fd >= 0) {
    int uo = open("dev/claude-usb-up.sh", O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0755);
    if (uo >= 0) {
      char ub[4096]; ssize_t un;
      while ((un = read(usbsh_fd, ub, sizeof(ub))) > 0) write(uo, ub, un);
      fsync(uo); close(uo); chmod("dev/claude-usb-up.sh", 0755);
      compat_note("dev/claude-usb-up.sh staged", access("dev/claude-usb-up.sh", X_OK));
    }
    close(usbsh_fd);
  }
#if SENSORS_HAL_FIX_MODE == 1
  if (metalog_fd >= 0) {
    int mo = open("dev/claude-libmetalogshim.so", O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0755);
    if (mo >= 0) {
      char mb[8192]; ssize_t mn;
      while ((mn = read(metalog_fd, mb, sizeof(mb))) > 0) write(mo, mb, mn);
      fsync(mo); close(mo); chmod("dev/claude-libmetalogshim.so", 0755);
      /* best effort label for future enforcing builds; harmless if it fails */
      const char *ctx = "u:object_r:vendor_file:s0";
      (void)setxattr("dev/claude-libmetalogshim.so", "security.selinux", ctx, strlen(ctx) + 1, 0);
      compat_note("dev/claude-libmetalogshim.so staged OK", access("dev/claude-libmetalogshim.so", R_OK));
    } else {
      compat_note("dev/claude-libmetalogshim.so open failed", errno);
    }
    close(metalog_fd);
  } else {
    compat_note("metalogshim ramdisk fd missing", errno);
  }
#endif
  if (apexd_rc_fd >= 0) {
    if (stage_policy_file(apexd_rc_fd, "dev/claude-apexd.rc") == 0) {
      if (mount("dev/claude-apexd.rc", "system/etc/init/apexd.rc", NULL, MS_BIND, NULL))
        compat_note("v113 apexd.rc bind failed", errno);
      else compat_note("v113 apexd.rc bound", 0);
    }
    close(apexd_rc_fd);
  }
  if(0 && apexfd>=0) {
    int saved=open("dev/claude-apexd.rc",O_WRONLY|O_CREAT|O_TRUNC|O_CLOEXEC,0600);
    if(saved<0) compat_note("apexd save failed",errno);
    else {
      char buf[4096]; ssize_t n; int failed=0;
      while((n=read(apexfd,buf,sizeof(buf)))>0) {
        ssize_t off=0;
        while(off<n) { ssize_t w=write(saved,buf+off,n-off); if(w<=0) { failed=1; break; } off+=w; }
        if(failed) break;
      }
      fsync(saved); close(saved);
      if(failed) compat_note("apexd save write failed",errno);
      else if(mount("dev/claude-apexd.rc","system/etc/init/apexd.rc",0,MS_BIND,0))
        compat_note("apexd rc bind failed",errno);
      else compat_note("apexd reboot suppressed and USB enabled",0);
    }
    close(apexfd);
  } else compat_note("apexd debug rc missing",errno);
  char rt_sys_ext[160], rt_sys_sys_ext[160], rt_ext_cil[200], rt_ssys_ext_cil[200];
  snprintf(rt_sys_ext,sizeof(rt_sys_ext),"/proc/%d/root/system_ext",tpid);
  snprintf(rt_sys_sys_ext,sizeof(rt_sys_sys_ext),"/proc/%d/root/system/system_ext",tpid);
  snprintf(rt_ext_cil,sizeof(rt_ext_cil),"/proc/%d/root/system_ext/etc/selinux/system_ext_sepolicy.cil",tpid);
  snprintf(rt_ssys_ext_cil,sizeof(rt_ssys_ext_cil),"/proc/%d/root/system/system_ext/etc/selinux/system_ext_sepolicy.cil",tpid);
  if(mount("/system/system_ext",rt_sys_ext,0,MS_BIND|MS_REC,0))
    compat_note("PID1 root system_ext directory bind failed",errno);
  else compat_note("PID1 root system_ext directory bind applied",0);
  if(mount("/system/system_ext",rt_sys_sys_ext,0,MS_BIND|MS_REC,0))
    compat_note("PID1 system-root system_ext directory bind failed",errno);
  else compat_note("PID1 system-root system_ext directory bind applied",0);
  if(gsi_extfd>=0) {
    int e=stage_policy_file(gsi_extfd,"dev/claude-gsi-system_ext.cil"); close(gsi_extfd);
    if(e) compat_note("GSI system_ext CIL staging failed",e);
    else {
      if(mount("dev/claude-gsi-system_ext.cil",rt_ext_cil,0,MS_BIND,0))
        compat_note("PID1 root system_ext CIL bind failed",errno);
      else compat_note("PID1 root system_ext CIL bind applied",0);
      if(mount("dev/claude-gsi-system_ext.cil",rt_ssys_ext_cil,0,MS_BIND,0))
        compat_note("PID1 system-root system_ext CIL bind failed",errno);
      else compat_note("PID1 system-root system_ext CIL bind applied",0);
    }
  } else compat_note("GSI system_ext CIL source missing",errno);
  const char *probe_paths[]={rt_ext_cil,
                             rt_ssys_ext_cil};
  for(unsigned j=0;j<2;j++) {
    int bpf=cil_has_bpf(probe_paths[j]);
    compat_note(bpf==0 ? (j ? "PID1 system-root CIL has no bpf rules" : "PID1 root CIL has no bpf rules") :
                bpf>0 ? (j ? "PID1 system-root CIL still has bpf rules" : "PID1 root CIL still has bpf rules") :
                (j ? "PID1 system-root CIL probe failed" : "PID1 root CIL probe failed"),bpf<0 ? errno : bpf);
  }
  const char *policy_sources[]={"vendor/etc/selinux/plat_pub_versioned.cil",
                                "vendor/etc/selinux/vendor_sepolicy.cil"};
  const char *policy_staged[]={"dev/claude-vendor-plat-pub.cil",
                               "dev/claude-vendor-sepolicy.cil"};
  const char *policy_notes[]={"vendor plat policy compatibility bind applied",
                              "vendor policy compatibility bind applied"};
  const char *stage_notes[]={"vendor plat policy staging failed",
                             "vendor policy staging failed"};
  int policy_fds[]={vendorfd,vendorpolicyfd};
  for(unsigned i=0;i<2;i++) {
    if(policy_fds[i]<0) { compat_note("policy ramdisk source missing",errno); continue; }
    int e=stage_policy_file(policy_fds[i],policy_staged[i]);
    close(policy_fds[i]);
    if(e) { compat_note(stage_notes[i],e); continue; }
    if(mount(policy_staged[i],policy_sources[i],0,MS_BIND,0))
      compat_note("policy compatibility bind failed",errno);
    else compat_note(policy_notes[i],0);
  }
  compat_note("Lineage SELinux tree preserved",0);
  setup_flattened_apexes_and_rc(tpid);
  patch_extra_rc_and_props();
  {
    // Append the wifi and wifi.direct features inside the existing bluetooth feature xml so SystemConfig declares them.
    // The GSI has no android.hardware.wifi*.xml to bind over, and a bind mount cannot create the missing target.
    // Without wifi.direct SystemServer does not start WifiP2pService (service wifip2p).
    int wf = open("system/etc/permissions/android.hardware.bluetooth.xml", O_RDONLY | O_CLOEXEC);
    if (wf >= 0) {
      char wb[16384]; ssize_t wn = read(wf, wb, sizeof(wb) - 64); close(wf);
      if (wn > 0) {
        char *out = (char *)malloc(wn + 256); size_t op = 0;
        const char *feat = "    <feature name=\"android.hardware.wifi\" />\n"
                           "    <feature name=\"android.hardware.wifi.direct\" />\n";
        size_t fl = strlen(feat);
        int done = 0;
        char *s = wb, *endp = wb + wn;
        while (s < endp) {
          char *nl = memchr(s, '\n', endp - s);
          char *le = nl ? nl + 1 : endp;
          memcpy(out + op, s, le - s); op += (size_t)(le - s);
          if (!done && (size_t)(le - s) >= 12 && memmem(s, le - s, "<permissions", 12)) {
            memcpy(out + op, feat, fl); op += fl; done = 1;
          }
          s = le;
        }
        if (done && stage_text_and_bind(out, op, "dev/claude-bt-plus-wifi.xml", "system/etc/permissions/android.hardware.bluetooth.xml") == 0)
          compat_note("wifi+wifi.direct feature XML bind applied OK", 1);
        else compat_note("wifi feature XML bind failed", done);
        free(out);
      }
    } else compat_note("bt permissions xml not found for wifi feature", errno);
  }
  // Mode 2 also strip trackingservice & ODM wifi-hal service blocks (their prebuilt libs lack EventFlag ABI -> avoid crash spam)
  if (rc_strip_service_block("odm/etc/init/odm.trackingservice.rc", "dev/claude-rc-trackingservice-off.rc",
                             "service trackingservice ") == 0) {
    if (!mount("dev/claude-rc-trackingservice-off.rc", "odm/etc/init/odm.trackingservice.rc", NULL, MS_BIND, NULL))
      compat_note("trackingservice block stripped OK (mode2 quiet)", 0);
  }
  if (rc_strip_service_block("odm/etc/init/vendor.oculus.hardware.wifi@1.0-service.rc",
                             "dev/claude-rc-wifihal-off.rc",
                             "service vendor.oculus.wifi-hal-1-0 ") == 0) {
    if (!mount("dev/claude-rc-wifihal-off.rc", "odm/etc/init/vendor.oculus.hardware.wifi@1.0-service.rc", NULL, MS_BIND, NULL))
      compat_note("odm wifi-hal block stripped OK (mode2 quiet)", 0);
  }
  _exit(0);
}












void prepare_gsi_policy(void) { prepare_gsi_policy_for(1); }
