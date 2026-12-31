"""Offline Android Key Attestation chain and RootOfTrust verifier.

This module intentionally uses only Python's standard library. It verifies a
caller-supplied X.509 chain to a caller-supplied trust anchor, the Android Key
Attestation extension, the requested challenge, and the attestation security
level. It is not a complete general-purpose PKIX implementation: unsupported
critical extensions and unsupported signature/key algorithms fail closed.

Even a successful result verifies Android Key Attestation only. It does not
predict or establish Meta DeviceAuth, OAuth, Play Integrity, or backend
acceptance. The trusted root must be selected and authenticated by the caller.
"""
from __future__ import annotations

import base64
import datetime as _datetime
import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence, Union


ATTESTATION_EXTENSION_OID = "1.3.6.1.4.1.11129.2.1.17"
_BASIC_CONSTRAINTS_OID = "2.5.29.19"
_KEY_USAGE_OID = "2.5.29.15"
_SUBJECT_KEY_ID_OID = "2.5.29.14"
_AUTHORITY_KEY_ID_OID = "2.5.29.35"
_SUPPORTED_NON_CRITICAL = {
    ATTESTATION_EXTENSION_OID,
    _BASIC_CONSTRAINTS_OID,
    _KEY_USAGE_OID,
    _SUBJECT_KEY_ID_OID,
    _AUTHORITY_KEY_ID_OID,
}


class AttestationVerificationError(ValueError):
    """A chain, Android attestation extension, or required claim is invalid."""


@dataclass(frozen=True)
class AttestationReport:
    """Verified claims, with RootOfTrust values reported without normalization."""

    chain_verified: bool
    challenge_matches: bool
    attestation_security_level: str
    attestation_security_level_value: int
    keymaster_security_level: str
    keymaster_security_level_value: int
    root_of_trust: dict
    locked_device_requirement_passed: bool
    certificate_count: int
    trusted_root_sha256: str

    @property
    def attestation_valid(self) -> bool:
        """True means all checks performed by this verifier passed."""
        return self.chain_verified and self.challenge_matches

    def to_dict(self) -> dict:
        """Return a JSON-serializable report, including raw RootOfTrust values."""
        return {
            "attestationValid": self.attestation_valid,
            "chainVerified": self.chain_verified,
            "challengeMatches": self.challenge_matches,
            "attestationSecurityLevel": {
                "name": self.attestation_security_level,
                "value": self.attestation_security_level_value,
            },
            "keymasterSecurityLevel": {
                "name": self.keymaster_security_level,
                "value": self.keymaster_security_level_value,
            },
            "rootOfTrust": dict(self.root_of_trust),
            "lockedDeviceRequirementPassed": self.locked_device_requirement_passed,
            "certificateCount": self.certificate_count,
            "trustedRootSha256": self.trusted_root_sha256,
            "scope": "Android Key Attestation only; no Meta backend acceptance claim",
        }


@dataclass(frozen=True)
class _Tlv:
    tag_class: int
    constructed: bool
    tag_number: int
    value: bytes
    raw: bytes


@dataclass(frozen=True)
class _Certificate:
    der: bytes
    tbs: bytes
    issuer: bytes
    subject: bytes
    not_before: _datetime.datetime
    not_after: _datetime.datetime
    signature_oid: str
    signature: bytes
    public_key: tuple
    extensions: dict


