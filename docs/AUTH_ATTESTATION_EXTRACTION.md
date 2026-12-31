# Meta authentication and attestation: offline extraction

**Status:** static extraction and source review only, 2026-12-30. No network, ADB, fastboot, headset, or USB activity was used. Stock APKs, certificates, key material, and other proprietary files were not copied into this document or tracked source.

## Findings at a glance

There are three separate security paths that should not be treated as one feature:

1. **Meta account and app session:** Horizon, IdentityManagement, OCMS, UserServer2, and DeviceAuthServer expose account, GraphQL, and device-token functionality. The artifacts show interfaces and endpoint strings, but not a complete, stable login contract or HTTP headers. HZOS has no Meta provider adapter or registered client configuration.
2. **Hardware identity and attestation:** stock Android exposes QTI Keymaster 4.1 and Gatekeeper 1.0. Stock ODM also exposes Meta IAttestation, IDeviceCert, and IDeviceKeyboxInstaller services and QSEE access. Android 14 keystore2 reaching the QTI HIDL Keymaster service through the HZOS GSI remains unproven.
3. **Google Play Integrity:** this is separate from the Meta com.oculus.integrity app and Meta device-attestation interfaces. No Play Integrity or SafetyNet service is present in the inspected v2.10 partition images, and no Google Play services APK was found there. HZOS should not expect a Google verdict without the corresponding Google service and eligibility.

The current identity directory is an honest AndroidKeyStore/OAuth scaffold. Its OAuth helper has no Meta endpoints, does not exchange codes, and does not establish an account session.

## Evidence and scope

- v71 is OTA build 51203760112800150, Android 12. Its selected files are under artifacts/v71-ui/51203760112800150/files/; manifest.json says this is a priority extraction, not a complete APK inventory.
- Current stock v2.10 is OTA build 52371960014100150, Android 14. Its raw images are under artifacts/ota/extracted/q2_52371960014100150/. I inspected selected ext4 image members with 7-Zip streaming to memory. The hashes below were computed over those streamed APK bytes.
- The v71 staged manifest contains 69 entries categorized as APKs in the portion scanned for Android AccountAuthenticator manifest strings. None contained AccountAuthenticator, account-authenticator, or AUTHENTICATE_ACCOUNTS. This does not rule out an authenticator in an omitted package or another partition.
- APK string evidence below is static evidence. A URL or class name in a DEX does not, by itself, prove which call path uses it, what headers are sent, or whether a server accepts the request.

Related design notes: [IDENTITY.md](IDENTITY.md), [SERVICES.md](SERVICES.md), [OOCULUS_SERVICES.md](OOCULUS_SERVICES.md), [VRSHELL_RUNTIME.md](VRSHELL_RUNTIME.md), [V71_UI_EXTRACTION.md](V71_UI_EXTRACTION.md), and [ARCHITECTURE.md](ARCHITECTURE.md).

## Account, device-token, and account-manager findings

