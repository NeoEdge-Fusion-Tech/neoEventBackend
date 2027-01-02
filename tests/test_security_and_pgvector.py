import hashlib
import hmac
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.utils import timezone
from pgvector.django import CosineDistance
from rest_framework.test import APIClient

from accounts.models.attendee import AttendeeProfile
from accounts.models.biometrics import BiometricIdentity
from accounts.models.user import User
from events.models.event import Event
from payments.models import PaymentTransaction
from photos.models.photo import Photo, PhotoFace, UserPhoto
from photos.tasks import extract_faces_from_photos
from tickets.models.event_registration import EventRegistration
from tickets.models.ticket_type import TicketType


def _make_user(username, email, role=User.Role.ATTENDEE, password="TestPassword123!"):
    return User.objects.create_user(
        username=username,
        email=email,
        password=password,
        role=role,
        is_email_verified=True,
    )


def _make_event(owner, title="NeoEvent Security Summit", is_public_gallery_enabled=False):
    now = timezone.now()
    return Event.objects.create(
        owner=owner,
        title=title,
        description="Security & pgvector test event",
        venue_name="Main Hall",
        venue_address="123 Event Way",
        start_date=now + timedelta(days=1),
        end_date=now + timedelta(days=2),
        registration_deadline=now + timedelta(hours=12),
        status=Event.Status.PUBLISHED,
        is_public=True,
        is_public_gallery_enabled=is_public_gallery_enabled,
    )


def _tiny_jpeg(name="sample.jpg"):
    # Minimal valid JPEG bytes
    return SimpleUploadedFile(
        name,
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9",
        content_type="image/jpeg",
    )


@pytest.mark.django_db
class TestPgvectorAndHnswIndexes:
    def test_postgres_pgvector_and_hnsw_indexes_present(self):
        assert connection.vendor == "postgresql"
        with connection.cursor() as cursor:
            cursor.execute("SELECT extname FROM pg_extension WHERE extname = 'vector';")
            assert cursor.fetchone() is not None, "pgvector extension must be enabled"

            cursor.execute(
                """
                SELECT indexname, indexdef FROM pg_indexes
                WHERE schemaname = 'public'
                  AND indexname IN ('biometric_encoding_hnsw_idx', 'photoface_embedding_hnsw_idx');
                """
            )
            indexes = dict(cursor.fetchall())

        assert "biometric_encoding_hnsw_idx" in indexes
        assert "USING hnsw" in indexes["biometric_encoding_hnsw_idx"]
        assert "photoface_embedding_hnsw_idx" in indexes
        assert "USING hnsw" in indexes["photoface_embedding_hnsw_idx"]

    def test_pgvector_cosine_distance_nearest_match(self):
        owner = _make_user("vec_owner", "vec_owner@example.com", role=User.Role.OWNER)
        u1 = _make_user("vec_u1", "vec_u1@example.com")
        u2 = _make_user("vec_u2", "vec_u2@example.com")

        vec_a = [1.0] + [0.0] * 511
        vec_b = [0.0, 1.0] + [0.0] * 510

        BiometricIdentity.objects.create(email=u1.email, user=u1, face_encoding=vec_a)
        BiometricIdentity.objects.create(email=u2.email, user=u2, face_encoding=vec_b)

        event = _make_event(owner)
        photo = Photo.objects.create(event=event, uploader=owner, media_file=_tiny_jpeg())
        PhotoFace.objects.create(photo=photo, face_embedding=vec_a, bounding_box=[0, 0, 10, 10], confidence=0.98)

        closest = (
            BiometricIdentity.objects.annotate(distance=CosineDistance("face_encoding", vec_a))
            .order_by("distance")
            .first()
        )
        assert closest is not None
        assert closest.user_id == u1.id
        assert closest.distance < 0.001


