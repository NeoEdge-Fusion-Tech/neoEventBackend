from rest_framework import generics
from rest_framework.views import APIView
from rest_framework.response import Response

from rest_framework.permissions import IsAuthenticated

from drf_spectacular.utils import extend_schema

from events.models import Event
from events.permissions import IsEventOwnerRole

from ..models import Photo
from ..serializers import PhotoSerializer
from ..permissions import CanUploadPhotos
from django.db import models

import logging
logger = logging.getLogger(__name__)
import os
from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.files.base import ContentFile
from rest_framework.parsers import BaseParser
# Conditional import of cloudinary
try:
    import cloudinary
    import cloudinary.uploader
except ImportError:
    cloudinary = None
import os
from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.files.base import ContentFile
from rest_framework.parsers import BaseParser


@extend_schema(
    tags=["Photos"],
    summary="Upload event photo",
    description=(
        "Allows confirmed photographers assigned "
        "to an event to upload photos."
    ),
)
class PhotoUploadView(generics.CreateAPIView):

    serializer_class = PhotoSerializer

    permission_classes = [
        IsAuthenticated,
        CanUploadPhotos,
    ]

    def perform_create(self, serializer):

        event = Event.objects.get(
            id=self.kwargs["event_id"]
        )

        photo = serializer.save(
            event=event,
            uploader=self.request.user,
        )
        try:
            from core.sqs import dispatch_task
            dispatch_task("extract_faces_from_photos", {"photo_ids": [str(photo.id)]})
        except Exception as e:
            logger.warning(f"Failed to dispatch AI task for single photo {photo.id}: {e}")


@extend_schema(
    tags=["Photos"],
    summary="Delete event photo",
    description=(
        "Allows a photographer to delete a photo they uploaded, "
        "or the event owner to delete any photo in their event."
    ),
)
class PhotoDeleteView(generics.DestroyAPIView):
    queryset = Photo.objects.all()
    serializer_class = PhotoSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        # Allow the uploader or the event owner to delete the photo
        return Photo.objects.filter(
            models.Q(uploader=user) | models.Q(event__owner=user)
        )


@extend_schema(
    tags=["Photos"],
    summary="Retry AI Processing",
    description="Retries AI processing for a specific failed photo. Only accessible by the event owner or the photo uploader."
)
class RetrySinglePhotoView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        from ..tasks import extract_faces_from_photos
        photo = generics.get_object_or_404(Photo, id=pk)
        
        user = request.user
        if photo.uploader != user and photo.event.owner != user and user.role != getattr(user.Role, 'ADMIN', 'ADMIN'):
            return Response({"error": "Not authorized to retry this photo."}, status=403)
            
        if photo.ai_status not in [Photo.AIProcessingStatus.PENDING, Photo.AIProcessingStatus.FAILED]:
            return Response({"error": f"Cannot retry photo with status: {photo.ai_status}"}, status=400)
            
        from core.sqs import dispatch_task
        dispatch_task("extract_faces_from_photos", {"photo_ids": [str(photo.id)]})
        return Response({"message": "Retry triggered successfully for this photo."})


def _can_view_all_event_photos(user, event) -> bool:
    if not user or not user.is_authenticated:
        return False
    if event.owner_id == user.id or getattr(user, "role", None) == "ADMIN":
        return True
    return event.vendors.filter(vendor=user).exists()


@extend_schema(
    tags=["Photos"],
    summary="List event photos",
)
class PhotoListView(generics.ListAPIView):

    serializer_class = PhotoSerializer

    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        event = generics.get_object_or_404(Event, id=self.kwargs["event_id"])
        if not event.is_public_gallery_enabled and not _can_view_all_event_photos(self.request.user, event):
            return Photo.objects.filter(
                event=event,
                mapped_users__user=self.request.user,
            ).select_related("uploader", "event").distinct()

        return Photo.objects.filter(
            event=event
        ).select_related(
            "uploader",
            "event",
        )