| Role | v71 evidence | v2.10 evidence |
|---|---|---|
| Horizon app and account/social client | Package com.oculus.horizon, system_ext/app/Horizon/Horizon.apk, SHA-256 7f1155e0c2a48cd824c4e6edd3d975c2fbe3891cc0a05968257be452a9b8d9cb. Manifest includes android.permission.INTERNET and com.oculus.horizon.auth; components include com.oculus.horizon.fbconnectui.FBConnectActivity and com.facebook.FacebookActivity. DEX strings include FacebookSsoAuthenticatorService, GraphQL operation names, and device-auth token references. | system_ext.img member app/Horizon/Horizon.apk, SHA-256 7bcace2f3450cba45a23dc18b85d4890366f4a0c5ff509fb6b97251b467dfd3a. It is part of the Android 14 current-stock system image. |
| Identity-management service | Package com.oculus.identitymanagement.service, system_ext/priv-app/IdentityManagement/IdentityManagement.apk, SHA-256 3e8f298614ce58b110d4badeb639b5b8e5042b5bae9b8643365391b1404219b0. Manifest names IMSActivity, IdentityManagementService, boot receivers, and uses com.oculus.horizon.auth; its DEX contains an Oculus GraphQL client and identity-management query classes. | system_ext.img member priv-app/IdentityManagement/IdentityManagement.apk, SHA-256 340125c0fd54b518b1a8ea4c6fb2067b7a6bd861d5369f17787a07b3e08bffb0. |
| Device-auth token broker | Package com.oculus.deviceauthserver, system_ext/priv-app/DeviceAuthServer/DeviceAuthServer.apk, SHA-256 b9fb22ab3019a0ef4035f0880e06f4eab3696b4097f80e4d058d7471344813f7. Manifest exports single-user, direct-boot-aware .DeviceAuthService with action GET_TOKEN and no explicit android:permission attribute; it declares com.oculus.deviceauthservice.NEW_TOKEN_AVAILABLE as a protected broadcast. DEX also contains AppIdentity and expected certificate-hash trust-boundary classes, so exported does not mean open access. DEX strings include com.oculus.aidl.IDeviceAuthService, DeviceAuthStore, DeviceAuthenticator, DeviceChallengeFetcher, DeviceToken, and DEVICE_AUTH_SERVICE_ACCESS_TOKEN, DEVICE_AUTH_SERVICE_APP_ID, and DEVICE_AUTH_SERVICE_CLIENT_TOKEN. | system_ext.img member priv-app/DeviceAuthServer/DeviceAuthServer.apk, SHA-256 f46ded1c4b93207b282bcbdc6a628b40c445a86e76c9ccb03cc310ee82c1f8e4. Its DEX also contains remote-provisioning and device-certificate code markers described below. |
| Meta permission and account bridge | Package com.oculus.systempermissions, system_ext/priv-app/SystemPermissions/SystemPermissions.apk, SHA-256 fb54b2b355baf48762472fd727691547f7bb9c970fbe332f01bb9919f973cf9c. It requests com.oculus.permission.USE_ACCOUNTS_META, USE_ACCOUNTS_OCULUS, USE_DEVICE_AUTH, and com.oculus.horizon.auth. In com.oculus.os.platform-res.apk, the three USE_* permission declarations have protection level 0x12 (signature plus privileged). | v2.10 contains matching DeviceAuth, IdentityManagement, Integrity, Horizon, OCMS, and UserServer2 packages under system_ext; their presence in the OTA does not mean they are integrated into the Lineage GSI. |
| Content and account-data clients | com.oculus.ocms (OCMS.apk) and com.oculus.userserver2 (UserServer2.apk) are present in the v71 extraction. VRSHELL_RUNTIME.md groups them with Horizon and Presence for content/account state. | system_ext.img contains priv-app/OCMS/OCMS.apk (SHA-256 5ec2bf6c81639b73ce7c2b88d9a21c845259c823cbc1cc3bd0002001c46af146) and priv-app/UserServer2/UserServer2.apk. |
| Meta “Integrity” app | Package com.oculus.integrity, system_ext/priv-app/Integrity/Integrity.apk, SHA-256 4651d3cf0b85a741e4ca8ecf64f6eaa0c1e6f4ce0a4347f78bcd1efaa8c66e2c. Its manifest names Meta permissions, including com.oculus.appsafety.PLATFORM_ATTESTATION; do not confuse this package with Google Play Integrity. | system_ext.img member priv-app/Integrity/Integrity.apk, SHA-256 9724ee755aee018b6cfffc08561515965b64e301071c3c31d93749b112b21a49. |

DeviceAuthServer DEX strings include /login, /register, /remote_provisioning_register, /remote_provisioning_registration_request, endpointHost_, and the template https://%s:%d%s. It also names Android Account and AccountManager APIs. These are concrete signs of device-auth and account integration, but the manifest scan did not find a registered Android AccountAuthenticator in the staged APK set. Therefore the exact Android authenticator package, account type, and complete sign-in sequence are not established by this extraction.

The Horizon DEX contains https://graph.oculus.com/, /graphql, /auth/login, /login_checkpoint_verify, and GraphQL endpoint abstractions. It also contains /oauth2/v4/token and /o/oauth2/revoke strings; their ownership and use by Quest account login were not established. IdentityManagement, OCMS, and UserServer2 contain GraphQL client/query classes and dynamic endpoint identifiers such as ENDPOINT_OCULUS. No complete endpoint-plus-header contract was recovered. Do not use these string fragments as an API specification.

