// Minimal OpenXR client: one head-locked quad (VIEW reference space) showing a test card or an Android Surface.
// Talks to the runtime through the loader negotiation entry point, so it needs no OpenXR loader or active_runtime.json.
#include <EGL/egl.h>
#include <GLES3/gl3.h>
#include <android/log.h>
#include <errno.h>
#ifndef GL_TEXTURE_EXTERNAL_OES
#define GL_TEXTURE_EXTERNAL_OES 0x8D65
#endif
#include <dlfcn.h>
#include <jni.h>
#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <sys/system_properties.h>
#include <time.h>
#include <unistd.h>

#define XR_NO_PROTOTYPES
#define XR_USE_PLATFORM_ANDROID
#define XR_USE_GRAPHICS_API_OPENGL_ES
#include <openxr/openxr.h>
#include <openxr/openxr_platform.h>
#include <openxr/openxr_loader_negotiation.h>

#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, "FlatXr", __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, "FlatXr", __VA_ARGS__)

namespace {

constexpr int kWidth = 1920, kHeight = 1080;

// HZOS XR shell frame layout (single-pane 1920x1080 XrShellActivity, must match ShellActivity.layOutPanel):
// panel Rect(313, 93 - 1606, 901); v71 dock crop from DockGeometry.fit(1920,1080,1115,89) = y 927..1080.
// In XR the frame is presented as two separate world-locked quads (v71 shell panel, dock bar). Each widget
// gets its own GL swapchain (the runtime ignores XrSwapchainSubImage.imageRect.offset, so sharing one 1920x1080
// swapchain with sub-rects rendered clipped panel + sky under the viewer); the shader crops the source
// rectangle, masks rounded corners, draws the title/grab strip and overlays. Sizes follow the v71 remake
// reference (windows ~1.2 m wide at 1 m with 20 dp corners; dock detached ~0.32 m below eyes, tilted ~25 deg).
constexpr int kShellPanelX = 313, kShellPanelY = 93, kShellPanelW = 1293, kShellPanelH = 808;
constexpr int kShellTitleH = 44;
constexpr int kShellDockTop = 927;
constexpr int kPanelFrameX = kShellPanelX, kPanelFrameY = kShellPanelY - kShellTitleH;
constexpr int kPanelFrameW = kShellPanelW, kPanelFrameH = kShellPanelH + kShellTitleH;
constexpr int kDockFrameX = 0, kDockFrameY = kShellDockTop - kShellTitleH;
constexpr int kDockFrameW = kWidth, kDockFrameH = kHeight - kDockFrameY;
constexpr float kPanelWidthM = 1.32f;
constexpr float kPanelHeightM = kPanelWidthM * (float)kPanelFrameH / (float)kPanelFrameW;
constexpr float kDockWidthM = 1.00f;
constexpr float kDockHeightM = kDockWidthM * (float)kDockFrameH / (float)kDockFrameW;
constexpr float kPanelCornerPx = 26.0f; // 20 dp of the 1024 dp panel = 25.3 px of 1293 px
constexpr float kDockCornerPx = 72.0f; // v71 dock bar is a 64 dp-tall pill (~76 px corner radius)
constexpr float kPanelDistanceM = 1.35f;
constexpr float kDockDistanceM = 0.85f;
constexpr float kDockBelowEyesM = 0.40f;
constexpr float kDockTiltDeg = 22.0f; // top leans back toward the viewer's eyes
constexpr uint32_t kEnvironmentEyeCount = 2;
constexpr uint32_t kEnvironmentMaxImages = 8;
constexpr uint32_t kEnvironmentProjectionMaxDimension = 1024;
constexpr uint32_t kEnvironmentRoomProjectionMaxDimension = 768;

// App windows managed by FlatXr: slots 2..2+kMaxApps-1. Each app has its own VirtualDisplay +
// SurfaceTexture and its own GL swapchain (frame = 48 px title bar + 1280x800 app content).
constexpr int kMaxApps = 4;
constexpr int kWidgetCount = 2 + kMaxApps;
constexpr int kAppW = 1280, kAppH = 800, kAppTitleH = 48;
constexpr int kAppFrameW = kAppW, kAppFrameH = kAppH + kAppTitleH;
constexpr float kAppWidthM = 1.05f;
constexpr float kAppHeightM = kAppWidthM * (float)kAppFrameH / (float)kAppFrameW;
constexpr int kAppCloseZonePx = 52; // close button hit area from the right edge of the title bar

struct Widget {
    bool active;   // shell widgets 0/1 always; app widgets when their AppSlot is active
    XrPosef pose;  // world-locked in LOCAL; panel yaw-only upright, dock yaw * pitch toward the eyes
    float widthM, heightM;
};

struct AppSlot {
    volatile bool addPending, removePending;
    jobject pendingTexture; // global ref set by UI thread (nativeAddAppWindow)
    int pendingDisplayId;
    // render-thread state
    bool active;
    jobject texture; // global ref
    int displayId;
    GLuint tex;      // GL_TEXTURE_EXTERNAL_OES
};

void widgetGeometry(int widget, int* x, int* y, int* w, int* h, int* titleY1) {
    if (widget == 0) {
        *x = kPanelFrameX; *y = kPanelFrameY; *w = kPanelFrameW; *h = kPanelFrameH; *titleY1 = kShellPanelY;
    } else {
        *x = kDockFrameX; *y = kDockFrameY; *w = kDockFrameW; *h = kDockFrameH; *titleY1 = kShellDockTop;
    }
}

void rotateVec(const XrQuaternionf& q, float vx, float vy, float vz, float* ox, float* oy, float* oz) {
    const float tx = 2.0f * (q.y * vz - q.z * vy);
    const float ty = 2.0f * (q.z * vx - q.x * vz);
    const float tz = 2.0f * (q.x * vy - q.y * vx);
    *ox = vx + q.w * tx + (q.y * tz - q.z * ty);
    *oy = vy + q.w * ty + (q.z * tx - q.x * tz);
    *oz = vz + q.w * tz + (q.x * ty - q.y * tx);
}

XrQuaternionf qmul(const XrQuaternionf& a, const XrQuaternionf& b) {
    return {a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y,
            a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
            a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w,
            a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z};
}

// Fallback widget poses until the first roughly level head pose anchors them in front of the wearer.
void initWidgetDefaults(Widget* widgets) {
    for (int i = 0; i < kWidgetCount; ++i) {
        widgets[i].active = i < 2;
        widgets[i].pose.orientation = {0.0f, 0.0f, 0.0f, 1.0f};
        widgets[i].widthM = i == 0 ? kPanelWidthM : (i == 1 ? kDockWidthM : kAppWidthM);
        widgets[i].heightM = i == 0 ? kPanelHeightM : (i == 1 ? kDockHeightM : kAppHeightM);
        widgets[i].pose.position = {0.0f, i == 0 ? 0.02f : -kDockBelowEyesM, i == 0 ? -kPanelDistanceM
                                                                                    : -kDockDistanceM};
    }
}

struct App {
    JavaVM* vm;
    jobject activity;
    char runtime[1024];
    bool desktop;
    bool world; // test card anchored in LOCAL space (6DoF) instead of head-locked VIEW space
    bool shell; // HZOS XR Shell: v71 shell panel + dock bar as movable world-locked GL quads (LOCAL)
    bool environmentRequested;
    bool environmentRoomRequested;
    bool equirectExtension;
    bool environmentReady;
    bool environmentUsesEquirect;
    uint8_t* environmentPixels; // RGBA upload data copied from the HZOS Shell resource on the UI thread
    int environmentWidth, environmentHeight;
    XrPosef environmentPose; // LOCAL orientation anchored to the first valid shell head yaw
    XrSwapchain environmentEquirectSwapchain;
    XrSwapchainImageOpenGLESKHR environmentEquirectImages[kEnvironmentMaxImages];
    uint32_t environmentEquirectImageCount;
    XrSwapchain environmentEyeSwapchain[kEnvironmentEyeCount];
    XrSwapchainImageOpenGLESKHR environmentEyeImages[kEnvironmentEyeCount][kEnvironmentMaxImages];
    uint32_t environmentEyeImageCount[kEnvironmentEyeCount];
    uint32_t environmentEyeWidth[kEnvironmentEyeCount], environmentEyeHeight[kEnvironmentEyeCount];
    GLuint environmentEyeFramebuffer[kEnvironmentEyeCount];
    GLuint environmentTexture, environmentProgram, environmentVbo;
    GLint environmentSample, environmentFovUniform, environmentRotationUniform;
    GLint environmentEyePositionUniform;
    pthread_t thread;
    volatile bool stop;
    bool running;

