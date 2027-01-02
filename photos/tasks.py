import logging
from collections import defaultdict

import requests
from celery import shared_task
from decouple import config
from django.conf import settings

from .models.photo import Photo, UserPhoto
from accounts.models.user import User
from tickets.models.event_registration import EventRegistration

logger = logging.getLogger(__name__)

FASTAPI_PROCESS_BATCH_URL = config("FASTAPI_PROCESS_BATCH_URL", default="http://fastapi:8002/process-batch")


def _ai_headers() -> dict:
    api_key = getattr(settings, "AI_INTERNAL_API_KEY", "") or config("AI_INTERNAL_API_KEY", default="")
    return {"X-Internal-API-Key": api_key} if api_key else {}


@shared_task
def extract_faces_from_photos(photo_ids):
    """
    Sends photo_ids grouped by event_id to the FastAPI AI microservice.
    """
    photos = list(
        Photo.objects.filter(
            id__in=photo_ids,
            ai_status__in=[Photo.AIProcessingStatus.PENDING, Photo.AIProcessingStatus.FAILED],
        )
    )
    if not photos:
        return

    grouped_by_event = defaultdict(list)
    for photo in photos:
        grouped_by_event[str(photo.event_id)].append(photo)

    headers = _ai_headers()

    for event_id, event_photos in grouped_by_event.items():
        photo_data = []
        for photo in event_photos:
            try:
                url = photo.media_file.url
            except Exception:
                url = str(photo.media_file)
            photo_data.append({"id": str(photo.id), "url": url})

        # Fetch users who explicitly consented for this event
        consented_regs = EventRegistration.objects.filter(
            event_id=event_id,
            ai_consent=True,
        )
        reg_user_ids = set(
            str(uid)
            for uid in consented_regs.filter(attendee__user__isnull=False)
            .values_list("attendee__user_id", flat=True)
        )
        reg_emails = list(
            consented_regs.exclude(attendee_email__isnull=True)
            .exclude(attendee_email="")
            .values_list("attendee_email", flat=True)
        )
        if reg_emails:
            email_user_ids = User.objects.filter(email__in=reg_emails).values_list("id", flat=True)
            reg_user_ids.update(str(uid) for uid in email_user_ids)

        # Always pass an explicit list (never None) so empty consent skips matching
        consented_user_ids = list(reg_user_ids)
        event_photo_ids = [p.id for p in event_photos]

        try:
            payload = {
                "photos": photo_data,
                "event_id": event_id,
                "consented_user_ids": consented_user_ids,
            }
            response = requests.post(
                FASTAPI_PROCESS_BATCH_URL,
                json=payload,
                headers=headers,
                timeout=15,
            )
            if response.status_code != 200:
                logger.error("Failed to trigger batch classifier for event %s: %s", event_id, response.text)
                Photo.objects.filter(id__in=event_photo_ids).update(ai_status=Photo.AIProcessingStatus.FAILED)
        except Exception as e:
            logger.exception("Failed to trigger batch classifier for event %s: %s", event_id, e)
            Photo.objects.filter(id__in=event_photo_ids).update(ai_status=Photo.AIProcessingStatus.FAILED)


@shared_task
def notify_users_of_mapped_gallery(event_id):
    """
    Finds all users who have NEW (unnotified) matched photos for the event,
    emails them once, and stamps notified_at so they are not spammed on repeat clicks.
    """
    from django.utils import timezone

    user_ids = (
        UserPhoto.objects.filter(event_id=event_id, notified_at__isnull=True)
        .values_list('user_id', flat=True)
        .distinct()
    )
    users = User.objects.filter(id__in=user_ids)
    
    if not users.exists():
        return "No new users to notify."
        
    from events.models.event import Event
    try:
        event = Event.objects.get(id=event_id)
    except Event.DoesNotExist:
        logger.error(f"Event {event_id} not found when trying to send emails.")
        return "Event not found."
        
    from urllib.parse import quote

    sent_count = 0
    now = timezone.now()
    for user in users:
        frontend_url = getattr(settings, 'FRONTEND_URL', 'http://localhost:5173').rstrip('/')
        next_path = f"/events/{event_id}/gallery?category=personal"
        is_guest_claim = not user.has_usable_password()
        if is_guest_claim:
            gallery_url = (
                f"{frontend_url}/signup/attendee"
                f"?email={quote(user.email)}&claim=1&next={quote(next_path)}"
            )
        else:
            gallery_url = f"{frontend_url}{next_path}"
        
        from django.core.mail import EmailMultiAlternatives
        from django.template.loader import render_to_string
        from django.utils.html import strip_tags
        
        subject = f"Your Photos from {event.title} are Ready!"
        
        html_content = render_to_string("emails/gallery_ready.html", {
            "user": user,
            "event": event,
            "gallery_url": gallery_url,
            "frontend_url": frontend_url,
            "is_guest_claim": is_guest_claim,
        })
        
        text_content = strip_tags(html_content)
        
        try:
            msg = EmailMultiAlternatives(
                subject,
                text_content,
                settings.DEFAULT_FROM_EMAIL,
                [user.email]
            )
            msg.attach_alternative(html_content, "text/html")
            msg.send(fail_silently=False)
            UserPhoto.objects.filter(
                event_id=event_id,
                user=user,
                notified_at__isnull=True,
            ).update(notified_at=now)
            sent_count += 1
        except Exception as e:
            logger.error(f"Failed to send gallery notification email to {user.email} for event {event_id}: {e}", exc_info=True)
            
    return f"Sent notifications to {sent_count}/{users.count()} newly matched attendees."
