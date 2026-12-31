// Preloaded into hzxr_settingsserver only.
//
// On stock, system_server registers each app's preference schema at install time, which fills the
// permissions table. Nothing does that on the GSI, so every key is denied for the runtime and it retries in
// a tight loop. The per-key lookup is answered with read|write (3) here. Who may call at all is still decided
// before it, by checkCallingPermission in xrshim.cpp: root, system and com.oculus.systemdriver.
//
// Device-tested 2026-12-30, two constraints on the replacement SQL, both learned on the headset:
//  1. It must ALWAYS return one row (like the real MAX(permission) aggregate), even unbound.
//     PreferencesVersionManager's V1->V2 PrefStore upgrade steps this same prepared statement unbound and
//     treats anything other than SQLITE_ROW as "Upgrading PrefStore to latest version failed." A replacement
//     such as "SELECT 3 WHERE ? IS NOT NULL ..." returns SQLITE_DONE unbound and broke the upgrade.
//  2. It must still take TWO parameters: the caller binds key and package_uid by index and SQLite fails with
//     SQLITE_RANGE ("column index out of range") if fewer parameters exist. Plain "SELECT 3" has none.
//  3. The permission enum has three values only (Sqlite3PreferencesDb::permissionToString in
//     libpreferencesservice.so): 0 = None, 1 = Read, 2 = Read & Write. It is NOT a bitmask, and 3 is rejected
//     as invalid ("get denied due to lack of permission"). Grant 2.
// The WHERE clause below references both parameters and is always true, so the statement has two bind slots,
// one row, one integer column, value 2 (Read & Write), whatever is bound.
#include <android/log.h>
#include <dlfcn.h>
#include <string.h>

struct sqlite3;
struct sqlite3_stmt;

static const char kLookup[] = "SELECT MAX(permission) FROM permissions WHERE key = ? AND package_uid = ?";
static const char kGrant[] = "SELECT 2 WHERE ?1 IS NOT NULL OR ?1 IS NULL OR ?2 IS NOT NULL OR ?2 IS NULL";

static bool shouldOverride(const char* sql, int size) {
    size_t length = size < 0 ? strlen(sql) : strnlen(sql, size);
    return length == sizeof(kLookup) - 1 && !memcmp(sql, kLookup, length);
}

// Each wrapper resolves its own real function once. (Do not share one template static between
// sqlite3_prepare and sqlite3_prepare_v2: their pointer types are identical, so a single cached pointer would
// make whichever was called second run the wrong variant.)
#define PREPARE(name)                                                                                              \
    extern "C" __attribute__((visibility("default"))) int name(sqlite3* db, const char* sql, int size,             \
                                                               sqlite3_stmt** out, const char** tail) {            \
        static auto real = reinterpret_cast<decltype(&name)>(dlsym(RTLD_NEXT, #name));                             \
        if (!real) return 1; /* SQLITE_ERROR */                                                                    \
        if (shouldOverride(sql, size)) {                                                                           \
            static bool logged;                                                                                    \
            if (!logged) __android_log_print(ANDROID_LOG_INFO, "HzosXrPrefs", "per-key permission lookup overridden"); \
            logged = true;                                                                                         \
            sql = kGrant;                                                                                          \
            size = -1;                                                                                             \
        }                                                                                                          \
        return real(db, sql, size, out, tail);                                                                     \
    }
PREPARE(sqlite3_prepare)
PREPARE(sqlite3_prepare_v2)
