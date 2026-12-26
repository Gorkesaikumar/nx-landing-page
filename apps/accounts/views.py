import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    AccountAuditLog,
    CustomerProfile,
    PasswordResetToken,
    RefreshTokenSession,
    RegisteredDevice,
)
from .permissions import get_device_permissions
from .restaurant_service import get_restaurant_for_subscription, serialize_restaurant_profile
from .services import (
    LOGIN_LOCKOUT_MINUTES,
    MAX_FAILED_LOGIN_ATTEMPTS,
    build_subscription_status_payload,
    get_primary_subscription,
    issue_device_challenge,
    register_or_replace_device,
    revoke_registered_device,
    serialize_device,
    verify_device_challenge,
)
from .tokens import (
    AccountJWTAuthentication,
    hash_opaque_token,
    issue_token_pair,
    rotate_refresh_token,
)

User = get_user_model()


def _client_ip(request) -> str:
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR') or ''


def _current_device_from_request(request):
    payload = getattr(request, 'account_token_payload', {}) or {}
    did = payload.get('did') or ''
    if did:
        return RegisteredDevice.objects.filter(device_uuid=did).first()
    return None


class AuthLoginAPIView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        username = str(request.data.get('username') or '').strip()
        password = str(request.data.get('password') or '')
        ip = _client_ip(request)
        ua = request.META.get('HTTP_USER_AGENT', '')

        if not username or not password:
            return Response(
                {'success': False, 'code': 'INVALID_REQUEST', 'error': 'Username and password are required.'},
                status=400,
            )

        candidate = User.objects.filter(username__iexact=username).first() or User.objects.filter(email__iexact=username).first()
        profile = getattr(candidate, 'nextora_profile', None) if candidate else None

        # Brute-force lockout check
        if profile and profile.locked_until and timezone.now() < profile.locked_until:
            AccountAuditLog.objects.create(
                user=candidate,
                event_type='LOGIN_FAILED',
                actor=username,
                ip_address=ip or None,
                metadata={'reason': 'LOCKED_OUT'},
            )
            return Response(
                {
                    'success': False,
                    'code': 'ACCOUNT_LOCKED',
                    'error': 'Too many failed attempts. Please wait a few minutes before trying again.',
                },
                status=429,
            )

        auth_username = candidate.username if candidate else username
        user = authenticate(request, username=auth_username, password=password)
        if user is None:
            if profile:
                profile.failed_login_attempts += 1
                if profile.failed_login_attempts >= MAX_FAILED_LOGIN_ATTEMPTS:
                    profile.locked_until = timezone.now() + timedelta(minutes=LOGIN_LOCKOUT_MINUTES)
                    AccountAuditLog.objects.create(
                        user=candidate,
                        event_type='ACCOUNT_LOCKED',
                        actor='Security',
                        ip_address=ip or None,
                        metadata={'attempts': profile.failed_login_attempts},
                    )
                profile.save(update_fields=['failed_login_attempts', 'locked_until', 'updated_at'])
            AccountAuditLog.objects.create(
                user=candidate,
                event_type='LOGIN_FAILED',
                actor=username,
                ip_address=ip or None,
                metadata={'reason': 'INVALID_CREDENTIALS'},
            )
            return Response(
                {'success': False, 'code': 'INVALID_CREDENTIALS', 'error': 'Invalid username or password.'},
                status=401,
            )

        if not user.is_active or (profile and profile.is_suspended):
            AccountAuditLog.objects.create(
                user=user,
                event_type='LOGIN_FAILED',
                actor=user.username,
                ip_address=ip or None,
                metadata={'reason': 'SUSPENDED_OR_INACTIVE'},
            )
            return Response(
                {'success': False, 'code': 'ACCOUNT_SUSPENDED', 'error': 'Your account is suspended. Please contact Nextora Support.'},
                status=403,
            )

        # Reset failed attempts and record login
        if profile:
            profile.failed_login_attempts = 0
            profile.locked_until = None
            profile.save(update_fields=['failed_login_attempts', 'locked_until', 'updated_at'])
        user.last_login = timezone.now()
        user.save(update_fields=['last_login'])

        # Optionally register device atomically during login if installation_id provided
        installation_id = str(request.data.get('installation_id') or '').strip()
        device_obj = None
        device_payload = None
        sub = get_primary_subscription(user)
        if installation_id:
            reg_ok, reg_data, reg_code = register_or_replace_device(
                user=user,
                installation_id=installation_id,
                device_name=str(request.data.get('device_name') or ''),
                platform=str(request.data.get('platform') or 'ANDROID'),
                app_version=str(request.data.get('app_version') or ''),
                device_public_key=str(request.data.get('device_public_key') or ''),
                key_algorithm=str(request.data.get('key_algorithm') or 'ECDSA_P256_SHA256'),
                replace_device_uuid=str(request.data.get('replace_device_uuid') or ''),
                ip_address=ip,
            )
            if not reg_ok:
                # Still return tokens if DEVICE_LIMIT_REACHED so user can open "Manage My Devices"
                if reg_code == 409 and reg_data.get('code') == 'DEVICE_LIMIT_REACHED':
                    tokens = issue_token_pair(user=user, device=None, ip_address=ip, user_agent=ua)
                    sub = get_primary_subscription(user)
                    devices = [serialize_device(d) for d in sub.registered_devices.filter(status='ACTIVE')] if sub else []
                    return Response(
                        {
                            **reg_data,
                            **tokens,
                            'devices': devices,
                            'subscription': build_subscription_status_payload(sub),
                            'user': {
                                'username': user.username,
                                'full_name': user.get_full_name() or user.username,
                                'email': user.email,
                            },
                        },
                        status=409,
                    )
                return Response(reg_data, status=reg_code)
            device_payload = reg_data['device']
            device_obj = RegisteredDevice.objects.filter(device_uuid=device_payload['device_uuid']).first()

        tokens = issue_token_pair(user=user, device=device_obj, ip_address=ip, user_agent=ua)
        sub = get_primary_subscription(user)
        rest = get_restaurant_for_subscription(sub)
        AccountAuditLog.objects.create(
            user=user,
            event_type='LOGIN_SUCCESS',
            actor=user.username,
            ip_address=ip or None,
            installation_id=device_obj.installation_id if device_obj else '',
            metadata={'device_role': device_obj.device_role if device_obj else ''},
        )
        return Response(
            {
                'success': True,
                **tokens,
                'user': {
                    'username': user.username,
                    'full_name': user.get_full_name() or user.username,
                    'email': user.email,
                    'mobile': profile.registered_mobile if profile else '',
                },
                'device': device_payload,
                'device_role': device_obj.device_role if device_obj else None,
                'device_permissions': get_device_permissions(device_obj.device_role) if device_obj else None,
                'has_restaurant_profile': bool(rest),
                'restaurant_profile': serialize_restaurant_profile(rest, sub, device_obj) if rest else None,
                'subscription': build_subscription_status_payload(sub, device_obj),
            },
            status=200,
        )


