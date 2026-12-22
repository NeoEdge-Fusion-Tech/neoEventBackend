from django.conf import settings
from rest_framework import serializers
from ..models import User, EventOwnerProfile, VendorProfile
from ..models.biometrics import BiometricIdentity
from .profiles import EventOwnerProfileSerializer, VendorProfileSerializer


def _get_reference_image_url(user, request=None):
    """
    Returns a short-lived presigned GET URL for attendee reference selfies when S3/MinIO is active,
    so biometric selfies do not depend on public bucket readability.
    """
    if not (hasattr(user, "attendee_profile") and user.attendee_profile and user.attendee_profile.reference_image):
        return None

    ref_img = user.attendee_profile.reference_image
    name = getattr(ref_img, "name", "") or ""

    if getattr(settings, "USE_S3", False) and name and not (name.startswith("http://") or name.startswith("https://")):
        try:
            import boto3
            from botocore.config import Config

            endpoint_url = getattr(settings, "AWS_S3_PUBLIC_ENDPOINT_URL", None) or getattr(
                settings, "AWS_S3_ENDPOINT_URL", None
            )
            client_kwargs = {
                "aws_access_key_id": settings.AWS_ACCESS_KEY_ID,
                "aws_secret_access_key": settings.AWS_SECRET_ACCESS_KEY,
                "region_name": settings.AWS_S3_REGION_NAME,
                "config": Config(signature_version="s3v4"),
            }
            if endpoint_url:
                client_kwargs["endpoint_url"] = endpoint_url

            s3_client = boto3.client("s3", **client_kwargs)
            storage_location = (getattr(ref_img.storage, "location", "") or "").strip("/")
            object_key = f"{storage_location}/{name.lstrip('/')}" if storage_location else name.lstrip("/")

            return s3_client.generate_presigned_url(
                "get_object",
                Params={"Bucket": settings.AWS_STORAGE_BUCKET_NAME, "Key": object_key},
                ExpiresIn=900,
            )
        except Exception:
            pass

    url = ref_img.url
    if request and url and not (url.startswith("http://") or url.startswith("https://")):
        return request.build_absolute_uri(url)
    return url


def _get_biometric_status_tuple(user):
    identity = BiometricIdentity.objects.filter(user=user).first()
    if identity is None:
        identity = BiometricIdentity.objects.filter(email=user.email).first()
    if identity is None:
        return BiometricIdentity.Status.NOT_SET, ""
    if identity.status:
        return identity.status, identity.status_message or ""
    if identity.face_encoding is not None:
        return BiometricIdentity.Status.READY, "Face profile active and ready for event photo matching."
    return BiometricIdentity.Status.PROCESSING, "Analyzing your reference photo..."


def _dispatch_biometric_extraction(email, image_url, user_id):
    from core.sqs import dispatch_task

    dispatch_task(
        "process_biometric_image",
        {
            "email": email,
            "image_url": str(image_url),
            "user_id": str(user_id) if user_id else None,
        },
    )


class UserSerializer(serializers.ModelSerializer):
    owner_profile = EventOwnerProfileSerializer(read_only=True)
    vendor_profile = VendorProfileSerializer(read_only=True)
    vendor_business_id = serializers.SerializerMethodField()
    reference_image = serializers.SerializerMethodField()
    biometric_status = serializers.SerializerMethodField()
    biometric_status_message = serializers.SerializerMethodField()
    
    # is_verified = serializers.BooleanField(source="is_email_verified", read_only=True)
    available_profiles = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            "id", "username", "email", "phone_number", "first_name", "last_name", 
            "role", "is_email_verified", "onboarding_status", "owner_profile", 
            "vendor_profile", "vendor_business_id", "date_joined", 
            "profile_image", "reference_image", "biometric_status",
            "biometric_status_message", "available_profiles"
        )
        read_only_fields = (
            "id", "role", "is_email_verified", "onboarding_status", "date_joined",
            "biometric_status", "biometric_status_message", "available_profiles"
        )

    def get_available_profiles(self, obj):
        profiles = []
        if hasattr(obj, 'owner_profile') and obj.owner_profile:
            profiles.append(User.Role.OWNER)
        if hasattr(obj, 'vendor_profile') and obj.vendor_profile:
            profiles.append(User.Role.VENDOR)
        if hasattr(obj, 'attendee_profile') and obj.attendee_profile:
            profiles.append(User.Role.ATTENDEE)
        if hasattr(obj, 'validator_profile') and obj.validator_profile:
            profiles.append(User.Role.VALIDATOR)
        return profiles

    def get_vendor_business_id(self, obj):
        if hasattr(obj, 'vendor_business') and obj.vendor_business:
            return str(obj.vendor_business.id)
        return None

    def get_reference_image(self, obj):
        return _get_reference_image_url(obj, self.context.get("request"))

    def get_biometric_status(self, obj):
        return _get_biometric_status_tuple(obj)[0]

    def get_biometric_status_message(self, obj):
        return _get_biometric_status_tuple(obj)[1]


