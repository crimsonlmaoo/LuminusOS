#include <chrono>
#include <string>
#include <thread>
#include <unordered_map>

#include <log/log.h>
#include <binder/IBinder.h>
#include <binder/IServiceManager.h>
#include <utils/String16.h>

int main() {
    const android::sp<android::IServiceManager> manager =
            android::defaultServiceManager();
    if (manager == nullptr) {
        ALOGE("horizoncompat health monitor: servicemanager unavailable");
        return 1;
    }

    const char* const services[] = {
            "oculus.internal.tracking.ITrackingService/default",
            "oculus.internal.power.IDomainPowerGate/trackingserver",
            "oculus.internal.tracking.IMemoryBrokerService/native",
    };
    std::unordered_map<std::string, bool> previous;
    for (;;) {
        for (const char* name : services) {
            const bool present =
                    manager->checkService(android::String16(name)) != nullptr;
            const auto result = previous.emplace(name, present);
            if (result.second || result.first->second != present) {
                ALOGI("horizoncompat binder health: %s is %s", name,
                      present ? "published" : "unavailable");
                result.first->second = present;
            }
        }
        std::this_thread::sleep_for(std::chrono::seconds(5));
    }
}