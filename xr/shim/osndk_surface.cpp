// Clean-room replacement for the SurfaceFlinger half of the v2.10 libosndk.lazy.so.
//
// The stock library inlines android::SurfaceComposerClient::Transaction from Meta's UP1A headers and
// reserves less stack for it than the GSI's libgui (UQ1A) constructor writes, so the stock code corrupts
// its own stack even though every symbol resolves. This version keeps the object in an oversized heap
// buffer and only calls exported libgui functions.
//
// Interface recovered from the callers: createSurfaceManager(version) returns an object whose vtable is
// {createSurface, ~, ~}; ClientSurface's is {getNativeWindow, setLayer, ~, ~, setSecure, setOvrState}.
// Everything else (MrSystemManager, SuperframeComposer) still comes from the stock library, which is a
// dependency under the name lazy.so.
//
// Properties, read when a surface is created or restacked:
//   debug.hzos.xr.layer           minimum Z order (default 2000000, above the WindowManager root)
//   debug.hzos.xr.shared_buffer   front-buffer rendering like stock (default 1)
//   debug.hzos.xr.auto_refresh    recompose every vsync in shared-buffer mode (default 1)
//   debug.hzos.xr.opaque          ignore the compositor's alpha channel (default 1)
#include <android/log.h>
#include <android/native_window.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <sys/system_properties.h>

#define TAG "HzosXrSurface"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, TAG, __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, TAG, __VA_ARGS__)
#define EXPORT extern "C" __attribute__((visibility("default")))

namespace {

// Same ABI as android::sp<T>: one pointer, returned through x8.
struct Sp {
    void* ptr = nullptr;
    Sp() {}
    Sp(const Sp& other) : ptr(other.ptr) {}
    ~Sp() {}
};

constexpr size_t kClientSize = 0x400;        // 0xe0 on the GSI
constexpr size_t kTransactionSize = 0x1000;  // 0x158 on the GSI
constexpr size_t kMetadataSize = 0x100;
constexpr int kDefaultLayer = 2000000;
constexpr uint32_t kLayerOpaque = 0x02, kLayerSecure = 0x80;

}  // namespace

extern "C" {
void inc_strong(const void*, const void* id) asm("_ZNK7android7RefBase9incStrongEPKv");
void dec_strong(const void*, const void* id) asm("_ZNK7android7RefBase9decStrongEPKv");
void string8_ctor(void*, const char*) asm("_ZN7android7String8C1EPKc");
void string8_dtor(void*) asm("_ZN7android7String8D1Ev");
void client_ctor(void*) asm("_ZN7android21SurfaceComposerClientC1Ev");
int client_check(const void*) asm("_ZNK7android21SurfaceComposerClient9initCheckEv");
void metadata_ctor(void*) asm("_ZN7android3gui13LayerMetadataC1Ev");
Sp client_create(void*, const void* name, uint32_t w, uint32_t h, int32_t format, int32_t flags, const Sp& parent,
                 void* metadata, uint32_t* hint)
    asm("_ZN7android21SurfaceComposerClient13createSurfaceERKNS_7String8EjjiiRKNS_2spINS_7IBinderEEENS_3gui13"
        "LayerMetadataEPj");
Sp control_surface(void*) asm("_ZN7android14SurfaceControl10getSurfaceEv");
void tx_ctor(void*) asm("_ZN7android21SurfaceComposerClient11TransactionC1Ev");
void* tx_layer(void*, const Sp&, int32_t)
    asm("_ZN7android21SurfaceComposerClient11Transaction8setLayerERKNS_2spINS_14SurfaceControlEEEi");
void* tx_flags(void*, const Sp&, uint32_t flags, uint32_t mask)
    asm("_ZN7android21SurfaceComposerClient11Transaction8setFlagsERKNS_2spINS_14SurfaceControlEEEjj");
void* tx_show(void*, const Sp&)
    asm("_ZN7android21SurfaceComposerClient11Transaction4showERKNS_2spINS_14SurfaceControlEEE");
int tx_apply(void*, bool synchronous, bool one_way)
    asm("_ZN7android21SurfaceComposerClient11Transaction5applyEbb");
int surface_shared(void*, bool) asm("_ZN7android7Surface19setSharedBufferModeEb");
int surface_refresh(void*, bool) asm("_ZN7android7Surface14setAutoRefreshEb");
}

