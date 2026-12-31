# Identity and authentication scaffold

This workstream keeps identity on Android's normal security path. It uses the
Quest 2's authentic AndroidKeyStore/TEE and Gatekeeper services when the stock
stack and the AOSP framework can connect them, then lets the user sign in
through an official Meta account flow. It does not include credentials,
endpoints, tokens, proprietary binaries, or a claim that hardware security is
already working.

## Observed stock HAL facts

The read-only 5237196 vendor image contains a QTI HIDL Keymaster 4.1 service:
the vendor rc starts /vendor/bin/hw/android.hardware.keymaster@4.1-service-qti,
and a vendor VINTF fragment declares
android.hardware.keymaster@4.1::IKeymasterDevice/default. The same image
declares QTI HIDL Gatekeeper 1.0 at
android.hardware.gatekeeper@1.0::IGatekeeper/default and starts the stock
gatekeeper-1-0 service. The inspected vendor manifest/init entries did not
show Weaver.

This is a legacy Keymaster HIDL service, not proof of an AIDL KeyMint service.
The target AOSP keystore2 must be shown to use the stock HAL through a real
compatibility path or a supported implementation. Do not add an empty KeyMint
adapter or claim a TEE path based only on a service name.

## Files

- TokenVault.java stores records with AES-GCM under a non-exportable
  AndroidKeyStore AES key. getWrappingKeySecurityLevel() exposes the
  platform's hardware classification. Neither the class nor that level
  proves the key came from the expected QTI TEE or has an accepted attestation
  chain; that needs target validation.
- KeyAttestation.java requests an EC key with a verifier-provided AndroidKeyStore
  attestation challenge and exposes the returned certificate chain unchanged.
- AuthFlow.java and BrowserOAuthPkceFlow.java provide an OAuth authorization
  code + PKCE S256 interface and HTTPS app-link redirect validation. The host
  app opens the returned URI in the platform browser or a browser Custom Tab.
  Provider-specific token exchange and account API code are not included.
- Android.bp defines a small framework Java library with no third-party
  network dependency; build it in the full Android tree with m hzos-identity-auth.
- templates/ contains non-installable init, VINTF, and SELinux examples based
  on the stock service declarations. Reconcile them with the complete merged
  device tree before integration.

## Implementation status (offline, 2026-12-31)

- `tools/verify_attestation.py` is a standard-library-only verifier for
  caller-supplied PEM/DER Android Key Attestation certificate chains and a
  caller-supplied trusted root. It checks certificate signatures and validity,
  CA/key-usage/path-length constraints, the Android extension challenge, and
  `attestationSecurityLevel` (`TEE` or `StrongBox`). Supported certificate
  signatures are RSA PKCS#1 v1.5 with SHA-256/384/512 and ECDSA on P-256/P-384
  with SHA-256/384/512. Unsupported algorithms and critical extensions fail
  closed. It does not perform revocation checking or full general-purpose PKIX
  policy processing; callers must authenticate the root out of band.
- The report preserves `verifiedBootKey`, `deviceLocked`, numeric and named
  `verifiedBootState`, `bootloaderState`, and optional `verifiedBootHash` as
  present in the TEE-enforced RootOfTrust. A valid unlocked/unverified result
  has `locked_device_requirement_passed == False`; the state is never changed
  to appear locked or verified.
- This verifies Android Key Attestation only. It does not verify a Meta
  DeviceAuth token, account session, OAuth provider, Play Integrity result, or
  Meta backend acceptance.
- `BrowserOAuthPkceFlow` uses a 32-byte random state and verifier, S256 PKCE,
  constant-time state comparison, one-use pending records, and a 10-minute
  expiry. It now rejects duplicate state/code/error parameters and callback
  fragments, and the request rejects URL user information and fragments. The
  class is OAuth authorization-code plumbing; it does not implement OIDC nonce
  or ID-token validation. An OIDC provider adapter must add and validate nonce
  before trusting an ID token. The host app remains responsible for verified
  App Links, its exported intent boundary, and provider/client registration.
- Review of `TokenVault` found app-private SharedPreferences plus AES-GCM with
  a non-exportable AndroidKeyStore wrapping key and record-name AAD; no token,
  code, verifier, or credential logging is present. The platform security
  level and app-private storage do not establish hardware provisioning, backup
  policy, or a trusted TEE on the target.
- Python tests generate synthetic P-256 certificates and an Android attestation
  extension in memory using test-only private scalars. They contain no real
  device certificate or key. The Java code has not been validated on Android,
  and no target-device or Meta backend result is claimed.

