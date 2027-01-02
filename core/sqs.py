import json
import logging
import boto3
from django.conf import settings
from django.db import transaction

logger = logging.getLogger(__name__)


def _execute_dispatch(task_name: str, payload: dict):
    """Internal helper that actually sends the task to SQS or local Celery."""
    if getattr(settings, 'USE_SQS', False):
        try:
            client_kwargs = {
                'aws_access_key_id': settings.AWS_ACCESS_KEY_ID,
                'aws_secret_access_key': settings.AWS_SECRET_ACCESS_KEY,
                'region_name': settings.AWS_S3_REGION_NAME,
            }
            endpoint_url = getattr(settings, 'AWS_SQS_ENDPOINT_URL', None)
            if endpoint_url:
                client_kwargs['endpoint_url'] = endpoint_url

            sqs_client = boto3.client('sqs', **client_kwargs)
            
            queue_url = settings.AWS_SQS_QUEUE_URL
            message_body = json.dumps({
                "task": task_name,
                "payload": payload
            })
            
            response = sqs_client.send_message(
                QueueUrl=queue_url,
                MessageBody=message_body
            )
            
            logger.info(f"Successfully dispatched task {task_name} to SQS. MsgId: {response.get('MessageId')}")
            return True
            
        except Exception as e:
            logger.error(f"Failed to dispatch task {task_name} to SQS: {e}", exc_info=True)
            return False
            
    else:
        # Fallback to Celery for Local Development
        logger.info(f"USE_SQS is False. Dispatching {task_name} to local Celery worker.")
        
        if task_name == "notify_users_of_mapped_gallery":
            from photos.tasks import notify_users_of_mapped_gallery
            event_id = payload.get("event_id")
            notify_users_of_mapped_gallery.delay(event_id)
            return True
            
        elif task_name == "extract_faces_from_photos":
            from photos.tasks import extract_faces_from_photos
            photo_ids = payload.get("photo_ids")
            extract_faces_from_photos.delay(photo_ids)
            return True

        elif task_name == "process_biometric_image":
            from accounts.tasks import process_biometric_image
            process_biometric_image.delay(
                payload.get("email"),
                payload.get("image_url"),
                payload.get("user_id"),
            )
            return True

        elif task_name == "match_user_event_photos":
            from accounts.tasks import match_user_event_photos
            match_user_event_photos.delay(
                payload.get("user_id"),
                payload.get("event_id"),
            )
            return True

        else:
            logger.error(f"Unknown Celery task: {task_name}")
            return False


def dispatch_task(task_name: str, payload: dict):
    """
    Universal task dispatcher.
    Defers dispatch via transaction.on_commit() when inside an active atomic block
    so background workers never race against uncommitted rows (e.g., newly created Users).
    """
    if transaction.get_connection().in_atomic_block:
        transaction.on_commit(lambda: _execute_dispatch(task_name, payload))
        return True
    return _execute_dispatch(task_name, payload)