def verify_attestation(
        certificate_chain: Union[bytes, str, Sequence[Union[bytes, str]]],
        trusted_root: Union[bytes, str],
        expected_challenge: bytes) -> AttestationReport:
    """Verify a leaf-first PEM/DER chain and Android attestation claims.

    ``certificate_chain`` can be one DER certificate, concatenated PEM
    certificates, or an iterable of individual PEM/DER certificates. The
    trusted root is exactly one caller-provided PEM/DER certificate. The
    challenge is compared byte-for-byte. A cryptographically valid unlocked
    or unverified device is reported as not passing a locked-device
    requirement; its RootOfTrust is never rewritten.
    """
    if not isinstance(expected_challenge, bytes) or not expected_challenge:
        raise AttestationVerificationError("expected_challenge must be non-empty bytes")

    root_blobs = _split_certificates(trusted_root)
    if len(root_blobs) != 1:
        raise AttestationVerificationError("trusted_root must contain exactly one certificate")
    root = _parse_certificate(root_blobs[0])
    chain = [_parse_certificate(blob) for blob in _split_certificates(certificate_chain)]
    if not chain:
        raise AttestationVerificationError("certificate chain is empty")
    if len({cert.der for cert in chain}) != len(chain):
        raise AttestationVerificationError("certificate chain contains a duplicate certificate")
    if any(cert.der == root.der for cert in chain[:-1]):
        raise AttestationVerificationError("trusted root appears before the end of the certificate chain")

    _verify_chain(chain, root)
    leaf = chain[0]
    attestation_ext = leaf.extensions.get(ATTESTATION_EXTENSION_OID)
    if attestation_ext is None:
        raise AttestationVerificationError("leaf has no Android Key Attestation extension")
    attestation = _parse_key_description(attestation_ext[0])

    if not hmac.compare_digest(attestation["challenge"], expected_challenge):
        raise AttestationVerificationError("attestation challenge does not match")
    level = attestation["attestation_security_level"]
    if level not in (1, 2):
        raise AttestationVerificationError(
            "attestationSecurityLevel must be TEE (1) or StrongBox (2); "
            f"received {_security_level_name(level)} ({level})")
    root_of_trust = attestation["root_of_trust"]
    locked_pass = (root_of_trust["deviceLocked"] is True
                   and root_of_trust["verifiedBootState"]["value"] == 0)

    return AttestationReport(
        chain_verified=True,
        challenge_matches=True,
        attestation_security_level=_security_level_name(level),
        attestation_security_level_value=level,
        keymaster_security_level=_security_level_name(attestation["keymaster_security_level"]),
        keymaster_security_level_value=attestation["keymaster_security_level"],
        root_of_trust=root_of_trust,
        locked_device_requirement_passed=locked_pass,
        certificate_count=len(chain) + (0 if chain[-1].der == root.der else 1),
        trusted_root_sha256=hashlib.sha256(root.der).hexdigest(),
    )


def _split_certificates(value: Union[bytes, str, Sequence[Union[bytes, str]]]) -> list:
    if isinstance(value, (list, tuple)):
        blobs = []
        for item in value:
            blobs.extend(_split_certificates(item))
        return blobs
    if isinstance(value, str):
        raw = value.encode("ascii", "strict")
    elif isinstance(value, bytes):
        raw = value
    else:
        raise AttestationVerificationError("certificate input must be PEM/DER bytes or text")

    if b"-----BEGIN" in raw:
        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError as exc:
            raise AttestationVerificationError("PEM certificate is not ASCII") from exc
        matches = list(re.finditer(
            r"-----BEGIN CERTIFICATE-----\s*(.*?)\s*-----END CERTIFICATE-----",
            text, re.DOTALL))
        if not matches:
            raise AttestationVerificationError("no PEM CERTIFICATE block found")
        remainder = text
        for match in reversed(matches):
            remainder = remainder[:match.start()] + remainder[match.end():]
        if remainder.strip():
            raise AttestationVerificationError("unexpected data outside PEM certificates")
        out = []
        for match in matches:
            try:
                out.append(base64.b64decode(re.sub(r"\s+", "", match.group(1)), validate=True))
            except Exception as exc:  # noqa: BLE001 - convert decoder details to a stable error.
                raise AttestationVerificationError("malformed PEM certificate body") from exc
        return out

    if not raw:
        raise AttestationVerificationError("certificate input is empty")
    # DER chains are accepted as concatenated Certificate SEQUENCE values.
    out = []
    offset = 0
    while offset < len(raw):
        node, end = _read_tlv(raw, offset)
        if node.tag_class != 0 or node.tag_number != 16 or not node.constructed:
            raise AttestationVerificationError("DER certificate is not a SEQUENCE")
        out.append(node.raw)
        offset = end
    return out