Exact offline test commands from the repository root:

```powershell
python -u -X utf8 -m unittest discover -s identity\tests -p 'test_*.py' -v
python -u -X utf8 hzos.py validate
```

The first command runs the seven focused synthetic-certificate tests. The second
runs repository syntax checks and all discovered offline unit-test groups; it
does not contact a device or network.

## Platform path

1. Preserve the stock QTI Keymaster 4.1 and Gatekeeper 1.0 services and their
   TEE/secure-world dependencies. Establish whether Android 14 keystore2 can
   use the HIDL Keymaster service directly or needs an existing supported
   compatibility path. Do not start a duplicate HAL.
2. Keep Gatekeeper behind Android's normal credential APIs and lockscreen.
   Use Weaver only if the complete stock system actually exposes it. HZOS apps
   do not read PINs/passwords or call these HALs directly.
3. Keep file-based encryption and credential-encrypted (CE) storage wired
   through the device fstab, vold, metadata encryption settings, and stock key
   services. An AndroidKeyStore key alone does not make /data encryption work.
4. Let users sign in through an official Meta-controlled OAuth/OIDC endpoint
   and registered redirect/client. Use the external browser, PKCE, one-time
   state, HTTPS, and the provider's terms and app-registration requirements.
5. Store only the resulting application tokens through TokenVault. Do not log
   tokens, authorization codes, PKCE verifier, or user credentials. The token
   exchange must validate the code, redirect, client, and PKCE verifier.

The scaffold returns an authorization code and verifier to a future provider
adapter. It does not exchange them, assert account identity, or bypass a Meta
login or entitlement check.

## Attestation reality

A real key attestation must come from the device's Android Keystore/KeyMint
path and its own hardware-protected key material, with the actual boot state.
HZOS must pass the verifier's challenge to that service and relay its authentic
chain. It must never manufacture or rewrite RootOfTrust, verified boot, device
lock, patch-level, application identity, or device ID fields.

The inherited Quest 2 setup has an unlocked bootloader. Android Verified Boot
reports an unlocked bootloader as Unverified/orange, so this setup cannot
claim a locked, verified chain of trust. A hardware attestation can still
report the real device and boot state if the working service and provisioned
keys support it, but a verifier that requires locked Verified Boot may reject
the result. Google Play Integrity has separate Play services, app
distribution/certificate, and server policy requirements. HZOS must relay the
real verdict and handle an absent or rejected result.

## Threat model

| Asset / boundary | Threat | Scaffold response and remaining limit |
|---|---|---|
| Access and refresh tokens | File read, backup leak, accidental log output | AES-GCM encryption with an AndroidKeyStore key and app-private preferences; no logging. Root or a compromised OS/app process can still read plaintext while in use. |
| OAuth transaction | Redirect injection, intercepted authorization code | Browser authorization, PKCE S256, random state, and exact HTTPS redirect base. Provider registration and redirect ownership remain required. |
| User credentials | App or service captures a PIN/password | No credential collection in this library; use Android lockscreen and credential APIs. |
| TEE key and attestation | Software imitation, forged boot claims | Only AndroidKeyStore/KeyMint can produce the chain. Hardware backing, QTI TEE routing, and certificate provisioning must be measured on target hardware. |
| Boot integrity | Unlocked bootloader or modified OS | Surface the authentic orange/unverified state. Remote services may reject this device; no spoof or bypass. |
| Service boundary | Incorrect HAL translation or duplicate service | Preserve the stock HIDL declarations and prove keystore2 compatibility; do not add a no-op KeyMint publisher. |

## Later validation and phases

1. Inventory the exact stock Keymaster, Gatekeeper, optional Weaver, VINTF,
   init rc, fstab, vold, policy, and hardware provisioning.
2. Build the ROM with stock-compatible policy and service files. Verify
   keystore2 can create a key via the genuine QTI path and inspect KeyInfo.
3. Verify CE lock/unlock, then request nonce-bound key attestation and validate
   its certificate chain and RootOfTrust with a trusted verifier.
4. Configure an approved Meta client and redirect. Test browser login, PKCE
   exchange, account/session refresh, logout, and revocation with official
   endpoints.
5. Test Play Integrity only if HZOS can legitimately meet Google's app and
   device requirements. Record the actual verdict unchanged.

No Keymaster/KeyMint, Gatekeeper, Weaver, CE-storage, OAuth, attestation, or
Play Integrity behavior has been validated on HZOS. It cannot be validated
without a built and signed ROM, a booted target device with the integrated
vendor stack, valid server/client configuration, and applicable remote
services.