namespace {

int prop(const char* name, int fallback) {
    char value[PROP_VALUE_MAX] = "";
    return __system_property_get(name, value) > 0 ? atoi(value) : fallback;
}

int layer_for(int requested) {
    int minimum = prop("debug.hzos.xr.layer", kDefaultLayer);
    return requested > minimum ? requested : minimum;
}

struct HeapObject {
    static void* operator new(size_t size) { return calloc(1, size); }
    static void operator delete(void* ptr) { free(ptr); }
};

pthread_mutex_t g_transaction_lock = PTHREAD_MUTEX_INITIALIZER;
void* g_transaction;

// apply() empties the transaction, so one buffer is reused for the life of the process.
class Transaction {
public:
    Transaction() {
        pthread_mutex_lock(&g_transaction_lock);
        if (!g_transaction) {
            g_transaction = calloc(1, kTransactionSize);
            tx_ctor(g_transaction);
        }
    }
    ~Transaction() {
        int status = tx_apply(g_transaction, false, false);
        if (status) LOGE("Transaction::apply failed: %d", status);
        pthread_mutex_unlock(&g_transaction_lock);
    }
    void* get() { return g_transaction; }
};

class ClientSurface : public HeapObject {
public:
    ClientSurface(const Sp& control, const Sp& surface) : control_(control), surface_(surface) {}
    virtual ANativeWindow* getNativeWindow() {
        // android::Surface keeps its ANativeWindow base at offset 0x10.
        auto* window = reinterpret_cast<ANativeWindow*>(static_cast<char*>(surface_.ptr) + 0x10);
        ANativeWindow_acquire(window);
        return window;
    }
    virtual bool setLayer(int z) {
        LOGI("setLayer(%d), using %d", z, layer_for(z));
        Transaction t;
        tx_layer(t.get(), control_, layer_for(z));
        return true;
    }
    virtual ~ClientSurface() {
        LOGI("destroy control=%p", control_.ptr);
        dec_strong(surface_.ptr, this);
        dec_strong(control_.ptr, this);
    }
    virtual void setSecure(bool secure) {
        Transaction t;
        tx_flags(t.get(), control_, secure ? kLayerSecure : 0, kLayerSecure);
    }
    virtual void setOvrState(unsigned long state) { LOGI("setOvrState(%lu) ignored", state); }

private:
    Sp control_, surface_;
};

class SurfaceManager : public HeapObject {
public:
    virtual ClientSurface* createSurface(const char* name, int width, int height, int format, int flags) {
        // PixelFormat values for the stock library's format indices 0..2.
        static const int kFormats[] = {1, 2, 5};
        LOGI("createSurface '%s' %dx%d format=%d flags=%#x", name, width, height, format, flags);
        if (format < 0 || format > 2) {
            LOGE("unsupported format %d", format);
            return nullptr;
        }
        if (!client_ && !connect()) return nullptr;
        void* label = nullptr;
        string8_ctor(&label, name);
        // createSurface consumes the metadata; its few map buckets stay allocated because surfaces are rare.
        void* metadata = calloc(1, kMetadataSize);
        metadata_ctor(metadata);
        Sp parent;
        Sp control =
            client_create(client_, &label, width, height, kFormats[format], flags, parent, metadata, nullptr);
        string8_dtor(&label);
        if (!control.ptr) {
            LOGE("SurfaceFlinger refused the surface");
            return nullptr;
        }
        {
            Transaction t;
            tx_layer(t.get(), control, layer_for(0));
            if (prop("debug.hzos.xr.opaque", 1)) tx_flags(t.get(), control, kLayerOpaque, kLayerOpaque);
            tx_show(t.get(), control);
        }
        Sp surface = control_surface(control.ptr);
        if (!surface.ptr) {
            LOGE("SurfaceControl has no Surface");
            dec_strong(control.ptr, this);
            return nullptr;
        }
        if (prop("debug.hzos.xr.shared_buffer", 1)) {
            int shared = surface_shared(surface.ptr, true);
            int refresh = prop("debug.hzos.xr.auto_refresh", 1) ? surface_refresh(surface.ptr, true) : 1;
            LOGI("shared buffer status=%d, auto refresh status=%d (1 = off)", shared, refresh);
        }
        LOGI("created '%s' control=%p surface=%p", name, control.ptr, surface.ptr);
        return new ClientSurface(control, surface);
    }
    virtual ~SurfaceManager() {
        if (client_) dec_strong(client_, this);
    }

private:
    bool connect() {
        // operator delete in libgui ends up in free(), so malloc'd storage is fine for a RefBase.
        void* client = calloc(1, kClientSize);
        client_ctor(client);
        inc_strong(client, this);
        int status = client_check(client);
        if (status) {
            LOGE("SurfaceComposerClient init failed: %d", status);
            dec_strong(client, this);
            return false;
        }
        client_ = client;
        return true;
    }
    void* client_ = nullptr;
};

bool supported(long version, const char* what) {
    if (version >= 1 && version <= 3) return true;
    LOGE("%s: unsupported version %ld", what, version);
    return false;
}

}  // namespace

EXPORT void* createSurfaceManager(long version) {
    LOGI("createSurfaceManager(%ld), HZOS clean-room SurfaceFlinger path", version);
    return supported(version, "createSurfaceManager") ? new SurfaceManager : nullptr;
}
EXPORT void destroySurfaceManager(long version, void* manager) {
    if (manager && supported(version, "destroySurfaceManager")) delete static_cast<SurfaceManager*>(manager);
}
EXPORT void destroyClientSurface(long version, void* surface) {
    if (surface && supported(version, "destroyClientSurface")) delete static_cast<ClientSurface*>(surface);
}