def _read_tlv(data: bytes, offset: int = 0):
    start = offset
    if offset >= len(data):
        raise AttestationVerificationError("truncated DER tag")
    first = data[offset]
    offset += 1
    tag_class = first >> 6
    constructed = bool(first & 0x20)
    tag_number = first & 0x1f
    if tag_number == 0x1f:
        tag_number = 0
        count = 0
        while True:
            if offset >= len(data) or count > 4:
                raise AttestationVerificationError("truncated or oversized DER tag")
            byte = data[offset]
            offset += 1
            if count == 0 and (byte & 0x7f) == 0:
                raise AttestationVerificationError("non-canonical DER high-tag encoding")
            tag_number = (tag_number << 7) | (byte & 0x7f)
            count += 1
            if not (byte & 0x80):
                break
        if tag_number < 31:
            raise AttestationVerificationError("non-canonical DER high-tag encoding")
    if offset >= len(data):
        raise AttestationVerificationError("truncated DER length")
    first_len = data[offset]
    offset += 1
    if first_len == 0x80:
        raise AttestationVerificationError("indefinite length is not DER")
    if first_len < 0x80:
        length = first_len
    else:
        width = first_len & 0x7f
        if width == 0 or width > 4 or offset + width > len(data):
            raise AttestationVerificationError("invalid DER length")
        if data[offset] == 0:
            raise AttestationVerificationError("non-canonical DER length")
        length = int.from_bytes(data[offset:offset + width], "big")
        offset += width
        if length < 0x80:
            raise AttestationVerificationError("non-canonical DER long length")
    end = offset + length
    if end > len(data):
        raise AttestationVerificationError("truncated DER value")
    return _Tlv(tag_class, constructed, tag_number, data[offset:end], data[start:end]), end


def _children(node: _Tlv) -> list:
    if not node.constructed:
        raise AttestationVerificationError("expected constructed DER value")
    result = []
    offset = 0
    while offset < len(node.value):
        child, offset = _read_tlv(node.value, offset)
        result.append(child)
    if offset != len(node.value):
        raise AttestationVerificationError("malformed constructed DER value")
    return result


def _expect(node: _Tlv, tag_class: int, tag_number: int, constructed: Optional[bool] = None) -> None:
    if (node.tag_class != tag_class or node.tag_number != tag_number
            or (constructed is not None and node.constructed != constructed)):
        raise AttestationVerificationError(
            f"unexpected DER tag class={node.tag_class} number={node.tag_number}")


def _single(data: bytes, tag_class: int, tag_number: int, constructed: Optional[bool] = None) -> _Tlv:
    node, end = _read_tlv(data, 0)
    if end != len(data):
        raise AttestationVerificationError("trailing data after DER value")
    _expect(node, tag_class, tag_number, constructed)
    return node


def _integer(node: _Tlv, tag_number: int = 2) -> int:
    _expect(node, 0, tag_number, False)
    if not node.value:
        raise AttestationVerificationError("empty DER INTEGER/ENUMERATED")
    if len(node.value) > 1 and ((node.value[0] == 0 and not node.value[1] & 0x80)
                                or (node.value[0] == 0xff and node.value[1] & 0x80)):
        raise AttestationVerificationError("non-canonical DER INTEGER/ENUMERATED")
    value = int.from_bytes(node.value, "big", signed=True)
    if value < 0:
        raise AttestationVerificationError("negative value is not allowed here")
    return value


