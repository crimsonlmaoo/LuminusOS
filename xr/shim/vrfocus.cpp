// Preloaded into hzxr_vrfocusserver (the v2.10 stock VrFocusService binary) only; see xr/scripts/hzxr.sh.
//
// Why: when the v2.10 XR runtime is up, hzxr.sh replaces the v71 "vrfocus" service with v2.10's
// vrfocusserver. The hosted v71 SystemUX dock and the v71 Library panel register as VR top-activity
// listeners / call getImmersiveApp on it. v2.10's service guards those transactions with
// android::PermissionCache::checkCallingPermission(String16 const&, int32_t*, int32_t*) against
// signature-level Meta permissions the locally signed v71 panels do not hold, so SystemUX and Library
// both die with SecurityException and the v71 dock/Library disappear. This shim grants those checks for
// the v71 UI packages only and defers every other caller to the real libbinder implementation.
// Device-tested 2026-12-30 (dock and Library Applications render while the v2.10 runtime is running).
#include <android/log.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

extern "C" void* ipc_thread_state_self() asm("_ZN7android14IPCThreadState4selfEv");
extern "C" int32_t ipc_calling_pid(void*) asm("_ZNK7android14IPCThreadState13getCallingPidEv");
extern "C" int32_t ipc_calling_uid(void*) asm("_ZNK7android14IPCThreadState13getCallingUidEv");

static bool is_v71_ui_package(const char* pkg) {
    return strcmp(pkg, "com.oculus.systemux") == 0 || strcmp(pkg, "org.hzos.shell") == 0 ||
           strncmp(pkg, "com.oculus.panelapp.", 20) == 0 || strncmp(pkg, "com.hzos.", 9) == 0 ||
           strncmp(pkg, "org.hzos.", 9) == 0;
}

static bool v71_ui_package(int uid, char* out, size_t out_size) {
    if (uid <= 0) return false;
    FILE* file = fopen("/data/system/packages.list", "re");
    if (!file) return false;
    char line[768];
    bool allow = false;
    while (fgets(line, sizeof(line), file)) {
        char pkg[256];
        int owner = -1;
        if (sscanf(line, "%255s %d", pkg, &owner) != 2 || owner != uid) continue;
        if (is_v71_ui_package(pkg)) {
            snprintf(out, out_size, "%s", pkg);
            allow = true;
            break;
        }
    }
    fclose(file);
    return allow;
}

using CheckFn = int32_t (*)(const void*, int32_t*, int32_t*);
static CheckFn real_check() {
    static CheckFn fn = nullptr;
    if (!fn) {
        fn = reinterpret_cast<CheckFn>(
            dlsym(RTLD_NEXT, "_ZN7android15PermissionCache22checkCallingPermissionERKNS_8String16EPiS4_"));
    }
    return fn;
}

extern "C" __attribute__((visibility("default"))) int32_t permission_cache_check_calling_permission_3(
    const void* permission, int32_t* out_pid, int32_t* out_uid)
    asm("_ZN7android15PermissionCache22checkCallingPermissionERKNS_8String16EPiS4_");
extern "C" int32_t permission_cache_check_calling_permission_3(const void* permission, int32_t* out_pid,
                                                               int32_t* out_uid) {
    void* state = ipc_thread_state_self();
    int32_t pid = state ? ipc_calling_pid(state) : -1;
    int32_t uid = state ? ipc_calling_uid(state) : -1;
    char package[256] = "";
    if (v71_ui_package(uid, package, sizeof(package))) {
        if (out_pid) *out_pid = pid;
        if (out_uid) *out_uid = uid;
        static bool logged;
        if (!logged) __android_log_print(ANDROID_LOG_INFO, "HzosXrVrFocus", "v71 UI caller %s allowed", package);
        logged = true;
        return 1;
    }
    CheckFn fn = real_check();
    return fn ? fn(permission, out_pid, out_uid) : 0;
}