@extend_schema(
    tags=["Photos"],
    summary="Attendee Gallery View",
    description="Returns personal or public photos for an event."
)
class EventGalleryView(generics.ListAPIView):
    serializer_class = PhotoSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        event_id = self.request.query_params.get("event_id")
        category = self.request.query_params.get("category", "public")

        if not event_id:
            return Photo.objects.none()

        event = Event.objects.filter(id=event_id).first()
        if not event:
            return Photo.objects.none()

        if category == "personal":
            return Photo.objects.filter(event_id=event_id, mapped_users__user=self.request.user).distinct()

        if not event.is_public_gallery_enabled and not _can_view_all_event_photos(self.request.user, event):
            return Photo.objects.none()

        return Photo.objects.filter(event_id=event_id, is_public=True)
import io
import zipfile
from django.http import HttpResponse
from rest_framework.views import APIView
from rest_framework.response import Response
from django.db.models import Count
from ..tasks import notify_users_of_mapped_gallery


@extend_schema(
    tags=["Photos"],
    summary="Event Owner Gallery",
    description=(
        "Returns all photos for an event visible to the event owner. "
        "Optional ?photographer=<user_id> filter. "
        "Also returns a photographers list for dropdown population."
    )
)
class EventOwnerGalleryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, event_id):
        from django.shortcuts import get_object_or_404
        from events.models import Event

        event = get_object_or_404(Event, id=event_id)

        if event.owner != request.user:
            return Response({"detail": "Only the event owner can access this gallery."}, status=403)

        qs = Photo.objects.filter(event=event).select_related("uploader")

        photographer_id = request.query_params.get("photographer")
        if photographer_id:
            qs = qs.filter(uploader_id=photographer_id)

        # Build list of distinct photographers for this event
        photographer_qs = (
            Photo.objects.filter(event=event)
            .values(
                "uploader__id",
                "uploader__username",
                "uploader__first_name",
                "uploader__last_name",
                "uploader__email",
            )
            .annotate(photo_count=Count("id"))
            .order_by("uploader__username")
        )
        photographers = [
            {
                "id": str(p["uploader__id"]),
                "username": p["uploader__username"],
                "full_name": (
                    f"{p['uploader__first_name']} {p['uploader__last_name']}".strip()
                    or p["uploader__username"]
                ),
                "email": p["uploader__email"],
                "photo_count": p["photo_count"],
            }
            for p in photographer_qs
        ]

        total_count = qs.count()
        try:
            page = max(1, int(request.query_params.get("page", 1)))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = min(100, max(1, int(request.query_params.get("page_size", 50))))
        except (TypeError, ValueError):
            page_size = 50
        start = (page - 1) * page_size
        page_qs = qs[start:start + page_size]

        serializer = PhotoSerializer(page_qs, many=True, context={"request": request})

        return Response({
            "photographers": photographers,
            "photos": serializer.data,
            "total": total_count,
            "page": page,
            "page_size": page_size,
            "total_pages": (total_count + page_size - 1) // page_size if total_count else 1,
        })


