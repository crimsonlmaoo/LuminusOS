// Stub libreportstatsevent.so: only telemetry::reportClientAtom is referenced by libhzos.meta.
extern "C" void hzos_report_client_atom(unsigned int atom, const unsigned char* data, unsigned long size)
    asm("_ZN9telemetry16reportClientAtomEjPKhm");
extern "C" void hzos_report_client_atom(unsigned int atom, const unsigned char* data, unsigned long size) {
    (void)atom;
    (void)data;
    (void)size;
}
