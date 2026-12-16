import logging
import requests
from celery import shared_task
from decouple import config
from django.conf import settings

from .models.biometrics import BiometricIdentity

logger = logging.getLogger(__name__)

FASTAPI_REFERENCE_URL = config("FASTAPI_PROCESS_REFERENCE_URL", default="http://fastapi:8002/process-reference")


@shared_task
def process_biometric_image(email, image_url, user_id=None):
    """
    Background task to process a biometric reference image.
    It triggers the FastAPI service to extract the 512D face encoding using InsightFace.
    """
    try:
        defaults = {}
        if user_id is not None:
            defaults["user_id"] = user_id

        BiometricIdentity.objects.get_or_create(
            email=email,
            defaults=defaults,
        )

        payload = {
            "email": email,
            "image_url": str(image_url),
            "user_id": str(user_id) if user_id else None,
        }

        api_key = getattr(settings, "AI_INTERNAL_API_KEY", "") or config("AI_INTERNAL_API_KEY", default="")
        headers = {"X-Internal-API-Key": api_key} if api_key else {}

        response = requests.post(FASTAPI_REFERENCE_URL, json=payload, headers=headers, timeout=15)

        if response.status_code == 200:
            logger.info("Triggered 512D reference extraction for %s", email)
            return True
        else:
            logger.error("Failed to trigger reference extraction for %s: %s", email, response.text)
            return False

    except Exception as e:
        logger.exception("Error triggering reference extraction for %s: %s", email, e)
        return False
