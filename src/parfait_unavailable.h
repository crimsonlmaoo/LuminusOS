#ifndef HZOS_HORIZON_PARFAIT_UNAVAILABLE_H
#define HZOS_HORIZON_PARFAIT_UNAVAILABLE_H

#include <binder/BBinder.h>
#include <binder/Parcel.h>
#include <utils/Errors.h>

// Fail-closed placeholder for a future interface-specific adapter. Do not
// publish this class under a vendor.meta.parfait service name: the real
// interface and payload schema have not been established.
class ParfaitUnavailable final : public android::BBinder {
protected:
    android::status_t onTransact(uint32_t code, const android::Parcel&,
                                 android::Parcel*, uint32_t) override;
};

#endif  // HZOS_HORIZON_PARFAIT_UNAVAILABLE_H