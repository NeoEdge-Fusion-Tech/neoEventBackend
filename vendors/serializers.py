from rest_framework import serializers
from .models import VendorBusiness, VendorGalleryCategory, VendorGalleryEvent, VendorGallery

class VendorBusinessSerializer(serializers.ModelSerializer):
    class Meta:
        model = VendorBusiness
        fields = '__all__'
        read_only_fields = ('user', 'id', 'created_at', 'updated_at')

class VendorGallerySerializer(serializers.ModelSerializer):
    class Meta:
        model = VendorGallery
        fields = '__all__'
        read_only_fields = ('id', 'created_at', 'updated_at')

class VendorGalleryEventSerializer(serializers.ModelSerializer):
    media = VendorGallerySerializer(many=True, read_only=True)
    
    class Meta:
        model = VendorGalleryEvent
        fields = '__all__'
        read_only_fields = ('id', 'created_at', 'updated_at')

class VendorGalleryCategorySerializer(serializers.ModelSerializer):
    events = VendorGalleryEventSerializer(many=True, read_only=True)
    
    class Meta:
        model = VendorGalleryCategory
        fields = '__all__'
        read_only_fields = ('vendor', 'id', 'created_at', 'updated_at')

class VendorPublicProfileSerializer(serializers.ModelSerializer):
    gallery_categories = VendorGalleryCategorySerializer(many=True, read_only=True)
    username = serializers.ReadOnlyField(source='user.username')
    bio = serializers.ReadOnlyField(source='user.bio')
    
    class Meta:
        model = VendorBusiness
        fields = ['id', 'username', 'bio', 'business_name', 'address', 'city', 'state_or_county', 'country', 'email', 'phone_number', 'gallery_categories', 'custom_url']


class VendorMarketplaceSerializer(serializers.ModelSerializer):
    user_id = serializers.UUIDField(source='user.id', read_only=True)
    profile_slug = serializers.SerializerMethodField()
    subtype = serializers.SerializerMethodField()
    service_title = serializers.SerializerMethodField()
    service_areas = serializers.SerializerMethodField()
    bio = serializers.SerializerMethodField()
    profile_image = serializers.SerializerMethodField()
    base_rate = serializers.SerializerMethodField()
    rate_unit = serializers.SerializerMethodField()
    years_of_experience = serializers.SerializerMethodField()
    is_available_for_hire = serializers.SerializerMethodField()
    is_verified = serializers.SerializerMethodField()
    average_rating = serializers.SerializerMethodField()
    rating_count = serializers.SerializerMethodField()
    events_completed = serializers.SerializerMethodField()
    portfolio_previews = serializers.SerializerMethodField()

    class Meta:
        model = VendorBusiness
        fields = [
            'id',
            'user_id',
            'business_name',
            'custom_url',
            'profile_slug',
            'email',
            'phone_number',
            'city',
            'state_or_county',
            'country',
            'is_registered',
            'subtype',
            'service_title',
            'service_areas',
            'bio',
            'profile_image',
            'base_rate',
            'rate_unit',
            'years_of_experience',
            'is_available_for_hire',
            'is_verified',
            'average_rating',
            'rating_count',
            'events_completed',
            'portfolio_previews',
        ]

    def _vp(self, obj):
        return getattr(obj.user, 'vendor_profile', None)

    def _abs_url(self, file_field):
        if not file_field:
            return None
        try:
            url = file_field.url
        except Exception:
            url = str(file_field)
        if not url:
            return None
        request = self.context.get('request')
        if request and not url.startswith(('http://', 'https://')):
            return request.build_absolute_uri(url)
        return url

    def get_profile_slug(self, obj):
        return obj.custom_url or str(obj.id)

    def get_subtype(self, obj):
        vp = self._vp(obj)
        return vp.subtype if vp else 'VENDOR'

    def get_service_title(self, obj):
        vp = self._vp(obj)
        return vp.service_title if vp and vp.service_title else ''

    def get_service_areas(self, obj):
        vp = self._vp(obj)
        return vp.service_areas if vp and vp.service_areas else ''

    def get_bio(self, obj):
        vp = self._vp(obj)
        return vp.bio if (vp and vp.bio) else ''

    def get_profile_image(self, obj):
        vp = self._vp(obj)
        if vp and vp.profile_image:
            return self._abs_url(vp.profile_image)
        if obj.user.profile_image:
            return self._abs_url(obj.user.profile_image)
        return None

    def get_base_rate(self, obj):
        vp = self._vp(obj)
        return float(vp.base_rate) if (vp and vp.base_rate is not None) else None

    def get_rate_unit(self, obj):
        vp = self._vp(obj)
        return vp.rate_unit if vp else 'per_event'

    def get_years_of_experience(self, obj):
        vp = self._vp(obj)
        return vp.years_of_experience if vp else 0

    def get_is_available_for_hire(self, obj):
        vp = self._vp(obj)
        return vp.is_available_for_hire if vp else True

    def get_is_verified(self, obj):
        vp = self._vp(obj)
        return bool(obj.is_registered or (vp and vp.is_cac_verified))

    def get_average_rating(self, obj):
        annotated = getattr(obj, 'computed_avg_rating', None)
        if annotated is not None:
            return round(float(annotated), 2)
        vp = self._vp(obj)
        return round(float(vp.average_rating), 2) if vp else 0.0

    def get_rating_count(self, obj):
        annotated = getattr(obj, 'computed_rating_count', None)
        if annotated is not None:
            return int(annotated)
        vp = self._vp(obj)
        return int(vp.total_reviews) if vp else 0

    def get_events_completed(self, obj):
        annotated = getattr(obj, 'computed_events_completed', None)
        return int(annotated) if annotated is not None else 0

    def get_portfolio_previews(self, obj):
        previews = []
        # 1. Portfolio gallery images
        gallery_imgs = (
            VendorGallery.objects.filter(
                event__category__vendor=obj,
                file_type=VendorGallery.FileType.IMAGE,
            )
            .order_by('-created_at')[:3]
        )
        for item in gallery_imgs:
            url = self._abs_url(item.media_file)
            if url:
                previews.append(url)

        # 2. Fallback to category cover images
        if len(previews) < 3:
            cats = obj.gallery_categories.exclude(cover_image='').exclude(cover_image__isnull=True)[:3]
            for cat in cats:
                url = self._abs_url(cat.cover_image)
                if url and url not in previews:
                    previews.append(url)
                if len(previews) >= 3:
                    break

        # 3. Fallback to public event photos uploaded by this photographer
        if len(previews) < 3:
            from photos.models import Photo
            photos = (
                Photo.objects.filter(uploader=obj.user, is_public=True, event__is_public=True, event__is_archived=False)
                .order_by('-created_at')[:3]
            )
            for p in photos:
                url = self._abs_url(p.raw_media_file or p.media_file)
                if url and url not in previews:
                    previews.append(url)
                if len(previews) >= 3:
                    break

        return previews[:3]