    PFN_xrGetInstanceProcAddr getProc;
    XrInstance instance;
    XrSession session;
    XrSpace view;
    XrSpace headSpace; // VIEW space, only created in world mode so the head pose can be logged in LOCAL space
    bool shellAnchored; // shell widgets placed in LOCAL on the first valid level head pose
    Widget widgets[kWidgetCount]; // 0 = v71 shell panel, 1 = dock bar, 2+i = app windows
    AppSlot apps[kMaxApps];
    // [0] = main swapchain (test card / world / desktop / shell panel), [1] = dock bar, [2+i] = app i.
    XrSwapchain swapchain[kWidgetCount];
    XrSwapchainImageOpenGLESKHR images[kWidgetCount][8];
    uint32_t imageCount[kWidgetCount];
    GLuint framebuffer[kWidgetCount];
    // Shell mode: Java SurfaceTexture fed by the HZOS XR VirtualDisplay, sampled as an external OES texture
    // and drawn into the GL swapchain (the runtime's own xrCreateSwapchainAndroidSurfaceKHR path calls old
    // SurfaceTexture entry points that do not exist on Android 14 and are stubbed by xrshim).
    jobject shellTexture;
    JNIEnv* shellEnv;
    jmethodID updateTexImage, attachToGLContext, onShellPointer, onCloseAppWindow, onAppPointer;
    GLuint shellTex, shellProgram, shellVbo;
    GLint shellSample, shellCursorUniform, shellCursorOnUniform, shellCursorPressedUniform, shellDragUniform;
    GLint shellSrcRectUniform, shellWidgetSizeUniform, shellCornerUniform;
    // App window shader (title bar + close button + app external texture).
    GLuint appProgram;
    GLint appSample, appWidgetSizeUniform, appCursorUniform, appCursorOnUniform, appPressedUniform;
    GLint appCloseHoverUniform, appDraggingUniform;
    // Gaze dot + Volume-Down pointer: head aim ray hits a widget plane -> dot drawn in the fragment shader.
    volatile bool keyDownPending, keyUpPending; // set from FlatXrActivity on the UI thread
    bool cursorOnWidget;
    int cursorWidget;     // 0 panel, 1 dock, 2+i app, -1 none
    bool cursorInTitle;   // cursor is over the widget's title/grab strip
    bool cursorOnClose;   // cursor is over an app window's close button
    float cursorU, cursorV;   // full-frame UV for the shell shader dot
    float cursorLU, cursorLV; // widget-local UV for the app shader dot
    int cursorX, cursorY;     // pixel in the target's space (shell: full frame; app: 1280x848 frame)
    bool pointerDown;
    int pointerWidget;        // widget index of the active pointer press
    int pointerX, pointerY, lastSentX, lastSentY;
    long pointerDownTimeMs;
    int dragWidget;       // widget grabbed by holding Volume Down on its title strip, -1 none
    float dragGrabX, dragGrabY; // grabbed point in widget-local metres from its centre
    XrVector3f dragStartCenter;
    bool begun;
    EGLDisplay display;
    EGLConfig config;
    EGLContext context;
} g;

bool check(XrResult result, const char* what) {
    if (XR_SUCCEEDED(result)) {
        LOGI("%s: %d", what, result);
        return true;
    }
    LOGE("%s FAILED: %d", what, result);
    return false;
}

template <typename T>
T proc(const char* name) {
    PFN_xrVoidFunction function = nullptr;
    XrResult result = g.getProc(g.instance, name, &function);
    if (XR_FAILED(result) || !function) LOGE("no %s: %d", name, result);
    return reinterpret_cast<T>(function);
}
#define XR(name) proc<PFN_##name>(#name)

bool loadRuntime() {
    void* library = dlopen(g.runtime, RTLD_NOW | RTLD_LOCAL);
    if (!library) {
        LOGE("dlopen: %s", dlerror());
        return false;
    }
    // Android "Context OpenXR client" init: call the forward loader's exported xrInitializeLoaderKHR with the
    // JavaVM/activity before negotiating. Without it libvrapiimpl treats the process as a legacy client and
    // xrCreateInstance refuses XR_KHR_android_create_instance (device-tested: failed -9 by getProc lookup only).
    auto initialize = reinterpret_cast<PFN_xrInitializeLoaderKHR>(dlsym(library, "xrInitializeLoaderKHR"));
    if (initialize) {
        XrLoaderInitInfoAndroidKHR initInfo{XR_TYPE_LOADER_INIT_INFO_ANDROID_KHR};
        initInfo.applicationVM = g.vm;
        initInfo.applicationContext = g.activity;
        if (!check(initialize(reinterpret_cast<const XrLoaderInitInfoBaseHeaderKHR*>(&initInfo)),
                   "xrInitializeLoaderKHR")) {
            return false;
        }
    } else {
        LOGE("no exported xrInitializeLoaderKHR");
    }
    auto negotiate = reinterpret_cast<PFN_xrNegotiateLoaderRuntimeInterface>(
        dlsym(library, "xrNegotiateLoaderRuntimeInterface"));
    if (!negotiate) {
        LOGE("no xrNegotiateLoaderRuntimeInterface");
        return false;
    }
    XrNegotiateLoaderInfo loader{XR_LOADER_INTERFACE_STRUCT_LOADER_INFO, XR_LOADER_INFO_STRUCT_VERSION,
                                 sizeof(XrNegotiateLoaderInfo)};
    loader.minInterfaceVersion = 1;
    loader.maxInterfaceVersion = XR_CURRENT_LOADER_RUNTIME_VERSION;
    loader.minApiVersion = XR_MAKE_VERSION(1, 0, 0);
    loader.maxApiVersion = XR_MAKE_VERSION(1, 0x3ff, 0xfff);
    XrNegotiateRuntimeRequest request{XR_LOADER_INTERFACE_STRUCT_RUNTIME_REQUEST, XR_RUNTIME_INFO_STRUCT_VERSION,
                                      sizeof(XrNegotiateRuntimeRequest)};
    if (!check(negotiate(&loader, &request), "xrNegotiateLoaderRuntimeInterface")) return false;
    g.getProc = request.getInstanceProcAddr;
    return g.getProc != nullptr;
}

bool createInstance() {
    // Ask the runtime which instance extensions it actually offers and enable only those. The v2.10 runtime
    // rejects XR_KHR_android_create_instance ("not supported", XR_ERROR_RUNTIME_FAILURE) even after a successful
    // xrInitializeLoaderKHR, so hard-coding the list fails on the headset.
    bool hasCreateInstance = false, hasGles = false, hasSwapchain = false, hasEquirect = false, listed = false;
    auto enumerate = proc<PFN_xrEnumerateInstanceExtensionProperties>("xrEnumerateInstanceExtensionProperties");
    if (enumerate) {
        uint32_t count = 0;
        XrResult result = enumerate(nullptr, 0, &count, nullptr);
        LOGI("xrEnumerateInstanceExtensionProperties -> %d, count=%u", result, count);
        if (XR_SUCCEEDED(result) && count > 0) {
            XrExtensionProperties props[128];
            if (count > 128) count = 128;
            for (uint32_t i = 0; i < count; ++i) memset(&props[i], 0, sizeof(props[i]));
            for (uint32_t i = 0; i < count; ++i) props[i].type = XR_TYPE_EXTENSION_PROPERTIES;
            uint32_t written = 0;
            if (XR_SUCCEEDED(enumerate(nullptr, count, &written, props))) {
                listed = true;
                for (uint32_t i = 0; i < written && i < count; ++i) {
                    LOGI("runtime extension: %s v%u", props[i].extensionName, props[i].extensionVersion);
                    if (!strcmp(props[i].extensionName, XR_KHR_ANDROID_CREATE_INSTANCE_EXTENSION_NAME)) hasCreateInstance = true;
                    if (!strcmp(props[i].extensionName, XR_KHR_OPENGL_ES_ENABLE_EXTENSION_NAME)) hasGles = true;
                    if (!strcmp(props[i].extensionName, XR_KHR_ANDROID_SURFACE_SWAPCHAIN_EXTENSION_NAME)) hasSwapchain = true;
                    if (!strcmp(props[i].extensionName, XR_KHR_COMPOSITION_LAYER_EQUIRECT_EXTENSION_NAME)) hasEquirect = true;
                }
            }
        }
    }
    if (!listed) {
        // This runtime's enumerate call reports nothing before the instance exists; the GLES path is core to it.
        hasGles = true;
        hasSwapchain = g.desktop;
    }
    const char* extensions[4];
    uint32_t extensionCount = 0;
    if (hasCreateInstance) extensions[extensionCount++] = XR_KHR_ANDROID_CREATE_INSTANCE_EXTENSION_NAME;
    if (hasGles) extensions[extensionCount++] = XR_KHR_OPENGL_ES_ENABLE_EXTENSION_NAME;
    if (g.desktop && hasSwapchain)
        extensions[extensionCount++] = XR_KHR_ANDROID_SURFACE_SWAPCHAIN_EXTENSION_NAME;
    g.equirectExtension = g.shell && g.environmentRequested && !g.environmentRoomRequested && hasEquirect;
    if (g.equirectExtension) extensions[extensionCount++] = XR_KHR_COMPOSITION_LAYER_EQUIRECT_EXTENSION_NAME;
    LOGI("enabling %u extensions (create_instance=%d gles=%d swapchain=%d equirect=%d)", extensionCount,
         hasCreateInstance, hasGles, hasSwapchain, g.equirectExtension);
    XrInstanceCreateInfoAndroidKHR android{XR_TYPE_INSTANCE_CREATE_INFO_ANDROID_KHR};
    android.applicationVM = g.vm;
    android.applicationActivity = g.activity;
    XrInstanceCreateInfo info{XR_TYPE_INSTANCE_CREATE_INFO, hasCreateInstance ? &android : nullptr};
    strcpy(info.applicationInfo.applicationName, "HZOS Flat XR");
    strcpy(info.applicationInfo.engineName, "none");
    info.applicationInfo.apiVersion = XR_MAKE_VERSION(1, 0, 34);
    info.enabledExtensionCount = extensionCount;
    info.enabledExtensionNames = extensions;
    auto create = XR(xrCreateInstance);
    return create && check(create(&info, &g.instance), "xrCreateInstance");
}

bool createEgl() {
    g.display = eglGetDisplay(EGL_DEFAULT_DISPLAY);
    eglInitialize(g.display, nullptr, nullptr);
    const EGLint config[] = {EGL_RENDERABLE_TYPE, 0x40 /* ES3 */, EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RED_SIZE, 8,
                             EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE};
    EGLint count = 0;
    eglChooseConfig(g.display, config, &g.config, 1, &count);
    const EGLint context[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
    g.context = eglCreateContext(g.display, g.config, EGL_NO_CONTEXT, context);
    const EGLint size[] = {EGL_WIDTH, 16, EGL_HEIGHT, 16, EGL_NONE};
    EGLSurface surface = eglCreatePbufferSurface(g.display, g.config, size);
    if (count && eglMakeCurrent(g.display, surface, surface, g.context)) return true;
    LOGE("EGL setup failed: %#x", eglGetError());
    return false;
}

bool compileShader(GLenum type, const char* source, GLuint* out) {
    GLuint shader = glCreateShader(type);
    glShaderSource(shader, 1, &source, nullptr);
    glCompileShader(shader);
    GLint ok = 0;
    glGetShaderiv(shader, GL_COMPILE_STATUS, &ok);
    if (!ok) {
        char log[512] = "";
        glGetShaderInfoLog(shader, sizeof(log), nullptr, log);
        LOGE("shell shader compile failed: %s", log);
        glDeleteShader(shader);
        return false;
    }
    *out = shader;
    return true;
}

// Shell mode: the HZOS XR VirtualDisplay writes into the app's own Java SurfaceTexture (a real Android 14
// GLConsumer, unlike the runtime's old SurfaceTexture ABI). Attach it to an external OES texture in this
// process's GL context, sample it in a full-screen pass and draw that into the normal OpenXR GL swapchain.
bool createShellRenderer(JNIEnv* env) {
    if (!g.shellTexture) {
        LOGE("shell SurfaceTexture is missing");
        return false;
    }
    glGenTextures(1, &g.shellTex);
    glBindTexture(GL_TEXTURE_EXTERNAL_OES, g.shellTex);
    glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    static const char* kVertex =
        "#version 300 es\n"
        "layout(location = 0) in vec2 aPos;\n"
        "layout(location = 1) in vec2 aUv;\n"
        "out vec2 vUv;\n"
        "void main() { vUv = aUv; gl_Position = vec4(aPos, 0.0, 1.0); }\n";
    static const char* kFragment =
        "#version 300 es\n"
        "#extension GL_OES_EGL_image_external_essl3 : require\n"
        "precision mediump float;\n"
        "uniform samplerExternalOES uTex;\n"
        "uniform vec4 uSrcRect;\n"      // full-frame UV rect of this widget (x, y, w, h)
        "uniform vec2 uWidgetSize;\n"   // widget texture size in px
        "uniform float uCornerRadius;\n"
        "uniform vec2 uCursor;\n"       // full-frame UV of the gaze dot
        "uniform float uCursorOn;\n"
        "uniform float uPressed;\n"
        "uniform float uDrag;\n"        // 0 none, 1 panel, 2 dock
        "in vec2 vUv;\n"
        "out vec4 oColor;\n"
        "float boxMask(vec2 p, vec4 r) {\n"
        "    vec2 inside = step(r.xy, p) * step(p, r.zw);\n"
        "    return inside.x * inside.y;\n"
        "}\n"
        "float roundedBox(vec2 p, vec2 c, vec2 hs, float r) {\n"
        "    vec2 q = abs(p - c) - (hs - vec2(r));\n"
        "    float d = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;\n"
        "    return 1.0 - smoothstep(-1.0, 0.5, d);\n"
        "}\n"
        "void main() {\n"
        "    vec2 frameUv = uSrcRect.xy + vUv * uSrcRect.zw;\n"
        "    vec4 color = texture(uTex, frameUv);\n"
        "    vec2 px = frameUv * vec2(1920.0, 1080.0);\n"
        "    // v71 shell widget: dark title bar with a rounded grip pill (y 49..93).\n"
        "    if (boxMask(px, vec4(313.0, 49.0, 1606.0, 93.0)) > 0.5) {\n"
        "        vec3 bar = vec3(0.055, 0.065, 0.085);\n"
        "        if (uDrag > 0.5 && uDrag < 1.5) bar = vec3(0.12, 0.28, 0.50);\n"
        "        color.rgb = mix(color.rgb, bar, 0.94);\n"
        "        float grip = roundedBox(px, vec2(960.0, 71.0), vec2(37.0, 4.5), 4.5);\n"
        "        color.rgb = mix(color.rgb, vec3(0.80, 0.82, 0.86), 0.9 * grip);\n"
        "    }\n"
        "    // Detached dock: black strip above the v71 dock bar and a floating rounded grab handle (y 883..927).\n"
        "    if (boxMask(px, vec4(0.0, 883.0, 1920.0, 927.0)) > 0.5) {\n"
        "        color.rgb = vec3(0.0);\n"
        "        vec3 handle = vec3(0.17, 0.18, 0.21);\n"
        "        if (uDrag > 1.5) handle = vec3(0.12, 0.28, 0.50);\n"
        "        float pill = roundedBox(px, vec2(960.0, 905.0), vec2(72.0, 13.0), 13.0);\n"
        "        color.rgb = mix(color.rgb, handle, pill);\n"
        "        float grip = roundedBox(px, vec2(960.0, 905.0), vec2(28.0, 2.5), 2.5);\n"
        "        color.rgb = mix(color.rgb, vec3(0.72, 0.74, 0.78), 0.85 * grip);\n"
        "    }\n"
        "    if (uCursorOn > 0.5) {\n"
        "        float d = length(px - uCursor * vec2(1920.0, 1080.0));\n"
        "        float ring = 1.0 - smoothstep(15.0, 17.0, d);\n"
        "        float core = 1.0 - smoothstep(10.0, 12.0, d);\n"
        "        color.rgb = mix(color.rgb, vec3(0.04, 0.05, 0.07), ring);\n"
        "        color.rgb = mix(color.rgb, mix(vec3(1.0), vec3(0.25, 0.62, 1.0), uPressed), core);\n"
        "    }\n"
        "    // Dock bar top corners: mask the environment pixels behind the v71 bar's own rounded corners.\n"
        "    if (px.y > 927.0) {\n"
        "        float barMask = roundedBox(px, vec2(960.0, 1077.0), vec2(960.0, 150.0), 24.0);\n"
        "        color.rgb *= barMask;\n"
        "        color.a *= barMask;\n"
        "    }\n"
        "    // Rounded widget corners; outside stays black on the opaque runtime background.\n"
        "    vec2 halfSize = uWidgetSize * 0.5;\n"
        "    vec2 q = abs((vUv - 0.5) * uWidgetSize) - (halfSize - vec2(uCornerRadius));\n"
        "    float sd = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - uCornerRadius;\n"
        "    float inside = 1.0 - smoothstep(-1.0, 0.5, sd);\n"
        "    color.rgb *= inside;\n"
        "    color.a *= inside;\n"
        "    oColor = color;\n"
        "}\n";
    GLuint vertex = 0, fragment = 0;
    if (!compileShader(GL_VERTEX_SHADER, kVertex, &vertex) ||
        !compileShader(GL_FRAGMENT_SHADER, kFragment, &fragment))
        return false;
    g.shellProgram = glCreateProgram();
    glAttachShader(g.shellProgram, vertex);
    glAttachShader(g.shellProgram, fragment);
    glLinkProgram(g.shellProgram);
    GLint linked = 0;
    glGetProgramiv(g.shellProgram, GL_LINK_STATUS, &linked);
    glDeleteShader(vertex);
    glDeleteShader(fragment);
    if (!linked) {
        LOGE("shell program link failed");
        return false;
    }
    g.shellSample = glGetUniformLocation(g.shellProgram, "uTex");
    g.shellCursorUniform = glGetUniformLocation(g.shellProgram, "uCursor");
    g.shellCursorOnUniform = glGetUniformLocation(g.shellProgram, "uCursorOn");
    g.shellCursorPressedUniform = glGetUniformLocation(g.shellProgram, "uPressed");
    g.shellDragUniform = glGetUniformLocation(g.shellProgram, "uDrag");
    g.shellSrcRectUniform = glGetUniformLocation(g.shellProgram, "uSrcRect");
    g.shellWidgetSizeUniform = glGetUniformLocation(g.shellProgram, "uWidgetSize");
    g.shellCornerUniform = glGetUniformLocation(g.shellProgram, "uCornerRadius");

    // App window shader: FlatXr title bar (grip + close button) + app content sampled from its own texture.
    static const char* kAppFragment =
        "#version 300 es\n"
        "#extension GL_OES_EGL_image_external_essl3 : require\n"
        "precision mediump float;\n"
        "uniform samplerExternalOES uTex;\n"
        "uniform vec2 uWidgetSize;\n"
        "uniform vec2 uCursor;\n"
        "uniform float uCursorOn;\n"
        "uniform float uPressed;\n"
        "uniform float uCloseHover;\n"
        "uniform float uDragging;\n"
        "in vec2 vUv;\n"
        "out vec4 oColor;\n"
        "float roundedBox(vec2 p, vec2 c, vec2 hs, float r) {\n"
        "    vec2 q = abs(p - c) - (hs - vec2(r));\n"
        "    float d = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;\n"
        "    return 1.0 - smoothstep(-1.0, 0.5, d);\n"
        "}\n"
        "void main() {\n"
        "    vec2 px = vUv * uWidgetSize;\n"
        "    float titleH = 48.0;\n"
        "    vec4 color;\n"
        "    if (px.y < titleH) {\n"
        "        vec3 bar = mix(vec3(0.055, 0.065, 0.085), vec3(0.12, 0.28, 0.50), uDragging);\n"
        "        color = vec4(bar, 1.0);\n"
        "        vec2 c = vec2(uWidgetSize.x - 30.0, 24.0);\n"
        "        float btn = roundedBox(px, c, vec2(14.0, 14.0), 14.0);\n"
        "        vec3 btnCol = mix(vec3(0.20, 0.21, 0.24), vec3(0.86, 0.24, 0.24), uCloseHover);\n"
        "        color.rgb = mix(color.rgb, btnCol, btn);\n"
        "        vec2 q = px - c;\n"
        "        float d1 = abs(q.x - q.y) * 0.70710678;\n"
        "        float d2 = abs(q.x + q.y) * 0.70710678;\n"
        "        float xm = min(d1, d2);\n"
        "        float xMask = (1.0 - smoothstep(1.5, 2.5, xm)) * (1.0 - smoothstep(10.0, 11.0, length(q)));\n"
        "        color.rgb = mix(color.rgb, vec3(1.0), xMask);\n"
        "        float grip = roundedBox(px, vec2(uWidgetSize.x * 0.5, 24.0), vec2(37.0, 4.5), 4.5);\n"
        "        color.rgb = mix(color.rgb, vec3(0.80, 0.82, 0.86), 0.9 * grip);\n"
        "    } else {\n"
        "        vec2 contentUv = vec2(vUv.x, (px.y - titleH) / (uWidgetSize.y - titleH));\n"
        "        color = texture(uTex, contentUv);\n"
        "    }\n"
        "    if (uCursorOn > 0.5) {\n"
        "        float d = length(px - uCursor * uWidgetSize);\n"
        "        float ring = 1.0 - smoothstep(15.0, 17.0, d);\n"
        "        float core = 1.0 - smoothstep(10.0, 12.0, d);\n"
        "        color.rgb = mix(color.rgb, vec3(0.04, 0.05, 0.07), ring);\n"
        "        color.rgb = mix(color.rgb, mix(vec3(1.0), vec3(0.25, 0.62, 1.0), uPressed), core);\n"
        "    }\n"
        "    vec2 halfSize = uWidgetSize * 0.5;\n"
        "    vec2 q = abs((vUv - 0.5) * uWidgetSize) - (halfSize - vec2(26.0));\n"
        "    float sd = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - 26.0;\n"
        "    float inside = 1.0 - smoothstep(-1.0, 0.5, sd);\n"
        "    color.rgb *= inside;\n"
        "    color.a *= inside;\n"
        "    oColor = color;\n"
        "}\n";
    GLuint appVertex = 0, appFragment = 0;
    if (!compileShader(GL_VERTEX_SHADER, kVertex, &appVertex) ||
        !compileShader(GL_FRAGMENT_SHADER, kAppFragment, &appFragment))
        return false;
    g.appProgram = glCreateProgram();
    glAttachShader(g.appProgram, appVertex);
    glAttachShader(g.appProgram, appFragment);
    glLinkProgram(g.appProgram);
    GLint appLinked = 0;
    glGetProgramiv(g.appProgram, GL_LINK_STATUS, &appLinked);
    glDeleteShader(appVertex);
    glDeleteShader(appFragment);
    if (!appLinked) {
        LOGE("app window program link failed");
        return false;
    }
    g.appSample = glGetUniformLocation(g.appProgram, "uTex");
    g.appWidgetSizeUniform = glGetUniformLocation(g.appProgram, "uWidgetSize");
    g.appCursorUniform = glGetUniformLocation(g.appProgram, "uCursor");
    g.appCursorOnUniform = glGetUniformLocation(g.appProgram, "uCursorOn");
    g.appPressedUniform = glGetUniformLocation(g.appProgram, "uPressed");
    g.appCloseHoverUniform = glGetUniformLocation(g.appProgram, "uCloseHover");
    g.appDraggingUniform = glGetUniformLocation(g.appProgram, "uDragging");

    jclass activityClass = env->GetObjectClass(g.activity);
    g.onShellPointer = env->GetMethodID(activityClass, "onShellPointer", "(IIIJJ)V");
    g.onCloseAppWindow = env->GetMethodID(activityClass, "onCloseAppWindow", "(I)V");
    g.onAppPointer = env->GetMethodID(activityClass, "onAppPointer", "(IIIIJJ)V");
    if (!g.onShellPointer || !g.onCloseAppWindow || !g.onAppPointer) {
        LOGE("FlatXrActivity callbacks missing");
        return false;
    }
    // Clip-space quad. UV v=0 is the top row of the GraphicBuffer, so it maps to the top of the panel.
    static const float kQuad[] = {
        -1.0f, -1.0f, 0.0f, 1.0f,
         1.0f, -1.0f, 1.0f, 1.0f,
        -1.0f,  1.0f, 0.0f, 0.0f,
         1.0f,  1.0f, 1.0f, 0.0f,
    };
    glGenBuffers(1, &g.shellVbo);
    glBindBuffer(GL_ARRAY_BUFFER, g.shellVbo);
    glBufferData(GL_ARRAY_BUFFER, sizeof(kQuad), kQuad, GL_STATIC_DRAW);

    jclass cls = env->GetObjectClass(g.shellTexture);
    g.updateTexImage = env->GetMethodID(cls, "updateTexImage", "()V");
    g.attachToGLContext = env->GetMethodID(cls, "attachToGLContext", "(I)V");
    if (!g.updateTexImage || !g.attachToGLContext) {
        LOGE("SurfaceTexture JNI methods missing");
        return false;
    }
    env->CallVoidMethod(g.shellTexture, g.attachToGLContext, static_cast<jint>(g.shellTex));
    if (env->ExceptionCheck()) {
        env->ExceptionDescribe();
        env->ExceptionClear();
        return false;
    }
    LOGI("shell GL renderer ready: external texture %u program %u app program %u glError=%#x", g.shellTex,
         g.shellProgram, g.appProgram, glGetError());
    return true;
}

bool createEnvironmentEquirectSwapchain() {
    XrSwapchainCreateInfo chain{XR_TYPE_SWAPCHAIN_CREATE_INFO};
    chain.width = static_cast<uint32_t>(g.environmentWidth);
    chain.height = static_cast<uint32_t>(g.environmentHeight);
    chain.usageFlags = XR_SWAPCHAIN_USAGE_COLOR_ATTACHMENT_BIT | XR_SWAPCHAIN_USAGE_SAMPLED_BIT;
    chain.format = GL_SRGB8_ALPHA8;
    chain.sampleCount = chain.faceCount = chain.arraySize = chain.mipCount = 1;
    if (!check(XR(xrCreateSwapchain)(g.session, &chain, &g.environmentEquirectSwapchain),
               "create equirect environment swapchain")) return false;
    for (auto& image : g.environmentEquirectImages) image.type = XR_TYPE_SWAPCHAIN_IMAGE_OPENGL_ES_KHR;
    g.environmentEquirectImageCount = kEnvironmentMaxImages;
    if (!check(XR(xrEnumerateSwapchainImages)(g.environmentEquirectSwapchain, kEnvironmentMaxImages,
                                              &g.environmentEquirectImageCount,
                                              reinterpret_cast<XrSwapchainImageBaseHeader*>(
                                                  g.environmentEquirectImages)),
               "enumerate equirect environment images")) {
        XR(xrDestroySwapchain)(g.environmentEquirectSwapchain);
        g.environmentEquirectSwapchain = XR_NULL_HANDLE;
        return false;
    }
    uint32_t imageIndex = 0;
    XrSwapchainImageWaitInfo wait{XR_TYPE_SWAPCHAIN_IMAGE_WAIT_INFO, nullptr, XR_INFINITE_DURATION};
    XrResult acquireResult = XR(xrAcquireSwapchainImage)(g.environmentEquirectSwapchain, nullptr, &imageIndex);
    if (XR_FAILED(acquireResult)) {
        LOGE("could not acquire equirect environment image: %d", acquireResult);
        XR(xrDestroySwapchain)(g.environmentEquirectSwapchain);
        g.environmentEquirectSwapchain = XR_NULL_HANDLE;
        return false;
    }
    XrResult waitResult = XR(xrWaitSwapchainImage)(g.environmentEquirectSwapchain, &wait);
    if (XR_FAILED(waitResult)) {
        LOGE("could not wait for equirect environment image: %d", waitResult);
        XR(xrReleaseSwapchainImage)(g.environmentEquirectSwapchain, nullptr);
        XR(xrDestroySwapchain)(g.environmentEquirectSwapchain);
        g.environmentEquirectSwapchain = XR_NULL_HANDLE;
        return false;
    }
    const GLuint texture = g.environmentEquirectImages[imageIndex].image;
    glBindTexture(GL_TEXTURE_2D, texture);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_REPEAT);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    glPixelStorei(GL_UNPACK_ALIGNMENT, 1);
    glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, g.environmentWidth, g.environmentHeight,
                    GL_RGBA, GL_UNSIGNED_BYTE, g.environmentPixels);
    glFlush();
    const GLenum uploadError = glGetError();
    XR(xrReleaseSwapchainImage)(g.environmentEquirectSwapchain, nullptr);
    if (uploadError != GL_NO_ERROR) {
        LOGE("equirect environment upload failed: %#x", uploadError);
        XR(xrDestroySwapchain)(g.environmentEquirectSwapchain);
        g.environmentEquirectSwapchain = XR_NULL_HANDLE;
        return false;
    }
    return true;
}

