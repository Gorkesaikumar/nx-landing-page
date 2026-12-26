"""
Customer Device Management Dashboard (`/my-devices/`)
and Admin Portal Subscriptions & Devices Console (`/admin-portal/accounts/`).
"""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from apps.orders.admin_views import _staff_required_redirect
from apps.orders.models import Customer
from .models import (
    AccountAuditLog,
    CustomerProfile,
    POSSubscription,
    RefreshTokenSession,
    RegisteredDevice,
    RestaurantProfile,
)
from .services import (
    assign_device_role,
    get_primary_subscription,
    register_or_replace_device,
    revoke_registered_device,
)

User = get_user_model()


def _can_manage_accounts(user) -> bool:
    """Role-based permission check for mutating customer accounts, subscriptions, or devices."""
    return bool(
        user.is_authenticated
        and user.is_staff
        and (
            user.is_superuser
            or user.has_perm('accounts.change_possubscription')
            or user.has_perm('accounts.add_possubscription')
        )
    )


class CustomerDevicesPortalView(View):
    template_name = 'accounts/my_devices.html'

    def get(self, request):
        if not request.user.is_authenticated:
            return render(request, self.template_name, {'authenticated': False})

        sub = get_primary_subscription(request.user)
        devices = list(sub.registered_devices.all()) if sub else []
        active_devices = [d for d in devices if d.status == 'ACTIVE']
        billing_device = next((d for d in active_devices if d.device_role == 'BILLING_DEVICE'), None)
        restaurant = RestaurantProfile.objects.filter(subscription=sub).first() if sub else None
        audit_logs = list(AccountAuditLog.objects.filter(user=request.user)[:30])

        return render(request, self.template_name, {
            'authenticated': True,
            'subscription': sub,
            'restaurant': restaurant,
            'devices': devices,
            'active_count': len(active_devices),
            'billing_device': billing_device,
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

        elif action == 'assign_role':
            dev_uuid = (request.POST.get('device_uuid') or '').strip()
            new_role = (request.POST.get('device_role') or '').strip().upper()
            ok, data, _ = assign_device_role(
                user=request.user,
                device_uuid=dev_uuid,
                new_role=new_role,
                actor=request.user.username,
            )
            if ok:
                if data.get('changed'):
                    label = 'Billing Device' if new_role == 'BILLING_DEVICE' else 'Analytics Device (read-only)'
                    messages.success(request, f'Device role updated to {label}. Connected devices will reflect this on their next sync.')
                else:
                    messages.success(request, 'Device already has that role.')
            else:
                messages.error(request, data.get('error') or 'Could not update device role.')

        elif action == 'replace_device':
            old_uuid = (request.POST.get('device_uuid') or '').strip()
            new_install = (request.POST.get('new_installation_id') or '').strip()
            new_name = (request.POST.get('device_name') or 'Replacement Device').strip()
            if not new_install:
                messages.error(request, 'Enter the new device Installation ID to replace this device.')
            else:
                ok, data, _ = register_or_replace_device(
                    user=request.user,
                    installation_id=new_install,
                    device_name=new_name,
                    platform='ANDROID',
                    replace_device_uuid=old_uuid,
                )
                if ok:
                    assigned = data.get('device', {}).get('device_role', 'ANALYTICS_DEVICE')
                    role_txt = 'Billing Device' if assigned == 'BILLING_DEVICE' else 'Analytics Device'
                    messages.success(request, f'Device replaced successfully as {role_txt}.')
                else:
                    messages.error(request, data.get('error') or 'Could not replace device.')

        return redirect('/my-devices/')


class AdminAccountsDashboardView(View):
    template_name = 'admin/accounts_dashboard.html'

    def get(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        status_filter = (request.GET.get('status') or 'ALL').upper()
        search_query = (request.GET.get('q') or '').strip()

        subs_qs = (
            POSSubscription.objects.select_related('customer', 'user', 'package', 'order')
            .prefetch_related('registered_devices')
            .all()
        )
        if status_filter in ('ACTIVE', 'EXPIRED', 'SUSPENDED', 'CANCELLED'):
            subs_qs = subs_qs.filter(status=status_filter)

        if search_query:
            subs_qs = subs_qs.filter(
                Q(subscription_uuid__icontains=search_query)
                | Q(customer__full_name__icontains=search_query)
                | Q(customer__mobile_number__icontains=search_query)
                | Q(customer__email__icontains=search_query)
                | Q(user__username__icontains=search_query)
            )

        subs = list(subs_qs[:200])
        for s in subs:
            all_devs = list(s.registered_devices.all())
            s.active_list = [d for d in all_devs if d.status == 'ACTIVE']
            latest_seen = max((d.last_seen_at for d in all_devs if d.last_seen_at), default=None)
            s.last_activity_at = latest_seen or (s.user.last_login if s.user else None) or s.updated_at

        devices = list(
            RegisteredDevice.objects.select_related('customer', 'subscription')
            .all()[:100]
        )
        audit_logs = list(AccountAuditLog.objects.select_related('user').all()[:40])

        # Summary KPIs across all accounts/subscriptions
        all_subs = POSSubscription.objects.all()
        total_accounts = CustomerProfile.objects.count() or all_subs.count()
        active_subscriptions = all_subs.filter(status='ACTIVE').count()
        expired_subscriptions = all_subs.filter(status='EXPIRED').count()
        suspended_subscriptions = all_subs.filter(status='SUSPENDED').count()
        active_devices_count = RegisteredDevice.objects.filter(status='ACTIVE').count()

        context = {
            'subscriptions': subs,
            'devices': devices,
            'audit_logs': audit_logs,
            'status_filter': status_filter,
            'search_query': search_query,
            'total_accounts': total_accounts,
            'total_subscriptions': all_subs.count(),
            'active_subscriptions': active_subscriptions,
            'expired_subscriptions': expired_subscriptions,
            'suspended_subscriptions': suspended_subscriptions,
            'active_devices_count': active_devices_count,
            'can_manage_accounts': _can_manage_accounts(request.user),
            'admin_user_label': request.user.get_full_name() or request.user.username,
        }
        return render(request, self.template_name, context)

    def post(self, request):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        actor = request.user.get_full_name() or request.user.username
        if not _can_manage_accounts(request.user):
            messages.error(request, 'You do not have permission to modify customer subscriptions or devices.')
            return redirect('/admin-portal/accounts/')

        action = (request.POST.get('action') or '').strip()
        next_url = (request.POST.get('next') or '/admin-portal/accounts/').strip()
        if not next_url.startswith('/admin-portal/accounts/'):
            next_url = '/admin-portal/accounts/'

        if action == 'create_account':
            username = (request.POST.get('username') or '').strip()
            password = request.POST.get('password') or ''
            full_name = (request.POST.get('full_name') or '').strip()
            mobile = (request.POST.get('mobile_number') or '').strip()
            email = (request.POST.get('email') or '').strip()
            duration_days = max(1, int(request.POST.get('duration_days') or 365))
            max_devices = max(1, min(10, int(request.POST.get('max_devices') or 3)))

            if not username or not password or not full_name or not mobile:
                messages.error(request, 'Username, password, full name, and mobile number are required.')
                return redirect(next_url)
            if User.objects.filter(username__iexact=username).exists():
                messages.error(request, f'Username "{username}" already exists.')
                return redirect(next_url)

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
                sub = POSSubscription.objects.create(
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
                    metadata={
                        'created': True,
                        'subscription_id': str(sub.subscription_uuid),
                        'duration_days': duration_days,
                        'max_devices': max_devices,
                    },
                )
            messages.success(
                request,
                f'Created customer account "{username}" with {duration_days}-day subscription ({max_devices} devices max).',
            )

        elif action == 'revoke_device':
            dev_uuid = (request.POST.get('device_uuid') or '').strip()
            ok, data, _ = revoke_registered_device(
                user=request.user,
                device_uuid=dev_uuid,
                reason=request.POST.get('reason') or 'Revoked by admin',
                actor=actor,
                is_admin=True,
            )
            if ok:
                messages.success(request, 'Device revoked and active sessions invalidated.')
            else:
                messages.error(request, data.get('error') or 'Could not revoke device.')

        elif action == 'transfer_device':
            dev_uuid = (request.POST.get('device_uuid') or '').strip()
            new_install = (request.POST.get('new_installation_id') or '').strip()
            new_name = (request.POST.get('device_name') or 'Replacement Device').strip()
            old_dev = get_object_or_404(RegisteredDevice.objects.select_related('subscription__user'), device_uuid=dev_uuid)
            if not new_install:
                messages.error(request, 'Enter a new Installation ID to transfer the device.')
                return redirect(next_url)
            target_user = old_dev.subscription.user
            if not target_user:
                messages.error(request, 'This subscription is not linked to a customer user account yet.')
                return redirect(next_url)
            ok, data, _ = register_or_replace_device(
                user=target_user,
                installation_id=new_install,
                device_name=new_name,
                platform='ANDROID',
                replace_device_uuid=old_dev.device_uuid,
                product_code=old_dev.subscription.product_code,
            )
            if ok:
                AccountAuditLog.objects.create(
                    user=target_user,
                    event_type='DEVICE_TRANSFERRED',
                    actor=actor,
                    installation_id=new_install,
                    metadata={'replaced_device_uuid': old_dev.device_uuid, 'old_installation_id': old_dev.installation_id},
                )
                messages.success(request, f'Transferred device from {old_dev.installation_id} to {new_install}.')
            else:
                messages.error(request, data.get('error') or 'Could not transfer device.')

        elif action == 'renew_subscription':
            sub = get_object_or_404(POSSubscription, subscription_uuid=request.POST.get('subscription_uuid'))
            days = max(1, int(request.POST.get('duration_days') or 365))
            now = timezone.now()
            base = sub.expires_at if (sub.expires_at and sub.expires_at > now) else now
            sub.expires_at = base + timedelta(days=days)
            sub.status = 'ACTIVE'
            sub.save(update_fields=['expires_at', 'status', 'updated_at'])
            AccountAuditLog.objects.create(
                user=sub.user,
                event_type='SUBSCRIPTION_RENEWED',
                actor=actor,
                metadata={
                    'subscription_id': str(sub.subscription_uuid),
                    'duration_days': days,
                    'new_expiry': sub.expires_at.isoformat(),
                },
            )
            messages.success(request, f'Extended subscription for {sub.customer.full_name} until {sub.expires_at:%d %b %Y}.')

        elif action == 'toggle_suspend':
            sub = get_object_or_404(
                POSSubscription.objects.select_related('user', 'customer'),
                subscription_uuid=request.POST.get('subscription_uuid'),
            )
            if sub.status == 'SUSPENDED':
                sub.status = 'EXPIRED' if sub.is_expired else 'ACTIVE'
                if sub.user:
                    profile, _ = CustomerProfile.objects.get_or_create(user=sub.user, defaults={'customer': sub.customer})
                    profile.is_suspended = False
                    profile.save(update_fields=['is_suspended', 'updated_at'])
                    AccountAuditLog.objects.create(user=sub.user, event_type='ACCOUNT_REACTIVATED', actor=actor)
                messages.success(request, f'Reactivated subscription for {sub.customer.full_name}.')
            else:
                sub.status = 'SUSPENDED'
                if sub.user:
                    profile, _ = CustomerProfile.objects.get_or_create(user=sub.user, defaults={'customer': sub.customer})
                    profile.is_suspended = True
                    profile.save(update_fields=['is_suspended', 'updated_at'])
                    RefreshTokenSession.objects.filter(user=sub.user, revoked_at__isnull=True).update(revoked_at=timezone.now())
                    AccountAuditLog.objects.create(user=sub.user, event_type='ACCOUNT_SUSPENDED', actor=actor)
                messages.success(request, f'Suspended subscription for {sub.customer.full_name} and revoked active sessions.')
            sub.save(update_fields=['status', 'updated_at'])

        return redirect(next_url)


class AdminSubscriptionDetailView(View):
    """Detailed view of a single customer subscription, its devices, and security history."""
    template_name = 'admin/subscription_detail.html'

    def get(self, request, subscription_uuid):
        auth_redirect = _staff_required_redirect(request)
        if auth_redirect:
            return auth_redirect

        sub = get_object_or_404(
            POSSubscription.objects.select_related('customer', 'user', 'package', 'order', 'order__payment'),
            subscription_uuid=subscription_uuid,
        )
        devices = list(sub.registered_devices.all())
        active_device_count = sum(1 for d in devices if d.status == 'ACTIVE')

        audit_qs = AccountAuditLog.objects.filter(user=sub.user) if sub.user else AccountAuditLog.objects.none()
        login_history = list(audit_qs.filter(event_type__in=('LOGIN_SUCCESS', 'LOGOUT'))[:20])
        failed_logins = list(audit_qs.filter(event_type__in=('LOGIN_FAILED', 'ACCOUNT_LOCKED'))[:20])
        renewal_history = list(audit_qs.filter(event_type='SUBSCRIPTION_RENEWED')[:20])
        device_history = list(
            audit_qs.filter(event_type__in=('DEVICE_REVOKED', 'DEVICE_REPLACED', 'DEVICE_TRANSFERRED', 'DEVICE_REGISTERED'))[:30]
        )

        context = {
            'sub': sub,
            'devices': devices,
            'active_device_count': active_device_count,
            'login_history': login_history,
            'failed_logins': failed_logins,
            'renewal_history': renewal_history,
            'device_history': device_history,
            'payment': getattr(sub.order, 'payment', None) if sub.order else None,
            'can_manage_accounts': _can_manage_accounts(request.user),
            'admin_user_label': request.user.get_full_name() or request.user.username,
        }
        return render(request, self.template_name, context)
