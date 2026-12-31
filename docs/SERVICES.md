# Horizon service compatibility

HZOS keeps the Quest 2 stock vendor/Horizon service stack as the hardware
implementation and places a narrow AOSP-facing compatibility layer in
system_ext. HorizonCompat observes Binder availability, issues the tracking
power-gate request, and can register explicitly approved direct Binder aliases.
It does not simulate sensors, tracking, camera, or telemetry success.

## Service map

| Service / interface | Publisher | What HZOS needs | How provided in HZOS | Later test indicator |
|---|---|---|---|---|
| servicemanager / android.os.IServiceManager | AOSP init and system server infrastructure | Binder name lookup and registration | AOSP system_ext/platform services; alias daemon uses libbinder | Binder service list and successful service lookups |
| oculus.internal.tracking.ITrackingService/default | Stock /odm/bin/trackingservice | Horizon tracking state and shared-memory clients | Keep the stock publisher, libraries, init rc, labels, and memory mappings | service list, dumpsys tracking, then live pose data when tracking is genuinely active |
| oculus.internal.power.IDomainPowerGate/trackingserver | Stock trackingservice | Request tracking Running/Standby at VR lifecycle boundaries | horizon-power-gate transacts code 1/2 with the observed descriptor argument; no auto-wake loop | Binder result plus dumpsys tracking state transition and logs |
| Controller, hand, face/eye, tracked-object and tracking-environment services under oculus.internal.tracking.* | Stock trackingservice and its helper processes | Horizon apps need the interface-specific streams and APIs | Preserve original service publishers; add only verified same-interface aliases through direct Binder-handle registration | Service presence and matching client API smoke test with actual hardware |
| oculus.internal.tracking.IMemoryBrokerService/default and /native | Stock trackingservice | Shared-memory handles for tracker clients | Stock service and compatible ashmem/Binder behavior | Lookups succeed and authorized client receives valid shared-memory region |
| android.hardware.sensors@2.0::ISensors/default | Stock Oculus sensors HIDL service in ODM | Android SensorService and system sensor consumers | Stock service, HIDL/VINTF manifest, libfmq/EventFlag ABI, sensor devices, and policy | lshal, dumpsys sensorservice, and actual sensor event delivery |
| vendor.oculus.hardware.sensors@1.0::* | Stock Oculus sensors HIDL service | IMU, controller, camera-provider, power-state, and related vendor clients | Keep the stock HIDL interfaces and matching libraries | HIDL service discovery and per-interface client result |
| android.hardware.keymaster@4.1::IKeymasterDevice/default | QTI vendor HIDL service in the inspected 5237196 vendor image | Hardware-backed key operations and attestation input | Preserve stock Keymaster rc/VINTF; prove how Android 14 keystore2 reaches this legacy HIDL HAL | Create a key, inspect AndroidKeyStore hardware classification, and validate a nonce-bound attestation chain |
| android.hardware.gatekeeper@1.0::IGatekeeper/default | QTI vendor HIDL service in the inspected image | Android lockscreen credential verification | Preserve stock Gatekeeper rc/VINTF; apps use Android credential APIs | Verify lockscreen credential and CE unlock through Android APIs |
| android.hardware.security.keymint.IKeyMintDevice/default | Newer AOSP KeyMint client interface | Hardware-backed key creation under keystore2 | Not observed in inspected vendor fragments. Confirm a supported bridge to the stock Keymaster service; never add a no-op publisher | keystore2 reaches real hardware and reports the actual security level |
| Weaver HAL, if present | No Weaver entry observed in inspected vendor manifest/init files | Optional secure credential throttling | Add only if another stock partition or merged manifest declares a real service | Verify actual HAL and lockscreen throttling behavior |
| Camera provider and cameraserver | Stock vendor camera HAL/provider plus AOSP cameraserver | Horizon camera app support | Device/vendor integration owns both sides; HorizonCompat does not proxy image operations | dumpsys media.camera and an authorized camera client stream |
| mrsystemservice | Stock /system_ext/bin/mrsystemservice | System coordination used by the stock VR stack | Preserve its stock binary, rc, libraries, and required policy | Process health and dependent VR service logs |
| calibration_svr, sensorproxy, syncboss and kernel sensor threads | Stock vendor/system services and Quest kernel | Sensor calibration and hardware transport | Device/kernel workstream retains modules, nodes, init triggers, and permissions | Correct service/node presence and actual sensor/tracking operation |
| vendor.meta.parfait.IParfaitProvider/trackingservice and /worldTracking | Stock tracking vendor stack | Optional telemetry paths used by Horizon | Keep the real provider if present. Unknown calls must report unsupported; no fake telemetry values | Only a protocol-aware client with real provider data can establish working telemetry |
| horizoncompat-aliasd and horizoncompat-healthd | HZOS system_ext | Approved name compatibility and clear readiness reporting | Android.bp binaries plus init rc; alias list empty until semantics and labels are verified | Logs show exact source/alias mapping or explicit absence; monitor reports Binder publication changes |

## Boot and integration order

Android init mounts the system, system_ext, vendor, odm, and APEX paths; Binder
drivers and servicemanager are brought up early, with apexd bootstrap in the
same init flow. Stock vendor HALs and Horizon daemons then publish their
interfaces. HorizonCompat starts at post-fs-data, waits for any configured
source service, and apps start after the platform services are available.
Apps should retry transient Binder service absence instead of assuming a
telemetry or hardware operation succeeded.

The device and kernel workstreams own the stock blob inventory and build
integration: product/ODM placement, VINTF, vendor init rc, service_contexts,
linker namespaces, fstab, kernel configs/modules, device nodes, and source
domain policy. The HorizonCompat workstream owns its system_ext binaries,
config, init template, docs, and policy suggestions. The identity workstream
uses Android keystore2, KeyMint, Gatekeeper, and optional Weaver through the
normal platform path.

## Legacy GSI versus HZOS

The upstream diagnostic GSI wrapper used src/wrapper/compat.c to bind a
vendor/platform policy overlay, replace or stage APEX init configuration,
adjust the ODM zygote property, patch selected service rc files, and optionally
preload libmetalogshim.so. src/apex-helper/apex_setup.c addressed flattened
APEX and fstab/linker compatibility. Those temporary binds make a foreign GSI
bootable; they are not how HZOS should package services.

The old GSI also had an EventFlag ABI mismatch with stock binaries. Its sensor
fix mode could disable trackingservice and the sensors HAL to get a quiet
desktop. HZOS needs a matching stock libfmq.so and EventFlag ABI and should
run the real sensor/tracking services. libmetalogshim is a narrow logging
symbol compatibility option, not a substitute service.

The stock vendor image is a read-only source for partition contents and
metadata. Proprietary files belong in local ignored artifact paths and are
integrated only through the device tree's blob extraction/build rules. This
workstream adds no vendor binary or APK.

## Scope and validation status

The Binder client and service shim are platform-buildable C++ sources, but the
shared checkout does not contain the full Android platform tree needed for a
Soong build. The power-gate parcel layout, alias policy labels, exact service
descriptors, vendor linker dependencies, and all hardware behavior remain
unverified until a built and signed ROM is tested later with explicit device
authorization.