@extend_schema(
    tags=["Photos"],
    summary="Download personal gallery as ZIP",
    description="Dynamically generates a ZIP file of photos authorized for the authenticated user."
)
class PersonalGalleryZipView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, event_id):
        import tempfile
        import urllib.request
        from django.http import FileResponse

        event = generics.get_object_or_404(Event, id=event_id)
        can_access_all = _can_view_all_event_photos(request.user, event)

        if can_access_all:
            authorized_qs = Photo.objects.filter(event=event)
        elif event.is_public_gallery_enabled:
            authorized_qs = Photo.objects.filter(event=event).filter(
                models.Q(mapped_users__user=request.user) | models.Q(is_public=True)
            ).distinct()
        else:
            authorized_qs = Photo.objects.filter(event=event, mapped_users__user=request.user).distinct()

        photo_ids_param = request.query_params.get("photo_ids")
        if photo_ids_param:
            photo_ids = [pid.strip() for pid in photo_ids_param.split(",") if pid.strip()]
            mapped_photos = authorized_qs.filter(id__in=photo_ids)
        else:
            mapped_photos = Photo.objects.filter(event=event, mapped_users__user=request.user).distinct()

        if not mapped_photos.exists():
            return Response({"detail": "No authorized photos found."}, status=404)

        # Spool ZIP to disk above 10 MB to prevent OOM on WSGI workers
        spooled_zip = tempfile.SpooledTemporaryFile(max_size=10 * 1024 * 1024, mode="w+b")
        with zipfile.ZipFile(spooled_zip, "w", zipfile.ZIP_DEFLATED) as zip_file:
            for photo in mapped_photos.iterator(chunk_size=20):
                file_field = photo.raw_media_file if photo.raw_media_file else photo.media_file
                if not file_field:
                    continue
                raw_name = str(file_field.name)
                file_name = raw_name.split('/')[-1].split('?')[0] or f"photo_{photo.id}.jpg"

                try:
                    if raw_name.startswith(("http://", "https://")):
                        from urllib.parse import quote, urlsplit, urlunsplit

                        fetch_url = raw_name
                        public_ep = (getattr(settings, "AWS_S3_PUBLIC_ENDPOINT_URL", None) or "").rstrip("/")
                        internal_ep = (getattr(settings, "AWS_S3_ENDPOINT_URL", None) or "").rstrip("/")
                        if public_ep and internal_ep and (
                            fetch_url.startswith(public_ep + "/") or fetch_url == public_ep
                        ):
                            fetch_url = internal_ep + fetch_url[len(public_ep):]

                        parsed = urlsplit(fetch_url)
                        encoded_path = quote(parsed.path, safe="/%:@!$&'()*+,;=-._~")
                        fetch_url = urlunsplit((parsed.scheme, parsed.netloc, encoded_path, parsed.query, parsed.fragment))

                        with urllib.request.urlopen(fetch_url, timeout=15) as resp:
                            file_bytes = resp.read()
                    else:
                        with file_field.open('rb') as f:
                            file_bytes = f.read()
                    if '.' not in file_name:
                        if file_bytes.startswith(b'\xff\xd8'):
                            file_name += '.jpg'
                        elif file_bytes.startswith(b'\x89PNG\r\n\x1a\n'):
                            file_name += '.png'
                        elif file_bytes.startswith(b'GIF8'):
                            file_name += '.gif'
                        else:
                            file_name += '.jpg'
                    zip_file.writestr(file_name, file_bytes)
                except Exception as e:
                    logger.warning(f"Failed to zip {file_name}: {e}")

        spooled_zip.seek(0)
        return FileResponse(
            spooled_zip,
            as_attachment=True,
            filename=f"neoevents_gallery_{event_id}.zip",
            content_type="application/zip",
        )


@extend_schema(
    tags=["Photos"],
    summary="Get total AI-mapped photo count for current user",
)
class UserPhotoCountView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from ..models import UserPhoto
        count = UserPhoto.objects.filter(user=request.user).count()
        return Response({"count": count})


@extend_schema(
    tags=["Photos"],
    summary="List attendee AI-matched photo albums grouped by event",
    description="Returns the authenticated user's AI-matched photos grouped per event with up to 4 preview thumbnails each.",
)
class MyPhotoAlbumsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from ..models import UserPhoto

        qs = (
            UserPhoto.objects.filter(user=request.user)
            .select_related("event", "photo")
            .order_by("-created_at")
        )

        albums = {}
        for up in qs:
            ev = up.event
            ev_id = str(ev.id)
            if ev_id not in albums:
                albums[ev_id] = {
                    "event_id": ev_id,
                    "event_title": ev.title,
                    "event_start_date": ev.start_date,
                    "event_end_date": ev.end_date,
                    "venue_name": ev.venue_name or "",
                    "photo_count": 0,
                    "preview_photos": [],
                }
            album = albums[ev_id]
            album["photo_count"] += 1
            if len(album["preview_photos"]) < 4 and up.photo:
                file_field = up.photo.raw_media_file or up.photo.media_file
                url = ""
                if file_field:
                    try:
                        url = file_field.url
                    except Exception:
                        url = str(file_field)
                if url and not url.startswith(("http://", "https://")):
                    url = request.build_absolute_uri(url)
                album["preview_photos"].append(
                    {
                        "id": str(up.photo.id),
                        "url": url,
                        "confidence_score": up.confidence_score,
                    }
                )

        return Response(list(albums.values()))


