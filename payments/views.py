import hashlib
import hmac
import json
import logging
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import transaction as db_transaction
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from tickets.models import EventRegistration
from .models import PaymentTransaction
from .serializers import InitializePaymentSerializer, VerifyPaymentSerializer
from .gateways.factory import get_payment_provider

logger = logging.getLogger(__name__)


@extend_schema(tags=["Payments"])
class InitializePaymentView(generics.CreateAPIView):
    permission_classes = [AllowAny]  # Can be called right after registration
    serializer_class = InitializePaymentSerializer

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        registration_id = serializer.validated_data["registration_id"]

        registration = get_object_or_404(
            EventRegistration.objects.select_related("ticket_type", "promo_code_used"),
            id=registration_id,
        )

        if registration.status == EventRegistration.Status.CONFIRMED:
            return Response({"detail": "Registration is already confirmed."}, status=status.HTTP_400_BAD_REQUEST)

        if not registration.ticket_type:
            return Response({"detail": "This registration does not require payment."}, status=status.HTTP_400_BAD_REQUEST)

        # Honor discounted final_amount_paid when promo code was applied
        amount = (
            registration.final_amount_paid
            if registration.final_amount_paid is not None
            else registration.ticket_type.price
        )
        if amount <= 0:
            return Response({"detail": "This registration does not require payment."}, status=status.HTTP_400_BAD_REQUEST)

        reference = str(uuid.uuid4())

        email = registration.attendee_email
        if not email and registration.attendee:
            email = registration.attendee.email

        if not email:
            return Response({"detail": "Attendee email is required for payment."}, status=status.HTTP_400_BAD_REQUEST)

        payment_tx = PaymentTransaction.objects.create(
            registration=registration,
            amount=amount,
            reference=reference,
            gateway_name=getattr(settings, "PAYMENT_GATEWAY", "paystack"),
        )

        try:
            provider = get_payment_provider()
            callback_url = serializer.validated_data.get("callback_url")

            kwargs = {}
            if callback_url:
                kwargs["callback_url"] = callback_url

            init_data = provider.initialize_payment(
                amount=amount,
                email=email,
                reference=reference,
                **kwargs,
            )
            return Response(init_data, status=status.HTTP_200_OK)
        except Exception as e:
            payment_tx.status = PaymentTransaction.Status.FAILED
            payment_tx.save(update_fields=["status"])
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)


@extend_schema(tags=["Payments"])
class VerifyPaymentView(generics.CreateAPIView):
    permission_classes = [AllowAny]
    serializer_class = VerifyPaymentSerializer

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        reference = serializer.validated_data["reference"]

        try:
            provider = get_payment_provider()
            verify_data = provider.verify_payment(reference)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        with db_transaction.atomic():
            payment_tx = get_object_or_404(
                PaymentTransaction.objects.select_for_update().select_related("registration"),
                reference=reference,
            )

            if payment_tx.status == PaymentTransaction.Status.SUCCESS:
                return Response({"detail": "Payment already verified.", "status": "success"}, status=status.HTTP_200_OK)

            if verify_data.get("status") == "success":
                paid_amount = Decimal(str(verify_data.get("amount", 0)))
                expected_amount = Decimal(str(payment_tx.amount))
                if paid_amount + Decimal("0.01") < expected_amount:
                    logger.warning(
                        "Payment amount mismatch for ref %s: paid=%s expected=%s",
                        reference,
                        paid_amount,
                        expected_amount,
                    )
                    payment_tx.status = PaymentTransaction.Status.FAILED
                    payment_tx.save(update_fields=["status"])
                    return Response(
                        {"detail": "Verified payment amount does not match expected ticket amount.", "status": "failed"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                payment_tx.status = PaymentTransaction.Status.SUCCESS
                payment_tx.save(update_fields=["status"])

                registration = payment_tx.registration
                registration.status = EventRegistration.Status.CONFIRMED
                registration.save(update_fields=["status"])

                return Response({"detail": "Payment successful.", "status": "success"}, status=status.HTTP_200_OK)

            payment_tx.status = PaymentTransaction.Status.FAILED
            payment_tx.save(update_fields=["status"])
            return Response({"detail": "Payment failed.", "status": "failed"}, status=status.HTTP_400_BAD_REQUEST)


@method_decorator(csrf_exempt, name="dispatch")
@extend_schema(tags=["Payments"], summary="Paystack Webhook Receiver")
class PaystackWebhookView(APIView):
    authentication_classes = ()
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        secret = getattr(settings, "PAYSTACK_SECRET_KEY", "")
        if not secret:
            return Response({"detail": "Webhook secret not configured."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        signature = request.headers.get("X-Paystack-Signature", "")
        computed = hmac.new(secret.encode("utf-8"), request.body, hashlib.sha512).hexdigest()
        if not signature or not hmac.compare_digest(computed, signature):
            return Response({"detail": "Invalid signature."}, status=status.HTTP_401_UNAUTHORIZED)

        try:
            payload = json.loads(request.body.decode("utf-8"))
        except Exception:
            return Response({"detail": "Invalid JSON payload."}, status=status.HTTP_400_BAD_REQUEST)

        if payload.get("event") != "charge.success":
            return Response({"status": "ignored"}, status=status.HTTP_200_OK)

        data = payload.get("data") or {}
        reference = data.get("reference")
        if not reference:
            return Response({"detail": "Missing reference."}, status=status.HTTP_400_BAD_REQUEST)

        paid_amount = Decimal(str(data.get("amount", 0))) / Decimal("100")

        with db_transaction.atomic():
            payment_tx = (
                PaymentTransaction.objects.select_for_update()
                .select_related("registration")
                .filter(reference=reference)
                .first()
            )
            if not payment_tx:
                return Response({"status": "not_found"}, status=status.HTTP_200_OK)

            if payment_tx.status == PaymentTransaction.Status.SUCCESS:
                return Response({"status": "already_processed"}, status=status.HTTP_200_OK)

            if paid_amount + Decimal("0.01") < Decimal(str(payment_tx.amount)):
                logger.warning("Webhook amount mismatch for ref %s: paid=%s expected=%s", reference, paid_amount, payment_tx.amount)
                payment_tx.status = PaymentTransaction.Status.FAILED
                payment_tx.save(update_fields=["status"])
                return Response({"status": "amount_mismatch"}, status=status.HTTP_200_OK)

            payment_tx.status = PaymentTransaction.Status.SUCCESS
            payment_tx.save(update_fields=["status"])

            registration = payment_tx.registration
            registration.status = EventRegistration.Status.CONFIRMED
            registration.save(update_fields=["status"])

        return Response({"status": "processed"}, status=status.HTTP_200_OK)