class UpdateOwnerProfileSerializer(serializers.ModelSerializer):
    owner_profile = EventOwnerProfileSerializer()

    class Meta:
        model = User
        fields = ("first_name", "last_name", "owner_profile")

    def update(self, instance, validated_data):
        profile_data = validated_data.pop("owner_profile", {})
        # Update User fields
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        # Update Profile fields
        if profile_data:
            profile, _ = EventOwnerProfile.objects.get_or_create(user=instance)
            for attr, value in profile_data.items():
                setattr(profile, attr, value)
            profile.save()
            
        return instance



class UpdateVendorProfileSerializer(serializers.ModelSerializer):
    """Allows vendors to update their service profile."""

    vendor_profile = VendorProfileSerializer()

    class Meta:
        model = User
        fields = (
            "first_name",
            "last_name",
            "phone_number",
            "profile_image",
            "bio",
            "portfolio_website",
            "instagram_handle",
            "twitter_handle",
            "vendor_profile",
        )

    def update(self, instance, validated_data):
        profile_data = validated_data.pop("vendor_profile", {})
        profile_image_changed = "profile_image" in validated_data and validated_data["profile_image"] is not None
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if profile_data:
            profile, _ = VendorProfile.objects.get_or_create(user=instance)
            for attr, value in profile_data.items():
                setattr(profile, attr, value)
            profile.save()

        # Only trigger biometric extraction if the vendor uploaded a new profile image
        # and does not already have a dedicated reference selfie
        has_reference = (
            hasattr(instance, 'attendee_profile')
            and instance.attendee_profile
            and bool(instance.attendee_profile.reference_image)
        )
        if profile_image_changed and not has_reference and instance.profile_image:
            _dispatch_biometric_extraction(instance.email, instance.profile_image.url, instance.id)

        return instance


class UpdateAttendeeProfileSerializer(serializers.ModelSerializer):
    """Allows any authenticated user to update base profile fields and biometric reference photo."""
    profile_image = serializers.ImageField(required=False, allow_null=True)
    reference_image = serializers.ImageField(required=False, allow_null=True)
    biometric_status = serializers.SerializerMethodField()
    biometric_status_message = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            "id",
            "username",
            "email",
            "role",
            "first_name",
            "last_name",
            "phone_number",
            "profile_image",
            "reference_image",
            "biometric_status",
            "biometric_status_message",
        )
        read_only_fields = ("id", "username", "email", "role", "biometric_status", "biometric_status_message")

    def get_biometric_status(self, obj):
        return _get_biometric_status_tuple(obj)[0]

    def get_biometric_status_message(self, obj):
        return _get_biometric_status_tuple(obj)[1]

    def update(self, instance, validated_data):
        profile_image = validated_data.pop("profile_image", None)
        reference_image = validated_data.pop("reference_image", None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
            
        if profile_image is not None:
            instance.profile_image = profile_image
            
        instance.save()

        image_url_to_process = None
        if reference_image is not None:
            from ..models.attendee import AttendeeProfile
            profile = (
                AttendeeProfile.objects.filter(user=instance).first()
                or AttendeeProfile.objects.filter(email=instance.email).first()
            )
            if profile:
                if not profile.user_id:
                    profile.user = instance
            else:
                profile = AttendeeProfile(
                    user=instance,
                    email=instance.email,
                    full_name=f"{instance.first_name} {instance.last_name}".strip() or instance.username,
                )
            profile.reference_image = reference_image
            profile.save()
            image_url_to_process = profile.reference_image.url
        elif profile_image is not None:
            # Fallback to profile_image only if user has no dedicated reference selfie
            has_reference = (
                hasattr(instance, 'attendee_profile')
                and instance.attendee_profile
                and bool(instance.attendee_profile.reference_image)
            )
            if not has_reference and instance.profile_image:
                image_url_to_process = instance.profile_image.url

        if image_url_to_process:
            BiometricIdentity.objects.update_or_create(
                email=instance.email,
                defaults={
                    "user": instance,
                    "status": BiometricIdentity.Status.PROCESSING,
                    "status_message": "Analyzing your reference photo...",
                },
            )
            _dispatch_biometric_extraction(instance.email, image_url_to_process, instance.id)
            
        return instance
        
    def to_representation(self, instance):
        ret = super().to_representation(instance)
        ret["reference_image"] = _get_reference_image_url(instance, self.context.get("request"))
        return ret