bool createEnvironmentEyeSwapchains(XrSystemId system) {
    uint32_t viewCount = 0;
    auto enumerateViews = XR(xrEnumerateViewConfigurationViews);
    if (!enumerateViews || XR_FAILED(enumerateViews(g.instance, system, XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO,
                                                     0, &viewCount, nullptr)) ||
        viewCount != kEnvironmentEyeCount) {
        LOGE("per-eye environment needs two stereo views; got %u", viewCount);
        return false;
    }
    XrViewConfigurationView configs[kEnvironmentEyeCount] = {};
    for (auto& config : configs) config.type = XR_TYPE_VIEW_CONFIGURATION_VIEW;
    if (XR_FAILED(enumerateViews(g.instance, system, XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO,
                                 kEnvironmentEyeCount, &viewCount, configs))) {
        LOGE("could not read stereo environment view sizes");
        return false;
    }
    for (uint32_t eye = 0; eye < kEnvironmentEyeCount; ++eye) {
        const uint32_t maxDimension = g.environmentRoomRequested ? kEnvironmentRoomProjectionMaxDimension
                                                                 : kEnvironmentProjectionMaxDimension;
        XrSwapchainCreateInfo chain{XR_TYPE_SWAPCHAIN_CREATE_INFO};
        chain.width = configs[eye].recommendedImageRectWidth < maxDimension
                          ? configs[eye].recommendedImageRectWidth : maxDimension;
        chain.height = configs[eye].recommendedImageRectHeight < maxDimension
                           ? configs[eye].recommendedImageRectHeight : maxDimension;
        chain.usageFlags = XR_SWAPCHAIN_USAGE_COLOR_ATTACHMENT_BIT | XR_SWAPCHAIN_USAGE_SAMPLED_BIT;
        chain.format = GL_SRGB8_ALPHA8;
        chain.sampleCount = chain.faceCount = chain.arraySize = chain.mipCount = 1;
        if (!check(XR(xrCreateSwapchain)(g.session, &chain, &g.environmentEyeSwapchain[eye]),
                   "create per-eye environment swapchain")) return false;
        g.environmentEyeWidth[eye] = chain.width;
        g.environmentEyeHeight[eye] = chain.height;
        for (auto& image : g.environmentEyeImages[eye]) image.type = XR_TYPE_SWAPCHAIN_IMAGE_OPENGL_ES_KHR;
        g.environmentEyeImageCount[eye] = kEnvironmentMaxImages;
        if (!check(XR(xrEnumerateSwapchainImages)(g.environmentEyeSwapchain[eye], kEnvironmentMaxImages,
                                                  &g.environmentEyeImageCount[eye],
                                                  reinterpret_cast<XrSwapchainImageBaseHeader*>(
                                                      g.environmentEyeImages[eye])),
                   "enumerate per-eye environment images")) return false;
        glGenFramebuffers(1, &g.environmentEyeFramebuffer[eye]);
        LOGI("environment eye %u projection swapchain %ux%u images=%u (recommended %ux%u)", eye, chain.width,
             chain.height, g.environmentEyeImageCount[eye], configs[eye].recommendedImageRectWidth,
             configs[eye].recommendedImageRectHeight);
    }
    return true;
}

bool createEnvironmentGlesRenderer() {
    glGenTextures(1, &g.environmentTexture);
    glBindTexture(GL_TEXTURE_2D, g.environmentTexture);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_REPEAT);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    glPixelStorei(GL_UNPACK_ALIGNMENT, 1);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_SRGB8_ALPHA8, g.environmentWidth, g.environmentHeight, 0,
                 GL_RGBA, GL_UNSIGNED_BYTE, g.environmentPixels);
    const GLenum uploadError = glGetError();
    if (uploadError != GL_NO_ERROR) {
        LOGE("GLES environment texture upload failed: %#x", uploadError);
        glDeleteTextures(1, &g.environmentTexture);
        g.environmentTexture = 0;
        return false;
    }

    static const char* kVertex =
        "#version 300 es\n"
        "layout(location = 0) in vec2 aPos;\n"
        "layout(location = 1) in vec2 aUv;\n"
        "out vec2 vUv;\n"
        "void main() { vUv = aUv; gl_Position = vec4(aPos, 0.0, 1.0); }\n";
    static const char* kFragment =
        "#version 300 es\n"
        "precision highp float;\n"
        "uniform sampler2D uTex;\n"
        "uniform vec4 uFovTan;\n" // left, right, down, up tangent angles
        "uniform vec4 uEyeToEnvironment;\n"
        "in vec2 vUv;\n"
        "out vec4 oColor;\n"
        "vec3 rotateByQuat(vec4 q, vec3 v) {\n"
        "    return v + 2.0 * cross(q.xyz, cross(q.xyz, v) + q.w * v);\n"
        "}\n"
        "void main() {\n"
        "    float rayX = mix(uFovTan.x, uFovTan.y, vUv.x);\n"
        "    float rayY = mix(uFovTan.w, uFovTan.z, vUv.y);\n"
        "    vec3 direction = normalize(rotateByQuat(uEyeToEnvironment, normalize(vec3(rayX, rayY, -1.0))));\n"
        "    float u = atan(direction.x, -direction.z) / 6.28318530718 + 0.5;\n"
        "    float v = 0.5 + asin(clamp(direction.y, -1.0, 1.0)) / 3.14159265359;\n"
        "    oColor = vec4(texture(uTex, vec2(fract(u), clamp(v, 0.0, 1.0))).rgb, 1.0);\n"
        "}\n";
    GLuint vertex = 0, fragment = 0;
    if (!compileShader(GL_VERTEX_SHADER, kVertex, &vertex) ||
        !compileShader(GL_FRAGMENT_SHADER, kFragment, &fragment)) return false;
    g.environmentProgram = glCreateProgram();
    glAttachShader(g.environmentProgram, vertex);
    glAttachShader(g.environmentProgram, fragment);
    glLinkProgram(g.environmentProgram);
    GLint linked = 0;
    glGetProgramiv(g.environmentProgram, GL_LINK_STATUS, &linked);
    glDeleteShader(vertex);
    glDeleteShader(fragment);
    if (!linked) {
        LOGE("GLES environment program link failed");
        return false;
    }
    g.environmentSample = glGetUniformLocation(g.environmentProgram, "uTex");
    g.environmentFovUniform = glGetUniformLocation(g.environmentProgram, "uFovTan");
    g.environmentRotationUniform = glGetUniformLocation(g.environmentProgram, "uEyeToEnvironment");
    static const float kEnvironmentQuad[] = {
        -1.0f, -1.0f, 0.0f, 1.0f,
         1.0f, -1.0f, 1.0f, 1.0f,
        -1.0f,  1.0f, 0.0f, 0.0f,
         1.0f,  1.0f, 1.0f, 0.0f,
    };
    glGenBuffers(1, &g.environmentVbo);
    glBindBuffer(GL_ARRAY_BUFFER, g.environmentVbo);
    glBufferData(GL_ARRAY_BUFFER, sizeof(kEnvironmentQuad), kEnvironmentQuad, GL_STATIC_DRAW);
    return true;
}

