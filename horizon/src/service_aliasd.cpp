#include <chrono>
#include <cstddef>
#include <cstdio>
#include <cstdint>
#include <fstream>
#include <sstream>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include <log/log.h>
#include <binder/IBinder.h>
#include <binder/IServiceManager.h>
#include <utils/Errors.h>
#include <utils/String16.h>

namespace {

struct Alias {
    std::string name;
    std::string source;
    std::string descriptor;
};

struct AliasState {
    Alias config;
    android::sp<android::IBinder> registeredBinder;
    bool sourceMissingLogged = false;
    bool descriptorMismatchLogged = false;
    bool conflictLogged = false;
    bool registerErrorLogged = false;
};

bool isOculusName(const std::string& name) {
    return name.compare(0, sizeof("oculus.internal.") - 1,
                        "oculus.internal.") == 0;
}

std::vector<Alias> readAliases(const char* path) {
    std::vector<Alias> aliases;
    std::ifstream input(path);
    if (!input) {
        ALOGE("horizoncompat cannot read alias map: %s", path);
        return aliases;
    }

    std::string line;
    unsigned int lineNumber = 0;
    while (std::getline(input, line)) {
        ++lineNumber;
        std::istringstream row(line);
        std::string name;
        if (!(row >> name) || name[0] == '#') continue;

        Alias alias;
        alias.name = name;
        if (!(row >> alias.source >> alias.descriptor)) {
            ALOGE("horizoncompat invalid alias map line %u", lineNumber);
            continue;
        }
        std::string extra;
        if (row >> extra || alias.name == alias.source ||
            !isOculusName(alias.name) || !isOculusName(alias.source) ||
            !isOculusName(alias.descriptor)) {
            ALOGE("horizoncompat rejected alias map line %u", lineNumber);
            continue;
        }
        aliases.push_back(std::move(alias));
    }
    return aliases;
}

void updateAlias(const android::sp<android::IServiceManager>& manager,
                 AliasState* state) {
    const Alias& alias = state->config;
    const android::sp<android::IBinder> source =
            manager->checkService(android::String16(alias.source.c_str()));
    if (source == nullptr) {
        if (!state->sourceMissingLogged) {
            ALOGW("horizoncompat alias source is unavailable: %s",
                  alias.source.c_str());
            state->sourceMissingLogged = true;
        }
        return;
    }
    state->sourceMissingLogged = false;

    const android::String16 expected(alias.descriptor.c_str());
    if (source->getInterfaceDescriptor() != expected) {
        if (!state->descriptorMismatchLogged) {
            ALOGE("horizoncompat source descriptor mismatch for %s; "
                  "alias %s remains unavailable",
                  alias.source.c_str(), alias.name.c_str());
            state->descriptorMismatchLogged = true;
        }
        return;
    }
    state->descriptorMismatchLogged = false;

    if (state->registeredBinder == source) return;

    const android::String16 aliasName(alias.name.c_str());
    const android::sp<android::IBinder> existing =
            manager->checkService(aliasName);
    if (existing != nullptr && existing != state->registeredBinder &&
        existing != source && existing->isBinderAlive()) {
        if (!state->conflictLogged) {
            ALOGE("horizoncompat alias already belongs to another live binder; "
                  "leaving it untouched: %s", alias.name.c_str());
            state->conflictLogged = true;
        }
        return;
    }

    // Register the actual remote Binder handle. A proxy process would change
    // Binder calling identity and could make clients appear to be system.
    const android::status_t status = manager->addService(aliasName, source, false);
    if (status == android::NO_ERROR) {
        state->registeredBinder = source;
        state->conflictLogged = false;
        state->registerErrorLogged = false;
        ALOGI("horizoncompat registered direct Binder alias %s -> %s",
              alias.name.c_str(), alias.source.c_str());
    } else {
        if (!state->registerErrorLogged) {
            ALOGE("horizoncompat could not register alias %s: %d",
                  alias.name.c_str(), status);
            state->registerErrorLogged = true;
        }
    }
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 2) {
        std::fprintf(stderr,
                     "usage: horizoncompat-aliasd /path/to/service-aliases.conf\n");
        return 64;
    }

    const std::vector<Alias> aliases = readAliases(argv[1]);
    if (aliases.empty()) {
        ALOGI("horizoncompat alias map is empty; no services were published");
    }

    const android::sp<android::IServiceManager> manager =
            android::defaultServiceManager();
    if (manager == nullptr) {
        ALOGE("horizoncompat servicemanager unavailable");
        return 1;
    }

    std::vector<AliasState> states;
    states.reserve(aliases.size());
    for (const Alias& alias : aliases) states.push_back({alias});

    for (;;) {
        for (AliasState& state : states) updateAlias(manager, &state);
        std::this_thread::sleep_for(std::chrono::seconds(2));
    }
}