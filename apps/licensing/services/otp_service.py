import hashlib
import hmac
import logging
import re
import secrets
from datetime import timedelta
from typing import Dict, Optional, Tuple

from django.conf import settings
from django.utils import timezone

from apps.licensing.models import OtpChallenge

logger = logging.getLogger(__name__)

OTP_TTL_MINUTES = 5
MAX_OTPS_PER_WINDOW = 5
RATE_WINDOW_MINUTES = 15


def normalize_mobile(raw: str) -> str:
    cleaned = re.sub(r'[\s\-\+\(\)]', '', raw or '')
    if cleaned.startswith('91') and len(cleaned) == 12:
        cleaned = cleaned[2:]
    elif cleaned.startswith('0') and len(cleaned) == 11:
        cleaned = cleaned[1:]
    return cleaned


def _hash_otp(salt: str, code: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode('utf-8')).hexdigest()


def _deliver_otp(mobile_number: str, code: str, purpose: str) -> str:
    """
    Pluggable OTP delivery adapter.
    Set LICENSING_OTP_PROVIDER to 'msg91' / 'whatsapp' / 'twilio' in production.
    """
    provider = getattr(settings, 'LICENSING_OTP_PROVIDER', 'console').strip().lower()
    if provider == 'console':
        logger.info("[OTP-DEV] mobile=******%s purpose=%s otp=%s", mobile_number[-4:], purpose, code)
        return 'console'
    # Production hook — replace or extend with provider SDK call
    logger.warning("OTP provider '%s' adapter not yet configured; delivery queued.", provider)
    return provider


def issue_otp(mobile_raw: str, purpose: str = 'RECOVERY', ip_address: Optional[str] = None) -> Tuple[bool, Dict]:
    """
    Creates and delivers a rate-limited, salted-hash 6-digit OTP challenge.
    Never leaks whether a mobile number has a licence (enumeration-safe).
    """
    mobile = normalize_mobile(mobile_raw)
    if not re.match(r'^[6-9]\d{9}$', mobile):
        return False, {'error': 'Enter a valid 10-digit Indian mobile number.', 'code': 'INVALID_MOBILE'}

    window_start = timezone.now() - timedelta(minutes=RATE_WINDOW_MINUTES)
    recent_count = OtpChallenge.objects.filter(
        mobile_number=mobile,
        purpose=purpose,
        created_at__gte=window_start,
    ).count()
    if recent_count >= MAX_OTPS_PER_WINDOW:
        return False, {
            'error': 'Too many OTP requests. Please wait a few minutes and try again.',
            'code': 'RATE_LIMITED',
        }

    # Invalidate older unconsumed OTPs for same mobile & purpose
    OtpChallenge.objects.filter(
        mobile_number=mobile,
        purpose=purpose,
        is_consumed=False,
    ).update(is_consumed=True)

    code = f"{secrets.randbelow(900000) + 100000}"
    salt = secrets.token_hex(16)
    expires_at = timezone.now() + timedelta(minutes=OTP_TTL_MINUTES)

    OtpChallenge.objects.create(
        mobile_number=mobile,
        purpose=purpose,
        code_hash=_hash_otp(salt, code),
        salt=salt,
        ip_address=ip_address,
        expires_at=expires_at,
    )

    provider = _deliver_otp(mobile, code, purpose)
    result: Dict = {
        'sent': True,
        'expires_in_seconds': OTP_TTL_MINUTES * 60,
        'masked_mobile': f"******{mobile[-4:]}",
        'message': 'If a licence is registered to this number, a 6-digit verification code has been sent.',
    }
    # Expose dev_otp ONLY when explicitly in DEBUG + console dev provider
    if getattr(settings, 'DEBUG', False) and provider == 'console':
        result['dev_otp'] = code
    return True, result


def verify_otp(mobile_raw: str, code_raw: str, purpose: str = 'RECOVERY') -> Tuple[bool, str, str]:
    """
    Verifies a 6-digit OTP challenge safely with constant-time comparison and attempt limits.
    Returns (ok, normalized_mobile, error_code).
    """
    mobile = normalize_mobile(mobile_raw)
    code = re.sub(r'\D', '', code_raw or '')
    if not re.match(r'^[6-9]\d{9}$', mobile) or len(code) != 6:
        return False, mobile, 'INVALID_OTP'

    challenge = (
        OtpChallenge.objects.filter(
            mobile_number=mobile,
            purpose=purpose,
            is_consumed=False,
        )
        .order_by('-created_at')
        .first()
    )
    if not challenge:
        return False, mobile, 'OTP_NOT_FOUND'

    if timezone.now() >= challenge.expires_at:
        challenge.is_consumed = True
        challenge.save(update_fields=['is_consumed'])
        return False, mobile, 'OTP_EXPIRED'

    if challenge.attempts >= challenge.max_attempts:
        challenge.is_consumed = True
        challenge.save(update_fields=['is_consumed'])
        return False, mobile, 'OTP_MAX_ATTEMPTS'

    challenge.attempts += 1
    expected_hash = _hash_otp(challenge.salt, code)
    if not hmac.compare_digest(expected_hash, challenge.code_hash):
        if challenge.attempts >= challenge.max_attempts:
            challenge.is_consumed = True
        challenge.save(update_fields=['attempts', 'is_consumed'])
        return False, mobile, 'INVALID_OTP'

    challenge.is_consumed = True
    challenge.save(update_fields=['attempts', 'is_consumed'])
    return True, mobile, ''
