import logging
import requests
from celery import shared_task
from decouple import config
from django.conf import settings

from .models.biometrics import BiometricIdentity

logger = logging.getLogger(__name__)

FASTAPI_REFERENCE_URL = config("FASTAPI_PROCESS_REFERENCE_URL", default="http://fastapi:8002/process-reference")
FASTAPI_MATCH_USER_EVENT_URL = config("FASTAPI_MATCH_USER_EVENT_URL", default="http://fastapi:8002/match-user-event")


@shared_task
def process_biometric_image(email, image_url, user_id=None):
    """
    Background task to process a biometric reference image.
    It triggers the FastAPI service to extract the 512D face encoding using InsightFace.
    """
    identity = None
    try:
        defaults = {
            "status": BiometricIdentity.Status.PROCESSING,
            "status_message": "Analyzing your reference photo...",
        }
        if user_id is not None:
            defaults["user_id"] = user_id

        identity, created = BiometricIdentity.objects.get_or_create(
            email=email,
            defaults=defaults,
        )
        if not created:
            update_fields = ["status", "status_message", "last_updated"]
            identity.status = BiometricIdentity.Status.PROCESSING
            identity.status_message = "Analyzing your reference photo..."
            if user_id is not None and not identity.user_id:
                identity.user_id = user_id
                update_fields.append("user")
            identity.save(update_fields=update_fields)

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
            identity.status = BiometricIdentity.Status.FAILED
            identity.status_message = "Face processing service returned an error. Please retry."
            identity.save(update_fields=["status", "status_message", "last_updated"])
            return False

    except Exception as e:
        logger.exception("Error triggering reference extraction for %s: %s", email, e)
        if identity is not None:
            identity.status = BiometricIdentity.Status.FAILED
            identity.status_message = "Could not reach face processing service. Please retry."
            identity.save(update_fields=["status", "status_message", "last_updated"])
        return False


@shared_task
def match_user_event_photos(user_id, event_id):
    """
    Triggers FastAPI to retroactively match a consented attendee's BiometricIdentity
    against already-extracted PhotoFace embeddings for a specific event.
    """
    try:
        payload = {
            "user_id": str(user_id),
            "event_id": str(event_id),
        }
        api_key = getattr(settings, "AI_INTERNAL_API_KEY", "") or config("AI_INTERNAL_API_KEY", default="")
        headers = {"X-Internal-API-Key": api_key} if api_key else {}

        response = requests.post(FASTAPI_MATCH_USER_EVENT_URL, json=payload, headers=headers, timeout=15)
        if response.status_code == 200:
            logger.info("Triggered retroactive photo match for user %s on event %s", user_id, event_id)
            return True
        logger.error("Retroactive photo match failed for user %s event %s: %s", user_id, event_id, response.text)
        return False
    except Exception as e:
        logger.exception("Error triggering retroactive photo match for user %s event %s: %s", user_id, event_id, e)
        return False
