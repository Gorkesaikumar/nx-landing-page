import base64
import hashlib
import json
import secrets
from typing import Any, Dict, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from django.conf import settings

KEY_ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
ACTIVATION_CODE_PREFIX = 'NXA1'


def canonicalize_json(obj: Any) -> str:
    """
    Deterministic canonical JSON matching NextoraMiniPOS `canonicalizeJson`
    and NEXTORA-POS-MANAGER `canonicalizeJson`.
    """
    if obj is None or not isinstance(obj, (dict, list)):
        return json.dumps(obj, ensure_ascii=False)
    if isinstance(obj, list):
        return '[' + ','.join(canonicalize_json(item) for item in obj) + ']'
    keys = sorted(obj.keys())
    return '{' + ','.join(json.dumps(k, ensure_ascii=False) + ':' + canonicalize_json(obj[k]) for k in keys) + '}'


def generate_license_key(prefix: str = 'NXMV') -> str:
    """Generates a cryptographically random licence key: NXMV-XXXX-XXXX-XXXX."""
    groups = [
        ''.join(secrets.choice(KEY_ALPHABET) for _ in range(4))
        for _ in range(3)
    ]
    return f"{prefix}-{'-'.join(groups)}"


def _load_keypair() -> Tuple[Ed25519PrivateKey, Ed25519PublicKey, str]:
    """
    Loads the Ed25519 signing keypair from environment settings.
    NEVER logs or exposes the private key.
    """
    priv_b64 = getattr(settings, 'LICENSING_ED25519_PRIVATE_KEY_B64', '').strip()
    if not priv_b64:
        raise RuntimeError(
            'LICENSING_ED25519_PRIVATE_KEY_B64 is not configured in the environment.'
        )

    priv_bytes = base64.b64decode(priv_b64)
    private_key = Ed25519PrivateKey.from_private_bytes(priv_bytes)
    public_key = private_key.public_key()
    pub_pem = (
        public_key.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode('utf-8')
        .strip()
        .replace('\r\n', '\n')
    )
    fingerprint = hashlib.sha256(pub_pem.encode('utf-8')).hexdigest()
    return private_key, public_key, fingerprint


def key_id_from_fingerprint(fingerprint: str) -> str:
    """Short stable key identifier derived from the SHA-256 public key fingerprint."""
    return (fingerprint or '')[:16]


def get_public_key_info() -> Dict[str, str]:
    """Returns safe public verification key metadata."""
    _, public_key, fingerprint = _load_keypair()
    pub_raw_b64 = base64.b64encode(
        public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ).decode('ascii')
    pub_pem = (
        public_key.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode('utf-8')
        .strip()
        .replace('\r\n', '\n')
    )
    return {
        'algorithm': 'Ed25519',
        'keyId': key_id_from_fingerprint(fingerprint),
        'publicKeyBase64': pub_raw_b64,
        'publicKeyPem': pub_pem,
        'fingerprint': fingerprint,
    }


def sign_license_envelope(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Signs a licence activation payload with the central server's Ed25519 private key.
    Produces a LicenseEnvelope schema v1 fully verifiable offline by NextoraMiniPOS.
    """
    private_key, _, fingerprint = _load_keypair()
    key_id = key_id_from_fingerprint(fingerprint)
    signed_payload = dict(payload)
    signed_payload.setdefault('keyId', key_id)
    signed_payload.setdefault('entitlements', ['ALL'])
    canonical = canonicalize_json(signed_payload)
    signature_bytes = private_key.sign(canonical.encode('utf-8'))
    signature_b64 = base64.b64encode(signature_bytes).decode('ascii')

    return {
        'schemaVersion': 1,
        'payload': signed_payload,
        'signature': signature_b64,
        'algorithm': 'Ed25519',
        'keyId': key_id,
        'publicKeyFingerprint': fingerprint,
    }


def verify_license_envelope(envelope: Dict[str, Any], public_key_b64: str = '') -> Tuple[bool, str]:
    """Verifies an Ed25519 LicenseEnvelope signature and fingerprint."""
    if not isinstance(envelope, dict):
        return False, 'INVALID_FORMAT'
    if envelope.get('algorithm') != 'Ed25519':
        return False, 'UNSUPPORTED_ALGORITHM'

    payload = envelope.get('payload')
    signature_b64 = envelope.get('signature')
    if not isinstance(payload, dict) or not isinstance(signature_b64, str):
        return False, 'INVALID_FORMAT'

    if public_key_b64:
        pub_key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
        pub_pem = (
            pub_key.public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode('utf-8')
            .strip()
            .replace('\r\n', '\n')
        )
        expected_fp = hashlib.sha256(pub_pem.encode('utf-8')).hexdigest()
    else:
        _, pub_key, expected_fp = _load_keypair()

    if envelope.get('publicKeyFingerprint') != expected_fp:
        return False, 'PUBLIC_KEY_MISMATCH'

    canonical = canonicalize_json(payload)
    try:
        sig_bytes = base64.b64decode(signature_b64)
        pub_key.verify(sig_bytes, canonical.encode('utf-8'))
        return True, 'VALID'
    except (InvalidSignature, ValueError):
        return False, 'SIGNATURE_INVALID'


def encode_activation_code(envelope: Dict[str, Any]) -> str:
    """Encodes a signed LicenseEnvelope into `NXA1-<base64>` offline activation code."""
    canonical = canonicalize_json(envelope)
    b64 = base64.b64encode(canonical.encode('utf-8')).decode('ascii')
    return f"{ACTIVATION_CODE_PREFIX}-{b64}"


def verify_device_bound_certificate(
    envelope: Dict[str, Any],
    expected_installation_id: str,
    expected_product_codes: Tuple[str, ...] = ('NEXTORA_MINI_POS', 'NXMV', 'NEXTORA_MOBILE'),
    public_key_b64: str = '',
) -> Tuple[bool, str]:
    """Verifies signature, product ID, and strict Installation ID binding."""
    ok, reason = verify_license_envelope(envelope, public_key_b64=public_key_b64)
    if not ok:
        return False, reason

    payload = envelope['payload']
    product_code = str(payload.get('productCode') or '').strip().upper()
    if product_code not in expected_product_codes:
        return False, 'PRODUCT_MISMATCH'

    bound_id = str(payload.get('installationId') or '').strip().upper().replace(' ', '')
    target_id = (expected_installation_id or '').strip().upper().replace(' ', '')
    if not bound_id or bound_id == '*' or bound_id != target_id:
        return False, 'INSTALLATION_ID_MISMATCH'

    return True, 'VALID'
