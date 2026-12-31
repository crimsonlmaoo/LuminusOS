package org.hzos.identity;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;

import java.security.GeneralSecurityException;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.cert.Certificate;
import java.security.cert.X509Certificate;
import java.security.spec.ECGenParameterSpec;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * Requests a real AndroidKeyStore EC key with a verifier-provided attestation
 * challenge and exposes the certificate chain returned by the platform.
 * Verification belongs to the relying server; this class never edits the chain.
 */
public final class KeyAttestation {
    private static final int MAX_CHALLENGE_BYTES = 128;

    private KeyAttestation() {}

    public static KeyPair createAttestedEcKey(String alias, byte[] challenge)
            throws GeneralSecurityException {
        if (alias == null || alias.isEmpty() || challenge == null
                || challenge.length == 0
                || challenge.length > MAX_CHALLENGE_BYTES) {
            throw new IllegalArgumentException("invalid alias or challenge");
        }

        KeyStore keyStore = openKeyStore();
        if (keyStore.containsAlias(alias)) {
            throw new GeneralSecurityException(
                    "attestation alias already exists; refusing to replace key");
        }

        KeyPairGenerator generator = KeyPairGenerator.getInstance(
                KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore");
        KeyGenParameterSpec spec = new KeyGenParameterSpec.Builder(
                alias, KeyProperties.PURPOSE_SIGN | KeyProperties.PURPOSE_VERIFY)
                .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setAttestationChallenge(challenge.clone())
                .build();
        generator.initialize(spec);
        return generator.generateKeyPair();
    }

    public static List<X509Certificate> getCertificateChain(String alias)
            throws GeneralSecurityException {
        if (alias == null || alias.isEmpty()) {
            throw new IllegalArgumentException("alias is required");
        }
        Certificate[] chain = openKeyStore().getCertificateChain(alias);
        if (chain == null || chain.length == 0) {
            throw new GeneralSecurityException(
                    "AndroidKeyStore returned no attestation certificate chain");
        }

        List<X509Certificate> result = new ArrayList<>(chain.length);
        for (Certificate certificate : chain) {
            if (!(certificate instanceof X509Certificate)) {
                throw new GeneralSecurityException(
                        "AndroidKeyStore returned a non-X509 certificate");
            }
            result.add((X509Certificate) certificate);
        }
        return Collections.unmodifiableList(result);
    }

    private static KeyStore openKeyStore() throws GeneralSecurityException {
        try {
            KeyStore keyStore = KeyStore.getInstance("AndroidKeyStore");
            keyStore.load(null);
            return keyStore;
        } catch (java.io.IOException | java.security.cert.CertificateException e) {
            throw new GeneralSecurityException("could not open AndroidKeyStore", e);
        }
    }
}