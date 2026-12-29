from django.db.models import Avg, Count, Q, Value
from django.db.models.functions import Coalesce
from rest_framework import generics, permissions
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import VendorBusiness, VendorGalleryCategory, VendorGalleryEvent, VendorGallery
from .serializers import (
    VendorBusinessSerializer, 
    VendorGalleryCategorySerializer, 
    VendorGalleryEventSerializer, 
    VendorGallerySerializer,
    VendorPublicProfileSerializer,
    VendorMarketplaceSerializer,
)

class VendorPermissionMixin:
    def get_vendor_business(self):
        try:
            return self.request.user.vendor_business
        except VendorBusiness.DoesNotExist:
            raise PermissionDenied("User is not a vendor.")

class VendorBusinessDetailView(generics.RetrieveUpdateAPIView, VendorPermissionMixin):
    serializer_class = VendorBusinessSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return self.get_vendor_business()

class VendorGalleryCategoryListCreateView(generics.ListCreateAPIView, VendorPermissionMixin):
    serializer_class = VendorGalleryCategorySerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        vendor = self.get_vendor_business()
        return VendorGalleryCategory.objects.filter(vendor=vendor)

    def perform_create(self, serializer):
        vendor = self.get_vendor_business()
        serializer.save(vendor=vendor)

class VendorGalleryCategoryDetailView(generics.RetrieveUpdateDestroyAPIView, VendorPermissionMixin):
    serializer_class = VendorGalleryCategorySerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        vendor = self.get_vendor_business()
        return VendorGalleryCategory.objects.filter(vendor=vendor)

class VendorGalleryEventListCreateView(generics.ListCreateAPIView, VendorPermissionMixin):
    serializer_class = VendorGalleryEventSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        vendor = self.get_vendor_business()
        return VendorGalleryEvent.objects.filter(category__vendor=vendor)

class VendorGalleryEventDetailView(generics.RetrieveUpdateDestroyAPIView, VendorPermissionMixin):
    serializer_class = VendorGalleryEventSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        vendor = self.get_vendor_business()
        return VendorGalleryEvent.objects.filter(category__vendor=vendor)

class VendorGalleryListCreateView(generics.ListCreateAPIView, VendorPermissionMixin):
    serializer_class = VendorGallerySerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        vendor = self.get_vendor_business()
        return VendorGallery.objects.filter(event__category__vendor=vendor)

class VendorGalleryDetailView(generics.RetrieveUpdateDestroyAPIView, VendorPermissionMixin):
    serializer_class = VendorGallerySerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        vendor = self.get_vendor_business()
        return VendorGallery.objects.filter(event__category__vendor=vendor)

class VendorPublicProfileView(generics.RetrieveAPIView):
    queryset = VendorBusiness.objects.all()
    serializer_class = VendorPublicProfileSerializer
    permission_classes = [permissions.AllowAny]
    lookup_field = 'lookup'

    def get_object(self):
        from django.shortcuts import get_object_or_404
        from django.core.exceptions import ValidationError
        lookup = self.kwargs.get(self.lookup_field)
        try:
            return VendorBusiness.objects.get(id=lookup)
        except (ValueError, ValidationError, VendorBusiness.DoesNotExist):
            pass
        try:
            return VendorBusiness.objects.get(user__id=lookup)
        except (ValueError, ValidationError, VendorBusiness.DoesNotExist):
            pass
        obj = VendorBusiness.objects.filter(custom_url=lookup).first() or VendorBusiness.objects.filter(user__username=lookup).first()
        if obj:
            return obj
        return get_object_or_404(VendorBusiness, custom_url=lookup)


class VendorMarketplaceListView(APIView):
    """
    Public searchable directory of NeoEvent creatives & vendors.
    Supports ?q=, ?subtype=, ?location=, ?min_rating=, and ?sort=.
    """
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        qs = (
            VendorBusiness.objects.select_related('user', 'user__vendor_profile')
            .filter(user__is_active=True)
            .annotate(
                computed_avg_rating=Coalesce(Avg('user__received_ratings__rating'), Value(0.0)),
                computed_rating_count=Count('user__received_ratings', distinct=True),
                computed_events_completed=Count(
                    'user__event_assignments',
                    filter=Q(user__event_assignments__is_confirmed=True),
                    distinct=True,
                ),
            )
        )

        # Build dynamic filter facets before narrowing
        subtypes_set = set()
        locations_set = set()
        for vb in qs:
            vp = getattr(vb.user, 'vendor_profile', None)
            if vp and vp.subtype:
                subtypes_set.add(vp.subtype.upper())
            loc = ', '.join(p for p in [vb.city, vb.state_or_county] if p)
            if loc:
                locations_set.add(loc)

        q = (request.query_params.get('q') or '').strip()
        if q:
            qs = qs.filter(
                Q(business_name__icontains=q)
                | Q(city__icontains=q)
                | Q(state_or_county__icontains=q)
                | Q(country__icontains=q)
                | Q(user__vendor_profile__subtype__icontains=q)
                | Q(user__vendor_profile__service_title__icontains=q)
                | Q(user__vendor_profile__service_areas__icontains=q)
                | Q(user__vendor_profile__bio__icontains=q)
            )

        subtype = (request.query_params.get('subtype') or '').strip().upper()
        if subtype and subtype != 'ALL':
            qs = qs.filter(user__vendor_profile__subtype__iexact=subtype)

        location = (request.query_params.get('location') or '').strip()
        if location:
            qs = qs.filter(
                Q(city__icontains=location)
                | Q(state_or_county__icontains=location)
                | Q(country__icontains=location)
                | Q(user__vendor_profile__service_areas__icontains=location)
            )

        min_rating_raw = request.query_params.get('min_rating')
        if min_rating_raw:
            try:
                min_rating = float(min_rating_raw)
                qs = qs.filter(computed_avg_rating__gte=min_rating)
            except (TypeError, ValueError):
                pass

        sort = (request.query_params.get('sort') or 'top_rated').strip().lower()
        if sort == 'most_experienced':
            qs = qs.order_by('-user__vendor_profile__years_of_experience', '-computed_avg_rating', '-created_at')
        elif sort == 'rate_asc':
            qs = qs.order_by('user__vendor_profile__base_rate', '-computed_avg_rating')
        elif sort == 'rate_desc':
            qs = qs.order_by('-user__vendor_profile__base_rate', '-computed_avg_rating')
        elif sort == 'newest':
            qs = qs.order_by('-created_at')
        else:
            qs = qs.order_by('-computed_avg_rating', '-computed_events_completed', '-created_at')

        serializer = VendorMarketplaceSerializer(qs, many=True, context={'request': request})
        return Response(
            {
                'count': qs.count(),
                'facets': {
                    'subtypes': sorted(subtypes_set),
                    'locations': sorted(locations_set),
                },
                'results': serializer.data,
            }
        )
