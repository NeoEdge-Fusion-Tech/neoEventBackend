# events/views/event_setup.py
from drf_spectacular.utils import extend_schema, OpenApiParameter
from rest_framework import generics
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.exceptions import NotFound

from ..models import Event
from ..serializers import (
    EventListSerializer,
    EventDetailSerializer,
    EventCreateSerializer,
)
from ..permissions import IsEventOwnerRole


@extend_schema(
    tags=["Event Management"],
    summary="Create a new event",
    description="Allows authenticated users (Owners) to create a new event. The owner is automatically set to the current user."
)
class EventCreateView(generics.CreateAPIView):
    serializer_class = EventCreateSerializer
    permission_classes = [IsAuthenticated, IsEventOwnerRole]


@extend_schema(
    tags=["Events"],
    summary="List all public events",
    description="Retrieve a list of all events marked as public. Used for the public catalog (browse-to-register)."
)
class EventListView(generics.ListAPIView):
    serializer_class = EventListSerializer
    permission_classes = [AllowAny]
    queryset = Event.objects.filter(is_public=True, is_archived=False).select_related("owner")


@extend_schema(
    tags=["Event Management"],
    summary="List my events",
    description=(
        "Returns only the events owned by the authenticated user, including drafts "
        "and unpublished events — this is their private management dashboard. "
        "The super admin (role=ADMIN) sees every event on the platform."
    )
)
class OwnerEventListView(generics.ListAPIView):
    serializer_class = EventListSerializer
    permission_classes = [IsAuthenticated, IsEventOwnerRole]

    def get_queryset(self):
        user = self.request.user
        queryset = Event.objects.select_related("owner")
        if user.role == user.Role.ADMIN:
            return queryset
        return queryset.filter(owner=user)


@extend_schema(
    tags=["Event Management"],
    summary="List events assigned to the authenticated vendor/photographer",
)
class AssignedEventListView(generics.ListAPIView):
    serializer_class = EventListSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        from django.db.models import Q
        user = self.request.user
        return (
            Event.objects.filter(
                Q(vendors__vendor=user) | Q(vendors__invited_email=user.email)
            )
            .select_related("owner")
            .distinct()
        )


@extend_schema(
    tags=["Events"],
    summary="Get event details by slug",
    description=(
        "Retrieve detailed information about a specific event using its unique slug. "
        "Public events are visible to everyone (for registration). Non-public/draft "
        "events are only visible to their owner or the super admin."
    )
)
class EventDetailView(generics.RetrieveAPIView):
    serializer_class = EventDetailSerializer
    permission_classes = [AllowAny]
    queryset = Event.objects.select_related("owner")
    lookup_field = "slug"

    def get_object(self):
        queryset = self.filter_queryset(self.get_queryset())
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        filter_value = self.kwargs[lookup_url_kwarg]

        import uuid
        try:
            uuid.UUID(str(filter_value))
            filter_kwargs = {'id': filter_value}
        except ValueError:
            filter_kwargs = {'slug': filter_value}

        obj = generics.get_object_or_404(queryset, **filter_kwargs)

        user = self.request.user
        is_owner_or_admin = bool(
            user
            and user.is_authenticated
            and (obj.owner_id == user.id or user.role == user.Role.ADMIN)
        )
        invite_token = self.request.query_params.get("invite")
        if obj.is_archived and not is_owner_or_admin:
            raise NotFound("Event not found.")
        if not obj.is_public and not is_owner_or_admin and not obj.has_valid_invite(invite_token):
            # 404 instead of 403 so we don't reveal that a private event exists
            raise NotFound("Event not found.")

        self.check_object_permissions(self.request, obj)
        return obj


@extend_schema(
    tags=["Event Management"],
    summary="Update an event",
    description="Allows the event owner to update event details using the Event ID (UUID)."
)
class EventUpdateView(generics.UpdateAPIView):
    serializer_class = EventCreateSerializer
    permission_classes = [IsAuthenticated, IsEventOwnerRole]
    queryset = Event.objects.all()
    lookup_field = "id"

    def partial_update(self, request, *args, **kwargs):
        kwargs['partial'] = True
        return self.update(request, *args, **kwargs)


