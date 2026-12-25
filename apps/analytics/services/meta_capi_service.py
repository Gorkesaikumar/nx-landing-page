import hashlib
import time
import logging
import requests
from django.conf import settings
from apps.analytics.models import MetaConversionEvent

logger = logging.getLogger(__name__)

class MetaCAPIService:
    def __init__(self):
        self.pixel_id = getattr(settings, 'META_PIXEL_ID', '').strip()
        self.access_token = getattr(settings, 'META_ACCESS_TOKEN', '').strip()
        self.test_code = getattr(settings, 'META_TEST_EVENT_CODE', '').strip()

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
        Dispatches server-side 'Purchase' event to Meta Conversions API (CAPI)
        with event_id matching the client-side Pixel event to ensure deduplication.
        """
        event_id = order.meta_event_id or f"purchase_{order.order_id}"
        
        # Build user data with required hashing
        user_data = {
            "em": [self.hash_value(order.customer.email)],
            "ph": [self.hash_value(order.customer.mobile_number)],
            "fn": [self.hash_value(order.customer.full_name.split()[0])],
            "ct": [self.hash_value(order.city)],
            "st": [self.hash_value(order.state)],
            "zp": [self.hash_value(order.pincode)],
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
            "currency": "INR",
            "value": float(order.total_amount),
            "content_name": order.package_name,
            "content_type": "product",
            "order_id": order.order_id,
            "contents": [
                {
                    "id": str(order.package_id),
                    "quantity": 1,
                    "item_price": float(order.total_amount)
                }
            ]
        }

        event_payload = {
            "event_name": "Purchase",
            "event_time": int(time.time()),
            "event_id": event_id,
            "event_source_url": request.build_absolute_uri() if request else "",
            "action_source": "website",
            "user_data": {k: v for k, v in user_data.items() if v is not None},
            "custom_data": custom_data,
        }

        data_body = {
            "data": [event_payload],
        }
        if self.test_code:
            data_body["test_event_code"] = self.test_code

        # Log event locally
        log_entry = MetaConversionEvent(
            event_id=event_id,
            event_name="Purchase",
            order_id=order.order_id,
            event_source="server_capi",
            payload=event_payload
        )

        if not self.is_configured:
            logger.info(f"Meta CAPI not configured. Logged Purchase event {event_id} locally.")
            log_entry.status_code = 200
            log_entry.api_response = {"status": "logged_locally_unconfigured"}
            log_entry.save()
            return True

        url = f"https://graph.facebook.com/v18.0/{self.pixel_id}/events?access_token={self.access_token}"
        try:
            resp = requests.post(url, json=data_body, timeout=10)
            log_entry.status_code = resp.status_code
            log_entry.api_response = resp.json()
            log_entry.save()
            logger.info(f"Dispatched Meta CAPI Purchase event for {order.order_id}: {resp.status_code}")
            return resp.status_code == 200
        except Exception as e:
            logger.exception(f"Meta CAPI dispatch error: {e}")
            log_entry.status_code = 500
            log_entry.api_response = {"error": str(e)}
            log_entry.save()
            return False
