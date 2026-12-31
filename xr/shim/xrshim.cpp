// Symbols the v2.10 Oculus runtime libraries import that the Android 14 GSI does not export.
// Each v2.10 library that needs one gets a DT_NEEDED on this library (see elfpatch.py), because
// LD_PRELOAD does not reach processes forked from zygote.
#include <android/log.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define EXPORT extern "C" __attribute__((visibility("default")))
#define STUB_LOG(what)                                                                        \
    do {                                                                                      \
        static bool logged;                                                                   \
        if (!logged) __android_log_print(ANDROID_LOG_WARN, "HzosXrShim", "%s stubbed", what); \
        logged = true;                                                                        \
    } while (0)

// Returned through x8, like android::sp<T>.
struct NullSp {
    void* ptr = nullptr;
    NullSp() {}
    NullSp(const NullSp&) {}
    ~NullSp() {}
};

extern "C" void string16_set_to(void* self, const char16_t* text) asm("_ZN7android8String165setToEPKDs");

// Maps a process to the package that owns it, the way stock ActivityManager would.
// /proc/<pid>/cmdline is only the *process name*; named processes such as the v2.10
// runtime service (process "com.oculus.vrruntimeservice", package "com.oculus.systemdriver")
// do not equal their package, and the preferences daemon then denied READ_SETTINGS
// ("10185,: has no read permission" / "register listener denied") even though the package
// held it. Fall back to the uid from /proc/<pid>/status and the uid->package map in
// /data/system/packages.list (readable because the daemons run as root).
static bool package_for_uid(int uid, const char* process_name, char* out, size_t out_size) {
    FILE* file = fopen("/data/system/packages.list", "re");
    if (!file) return false;
    char line[768];
    char first[256] = "";
    bool found = false;
    while (fgets(line, sizeof(line), file)) {
        char pkg[256];
        int owner = -1;
        if (sscanf(line, "%255s %d", pkg, &owner) != 2 || owner != uid) continue;
        if (process_name[0] && strcmp(pkg, process_name) == 0) {
            snprintf(out, out_size, "%s", pkg);
            found = true;
            break;
        }
        if (!first[0]) snprintf(first, sizeof(first), "%s", pkg);
    }
    fclose(file);
    if (!found && first[0]) {
        snprintf(out, out_size, "%s", first);
        found = true;
    }
    return found;
}

static int uid_of_pid(int pid) {
    char path[48], line[256];
    snprintf(path, sizeof(path), "/proc/%d/status", pid);
    FILE* file = fopen(path, "re");
    if (!file) return -1;
    int uid = -1;
    while (fgets(line, sizeof(line), file)) {
        if (strncmp(line, "Uid:", 4) == 0) {
            int real_uid = -1;
            if (sscanf(line + 4, "%d", &real_uid) == 1) uid = real_uid;
            break;
        }
    }
    fclose(file);
    return uid;
}

// libbinder: PermissionController::getPackageForPid(int, String16&), removed in Android 14.
EXPORT void get_package_for_pid(int pid, void* out)
    asm("_ZN7android20PermissionController16getPackageForPidEiRNS_8String16E");
void get_package_for_pid(int pid, void* out) {
    char path[48], name[256] = "";
    snprintf(path, sizeof(path), "/proc/%d/cmdline", pid);
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd >= 0) {
        ssize_t size = read(fd, name, sizeof(name) - 1);
        close(fd);
        if (size > 0) name[size] = 0;
    }
    // Process name without the ":service" suffix.
    for (char* p = name; *p; p++) {
        if (*p == ':' || *p == ' ') {
            *p = 0;
            break;
        }
    }
    char package[256] = "";
    int uid = uid_of_pid(pid);
    if (uid >= 0) package_for_uid(uid, name, package, sizeof(package));
    const char* result = package[0] ? package : name;
    char16_t wide[256];
    size_t i = 0;
    for (; result[i] && i < 255; i++) wide[i] = (unsigned char)result[i];
    wide[i] = 0;
    __android_log_print(ANDROID_LOG_INFO, "HzosXrShim", "getPackageForPid pid=%d uid=%d proc=%s -> %s",
                        pid, uid, name, result);
    if (i) string16_set_to(out, wide);
}