The v71 framework API com.oculus.os.VrAccountManager is documented in VRSHELL_RUNTIME.md alongside com.oculus.os.platform.jar and vros-framework.jar. The inspected app code also references com.oculus.os.DeviceAuth and com.oculus.os.DeviceAuthToken. These are client-facing account/device-auth APIs, not a complete public endpoint specification.

The most supportable model is that Meta’s UI/account clients manage user session and GraphQL operations, while DeviceAuth is a separate device/app token broker with certificate and remote-provisioning operations. The exact order and backend calls are not proven. com.oculus.gatekeeperservice is a Meta app and is not the Android Gatekeeper HAL.

No stock account-token filename under /data/oculus was established. DeviceAuthStore is a concrete class, but its exact backing file path was not confirmed. The known /data/oculus/settings and /data/oculus/preferences directories in [OOCULUS_SERVICES.md](OOCULUS_SERVICES.md) belong to settings/preferences setup, not evidence of an account-token file. OTA images do not contain a user /data or /persist image with per-headset state.

## Runtime and HZXR files checked

The v2.10 runtime evidence in VRSHELL_RUNTIME.md and the raw OTA names /odm/apex/com.meta.xr.apex/priv-app/VrDriver/VrDriver.apk (package com.oculus.systemdriver), system_ext/bin/runtimeipcbroker, and system_ext/lib64/libdeviceid.so, libhzos.meta.so, libossdk.oculus.so, and libruntimeipcservice.so. These support XR/runtime and device-ID plumbing; they are not evidence of a user login endpoint or an Android AccountAuthenticator. The current shell/runtime split and API mismatch are recorded in VRSHELL_RUNTIME.md.

The HZOS-side files xr/runtime/AsyncRuntimeAppFactory.java, SystemServiceHooks.java, RuntimeIpcHelper.java, xr/scripts/hzxr.sh, and tracking/vros/elf_trace.py concern XR service/runtime glue or ELF inspection. The offline source search found no OAuth, account-token, Android key-attestation, or Meta device-auth implementation in those files. artifacts/oculus-services/shim contains libepsclient.so, libhzos_binder_compat.so, libinsights.so, and libreportstatsevent.so; no auth provider is present there.

HZOS TokenVault is separate: [TokenVault.java](../identity/auth/src/org/hzos/identity/TokenVault.java) uses app-private SharedPreferences store hzos_identity_v1, record names, AES-GCM, and AndroidKeyStore alias org.hzos.identity.token-wrap.v1. It does not write /data/oculus, does not provide Meta credentials, and does not prove that the key is hardware-backed. [BrowserOAuthPkceFlow.java](../identity/auth/src/org/hzos/identity/BrowserOAuthPkceFlow.java) stores one PKCE transaction, validates state and redirect, and returns an authorization code and verifier. Provider exchange and session validation are intentionally absent.

## Attestation mechanisms and likely chain

### Directly observed stock implementation

**QTI Android security HALs (vendor):**

- vendor.img:etc/vintf/manifest/android.hardware.keymaster@4.1-service-default-qti.xml declares HIDL android.hardware.keymaster@4.1::IKeymasterDevice/default.
- vendor.img:etc/vintf/manifest.xml declares HIDL android.hardware.gatekeeper@1.0::IGatekeeper/default.
- vendor.img:etc/init/android.hardware.keymaster@4.1-service-qti.rc starts /vendor/bin/hw/android.hardware.keymaster@4.1-service-qti as vendor.keymaster-4-1; android.hardware.gatekeeper@1.0-service-qti.rc starts /vendor/bin/hw/android.hardware.gatekeeper@1.0-service-qti as gatekeeper-1-0.
- The vendor image includes /vendor/bin/qseecomd, libQSEEComAPI.so, libqtikeymaster4.so, libkeymaster4support.so, and Keymaster support libraries. These establish QTI/QSEE components in the image, not successful HZOS key operations.
- The vendor image also contains android.hardware.security.keymint-V1-ndk.so and V3-ndk.so. These are interface libraries. No standard IKeyMintDevice/default service declaration was found in the inspected vendor/ODM manifests. No Weaver declaration or init entry was found in the inspected files; check the complete merged manifest before treating Weaver as absent.