@pytest.mark.django_db
class TestBiometricConsentDispatch:
    def test_zero_consented_attendees_sends_empty_list_never_none(self, settings):
        settings.AI_INTERNAL_API_KEY = "test-internal-secret"
        owner = _make_user("consent_owner", "consent_owner@example.com", role=User.Role.OWNER)
        attendee = _make_user("no_consent_user", "noconsent@example.com")
        event = _make_event(owner)

        EventRegistration.objects.create(
            event=event,
            attendee_email=attendee.email,
            ai_consent=False,
        )
        photo = Photo.objects.create(event=event, uploader=owner, media_file=_tiny_jpeg())

        mock_resp = MagicMock(status_code=200, text="ok")
        with patch("photos.tasks.requests.post", return_value=mock_resp) as mock_post:
            extract_faces_from_photos([str(photo.id)])

        mock_post.assert_called_once()
        _, kwargs = mock_post.call_args
        assert kwargs["json"]["consented_user_ids"] == []
        assert kwargs["json"]["consented_user_ids"] is not None
        assert kwargs["headers"]["X-Internal-API-Key"] == "test-internal-secret"

    def test_multi_event_batch_grouped_by_event_and_filtered_to_consented_only(self):
        owner = _make_user("batch_owner", "batch_owner@example.com", role=User.Role.OWNER)
        consented_u = _make_user("consented_u", "consented@example.com")
        unconsented_u = _make_user("unconsented_u", "unconsented@example.com")

        ev1 = _make_event(owner, title="Event One")
        ev2 = _make_event(owner, title="Event Two")

        EventRegistration.objects.create(event=ev1, attendee_email=consented_u.email, ai_consent=True)
        EventRegistration.objects.create(event=ev1, attendee_email=unconsented_u.email, ai_consent=False)

        p1 = Photo.objects.create(event=ev1, uploader=owner, media_file=_tiny_jpeg("p1.jpg"))
        p2 = Photo.objects.create(event=ev2, uploader=owner, media_file=_tiny_jpeg("p2.jpg"))

        mock_resp = MagicMock(status_code=200, text="ok")
        with patch("photos.tasks.requests.post", return_value=mock_resp) as mock_post:
            extract_faces_from_photos([str(p1.id), str(p2.id)])

        assert mock_post.call_count == 2
        payloads_by_event = {
            call.kwargs["json"]["event_id"]: call.kwargs["json"]
            for call in mock_post.call_args_list
        }
        assert payloads_by_event[str(ev1.id)]["consented_user_ids"] == [str(consented_u.id)]
        assert payloads_by_event[str(ev2.id)]["consented_user_ids"] == []


@pytest.mark.django_db
class TestPhotoAndEventAuthorization:
    def test_zip_download_blocks_unmapped_photo_ids_idor(self):
        owner = _make_user("zip_owner", "zip_owner@example.com", role=User.Role.OWNER)
        alice = _make_user("zip_alice", "zip_alice@example.com")
        bob = _make_user("zip_bob", "zip_bob@example.com")

        event = _make_event(owner, is_public_gallery_enabled=False)
        photo_alice = Photo.objects.create(event=event, uploader=owner, media_file=_tiny_jpeg("alice.jpg"))
        photo_bob = Photo.objects.create(event=event, uploader=owner, media_file=_tiny_jpeg("bob.jpg"))

        UserPhoto.objects.create(user=alice, photo=photo_alice, event=event, confidence_score=0.91)
        UserPhoto.objects.create(user=bob, photo=photo_bob, event=event, confidence_score=0.92)

        client = APIClient()
        client.force_authenticate(user=alice)

        # Alice tries to download Bob's private photo by passing photo_ids
        resp_forbidden = client.get(f"/api/photos/events/{event.id}/download-personal-zip/?photo_ids={photo_bob.id}")
        assert resp_forbidden.status_code == 404

        # Alice downloads her own mapped photo
        resp_ok = client.get(f"/api/photos/events/{event.id}/download-personal-zip/?photo_ids={photo_alice.id}")
        assert resp_ok.status_code == 200
        assert resp_ok["Content-Type"] == "application/zip"

    def test_private_gallery_hidden_from_unmapped_attendee(self):
        owner = _make_user("gal_owner", "gal_owner@example.com", role=User.Role.OWNER)
        attendee = _make_user("gal_att", "gal_att@example.com")
        event = _make_event(owner, is_public_gallery_enabled=False)
        Photo.objects.create(event=event, uploader=owner, media_file=_tiny_jpeg())

        client = APIClient()
        client.force_authenticate(user=attendee)

        resp_gal = client.get(f"/api/photos/gallery/?event_id={event.id}&category=public")
        assert resp_gal.status_code == 200
        assert resp_gal.data["count"] == 0

        resp_list = client.get(f"/api/photos/events/{event.id}/")
        assert resp_list.status_code == 200
        assert resp_list.data["count"] == 0

    def test_notify_attendees_blocks_other_event_owner(self):
        owner_a = _make_user("owner_a", "owner_a@example.com", role=User.Role.OWNER)
        owner_b = _make_user("owner_b", "owner_b@example.com", role=User.Role.OWNER)
        event_a = _make_event(owner_a, title="Owner A Event")

        client = APIClient()
        client.force_authenticate(user=owner_b)

        with patch("core.sqs.dispatch_task") as mock_dispatch:
            resp = client.post(f"/api/photos/events/{event_a.id}/notify-attendees/")
        assert resp.status_code == 403
        mock_dispatch.assert_not_called()

        client.force_authenticate(user=owner_a)
        with patch("core.sqs.dispatch_task") as mock_dispatch:
            resp_ok = client.post(f"/api/photos/events/{event_a.id}/notify-attendees/")
        assert resp_ok.status_code == 200
        mock_dispatch.assert_called_once()


