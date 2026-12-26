"""
Stateless HMAC-SHA256 access tokens + server-stored hashed opaque refresh tokens.
Zero external JWT dependency; uses Django SECRET_KEY with dedicated domain separation.
"""
import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import timedelta
from typing import Optional, Tuple

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import authentication, exceptions

from .models import AccountAuditLog, RefreshTokenSession, RegisteredDevice

ACCESS_TOKEN_TTL_SECONDS = int(getattr(settings, 'ACCOUNT_ACCESS_TOKEN_TTL_SECONDS', 3600))  # 1 hour
REFRESH_TOKEN_TTL_DAYS = int(getattr(settings, 'ACCOUNT_REFRESH_TOKEN_TTL_DAYS', 30))


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def _b64u_decode(val: str) -> bytes:
    pad = '=' * (-len(val) % 4)
    return base64.urlsafe_b64decode((val + pad).encode('ascii'))


def _signing_key() -> bytes:
    return hashlib.sha256(f'nextora-account-jwt-v1:{settings.SECRET_KEY}'.encode('utf-8')).digest()


def hash_opaque_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode('utf-8')).hexdigest()


def create_access_token(
    user_id: int,
    session_uuid: str,
    device_uuid: Optional[str] = None,
    device_role: str = '',
    permission_version: int = 1,
) -> Tuple[str, int]:
    now = int(time.time())
    exp = now + ACCESS_TOKEN_TTL_SECONDS
    header = {'alg': 'HS256', 'typ': 'JWT'}
    payload = {
        'sub': str(user_id),
        'sid': session_uuid,
        'did': device_uuid or '',
        'role': device_role or '',
        'pv': int(permission_version or 1),
        'iat': now,
        'exp': exp,
        'jti': uuid.uuid4().hex,
    }
    signing_input = f"{_b64u_encode(json.dumps(header, separators=(',', ':')).encode())}.{_b64u_encode(json.dumps(payload, separators=(',', ':')).encode())}"
    sig = hmac.new(_signing_key(), signing_input.encode('ascii'), hashlib.sha256).digest()
    return f'{signing_input}.{_b64u_encode(sig)}', exp


def decode_access_token(token: str) -> dict:
    parts = token.split('.')
    if len(parts) != 3:
        raise exceptions.AuthenticationFailed('Malformed access token.')
    signing_input = f'{parts[0]}.{parts[1]}'
    expected_sig = hmac.new(_signing_key(), signing_input.encode('ascii'), hashlib.sha256).digest()
    actual_sig = _b64u_decode(parts[2])
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise exceptions.AuthenticationFailed('Invalid access token signature.')
    try:
        payload = json.loads(_b64u_decode(parts[1]).decode('utf-8'))
    except Exception:
        raise exceptions.AuthenticationFailed('Invalid access token payload.')
    if int(payload.get('exp', 0)) <= int(time.time()):
        raise exceptions.AuthenticationFailed('Access token expired.')
    return payload


def issue_token_pair(
    user,
    device: Optional[RegisteredDevice] = None,
    ip_address: str = '',
    user_agent: str = '',
    family_id: Optional[str] = None,
) -> dict:
    """Issues a short-lived access token + hashed DB-backed refresh token."""
    raw_refresh = secrets.token_urlsafe(48)
    token_hash = hash_opaque_token(raw_refresh)
    session_uuid = str(uuid.uuid4())
    refresh_expires = timezone.now() + timedelta(days=REFRESH_TOKEN_TTL_DAYS)

    session = RefreshTokenSession.objects.create(
        session_uuid=session_uuid,
        user=user,
        device=device,
        token_hash=token_hash,
        family_id=family_id or str(uuid.uuid4()),
        ip_address=ip_address or None,
        user_agent=(user_agent or '')[:255],
        expires_at=refresh_expires,
    )
    access_token, access_exp = create_access_token(
        user_id=user.pk,
        session_uuid=session.session_uuid,
        device_uuid=device.device_uuid if device else None,
        device_role=device.device_role if device else '',
        permission_version=device.permission_version if device else 1,
    )
    return {
        'access_token': access_token,
        'access_expires_at': access_exp,
        'refresh_token': raw_refresh,
        'refresh_expires_at': refresh_expires.isoformat(),
        'session_id': session.session_uuid,
        'token_type': 'Bearer',
    }


