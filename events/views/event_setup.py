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


@extend_schema(
    tags=["Event Management"],
    summary="Smart Organizer Analytics & AI Match Pulse",
    description=(
        "Returns real-time event analytics including registration funnel, check-in rate, revenue, "
        "AI photo match coverage, daily signup velocity, ticket tier breakdown, and photographer leaderboard."
    ),
)
class EventAnalyticsView(APIView):
    permission_classes = [IsAuthenticated, IsEventOwnerRole]

    def get(self, request, id):
        from django.db.models import Avg, Count, Q, Sum
        from django.db.models.functions import TruncDate
        from tickets.models import EventRegistration, TicketType
        from payments.models import PaymentTransaction
        from photos.models.photo import Photo, PhotoFace, UserPhoto

        event = generics.get_object_or_404(Event, id=id)
        self.check_object_permissions(request, event)

        # 1. Registration & Check-in Funnel
        regs_qs = EventRegistration.objects.filter(event=event).exclude(
            status=EventRegistration.Status.CANCELLED
        )
        total_registered = regs_qs.count()
        confirmed_count = regs_qs.filter(
            status__in=[EventRegistration.Status.CONFIRMED, EventRegistration.Status.CHECKED_IN]
        ).count()
        checked_in_count = regs_qs.filter(checked_in=True).count()
        check_in_rate_pct = round((checked_in_count / total_registered * 100), 1) if total_registered else 0.0

        capacity = event.max_participants or 0
        capacity_fill_pct = round((total_registered / capacity * 100), 1) if capacity else 0.0

        tx_revenue = (
            PaymentTransaction.objects.filter(
                registration__event=event,
                status=PaymentTransaction.Status.SUCCESS,
            )
            .aggregate(total=Sum("amount"))
            .get("total")
        )
        if tx_revenue is not None:
            total_revenue = float(tx_revenue)
        else:
            reg_rev = (
                regs_qs.filter(
                    status__in=[EventRegistration.Status.CONFIRMED, EventRegistration.Status.CHECKED_IN]
                )
                .aggregate(total=Sum("final_amount_paid"))
                .get("total")
                or 0
            )
            total_revenue = float(reg_rev)

        # 2. AI Match Pulse
        ai_consented_count = regs_qs.filter(ai_consent=True).count()
        ai_consent_rate_pct = round((ai_consented_count / total_registered * 100), 1) if total_registered else 0.0

        photos_qs = Photo.objects.filter(event=event)
        total_photos = photos_qs.count()
        status_rows = photos_qs.values("ai_status").annotate(count=Count("id"))
        status_map = {r["ai_status"]: r["count"] for r in status_rows}

        total_faces_detected = PhotoFace.objects.filter(photo__event=event).count()
        user_photos_qs = UserPhoto.objects.filter(event=event)
        matched_attendees_count = user_photos_qs.values("user_id").distinct().count()
        notified_attendees_count = (
            user_photos_qs.filter(notified_at__isnull=False).values("user_id").distinct().count()
        )
        avg_conf = user_photos_qs.aggregate(avg=Avg("confidence_score")).get("avg")
        avg_match_confidence_pct = round(float(avg_conf) * 100, 1) if avg_conf else 0.0
        ai_match_coverage_pct = (
            round((matched_attendees_count / ai_consented_count * 100), 1)
            if ai_consented_count
            else 0.0
        )

        # 3. Registrations Over Time (daily velocity)
        daily_rows = (
            regs_qs.annotate(day=TruncDate("registered_at"))
            .values("day")
            .annotate(count=Count("id"), revenue=Sum("final_amount_paid"))
            .order_by("day")
        )
        registrations_over_time = [
            {
                "date": str(r["day"]),
                "count": r["count"],
                "revenue": float(r["revenue"] or 0),
            }
            for r in daily_rows
            if r["day"] is not None
        ]

        # 4. Ticket Tier Breakdown
        tiers = []
        for tt in TicketType.objects.filter(event=event).order_by("price", "name"):
            sold = regs_qs.filter(ticket_type=tt).count()
            qty = tt.quantity or 0
            tier_rev = float(
                regs_qs.filter(ticket_type=tt).aggregate(total=Sum("final_amount_paid")).get("total")
                or (sold * float(tt.price or 0))
            )
            tiers.append(
                {
                    "id": str(tt.id),
                    "name": tt.name,
                    "price": float(tt.price or 0),
                    "sold": sold,
                    "capacity": qty,
                    "fill_pct": round((sold / qty * 100), 1) if qty else 0.0,
                    "revenue": tier_rev,
                }
            )

        # 5. Photographer / Uploader Leaderboard
        uploader_rows = (
            photos_qs.values(
                "uploader_id",
                "uploader__first_name",
                "uploader__last_name",
                "uploader__username",
                "uploader__email",
            )
            .annotate(
                photos_uploaded=Count("id", distinct=True),
                faces_detected=Count("faces", distinct=True),
                attendees_matched=Count("mapped_users__user_id", distinct=True),
                total_matches=Count("mapped_users", distinct=True),
            )
            .order_by("-photos_uploaded", "-attendees_matched")
        )
        photographer_leaderboard = [
            {
                "id": str(r["uploader_id"]),
                "full_name": (
                    f"{r['uploader__first_name'] or ''} {r['uploader__last_name'] or ''}".strip()
                    or r["uploader__username"]
                ),
                "email": r["uploader__email"],
                "photos_uploaded": r["photos_uploaded"],
                "faces_detected": r["faces_detected"],
                "attendees_matched": r["attendees_matched"],
                "total_matches": r["total_matches"],
            }
            for r in uploader_rows
        ]

        return Response(
            {
                "event_id": str(event.id),
                "event_title": event.title,
                "currency": event.currency or "USD",
                "overview": {
                    "total_registered": total_registered,
                    "confirmed_count": confirmed_count,
                    "checked_in_count": checked_in_count,
                    "check_in_rate_pct": check_in_rate_pct,
                    "capacity": capacity,
                    "capacity_fill_pct": capacity_fill_pct,
                    "total_revenue": total_revenue,
                },
                "ai_pulse": {
                    "ai_consented_count": ai_consented_count,
                    "ai_consent_rate_pct": ai_consent_rate_pct,
                    "matched_attendees_count": matched_attendees_count,
                    "notified_attendees_count": notified_attendees_count,
                    "ai_match_coverage_pct": ai_match_coverage_pct,
                    "total_photos": total_photos,
                    "total_faces_detected": total_faces_detected,
                    "avg_match_confidence_pct": avg_match_confidence_pct,
                    "photo_status_breakdown": {
                        "MAPPED_TO_USERS": status_map.get("MAPPED_TO_USERS", 0),
                        "FACES_DETECTED": status_map.get("FACES_DETECTED", 0),
                        "NO_FACES": status_map.get("NO_FACES", 0),
                        "PENDING": status_map.get("PENDING", 0),
                        "FAILED": status_map.get("FAILED", 0),
                    },
                },
                "registrations_over_time": registrations_over_time,
                "ticket_tiers": tiers,
                "photographer_leaderboard": photographer_leaderboard,
            }
        )