def _oid(node: _Tlv) -> str:
    _expect(node, 0, 6, False)
    if not node.value:
        raise AttestationVerificationError("empty DER OBJECT IDENTIFIER")
    arcs = []
    number = 0
    active = False
    for byte in node.value:
        if not active and byte == 0x80:
            raise AttestationVerificationError("non-canonical DER OID arc")
        number = (number << 7) | (byte & 0x7f)
        active = True
        if not byte & 0x80:
            arcs.append(number)
            number = 0
            active = False
    if active or not arcs:
        raise AttestationVerificationError("truncated DER OID arc")
    first_combined = arcs.pop(0)
    first = min(first_combined // 40, 2)
    second = first_combined - first * 40
    return ".".join(map(str, [first, second] + arcs))


def _parse_certificate(der: bytes) -> _Certificate:
    outer = _single(der, 0, 16, True)
    fields = _children(outer)
    if len(fields) != 3:
        raise AttestationVerificationError("X.509 Certificate must have three fields")
    tbs, outer_alg, sig_bits = fields
    _expect(tbs, 0, 16, True)
    sig_alg = _parse_algorithm(outer_alg)
    _expect(sig_bits, 0, 3, False)
    if len(sig_bits.value) < 2 or sig_bits.value[0] != 0:
        raise AttestationVerificationError("X.509 signature BIT STRING has unused bits")

    items = _children(tbs)
    index = 1 if items and items[0].tag_class == 2 and items[0].tag_number == 0 else 0
    if len(items) < index + 6:
        raise AttestationVerificationError("truncated X.509 TBSCertificate")
    if index:
        _expect(items[0], 2, 0, True)
        version = _children(items[0])
        if len(version) != 1 or _integer(version[0]) != 2:
            raise AttestationVerificationError("attestation certificates must use X.509 version 3")
    # serial, signature algorithm, issuer, validity, subject, subjectPublicKeyInfo
    _expect(items[index], 0, 2, False)
    if _integer(items[index]) == 0:
        raise AttestationVerificationError("X.509 serial number must be positive")
    tbs_alg = _parse_algorithm(items[index + 1])
    if tbs_alg != sig_alg:
        raise AttestationVerificationError("inner and outer certificate signature algorithms differ")
    _expect(items[index + 2], 0, 16, True)
    issuer = items[index + 2].raw
    _expect(items[index + 3], 0, 16, True)
    validity = _children(items[index + 3])
    if len(validity) != 2:
        raise AttestationVerificationError("invalid X.509 validity interval")
    not_before, not_after = (_parse_time(item) for item in validity)
    if not_before > not_after:
        raise AttestationVerificationError("X.509 validity interval is inverted")
    _expect(items[index + 4], 0, 16, True)
    subject = items[index + 4].raw
    public_key = _parse_spki(items[index + 5])

    extensions = {}
    for item in items[index + 6:]:
        if item.tag_class == 2 and item.tag_number == 3:
            _expect(item, 2, 3, True)
            wrapped = _children(item)
            if len(wrapped) != 1:
                raise AttestationVerificationError("invalid X.509 extensions wrapper")
            _expect(wrapped[0], 0, 16, True)
            for ext in _children(wrapped[0]):
                _expect(ext, 0, 16, True)
                parts = _children(ext)
                if len(parts) not in (2, 3):
                    raise AttestationVerificationError("malformed X.509 extension")
                oid = _oid(parts[0])
                cursor = 1
                critical = False
                if parts[cursor].tag_class == 0 and parts[cursor].tag_number == 1:
                    critical = _boolean(parts[cursor])
                    cursor += 1
                if cursor != len(parts) - 1:
                    raise AttestationVerificationError("malformed X.509 extension fields")
                _expect(parts[cursor], 0, 4, False)
                if oid in extensions:
                    raise AttestationVerificationError(f"duplicate X.509 extension {oid}")
                if critical and oid not in _SUPPORTED_NON_CRITICAL:
                    raise AttestationVerificationError(f"unsupported critical X.509 extension {oid}")
                extensions[oid] = (parts[cursor].value, critical)
    return _Certificate(
        der=der,
        tbs=tbs.raw,
        issuer=issuer,
        subject=subject,
        not_before=not_before,
        not_after=not_after,
        signature_oid=sig_alg,
        signature=sig_bits.value[1:],
        public_key=public_key,
        extensions=extensions,
    )


def _parse_algorithm(node: _Tlv) -> str:
    _expect(node, 0, 16, True)
    fields = _children(node)
    if not fields:
        raise AttestationVerificationError("empty X.509 AlgorithmIdentifier")
    # Parameters are allowed by the relevant RSA and EC algorithm identifiers.
    return _oid(fields[0])


def _parse_time(node: _Tlv) -> _datetime.datetime:
    if node.tag_class != 0 or node.constructed or node.tag_number not in (23, 24):
        raise AttestationVerificationError("unsupported X.509 validity time")
    try:
        text = node.value.decode("ascii")
        if not text.endswith("Z"):
            raise ValueError("timezone must be Z")
        if node.tag_number == 23:
            if len(text) != 13:
                raise ValueError("UTCTime must include seconds")
            year = int(text[:2])
            year = 1900 + year if year >= 50 else 2000 + year
            value = _datetime.datetime.strptime(str(year) + text[2:], "%Y%m%d%H%M%SZ")
        else:
            value = _datetime.datetime.strptime(text, "%Y%m%d%H%M%SZ")
        return value.replace(tzinfo=_datetime.timezone.utc)
    except (UnicodeDecodeError, ValueError) as exc:
        raise AttestationVerificationError("malformed X.509 validity time") from exc


def _parse_spki(node: _Tlv) -> tuple:
    _expect(node, 0, 16, True)
    fields = _children(node)
    if len(fields) != 2:
        raise AttestationVerificationError("malformed SubjectPublicKeyInfo")
    alg = _children(fields[0])
    if not alg:
        raise AttestationVerificationError("empty public-key AlgorithmIdentifier")
    key_oid = _oid(alg[0])
    _expect(fields[1], 0, 3, False)
    if not fields[1].value or fields[1].value[0] != 0:
        raise AttestationVerificationError("public-key BIT STRING has unused bits")
    encoded_key = fields[1].value[1:]
    if key_oid == "1.2.840.113549.1.1.1":  # rsaEncryption
        rsa = _single(encoded_key, 0, 16, True)
        values = _children(rsa)
        if len(values) != 2:
            raise AttestationVerificationError("malformed RSA public key")
        modulus, exponent = (_integer(value) for value in values)
        if modulus <= 0 or exponent < 3 or exponent % 2 == 0:
            raise AttestationVerificationError("invalid RSA public key values")
        return ("rsa", modulus, exponent)
    if key_oid == "1.2.840.10045.2.1":  # id-ecPublicKey
        if len(alg) != 2:
            raise AttestationVerificationError("EC public key lacks a named curve")
        curve_oid = _oid(alg[1])
        curve = _curve(curve_oid)
        width = curve[0]
        if len(encoded_key) != 1 + width * 2 or encoded_key[0] != 4:
            raise AttestationVerificationError("only uncompressed P-256/P-384 EC keys are supported")
        point = (int.from_bytes(encoded_key[1:1 + width], "big"),
                 int.from_bytes(encoded_key[1 + width:], "big"))
        if not _point_is_on_curve(point, curve):
            raise AttestationVerificationError("EC public key is not on its named curve")
        return ("ec", curve, point)
    raise AttestationVerificationError(f"unsupported certificate public-key algorithm {key_oid}")


def _verify_chain(chain: list, root: _Certificate) -> None:
    all_certs = list(chain)
    if chain[-1].der == root.der:
        all_certs = chain[:-1]
    if not all_certs:
        raise AttestationVerificationError("chain contains only the trusted root, no attested leaf")
    now = _datetime.datetime.now(_datetime.timezone.utc)
    for cert in chain:
        if now < cert.not_before or now > cert.not_after:
            raise AttestationVerificationError("certificate is outside its validity interval")
        _check_critical_extensions(cert)
    if now < root.not_before or now > root.not_after:
        raise AttestationVerificationError("trusted root is outside its validity interval")
    _require_ca(root)

    issuers = all_certs[1:] + [root]
    for issuer_index, (child, issuer) in enumerate(zip(all_certs, issuers)):
        if child.issuer != issuer.subject:
            raise AttestationVerificationError("certificate issuer name does not match next certificate")
        path_length = _require_ca(issuer)
        subordinate_cas = sum(_basic_constraints(cert)[0]
                             for cert in all_certs[1:issuer_index + 1])
        if path_length is not None and subordinate_cas > path_length:
            raise AttestationVerificationError("certificate path exceeds issuer pathLenConstraint")
        _check_authority_key_id(child, issuer)
        _verify_signature(child, issuer.public_key)


def _check_critical_extensions(cert: _Certificate) -> None:
    for oid, (_value, critical) in cert.extensions.items():
        if critical and oid not in _SUPPORTED_NON_CRITICAL:
            raise AttestationVerificationError(f"unsupported critical X.509 extension {oid}")


def _basic_constraints(cert: _Certificate) -> tuple:
    extension = cert.extensions.get(_BASIC_CONSTRAINTS_OID)
    if extension is None:
        return False, None
    basic = _single(extension[0], 0, 16, True)
    fields = _children(basic)
    is_ca = False
    if fields and fields[0].tag_class == 0 and fields[0].tag_number == 1:
        is_ca = _boolean(fields.pop(0))
    if not is_ca:
        raise AttestationVerificationError("issuer certificate is not a CA")
    path_length = None
    if fields:
        path_length = _integer(fields.pop(0))
        if not is_ca:
            raise AttestationVerificationError("BasicConstraints pathLenConstraint on a non-CA")
    if fields:
        raise AttestationVerificationError("malformed BasicConstraints")
    return is_ca, path_length


def _require_ca(cert: _Certificate) -> Optional[int]:
    is_ca, path_length = _basic_constraints(cert)
    if not is_ca:
        raise AttestationVerificationError("issuer certificate is not a CA")
    usage = cert.extensions.get(_KEY_USAGE_OID)
    if usage is not None:
        bits = _single(usage[0], 0, 3, False).value
        if len(bits) < 2 or bits[0] > 7 or not (bits[1] & (1 << (7 - 5))):
            raise AttestationVerificationError("issuer KeyUsage does not permit certificate signing")
    return path_length


def _check_authority_key_id(child: _Certificate, issuer: _Certificate) -> None:
    authority = child.extensions.get(_AUTHORITY_KEY_ID_OID)
    subject = issuer.extensions.get(_SUBJECT_KEY_ID_OID)
    if authority is None or subject is None:
        return
    fields = _children(_single(authority[0], 0, 16, True))
    authority_key = next((field.value for field in fields
                          if field.tag_class == 2 and field.tag_number == 0), None)
    subject_key = _single(subject[0], 0, 4, False).value
    if authority_key is not None and authority_key != subject_key:
        raise AttestationVerificationError("AuthorityKeyIdentifier does not match issuer SubjectKeyIdentifier")


def _verify_signature(cert: _Certificate, public_key: tuple) -> None:
    rsa_hashes = {
        "1.2.840.113549.1.1.11": "sha256",
        "1.2.840.113549.1.1.12": "sha384",
        "1.2.840.113549.1.1.13": "sha512",
    }
    ecdsa_hashes = {
        "1.2.840.10045.4.3.2": "sha256",
        "1.2.840.10045.4.3.3": "sha384",
        "1.2.840.10045.4.3.4": "sha512",
    }
    if cert.signature_oid in rsa_hashes and public_key[0] == "rsa":
        digest_name = rsa_hashes[cert.signature_oid]
        modulus, exponent = public_key[1:]
        width = (modulus.bit_length() + 7) // 8
        if len(cert.signature) != width:
            raise AttestationVerificationError("RSA certificate signature has the wrong length")
        signature = int.from_bytes(cert.signature, "big")
        if signature >= modulus:
            raise AttestationVerificationError("RSA certificate signature is out of range")
        encoded = pow(signature, exponent, modulus).to_bytes(width, "big")
        digest_info_prefix = {
            "sha256": bytes.fromhex("3031300d060960864801650304020105000420"),
            "sha384": bytes.fromhex("3041300d060960864801650304020205000430"),
            "sha512": bytes.fromhex("3051300d060960864801650304020305000440"),
        }[digest_name]
        expected = digest_info_prefix + hashlib.new(digest_name, cert.tbs).digest()
        padding_length = width - len(expected) - 3
        if padding_length < 8:
            raise AttestationVerificationError("RSA issuer key is too short for PKCS#1 v1.5")
        wanted = b"\x00\x01" + b"\xff" * padding_length + b"\x00" + expected
        if not hmac.compare_digest(encoded, wanted):
            raise AttestationVerificationError("certificate RSA signature verification failed")
        return
    if cert.signature_oid in ecdsa_hashes and public_key[0] == "ec":
        if not _verify_ecdsa(cert.signature, cert.tbs, ecdsa_hashes[cert.signature_oid],
                             public_key[1], public_key[2]):
            raise AttestationVerificationError("certificate ECDSA signature verification failed")
        return
    raise AttestationVerificationError("certificate signature algorithm and issuer key are unsupported or mismatched")


def _verify_ecdsa(signature: bytes, message: bytes, digest_name: str,
                  curve: tuple, public_point: tuple) -> bool:
    try:
        values = _children(_single(signature, 0, 16, True))
        if len(values) != 2:
            return False
        r, s = (_integer(value) for value in values)
        width, p, a, b, gx, gy, order = curve
        if not (1 <= r < order and 1 <= s < order):
            return False
        z = int.from_bytes(hashlib.new(digest_name, message).digest(), "big")
        inverse = pow(s, -1, order)
        point = _point_add(
            _point_mul((z * inverse) % order, (gx, gy), curve),
            _point_mul((r * inverse) % order, public_point, curve), curve)
        return point is not None and point[0] % order == r
    except (AttestationVerificationError, ValueError, ZeroDivisionError):
        return False


def _curve(oid: str) -> tuple:
    if oid == "1.2.840.10045.3.1.7":  # secp256r1 / prime256v1
        p = int("FFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF", 16)
        return (32, p, p - 3,
                int("5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B", 16),
                int("6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296", 16),
                int("4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5", 16),
                int("FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551", 16))
    if oid == "1.3.132.0.34":  # secp384r1
        p = int("FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFFFF0000000000000000FFFFFFFF", 16)
        return (48, p, p - 3,
                int("B3312FA7E23EE7E4988E056BE3F82D19181D9C6EFE8141120314088F5013875AC656398D8A2ED19D2A85C8EDD3EC2AEF", 16),
                int("AA87CA22BE8B05378EB1C71EF320AD746E1D3B628BA79B9859F741E082542A385502F25DBF55296C3A545E3872760AB7", 16),
                int("3617DE4A96262C6F5D9E98BF9292DC29F8F41DBD289A147CE9DA3113B5F0B8C00A60B1CE1D7E819D7A431D7C90EA0E5F", 16),
                int("FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFC7634D81F4372DDF581A0DB248B0A77AECEC196ACCC52973", 16))
    raise AttestationVerificationError(f"unsupported named EC curve {oid}")


def _point_is_on_curve(point: tuple, curve: tuple) -> bool:
    x, y = point
    _width, p, a, b, _gx, _gy, _order = curve
    return (0 <= x < p and 0 <= y < p and (y * y - (x * x * x + a * x + b)) % p == 0)


def _point_add(left: Optional[tuple], right: Optional[tuple], curve: tuple) -> Optional[tuple]:
    if left is None:
        return right
    if right is None:
        return left
    _width, p, a, _b, _gx, _gy, _order = curve
    x1, y1 = left
    x2, y2 = right
    if x1 == x2 and (y1 + y2) % p == 0:
        return None
    if left == right:
        slope = ((3 * x1 * x1 + a) * pow(2 * y1, -1, p)) % p
    else:
        slope = ((y2 - y1) * pow((x2 - x1) % p, -1, p)) % p
    x3 = (slope * slope - x1 - x2) % p
    y3 = (slope * (x1 - x3) - y1) % p
    return x3, y3


def _point_mul(scalar: int, point: tuple, curve: tuple) -> Optional[tuple]:
    result = None
    addend = point
    while scalar:
        if scalar & 1:
            result = _point_add(result, addend, curve)
        addend = _point_add(addend, addend, curve)
        scalar >>= 1
    return result


def _parse_key_description(raw: bytes) -> dict:
    fields = _children(_single(raw, 0, 16, True))
    if len(fields) != 8:
        raise AttestationVerificationError("Android KeyDescription must contain eight fields")
    _integer(fields[0])
    attestation_level = _integer(fields[1], 10)
    _integer(fields[2])
    keymaster_level = _integer(fields[3], 10)
    _expect(fields[4], 0, 4, False)
    _expect(fields[5], 0, 4, False)
    _expect(fields[6], 0, 16, True)
    _expect(fields[7], 0, 16, True)

    roots = []
    for location, authorization_list in (("softwareEnforced", fields[6]), ("teeEnforced", fields[7])):
        for authorization in _children(authorization_list):
            if authorization.tag_class == 2 and authorization.tag_number == 704:
                if not authorization.constructed:
                    raise AttestationVerificationError("RootOfTrust authorization is not explicit")
                wrapped = _children(authorization)
                if len(wrapped) != 1:
                    raise AttestationVerificationError("RootOfTrust explicit wrapper is malformed")
                roots.append((location, wrapped[0]))
    if len(roots) != 1 or roots[0][0] != "teeEnforced":
        raise AttestationVerificationError("exactly one TEE-enforced RootOfTrust is required")

    root_values = _children(roots[0][1])
    if len(root_values) not in (3, 4):
        raise AttestationVerificationError("RootOfTrust must contain three or four fields")
    _expect(root_values[0], 0, 4, False)
    device_locked = _boolean(root_values[1])
    state_value = _integer(root_values[2], 10)
    boot_hash = None
    if len(root_values) == 4:
        _expect(root_values[3], 0, 4, False)
        boot_hash = root_values[3].value.hex()
    state_name = {
        0: "Verified",
        1: "SelfSigned",
        2: "Unverified",
        3: "Failed",
    }.get(state_value, f"Unknown({state_value})")
    return {
        "attestation_security_level": attestation_level,
        "keymaster_security_level": keymaster_level,
        "challenge": fields[4].value,
        "root_of_trust": {
            "verifiedBootKey": root_values[0].value.hex(),
            "deviceLocked": device_locked,
            "verifiedBootState": {"name": state_name, "value": state_value},
            "bootloaderState": state_name,
            "verifiedBootHash": boot_hash,
        },
    }


def _boolean(node: _Tlv) -> bool:
    _expect(node, 0, 1, False)
    if len(node.value) != 1 or node.value[0] not in (0, 0xff):
        raise AttestationVerificationError("malformed or non-canonical DER BOOLEAN")
    return node.value[0] == 0xff


def _security_level_name(value: int) -> str:
    return {0: "Software", 1: "TEE", 2: "StrongBox"}.get(value, f"Unknown({value})")