@extend_schema(
    tags=["Photos"],
    summary="Live Event Photo Wall & Venue QR Kiosk feed",
    description=(
        "Returns live event photos, AI matching stats, and a scannable QR code for venue display screens. "
        "Private events or disabled public galleries require owner auth or ?token=<share_token>."
    ),
)
class LivePhotoWallView(APIView):
    permission_classes = []  # AllowAny so venue TVs/projectors can display public or token-authorized walls

    def get(self, request, event_id):
        import base64
        from django.shortcuts import get_object_or_404
        from rest_framework.exceptions import NotFound
        from ..models import PhotoFace, UserPhoto

        event = get_object_or_404(Event, id=event_id, is_archived=False)
        user = request.user
        is_owner_or_admin = bool(
            user
            and user.is_authenticated
            and (event.owner_id == user.id or getattr(user, "role", None) == "ADMIN")
        )
        token = request.query_params.get("token") or request.query_params.get("invite")
        has_valid_token = event.has_valid_invite(token)

        if (not event.is_public or not event.is_public_gallery_enabled) and not is_owner_or_admin and not has_valid_token:
            raise NotFound("Live photo wall not available for this event.")

        try:
            limit = min(max(int(request.query_params.get("limit", 40)), 1), 60)
        except (TypeError, ValueError):
            limit = 40

        photos_qs = (
            Photo.objects.filter(event=event, is_public=True)
            .select_related("uploader")
            .order_by("-created_at")[:limit]
        )

        photo_items = []
        for p in photos_qs:
            file_field = p.raw_media_file or p.media_file
            url = ""
            if file_field:
                try:
                    url = file_field.url
                except Exception:
                    url = str(file_field)
            if url and not url.startswith(("http://", "https://")):
                url = request.build_absolute_uri(url)
            uploader_name = (
                f"{p.uploader.first_name} {p.uploader.last_name}".strip()
                if p.uploader
                else ""
            ) or (p.uploader.username if p.uploader else "Event Photographer")
            photo_items.append(
                {
                    "id": str(p.id),
                    "url": url,
                    "caption": p.caption or "",
                    "uploader_name": uploader_name,
                    "ai_status": p.ai_status,
                    "created_at": p.created_at,
                }
            )

        frontend_url = getattr(settings, "FRONTEND_URL", "http://localhost:5173").rstrip("/")
        if not event.is_public:
            kiosk_url = f"{frontend_url}/register/{event.id}?invite={event.share_token}"
        else:
            kiosk_url = f"{frontend_url}/register/{event.id}"

        qr_data_uri = ""
        try:
            import qrcode
            from io import BytesIO

            qr = qrcode.QRCode(
                version=1,
                error_correction=qrcode.constants.ERROR_CORRECT_M,
                box_size=8,
                border=2,
            )
            qr.add_data(kiosk_url)
            qr.make(fit=True)
            qr_img = qr.make_image(fill_color="#080C14", back_color="#FFFFFF")
            buf = BytesIO()
            qr_img.save(buf, format="PNG")
            qr_data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception as exc:
            logger.warning("Failed to generate live wall QR code: %s", exc)

        banner_url = ""
        if event.banner_image:
            try:
                banner_url = event.banner_image.url
            except Exception:
                banner_url = str(event.banner_image)
            if banner_url and not banner_url.startswith(("http://", "https://")):
                banner_url = request.build_absolute_uri(banner_url)

        return Response(
            {
                "event": {
                    "id": str(event.id),
                    "title": event.title,
                    "venue_name": event.venue_name or "",
                    "start_date": event.start_date,
                    "end_date": event.end_date,
                    "banner_image": banner_url,
                    "is_public": event.is_public,
                    "kiosk_url": kiosk_url,
                    "qr_code_data_uri": qr_data_uri,
                },
                "stats": {
                    "total_photos": Photo.objects.filter(event=event, is_public=True).count(),
                    "matched_attendees_count": (
                        UserPhoto.objects.filter(event=event).values("user_id").distinct().count()
                    ),
                    "total_faces_detected": PhotoFace.objects.filter(photo__event=event).count(),
                },
                "photos": photo_items,
            }
        )