The stock vendor.img:etc/fstab.hollywood specifies file-based encryption for /data (fileencryption=ice:aes-256-cts:v1) and metadata encryption rooted at /metadata/vold/metadata_encryption. Keep the stock-compatible vold/fstab/Keymaster path; an app-level vault does not implement CE storage or lockscreen unlock.

**Meta-specific ODM services:**

- odm.img:etc/vintf/manifest/vendor.oculus.hardware.attestation-service.xml declares AIDL vendor.oculus.hardware.attestation.IAttestation/default. Its init service is /odm/bin/hw/vendor.oculus.hardware.attestation-service.
- Static strings in that binary include attestSecurityInfoWithPayload, QSEECom calls, “Failed to send root of trust to Attestation TZ App,” “We will depend on QSEE APIs to determine the device lock state,” and both keymintGenerateAttestKey and keymasterGenerateAttestKey. The binary imports AIDL KeyMint and HIDL Keymaster client symbols. This is strong evidence of a Meta/QSEE attestation service, but it does not show a KeyMint HAL publisher or prove that the service succeeds on the GSI.
- odm.img:etc/vintf/manifest/vendor.oculus.hardware.devicecert@1.0-service.xml declares HIDL vendor.oculus.hardware.devicecert@1.0::IDeviceCert/default. Its init file creates /persist/certificates as system:system at post-fs-data and starts /odm/bin/hw/vendor.oculus.hardware.devicecert@1.0-service. The binary contains QSEE and Keymaster references, certificate operations, and device-certificate errors.
- odm.img:etc/vintf/manifest/vendor.oculus.hardware.keyboxinstaller@1.0-service.xml declares IDeviceKeyboxInstaller/default. Its init entry is disabled and oneshot. Binary strings identify Widevine/OEMCrypto keybox installation. Treat it as DRM provisioning infrastructure, not a Meta user token or proof that a Meta account can authenticate.
- The v2.10 DeviceAuth APK contains class/method names for RemoteProvisioningRegistrationChallenge, RemoteProvisioningRegistrationRequest, DeviceCert, DeviceCertChainValidator, and certificate labels including HOLLYWOOD_SECURE_ROOT_ATTESTATION_CERT, HOLLYWOOD_SECURE_INT_ATTESTATION_CERT, and DRK variants. These are certificate/provisioning code markers; no certificate bytes or private keys were copied or reviewed.
- The v2.10 vendor/ODM images also carry hardware firmware trees, including vendor firmware and ODM firmware/syncboss.bin plus Jedi/LCon controller firmware. No per-device certificate or keybox file surfaced in the inspected partition inventories. The OTA does not include a persist image; this cannot establish whether the actual headset has provisioned material in secure storage or /persist.

### What the chain would mean

For **Android key attestation**, the intended path is Android app → AndroidKeyStore → Android 14 keystore2 → a genuine KeyMint/Keymaster HAL → QTI TEE-protected key and certificate chain. The attestation challenge must be returned unchanged, and the RootOfTrust must describe the real boot state. The image proves a stock Keymaster 4.1 HIDL service exists; it does not prove keystore2 on the HZOS GSI can reach it. The QTI HAL, secure-world dependencies, correct SELinux/VINTF, and provisioning all have to work together.

For **Meta device identity**, the evidence points to separate ODM/QSEE attestation and device-certificate services plus DeviceAuth remote-provisioning/token APIs. An authentic per-device certificate/key must already be provisioned or be obtained through Meta’s supported provisioning service. The OTA image does not include the separate /persist contents or prove that this headset’s provisioned material is present and accepted by Meta.

A likely sequence, labeled as inference rather than a recovered protocol, is: stock device certificate/key material is accessed through IDeviceCert and QSEE; the Oculus IAttestation service constructs signed security data and obtains lock/root-of-trust state through QSEE; DeviceAuth code obtains a remote challenge and performs remote-provisioning registration; DeviceAuthServer exposes a GET_TOKEN service to approved clients; Horizon/IdentityManagement then use user session and GraphQL APIs. APK strings do not prove these are always called in this order or that every user API requires attestation. The exact hosts, headers, challenge format, signature input, token audience, and backend policy remain unknown.