@extend_schema(
    tags=["Event Management"],
    summary="Archive or delete an event",
    description=(
        "Safely archives events that have photos or registrations so attendee memories and payment records "
        "are preserved. Empty drafts (0 photos, 0 registrations) or explicit ?force=true requests are hard-deleted."
    )
)
class EventDeleteView(generics.DestroyAPIView):
    permission_classes = [IsAuthenticated, IsEventOwnerRole]
    queryset = Event.objects.all()
    lookup_field = "id"

    def destroy(self, request, *args, **kwargs):
        from django.utils import timezone
        from rest_framework.response import Response

        instance = self.get_object()
        photo_count = instance.photos.count()
        reg_count = instance.registrations.count()
        force = str(request.query_params.get("force", "")).strip().lower() in ("1", "true", "yes")

        if (photo_count > 0 or reg_count > 0) and not force:
            instance.is_archived = True
            instance.archived_at = timezone.now()
            instance.is_public = False
            instance.save(update_fields=["is_archived", "archived_at", "is_public"])
            return Response(
                {
                    "action": "archived",
                    "detail": (
                        f"Event archived to preserve {photo_count} photo(s) and {reg_count} registration(s). "
                        "Attendees can still view and download their matched memories."
                    ),
                    "photo_count": photo_count,
                    "registered_count": reg_count,
                },
                status=200,
            )

        self.perform_destroy(instance)
        return Response(
            {
                "action": "deleted",
                "detail": "Event permanently deleted.",
                "photo_count": photo_count,
                "registered_count": reg_count,
            },
            status=200,
        )


@extend_schema(
    tags=["Event Management"],
    summary="Restore an archived event",
    description="Restores a previously archived event back to the organizer's active dashboard."
)
class EventRestoreView(APIView):
    permission_classes = [IsAuthenticated, IsEventOwnerRole]

    def post(self, request, id):
        event = generics.get_object_or_404(Event, id=id)
        self.check_object_permissions(request, event)
        event.is_archived = False
        event.archived_at = None
        event.save(update_fields=["is_archived", "archived_at"])
        return Response(
            {
                "action": "restored",
                "detail": f'"{event.title}" has been restored.',
                "id": str(event.id),
            },
            status=200,
        )


from rest_framework.views import APIView
from rest_framework.response import Response
from ..services.presigned import generate_event_setup_presigned_urls

@extend_schema(
    tags=["Event Management"],
    summary="Generate Pre-Signed S3 URLs for Event Setup Assets",
    description="Generates direct-to-S3 upload URLs (or local proxy URLs in dev) for event banners/flyers/videos before creating the event."
)
class EventPresignedUploadUrlView(APIView):
    permission_classes = [IsAuthenticated]
    
    def post(self, request):
        files = request.data.get("files", [])
        if not files or not isinstance(files, list):
            return Response({"error": "An array of 'files' is required"}, status=400)
            
        base_url = request.build_absolute_uri('/')[:-1]
        try:
            presigned_data = generate_event_setup_presigned_urls(files, base_url=base_url)
            return Response({"urls": presigned_data})
        except Exception as e:
            return Response({"error": str(e)}, status=500)


from photos.models.photo import Photo
from photos.tasks import extract_faces_from_photos

@extend_schema(
    tags=["Event Management"],
    summary="Trigger Event Photo Classification",
    description="Allows event owners or admins to trigger batch AI classification for all pending photos in an event."
)
class EventTriggerClassificationView(APIView):
    permission_classes = [IsAuthenticated, IsEventOwnerRole]

    def post(self, request, id):
        event = generics.get_object_or_404(Event, id=id)
        
        user = request.user
        if event.owner != user and user.role != user.Role.ADMIN:
            return Response({"error": "Not authorized"}, status=403)
            
        pending_photos = Photo.objects.filter(
            event_id=event.id, 
            ai_status__in=[Photo.AIProcessingStatus.PENDING, Photo.AIProcessingStatus.FAILED]
        )
        photo_ids = list(pending_photos.values_list('id', flat=True))
        
        if not photo_ids:
            return Response({"message": "No pending or failed photos found for this event to retry."})
            
        # Chunk the photo_ids into batches of 50
        batch_size = 50
        num_batches = 0
        for i in range(0, len(photo_ids), batch_size):
            batch = [str(pid) for pid in photo_ids[i:i + batch_size]]
            extract_faces_from_photos.delay(batch)
            num_batches += 1
            
        return Response({"message": f"Triggered classification for {len(photo_ids)} photos in {num_batches} batches."})


@extend_schema(
    tags=["Event Management"],
    summary="Regenerate Private Event Share Link",
    description="Rotates the event's share_token, immediately invalidating any previously shared private invite link."
)
class EventRegenerateShareLinkView(APIView):
    permission_classes = [IsAuthenticated, IsEventOwnerRole]

    def post(self, request, id):
        import uuid
        event = generics.get_object_or_404(Event, id=id)
        self.check_object_permissions(request, event)
        event.share_token = uuid.uuid4()
        event.save(update_fields=["share_token"])
        return Response({"share_token": str(event.share_token)})
