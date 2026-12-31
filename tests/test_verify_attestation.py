"""Synthetic, test-only Android attestation certificates; no device material."""
from __future__ import annotations

import base64
import unittest

from identity.tools.verify_attestation import (
    AttestationVerificationError,
    verify_attestation,
)


_P256 = (
    int("FFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF", 16),
    int("FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551", 16),
    int("6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296", 16),
    int("4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5", 16),
)
_ROOT_PRIVATE = 7
_LEAF_PRIVATE = 11
_CHALLENGE = b"offline test challenge 2026"


def _length(size):
    if size < 128:
        return bytes([size])
    encoded = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def _tlv(tag, value):
    return bytes([tag]) + _length(len(value)) + value


def _context(tag_number, value):
    if tag_number < 31:
        tag = bytes([0xa0 | tag_number])
    else:
        arc = [tag_number & 0x7f]
        tag_number >>= 7
        while tag_number:
            arc.append(0x80 | (tag_number & 0x7f))
            tag_number >>= 7
        tag = bytes([0xbf]) + bytes(reversed(arc))
    return tag + _length(len(value)) + value


def _positive_integer(value):
    encoded = value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")
    if encoded[0] & 0x80:
        encoded = b"\x00" + encoded
    return _tlv(0x02, encoded)


def _enum(value):
    return _tlv(0x0a, bytes([value]))


def _octets(value):
    return _tlv(0x04, value)


def _oid(text):
    arcs = list(map(int, text.split(".")))
    values = [arcs[0] * 40 + arcs[1]] + arcs[2:]
    encoded = bytearray()
    for value in values:
        parts = [value & 0x7f]
        value >>= 7
        while value:
            parts.append(0x80 | (value & 0x7f))
            value >>= 7
        encoded.extend(reversed(parts))
    return _tlv(0x06, bytes(encoded))


def _name(common_name):
    attribute = _tlv(0x30, _oid("2.5.4.3") + _tlv(0x0c, common_name.encode("ascii")))
    return _tlv(0x30, _tlv(0x31, attribute))


def _point_add(left, right):
    p, _n, _gx, _gy = _P256
    a = p - 3
    if left is None:
        return right
    if right is None:
        return left
    x1, y1 = left
    x2, y2 = right
    if x1 == x2 and (y1 + y2) % p == 0:
        return None
    if left == right:
        slope = ((3 * x1 * x1 + a) * pow(2 * y1, -1, p)) % p
    else:
        slope = ((y2 - y1) * pow((x2 - x1) % p, -1, p)) % p
    x3 = (slope * slope - x1 - x2) % p
    return x3, (slope * (x1 - x3) - y1) % p


def _point_mul(scalar):
    _p, _n, gx, gy = _P256
    result = None
    addend = (gx, gy)
    while scalar:
        if scalar & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        scalar >>= 1
    return result


def _der_signature(r, s):
    return _tlv(0x30, _positive_integer(r) + _positive_integer(s))


def _sign(message, private_key, nonce=19):
    import hashlib

    _p, order, gx, gy = _P256
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    x, _y = _point_mul(nonce)
    r = x % order
    s = (pow(nonce, -1, order) * (z + r * private_key)) % order
    return _der_signature(r, s)


def _ec_public_key(private_key):
    x, y = _point_mul(private_key)
    algorithm = _tlv(0x30, _oid("1.2.840.10045.2.1") + _oid("1.2.840.10045.3.1.7"))
    point = b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")
    return _tlv(0x30, algorithm + _tlv(0x03, b"\x00" + point))


_ECDSA_SHA256 = _tlv(0x30, _oid("1.2.840.10045.4.3.2"))


def _extension(oid, value, critical=False):
    fields = _oid(oid)
    if critical:
        fields += _tlv(0x01, b"\xff")
    fields += _octets(value)
    return _tlv(0x30, fields)


def _attestation_extension(challenge, security_level=1, device_locked=True,
                           verified_boot_state=0, malformed=False):
    if malformed:
        description = b"\x30\x02\x02"
    else:
        root = _tlv(0x30,
                    _octets(b"synthetic verified-boot key")
                    + _tlv(0x01, b"\xff" if device_locked else b"\x00")
                    + _enum(verified_boot_state)
                    + _octets(b"synthetic verified-boot hash"))
        tee_enforced = _tlv(0x30, _context(704, root))
        software_enforced = _tlv(0x30, b"")
        description = _tlv(0x30,
                           _positive_integer(400)
                           + _enum(security_level)
                           + _positive_integer(4)
                           + _enum(security_level)
                           + _octets(challenge)
                           + _octets(b"")
                           + software_enforced
                           + tee_enforced)
    return _extension("1.3.6.1.4.1.11129.2.1.17", description)


def _basic_constraints(is_ca):
    return _extension("2.5.29.19", _tlv(0x30, _tlv(0x01, b"\xff") if is_ca else b""), True)


