package org.hzos.identity;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyInfo;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.Arrays;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.GCMParameterSpec;

/**
 * Small app-private storage wrapper for access/refresh tokens and short-lived
 * OAuth transaction state. Plaintext is returned only to the caller in memory.
 *
 * The AndroidKeyStore key is non-exportable. A hardware-backed implementation
 * depends on the platform Keymaster/KeyMint path and is not assumed by this class.
 */
public final class TokenVault {
    private static final String STORE_NAME = "hzos_identity_v1";
    private static final String KEY_ALIAS = "org.hzos.identity.token-wrap.v1";
    private static final int GCM_TAG_BITS = 128;
    private static final int IV_LENGTH_BYTES = 12;

    private final SharedPreferences preferences;
    private final String alias;

    public TokenVault(Context context) {
        this(context, KEY_ALIAS);
    }

    public TokenVault(Context context, String keyAlias) {
        if (context == null || keyAlias == null || keyAlias.isEmpty()) {
            throw new IllegalArgumentException("context and keyAlias are required");
        }
        Context appContext = context.getApplicationContext();
        this.preferences = appContext.getSharedPreferences(
                STORE_NAME, Context.MODE_PRIVATE);
        this.alias = keyAlias;
    }

    public void put(String recordName, byte[] plaintext)
            throws GeneralSecurityException {
        requireRecordName(recordName);
        if (plaintext == null) throw new IllegalArgumentException("plaintext is null");

        SecretKey key = loadOrCreateKey();
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key);
        cipher.updateAAD(recordName.getBytes(StandardCharsets.UTF_8));
        byte[] ciphertext = cipher.doFinal(plaintext);
        byte[] iv = cipher.getIV();
        if (iv == null || iv.length != IV_LENGTH_BYTES) {
            throw new GeneralSecurityException("unexpected AES-GCM IV length");
        }

        ByteBuffer packed = ByteBuffer.allocate(1 + iv.length + ciphertext.length);
        packed.put((byte) iv.length);
        packed.put(iv);
        packed.put(ciphertext);
        String encoded = Base64.encodeToString(packed.array(), Base64.NO_WRAP);
        if (!preferences.edit().putString(recordName, encoded).commit()) {
            throw new GeneralSecurityException("could not persist encrypted record");
        }
        Arrays.fill(ciphertext, (byte) 0);
    }

    public byte[] get(String recordName) throws GeneralSecurityException {
        requireRecordName(recordName);
        String encoded = preferences.getString(recordName, null);
        if (encoded == null) return null;

        final byte[] packed;
        try {
            packed = Base64.decode(encoded, Base64.NO_WRAP);
        } catch (IllegalArgumentException malformed) {
            throw new GeneralSecurityException("stored record is malformed", malformed);
        }
        if (packed.length < 1 + IV_LENGTH_BYTES + 16) {
            throw new GeneralSecurityException("stored record is truncated");
        }

        ByteBuffer buffer = ByteBuffer.wrap(packed);
        int ivLength = Byte.toUnsignedInt(buffer.get());
        if (ivLength != IV_LENGTH_BYTES || buffer.remaining() <= ivLength) {
            throw new GeneralSecurityException("stored record has invalid IV");
        }
        byte[] iv = new byte[ivLength];
        buffer.get(iv);
        byte[] ciphertext = new byte[buffer.remaining()];
        buffer.get(ciphertext);

        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, loadExistingKey(),
                new GCMParameterSpec(GCM_TAG_BITS, iv));
        cipher.updateAAD(recordName.getBytes(StandardCharsets.UTF_8));
        return cipher.doFinal(ciphertext);
    }

    public void remove(String recordName) throws GeneralSecurityException {
        requireRecordName(recordName);
        if (!preferences.edit().remove(recordName).commit()) {
            throw new GeneralSecurityException("could not remove encrypted record");
        }
    }

    /** Removes all encrypted records and this app-scoped wrapping key. */
    public void deleteVault() throws GeneralSecurityException {
        if (!preferences.edit().clear().commit()) {
            throw new GeneralSecurityException("could not clear encrypted records");
        }
        KeyStore keyStore = loadKeyStore();
        if (keyStore.containsAlias(alias)) keyStore.deleteEntry(alias);
    }

    /**
     * Reports AndroidKeyStore's hardware classification for the wrapping key.
     * This does not prove which vendor TEE produced an attestation chain.
     */
    public int getWrappingKeySecurityLevel()
            throws GeneralSecurityException {
        SecretKey key = loadExistingKey();
        KeyInfo info = (KeyInfo) SecretKeyFactory.getInstance(
                KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
                .getKeySpec(key, KeyInfo.class);
        return info.getSecurityLevel();
    }

    private SecretKey loadOrCreateKey() throws GeneralSecurityException {
        SecretKey existing = loadExistingKeyOrNull();
        if (existing != null) return existing;

        KeyGenerator generator = KeyGenerator.getInstance(
                KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        KeyGenParameterSpec spec = new KeyGenParameterSpec.Builder(
                alias, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setRandomizedEncryptionRequired(true)
                .build();
        generator.init(spec);
        return generator.generateKey();
    }

    private SecretKey loadExistingKey() throws GeneralSecurityException {
        SecretKey key = loadExistingKeyOrNull();
        if (key == null) {
            throw new GeneralSecurityException(
                    "wrapping key is missing; user must sign in again");
        }
        return key;
    }

    private SecretKey loadExistingKeyOrNull() throws GeneralSecurityException {
        KeyStore keyStore = loadKeyStore();
        try {
            java.security.Key key = keyStore.getKey(alias, null);
            return key instanceof SecretKey ? (SecretKey) key : null;
        } catch (java.security.UnrecoverableKeyException unavailable) {
            throw new GeneralSecurityException(
                    "AndroidKeyStore key is unavailable; reauthentication is required",
                    unavailable);
        }
    }

    private static KeyStore loadKeyStore() throws GeneralSecurityException {
        try {
            KeyStore keyStore = KeyStore.getInstance("AndroidKeyStore");
            keyStore.load(null);
            return keyStore;
        } catch (java.io.IOException | java.security.cert.CertificateException e) {
            throw new GeneralSecurityException("could not open AndroidKeyStore", e);
        }
    }

    private static void requireRecordName(String recordName) {
        if (recordName == null || recordName.isEmpty()
                || recordName.length() > 80) {
            throw new IllegalArgumentException("invalid recordName");
        }
    }
}
