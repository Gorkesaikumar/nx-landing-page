import hashlib
import logging
import time

import requests
from django.conf import settings
from django.db import IntegrityError

from apps.analytics.models import MetaConversionEvent

logger = logging.getLogger(__name__)


class MetaCAPIService:
    def __init__(self):
        self.pixel_id = (getattr(settings, 'META_PIXEL_ID', '') or '').strip()
        self.access_token = (getattr(settings, 'META_ACCESS_TOKEN', '') or '').strip()
        self.test_code = (getattr(settings, 'META_TEST_EVENT_CODE', '') or '').strip()

    @property
    def is_configured(self):
        return bool(self.pixel_id and self.access_token)

    @staticmethod
    def hash_value(val):
        if not val:
            return None
        cleaned = str(val).strip().lower()
        return hashlib.sha256(cleaned.encode('utf-8')).hexdigest()

    def send_purchase_event(self, order, request=None):
        """
        Idempotently dispatches server-side 'Purchase' event to Meta Conversions API (CAPI)
        with event_id matching the client-side Pixel event for deduplication.
        """
        event_id = order.meta_event_id or f"purchase_{order.order_id}"

        existing = MetaConversionEvent.objects.filter(event_id=event_id).first()
        if existing and existing.status_code == 200:
            logger.info("Meta CAPI Purchase event %s already dispatched; skipping duplicate.", event_id)
            return True

        name_parts = (order.customer.full_name or '').strip().split()
        first_name = name_parts[0] if name_parts else ''

        # Build user data with required SHA-256 hashing
        user_data = {
            "em": [self.hash_value(order.customer.email)] if order.customer.email else None,
            "ph": [self.hash_value(order.customer.mobile_number)] if order.customer.mobile_number else None,
            "fn": [self.hash_value(first_name)] if first_name else None,
            "ct": [self.hash_value(order.city)] if order.city else None,
            "st": [self.hash_value(order.state)] if order.state else None,
            "zp": [self.hash_value(order.pincode)] if order.pincode else None,
            "country": [self.hash_value("in")],
        }

        if order.fbp:
            user_data["fbp"] = order.fbp
        if order.fbc:
            user_data["fbc"] = order.fbc
        if order.ip_address:
            user_data["client_ip_address"] = order.ip_address
        if order.user_agent:
            user_data["client_user_agent"] = order.user_agent

        custom_data = {
            "currency": (order.currency or "INR").upper(),
            "value": float(order.total_amount),
            "content_name": order.package_name,
            "content_type": "product",
            "order_id": order.order_id,
            "contents": [
                {
                    "id": str(order.package_id),
                    "quantity": 1,
                    "item_price": float(order.total_amount),
                }
            ],
        }

        source_url = ""
        if request is not None:
            try:
                uri = request.build_absolute_uri()
                if '/webhook/' not in uri:
                    source_url = uri
            except Exception:
                source_url = ""

        event_payload = {
            "event_name": "Purchase",
            "event_time": int(time.time()),
            "event_id": event_id,
            "event_source_url": source_url,
            "action_source": "website",
            "user_data": {k: v for k, v in user_data.items() if v is not None},
            "custom_data": custom_data,
        }

        try:
            log_entry, _ = MetaConversionEvent.objects.get_or_create(
                event_id=event_id,
                defaults={
                    "event_name": "Purchase",
                    "order_id": order.order_id,
                    "event_source": "server_capi",
                    "payload": event_payload,
                },
            )
        except IntegrityError:
            log_entry = MetaConversionEvent.objects.filter(event_id=event_id).first()
            if log_entry and log_entry.status_code == 200:
                return True

        if not self.is_configured:
            logger.info("Meta CAPI not configured. Logged Purchase event %s locally.", event_id)
            if log_entry:
                log_entry.status_code = 200
                log_entry.api_response = {"status": "logged_locally_unconfigured"}
                log_entry.save(update_fields=["status_code", "api_response"])
            return True

        data_body = {
            "data": [event_payload],
            "access_token": self.access_token,
        }
        if self.test_code:
            data_body["test_event_code"] = self.test_code

        url = f"https://graph.facebook.com/v18.0/{self.pixel_id}/events"
        try:
            resp = requests.post(url, json=data_body, timeout=10)
            try:
                api_resp = resp.json()
            except ValueError:
                api_resp = {"raw_status": resp.status_code}
            if log_entry:
                log_entry.status_code = resp.status_code
                log_entry.api_response = api_resp if isinstance(api_resp, dict) else {"data": api_resp}
                log_entry.save(update_fields=["status_code", "api_response"])
            logger.info("Dispatched Meta CAPI Purchase event for %s: HTTP %s", order.order_id, resp.status_code)
            return resp.status_code == 200
        except requests.RequestException:
            logger.exception("META_CAPI_NETWORK_ERROR: order=%s", order.order_id)
            if log_entry:
                log_entry.status_code = 500
                log_entry.api_response = {"error": "NETWORK_ERROR"}
                log_entry.save(update_fields=["status_code", "api_response"])
            return False