For **Google integrity**, the inspected v2.10 system, system_ext, product, vendor, and ODM image listings contained no GmsCore, Google Services Framework, Play Store, SafetyNet, or Play Integrity package. Targeted DeviceAuth and Integrity DEX scans found no SafetyNet or Play Integrity SDK class markers. The Horizon DEX does contain a Google Advertising ID API reference; that does not establish an installed GMS package or a login dependency. The com.oculus.integrity APK is a different Meta package. A Google Play Integrity result cannot be generated from that Meta app. The extracts do not show that Meta user sign-in itself requires GMS; there is no call graph or runtime trace to establish a universal requirement. A GSI runtime package check is still needed to establish its actual GMS state.

## HZOS Android 14 gaps and limits

1. **KeyMint/Keymaster interface gap.** Android 14’s keystore2 path must be shown to use the real stock QTI Keymaster 4.1 service through an existing supported compatibility path. The inspected vendor image exposes the legacy HIDL Keymaster service, not an AIDL KeyMint HAL declaration. The current-stock system image also contains /system/etc/vintf/manifest/android.system.keystore2-service.xml; that is the framework keystore2 service, not a hardware KeyMint HAL. KeyMint client libraries and Meta attestation imports do not bridge this by themselves. Never add a no-op or software-only KeyMint service and label it hardware-backed.
2. **Missing Meta system integration.** The LineageOS GSI does not automatically contain the matching Meta framework APIs, DeviceAuth/IdentityManagement/Integrity/OCMS packages, permission owners, service registrations, privileged permission allowlists, data setup, or SELinux policy. The v71 Android 12 packages and v2.10 Android 14 daemons are not interchangeable as a blanket copy; VRSHELL_RUNTIME.md records service-descriptor and ABI differences.
3. **Signing and caller identity.** com.oculus.permission.USE_DEVICE_AUTH and the account permissions are signature-plus-privileged in com.oculus.os.platform-res.apk. DeviceAuth code also contains an AppIdentity/expected certificate-hash trust boundary. Re-signing an app with HZOS’s AOSP test key does not make it Meta-signed and may cause DeviceAuth to reject the caller. The normal fix is an original trusted package or a client registration Meta has approved, not bypassing the check.
4. **Boot state.** The Quest bring-up uses an unlocked bootloader and a one-shot DSU/temporary GSI boot. A real attestation must report an unlocked/unverified (orange) RootOfTrust. AVB state is not something HZOS can change in an app or service. A remote verifier may reject it even when the key and certificate chain are genuine.
5. **Google service gap.** Without GMS and a recognized app identity, Play Integrity/SafetyNet cannot provide Google tokens. Even with GMS, a custom unlocked image should not expect the certified, locked-device integrity verdict.
6. **Data and provisioning gap.** The OTA extraction contains system/vendor/ODM/product images, not the device’s /data or /persist contents. DSU/GSI app-private data is not the stock Horizon account state. Do not assume saved Meta tokens, certificate files, or keyboxes were transferred into the test session.
7. **No proven end-to-end behavior.** The presence of APKs, strings, Binder names, or HAL declarations does not establish user login, a working service, a valid chain, or server acceptance.

## Authentic enablement plan

### Prioritized offline-verifiable work

1. Record the exact v71/v2.10 build IDs, APK hashes, VINTF fragments, init rc files, library closure, and permission declarations used by the build. Keep all stock blobs in ignored local artifact paths.
2. Merge the exact stock QTI Keymaster/Gatekeeper and Oculus ODM service declarations, init services, dependencies, file labels, and minimal SELinux rules. Preserve the stock fstab/vold FBE path. Do not start a second HAL or manufacture KeyMint compatibility.
3. Confirm the merged HZOS image includes the intended version-matched Meta service/app set and the required services, permissions, signing relationship, and package state. Resolve missing endpoints/client registration from official Meta-controlled material before implementing a provider adapter.
4. On the parent’s authorized device session, run the read-only checks below. Keep output local and redact account names or other personal fields before sharing logs.
5. Only after keystore2 reaches real hardware, run a nonce-bound AndroidKeyStore probe and verify its chain and RootOfTrust with a trusted verifier. Then test Meta login using an approved client and supported endpoints. Record server acceptance or rejection as returned.

### Read-only target checks for the parent

These commands are suggestions only; none were run here.