// libbinder: android::PermissionCache::checkCallingPermission(String16 const&), used by the v2.10
// libpreferencesservice.so. The GSI's own libbinder exports the symbol but its Android 14
// PermissionCache cannot resolve our named runtime process, so the preferences daemon logged
// "10185,: has no read permission" / "register listener denied" even though com.oculus.systemdriver
// holds READ_SETTINGS/WRITE_SETTINGS. Preloaded ahead of libbinder into hzxr_settingsserver
// (see hzxr.sh), this grants the permission to root/system and to the runtime package and denies
// everything else. The permission string is intentionally not parsed: only the caller identity is
// checked, which is enough for the local test GSI's single client.
extern "C" void* ipc_thread_state_self() asm("_ZN7android14IPCThreadState4selfEv");
extern "C" int32_t ipc_calling_pid(void*) asm("_ZNK7android14IPCThreadState13getCallingPidEv");
extern "C" int32_t ipc_calling_uid(void*) asm("_ZNK7android14IPCThreadState13getCallingUidEv");

EXPORT int32_t permission_cache_check_calling_permission(const void* permission)
    asm("_ZN7android15PermissionCache22checkCallingPermissionERKNS_8String16E");
int32_t permission_cache_check_calling_permission(const void* permission) {
    (void)permission;
    void* state = ipc_thread_state_self();
    int32_t pid = state ? ipc_calling_pid(state) : -1;
    int32_t uid = state ? ipc_calling_uid(state) : -1;
    bool allow = uid == 0 || uid == 1000;
    if (!allow && uid > 0) {
        char package[256] = "";
        if (package_for_uid(uid, "", package, sizeof(package)) &&
            strcmp(package, "com.oculus.systemdriver") == 0) {
            allow = true;
        }
    }
    __android_log_print(ANDROID_LOG_INFO, "HzosXrShim",
                        "PermissionCache::checkCallingPermission(pid=%d uid=%d) -> %d", pid, uid,
                        allow ? 1 : 0);
    return allow ? 1 : 0;
}

// libgui: Meta-only vtable, referenced by an inlined destructor in the stock libosndk.lazy.so. Its
// SurfaceFlinger code is replaced by osndk_surface.cpp, so nothing dispatches through this.
EXPORT void* const projection_info_vtable[8] asm("_ZTVN7android14ProjectionInfoE");
void* const projection_info_vtable[8] = {};

// libgui/libnativedisplay: Meta additions used by libhzos.meta.so.
EXPORT void set_consumer_can_wait(void*, bool) asm("_ZN7android12ConsumerBase18setConsumerCanWaitEb");
void set_consumer_can_wait(void*, bool) { STUB_LOG("ConsumerBase::setConsumerCanWait"); }

EXPORT int update_tex_image(void*, long, long) asm("_ZN7android14SurfaceTexture14updateTexImageEll");
int update_tex_image(void*, long, long) {
    STUB_LOG("SurfaceTexture::updateTexImage(long,long)");
    return -38;  // INVALID_OPERATION
}

EXPORT NullSp get_current_buffer(const void*, int*) asm("_ZNK7android14SurfaceTexture16getCurrentBufferEPi");
NullSp get_current_buffer(const void*, int*) {
    STUB_LOG("SurfaceTexture::getCurrentBuffer(int*)");
    return NullSp();
}

EXPORT int set_stereo(void*, const void*, int)
    asm("_ZN7android24SurfaceComposerClientExt20setStereoCompositionEPNS_21SurfaceComposerClient11TransactionE"
        "RKNS_2spINS_14SurfaceControlEEENS_6guiext21StereoCompositionTypeE");
int set_stereo(void*, const void*, int) {
    STUB_LOG("setStereoComposition");
    return 0;
}

// libaudioclient: per-session routing hints.
EXPORT int set_package_for_session(int, const char*) asm("_ZN7android20setPackageForSessionE15audio_session_tPKc");
int set_package_for_session(int, const char*) { return 0; }

EXPORT int set_volumetric_token(int, const void*)
    asm("_ZN7android28setVolumetricTokenForSessionE15audio_session_tRKNS_2spINS_7IBinderEEE");
int set_volumetric_token(int, const void*) { return 0; }

// liblog: Meta addition. Exported with version LIBLOG through xrshim.map.
EXPORT __attribute__((noreturn)) void __android_log_buf_assert(int buffer, const char* cond, const char* tag,
                                                               const char* fmt, ...);
void __android_log_buf_assert(int buffer, const char* cond, const char* tag, const char* fmt, ...) {
    char message[1024] = "";
    if (fmt) {
        va_list args;
        va_start(args, fmt);
        vsnprintf(message, sizeof(message), fmt, args);
        va_end(args);
    }
    (void)buffer;
    __android_log_print(ANDROID_LOG_FATAL, tag, "%s", fmt ? message : (cond ? cond : "assert"));
    abort();
}
