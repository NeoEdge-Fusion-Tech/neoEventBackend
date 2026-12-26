from django.db import models
from django.conf import settings
from pgvector.django import HnswIndex, VectorField

class BiometricIdentity(models.Model):
    class Status(models.TextChoices):
        NOT_SET = "NOT_SET", "Not Set"
        PROCESSING = "PROCESSING", "Processing"
        READY = "READY", "Active"
        NO_FACE = "NO_FACE", "No Face Detected"
        FAILED = "FAILED", "Failed"

    email = models.EmailField(unique=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True)
    face_encoding = VectorField(dimensions=512, null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PROCESSING)
    status_message = models.CharField(max_length=255, blank=True, default="")
    last_updated = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            HnswIndex(
                name="biometric_encoding_hnsw_idx",
                fields=["face_encoding"],
                m=16,
                ef_construction=64,
                opclasses=["vector_cosine_ops"],
            ),
        ]

    def __str__(self):
        return f"Biometric Data for {self.email}"