~~~sh
getprop ro.boot.verifiedbootstate
getprop ro.boot.flash.locked
getprop ro.boot.vbmeta.device_state
getprop init.svc.vendor.keymaster-4-1
getprop init.svc.gatekeeper-1-0
getprop init.svc.vendor.oculus.devicecert-hal-1-0
getprop init.svc.vendor.oculus.hardware.attestation-service

lshal | grep -iE 'keymaster|gatekeeper|devicecert|keybox'
service list | grep -iE 'keystore|attestation|deviceauth|identity'
dumpsys -l | grep -i keystore

pm list packages | grep -E 'com.google.android.gms|com.oculus.(horizon|deviceauthserver|identitymanagement.service|integrity|ocms|userserver2)'
dumpsys package com.oculus.deviceauthserver
dumpsys package com.oculus.identitymanagement.service
dumpsys package com.oculus.integrity
cmd package check-permission com.oculus.permission.USE_DEVICE_AUTH com.oculus.systempermissions 0
dumpsys account

logcat -b all -d | grep -iE 'keystore2|keymaster|keymint|gatekeeper|qsee|devicecert|attestation|DeviceAuth|identitymanagement|Integrity'
~~~

Expected indicators:

- ro.boot.verifiedbootstate should truthfully report an unlocked/unverified state on this test boot; check ro.boot.flash.locked and ro.boot.vbmeta.device_state alongside it.
- lshal should show the declared QTI Keymaster 4.1 and Gatekeeper 1.0 services, plus Oculus IDeviceCert if the ODM service is running. The AIDL Oculus attestation service should appear in the relevant Binder service list if registration succeeds.
- init.svc.* should report the expected services as running; a present APK or VINTF entry alone is not enough.
- dumpsys package should show the expected package and permission state. The USE_DEVICE_AUTH check should be granted only to an authorized service client; it should not be granted broadly to HZOS apps.
- dumpsys account can establish whether Android AccountManager authenticators/accounts are registered. Do not publish personal account details.
- The log scan should be checked for Keymaster/keystore2 connection errors, QSEE failures, certificate/provisioning errors, caller-certificate rejection, or boot-state rejection. Avoid logging raw tokens or certificate/private-key material.

### Small offline attestation probe

The existing identity/auth/.../KeyAttestation.java helper already calls AndroidKeyStore with a verifier-provided challenge and returns the platform chain unchanged. A future no-network debug APK can wrap that helper: generate a random one-time challenge and unique alias; query KeyInfo.getSecurityLevel(); report chain length and certificate SHA-256 fingerprints; parse the Android attestation extension for the exact challenge, device lock, and verified-boot state; and optionally validate signatures to a locally supplied, trusted root. It should not log raw certificates, user tokens, or challenge secrets. A pass requires a hardware security level, a chain that verifies to the chosen trusted root, exact challenge binding, and RootOfTrust showing the real unlocked/orange state. A chain without a trusted root, a software security level, or a missing/mismatched challenge is a fail. This probe validates Android Key Attestation only; it cannot prove Meta DeviceAuth or backend acceptance.

## Bottom line on what can and cannot work

Real AndroidKeyStore keys, Gatekeeper, and a genuine hardware attestation may work if the stock QTI/QSEE path is preserved and Android 14 keystore2 can reach it. Meta sign-in may work if the required stock service/app set, permissions, original or Meta-approved caller identity, device provisioning, client registration, endpoints, and network access are all valid. None of those end-to-end results is established by this offline extraction.

A custom HZOS app cannot acquire Meta’s private signing identity, device certificates, server credentials, or expected caller trust by changing local permission declarations. An unlocked bootloader cannot return a locked/green RootOfTrust. Google Play Integrity is separate and cannot be replaced by the Meta com.oculus.integrity package. Any missing trust material or failed server policy must be reported as such.

## Parent verification addendum (2026-12-30/31)

Offline check against the ignored OTA artifacts and HZOS source; no device or network commands were run for this document.

