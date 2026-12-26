"""
Customer Device Management Dashboard (`/my-devices/`)
and Admin Portal Accounts/Subscriptions/Devices Console (`/admin-portal/accounts/`).
"""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from apps.orders.admin_views import _staff_required_redirect
from apps.orders.models import Customer
from apps.products.models import ProductPackage
from .models import AccountAuditLog, CustomerProfile, POSSubscription, RefreshTokenSession, RegisteredDevice
from .services import get_primary_subscription, revoke_registered_device

User = get_user_model()


class CustomerDevicesPortalView(View):
    template_name = 'accounts/my_devices.html'

    def get(self, request):
        if not request.user.is_authenticated:
            return render(request, self.template_name, {'authenticated': False})

        sub = get_primary_subscription(request.user)
        devices = list(sub.registered_devices.all()) if sub else []
        active_devices = [d for d in devices if d.status == 'ACTIVE']
        audit_logs = AccountAuditLog.objects.filter(user=request.user)[:20]

        return render(request, self.template_name, {
            'authenticated': True,
            'subscription': sub,
            'devices': devices,
            'active_count': len(active_devices),
            'max_devices': sub.max_devices if sub else 3,
            'audit_logs': audit_logs,
        })

    def post(self, request):
        action = (request.POST.get('action') or '').strip()

        if action == 'login':
            username = (request.POST.get('username') or '').strip()
            password = request.POST.get('password') or ''
            candidate = User.objects.filter(username__iexact=username).first() or User.objects.filter(email__iexact=username).first()
            user = authenticate(request, username=candidate.username if candidate else username, password=password)
            if not user or not user.is_active:
                messages.error(request, 'Invalid username or password.')
                return redirect('/my-devices/')
            profile = getattr(user, 'nextora_profile', None)
            if profile and profile.is_suspended:
                messages.error(request, 'Your account is suspended. Contact Nextora Support.')
                return redirect('/my-devices/')
            login(request, user)
            return redirect('/my-devices/')

        if action == 'logout':
            logout(request)
            return redirect('/my-devices/')

        if not request.user.is_authenticated:
            return redirect('/my-devices/')

        if action == 'remove_device':
            dev_uuid = (request.POST.get('device_uuid') or '').strip()
            ok, data, _ = revoke_registered_device(
                user=request.user,
                device_uuid=dev_uuid,
                reason='Removed by customer via web portal',
                actor=request.user.username,
            )
            if ok:
                messages.success(request, 'Device removed. It will be denied on its next server sync.')
            else:
                messages.error(request, data.get('error') or 'Could not remove device.')

        return redirect('/my-devices/')


