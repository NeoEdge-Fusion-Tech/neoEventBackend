from django.db import models
from django.conf import settings
from pgvector.django import HnswIndex, VectorField

class BiometricIdentity(models.Model):
    email = models.EmailField(unique=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True)
    face_encoding = VectorField(dimensions=512, null=True, blank=True)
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