// Original, texture-free room renderer. It intersects each stereo eye ray with the room's finite wall/floor
// planes, so the room has real 6DoF parallax instead of behaving like an infinitely distant panorama.
bool createEnvironmentRoomRenderer() {
    static const char* kVertex =
        "#version 300 es\n"
        "layout(location = 0) in vec2 aPos;\n"
        "layout(location = 1) in vec2 aUv;\n"
        "out vec2 vUv;\n"
        "void main() { vUv = aUv; gl_Position = vec4(aPos, 0.0, 1.0); }\n";
    static const char* kFragment =
        "#version 300 es\n"
        "precision highp float;\n"
        "uniform vec4 uFovTan;\n" // left, right, down, up tangent angles
        "uniform vec4 uEyeToEnvironment;\n"
        "uniform vec3 uEyePosition;\n" // each eye in the environment's yaw-aligned LOCAL frame
        "in vec2 vUv;\n"
        "out vec4 oColor;\n"
        "const float FLOOR_Y = -1.48;\n"
        "const float CEILING_Y = 2.62;\n"
        "const float HALF_X = 5.0;\n"
        "const float BACK_Z = 5.5;\n"
        "const float FRONT_Z = -10.0;\n"
        "vec3 rotateByQuat(vec4 q, vec3 v) {\n"
        "    return v + 2.0 * cross(q.xyz, cross(q.xyz, v) + q.w * v);\n"
        "}\n"
        "float hash21(vec2 p) {\n"
        "    vec3 q = fract(vec3(p.xyx) * 0.1031);\n"
        "    q += dot(q, q.yzx + 33.33);\n"
        "    return fract((q.x + q.y) * q.z);\n"
        "}\n"
        "vec3 woodFloor(vec3 p) {\n"
        "    float row = floor((p.z - FRONT_Z) / 1.35);\n"
        "    float shiftedX = p.x + HALF_X + mod(row, 2.0) * 0.31;\n"
        "    float plank = floor(shiftedX / 0.62);\n"
        "    float seamX = min(fract(shiftedX / 0.62), 1.0 - fract(shiftedX / 0.62)) * 0.62;\n"
        "    float seamZ = min(fract((p.z - FRONT_Z) / 1.35), 1.0 - fract((p.z - FRONT_Z) / 1.35)) * 1.35;\n"
        "    float seam = 1.0 - smoothstep(0.012, 0.038, min(seamX, seamZ));\n"
        "    float grain = sin(p.z * 13.0 + hash21(vec2(plank, row)) * 6.0) * 0.025;\n"
        "    float tone = hash21(vec2(plank + row * 7.0, row));\n"
        "    vec3 board = mix(vec3(0.19, 0.095, 0.045), vec3(0.34, 0.18, 0.085), tone * 0.72);\n"
        "    board += grain * vec3(0.8, 0.55, 0.28);\n"
        "    return mix(board, vec3(0.055, 0.034, 0.022), seam * 0.72);\n"
        "}\n"
        "vec3 nightWindow(vec3 p) {\n"
        "    vec3 sky = mix(vec3(0.012, 0.025, 0.065), vec3(0.035, 0.16, 0.20),\n"
        "                   smoothstep(-0.20, 1.48, p.y));\n"
        "    float ridge = -0.40 + 0.11 * sin(p.x * 1.8) + 0.06 * sin(p.x * 3.7 + 0.8);\n"
        "    if (p.y < ridge) sky = mix(sky, vec3(0.012, 0.035, 0.042), 0.90);\n"
        "    vec2 cell = floor((p.xy + vec2(1.7, 0.3)) * vec2(15.0, 10.0));\n"
        "    vec2 local = fract((p.xy + vec2(1.7, 0.3)) * vec2(15.0, 10.0)) - 0.5;\n"
        "    float star = (1.0 - smoothstep(0.025, 0.085, length(local))) * step(0.987, hash21(cell));\n"
        "    return sky + star * vec3(0.55, 0.73, 0.82) * 0.85;\n"
        "}\n"
        "void main() {\n"
        "    float rayX = mix(uFovTan.x, uFovTan.y, vUv.x);\n"
        "    float rayY = mix(uFovTan.w, uFovTan.z, vUv.y);\n"
        "    vec3 ray = normalize(rotateByQuat(uEyeToEnvironment, normalize(vec3(rayX, rayY, -1.0))));\n"
        "    vec3 origin = uEyePosition;\n"
        "    float best = 1.0e20;\n"
        "    vec3 hit = vec3(0.0);\n"
        "    int surface = -1;\n"
        "    if (abs(ray.y) > 0.0001) {\n"
        "        float t = (FLOOR_Y - origin.y) / ray.y; vec3 p = origin + ray * t;\n"
        "        if (t > 0.0 && abs(p.x) <= HALF_X && p.z >= FRONT_Z && p.z <= BACK_Z && t < best) { best=t; hit=p; surface=0; }\n"
        "        t = (CEILING_Y - origin.y) / ray.y; p = origin + ray * t;\n"
        "        if (t > 0.0 && abs(p.x) <= HALF_X && p.z >= FRONT_Z && p.z <= BACK_Z && t < best) { best=t; hit=p; surface=1; }\n"
        "    }\n"
        "    if (abs(ray.x) > 0.0001) {\n"
        "        float t = (-HALF_X - origin.x) / ray.x; vec3 p = origin + ray * t;\n"
        "        if (t > 0.0 && p.y >= FLOOR_Y && p.y <= CEILING_Y && p.z >= FRONT_Z && p.z <= BACK_Z && t < best) { best=t; hit=p; surface=2; }\n"
        "        t = (HALF_X - origin.x) / ray.x; p = origin + ray * t;\n"
        "        if (t > 0.0 && p.y >= FLOOR_Y && p.y <= CEILING_Y && p.z >= FRONT_Z && p.z <= BACK_Z && t < best) { best=t; hit=p; surface=3; }\n"
        "    }\n"
        "    if (abs(ray.z) > 0.0001) {\n"
        "        float t = (BACK_Z - origin.z) / ray.z; vec3 p = origin + ray * t;\n"
        "        if (t > 0.0 && abs(p.x) <= HALF_X && p.y >= FLOOR_Y && p.y <= CEILING_Y && t < best) { best=t; hit=p; surface=4; }\n"
        "        t = (FRONT_Z - origin.z) / ray.z; p = origin + ray * t;\n"
        "        if (t > 0.0 && abs(p.x) <= HALF_X && p.y >= FLOOR_Y && p.y <= CEILING_Y && t < best) { best=t; hit=p; surface=5; }\n"
        "    }\n"
        "    if (surface < 0) { oColor = vec4(0.012, 0.020, 0.035, 1.0); return; }\n"
        "    vec3 normal = surface == 0 ? vec3(0.0, 1.0, 0.0) :\n"
        "                  surface == 1 ? vec3(0.0, -1.0, 0.0) :\n"
        "                  surface == 2 ? vec3(1.0, 0.0, 0.0) :\n"
        "                  surface == 3 ? vec3(-1.0, 0.0, 0.0) :\n"
        "                  surface == 4 ? vec3(0.0, 0.0, -1.0) : vec3(0.0, 0.0, 1.0);\n"
        "    vec3 color;\n"
        "    if (surface == 0) {\n"
        "        color = woodFloor(hit);\n"
        "    } else if (surface == 1) {\n"
        "        float beam = 1.0 - smoothstep(0.045, 0.095, abs(fract((hit.x + HALF_X) / 1.55) - 0.5) * 1.55);\n"
        "        color = mix(vec3(0.075, 0.050, 0.035), vec3(0.17, 0.095, 0.045), beam * 0.48);\n"
        "        float lampRadius = length(hit.xz - vec2(0.0, -0.8));\n"
        "        float lamp = 1.0 - smoothstep(0.05, 0.13, abs(lampRadius - 0.30));\n"
        "        color += vec3(1.0, 0.48, 0.18) * lamp * 0.55;\n"
        "    } else {\n"
        "        float across = (surface == 2 || surface == 3) ? hit.z - FRONT_Z : hit.x + HALF_X;\n"
        "        float seam = 1.0 - smoothstep(0.012, 0.045, min(abs(fract(across / 0.82) - 0.5) * 0.82,\n"
        "                                                                    abs(fract((hit.y - FLOOR_Y) / 1.12) - 0.5) * 1.12));\n"
        "        color = mix(vec3(0.22, 0.18, 0.13), vec3(0.11, 0.075, 0.047), seam * 0.32);\n"
        "        float trim = step(hit.y, FLOOR_Y + 0.20) + step(CEILING_Y - 0.18, hit.y);\n"
        "        color = mix(color, vec3(0.19, 0.105, 0.052), clamp(trim, 0.0, 1.0));\n"
        "        if (surface == 5 && abs(hit.x) < 1.72 && hit.y > -0.24 && hit.y < 1.65) {\n"
        "            bool inner = abs(hit.x) < 1.54 && hit.y > -0.08 && hit.y < 1.49;\n"
        "            color = inner ? nightWindow(hit) : vec3(0.20, 0.105, 0.045);\n"
        "            float lip = 1.0 - smoothstep(0.0, 0.035, min(abs(abs(hit.x) - 1.54), min(abs(hit.y + 0.08), abs(hit.y - 1.49))));\n"
        "            color += vec3(0.80, 0.38, 0.11) * lip * 0.18;\n"
        "        }\n"
        "        if ((surface == 2 || surface == 3) && abs(hit.z + 1.0) < 1.12 && hit.y > -0.25 && hit.y < 1.35) {\n"
        "            bool frame = abs(hit.z + 1.0) > 1.00 || hit.y < -0.13 || hit.y > 1.23;\n"
        "            vec3 art = mix(vec3(0.025, 0.065, 0.085), vec3(0.11, 0.24, 0.25), smoothstep(-0.15, 1.2, hit.y));\n"
        "            color = frame ? vec3(0.17, 0.09, 0.045) : art;\n"
        "        }\n"
        "        float lampDistance = length(vec2(hit.y - 0.78, hit.z - 2.15));\n"
        "        float sconce = 1.0 - smoothstep(0.045, 0.16, lampDistance);\n"
        "        color += vec3(1.0, 0.47, 0.19) * sconce * 1.35;\n"
        "        float halo = exp(-lampDistance * 2.1);\n"
        "        color += vec3(1.0, 0.40, 0.12) * halo * 0.075;\n"
        "    }\n"
        "    float diffuse = 0.68 + 0.30 * max(dot(normal, normalize(vec3(-0.36, 0.83, -0.42))), 0.0);\n"
        "    color *= diffuse;\n"
        "    oColor = vec4(color, 1.0);\n"
        "}\n";
    GLuint vertex = 0, fragment = 0;
    if (!compileShader(GL_VERTEX_SHADER, kVertex, &vertex) ||
        !compileShader(GL_FRAGMENT_SHADER, kFragment, &fragment)) return false;
    g.environmentProgram = glCreateProgram();
    glAttachShader(g.environmentProgram, vertex);
    glAttachShader(g.environmentProgram, fragment);
    glLinkProgram(g.environmentProgram);
    GLint linked = 0;
    glGetProgramiv(g.environmentProgram, GL_LINK_STATUS, &linked);
    glDeleteShader(vertex);
    glDeleteShader(fragment);
    if (!linked) {
        LOGE("procedural room shader link failed");
        return false;
    }
    g.environmentFovUniform = glGetUniformLocation(g.environmentProgram, "uFovTan");
    g.environmentRotationUniform = glGetUniformLocation(g.environmentProgram, "uEyeToEnvironment");
    g.environmentEyePositionUniform = glGetUniformLocation(g.environmentProgram, "uEyePosition");
    static const float kEnvironmentQuad[] = {
        -1.0f, -1.0f, 0.0f, 1.0f,
         1.0f, -1.0f, 1.0f, 1.0f,
        -1.0f,  1.0f, 0.0f, 0.0f,
         1.0f,  1.0f, 1.0f, 0.0f,
    };
    glGenBuffers(1, &g.environmentVbo);
    glBindBuffer(GL_ARRAY_BUFFER, g.environmentVbo);
    glBufferData(GL_ARRAY_BUFFER, sizeof(kEnvironmentQuad), kEnvironmentQuad, GL_STATIC_DRAW);
    return true;
}

void destroyEnvironmentGlesResources() {
    if (g.environmentTexture) glDeleteTextures(1, &g.environmentTexture);
    if (g.environmentProgram) glDeleteProgram(g.environmentProgram);
    if (g.environmentVbo) glDeleteBuffers(1, &g.environmentVbo);
    g.environmentTexture = g.environmentProgram = g.environmentVbo = 0;
    for (uint32_t eye = 0; eye < kEnvironmentEyeCount; ++eye) {
        if (g.environmentEyeFramebuffer[eye]) glDeleteFramebuffers(1, &g.environmentEyeFramebuffer[eye]);
        g.environmentEyeFramebuffer[eye] = 0;
        if (g.environmentEyeSwapchain[eye]) {
            XR(xrDestroySwapchain)(g.environmentEyeSwapchain[eye]);
            g.environmentEyeSwapchain[eye] = XR_NULL_HANDLE;
        }
    }
}

void releaseEnvironmentPixels() {
    free(g.environmentPixels);
    g.environmentPixels = nullptr;
}

bool initializeEnvironmentRenderer(XrSystemId system) {
    if (!g.environmentRequested) return false;
    if (g.environmentRoomRequested) {
        if (!createEnvironmentRoomRenderer()) {
            LOGE("procedural room underlay disabled: GLES shader setup failed");
            destroyEnvironmentGlesResources();
            return false;
        }
        if (!createEnvironmentEyeSwapchains(system)) {
            LOGE("procedural room underlay disabled: could not create per-eye projection swapchains");
            destroyEnvironmentGlesResources();
            return false;
        }
        g.environmentReady = true;
        LOGI("procedural warm-wood room enabled with stereo per-eye projection");
        return true;
    }
    if (!g.environmentPixels || g.environmentWidth <= 0 || g.environmentHeight <= 0) {
        LOGE("environment underlay unavailable: HZOS Shell panorama resource was not loaded");
        return false;
    }
    GLint maxTextureSize = 0;
    glGetIntegerv(GL_MAX_TEXTURE_SIZE, &maxTextureSize);
    LOGI("environment texture limit: GL_MAX_TEXTURE_SIZE=%d, panorama=%dx%d (%zu RGBA bytes)", maxTextureSize,
         g.environmentWidth, g.environmentHeight,
         static_cast<size_t>(g.environmentWidth) * static_cast<size_t>(g.environmentHeight) * 4);
    if (maxTextureSize <= 0 || g.environmentWidth > maxTextureSize || g.environmentHeight > maxTextureSize) {
        LOGE("environment underlay disabled: panorama exceeds GL_MAX_TEXTURE_SIZE");
        releaseEnvironmentPixels();
        return false;
    }
    if (g.equirectExtension && createEnvironmentEquirectSwapchain()) {
        g.environmentUsesEquirect = true;
        g.environmentReady = true;
        releaseEnvironmentPixels();
        LOGI("environment underlay enabled: XR_KHR_composition_layer_equirect (%dx%d)",
             g.environmentWidth, g.environmentHeight);
        return true;
    }
    if (g.equirectExtension)
        LOGE("equirect environment layer setup failed; using GLES per-eye projection fallback");
    if (!createEnvironmentGlesRenderer()) {
        LOGE("environment underlay disabled: GLES texture or shader setup failed");
        destroyEnvironmentGlesResources();
        releaseEnvironmentPixels();
        return false;
    }
    if (!createEnvironmentEyeSwapchains(system)) {
        LOGE("environment underlay disabled: could not create per-eye projection swapchains");
        destroyEnvironmentGlesResources();
        releaseEnvironmentPixels();
        return false;
    }
    g.environmentReady = true;
    releaseEnvironmentPixels();
    LOGI("environment underlay enabled: GLES equirect skybox, per-eye projection (%dx%d)",
         g.environmentWidth, g.environmentHeight);
    return true;
}