def _key_usage(is_ca):
    # keyCertSign is bit five; cRLSign is bit six for a synthetic CA.
    payload = b"\x01\x06" if is_ca else b"\x07\x80"
    return _extension("2.5.29.15", _tlv(0x03, payload), True)


def _certificate(subject, issuer, public_private_key, signing_private_key,
                 serial, extensions):
    version = _context(0, _positive_integer(2))
    validity = _tlv(0x30,
                    _tlv(0x17, b"250101000000Z")
                    + _tlv(0x17, b"350101000000Z"))
    tbs = _tlv(0x30,
               version
               + _positive_integer(serial)
               + _ECDSA_SHA256
               + _name(issuer)
               + validity
               + _name(subject)
               + _ec_public_key(public_private_key)
               + _context(3, _tlv(0x30, b"".join(extensions))))
    signature = _sign(tbs, signing_private_key)
    return _tlv(0x30, tbs + _ECDSA_SHA256 + _tlv(0x03, b"\x00" + signature))


def _bundle(security_level=1, challenge=_CHALLENGE, device_locked=True,
            verified_boot_state=0, malformed=False):
    root = _certificate("Synthetic Root", "Synthetic Root", _ROOT_PRIVATE,
                        _ROOT_PRIVATE, 1,
                        [_basic_constraints(True), _key_usage(True)])
    leaf = _certificate("Synthetic Attested Key", "Synthetic Root", _LEAF_PRIVATE,
                        _ROOT_PRIVATE, 2,
                        [_basic_constraints(False),
                         _attestation_extension(challenge, security_level,
                                                device_locked, verified_boot_state,
                                                malformed)])
    root_pem = ("-----BEGIN CERTIFICATE-----\n"
                + base64.encodebytes(root).decode("ascii")
                + "-----END CERTIFICATE-----\n")
    leaf_pem = ("-----BEGIN CERTIFICATE-----\n"
                + base64.encodebytes(leaf).decode("ascii")
                + "-----END CERTIFICATE-----\n")
    return leaf_pem + root_pem, root, leaf


class AttestationVerifierTests(unittest.TestCase):
    def test_valid_chain_challenge_and_hardware_level(self):
        chain, root, _leaf = _bundle()
        report = verify_attestation(chain, root, _CHALLENGE)
        self.assertTrue(report.attestation_valid)
        self.assertTrue(report.chain_verified)
        self.assertEqual(report.attestation_security_level, "TEE")
        self.assertEqual(report.root_of_trust["verifiedBootState"],
                         {"name": "Verified", "value": 0})
        self.assertTrue(report.locked_device_requirement_passed)

    def test_wrong_challenge_is_rejected(self):
        chain, root, _leaf = _bundle()
        with self.assertRaisesRegex(AttestationVerificationError, "challenge"):
            verify_attestation(chain, root, b"different challenge")

    def test_software_security_level_is_rejected(self):
        chain, root, _leaf = _bundle(security_level=0)
        with self.assertRaisesRegex(AttestationVerificationError, "TEE.*StrongBox"):
            verify_attestation(chain, root, _CHALLENGE)

    def test_strongbox_security_level_is_accepted(self):
        chain, root, _leaf = _bundle(security_level=2)
        report = verify_attestation(chain, root, _CHALLENGE)
        self.assertEqual(report.attestation_security_level, "StrongBox")

    def test_wrong_trusted_root_is_rejected(self):
        chain, _root, _leaf = _bundle()
        other_root = _certificate("Synthetic Root", "Synthetic Root", 13, 13, 3,
                                  [_basic_constraints(True), _key_usage(True)])
        with self.assertRaisesRegex(AttestationVerificationError, "ECDSA signature"):
            verify_attestation(chain, other_root, _CHALLENGE)

    def test_malformed_attestation_extension_is_rejected(self):
        chain, root, _leaf = _bundle(malformed=True)
        with self.assertRaises(AttestationVerificationError):
            verify_attestation(chain, root, _CHALLENGE)

    def test_unlocked_unverified_root_is_reported_without_passing_locked_policy(self):
        chain, root, _leaf = _bundle(device_locked=False, verified_boot_state=2)
        report = verify_attestation(chain, root, _CHALLENGE)
        self.assertTrue(report.attestation_valid)
        self.assertFalse(report.locked_device_requirement_passed)
        self.assertEqual(report.root_of_trust["deviceLocked"], False)
        self.assertEqual(report.root_of_trust["verifiedBootState"],
                         {"name": "Unverified", "value": 2})
        self.assertEqual(report.root_of_trust["bootloaderState"], "Unverified")
        self.assertEqual(report.root_of_trust["verifiedBootKey"],
                         b"synthetic verified-boot key".hex())
        self.assertEqual(report.root_of_trust["verifiedBootHash"],
                         b"synthetic verified-boot hash".hex())
        self.assertFalse(report.to_dict()["lockedDeviceRequirementPassed"])


if __name__ == "__main__":
    unittest.main()
