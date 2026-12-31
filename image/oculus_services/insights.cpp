// Stub libinsights.so: only OVR::OS::Insights::isEventInVerification is referenced by libhzos.meta.
extern "C" bool hzos_is_event_in_verification(const void* s)
    asm("_ZN3OVR2OS8Insights21isEventInVerificationERKNSt3__112basic_stringIcNS2_11char_traitsIcEENS2_9allocatorIcEEEE");
extern "C" bool hzos_is_event_in_verification(const void* s) {
    (void)s;
    return false;
}