bool drawEnvironmentProjection(XrTime displayTime, XrCompositionLayerProjectionView* projectionViews) {
    XrViewLocateInfo locateInfo{XR_TYPE_VIEW_LOCATE_INFO};
    locateInfo.viewConfigurationType = XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO;
    locateInfo.displayTime = displayTime;
    locateInfo.space = g.view;
    XrViewState viewState{XR_TYPE_VIEW_STATE};
    XrView views[kEnvironmentEyeCount] = {};
    for (auto& view : views) view.type = XR_TYPE_VIEW;
    uint32_t viewCount = 0;
    if (XR_FAILED(XR(xrLocateViews)(g.session, &locateInfo, &viewState, kEnvironmentEyeCount,
                                    &viewCount, views)) || viewCount != kEnvironmentEyeCount) {
        LOGE("xrLocateViews failed for environment projection (views=%u)", viewCount);
        return false;
    }
    const XrViewStateFlags kValidView = XR_VIEW_STATE_ORIENTATION_VALID_BIT | XR_VIEW_STATE_POSITION_VALID_BIT;
    if ((viewState.viewStateFlags & kValidView) != kValidView) {
        LOGE("environment projection view pose is not valid (flags=0x%llx)",
             static_cast<unsigned long long>(viewState.viewStateFlags));
        return false;
    }
    const XrQuaternionf envInverse{-g.environmentPose.orientation.x, -g.environmentPose.orientation.y,
                                   -g.environmentPose.orientation.z, g.environmentPose.orientation.w};
    for (uint32_t eye = 0; eye < kEnvironmentEyeCount; ++eye) {
        uint32_t imageIndex = 0;
        XrSwapchainImageWaitInfo wait{XR_TYPE_SWAPCHAIN_IMAGE_WAIT_INFO, nullptr, XR_INFINITE_DURATION};
        XrResult acquireResult = XR(xrAcquireSwapchainImage)(g.environmentEyeSwapchain[eye], nullptr, &imageIndex);
        if (XR_FAILED(acquireResult)) {
            LOGE("environment eye %u acquire failed: %d", eye, acquireResult);
            return false;
        }
        XrResult waitResult = XR(xrWaitSwapchainImage)(g.environmentEyeSwapchain[eye], &wait);
        if (XR_FAILED(waitResult)) {
            LOGE("environment eye %u wait failed: %d", eye, waitResult);
            XR(xrReleaseSwapchainImage)(g.environmentEyeSwapchain[eye], nullptr);
            return false;
        }
        glBindFramebuffer(GL_FRAMEBUFFER, g.environmentEyeFramebuffer[eye]);
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D,
                               g.environmentEyeImages[eye][imageIndex].image, 0);
        if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) {
            LOGE("environment eye %u framebuffer incomplete", eye);
            glBindFramebuffer(GL_FRAMEBUFFER, 0);
            XR(xrReleaseSwapchainImage)(g.environmentEyeSwapchain[eye], nullptr);
            return false;
        }
        glViewport(0, 0, g.environmentEyeWidth[eye], g.environmentEyeHeight[eye]);
        glDisable(GL_SCISSOR_TEST);
        glDisable(GL_BLEND);
        glDisable(GL_DEPTH_TEST);
        glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT);
        glUseProgram(g.environmentProgram);
        glUniform4f(g.environmentFovUniform, tanf(views[eye].fov.angleLeft), tanf(views[eye].fov.angleRight),
                    tanf(views[eye].fov.angleDown), tanf(views[eye].fov.angleUp));
        XrQuaternionf eyeToEnvironment = qmul(envInverse, views[eye].pose.orientation);
        glUniform4f(g.environmentRotationUniform, eyeToEnvironment.x, eyeToEnvironment.y,
                    eyeToEnvironment.z, eyeToEnvironment.w);
        if (g.environmentRoomRequested) {
            const XrVector3f localEye{views[eye].pose.position.x - g.environmentPose.position.x,
                                      views[eye].pose.position.y - g.environmentPose.position.y,
                                      views[eye].pose.position.z - g.environmentPose.position.z};
            float roomEyeX = 0.0f, roomEyeY = 0.0f, roomEyeZ = 0.0f;
            rotateVec(envInverse, localEye.x, localEye.y, localEye.z, &roomEyeX, &roomEyeY, &roomEyeZ);
            glUniform3f(g.environmentEyePositionUniform, roomEyeX, roomEyeY, roomEyeZ);
        } else {
            glActiveTexture(GL_TEXTURE0);
            glBindTexture(GL_TEXTURE_2D, g.environmentTexture);
            glUniform1i(g.environmentSample, 0);
        }
        glBindBuffer(GL_ARRAY_BUFFER, g.environmentVbo);
        glEnableVertexAttribArray(0);
        glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 4 * sizeof(float), nullptr);
        glEnableVertexAttribArray(1);
        glVertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, 4 * sizeof(float),
                              reinterpret_cast<void*>(2 * sizeof(float)));
        glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
        glDisableVertexAttribArray(0);
        glDisableVertexAttribArray(1);
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        glFlush();
        XR(xrReleaseSwapchainImage)(g.environmentEyeSwapchain[eye], nullptr);

        projectionViews[eye] = {XR_TYPE_COMPOSITION_LAYER_PROJECTION_VIEW};
        projectionViews[eye].pose = views[eye].pose;
        projectionViews[eye].fov = views[eye].fov;
        projectionViews[eye].subImage.swapchain = g.environmentEyeSwapchain[eye];
        projectionViews[eye].subImage.imageRect.offset = {0, 0};
        projectionViews[eye].subImage.imageRect.extent = {
            static_cast<int32_t>(g.environmentEyeWidth[eye]), static_cast<int32_t>(g.environmentEyeHeight[eye])};
    }
    return true;
}

bool createGlSwapchain(int index, int width, int height) {
    XrSwapchainCreateInfo chain{XR_TYPE_SWAPCHAIN_CREATE_INFO};
    chain.width = width;
    chain.height = height;
    chain.usageFlags = XR_SWAPCHAIN_USAGE_COLOR_ATTACHMENT_BIT | XR_SWAPCHAIN_USAGE_SAMPLED_BIT;
    chain.format = GL_SRGB8_ALPHA8;
    chain.sampleCount = chain.faceCount = chain.arraySize = chain.mipCount = 1;
    if (!check(XR(xrCreateSwapchain)(g.session, &chain, &g.swapchain[index]), "xrCreateSwapchain")) return false;
    for (auto& image : g.images[index]) image.type = XR_TYPE_SWAPCHAIN_IMAGE_OPENGL_ES_KHR;
    g.imageCount[index] = 8;
    if (!check(XR(xrEnumerateSwapchainImages)(g.swapchain[index], 8, &g.imageCount[index],
                                              reinterpret_cast<XrSwapchainImageBaseHeader*>(g.images[index])),
               "xrEnumerateSwapchainImages"))
        return false;
    glGenFramebuffers(1, &g.framebuffer[index]);
    return true;
}

void removeAppSlot(int index) {
    AppSlot& slot = g.apps[index];
    if (slot.pendingTexture && g.shellEnv) {
        g.shellEnv->DeleteGlobalRef(slot.pendingTexture);
        slot.pendingTexture = nullptr;
    }
    if (slot.tex) {
        glDeleteTextures(1, &slot.tex);
        slot.tex = 0;
    }
    if (slot.active && g.session && g.swapchain[2 + index]) {
        XR(xrDestroySwapchain)(g.swapchain[2 + index]);
    }
    g.swapchain[2 + index] = XR_NULL_HANDLE;
    if (slot.texture && g.shellEnv) {
        g.shellEnv->DeleteGlobalRef(slot.texture);
        slot.texture = nullptr;
    }
    if (slot.active) {
        slot.active = false;
        g.widgets[2 + index].active = false;
        if (g.cursorWidget == 2 + index) {
            g.cursorWidget = -1;
            g.cursorOnWidget = false;
            g.cursorInTitle = false;
            g.cursorOnClose = false;
        }
        if (g.dragWidget == 2 + index) g.dragWidget = -1;
        if (g.pointerWidget == 2 + index && g.pointerDown) g.pointerDown = false;
    }
}

// Place a new app window beside the v71 shell panel (first right, second left, then cascading).
void placeAppWidget(int index) {
    Widget& w = g.widgets[2 + index];
    const Widget& panel = g.widgets[0];
    float rx, ry, rz;
    rotateVec(panel.pose.orientation, 1.0f, 0.0f, 0.0f, &rx, &ry, &rz);
    int order = 0;
    for (int i = 0; i < index; ++i) {
        if (g.apps[i].active) ++order;
    }
    const float side = (order % 2 == 0) ? 1.0f : -1.0f;
    const float layer = (float)(order / 2);
    const float offsetRight = side * (kPanelWidthM * 0.5f + 0.10f + kAppWidthM * 0.5f + layer * 0.35f);
    const float offsetUp = -0.14f * layer;
    w.active = true;
    w.widthM = kAppWidthM;
    w.heightM = kAppHeightM;
    w.pose.orientation = panel.pose.orientation;
    w.pose.position = {panel.pose.position.x + rx * offsetRight, panel.pose.position.y + offsetUp,
                       panel.pose.position.z + rz * offsetRight};
    LOGI("app window %d placed at (%.2f, %.2f, %.2f) size %.2fx%.2f m", index, w.pose.position.x,
         w.pose.position.y, w.pose.position.z, w.widthM, w.heightM);
}

// Render-thread side of the app window manager: create/remove app slots requested by FlatXrActivity.
void syncAppSlots(JNIEnv* env) {
    for (int i = 0; i < kMaxApps; ++i) {
        AppSlot& slot = g.apps[i];
        if (slot.removePending) {
            slot.removePending = false;
            slot.addPending = false;
            removeAppSlot(i);
        }
        if (slot.addPending) {
            slot.addPending = false;
            if (slot.active) removeAppSlot(i);
            jobject tex = slot.pendingTexture;
            slot.pendingTexture = nullptr;
            if (!tex) continue;
            slot.displayId = slot.pendingDisplayId;
            slot.texture = tex;
            glGenTextures(1, &slot.tex);
            glBindTexture(GL_TEXTURE_EXTERNAL_OES, slot.tex);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
            env->CallVoidMethod(tex, g.attachToGLContext, static_cast<jint>(slot.tex));
            if (env->ExceptionCheck()) {
                env->ExceptionDescribe();
                env->ExceptionClear();
            }
            if (!createGlSwapchain(2 + i, kAppFrameW, kAppFrameH)) {
                LOGE("app window %d: swapchain creation failed", i);
                removeAppSlot(i);
                continue;
            }
            slot.active = true;
            placeAppWidget(i);
            LOGI("app window slot %d active: display %d, swapchain %dx%d, tex %u", i, slot.displayId, kAppFrameW,
                 kAppFrameH, slot.tex);
        }
    }
}

bool createSession(JNIEnv* env) {
    XrSystemGetInfo systemInfo{XR_TYPE_SYSTEM_GET_INFO};
    systemInfo.formFactor = XR_FORM_FACTOR_HEAD_MOUNTED_DISPLAY;
    XrSystemId system = XR_NULL_SYSTEM_ID;
    if (!check(XR(xrGetSystem)(g.instance, &systemInfo, &system), "xrGetSystem")) return false;

    XrGraphicsRequirementsOpenGLESKHR requirements{XR_TYPE_GRAPHICS_REQUIREMENTS_OPENGL_ES_KHR};
    if (!check(XR(xrGetOpenGLESGraphicsRequirementsKHR)(g.instance, system, &requirements), "graphics requirements"))
        return false;
    if (!createEgl()) return false;

    XrGraphicsBindingOpenGLESAndroidKHR binding{XR_TYPE_GRAPHICS_BINDING_OPENGL_ES_ANDROID_KHR};
    binding.display = g.display;
    binding.config = g.config;
    binding.context = g.context;
    XrSessionCreateInfo sessionInfo{XR_TYPE_SESSION_CREATE_INFO, &binding};
    sessionInfo.systemId = system;
    if (!check(XR(xrCreateSession)(g.instance, &sessionInfo, &g.session), "xrCreateSession")) return false;

    // VIEW: the layer is locked to the head (default, legacy test card). world: LOCAL space, whose origin is the
    // head pose at session start with -Z forward and +Y up, so the layers stay put in the room and head tracking
    // (orientation and position) shows as real parallax / room-relative movement.
    XrReferenceSpaceCreateInfo spaceInfo{XR_TYPE_REFERENCE_SPACE_CREATE_INFO};
    spaceInfo.referenceSpaceType = g.world ? XR_REFERENCE_SPACE_TYPE_LOCAL : XR_REFERENCE_SPACE_TYPE_VIEW;
    spaceInfo.poseInReferenceSpace.orientation.w = 1;
    if (!check(XR(xrCreateReferenceSpace)(g.session, &spaceInfo, &g.view), "xrCreateReferenceSpace")) return false;
    if (g.world) {
        XrReferenceSpaceCreateInfo headInfo{XR_TYPE_REFERENCE_SPACE_CREATE_INFO};
        headInfo.referenceSpaceType = XR_REFERENCE_SPACE_TYPE_VIEW;
        headInfo.poseInReferenceSpace.orientation.w = 1;
        if (!check(XR(xrCreateReferenceSpace)(g.session, &headInfo, &g.headSpace), "xrCreateReferenceSpace VIEW"))
            return false;
    }

    if (g.desktop) {
        // Surface-backed composition layer (desktop test): Android fills the swapchain images.
        XrSwapchainCreateInfo chain{XR_TYPE_SWAPCHAIN_CREATE_INFO};
        chain.width = kWidth;
        chain.height = kHeight;
        jobject surface = nullptr;
        if (!check(XR(xrCreateSwapchainAndroidSurfaceKHR)(g.session, &chain, &g.swapchain[0], &surface),
                   "xrCreateSwapchainAndroidSurfaceKHR"))
            return false;
        jmethodID ready = env->GetMethodID(env->GetObjectClass(g.activity), "onQuadSurface", "(Landroid/view/Surface;II)V");
        env->CallVoidMethod(g.activity, ready, surface, kWidth, kHeight);
        if (env->ExceptionCheck()) {
            env->ExceptionDescribe();
            env->ExceptionClear();
            return false;
        }
        return true;
    }
    if (g.shell) {
        // One swapchain per widget, each sampled by a full-image quad: the runtime ignores imageRect.offset.
        if (!createGlSwapchain(0, kPanelFrameW, kPanelFrameH)) return false;
        if (!createGlSwapchain(1, kDockFrameW, kDockFrameH)) return false;
        if (!createShellRenderer(env)) return false;
        if (g.environmentRequested) initializeEnvironmentRenderer(system);
        return true;
    }
    return createGlSwapchain(0, kWidth, kHeight);
}

void fill(int x, int y, int w, int h, float r, float gr, float b) {
    glScissor(x, y, w, h);
    glClearColor(r, gr, b, 1);
    glClear(GL_COLOR_BUFFER_BIT);
}