@extend_schema(
    tags=["Photos"],
    summary="List photos uploaded by a photographer",
)
class PhotographerPhotoListView(generics.ListAPIView):
    serializer_class = PhotoSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = Photo.objects.select_related("uploader", "event")
        event_id = self.request.query_params.get("event_id")
        photographer_username = self.request.query_params.get("photographer_username")
        if photographer_username:
            qs = qs.filter(uploader__username=photographer_username)
        else:
            qs = qs.filter(uploader=self.request.user)
        if event_id:
            qs = qs.filter(event_id=event_id)
        return qs


@extend_schema(
    tags=["Photos"],
    summary="Notify attendees of their galleries",
    description="Triggers a background task to email all attendees who have mapped photos."
)
class NotifyAttendeesView(APIView):
    permission_classes = [IsAuthenticated, IsEventOwnerRole]
    
    def post(self, request, event_id):
        from django.shortcuts import get_object_or_404
        from django.utils import timezone
        
        event = get_object_or_404(Event, id=event_id)
        self.check_object_permissions(request, event)
        from core.sqs import dispatch_task
        dispatch_task("notify_users_of_mapped_gallery", {"event_id": str(event.id)})
        
        event.attendees_notified_at = timezone.now()
        event.save(update_fields=['attendees_notified_at'])
        
        return Response({"status": "Emails are being sent in the background."})

from ..services.s3 import generate_bulk_presigned_upload_urls
from rest_framework.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

@extend_schema(
    tags=["Photos"],
    summary="Generate Bulk Pre-Signed S3 URLs",
    description="Generates an array of direct-to-S3 upload URLs for a vendor."
)
class GeneratePresignedUrlView(APIView):
    permission_classes = [IsAuthenticated, CanUploadPhotos]
    
    def post(self, request, event_id):
        event = get_object_or_404(Event, id=event_id)
        
        files = request.data.get("files", [])
        if not files or not isinstance(files, list):
            return Response({"error": "An array of 'files' is required"}, status=400)
            
        try:
            presigned_data = generate_bulk_presigned_upload_urls(
                event_name=event.title,
                event_id=str(event.id),
                files=files
            )
            return Response({"urls": presigned_data})
        except Exception as e:
            return Response({"error": str(e)}, status=500)


@extend_schema(
    tags=["Photos"],
    summary="Confirm Bulk S3 Uploads",
    description="Called by the frontend after a bulk S3 upload finishes. Bulk-creates Photo records and triggers AI."
)
class ConfirmBulkS3UploadView(APIView):
    permission_classes = [IsAuthenticated, CanUploadPhotos]
    
    def post(self, request, event_id):
        event = get_object_or_404(Event, id=event_id)
        
        # Array of full S3 URLs that successfully uploaded
        full_urls = request.data.get("full_urls", [])
        
        if not full_urls or not isinstance(full_urls, list):
            return Response({"error": "'full_urls' array is required"}, status=400)
            
        # Bulk Create Photos
        photos_to_create = [
            Photo(
                event=event,
                uploader=request.user,
                media_file=url
            )
            for url in full_urls
        ]
        
        created_photos = Photo.objects.bulk_create(photos_to_create)
        
        # Trigger Celery/SQS Task with the new photo IDs
        photo_ids = [str(p.id) for p in created_photos]
        from core.sqs import dispatch_task
        dispatch_task("extract_faces_from_photos", {"photo_ids": photo_ids})
        
        return Response({
            "status": "success",
            "message": f"{len(photo_ids)} photos confirmed and queued for AI mapping."
        })


