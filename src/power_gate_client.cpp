#include <cstdint>
#include <cstdio>
#include <cstring>

#include <binder/IBinder.h>
#include <binder/IServiceManager.h>
#include <binder/Parcel.h>
#include <utils/Errors.h>
#include <utils/String16.h>

namespace {

constexpr char kServiceName[] =
        "oculus.internal.power.IDomainPowerGate/trackingserver";
constexpr char kInterfaceDescriptor[] =
        "oculus.internal.power.IDomainPowerGate";

int setTrackingState(bool running) {
    const android::sp<android::IServiceManager> manager =
            android::defaultServiceManager();
    if (manager == nullptr) {
        std::fprintf(stderr, "horizon-power-gate: servicemanager unavailable\n");
        return 1;
    }

    const android::sp<android::IBinder> gate =
            manager->checkService(android::String16(kServiceName));
    if (gate == nullptr) {
        std::fprintf(stderr,
                     "horizon-power-gate: %s is not published; no state changed\n",
                     kServiceName);
        return 2;
    }

    android::Parcel request;
    request.markForBinder(gate);
    android::status_t status =
            request.writeInterfaceToken(android::String16(kInterfaceDescriptor));
    if (status == android::NO_ERROR) {
        // The verified stock service-call recipe supplies this String16 value
        // with transaction code 1 (running) or 2 (standby).
        status = request.writeString16(android::String16(kInterfaceDescriptor));
    }
    if (status != android::NO_ERROR) {
        std::fprintf(stderr, "horizon-power-gate: parcel encode failed: %d\n",
                     status);
        return 3;
    }

    const uint32_t code = running ? 1u : 2u;
    status = gate->transact(code, request, nullptr, android::IBinder::FLAG_ONEWAY);
    if (status != android::NO_ERROR) {
        std::fprintf(stderr,
                     "horizon-power-gate: transaction %u failed: %d; "
                     "hardware state is unknown\n",
                     code, status);
        return 4;
    }

    std::fprintf(stderr, "horizon-power-gate: requested %s\n",
                 running ? "running" : "standby");
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 2 ||
        (std::strcmp(argv[1], "running") != 0 &&
         std::strcmp(argv[1], "standby") != 0)) {
        std::fprintf(stderr, "usage: horizon-power-gate running|standby\n");
        return 64;
    }
    return setTrackingState(std::strcmp(argv[1], "running") == 0);
}