// White frame, colour bars, and a block that moves so that a frozen picture is easy to spot.
void drawTestCard(uint32_t image, long frame) {
    glBindFramebuffer(GL_FRAMEBUFFER, g.framebuffer[0]);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, g.images[0][image].image, 0);
    glEnable(GL_SCISSOR_TEST);
    fill(0, 0, kWidth, kHeight, 1, 1, 1);
    fill(20, 20, kWidth - 40, kHeight - 40, 0.02f, 0.03f, 0.06f);
    const float bars[6][3] = {{1, 0, 0}, {1, 1, 0}, {0, 1, 0}, {0, 1, 1}, {0, 0, 1}, {1, 0, 1}};
    for (int i = 0; i < 6; i++) fill(120 + i * 280, 420, 280, 500, bars[i][0], bars[i][1], bars[i][2]);
    fill(120 + int(frame * 6 % (kWidth - 360)), 160, 120, 120, 1, 1, 1);
    glDisable(GL_SCISSOR_TEST);
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
    glFlush();
}

long nowMs() {
    timespec ts{};
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000L + ts.tv_nsec / 1000000L;
}

bool environmentPropertyEnabled() {
    char value[PROP_VALUE_MAX] = "";
    return __system_property_get("debug.hzos.xr.env", value) <= 0 || strcmp(value, "0") != 0;
}

bool environmentRoomPropertyEnabled() {
    char value[PROP_VALUE_MAX] = "";
    return __system_property_get("debug.luminus.xr.room", value) > 0 && strcmp(value, "1") == 0;
}

// MotionEvent actions as sent to org.hzos.shell/.XrInputReceiver.
constexpr int kPointerDown = 0, kPointerUp = 1, kPointerMove = 2;

void sendShellPointer(int action, int x, int y) {
    if (!g.shellEnv || !g.activity || !g.onShellPointer) return;
    long now = nowMs();
    if (action == kPointerDown) g.pointerDownTimeMs = now;
    if (action != kPointerMove) LOGI("gaze pointer action=%d x=%d y=%d", action, x, y);
    g.shellEnv->CallVoidMethod(g.activity, g.onShellPointer, action, x, y,
                               static_cast<jlong>(g.pointerDownTimeMs), static_cast<jlong>(now));
    if (g.shellEnv->ExceptionCheck()) {
        g.shellEnv->ExceptionDescribe();
        g.shellEnv->ExceptionClear();
    }
}

void sendAppPointer(int slot, int action, int x, int y) {
    if (!g.shellEnv || !g.activity || !g.onAppPointer) return;
    long now = nowMs();
    if (action == kPointerDown) g.pointerDownTimeMs = now;
    if (action != kPointerMove) LOGI("app pointer slot=%d action=%d x=%d y=%d", slot, action, x, y);
    g.shellEnv->CallVoidMethod(g.activity, g.onAppPointer, slot, action, x, y,
                               static_cast<jlong>(g.pointerDownTimeMs), static_cast<jlong>(now));
    if (g.shellEnv->ExceptionCheck()) {
        g.shellEnv->ExceptionDescribe();
        g.shellEnv->ExceptionClear();
    }
}

void requestCloseApp(int index) {
    if (!g.shellEnv || !g.activity || !g.onCloseAppWindow) return;
    LOGI("close button on app window slot=%d", index);
    g.shellEnv->CallVoidMethod(g.activity, g.onCloseAppWindow, index);
    if (g.shellEnv->ExceptionCheck()) {
        g.shellEnv->ExceptionDescribe();
        g.shellEnv->ExceptionClear();
    }
}

// Head forward ray in LOCAL from an OpenXR head pose.
void headRay(const XrPosef& head, float* ox, float* oy, float* oz, float* dx, float* dy, float* dz) {
    const float x = head.orientation.x, y = head.orientation.y, z = head.orientation.z,
                w = head.orientation.w;
    *ox = head.position.x; *oy = head.position.y; *oz = head.position.z;
    *dx = -2.0f * (x * z + w * y);
    *dy = 2.0f * (w * x - y * z);
    *dz = 2.0f * (x * x + y * y) - 1.0f;
}

// Debug/forced cursor: pick the shell widget whose frame rect contains a full-frame pixel.
void setCursorFromPixel(int px, int py) {
    if (px < 0) px = 0;
    if (px >= kWidth) px = kWidth - 1;
    if (py < 0) py = 0;
    if (py >= kHeight) py = kHeight - 1;
    g.cursorOnWidget = false;
    g.cursorWidget = -1;
    g.cursorInTitle = false;
    g.cursorOnClose = false;
    g.cursorX = px;
    g.cursorY = py;
    g.cursorU = (float)px / (float)kWidth;
    g.cursorV = (float)py / (float)kHeight;
    g.cursorLU = g.cursorU;
    g.cursorLV = g.cursorV;
    for (int i = 0; i < 2; ++i) {
        int wx, wy, ww, wh, titleY1;
        widgetGeometry(i, &wx, &wy, &ww, &wh, &titleY1);
        if (px >= wx && px < wx + ww && py >= wy && py < wy + wh) {
            g.cursorOnWidget = true;
            g.cursorWidget = i;
            g.cursorInTitle = py < titleY1;
            g.cursorLU = (float)(px - wx) / (float)ww;
            g.cursorLV = (float)(py - wy) / (float)wh;
            break;
        }
    }
}

// Intersect the head forward ray with all active widget planes; nearest hit picks the dot and its pixel.
void updateShellCursor(bool headValid, const XrPosef& head) {
    g.cursorOnWidget = false;
    g.cursorWidget = -1;
    g.cursorInTitle = false;
    g.cursorOnClose = false;
    // Debug: debug.hzos.xr.cursor=u,v pins the gaze dot on a shell widget at a full-frame UV (0..1).
    char forced[PROP_VALUE_MAX] = "";
    if (__system_property_get("debug.hzos.xr.cursor", forced) > 0) {
        float u = 0.5f, v = 0.5f;
        if (sscanf(forced, "%f,%f", &u, &v) >= 1) {
            if (u < 0.0f) u = 0.0f;
            if (u > 1.0f) u = 1.0f;
            if (v < 0.0f) v = 0.0f;
            if (v > 1.0f) v = 1.0f;
            setCursorFromPixel(static_cast<int>(lroundf(u * kWidth)), static_cast<int>(lroundf(v * kHeight)));
        }
        return;
    }
    // Debug: debug.hzos.xr.app_cursor=slot,u,v pins the gaze dot on an app window frame (uv 0..1).
    if (__system_property_get("debug.hzos.xr.app_cursor", forced) > 0) {
        int slot = 0;
        float u = 0.5f, v = 0.5f;
        if (sscanf(forced, "%d,%f,%f", &slot, &u, &v) >= 2 && slot >= 0 && slot < kMaxApps &&
            g.apps[slot].active) {
            if (u < 0.0f) u = 0.0f;
            if (u > 1.0f) u = 1.0f;
            if (v < 0.0f) v = 0.0f;
            if (v > 1.0f) v = 1.0f;
            g.cursorOnWidget = true;
            g.cursorWidget = 2 + slot;
            g.cursorU = u;
            g.cursorV = v;
            g.cursorLU = u;
            g.cursorLV = v;
            g.cursorX = static_cast<int>(lroundf(u * kAppFrameW));
            g.cursorY = static_cast<int>(lroundf(v * kAppFrameH));
            if (g.cursorX >= kAppFrameW) g.cursorX = kAppFrameW - 1;
            if (g.cursorY >= kAppFrameH) g.cursorY = kAppFrameH - 1;
            g.cursorInTitle = g.cursorY < kAppTitleH;
            g.cursorOnClose = g.cursorInTitle && g.cursorX >= kAppFrameW - kAppCloseZonePx;
        }
        return;
    }
    if (!headValid) return;
    float ox, oy, oz, dx, dy, dz;
    headRay(head, &ox, &oy, &oz, &dx, &dy, &dz);
    int best = -1;
    float bestT = 1e9f, bestU = 0.0f, bestV = 0.0f;
    for (int i = 0; i < kWidgetCount; ++i) {
        const Widget& wdg = g.widgets[i];
        if (!wdg.active) continue;
        float nx, ny, nz, rx, ry, rz, ux, uy, uz;
        rotateVec(wdg.pose.orientation, 0.0f, 0.0f, 1.0f, &nx, &ny, &nz);
        rotateVec(wdg.pose.orientation, 1.0f, 0.0f, 0.0f, &rx, &ry, &rz);
        rotateVec(wdg.pose.orientation, 0.0f, 1.0f, 0.0f, &ux, &uy, &uz);
        const float denom = nx * dx + ny * dy + nz * dz;
        if (fabsf(denom) < 1e-4f) continue;
        const float cx = wdg.pose.position.x, cy = wdg.pose.position.y, cz = wdg.pose.position.z;
        const float t = (nx * (cx - ox) + ny * (cy - oy) + nz * (cz - oz)) / denom;
        if (t <= 0.05f || t >= bestT) continue;
        const float hx = ox + dx * t, hy = oy + dy * t, hz = oz + dz * t;
        const float vx = hx - cx, vy = hy - cy, vz = hz - cz;
        const float lx = vx * rx + vy * ry + vz * rz;
        const float ly = vx * ux + vy * uy + vz * uz;
        const float halfW = wdg.widthM * 0.5f, halfH = wdg.heightM * 0.5f;
        if (lx < -halfW || lx > halfW || ly < -halfH || ly > halfH) continue;
        best = i;
        bestT = t;
        bestU = 0.5f + lx / (2.0f * halfW);
        bestV = 0.5f - ly / (2.0f * halfH);
    }
    if (best < 0) return;
    g.cursorOnWidget = true;
    g.cursorWidget = best;
    g.cursorLU = bestU;
    g.cursorLV = bestV;
    if (best < 2) {
        int wx, wy, ww, wh, titleY1;
        widgetGeometry(best, &wx, &wy, &ww, &wh, &titleY1);
        int px = static_cast<int>(lroundf(wx + bestU * ww));
        int py = static_cast<int>(lroundf(wy + bestV * wh));
        if (px < 0) px = 0;
        if (px >= kWidth) px = kWidth - 1;
        if (py < 0) py = 0;
        if (py >= kHeight) py = kHeight - 1;
        g.cursorX = px;
        g.cursorY = py;
        g.cursorU = (float)px / (float)kWidth;
        g.cursorV = (float)py / (float)kHeight;
        g.cursorInTitle = py < titleY1;
    } else {
        int px = static_cast<int>(lroundf(bestU * kAppFrameW));
        int py = static_cast<int>(lroundf(bestV * kAppFrameH));
        if (px < 0) px = 0;
        if (px >= kAppFrameW) px = kAppFrameW - 1;
        if (py < 0) py = 0;
        if (py >= kAppFrameH) py = kAppFrameH - 1;
        g.cursorX = px;
        g.cursorY = py;
        g.cursorU = bestU;
        g.cursorV = bestV;
        g.cursorInTitle = py < kAppTitleH;
        g.cursorOnClose = g.cursorInTitle && px >= kAppFrameW - kAppCloseZonePx;
    }
}

// Grab a widget by its title strip: the grabbed local point follows the gaze ray in the widget's plane.
void beginDrag(int widget) {
    g.dragWidget = widget;
    g.dragGrabX = (g.cursorLU - 0.5f) * g.widgets[widget].widthM;
    g.dragGrabY = (0.5f - g.cursorLV) * g.widgets[widget].heightM;
    g.dragStartCenter = g.widgets[widget].pose.position;
    LOGI("grab %s (offset %.2f, %.2f m from centre)",
         widget == 0 ? "v71 shell" : (widget == 1 ? "dock" : "app window"), g.dragGrabX, g.dragGrabY);
}

void updateDrag(bool headValid, const XrPosef& head) {
    if (g.dragWidget < 0 || !headValid) return;
    Widget& wdg = g.widgets[g.dragWidget];
    float ox, oy, oz, dx, dy, dz;
    headRay(head, &ox, &oy, &oz, &dx, &dy, &dz);
    float nx, ny, nz, rx, ry, rz, ux, uy, uz;
    rotateVec(wdg.pose.orientation, 0.0f, 0.0f, 1.0f, &nx, &ny, &nz);
    rotateVec(wdg.pose.orientation, 1.0f, 0.0f, 0.0f, &rx, &ry, &rz);
    rotateVec(wdg.pose.orientation, 0.0f, 1.0f, 0.0f, &ux, &uy, &uz);
    const float denom = nx * dx + ny * dy + nz * dz;
    if (fabsf(denom) < 0.08f) return;
    const float cx = wdg.pose.position.x, cy = wdg.pose.position.y, cz = wdg.pose.position.z;
    const float t = (nx * (cx - ox) + ny * (cy - oy) + nz * (cz - oz)) / denom;
    if (t <= 0.05f) return;
    const float hx = ox + dx * t, hy = oy + dy * t, hz = oz + dz * t;
    // Centre that puts the grabbed local point (right*Gx + up*Gy) under the gaze ray.
    const float dcx = hx - rx * g.dragGrabX - ux * g.dragGrabY;
    const float dcy = hy - ry * g.dragGrabX - uy * g.dragGrabY;
    const float dcz = hz - rz * g.dragGrabX - uz * g.dragGrabY;
    const float mvx = dcx - g.dragStartCenter.x, mvy = dcy - g.dragStartCenter.y, mvz = dcz - g.dragStartCenter.z;
    float alongR = mvx * rx + mvy * ry + mvz * rz;
    float alongU = mvx * ux + mvy * uy + mvz * uz;
    if (alongR > 1.6f) alongR = 1.6f;
    if (alongR < -1.6f) alongR = -1.6f;
    if (alongU > 1.2f) alongU = 1.2f;
    if (alongU < -1.2f) alongU = -1.2f;
    wdg.pose.position = {g.dragStartCenter.x + rx * alongR + ux * alongU,
                         g.dragStartCenter.y + ry * alongR + uy * alongU,
                         g.dragStartCenter.z + rz * alongR + uz * alongU};
}