@pytest.mark.django_db
class TestPaymentIntegrityAndWebhook:
    def test_initialize_payment_honors_discounted_final_amount(self):
        owner = _make_user("pay_owner", "pay_owner@example.com", role=User.Role.OWNER)
        event = _make_event(owner)
        ticket = TicketType.objects.create(event=event, name="VIP", price=Decimal("10000.00"), quantity=50)
        reg = EventRegistration.objects.create(
            event=event,
            ticket_type=ticket,
            attendee_email="buyer@example.com",
            status=EventRegistration.Status.PENDING,
            final_amount_paid=Decimal("5000.00"),
        )

        mock_provider = MagicMock()
        mock_provider.initialize_payment.return_value = {
            "authorization_url": "https://paystack.test/auth",
            "reference": "ref",
        }

        client = APIClient()
        with patch("payments.views.get_payment_provider", return_value=mock_provider):
            resp = client.post("/api/payments/initialize/", {"registration_id": str(reg.id)}, format="json")

        assert resp.status_code == 200
        tx = PaymentTransaction.objects.get(registration=reg)
        assert tx.amount == Decimal("5000.00")
        assert mock_provider.initialize_payment.call_args.kwargs["amount"] == Decimal("5000.00")

    def test_verify_payment_rejects_underpaid_amount_and_confirms_exact(self):
        owner = _make_user("ver_owner", "ver_owner@example.com", role=User.Role.OWNER)
        event = _make_event(owner)
        ticket = TicketType.objects.create(event=event, name="Regular", price=Decimal("7500.00"), quantity=50)
        reg = EventRegistration.objects.create(
            event=event,
            ticket_type=ticket,
            attendee_email="ver@example.com",
            status=EventRegistration.Status.PENDING,
        )
        tx = PaymentTransaction.objects.create(registration=reg, amount=Decimal("7500.00"), reference="ref-underpaid")

        client = APIClient()
        mock_provider = MagicMock()
        mock_provider.verify_payment.return_value = {"status": "success", "amount": 100.0, "currency": "NGN"}

        with patch("payments.views.get_payment_provider", return_value=mock_provider):
            resp = client.post("/api/payments/verify/", {"reference": tx.reference}, format="json")

        assert resp.status_code == 400
        reg.refresh_from_db()
        assert reg.status == EventRegistration.Status.PENDING

        # Now verify with matching amount
        tx2 = PaymentTransaction.objects.create(registration=reg, amount=Decimal("7500.00"), reference="ref-exact")
        mock_provider.verify_payment.return_value = {"status": "success", "amount": 7500.0, "currency": "NGN"}

        with patch("payments.views.get_payment_provider", return_value=mock_provider):
            resp_ok = client.post("/api/payments/verify/", {"reference": tx2.reference}, format="json")

        assert resp_ok.status_code == 200
        reg.refresh_from_db()
        assert reg.status == EventRegistration.Status.CONFIRMED

    def test_paystack_webhook_validates_hmac_and_confirms_registration(self, settings):
        settings.PAYSTACK_SECRET_KEY = "sk_test_webhook_secret"
        owner = _make_user("wh_owner", "wh_owner@example.com", role=User.Role.OWNER)
        event = _make_event(owner)
        ticket = TicketType.objects.create(event=event, name="Standard", price=Decimal("4000.00"), quantity=20)
        reg = EventRegistration.objects.create(
            event=event,
            ticket_type=ticket,
            attendee_email="wh@example.com",
            status=EventRegistration.Status.PENDING,
        )
        tx = PaymentTransaction.objects.create(registration=reg, amount=Decimal("4000.00"), reference="ref-webhook-1")

        body = json.dumps(
            {"event": "charge.success", "data": {"reference": tx.reference, "amount": 400000}}
        ).encode("utf-8")

        client = APIClient()

        # Invalid signature -> 401
        resp_bad = client.post(
            "/api/payments/webhook/paystack/",
            data=body,
            content_type="application/json",
            HTTP_X_PAYSTACK_SIGNATURE="bad_sig",
        )
        assert resp_bad.status_code == 401

        # Valid HMAC-SHA512 signature -> 200 and registration confirmed
        valid_sig = hmac.new(settings.PAYSTACK_SECRET_KEY.encode("utf-8"), body, hashlib.sha512).hexdigest()
        resp_ok = client.post(
            "/api/payments/webhook/paystack/",
            data=body,
            content_type="application/json",
            HTTP_X_PAYSTACK_SIGNATURE=valid_sig,
        )
        assert resp_ok.status_code == 200
        reg.refresh_from_db()
        tx.refresh_from_db()
        assert reg.status == EventRegistration.Status.CONFIRMED
        assert tx.status == PaymentTransaction.Status.SUCCESS


@pytest.mark.django_db
class TestNeoAdminAndHealthEndpoints:
    def test_neo_admin_stats_returns_real_revenue_not_dummy(self):
        admin_user = _make_user("super_admin", "super@example.com", role=User.Role.ADMIN)
        owner = _make_user("rev_owner", "rev_owner@example.com", role=User.Role.OWNER)
        event = _make_event(owner)
        ticket = TicketType.objects.create(event=event, name="Pass", price=Decimal("7500.00"), quantity=10)
        reg = EventRegistration.objects.create(event=event, ticket_type=ticket, attendee_email="a@example.com")
        PaymentTransaction.objects.create(
            registration=reg,
            amount=Decimal("7500.00"),
            reference="ref-rev-1",
            status=PaymentTransaction.Status.SUCCESS,
        )
        PaymentTransaction.objects.create(
            registration=reg,
            amount=Decimal("9999.00"),
            reference="ref-rev-failed",
            status=PaymentTransaction.Status.FAILED,
        )

        client = APIClient()
        client.force_authenticate(user=admin_user)
        resp = client.get("/api/neo-admin/stats/")
        assert resp.status_code == 200
        assert resp.data["revenue"]["total"] == 7500.0

    def test_healthz_and_readyz_return_200(self):
        client = APIClient()
        assert client.get("/healthz/").status_code == 200
        assert client.get("/readyz/").status_code == 200


