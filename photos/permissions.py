from rest_framework.permissions import BasePermission

from events.models import Event, EventVendor


class CanUploadPhotos(BasePermission):

    message = (
        "Only confirmed photographers assigned "
        "to this event or the event owner can upload photos."
    )

    def has_permission(self, request, view):

        event_id = view.kwargs.get("event_id")

        if not request.user.is_authenticated:
            return False

        if getattr(request.user, "role", None) == "ADMIN":
            return True

        if Event.objects.filter(id=event_id, owner=request.user).exists():
            return True

        return EventVendor.objects.filter(
            event_id=event_id,
            vendor=request.user,
            role=EventVendor.VendorRole.PHOTOGRAPHER,
            is_confirmed=True,
        ).exists()

        