- **v71 hashes** match the staged files under `artifacts/v71-ui/51203760112800150/files/system_ext/`: `app/Horizon/Horizon.apk`
  `7f1155e0...`, `priv-app/IdentityManagement/IdentityManagement.apk` `3e8f2986...`,
  `priv-app/DeviceAuthServer/DeviceAuthServer.apk` `b9fb22ab...`, `priv-app/SystemPermissions/SystemPermissions.apk`
  `fb54b2b3...`, `priv-app/Integrity/Integrity.apk` `4651d3cf...`; `OCMS.apk` and `UserServer2.apk` are present. The
  manifest has 69 entries with `category: apk` among 7,588 files.
- **v2.10 hashes** match members of `artifacts/ota/extracted/q2_52371960014100150/system_ext.img` read with the repo's
  `Ext4Image` reader: `app/Horizon/Horizon.apk` `7bcace2f...`, `priv-app/IdentityManagement/IdentityManagement.apk`
  `340125c0...`, `priv-app/DeviceAuthServer/DeviceAuthServer.apk` `f46ded1c...`, `priv-app/OCMS/OCMS.apk` `5ec2bf6c...`,
  `priv-app/Integrity/Integrity.apk` `9724ee75...`; `priv-app/UserServer2/UserServer2.apk` is present. `SystemPermissions`
  is not present in v2.10 `system_ext`.
- **Manifest claims** (`aapt2 dump xmltree`): in v71 `com.oculus.os.platform-res.apk`, `USE_ACCOUNTS_META`,
  `USE_ACCOUNTS_OCULUS` and `USE_DEVICE_AUTH` are declared with `protectionLevel=0x12`; `SystemPermissions.apk` requests
  all three plus `com.oculus.horizon.auth`. `DeviceAuthServer.apk` declares `.DeviceAuthService` as
  `exported=true`, `singleUser=true`, `directBootAware=true`, with the `GET_TOKEN` action and no explicit
  `android:permission` attribute on the service, plus the protected broadcast `NEW_TOKEN_AVAILABLE`.
- **DEX markers**: in v71 `DeviceAuthServer.apk` the strings `IDeviceAuthService`, `DeviceAuthStore`,
  `DeviceAuthenticator`, `DeviceChallengeFetcher`, `DeviceToken`, `DEVICE_AUTH_SERVICE_*`, `/remote_provisioning_register`
  and `https://%s:%d%s` are present. `RemoteProvisioningRegistrationChallenge/Request`, `DeviceCert`,
  `DeviceCertChainValidator`, `HOLLYWOOD_SECURE_ROOT_ATTESTATION_CERT`, `HOLLYWOOD_SECURE_INT_ATTESTATION_CERT` and `DRK` are
  in the **v2.10** DeviceAuthServer DEX (not in the v71 one). The v71 Horizon DEX contains `https://graph.oculus.com/`,
  `/graphql`, `/auth/login`, `/login_checkpoint_verify`, `/oauth2/v4/token`, `/o/oauth2/revoke`, `FBConnectActivity` and
  `FacebookSsoAuthenticatorService`; IdentityManagement contains `IMSActivity` and `IdentityManagementService`.
- **Vendor/ODM**: the three ODM VINTF fragments and init files match the text (devicecert rc creates
  `/persist/certificates` 0755 system:system; keyboxinstaller is `oneshot` and `disabled`); the vendor keymaster 4.1
  manifest declares `@4.1::IKeymasterDevice/default`, vendor `manifest.xml` declares
  `@1.0::IGatekeeper/default`, and both init rc service names/binaries exist. A scan of vendor and ODM VINTF/init files
  found no KeyMint or Weaver service declaration. `vendor.img:etc/fstab.hollywood` carries the quoted
  `fileencryption=ice:aes-256-cts:v1,keydirectory=/metadata/vold/metadata_encryption` entry. The ODM attestation binary
  contains `attestSecurityInfoWithPayload`, the two quoted QSEE/lock-state strings and both
  `keymintGenerateAttestKey`/`keymasterGenerateAttestKey`.
- **Framework/image**: v2.10 `system.img` contains `system/etc/vintf/manifest/android.system.keystore2-service.xml`.
- **HZOS source**: `TokenVault.java` uses SharedPreferences store `hzos_identity_v1`, alias
  `org.hzos.identity.token-wrap.v1`, `AES/GCM/NoPadding` and `AndroidKeyStore`; `BrowserOAuthPkceFlow.java` keeps one
  pending PKCE transaction, validates the redirect base and state, and has no provider code exchange;
  `KeyAttestation.java` calls `setAttestationChallenge` and returns the platform certificate chain. The `identity/`
  directory holds only this scaffold and templates, with no Meta endpoints or client configuration.
