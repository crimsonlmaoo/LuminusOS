/*
 * metalogshim.c - LD_PRELOAD shim that supplies the Meta (Oculus) liblog
 * extension symbol __android_log_buf_assert to stock /odm binaries on a
 * LineageOS 21 (Android 14) GSI.
 *
 * Reverse-engineered prototype (from ODM callers in
 *   /odm/bin/hw/vendor.oculus.hardware.sensors@1.0-service (via libs),
 *   /odm/bin/trackingservice,
 *   /odm/lib64/libvrsensors-utils.so, libdevicesensors.so,
 *   libvrsensors-hidlwrapper.so):
 *
 *   void __android_log_buf_assert(int bufID, const char *cond,
 *                                 const char *tag, const char *fmt, ...)
 *       __attribute__((noreturn, format(printf, 4, 5)));
 *
 *   e.g. libvrsensors-utils.so::StreamingThreadController::stop():
 *       w0 = 0x10, x1 = "oldRunningCount == 0", x2 = "VrSensors-Utils",
 *       x3 = "Mismatch between start() and stop() calls for thread %s",
 *       x4 = thread-name c_str()
 *
 * Meta uses bufID 16 (0x10) for its own log buffer, which does not exist in
 * AOSP logd.  Anything outside AOSP's log_id_t range is logged to LOG_ID_MAIN.
 *
 * The symbol MUST carry ELF version "LIBLOG" because callers reference
 * __android_log_buf_assert@LIBLOG (see metalogshim.map).
 */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <android/log.h>

#ifndef LOG_ID_MAX
#define LOG_ID_MAX 8
#endif

static int map_buf_id(int bufID) {
    /* AOSP logd accepts 0..7 (main, radio, events, system, crash, stats,
     * security, kernel).  Meta's buffer 16 (0x10) and any other unknown
     * value are folded into LOG_ID_MAIN so the message is still visible. */
    if (bufID >= 0 && bufID < LOG_ID_MAX) return bufID;
    return LOG_ID_MAIN;
}

__attribute__((visibility("default"), noreturn, format(printf, 4, 5)))
void __android_log_buf_assert(int bufID, const char *cond, const char *tag,
                              const char *fmt, ...) {
    char msg[1024];
    if (fmt != NULL) {
        va_list ap;
        va_start(ap, fmt);
        vsnprintf(msg, sizeof(msg), fmt, ap);
        va_end(ap);
    } else if (cond != NULL) {
        snprintf(msg, sizeof(msg), "Assertion failed: %s", cond);
    } else {
        snprintf(msg, sizeof(msg), "Unspecified assertion failed");
    }

    /* Mirror AOSP __android_log_assert(): stderr + FATAL log line. */
    const char *t = (tag != NULL) ? tag : "";
    char line[1200];
    int n = snprintf(line, sizeof(line), "F liblog: %s: %s\n", t, msg);
    if (n > 0) {
        ssize_t off = 0;
        int len = n < (int)sizeof(line) ? n : (int)sizeof(line);
        while (off < len) {
            ssize_t w = write(STDERR_FILENO, line + off, (size_t)(len - off));
            if (w <= 0) break;
            off += w;
        }
    }

    /* __android_log_buf_print is exported by the GSI's liblog.so (LIBLOG). */
    __android_log_buf_print(map_buf_id(bufID), ANDROID_LOG_FATAL, t, "%s", msg);
    abort();
}