class RawBytesParser(BaseParser):
    """
    Parser to accept raw bytes directly from a PUT request.
    """
    media_type = '*/*'
    
    def parse(self, stream, media_type=None, parser_context=None):
        return stream.read()

from rest_framework.parsers import MultiPartParser, FormParser

@extend_schema(
    tags=["Photos"],
    summary="Local Direct Upload (Dev Only)",
    description="Intercepts PUT requests in local development to simulate S3 direct uploads."
)
class CloudinaryUploadView(APIView):
    def initialize_request(self, request, *args, **kwargs):
        self.request = request
        return super().initialize_request(request, *args, **kwargs)

    def get_permissions(self):
        if getattr(self, 'request', None) and getattr(self.request, 'method', None) == 'PUT':
            return []
        from rest_framework.permissions import IsAuthenticated
        return [IsAuthenticated()]

    def get_parsers(self):
        if getattr(self, 'request', None) and getattr(self.request, 'method', None) == 'PUT':
            return [RawBytesParser()]
        return [MultiPartParser(), FormParser()]

    def post(self, request, *args, **kwargs):
        # Expect a file under 'file' key
        uploaded_file = request.FILES.get('file')
        if not uploaded_file:
            return Response({"error": "No file provided."}, status=400)

        if not getattr(settings, "USE_CLOUDINARY", False) or not cloudinary:
            # Cloudinary not configured (dev/local) — fall back to local filesystem storage.
            storage = FileSystemStorage()
            saved_name = storage.save(uploaded_file.name, uploaded_file)
            url = request.build_absolute_uri(storage.url(saved_name))
            return Response({"status": "success", "url": url, "public_id": saved_name})

        try:
            # Convert InMemoryUploadedFile to bytes for cloudinary
            file_data = uploaded_file.read()
            from io import BytesIO
            file_obj = BytesIO(file_data)
            upload_result = cloudinary.uploader.upload(
                file_obj,
                folder="uploads",
                public_id=uploaded_file.name,
                resource_type="auto",
            )
            url = upload_result.get('secure_url') or upload_result.get('url')
            return Response({"status": "success", "url": url, "public_id": upload_result.get('public_id')})
        except Exception as e:
            logger.exception("Cloudinary upload failed")
            return Response({"error": str(e)}, status=500)
    # The frontend uploads directly without Django auth tokens via PUT,
    # so we allow any, since it's just simulating the public S3 URL in dev.

    def put(self, request, filepath):
        # Disable in production (when USE_S3 is True)
        # In production (USE_S3) we do not accept raw PUT uploads; clients should use presigned URLs.
        if getattr(settings, "USE_S3", False):
            return Response({"error": "Direct upload disabled in production. Use presigned URL endpoint."}, status=403)

        raw_data = request.data

        if not getattr(settings, "USE_CLOUDINARY", False) or not cloudinary:
            # Cloudinary not configured (dev/local) — fall back to local filesystem storage,
            # so uploads/retrieval still work without a Cloudinary account.
            try:
                storage = FileSystemStorage()
                saved_name = storage.save(filepath, ContentFile(raw_data))
                url = request.build_absolute_uri(storage.url(saved_name))
                return Response({"status": "success", "url": url, "public_id": saved_name})
            except Exception as e:
                logger.exception("Local upload failed")
                return Response({"error": str(e)}, status=500)

        try:
            from io import BytesIO
            file_obj = BytesIO(raw_data)
            upload_result = cloudinary.uploader.upload(
                file_obj,
                public_id=filepath,
                resource_type="auto",
            )
            url = upload_result.get("secure_url") or upload_result.get("url")
            return Response({
                "status": "success",
                "url": url,
                "public_id": upload_result.get("public_id"),
            })
        except Exception as e:
            logger.exception("Cloudinary upload failed in backend")
            return Response({"error": str(e)}, status=500)
