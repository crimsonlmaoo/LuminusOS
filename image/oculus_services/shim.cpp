// Compatibility shim for v71 Oculus native services running on the Android 14 HZOS GSI.
// - PermissionController::getPackageForPid: exported by Android 12 libbinder, removed in 14.
//   Implemented by reading /proc/<pid>/cmdline (app processes are named after their package)
//   and writing the result into the caller's android::String16 via GSI libutils::setTo.
// - setVolumetricTokenForSession: exported by Android 12 libaudioclient, not in GSI; no-op.
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

extern "C" void hzos_string16_setTo(void* self, const unsigned short* s)
    asm("_ZN7android8String165setToEPKDs");

extern "C" void hzos_get_package_for_pid(int pid, void* out)
    asm("_ZN7android20PermissionController16getPackageForPidEiRNS_8String16E");
extern "C" void hzos_get_package_for_pid(int pid, void* out) {
    char path[64];
    snprintf(path, sizeof(path), "/proc/%d/cmdline", pid);
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return;
    char buf[256];
    ssize_t n = read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (n <= 0) return;
    buf[n] = 0;
    // first token, trimmed of trailing newline/space
    char* end = buf;
    while (*end && *end != '\0' && *end != '\n' && *end != ' ') end++;
    *end = 0;
    if (!buf[0]) return;
    unsigned short u16[256];
    size_t i = 0;
    for (; buf[i] && i < 255; i++) u16[i] = (unsigned char)buf[i];
    u16[i] = 0;
    hzos_string16_setTo(out, u16);
}

extern "C" int hzos_set_volumetric_token(int session, const void* binder)
    asm("_ZN7android28setVolumetricTokenForSessionE15audio_session_tRKNS_2spINS_7IBinderEEE");
extern "C" int hzos_set_volumetric_token(int session, const void* binder) {
    (void)session;
    (void)binder;
    return 0;
}