class AdminAccountsDashboardView(View):
    template_name = 'admin/accounts_dashboard.html'

    def get(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        subs = list(
            POSSubscription.objects.select_related('customer', 'user')
            .prefetch_related('registered_devices')
            .all()[:200]
        )
        for s in subs:
            s.active_list = [d for d in s.registered_devices.all() if d.status == 'ACTIVE']

        devices = list(
            RegisteredDevice.objects.select_related('customer', 'subscription')
            .all()[:100]
        )
        audit_logs = list(AccountAuditLog.objects.select_related('user').all()[:40])
        failed_logins = AccountAuditLog.objects.filter(event_type='LOGIN_FAILED').count()

        context = {
            'subscriptions': subs,
            'devices': devices,
            'audit_logs': audit_logs,
            'total_subscriptions': POSSubscription.objects.count(),
            'active_subscriptions': POSSubscription.objects.filter(status='ACTIVE').count(),
            'active_devices_count': RegisteredDevice.objects.filter(status='ACTIVE').count(),
            'failed_logins_count': failed_logins,
            'checkout_available': ProductPackage.objects.filter(is_active=True, product__is_active=True).exists(),
            'admin_user_label': request.user.get_full_name() or request.user.username,
        }
        return render(request, self.template_name, context)

    def post(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        action = (request.POST.get('action') or '').strip()
        actor = request.user.get_full_name() or request.user.username

        if action == 'create_account':
            username = (request.POST.get('username') or '').strip()
            password = request.POST.get('password') or ''
            full_name = (request.POST.get('full_name') or '').strip()
            mobile = (request.POST.get('mobile_number') or '').strip()
            email = (request.POST.get('email') or '').strip()
            duration_days = max(1, int(request.POST.get('duration_days') or 365))
            max_devices = max(1, int(request.POST.get('max_devices') or 3))

            if not username or not password or not full_name or not mobile:
                messages.error(request, 'Username, password, full name, and mobile number are required.')
                return redirect('/admin-portal/accounts/')
            if User.objects.filter(username__iexact=username).exists():
                messages.error(request, f'Username "{username}" already exists.')
                return redirect('/admin-portal/accounts/')

            with transaction.atomic():
                cust, _ = Customer.objects.update_or_create(
                    mobile_number=mobile,
                    defaults={'full_name': full_name, 'email': email or f'{mobile}@nextora.local'},
                )
                user = User.objects.create_user(
                    username=username,
                    email=email or cust.email,
                    password=password,
                    first_name=full_name[:30],
                )
                CustomerProfile.objects.create(
                    user=user,
                    customer=cust,
                    registered_mobile=mobile,
                )
                now = timezone.now()
                POSSubscription.objects.create(
                    customer=cust,
                    user=user,
                    product_code='NEXTORA_MINI_POS',
                    starts_at=now,
                    expires_at=now + timedelta(days=duration_days),
                    status='ACTIVE',
                    max_devices=max_devices,
                    offline_grace_days=7,
                    notes='Created via Admin Portal',
                )
                AccountAuditLog.objects.create(
                    user=user,
                    event_type='SUBSCRIPTION_RENEWED',
                    actor=actor,
                    metadata={'created': True, 'duration_days': duration_days, 'max_devices': max_devices},
                )
            messages.success(request, f'Created customer account "{username}" with {duration_days}-day subscription ({max_devices} devices max).')

        elif action == 'revoke_device':
            dev_uuid = (request.POST.get('device_uuid') or '').strip()
            ok, data, _ = revoke_registered_device(
                user=request.user,
                device_uuid=dev_uuid,
                reason='Revoked by admin',
                actor=actor,
                is_admin=True,
            )
            if ok:
                messages.success(request, 'Device revoked and active sessions invalidated.')
            else:
                messages.error(request, data.get('error') or 'Could not revoke device.')

        elif action == 'renew_subscription':
            sub = get_object_or_404(POSSubscription, subscription_uuid=request.POST.get('subscription_uuid'))
            now = timezone.now()
            base = sub.expires_at if (sub.expires_at and sub.expires_at > now) else now
            sub.expires_at = base + timedelta(days=365)
            sub.status = 'ACTIVE'
            sub.save(update_fields=['expires_at', 'status', 'updated_at'])
            AccountAuditLog.objects.create(
                user=sub.user,
                event_type='SUBSCRIPTION_RENEWED',
                actor=actor,
                metadata={'subscription_id': sub.subscription_uuid, 'new_expiry': sub.expires_at.isoformat()},
            )
            messages.success(request, f'Renewed subscription for {sub.customer.full_name} until {sub.expires_at:%d %b %Y}.')

        elif action == 'toggle_suspend':
            sub = get_object_or_404(POSSubscription.objects.select_related('user'), subscription_uuid=request.POST.get('subscription_uuid'))
            if sub.user:
                profile, _ = CustomerProfile.objects.get_or_create(user=sub.user, defaults={'customer': sub.customer})
                profile.is_suspended = not profile.is_suspended
                profile.save(update_fields=['is_suspended', 'updated_at'])
                if profile.is_suspended:
                    sub.status = 'SUSPENDED'
                    RefreshTokenSession.objects.filter(user=sub.user, revoked_at__isnull=True).update(revoked_at=timezone.now())
                    AccountAuditLog.objects.create(user=sub.user, event_type='ACCOUNT_SUSPENDED', actor=actor)
                    messages.success(request, f'Suspended account {sub.user.username} and revoked all sessions.')
                else:
                    sub.status = 'EXPIRED' if sub.is_expired else 'ACTIVE'
                    AccountAuditLog.objects.create(user=sub.user, event_type='ACCOUNT_REACTIVATED', actor=actor)
                    messages.success(request, f'Reactivated account {sub.user.username}.')
                sub.save(update_fields=['status', 'updated_at'])

        return redirect('/admin-portal/accounts/')
