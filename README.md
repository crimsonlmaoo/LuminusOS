# HorizonCompat service scaffold

HorizonCompat is a small system_ext layer around the stock Quest 2 vendor
services. It uses the actual tracking/sensor/camera stack where present and
fails visibly when a service, descriptor, or vendor capability is missing. It
does not emulate tracking hardware or publish fake successful HAL results.

## Architecture and boot order

The integration order is:

1. Android init mounts the real system/vendor partitions and starts APEX and
   Binder infrastructure. APEX bootstrap and servicemanager initialization
   overlap in Android init; neither is a service-level substitute for the
   other.
2. The kernel Binder/HwBinder drivers and AOSP servicemanager become available.
3. Stock vendor HALs and Horizon daemons start from their vendor/odm init files.
   On this build the important sensor publisher is the Oculus HIDL sensor HAL;
   trackingservice is an ODM init service.
4. HorizonCompat starts from post-fs-data. The alias daemon waits for a
   configured source service and registers a direct Binder handle under an
   approved alias after checking its exact interface descriptor. The health
   monitor reports service publication state.
5. Horizon apps start and use the stock service names or approved aliases.

horizon-power-gate running|standby is a small command-line client for the
trackingservice power gate. The app/runtime lifecycle should request running
when tracking is needed and standby when it is no longer needed. A failed
transaction is reported as a failure; successful IPC only confirms that the
request was accepted by Binder, not that tracking hardware is awake.

## Stock dependencies

| Dependency | Why it matters |
|---|---|
| trackingservice and libhzos_trackinghost.meta.so | Own tracking state and publish tracking, power-gate, memory broker, controller/hand/face services. HZOS must keep the stock ABI and backing libraries intact. |
| libfmq.so and android.hardware.EventFlag | The stock vendor code uses Fast Message Queue and EventFlag. The legacy GSI notes found an EventFlag ABI mismatch in the base GSI; preserve a matching stock/VNDK implementation in the ROM instead of silently disabling tracking. |
| libmetalogshim.so | The legacy wrapper used this only to map Meta's __android_log_buf_assert into AOSP liblog. Keep it as a compatibility option if an integrated stock binary still imports that symbol; it does not implement Meta services. |
| Oculus sensors HAL | Publishes android.hardware.sensors@2.0::ISensors/default and Oculus sensor/provider interfaces. Preserve its VINTF, init, device-node, and SELinux dependencies. |
| cameraserver and stock camera provider | Horizon camera components need the same camera service/provider chain. The HAL and cameraserver remain the publishers; HorizonCompat does not proxy camera operations. |
| mrsystemservice, calibration, sensor proxy, syncboss | Supporting system and hardware paths used by the stock tracking/sensor stack. Their kernel drivers and nodes are owned by the device/kernel integration. |
| vendor.meta.parfait.* | Stock telemetry provider names exist, but this scaffold does not know their complete transaction schemas. Unknown telemetry must fail closed. |

The legacy src/wrapper/compat.c used bind mounts to patch an APEX init file,
stage policy compatibility fragments, set zygote properties, and optionally
preload metalogshim. One sensor fix mode disabled the sensors HAL,
trackingservice, and Wi-Fi HAL because the GSI libraries could not satisfy the
stock EventFlag ABI. src/apex-helper/apex_setup.c handled flattened APEX and
fstab compatibility for that GSI boot. Those are useful bring-up references,
not the target HZOS service architecture.

In a real HZOS ROM, the device tree/vendor overlay should package the stock
vendor/odm binaries and libraries, VINTF, init files, permissions, fstab, and
SELinux policy as build inputs. HorizonCompat then lives in system_ext and
starts after those partitions and the Binder manager are ready. The legacy GSI
used runtime bind mounts into a foreign system image; HZOS should integrate
declarations and narrowly scoped policy into its own build instead.

## Components

- src/power_gate_client.cpp issues transaction 1 for running or 2 for standby
  to oculus.internal.power.IDomainPowerGate/trackingserver. The request
  includes the observed interface descriptor as a String16 argument. The
  exact Parcel encoding and SELinux access still require device validation.
- src/service_aliasd.cpp reads config/service-aliases.conf. Each mapping is
  alias source expected-interface. It registers the source Binder object directly under the alias, preserving
  caller identity. It refuses missing or mismatched sources and monitors
  publisher restarts. The default
  file is empty because no alias semantics should be guessed.
- src/healthd.cpp logs changes in Binder publication for core tracking
  services. It does not restart services or touch hardware.
- src/parfait_unavailable.* is a fail-closed future stub building block. It
  returns UNKNOWN_TRANSACTION and is deliberately not registered under a
  stock vendor service name.

Android.bp builds the C++ binaries against platform libbinder, libutils, and
liblog in system_ext. The init and config files need to be installed at the
paths named in the rc file. In the full Android tree, add horizon to PRODUCT_SOONG_NAMESPACES and include the C++ binaries plus the
two prebuilt_etc modules in PRODUCT_PACKAGES. Build with m horizon-power-gate
horizoncompat-aliasd horizoncompat-healthd libhorizon-parfait-unavailable.
The SELinux snippets are review fragments only:
merge exact alias service_contexts labels and narrow service-manager/Binder
permissions after checking the stock publisher domains.

## Later test indicators

No service was started or tested on a headset for this scaffold. After a
signed integrated ROM exists, the workstream should verify:

- Binder service list shows the real tracking and power-gate publishers.
- dumpsys tracking and a safe power-gate request show the expected
  standby/running transition; pose data is present only while the real tracker
  is active.
- HIDL lshal and dumpsys sensorservice show the sensors service and actual
  event delivery.
- dumpsys media.camera shows the camera provider and cameraserver path, then
  an authorized camera client can open its supported stream.
- Required system_ext and ODM processes remain healthy after the APEX, linker,
  and service-policy integration.
- Any Parfait adapter returns only real telemetry; the unavailable stub remains
  an explicit error path.