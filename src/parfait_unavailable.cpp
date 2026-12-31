#include "parfait_unavailable.h"

#include <log/log.h>

android::status_t ParfaitUnavailable::onTransact(
        uint32_t code, const android::Parcel&, android::Parcel*, uint32_t) {
    ALOGE("parfait telemetry is unavailable; refusing transaction %u", code);
    return android::UNKNOWN_TRANSACTION;
}