class AuthRefreshAPIView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        raw_refresh = str(request.data.get('refresh_token') or '')
        _, data, code = rotate_refresh_token(
            raw_refresh=raw_refresh,
            ip_address=_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', ''),
        )
        return Response(data, status=code)


class AuthLogoutAPIView(APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        now = timezone.now()
        payload = getattr(request, 'account_token_payload', {}) or {}
        sid = payload.get('sid')
        raw_refresh = str(request.data.get('refresh_token') or '').strip()

        if raw_refresh:
            RefreshTokenSession.objects.filter(
                user=request.user,
                token_hash=hash_opaque_token(raw_refresh),
                revoked_at__isnull=True,
            ).update(revoked_at=now)
        if sid:
            RefreshTokenSession.objects.filter(
                user=request.user,
                session_uuid=sid,
                revoked_at__isnull=True,
            ).update(revoked_at=now)

        AccountAuditLog.objects.create(
            user=request.user,
            event_type='LOGOUT',
            actor=request.user.username,
            ip_address=_client_ip(request) or None,
        )
        return Response({'success': True, 'message': 'Logged out successfully.'})


class AuthMeAPIView(APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        profile = getattr(request.user, 'nextora_profile', None)
        dev = _current_device_from_request(request)
        sub = get_primary_subscription(request.user)
        rest = get_restaurant_for_subscription(sub)
        return Response({
            'success': True,
            'user': {
                'customer_id': profile.customer_uuid if profile else str(request.user.pk),
                'username': request.user.username,
                'full_name': request.user.get_full_name() or request.user.username,
                'email': request.user.email,
                'registered_mobile': profile.registered_mobile if profile else '',
                'is_active': request.user.is_active,
                'last_login': request.user.last_login.isoformat() if request.user.last_login else None,
            },
            'subscription': build_subscription_status_payload(sub, dev),
            'current_device': serialize_device(dev) if dev else None,
            'device_role': dev.device_role if dev else None,
            'device_permissions': get_device_permissions(dev.device_role) if dev else None,
            'has_restaurant_profile': bool(rest),
            'restaurant_profile': serialize_restaurant_profile(rest, sub, dev) if rest else None,
        })


class AuthChangePasswordAPIView(APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        old_pw = str(request.data.get('current_password') or '')
        new_pw = str(request.data.get('new_password') or '')
        if not request.user.check_password(old_pw):
            return Response({'success': False, 'error': 'Current password is incorrect.'}, status=400)
        try:
            validate_password(new_pw, user=request.user)
        except DjangoValidationError as exc:
            return Response({'success': False, 'error': ' '.join(exc.messages)}, status=400)

        request.user.set_password(new_pw)
        request.user.save(update_fields=['password'])
        # Revoke all existing refresh sessions after password change
        RefreshTokenSession.objects.filter(user=request.user, revoked_at__isnull=True).update(revoked_at=timezone.now())
        AccountAuditLog.objects.create(
            user=request.user,
            event_type='PASSWORD_CHANGED',
            actor=request.user.username,
            ip_address=_client_ip(request) or None,
        )
        return Response({'success': True, 'message': 'Password updated. Please sign in again on other devices.'})


class AuthForgotPasswordAPIView(APIView):
    """Enumeration-safe password reset request (30-min server-side expiry)."""
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        identifier = str(request.data.get('username') or request.data.get('email') or '').strip()
        user = None
        if identifier:
            user = User.objects.filter(username__iexact=identifier).first() or User.objects.filter(email__iexact=identifier).first()
        resp_payload = {
            'success': True,
            'message': 'If an account matches those details, a password reset link/token has been sent.',
        }
        if user and user.is_active:
            raw_token = secrets.token_urlsafe(32)
            PasswordResetToken.objects.create(
                user=user,
                token_hash=hash_opaque_token(raw_token),
                expires_at=timezone.now() + timedelta(minutes=30),
            )
            AccountAuditLog.objects.create(
                user=user,
                event_type='PASSWORD_RESET_REQUESTED',
                actor=user.username,
                ip_address=_client_ip(request) or None,
            )
            if settings.DEBUG:
                resp_payload['dev_reset_token'] = raw_token
        return Response(resp_payload, status=200)


class AuthResetPasswordAPIView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        raw_token = str(request.data.get('token') or '').strip()
        new_pw = str(request.data.get('new_password') or '')
        if not raw_token or not new_pw:
            return Response({'success': False, 'error': 'token and new_password are required.'}, status=400)

        with transaction.atomic():
            tok = (
                PasswordResetToken.objects.select_for_update()
                .select_related('user')
                .filter(token_hash=hash_opaque_token(raw_token))
                .first()
            )
            if not tok or tok.is_consumed or timezone.now() >= tok.expires_at:
                return Response({'success': False, 'error': 'Invalid or expired reset token.'}, status=400)
            try:
                validate_password(new_pw, user=tok.user)
            except DjangoValidationError as exc:
                return Response({'success': False, 'error': ' '.join(exc.messages)}, status=400)
            tok.user.set_password(new_pw)
            tok.user.save(update_fields=['password'])
            tok.is_consumed = True
            tok.save(update_fields=['is_consumed'])
            RefreshTokenSession.objects.filter(user=tok.user, revoked_at__isnull=True).update(revoked_at=timezone.now())
            AccountAuditLog.objects.create(
                user=tok.user,
                event_type='PASSWORD_RESET_COMPLETED',
                actor=tok.user.username,
                ip_address=_client_ip(request) or None,
            )
        return Response({'success': True, 'message': 'Password reset successfully. You may now log in.'})


class DevicesRegisterAPIView(APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        _, data, code = register_or_replace_device(
            user=request.user,
            installation_id=str(request.data.get('installation_id') or request.data.get('device_id') or ''),
            device_name=str(request.data.get('device_name') or ''),
            platform=str(request.data.get('platform') or 'ANDROID'),
            app_version=str(request.data.get('app_version') or ''),
            device_public_key=str(request.data.get('device_public_key') or request.data.get('public_key') or ''),
            key_algorithm=str(request.data.get('key_algorithm') or 'ECDSA_P256_SHA256'),
            replace_device_uuid=str(request.data.get('replace_device_uuid') or ''),
            product_code=str(request.data.get('product_code') or 'NEXTORA_MINI_POS'),
            ip_address=_client_ip(request),
        )
        return Response(data, status=code)


class DevicesListAPIView(APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        sub = get_primary_subscription(request.user)
        if not sub:
            return Response({'success': True, 'max_devices': 3, 'active_devices': 0, 'devices': []})
        all_devices = list(sub.registered_devices.all())
        return Response({
            'success': True,
            'max_devices': sub.max_devices,
            'active_devices': sum(1 for d in all_devices if d.status == 'ACTIVE'),
            'devices': [serialize_device(d) for d in all_devices],
        })


class DevicesCurrentAPIView(APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        dev = _current_device_from_request(request)
        if not dev:
            return Response({'success': False, 'error': 'No device bound to current session.'}, status=404)
        return Response({'success': True, 'device': serialize_device(dev)})


class DevicesHeartbeatAPIView(APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        dev = _current_device_from_request(request)
        if not dev or dev.status != 'ACTIVE':
            return Response({'success': False, 'code': 'DEVICE_REVOKED', 'error': 'Device is not active.'}, status=403)
        dev.last_seen_at = timezone.now()
        app_ver = str(request.data.get('app_version') or '').strip()
        if app_ver:
            dev.app_version = app_ver
        dev.save(update_fields=['last_seen_at', 'app_version', 'updated_at'])
        sub = get_primary_subscription(request.user)
        payload = getattr(request, 'account_token_payload', {}) or {}
        token_pv = int(payload.get('pv') or 1)
        token_role = str(payload.get('role') or '')
        role_changed = (token_role and token_role != dev.device_role) or (token_pv != dev.permission_version)
        rest = get_restaurant_for_subscription(sub)
        return Response({
            'success': True,
            'device': serialize_device(dev),
            'device_role': dev.device_role,
            'device_permissions': get_device_permissions(dev.device_role),
            'permission_version': dev.permission_version,
            'role_changed': bool(role_changed),
            'has_restaurant_profile': bool(rest),
            'restaurant_profile_version': rest.profile_version if rest else 0,
            'last_synced_at': rest.last_synced_at.isoformat() if (rest and rest.last_synced_at) else None,
            'subscription': build_subscription_status_payload(sub, dev),
        })


class DevicesRevokeAPIView(APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        dev_uuid = str(request.data.get('device_id') or request.data.get('device_uuid') or '').strip()
        reason = str(request.data.get('reason') or 'Removed by customer').strip()
        if not dev_uuid:
            return Response({'success': False, 'error': 'device_uuid is required.'}, status=400)
        _, data, code = revoke_registered_device(
            user=request.user,
            device_uuid=dev_uuid,
            reason=reason,
            actor=request.user.username,
            ip_address=_client_ip(request),
        )
        return Response(data, status=code)


class DevicesTransferAPIView(APIView):
    """Atomic transfer from an existing active device to a new installation within the 3-device limit."""
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        old_uuid = str(request.data.get('old_device_uuid') or '').strip()
        new_install = str(request.data.get('new_installation_id') or '').strip()
        if not old_uuid or not new_install:
            return Response({'success': False, 'error': 'old_device_uuid and new_installation_id are required.'}, status=400)
        _, data, code = register_or_replace_device(
            user=request.user,
            installation_id=new_install,
            device_name=str(request.data.get('device_name') or ''),
            platform=str(request.data.get('platform') or 'ANDROID'),
            app_version=str(request.data.get('app_version') or ''),
            device_public_key=str(request.data.get('device_public_key') or ''),
            key_algorithm=str(request.data.get('key_algorithm') or 'ECDSA_P256_SHA256'),
            replace_device_uuid=old_uuid,
            ip_address=_client_ip(request),
        )
        return Response(data, status=code)


class DevicesChallengeAPIView(APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        dev = _current_device_from_request(request)
        if not dev:
            dev_uuid = str(request.data.get('device_uuid') or '').strip()
            dev = RegisteredDevice.objects.filter(subscription__user=request.user, device_uuid=dev_uuid, status='ACTIVE').first()
        if not dev or dev.status != 'ACTIVE' or not dev.device_public_key:
            return Response({'success': False, 'error': 'Active device with registered public key not found.'}, status=404)
        ch = issue_device_challenge(request.user, dev)
        return Response({
            'success': True,
            'challenge_id': ch.challenge_uuid,
            'nonce': ch.nonce_b64,
            'challenge_message': ch.challenge_message,
            'algorithm': dev.key_algorithm,
            'expires_at': ch.expires_at.isoformat(),
        })


class DevicesVerifyChallengeAPIView(APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        _, data, code = verify_device_challenge(
            user=request.user,
            challenge_id=str(request.data.get('challenge_id') or ''),
            nonce=str(request.data.get('nonce') or ''),
            signature_b64=str(request.data.get('signature') or ''),
            ip_address=_client_ip(request),
        )
        return Response(data, status=code)


class SubscriptionStatusAPIView(APIView):
    authentication_classes = [AccountJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        dev = _current_device_from_request(request)
        sub = get_primary_subscription(request.user)
        return Response({
            'success': True,
            **build_subscription_status_payload(sub, dev),
        })