// Volume Down: down -> touch DOWN (held = press-and-hold, gaze motion drags), up -> touch UP (a tap when
// pressed and released quickly, two taps in quick succession are a double click). On a widget's title
// strip, holding Volume Down grabs that widget and moves it in XR with the gaze instead of sending a touch.
// On an app window's title bar, a press on the X close button closes the app window.
void processShellPointer() {
    const bool wantDown = g.keyDownPending;
    const bool wantUp = g.keyUpPending;
    if (wantDown) g.keyDownPending = false;
    if (wantUp) g.keyUpPending = false;
    if (g.dragWidget >= 0) {
        if (wantUp) {
            LOGI("drop %s", g.dragWidget == 0 ? "v71 shell" : (g.dragWidget == 1 ? "dock" : "app window"));
            g.dragWidget = -1;
        }
        return;
    }
    if (!g.pointerDown) {
        if (wantDown && g.cursorOnWidget) {
            if (g.cursorInTitle) {
                if (g.cursorOnClose && g.cursorWidget >= 2) {
                    requestCloseApp(g.cursorWidget - 2);
                    return;
                }
                beginDrag(g.cursorWidget);
                if (wantUp) g.dragWidget = -1;
                return;
            }
            g.pointerDown = true;
            g.pointerWidget = g.cursorWidget;
            if (g.cursorWidget >= 2) {
                g.pointerX = g.lastSentX = g.cursorX;
                g.pointerY = g.lastSentY = g.cursorY - kAppTitleH;
                sendAppPointer(g.cursorWidget - 2, kPointerDown, g.pointerX, g.pointerY);
                if (wantUp) {
                    g.pointerDown = false;
                    sendAppPointer(g.cursorWidget - 2, kPointerUp, g.pointerX, g.pointerY);
                }
            } else {
                g.pointerX = g.lastSentX = g.cursorX;
                g.pointerY = g.lastSentY = g.cursorY;
                sendShellPointer(kPointerDown, g.pointerX, g.pointerY);
                if (wantUp) {
                    g.pointerDown = false;
                    sendShellPointer(kPointerUp, g.pointerX, g.pointerY);
                }
            }
        }
        return;
    }
    if (g.pointerWidget >= 2) {
        const int slot = g.pointerWidget - 2;
        if (g.cursorOnWidget && g.cursorWidget == g.pointerWidget && !g.cursorInTitle) {
            const int nx = g.cursorX, ny = g.cursorY - kAppTitleH;
            if (nx != g.lastSentX || ny != g.lastSentY) {
                g.pointerX = g.lastSentX = nx;
                g.pointerY = g.lastSentY = ny;
                sendAppPointer(slot, kPointerMove, nx, ny);
            }
        }
        if (wantUp) {
            g.pointerDown = false;
            sendAppPointer(slot, kPointerUp, g.pointerX, g.pointerY);
        }
        return;
    }
    if (g.cursorOnWidget) {
        g.pointerX = g.cursorX;
        g.pointerY = g.cursorY;
        if (g.pointerX != g.lastSentX || g.pointerY != g.lastSentY) {
            g.lastSentX = g.pointerX;
            g.lastSentY = g.pointerY;
            sendShellPointer(kPointerMove, g.pointerX, g.pointerY);
        }
    }
    if (wantUp) {
        g.pointerDown = false;
        sendShellPointer(kPointerUp, g.pointerX, g.pointerY);
    }
}

// Shell mode: update the HZOS shell texture and each app window's SurfaceTexture, then render every active
// widget into its own GL swapchain (shell panel/dock via shellProgram, app windows via appProgram).
bool drawShell(long frame) {
    if (!g.shellTexture || !g.updateTexImage) return false;
    g.shellEnv->CallVoidMethod(g.shellTexture, g.updateTexImage);
    if (g.shellEnv->ExceptionCheck()) {
        g.shellEnv->ExceptionDescribe();
        g.shellEnv->ExceptionClear();
    }
    static auto acquire = XR(xrAcquireSwapchainImage);
    static auto waitImage = XR(xrWaitSwapchainImage);
    static auto release = XR(xrReleaseSwapchainImage);
    auto drawQuad = [&]() {
        glBindBuffer(GL_ARRAY_BUFFER, g.shellVbo);
        glEnableVertexAttribArray(0);
        glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 4 * sizeof(float), reinterpret_cast<void*>(0));
        glEnableVertexAttribArray(1);
        glVertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, 4 * sizeof(float), reinterpret_cast<void*>(2 * sizeof(float)));
        glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
        glDisableVertexAttribArray(0);
        glDisableVertexAttribArray(1);
    };
    // Shell widgets: 0 = v71 shell panel, 1 = detached dock.
    for (int w = 0; w < 2; ++w) {
        int rx, ry, rw, rh, titleY1;
        widgetGeometry(w, &rx, &ry, &rw, &rh, &titleY1);
        uint32_t image = 0;
        XrSwapchainImageWaitInfo wait{XR_TYPE_SWAPCHAIN_IMAGE_WAIT_INFO, nullptr, XR_INFINITE_DURATION};
        if (XR_FAILED(acquire(g.swapchain[w], nullptr, &image)) || XR_FAILED(waitImage(g.swapchain[w], &wait))) {
            LOGE("shell swapchain %d acquire failed", w);
            return false;
        }
        glBindFramebuffer(GL_FRAMEBUFFER, g.framebuffer[w]);
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, g.images[w][image].image, 0);
        glViewport(0, 0, rw, rh);
        glDisable(GL_SCISSOR_TEST);
        glDisable(GL_BLEND);
        glDisable(GL_DEPTH_TEST);
        glUseProgram(g.shellProgram);
        glActiveTexture(GL_TEXTURE0);
        glBindTexture(GL_TEXTURE_EXTERNAL_OES, g.shellTex);
        glUniform1i(g.shellSample, 0);
        glUniform4f(g.shellSrcRectUniform, (float)rx / (float)kWidth, (float)ry / (float)kHeight,
                    (float)rw / (float)kWidth, (float)rh / (float)kHeight);
        glUniform2f(g.shellWidgetSizeUniform, (float)rw, (float)rh);
        glUniform1f(g.shellCornerUniform, w == 0 ? kPanelCornerPx : kDockCornerPx);
        glUniform2f(g.shellCursorUniform, g.cursorU, g.cursorV);
        glUniform1f(g.shellCursorOnUniform, (g.cursorOnWidget && g.cursorWidget == w) ? 1.0f : 0.0f);
        glUniform1f(g.shellCursorPressedUniform, (g.pointerDown || g.dragWidget >= 0) ? 1.0f : 0.0f);
        glUniform1f(g.shellDragUniform, g.dragWidget == 0 ? 1.0f : (g.dragWidget == 1 ? 2.0f : 0.0f));
        drawQuad();
        if (frame % 300 == 0) {
            unsigned char pixels[64 * 4];
            glReadPixels(64, rh / 2, 64, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
            unsigned sum = 0, peak = 0;
            for (unsigned char value : pixels) {
                sum += value;
                if (value > peak) peak = value;
            }
            LOGI("shell frame %ld widget %d: %dx%d image %u sample mean=%.1f pixels_max=%u glError=%#x", frame, w, rw,
                 rh, image, sum / static_cast<float>(sizeof(pixels)), peak, glGetError());
            char dump[PROP_VALUE_MAX] = "";
            if (frame == 300 && __system_property_get("debug.hzos.xr.shell_dump", dump) > 0 && dump[0] == '1') {
                unsigned char* buffer = static_cast<unsigned char*>(malloc((size_t)rw * rh * 4));
                if (buffer) {
                    glReadPixels(0, 0, rw, rh, GL_RGBA, GL_UNSIGNED_BYTE, buffer);
                    const char* path = w == 0
                        ? "/data/user/0/com.hzos.flatxr/cache/flatxr_shell_panel.rgba"
                        : "/data/user/0/com.hzos.flatxr/cache/flatxr_shell_dock.rgba";
                    FILE* file = fopen(path, "wb");
                    if (file) {
                        fwrite(buffer, 1, (size_t)rw * rh * 4, file);
                        fclose(file);
                        LOGI("shell widget %d (%dx%d) dumped to %s", w, rw, rh, path);
                    } else {
                        LOGE("shell widget dump failed: %s", strerror(errno));
                    }
                    free(buffer);
                }
            }
        }
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        glFlush();
        release(g.swapchain[w], nullptr);
    }
    // App windows: own SurfaceTexture + swapchain, title bar/close button drawn by appProgram.
    for (int i = 0; i < kMaxApps; ++i) {
        AppSlot& slot = g.apps[i];
        if (!slot.active || !slot.texture) continue;
        const int w = 2 + i;
        g.shellEnv->CallVoidMethod(slot.texture, g.updateTexImage);
        if (g.shellEnv->ExceptionCheck()) {
            g.shellEnv->ExceptionDescribe();
            g.shellEnv->ExceptionClear();
        }
        uint32_t image = 0;
        XrSwapchainImageWaitInfo wait{XR_TYPE_SWAPCHAIN_IMAGE_WAIT_INFO, nullptr, XR_INFINITE_DURATION};
        if (XR_FAILED(acquire(g.swapchain[w], nullptr, &image)) || XR_FAILED(waitImage(g.swapchain[w], &wait))) {
            LOGE("app window %d swapchain acquire failed", i);
            continue;
        }
        glBindFramebuffer(GL_FRAMEBUFFER, g.framebuffer[w]);
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, g.images[w][image].image, 0);
        glViewport(0, 0, kAppFrameW, kAppFrameH);
        glDisable(GL_SCISSOR_TEST);
        glDisable(GL_BLEND);
        glDisable(GL_DEPTH_TEST);
        glUseProgram(g.appProgram);
        glActiveTexture(GL_TEXTURE0);
        glBindTexture(GL_TEXTURE_EXTERNAL_OES, slot.tex);
        glUniform1i(g.appSample, 0);
        glUniform2f(g.appWidgetSizeUniform, (float)kAppFrameW, (float)kAppFrameH);
        glUniform2f(g.appCursorUniform, g.cursorLU, g.cursorLV);
        glUniform1f(g.appCursorOnUniform, (g.cursorOnWidget && g.cursorWidget == w) ? 1.0f : 0.0f);
        glUniform1f(g.appPressedUniform, (g.pointerDown || g.dragWidget >= 0) ? 1.0f : 0.0f);
        glUniform1f(g.appCloseHoverUniform, (g.cursorWidget == w && g.cursorOnClose) ? 1.0f : 0.0f);
        glUniform1f(g.appDraggingUniform, g.dragWidget == w ? 1.0f : 0.0f);
        drawQuad();
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
        glFlush();
        release(g.swapchain[w], nullptr);
    }
    return true;
}

void pollEvents() {
    static auto poll = XR(xrPollEvent);
    XrEventDataBuffer event{XR_TYPE_EVENT_DATA_BUFFER};
    while (poll(g.instance, &event) == XR_SUCCESS) {
        if (event.type == XR_TYPE_EVENT_DATA_SESSION_STATE_CHANGED) {
            auto state = reinterpret_cast<XrEventDataSessionStateChanged*>(&event)->state;
            LOGI("session state %d (1 idle 2 ready 3 synchronized 4 visible 5 focused 6 stopping)", state);
            if (state == XR_SESSION_STATE_READY) {
                XrSessionBeginInfo begin{XR_TYPE_SESSION_BEGIN_INFO};
                begin.primaryViewConfigurationType = XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO;
                g.begun = check(XR(xrBeginSession)(g.session, &begin), "xrBeginSession");
            } else if (state == XR_SESSION_STATE_STOPPING) {
                check(XR(xrEndSession)(g.session), "xrEndSession");
                g.begun = false;
            } else if (state == XR_SESSION_STATE_EXITING || state == XR_SESSION_STATE_LOSS_PENDING) {
                g.stop = true;
            }
        } else {
            LOGI("event type %d", event.type);
        }
        event = {XR_TYPE_EVENT_DATA_BUFFER};
    }
}

