import base64
import json
import hmac
import hashlib
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from django.conf import settings


RAZORPAY_API = "https://api.razorpay.com/v1"


class PaymentGatewayError(Exception):
    pass


def _request(method, path, payload=None):
    key_id = settings.RAZORPAY_KEY_ID.strip()
    key_secret = settings.RAZORPAY_KEY_SECRET.strip()
    if not key_id or not key_secret:
        raise PaymentGatewayError("Razorpay API keys are not configured.")

    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    credentials = base64.b64encode(
        f"{key_id}:{key_secret}".encode("utf-8")
    ).decode("ascii")
    request = Request(
        f"{RAZORPAY_API}/{path.lstrip('/')}",
        data=body,
        method=method,
        headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/json",
        },
    )

    try:
        with urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        raise PaymentGatewayError(
            f"Razorpay returned HTTP {error.code}."
        ) from error
    except (URLError, TimeoutError) as error:
        raise PaymentGatewayError("Could not reach Razorpay.") from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PaymentGatewayError("Razorpay returned an invalid response.") from error

    if not isinstance(result, dict):
        raise PaymentGatewayError("Razorpay returned an invalid response.")
    return result


def create_order(payload):
    return _request("POST", "orders", payload)


def fetch_payment(payment_id):
    return _request("GET", f"payments/{quote(payment_id, safe='')}")


def capture_payment(payment_id, amount_paise):
    return _request(
        "POST",
        f"payments/{quote(payment_id, safe='')}/capture",
        {"amount": amount_paise, "currency": "INR"},
    )


def verify_payment_signature(order_id, payment_id, signature):
    if not settings.RAZORPAY_KEY_SECRET or not signature:
        return False
    digest = hmac.new(
        settings.RAZORPAY_KEY_SECRET.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(digest, signature)


def verify_webhook_signature(body, signature):
    secret = settings.RAZORPAY_WEBHOOK_SECRET
    if not secret or not signature:
        return False
    digest = hmac.new(
        secret.encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(digest, signature)