@pytest.mark.django_db
class TestPrivateEventVisibilityAndShareLink:
    def test_private_event_hidden_from_public_listing_and_requires_invite_token(self):
        owner = _make_user("vis_owner", "vis_owner@example.com", role=User.Role.OWNER)
        pub_ev = _make_event(owner, title="Public Gala")
        priv_ev = _make_event(owner, title="Secret VIP Dinner")
        priv_ev.is_public = False
        priv_ev.save(update_fields=["is_public"])

        ticket = TicketType.objects.create(event=priv_ev, name="VIP", price=Decimal("0.00"), quantity=20)

        anon = APIClient()

        # 1. Public listing excludes private event and never leaks share_token
        list_resp = anon.get("/api/events/")
        assert list_resp.status_code == 200
        titles = [e["title"] for e in list_resp.data["results"]]
        assert "Public Gala" in titles
        assert "Secret VIP Dinner" not in titles
        assert all(e["share_token"] is None for e in list_resp.data["results"])

        # 2. Direct access without ?invite= returns 404 for detail and tickets
        assert anon.get(f"/api/events/{priv_ev.id}/").status_code == 404
        assert anon.get(f"/api/events/{priv_ev.id}/?invite=wrong-token").status_code == 404
        assert anon.get(f"/api/tickets/events/{priv_ev.id}/tickets/").status_code == 404

        # 3. Direct access WITH valid ?invite= returns 200 for detail and tickets
        ok_detail = anon.get(f"/api/events/{priv_ev.id}/?invite={priv_ev.share_token}")
        assert ok_detail.status_code == 200
        assert ok_detail.data["title"] == "Secret VIP Dinner"
        assert ok_detail.data["share_token"] is None  # not leaked to non-owner

        ok_tickets = anon.get(f"/api/tickets/events/{priv_ev.id}/tickets/?invite={priv_ev.share_token}")
        assert ok_tickets.status_code == 200
        assert len(ok_tickets.data["results"]) == 1

        # 4. Registration without invite_token returns 403; with valid invite_token succeeds (201)
        bad_reg = anon.post(
            "/api/tickets/register/",
            {
                "event": str(priv_ev.id),
                "ticket_type": str(ticket.id),
                "full_name": "Uninvited Guest",
                "email": "uninvited@example.com",
                "phone_number": "+2348011111111",
            },
            format="json",
        )
        assert bad_reg.status_code == 403

        good_reg = anon.post(
            "/api/tickets/register/",
            {
                "event": str(priv_ev.id),
                "ticket_type": str(ticket.id),
                "full_name": "Invited Guest",
                "email": "invited@example.com",
                "phone_number": "+2348022222222",
                "invite_token": str(priv_ev.share_token),
            },
            format="json",
        )
        assert good_reg.status_code == 201

    def test_owner_can_regenerate_share_link_invalidating_old_token(self):
        owner = _make_user("regen_owner", "regen_owner@example.com", role=User.Role.OWNER)
        other_owner = _make_user("other_owner", "other_owner@example.com", role=User.Role.OWNER)
        priv_ev = _make_event(owner, title="Private Boardroom")
        priv_ev.is_public = False
        priv_ev.save(update_fields=["is_public"])
        old_token = str(priv_ev.share_token)

        # Another owner cannot reset the link
        other_client = APIClient()
        other_client.force_authenticate(user=other_owner)
        assert other_client.post(f"/api/events/{priv_ev.id}/regenerate-share-link/").status_code == 403

        # Event owner resets the link
        owner_client = APIClient()
        owner_client.force_authenticate(user=owner)
        resp = owner_client.post(f"/api/events/{priv_ev.id}/regenerate-share-link/")
        assert resp.status_code == 200
        new_token = resp.data["share_token"]
        assert new_token != old_token

        # Old link now returns 404; new link returns 200
        anon = APIClient()
        assert anon.get(f"/api/events/{priv_ev.id}/?invite={old_token}").status_code == 404
        assert anon.get(f"/api/events/{priv_ev.id}/?invite={new_token}").status_code == 200