- **Still unverified**: every device-side item under "Read-only target checks" (Android 14 keystore2 reaching the QTI
  Keymaster 4.1 service, ODM service liveness, provisioned device material, Meta acceptance of an unlocked boot state, and
  the GSI's Google package state) remains for the authorized device pass.

## Parent addendum: read-only device baseline (2026-12-30/31)

Captured on `<REDACTED_DEVICE_SERIAL>` from a fresh HZOS GSI boot (runtime and FlatXr shell up, hosted v71 Settings installed) with
a temporary read-only `/data/local/tmp/auth_diag.sh`; the log was pulled to the temp directory and the script plus its
device-side output files were removed afterwards. The display was not woken; `dumpsys power` confirmed
`mWakefulness=Asleep` and `mStayOn=false` after the run.

- **Boot state**: `ro.boot.verifiedbootstate=orange`; `ro.boot.flash.locked`, `ro.boot.vbmeta.device_state`,
  `ro.boot.veritymode` and `ro.boot.warranty_bit` are all empty. `ro.product.model=Quest 2`, Android 14,
  `sys.boot_completed=1`. The unlocked DSU boot truthfully reports orange; no RootOfTrust or property spoofing is present.
- **Key/attestation services running** (`getprop init.svc.*`): `vendor.keymaster-4-1=running`, `gatekeeper-1-0=running`,
  `vendor.oculus.devicecert-hal-1-0=running`, `vendor.oculus.hardware.attestation-service=running`, `keystore2=running`;
  `vendor.oculus.keyboxinstaller-hal-1-0` is empty (declared `oneshot`/`disabled`), `apexd=stopped`.
- **`lshal`**: QTI `android.hardware.keymaster@4.0::IKeymasterDevice/default` and `@4.1::IKeymasterDevice/default` (same
  pid 588), `android.hardware.gatekeeper@1.0::IGatekeeper/default` (pid 1098), and ODM
  `vendor.oculus.hardware.devicecert@1.0::IDeviceCert/default` (pid 1341) are all declared and reachable.
- **Binder service list**: `android.system.keystore2.IKeystoreService/default`,
  `vendor.oculus.hardware.attestation.IAttestation/default`, `android.service.gatekeeper.IGateKeeperService`,
  `android.security.legacykeystore`, `android.security.authorization`, `android.security.compat`,
  `android.security.identity`, `android.security.maintenance`, `android.security.metrics` and
  `sec_key_att_app_id_provider` are present. `dumpsys -l` lists no legacy `android.security.keystore` service.
- **Packages**: `pm list packages` has no Google packages (no GMS/GSF/Play Store) and no Meta auth/identity/attestation
  packages; `dumpsys package` reports "Unable to find package" for `com.oculus.deviceauthserver`,
  `com.oculus.identitymanagement.service`, `com.oculus.integrity`, `com.oculus.systempermissions` and
  `com.oculus.os.cm` (the last is expected on this GSI; CMSHeadset is staged separately for the controller work).
- **Gaps in this baseline**: `cmd package check-permission` is an unknown command on this GSI, the account dump used an
  invalid grep regex (`Account \{`) so the account count is empty, and `logcat -d` matched only the auditd keystore2
  context load plus one `avc: denied { find } ... vendor.meta.hardware.di3provisioning.IDi3Provisioning/default ...
  hal_oculus_devicecert_default ... permissive=1` (permissive, not enforcing). Those three items need a refreshed
  read-only pass if they become relevant.
- **What this does and does not establish**: the GSI exposes the stock QTI Keymaster 4.1 / Gatekeeper services, the ODM
  DeviceCert HAL, the ODM attestation service and keystore2, so the hardware-backed keystore/attestation plumbing exists
  at the service level. Whether keystore2 can complete a key-generation/attestation call to QTI Keymaster 4.1 with
  provisioned device material, whether the boot state is acceptable to Meta's servers, and any Meta account/DeviceAuth or
  Google Play Integrity flow remain untested (no auth, Google or Meta app packages are installed on this GSI).