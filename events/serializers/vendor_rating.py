from rest_framework import serializers
from ..models import VendorRating

class VendorRatingSerializer(serializers.ModelSerializer):
    attendee_name = serializers.SerializerMethodField()
    vendor_name = serializers.SerializerMethodField()

    class Meta:
        model = VendorRating
        fields = ['id', 'rating', 'review', 'created_at', 'attendee_name', 'vendor_name']
        read_only_fields = ['id', 'created_at']

    def get_attendee_name(self, obj):
        if obj.attendee:
            if hasattr(obj.attendee, 'attendee_profile') and obj.attendee.attendee_profile.full_name:
                return obj.attendee.attendee_profile.full_name
            return obj.attendee.get_full_name() or obj.attendee.username
        return ""

    def get_vendor_name(self, obj):
        if obj.vendor:
            if hasattr(obj.vendor, 'vendor_business') and obj.vendor.vendor_business.business_name:
                return obj.vendor.vendor_business.business_name
            if hasattr(obj.vendor, 'vendor_profile') and obj.vendor.vendor_profile.service_title:
                return obj.vendor.vendor_profile.service_title
            return obj.vendor.get_full_name() or obj.vendor.username
        return ""