def rotate_refresh_token(raw_refresh: str, ip_address: str = '', user_agent: str = '') -> Tuple[bool, dict, int]:
    """Rotates refresh token atomically. Reusing a revoked token revokes the entire family."""
    if not raw_refresh:
        return False, {'error': 'refresh_token is required.', 'code': 'INVALID_TOKEN'}, 400

    token_hash = hash_opaque_token(raw_refresh.strip())
    now = timezone.now()
    session = (
        RefreshTokenSession.objects.select_related('user', 'device')
        .filter(token_hash=token_hash)
        .first()
    )
    if not session:
        return False, {'error': 'Invalid refresh token.', 'code': 'INVALID_TOKEN'}, 401

    if session.revoked_at is not None:
        # Token reuse detected -> revoke entire token family
        RefreshTokenSession.objects.filter(family_id=session.family_id, revoked_at__isnull=True).update(revoked_at=now)
        AccountAuditLog.objects.create(
            user=session.user,
            event_type='TOKEN_REUSE_DETECTED',
            actor='Security',
            ip_address=ip_address or None,
            metadata={'family_id': session.family_id},
        )
        return False, {'error': 'Session invalidated. Please sign in again.', 'code': 'TOKEN_REUSED'}, 401

    if now >= session.expires_at:
        return False, {'error': 'Refresh token expired. Please sign in again.', 'code': 'TOKEN_EXPIRED'}, 401

    user = session.user
    profile = getattr(user, 'nextora_profile', None)
    if not user.is_active or (profile and profile.is_suspended):
        return False, {'error': 'Account is suspended or inactive.', 'code': 'ACCOUNT_SUSPENDED'}, 403

    if session.device and session.device.status != 'ACTIVE':
        return False, {'error': 'This device has been revoked. Please sign in again.', 'code': 'DEVICE_REVOKED'}, 403

    new_pair = issue_token_pair(
        user=user,
        device=session.device,
        ip_address=ip_address,
        user_agent=user_agent,
        family_id=session.family_id,
    )
    new_hash = hash_opaque_token(new_pair['refresh_token'])
    session.revoked_at = now
    session.replaced_by_hash = new_hash
    session.save(update_fields=['revoked_at', 'replaced_by_hash'])

    AccountAuditLog.objects.create(
        user=user,
        event_type='TOKEN_REFRESHED',
        actor=user.username,
        ip_address=ip_address or None,
        installation_id=session.device.installation_id if session.device else '',
    )
    return True, {'success': True, **new_pair}, 200


class AccountJWTAuthentication(authentication.BaseAuthentication):
    """DRF authentication verifying Bearer access token, account status, and device status."""

    def authenticate_header(self, request):
        return 'Bearer'

    def authenticate(self, request):
        auth_header = request.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            return None
        token = auth_header[7:].strip()
        if not token:
            return None

        payload = decode_access_token(token)
        User = get_user_model()
        try:
            user = User.objects.get(pk=int(payload['sub']))
        except (User.DoesNotExist, ValueError, KeyError):
            raise exceptions.AuthenticationFailed('User not found.')

        if not user.is_active:
            raise exceptions.AuthenticationFailed('Account is disabled.')

        profile = getattr(user, 'nextora_profile', None)
        if profile and profile.is_suspended:
            raise exceptions.AuthenticationFailed('Account is suspended.')

        # Check session wasn't revoked (e.g. logout)
        sid = payload.get('sid')
        if sid:
            sess = RefreshTokenSession.objects.filter(session_uuid=sid).first()
            if sess and sess.revoked_at is not None:
                raise exceptions.AuthenticationFailed('Session has been revoked.')

        # Check bound device wasn't revoked and attach live device (role/permission_version are always authoritative from DB)
        did = payload.get('did')
        if did:
            dev = (
                RegisteredDevice.objects.select_related('subscription', 'restaurant', 'customer')
                .filter(device_uuid=did)
                .first()
            )
            if dev and dev.status != 'ACTIVE':
                raise exceptions.AuthenticationFailed('Device has been revoked.')
            request._nextora_registered_device = dev

        request.account_token_payload = payload
        return (user, token)
