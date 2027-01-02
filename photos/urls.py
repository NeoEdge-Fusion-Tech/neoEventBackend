# from django.urls import path
# from .views import (
#     PhotoUploadView, 
#     UserGalleryView, 
#     PhotographerPhotoListView, 
#     PhotoDeleteView,
#     UserPhotoCountView
# )

# urlpatterns = [
#     path('upload/', PhotoUploadView.as_view(), name='photo-upload'),
#     path('gallery/', UserGalleryView.as_view(), name='user-gallery'),
#     path('stats/count/', UserPhotoCountView.as_view(), name='photo-count'),
#     path('my-uploads/', PhotographerPhotoListView.as_view(), name='photographer-photos'),
#     path('delete/<int:pk>/', PhotoDeleteView.as_view(), name='photo-delete'),
# ]


from django.urls import path

from .views import (
    PhotoUploadView,
    PhotoDeleteView,
    PhotoListView,
    EventGalleryView,
    RetrySinglePhotoView,
    EventOwnerGalleryView,
    PersonalGalleryZipView,
    UserPhotoCountView,
    MyPhotoAlbumsView,
    LivePhotoWallView,
    PhotographerPhotoListView,
    NotifyAttendeesView,
    GeneratePresignedUrlView,
    ConfirmBulkS3UploadView,
    CloudinaryUploadView,
)

urlpatterns = [

    path(
        "stats/count/",
        UserPhotoCountView.as_view(),
        name="photo-count",
    ),

    path(
        "my-albums/",
        MyPhotoAlbumsView.as_view(),
        name="my-photo-albums",
    ),

    path(
        "photographer-photos/",
        PhotographerPhotoListView.as_view(),
        name="photographer-photos",
    ),

    path(
        "events/<uuid:event_id>/upload/",
        PhotoUploadView.as_view(),
        name="event-photo-upload",
    ),

    path(
        "<uuid:pk>/",
        PhotoDeleteView.as_view(),
        name="photo-delete",
    ),

    path(
        "<uuid:pk>/retry/",
        RetrySinglePhotoView.as_view(),
        name="photo-retry",
    ),

    path(
        "events/<uuid:event_id>/",
        PhotoListView.as_view(),
        name="event-photo-list",
    ),

    path(
        "events/<uuid:event_id>/owner-gallery/",
        EventOwnerGalleryView.as_view(),
        name="event-owner-gallery",
    ),

    path(
        "events/<uuid:event_id>/live-wall/",
        LivePhotoWallView.as_view(),
        name="event-live-wall",
    ),

    path(
        "gallery/",
        EventGalleryView.as_view(),
        name="event-gallery",
    ),

    path(
        "events/<uuid:event_id>/download-personal-zip/",
        PersonalGalleryZipView.as_view(),
        name="download-personal-zip",
    ),

    path(
        "events/<uuid:event_id>/notify-attendees/",
        NotifyAttendeesView.as_view(),
        name="notify-attendees",
    ),
    path(
        "events/<uuid:event_id>/generate-upload-urls/",
        GeneratePresignedUrlView.as_view(),
        name="generate-upload-urls",
    ),
    path(
        "events/<uuid:event_id>/confirm-bulk-s3-upload/",
        ConfirmBulkS3UploadView.as_view(),
        name="confirm-bulk-s3-upload",
    ),
    path(
        "local-upload/<path:filepath>",
        CloudinaryUploadView.as_view(),
        name="local-upload",
    ),
]