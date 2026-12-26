from django.db import transaction
from django.db.models import Q
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema
from ..models import EventOwnerProfile, VendorProfile, AttendeeProfile
from ..models.biometrics import BiometricIdentity
from ..serializers import EventOwnerProfileSerializer, VendorProfileSerializer


@extend_schema(tags=["Profiles"], 
               summary="Update Owner Profile"
               )
class EventOwnerProfileUpdateView(generics.RetrieveUpdateAPIView):
    serializer_class = EventOwnerProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        # Automatically fetch the profile for the logged-in owner
        return self.request.user.owner_profile


@extend_schema(tags=["Profiles"], summary="Update Vendor Profile")
class VendorProfileUpdateView(generics.RetrieveUpdateAPIView):
    serializer_class = VendorProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        # Automatically fetch the profile for the logged-in vendor
        return self.request.user.vendor_profile

@extend_schema(tags=["Profiles"], summary="Update Attendee/User Base Profile")
class AttendeeProfileUpdateView(generics.RetrieveUpdateAPIView):
    from ..serializers.user import UpdateAttendeeProfileSerializer
    serializer_class = UpdateAttendeeProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return self.request.user


@extend_schema(
    tags=["Profiles"],
    summary="Delete Biometric Data (Right to be Forgotten)",
    description=(
        "Permanently deletes the authenticated user's BiometricIdentity vector, clears their reference selfie, "
        "revokes AI photo matching consent on all registrations, and removes AI-matched UserPhoto links."
    ),
)
class DeleteBiometricDataView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def delete(self, request):
        user = request.user

        biometrics_deleted, _ = BiometricIdentity.objects.filter(
            Q(user=user) | Q(email=user.email)
        ).delete()

        # Clear and delete stored reference selfie on any linked AttendeeProfile
        profiles = AttendeeProfile.objects.filter(Q(user=user) | Q(email=user.email))
        for profile in profiles:
            if profile.reference_image:
                try:
                    profile.reference_image.delete(save=False)
                except Exception:
                    pass
                profile.reference_image = None
                profile.save(update_fields=["reference_image"])

        from tickets.models import EventRegistration
        from photos.models import UserPhoto

        registrations_updated = EventRegistration.objects.filter(
            Q(attendee_email=user.email) | Q(attendee__user=user)
        ).update(ai_consent=False)

        ai_photos_removed, _ = UserPhoto.objects.filter(
            user=user,
            source="AI",
        ).delete()

        return Response(
            {
                "detail": "Biometric data and AI-matched photo links have been permanently deleted.",
                "biometrics_deleted": biometrics_deleted,
                "registrations_updated": registrations_updated,
                "ai_photos_removed": ai_photos_removed,
            },
            status=status.HTTP_200_OK,
        )