@pytest.mark.django_db
class TestPhotoMatchingPipelineAndBiometricPrivacy:
    def test_guest_signup_links_orphaned_biometric_identity(self):
        # Simulate guest selfie creating BiometricIdentity with user=None
        bio = BiometricIdentity.objects.create(
            email="guest_bio@example.com",
            user=None,
            face_encoding=[0.05] * 512,
            status=BiometricIdentity.Status.READY,
        )
        from accounts.serializers.auth import AttendeeRegisterSerializer

        serializer = AttendeeRegisterSerializer(
            data={
                "email": "guest_bio@example.com",
                "first_name": "Guest",
                "last_name": "User",
                "password": "StrongPassword!123",
                "password_confirm": "StrongPassword!123",
            }
        )
        assert serializer.is_valid(), serializer.errors
        with patch("accounts.serializers.auth.generate_and_send_otp"), patch(
            "accounts.services.emails.send_welcome_email"
        ):
            user = serializer.save()

        bio.refresh_from_db()
        assert bio.user_id == user.id

    def test_profile_edit_without_image_does_not_dispatch_biometrics(self):
        user = _make_user("no_retrigger", "no_retrigger@example.com", role=User.Role.ATTENDEE)
        client = APIClient()
        client.force_authenticate(user=user)

        with patch("core.sqs.dispatch_task") as mock_dispatch:
            resp = client.patch("/api/profile/", {"first_name": "UpdatedName"}, format="json")

        assert resp.status_code == 200
        assert resp.data["first_name"] == "UpdatedName"
        assert resp.data["biometric_status"] == BiometricIdentity.Status.NOT_SET
        mock_dispatch.assert_not_called()

    def test_vendor_watermark_task_dispatches_face_extraction(self):
        import io
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from events.models.vendor import EventVendor, InvitedEventMedia
        from events.tasks import process_watermark_for_media

        owner = _make_user("wm_owner", "wm_owner@example.com", role=User.Role.OWNER)
        vendor = _make_user("wm_vendor", "wm_vendor@example.com", role=User.Role.VENDOR)
        event = _make_event(owner, title="Watermark Gala")
        ev_vendor = EventVendor.objects.create(
            event=event,
            vendor=vendor,
            invited_email=vendor.email,
            role="PHOTOGRAPHER",
            is_confirmed=True,
        )
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color=(120, 180, 220)).save(buf, format="JPEG")
        raw_file = SimpleUploadedFile("sample.jpg", buf.getvalue(), content_type="image/jpeg")
        invited_media = InvitedEventMedia.objects.create(event_vendor=ev_vendor, raw_image=raw_file)

        with patch("core.sqs.dispatch_task") as mock_dispatch:
            process_watermark_for_media(invited_media.id)

        invited_media.refresh_from_db()
        assert invited_media.is_processed is True
        created_photo = Photo.objects.filter(event=event, uploader=vendor).first()
        assert created_photo is not None
        mock_dispatch.assert_called_once_with(
            "extract_faces_from_photos", {"photo_ids": [str(created_photo.id)]}
        )

    def test_ai_consent_toggle_dispatches_retroactive_match_and_revokes_ai_photos(self):
        owner = _make_user("con_owner", "con_owner@example.com", role=User.Role.OWNER)
        attendee_user = _make_user("con_att", "con_att@example.com", role=User.Role.ATTENDEE)
        stranger = _make_user("con_stranger", "con_stranger@example.com", role=User.Role.ATTENDEE)
        event = _make_event(owner, title="Consent Summit")
        ticket = TicketType.objects.create(event=event, name="General", price=Decimal("0.00"), quantity=50)
        attendee_profile = AttendeeProfile.objects.create(
            user=attendee_user, email=attendee_user.email, full_name="Consent Attendee"
        )
        reg = EventRegistration.objects.create(
            event=event,
            ticket_type=ticket,
            attendee=attendee_profile,
            attendee_email=attendee_user.email,
            ai_consent=False,
        )
        photo = Photo.objects.create(event=event, uploader=owner, media_file="events/p1.jpg")
        UserPhoto.objects.create(
            user=attendee_user, photo=photo, event=event, confidence_score=0.92, source="AI"
        )

        # Stranger gets 404
        stranger_client = APIClient()
        stranger_client.force_authenticate(user=stranger)
        assert stranger_client.patch(
            f"/api/attendee/registrations/{reg.id}/ai-consent/", {"ai_consent": True}, format="json"
        ).status_code == 404

        # Owner of registration enables ai_consent -> dispatches match_user_event_photos
        client = APIClient()
        client.force_authenticate(user=attendee_user)
        with patch("core.sqs.dispatch_task") as mock_dispatch:
            resp_on = client.patch(
                f"/api/attendee/registrations/{reg.id}/ai-consent/", {"ai_consent": True}, format="json"
            )
        assert resp_on.status_code == 200
        assert resp_on.data["ai_consent"] is True
        mock_dispatch.assert_called_once_with(
            "match_user_event_photos",
            {"user_id": str(attendee_user.id), "event_id": str(event.id)},
        )

        # Disabling ai_consent deletes AI-matched UserPhoto rows
        resp_off = client.patch(
            f"/api/attendee/registrations/{reg.id}/ai-consent/", {"ai_consent": False}, format="json"
        )
        assert resp_off.status_code == 200
        assert resp_off.data["ai_consent"] is False
        assert UserPhoto.objects.filter(user=attendee_user, event=event, source="AI").count() == 0

    def test_delete_biometrics_wipes_identity_consent_and_ai_photos(self):
        owner = _make_user("del_owner", "del_owner@example.com", role=User.Role.OWNER)
        user = _make_user("del_user", "del_user@example.com", role=User.Role.ATTENDEE)
        event = _make_event(owner, title="Privacy Conf")
        ticket = TicketType.objects.create(event=event, name="General", price=Decimal("0.00"), quantity=50)
        profile = AttendeeProfile.objects.create(
            user=user, email=user.email, full_name="Delete Me", reference_image="attendee_references/selfie.jpg"
        )
        reg = EventRegistration.objects.create(
            event=event,
            ticket_type=ticket,
            attendee=profile,
            attendee_email=user.email,
            ai_consent=True,
        )
        BiometricIdentity.objects.create(
            email=user.email,
            user=user,
            face_encoding=[0.1] * 512,
            status=BiometricIdentity.Status.READY,
        )
        photo = Photo.objects.create(event=event, uploader=owner, media_file="events/p2.jpg")
        UserPhoto.objects.create(
            user=user, photo=photo, event=event, confidence_score=0.95, source="AI"
        )

        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.delete("/api/profile/biometrics/")
        assert resp.status_code == 200
        assert resp.data["biometrics_deleted"] == 1
        assert resp.data["ai_photos_removed"] == 1
        assert resp.data["registrations_updated"] == 1

        assert BiometricIdentity.objects.filter(email=user.email).count() == 0
        profile.refresh_from_db()
        assert not profile.reference_image
        reg.refresh_from_db()
        assert reg.ai_consent is False
        assert UserPhoto.objects.filter(user=user, source="AI").count() == 0

    def test_confirm_bulk_s3_upload_accepts_long_minio_and_s3_urls(self):
        owner = _make_user("bulk_owner", "bulk_owner@example.com", role=User.Role.OWNER)
        event = _make_event(owner, title="Annual Tech Founders Conference 2026")
        long_url = (
            f"http://localhost:9000/neoevent-local/events/Annual_Tech_Founders_Conference_2026_{event.id}"
            f"/gallery/images/12345678-1234-5678-1234-567812345678_DSC_09876_highres_final.jpg"
        )
        assert len(long_url) > 150

        client = APIClient()
        client.force_authenticate(user=owner)
        with patch("core.sqs.dispatch_task") as mock_dispatch:
            resp = client.post(
                f"/api/photos/events/{event.id}/confirm-bulk-s3-upload/",
                {"full_urls": [long_url]},
                format="json",
            )

        assert resp.status_code == 200
        saved = Photo.objects.filter(event=event).first()
        assert saved is not None
        assert saved.media_file.name == long_url
        mock_dispatch.assert_called_once_with(
            "extract_faces_from_photos", {"photo_ids": [str(saved.id)]}
        )

    def test_guest_shadow_account_claim_requires_otp_before_activating_password(self):
        # 1. Create a guest shadow user (as EventRegistrationSerializer does) with unusable password
        shadow = User.objects.create(
            username="shadow_guest@example.com",
            email="shadow_guest@example.com",
            role=User.Role.ATTENDEE,
            is_active=True,
        )
        shadow.set_unusable_password()
        shadow.save()
        AttendeeProfile.objects.create(
            user=shadow, email=shadow.email, full_name="Shadow Guest"
        )
        bio = BiometricIdentity.objects.create(
            email=shadow.email, user=shadow, face_encoding=[0.08] * 512, status=BiometricIdentity.Status.READY
        )

        client = APIClient()

        # 2. Guest submits attendee signup with same email -> 201 account_claimed=True, OTP sent
        with patch("accounts.utils.otp.send_otp_email"):
            reg_resp = client.post(
                "/api/account/attendee/register/",
                {
                    "email": "shadow_guest@example.com",
                    "first_name": "Shadow",
                    "last_name": "Claimed",
                    "password": "ClaimedPassword!2026",
                    "password_confirm": "ClaimedPassword!2026",
                },
                format="json",
            )
        assert reg_resp.status_code == 201, reg_resp.data
        assert reg_resp.data["account_claimed"] is True

        # Password MUST still be unusable until OTP is verified!
        shadow.refresh_from_db()
        assert shadow.has_usable_password() is False
        assert shadow.email_verification_otp is not None

        # 3. Verify email OTP -> activates password, returns JWT, preserves BiometricIdentity
        otp_resp = client.post(
            "/api/auth/verify-email/",
            {"email": "shadow_guest@example.com", "otp": shadow.email_verification_otp},
            format="json",
        )
        assert otp_resp.status_code == 200, otp_resp.data
        assert "access" in otp_resp.data

        shadow.refresh_from_db()
        assert shadow.is_email_verified is True
        assert shadow.has_usable_password() is True
        assert shadow.check_password("ClaimedPassword!2026") is True
        bio.refresh_from_db()
        assert bio.user_id == shadow.id

        # 4. Subsequent signup attempt with the now-claimed email is rejected (400)
        dup_resp = client.post(
            "/api/account/attendee/register/",
            {
                "email": "shadow_guest@example.com",
                "first_name": "Attacker",
                "last_name": "User",
                "password": "AnotherPassword!2026",
                "password_confirm": "AnotherPassword!2026",
            },
            format="json",
        )
        assert dup_resp.status_code == 400

    def test_event_delete_archives_when_photos_exist_and_preserves_attendee_memories(self):
        owner = _make_user("arch_owner", "arch_owner@example.com", role=User.Role.OWNER)
        attendee = _make_user("arch_att", "arch_att@example.com", role=User.Role.ATTENDEE)

        # 1. Empty draft event -> hard deleted immediately
        draft_ev = _make_event(owner, title="Empty Draft Event")
        client = APIClient()
        client.force_authenticate(user=owner)
        del_draft = client.delete(f"/api/events/{draft_ev.id}/delete/")
        assert del_draft.status_code == 200
        assert del_draft.data["action"] == "deleted"
        assert not Event.objects.filter(id=draft_ev.id).exists()

        # 2. Event with photos -> archived on DELETE, preserving UserPhoto & hiding from public list
        live_ev = _make_event(owner, title="Live Gala With Photos")
        photo = Photo.objects.create(event=live_ev, uploader=owner, media_file="events/gala.jpg")
        UserPhoto.objects.create(user=attendee, photo=photo, event=live_ev, confidence_score=0.91, source="AI")

        del_live = client.delete(f"/api/events/{live_ev.id}/delete/")
        assert del_live.status_code == 200
        assert del_live.data["action"] == "archived"
        live_ev.refresh_from_db()
        assert live_ev.is_archived is True
        assert live_ev.is_public is False

        # Public listing excludes archived event
        anon = APIClient()
        pub_ids = [e["id"] for e in anon.get("/api/events/").data["results"]]
        assert str(live_ev.id) not in pub_ids

        # Attendee's My Memories album still preserves the photo!
        att_client = APIClient()
        att_client.force_authenticate(user=attendee)
        albums = att_client.get("/api/photos/my-albums/").data
        assert any(a["event_id"] == str(live_ev.id) and a["photo_count"] == 1 for a in albums)

        # 3. Owner restores archived event
        restore_resp = client.post(f"/api/events/{live_ev.id}/restore/")
        assert restore_resp.status_code == 200
        live_ev.refresh_from_db()
        assert live_ev.is_archived is False

        # 4. Explicit ?force=true hard-deletes
        force_resp = client.delete(f"/api/events/{live_ev.id}/delete/?force=true")
        assert force_resp.status_code == 200
        assert force_resp.data["action"] == "deleted"
        assert not Event.objects.filter(id=live_ev.id).exists()

    def test_live_photo_wall_public_and_private_token_access(self):
        owner = _make_user("wall_owner", "wall_owner@example.com", role=User.Role.OWNER)
        pub_ev = _make_event(owner, title="Public Live Wall Fest", is_public_gallery_enabled=True)
        Photo.objects.create(event=pub_ev, uploader=owner, media_file="events/live1.jpg", is_public=True)

        priv_ev = _make_event(owner, title="Private Live Wall Gala", is_public_gallery_enabled=True)
        priv_ev.is_public = False
        priv_ev.save(update_fields=["is_public"])
        Photo.objects.create(event=priv_ev, uploader=owner, media_file="events/priv1.jpg", is_public=True)

        anon = APIClient()

        # Public event live wall works anonymously and returns QR data URI + photos + stats
        pub_resp = anon.get(f"/api/photos/events/{pub_ev.id}/live-wall/")
        assert pub_resp.status_code == 200
        assert pub_resp.data["stats"]["total_photos"] == 1
        assert len(pub_resp.data["photos"]) == 1
        assert pub_resp.data["event"]["qr_code_data_uri"].startswith("data:image/png;base64,")

        # Private event live wall returns 404 without token, 200 with valid ?token=
        assert anon.get(f"/api/photos/events/{priv_ev.id}/live-wall/").status_code == 404
        priv_resp = anon.get(f"/api/photos/events/{priv_ev.id}/live-wall/?token={priv_ev.share_token}")
        assert priv_resp.status_code == 200
        assert priv_resp.data["event"]["title"] == "Private Live Wall Gala"
        assert len(priv_resp.data["photos"]) == 1

    def test_vendor_marketplace_search_filter_and_rating_sort(self):
        from accounts.models.profiles import VendorProfile
        from vendors.models import VendorBusiness
        from events.models.vendor import VendorRating

        owner = _make_user("mp_owner", "mp_owner@example.com", role=User.Role.OWNER)
        att = _make_user("mp_att", "mp_att@example.com", role=User.Role.ATTENDEE)
        event = _make_event(owner, title="Marketplace Test Gala")

        v1 = _make_user("mp_photo", "mp_photo@example.com", role=User.Role.VENDOR)
        VendorProfile.objects.create(user=v1, subtype="PHOTOGRAPHER", service_title="Wedding Portraits", years_of_experience=6, base_rate=Decimal("150000.00"))
        VendorBusiness.objects.create(user=v1, business_name="Luxe Lens Studio", address="12 VI Rd", city="Lagos", state_or_county="Lagos", country="Nigeria", email=v1.email, is_registered=True)
        VendorRating.objects.create(vendor=v1, event=event, attendee=att, rating=5, review="Amazing shots!")

        v2 = _make_user("mp_dj", "mp_dj@example.com", role=User.Role.VENDOR)
        VendorProfile.objects.create(user=v2, subtype="DJ", service_title="Afrobeats Live", years_of_experience=3, base_rate=Decimal("80000.00"))
        VendorBusiness.objects.create(user=v2, business_name="Pulse DJ Crew", address="4 Wuse II", city="Abuja", state_or_county="FCT", country="Nigeria", email=v2.email)

        anon = APIClient()

        # Default top_rated returns Luxe Lens first
        all_resp = anon.get("/api/vendors/marketplace/")
        assert all_resp.status_code == 200
        assert all_resp.data["count"] >= 2
        names = [r["business_name"] for r in all_resp.data["results"]]
        assert names.index("Luxe Lens Studio") < names.index("Pulse DJ Crew")
        assert "PHOTOGRAPHER" in all_resp.data["facets"]["subtypes"]

        # Filter by subtype=DJ
        dj_resp = anon.get("/api/vendors/marketplace/?subtype=DJ")
        assert dj_resp.status_code == 200
        assert [r["business_name"] for r in dj_resp.data["results"]] == ["Pulse DJ Crew"]

        # Filter by location=Lagos & min_rating=4.5
        lagos_resp = anon.get("/api/vendors/marketplace/?location=Lagos&min_rating=4.5")
        assert lagos_resp.status_code == 200
        assert [r["business_name"] for r in lagos_resp.data["results"]] == ["Luxe Lens Studio"]

    def test_organizer_event_analytics_and_ai_match_pulse(self):
        owner = _make_user("an_owner", "an_owner@example.com", role=User.Role.OWNER)
        other_owner = _make_user("an_other", "an_other@example.com", role=User.Role.OWNER)
        att1 = _make_user("an_att1", "an_att1@example.com", role=User.Role.ATTENDEE)
        att2 = _make_user("an_att2", "an_att2@example.com", role=User.Role.ATTENDEE)
        photographer = _make_user("an_photo", "an_photo@example.com", role=User.Role.VENDOR)

        event = _make_event(owner, title="Enterprise Analytics Summit")
        ticket = TicketType.objects.create(event=event, name="VIP Pass", price=Decimal("10000.00"), quantity=50)
        p1 = AttendeeProfile.objects.create(user=att1, email=att1.email, full_name="Alice One")
        p2 = AttendeeProfile.objects.create(user=att2, email=att2.email, full_name="Bob Two")

        EventRegistration.objects.create(
            event=event, ticket_type=ticket, attendee=p1, attendee_email=att1.email,
            status=EventRegistration.Status.CHECKED_IN, checked_in=True, ai_consent=True,
            final_amount_paid=Decimal("10000.00"),
        )
        EventRegistration.objects.create(
            event=event, ticket_type=ticket, attendee=p2, attendee_email=att2.email,
            status=EventRegistration.Status.CONFIRMED, checked_in=False, ai_consent=True,
            final_amount_paid=Decimal("10000.00"),
        )

        photo = Photo.objects.create(
            event=event, uploader=photographer, media_file="events/an1.jpg",
            ai_status=Photo.AIProcessingStatus.MAPPED_TO_USERS,
        )
        PhotoFace.objects.create(photo=photo, face_embedding=[0.05] * 512, confidence=0.9)
        UserPhoto.objects.create(
            user=att1, photo=photo, event=event, confidence_score=0.80, source="AI",
            notified_at=timezone.now(),
        )

        # Other owner is blocked (403)
        other_client = APIClient()
        other_client.force_authenticate(user=other_owner)
        assert other_client.get(f"/api/events/{event.id}/analytics/").status_code == 403

        # Event owner gets full analytics + AI Match Pulse
        owner_client = APIClient()
        owner_client.force_authenticate(user=owner)
        resp = owner_client.get(f"/api/events/{event.id}/analytics/")
        assert resp.status_code == 200
        assert resp.data["overview"]["total_registered"] == 2
        assert resp.data["overview"]["checked_in_count"] == 1
        assert resp.data["overview"]["check_in_rate_pct"] == 50.0
        assert resp.data["overview"]["total_revenue"] == 20000.0
        assert resp.data["ai_pulse"]["ai_consented_count"] == 2
        assert resp.data["ai_pulse"]["matched_attendees_count"] == 1
        assert resp.data["ai_pulse"]["notified_attendees_count"] == 1
        assert resp.data["ai_pulse"]["ai_match_coverage_pct"] == 50.0
        assert resp.data["ai_pulse"]["avg_match_confidence_pct"] == 80.0
        assert len(resp.data["photographer_leaderboard"]) == 1
        assert resp.data["photographer_leaderboard"][0]["photos_uploaded"] == 1
        assert resp.data["photographer_leaderboard"][0]["attendees_matched"] == 1