bool renderFrame(long frame, JNIEnv* env) {
    static auto waitFrame = XR(xrWaitFrame);
    static auto beginFrame = XR(xrBeginFrame);
    static auto endFrame = XR(xrEndFrame);
    static auto acquire = XR(xrAcquireSwapchainImage);
    static auto waitImage = XR(xrWaitSwapchainImage);
    static auto release = XR(xrReleaseSwapchainImage);

    XrFrameState state{XR_TYPE_FRAME_STATE};
    XrResult result = waitFrame(g.session, nullptr, &state);
    if (XR_SUCCEEDED(result)) result = beginFrame(g.session, nullptr);
    if (XR_FAILED(result)) return check(result, "xrWaitFrame/xrBeginFrame");
    if (g.shell) {
        // Pick up app windows opened/closed from the UI thread before hit-testing this frame's gaze ray.
        syncAppSlots(env);
        // Head pose in LOCAL, every frame: anchors the panel on the first valid pose and drives the gaze dot.
        static auto locateHead = XR(xrLocateSpace);
        XrSpaceLocation head{XR_TYPE_SPACE_LOCATION};
        const XrSpaceLocationFlags kPoseValid =
            XR_SPACE_LOCATION_ORIENTATION_VALID_BIT | XR_SPACE_LOCATION_POSITION_VALID_BIT;
        const bool headValid = locateHead &&
            XR_SUCCEEDED(locateHead(g.headSpace, g.view, state.predictedDisplayTime, &head)) &&
            (head.locationFlags & kPoseValid) == kPoseValid;
        if (headValid && !g.shellAnchored) {
            // This runtime's LOCAL space is not reset per session, so the widgets are not put at fixed LOCAL
            // spots. Anchor them on the first *roughly level* head pose: a headset resting face-down/up has a
            // nearly vertical forward vector whose yaw is noise. Once the wearer looks ahead, face both
            // widgets upright 1.8 m ahead at their yaw: panel slightly above eye level, dock below it. Both
            // can be grabbed by their title strip afterwards and moved in XR.
            const float x = head.pose.orientation.x, y = head.pose.orientation.y, z = head.pose.orientation.z,
                        w = head.pose.orientation.w;
            const float forwardX = -2.0f * (x * z + w * y);
            const float forwardY = 2.0f * (w * x - y * z);
            const float forwardZ = 2.0f * (x * x + y * y) - 1.0f;
            if (fabsf(forwardY) < 0.65f) {
                const float yaw = atan2f(-forwardX, -forwardZ);
                const float fx = -sinf(yaw), fz = -cosf(yaw);
                const XrQuaternionf yawQ{0.0f, sinf(yaw * 0.5f), 0.0f, cosf(yaw * 0.5f)};
                const float pitchHalf = -kDockTiltDeg * 0.5f * 3.14159265f / 180.0f;
                const XrQuaternionf pitchQ{sinf(pitchHalf), 0.0f, 0.0f, cosf(pitchHalf)};
                const XrVector3f headPos = head.pose.position;
                g.widgets[0].pose.orientation = yawQ;
                g.widgets[0].widthM = kPanelWidthM;
                g.widgets[0].heightM = kPanelHeightM;
                g.widgets[0].pose.position = {headPos.x + fx * kPanelDistanceM, headPos.y + 0.02f,
                                              headPos.z + fz * kPanelDistanceM};
                // Detached dock: below eye level, closer, pitched up toward the eyes.
                g.widgets[1].pose.orientation = qmul(yawQ, pitchQ);
                g.widgets[1].widthM = kDockWidthM;
                g.widgets[1].heightM = kDockHeightM;
                g.widgets[1].pose.position = {headPos.x + fx * kDockDistanceM, headPos.y - kDockBelowEyesM,
                                              headPos.z + fz * kDockDistanceM};
                g.environmentPose.orientation = yawQ;
                g.environmentPose.position = headPos;
                g.shellAnchored = true;
                LOGI("XR shell anchored: panel pos=(%.3f, %.3f, %.3f) dock pos=(%.3f, %.3f, %.3f) yaw=%.1f deg",
                     g.widgets[0].pose.position.x, g.widgets[0].pose.position.y, g.widgets[0].pose.position.z,
                     g.widgets[1].pose.position.x, g.widgets[1].pose.position.y, g.widgets[1].pose.position.z,
                     yaw * 57.29578f);
                LOGI("environment underlay anchored in LOCAL at initial head yaw %.1f deg", yaw * 57.29578f);
            }
        }
        if (g.dragWidget >= 0) updateDrag(headValid, head.pose);
        updateShellCursor(headValid, head.pose);
        processShellPointer();
    }
    XrCompositionLayerProjectionView environmentProjectionViews[kEnvironmentEyeCount] = {};
    XrCompositionLayerProjection environmentProjection{XR_TYPE_COMPOSITION_LAYER_PROJECTION};
    bool haveEnvironmentProjection = false;
    if (state.shouldRender) {
        if (g.shell) {
            if (!drawShell(frame)) return false;
            if (g.environmentReady && !g.environmentUsesEquirect) {
                haveEnvironmentProjection = drawEnvironmentProjection(state.predictedDisplayTime,
                                                                        environmentProjectionViews);
                if (haveEnvironmentProjection) {
                    environmentProjection.space = g.view;
                    environmentProjection.viewCount = kEnvironmentEyeCount;
                    environmentProjection.views = environmentProjectionViews;
                }
            }
        } else if (!g.desktop) {
            uint32_t image = 0;
            XrSwapchainImageWaitInfo wait{XR_TYPE_SWAPCHAIN_IMAGE_WAIT_INFO, nullptr, XR_INFINITE_DURATION};
            if (XR_SUCCEEDED(acquire(g.swapchain[0], nullptr, &image)) &&
                XR_SUCCEEDED(waitImage(g.swapchain[0], &wait))) {
                drawTestCard(image, frame);
                release(g.swapchain[0], nullptr);
            }
        }
    }
    // One quad in VIEW space (default / desktop). In world mode the same test card is shown on three quads at
    // different positions, depths and yaw angles in LOCAL space: moving the head gives true stereo parallax.
    XrCompositionLayerQuad quads[kWidgetCount] = {};
    for (int i = 0; i < kWidgetCount; ++i) quads[i].type = XR_TYPE_COMPOSITION_LAYER_QUAD;
    int quadCount = 1;
    if (g.shell) {
        // HZOS XR Shell window manager: every active widget (shell panel, dock, app windows) is its own
        // world-locked quad with its own swapchain (full imageRect: the runtime ignores imageRect.offset).
        quadCount = 0;
        for (int i = 0; i < kWidgetCount; ++i) {
            if (!g.widgets[i].active) continue;
            int rw, rh;
            if (i < 2) {
                int rx, ry, ty;
                widgetGeometry(i, &rx, &ry, &rw, &rh, &ty);
            } else {
                rw = kAppFrameW;
                rh = kAppFrameH;
            }
            XrCompositionLayerQuad& q = quads[quadCount++];
            q.space = g.view;
            q.eyeVisibility = XR_EYE_VISIBILITY_BOTH;
            q.subImage.swapchain = g.swapchain[i];
            q.subImage.imageRect.offset = {0, 0};
            q.subImage.imageRect.extent = {rw, rh};
            q.pose = g.widgets[i].pose;
            q.size = {g.widgets[i].widthM, g.widgets[i].heightM};
        }
    } else if (g.world && !g.desktop) {
        struct Placement { float x, y, z, yawDeg, w, h; };
        const Placement places[3] = {
            {0.0f, 0.0f, -2.4f, 0.0f, 2.4f, 1.35f},     // straight ahead, 2.4 m
            {-1.5f, 0.25f, -1.7f, 38.0f, 1.3f, 0.73f},  // left, closer, turned toward the viewer
            {1.8f, -0.25f, -3.2f, -32.0f, 1.8f, 1.01f}, // right, farther, turned toward the viewer
        };
        quadCount = 3;
        for (int i = 0; i < 3; ++i) {
            float half = places[i].yawDeg * 0.5f * 3.14159265f / 180.0f;
            quads[i].space = g.view;
            quads[i].eyeVisibility = XR_EYE_VISIBILITY_BOTH;
            quads[i].subImage.swapchain = g.swapchain[0];
            quads[i].subImage.imageRect.extent = {kWidth, kHeight};
            quads[i].pose.position = {places[i].x, places[i].y, places[i].z};
            quads[i].pose.orientation = {0.0f, sinf(half), 0.0f, cosf(half)};
            quads[i].size = {places[i].w, places[i].h};
        }
    } else {
        quads[0].space = g.view;
        quads[0].eyeVisibility = XR_EYE_VISIBILITY_BOTH;
        quads[0].subImage.swapchain = g.swapchain[0];
        quads[0].subImage.imageRect.extent = {kWidth, kHeight};
        quads[0].pose.orientation.w = 1;
        quads[0].pose.position.z = -2;
        quads[0].size = {2.4f, 1.35f};
    }
    const XrCompositionLayerBaseHeader* layers[kWidgetCount + 1] = {};
    uint32_t layerCount = 0;
    XrCompositionLayerEquirectKHR environmentEquirect{XR_TYPE_COMPOSITION_LAYER_EQUIRECT_KHR};
    if (state.shouldRender && g.environmentReady && g.environmentUsesEquirect) {
        environmentEquirect.space = g.view;
        environmentEquirect.eyeVisibility = XR_EYE_VISIBILITY_BOTH;
        environmentEquirect.subImage.swapchain = g.environmentEquirectSwapchain;
        environmentEquirect.subImage.imageRect.offset = {0, 0};
        environmentEquirect.subImage.imageRect.extent = {g.environmentWidth, g.environmentHeight};
        environmentEquirect.pose = g.environmentPose;
        environmentEquirect.radius = 0.0f;
        environmentEquirect.scale = {1.0f, 1.0f};
        environmentEquirect.bias = {0.0f, 0.0f};
        layers[layerCount++] = reinterpret_cast<XrCompositionLayerBaseHeader*>(&environmentEquirect);
    } else if (state.shouldRender && haveEnvironmentProjection) {
        layers[layerCount++] = reinterpret_cast<XrCompositionLayerBaseHeader*>(&environmentProjection);
    }
    for (int i = 0; i < quadCount; ++i) {
        quads[i].layerFlags |= XR_COMPOSITION_LAYER_BLEND_TEXTURE_SOURCE_ALPHA_BIT;
        layers[layerCount++] = reinterpret_cast<XrCompositionLayerBaseHeader*>(&quads[i]);
    }
    XrFrameEndInfo end{XR_TYPE_FRAME_END_INFO};
    end.displayTime = state.predictedDisplayTime;
    end.environmentBlendMode = XR_ENVIRONMENT_BLEND_MODE_OPAQUE;
    end.layerCount = state.shouldRender ? layerCount : 0;
    end.layers = layers;
    result = endFrame(g.session, &end);
    if (frame % 300 == 0) {
        LOGI("frame %ld, shouldRender=%d, xrEndFrame=%d, quads=%d environment=%s", frame, state.shouldRender,
             result, quadCount, !g.environmentReady ? "off" : (g.environmentUsesEquirect ? "equirect" : "gles"));
        if (g.shell)
            LOGI("XR shell widgets: panel pos=(%.2f, %.2f, %.2f) size %.2fx%.2f m | dock pos=(%.2f, %.2f, %.2f) size %.2fx%.2f m | quat=(%.3f, %.3f, %.3f, %.3f)",
                 g.widgets[0].pose.position.x, g.widgets[0].pose.position.y, g.widgets[0].pose.position.z,
                 g.widgets[0].widthM, g.widgets[0].heightM,
                 g.widgets[1].pose.position.x, g.widgets[1].pose.position.y, g.widgets[1].pose.position.z,
                 g.widgets[1].widthM, g.widgets[1].heightM,
                 g.widgets[0].pose.orientation.x, g.widgets[0].pose.orientation.y, g.widgets[0].pose.orientation.z,
                 g.widgets[0].pose.orientation.w);
        if (g.world) {
            static auto locate = XR(xrLocateSpace);
            XrSpaceLocation location{XR_TYPE_SPACE_LOCATION};
            XrResult located = locate ? locate(g.headSpace, g.view, state.predictedDisplayTime, &location) : XR_ERROR_FUNCTION_UNSUPPORTED;
            LOGI("head pose in LOCAL: result=%d flags=0x%llx pos=(%.3f, %.3f, %.3f) quat=(%.3f, %.3f, %.3f, %.3f)",
                 located, static_cast<unsigned long long>(location.locationFlags), location.pose.position.x,
                 location.pose.position.y, location.pose.position.z, location.pose.orientation.x,
                 location.pose.orientation.y, location.pose.orientation.z, location.pose.orientation.w);
        }
    }
    return XR_SUCCEEDED(result) || check(result, "xrEndFrame");
}

void* run(void*) {
    JNIEnv* env = nullptr;
    g.vm->AttachCurrentThread(&env, nullptr);
    g.shellEnv = env;
    if (loadRuntime() && createInstance() && createSession(env)) {
        LOGI("waiting for the session to become ready");
        long frame = 0;
        while (!g.stop) {
            pollEvents();
            if (!g.begun)
                usleep(20000);
            else if (!renderFrame(frame++, env))
                break;
        }
    }
    if (g.session) XR(xrDestroySession)(g.session);
    if (g.instance) XR(xrDestroyInstance)(g.instance);
    LOGI("render thread finished");
    g.vm->DetachCurrentThread();
    return nullptr;
}

}  // namespace

extern "C" JNIEXPORT void JNICALL Java_com_hzos_flatxr_FlatXrActivity_nativeShellKeyDown(JNIEnv*, jobject) {
    if (g.shell) g.keyDownPending = true;
}

extern "C" JNIEXPORT void JNICALL Java_com_hzos_flatxr_FlatXrActivity_nativeShellKeyUp(JNIEnv*, jobject) {
    if (g.shell) g.keyUpPending = true;
}

extern "C" JNIEXPORT void JNICALL Java_com_hzos_flatxr_FlatXrActivity_nativeAddAppWindow(
    JNIEnv* env, jobject, jint slot, jobject texture, jint displayId) {
    if (slot < 0 || slot >= kMaxApps || !texture) return;
    AppSlot& app = g.apps[slot];
    app.pendingTexture = env->NewGlobalRef(texture);
    app.pendingDisplayId = displayId;
    app.addPending = true;
    app.removePending = false;
    LOGI("nativeAddAppWindow slot=%d display=%d", slot, displayId);
}

extern "C" JNIEXPORT void JNICALL Java_com_hzos_flatxr_FlatXrActivity_nativeRemoveAppWindow(
    JNIEnv*, jobject, jint slot) {
    if (slot < 0 || slot >= kMaxApps) return;
    g.apps[slot].removePending = true;
    LOGI("nativeRemoveAppWindow slot=%d", slot);
}

extern "C" JNIEXPORT void JNICALL Java_com_hzos_flatxr_FlatXrActivity_nativeSetShellTexture(
    JNIEnv* env, jobject, jobject texture) {
    if (g.shellTexture) env->DeleteGlobalRef(g.shellTexture);
    g.shellTexture = texture ? env->NewGlobalRef(texture) : nullptr;
}

extern "C" JNIEXPORT jboolean JNICALL Java_com_hzos_flatxr_FlatXrActivity_nativeEnvironmentRequested(JNIEnv*, jclass) {
    // Room mode is fully procedural; do not ask the shell to load its optional panorama resource.
    return environmentPropertyEnabled() && !environmentRoomPropertyEnabled() ? JNI_TRUE : JNI_FALSE;
}

extern "C" JNIEXPORT void JNICALL Java_com_hzos_flatxr_FlatXrActivity_nativeSetEnvironment(
    JNIEnv* env, jobject, jintArray pixels, jint width, jint height) {
    if (!pixels || width <= 0 || height <= 0) return;
    const jsize count = env->GetArrayLength(pixels);
    const size_t pixelCount = static_cast<size_t>(width) * static_cast<size_t>(height);
    if (pixelCount != static_cast<size_t>(count) || pixelCount > SIZE_MAX / 4) {
        LOGE("invalid panorama pixels: %dx%d array=%d", width, height, count);
        return;
    }
    uint8_t* rgba = static_cast<uint8_t*>(malloc(pixelCount * 4));
    if (!rgba) {
        LOGE("could not allocate panorama upload buffer (%zu bytes)", pixelCount * 4);
        return;
    }
    jint* argb = env->GetIntArrayElements(pixels, nullptr);
    if (!argb) {
        free(rgba);
        LOGE("could not read panorama pixel array");
        return;
    }
    for (size_t i = 0; i < pixelCount; ++i) {
        const uint32_t pixel = static_cast<uint32_t>(argb[i]);
        const size_t sourceY = i / static_cast<size_t>(width);
        const size_t destination = (static_cast<size_t>(height - 1) - sourceY) * static_cast<size_t>(width)
                                   + i % static_cast<size_t>(width);
        rgba[destination * 4 + 0] = static_cast<uint8_t>((pixel >> 16) & 0xff);
        rgba[destination * 4 + 1] = static_cast<uint8_t>((pixel >> 8) & 0xff);
        rgba[destination * 4 + 2] = static_cast<uint8_t>(pixel & 0xff);
        rgba[destination * 4 + 3] = 0xff;
    }
    env->ReleaseIntArrayElements(pixels, argb, JNI_ABORT);
    free(g.environmentPixels);
    g.environmentPixels = rgba;
    g.environmentWidth = width;
    g.environmentHeight = height;
    LOGI("loaded equirect panorama pixels: %dx%d (%zu bytes)", width, height, pixelCount * 4);
}

extern "C" JNIEXPORT void JNICALL Java_com_hzos_flatxr_FlatXrActivity_nativeStart(JNIEnv* env, jobject activity,
                                                                                 jstring runtime, jboolean desktop,
                                                                                 jboolean world, jboolean shell) {
    if (g.running) return;
    env->GetJavaVM(&g.vm);
    g.activity = env->NewGlobalRef(activity);
    g.desktop = desktop;
    g.shell = shell;
    g.environmentRoomRequested = shell && environmentRoomPropertyEnabled();
    g.environmentRequested = shell && (g.environmentRoomRequested || environmentPropertyEnabled());
    g.environmentPose.position = {0.0f, 0.0f, 0.0f};
    g.environmentPose.orientation = {0.0f, 0.0f, 0.0f, 1.0f};
    g.world = world || shell; // shell mode is always a LOCAL-space (world-locked) panel
    g.shellAnchored = false;
    g.dragWidget = -1;
    g.cursorWidget = -1;
    g.cursorOnWidget = false;
    initWidgetDefaults(g.widgets);
    LOGI("nativeStart desktop=%d world=%d shell=%d", desktop, world, shell);
    if (shell) {
        if (g.environmentRoomRequested)
            LOGI("procedural room underlay requested (debug.luminus.xr.room=1)");
        else if (g.environmentRequested)
            LOGI("panorama underlay requested (debug.hzos.xr.env enabled)");
        else
            LOGI("environment underlay disabled by debug.hzos.xr.env=0 and debug.luminus.xr.room=0");
    }
    const char* path = env->GetStringUTFChars(runtime, nullptr);
    snprintf(g.runtime, sizeof(g.runtime), "%s", path);
    env->ReleaseStringUTFChars(runtime, path);
    g.running = pthread_create(&g.thread, nullptr, run, nullptr) == 0;
}

extern "C" JNIEXPORT void JNICALL Java_com_hzos_flatxr_FlatXrActivity_nativeStop(JNIEnv*, jobject) {
    // The runtime cannot be re-initialised reliably in one process, so a new launch gets a new process.
    g.stop = true;
    if (g.running) pthread_join(g.thread, nullptr);
    _exit(0);
}
