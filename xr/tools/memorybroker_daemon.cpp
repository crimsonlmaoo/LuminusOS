// hzxr_memorybroker: hosts the v2.10 framework-side IMemoryBrokerService/default service.
//
// On stock, system_server's Oculus framework registers oculus.internal.tracking.IMemoryBrokerService/default
// (Java class oculus.internal.MemoryBrokerService -> libmemorybroker_jni.so -> memorybroker::registerService()
// in libmemorybroker.so). The GSI's AOSP system_server does not, so trackingservice's HostConnection
// (which looks up .../default) cannot register its shared-memory subregions, and head-tracker clients
// (runtime, OpenXR apps) get null shared memory -> getHeadTrackerState() is always invalid -> no head pose.
//
// memorybroker::registerService() itself waits for the framework's `interoperable_volumetric_window` service
// (Oculus VolumetricWindowManager in system_server). On the GSI that service is normally only provided later by
// hzxr.sh's Java VolumetricStub, after boot. So this daemon first registers a minimal native stub under that
// name (every transaction is answered with an empty int 0 reply, like VolumetricStub.java), then calls
// memorybroker::registerService() and serves binder calls. Started at early-boot before trackingservice.
#include <android/log.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>

#define TRACE(...) do { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); fflush(stderr); } while (0)

static const char* kTag = "HzosXrMemoryBroker";

template <typename T>
static T sym(void* handle, const char* name) {
    void* p = dlsym(handle, name);
    if (!p) __android_log_print(ANDROID_LOG_ERROR, kTag, "missing symbol %s", name);
    return reinterpret_cast<T>(p);
}

struct AIBinder;
struct AIBinder_Class;
struct AParcel;
using binder_status_t = int32_t;
using transaction_code_t = uint32_t;
using OnTransact = binder_status_t (*)(AIBinder*, transaction_code_t, const AParcel*, AParcel*);

static void* onVolumetricCreate(void* args) { return args; }
static void onVolumetricDestroy(void*) {}

static binder_status_t onVolumetricTransact(AIBinder*, transaction_code_t, const AParcel*, AParcel* reply) {
    static void* binderNdk;
    using WriteInt32 = binder_status_t (*)(AParcel*, int32_t);
    static WriteInt32 writeInt32;
    if (!writeInt32) {
        binderNdk = dlopen("libbinder_ndk.so", RTLD_NOW | RTLD_GLOBAL);
        writeInt32 = binderNdk ? reinterpret_cast<WriteInt32>(dlsym(binderNdk, "AParcel_writeInt32")) : nullptr;
    }
    if (writeInt32 && reply) writeInt32(reply, 0);
    return 0; // STATUS_OK
}

int main() {
    void* binder = dlopen("libbinder_ndk.so", RTLD_NOW | RTLD_GLOBAL);
    if (!binder) {
        __android_log_print(ANDROID_LOG_ERROR, kTag, "dlopen libbinder_ndk.so failed: %s", dlerror());
        return 1;
    }
    using SetMax = void (*)(uint32_t);
    using Void = void (*)();
    using AddService = binder_status_t (*)(AIBinder*, const char*);
    using ClassDefine = AIBinder_Class* (*)(const char*, void* (*)(void*), void (*)(void*), OnTransact);
    using NewBinder = AIBinder* (*)(const AIBinder_Class*, void*);
    auto setMax = sym<SetMax>(binder, "ABinderProcess_setThreadPoolMaxThreadCount");
    auto startThreads = sym<Void>(binder, "ABinderProcess_startThreadPool");
    auto join = sym<Void>(binder, "ABinderProcess_joinThreadPool");
    auto addService = sym<AddService>(binder, "AServiceManager_addService");
    auto classDefine = sym<ClassDefine>(binder, "AIBinder_Class_define");
    auto newBinder = sym<NewBinder>(binder, "AIBinder_new");
    if (!setMax || !startThreads || !join || !addService || !classDefine || !newBinder) return 2;
    setMax(4);
    startThreads();
    TRACE("binder pool started");

    // Minimal VolumetricWindowManager stub so memorybroker::registerService() does not block forever on it.
    AIBinder_Class* cls = classDefine("horizonos.volumetric.window.IStub", onVolumetricCreate, onVolumetricDestroy,
                                       onVolumetricTransact);
    TRACE("classDefine -> %p", (void*)cls);
    if (cls) {
        AIBinder* stub = newBinder(cls, nullptr);
        TRACE("newBinder -> %p", (void*)stub);
        binder_status_t st = stub ? addService(stub, "interoperable_volumetric_window") : -1;
        TRACE("addService(interoperable_volumetric_window) -> %d", st);
        __android_log_print(ANDROID_LOG_INFO, kTag, "volumetric stub service registered: status=%d", st);
    }

    void* broker = dlopen("/system/system_ext/lib64/libmemorybroker.so", RTLD_NOW | RTLD_GLOBAL);
    if (!broker) {
        TRACE("dlopen libmemorybroker.so failed: %s", dlerror());
        __android_log_print(ANDROID_LOG_ERROR, kTag, "dlopen libmemorybroker.so failed: %s", dlerror());
        return 3;
    }
    auto registerService = sym<Void>(broker, "_ZN12memorybroker15registerServiceEv");
    TRACE("registerService -> %p", (void*)registerService);
    if (!registerService) return 4;
    registerService();
    TRACE("registerService returned");
    __android_log_print(ANDROID_LOG_INFO, kTag, "memorybroker::registerService() returned; serving binder calls");
    join();
    return 0;
}
